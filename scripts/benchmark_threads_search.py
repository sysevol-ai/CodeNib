#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Measure `codenib threads search` on links maintainers already made.

    benchmark_threads_search.py fetch OWNER/REPO --data D
    benchmark_threads_search.py duplicates --data D OWNER/REPO...
    benchmark_threads_search.py fixes --data D --clones C OWNER/REPO...
    benchmark_threads_search.py judge --data D --model M [--against M2]
        [--against-words] [--answers A] OWNER/REPO...

``fetch`` reads every issue with the merged pull requests that close it and
the files they changed, and, for each issue closed as a duplicate, the marks
and comments that name the original. It uses ``gh api graphql``.

``duplicates`` searches, for each issue closed as a duplicate of an earlier
one, the issues created before it: with the whole issue (``--like``) and with
its title alone. It reports how often the original is in the top 1, 5 and 10,
by words only and by words and meaning.

``fixes`` takes each issue opened since ``--since`` whose earliest merged
closing pull request changed one to six source files. It ranks the files that
the fixes of earlier issues changed (only fixes merged before the issue was
opened), by how alike those issues read, and compares that with BM25 over the
source files at a commit before the issue. ``--clones`` holds bare clones
named ``<repo>.git``.

``judge`` asks a model (``codenib threads search --like N --judge``) about
each issue closed as a duplicate of an earlier one, and about as many issues
closed as completed that nobody marked as a duplicate, sampled with a fixed
seed in the order the repositories are given. It reads the top ten earlier
issues by words and meaning. It reports how often the judge names the
original (or another issue closed as a duplicate of the same one), how often
search alone put it first, and, for claims at each confidence, how many are
right and how many fall on the unmarked issues. For a judge that gives a
probability (Jev), it also counts the claims at each floor of that
probability, which is how ``JEV_BANDS`` in ``codenib/threads/judge.py`` was
set. ``--against M`` compares, on the same duplicates, how often the judge and
a second judge ``M`` name the original. ``--against-words`` also gives the
judge the top ten by words alone, to see how many originals it names only
because search matched by meaning. ``--answers`` keeps each verdict, so an
interrupted run resumes and a finished one is scored again for free.

All searches go through :class:`codenib.threads.search.ThreadSearch`.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from codenib.threads.catalog import Catalog, CatalogEntry
from codenib.threads.extract import clean_body
from codenib.threads.judge import (
    CANDIDATES,
    is_jev,
    jev_confidence,
    jev_question,
    judge_duplicate,
    render_prompt,
)
from codenib.threads.log_store import ThreadStore
from codenib.threads.search import ThreadSearch, load_embedder, tokens
from codenib.threads.touched import language_for_path

NON_SOURCE_RE = re.compile(
    r"(^|/)(tests?|testdata|fixtures?|snapshots?|resources|docs?|examples?|"
    r"benches|scripts)(/|$)|_test\.go$|(^|/)test_[^/]*\.py$|\.snap$|\.md$"
)
ISSUES_QUERY = """
query($owner:String!, $name:String!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    issues(first:40, after:$cursor, orderBy:{field:CREATED_AT, direction:ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title body createdAt closedAt state stateReason
        labels(first:10){ nodes { name } }
        closedByPullRequestsReferences(first:5, includeClosedPrs:false) {
          nodes { number createdAt mergedAt merged
            repository { nameWithOwner }
            files(first:100){ totalCount nodes { path } } }
        }
      }
    }
  }
}"""
DUPLICATE_FIELDS = """number
  timelineItems(first:10, itemTypes:[MARKED_AS_DUPLICATE_EVENT]) { nodes {
    ... on MarkedAsDuplicateEvent {
      canonical { ... on Issue { number } ... on PullRequest { number } }
      duplicate { ... on Issue { number } ... on PullRequest { number } } } } }
  comments(first:30) { nodes { body } }"""


def is_source(path: str) -> bool:
    return language_for_path(path) is not None and not NON_SOURCE_RE.search(path)


def ts(iso: str) -> float:
    if not iso:
        return math.inf
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def graphql(query: str, **variables: str) -> dict:
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is not None:
            args += ["-F", f"{key}={value}"]
    for attempt in range(6):
        done = subprocess.run(args, capture_output=True, text=True)
        if done.returncode == 0:
            return json.loads(done.stdout)["data"]
        time.sleep(5 * (attempt + 1))
    raise SystemExit(done.stderr)


def name_of(repo: str) -> str:
    return repo.split("/", 1)[1]


# ------------------------------------------------------------------ fetch ---


def fetch(args: argparse.Namespace) -> int:
    owner, name = args.repo.split("/")
    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    nodes, cursor = [], None
    while True:
        page = graphql(ISSUES_QUERY, owner=owner, name=name, cursor=cursor)
        issues = page["repository"]["issues"]
        nodes += issues["nodes"]
        print(f"{args.repo}: {len(nodes)} issues", file=sys.stderr)
        if not issues["pageInfo"]["hasNextPage"]:
            break
        cursor = issues["pageInfo"]["endCursor"]
    with (data / f"{name}.jsonl").open("w") as handle:
        for node in nodes:
            handle.write(json.dumps(node) + "\n")
    duplicates = [n["number"] for n in nodes if n.get("stateReason") == "DUPLICATE"]
    marks = {}
    for start in range(0, len(duplicates), 40):
        parts = " ".join(
            f"i{n}: issue(number:{n}) {{ {DUPLICATE_FIELDS} }}"
            for n in duplicates[start : start + 40]
        )
        repository = f"owner:{json.dumps(owner)}, name:{json.dumps(name)}"
        query = f"query {{ repository({repository}) {{ {parts} }} }}"
        for value in graphql(query)["repository"].values():
            if value:
                marks[value["number"]] = value
    (data / f"{name}.dups.json").write_text(json.dumps(marks))
    print(f"{args.repo}: {len(duplicates)} closed as duplicate", file=sys.stderr)
    return 0


# ---------------------------------------------------------------- catalog ---


def load_nodes(data: Path, repo: str) -> list[dict]:
    with (data / f"{name_of(repo)}.jsonl").open() as handle:
        return [json.loads(line) for line in handle]


def catalog_for(data: Path, repo: str, nodes: list[dict]) -> Catalog:
    """A catalog of the fetched issues, kept under the data directory."""

    catalog = Catalog(ThreadStore(repo, data / "store"))
    catalog.add(
        [
            CatalogEntry(
                number=node["number"],
                is_pr=False,
                title=node["title"],
                state=node["state"].lower(),
                created_at=node["createdAt"],
                body=clean_body(node.get("body") or "")[:6000],
                state_reason=(node.get("stateReason") or "").lower(),
                closed_at=node.get("closedAt") or "",
                labels=[label["name"] for label in node["labels"]["nodes"]],
            )
            for node in nodes
        ]
    )
    return catalog


def arms(catalog: Catalog, args: argparse.Namespace) -> dict[str, ThreadSearch]:
    out = {"words": ThreadSearch(catalog)}
    if not args.words_only:
        embedder = load_embedder(args.embed_model)
        if embedder is None:
            raise SystemExit("matching by meaning needs sentence-transformers")
        out["words+meaning"] = ThreadSearch(catalog, embedder)
    return out


def bootstrap(diffs: list[float], rounds: int = 4000) -> tuple[float, float]:
    rng = random.Random(0)
    means = sorted(
        sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(rounds)
    )
    return means[int(0.025 * rounds)], means[int(0.975 * rounds)]


# ------------------------------------------------------------- duplicates ---


def original(mark: dict) -> int | None:
    """The issue a duplicate was closed in favour of, if the thread names it."""

    for event in mark["timelineItems"]["nodes"]:
        if not event or (event.get("duplicate") or {}).get("number") != mark["number"]:
            continue
        if event.get("canonical"):
            return event["canonical"].get("number")
    for comment in mark["comments"]["nodes"]:
        body = comment["body"] or ""
        if re.search(r"(?i)duplicate|tracked (?:in|at|by)|same as", body):
            found = re.search(
                r"(?<![\w/])#(\d+)|github\.com/[\w.-]+/[\w.-]+/issues/(\d+)", body
            )
            if found:
                return int(found.group(1) or found.group(2))
    return None


def duplicates(args: argparse.Namespace) -> int:
    data = Path(args.data)
    found: dict[str, list[bool]] = defaultdict(list)
    for repo in args.repos:
        catalog = catalog_for(data, repo, load_nodes(data, repo))
        entries = catalog.entries()
        marks = json.loads((data / f"{name_of(repo)}.dups.json").read_text())
        pairs = []
        for mark in marks.values():
            target = original(mark)
            if target in entries and mark["number"] in entries:
                if entries[target].created_at < entries[mark["number"]].created_at:
                    pairs.append((mark["number"], target))
        print(
            f"{repo}: {len(pairs)} duplicates whose original is named", file=sys.stderr
        )
        for arm, search in arms(catalog, args).items():
            for number, target in pairs:
                before = entries[number].created_at
                queries = {
                    "whole issue": search.search(like=number, before=before),
                    "title": search.search(entries[number].title, before=before),
                }
                for query, hits in queries.items():
                    ranked = [hit.entry.number for hit in hits]
                    for k in (1, 5, 10):
                        found[f"{query} | {arm} | top {k}"].append(target in ranked[:k])
    for key in sorted(found):
        values = found[key]
        print(f"{key:40s} {sum(values) / len(values):.3f}  (n={len(values)})")
    return 0


# ------------------------------------------------------------------ fixes ---


def fix_of(node: dict, repo: str) -> dict | None:
    """The earliest merged pull request of this repository that closed the issue.

    GitHub also lists pull requests of other repositories that closed it
    (pydantic-core for pydantic); their files are not in this repository.
    """

    pulls = [
        p
        for p in node["closedByPullRequestsReferences"]["nodes"]
        if p
        and p["merged"]
        and p["repository"]["nameWithOwner"].lower() == repo.lower()
    ]
    return min(pulls, key=lambda p: p["createdAt"]) if pulls else None


def code_rankings(clone: Path, queries: list[tuple[int, str, str]]) -> dict:
    """BM25 over source files at the last commit before each week's first query."""

    cat = subprocess.Popen(
        ["git", "-C", str(clone), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )

    def blob(oid: str) -> str:
        cat.stdin.write(oid.encode() + b"\n")
        cat.stdin.flush()
        size = int(cat.stdout.readline().split()[2])
        body = cat.stdout.read(size)
        cat.stdout.read(1)
        return body.decode("utf-8", "replace")

    weeks = defaultdict(list)
    for number, created, text in queries:
        week = datetime.fromisoformat(created.replace("Z", "+00:00")).isocalendar()
        weeks[week[:2]].append((number, created, text))
    cache: dict[str, Counter] = {}
    out = {}
    for _, group in sorted(weeks.items()):
        first = min(created for _, created, _ in group)
        rev = subprocess.run(
            ["git", "-C", str(clone), "rev-list", "-1", f"--before={first}", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "-C", str(clone), "ls-tree", "-r", rev],
            capture_output=True,
            text=True,
        ).stdout
        paths, counts = [], []
        for line in tree.splitlines():
            meta, path = line.split("\t", 1)
            if not is_source(path):
                continue
            oid = meta.split()[2]
            if oid not in cache:
                cache[oid] = Counter(tokens(blob(oid)[:200_000]))
            paths.append(path)
            path_words = tokens(path.replace("/", " ").replace(".", " "))
            counts.append(cache[oid] + Counter(path_words * 3))
        lengths = [sum(c.values()) for c in counts]
        average = sum(lengths) / len(lengths)
        df = Counter()
        for c in counts:
            df.update(c.keys())
        idf = {
            t: math.log(1 + (len(counts) - n + 0.5) / (n + 0.5)) for t, n in df.items()
        }
        for number, _, text in group:
            words = set(tokens(text))
            scores = []
            for c, length in zip(counts, lengths, strict=True):
                norm = 1.2 * (0.25 + 0.75 * length / average)
                scores.append(
                    sum(idf[w] * c[w] * 2.2 / (c[w] + norm) for w in words if w in c)
                )
            order = sorted(range(len(paths)), key=lambda j: -scores[j])[:20]
            out[number] = [paths[j] for j in order]
    cat.stdin.close()
    return out


def fuse(*rankings: list[str], k: int = 60) -> list[str]:
    score: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for place, item in enumerate(ranking):
            score[item] += 1 / (k + place + 1)
    return sorted(score, key=lambda item: -score[item])


def fixes(args: argparse.Namespace) -> int:
    data = Path(args.data)
    for repo in args.repos:
        nodes = load_nodes(data, repo)
        catalog = catalog_for(data, repo, nodes)
        entries = catalog.entries()
        fixed: dict[int, list[str]] = {}
        ready: dict[int, float] = {}
        queries = []
        for node in nodes:
            pull = fix_of(node, repo)
            if not pull or pull["files"]["totalCount"] > 100:
                continue
            files = sorted(
                f["path"] for f in pull["files"]["nodes"] if is_source(f["path"])
            )
            if not files:
                continue
            fixed[node["number"]] = files
            ready[node["number"]] = max(ts(pull["mergedAt"]), ts(node["closedAt"]))
            if (
                len(files) <= 6
                and ts(pull["createdAt"]) > ts(node["createdAt"])
                and node["createdAt"] >= args.since
            ):
                queries.append(node)
        code = code_rankings(
            Path(args.clones) / f"{name_of(repo)}.git",
            [(n["number"], n["createdAt"], entries[n["number"]].text[:2500])
             for n in queries],
        )  # fmt: skip
        rows: dict[str, list[float]] = defaultdict(list)
        for arm, search in arms(catalog, args).items():
            for node in queries:
                opened = ts(node["createdAt"])
                pool = [n for n, t in ready.items() if t < opened]
                if len(pool) < 20:
                    continue
                gold = set(fixed[node["number"]])
                hits = search.search(
                    like=node["number"],
                    where=lambda e, opened=opened, ready=ready: (
                        ready.get(e.number, math.inf) < opened
                    ),
                )
                score: dict[str, float] = defaultdict(float)
                for place, hit in enumerate(hits):
                    for path in fixed[hit.entry.number]:
                        score[path] += 1 / (place + 1)
                history = sorted(score, key=lambda p: -score[p])
                fused = fuse(history, code[node["number"]])
                for n in (5, 10):
                    rows[f"{arm} | past fixes | top {n}"].append(
                        len(gold & set(history[:n])) / len(gold)
                    )
                    rows[f"{arm} | past fixes + code | top {n}"].append(
                        len(gold & set(fused[:n])) / len(gold)
                    )
                    if arm == "words":
                        rows[f"code BM25 | top {n}"].append(
                            len(gold & set(code[node["number"]][:n])) / len(gold)
                        )
        print(f"\n{repo}")
        for key in sorted(rows):
            values = rows[key]
            print(f"  {key:44s} {sum(values) / len(values):.3f}  (n={len(values)})")
        for key in [k for k in rows if "+ code" in k]:
            n = key.rsplit(" ", 1)[1]
            diffs = [
                a - b
                for a, b in zip(rows[key], rows[f"code BM25 | top {n}"], strict=True)
            ]
            low, high = bootstrap(diffs)
            mean = sum(diffs) / len(diffs)
            print(f"  {key} - code: {mean:+.3f} [{low:+.3f}, {high:+.3f}]")
    return 0


# ------------------------------------------------------------------ judge ---


def judge_queries(
    data: Path, repos: list[str], embed_model: str | None, by_words: bool = False
) -> list:
    """Duplicates with a named original, then as many unmarked completed issues.

    Each query carries the top earlier issues by words and meaning; with
    ``by_words``, also the top ones by words alone. The sample is the same.
    """

    embedder = load_embedder(embed_model)
    if embedder is None:
        raise SystemExit(
            "the judge reads search by words and meaning: install sentence-transformers"
        )
    rng = random.Random(20261207)
    queries = []
    for repo in repos:
        catalog = catalog_for(data, repo, load_nodes(data, repo))
        entries = catalog.entries()
        search = ThreadSearch(catalog, embedder)
        words = ThreadSearch(catalog)
        marks = json.loads((data / f"{name_of(repo)}.dups.json").read_text())
        originals = {}
        for mark in marks.values():
            target = original(mark)
            if target in entries and mark["number"] in entries:
                originals[mark["number"]] = target
        pairs = [
            (n, t)
            for n, t in originals.items()
            if entries[t].created_at < entries[n].created_at
        ]
        marked = set(originals) | set(originals.values())
        pool = [
            e.number
            for e in entries.values()
            if e.state_reason == "completed"
            and e.created_at >= "2024-01-01"
            and e.number not in marked
            and len(e.text) > 80
        ]
        rng.shuffle(pool)
        for number, target in pairs + [(n, None) for n in pool[: len(pairs)]]:
            hits = search.search(
                like=number, before=entries[number].created_at, limit=CANDIDATES
            )
            siblings = {
                n
                for n, t in originals.items()
                if target and t == target and n != number
            }
            if target in originals:
                siblings.add(originals[target])
            query = {
                "repo": repo,
                "issue": entries[number],
                "original": target,
                "also_right": siblings,
                "candidates": [hit.entry for hit in hits],
            }
            if by_words:
                query["by_words"] = [
                    hit.entry
                    for hit in words.search(
                        like=number, before=entries[number].created_at, limit=CANDIDATES
                    )
                ]
            queries.append(query)
        print(f"{repo}: {len(pairs)} duplicates, as many unmarked", file=sys.stderr)
    return queries


def _verdict(query: dict, model: str, answers: Path | None) -> dict:
    """The judge's verdict on one query, read from ``answers`` when kept there."""

    import hashlib

    if is_jev(model):
        # Everything sent is part of what Jev was asked: the question's
        # wording, and the order of the earlier issues, which sorted keys lose.
        state, questions = jev_question(
            query["repo"], query["issue"], query["candidates"]
        )
        asked = json.dumps(
            {
                "state": state,
                "order": [entry.number for entry in query["candidates"]],
                "questions": {
                    name: question.model_dump(exclude_none=True)
                    for name, question in questions.items()
                },
            },
            sort_keys=True,
        )
    else:
        asked = render_prompt(query["repo"], query["issue"], query["candidates"])
    digest = hashlib.sha256(asked.encode()).hexdigest()[:16]
    path = None
    if answers is not None:
        slug = re.sub(r"[^\w.-]+", "_", model)
        path = answers / slug / f"{name_of(query['repo'])}-{query['issue'].number}.json"
        if path.exists():
            kept = json.loads(path.read_text())
            if kept.get("asked") == digest:
                verdict = kept["verdict"]
                if verdict.get("probability") is not None:
                    # Score a kept Jev verdict with today's bands.
                    verdict["confidence"] = jev_confidence(verdict["probability"])
                return verdict
    verdict = judge_duplicate(
        query["repo"], query["issue"], query["candidates"], model=model
    ).to_json()
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"asked": digest, "verdict": verdict}))
    return verdict


def _is_right(query: dict, pick: int | None) -> bool:
    """The judge named the marked original, or another duplicate of it."""

    target = query["original"]
    return (
        target is not None
        and pick is not None
        and (pick == target or pick in query["also_right"])
    )


# Floors for the probability Jev gives its pick, to set JEV_BANDS from.
SWEEP = tuple(round(0.3 + 0.05 * step, 2) for step in range(14))


def judge(args: argparse.Namespace) -> int:
    from concurrent.futures import ThreadPoolExecutor

    queries = judge_queries(
        Path(args.data), args.repos, args.embed_model, args.against_words
    )
    answers = Path(args.answers) if args.answers else None
    with ThreadPoolExecutor(args.workers) as pool:
        verdicts = list(pool.map(lambda q: _verdict(q, args.model, answers), queries))
        others = (
            list(pool.map(lambda q: _verdict(q, args.against, answers), queries))
            if args.against
            else None
        )
        # Kept apart: the same issue, shown other candidates, is another question.
        by_words = [{**q, "candidates": q.get("by_words", [])} for q in queries]
        apart = answers / "words-only" if answers else None
        word_verdicts = (
            list(pool.map(lambda q: _verdict(q, args.model, apart), by_words))
            if args.against_words
            else None
        )
    rows = []
    for query, verdict in zip(queries, verdicts, strict=True):
        target, pick = query["original"], verdict["original"]
        ranked = [entry.number for entry in query["candidates"]]
        rows.append(
            {
                "marked": target is not None,
                "pick": pick,
                "confidence": verdict["confidence"],
                "probability": verdict.get("probability"),
                "right": _is_right(query, pick),
                "in_top": target in ranked,
                "first": ranked[:1] == [target] if target else False,
                "cost": verdict.get("cost_usd"),
            }
        )
    dups = [r for r in rows if r["marked"]]
    unmarked = [r for r in rows if not r["marked"]]
    spent = [r["cost"] for r in rows if r["cost"] is not None]

    def share(part: int, whole: int) -> str:
        return f"{part}/{whole} = {part / whole:.0%}" if whole else "-"

    def claimed(claims: list[dict]) -> str:
        return (
            f"{len(claims):3d}: right {share(sum(r['right'] for r in claims), len(claims))}"
            f", on unmarked issues {share(sum(not r['marked'] for r in claims), len(unmarked))}"
        )

    print(f"judge {args.model}: {len(dups)} duplicates, {len(unmarked)} unmarked")
    if spent:
        print(
            f"  reported cost ${sum(spent):.2f} for {len(spent)} verdicts, "
            f"${sum(spent) / len(spent):.4f} each"
        )
    in_top = sum(r["in_top"] for r in dups)
    print(f"  original in search's top {CANDIDATES}: {share(in_top, len(dups))}")
    print(
        f"  search put it first:     {share(sum(r['first'] for r in dups), len(dups))}"
    )
    print(
        f"  judge names it:          {share(sum(r['right'] for r in dups), len(dups))}"
    )
    for levels in (("high",), ("high", "medium"), ("high", "medium", "low")):
        claims = [
            r for r in rows if r["pick"] is not None and r["confidence"] in levels
        ]
        print(f"  claims at {'/'.join(levels):18s} {claimed(claims)}")
    diffs = [float(r["right"]) - float(r["first"]) for r in dups]
    low, high = bootstrap(diffs)
    print(
        f"  judge minus search's first: {sum(diffs) / len(diffs):+.3f} "
        f"[{low:+.3f}, {high:+.3f}]"
    )
    scored = [r for r in rows if r["pick"] is not None and r["probability"] is not None]
    if scored:
        print("  claims by the probability of the pick:")
        for floor in SWEEP:
            claims = [r for r in scored if r["probability"] >= floor]
            print(f"    {floor:.2f} or more {claimed(claims)}")
    if others is not None:
        diffs = [
            float(_is_right(query, verdict["original"]))
            - float(_is_right(query, other["original"]))
            for query, verdict, other in zip(queries, verdicts, others, strict=True)
            if query["original"] is not None
        ]
        low, high = bootstrap(diffs)
        print(
            f"  names it, minus {args.against}: {sum(diffs) / len(diffs):+.3f} "
            f"[{low:+.3f}, {high:+.3f}]"
        )
    if word_verdicts is not None:
        pairs = [
            (query, verdict, other)
            for query, verdict, other in zip(
                by_words, verdicts, word_verdicts, strict=True
            )
            if query["original"] is not None
        ]
        found = sum(
            query["original"] in [entry.number for entry in query["candidates"]]
            for query, _, _ in pairs
        )
        named = sum(_is_right(query, other["original"]) for query, _, other in pairs)
        print(
            f"  by words alone, original in the top {CANDIDATES}: "
            f"{share(found, len(pairs))}, judge names it: {share(named, len(pairs))}"
        )
        diffs = [
            float(_is_right(query, verdict["original"]))
            - float(_is_right(query, other["original"]))
            for query, verdict, other in pairs
        ]
        low, high = bootstrap(diffs)
        print(
            f"  names it, minus by words alone: {sum(diffs) / len(diffs):+.3f} "
            f"[{low:+.3f}, {high:+.3f}]"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    fetching = commands.add_parser("fetch")
    fetching.add_argument("repo")
    fetching.add_argument("--data", required=True)
    fetching.set_defaults(handler=fetch)
    for name, handler in (("duplicates", duplicates), ("fixes", fixes)):
        command = commands.add_parser(name)
        command.add_argument("repos", nargs="+")
        command.add_argument("--data", required=True)
        command.add_argument("--words-only", action="store_true")
        command.add_argument("--embed-model")
        command.set_defaults(handler=handler)
        if name == "fixes":
            command.add_argument("--clones", required=True)
            command.add_argument("--since", default="2024-01-01")
    judging = commands.add_parser("judge")
    judging.add_argument("repos", nargs="+")
    judging.add_argument("--data", required=True)
    judging.add_argument("--model", required=True)
    judging.add_argument("--answers", help="directory that keeps each verdict")
    judging.add_argument("--workers", type=int, default=8)
    judging.add_argument("--embed-model")
    judging.add_argument(
        "--against", help="a second judge to compare on the same duplicates"
    )
    judging.add_argument(
        "--against-words",
        action="store_true",
        help="also judge the top ten by words alone, to compare",
    )
    judging.set_defaults(handler=judge)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
