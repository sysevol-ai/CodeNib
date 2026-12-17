# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay one set of tests against two Python implementations in private copies."""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
from pathlib import Path

from ..utils import is_test_file
from .snapshot import SnapshotError, _extract, git


def is_test_input(name: str) -> bool:
    return Path(name).name == "conftest.py" or is_test_file(name)


def python_diff(repo: Path, commit: str) -> str:
    """Use the same zero-context hunks for planning and measurement."""
    return git(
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


def prepare_original_pair(
    repo: Path, commit: str, previous: Path, current: Path
) -> None:
    """Start both runs from the base archive. Overlay only Python implementation edits."""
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
    shutil.copytree(previous, current, symlinks=True)
    # Expand renames into deletion and addition, including moves between
    # implementation and test directories. Keep base fixtures and config.
    changed = git(
        repo, "diff", "--name-only", "--no-renames", "-z", commit, "--", "*.py"
    )
    new = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", "*.py")
    for name in sorted(set((changed + new).split("\0")[:-1])):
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


def python_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():
            raise SnapshotError("Python inputs must be regular files")
        digest.update(os.fsencode(path.relative_to(root)) + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def compare_runs(current: dict, previous: dict, base_exit: int) -> dict:
    """Pair exact test IDs. An import or fixture error cannot be a witness."""
    now = current.pop("run")
    old = previous["run"]
    shared = {}
    paired = set(now["calls"]).intersection(old["calls"])
    for name, tests in now["file_tests"].items():
        for test in paired.intersection(tests, old["file_tests"].get(name, ())):
            shared.setdefault(test, set()).add(name)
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
        and not now["failed"]
        and not now["fixture_errors"]
        and not now["collection_errors"]
    )
    failed = set(old["failed"])
    assertions = {
        name: line for name, line in old["assertions"].items() if name in failed
    }
    witnesses = {}
    if comparable and base_exit == 1:
        for test in assertions:
            if test in shared:
                witnesses[test] = sorted(shared[test])
    status = "inconclusive"
    if witnesses:
        status = "distinguished"
    elif comparable and shared and base_exit == 0 and not old["failed"]:
        status = "both_passed"
    return {
        "status": status,
        "base_pytest_exit_code": base_exit,
        "base_tests_run": len(old["calls"]),
        "paired_with_execution": len(shared),
        "selection_mismatch": mismatch,
        "witnesses": witnesses,
        "assertion_lines": assertions,
        "unmatched_assertions": sorted(assertions.keys() - witnesses.keys()),
        "call_errors": {k: v for k, v in old["call_errors"].items() if k in failed},
        "collection_errors": old["collection_errors"],
        "fixture_errors": old["fixture_errors"],
    }
