# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Worktrees of one repository that share the disk space of what is the same.

``git worktree add`` writes every tracked file again, so ten threads on a
1 GB checkout take 10 GB before any of them has changed a line. Where the file
system makes copy-on-write clones (APFS on a Mac; XFS and Btrfs on Linux) a
file can be a clone instead: it reads as its own, costs nothing, and only the
blocks that are written to become another copy.

- ``lay_out`` fills a new worktree with clones of the checkout's files. Git
  has the last word: it checks each one against the commit and writes those
  that differ, so the tree is what ``git checkout`` would have made.
- ``share`` looks at a thread that rests. A file in it that has the same
  contents as one of another worktree, such as packages both installed, gives
  up its copy for a clone.

Elsewhere both do nothing. Tracked files are never hard links there: an agent
that appends to a file would write into every other worktree.
"""

from __future__ import annotations

import ctypes
import filecmp
import functools
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

log = logging.getLogger(__name__)

#: ``_IOW(0x94, 9, int)``: give a new file another's blocks (Linux).
_FICLONE = 0x40049409
#: A file smaller than this is not worth the look.
MIN_SHARED_BYTES = 4_096
#: ``share`` stops here; the next rest goes on.
SHARE_SECONDS = 20.0


@functools.lru_cache(maxsize=1)
def _clonefile() -> Optional[Callable[..., int]]:
    try:
        return ctypes.CDLL(None, use_errno=True).clonefile
    except (OSError, AttributeError):
        return None


def clone_file(source: str, target: str) -> bool:
    """Make ``target`` a clone of a plain file; False where that cannot be.
    ``target`` must not exist, and does not when this returns False."""

    if sys.platform == "darwin":
        clone = _clonefile()
        # CLONE_NOFOLLOW: a link is cloned as the link it is.
        return bool(clone and clone(os.fsencode(source), os.fsencode(target), 1) == 0)
    if not sys.platform.startswith("linux"):
        return False
    import fcntl

    try:
        with open(source, "rb") as old:
            mode = os.fstat(old.fileno()).st_mode & 0o777
            new = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            try:
                fcntl.ioctl(new, _FICLONE, old.fileno())
                os.fchmod(new, mode)
                return True
            except OSError:
                os.unlink(target)
                return False
            finally:
                os.close(new)
    except OSError:
        return False


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", "replace").strip())
    return done.stdout.decode("utf-8", "surrogateescape")


def _entries(listing: str) -> Dict[str, str]:
    """Path -> "mode blob" of plain files, from ``ls-tree`` or ``ls-files``."""

    found = {}
    for line in listing.split("\0"):
        head, _, path = line.partition("\t")
        parts = head.split()
        if path and parts[0] in ("100644", "100755"):
            # "mode blob id" of a tree, "mode id stage" of an index.
            found[path] = f"{parts[0]} {parts[2] if parts[1] == 'blob' else parts[1]}"
    return found


def can_clone(repo: Path, folder: Path) -> bool:
    """Whether the repository's files can be cloned into ``folder``."""

    try:
        common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder, prefix=".codenib-") as scratch:
            head = os.path.join(common.strip(), "HEAD")
            return clone_file(head, os.path.join(scratch, "probe"))
    except OSError:
        return False


def lay_out(sources: Iterable[Path], worktree: Path) -> int:
    """Fill a worktree made with ``--no-checkout`` with its commit's files,
    cloning those a source checkout has as they are; how many were cloned."""

    cloned = 0
    try:
        wanted = _entries(_git(worktree, "ls-tree", "-r", "-z", "HEAD"))
        for checkout in sources:
            have = _entries(_git(checkout, "ls-files", "-s", "-z"))
            edited = _git(checkout, "diff-files", "--name-only", "-z").split("\0")
            for name in edited:
                have.pop(name, None)
            for name in [n for n, entry in wanted.items() if have.get(n) == entry]:
                source, target = checkout / name, worktree / name
                if source.is_symlink() or not source.is_file():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if clone_file(str(source), str(target)):
                    cloned += 1
                    del wanted[name]
    except OSError as exc:
        log.warning("could not share files with a checkout: %s", exc)
    # Read each clone against the commit, then write what is not the same.
    _git(worktree, "read-tree", "HEAD")
    subprocess.run(
        ["git", "-C", str(worktree), "update-index", "-q", "--refresh"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    _git(worktree, "reset", "-q", "--hard")
    return cloned


def _big_files(root: Path, folders: Iterable[str]) -> Iterable[str]:
    for name in folders:
        for folder, inner, files in os.walk(root / name):
            inner[:] = [d for d in inner if d != ".git"]
            for file in files:
                yield os.path.relpath(os.path.join(folder, file), root)


def _give_up_copy(path: Path, other: Path) -> bool:
    """Replace ``path`` by a clone of ``other``, which has the same contents.
    Its mode and times stay, and it is one file or the other at any moment."""

    before = path.stat()
    spare = path.with_name(f".codenib-{os.getpid()}-{path.name}"[:200])
    if not clone_file(str(other), str(spare)):
        return False
    try:
        if not filecmp.cmp(path, spare, shallow=False):
            return False
        os.chmod(spare, before.st_mode & 0o7777)
        os.utime(spare, ns=(before.st_atime_ns, before.st_mtime_ns))
        now = path.stat()
        if (now.st_mtime_ns, now.st_ino) != (before.st_mtime_ns, before.st_ino):
            return False  # written to meanwhile
        os.replace(spare, path)
        return True
    finally:
        if spare.exists():
            spare.unlink()


def share(
    worktree: Path,
    others: List[Path],
    folders: Iterable[str],
    seconds: float = SHARE_SECONDS,
    stop: Callable[[], bool] = lambda: False,
) -> int:
    """Clone what ``folders`` of a resting worktree hold twice; the bytes
    that no longer have a copy of their own.

    ``others`` are looked at in turn for the file of the same path, size and
    contents. Only files newer than the last look are (``looked``). ``stop``
    says that the thread works again.
    """

    if not others:
        return 0
    seen = _seen(worktree)
    since = float(seen.read_text() or 0) if seen and seen.is_file() else 0.0
    began, saved = time.time(), 0
    done = True
    for name in _big_files(worktree, folders):
        if time.time() - began > seconds or stop():
            done = False
            break
        path = worktree / name
        try:
            at = path.lstat()
            if path.is_symlink() or at.st_size < MIN_SHARED_BYTES or at.st_nlink > 1:
                continue
            if max(at.st_mtime, at.st_ctime) <= since:
                continue
            for root in others:
                other = root / name
                if other.is_symlink() or not other.is_file():
                    continue
                if other.stat().st_size != at.st_size:
                    continue
                if filecmp.cmp(path, other, shallow=False):
                    if not _give_up_copy(path, other):
                        return saved
                    saved += at.st_size
                    break
        except OSError:
            continue
    if done and seen:
        looked(worktree)
    return saved


def looked(worktree: Path) -> None:
    """All that is in the worktree now has been looked at."""

    seen = _seen(worktree)
    if seen:
        seen.write_text(str(time.time()), encoding="utf-8")


def _seen(worktree: Path) -> Optional[Path]:
    """Where a worktree keeps when it was last looked through."""

    try:
        folder = _git(worktree, "rev-parse", "--absolute-git-dir").strip()
    except OSError:
        return None
    return Path(folder) / "codenib-shared"
