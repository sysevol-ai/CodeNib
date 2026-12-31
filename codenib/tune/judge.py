# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Whether one version gives the same answer as another, and which is faster.

The two take turns, each time in fresh processes, on data nobody saw before,
in an order drawn anew. A turn also compares what both wrote. A gain counts
when it is 3% or more and there in eleven of twelve turns, or in fifteen of
eighteen; or when it is 10% or more and there in each of eight. A version that
does not look better after six, or has lost four, is not run further. The best
version so far takes part in every turn, so that two good versions are told
apart by runs side by side and not by their numbers.

What is quick at one size may be slow at another, so a faster version also
takes turns at some of the other sizes, twelve at most. That it is slower there
takes the same proof as that it is faster here, so a small loss can go unseen:
no loss found is not the same as none.
"""

from __future__ import annotations

import json
import random
import secrets
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ..annotations.person_env import own_environ
from .build import STOPPED, boxed
from .launch import Launch, words

WORTH = 0.03
#: Turns before it may be given up, before it may count, and at most; and how
#: many of them it may lose, before twelve are over and at the end. A machine
#: that is busy for a moment costs a real gain of 6% two turns now and then.
FIRST, ENOUGH, ALL = 6, 12, 18
MAY_LOSE, MAY_LOSE_AT_ALL = 1, 3
#: Enough for a gain this large that is there in every turn.
CLEAR, CLEAR_TURNS = 0.10, 8
START_TIMEOUT = 120.0
#: Bytes of data up to which other sizes are checked at the same time.
SIDE_BY_SIDE = 128 << 20
#: At another size, a version that was the quicker in two of the first three
#: turns is not run further there.
GLANCE, GLANCE_WON = 3, 2
#: An experiment shows where the time goes and is kept by nobody, so a few
#: turns do.
PROBE_TURNS = 5

#: Told of each turn: what every one so far took, the code before and then the
#: version, and the share saved.
OnTurn = Callable[[Sequence[Tuple[float, float]], float], None]


class RunError(RuntimeError):
    """The kernel did not run to its end, in words for the agent."""


class Stopped(RunError):
    """Nobody waits for the answer any more, which says nothing of the kernel."""


@dataclass
class Verdict:
    #: ``faster``, ``same``, ``slower`` or ``wrong``.
    state: str
    before: float = 0.0
    after: float = 0.0
    #: The share of the time it saves, and where 95 of 100 repeats put it.
    saved: float = 0.0
    range: Tuple[float, float] = (0.0, 0.0)
    won: int = 0
    turns: int = 0
    note: str = ""
    checked: int = 0
    pairs: List[Tuple[float, float]] = field(default_factory=list)
    #: The same against the best version so far, if there was one.
    over: Optional["Verdict"] = None


def order(launch: Launch, root: Path, library: Path, **more: Any) -> Dict[str, Any]:
    data = [
        {"name": a.name, "dtype": a.dtype, "count": a.count, "role": a.role}
        | {"fill": a.fill, "picture": bool(a.picture)}
        for a in launch.data
    ]
    asked: Dict[str, Any] = {
        "library": str(library),
        "sizes": launch.sizes,
        "data": data,
        "inputs": launch.inputs,
        "root": str(root),
        "gpu": launch.gpu,
    }
    return {**asked, **more}


def _words(done: subprocess.CompletedProcess) -> str:
    if done.returncode < 0:
        import signal

        try:
            name = signal.Signals(-done.returncode).name
        except ValueError:
            name = str(-done.returncode)
        return f"the kernel crashed ({name}): does it write past a buffer?"
    last = (done.stderr or "").strip().splitlines()[-1:]
    return last[0] if last else f"the run ended with {done.returncode}"


def _wait(
    argv: List[str], timeout: float, env: Mapping[str, str]
) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        argv,
        env=dict(env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    until = time.monotonic() + timeout
    with process:
        while True:
            try:
                _, said = process.communicate(timeout=0.2)
                return subprocess.CompletedProcess(argv, process.returncode, "", said)
            except subprocess.TimeoutExpired:
                late = time.monotonic() > until
                if late or STOPPED.get()():
                    process.kill()
                    process.communicate()
                    if not late:
                        raise Stopped("stopped") from None
                    why = f"it did not end within {timeout:.0f} s"
                    raise RunError(why) from None


def start(asked: Mapping[str, Any], timeout: float = START_TIMEOUT) -> Dict[str, Any]:
    """One process that runs the kernel; its answer, or ``RunError``."""

    with tempfile.TemporaryDirectory(prefix="codenib-tune-") as folder:
        question, answer = Path(folder) / "q.json", Path(folder) / "a.json"
        question.write_text(json.dumps({**asked, "answer": str(answer)}), "utf-8")
        argv = [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("worker.py")),
            str(question),
        ]
        env = own_environ()
        if asked.get("gpu"):  # numbered as nvidia-smi numbers them
            env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
            env["CUDA_VISIBLE_DEVICES"] = str(asked["gpu"])
        done = _wait(boxed(argv, Path(folder)), timeout, env)
        if not answer.exists():
            raise RunError(_words(done))
        got = json.loads(answer.read_text("utf-8"))
    if got.get("error"):
        raise RunError(str(got["error"]))
    return got


def differs(launch: Launch, right: Path, other: Path) -> str:
    """What is wrong with an answer, or "" for one that holds."""

    import numpy as np

    with np.load(right) as a, np.load(other) as b:
        for key in b.files:
            name = key.partition("@")[0]
            want, got = a[key], b[key]
            if not np.issubdtype(want.dtype, np.floating):
                bad = want != got
            else:
                want, got = want.astype(np.float64), got.astype(np.float64)
                fine = np.isfinite(want)
                top = float(np.abs(want[fine]).max()) if fine.any() else 0.0
                loose = {"float16": 1e-2, "float32": 1e-4}.get(str(a[key].dtype), 1e-9)
                relative = launch.tolerance.get("relative", loose)
                absolute = launch.tolerance.get(
                    "absolute", 0.0 if launch.tolerance else loose * 1e-2 * top
                )
                with np.errstate(invalid="ignore", over="ignore"):
                    near = np.abs(got - want) <= absolute + relative * np.abs(want)
                # Anything is as near to infinity as anything else.
                near &= fine
                bad = ~(near | (want == got) | (np.isnan(want) & np.isnan(got)))
            if bad.any():
                at = int(np.argmax(bad))
                share = f"{int(bad.sum()):,} of {bad.size:,} values"
                return f"{name}[{at}] is {got[at]:.6g}, was {want[at]:.6g} ({share})"
    return ""


def unwritten(launch: Launch, answers: Path) -> str:
    """The first output that the original left as it was filled."""

    import numpy as np

    with np.load(answers) as a:
        for arg in launch.data:
            if arg.role != "out":
                continue
            raw = a[f"{arg.name}@0"].view(np.uint8)
            left = raw == (0x7F if arg.is_float else 0xA5)
            whole = left.reshape(-1, np.dtype(arg.dtype).itemsize).all(axis=1)
            if whole.any() and arg.dtype not in ("int8", "uint8", "bool"):
                return (
                    f"{arg.name}[{int(np.argmax(whole))}] is never written "
                    f"({int(whole.sum()):,} of {whole.size:,}): is its count right? "
                    "If it is meant to be left alone, give it role inout"
                )
    return ""


def _turn(
    launch: Launch,
    root: Path,
    libraries: Sequence[Path],
    sizes: Mapping[str, int],
    answers: bool = True,
) -> Tuple[List[float], str]:
    """All on the same new data: how long each took, and how the second is
    wrong by the first, where the answers are asked for."""

    seed = secrets.randbits(48)
    with tempfile.TemporaryDirectory(prefix="codenib-turn-") as folder:
        took = [0.0] * len(libraries)
        for i in random.sample(range(len(libraries)), len(libraries)):
            kept = answers and i < 2
            more = {"out": f"{folder}/{i}.npz", "both": i == 0} if kept else {}
            asked = order(
                launch, root, libraries[i], sizes=dict(sizes), seed=seed, **more
            )
            took[i] = statistics.median(start(asked)["ms"])
        if not answers:
            return took, ""
        return took, differs(launch, Path(folder) / "0.npz", Path(folder) / "1.npz")


def spread(pairs: Sequence[Tuple[float, float]]) -> Tuple[float, float, float]:
    """The share saved, and where 95 of 100 repeats of it would lie."""

    def share(of: Sequence[Tuple[float, float]]) -> float:
        return 1 - statistics.median([b / a for a, b in of])

    draw = random.Random(1)
    tries = sorted(share(draw.choices(pairs, k=len(pairs))) for _ in range(1000))
    return share(pairs), tries[25], tries[974]


def _so_far(pairs: Sequence[Tuple[float, float]]) -> Tuple[int, float, str]:
    """How often the second was quicker, what it saves, and whether that is
    ``clear`` by now, ``hopeless``, or not told yet."""

    n, won = len(pairs), sum(b < a for a, b in pairs)
    saved, lost = 1 - statistics.median([b / a for a, b in pairs]), n - won
    if n >= CLEAR_TURNS and not lost and saved >= CLEAR:
        return won, saved, "clear"
    if n >= FIRST and (lost > MAY_LOSE_AT_ALL or saved < WORTH):
        return won, saved, "hopeless"
    if n >= ALL or (n >= ENOUGH and lost <= MAY_LOSE):
        return won, saved, "clear"
    return won, saved, ""


def _verdict(
    pairs: List[Tuple[float, float]], told: str = "", checked: int = 0
) -> Verdict:
    """``told`` is what the turns said when they first said something."""

    won, _, _ = _so_far(pairs)
    saved, low, high = spread(pairs)
    state = "same"
    if told == "clear":
        state = "faster"
    elif won <= 1 and saved <= -WORTH:
        state = "slower"
    return Verdict(
        state,
        before=statistics.median(a for a, _ in pairs),
        after=statistics.median(b for _, b in pairs),
        saved=saved,
        range=(low, high),
        won=won,
        turns=len(pairs),
        checked=checked,
        pairs=pairs,
    )


def _elsewhere(launch: Launch, root: Path, before: Path, after: Path) -> str:
    """How ``after`` is wrong at one of the other sizes, or "". Nothing is
    timed, so small ones run side by side."""

    def one(sizes: Dict[str, int]) -> str:
        try:
            _, bad = _turn(launch, root, [before, after], sizes)
        except Stopped:
            raise
        except RunError as exc:
            bad = str(exc)
        return f"At {words(sizes)}, {bad}" if bad else ""

    small = all(sum(launch.bytes(sizes)) < SIDE_BY_SIDE for sizes in launch.also)
    with ThreadPoolExecutor(4 if small else 1) as pool:
        runs = [pool.submit(copy_context().run, one, s) for s in launch.also]
        return next((bad for bad in (r.result() for r in runs) if bad), "")


def side_by_side(
    launch: Launch, root: Path, before: Path, after: Path
) -> Tuple[float, float]:
    """The share of the time of ``before`` that ``after`` takes, and its time
    in ms, whatever it answers."""

    pairs = [
        _turn(launch, root, [before, after], launch.sizes, answers=False)[0]
        for _ in range(PROBE_TURNS)
    ]
    share = statistics.median(b / a for a, b in pairs)
    return share, statistics.median(b for _, b in pairs)


def at_size(
    launch: Launch, root: Path, before: Path, after: Path, sizes: Mapping[str, int]
) -> Verdict:
    """Whether ``after`` is ``slower`` at these sizes, or ``same``: that no loss
    was told from chance. Of a gain there it says nothing."""

    pairs: List[Tuple[float, float]] = []
    told = ""
    while len(pairs) < ENOUGH and not told:
        try:
            took, bad = _turn(launch, root, [before, after], sizes)
        except Stopped:
            raise
        except RunError as exc:
            bad = str(exc)
        if bad:
            return Verdict("wrong", note=f"At {launch.apart(sizes)}, {bad}")
        pairs.append((took[0], took[1]))
        if len(pairs) == GLANCE and sum(b < a for a, b in pairs) >= GLANCE_WON:
            break
        # The code before, as if it were the version.
        told = _so_far([(b, a) for a, b in pairs])[2]
    verdict = _verdict(pairs)
    verdict.state = "slower" if told == "clear" else "same"
    return verdict


def judge(
    launch: Launch,
    root: Path,
    before: Path,
    after: Path,
    on_turn: Optional[OnTurn] = None,
    best: Optional[Path] = None,
) -> Verdict:
    """``before`` and ``after`` are libraries of the same launch, and so is
    ``best``, the best version there was."""

    checked = len(launch.also)
    bad = _elsewhere(launch, root, before, after)
    if bad:
        return Verdict("wrong", note=bad)
    all_of = [before, after, *([best] if best else [])]
    pairs: List[Tuple[float, float]] = []
    over: List[Tuple[float, float]] = []
    told = told_over = ""
    while len(pairs) < ALL:
        try:
            took, bad = _turn(launch, root, all_of, launch.sizes)
        except Stopped:
            raise
        except RunError as exc:
            return Verdict("wrong", note=str(exc))
        if bad:
            return Verdict("wrong", note=bad)
        pairs.append((took[0], took[1]))
        _, saved, how = _so_far(pairs)
        told = told or how
        if on_turn:
            on_turn(pairs, saved)
        if best:
            over.append((took[2], took[1]))
            told_over = told_over or _so_far(over)[2]
        if told == "hopeless" or (told and (not best or told_over)):
            break
    verdict = _verdict(pairs, told, checked + 1)
    if over:
        verdict.over = _verdict(over, told_over)
    return verdict
