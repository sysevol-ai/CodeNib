# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The code a person is looking at: the checkout the Wiki was built from,
another worktree of it, or a branch that no worktree has checked out.

The window names it with a short text, ``at``:

- ``""``: the Wiki's own checkout;
- an absolute path: a worktree that ``git worktree list`` names, never any
  other folder, so a request cannot read outside the repository;
- ``branch:<name>``: a local branch, or a remote one as ``origin/x``. Its
  files are read from git: no worktree is made, and nothing is written.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

BRANCH = "branch:"
MAX_BRANCHES = 500
#: Branches CodeNib makes for its own change tasks, listed with those tasks.
_TASK_BRANCH = "codenib/task-"
_NAME = re.compile(r"\A[^\s~^:?*\[\\\x00-\x1f\x7f-][^\s~^:?*\[\\\x00-\x1f\x7f]*\Z")


class PlaceError(ValueError):
    """The worktree or branch is not there; the message says so."""


@dataclass(frozen=True)
class Place:
    #: The Wiki's own checkout.
    repo: Path
    #: The folder its files are in; None for a branch read from git.
    folder: Optional[Path]
    #: A branch's name and the commit it points to now; else "".
    branch: str = ""
    commit: str = ""

    @property
    def is_source(self) -> bool:
        return self.folder == self.repo


def _git(repo: Path | str, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PlaceError(f"Could not run git: {exc}") from exc
    if done.returncode != 0:
        raise PlaceError(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


def worktrees(repo: Path | str) -> List[Path]:
    """Every checkout of the repository, the main one first."""

    return [
        Path(line[len("worktree ") :])
        for line in _git(repo, "worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]


def branch_commit(repo: Path | str, name: str) -> str:
    """The commit a local or remote branch points to; "" when there is none."""

    if not _NAME.match(name) or ".." in name or "@{" in name:
        return ""
    for kind in ("heads", "remotes"):
        ref = f"refs/{kind}/{name}^{{commit}}"
        try:
            return _git(repo, "rev-parse", "--verify", "--quiet", ref).strip()
        except PlaceError:
            continue
    return ""


def resolve(repo: Path | str, at: str = "") -> Place:
    """The place ``at`` names; ``PlaceError`` when it is not one."""

    repo = Path(repo)
    at = str(at or "").strip()
    if not at:
        return Place(repo, repo)
    if at.startswith(BRANCH):
        name = at[len(BRANCH) :]
        commit = branch_commit(repo, name)
        if not commit:
            raise PlaceError(f"There is no branch {name} in this repository")
        return Place(repo, None, name, commit)
    target = os.path.realpath(at)
    if target == os.path.realpath(repo):
        return Place(repo, repo)
    for folder in worktrees(repo):
        if os.path.realpath(folder) == target and folder.is_dir():
            return Place(repo, folder)
    raise PlaceError(f"{at} is not a worktree of this repository")


def branch_worktree(repo: Path | str, name: str) -> Optional[Path]:
    """The worktree that has a branch checked out, if one does. For a remote
    branch, which is never checked out itself: the worktree of a local branch
    that follows it, as one made from it does."""

    if not branch_commit(repo, name):
        return None
    listed = _git(
        repo,
        "for-each-ref",
        "--format=%(refname)%00%(upstream)%00%(worktreepath)",
        "refs/heads",
    )
    rows = [line.split("\0") for line in listed.splitlines()]
    # A task's branch follows what its checkout follows, and is not one's own.
    rows = [row for row in rows if not row[0].startswith("refs/heads/codenib/task-")]
    local, remote = f"refs/heads/{name}", f"refs/remotes/{name}"
    if any(ref == local for ref, _, _ in rows):
        found = [tree for ref, _, tree in rows if ref == local]
    else:
        # Of several that follow it, the one of the same name.
        same = "refs/heads/" + name.split("/", 1)[-1]
        following = [(ref != same, tree) for ref, up, tree in rows if up == remote]
        found = [tree for _, tree in sorted(following)]
    return next((Path(tree) for tree in found if tree and Path(tree).is_dir()), None)


def files(place: Place) -> List[str]:
    """Its files: tracked and new ones in a worktree (ignored ones left out),
    a branch's as committed."""

    if place.folder is None:
        listed = _git(
            place.repo,
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            "--full-tree",
            place.commit,
        )
        return sorted(p for p in listed.split("\0") if p)
    listed = _git(
        place.folder, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    )
    root = str(place.folder)
    return sorted(
        p
        for p in set(listed.split("\0"))
        # A file deleted but not committed is still in git's list.
        if p and os.path.isfile(os.path.join(root, p))
    )


def branches(repo: Path | str) -> List[Dict[str, str]]:
    """Local and remote branches, the latest commit first. One that a worktree
    has checked out names it; a remote one that only repeats a local branch
    is left out."""

    form = "%00".join(
        (
            "%(refname)",
            "%(objectname)",
            "%(committerdate:iso-strict)",
            "%(subject)",
            "%(worktreepath)",
            "%(symref)",
        )
    )
    listed = _git(
        repo,
        "for-each-ref",
        "--sort=-committerdate",
        f"--format={form}",
        "refs/heads",
        "refs/remotes",
    )
    rows = []
    local: Dict[str, str] = {}
    for line in listed.splitlines():
        parts = line.split("\0")
        if len(parts) != 6 or parts[5]:
            continue  # origin/HEAD only points at another branch
        ref, commit, date, subject, worktree, _ = parts
        remote = ref.startswith("refs/remotes/")
        name = ref.split("/", 2)[2]
        if name.startswith(_TASK_BRANCH):
            continue
        if not remote:
            local[name] = commit
        rows.append((remote, name, commit, date, subject, worktree))
    found = []
    for remote, name, commit, date, subject, worktree in rows:
        if remote:
            short = name.split("/", 1)[-1]
            if short.startswith(_TASK_BRANCH) or local.get(short) == commit:
                continue
        found.append(
            {
                "name": name,
                "commit": commit,
                "date": date,
                "subject": subject,
                "worktree": worktree,
            }
        )
    return found[:MAX_BRANCHES]
