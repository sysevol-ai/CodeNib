# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the person changed in their checkout and has not committed yet.

The desktop app shows it the way an agent editor's "Uncommitted" panel does:
each changed file, and its hunks against the last commit, new files included.
``status`` is the cheap part (which files, how), for marks in the file tree;
``changes`` adds the hunks. ``branch_changes`` is the wider view: everything
the branch changes since it left the default branch, uncommitted edits
included. CodeNib's own folder (``.codenib/``) is left out. Nothing here
writes to the checkout.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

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


def _git(
    repo_dir: str,
    *args: str,
    ok=(0,),
    input: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", repo_dir, *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            input=input,
            env={
                **os.environ,
                "GIT_OPTIONAL_LOCKS": "0",
                "LC_ALL": "C",
                **(env or {}),
            },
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


def _diff(repo_dir: str, base: str) -> str:
    return _git(
        repo_dir,
        "diff",
        base,
        "--no-color",
        "--no-ext-diff",
        "-M",
        "--",
        ".",
        f":(exclude){_OWN}",
    )


def changes(repo_dir: str, base: str = "HEAD") -> Dict[str, object]:
    """The changed files and their hunks against the last commit, or the hunks
    against another one."""

    state = status(repo_dir)
    patch = _diff(repo_dir, base) if _has_head(repo_dir) else ""
    return _with_hunks(repo_dir, state, patch)


def _with_hunks(
    repo_dir: str, state: Dict[str, object], patch: str
) -> Dict[str, object]:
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


def _verified(repo_dir: str, ref: str) -> bool:
    try:
        _git(repo_dir, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        return True
    except UncommittedError:
        return False


def default_branch(repo_dir: str) -> Optional[str]:
    """The branch work goes back to: what origin's HEAD names, else the
    usual names, remote first; None when there is none."""

    names: List[str] = []
    try:
        ref = _git(repo_dir, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
        names.append(ref.strip().replace("refs/remotes/", "", 1))
    except UncommittedError:
        pass
    names += ["origin/main", "origin/master", "main", "master"]
    for name in names:
        if name and _verified(repo_dir, name):
            return name
    return None


#: How many of the branch's own commits are listed.
MAX_COMMITS = 30


def _name_status(repo_dir: str, base: str) -> List[Dict[str, str]]:
    out = _git(
        repo_dir,
        "diff",
        "--name-status",
        "-z",
        "-M",
        base,
        "--",
        ".",
        f":(exclude){_OWN}",
    )
    parts = out.split("\0")
    files: List[Dict[str, str]] = []
    i = 0
    while i < len(parts):
        code = parts[i]
        i += 1
        if not code:
            continue
        if code[0] in "RC":
            path = parts[i + 1] if i + 1 < len(parts) else ""
            i += 2
        else:
            path = parts[i] if i < len(parts) else ""
            i += 1
        if path:
            files.append({"path": path, "kind": _KINDS.get(code[0], "modified")})
    return files


def _base(repo_dir: str, against: str) -> str:
    """The commit the edits are compared with; "" when there is none."""

    if not _has_head(repo_dir):
        return ""
    if against != "branch":
        return "HEAD"
    target = default_branch(repo_dir)
    return _git(repo_dir, "merge-base", "HEAD", target).strip() if target else ""


def changed_patch(repo_dir: str, against: str = "head") -> str:
    """The diff of the uncommitted edits, or with ``against="branch"`` of
    everything since the branch left the default branch; "" when there is
    nothing to compare with. New files are not in it: no doc links to them."""

    base = _base(repo_dir, against)
    return _diff(repo_dir, base)[:MAX_PATCH_BYTES] if base else ""


#: Files read about the programs a repository has, changed or not.
_PROGRAM_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "__main__.py")


class BeforeEdits:
    """The checkout as it was before the edits, in ``folder``.

    Writing out a whole repository takes longer than everything else done with
    it, so ``folder`` starts with the files the edits touch and those that
    name its programs; ``complete`` adds the rest. Nothing is written to the
    checkout or its git folder."""

    def __init__(self, repo_dir: str, base: str, temp: str) -> None:
        self.folder = Path(temp) / "tree"
        self.folder.mkdir()
        self._repo_dir, self._base = repo_dir, base
        self._env = {"GIT_INDEX_FILE": os.path.join(temp, "index")}
        self._listed = _git(repo_dir, "ls-tree", "-r", "-z", "--full-tree", base)
        self._files = [
            path
            for meta, _, path in (e.partition("\t") for e in self._listed.split("\0"))
            if path and not meta.startswith("160000")  # a submodule is no file
        ]
        changed = _git(repo_dir, "diff", "--name-only", "--no-renames", "-z", base)
        touched = set(changed.split("\0"))
        _git(repo_dir, "read-tree", base, env=self._env)
        self._written = {
            path
            for path in self._files
            if path in touched or path.rsplit("/", 1)[-1] in _PROGRAM_FILES
        }
        self._write(sorted(self._written))

    def _write(self, paths: List[str]) -> None:
        if paths:
            _git(
                self._repo_dir,
                "checkout-index",
                "-z",
                "--stdin",
                f"--prefix={self.folder}{os.sep}",
                env=self._env,
                input="".join(f"{path}\0" for path in paths),
            )

    def complete(self) -> None:
        """Add the other files, and let git there list them all."""

        rest: List[str] = []
        made = set()
        for path in self._files:
            if path in self._written:
                continue
            # Unchanged, so the checkout's copy is it, and copying that is
            # several times quicker than having git write it.
            source = os.path.join(self._repo_dir, path)
            target = self.folder / path
            if target.parent not in made:
                target.parent.mkdir(parents=True, exist_ok=True)
                made.add(target.parent)
            try:
                if not os.path.islink(source):
                    shutil.copyfile(source, target)
                    continue
            except OSError:
                pass  # not in the checkout: git writes it
            rest.append(path)
        self._write(rest)
        self._written.update(self._files)
        _git(str(self.folder), "init", "-q")
        _git(
            str(self.folder),
            "update-index",
            "-z",
            "--index-info",
            input=self._listed,
        )


@contextmanager
def before_edits(
    repo_dir: str, against: str = "head"
) -> Iterator[Tuple[Optional[BeforeEdits], List[Dict[str, object]]]]:
    """``(before, hunks)``: the files as they were before the edits, which
    last as long as the block, and the edits' hunks. ``before`` is None when
    nothing changed."""

    base = _base(repo_dir, against)
    state = status(repo_dir) if base else {"files": []}
    patch = _diff(repo_dir, base) if base else ""
    if not patch and not state["files"]:
        yield None, []
        return
    with tempfile.TemporaryDirectory(prefix="codenib-before-") as temp:
        hunks = _with_hunks(repo_dir, state, patch)["hunks"]
        yield BeforeEdits(repo_dir, base, temp), hunks  # type: ignore[misc]


def branch_changes(repo_dir: str) -> Dict[str, object]:
    """Everything the branch changes since it left the default branch, the
    edits not committed yet included, with its own commits listed."""

    if not _has_head(repo_dir):
        raise UncommittedError("Nothing is committed yet.")
    target = default_branch(repo_dir)
    if target is None:
        raise UncommittedError("No default branch (main or master) to compare with.")
    base = _git(repo_dir, "merge-base", "HEAD", target).strip()
    if not base:
        raise UncommittedError(f"This branch shares no history with {target}.")
    log = _git(
        repo_dir,
        "log",
        f"--max-count={MAX_COMMITS}",
        "--format=%h%x1f%s",
        f"{base}..HEAD",
    )
    commits = [
        {"sha": sha, "subject": subject}
        for sha, _, subject in (line.partition("\x1f") for line in log.splitlines())
        if sha
    ]
    ahead = int(_git(repo_dir, "rev-list", "--count", f"{base}..HEAD").strip() or 0)
    here = status(repo_dir)
    tracked = {f["path"]: f for f in _name_status(repo_dir, base)}
    for f in here["files"]:  # type: ignore[union-attr]
        if f["kind"] == "new":
            tracked.setdefault(f["path"], f)
    state = {
        "branch": here["branch"],
        "against": target,
        "base": base[:12],
        "ahead": ahead,
        "commits": commits,
        "files": sorted(tracked.values(), key=lambda f: f["path"]),
    }
    return _with_hunks(repo_dir, state, _diff(repo_dir, base))
