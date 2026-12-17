# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Measure the changed Python lines exercised by one explicit pytest run."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

from .asserted_literals import confirmed_assertion_reads, plan_assertion_reads
from .compare import (
    changed_non_python_files,
    changed_python_files,
    committed_python_digest,
    compare_runs,
    is_test_input,
    prepare_base,
    prepare_original_pair,
    prepare_pair,
    python_diff,
    python_digest,
)
from .early_exits import find_early_exits
from .impact import added_lines, base_rewritten_lines
from .isolate import isolate as replay_changes
from .languages import is_pytest_file
from .observations import SCHEMA, BatchRequest, select_observed, valid_node
from .snapshot import SnapshotError, git, resolve_commit, source_diff


def _snapshot(
    repo: Path, commit: str, *, omit_tests: tuple[str, ...] = ()
) -> tuple[str, dict[str, list[int]], list[str], str]:
    """Bind the result to this base, diff and working bytes, including new tests."""
    # To recover the diagnosis snapshot, exclude only the caller's exact
    # supplemental test paths. A bracket in a filename must not be a glob.
    if omit_tests:
        excludes = (f":(top,literal,exclude){path}" for path in omit_tests)
        diff = source_diff(repo, commit, "*.py", *excludes)
    else:
        diff = python_diff(repo, commit)
    changed = added_lines(diff)
    untracked = git(
        repo,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        "*.py",
    ).split("\0")[:-1]
    hashes = {}
    files = {}
    skipped = []
    for name in sorted(set(changed).union(untracked).difference(omit_tests)):
        path = repo / name
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(repo)
        ):
            raise SnapshotError(
                f"Expected a regular Python file inside the checkout at {name!r}"
            )
        raw = path.read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        if is_test_input(name):
            skipped.append(name)
        elif name in changed:
            files[name] = sorted(changed[name])
        else:
            files[name] = list(range(1, len(raw.splitlines()) + 1))
    digest = hashlib.sha256(json.dumps([commit, diff, hashes]).encode()).hexdigest()
    return digest, files, skipped, diff


def _private_environment(repo: Path, root: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    env["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    env["PWD"] = str(root)
    # A PYTHONPATH pointing at the original checkout can silently load
    # the current implementation even when testing its predecessor.
    search = [str(root)]
    for part in env.get("PYTHONPATH", "").split(os.pathsep):
        if part:
            path = (repo / part).resolve()
            if path.is_relative_to(repo):
                path = root / path.relative_to(repo)
            search.append(str(path))
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(search))
    return env


def run_original_tests(repo: Path, base: str, runner: list[str]) -> int:
    """Run a trusted command twice. A failing control makes the replay inconclusive."""
    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    digest = _snapshot(repo, commit)[0]
    with tempfile.TemporaryDirectory(prefix="guard-original-") as directory:
        scratch = Path(directory).resolve()
        root, current = scratch / "repo", scratch / "current"
        prepare_original_pair(repo, commit, root, current)
        old_hash, new_hash = python_digest(root), python_digest(current)
        env = _private_environment(repo, root)

        def check_inputs(expected: str) -> None:
            if _snapshot(repo, commit)[0] != digest or python_digest(root) != expected:
                raise SnapshotError("Python inputs changed during replay. Run again.")

        check_inputs(old_hash)
        print(f"Original tests on base {commit[:12]}", flush=True)
        control = subprocess.run(runner, cwd=root, env=env)
        if control.returncode:
            raise SnapshotError(
                f"Base command exited {control.returncode}. Current code was not tested."
            )
        check_inputs(old_hash)
        root.rename(scratch / "finished")
        current.rename(root)
        check_inputs(new_hash)
        print("Original tests on current Python implementation", flush=True)
        result = subprocess.run(runner, cwd=root, env=env)
        check_inputs(new_hash)
        return result.returncode


def _cache_free(root: Path) -> bool:
    """Only trust ordinary import paths in a link-free, bytecode-free copy."""
    pending = [root]
    try:
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    name = entry.name.casefold()
                    if name == "__pycache__" or name.endswith(".pyc"):
                        return False
                    if entry.is_symlink() or (
                        os.name == "nt"
                        and entry.stat(follow_symlinks=False).st_file_attributes
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        return False
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
    except OSError:
        return False
    return True


def _run_probe(
    repo: Path,
    root: Path,
    scratch: Path,
    python: str,
    pytest_args: list[str],
    files: dict[str, list[int]],
    side: str = "",
    *,
    counterpart: tuple[str, ...] = (),
    inspect_imports: bool = False,
    error_frames: dict | None = None,
    assertion_reads: dict | None = None,
    result_calls: dict | None = None,
    field_plan: dict | None = None,
) -> tuple[int, dict]:
    scratch.mkdir()
    request, response = scratch / "lines.json", scratch / "observed.json"
    request.write_text(
        json.dumps(
            {
                "files": files,
                "side": side,
                "counterpart": counterpart,
                "inspect_imports": inspect_imports,
                "error_frames": error_frames,
                "assertion_reads": assertion_reads,
                "result_calls": result_calls,
                "field_plan": field_plan,
            }
        ),
        encoding="utf-8",
    )
    # On a CodeNib checkout the observer can itself be changed source.
    # Trace events from its pytest callbacks belong to the runner, never
    # to the file under test. A real import of the latter still counts.
    probe = scratch / "probe.py"
    shutil.copyfile(Path(__file__).with_name("_pytest_probe.py"), probe)
    if side == "fields":
        shutil.copyfile(
            Path(__file__).with_name("_field_probe.py"), scratch / "_field_probe.py"
        )
    # Avoid stale bytecode and inherited coverage sessions. Leave the
    # project's pytest output on stderr so stdout can hold one JSON result.
    env = _private_environment(repo, root) if side else os.environ
    env = {k: v for k, v in env.items() if not k.startswith(("COVERAGE_", "COV_CORE_"))}
    if side and os.path.dirname(python) and not os.path.isabs(python):
        python = str(repo / python)
    # -B prevents writes, but a same-size edit can still load a stale
    # timestamp-based pyc. Only fresh private copies can reuse installed
    # dependencies' caches. Always check hash-based pycs against source.
    cache_args = ["-X", f"pycache_prefix={scratch / 'cache'}"]
    if (
        side
        and root != repo
        and not env.get("PYTHONPYCACHEPREFIX")
        and _cache_free(root)
    ):
        cache_args = ["--check-hash-based-pycs", "always"]
    completed = subprocess.run(
        [
            python,
            "-B",
            *cache_args,
            str(probe),
            str(request),
            str(response),
            *pytest_args,
        ],
        cwd=root,
        stdout=sys.stderr,
        env=env,
    )
    if not response.is_file():
        raise SnapshotError(
            "The pytest process did not produce a coverage report. Check its output."
        )
    return completed.returncode, json.loads(response.read_text(encoding="utf-8"))


def record(
    repo: Path, base: str, pytest_args: list[str], *, python: str = sys.executable
) -> dict:
    """Run a trusted base suite once, without touching the working tree."""
    if not pytest_args:
        raise SnapshotError("Select a base suite after --, for example -- tests/")
    started = time.monotonic_ns()
    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    with tempfile.TemporaryDirectory(prefix="guard-record-") as directory:
        scratch = Path(directory).resolve()
        root = scratch / "repo"
        prepare_base(repo, commit, root)
        digest = python_digest(root)
        probe_start = time.monotonic_ns()
        status, data = _run_probe(
            repo, root, scratch / "trace", python, pytest_args, {}, "record"
        )
        probe_ns = time.monotonic_ns() - probe_start
        if status:
            raise SnapshotError(f"Base pytest exited {status}. No recording produced.")
        if digest != python_digest(root):
            raise SnapshotError("Base Python inputs changed during recording.")
        if not all(valid_node(node) for node in data["tests"]):
            raise SnapshotError("Base suite contains an unsafe pytest selector.")
        files = {
            name: lines
            for name, lines in data["files"].items()
            if not is_test_input(name)
        }
        if not files:
            raise SnapshotError("No passing test calls reached Python source on base.")
    return {
        "schema": SCHEMA,
        "base_commit": commit,
        "base_python_sha256": digest,
        "tests": data["tests"],
        "files": files,
        "timing": {
            "call_ns": data["call_ns"],
            "probe_ns": probe_ns,
            "record_ns": time.monotonic_ns() - started,
        },
    }


def _automatic_targets(
    repo: Path,
    commit: str,
    recommended: bool,
    check_regressions: bool,
    observations: Path | None,
    batch: BatchRequest,
) -> tuple[list[str], dict | None]:
    """Use recorded calls first and build a graph only if requested and needed."""
    from .report import COMMAND_TESTS, run_guard, working_tree_digest

    def recommend():
        plan = run_guard(repo, commit)
        suggested = (
            plan.untouched_pytest_targets(changed_python_files(repo, commit))
            if check_regressions
            else plan.pytest_targets()
        )
        if (suggested or observations is not None) and working_tree_digest(
            repo, commit
        ) != plan.diff_sha256:
            raise SnapshotError(
                "Changes moved while selecting tests. Run guard verify again."
            )
        return suggested

    selection = None
    if observations is not None:
        selection = select_observed(
            repo,
            commit,
            observations,
            COMMAND_TESTS,
            recommend=recommend if recommended else None,
            batch=batch,
        )
        targets = [
            *selection["targets"],
            *selection.get("graph_targets", ()),
            *selection.get("graph_parameters", ()),
        ]
    else:
        targets = recommend() if recommended else []
    if not targets and batch.next_tests is None:
        raise SnapshotError("Guard found no pytest targets. Select a test after --.")
    return targets, selection


def _edited_tests(repo: Path, commit: str) -> list[str]:
    edited = []
    for name in sorted(changed_python_files(repo, commit)):
        path = repo / name
        if not is_pytest_file(name) or not path.is_file():
            continue
        if not name.isprintable() or "::" in name or path.resolve() != path:
            raise SnapshotError(f"Cannot select changed test file {name!r}.")
        edited.append(name)
    return edited


def _current_targets(
    repo: Path,
    commit: str,
    recording: Path | None,
    *,
    planning=False,
    all_callers: bool = False,
):
    """Prefer whole edited test files, then every recorded match outside them."""
    selection = (
        select_observed(
            repo,
            commit,
            recording,
            limit=None,
            planning=planning,
            all_callers=all_callers,
        )
        if recording is not None
        else {"targets": []}
    )
    edited = _edited_tests(repo, commit)
    targets = ["./" + p if p.startswith(("-", "@")) else p for p in edited]
    targets.extend(selection["targets"])
    if not targets and not planning:
        raise SnapshotError(
            "No changed pytest files or matching recorded calls. "
            "Run the relevant suite directly."
        )
    return targets, selection, edited


def _check_recording(repo: Path, commit: str, selection: dict) -> None:
    if committed_python_digest(repo, commit) != selection["base_python_sha256"]:
        raise SnapshotError("Recording does not match base Python inputs.")


def plan_current(
    repo: Path, base: str, observations: Path, *, all_callers: bool = False
) -> dict:
    """Preview the exact automatic targets without importing tests or running pytest."""
    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    digest = _snapshot(repo, commit)[0]
    targets, selection, edited = _current_targets(
        repo, commit, observations, planning=True, all_callers=all_callers
    )
    _check_recording(repo, commit, selection)
    if _snapshot(repo, commit)[0] != digest:
        raise SnapshotError(
            "Python changes moved while planning. Run guard plan again."
        )
    cost = selection.pop("timing")
    # Conservative screen for a warm run. Charge the entire non-call
    # portion of the base probe against the saving, including fixtures.
    if not targets or (all_callers and selection["unmatched_source"]):
        advice = "suite"
    elif cost is None:
        advice = "unknown"
    else:
        advice = "selected" if cost["omitted_call_ns"] > cost["other_ns"] else "suite"
    return {
        "base_commit": commit,
        "snapshot_sha256": digest,
        "targets": targets,
        "changed_test_files": edited,
        "observations": selection,
        "cost": cost,
        "advice": advice,
    }


def _selection_notes(selection: dict) -> list[str]:
    lines = []
    if batch := selection.get("batch"):
        lines.append(
            f"Batch {batch['number']} — {batch['remaining']} known selectors remaining."
        )
        if batch["graph_pending"]:
            lines.append("Graph suggestions still unchecked. They may add no tests.")
    if "graph_targets" in selection:
        lines.append(
            f"Graph additions — distinct selectors {len(selection['graph_targets'])}, "
            f"additional parameters {len(selection['graph_parameters'])} "
            f"({selection['omitted_parameters']} omitted by the limit)."
        )
    if "additional_tests" in selection:
        lines.append(
            f"File selection added {len(selection['additional_tests'])} "
            "beyond the line matches."
        )
    if selection.get("import_uses"):
        lines.append("Recorded lines with possible imported reads (up to five)")
        for use in selection["import_uses"][:5]:
            via = f" via {use['via']}" if "via" in use else ""
            lines.append(
                f"  {use['path']} {use['name']}{via} — {use['consumer']}:{use['line']}"
            )
    if selection.get("unmatched_source"):
        lines.append(
            "No matching recorded call for " + ", ".join(selection["unmatched_source"])
        )
    gaps = selection.get("unmatched_hunks", [])
    if gaps:
        lines.append(
            f"Edited ranges without recorded line matches — {len(gaps)}. "
            "Base locations (up to five) — "
            + ", ".join(f"{g['path']}:{g['base_start']}" for g in gaps[:5])
        )
    if (gaps or selection.get("unmatched_source")) and "file_callers" not in selection:
        lines.append("Try guard plan --all-callers with the same recording.")
    if selection["insertion_anchors"]:
        lines.append("Insertions use nearby base lines as hints.")
    return lines


def render_plan(plan: dict) -> str:
    selection = plan["observations"]
    lines = [
        f"Test plan at {plan['base_commit'][:12]} — no tests run.",
        f"Recorded tests {selection['recorded_tests']}, "
        f"untouched matches {selection['matched_tests']}, "
        f"changed test files {len(plan['changed_test_files'])}.",
    ]
    cost = plan["cost"]
    if cost:
        lines.append(
            f"Past call time — selected {cost['selected_call_ns']/1e9:.3f}s, "
            f"changed files {cost['touched_call_ns']/1e9:.3f}s, "
            f"potentially skipped {cost['omitted_call_ns']/1e9:.3f}s."
        )
        lines.append(
            f"Other test runner time {cost['other_ns']/1e9:.3f}s. "
            f"Original recording {cost['record_ns']/1e9:.3f}s."
        )
    if plan["changed_test_files"]:
        lines.append("Current cost of changed tests is unknown.")
    lines.extend(_selection_notes(selection))
    if not plan["targets"]:
        lines.append("No automatic targets. Run the relevant suite directly.")
    elif selection["unmatched_source"] and "file_callers" in selection:
        lines.append("Run the relevant suite to check files without recorded callers.")
    elif plan["advice"] == "unknown":
        lines.append("No timing data. Use guard record again to compare costs.")
    elif plan["advice"] == "suite":
        lines.append("Run the relevant suite directly. Selection may save little.")
    else:
        lines.append(
            "Consider the selected tests for quick feedback before the wider suite."
        )
    return "\n".join(lines)


def _current_receipt(run, edited, targets):
    # An unrelated passing test must not hide an omitted target. Require
    # a real call per edited file and per exact recorded parameter.
    calls = set(run["calls"])
    paths = {path for node, path in run["selection"] if node in calls}
    return {
        "files": edited,
        "passed": sorted(run["passed"]),
        "not_run": sorted((set(edited) - paths) | (set(targets) - calls)),
        "collection_errors": run.get("collection_errors", []),
        "fixture_errors": run.get("fixture_errors", []),
    }


def _counts(entries: dict) -> dict[str, int]:
    return {
        key: sum(len(entry.get(key, ())) for entry in entries.values())
        for key in ("tests_by_line", "outside_tests", "missing", "excluded")
    }


def verify(
    repo: Path,
    base: str,
    pytest_args: list[str],
    *,
    python: str = sys.executable,
    recommended: bool = False,
    compare_base: bool = False,
    check_regressions: bool = False,
    rewritten: bool = False,
    current_tests: bool = False,
    calls_only: bool = False,
    observations: Path | None = None,
    next_tests: str | None = None,
    all_callers: bool = False,
    isolate: int | None = None,
    isolate_groups: int | None = None,
    combine: bool = False,
    isolate_imports: bool = False,
    diagnose: int | None = None,
    trace_fields: bool = False,
    reduce_files: int | None = None,
) -> dict:
    """Run selected tests in a fresh interpreter and discard stale observations."""
    if diagnose is not None:
        if (
            diagnose < 1
            or isolate_imports
            or combine
            or any(v is not None for v in (isolate, isolate_groups, reduce_files))
        ):
            raise ValueError(
                "--diagnose needs a positive limit without other replay strategies."
            )
        check_regressions = True
    if next_tests is not None and (observations is None or not check_regressions):
        raise ValueError(
            "--next-tests requires --check-regressions with --observations."
        )
    if compare_base and check_regressions:
        raise ValueError("Choose current tests or base tests for the comparison.")
    if all_callers and not current_tests:
        raise ValueError("--all-callers requires --current-tests with --observations.")
    if calls_only and not current_tests:
        raise ValueError("--calls-only requires --current-tests with --observations.")
    if rewritten and (not check_regressions or recommended or observations is not None):
        raise ValueError(
            "Use --rewritten with --check-regressions and no other automatic selector."
        )
    if current_tests and (
        compare_base or check_regressions or recommended or observations is None
    ):
        raise ValueError(
            "--current-tests requires --observations alone as the selector."
        )
    if observations is not None and not (check_regressions or current_tests):
        raise ValueError(
            "--observations requires --check-regressions or --current-tests."
        )
    if trace_fields and not check_regressions:
        raise ValueError("--trace-fields requires --check-regressions or --diagnose.")
    paired = compare_base or check_regressions
    if combine and isolate is None and isolate_groups is None:
        raise ValueError("--combine requires --isolate or --isolate-groups.")
    if isolate_groups is not None and (
        reduce_files is not None or not paired or isolate_groups < 1
    ):
        raise ValueError(
            "--isolate-groups needs a positive limit and a paired check "
            "without --reduce-files."
        )
    if reduce_files is not None and (
        isolate is not None or not paired or reduce_files < 1
    ):
        raise ValueError(
            "--reduce-files needs a positive limit, a paired check and no --isolate."
        )
    if isolate is not None and (not paired or isolate < 1):
        raise ValueError(
            "--isolate needs a positive limit and --compare-base or --check-regressions."
        )
    if isolate_imports and (
        not check_regressions
        or any(v is not None for v in (isolate, isolate_groups, reduce_files))
    ):
        raise ValueError(
            "--isolate-imports requires --check-regressions without hunk or file trials."
        )
    inspect_imports = isolate_imports or diagnose is not None
    replaying = bool(reduce_files or isolate or isolate_groups or inspect_imports)
    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    digest, files, skipped, diff = _snapshot(repo, commit)
    removed = {}
    if paired:
        removed = {
            name: sorted(lines)
            for name, lines in base_rewritten_lines(diff, deletions_only=True).items()
            if not is_test_input(name)
        }
    selection = None
    targets = []
    if rewritten:
        from .report import rewritten_test_ids

        targets = rewritten_test_ids(repo, commit, diff)
        if not targets:
            raise SnapshotError("No rewritten Python tests found in the base revision.")
        # Pass each selector as one positional argument, even for names that
        # pytest would otherwise treat as switches or response files.
        pytest_args = [
            *pytest_args,
            *("./" + t if t.startswith(("-", "@")) else t for t in targets),
        ]
    elif current_tests:
        targets, selection, edited = _current_targets(
            repo, commit, observations, all_callers=all_callers
        )
        pytest_args = [*pytest_args, *targets]
    elif recommended or observations is not None:
        targets, selection = _automatic_targets(
            repo,
            commit,
            recommended,
            check_regressions,
            observations,
            BatchRequest(digest, str(python), pytest_args, next_tests),
        )
        pytest_args = [*pytest_args, *targets]
    if not pytest_args and next_tests is None:
        raise SnapshotError(
            "Select pytest targets after --, for example -- tests/test_shop.py"
        )
    result = {
        "base_commit": commit,
        "snapshot_sha256": digest,
        "pytest_args": pytest_args,
        "test_files": skipped,
        "pytest_exit_code": None,
    }
    if trace_fields:
        result["field_trace"] = {
            "status": "no_comparable_failure",
            "extra_runs": 0,
            "links": {},
        }
    if check_regressions:
        result["test_inputs"] = "base"
    if calls_only:
        result["calls_only"] = True
    if paired:
        fixed = changed_non_python_files(repo, commit)
        if fixed:
            result["fixed_non_python"] = {
                "version": "base" if check_regressions else "current",
                "paths": fixed,
            }
    if rewritten:
        result["rewritten_tests"] = targets
    continuation = None
    if selection is not None:
        continuation = selection.pop("next_tests", None)
        result["observations"] = selection
        if next_tests is not None and not targets:
            # A previously deferred graph may add nothing. Never let options
            # alone invoke the default suite or re-run explicit targets.
            _check_recording(repo, commit, selection)
            if _snapshot(repo, commit)[0] != digest:
                return {**result, "status": "stale"}
            return {**result, "status": "no_more_targets"}
    if not files and not removed and not current_tests:
        return {**result, "status": "no_changed_source"}
    with tempfile.TemporaryDirectory(prefix="codenib-verify-") as directory:
        scratch = Path(directory).resolve()
        root = repo
        traced = (
            tuple(sorted(files.keys() | removed.keys()))
            if replaying or trace_fields
            else ()
        )
        if current_tests:
            _check_recording(repo, commit, selection)
            if _snapshot(repo, commit)[0] != digest:
                return {**result, "status": "stale"}
            if not files:
                # Keep the probe scoped even for test-only changes and pure deletions.
                traced = tuple(t.partition("::")[0] for t in targets)
        if paired:
            root, previous = scratch / "repo", scratch / "base"
            if check_regressions:
                prepare_original_pair(repo, commit, previous, root)
            else:
                prepare_pair(repo, commit, root, previous)
            current_hash = python_digest(root)
            previous_hash = python_digest(previous)
            if (
                selection is not None
                and selection["base_python_sha256"] != previous_hash
            ):
                raise SnapshotError("Recording does not match base Python inputs.")
            if _snapshot(repo, commit)[0] != digest:
                return {**result, "status": "stale"}
            if replaying or trace_fields:
                # Never use a test's working directory as a template for another run.
                shutil.copytree(root, scratch / "seed-current", symlinks=True)
        side = "current" if paired or current_tests else ""
        if calls_only:
            # Keep the same interpreter, targets and receipt checks. There
            # are no source observations to reconcile in this mode.
            side, files, traced = "calls", {}, ()
        exit_code, measured = _run_probe(
            repo,
            root,
            scratch / "first",
            python,
            pytest_args,
            files,
            side,
            counterpart=traced or tuple(removed),
            inspect_imports=inspect_imports,
        )
        result["pytest_exit_code"] = exit_code
        entries = measured["files"]
        if set(entries) != set(files):
            raise SnapshotError("The coverage report is incomplete.")
        if current_tests:
            measured["current_tests"] = _current_receipt(
                measured.pop("run"), edited, selection["targets"]
            )
        if paired:
            if (
                python_digest(root) != current_hash
                or python_digest(previous) != previous_hash
            ):
                return {**result, "status": "stale"}
            if (
                (not exit_code or (check_regressions and exit_code == 1))
                and measured["tests_run"]
                and all("error" not in v for v in measured["files"].values())
            ):
                # Reuse the cwd but never the first run's working files
                # or pytest cache. Only private disposable trees move.
                if replaying:
                    # Keep at most two clean seeds and one active copy.
                    shutil.rmtree(root)
                    shutil.copytree(previous, scratch / "seed-base", symlinks=True)
                else:
                    root.rename(scratch / "finished")
                previous.rename(root)
                latest = scratch / ("seed-current" if replaying else "finished")
                plan = {}
                if check_regressions and exit_code == 1:
                    plan = plan_assertion_reads(diff, root, latest, measured["run"])
                reads = {}
                for test, hint in plan.items():
                    reads.setdefault(hint["path"], {})[test] = hint["reads"]
                old_status, old = _run_probe(
                    repo,
                    root,
                    scratch / "second",
                    python,
                    pytest_args,
                    removed,
                    "base",
                    counterpart=traced or tuple(files),
                    inspect_imports=inspect_imports,
                    assertion_reads=reads,
                    error_frames=(
                        measured["run"]["error_frames"]
                        if check_regressions and exit_code
                        else None
                    ),
                )
                if python_digest(root) != previous_hash:
                    return {**result, "status": "stale"}
                if set(old["files"]) != set(removed):
                    raise SnapshotError("The base coverage report is incomplete.")
                if removed:
                    measured["deletions"] = old["files"]
                    measured["deletion_counts"] = _counts(old["files"])
                comparison = measured["comparison"] = {
                    **compare_runs(
                        measured,
                        old,
                        old_status,
                        check_regressions=check_regressions,
                        current_exit=exit_code,
                        targets=tuple(targets) if check_regressions else (),
                    ),
                    "current_python_sha256": current_hash,
                    "base_python_sha256": previous_hash,
                }
                if (
                    check_regressions
                    and exit_code == 1
                    and old_status == 0
                    and not comparison["selection_mismatch"]
                    and not comparison["not_run"]
                    and not comparison["collection_errors"]
                    and not comparison["fixture_errors"]
                ):
                    if comparison["call_errors"]:
                        exits = find_early_exits(
                            diff, root, latest, measured["run"], old["run"]
                        )
                        if exits:
                            comparison["early_exits"] = exits
                    literals = confirmed_assertion_reads(plan, old["run"])
                    if literals:
                        comparison["asserted_literals"] = literals
                    if trace_fields:
                        from .field_trace import trace_fields as field_replay

                        measured["field_trace"] = field_replay(
                            scratch,
                            scratch / "seed-current",
                            measured,
                            old,
                            partial(
                                _run_probe,
                                repo,
                                python=python,
                                pytest_args=pytest_args,
                                files={},
                                side="fields",
                            ),
                        )
                if replaying:
                    replay = partial(
                        _run_probe,
                        repo,
                        python=python,
                        pytest_args=pytest_args,
                        files={},
                        side="trial",
                        counterpart=traced,
                        inspect_imports=inspect_imports,
                    )
                    key = "reduction" if reduce_files else "isolation"
                    if isolate_imports:
                        key = "import_pair"
                    elif diagnose:
                        key = "diagnosis"
                    measured[key] = replay_changes(
                        scratch,
                        diff,
                        reduce_files or isolate or diagnose or 0,
                        measured,
                        old,
                        exit_code,
                        old_status,
                        replay,
                        by_file=reduce_files is not None,
                        group_limit=isolate_groups or 0,
                        combine=combine,
                        by_import=isolate_imports,
                        diagnose=diagnose is not None,
                        check_regressions=check_regressions,
                        targets=tuple(targets),
                    )
                    if (
                        python_digest(scratch / "seed-current") != current_hash
                        or python_digest(scratch / "seed-base") != previous_hash
                    ):
                        return {**result, "status": "stale"}
            measured.pop("run", None)
        if _snapshot(repo, commit)[0] != digest:
            return {**result, "status": "stale"}
    counts = _counts(entries)
    base_entries = measured.get("deletions", {})
    if exit_code:
        status = "pytest_failed"
    elif not measured["tests_run"]:
        status = "no_tests"
    elif current_tests and measured["current_tests"]["not_run"]:
        status = "incomplete"
    elif current_tests and not files:
        status = "tests_only"
    elif any("error" in item for item in (*entries.values(), *base_entries.values())):
        status = "incomplete"
    elif not any(
        summary.get(key)
        for summary in (counts, measured.get("deletion_counts", {}))
        for key in ("tests_by_line", "outside_tests", "missing")
    ):
        status = "no_changed_statements"
    else:
        status = "measured"
    if (
        continuation
        and status == "measured"
        and measured["comparison"]["status"] == "both_passed"
    ):
        result["next_tests"] = continuation
    if calls_only:
        return {**result, **measured, "status": status}
    return {**result, **measured, "status": status, "counts": counts}


def render_verification(result: dict) -> str:
    lines = [f"Guard verification at {result['base_commit'][:12]} — {result['status']}"]
    if result.get("test_inputs") == "base":
        lines.append("Using the tests and configuration from the base commit.")
    if fixed := result.get("fixed_non_python"):
        paths = fixed["paths"]
        lines.append(
            f"Non-Python changes held at {fixed['version']} in both runs "
            f"({len(paths)}) — " + ", ".join(repr(p) for p in paths[:5])
        )
        if len(paths) > 5:
            lines.append("See fixed_non_python.paths in --json for the full list.")
        lines.append(
            "If these files affect the test, rebuild any native dependencies "
            "and check the complete change before attributing a failure."
        )
    if "rewritten_tests" in result:
        lines.append(
            f"Selected {len(result['rewritten_tests'])} rewritten base tests. "
            "Check whether any behavior change was intended."
        )
    if "current_tests" in result:
        current = result["current_tests"]
        lines.append(
            f"Current checkout — {len(current['files'])} changed test "
            f"{'file' if len(current['files']) == 1 else 'files'}, "
            f"{len(current['passed'])} passed. No base comparison."
        )
        for key in ("collection_errors", "fixture_errors"):
            if current.get(key):
                lines.append(
                    f"{key.replace('_', ' ').capitalize()} — " + ", ".join(current[key])
                )
        if current["not_run"]:
            lines.append("No test call for " + ", ".join(current["not_run"]))
        if result.get("calls_only"):
            lines.append("Test outcomes only — line coverage disabled.")
        elif result["status"] == "tests_only":
            lines.append("No current implementation lines to measure.")
    if "observations" in result:
        selection = result["observations"]
        if "current_tests" in result:
            lines.append(
                f"Selected {len(selection['targets'])} untouched tests from "
                f"{selection['recorded_tests']} passing tests recorded on base."
            )
        else:
            lines.append(
                f"Selected {len(selection['targets'])} of {selection['matched_tests']} "
                "tests matching recorded execution on base."
            )
        lines.extend(_selection_notes(selection))
        if "next_tests" in result:
            lines.append(
                "For the next batch repeat this command with "
                f"--next-tests {result['next_tests']} before --."
            )
    if result["status"] == "no_more_targets":
        lines.append("No further automatic selectors. No tests ran.")
    if result["status"] == "stale":
        lines.append("Python changes moved during pytest. Discarded the observations.")
    if "counts" in result:
        counts = result["counts"]
        lines.append(
            f"{result['tests_run']} tests ran. Changed Python statements with test evidence "
            f"{counts['tests_by_line']}, outside tests {counts['outside_tests']}, "
            f"unobserved {counts['missing']}, excluded {counts['excluded']}."
        )
        gaps = []
        for name, entry in result["files"].items():
            if "error" in entry:
                lines.append(f"{name} — {entry['error']}")
                continue
            if entry["missing"]:
                missing = ", ".join(map(str, entry["missing"][:20]))
                more = len(entry["missing"]) - 20
                lines.append(
                    f"{name} — unobserved lines {missing}"
                    + (f" and {more} more" if more > 0 else "")
                )
            gaps.extend((name, gap) for gap in entry["test_gaps"])
        if gaps and result["status"] == "measured":
            # A direct exception or return gives a test author something
            # concrete to assert. Keep file and line order within each group.
            priority = {"raise": 0, "return": 1}
            gaps.sort(key=lambda item: priority.get(item[1]["statement"].split()[0], 2))
            lines.append("Test ideas for unobserved branches")
            for name, gap in gaps[:5]:
                expected = "true" if gap["arm"] == "if" else "false"
                lines.append(
                    f"  {name}:{gap['line']} {gap['function']} — {gap['statement']}\n"
                    f"    Try making the condition at line {gap['condition_line']} "
                    f"{expected} ({gap['condition']}).\n"
                    f"    A test reaching this condition is {gap['example_test']}."
                )
            if len(gaps) > 5:
                lines.append(f"  See --json for all {len(gaps)} suggestions.")
    if "deletion_counts" in result:
        removed = result["deletion_counts"]
        lines.append(
            f"Deleted statements on base — {removed['tests_by_line']} hit by test calls, "
            f"{removed['outside_tests']} outside calls, {removed['missing']} unobserved, "
            f"{removed['excluded']} excluded."
        )
        for name, entry in result["deletions"].items():
            if "error" in entry:
                lines.append(f"  {name} on base — {entry['error']}")
            elif entry["missing"]:
                missing = ", ".join(map(str, entry["missing"][:20]))
                lines.append(f"  {name} — unobserved deleted lines on base {missing}")
    if "comparison" in result:
        comparison = result["comparison"]
        lines.append(
            f"Same tests against base — {comparison['status']}. "
            f"Base pytest exit {comparison['base_pytest_exit_code']}, "
            f"{comparison['paired_with_execution']} tests with execution in both versions."
        )
        for test, paths in comparison["witnesses"].items():
            line = comparison["assertion_lines"][test]
            if comparison["status"] == "new_failure":
                lines.append(
                    f"  {test} passed on base and failed an assertion at line {line} "
                    f"on current code ({', '.join(paths)})."
                )
            else:
                lines.append(
                    f"  {test} passed here and failed an assertion at line {line} "
                    f"on base ({', '.join(paths)})."
                )
            for name, numbers in (
                comparison.get("deletion_hits", {}).get(test, {}).items()
            ):
                sites = ", ".join(map(str, numbers))
                lines.append(
                    f"    Deleted statements executed on base — {name}:{sites}"
                )
        for test, error in sorted(comparison["new_errors"].items()):
            sites = ", ".join(
                f"{name}:{line}"
                for name, numbers in error["changed_lines"].items()
                for line in numbers
            )
            lines.append(
                f"  {test} passed on base and raised {error['type']} on current code. "
                f"Changed statements in the traceback — {sites}."
            )
        locations = comparison.get("error_locations", {})
        for test, location in sorted(locations.items()):
            if test not in comparison["new_errors"]:
                lines.append(
                    f"  {test} — {comparison['call_errors'][test]} in the "
                    f"{location['version']} traceback at "
                    f"{location['path']}:{location['line']} (diagnostic only)."
                )
        for test, exits in comparison.get("early_exits", {}).items():
            for hint in exits:
                path = hint["path"]
                lines.append(
                    f"  {test} (test line {hint['test_lines'][0]}) reached the "
                    f"base {hint['kind']} at {path}:{hint['base_exit']} "
                    f"under the edited condition on base line {hint['base_condition']}. "
                    f"The current traceback includes {path}:{hint['current_frame']} "
                    "(replay hint only)."
                )
        for test, hint in comparison.get("asserted_literals", {}).items():
            lines.append(
                f"  {test} (test line {hint['test_line']}) compares a string "
                f"removed from {hint['path']}:{hint['base_line']}. "
                f"It reached a possible read on base line {hint['base_read']} "
                "(replay hint only)."
            )
        if comparison["selection_mismatch"]:
            lines.append("  The test selection or executed IDs differed.")
        if comparison.get("not_run"):
            lines.append(
                "  No paired test call for " + ", ".join(comparison["not_run"])
            )
        if result.get("test_inputs") == "base":
            base_only = set(comparison["base_failed"]) - set(result["failed_tests"])
            if base_only:
                lines.append(f"  Failed only on base — {', '.join(sorted(base_only))}")
        for key in (
            "failed_on_both",
            "collection_errors",
            "fixture_errors",
            "call_errors",
            "unmatched_assertions",
        ):
            items = sorted(comparison[key])
            if key == "call_errors":
                items = [test for test in items if test not in locations]
            if items:
                lines.append(f"  {key.replace('_', ' ')} — {', '.join(items)}")
    if "field_trace" in result:
        evidence = result["field_trace"]
        runs = "one extra run" if evidence["extra_runs"] else "no extra run"
        lines.append(f"Field trace — {evidence['status']}, {runs}.")
        for test, links in evidence["links"].items():
            for entry in links:
                sites = " -> ".join(
                    f"{entry[k][0]}:{entry[k][1]}" for k in ("write", "read", "error")
                )
                lines.append(
                    f"  {test} — {entry['field']} on the same object "
                    f"(write, read, error) — {sites}"
                )
        for test, reason in evidence.get("skipped", {}).items():
            lines.append(f"  {test} — skipped ({reason})")
    if "reduction" in result:
        reduction = result["reduction"]
        lines.append(
            f"File reduction — {reduction['status']}, "
            f"{len(reduction['trials'])} subsets tried, "
            f"{reduction['extra_runs']} extra runs."
        )
        if "kept" in reduction:
            lines.append(
                f"  Kept {len(reduction['kept'])} of {reduction['eligible']} "
                "implementation files for these tests."
            )
            for directory, outcome in reduction["without_siblings"].items():
                lines.append(f"  Without edits directly in {directory} — {outcome}")
            for name, outcome in reduction["without_file"].items():
                lines.append(f"  Without {name} — {outcome}")
            if reduction["budget_exhausted"]:
                lines.append("  Budget exhausted. Some combinations remain untested.")
    for key in ("isolation", "diagnosis"):
        for test, link in result.get(key, {}).get("return_links", {}).items():
            lines.append(
                f"  Replay hint for {test} at line {link['test_line']}: "
                f"call on line {link['call_line']} returned at "
                f"{link['path']}:{link['current_return']} (base line {link['base_return']})."
            )
    if "diagnosis" in result:
        from .diagnose import render_diagnosis

        lines.extend(render_diagnosis(result["diagnosis"]))
    if "import_pair" in result:
        from .import_pair import render_pair

        lines.extend(render_pair(result["import_pair"]))
    if "isolation" in result:
        isolation = result["isolation"]
        unit = {"groups": "groups", "single_then_groups": "candidates"}.get(
            isolation.get("mode"), "hunks"
        )
        tried = str(len(isolation["trials"]))
        if "eligible" in isolation:
            tried += f" of {isolation['eligible']} eligible"
        lines.append(
            f"Hunk isolation — {isolation['status']}, "
            f"{tried} {unit} tried, {isolation['extra_runs']} extra runs."
        )
        for index, trial in enumerate(isolation["trials"], 1):
            grouped = "hunks" in trial
            spans = " ".join(
                f"@@ -{h['base_start']},{h['base_count']} "
                f"+{h['current_start']},{h['current_count']} @@"
                for h in trial.get("hunks", [trial])
            )
            prefix = f"{index}. " if "combination" in isolation else ""
            lines.append(f"  {prefix}{trial['path']} {spans} — {trial['status']}")
            if grouped:
                lines.append(
                    f"    Group covers {len(trial['hunks'])} of "
                    f"{trial['file_hunks']} edits in this file."
                )
            for test in trial.get("failed_only_in_trial", []):
                lines.append(
                    f"    {test} passed both controls but failed in this trial."
                )
            for test in trial["tests"]:
                edit = "these hunks together" if grouped else "just this hunk"
                lines.append(
                    f"    Reverting {edit} restored the base outcome twice for {test}."
                )
        if "combination" in isolation:
            joint = isolation["combination"]
            lines.append(
                f"  Combined trials {joint['members']} — {joint['status']}, "
                f"{len(joint['runs'])} runs."
            )
            if joint["status"] == "reproduced":
                lines.append(
                    f"    Restored {len(joint['tests'])} base outcomes together."
                )
            for test in joint.get("lost", []):
                lines.append(f"    Lost the individual result for {test}.")
            for test in joint.get("failed_only_in_trial", []):
                lines.append(f"    {test} passed both controls but failed together.")
            for test in joint["additional"]:
                lines.append(
                    f"    Only together — restored the base result twice for {test}."
                )
    return "\n".join(lines)
