# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Git facts about the checkouts of one repository.

Every worktree of a repository shares one git common directory, so any of
them can list the others and read what each has changed. Nothing here writes
to the repository.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

#: Trunk candidates, in order, when ``origin/HEAD`` names no branch.
_TRUNK_NAMES = ("main", "master", "trunk", "develop")


def git(cwd: Path | str, *args: str, timeout: float = 30.0) -> Optional[str]:
    """Run git in ``cwd``; stdout on success, ``None`` on any failure.

    An agent may be at work there. A look must not lock the index, a
    submodule's neither, or the agent's own git fails in that moment.
    """

    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
            capture_output=True,
            text=True,
            errors="surrogateescape",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


@dataclass(frozen=True)
class Worktree:
    """One checkout, as ``git worktree list --porcelain`` reports it."""

    path: Path
    head: str  # "" before the first commit
    branch: str  # short name; "" when detached
    main: bool  # the repository's main worktree, listed first
    prunable: bool = False
    bare: bool = False

    @property
    def label(self) -> str:
        return self.branch or self.path.name


def toplevel(cwd: Path | str) -> Optional[Path]:
    out = git(cwd, "rev-parse", "--show-toplevel")
    return Path(out.strip()).resolve() if out and out.strip() else None


def common_dir(cwd: Path | str) -> Optional[Path]:
    """The git directory every worktree of the repository shares."""

    out = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out.strip()).resolve() if out and out.strip() else None


def parse_worktrees(text: str) -> list[Worktree]:
    found: list[Worktree] = []
    block: dict[str, str] = {}

    def flush() -> None:
        if "worktree" in block:
            branch = block.get("branch", "")
            if branch.startswith("refs/heads/"):
                branch = branch[len("refs/heads/") :]
            found.append(
                Worktree(
                    path=Path(block["worktree"]),
                    head=block.get("HEAD", ""),
                    branch=branch,
                    main=not found,
                    prunable="prunable" in block,
                    bare="bare" in block,
                )
            )
        block.clear()

    for line in text.splitlines():
        if not line.strip():
            flush()
            continue
        key, _, value = line.partition(" ")
        block[key] = value
    flush()
    return found


def worktrees(cwd: Path | str) -> list[Worktree]:
    out = git(cwd, "worktree", "list", "--porcelain")
    return parse_worktrees(out) if out else []


def ref_exists(cwd: Path | str, ref: str) -> bool:
    return git(cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is not None


def trunk_refs(cwd: Path | str) -> list[str]:
    """The refs that count as the trunk: the local branch and its remote copy.

    ``origin/HEAD`` names the trunk when it is set. Both the local branch and
    ``origin/<branch>`` are returned when they exist, because a local trunk can
    lag the remote one and a branch made from the newer one must not be
    charged with the commits in between.
    """

    name = ""
    out = git(cwd, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if out and out.strip().startswith("origin/"):
        name = out.strip()[len("origin/") :]
    if not name:
        for candidate in _TRUNK_NAMES:
            if ref_exists(cwd, candidate) or ref_exists(cwd, f"origin/{candidate}"):
                name = candidate
                break
    if not name:
        return []
    return [ref for ref in (name, f"origin/{name}") if ref_exists(cwd, ref)]


def is_ancestor(cwd: Path | str, older: str, newer: str) -> bool:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), "merge-base", "--is-ancestor", older, newer],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def merge_base(cwd: Path | str, left: str, right: str) -> Optional[str]:
    out = git(cwd, "merge-base", left, right)
    return out.strip() if out and out.strip() else None


def best_base(cwd: Path | str, head: str, refs: list[str]) -> Optional[str]:
    """The newest merge base of ``head`` with any trunk ref."""

    best: Optional[str] = None
    for ref in refs:
        base = merge_base(cwd, head, ref)
        if base is None:
            continue
        if best is None or (base != best and is_ancestor(cwd, best, base)):
            best = base
    return best


#: In a worktree's git directory: the commit its own work starts from, when it
#: was made with edits its checkout had not committed (``codenib.annotations``).
START = "codenib-start"


def given_edits(path: Path | str) -> str:
    """The commit with the uncommitted edits this worktree was made with; ""
    when it was made with none."""

    folder = (git(path, "rev-parse", "--absolute-git-dir") or "").strip()
    try:
        return (Path(folder) / START).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


#: In a worktree's git folder: the worktrees whose work is kept from its agent,
#: one a line. They do the same task, for the person to compare.
APART = "codenib-apart"


def apart_from(path: Path | str) -> list[Path]:
    """The worktrees whose work an agent in this one is not told of."""

    folder = (git(path, "rev-parse", "--absolute-git-dir") or "").strip()
    if not folder:
        return []
    try:
        lines = (Path(folder) / APART).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [Path(line) for line in lines if line]


def same_as_in(path: Path | str, commit: str, file: str) -> bool:
    """Whether a checkout's ``file`` is what it is in ``commit``."""

    then = git(path, "rev-parse", "-q", "--verify", f"{commit}:{file}")
    now = git(path, "hash-object", "--path", file, "--", file)
    return bool(then and now) and then == now


def start_of(path: Path | str, base: str) -> str:
    """``base``, or the commit with the edits this worktree was made with,
    which are its checkout's work and not its own."""

    start = given_edits(path)
    if not start:
        return base
    parent = (git(path, "rev-parse", "-q", "--verify", f"{start}^") or "").strip()
    return start if parent == base else base


def content_merged(cwd: Path | str, head: str, trunk: str) -> bool:
    """Whether ``trunk`` already contains everything ``head`` changes.

    True for a squash or rebase merge too, where ``head`` itself is not an
    ancestor of the trunk: merging it would leave the trunk's tree unchanged.
    """

    if is_ancestor(cwd, head, trunk):
        return True
    out = git(cwd, "merge-tree", "--write-tree", trunk, head)
    tree = git(cwd, "rev-parse", f"{trunk}^{{tree}}")
    if not out or not tree:
        return False
    return out.splitlines()[0].strip() == tree.strip()


def working_diff(path: Path | str, base: str) -> Optional[str]:
    """``git diff -U0`` from ``base`` to the working tree of one checkout."""

    # Else it writes the index where a file is newer but the same, and takes
    # the lock for that whatever GIT_OPTIONAL_LOCKS says.
    look = ("-c", "diff.autoRefreshIndex=false", "diff")
    return git(path, *look, "-U0", "--no-color", "--no-ext-diff", "-M", base, "--")


def merge_heads(path: Path | str) -> list[str]:
    """The commits a merge in progress in one checkout is bringing in."""

    top = git(path, "rev-parse", "--git-path", "MERGE_HEAD")
    if not top:
        return []
    merge_head = Path(top.strip())
    if not merge_head.is_absolute():
        merge_head = Path(path) / merge_head
    try:
        return merge_head.read_text().split()
    except OSError:
        return []


def uncommitted(path: Path | str) -> Optional[set[str]]:
    """Files changed in the working tree or index of one checkout since HEAD."""

    out = git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if out is None:
        return None
    files = set()
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        files.add(entry[3:])
        if entry[0] in "RC":
            i += 1  # the old name of a rename or copy follows
    return files


def untracked(path: Path | str) -> list[str]:
    out = git(path, "ls-files", "--others", "--exclude-standard", "-z")
    return [name for name in (out or "").split("\0") if name]


def short(commit: str) -> str:
    return commit[:10]


__all__ = [
    "Worktree",
    "best_base",
    "common_dir",
    "content_merged",
    "git",
    "is_ancestor",
    "merge_base",
    "parse_worktrees",
    "ref_exists",
    "short",
    "start_of",
    "toplevel",
    "trunk_refs",
    "untracked",
    "working_diff",
    "worktrees",
]
