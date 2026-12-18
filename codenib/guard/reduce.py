# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Search for a smaller set of Python edits with the full patch's test outcomes."""

from __future__ import annotations

import shutil
from collections import defaultdict
from pathlib import Path

from .compare import is_test_input


def implementation_changes(base: Path, current: Path) -> frozenset[str]:
    """Use the actual paired copies, including new files and both ends of moves."""
    names = {
        path.relative_to(seed).as_posix()
        for seed in (base, current)
        for path in seed.rglob("*.py")
    }
    changed = set()
    for name in names:
        if is_test_input(name):
            continue
        old, new = base / name, current / name
        if (
            not old.exists()
            or not new.exists()
            or old.stat().st_mode != new.stat().st_mode
            or old.read_bytes() != new.read_bytes()
        ):
            changed.add(name)
    return frozenset(changed)


def overlay(root: Path, current: Path, kept: frozenset[str]) -> None:
    """Apply only names derived from the two verified, regular Python trees."""
    for name in kept:
        source, dest = current / name, root / name
        if source.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
        else:
            dest.unlink()


def _sibling_groups(kept):
    # Try siblings together, so that a module and its new imports can go
    # away in one trial. Never infer an outcome from an import failure.
    siblings = defaultdict(set)
    for name in kept:
        siblings[Path(name).parent].add(name)
    for directory, group in sorted(
        siblings.items(), key=lambda pair: (-len(pair[1]), min(pair[1]))
    ):
        if 1 < len(group) < len(kept):
            yield directory.as_posix(), group


def _removals(kept, priority):
    for _, group in _sibling_groups(kept):
        yield group
    for name in sorted(kept, key=lambda f: (priority[f], f)):
        yield {name}


def reduce_patch(report, files, changed, current, base, now, old, replay):
    """A budget counts distinct proper subsets. Recheck after each successful cut.

    A negative trial from an earlier, larger set cannot establish what
    happens if we remove the same file from the final subset.
    """
    report["tests"] = sorted(changed)
    priority = {}
    for path in files:
        priority[path] = sum(
            bool(changed.intersection(hits))
            for run in (current, base)
            for hits in run["hunk_tests"].get(path, {}).values()
        )
    reached = frozenset(
        path
        for path in files
        if any(
            changed.intersection(run["file_tests"].get(path, ()))
            for run in (current, base)
        )
    )
    report["reached"] = sorted(reached)
    cache = {files: "matches_current", frozenset(): "matches_base"}

    def try_subset(subset):
        if subset in cache:
            return cache[subset]
        if len(report["trials"]) >= report["limit"]:
            return "untried"
        trial = {"kept": sorted(subset), "runs": []}
        report["trials"].append(trial)
        outcome, calls = replay(subset, trial["runs"])
        if outcome is None:
            status = "invalid_run"
        elif outcome not in (now, old):
            status = "different_outcome"
        else:
            repeat, again = replay(subset, trial["runs"])
            first, second = trial["runs"]
            if (
                repeat != outcome
                or again["file_tests"] != calls["file_tests"]
                or first["python_sha256"] != second["python_sha256"]
            ):
                status = "unstable_variant"
            else:
                status = "matches_current" if outcome == now else "matches_base"
        trial["status"] = cache[subset] = status
        return status

    kept = files
    if reached and try_subset(reached) == "matches_current":
        kept = reached
    exhausted = False
    while len(kept) > 1:
        for removal in _removals(kept, priority):
            subset = kept - removal
            verdict = try_subset(subset)
            if verdict == "untried":
                exhausted = True
                break
            if verdict == "matches_current":
                kept = subset
                break
        else:
            break
        if exhausted:
            break

    return {
        **report,
        "status": "reduced" if kept != files else "not_reduced",
        "budget_exhausted": exhausted,
        "kept": sorted(kept),
        "removed": sorted(files - kept),
        "without_siblings": {
            directory: cache.get(kept - group, "untried")
            for directory, group in _sibling_groups(kept)
        },
        "without_file": {
            name: cache.get(kept - {name}, "untried") for name in sorted(kept)
        },
    }
