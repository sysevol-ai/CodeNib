#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Measure `codenib threads search` on links maintainers already made.

    benchmark_threads_search.py fetch OWNER/REPO --data D
    benchmark_threads_search.py duplicates --data D OWNER/REPO...
    benchmark_threads_search.py fixes --data D --clones C OWNER/REPO...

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
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
