# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Divide a large project between several pyrefly processes.

pyrefly checks types on every core but writes its Glean report on one thread,
resolving a file path with ``realpath`` for every reference. Where that call is
slow (macOS, with endpoint security software watching file access) the report
takes minutes while the checking takes seconds. pyrefly reports a file the same
whether it is checked alone or with the whole project, and names the file's
report after the file's path, so processes that each check some of the files
together write exactly what one process would.
"""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from pathlib import Path
from typing import Callable, Iterable, Optional

from ..log_utils import get_logger

logger = get_logger(__name__)

PYREFLY_PROCESSES_ENV = "CODENIB_PYREFLY_PROCESSES"
# Every process checks the files its own files import again, so each should have
# enough of its own to be worth that. Below two shares one process is used.
BYTES_PER_PROCESS = 4 * 1024 * 1024
MAX_PROCESSES = 6
# What one process holds on a large project, and how much of the machine's
# memory all of them may hold together.
MEMORY_PER_PROCESS = 1600 * 1024 * 1024
MEMORY_SHARE = 0.5
_SOURCE_SUFFIXES = (".py", ".pyi")
# A path with one of these is not its own pattern in pyrefly's configuration.
_GLOB_CHARACTERS = frozenset("*?[]{}\\!")


def literal_pattern(path: str) -> bool:
    """Whether pyrefly reads ``path`` as that one path and no other."""

    return path.isascii() and path.isprintable() and not _GLOB_CHARACTERS & set(path)


def python_sources(
    root: Path, base: Path, allowed: Callable[[str], bool]
) -> list[tuple[str, int]]:
    """The Python files under ``base`` that can be named one by one.

    Returns ``(path relative to root, size)`` in path order. This is not every
    file pyrefly checks: links and names that read as patterns are left out,
    and stay with the process that checks whatever no other process does.
    """

    found: list[tuple[str, int]] = []
    for directory, dirnames, filenames in os.walk(base, followlinks=False):
        here = os.path.relpath(directory, root)
        prefix = "" if here == os.curdir else Path(here).as_posix() + "/"
        dirnames[:] = [
            name
            for name in dirnames
            # A name no pattern mentions stands for the folder's files.
            if name != ".git" and allowed(f"{prefix}{name}/__init__.py")
        ]
        for name in filenames:
            path = prefix + name
            if (
                not name.endswith(_SOURCE_SUFFIXES)
                or not literal_pattern(path)
                or not allowed(path)
            ):
                continue
            try:
                status = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            if stat.S_ISREG(status.st_mode):
                found.append((path, status.st_size))
    return sorted(found)


def _memory() -> Optional[int]:
    """Bytes of memory this process may use, or ``None`` when unknown."""

    limits = []
    try:
        limits.append(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        pass
    try:  # a container's own limit
        limits.append(int(Path("/sys/fs/cgroup/memory.max").read_text()))
    except (OSError, ValueError):  # absent, or "max"
        pass
    return min((limit for limit in limits if limit > 0), default=None)


def _processors() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):  # not on Linux
        return os.cpu_count() or 1


def process_count(total_bytes: int) -> int:
    """How many pyrefly processes ``total_bytes`` of Python are worth here.

    ``CODENIB_PYREFLY_PROCESSES`` sets the number; ``1`` never splits.
    """

    configured = os.environ.get(PYREFLY_PROCESSES_ENV, "").strip()
    if configured:
        if configured.isdigit() and int(configured) > 0:
            return int(configured)
        logger.warning("Ignoring invalid %s=%r", PYREFLY_PROCESSES_ENV, configured)
    count = min(total_bytes // BYTES_PER_PROCESS, MAX_PROCESSES, _processors())
    memory = _memory()
    if memory is not None:
        count = min(count, int(memory * MEMORY_SHARE) // MEMORY_PER_PROCESS)
    return max(1, count)


def divide(sources: Iterable[tuple[str, int]], parts: int) -> list[list[str]]:
    """Divide ``sources`` into at most ``parts`` lists of similar total size.

    The time a report takes follows how much source it covers, so the largest
    files are placed first, each into the list that holds the least so far.
    """

    lists: list[list[str]] = [[] for _ in range(max(1, parts))]
    sizes = [0] * len(lists)
    for path, size in sorted(sources, key=lambda item: (-item[1], item[0])):
        smallest = sizes.index(min(sizes))
        lists[smallest].append(path)
        # An empty file still costs a report.
        sizes[smallest] += max(size, 1)
    return [sorted(paths) for paths in lists if paths]


def report_directory() -> Optional[str]:
    """A folder to run pyrefly in, or ``None`` to run it in the project.

    pyrefly writes paths relative to the folder it runs in, and resolves that
    folder anew for every reference. The call's time follows the number of path
    components, so a folder with one halves the work. ``/dev`` exists on every
    POSIX system and never holds a project, so the report names the project's
    files by their whole path (see ``canonical_path``).
    """

    return "/dev" if os.name == "posix" and os.path.isdir("/dev") else None


def canonical_path(path: str | Path) -> str:
    """``path`` as pyrefly resolves it, which is with the C library's realpath.

    On macOS that also restores the case a folder was created with; Python's
    own ``realpath`` keeps the case it was given.
    """

    if sys.platform == "darwin":
        try:
            resolve = ctypes.CDLL(None).realpath
            resolve.restype = ctypes.c_char_p
            buffer = ctypes.create_string_buffer(4096)
            resolved = resolve(os.fsencode(path), buffer)
            if resolved:
                return os.fsdecode(resolved)
        except (AttributeError, OSError, ValueError):
            pass
    return os.path.realpath(path)


__all__ = [
    "PYREFLY_PROCESSES_ENV",
    "canonical_path",
    "divide",
    "literal_pattern",
    "process_count",
    "python_sources",
    "report_directory",
]
