# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib kernels``: the GPU kernels a change is built into, in a terminal.

The list the desktop app shows under a finished change, for any change: the
edits not committed yet, everything since a branch or a commit, or a function
or a line one means to change. It reads the source as it stands in the
checkout, so it needs no index and no compiler.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping


class KernelsCommandError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"codenib kernels: {message}")


def _git(folder: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise KernelsCommandError(f"could not run git: {exc}") from exc
    return done.stdout.strip() if done.returncode == 0 else ""


def _count(number: int, one: str) -> str:
    return f"{number} {one}{'' if number == 1 else 's'}"


def _at(path: str, line: int) -> Dict[str, Any]:
    """One line, as a change that wrote it."""

    return {"path": path, "header": f"@@ -{line},0 +{line} @@", "lines": ["+"]}


def _asked(root: Path, folder: Path, places: List[str]) -> List[Dict[str, Any]]:
    """The functions and lines named on the command line."""

    from .kernels import SOURCES, places_named

    found = []
    for place in places:
        line = re.fullmatch(r"(.+):(\d+)", place)
        if line is None:
            named = places_named(root, place)
            if not named:
                raise KernelsCommandError(
                    f"no function named {place} in this project's C++ and kernel "
                    "files. Name one, or a line as path:line"
                )
            found += [_at(*where) for where in named]
            continue
        file = (folder / line.group(1)).resolve()
        if not file.is_file() or not file.is_relative_to(root):
            raise KernelsCommandError(f"no file {line.group(1)} in this project")
        if not file.name.endswith(SOURCES):
            raise KernelsCommandError(f"{line.group(1)} is not a C++ or kernel file")
        found.append(_at(file.relative_to(root).as_posix(), int(line.group(2))))
    return found


def _changed(root: Path, since: str) -> List[Dict[str, Any]]:
    """What the checkout changed: since its last commit, or since it left
    ``since``. New files count, committed or not."""

    from ..web.uncommitted import UncommittedError, changes

    base = "HEAD"
    if since:
        base = _git(root, "merge-base", "HEAD", since)
        if not base:
            raise KernelsCommandError(f"no commit {since} that this checkout shares")
    try:
        return changes(str(root), base)["hunks"]  # type: ignore[return-value]
    except UncommittedError as exc:
        raise KernelsCommandError(str(exc)) from exc


def told(found: Mapping[str, Any]) -> str:
    """The list as text: how many builds, the kernel, and the way to it."""

    listed = found["kernels"]
    live = [kernel for kernel in listed if not kernel["unused"]]
    edited = sorted({kernel["uses"] for kernel in listed})
    least = "" if found["whole"] else "at least "
    if not listed:
        return (
            "No kernel runs this code."
            if found["whole"]
            else "Found no kernel that runs this code, but could not follow every use of it."
        )
    subject = edited[0] if len(edited) == 1 else _count(len(edited), "function")
    runs = "runs" if len(edited) == 1 else "run"
    builds = sum(kernel["builds"] for kernel in live)
    lines = [
        (
            f"{subject} {runs} in {least}{_count(len(live), 'kernel')}, "
            f"{_count(builds, 'build')}"
            if live
            else f"{subject} {runs} in no kernel that is started"
        )
    ]
    for kernel in listed:
        much = "not started" if kernel["unused"] else _count(kernel["builds"], "build")
        lines += [
            "",
            f"  {kernel['name']}  ({much})",
            f"    {kernel['path']}:{kernel['line']}",
        ]
        if kernel["uses"] != kernel["name"]:
            way = [*kernel["by"], kernel["uses"]]
            lines.append(f"    calls {' > '.join(way)}")
    if not found["whole"]:
        lines += ["", "There may be more: not every use of it could be followed."]
    return "\n".join(lines)


@contextmanager
def _quiet() -> Iterator[None]:
    """Keep CodeNib's own log lines out of the list."""

    from ..log_utils import logging_manager

    handler = logging_manager.rich_handler
    before = handler.level
    handler.setLevel(logging.CRITICAL)
    try:
        yield
    finally:
        handler.setLevel(before)


def _run(args: argparse.Namespace) -> int:
    with _quiet():
        return _list(args)


def _list(args: argparse.Namespace) -> int:
    from ..memory.symbols import _chunker
    from .kernels import has_kernels, kernels

    folder = Path(args.repo).expanduser().resolve()
    top = _git(folder, "rev-parse", "--show-toplevel") if folder.is_dir() else ""
    if not top:
        raise KernelsCommandError(f"{args.repo} is not inside a git repository")
    root = Path(top).resolve()
    if args.place and args.since:
        raise KernelsCommandError("give functions and lines, or --since, not both")
    if not has_kernels(root):
        raise KernelsCommandError("this project has no .cu or .metal file")
    _chunker("cpp")  # raises: without its grammar every file would look empty
    hunks = (
        _asked(root, folder, args.place) if args.place else _changed(root, args.since)
    )
    found = kernels(root, hunks)
    if args.json:
        print(json.dumps(found, indent=2))
    elif not hunks:
        print("Nothing has changed. Name a function or a line, or use --since.")
    else:
        print(told(found))
    return 0


def add_kernels_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "kernels",
        help="list the GPU kernels a change is built into",
        description=(
            "List the CUDA and Metal kernels a change is built into, so that you "
            "know what to measure. Without arguments it reads the edits you have "
            "not committed. A build is one source file, or one named Metal "
            "function, that compiles the kernel."
        ),
    )
    parser.add_argument(
        "place",
        nargs="*",
        help="a function, or path:line, to ask about before changing it",
    )
    parser.add_argument(
        "--repo", default=".", help="a folder in the repository, else this one"
    )
    parser.add_argument(
        "--since",
        metavar="REV",
        default="",
        help="everything changed since this branch or commit, such as origin/main",
    )
    parser.add_argument("--json", action="store_true", help="print the list as JSON")
    parser.set_defaults(handler=_run)


__all__ = ["add_kernels_parser", "told"]
