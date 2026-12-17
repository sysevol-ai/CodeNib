# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Measure the changed Python lines exercised by one explicit pytest run."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ..utils import is_test_file
from .impact import added_lines
from .snapshot import SnapshotError, git, resolve_commit


def _snapshot(repo: Path, commit: str) -> tuple[str, dict[str, list[int]], list[str]]:
    """Bind the result to this base, diff and working bytes, including new tests."""
    diff = git(
        repo,
        "diff",
        "--unified=0",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--find-renames",
        commit,
        "--",
        "*.py",
    )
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
    for name in sorted(set(changed).union(untracked)):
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
        if is_test_file(name):
            skipped.append(name)
        elif name in changed:
            files[name] = sorted(changed[name])
        else:
            files[name] = list(range(1, len(raw.splitlines()) + 1))
    digest = hashlib.sha256(json.dumps([commit, diff, hashes]).encode()).hexdigest()
    return digest, files, skipped


def verify(
    repo: Path,
    base: str,
    pytest_args: list[str],
    *,
    python: str = sys.executable,
    recommended: bool = False,
) -> dict:
    """Run selected tests in a fresh interpreter and discard stale observations."""
    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    if recommended:
        from .report import run_guard, working_tree_digest

        plan = run_guard(repo, commit)
        targets = plan.pytest_targets()
        if not targets:
            raise SnapshotError(
                "Guard found no pytest targets. Select a test after --."
            )
        if working_tree_digest(repo, commit) != plan.diff_sha256:
            raise SnapshotError(
                "Changes moved while selecting tests. Run guard verify again."
            )
        pytest_args = [*pytest_args, *targets]
    if not pytest_args:
        raise SnapshotError(
            "Select pytest targets after --, for example -- tests/test_shop.py"
        )
    digest, files, skipped = _snapshot(repo, commit)
    result = {
        "base_commit": commit,
        "snapshot_sha256": digest,
        "pytest_args": pytest_args,
        "test_files": skipped,
        "pytest_exit_code": None,
    }
    if not files:
        return {**result, "status": "no_changed_source"}
    with tempfile.TemporaryDirectory(prefix="codenib-verify-") as directory:
        scratch = Path(directory)
        request, response = scratch / "lines.json", scratch / "observed.json"
        request.write_text(json.dumps(files), encoding="utf-8")
        # On a CodeNib checkout the observer can itself be changed source.
        # Trace events from its pytest callbacks belong to the runner, never
        # to the file under test. A real import of the latter still counts.
        probe = scratch / "probe.py"
        shutil.copyfile(Path(__file__).with_name("_pytest_probe.py"), probe)
        # Avoid stale bytecode and inherited coverage sessions. Leave the
        # project's pytest output on stderr so stdout can hold one JSON result.
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("COVERAGE_", "COV_CORE_"))
        }
        completed = subprocess.run(
            [
                python,
                "-B",
                "-X",
                f"pycache_prefix={scratch / 'cache'}",
                str(probe),
                str(request),
                str(response),
                *pytest_args,
            ],
            cwd=repo,
            stdout=sys.stderr,
            env=env,
        )
        result["pytest_exit_code"] = completed.returncode
        if _snapshot(repo, commit)[0] != digest:
            return {**result, "status": "stale"}
        if not response.is_file():
            raise SnapshotError(
                "The pytest process did not produce a coverage report. Check its output."
            )
        measured = json.loads(response.read_text(encoding="utf-8"))
    entries = measured["files"]
    if set(entries) != set(files):
        raise SnapshotError("The coverage report is incomplete.")
    counts = {
        key: sum(len(entry.get(key, ())) for entry in entries.values())
        for key in ("tests_by_line", "outside_tests", "missing", "excluded")
    }
    if completed.returncode:
        status = "pytest_failed"
    elif not measured["tests_run"]:
        status = "no_tests"
    elif any("error" in item for item in entries.values()):
        status = "incomplete"
    elif not (counts["tests_by_line"] + counts["outside_tests"] + counts["missing"]):
        status = "no_changed_statements"
    else:
        status = "measured"
    return {**result, **measured, "status": status, "counts": counts}


def render_verification(result: dict) -> str:
    lines = [f"Guard verification at {result['base_commit'][:12]} — {result['status']}"]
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
    return "\n".join(lines)
