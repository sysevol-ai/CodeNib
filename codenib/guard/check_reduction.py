# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Challenge a reduced Python patch with a wider selection of pytest calls."""

from __future__ import annotations

import ast
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from .compare import prepare_original_pair, prepare_pair, python_digest
from .isolate import _outcomes
from .observations import valid_node
from .reduce import implementation_changes, overlay
from .snapshot import SnapshotError, resolve_commit
from .verify import (
    _check_recording,
    _current_receipt,
    _current_targets,
    _run_probe,
    _snapshot,
)


def _subset(report, paths, current_hash, base_hash):
    """Treat the saved file list as a hint. Only overlay actual changed names."""
    try:
        comparison = report["comparison"]
        reduction = report["reduction"]
        kept = frozenset(reduction["kept"])
        control, old = reduction["controls"]
        (trial,) = (
            row
            for row in reduction["trials"]
            if row["kept"] == sorted(kept) and row["status"] == "matches_current"
        )
        first, repeat = trial["runs"]
        if (
            reduction["status"] == "reduced"
            and kept
            and kept < paths
            and sorted(kept) == reduction["kept"]
            and sorted(paths - kept) == reduction["removed"]
            and current_hash
            == comparison["current_python_sha256"]
            == control["python_sha256"]
            and base_hash == comparison["base_python_sha256"] == old["python_sha256"]
            and first == repeat
            and first["outcomes"] == control["outcomes"]
            and isinstance(first["outcomes"], dict)
            and first["outcomes"]
        ):
            return kept, first["python_sha256"], first["outcomes"]
    except (KeyError, TypeError, ValueError):
        pass
    raise SnapshotError("Expected a confirmed reduction for these Python inputs.")


def _missing_imports(code, run, full, allowed):
    """Match every failed collector to an omitted new source from the control."""
    errors = run["collection_errors"]
    missing = run.get("missing", {})
    if (
        code != 2
        or run["calls"]
        or run["fixture_errors"]
        or not errors
        or len(errors) != len(missing)
        or set(errors) != set(missing)
    ):
        return {}
    imports = {}
    for collector, name in missing.items():
        path = full["modules"].get(name)
        if path not in allowed:
            return {}
        imports[collector] = {"module": name, "file": path}
    return imports


def _also_imported(base, full, imports, allowed):
    """A missing import hides later imports in that same test module."""
    collected = {path for _, path in full.get("selection", ())}
    modules = full["modules"]
    for collector, info in imports.items():
        if collector not in collected or not collector.endswith(".py"):
            continue
        path = base / collector
        if not path.resolve().is_relative_to(base) or not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_bytes())
        except (OSError, SyntaxError, RecursionError):
            continue
        names = set()
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                names.update(alias.name for alias in stmt.names)
            elif isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module:
                names.add(stmt.module)
        info["also_imported"] = {
            name: modules[name]
            for name in sorted(names - {info["module"]})
            if modules.get(name) in allowed
        }


def _repeat(
    result,
    root,
    base,
    current,
    replay,
    stage,
    *,
    kept=None,
    expected=None,
    import_paths=frozenset(),
):
    """Use the same cwd and a fresh tree on each run, including both controls."""
    previous = None
    for _ in range(2):
        shutil.copytree(current if kept is None else base, root, symlinks=True)
        try:
            if kept is not None:
                overlay(root, current, kept)
            digest = python_digest(root)
            if stage == "subset" and digest != result["subset_sha256"]:
                raise SnapshotError("Reduced Python inputs differ from the report.")
            code, data = replay(root, len(result["runs"]))
            if python_digest(root) != digest:
                raise SnapshotError("Python inputs changed during pytest.")
        finally:
            shutil.rmtree(root)
        run = data["run"]
        if expected is None:
            expected = run
        outcomes = _outcomes(code, run, expected)
        row = {
            "stage": stage,
            "python_sha256": digest,
            "exit_code": code,
            "outcomes": outcomes,
        }
        result["runs"].append(row)
        selected = {t for t, _ in run["selection"]}
        if not outcomes or selected != set(run["calls"]):
            row.update(
                collection_errors=run["collection_errors"],
                fixture_errors=run["fixture_errors"],
                not_run=sorted(selected - set(run["calls"])),
                calls=run["calls"],
            )
            if not import_paths or not (
                imports := _missing_imports(code, run, expected, import_paths)
            ):
                return "incomparable", None, None
            _also_imported(base, expected, imports, import_paths)
            row["imports"] = imports
        signature = (
            digest,
            outcomes,
            run["file_tests"],
            run.get("modules"),
            row.get("imports"),
        )
        if previous is not None and signature != previous:
            return "unstable", None, None
        previous = signature
    if "imports" in row:
        return "missing_imports", None, row["imports"]
    return "stable", outcomes, run


def _related_tests(calls, focus):
    """Use full-control calls only, before examining any subset failures."""
    related = set(focus)
    sources = {}
    for path, tests in calls["file_tests"].items():
        overlap = focus.keys() & set(tests)
        if overlap:
            sources[path] = sorted(overlap)
            related.update(tests)
    targets = {
        node: path
        for node, path in calls["selection"]
        if node in related and valid_node(node) and node.startswith(path + "::")
    }
    return sources, sorted(set(targets.values())), sorted(targets)


def _compare(result, run_pair, focus, paths, edited, targets):
    state, full, calls = run_pair("full")
    if state != "stable":
        return state
    result["tests_run"] = len(full)
    result["not_run"] = _current_receipt(calls, edited, targets)["not_run"]
    result["added_tests"] = sorted(full.keys() - focus.keys())
    result["missing_focus"] = sorted(focus.keys() - full.keys())
    if result["missing_focus"] or any(list(full[t]) != focus[t] for t in focus):
        return "changed_focus"
    if not result["added_tests"]:
        return "no_additional_tests"
    (
        result["focus_sources"],
        result["related_test_files"],
        result["related_tests"],
    ) = _related_tests(calls, focus)
    result["focus_failures"] = sorted(t for t in focus if full[t] != ("pass",))
    result["failed_reference"] = sorted(
        t for t in result["added_tests"] if full[t] != ("pass",)
    )
    if result["failed_reference"]:
        return "reference_failed"

    kept = frozenset(result["kept"])
    attempt = run_pair("subset", kept=kept, expected=calls)
    if attempt[0] != "missing_imports":
        return _judge(
            result, run_pair, full, calls, paths, kept, attempt, result["not_run"]
        )

    imports = attempt[2]
    restored = kept.union(
        path
        for info in imports.values()
        for path in (info["file"], *info.get("also_imported", {}).values())
    )
    if kept < restored < paths:
        retry = {"kept": sorted(restored), "imports": imports}
        result["import_recheck"] = retry
        attempt = run_pair("imports", kept=restored, expected=calls)
        retry["status"] = _judge(
            retry, run_pair, full, calls, paths, restored, attempt, result["not_run"]
        )
    return "incomparable"


def _judge(result, run_pair, full, calls, paths, kept, attempt, not_run):
    state, reduced, other = attempt
    if state != "stable":
        return state
    if full == reduced:
        return "incomplete" if not_run else "matched"
    lost = {
        t: reduced[t] for t in full if full[t] == ("pass",) and reduced[t] != full[t]
    }
    result["lost"] = lost
    if not lost:
        return "different_outcome"

    # A failing call may stop before reaching the relevant file. Check
    # both executions, but never infer a fix from reachability alone.
    candidates = {}
    for path in sorted(paths - kept):
        tests = set(calls["file_tests"][path]) | set(other["file_tests"][path])
        if tests.intersection(lost):
            candidates[path] = sorted(tests.intersection(lost))
    result["candidates"] = candidates
    expanded = kept.union(candidates)
    if kept < expanded < paths:
        state, restored, _ = run_pair("expanded", kept=expanded, expected=calls)
        if state == "stable":
            state = "different_outcome"
            if restored == full:
                state = "incomplete" if not_run else "matched"
        result["recheck"] = {"kept": sorted(expanded), "status": state}
    return "regression"


def check_reduction(
    repo: Path,
    report_path: Path,
    pytest_args: list[str],
    *,
    python: str = sys.executable,
    changed_tests: bool = False,
    observations: Path | None = None,
    retry_imports: bool = False,
) -> dict:
    """Run only user-supplied arguments and locally selected tests, never saved flags."""
    repo = repo.resolve()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    commit = report.get("base_commit") if isinstance(report, dict) else None
    if (
        not isinstance(commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit)
        or resolve_commit(repo, commit) != commit
    ):
        raise SnapshotError("Expected a reduction report with a pinned base commit.")
    digest = _snapshot(repo, commit)[0]
    if digest != report.get("snapshot_sha256"):
        raise SnapshotError(
            "Python changes differ from the reduction. Run verify again."
        )
    original = report.get("test_inputs") == "base"
    edited, targets = [], []
    if changed_tests or observations is not None:
        if original:
            raise SnapshotError("Select the original tests explicitly after --.")
        selected, selection, edited = _current_targets(repo, commit, observations)
        if observations is not None:
            _check_recording(repo, commit, selection)
        targets = selection["targets"]
        pytest_args = [*pytest_args, *selected]
    if not pytest_args:
        raise SnapshotError(
            "Choose additional pytest tests after -- or use --changed-tests."
        )
    with tempfile.TemporaryDirectory(prefix="codenib-reduction-") as tmp:
        scratch = Path(tmp).resolve()
        base, current = scratch / "base", scratch / "current"
        if original:
            prepare_original_pair(repo, commit, base, current)
        else:
            prepare_pair(repo, commit, current, base)
        paths = implementation_changes(base, current)
        hashes = python_digest(current), python_digest(base)
        kept, subset_hash, focus = _subset(report, paths, *hashes)
        result = {
            "base_commit": commit,
            "snapshot_sha256": digest,
            "test_inputs": "base" if original else "current",
            "pytest_args": pytest_args,
            "kept": sorted(kept),
            "subset_sha256": subset_hash,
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
                side="imports" if retry_imports else "trial",
                counterpart=tuple(sorted(paths)),
            )

        def run_pair(stage, **kwargs):
            if stage == "subset" and retry_imports:
                kwargs["import_paths"] = {
                    name for name in paths - kept if not (base / name).exists()
                }
            return _repeat(
                result, scratch / "repo", base, current, replay, stage, **kwargs
            )

        if _snapshot(repo, commit)[0] != digest:
            raise SnapshotError("Python changes moved before the wider check.")
        result["status"] = _compare(result, run_pair, focus, paths, edited, targets)
        if (python_digest(current), python_digest(base)) != hashes or _snapshot(
            repo, commit
        )[0] != digest:
            raise SnapshotError("Python inputs changed. Discarding the wider check.")
        return result


def render_check(result: dict) -> str:
    lines = [f"Reduced patch — {result['status']}, {len(result['runs'])} pytest runs."]
    if "tests_run" in result:
        lines.append(
            f"  {result['tests_run']} tests, {len(result['added_tests'])} additional."
        )
    for key in (
        "missing_focus",
        "not_run",
        "focus_failures",
        "failed_reference",
    ):
        for test in result.get(key, ()):
            lines.append(f"  {key.replace('_', ' ')} — {test}")
    seen = set()
    for row in result["runs"]:
        for key in ("collection_errors", "fixture_errors"):
            for name in row.get(key, ()):
                line = f"  {row['stage']} {key.replace('_', ' ')} — {name}"
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
    checked = result.get("import_recheck", result)
    if "imports" in checked:
        for test, details in checked["imports"].items():
            lines.append(f"  {test} missing {details['module']} — {details['file']}")
            for name, path in details.get("also_imported", {}).items():
                lines.append(f"  Also imported {name} — {path}")
        lines.append(f"  After restoring imports — {checked['status']}.")
    for test in checked.get("lost", {}):
        lines.append(f"  lost — {test}")
    for path in checked.get("candidates", {}):
        lines.append(f"  Omitted file reached — {path}")
    if "recheck" in checked:
        lines.append(f"  Adding these edits back — {checked['recheck']['status']}.")
    if result["status"] == "incomparable" and result.get("related_test_files"):
        lines.append(
            f"  {len(result['related_tests'])} tests share changed code with the focus."
            " See related_tests in --json for their IDs."
        )
        lines.extend(f"    {path}" for path in result["related_test_files"])
    return "\n".join(lines)
