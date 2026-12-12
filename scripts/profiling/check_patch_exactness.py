#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Is a patched graph the graph a fresh build gives?

For one commit of a repository: build the graph at its parent, patch it to the
commit, build fresh at the commit, and compare the facts the two graphs state
(``FactProjectionVerifier``) and, for a builder patch, their position indexes.
Prints one JSON line per commit.

    python scripts/profiling/check_patch_exactness.py REPO COMMIT [COMMIT ...] \\
        [--language python] [--patch builder|lsp] [--work DIR] [--show N]

Several commits are patched one after another onto the same graph, the first
from its parent and each later one from the commit before it, so a run also
shows whether patches stay exact as they accumulate; each commit is compared
with its own fresh build. ``builder`` rebuilds the changed files with the
graph's builder (Python with pyrefly). ``lsp`` uses the language-server
patcher. ``--show N`` prints up to N differing facts. The repository is checked
out at each commit in turn, so run it on a clone you can move.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _git(repo: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _build(repo: Path, output: Path, language: str):
    from codenib.ls_router import LSIndexer

    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True)
    indexer = LSIndexer(project_root=repo, output_dir=output, language=language)
    started = time.monotonic()
    graph = indexer.run_pipeline(
        output_file=str(output / "graph.pkl"),
        skip_level=None,
        reset_profiler=True,
        report_profile=False,
    )
    if graph is None:
        raise SystemExit(f"no {language} graph could be built in {repo}")
    return indexer, graph, time.monotonic() - started


def _compiler_refusal(repo: Path, base: str, target: str, stats: dict) -> str:
    """Why ``IndexCompiler`` would rebuild instead of keeping this patch."""

    from codenib.scip_interface.pyrefly_provider import PROJECT_CONFIGURATION_FILES

    changed = set(_git(repo, "diff", "--name-only", base, target).splitlines())
    if changed & PROJECT_CONFIGURATION_FILES:
        return "the project's configuration changed"
    if stats.get("dependents_skipped"):
        return "too many dependent files"
    if not stats.get("files_rebuilt"):
        return "no changed file to check"
    return ""


def _occurrences(graph) -> Counter:
    index = getattr(graph, "lsp_occurrence_index", None)
    if index is None:
        return Counter()
    return Counter(
        (
            o.file_path,
            o.start_line,
            o.start_character,
            o.end_line,
            o.end_character,
            o.symbol,
            o.symbol_roles,
        )
        for o in index.occurrences
    )


def _compare(patched, fresh, show: int) -> dict:
    from codenib.compiler.verification import FactProjectionVerifier, graph_facts

    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=patched, fresh=fresh
    )
    details = {"equal": result.verified, **result.details}
    patched_occurrences = _occurrences(patched)
    fresh_occurrences = _occurrences(fresh)
    if patched_occurrences or fresh_occurrences:
        details["occurrences_missing"] = sum(
            (fresh_occurrences - patched_occurrences).values()
        )
        details["occurrences_extra"] = sum(
            (patched_occurrences - fresh_occurrences).values()
        )
        details["equal"] = (
            details["equal"]
            and not details["occurrences_missing"]
            and not details["occurrences_extra"]
        )
    if show and not details["equal"]:
        patched_vertices, patched_edges = graph_facts(patched)
        fresh_vertices, fresh_edges = graph_facts(fresh)
        sample = {}
        for label, left, right in (
            ("vertices_missing", fresh_vertices, patched_vertices),
            ("vertices_extra", patched_vertices, fresh_vertices),
            ("edges_missing", fresh_edges, patched_edges),
            ("edges_extra", patched_edges, fresh_edges),
            ("occurrences_missing", fresh_occurrences, patched_occurrences),
            ("occurrences_extra", patched_occurrences, fresh_occurrences),
        ):
            facts = sorted(map(repr, (left - right).elements()))[:show]
            if facts:
                sample[label] = facts
        details["sample"] = sample
    return details


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path)
    parser.add_argument("commits", nargs="+")
    parser.add_argument("--language", default="python")
    parser.add_argument("--patch", choices=("builder", "lsp"), default="lsp")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--show", type=int, default=0)
    args = parser.parse_args()

    repo = args.repo.resolve()
    targets = [_git(repo, "rev-parse", commit) for commit in args.commits]
    base = _git(repo, "rev-parse", f"{targets[0]}~1")
    work = args.work or Path(tempfile.mkdtemp(prefix="codenib-patch-exactness-"))

    _git(repo, "checkout", "-q", "--detach", base)
    indexer, graph, base_seconds = _build(repo, work / "base", args.language)
    all_equal = True
    for target in targets:
        _git(repo, "checkout", "-q", "--detach", target)
        started = time.monotonic()
        stats: dict = {}
        if args.patch == "builder":
            from codenib.graph.incremental.builder_patch import (
                BuilderPatchUnavailable,
                rebuild_changed_files,
            )
            from codenib.graph.incremental.change_mgr import detect_changed_files
            from codenib.scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME

            changed = detect_changed_files(
                str(repo), base, target, extensions={".py", ".pyi"}
            )
            try:
                stats = rebuild_changed_files(
                    graph,
                    repo,
                    changed,
                    symbol_table=work / "base" / SYMBOL_TABLE_NAME,
                )
            except BuilderPatchUnavailable as exc:
                # The compiler rebuilds in full here; so does this run.
                stats = {"unavailable": str(exc)}
            stats["changed"] = {kind: len(paths) for kind, paths in changed.items()}
            refusal = _compiler_refusal(repo, base, target, stats)
            if refusal:
                # The compiler would rebuild in full; the patch is still
                # compared, to show what the refusal guards against.
                stats["compiler_rebuilds"] = refusal
        else:
            indexer.graph_patch(graph, base, target)
        patch_seconds = time.monotonic() - started
        _, fresh, fresh_seconds = _build(repo, work / "fresh", args.language)
        if "unavailable" in stats:
            details = {"equal": None}
        else:
            details = _compare(graph, fresh, args.show)
            if "compiler_rebuilds" not in stats:
                all_equal = all_equal and details["equal"]
        if "unavailable" in stats or "compiler_rebuilds" in stats:
            # The compiler publishes a fresh build here: the next commit is
            # patched onto that, as it would be.
            shutil.rmtree(work / "base")
            shutil.copytree(work / "fresh", work / "base")
            graph = fresh
        print(
            json.dumps(
                {
                    "commit": target,
                    "base": base,
                    "language": args.language,
                    "patch": args.patch,
                    **details,
                    "patch_stats": stats,
                    "patch_seconds": round(patch_seconds, 1),
                    "fresh_seconds": round(fresh_seconds, 1),
                    "base_seconds": round(base_seconds, 1),
                }
            ),
            flush=True,
        )
        base = target
    return 0 if all_equal else 1


if __name__ == "__main__":
    sys.exit(main())
