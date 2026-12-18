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
from itertools import count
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
from .observations import valid_node
from .patch import build_patch, destination, publish
from .reduce import implementation_changes, overlay
from .refine import edits, proposals, trace_lines
from .snapshot import SnapshotError, resolve_commit
from .supplemental import added_hits, align_tests, check_hits
from .verify import (
    _current_receipt,
    _current_targets,
    _edited_tests,
    _run_probe,
    _snapshot,
)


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


def _check(result, repeat, focus, trial, refine):
    state, before, calls = repeat("current")
    if state != "stable":
        return state
    result["tests_run"] = len(before)
    result["not_run"] = _current_receipt(
        calls, result["edited"], result.get("add_tests", ())
    )["not_run"]
    result["missing_focus"] = sorted(focus.keys() - before.keys())
    result["added_tests"] = sorted(before.keys() - focus.keys())
    if result["not_run"] or result["missing_focus"]:
        return "incomplete"
    if any(list(before[t]) != focus[t] for t in focus):
        # An insertion can change the location of a failure in a test
        # module. Equal exception types do not establish equal behavior.
        moved = {}
        for test, original in focus.items():
            current = list(before[test])
            if (
                current[0] in ("assertion", "exception")
                and current != original
                and current[:-1] == original[:-1]
                and type(original[-1]) is int
            ):
                moved[test] = {"diagnosis": original[-1], "current": current[-1]}
        if moved:
            result["failure_lines"] = moved
        return "changed_focus"
    if not result["added_tests"]:
        return "no_additional_tests"

    state, after, candidate = repeat("candidate", expected=calls)
    if state != "stable":
        return state
    witnesses = {t: trial["witnesses"][t] for t in trial["restored"]}
    status = _verdict(result, before, after, candidate, witnesses)
    if status == "regression" and refine:
        refine(before, calls, candidate)
    return status


def _verdict(result, before, after, candidate, witnesses):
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
        for t in witnesses
        if not any(t in candidate["file_tests"].get(p, ()) for p in witnesses[t])
    )
    if result["lost"]:
        return "regression"
    if result["remaining"]:
        return "failed"
    if result["missing_execution"]:
        return "missing_execution"
    return "passed"


def _refine(result, trial, parts, before, calls, candidate, rerun, current):
    search = result["refinement"]
    search["status"] = "no_match"
    options = proposals(
        parts,
        result["files"],
        calls,
        candidate,
        result["recovered"],
        result["lost"],
        current,
    )
    seen = {result["current_sha256"], result["candidate_sha256"]}
    for reason, files in options:
        if len(search["trials"]) >= search["limit"]:
            search["budget_reached"] = True
            break
        row = {"reason": reason, "files": files, "runs": []}
        outcome = rerun(row, calls, seen)
        if outcome is None:
            continue
        state, after, run = outcome
        search["trials"].append(row)
        search["extra_runs"] += len(row["runs"])
        row["status"] = state
        if state == "unstable":
            search["status"] = state
            break
        if state != "stable":
            continue
        # A restored test must still execute a surviving witness. A feature
        # test must not pass by bypassing every affected file it used to call.
        witnesses = {
            t: set(trial["witnesses"][t]).intersection(files) for t in trial["restored"]
        }
        for test in result["lost"]:
            paths = [
                p for p in result["files"] if test in calls["file_tests"].get(p, ())
            ]
            if paths:
                witnesses[test] = paths
        row["status"] = _verdict(row, before, after, run, witnesses)
        if row["status"] == "passed":
            search.update(status="passed", selected=len(search["trials"]))
            break


def _supplemental_files(repo, commit, tests):
    """Permit new acceptance tests without replacing the original observations."""
    if not all(valid_node(t) for t in tests) or len(set(tests)) != len(tests):
        raise SnapshotError("Use distinct relative file.py::test IDs with --add-test.")
    paths = {t.partition("::")[0] for t in tests}
    if not paths.issubset(_edited_tests(repo, commit)):
        raise SnapshotError("--add-test requires a new or edited pytest file.")
    return sorted(paths)


def check_diagnosis(
    repo: Path,
    report_path: Path,
    pytest_args: list[str],
    *,
    python: str = sys.executable,
    changed_tests: bool = False,
    add_tests: tuple[str, ...] = (),
    refine: int | None = None,
    write_patch: Path | None = None,
) -> dict:
    """Rebuild from local source and run only explicitly authorized test targets."""
    if refine is not None and (type(refine) is not int or refine < 1):
        raise SnapshotError("--refine needs a positive trial limit.")
    repo = repo.resolve()
    output = destination(repo, write_patch) if write_patch is not None else None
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
    original = digest
    edited = []
    if add_tests:
        if changed_tests:
            raise SnapshotError("Use --add-test separately from --changed-tests.")
        edited = _supplemental_files(repo, commit, add_tests)
        # Only the original report comparison omits these files. The full
        # snapshot and both replay digests bind the new tests during the run.
        original = _snapshot(repo, commit, omit_tests=tuple(edited))[0]
        pytest_args = [*pytest_args, *add_tests]
    if original != report.get("snapshot_sha256"):
        raise SnapshotError(
            "Python changes differ from the diagnosis. Run verify again."
        )
    if changed_tests:
        selected, _, edited = _current_targets(repo, commit, None)
        pytest_args = [*pytest_args, *selected]
    if not pytest_args:
        raise SnapshotError("Select the original focus and additional tests after --.")

    with tempfile.TemporaryDirectory(prefix="codenib-diagnosis-") as tmp:
        scratch = Path(tmp).resolve()
        current, candidate = scratch / "current", scratch / "candidate"
        previous = scratch / "base" if refine else candidate
        prepare_pair(repo, commit, current, previous)
        if refine:
            base_hash = python_digest(previous)
            shutil.copytree(previous, candidate, symlinks=True)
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
        aligned, additions = align_tests(pinned, current, diff, focus, add_tests)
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

        if add_tests:
            result.update(add_tests=list(add_tests), diagnosis_snapshot_sha256=original)

        if aligned:
            result["aligned_failures"] = aligned
            focus = dict(focus)
            for test, site in aligned.items():
                focus[test] = [*focus[test][:-1], site["current"]]
        added_lines = {}
        for node, positions in additions.items():
            added_lines.setdefault(node.partition("::")[0], set()).update(positions)

        parts = list(edits(diff, trial["files"])) if refine else []
        if refine:
            result["refinement"] = dict(
                limit=refine,
                status="not_run",
                selected=None,
                trials=[],
                extra_runs=0,
                budget_reached=False,
            )
        indices = count()

        def pair(record, seed, stage, **kwargs):
            lines = trace_lines(parts, stage) if parts and stage != "refined" else {}

            lines.update({path: sorted(ids) for path, ids in added_lines.items()})
            observed = []

            def replay(root, _index):
                code, data = _run_probe(
                    repo,
                    root,
                    scratch / f"probe-{next(indices)}",
                    python,
                    pytest_args,
                    lines,
                    side="trial",
                    counterpart=tuple(sorted(paths | added_lines.keys())),
                )
                if additions:
                    observed.append(added_hits(data["run"], additions))
                return code, data

            outcome = _repeat(
                record, scratch / "repo", seed, seed, replay, stage, **kwargs
            )
            expected = (
                record["python_sha256"]
                if stage == "refined"
                else record[stage + "_sha256"]
            )
            if any(
                run["python_sha256"] != expected
                for run in record["runs"]
                if run["stage"] == stage
            ):
                raise SnapshotError("Python inputs changed while copying a trial.")
            if additions:
                baseline = {} if stage == "current" else result["runs"][0]["added_hits"]
                return check_hits(record, outcome, observed, baseline)
            return outcome

        def repeat(stage, **kwargs):
            seed = current if stage == "current" else candidate
            return pair(result, seed, stage, **kwargs)

        def rerun(row, calls, seen):
            with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                seed = Path(tmp) / "subset"
                shutil.copytree(previous, seed, symlinks=True)
                if python_digest(seed) != base_hash:
                    raise SnapshotError("Base inputs changed during refinement.")
                _reconstruct(seed, current, diff, row["files"])
                digest = python_digest(seed)
                if digest in seen:
                    return None
                seen.add(digest)
                row["python_sha256"] = digest
                return pair(row, seed, "refined", expected=calls)

        def search(before, calls, candidate_run):
            _refine(result, trial, parts, before, calls, candidate_run, rerun, current)

        if _snapshot(repo, commit)[0] != digest:
            raise SnapshotError("Changes moved before the diagnosis check.")
        result["status"] = _check(
            result, repeat, focus, trial, search if refine else None
        )
        if (python_digest(current), python_digest(candidate)) != hashes or _snapshot(
            repo, commit
        )[0] != digest:
            raise SnapshotError(
                "Python inputs changed. Discarding the diagnosis check."
            )
        if output is not None:
            index = result.get("refinement", {}).get("selected")
            if result["status"] == "passed":
                winner, files, stage, verified = (
                    candidate,
                    trial["files"],
                    "candidate",
                    hashes[1],
                )
            elif index is not None:
                row = result["refinement"]["trials"][index - 1]
                winner, files, stage, verified = (
                    previous,
                    row["files"],
                    "refined",
                    row["python_sha256"],
                )
                if python_digest(previous) != base_hash:
                    raise SnapshotError("Base inputs changed before patch export.")
                _reconstruct(previous, current, diff, files)
            else:
                result["patch"] = {"status": "no_passing_candidate"}
                return result
            patch = build_patch(current, winner, files, verified)
            if _snapshot(repo, commit)[0] != digest:
                raise SnapshotError("Python changes moved during patch export.")
            if destination(repo, output) != output:
                raise SnapshotError(
                    "Patch directory changed during the diagnosis check."
                )
            result["patch"] = publish(output, patch, files, stage, verified, index)
        return result


def render_diagnosis_check(result: dict) -> str:
    lines = [
        f"Diagnosis trial {result['selected']} with current tests — "
        f"{result['status']}, {len(result['runs'])} pytest runs."
    ]
    for test in result.get("add_tests", ()):
        lines.append(f"  Requested after diagnosis — {test}")
    for test, positions in result.get("aligned_failures", {}).items():
        lines.append(
            f"  {test} — unchanged test moved from line {positions['diagnosis']} "
            f"to line {positions['current']}."
        )
    for test, positions in result.get("failure_lines", {}).items():
        lines.append(
            f"  {test} failed at line {positions['current']} "
            f"(diagnosis line {positions['diagnosis']})."
        )
    if "tests_run" in result:
        lines.append(
            f"  {result['tests_run']} tests, {len(result['added_tests'])} additional."
        )
    for key in (
        "not_run",
        "missing_focus",
        "missing_additions",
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
    if search := result.get("refinement"):
        lines.append(
            f"Refinement — {search['status']}, {search['extra_runs']} extra "
            "pytest runs. Original verdict unchanged."
        )
        for index, trial in enumerate(search["trials"], 1):
            lines.append(f"  {index}. {trial['reason']} — {trial['status']}")
            if index == search["selected"]:
                for path, hunks in trial["files"].items():
                    lines.append(f"    {path}" + ("" if hunks else " (whole file)"))
                    for h in hunks or ():
                        lines.append(
                            f"      restore @@ -{h['base_start']},{h['base_count']} "
                            f"+{h['current_start']},{h['current_count']} @@"
                        )
        if search["budget_reached"]:
            lines.append("  Trial limit reached.")
    if patch := result.get("patch"):
        if patch["status"] == "written":
            lines.append(f"Verified {patch['stage']} patch — {patch['path']}")
        else:
            lines.append("No passing candidate. No patch written.")
    return "\n".join(lines)
