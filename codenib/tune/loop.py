# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""One thread's kernel: the first look, each version tried, the one kept.

The agent asks through files (see ``cli``) and CodeNib measures, one kernel at
a time on a machine. What is found goes into the task's ``trials`` as it is
found, for the window to show, and every version's files stay in the task's
folder, so that any of them can still be kept when the agent is done.
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import json
import logging
import os
import re
import shlex
import shutil
import stat
import statistics
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from filelock import FileLock, Timeout

from ..annotations.model import AnnotationError
from ..annotations.tasks import TaskStore
from ..paths import user_state_dir
from . import build, cli, gpu, judge, launch, lens, service

log = logging.getLogger(__name__)

EVERY = 0.15
NAMES = {"cpu": "processor", "cuda": "GPU", "metal": "GPU"}
MOST_VERSIONS = 60
#: The other sizes a faster version is timed at too: the first so many of those
#: that take at least this share of the time the real one takes.
OTHERS, WORTH_TIMING = 3, 0.1
ONE_SIZE = (
    "None of the other sizes takes long enough to be timed, so nobody would see that "
    "a version is slower there. Unless the project calls the kernel with this size "
    "only, start again with half and twice the size in also."
)
#: What turns took: the code before, and then the version.
Pairs = Sequence[Tuple[float, float]]
#: Bytes of one question: a launch, and the script that makes its data.
MOST_ASKED = 1 << 20


class TuneError(AnnotationError):
    """Why nothing was measured, in words for whoever asked."""


def hint(root: Path) -> str:
    """How an agent finds the tool; "" where no kernel could be measured."""

    argv = ["git", "-C", str(root), "ls-files", "--", *(f"*{e}" for e in launch.CHIPS)]
    found = subprocess.run(argv, capture_output=True, text=True, check=False)
    command = shlex.join([sys.executable, "-I", str(Path(cli.__file__))])
    said = ""
    if found.stdout.strip():
        said = (
            "\n\nWhen the person wants a function or a GPU kernel to run faster, "
            f"first run\n{command}\nand work as it says: CodeNib measures each "
            "version on this machine, and the person follows it in the app."
        )
    try:
        named = sorted(service.services())
    except service.ServiceError:
        named = []
    if named:
        said += (
            "\n\nThe person named measuring services of their own: "
            f"{', '.join(named)}. One measures on a machine of its own. When you "
            "work in a search of one, through tools the person gave you, run"
            f"\n{command} show SERVICE SEARCH\nonce, with the id the service "
            "gives the search: the person then follows that search in this thread."
        )
    return said


def _held(name: str) -> str:
    """The searches a service does hold, for an agent that named another."""

    try:
        held = asyncio.run(service.searches(name))
    except service.ServiceError:
        return ""
    if not held:
        return f". {name} holds no search yet"
    names = ", ".join(f"{one['id']} ({one['title']})" for one in held[:8])
    return f". {name} holds: {names}"


def _short(text: Any, most: int) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= most else words[: most - 1].rstrip() + "…"


class Tune:
    """The kernel of one task. Its folder outlives the worktree."""

    def __init__(self, tasks: TaskStore, task_id: str) -> None:
        self.tasks, self.id = tasks, task_id
        self.folder = tasks.run_dir(task_id) / "tune"

    # ---------- what is on record ----------

    @property
    def trials(self) -> Dict[str, Any]:
        return self.tasks.get(self.id).trials

    def _save(self, trials: Dict[str, Any]) -> None:
        self.tasks.update(self.id, trials=trials)

    def _own(self) -> None:
        """Refuse in a thread that shows what a measuring service holds
        (``service``). None of that was measured here and none of its files are
        kept here: to put a version of it into the worktree would take the
        files its record names out of the worktree."""

        source = self.trials.get("source")
        if source:
            raise TuneError(
                f"This thread shows a search that {source.get('service')} "
                "measures. To measure a kernel on this machine, the person starts "
                "another thread"
            )

    def _launch(self) -> launch.Launch:
        self._own()
        path = self.folder / "launch.json"
        if not path.is_file():
            raise TuneError("Nothing is measured yet: run start first")
        script = self.folder / "make.py"
        return launch.read(
            json.loads(path.read_text("utf-8")),
            self.folder / "v0" / "tree",
            str(script) if script.is_file() else "",
        )

    def _set(self, version: str, chip: str, **result: Any) -> None:
        trials = self.trials
        for v in trials.get("versions", ()):
            if v["id"] == version:
                v["on"][chip] = {**v["on"].get(chip, {}), **result}
        self._save(trials)

    def _replace(self, version: str, chip: str, result: Dict[str, Any]) -> None:
        trials = self.trials
        for v in trials.get("versions", ()):
            if v["id"] == version:
                v["on"][chip] = result
        self._save(trials)

    def _found_wrong(self, version: str, chip: str, verdict: judge.Verdict) -> None:
        """A version that was timed and then gave a wrong answer."""

        self._replace(version, chip, _result(verdict))
        self._not_best(version, chip)

    # ---------- the first look ----------

    def start(self, root: Path, given: Dict[str, Any], script: str = "") -> str:
        """Fix how the kernel is called and what is right, and say why it is
        slow. Starting again forgets the versions tried before."""

        self._own()
        new, was = self.folder.with_name("tune-new"), self.trials
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        try:
            if script:
                (new / "make.py").write_text(script, "utf-8")
            given, busy = _on_a_gpu(given, root)
            asked = launch.read(given, root, str(new / "make.py") if script else "")
            (new / "launch.json").write_text(json.dumps(given), "utf-8")
            self._save(
                {
                    "kernel": {"function": asked.function, "path": asked.file},
                    "chips": [{"id": asked.chip, "name": NAMES[asked.chip]}],
                    "versions": [],
                    "looking": True,
                }
            )
            build.snapshot(asked, root, new / "v0" / "tree")
            library = build.build(
                asked, root, new / "v0" / "tree", new / "v0" / "build"
            )
            took = self._answers(asked, root, library, new)
            sight = lens.see(asked, root, library, new / "v0" / "tree")
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            self._save(was)
            raise
        shutil.rmtree(self.folder, ignore_errors=True)
        new.rename(self.folder)
        tree = self.folder / "v0" / "tree"
        chip: Dict[str, Any] = {
            "id": asked.chip,
            "name": _chip_name(sight.chip) or NAMES[asked.chip],
            "before": sight.ms,
            "input": asked.input_words(),
            "also": [
                {"at": asked.apart(sizes), "sizes": sizes}
                for sizes, ms in zip(asked.also, took[1:], strict=True)
                if sizes != asked.sizes and ms >= WORTH_TIMING * took[0]
            ][:OTHERS],
        }
        if sight.least:
            chip["limit"] = {
                "ms": sight.least,
                "name": "data",
                "why": "Reading its inputs and writing its outputs once takes this "
                "long on this chip, with nothing computed",
            }
        self._save(
            {
                "kernel": {"function": asked.function, "path": asked.file},
                "chips": [chip],
                "before": {asked.chip: _seen(sight, tree)},
                "versions": [],
                "now": "0",
                "best": "",
            }
        )
        only = "" if chip["also"] else ONE_SIZE
        return "\n".join(filter(None, [lens.words(sight, tree), busy, only]))

    def _answers(
        self, asked: launch.Launch, root: Path, library: Path, folder: Path
    ) -> List[float]:
        """How long the original takes at the real sizes and at each of the
        others. A launch whose original does not give one whole answer at all
        of them is refused."""

        took = []
        for sizes in (asked.sizes, *asked.also):
            where = launch.words(sizes)
            files = [folder / "a.npz", folder / "b.npz"]
            for path in files:
                order = judge.order(
                    asked, root, library, sizes=sizes, seed=11, out=str(path), both=True
                )
                ran = judge.start(order)
            took.append(statistics.median(ran["ms"]))
            left = judge.unwritten(asked, files[0])
            if left:
                raise TuneError(f"At {where}, {left}")
            off = judge.differs(asked, *files)
            for path in files:
                path.unlink()
            if off:
                raise TuneError(
                    f"At {where}, the code gives two answers for the same data: {off}. "
                    "Widen the tolerance, or give data on which it is stable"
                )
        return took

    # ---------- a version ----------

    def attempt(self, root: Path, title: str, why: str = "") -> str:
        """Measure what is in the worktree now against the code before."""

        asked = self._launch()
        trials = self.trials
        versions = trials.get("versions", [])
        if len(versions) >= MOST_VERSIONS:
            raise TuneError(f"{MOST_VERSIONS} versions were tried: start again")
        number = 1 + max((int(v["id"]) for v in versions), default=0)
        folder = self.folder / f"v{number}"
        shutil.rmtree(folder, ignore_errors=True)
        try:
            build.snapshot(asked, root, folder / "tree")
        except build.BuildError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            return _not_built(exc, self.folder)
        same = self._same_as(folder / "tree")
        if same is not None:
            shutil.rmtree(folder)
            known = "the code before" if not same else f"version {same}"
            return f"This is {known}: edit the kernel first"
        try:
            library = build.build(asked, root, folder / "tree", folder / "build")
        except build.BuildError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            return _not_built(exc, self.folder)
        files = diffs(self.folder / "v0" / "tree", folder / "tree")
        own = next((f for f in files if f["path"] == asked.file), files[0])
        versions.append(
            {
                "id": str(number),
                "title": _short(title, 200) or f"Version {number}",
                "why": _short(why, 400),
                "path": own["path"],
                "diff": own["diff"],
                "files": files,
                "on": {asked.chip: {"state": "measuring"}},
            }
        )
        self._save({**trials, "versions": versions, "now": str(number)})
        best = str(trials.get("best") or "")
        verdict = self._measure(asked, root, str(number), library)
        said = [_verdict_words(number, verdict, best)]
        if verdict.state == "wrong":
            return said[0]
        # Before where its time goes: a person may keep it from now on, and
        # should know by then that it is slower at another size.
        if verdict.state == "faster":
            there = self._elsewhere(asked, root, str(number), library)
            if there and there[-1][1].state == "wrong":
                return _verdict_words(number, there[-1][1], best)
            said += _there_words(there)
        with contextlib.suppress(judge.RunError):
            sight = lens.see(asked, root, library, folder / "tree")
            self._set(str(number), asked.chip, **_seen(sight, folder / "tree"))
            said.append(self._moved(asked, sight, folder))
        return "\n".join(said)

    def probe(self, root: Path, title: str) -> str:
        """Time what is in the worktree as an experiment, which need not be
        right: the kernel without its arithmetic, say, to see what its reads
        take alone. Then the version it was made from is put back."""

        asked = self._launch()
        trials = self.trials
        probes = list(trials.get("probes", ()))
        if len(probes) >= MOST_VERSIONS:
            raise TuneError(f"{MOST_VERSIONS} experiments were made: start again")
        of = str(trials.get("now") or "0")
        made = self.folder / f"v{of}"
        changed: List[Dict[str, str]] = []

        def back() -> None:
            for one in changed:
                was = made / "tree" / one["path"]
                leave(root, one["path"], was.read_bytes() if was.is_file() else None)

        folder = self.folder / "probe"
        shutil.rmtree(folder, ignore_errors=True)
        try:
            build.snapshot(asked, root, folder / "tree")
            changed = diffs(made / "tree", folder / "tree")
            if not changed:
                return f"This is {_called(of)}: leave something out of it first"
            library = build.build(asked, root, folder / "tree", folder / "build")
        except build.BuildError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            if build.STOPPED.get()():  # nobody is there to go on with it
                back()
            return _not_built(exc, self.folder)
        title = _short(title, 200) or "An experiment"
        self._save({**trials, "probes": [*probes, {"title": title, "of": of}]})
        again = f"The worktree holds {_called(of)} again."
        try:
            share, ms = judge.side_by_side(
                asked, root, made / "build" / "kernel.so", library
            )
            probes.append(
                {"title": title, "of": of, "share": round(share, 4), "ms": ms}
            )
        except judge.RunError as exc:
            raise TuneError(f"It did not run: {exc}. {again}") from exc
        finally:
            self._save({**self.trials, "probes": probes})
            back()
        return (
            f"{ms:.4g} ms: that is {share:.0%} of the time of {_called(of)}, so no "
            "better way to do what was left out saves more than the rest. It is no "
            "least time: what is still there can be done in another way too, and "
            f"take less. {again}"
        )

    def _measure(
        self, asked: launch.Launch, root: Path, version: str, library: Path
    ) -> judge.Verdict:
        def turn(pairs: Pairs, saved: float) -> None:
            so_far = {"turns": [len(pairs), judge.ALL], "pairs": _each(pairs)}
            self._set(version, asked.chip, saved=saved, **so_far)

        before = self.folder / "v0" / "build" / "kernel.so"
        best = str(self.trials.get("best") or "")
        rival = self.folder / f"v{best}" / "build" / "kernel.so" if best else None
        verdict = judge.judge(asked, root, before, library, turn, rival)
        result = _result(verdict)
        if verdict.state != "wrong":
            result["pairs"] = _each(verdict.pairs)
        trials = self.trials
        if verdict.over:
            result["over"] = {"id": best, **_result(verdict.over)}
        if verdict.state == "faster":
            if _leads(result):
                trials["best"] = version
            also = trials["chips"][0].get("also")
            result["timing"] = also[0]["at"] if also else ""
        for v in trials["versions"]:
            if v["id"] == version:
                v["on"][asked.chip] = result
        self._save(trials)
        return verdict

    def _elsewhere(
        self, asked: launch.Launch, root: Path, version: str, library: Path
    ) -> List[Tuple[str, judge.Verdict]]:
        """Time a faster version at the other sizes too, where it was not yet:
        it may be slower there. What was found, up to the first that is wrong."""

        trials = self.trials
        on = next(v for v in trials["versions"] if v["id"] == version)["on"]
        known = list(on[asked.chip].get("at") or ())
        before = self.folder / "v0" / "build" / "kernel.so"
        found, done = [], {one["at"] for one in known}
        left = [o for o in trials["chips"][0].get("also") or () if o["at"] not in done]
        for i, other in enumerate(left):
            self._set(version, asked.chip, timing=other["at"])
            verdict = judge.at_size(asked, root, before, library, other["sizes"])
            found.append((other["at"], verdict))
            if verdict.state == "wrong":
                self._found_wrong(version, asked.chip, verdict)
                break
            known.append(
                {
                    "at": other["at"],
                    "verdict": verdict.state,
                    "saved": round(verdict.saved, 4),
                    "won": [verdict.won, verdict.turns],
                }
            )
            after = left[i + 1]["at"] if left[i + 1 :] else ""
            self._set(version, asked.chip, at=known, timing=after)
        return found

    def _not_best(self, version: str, chip: str) -> None:
        """No version is held against one that was found wrong: the next best
        takes its place."""

        trials = self.trials
        if trials.get("best") != version:
            return
        others = [
            (v["on"][chip]["saved"], v["id"])
            for v in trials["versions"]
            if v["id"] != version and v["on"].get(chip, {}).get("verdict") == "faster"
        ]
        self._save({**trials, "best": max(others)[1] if others else ""})

    def _moved(self, asked: launch.Launch, now: lens.Sight, folder: Path) -> str:
        """What a version changed in where the time goes, for the agent."""

        was = self.trials["before"][asked.chip]
        out = []
        if now.waiting is not None and was.get("split"):
            computing, waiting = lens.split(now)
            out.append(
                f"Computing and close reads {was['split'][0]:.4g} -> "
                f"{computing:.4g} ms, "
                f"waiting for memory {was['split'][1]:.4g} -> {waiting:.4g} ms."
            )
        if now.least:
            left = lens.LITTLE_LEFT if now.done else ""
            out.append(f"Moving its data once: {now.least:.4g} ms.{left}")
        return "\n".join([*out, *lens.by_line(now, folder / "tree", 5)])

    def _same_as(self, tree: Path) -> Optional[int]:
        for number in [0, *(int(v["id"]) for v in self.trials.get("versions", ()))]:
            if not diffs(self.folder / f"v{number}" / "tree", tree):
                return number
        return None

    # ---------- going back, and keeping ----------

    def files(self, root: Path) -> Dict[str, Optional[bytes]]:
        """What the worktree has in the files that ``put`` would change."""

        names = {f["path"] for v in self.trials["versions"] for f in v["files"]}
        return {
            name: (root / name).read_bytes() if (root / name).is_file() else None
            for name in sorted(names)
        }

    def put(self, root: Path, version: str) -> None:
        """A version's files into the worktree; ``0`` is the code before."""

        self._own()
        known = [v["id"] for v in self.trials.get("versions", ())]
        if version != "0" and version not in known:
            raise TuneError(f"There is no version {version!r}")
        chosen = self.folder / f"v{version}" / "tree"
        # Files another version added or changed go back to what they were.
        names = {
            f["path"]
            for v in self.trials.get("versions", ())
            for f in v.get("files", ())
        }
        for name in sorted(names):
            new, old = chosen / name, self.folder / "v0" / "tree" / name
            source = new if new.is_file() else old
            leave(root, name, source.read_bytes() if source.is_file() else None)
        self._save({**self.trials, "now": version})

    def measure(self, root: Path, title: str) -> None:
        """A version of a kernel whose call is known, measured for the person
        and not for an agent: it says why it was not, or it is on record."""

        many = len(self.trials.get("versions", ()))
        said = self.attempt(root, title)
        if len(self.trials.get("versions", ())) == many:
            raise TuneError(said)

    def check(self, root: Path, version: str) -> judge.Verdict:
        """Measure a version again from the worktree, on data of its own, and
        put what was found beside what was found the first time."""

        asked = self._launch()
        folder = self.folder / "kept"
        shutil.rmtree(folder, ignore_errors=True)
        build.snapshot(asked, root, folder / "tree")
        if self._same_as(folder / "tree") != int(version):
            raise TuneError("The files in the worktree are not that version")
        library = build.build(asked, root, folder / "tree", folder / "build")
        before = self.folder / "v0" / "build" / "kernel.so"

        def turn(pairs: Pairs, saved: float) -> None:
            so_far = {"turns": [len(pairs), judge.ALL]}
            self._set(version, asked.chip, again=so_far)

        turn([], 0.0)
        verdict = judge.judge(asked, root, before, library, turn)
        if verdict.state == "wrong":
            self._found_wrong(version, asked.chip, verdict)
            return verdict
        self._set(version, asked.chip, again=_result(verdict))
        if verdict.state == "faster":  # sizes there was no time for before
            there = self._elsewhere(asked, root, version, library)
            if there and there[-1][1].state == "wrong":
                return there[-1][1]
        return verdict

    def settle(self, root: Path) -> None:
        """As a turn ends: which version the worktree holds, and none that is
        still said to be measured."""

        trials = self.trials
        # What a measuring service holds is its own to change (``service``).
        if not trials.get("before") or trials.get("source"):
            return
        for v in trials["versions"]:
            for result in v["on"].values():
                if result.get("state") == "measuring":
                    result.update(state="none", note="Stopped")
                    result.pop("saved", None)
                    result.pop("pairs", None)
                result.pop("timing", None)
        folder = self.folder / "now"
        shutil.rmtree(folder, ignore_errors=True)
        try:
            build.snapshot(self._launch(), root, folder)
            same = self._same_as(folder)
            # The code before is 0, and "" is code that nobody measured.
            trials["now"] = "" if same is None else str(same)
        except (build.BuildError, OSError, ValueError):
            trials["now"] = ""
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self._save(trials)

    def listed(self) -> str:
        trials = self.trials
        if not trials:
            return "Nothing is measured yet: run start first"
        source = trials.get("source")
        if source:
            return (
                f"This thread shows a search as {source.get('service')} holds it, "
                f"with {len(trials['versions'])} versions. Ask that service, with "
                "its own tools, what it found of each"
            )
        chip = trials["chips"][0]
        rows = [f"0  {chip['before']:.4g} ms  the code before"]
        for v in trials["versions"]:
            r = v["on"].get(chip["id"], {})
            if r.get("state") == "timed":
                ms = chip["before"] * (1 - r["saved"])
                what = f"{ms:.4g} ms  saves {r['saved']:.1%} ({r['verdict']})"
                slow = [o["at"] for o in r.get("at", ()) if o["verdict"] == "slower"]
                what += f", slower at {' and '.join(slow)}" if slow else ""
            else:
                what = f"{r.get('state')}  {r.get('note', '')}"
            rows.append(f"{v['id']}  {what}  {v['title']}")
        return "\n".join(rows)

    def answer(self, root: Path, asked: Dict[str, Any]) -> str:
        """One question of the agent's."""

        do = asked.get("do")
        if do == "start":
            return self.start(root, asked.get("launch"), str(asked.get("inputs") or ""))
        if do == "try":
            return self.attempt(root, asked.get("title", ""), asked.get("why", ""))
        if do == "probe":
            return self.probe(root, asked.get("title", ""))
        if do == "use":
            version = str(asked.get("version") or "0")
            self.put(root, version)
            return f"The worktree holds {_called(version)}"
        if do == "list":
            return self.listed()
        if do == "show":
            return self.show(
                str(asked.get("service", "")), str(asked.get("search", ""))
            )
        raise TuneError(f"unknown: {do!r}")

    def show(self, name: str, search: str) -> str:
        """Have this thread show a search that a measuring service holds."""

        mine = (
            "This thread's kernel is measured on this machine: a search of a "
            "measuring service is shown in a thread of its own"
        )
        if self.trials and not self.trials.get("source"):
            raise TuneError(mine)
        try:
            found = asyncio.run(service.read(name, search))
        except service.NotHeld as exc:
            raise TuneError(f"{exc}{_held(name)}") from exc
        except service.ServiceError as exc:
            raise TuneError(str(exc)) from exc
        if not service.show(self.tasks, self.id, found).get("source"):
            raise TuneError(mine)
        versions = len(found["versions"])
        return (
            f"The person follows {found.get('title') or search} in this thread from "
            f"now on, as {name} holds it: {versions} version"
            f"{'' if versions == 1 else 's'} so far. CodeNib reads it again by itself"
        )


def _on_a_gpu(given: Dict[str, Any], root: Path) -> Tuple[Dict[str, Any], str]:
    """A CUDA launch with the GPU it is measured on, built for that GPU, and
    a word when others are using it."""

    if launch.read(given, root).chip != "cuda" or given.get("gpu"):
        return given, ""
    found = gpu.pick()
    if not found:
        return given, ""
    flags = [str(f) for f in given.get("flags") or ()]
    named = ("-arch", "-gencode", "--gpu-architecture", "--generate-code")
    if found.arch and not any(f.startswith(named) for f in flags):
        flags.append(f"-arch={found.arch}")
    said = "Every GPU here is in use, so times may be uneven." if found.busy else ""
    return {**given, "gpu": found.uuid, "flags": flags}, said


def _not_built(exc: build.BuildError, folder: Path) -> str:
    """The compiler's words, with the paths the agent knows."""

    said = re.sub(
        re.escape(str(folder.resolve())) + r"/v\d+/(tree|build)/", "", str(exc)
    )
    lines = said.splitlines()
    errors = [i for i, line in enumerate(lines) if "error" in line.lower()]
    shown = sorted({k for i in errors[:4] for k in range(i, min(i + 3, len(lines)))})
    words = "\n".join(lines[i] for i in shown) or said[:1500]
    return f"It does not compile, so it is not a version yet:\n{words}"


def _called(version: str) -> str:
    return "the code before" if version == "0" else f"version {version}"


def _chip_name(said: str) -> str:
    """``Intel(R) Xeon(R) Processor @ 2.10GHz`` -> ``Intel Xeon``."""

    words = said.replace("(R)", "").replace("(TM)", "").split(" @ ")[0].split()
    return " ".join(w for w in words if w not in ("Processor", "CPU", "NVIDIA"))


def _seen(sight: lens.Sight, tree: Path) -> Dict[str, Any]:
    out: Dict[str, Any] = {"lines": lens.texts(sight, tree)}
    if sight.waiting is not None:
        out["split"] = [round(v, 6) for v in lens.split(sight)]
    return out


def _each(pairs: Pairs) -> List[List[float]]:
    """What each turn took, the code before and then the version, in ms."""

    return [[float(f"{ms:.4g}") for ms in pair] for pair in pairs]


def _result(verdict: judge.Verdict) -> Dict[str, Any]:
    if verdict.state == "wrong":
        return {"state": "wrong", "note": verdict.note}
    return {
        "state": "timed",
        "verdict": verdict.state,
        "saved": round(verdict.saved, 4),
        "range": [round(v, 4) for v in verdict.range],
        "ms": verdict.after,
        "won": [verdict.won, verdict.turns],
        "checked": verdict.checked,
    }


def _leads(result: Dict[str, Any]) -> bool:
    """Whether a version was a real gain on the code before and on the best
    there was."""

    over = result.get("over") or {"verdict": "faster"}
    return result.get("verdict") == over.get("verdict") == "faster"


def _verdict_words(number: int, verdict: judge.Verdict, best: str) -> str:
    if verdict.state == "wrong":
        return f"Version {number} is wrong, so it was not timed: {verdict.note}"
    says = {
        "faster": f"is faster: saves {verdict.saved:.1%} of the time",
        "slower": f"is slower: takes {-verdict.saved:.1%} longer",
        "same": f"is not shown to be faster ({verdict.saved:+.1%} saved)",
    }[verdict.state]
    low, high = verdict.range
    over = ""
    if verdict.over:
        o = verdict.over
        beats = {"faster": "beats", "same": "is no better than", "slower": "loses to"}
        over = (
            f"\nIt {beats[o.state]} version {best}, the best so far, which ran "
            f"beside it: {o.saved:+.1%}, quicker in {o.won} of {o.turns} turns."
        )
    return (
        f"Version {number} {says}, {verdict.before:.4g} -> {verdict.after:.4g} ms; "
        f"between {low:.1%} and {high:.1%}, quicker in {verdict.won} of "
        f"{verdict.turns} turns. Its answer is right on new data "
        f"at {verdict.checked} set{'s' if verdict.checked > 1 else ''} of sizes.{over}"
    )


def _there_words(there: List[Tuple[str, judge.Verdict]]) -> List[str]:
    """What a faster version does at the other sizes, for the agent."""

    out = [
        f"At {at} it is slower than the code before: takes {-v.saved:.1%} longer, "
        f"quicker in {v.won} of {v.turns} turns. Make it hold there too, or have the "
        "code choose by size."
        for at, v in there
        if v.state == "slower"
    ]
    fine = [at for at, v in there if v.state != "slower"]
    none = f"No loss could be told from chance at {' or '.join(fine)}."
    return out + ([none] if fine else [])


def diffs(before: Path, after: Path) -> List[Dict[str, str]]:
    """What a version changed, a file each, as ``diff -u`` has it from its
    first ``@@``."""

    names = {
        p.relative_to(tree).as_posix()
        for tree in (before, after)
        if tree.is_dir()
        for p in tree.rglob("*")
        if p.is_file()
    }
    out = []
    for name in sorted(names):
        old, new = (
            (
                (tree / name).read_text("utf-8", "replace").splitlines(keepends=True)
                if (tree / name).is_file()
                else []
            )
            for tree in (before, after)
        )
        # A file it no longer reads is not one it changed.
        if old == new or not (after / name).is_file():
            continue
        lines = list(difflib.unified_diff(old, new, n=3))[2:]
        text = "".join(x if x.endswith("\n") else x + "\n" for x in lines)
        out.append({"path": name, "diff": text})
    return out


@contextlib.contextmanager
def alone(stopped: Callable[[], bool] = lambda: False) -> Iterator[None]:
    """One measurement at a time on this machine."""

    folder = user_state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(folder / "tune.lock")
    while True:
        try:
            lock.acquire(timeout=0.5)
            break
        except Timeout:
            if stopped():
                raise TuneError("Stopped") from None
    try:
        yield
    finally:
        lock.release()


# An agent may write only in its worktree and CodeNib anywhere, so nothing the
# agent put there may lead CodeNib out of it: no link is followed, and each name
# is looked up from the folder before it, held open.

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextlib.contextmanager
def _inside(root: Path, parts: Sequence[str], make: bool) -> Iterator[int]:
    held = [os.open(root, os.O_RDONLY | os.O_DIRECTORY)]
    try:
        for part in parts:
            if part in ("", ".", ".."):
                raise OSError(f"{part!r} is not a folder's name")
            if make:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, dir_fd=held[-1])
            held.append(os.open(part, _FOLDER, dir_fd=held[-1]))
        yield held[-1]
    finally:
        for one in held:
            os.close(one)


def _put(folder: int, name: str, data: bytes, mode: int) -> None:
    """A file with that name and nothing else, whatever stood there."""

    # A name nobody could guess, made here and nowhere else.
    draft = f".{uuid.uuid4().hex}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(draft, flags, mode, dir_fd=folder), "wb") as file:
        os.fchmod(file.fileno(), mode)
        file.write(data)
    os.replace(draft, name, src_dir_fd=folder, dst_dir_fd=folder)


def leave(root: Path, name: str, data: Optional[bytes]) -> None:
    """Make a file of the worktree hold ``data``, or not be there."""

    *folders, last = Path(name).parts
    try:
        with _inside(root, folders, make=data is not None) as folder:
            if data is None:
                os.unlink(last, dir_fd=folder)
                return
            mode = 0o644
            with contextlib.suppress(FileNotFoundError):
                was = os.stat(last, dir_fd=folder, follow_symlinks=False)
                if stat.S_ISREG(was.st_mode):
                    mode = stat.S_IMODE(was.st_mode)
            _put(folder, last, data, mode)
    except FileNotFoundError:
        if data is not None:
            raise
    except OSError as exc:
        raise TuneError(f"{name} cannot be written: {exc.strerror or exc}") from exc


@contextlib.contextmanager
def asking(root: Path) -> Iterator[Optional[int]]:
    """The folder an agent asks in; None while there is none."""

    with contextlib.ExitStack() as held:
        try:
            folder = held.enter_context(_inside(root, cli.FOLDER.parts, make=False))
        except OSError:
            folder = None
        yield folder


def questions(folder: int) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """What was asked for, taken away: the name for its answer, and itself."""

    for name in sorted(n for n in os.listdir(folder) if n.endswith(".ask")):
        asked = None
        try:
            # Not waiting: a pipe has nobody at its other end.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as file:
                if stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    asked = json.loads(file.read(MOST_ASKED))
        except (OSError, ValueError):
            pass
        with contextlib.suppress(OSError):
            os.unlink(name, dir_fd=folder)
        if isinstance(asked, dict):
            yield name.removesuffix(".ask"), asked


def answer(folder: int, name: str, ok: bool, text: str) -> None:
    said = json.dumps({"ok": ok, "text": text}).encode()
    with contextlib.suppress(OSError):
        _put(folder, f"{name}.answer", said, 0o600)


class Listener:
    """Answers what a task's agent asks, for as long as its turn lasts."""

    def __init__(self, tasks: TaskStore, task_id: str, worktree: Path) -> None:
        self.tune, self.root = Tune(tasks, task_id), worktree
        self._over = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"tune-{task_id[-6:]}", daemon=True
        )

    def __enter__(self) -> "Listener":
        self._clear()
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._over.set()
        self._thread.join(timeout=judge.START_TIMEOUT)
        self._clear()
        try:
            self.tune.settle(self.root)
        except Exception:  # noqa: BLE001 - the turn itself has ended well
            log.exception("could not settle the versions of %s", self.tune.id)

    def _clear(self) -> None:
        with contextlib.suppress(OSError), asking(self.root) as folder:
            for name in os.listdir(folder) if folder is not None else ():
                with contextlib.suppress(OSError):
                    os.unlink(name, dir_fd=folder)
        *above, last = cli.FOLDER.parts
        with contextlib.suppress(OSError):
            with _inside(self.root, above, make=False) as folder:
                os.rmdir(last, dir_fd=folder)

    def _run(self) -> None:
        judge.STOPPED.set(self._over.is_set)
        while not self._over.wait(EVERY):
            try:
                with asking(self.root) as folder:
                    for name, asked in questions(folder) if folder is not None else ():
                        answer(folder, name, *self._found(asked))
            except OSError:
                log.exception("could not read what %s asks", self.tune.id)

    def _found(self, asked: Dict[str, Any]) -> Tuple[bool, str]:
        ok = True
        try:
            with contextlib.ExitStack() as held:
                # A search elsewhere takes no turn of this machine's.
                if asked.get("do") != "show":
                    held.enter_context(alone(self._over.is_set))
                text = self.tune.answer(self.root, asked)
        except (AnnotationError, launch.LaunchError) as exc:
            ok, text = False, str(exc)
        except (build.BuildError, judge.RunError) as exc:
            ok, text = False, str(exc)
        except Exception as exc:  # noqa: BLE001 - the agent must get an answer
            log.exception("could not measure for %s", self.tune.id)
            ok, text = False, f"CodeNib could not measure it: {exc}"
        return ok, text
