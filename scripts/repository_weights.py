# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Compile and query four revision-bound sparse views of a Python repository."""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import math
import os
import re
import subprocess
import tempfile
import time
import tokenize
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

VIEWS = ("text", "symbols", "history", "dependencies")
TOKEN = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
WINDOW = 24
SCHEMA = 1


def git(repo, *args, request=None):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", repo, *args],
        input=request,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def decode(raw):
    return raw.decode("utf-8", errors="surrogateescape")


def identifier(kind, *parts):
    payload = json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()
    return kind + ":" + hashlib.sha256(payload).hexdigest()


def file_id(path):
    return identifier("file", path)


def terms(text):
    return [word.lower() for word in TOKEN.findall(text)]


def tree(repo, revision):
    files = {}
    for entry in git(repo, "ls-tree", "-r", "-z", revision).split(b"\0"):
        if entry:
            header, raw_path = entry.split(b"\t", 1)
            mode, _, blob = header.split()
            if mode in (b"100644", b"100755") and raw_path.endswith(b".py"):
                files[decode(raw_path)] = blob.decode("ascii")
    return files


def blobs(repo, ids):
    ids = sorted(set(ids))
    if not ids:
        return
    request = "".join(oid + "\n" for oid in ids).encode("ascii")
    raw = git(repo, "cat-file", "--batch", request=request)
    with io.BytesIO(raw) as stream:
        for oid in ids:
            actual, kind, length = stream.readline().split()
            if actual.decode("ascii") != oid or kind != b"blob":
                raise ValueError("Git blob differs from the pinned tree")
            size = int(length)
            data = stream.read(size)
            if len(data) != size or stream.read(1) != b"\n":
                raise ValueError("Incomplete Git blob stream")
            yield oid, data


def source_lines(blob):
    try:
        encoding = tokenize.detect_encoding(io.BytesIO(blob).readline)[0]
        lines = blob.decode(encoding).split("\n")
    except (LookupError, SyntaxError, UnicodeError):
        return None
    if lines[-1:] == [""]:
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


@dataclass(frozen=True)
class Row:
    id: str
    columns: tuple[tuple[str, int], ...]
    files: tuple[str, ...]
    path: str | None = None
    blob: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    commit: str | None = None
    symbol: str | None = None
    target_path: str | None = None
    target_symbol: str | None = None
    touched_paths: tuple[str, ...] = ()

    @classmethod
    def from_record(cls, record):
        return cls(
            **{
                **record,
                "columns": tuple(
                    (column, value) for column, value in record["columns"]
                ),
                "files": tuple(record["files"]),
                "touched_paths": tuple(record["touched_paths"]),
            }
        )


def text_columns(text):
    return tuple(sorted(Counter(terms(text)).items()))


def module_name(path):
    path = path.removeprefix("src/")
    return path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


class PythonFacts(ast.NodeVisitor):
    def __init__(self, path, blob):
        self.path = path
        self.blob = blob
        self.scope = []
        self.symbols = []
        self.imports = []
        self.occurrences = Counter()

    def definition(self, node):
        name = ".".join([*self.scope, node.name])
        self.occurrences[name] += 1
        symbol = identifier("symbol", self.path, name, self.occurrences[name])
        self.symbols.append(
            Row(
                symbol,
                text_columns(self.path + " " + name),
                (file_id(self.path),),
                self.path,
                self.blob,
                node.lineno,
                node.end_lineno,
                symbol=name,
            )
        )
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = definition
    visit_AsyncFunctionDef = definition
    visit_ClassDef = definition

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.append((node.lineno, node.end_lineno, alias.name, ""))
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        package = module_name(self.path).split(".")
        if not self.path.endswith("/__init__.py"):
            package.pop()
        if node.level > len(package):
            return
        prefix = package[: len(package) - node.level + 1] if node.level else []
        module = ".".join(filter(None, [*prefix, node.module]))
        for alias in node.names:
            self.imports.append((node.lineno, node.end_lineno, module, alias.name))
        self.generic_visit(node)


def compile_file(path, oid, blob):
    lines = source_lines(blob)
    if lines is None:
        return {
            "blob": oid,
            "status": "undecodable",
            "text": [],
            "symbols": [],
            "imports": [],
        }
    text = []
    for offset in range(0, len(lines), WINDOW):
        contents = "\n".join(lines[offset : offset + WINDOW])
        start, end = offset + 1, min(offset + WINDOW, len(lines))
        text.append(
            asdict(
                Row(
                    identifier("text", path, start),
                    text_columns(path + " " + contents),
                    (file_id(path),),
                    path,
                    oid,
                    start,
                    end,
                )
            )
        )
    facts = PythonFacts(path, oid)
    status = "ok"
    try:
        facts.visit(ast.parse("\n".join(lines), filename=path))
    except (SyntaxError, ValueError):
        status = "syntax_error"
    return {
        "blob": oid,
        "status": status,
        "text": text,
        "symbols": [asdict(row) for row in facts.symbols],
        "imports": facts.imports,
    }


def dependency_rows(files, dirty, previous):
    modules = defaultdict(list)
    symbols = defaultdict(list)
    for path, facts in files.items():
        modules[module_name(path)].append(path)
        for row in facts["symbols"]:
            symbols[path, row["symbol"]].append(row["id"])
    for source, facts in files.items():
        if source not in dirty:
            yield from previous.get(source, ())
            continue
        occurrences = Counter()
        for start, end, module, name in facts["imports"]:
            submodule = modules.get(f"{module}.{name}") if name else None
            targets = submodule or modules.get(module, ())
            # Ambiguous module roots are recorded as unavailable by omitting an edge.
            if len(targets) != 1 or targets[0] == source:
                continue
            target = targets[0]
            matches = symbols[target, name] if name and not submodule else ()
            target_symbol = matches[0] if len(matches) == 1 else None
            key = source, module, name
            occurrences[key] += 1
            columns = {file_id(source): -1, file_id(target): 1}
            yield asdict(
                Row(
                    identifier("dependency", *key, occurrences[key]),
                    tuple(sorted(columns.items())),
                    (file_id(source), file_id(target)),
                    source,
                    facts["blob"],
                    start,
                    end,
                    target_path=target,
                    target_symbol=target_symbol,
                )
            )


def history_rows(repo, revision, previous, limit):
    options = (f"--max-count={limit}",) if limit is not None else ()
    commits = (
        git(repo, "rev-list", "--no-merges", *options, revision).decode().splitlines()
    )
    old = {row["commit"]: row for row in previous}
    for commit in commits:
        if commit in old:
            yield old[commit]
            continue
        raw = git(
            repo,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--no-renames",
            "-r",
            "--name-only",
            "-z",
            commit,
        )
        touched_paths = tuple(
            sorted({decode(path) for path in raw.split(b"\0") if path.endswith(b".py")})
        )
        touched = tuple(sorted(file_id(path) for path in touched_paths))
        if touched:
            yield asdict(
                Row(
                    identifier("history", commit),
                    tuple((key, 1) for key in touched),
                    touched,
                    commit=commit,
                    touched_paths=touched_paths,
                )
            )


def compile_snapshot(repo, revision, previous=None, history_limit=None):
    revision = (
        git(repo, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
    )
    current = tree(repo, revision)
    prior = previous["files"] if previous else {}
    if previous:
        previous_tree = tree(repo, previous["revision"])
        if previous_tree != {path: facts["blob"] for path, facts in prior.items()}:
            raise ValueError("Previous artifact does not match its Git tree")
    changed = {
        path for path, oid in current.items() if prior.get(path, {}).get("blob") != oid
    }
    changed_blobs = dict(blobs(repo, (current[path] for path in changed)))
    files = {
        path: (
            compile_file(path, oid, changed_blobs[oid])
            if path in changed
            else prior[path]
        )
        for path, oid in sorted(current.items())
    }
    old_history = previous["views"]["history"] if previous else []
    history = list(history_rows(repo, revision, old_history, history_limit))
    removed = prior.keys() - current.keys()
    changed_modules = {module_name(path) for path in changed | removed}
    dirty_dependencies = changed | {
        path
        for path, facts in files.items()
        if any(
            module in changed_modules or f"{module}.{name}" in changed_modules
            for _, _, module, name in facts["imports"]
        )
    }
    old_dependencies = defaultdict(list)
    if previous:
        for record in previous["views"]["dependencies"]:
            old_dependencies[record["path"]].append(record)
    dependencies = list(dependency_rows(files, dirty_dependencies, old_dependencies))
    views = {
        "text": [row for facts in files.values() for row in facts["text"]],
        "symbols": [row for facts in files.values() for row in facts["symbols"]],
        "history": history,
        "dependencies": dependencies,
    }
    old_views = previous["views"] if previous else {view: [] for view in VIEWS}
    changes = {}
    for view, records in views.items():
        old = {row["id"]: Row.from_record(row) for row in old_views[view]}
        new = {row["id"]: Row.from_record(row) for row in records}
        changes[view] = {
            "added": sorted(new.keys() - old.keys()),
            "removed": sorted(old.keys() - new.keys()),
            "replaced": sorted(
                key for key in old.keys() & new.keys() if old[key] != new[key]
            ),
            "retained": sum(old.get(key) == row for key, row in new.items()),
        }
    result = {
        "schema": SCHEMA,
        "revision": revision,
        "history_limit": history_limit,
        "files": files,
        "views": views,
    }
    return result, {
        "recompiled_files": sorted(changed),
        "relinked_files": sorted(dirty_dependencies),
        "removed_files": sorted(prior.keys() - current.keys()),
        "views": changes,
    }


def matrix(snapshot, view):
    rows = [Row.from_record(row) for row in snapshot["views"][view]]
    historical = {
        path for row in snapshot["views"]["history"] for path in row["touched_paths"]
    }
    files = dict(
        sorted((file_id(path), path) for path in snapshot["files"].keys() | historical)
    )
    file_axis = list(files)
    file_indexes = {key: index for index, key in enumerate(file_axis)}
    if view in ("history", "dependencies"):
        columns = file_axis
    else:
        columns = sorted({column for row in rows for column, _ in row.columns})
    ids = {column: index for index, column in enumerate(columns)}
    indptr, indices, data = [0], [], []
    membership_indptr, membership_indices = [0], []
    for row in rows:
        for column, value in row.columns:
            indices.append(ids[column])
            data.append(value)
        indptr.append(len(indices))
        membership_indices.extend(sorted(file_indexes[key] for key in row.files))
        membership_indptr.append(len(membership_indices))
    return {
        "revision": snapshot["revision"],
        "view": view,
        "shape": [len(rows), len(columns)],
        "columns": columns,
        "files": files,
        "file_axis": file_axis,
        "indptr": indptr,
        "indices": indices,
        "data": data,
        "row_files": {"indptr": membership_indptr, "indices": membership_indices},
        "rows": [
            {key: value for key, value in asdict(row).items() if key != "columns"}
            for row in rows
        ],
    }


def lexical_ranking(rows, query):
    idf = Counter(
        column for row in rows for column, _ in row.columns if column in query
    )
    for row in rows:
        score = sum(
            (1 + math.log(value)) * math.log1p(len(rows) / idf[column])
            for column, value in row.columns
            if column in query
        )
        if score:
            yield row, score


def graph_ranking(rows, live, seeds, view):
    for row in rows:
        memberships = set(row.files) & live
        if view == "dependencies":
            origin, target = row.files
            if origin in seeds and target in live:
                yield row, target, seeds[origin]
            if target in seeds and origin in live:
                yield row, origin, seeds[target]
        elif memberships:
            score = sum(seeds.get(key, 0) for key in memberships) / len(row.files)
            if score:
                for key in memberships:
                    if key not in seeds:
                        yield row, key, score


def query_snapshot(
    snapshot, query, seed_paths=(), limit=10, seed_limit=5, exclude_paths=()
):
    paths = {file_id(path): path for path in snapshot["files"]}
    live = set(paths)
    unknown = set(seed_paths) - snapshot["files"].keys()
    if unknown:
        raise ValueError("Unknown seed paths: " + ", ".join(sorted(unknown)))
    query_terms = set(terms(query))
    ranks = {}
    for view in ("text", "symbols"):
        rows = [Row.from_record(row) for row in snapshot["views"][view]]
        hits = sorted(
            lexical_ranking(rows, query_terms), key=lambda hit: (-hit[1], hit[0].id)
        )
        ranks[view] = best_per_file((row, row.files[0], score) for row, score in hits)
    scores = Counter()
    for view in ("text", "symbols"):
        for index, (_, key, _) in enumerate(ranks[view][:seed_limit], start=1):
            scores[key] += 1 / index
    seeds = {file_id(path): 1.0 for path in seed_paths}
    if not seeds:
        seeds.update(scores.most_common(seed_limit))
    for view in ("history", "dependencies"):
        rows = [Row.from_record(row) for row in snapshot["views"][view]]
        hits = graph_ranking(rows, live, seeds, view)
        ranks[view] = best_per_file(
            sorted(hits, key=lambda hit: (-hit[2], hit[1], hit[0].id))
        )

    excluded = {file_id(path) for path in exclude_paths}
    fused, evidence = Counter(), defaultdict(dict)
    by_view = {}
    for view, hits in ranks.items():
        hits = [hit for hit in hits if hit[1] not in excluded]
        for position, (row, key, _) in enumerate(hits, start=1):
            fused[key] += 1 / (60 + position)
            evidence[key][view] = row.id
        by_view[view] = [
            {"path": paths[key], "score": score, "row_id": row.id}
            for row, key, score in hits[:limit]
        ]
    ordered = sorted(fused, key=lambda key: (-fused[key], paths[key]))[:limit]
    lookup = {
        record["id"]: record
        for records in snapshot["views"].values()
        for record in records
    }
    ranking = []
    for key in ordered:
        result = {"path": paths[key], "score": fused[key], "evidence": evidence[key]}
        locations = []
        for row_id in evidence[key].values():
            record = lookup[row_id]
            if record["path"] != paths[key] and record["target_symbol"]:
                record = lookup[record["target_symbol"]]
            if record["path"] == paths[key] and record["start_line"] is not None:
                locations.append(
                    {
                        "row_id": record["id"],
                        "blob": record["blob"],
                        "start_line": record["start_line"],
                        "end_line": record["end_line"],
                    }
                )
        result["locations"] = locations
        ranking.append(result)
    return {
        "revision": snapshot["revision"],
        "seeds": [paths[key] for key in seeds],
        "views": by_view,
        "ranking": ranking,
    }


def best_per_file(hits):
    by_file = {}
    for row, key, score in hits:
        by_file.setdefault(key, (row, key, score))
    return list(by_file.values())


def read_row(repo, snapshot, row_id):
    record = next(
        (
            row
            for view in VIEWS
            for row in snapshot["views"][view]
            if row["id"] == row_id
        ),
        None,
    )
    if record is None or record["path"] is None or record["start_line"] is None:
        raise ValueError("The row has no source anchor in this snapshot")
    row = Row.from_record(record)
    try:
        pinned_blob = (
            git(repo, "rev-parse", "--verify", f'{snapshot["revision"]}:{row.path}')
            .decode()
            .strip()
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError("Source anchor does not match the pinned commit") from exc
    if pinned_blob != row.blob:
        raise ValueError("Source anchor does not match the pinned commit")
    _, data = next(blobs(repo, [row.blob]))
    lines = source_lines(data)
    if lines is None or not 1 <= row.start_line <= row.end_line <= len(lines):
        raise ValueError("Source bounds do not match the pinned blob")
    return {
        "revision": snapshot["revision"],
        "path": row.path,
        "blob": row.blob,
        "start_line": row.start_line,
        "end_line": row.end_line,
        "source": "\n".join(lines[row.start_line - 1 : row.end_line]),
    }


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        snapshot = json.load(stream)
    if snapshot["schema"] != SCHEMA:
        raise ValueError("Unsupported Repository as Weights artifact")
    return snapshot


def save(path, snapshot):
    # Publish a complete new artifact without overwriting an existing revision.
    with tempfile.NamedTemporaryFile(dir=path.parent) as destination:
        with gzip.GzipFile(filename="", fileobj=destination, mode="wb", mtime=0) as raw:
            raw.write(
                json.dumps(snapshot, separators=(",", ":"), sort_keys=True).encode()
            )
        destination.flush()
        os.link(destination.name, path)


def audit_updates(repo, revision, count, history_limit):
    pinned = git(repo, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
    commits = git(
        repo, "rev-list", "--first-parent", f"--max-count={count + 1}", pinned
    )
    commits = list(reversed(commits.decode().splitlines()))
    if len(commits) < 2:
        raise ValueError("Update audit needs at least two revisions")
    previous, _ = compile_snapshot(repo, commits[0], history_limit=history_limit)
    outcomes = []
    for commit in commits[1:]:
        started = time.perf_counter()
        incremental, receipt = compile_snapshot(repo, commit, previous, history_limit)
        incremental_seconds = time.perf_counter() - started
        started = time.perf_counter()
        cold, _ = compile_snapshot(repo, commit, history_limit=history_limit)
        cold_seconds = time.perf_counter() - started
        equal = incremental == cold
        outcomes.append(
            {
                "parent": previous["revision"],
                "revision": commit,
                "matches_cold": equal,
                "recompiled_files": len(receipt["recompiled_files"]),
                "relinked_files": len(receipt["relinked_files"]),
                "files": len(cold["files"]),
                "incremental_seconds": incremental_seconds,
                "cold_seconds": cold_seconds,
            }
        )
        previous = incremental
    return {
        "revision": pinned,
        "history_limit": history_limit,
        "updates": len(outcomes),
        "matches_cold": sum(row["matches_cold"] for row in outcomes),
        "outcomes": outcomes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("repo", type=Path)
    build.add_argument("revision")
    build.add_argument("output", type=Path)
    build.add_argument("--previous", type=Path)
    build.add_argument("--history-limit", type=int)
    build.add_argument("--row-delta", action="store_true")
    export = commands.add_parser("matrix")
    export.add_argument("artifact", type=Path)
    export.add_argument("view", choices=VIEWS)
    query = commands.add_parser("query")
    query.add_argument("artifact", type=Path)
    query.add_argument("text")
    query.add_argument("--seed-path", action="append", default=[])
    query.add_argument("--exclude-path", action="append", default=[])
    query.add_argument("--limit", type=int, default=10)
    read = commands.add_parser("read")
    read.add_argument("repo", type=Path)
    read.add_argument("artifact", type=Path)
    read.add_argument("row_id")
    audit = commands.add_parser("audit")
    audit.add_argument("repo", type=Path)
    audit.add_argument("revision")
    audit.add_argument("--commits", type=int, default=81)
    audit.add_argument("--history-limit", type=int, default=64)
    args = parser.parse_args()
    if args.command == "build":
        if args.history_limit is not None and args.history_limit < 1:
            parser.error("--history-limit must be positive")
        previous = load(args.previous) if args.previous else None
        history_limit = args.history_limit
        if history_limit is None and previous:
            history_limit = previous["history_limit"]
        snapshot, result = compile_snapshot(
            args.repo, args.revision, previous, history_limit
        )
        save(args.output, snapshot)
        result["revision"] = snapshot["revision"]
        if not args.row_delta:
            result["views"] = {
                view: {
                    key: len(value) if isinstance(value, list) else value
                    for key, value in counts.items()
                }
                for view, counts in result["views"].items()
            }
    elif args.command == "matrix":
        result = matrix(load(args.artifact), args.view)
    elif args.command == "query":
        if args.limit < 1:
            parser.error("--limit must be positive")
        result = query_snapshot(
            load(args.artifact),
            args.text,
            args.seed_path,
            args.limit,
            exclude_paths=args.exclude_path,
        )
    elif args.command == "audit":
        if min(args.commits, args.history_limit) < 1:
            parser.error("Audit limits must be positive")
        result = audit_updates(
            args.repo, args.revision, args.commits, args.history_limit
        )
    else:
        result = read_row(args.repo, load(args.artifact), args.row_id)
    print(json.dumps(result, indent=2))
    if args.command == "audit" and result["matches_cold"] != result["updates"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
