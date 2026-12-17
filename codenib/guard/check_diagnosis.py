# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Check a diagnosed implementation against the working tree's tests."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from .check_reduction import _repeat
from .compare import (
    changed_python_files,
    is_test_input,
    prepare_base,
    prepare_pair,
    python_digest,
)
from .impact import file_hunks
from .isolate import _variant
from .reduce import implementation_changes, overlay
from .snapshot import SnapshotError, resolve_commit
from .verify import _current_receipt, _current_targets, _run_probe, _snapshot


def _selected(report):
    """Require one repeated cumulative trial and the original two controls."""
    try:
        comparison = report["comparison"]
        diagnosis = report["diagnosis"]
        index = diagnosis["selected"]
        if type(index) is not int or index < 1:
            raise SnapshotError("No selected diagnosis. Run verify --diagnose again.")
        row = diagnosis["trials"][index - 1]
        current, base = diagnosis["controls"]
        first, repeat = row["runs"]
        focus = current["outcomes"]
        restored = row["restored"]
        remaining = row["remaining"]
        failures = sorted(t for t in focus if focus[t] != ["pass"])
        if (
            isinstance(focus, dict)
            and len(focus) == report["tests_run"]
            and isinstance(restored, list)
            and isinstance(remaining, list)
            and report["test_inputs"] == "base"
            and report["pytest_exit_code"] == current["exit_code"] == 1
            and base["exit_code"] == 0
            and current["python_sha256"] == comparison["current_python_sha256"]
            and base["python_sha256"] == comparison["base_python_sha256"]
            and base["outcomes"] == dict.fromkeys(focus, ["pass"])
            and first == repeat
            and first["exit_code"] == int(bool(remaining))
            and first["python_sha256"]
            not in (base["python_sha256"], current["python_sha256"])
            and diagnosis["status"]
            == row["status"]
            == ("partial" if remaining else "matched")
            and not row["lost"]
            and not row["moved"]
            and isinstance(row["files"], dict)
            and row["files"]
            and restored
            and set(restored).isdisjoint(remaining)
            and restored == diagnosis["restored"]
            and remaining == diagnosis["remaining"]
            and sorted(restored + remaining)
            == failures
            == sorted(report["failed_tests"])
            and first["outcomes"]
            == {t: ["pass"] if t in restored else v for t, v in focus.items()}
            and all(
                isinstance(row["witnesses"][t], list)
                and row["witnesses"][t]
                and set(row["witnesses"][t]) <= row["files"].keys()
                for t in restored
            )
        ):
            return row, focus, first["python_sha256"]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    raise SnapshotError("Expected a repeated, selected trial from verify --diagnose.")


def _reconstruct(base, current, diff, files):
    """Only local paths and complete, ordered Git hunks may affect a copy."""
    paths = implementation_changes(base, current)
    if not files.keys() <= paths:
        raise SnapshotError(
            "Diagnosis refers to an unchanged or unknown implementation."
        )
    available = {old: hs for old, new, hs in file_hunks(diff) if old == new}
    patches = {}
    for path, wanted in files.items():
        if wanted is None:
            continue
        hunks = available.get(path, [])
        if not isinstance(wanted, list) or not wanted:
            raise SnapshotError("Expected a nonempty list of Git hunks.")
        chosen = [h for h in hunks if asdict(h) in wanted]
        if [asdict(h) for h in chosen] != wanted:
            raise SnapshotError("Diagnosis hunks differ from the current diff.")
        data = _variant(base, current, path, chosen, hunks, allow_whole=True)
        if data is None:
            raise SnapshotError("Cannot reproduce the selected edits.")
        patches[path] = data
    overlay(base, current, (paths - files.keys()) | patches.keys())
    for path, data in patches.items():
        (base / path).write_bytes(data)
    return paths


def _check(result, repeat, focus, trial):
    state, before, calls = repeat("current")
    if state != "stable":
        return state
    result["tests_run"] = len(before)
    result["not_run"] = _current_receipt(calls, result["edited"], [])["not_run"]
    result["missing_focus"] = sorted(focus.keys() - before.keys())
    result["added_tests"] = sorted(before.keys() - focus.keys())
    if result["not_run"] or result["missing_focus"]:
        return "incomplete"
    if any(list(before[t]) != focus[t] for t in focus):
        return "changed_focus"
    if not result["added_tests"]:
        return "no_additional_tests"

    state, after, candidate = repeat("candidate", expected=calls)
    if state != "stable":
        return state
    result["recovered"] = sorted(
        t for t in before if before[t] != ("pass",) and after[t] == ("pass",)
    )
    result["lost"] = sorted(
        t for t in before if before[t] == ("pass",) and after[t] != ("pass",)
    )
    result["remaining"] = sorted(
        t for t in after if after[t] != ("pass",) and before[t] != ("pass",)
    )
    result["missing_execution"] = sorted(
        t
        for t in trial["restored"]
        if not any(
            t in candidate["file_tests"].get(p, ()) for p in trial["witnesses"][t]
        )
    )
    if result["lost"]:
        return "regression"
    if result["remaining"]:
        return "failed"
    if result["missing_execution"]:
        return "missing_execution"
    return "passed"


def check_diagnosis(
    repo: Path,
    report_path: Path,
    pytest_args: list[str],
    *,
    python: str = sys.executable,
    changed_tests: bool = False,
) -> dict:
    """Rebuild from local source and run only explicitly authorized test targets."""
    repo = repo.resolve()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    commit = report.get("base_commit") if isinstance(report, dict) else None
    if (
        not isinstance(commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit)
        or resolve_commit(repo, commit) != commit
    ):
        raise SnapshotError("Expected a diagnosis with a pinned base commit.")
    trial, focus, expected = _selected(report)
    digest, _, _, diff = _snapshot(repo, commit)
    if digest != report.get("snapshot_sha256"):
        raise SnapshotError(
            "Python changes differ from the diagnosis. Run verify again."
        )
    edited = []
    if changed_tests:
        selected, _, edited = _current_targets(repo, commit, None)
        pytest_args = [*pytest_args, *selected]
    if not pytest_args:
        raise SnapshotError("Select the original focus and additional tests after --.")

    with tempfile.TemporaryDirectory(prefix="codenib-diagnosis-") as tmp:
        scratch = Path(tmp).resolve()
        current, candidate = scratch / "current", scratch / "candidate"
        prepare_pair(repo, commit, current, candidate)
        # Bind the exact original controls and candidate using the original
        # tests. The actual replays below keep all current tests and config.
        pinned = None
        if any(is_test_input(p) for p in changed_python_files(repo, commit)):
            pinned = scratch / "pinned"
            prepare_base(repo, commit, pinned)
        comparison = report["comparison"]
        if (
            python_digest(current, tests_from=pinned)
            != comparison["current_python_sha256"]
            or python_digest(candidate, tests_from=pinned)
            != comparison["base_python_sha256"]
        ):
            raise SnapshotError("Python controls differ from the diagnosis.")
        paths = _reconstruct(candidate, current, diff, trial["files"])
        if python_digest(candidate, tests_from=pinned) != expected:
            raise SnapshotError("Selected Python inputs differ from the diagnosis.")
        if pinned is not None:
            shutil.rmtree(pinned)
        hashes = python_digest(current), python_digest(candidate)
        result = {
            "base_commit": commit,
            "snapshot_sha256": digest,
            "test_inputs": "current",
            "pytest_args": pytest_args,
            "edited": edited,
            "files": trial["files"],
            "selected": report["diagnosis"]["selected"],
            "diagnosis_sha256": expected,
            "current_sha256": hashes[0],
            "candidate_sha256": hashes[1],
            "runs": [],
        }

        def replay(root, index):
            return _run_probe(
                repo,
                root,
                scratch / f"probe-{index}",
                python,
                pytest_args,
                {},
                side="trial",
                counterpart=tuple(sorted(paths)),
            )

        def repeat(stage, **kwargs):
            seed = current if stage == "current" else candidate
            outcome = _repeat(
                result, scratch / "repo", seed, seed, replay, stage, **kwargs
            )
            if any(
                run["python_sha256"] != result[stage + "_sha256"]
                for run in result["runs"]
                if run["stage"] == stage
            ):
                raise SnapshotError("Python inputs changed while copying a trial.")
            return outcome

        if _snapshot(repo, commit)[0] != digest:
            raise SnapshotError("Changes moved before the diagnosis check.")
        result["status"] = _check(result, repeat, focus, trial)
        if (python_digest(current), python_digest(candidate)) != hashes or _snapshot(
            repo, commit
        )[0] != digest:
            raise SnapshotError(
                "Python inputs changed. Discarding the diagnosis check."
            )
        return result


def render_diagnosis_check(result: dict) -> str:
    lines = [
        f"Diagnosis trial {result['selected']} with current tests — "
        f"{result['status']}, {len(result['runs'])} pytest runs."
    ]
    if "tests_run" in result:
        lines.append(
            f"  {result['tests_run']} tests, {len(result['added_tests'])} additional."
        )
    for key in (
        "not_run",
        "missing_focus",
        "recovered",
        "lost",
        "remaining",
        "missing_execution",
    ):
        for test in result.get(key, ()):
            lines.append(f"  {key.replace('_',' ')} — {test}")
    for row in result["runs"]:
        for key in ("collection_errors", "fixture_errors", "not_run"):
            for test in row.get(key, ()):
                lines.append(f"  {row['stage']} {key.replace('_',' ')} — {test}")
    return "\n".join(lines)
