# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay current tests against two Python implementations in private copies."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from ..utils import is_test_file
from .snapshot import SnapshotError, git


def is_test_input(name: str) -> bool:
    return Path(name).name == "conftest.py" or is_test_file(name)


def prepare_pair(repo: Path, commit: str, current: Path, previous: Path) -> None:
    """Copy Git-visible files, replacing only Python implementation files.

    Never check out, stash, hard-link, or run Git in a copy. Current tests,
    fixtures and non-Python inputs must have the same bytes on both sides.
    Submodule directories are outside the parent repository's file list.
    """
    base = {}
    for item in git(repo, "ls-tree", "-r", "-z", commit).split("\0")[:-1]:
        header, name = item.split("\t", 1)
        mode, kind, oid = header.split()
        if name.endswith(".py") and not is_test_input(name) and kind == "blob":
            if mode == "120000":
                raise SnapshotError(f"Cannot compare linked Python input {name!r}")
            base[name] = (mode, oid)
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
            # unchanged file. Git object IDs include the blob header.
            raw = target.read_bytes()
            algorithm = "sha1" if len(oid) == 40 else "sha256"
            digest = hashlib.new(algorithm, usedforsecurity=False)
            digest.update(f"blob {len(raw)}\0".encode())
            digest.update(raw)
            if digest.hexdigest() != oid or bool(target.stat().st_mode & 0o111) != (
                mode == "100755"
            ):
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
