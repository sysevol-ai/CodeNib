# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measures the kernels a change edited, beside what they were before it.

The change says which lines go to memory (``data_path``); only a run on the
chip says whether that matters. Each time a change is measured it is kept as
one version on its task (``Task.trials``), so that the next one the agent
makes stands beside it.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from ..lens import sweep
from .data_path import _before
from .model import AnnotationError

#: Said of a change with no kernel to measure.
NOTHING = "this change has no kernel that can be measured here"


def _gpu_lock() -> Path:
    who = os.getuid() if hasattr(os, "getuid") else ""
    return Path(tempfile.gettempdir()) / f"codenib-gpu-{who}.lock"


@contextmanager
def _alone(stop: Optional[threading.Event]) -> Iterator[None]:
    """The GPU, for one measurement at a time on this machine, or both are wrong.

    Each project has a service of its own, so this is a lock on a file and not
    on a thread. It is held from ``flock`` until the file is closed, which the
    system also does for a service that died. No other lock is taken meanwhile.
    """

    try:
        import fcntl
    except ImportError as exc:
        raise sweep.CannotRun("Kernels are measured on a Mac") from exc
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    file = os.open(_gpu_lock(), flags, 0o600)
    try:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if stop is None or stop.wait(0.5):
                    raise sweep.CannotRun(
                        "Another kernel is being measured: try again after it"
                    ) from exc
        yield
    finally:
        os.close(file)


def _diff(hunks: Iterable[Mapping[str, Any]], path: str) -> str:
    """A file's hunks as ``diff -u`` writes them."""

    lines: List[str] = []
    for hunk in hunks:
        if hunk["path"] == path and not hunk.get("pulled"):
            lines += [str(hunk["header"]), *map(str, hunk["lines"][:2000])]
    return "\n".join(lines)


def _id(path: str, diff: str) -> str:
    whole = f"{path}\n{diff}".encode("utf-8", "replace")
    return hashlib.sha256(whole).hexdigest()[:12]


def as_it_is(
    trials: Mapping[str, Any], hunks: Iterable[Mapping[str, Any]]
) -> Dict[str, Any]:
    """The versions, with which of them the change holds now: none of them once
    the agent went on with the code."""

    hunks = list(hunks)
    now = [
        one["id"]
        for one in trials.get("versions") or []
        if one["id"] == _id(one["path"], _diff(hunks, one["path"]))
    ]
    return {**trials, "now": now[-1] if now else ""}


def _sources(
    worktree: Path,
    hunks: List[Mapping[str, Any]],
    kernels: Iterable[Mapping[str, Any]],
) -> List[Tuple[str, str, str, str]]:
    """Of the kernels of a change that can be measured, the path, the name, and
    the source before the change and after it."""

    found = []
    for kernel in kernels:
        path, name = str(kernel["path"]), str(kernel["name"])
        own = [hunk for hunk in hunks if hunk["path"] == path]
        if not path.endswith(".metal") or not own:
            continue
        try:
            now = (worktree / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        before = _before(now, own)
        if before and sweep.fits(before, name) and sweep.fits(now, name):
            found.append((path, name, before, now))
    # One version is told by the diff of one file.
    return [one for one in found if one[0] == found[0][0]]


def can_measure(
    worktree: Path,
    hunks: List[Mapping[str, Any]],
    kernels: Iterable[Mapping[str, Any]],
) -> List[str]:
    """The names of the kernels that ``measure`` would run, on this machine."""

    if not sweep.here():
        return []
    return [one[1] for one in _sources(worktree, hunks, kernels)]


def measure(
    worktree: Path,
    hunks: List[Mapping[str, Any]],
    kernels: Iterable[Mapping[str, Any]],
    trials: Mapping[str, Any],
    title: str,
    stop: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """The versions of a change with this one measured. With ``stop`` it waits
    for its turn on the GPU, and is given up once that is set."""

    sources = _sources(worktree, hunks, kernels)
    if not sources:
        raise AnnotationError(NOTHING)
    path = sources[0][0]
    diff = _diff(hunks, path)
    with _alone(stop):
        chips = {str(chip["id"]): chip for chip in trials.get("chips") or []}
        on: Dict[str, Any] = {}
        for _, name, before, now in sources:
            at = sweep.sides(list(chips.values()), name)
            ran = sweep.run(before, now, name, at, stop)
            for one in sweep.results(ran, list(chips.values()), len(sources) > 1):
                # What it took before is told once, by the first that was timed.
                chips.setdefault(one["chip"]["id"], one["chip"])
                on[one["chip"]["id"]] = one["result"]
    version = {
        "id": _id(path, diff),
        "title": title or sources[0][1],
        "why": "",
        "on": on,
        "diff": diff,
        "path": path,
        "moves": {},
    }
    others = [
        {**one, "on": dict(one["on"])}
        for one in trials.get("versions") or []
        if one["id"] != version["id"]
    ]
    versions = [*others, version]
    for whole in [one for one in chips if "before" not in chips[one]]:
        # Where one was wrong before any was timed, it is so at every size.
        sizes = [one for one in chips if one != whole and one.startswith(whole)]
        for one in versions if sizes else ():
            said = one["on"].pop(whole, None)
            one["on"].update({size: said for size in sizes} if said else {})
        if sizes:
            del chips[whole]
    return {
        "chips": list(chips.values()),
        "versions": versions,
        "now": version["id"],
    }
