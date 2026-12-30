# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Lets an agent measure each version of a kernel it tries, as it works.

An agent that has to make a kernel faster tries several versions and keeps one,
or none. It gets a command (``measure_kernel``) that says what a version saves,
and each one it measures is kept on its task, so the person sees all of them
beside each other, also those that are not in the change at the end.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import stat
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, List, Mapping, Optional, Tuple

from ..lens import sweep
from . import measure_kernel
from .kernels import kernels
from .measuring import NOTHING, measure
from .model import AnnotationError
from .tasks import TaskStore

log = logging.getLogger(__name__)

_LOOK_SECONDS = 0.4
_MAX_FILES = 300
_MAX_NAMED = 8
_KERNEL = re.compile(r"\bkernel\s+void\s+(\w+)\s*\(")

_TOOL = """

This machine's GPU can measure {named}. After you save a version of one in its \
own file, run
{command} 'what this version does differently, in a few words'
CodeNib compares its answer with the code before your change, times both on a \
small picture and on a large one, and prints what it found. That takes about \
two minutes, so allow the command ten. The person sees every version you \
measure beside the others, also those you do not keep. So:

- Measure each version worth trying this way, one at a time, and not with a \
benchmark of your own. Do not edit the file while it is measured.
- Never say that a version is faster or slower without having measured it.
- Leave in the file the version you recommend: the code as it was, when none \
is better."""


def _fitting(worktree: Path) -> List[Tuple[str, str]]:
    """The kernels of a worktree that can be measured: ``(name, path)``."""

    done = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.metal"],
        cwd=str(worktree),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    found = []
    for path in os.fsdecode(done.stdout).split("\0")[:_MAX_FILES]:
        try:
            text = (worktree / path).read_text(encoding="utf-8") if path else ""
        except (OSError, UnicodeDecodeError):
            continue
        found += [(n, path) for n in _KERNEL.findall(text) if sweep.fits(text, n)]
    return found


def tool(worktree: Path) -> str:
    """How an agent measures the kernels there; "" with none it could."""

    if not sweep.here():
        return ""
    found = _fitting(worktree)
    if not found:
        return ""
    named = ", ".join(f"`{name}` in {path}" for name, path in found[:_MAX_NAMED])
    if len(found) > _MAX_NAMED:
        named += f" and {len(found) - _MAX_NAMED} more kernels"
    script = str(Path(measure_kernel.__file__))
    command = shlex.join([sys.executable, "-I", script])
    return _TOOL.format(named=named, command=command)


def _percent(share: float) -> str:
    return f"{abs(share) * 100:.1f}%"


def in_words(trials: Mapping[str, Any]) -> str:
    """What was measured of the version that was measured last."""

    version = trials["versions"][-1]
    lines = []
    for chip in trials["chips"]:
        result = version["on"].get(chip["id"])
        if result is None:
            continue
        told = chip.get("told")
        where = f"{told['kernel']} at {told['size']}" if told else chip["name"]
        if result["state"] != "timed":
            lines.append(f"{where}: not timed. {result.get('note', '')}".rstrip())
            continue
        saved, (least, most) = result["saved"], result["range"]
        took = chip["before"]
        if least <= 0 <= most:
            what = "no difference these runs can tell"
        else:
            what = f"{_percent(saved)} {'less' if saved > 0 else 'more'} time"
        line = (
            f"{where}: {what} ({took:.3g} ms before, {took * (1 - saved):.3g} ms "
            f"now; saved between {least * 100:.1f}% and {most * 100:.1f}%)"
        )
        if chip.get("limit"):
            line += f". Only copying the picture takes {chip['limit']['ms']:.3g} ms"
        if result.get("note"):
            line += f". {result['note']}"
        lines.append(line)
    return "\n".join(lines)


def _measured(
    tasks: TaskStore, task_id: str, worktree: Path, title: str, stop: threading.Event
) -> str:
    from .runner import review

    found = review(tasks.repo, task_id, tasks.state)["hunks"]
    hunks = [hunk for hunk in found if not hunk.get("pulled")]
    # The changed files name their own kernels: who else uses them is not asked.
    changed = kernels(worktree, hunks)["kernels"] if hunks else []
    if not changed:
        # A constant above the only kernel of a file is that kernel's too.
        paths = {str(hunk["path"]) for hunk in hunks}
        for path in sorted(paths):
            own = [name for name, at in _fitting(worktree) if at == path]
            changed += [{"path": path, "name": own[0]}] if len(own) == 1 else []
    known = tasks.get(task_id).trials
    told = measure(worktree, hunks, changed, known, title, stop=stop)
    # Its agent goes on: which one the change holds is told as its turn ends.
    tasks.update(task_id, trials={**told, "now": ""})
    return in_words(told)


@contextmanager
def _folder(worktree: Path) -> Iterator[Optional[int]]:
    """The folder the agent asks in, held open; None while there is none.

    An agent may write only in its worktree and CodeNib anywhere, so nothing
    the agent put there may lead CodeNib out of it: no link is followed, and all
    that is read and written is named from this folder.
    """

    way = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    held = [os.open(worktree, os.O_RDONLY | os.O_DIRECTORY)]
    try:
        try:
            for part in measure_kernel.FOLDER.parts:
                held.append(os.open(part, way, dir_fd=held[-1]))
        except OSError:
            yield None
            return
        yield held[-1]
    finally:
        for one in held:
            os.close(one)


def _requests(folder: int) -> Iterator[Tuple[str, str]]:
    """What was asked for, taken away: its name, and the title."""

    for asked in sorted(name for name in os.listdir(folder) if name.endswith(".ask")):
        title = ""
        try:
            # Not waiting: a pipe has nobody at its other end.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(asked, flags, dir_fd=folder), "rb") as file:
                if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    continue
                told = json.loads(file.read(4000))
            title = str(told["title"]).strip().split("\n")[0][:200]
        except OSError:
            continue
        except (ValueError, KeyError, TypeError, IndexError):
            pass
        os.unlink(asked, dir_fd=folder)
        yield asked[: -len(".ask")], title


def _answer(folder: int, name: str, ok: bool, text: str) -> None:
    # A name nobody could guess, made here and nowhere else.
    draft = f".{uuid.uuid4().hex}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(draft, flags, 0o600, dir_fd=folder), "wb") as file:
        file.write(json.dumps({"ok": ok, "text": text}).encode())
    os.replace(draft, f"{name}.json", src_dir_fd=folder, dst_dir_fd=folder)


def _said(
    tasks: TaskStore, task_id: str, worktree: Path, title: str, stop: threading.Event
) -> Tuple[bool, str]:
    try:
        return True, _measured(tasks, task_id, worktree, title, stop)
    except (AnnotationError, sweep.CannotRun) as exc:
        if str(exc) != NOTHING:
            return False, str(exc)
        return False, (
            f"{NOTHING}. Save your version in the kernel's own file first. It has "
            "to read one texture2d, write another and take nothing else but "
            "thread_position_in_grid"
        )
    except Exception:  # noqa: BLE001 - the agent goes on without it
        log.exception("could not measure for task %s", task_id)
        return False, "CodeNib could not measure it"


def _listen(
    tasks: TaskStore, task_id: str, worktree: Path, stop: threading.Event
) -> None:
    while not stop.wait(_LOOK_SECONDS):
        try:
            with _folder(worktree) as folder:
                if folder is None:
                    continue
                for name, title in _requests(folder):
                    ok, text = _said(tasks, task_id, worktree, title, stop)
                    if stop.is_set():
                        return
                    _answer(folder, name, ok, text)
        except OSError:
            log.exception("could not read what task %s asks to measure", task_id)


@contextmanager
def listening(tasks: TaskStore, task_id: str, worktree: Path) -> Iterator[None]:
    """Measure what the agent asks for while it runs; what is still being
    measured when it ends is dropped."""

    stop = threading.Event()
    listener = threading.Thread(
        target=_listen, args=(tasks, task_id, worktree, stop), daemon=True
    )
    listener.start()
    try:
        yield
    finally:
        stop.set()
        listener.join(timeout=15)


__all__: List[str] = ["in_words", "listening", "tool"]
