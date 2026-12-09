# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the person changed in their checkout and has not committed yet.

The desktop app shows it the way an agent editor's "Uncommitted" panel does:
each changed file, and its hunks against the last commit, new files included.
``status`` is the cheap part (which files, how), for marks in the file tree;
``changes`` adds the hunks. CodeNib's own folder (``.codenib/``) is left out.
Nothing here writes to the checkout.
"""

from __future__ import annotations

import os
import subprocess
from typing import Dict, List, Optional

from ..annotations.hunks import parse_patch

#: CodeNib's own files in a checkout, never the person's change.
_OWN = ".codenib/"
#: The most diff text read for one view, and per new file.
MAX_PATCH_BYTES = 1_500_000
MAX_NEW_FILE_BYTES = 200_000
#: How many new files have their text shown.
MAX_NEW_FILES = 60


class UncommittedError(RuntimeError):
    """The checkout cannot be read with git; the message says why."""


def _git(repo_dir: str, *args: str, ok=(0,)) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", repo_dir, *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UncommittedError(f"Could not run git: {exc}") from exc
    if done.returncode not in ok:
        raise UncommittedError(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


def _has_head(repo_dir: str) -> bool:
    try:
        _git(repo_dir, "rev-parse", "--verify", "--quiet", "HEAD")
        return True
    except UncommittedError:
        return False


_KINDS = {
    "M": "modified",
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "added",
    "T": "modified",
}


def status(repo_dir: str) -> Dict[str, object]:
    """Which files changed since the last commit, and how."""

    out = _git(repo_dir, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    files: List[Dict[str, str]] = []
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1  # the old name follows a rename or copy
        if path.startswith(_OWN):
            continue
        if code == "??":
            kind = "new"
        else:
            letter = code[1] if code[1] != " " else code[0]
            kind = _KINDS.get(letter, "modified")
        files.append({"path": path, "kind": kind})
    branch = _git(repo_dir, "branch", "--show-current").strip()
    return {"branch": branch, "files": sorted(files, key=lambda f: f["path"])}


def _new_file_patch(repo_dir: str, path: str) -> Optional[str]:
    full = os.path.join(repo_dir, path)
    try:
        if os.path.getsize(full) > MAX_NEW_FILE_BYTES:
            return None
    except OSError:
        return None
    # --no-index exits 1 when the files differ, which they always do here.
    return _git(
        repo_dir, "diff", "--no-color", "--no-index", "--", os.devnull, path, ok=(0, 1)
    )


def changes(repo_dir: str) -> Dict[str, object]:
    """The changed files and their hunks against the last commit."""

    state = status(repo_dir)
    patch = ""
    if _has_head(repo_dir):
        patch = _git(
            repo_dir,
            "diff",
            "HEAD",
            "--no-color",
            "--no-ext-diff",
            "-M",
            "--",
            ".",
            f":(exclude){_OWN}",
        )
    truncated = len(patch) > MAX_PATCH_BYTES
    patch = patch[:MAX_PATCH_BYTES]
    new = [f["path"] for f in state["files"] if f["kind"] == "new"]  # type: ignore[index]
    for path in new[:MAX_NEW_FILES]:
        if len(patch) > MAX_PATCH_BYTES:
            truncated = True
            break
        text = _new_file_patch(repo_dir, path)
        if text:
            patch += ("" if not patch or patch.endswith("\n") else "\n") + text
    files = parse_patch(patch) if patch else []
    hunks = [
        {**hunk.to_json(), "lines": hunk.lines} for diff in files for hunk in diff.hunks
    ]
    added = sum(int(h["added"]) for h in hunks)
    deleted = sum(int(h["deleted"]) for h in hunks)
    return {
        **state,
        "hunks": hunks,
        "added": added,
        "deleted": deleted,
        "truncated": truncated or len(new) > MAX_NEW_FILES,
    }
