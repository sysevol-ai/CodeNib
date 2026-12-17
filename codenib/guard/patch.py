# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Export a passing diagnosis as a Git patch against the working implementation."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .compare import is_test_input, python_digest
from .snapshot import SnapshotError


def destination(repo: Path, path: Path) -> Path:
    target = path.parent.resolve(strict=True) / path.name
    if target.is_relative_to(repo) or target.exists() or target.is_symlink():
        raise SnapshotError("--write-patch requires a new file outside the checkout.")
    return target


def _git(root, *args, patch=None):
    # The inputs are disposable directories. Never inherit a caller's index,
    # diff drivers or Git configuration when comparing or applying raw bytes.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CEILING_DIRECTORIES=str(root.parent),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_ATTR_NOSYSTEM="1",
    )
    p = subprocess.run(
        ["git", *args], cwd=root, env=env, input=patch, capture_output=True
    )
    if p.returncode != (1 if args[0] == "diff" else 0):
        detail = p.stderr.decode("utf-8", "replace").strip()[:300]
        raise SnapshotError(f"Cannot verify the candidate patch ({args[0]}). {detail}")
    return p.stdout


def _project(root, folder, names):
    folder.mkdir()
    for name in names:
        source = root / name
        if (
            not name.endswith(".py")
            or is_test_input(name)
            or Path(name).is_absolute()
            or source.resolve() != source
        ):
            raise SnapshotError("Expected regular Python implementation paths.")
        if source.is_file():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def build_patch(current, winner, files, expected):
    """Diff the selected paths, then verify against the full Python tree."""
    if python_digest(winner) != expected:
        raise SnapshotError("The passing candidate changed before export.")
    with tempfile.TemporaryDirectory(prefix="codenib-patch-") as work:
        root = Path(work).resolve()
        _project(current, root / "a", files)
        _project(winner, root / "b", files)
        patch = _git(
            root,
            "diff",
            "--no-index",
            "--no-prefix",
            "--binary",
            "--full-index",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--",
            "a",
            "b",
        )
        # Restore unchanged inputs only after generating the diff. Never
        # apply a patch to either input, even when the caller owns both.
        replay = root / "a"
        for source in current.rglob("*.py"):
            path = source.relative_to(current)
            if path.as_posix() not in files:
                target = replay / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        _git(replay, "apply", "--whitespace=nowarn", "-", patch=patch)
        if python_digest(replay) != expected:
            raise SnapshotError("Applied patch differs from the tested Python sources.")
        return patch


def publish(target, patch, files, stage, expected, refinement):
    """The destination becomes visible at link creation, only after close.

    Another writer winning the name leaves their file intact. The exporting
    process owns and removes its private staging directory on either path.
    """
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        private = Path(directory) / "candidate.patch"
        with open(
            private, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as stream:
            stream.write(patch)
        os.link(private, target)
    return dict(
        status="written",
        path=str(target),
        sha256=hashlib.sha256(patch).hexdigest(),
        files=sorted(files),
        stage=stage,
        python_sha256=expected,
        refinement=refinement,
    )
