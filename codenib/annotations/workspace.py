# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a change's worktree needs beyond a commit to be the person's checkout.

``git worktree add`` gives an agent the last commit and nothing else. In their
own terminal it would also find what git leaves out: edits not committed yet,
``.env``, ``node_modules``, a virtual environment, submodules. A task without
them fails, or reports something that is not so, where the same agent in the
checkout does well. So:

- ``snapshot`` records the checkout's files as they are in a commit no branch
  points to. The change starts from it, and its diff holds the agent's work
  alone. ``show_edits`` then leaves those edits uncommitted in the worktree,
  so ``git status`` and ``git diff`` say there what they say in the checkout.
- ``carry`` brings the ignored files and the submodules. On a Mac (APFS) and
  where the file system can, they are copy-on-write clones: a large folder
  costs neither time nor space, and what the agent does to it stays there.
- ``outside_patch`` is what the agent did where the worktree's own diff does
  not look: ignored files it made or edited, and files inside submodules. It
  is added to the change's patch, so it is reviewed and applied with it, and
  is never part of a commit. ``join_outside`` puts it into another task's
  worktree, where a merge of the branches would leave it out.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from . import sharing
from .model import AnnotationError

log = logging.getLogger(__name__)

#: The first line of a snapshot's message; how ``snapshot_in`` finds one.
SNAPSHOT = "Files as they were before CodeNib task"
CARRIED = "carried.json"
#: In the run's folder: the files another task handed on, as they came.
GIVEN = "given"
#: Caches: made again on demand, and never the point of a task.
_JUNK = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".codenib",
    ".DS_Store",
}
#: Ignored folders that hold installed or built things. They are carried in,
#: but what an agent installs or builds there is not part of its change.
_MADE = _JUNK | {
    ".cache",
    ".gradle",
    ".next",
    ".nuxt",
    ".nyc_output",
    ".tox",
    ".turbo",
    ".venv",
    ".vite",
    "bower_components",
    "build",
    "coverage",
    "dist",
    "htmlcov",
    "node_modules",
    "out",
    "target",
    "vendor",
    "venv",
}
#: Without copy-on-write, a folder larger than this is left out, unless it
#: holds installed packages, whose files can be shared (``_linked``).
MAX_COPY_BYTES = 500_000_000
#: An untracked file larger than this stays out of the snapshot.
MAX_UNTRACKED_BYTES = 50_000_000
#: An ignored file larger than this is not taken back to the checkout.
MAX_BACK_BYTES = 5_000_000
_LINKABLE = {"node_modules", ".venv", "venv"}


def _git(repo: Path, *args: str, env: Optional[Dict[str, str]] = None) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env={**os.environ, **(env or {})},
        check=False,
    )
    if done.returncode != 0:
        raise OSError(done.stderr.decode("utf-8", "replace").strip())
    return done.stdout.decode("utf-8", "surrogateescape")


def _names(repo: Path, *args: str) -> List[str]:
    return [name for name in _git(repo, "ls-files", "-z", *args).split("\0") if name]


# --- Edits not committed yet -------------------------------------------------


def large_untracked(repo: Path) -> List[str]:
    """New files too large to record in a snapshot."""

    found = []
    for name in _names(repo, "-o", "--exclude-standard"):
        try:
            if (repo / name).lstat().st_size > MAX_UNTRACKED_BYTES:
                found.append(name)
        except OSError:
            continue
    return found


def snapshot_in(repo: Path, tip: str, not_in: str) -> str:
    """The newest snapshot commit in ``tip``'s history that ``not_in`` does
    not have; "" when there is none."""

    try:
        found = _git(
            repo, "log", "-1", "--format=%H", f"--grep=^{SNAPSHOT}", tip, f"^{not_in}"
        )
    except OSError:
        return ""
    return found.strip()


def start_at(worktree: Path, base: str) -> None:
    """Note in the worktree which snapshot its change starts from."""

    from ..work.git import START

    folder = Path(_git(worktree, "rev-parse", "--absolute-git-dir").strip())
    (folder / START).write_text(base, encoding="utf-8")


def show_edits(checkout: Path, worktree: Path, base: str) -> None:
    """Leave the edits recorded in the snapshot ``base`` uncommitted in the
    worktree, staged where they are staged in the checkout."""

    start_at(worktree, base)
    _git(worktree, "read-tree", "-u", "--reset", base)
    try:
        staged = _git(checkout, "write-tree").strip()
    except OSError:  # an index with conflicts has no tree
        staged = "HEAD"
    _git(worktree, "read-tree", staged)
    # Read the files' times into the index, or every one looks edited.
    subprocess.run(
        ["git", "-C", str(worktree), "update-index", "-q", "--refresh"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


# --- Files git leaves out ----------------------------------------------------


def _clone(source: Path, target: Path) -> bool:
    """A copy-on-write clone of a file or a whole folder, where the file
    system makes them."""

    if sys.platform == "darwin":
        return sharing.clone_file(str(source), str(target))
    return _cp(source, target, "--reflink=always")


def _cp(source: Path, target: Path, *options: str) -> bool:
    """Copy with GNU ``cp``, leaving nothing behind if it fails. Thousands of
    files copied in Python compete with every request the service answers."""

    try:
        done = subprocess.run(
            ["cp", "-a", *options, str(source), str(target)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return False
    if done.returncode != 0:
        _remove(target)
    return done.returncode == 0


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _size(path: Path, limit: int) -> int:
    """The bytes in a file or folder, counted no further than ``limit``."""

    if path.is_symlink() or path.is_file():
        return path.lstat().st_size
    total = 0
    for folder, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
        if total > limit:
            break
    return total


def _linked(source: str, target: str) -> str:
    """Share a file's contents. Package managers replace files, they do not
    write into them, so the checkout's stay as they are."""

    try:
        os.link(source, target, follow_symlinks=False)
    except OSError:
        shutil.copy2(source, target, follow_symlinks=False)
    return target


def _bring(source: Path, target: Path) -> bool:
    """One ignored file or folder into the worktree; False if it was too
    large to copy."""

    if target.exists() or target.is_symlink():
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    if _clone(source, target):
        return True
    if source.is_symlink() or source.is_file():
        if source.lstat().st_size > MAX_COPY_BYTES:
            return False
        shutil.copy2(source, target, follow_symlinks=False)
        return True
    quick = sys.platform.startswith("linux")
    if source.name in _LINKABLE:
        if not (quick and _cp(source, target, "--link")):
            shutil.copytree(source, target, symlinks=True, copy_function=_linked)
        return True
    if _size(source, MAX_COPY_BYTES) > MAX_COPY_BYTES:
        return False
    if not (quick and _cp(source, target)):
        shutil.copytree(source, target, symlinks=True)
    return True


def _is_checkout(path: Path) -> bool:
    """A folder that is a repository or a worktree of its own."""

    return (path / ".git").exists()


#: How far down an ignored folder other checkouts are looked for.
_DEPTH = 3


def _holds_checkout(path: Path, depth: int = _DEPTH) -> bool:
    """Whether a folder has another checkout in it, such as ``.claude`` with
    its worktrees."""

    if depth <= 0:
        return False
    made = [part for name in sorted(_MADE) for part in ("-o", "-name", name)][1:]
    look = ["find", str(path), "-maxdepth", str(depth + 1)]
    look += ["(", *made, ")", "-prune", "-o", "-name", ".git", "-print", "-quit"]
    try:
        done = subprocess.run(
            look,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return True  # nobody looked: the folder is then brought one by one
    return bool(done.stdout.strip())


def _bring_around(source: Path, target: Path, depth: int = _DEPTH) -> bool:
    """``_bring``, without the other checkouts in a folder: each can be as
    large as this one, and a worktree's copy would share its index."""

    if (
        source.is_symlink()
        or not source.is_dir()
        or source.name in _MADE
        or not _holds_checkout(source, depth)
    ):
        return _bring(source, target)
    target.mkdir(parents=True, exist_ok=True)
    whole = True
    for child in sorted(source.iterdir()):
        if child.name in _JUNK or _is_checkout(child):
            continue
        whole = _bring_around(child, target / child.name, depth - 1) and whole
    return whole


def _ignored(root: Path) -> List[str]:
    """Ignored files and folders, a folder that is ignored whole as one name."""

    return [
        name.rstrip("/")
        for name in _names(root, "-o", "-i", "--exclude-standard", "--directory")
    ]


def _move_venv(venv: Path, old: Path, new: Path) -> None:
    """Point a carried virtual environment at the worktree.

    Its scripts name the interpreter by its full path, and an editable
    install names the checkout: left so, the tests would import the
    checkout's code and never see the change."""

    before, after = os.fsencode(old), os.fsencode(new)
    files = [venv / "pyvenv.cfg", *(venv / "bin").glob("*")]
    for packages in venv.glob("lib/python*/site-packages"):
        files += [*packages.glob("*.pth"), *packages.glob("__editable__*.py")]
        files += packages.glob("*.egg-link")
    for path in files:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
            if before not in data or b"\0" in data[:4096]:
                continue
            mode = path.stat().st_mode
            path.unlink()  # its contents may be shared with the checkout's
            path.write_bytes(data.replace(before, after))
            path.chmod(mode)
        except OSError:
            log.warning("could not move %s to the worktree", path)


def _submodules(root: Path) -> List[str]:
    """The paths of submodules that are checked out."""

    if not (root / ".gitmodules").is_file():
        return []
    found = []
    for line in _git(root, "ls-files", "-s", "-z").split("\0"):
        if line.startswith("160000 "):
            path = line.split("\t", 1)[1]
            if _is_checkout(root / path):
                found.append(path)
    return found


def _bring_submodule(source: Path, target: Path) -> None:
    """A clone that borrows the checkout's objects, at the same commit."""

    if target.exists() and any(target.iterdir()):
        return
    target.mkdir(parents=True, exist_ok=True)
    commit = _git(source, "rev-parse", "HEAD").strip()
    _git(source, "clone", "-q", "--shared", "--no-checkout", ".", str(target))
    _git(target, "checkout", "-q", "--detach", commit)
    url = subprocess.run(
        ["git", "-C", str(source), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if url:
        _git(target, "remote", "set-url", "origin", url)
    for path in _submodules(source):
        _bring_submodule(source / path, target / path)


def _hash(path: Path) -> str:
    if path.is_symlink():
        return "link:" + os.readlink(path)
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _loose(root: Path) -> List[str]:
    """Ignored files that a person or an agent may have written by hand: not
    in a folder of installed, built or cached things, and not large."""

    found = []
    for name in _ignored(root):
        parts = Path(name).parts
        path = root / name
        if _MADE.intersection(parts) or name.endswith((".pyc", ".log", ".egg-info")):
            continue
        if path.is_symlink() or path.is_file():
            found.append(name)
        elif not _is_checkout(path):
            for folder, folders, files in os.walk(path):
                folders[:] = [
                    f
                    for f in folders
                    if f not in _MADE and not _is_checkout(Path(folder) / f)
                ]
                here = Path(folder).relative_to(root)
                found += [str(here / f) for f in files]
                if len(found) > 5000:
                    return found[:5000]
    return [
        name
        for name in found
        if not (_JUNK & {Path(name).name})
        and (root / name).lstat().st_size <= MAX_BACK_BYTES
    ]


def carry(checkout: Path, worktree: Path, run_dir: Path) -> List[str]:
    """Bring what git leaves out of a worktree; the names it left out for
    their size. A file that cannot be brought is skipped, never fatal."""

    left = large_untracked(checkout)
    for name in _ignored(checkout):
        source = checkout / name
        if _JUNK.intersection(Path(name).parts) or name.endswith(".pyc"):
            continue
        if source.is_dir() and not source.is_symlink():
            if _is_checkout(source) or worktree.is_relative_to(source):
                continue
        try:
            if not _bring_around(source, worktree / name):
                left.append(name)
            elif source.name in (".venv", "venv"):
                _move_venv(worktree / name, checkout, worktree)
        except (OSError, shutil.Error) as exc:
            log.warning("could not bring %s to %s: %s", name, worktree, exc)
            left.append(name)
    for path in _submodules(checkout):
        try:
            _bring_submodule(checkout / path, worktree / path)
        except OSError as exc:
            log.warning("could not bring submodule %s: %s", path, exc)
            left.append(path)
    record = {
        "files": {name: _hash(worktree / name) for name in _loose(worktree)},
        "submodules": {
            path: _git(worktree / path, "rev-parse", "HEAD").strip()
            for path in _submodules(worktree)
        },
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / CARRIED).write_text(json.dumps(record), encoding="utf-8")
    sharing.looked(worktree)
    return left


def share(worktree: Path, others: List[Path], stop: Callable[[], bool]) -> int:
    """Give up what the resting worktree holds twice of installed and built
    things that another worktree has; the bytes saved."""

    if not sharing.can_clone(worktree, worktree.parent):
        return 0
    folders = [
        name
        for name in _ignored(worktree)
        if (worktree / name).is_dir() and not (worktree / name).is_symlink()
    ]
    return sharing.share(worktree, others, folders, stop=stop)


# --- What the agent did there --------------------------------------------------


_DIFF = ("diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv")


def _file_patch(name: str, old: Optional[Path], new: Optional[Path]) -> str:
    """The patch from one file to another, both called ``name``, made without
    writing either into the repository: such a file may hold a secret."""

    with tempfile.TemporaryDirectory(prefix="codenib-patch-") as scratch:
        for side, path in (("a", old), ("b", new)):
            if path is None:
                continue
            copy = Path(scratch) / side / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy, follow_symlinks=False)
        sides = [
            f"{side}/{name}" if path is not None else "/dev/null"
            for side, path in (("a", old), ("b", new))
        ]
        done = subprocess.run(
            ["git", "-c", "core.quotePath=false", "-c", "core.autocrlf=false"]
            + [*_DIFF, "--no-index", "--no-prefix", "--", *sides],
            cwd=scratch,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    text = done.stdout.decode("utf-8", "surrogateescape")
    first, _, rest = text.partition("\n")
    return f"diff --git a/{name} b/{name}\n{rest}" if rest else ""


#: A file's name, how it was and how it is; None where there is none.
_Edit = Tuple[str, Optional[Path], Optional[Path]]


def _carried(run_dir: Path) -> Dict[str, Any]:
    try:
        return json.loads((run_dir / CARRIED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _loose_edits(
    checkout: Path, worktree: Path, record: Dict[str, Any]
) -> Iterator[_Edit]:
    """The ignored files the agent changed, against the checkout's."""

    before: Dict[str, str] = record.get("files") or {}
    inside = tuple(f"{path}/" for path in record.get("submodules") or {})
    given = {
        name: was
        for name, was in (record.get("given") or {}).items()
        if not name.startswith(inside)
    }
    for name in _loose(worktree):
        if _hash(worktree / name) == given.get(name, before.get(name)):
            continue
        theirs = checkout / name
        exists = theirs.is_file() or theirs.is_symlink()
        if name in before and _hash(theirs) != before[name]:
            continue  # they edited it meanwhile: theirs stands
        if name not in before and exists:
            continue
        yield name, theirs if exists else None, worktree / name
    for name in {**before, **given}:
        path, theirs = worktree / name, checkout / name
        if path.exists() or path.is_symlink() or given.get(name) == "":
            continue
        if name not in before:
            yield name, None, None  # made by the task that gave it
        elif _hash(theirs) == before[name]:
            yield name, theirs, None


class SubmoduleUnread(AnnotationError):
    """What the agent changed in a submodule could not be read. It is in no
    commit and no patch, only in the worktree, which must then stay."""


def _unread(path: str, why: object) -> SubmoduleUnread:
    return SubmoduleUnread(
        f"What changed in the submodule {path} could not be read; it is still in "
        f"the worktree. Git says: {why}"
    )


def _edited_inside(
    worktree: Path, record: Dict[str, Any]
) -> Iterator[Tuple[str, str, List[str], Dict[str, str]]]:
    """``(path, commit, files, index)`` of each submodule the agent changed
    files in; with ``index`` as its environment, git has them all staged."""

    given: Dict[str, str] = record.get("given") or {}
    for path, commit in (record.get("submodules") or {}).items():
        inside = worktree / path
        if not _is_checkout(inside):
            continue
        with tempfile.TemporaryDirectory(prefix="codenib-index-") as scratch:
            # Staged in a copy: the submodule's own index stays as the agent left
            # it, and whoever has that locked, or left it locked, is not in the way.
            index = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
            try:
                own = Path(_git(inside, "rev-parse", "--git-path", "index").strip())
                if (inside / own).is_file():
                    # With its time: git looks again at files as new as that.
                    shutil.copy2(inside / own, index["GIT_INDEX_FILE"])
                _git(inside, "add", "-A", env=index)
                names = _git(
                    *(inside, *_DIFF, "--cached", "--name-only", "--no-renames"),
                    *("-z", commit),
                    env=index,
                )
            except OSError as exc:
                raise _unread(path, exc) from exc
            files = [
                name
                for name in names.split("\0")
                if name and given.get(f"{path}/{name}") != _hash(inside / name)
            ]
            if files:
                yield path, commit, files, index


def outside_patch(checkout: Path, worktree: Path, run_dir: Path) -> str:
    """What the agent changed where the worktree's own diff does not look.
    ``SubmoduleUnread`` where that cannot be told of a submodule."""

    record = _carried(run_dir)
    if not record:
        return ""
    out = [_file_patch(*edit) for edit in _loose_edits(checkout, worktree, record)]
    for path, commit, files, index in _edited_inside(worktree, record):
        try:
            out.append(
                _git(
                    worktree / path,
                    "--literal-pathspecs",
                    *_DIFF,
                    "--cached",
                    f"--src-prefix=a/{path}/",
                    f"--dst-prefix=b/{path}/",
                    commit,
                    *(["--", *files] if record.get("given") else []),
                    env=index,
                )
            )
        except OSError as exc:
            raise _unread(path, exc) from exc
    return "".join(part for part in out if part.strip())


#: One at a time: a file is read from one worktree while it is written there.
_JOINING = threading.Lock()


@contextmanager
def _outside_edits(
    checkout: Path, worktree: Path, run_dir: Path
) -> Iterator[List[_Edit]]:
    """What ``outside_patch`` holds, as files to compare: with what the task
    was given, where another handed it on, and else with the checkout's."""

    record = _carried(run_dir)
    given: Dict[str, str] = record.get("given") or {}
    with tempfile.TemporaryDirectory(prefix="codenib-join-") as scratch:
        found = list(_loose_edits(checkout, worktree, record))
        for at, edited in enumerate(_edited_inside(worktree, record)):
            path, commit, files, _ = edited
            inside, old = worktree / path, Path(scratch) / str(at)
            index = {"GIT_INDEX_FILE": f"{old}.index"}
            _git(inside, "read-tree", commit, env=index)
            had = _git(
                inside, "--literal-pathspecs", "ls-files", "-z", "--", *files, env=index
            )
            names = [name for name in had.split("\0") if name]
            if names:
                _git(
                    *(inside, "checkout-index", "-q", f"--prefix={old}/", "--", *names),
                    env=index,
                )
            for name in files:
                was, now = old / name, inside / name
                if now.is_dir() and not now.is_symlink():
                    continue  # a submodule of its own
                found.append(
                    (
                        f"{path}/{name}",
                        was if name in names else None,
                        now if now.exists() or now.is_symlink() else None,
                    )
                )
        yield [
            (
                (name, (run_dir / GIVEN / name if given[name] else None), new)
                if name in given
                else (name, old, new)
            )
            for name, old, new in found
        ]


def _in_the_way(root: Path, name: str) -> bool:
    """Whether a file called ``name`` cannot simply be written in ``root``."""

    path = root / name
    folders = [root / p for p in Path(name).parents if p != Path(".")]
    return (path.is_dir() and not path.is_symlink()) or any(
        p.is_symlink() or (p.exists() and not p.is_dir()) for p in folders
    )


def _both(mine: Path, old: Optional[Path], new: Optional[Path], out: Path) -> bool:
    """Write both edits of one file to ``out``; False where they do not fit."""

    sides = [mine, old, new]
    if not all(p and p.is_file() and not p.is_symlink() for p in sides):
        return False
    done = subprocess.run(
        ["git", "merge-file", "-p", *map(str, sides)],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if done.returncode != 0:
        return False
    out.write_bytes(done.stdout)
    shutil.copymode(mine, out)
    return True


def join_outside(
    checkout: Path, worktree: Path, run_dir: Path, into: Path, check: bool = False
) -> Tuple[List[str], List[str]]:
    """Put what the agent did outside git's sight in ``worktree`` into another
    one made from the same checkout. ``(files written, files that do not
    fit)``: with one that does not, or with ``check``, nothing is written."""

    ready: List[Tuple[str, Optional[Path]]] = []
    clashes: List[str] = []
    with _JOINING, tempfile.TemporaryDirectory(prefix="codenib-join-") as scratch:
        with _outside_edits(checkout, worktree, run_dir) as edits:
            for at, (name, old, new) in enumerate(edits):
                mine, both = into / name, Path(scratch) / str(at)
                is_now = _hash(mine)
                if is_now == (_hash(new) if new else "") and not mine.is_dir():
                    continue
                if _in_the_way(into, name):
                    clashes.append(name)
                elif is_now == (_hash(old) if old else ""):
                    ready.append((name, new))
                elif _both(mine, old, new, both):
                    ready.append((name, both))
                else:
                    clashes.append(name)
            if clashes or check:
                return [], clashes
            for name, source in ready:
                (into / name).unlink(missing_ok=True)
                if source is not None:
                    _copy(source, into / name)
    return [name for name, _ in ready], []


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target, follow_symlinks=False)


def give(
    checkout: Path, worktree: Path, run_dir: Path, into: Path, into_run: Path
) -> None:
    """Start a task with what another did outside git's sight. Files it then
    leaves as they were given are not part of its own change."""

    names, clashes = join_outside(checkout, worktree, run_dir, into)
    if clashes:
        log.warning("%s starts without %s", into, ", ".join(clashes))
    record = _carried(into_run)
    if names and record:
        record["given"] = {name: _hash(into / name) for name in names}
        kept = into_run / GIVEN
        kept.mkdir(mode=0o700, exist_ok=True)  # they may hold a secret
        for name, was in record["given"].items():
            if was:
                _copy(into / name, kept / name)
        (into_run / CARRIED).write_text(json.dumps(record), encoding="utf-8")


def files_of(patch: str) -> List[Dict[str, object]]:
    """The files of ``outside_patch``, as a task's diff lists its files."""

    from .hunks import parse_patch

    return [
        {
            "path": diff.path,
            "added": sum(h.added for h in diff.hunks),
            "deleted": sum(h.deleted for h in diff.hunks),
            "outside": True,
        }
        for diff in parse_patch(patch)
    ]


def unnest(worktree: Path, run_dir: Path) -> None:
    """A repository the agent made inside the worktree would be recorded as a
    bare pointer to a commit nobody has: its history is put aside, and its
    files are files of the change like any other."""

    known = set(_submodules(worktree))
    for name in _names(worktree, "-o", "--exclude-standard", "--directory"):
        inside = worktree / name.rstrip("/")
        if name.endswith("/") and (inside / ".git").is_dir() and name[:-1] not in known:
            aside = run_dir / "nested" / name.rstrip("/").replace("/", "__")
            _remove(aside)
            aside.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(inside / ".git"), str(aside))


def left_note(left: Sequence[str], checkout: Path) -> str:
    """What the agent is told of files that stayed in the checkout."""

    if not left:
        return ""
    named = "\n".join(f"- {name}" for name in left[:20])
    return (
        "## Not in your worktree\n\nThese are too large to copy. Read them in "
        f"their checkout, {checkout}, when you need them:\n{named}"
    )


def excluded(names: Sequence[str]) -> List[str]:
    """Pathspecs that leave these names out, whatever characters they hold."""

    return [f":(top,exclude,literal){name}" for name in names]
