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


def moved(found: Mapping[str, Any]) -> str:
    """The memory each line goes to, a table for each function that changed."""

    listed = found["functions"]
    if not listed:
        return "No kernel was seen to run it, so its memory is not known."
    parts = []
    for fn in listed:
        again: Dict[Any, List[str]] = {}
        for one in fn["again"]:
            first = one["first"]
            at = f"line {first['line']}"
            if first["path"] != fn["path"]:
                at = f"{first['path']}:{first['line']}"
            did = "wrote it" if first["way"] == "out" else "read it before"
            said = f"{at} {did}" + (", new" if one.get("new") else "")
            again.setdefault((one["line"], one["what"]), []).append(said)
        rows = [
            (
                str(line["line"]),
                "writes" if move["way"] == "out" else "reads",
                " or ".join(move["memory"]),
                _cut(move["what"]),
                "; ".join(
                    again.get((line["line"], move["what"]), [])
                    if move["way"] == "in"
                    else []
                ),
            )
            for line in fn["lines"]
            for move in line["moves"]
        ]
        wide = [max((len(row[i]) for row in rows), default=0) for i in range(4)]
        head = f"{fn['name']}  {fn['path']}:{fn['line']}"
        table = [
            f"  {row[0]:>{wide[0]}}  {row[1]:<{wide[1]}}  {row[2]:<{wide[2]}}  "
            f"{row[3]:<{wide[3]}}  {row[4]}".rstrip()
            for row in rows
        ]
        parts.append("\n".join([head, *table, *(f"  {one}" for one in _left(fn))]))
    for one in found["gone"]:
        parts.append(f"{one['name']} no longer {gone(one)}")
    return "\n\n".join(parts)


def _left(fn: Mapping[str, Any]) -> List[str]:
    """What is not known of a function, so that no silence is taken for an
    answer: a line that is not told goes to memory unless this says nothing."""

    if fn["followed"]:
        return [] if fn["lines"] else ["No line of it was seen to go to memory."]
    if not fn["kernels"]:
        why = (
            "Not followed from the kernels that run it"
            if fn["missed"]
            else "No kernel was seen to run it"
        )
        only = ": only what it names itself." if fn["lines"] else ""
        return [why + (only or ", so its memory is not known.")]
    left = []
    if fn["unread"]:
        lines = "line" if len(fn["unread"]) == 1 else "lines"
        left.append(f"Not followed to the end: {lines} {_runs(fn['unread'])}")
    if fn["missed"]:
        some, more = fn["missed"][:4], len(fn["missed"]) - 4
        others = f" and {more} more" if more > 0 else ""
        left.append(f"Not followed from {', '.join(some)}{others}")
    return left


def _runs(numbers: List[int]) -> str:
    """``4, 7-9``: lines in order, those next to each other as one."""

    runs: List[List[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def gone(one: Mapping[str, Any]) -> str:
    """A repeated read that a change took out."""

    if one["way"] == "out":
        return f"reads {one['what']} back from {one['memory']} memory"
    return f"reads {one['what']} from {one['memory']} memory again"


def _cut(text: str, most: int = 60) -> str:
    return text if len(text) <= most else text[: most - 1] + "\u2026"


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
    from .data_path import data_path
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
    memory = data_path(root, hunks, reached=found) if args.memory else None
    if memory is not None:
        found["memory"] = memory
    if args.json:
        print(json.dumps(found, indent=2))
    elif not hunks:
        print("Nothing has changed. Name a function or a line, or use --since.")
    else:
        print(told(found))
        if memory is not None:
            print("\n" + moved(memory))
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
    parser.add_argument(
        "--memory",
        action="store_true",
        help="also say which memory each line of the changed functions goes to",
    )
    parser.add_argument("--json", action="store_true", help="print the list as JSON")
    parser.set_defaults(handler=_run)


__all__ = ["add_kernels_parser", "told"]
