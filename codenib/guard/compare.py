# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay one set of tests against two Python implementations in private copies."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from ..utils import is_test_file
from .snapshot import SnapshotError, _extract, git, source_diff


def is_test_input(name: str) -> bool:
    return Path(name).name == "conftest.py" or is_test_file(name)


def python_diff(repo: Path, commit: str) -> str:
    """Use the same zero-context hunks for planning and measurement."""
    return source_diff(repo, commit, "*.py")


def _python_blobs(repo: Path, commit: str):
    for item in git(repo, "ls-tree", "-r", "-z", commit).split("\0")[:-1]:
        header, name = item.split("\t", 1)
        mode, kind, oid = header.split()
        if name.endswith(".py") and kind == "blob":
            if mode == "120000":
                raise SnapshotError(f"Cannot compare linked Python input {name!r}")
            yield name, (mode, oid)


def _matches_blob(path: Path, oid: str) -> bool:
    # Git hashes the blob header together with its payload.
    raw = path.read_bytes()
    digest = hashlib.new("sha1" if len(oid) == 40 else "sha256", usedforsecurity=False)
    digest.update(f"blob {len(raw)}\0".encode())
    digest.update(raw)
    return digest.hexdigest() == oid


def _changed_files(repo: Path, commit: str, pattern: str) -> set[str]:
    changed = git(
        repo, "diff", "--name-only", "--no-renames", "-z", commit, "--", pattern
    )
    new = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", pattern)
    return set((changed + new).split("\0")[:-1])


def changed_python_files(repo: Path, commit: str) -> set[str]:
    """Include both paths of a rename so a moved test cannot appear untouched."""
    return _changed_files(repo, commit, "*.py")


def changed_non_python_files(repo: Path, commit: str) -> list[str]:
    """Inventory Git-visible edits that a Python pair does not vary."""
    return sorted(_changed_files(repo, commit, ":(exclude)*.py"))


def prepare_base(repo: Path, commit: str, previous: Path) -> None:
    """Extract the pinned tests and implementation and check Python blob identity."""
    previous.mkdir()
    try:
        _extract(repo, commit, previous)
    except tarfile.TarError as exc:
        raise SnapshotError(f"Cannot extract the base archive: {exc}") from exc
    # export-ignore and export-subst can silently omit or rewrite tests.
    for name, (_, oid) in _python_blobs(repo, commit):
        path = previous / name
        if not path.is_file() or not _matches_blob(path, oid):
            raise SnapshotError(f"Base archive does not reproduce {name!r}")


def prepare_original_pair(
    repo: Path, commit: str, previous: Path, current: Path
) -> None:
    """Start both runs from the base archive. Overlay only Python implementation edits."""
    prepare_base(repo, commit, previous)
    shutil.copytree(previous, current, symlinks=True)
    # Expand renames into deletion and addition, including moves between
    # implementation and test directories. Keep base fixtures and config.
    for name in sorted(changed_python_files(repo, commit)):
        if is_test_input(name):
            continue
        source, target = repo / name, current / name
        if source.resolve() != source or target.resolve() != target:
            raise SnapshotError(f"Cannot replay linked Python input {name!r}")
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        else:
            target.unlink(missing_ok=True)


def prepare_pair(repo: Path, commit: str, current: Path, previous: Path) -> None:
    """Copy Git-visible files, replacing only Python implementation files.

    Never check out, stash, hard-link, or run Git in a copy. Current tests,
    fixtures and non-Python inputs must have the same bytes on both sides.
    Submodule directories are outside the parent repository's file list.
    """
    base = {
        name: blob
        for name, blob in _python_blobs(repo, commit)
        if not is_test_input(name)
    }
    current.mkdir()
    previous.mkdir()
    visible = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for name in sorted(set(visible.split("\0")[:-1])):
        source = repo / name
        if source.is_symlink() or not source.resolve().is_relative_to(repo):
            raise SnapshotError(f"Cannot compare linked input {name!r}")
        if not source.is_file():
            continue
        target = current / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(source, target)
        if name.endswith(".py") and not is_test_input(name):
            if name not in base:
                continue
            mode, oid = base[name]
            # Reuse identical bytes without starting one Git process per
            # unchanged file.
            if not _matches_blob(target, oid) or bool(
                target.stat().st_mode & 0o111
            ) != (mode == "100755"):
                continue
            del base[name]
        dest = previous / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(target, dest)
    for name, (mode, oid) in base.items():
        dest = previous / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(git(repo, "cat-file", "blob", oid, binary=True))
        if mode == "100755":
            dest.chmod(0o755)


def python_sources(repo: Path, commit: str, names=None):
    """Read regular Python blobs in digest order, optionally filtering Git paths.

    Ask by object ID so newlines and non-ASCII names never enter the batch
    protocol. Use Path ordering just like the private checkout's digest.
    """
    entries = sorted(_python_blobs(repo, commit), key=lambda item: Path(item[0]))
    with subprocess.Popen(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        assert proc.stdin is not None and proc.stdout is not None
        for name, (_, oid) in entries:
            if names is not None and name not in names:
                continue
            key = oid.encode("ascii")
            proc.stdin.write(key + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if (
                len(header) != 3
                or header[:2] != [key, b"blob"]
                or not header[2].isdigit()
            ):
                raise SnapshotError(f"Cannot read the base Python blob for {name!r}.")
            size = int(header[2])
            data = proc.stdout.read(size)
            if len(data) != size or proc.stdout.read(1) != b"\n":
                raise SnapshotError(f"Incomplete base Python blob for {name!r}.")
            yield name, data
    if proc.returncode:
        raise SnapshotError("Git could not verify the base Python inputs.")


def committed_python_digest(repo: Path, commit: str) -> str:
    """Reproduce python_digest from Git blobs without exporting the repository."""
    digest = hashlib.sha256()
    for name, data in python_sources(repo, commit):
        digest.update(os.fsencode(Path(name)) + b"\0")
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def python_digest(root: Path, *, tests_from: Path | None = None) -> str:
    """Hash relative paths and bytes, optionally pairing code with pinned tests."""

    def sources():
        for path in root.rglob("*.py"):
            name = path.relative_to(root)
            if tests_from is None or not is_test_input(name.as_posix()):
                yield name, path
        if tests_from is not None:
            for path in tests_from.rglob("*.py"):
                name = path.relative_to(tests_from)
                if is_test_input(name.as_posix()):
                    yield name, path

    digest = hashlib.sha256()
    for name, path in sorted(sources()):
        if path.is_symlink() or not path.is_file():
            raise SnapshotError("Python inputs must be regular files")
        digest.update(os.fsencode(name) + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _missing_targets(targets, now, old, paired):
    """Check the requested IDs even when both pytest runs filtered the same test."""
    expected = {name.removeprefix("./") for name in targets}
    selected = set()
    missing = set()
    for run in (now, old):
        for node, _ in run["selection"]:
            # A bare function or method can select several parameters. Keep
            # brackets in file names and exact recorded parameter IDs intact.
            path, _, name = node.partition("::")
            target = node if node in expected else path + "::" + name.partition("[")[0]
            if target in expected:
                selected.add(target)
                if node not in paired:
                    missing.add(node)
    return sorted(missing | (expected - selected))


def compare_runs(
    current: dict,
    previous: dict,
    base_exit: int,
    *,
    check_regressions: bool = False,
    current_exit: int = 0,
    targets: tuple[str, ...] = (),
) -> dict:
    """Pair exact test IDs. An import or fixture error cannot be a witness."""
    now = current.pop("run")
    old = previous["run"]
    shared = {}
    paired = set(now["calls"]).intersection(old["calls"])
    not_run = _missing_targets(targets, now, old, paired) if targets else []
    for name, tests in now["changed_tests"].items():
        for test in paired.intersection(tests, old["file_tests"].get(name, ())):
            shared.setdefault(test, set()).add(name)
    # Removed statements have no coordinates in the current implementation.
    # Require the very same test call to reach the file there. A prior
    # recording, a fixture or an import cannot substitute for either run.
    deletion_hits = {}
    for name, entry in previous["files"].items():
        live = paired.intersection(now["file_tests"].get(name, ()))
        for line, tests in entry.get("tests_by_line", {}).items():
            for test in live.intersection(tests):
                shared.setdefault(test, set()).add(name)
                deletion_hits.setdefault(test, {}).setdefault(name, []).append(
                    int(line)
                )
    mismatch = (
        now["selection"] != old["selection"]
        or now["calls"] != old["calls"]
        or len(set(now["calls"])) != len(now["calls"])
    )
    comparable = (
        not mismatch
        and base_exit in (0, 1)
        and not old["fixture_errors"]
        and not old["collection_errors"]
        and current_exit in (0, 1)
        and not now["fixture_errors"]
        and not now["collection_errors"]
        and all("error" not in v for v in previous["files"].values())
    )
    observed, control = (now, old) if check_regressions else (old, now)
    failed = set(observed["failed"])
    control_failed = set(control["failed"])
    failed_on_both = failed.intersection(control_failed)
    assertions = {
        name: line for name, line in observed["assertions"].items() if name in failed
    }
    # A deleted operand may have no independent trace event. Keep the
    # closest traceback frame in an edited file as a diagnostic only.
    edited = current["files"].keys() | previous["files"].keys()
    locations = {}
    for test, frames in observed["error_frames"].items():
        if test not in failed:
            continue
        for path, line in reversed(frames):
            if path in edited:
                locations[test] = {
                    "version": "current" if check_regressions else "base",
                    "path": path,
                    "line": line,
                }
                break
    witnesses = {}
    new_errors = {}
    observed_exit = current_exit if check_regressions else base_exit
    if comparable and observed_exit == 1:
        passed = set(control["passed"]) - control_failed
        for test in assertions:
            if test in shared and test in passed:
                witnesses[test] = sorted(shared[test])
        if check_regressions:
            for test in passed.intersection(shared, failed, now["call_errors"]):
                frames = {
                    path: lines
                    for path, lines in now["changed_error_lines"].get(test, {}).items()
                    if path in shared[test]
                }
                if frames:
                    new_errors[test] = {
                        "type": now["call_errors"][test],
                        "changed_lines": frames,
                    }
    status = "inconclusive"
    if witnesses:
        status = "new_failure" if check_regressions else "distinguished"
    elif new_errors:
        status = "new_error"
    elif (
        comparable
        and shared
        and not not_run
        and base_exit == current_exit == 0
        and not (failed or control_failed)
    ):
        status = "both_passed"
    return {
        "status": status,
        "base_pytest_exit_code": base_exit,
        "base_tests_run": len(old["calls"]),
        "paired_with_execution": len(shared),
        "deletion_hits": deletion_hits,
        "selection_mismatch": mismatch,
        "not_run": not_run,
        "witnesses": witnesses,
        "new_errors": new_errors,
        "assertion_lines": assertions,
        "failed_on_both": sorted(failed_on_both),
        "base_failed": sorted(set(old["failed"])),
        "unmatched_assertions": sorted(
            assertions.keys() - witnesses.keys() - failed_on_both
        ),
        "call_errors": {
            k: v for k, v in observed["call_errors"].items() if k in failed
        },
        "error_locations": locations,
        "collection_errors": sorted(
            set(old["collection_errors"] + now["collection_errors"])
        ),
        "fixture_errors": sorted(set(old["fixture_errors"] + now["fixture_errors"])),
    }
