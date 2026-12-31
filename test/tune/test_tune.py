# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measuring the versions of a kernel, with a real compiler and real runs.

Nothing here asserts how fast this machine is: only what holds on any, that a
version doing a third of the work is found faster and a wrong one is caught.
"""

import contextlib
import contextvars
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from codenib.annotations import confine, runner, versions
from codenib.annotations.hunks import all_hunks, parse_patch
from codenib.annotations.model import AnnotationError
from codenib.annotations.tasks import TaskStore
from codenib.tune import (
    build,
    change,
    cli,
    gpu,
    judge,
    launch,
    lens,
    loop,
    record,
    worker,
)

needs_compiler = pytest.mark.skipif(not shutil.which("cc"), reason="needs cc")

KERNEL = """\
#include "work.h"
void scale(const float *x, float *y, int n) {
  for (int i = 0; i < n; i++) {
    float v = 0;
    for (int k = 0; k < TIMES; k++) v += half(x[i]) * 0.125f;
    y[i] = v;
  }
}
"""
HEADER = "#define TIMES 48\nstatic inline float half(float v) { return v * 0.5f; }\n"
#: The same answer with a sixth of the additions.
QUICK = KERNEL.replace("k < TIMES; k++", "k < TIMES; k += 6").replace("0.125f", "0.75f")
LAUNCH = {
    "function": "scale",
    "file": "src/scale.c",
    "sizes": {"n": 200000},
    "also": [{"n": 7}],
    "args": [
        {"name": "x", "type": "float", "count": "n", "fill": {"uniform": [-1, 1]}},
        {"name": "y", "type": "float", "count": "n", "role": "out"},
        {"name": "n", "type": "int", "value": "n"},
    ],
    "tolerance": {"relative": 1e-4, "absolute": 1e-6},
    "flags": ["-O2"],
}


def git(folder, *words):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *who, *words], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "scale.c").write_text(KERNEL)
    (root / "src" / "work.h").write_text(HEADER)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-qm", "A kernel")
    return root


@pytest.fixture
def tune(project, monkeypatch):
    # Fewer turns than a person gets: these gains are several times over.
    few = {"FIRST": 2, "ENOUGH": 4, "ALL": 4, "CLEAR_TURNS": 3}
    for name, turns in {**few, "MAY_LOSE": 0, "MAY_LOSE_AT_ALL": 0}.items():
        monkeypatch.setattr(judge, name, turns)
    # A quarter of the real size stays worth timing when the machine is busy.
    monkeypatch.setattr(loop, "WORTH_TIMING", 0.02)
    tasks = TaskStore(project)
    return loop.Tune(tasks, tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id)


# ---------- what an agent may write ----------


@pytest.mark.parametrize(
    "change, says",
    [
        ({"function": "a(); b"}, "not a function's name"),
        ({"file": "../../etc/passwd"}, "no file"),
        ({"flags": ["-O2; rm -rf x"]}, "is not taken"),
        ({"flags": ["-fplugin=x.so"]}, "is not taken"),
        ({"sizes": {"n": 0}}, "sizes"),
        ({"args": [LAUNCH["args"][0]]}, "nothing could be checked"),
        ({"also": [{"m": 3}]}, "does not name"),
        ({"tolerance": {"relative": 0.5}}, "between 0 and 0.1"),
        ({"grids": 1}, "unknown: grids"),
    ],
)
def test_a_launch_is_refused_in_words(project, change, says):
    with pytest.raises(launch.LaunchError, match=says):
        launch.read({**LAUNCH, **change}, project)


def test_a_count_is_only_arithmetic(project):
    bad = {**LAUNCH["args"][1], "count": "__import__('os').getpid()"}
    with pytest.raises(launch.LaunchError):
        launch.read({**LAUNCH, "args": [LAUNCH["args"][0], bad]}, project)


def test_a_fill_may_be_named_alone(project):
    args = [{**LAUNCH["args"][0], "fill": "normal"}, *LAUNCH["args"][1:]]
    assert launch.read({**LAUNCH, "args": args}, project).args[0].fill == {
        "normal": [0, 1]
    }


def test_a_gpu_kernel_is_launched_with_its_shape_or_by_the_host(project):
    (project / "k.cu").write_text("")
    (project / "k.metal").write_text("")
    given = {**LAUNCH, "flags": [], "file": "k.cu"}
    host = build.entry(launch.read(given, project), project / "k.cu")
    assert "  scale((" in host.replace("scale(", "scale((") and "<<<" not in host
    shaped = {**given, "grid": ["n / 64"], "group": [64]}
    text = build.entry(launch.read(shaped, project), project / "k.cu")
    assert "scale<<<dim3(" in text
    with pytest.raises(launch.LaunchError, match="grid and group"):
        launch.read({**given, "file": "k.metal"}, project)


GPUS = """\
GPU-aaaa, 9.0, 41234, 97
GPU-bbbb, 9.0, 3, 0
GPU-cccc, 9.0, 3, 88
"""


def cuda(project, **more):
    (project / "src" / "scale.cu").write_text(KERNEL)
    given = {**LAUNCH, "file": "src/scale.cu", "grid": ["n"], "group": [256]}
    return {**given, "flags": ["-O3"], **more}


def test_an_idle_gpu_is_taken_and_built_for(project, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(gpu, "all_of", lambda: gpu.read(GPUS))
    given, said = loop._on_a_gpu(cuda(project), project)
    assert (given["gpu"], given["flags"], said) == (
        "GPU-bbbb",
        ["-O3", "-arch=sm_90"],
        "",
    )
    assert launch.read(given, project).gpu == "GPU-bbbb"
    # The person's or the agent's own choice stands.
    for own in ({"gpu": "2"}, {"flags": ["-arch=sm_80"]}):
        taken, _ = loop._on_a_gpu(cuda(project, **own), project)
        assert {k: taken[k] for k in own} == own
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    assert loop._on_a_gpu(cuda(project), project) == (cuda(project), "")


def test_it_says_when_every_gpu_is_in_use(project, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(gpu, "all_of", lambda: gpu.read(GPUS.splitlines()[0]))
    given, said = loop._on_a_gpu(cuda(project), project)
    assert given["gpu"] == "GPU-aaaa" and "in use" in said
    monkeypatch.setattr(gpu, "all_of", list)
    assert loop._on_a_gpu(cuda(project), project) == (cuda(project), "")


def test_a_run_sees_only_the_gpu_it_was_given(monkeypatch):
    seen = {}

    def wait(argv, timeout, env):
        seen.update(env)
        return subprocess.CompletedProcess(argv, 1, "", "no such device")

    monkeypatch.setattr(judge, "_wait", wait)
    # What is the service's own is not for code an agent wrote.
    monkeypatch.setenv("CODENIB_CONTROL_TOKEN", "secret")
    with pytest.raises(judge.RunError, match="no such device"):
        judge.start({"gpu": "GPU-bbbb"})
    assert seen["CUDA_VISIBLE_DEVICES"] == "GPU-bbbb"
    assert "CODENIB_CONTROL_TOKEN" not in seen


def test_a_chip_that_may_not_be_sampled_still_gives_the_time(tmp_path, monkeypatch):
    def start(asked):
        if asked.get("samples"):
            raise judge.RunError("sampling: not allowed")
        ms = 2.0 if asked.get("near") else 8.0
        return {"chip": "H100", "ms": [ms], "touch": [1.0]}

    monkeypatch.setattr(lens, "start", start)
    asked = launch.Launch("f", "f.cu", "cuda", {"n": 1}, ())
    sight = lens.see(asked, tmp_path, tmp_path / "kernel.so", tmp_path)
    assert (sight.ms, sight.waiting, sight.lines) == (8.0, 0.75, [])
    assert "not known: sampling: not allowed" in lens.words(sight, tmp_path)


def test_the_lines_of_a_gpu_wait_no_longer_than_the_whole(tmp_path, monkeypatch):
    far = f"600 1 {tmp_path}/f.cu\n300 2 {tmp_path}/f.cu\n100 0 ?\n"
    near = f"100 1 {tmp_path}/f.cu\n800 2 {tmp_path}/f.cu\n100 0 ?\n"

    def start(asked):
        close = bool(asked.get("near"))
        done = {"chip": "H100", "ms": [5.0 if close else 10.0], "touch": [1.0]}
        return {**done, "places": near if close else far}

    monkeypatch.setattr(lens, "start", start)
    (tmp_path / "f.cu").write_text("load\nadd\n")
    asked = launch.Launch("f", "f.cu", "cuda", {"n": 1}, ())
    first, second = lens.see(asked, tmp_path, tmp_path / "k.so", tmp_path).lines
    # Close by, line 1 goes from 60% to 5% of the time before. Line 2 seems to
    # take longer, which is noise, so the three shares would pass the half that
    # the whole waits; they are brought down to it.
    assert (first["line"], first["share"]) == (1, 0.6)
    assert first["waiting"] == pytest.approx(0.55 * 0.5 / 0.6, abs=0.001)
    assert (second["line"], second["waiting"]) == (2, 0.0)


def test_the_guide_shows_a_launch_that_is_taken(project, capsys):
    (project / "src" / "softmax.c").write_text("")
    assert launch.read(json.loads(cli.EXAMPLE), project).function == "softmax"
    assert cli.main([]) == 0
    said = capsys.readouterr().out
    assert cli.EXAMPLE.splitlines()[1].strip() in said and "{{" not in said


def test_only_a_project_with_kernels_hears_of_it(project, tmp_path):
    assert "cli.py" in loop.hint(project)
    plain = tmp_path / "plain"
    plain.mkdir()
    git(plain, "init", "-q")
    assert loop.hint(plain) == ""


# ---------- the rules of a verdict ----------


def turns(monkeypatch, took, best=None):
    """A judge whose turns take what ``took`` says: before, after, the best."""

    left = iter(took)
    monkeypatch.setattr(judge, "_turn", lambda *a: (list(next(left)), ""))
    asked = launch.Launch("f", "f.c", "cpu", {"n": 1}, ())
    return judge.judge(asked, None, "a", "b", best=best)


def test_a_large_gain_is_called_after_eight_turns(monkeypatch):
    found = turns(monkeypatch, [(1.0, 0.8)] * 12)
    assert (found.state, found.turns, found.won) == ("faster", 8, 8)
    assert found.saved == pytest.approx(0.2)
    assert found.over is None


def test_a_small_gain_may_lose_a_turn_of_twelve_or_three_of_eighteen(monkeypatch):
    small, lost = (1.0, 0.95), (1.0, 1.01)
    sure = turns(monkeypatch, [lost] + [small] * 11)
    assert (sure.state, sure.won, sure.turns) == ("faster", 11, 12)
    # As a real gain of 6% went on an M6, that was given up after seven.
    late = turns(monkeypatch, [small, lost, small, lost] + [small] * 14)
    assert (late.state, late.won, late.turns) == ("faster", 16, 18)
    none = turns(monkeypatch, [small, small, lost] * 6)
    assert (none.state, none.won, none.turns) == ("same", 8, 12)


def test_no_gain_ends_after_six_turns(monkeypatch):
    found = turns(monkeypatch, [(1.0, 0.99)] * 12)
    assert (found.state, found.turns) == ("same", 6)
    assert turns(monkeypatch, [(1.0, 1.2)] * 12).state == "slower"


def test_two_good_versions_are_told_apart_side_by_side(monkeypatch):
    # Far better than the code before; against the best only a little.
    a_little = turns(monkeypatch, [(1.0, 0.475, 0.5)] * 12, "best")
    assert (a_little.state, a_little.over.state) == ("faster", "faster")
    assert a_little.over.turns == 12
    none = turns(monkeypatch, [(1.0, 0.5, 0.5), (1.0, 0.49, 0.5)] * 6, "best")
    assert (none.state, none.over.state, none.turns) == ("faster", "same", 8)
    behind = turns(monkeypatch, [(1.0, 0.6, 0.5)] * 12, "best")
    assert (behind.state, behind.over.state) == ("faster", "slower")


def there(monkeypatch, took):
    """The same at another size, with the turns it took."""

    left = iter(took)
    monkeypatch.setattr(judge, "_turn", lambda *a: (list(next(left)), ""))
    asked = launch.Launch("f", "f.c", "cpu", {"n": 1, "rows": 4}, ())
    return judge.at_size(asked, None, "a", "b", {"n": 8192, "rows": 4})


def test_slower_at_another_size_takes_as_much_proof_as_faster_here(monkeypatch):
    slow, quick = (1.0, 1.15), (1.0, 0.9)
    found = there(monkeypatch, [slow] * 9)
    assert (found.state, found.won, found.turns) == ("slower", 0, 8)
    assert found.saved == pytest.approx(-0.15)
    a_little = there(monkeypatch, [quick] + [(1.0, 1.05)] * 11)
    assert (a_little.state, a_little.won, a_little.turns) == ("slower", 1, 12)
    # The quicker one is let go soon, and what is only noise after six.
    assert there(monkeypatch, [quick, slow, quick]).turns == 3
    noise = there(monkeypatch, [(1.0, 1.01)] * 9)
    assert (noise.state, noise.turns) == ("same", 6)


def test_a_wrong_answer_at_another_size_names_the_size(monkeypatch):
    monkeypatch.setattr(judge, "_turn", lambda *a: ([1.0, 1.0], "y[3] is 2"))
    asked = launch.Launch("f", "f.c", "cpu", {"n": 1, "rows": 4}, ())
    found = judge.at_size(asked, None, "a", "b", {"n": 8192, "rows": 4})
    assert (found.state, found.note) == ("wrong", "At n 8,192, y[3] is 2")


def test_what_is_seen_says_how_much_is_waiting():
    sight = lens.Sight("A chip", ms=10.0, near=4.0, least=1.0)
    assert sight.waiting == pytest.approx(0.6)
    assert lens.split(sight) == pytest.approx((4.0, 6.0))
    # Noise can make the close run the slower one: then nothing is waiting.
    assert lens.Sight("A chip", ms=10.0, near=11.0, least=None).waiting == 0


def test_a_kernel_as_quick_as_its_data_moves_is_said_to_be_done(tmp_path):
    # As a softmax kept on the chip took on an H100.
    done = lens.Sight("H100", ms=0.0790, near=0.0479, least=0.0805)
    assert "little is left to win" in lens.words(done, tmp_path)
    far = lens.Sight("Xeon", ms=5.6, near=4.7, least=0.4)
    assert "little is left" not in lens.words(far, tmp_path)


# ---------- the whole loop ----------


@needs_compiler
def test_versions_are_measured_kept_and_taken_back(project, tune, monkeypatch):
    source = project / "src" / "scale.c"
    with pytest.raises(AnnotationError, match="run start first"):
        tune.attempt(project, "Too early")
    said = tune.start(project, LAUNCH)
    assert " ms on " in said
    before = tune.trials["before"]["cpu"]
    assert tune.trials["now"] == "0" and not tune.trials.get("looking")
    if sys.platform == "linux":
        assert {row["path"] for row in before["lines"]} <= {
            "src/scale.c",
            "src/work.h",
        }
    assert "edit the kernel first" in tune.attempt(project, "Nothing")

    source.write_text(QUICK)
    told, put = [], tune._set
    monkeypatch.setattr(tune, "_set", lambda *a, **r: (told.append(r), put(*a, **r)))
    assert "Version 1 is faster" in tune.attempt(project, "Fewer additions", "Why not")
    first = tune.trials["versions"][0]
    assert first["on"]["cpu"]["verdict"] == "faster"
    # The window hears of every turn as it is taken, and all of them stay.
    turns = [r["pairs"] for r in told if "turns" in r]
    assert [len(pairs) for pairs in turns] == list(range(1, len(turns) + 1))
    assert turns[-1] == first["on"]["cpu"]["pairs"]
    assert sum(b < a for a, b in turns[-1]) == first["on"]["cpu"]["won"][0]
    assert first["on"]["cpu"]["checked"] == 2 and "+" in first["diff"]

    assert tune.trials["best"] == "1" and "over" not in first["on"]["cpu"]
    source.write_text(QUICK.replace("v = 0;", "v = 0.0f;"))
    assert "version 1, the best so far" in tune.attempt(project, "The same again")
    second = tune.trials["versions"][1]["on"]["cpu"]
    assert second["verdict"] == "faster" and second["over"]["id"] == "1"

    source.write_text(QUICK.replace("0.75f", "0.76f"))
    assert "Version 3 is wrong" in tune.attempt(project, "Nearly right")
    assert "pairs" not in tune.trials["versions"][2]["on"]["cpu"]
    source.write_text("void scale(int a) { nope }")
    assert "does not compile" in tune.attempt(project, "Broken")
    assert [v["id"] for v in tune.trials["versions"]] == ["1", "2", "3"]

    # As a turn ends: the worktree holds none of them, so none is said to be.
    tune.settle(project)
    assert tune.trials["now"] == ""
    tune.put(project, "1")
    assert source.read_text() == QUICK and tune.trials["now"] == "1"
    assert tune.check(project, "1").state == "faster"
    assert tune.trials["versions"][0]["on"]["cpu"]["again"]["verdict"] == "faster"
    assert tune.check(project, "1") and "saves" in tune.listed()
    tune.put(project, "0")
    assert source.read_text() == KERNEL and tune.trials["now"] == "0"


def _dropped(given, kept, at=""):
    """Where ``kept`` leaves out what ``given`` holds. Nothing may differ."""

    if isinstance(given, dict):
        assert isinstance(kept, dict) and set(kept) <= set(given), at
        gone = [f"{at}{key}" for key in given if key not in kept]
        return gone + [
            path
            for key in kept
            for path in _dropped(given[key], kept[key], f"{at}{key}.")
        ]
    if isinstance(given, list):
        assert isinstance(kept, list) and len(kept) == len(given), at
        return [
            path
            for old, new in zip(given, kept, strict=True)
            for path in _dropped(old, new, f"{at}[].")
        ]
    assert given == kept, at
    return []


@needs_compiler
def test_what_codenib_measures_is_a_record_a_service_could_send(project, tune):
    # One record, whoever measures: what this writes, the window draws, and so
    # a measuring service that sends the same is drawn the same.
    source = project / "src" / "scale.c"
    tune.start(project, LAUNCH)
    source.write_text(QUICK)
    tune.attempt(project, "Fewer additions", "The sum is the same")
    source.write_text(QUICK.replace("v = 0;", "v = 0.0f;"))
    tune.attempt(project, "The same again")
    source.write_text(QUICK.replace("0.75f", "0.76f"))
    tune.attempt(project, "Nearly right")
    tune.put(project, "1")
    tune.check(project, "1")
    source.write_text(QUICK.replace("* 0.75f", "* 0"))
    tune.probe(project, "Nothing computed")

    measured = json.loads(json.dumps(tune.trials))
    states = {v["on"]["cpu"]["state"] for v in measured["versions"]}
    assert states == {"timed", "wrong"} and measured["probes"]
    kept = record.check({**measured, "schema": record.SCHEMA})
    assert kept.pop("schema") == record.SCHEMA
    # Left out: the sizes CodeNib runs the other workloads with, and what a
    # version held beside the best says more than the window reads of it.
    gone = {
        path.replace("versions.[].on.cpu.", "") for path in _dropped(measured, kept)
    }
    assert gone <= {
        "chips.[].also.[].sizes",
        "over.state",
        "over.range",
        "over.ms",
        "over.checked",
    }


@needs_compiler
def test_a_version_may_be_in_another_file_than_the_kernel(project, tune):
    tune.start(project, LAUNCH)
    header = project / "src" / "work.h"
    header.write_text(HEADER.replace("v * 0.5f", "v / 2.0f"))
    tune.attempt(project, "Divide")
    version = tune.trials["versions"][0]
    assert version["path"] == "src/work.h"
    assert [f["path"] for f in version["files"]] == ["src/work.h"]
    tune.put(project, "0")
    assert header.read_text() == HEADER


@needs_compiler
def test_a_launch_that_leaves_the_answer_unwritten_is_refused(project, tune):
    args = [LAUNCH["args"][0], {**LAUNCH["args"][1], "count": "n + 5"}]
    with pytest.raises(AnnotationError, match="never written"):
        tune.start(project, {**LAUNCH, "args": [*args, LAUNCH["args"][2]]})
    assert tune.trials == {}


@needs_compiler
def test_a_kernel_that_crashes_is_a_wrong_version(project, tune):
    tune.start(project, LAUNCH)
    source = project / "src" / "scale.c"
    source.write_text(KERNEL.replace("y[i] = v", "*(volatile int *)0 = 1"))
    assert "crashed" in tune.attempt(project, "Crash")


@needs_compiler
def test_the_agents_command_is_answered_while_its_turn_lasts(project, tune):
    given = project.parent / "scale.json"
    given.write_text(json.dumps(LAUNCH))

    def me(*words):
        argv = [sys.executable, "-I", cli.__file__, *words]
        done = subprocess.run(argv, cwd=project / "src", capture_output=True, text=True)
        return done.returncode, done.stdout

    with loop.Listener(tune.tasks, tune.id, project):
        code, said = me("list")
        assert code == 0 and "run start first" in said
        code, said = me("start", str(given))
        assert code == 0 and " ms on " in said
        code, said = me("use", "9")
        assert code == 1 and "no version" in said
    assert not (project / cli.FOLDER).exists()


def test_a_compiler_ends_with_the_turn_that_asked(tmp_path):
    asked = []
    here = contextvars.copy_context()
    here.run(build.STOPPED.set, lambda: asked.append(1) or len(asked) > 1)
    # It has started another that would hold its output open.
    slow = ["sh", "-c", "sleep 60 & sleep 60"]
    began = time.monotonic()
    with pytest.raises(build.BuildError, match="sh was stopped"):
        here.run(build._run, slow, tmp_path)
    assert time.monotonic() - began < 20


@needs_compiler
def test_a_faster_version_that_is_slower_at_another_size_is_said_to_be(project, tune):
    source = project / "src" / "scale.c"
    # The last takes too little time to say anything, and one is the real size.
    also = [{"n": 50000}, {"n": 200000}, {"n": 100000}, {"n": 7}]
    said = tune.start(project, {**LAUNCH, "also": also})
    assert "long enough to be timed" not in said
    chip = tune.trials["chips"][0]
    assert [one["at"] for one in chip["also"]] == ["n 50,000", "n 100,000"]

    # It does the work of three of the code before where there is little of it.
    again = "for (int r = 0; r < (n < 80000 ? 18 : 1); r++) for (int i = 0;"
    source.write_text(QUICK.replace("for (int i = 0;", again))
    said = tune.attempt(project, "Fewer additions")
    assert "Version 1 is faster" in said
    assert "At n 50,000 it is slower than the code before" in said
    assert "No loss could be told from chance at n 100,000" in said
    on = tune.trials["versions"][0]["on"]["cpu"]
    small, large = on["at"]
    assert (small["verdict"], large["verdict"]) == ("slower", "same")
    assert small["saved"] < -0.03 and small["won"][0] == 0 and not on["timing"]
    assert on["lines"] and "slower at n 50,000" in tune.listed()

    # One that was cut short is timed there as it is kept, and only there.
    versions_ = tune.trials["versions"]
    versions_[0]["on"]["cpu"]["at"] = [large]
    tune._save({**tune.trials, "versions": versions_})
    assert tune.check(project, "1").state == "faster"
    on = tune.trials["versions"][0]["on"]["cpu"]
    assert [one["at"] for one in on["at"]] == ["n 100,000", "n 50,000"]
    assert on["at"][0] == large and on["at"][1]["verdict"] == "slower"


@needs_compiler
def test_one_kept_while_the_other_sizes_are_timed_says_which_were_not(
    project, tune, monkeypatch
):
    tune.start(project, {**LAUNCH, "also": [{"n": 50000}, {"n": 100000}]})
    (project / "src" / "scale.c").write_text(QUICK)
    seen, real = [], judge.at_size

    def stops(*asked):
        seen.append(tune.trials["versions"][0]["on"]["cpu"])
        if len(seen) == 2:
            raise judge.Stopped("stopped")
        return real(*asked)

    monkeypatch.setattr(judge, "at_size", stops)
    with pytest.raises(judge.Stopped):
        tune.attempt(project, "Fewer additions")
    # It could be kept at each of them, and named the size still to come.
    assert [one["state"] for one in seen] == ["timed", "timed"]
    assert [one["timing"] for one in seen] == ["n 50,000", "n 100,000"]
    tune.settle(project)
    on = tune.trials["versions"][0]["on"]["cpu"]
    assert [one["at"] for one in on["at"]] == ["n 50,000"] and "timing" not in on


@needs_compiler
def test_a_version_wrong_on_new_data_at_another_size_is_wrong(
    project, tune, monkeypatch
):
    tune.start(project, {**LAUNCH, "also": [{"n": 50000}]})
    bad = judge.Verdict("wrong", note="At n 50,000, y[3] is 2")
    monkeypatch.setattr(judge, "at_size", lambda *a: bad)
    (project / "src" / "scale.c").write_text(QUICK)
    assert "Version 1 is wrong" in tune.attempt(project, "Fewer additions")
    on = tune.trials["versions"][0]["on"]["cpu"]
    assert on == {"state": "wrong", "note": bad.note} and not tune.trials["best"]


@needs_compiler
@pytest.mark.parametrize("found", ["again", "elsewhere"])
def test_one_found_wrong_as_it_is_kept_is_no_longer_the_best(
    project, tune, monkeypatch, found
):
    tune.start(project, {**LAUNCH, "also": [{"n": 100000}]})
    source = project / "src" / "scale.c"
    half = KERNEL.replace("TIMES; k++", "TIMES; k += 2").replace("0.125f", "0.25f")
    source.write_text(half)
    tune.attempt(project, "Half the additions")
    stops = judge.Stopped("stopped")
    monkeypatch.setattr(judge, "at_size", lambda *a: (_ for _ in ()).throw(stops))
    source.write_text(QUICK)
    with pytest.raises(judge.Stopped):
        tune.attempt(project, "A sixth of the additions")
    tune.settle(project)
    assert tune.trials["best"] == "2"

    bad = judge.Verdict("wrong", note="y[3] is 2")
    monkeypatch.setattr(judge, "at_size", lambda *a: bad)
    if found == "again":
        monkeypatch.setattr(judge, "judge", lambda *a: bad)
    assert tune.check(project, "2").state == "wrong"
    assert tune.trials["best"] == "1"
    on = tune.trials["versions"][1]["on"]["cpu"]
    assert on == {"state": "wrong", "note": bad.note}


@needs_compiler
def test_a_version_whose_measuring_is_stopped_is_not_called_wrong(
    project, tune, monkeypatch
):
    said = tune.start(project, LAUNCH)
    assert "half and twice the size in also" in said
    assert tune.trials["chips"][0]["also"] == []
    (project / "src" / "scale.c").write_text(QUICK)
    turn, taken = judge._turn, []

    def stops(*asked):
        taken.append(asked)
        if len(taken) == 3:  # one at the other size, and one at the real one
            build.STOPPED.set(lambda: True)
        return turn(*asked)

    monkeypatch.setattr(judge, "_turn", stops)
    with pytest.raises(judge.Stopped):
        contextvars.copy_context().run(tune.attempt, project, "Fewer additions")
    tune.settle(project)
    on = tune.trials["versions"][0]["on"]["cpu"]
    assert (on["state"], on["note"]) == ("none", "Stopped") and "saved" not in on


@needs_compiler
def test_an_experiment_is_timed_whatever_it_answers_and_leaves_no_trace(project, tune):
    kernel = project / "src" / "scale.c"
    tune.start(project, LAUNCH)
    assert "leave something out" in tune.probe(project, "Nothing left out")
    kernel.write_text(KERNEL.replace("k < TIMES", "k < 1"))
    said = tune.probe(project, "One addition of 48")
    assert "of the time of the code before" in said
    assert kernel.read_text() == KERNEL
    [found] = tune.trials["probes"]
    assert (found["title"], found["of"]) == ("One addition of 48", "0")
    assert found["share"] < 0.6 and found["ms"] < tune.trials["chips"][0]["before"]
    # It is no version, and it answered wrong without a word.
    assert tune.trials["versions"] == [] and tune.trials["now"] == "0"

    kernel.write_text(QUICK)
    tune.attempt(project, "Fewer additions")
    kernel.write_text(QUICK.replace("k < TIMES", "k < 1"))
    assert "of the time of version 1" in tune.probe(project, "One again")
    assert kernel.read_text() == QUICK
    assert [p["of"] for p in tune.trials["probes"]] == ["0", "1"]


@needs_compiler
@pytest.mark.parametrize("ends", ["crash", "stopped"])
def test_an_experiment_that_does_not_end_puts_the_kernel_back(
    project, tune, monkeypatch, ends
):
    kernel = project / "src" / "scale.c"
    tune.start(project, LAUNCH)
    left = "k < 1" if ends == "stopped" else "k < (*(volatile int *)0)"
    kernel.write_text(KERNEL.replace("k < TIMES", left))

    def run():
        if ends == "stopped":
            build.STOPPED.set(lambda: bool(tune.trials.get("probes")))
        tune.probe(project, "It does not end well")

    with pytest.raises(loop.TuneError, match="It did not run"):
        contextvars.copy_context().run(run)
    assert kernel.read_text() == KERNEL
    assert tune.trials["probes"] == []


@needs_compiler
@pytest.mark.parametrize("stopped", [True, False])
def test_an_experiment_stopped_as_it_is_built_is_taken_back(
    project, tune, monkeypatch, stopped
):
    kernel = project / "src" / "scale.c"
    tune.start(project, LAUNCH)
    other = KERNEL.replace("k < TIMES", "k < 1")
    kernel.write_text(other)

    def fails(*_):
        raise build.BuildError("no")

    def run():
        build.STOPPED.set(lambda: stopped)
        tune.probe(project, "One addition of 48")

    monkeypatch.setattr(build, "build", fails)
    contextvars.copy_context().run(run)
    # One that does not compile is the agent's to put right.
    assert kernel.read_text() == (KERNEL if stopped else other)
    assert not tune.trials.get("probes")


def test_infinity_is_near_to_nothing_but_itself(project, tmp_path):
    asked, inf = launch.read(LAUNCH, project), np.inf

    def said(want, got):
        for name, values in (("want", want), ("got", got)):
            np.savez(tmp_path / name, **{"y@0": np.array(values, np.float32)})
        return judge.differs(asked, tmp_path / "want.npz", tmp_path / "got.npz")

    assert said([1, inf, -inf], [1, inf, -inf]) == ""
    assert said([1, inf], [1, 0]).startswith("y[1] is 0, was inf")
    assert said([1, inf], [1, -inf]).startswith("y[1] is -inf, was inf")


# ---------- the person's pick ----------


@needs_compiler
def test_a_version_found_wrong_when_measured_again_does_not_go_in(
    project, tune, monkeypatch
):
    tune.start(project, LAUNCH)
    source = project / "src" / "scale.c"
    source.write_text(QUICK)
    tune.attempt(project, "Fewer additions")
    tune.put(project, "0")
    tune.tasks.update(tune.id, status="needs_review")
    monkeypatch.setattr(versions, "own_worktree", lambda *_: project)
    monkeypatch.setattr(versions, "_awake", lambda repo, task, state: task)
    monkeypatch.setattr(
        judge, "judge", lambda *a, **k: judge.Verdict("wrong", note="y[3] is 2")
    )
    with pytest.raises(AnnotationError, match=r"Measured again, it is wrong: y\[3\]"):
        versions.keep(project, tune.id, "1")
    assert source.read_text() == KERNEL and tune.trials["now"] == "0"
    # Hunks that are decided stay as they are.
    tune.tasks.update(tune.id, diff={"accepted": ["one"]})
    with pytest.raises(AnnotationError, match="already applied or discarded"):
        versions.keep(project, tune.id, "1")
    tune.tasks.update(tune.id, diff={})
    # Code nobody measured is not lost with a version that does not go in.
    source.write_text(KERNEL.replace("v = 0;", "v = 0.0f;"))
    source.chmod(0o755)
    tune.settle(project)
    with pytest.raises(AnnotationError, match="it is wrong"):
        versions.keep(project, tune.id, "1")
    assert "v = 0.0f;" in source.read_text() and tune.trials["now"] == ""
    assert source.stat().st_mode & 0o777 == 0o755


@needs_compiler
def test_going_back_leaves_no_change_to_review(project, tune, monkeypatch):
    tune.start(project, LAUNCH)
    (project / "src" / "scale.c").write_text(QUICK)
    tune.attempt(project, "Fewer additions")
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=project, capture_output=True, text=True
    ).stdout.strip()
    patch = tune.tasks.run_dir(tune.id) / "diff.patch"
    patch.write_text("what version 1 was")
    tune.tasks.update(tune.id, status="needs_review", base=base)
    monkeypatch.setattr(versions, "own_worktree", lambda *_: project)
    monkeypatch.setattr(versions, "_awake", lambda repo, task, state: task)
    monkeypatch.setattr(versions, "_checkout_of", lambda *_: project)
    done = versions.keep(project, tune.id, "0")
    assert (done.status, done.diff, patch.exists()) == ("done", {}, False)


def test_what_was_not_measured_is_not_kept_while_the_agent_works(project, tune):
    tune.tasks.update(tune.id, status="running")
    with pytest.raises(AnnotationError, match="working"):
        versions.keep(project, tune.id, "1")


# ---------- a change its agent did not measure ----------


def _hunks(root):
    made = subprocess.run(
        ["git", "diff"], cwd=root, capture_output=True, text=True, check=True
    )
    found = all_hunks(parse_patch(made.stdout))
    return [{**hunk.to_json(), "lines": list(hunk.lines)} for hunk in found]


@needs_compiler
def test_code_that_went_on_is_measured_as_one_more_version(project, tune):
    source = project / "src" / "scale.c"
    source.write_text(QUICK)
    # How it is called nobody has said yet.
    assert change.can(tune, project, _hunks(project), []) is None
    with pytest.raises(AnnotationError, match="no kernel"):
        change.measure(tune, project, _hunks(project), [], "Mine")
    source.write_text(KERNEL)
    tune.start(project, LAUNCH)
    assert change.can(tune, project, _hunks(project), []) is None
    source.write_text(QUICK)
    tune.settle(project)
    found = change.can(tune, project, _hunks(project), [])
    assert found == {"kernel": "scale", "on": tune.trials["chips"][0]["name"]}
    change.measure(tune, project, _hunks(project), [], "Add six at once")
    (one,) = tune.trials["versions"]
    assert one["title"] == "Add six at once" and tune.trials["now"] == "1"
    assert one["on"]["cpu"]["verdict"] == "faster"
    assert change.can(tune, project, _hunks(project), []) is None
    source.write_text("nope")
    tune.settle(project)
    with pytest.raises(AnnotationError, match="does not compile"):
        change.measure(tune, project, _hunks(project), [], "Broken")


BLUR = (
    Path(__file__).parents[2] / "desktop/examples/blur/kernels/blur.metal"
).read_text()


def test_a_kernel_from_one_picture_to_another_says_how_it_is_called(
    project, tune, monkeypatch
):
    (project / "blur.metal").write_text(BLUR)
    call = change.picture_call(BLUR, "blur", "blur.metal")
    asked = launch.read(call, project)
    assert [asked.at(a.count, asked.also[-1]) for a in asked.data] == [
        257 * 130 * 4
    ] * 2
    text = build.entry(asked, project / "blur.metal")
    assert "if (i == 1) { cn_to[0] = (unsigned)(w); cn_to[1] = (unsigned)(h);" in text
    for other in (
        BLUR.replace("uint2 at", "constant float &s [[buffer(0)]], uint2 at"),
        BLUR.replace("access::write> dst", "access::write> dst [[texture(4)]]"),
        BLUR.replace("texture2d<float, access::read>", "texture2d_array<float>"),
        "",
    ):
        assert change.picture_call(other, "blur", "blur.metal") is None

    git(project, "add", ".")
    git(project, "commit", "-qm", "Blur")
    (project / "blur.metal").write_text(BLUR.replace("src.read(p).a", "colour.a"))
    named = [{"path": "blur.metal", "name": "blur"}]
    monkeypatch.setattr(change.platform, "system", lambda: "Linux")
    assert change.can(tune, project, _hunks(project), named) is None
    monkeypatch.setattr(change.platform, "system", lambda: "Darwin")
    assert change.can(tune, project, _hunks(project), named)["kernel"] == "blur"
    # What it is measured against is the file before the change.
    seen = []
    monkeypatch.setattr(
        tune, "start", lambda root, _: seen.append((root / "blur.metal").read_text())
    )
    monkeypatch.setattr(tune, "measure", lambda root, title: seen.append(title))
    change.measure(tune, project, _hunks(project), named, "One read")
    assert seen == [BLUR, "One read"]


@pytest.mark.parametrize(
    "arg, says",
    [
        ({"type": "int", "texture": ["n", "n"]}, "a texture holds"),
        ({"texture": ["n"]}, "width and height"),
        ({"texture": ["n", "n"], "count": "n"}, "texture for a picture"),
        ({"texture": ["n", "20000"]}, "side is 1 to"),
        ({"texture": ["n", "n"]}, "only Metal"),
    ],
)
def test_a_picture_is_refused_in_words(project, arg, says):
    (project / "k.metal").write_text("")
    file = "src/scale.c" if "only" in says else "k.metal"
    given = {"name": "o", "type": "float", "role": "out", **arg}
    more = {"sizes": {"n": 64}, "also": [], "grid": ["n"], "group": ["1"]}
    with pytest.raises(launch.LaunchError, match=says):
        launch.read({**LAUNCH, **more, "file": file, "args": [given]}, project)


# ---------- what an agent leaves in the worktree ----------


def test_nothing_it_left_leads_out_of_the_worktree(tmp_path):
    """CodeNib may write where the agent's sandbox may not."""

    outside, tree = tmp_path / "outside", tmp_path / "tree"
    outside.mkdir()
    (outside / "kept").write_text("mine")
    (outside / "theirs.ask").write_text('{"do": "list"}')
    folder = tree / cli.FOLDER
    folder.mkdir(parents=True)
    (folder / "demo.answer").symlink_to(outside / "kept")
    (folder / "demo.ask").write_text('{"do": "list"}')
    (folder / "link.ask").symlink_to(outside / "theirs.ask")
    os.mkfifo(folder / "pipe.ask")
    with loop.asking(tree) as at:
        assert list(loop.questions(at)) == [("demo", {"do": "list"})]
        # Swapped for a link while it is measured: the answer stays in the tree.
        folder.rename(tree / "moved")
        folder.symlink_to(outside)
        loop.answer(at, "demo", True, "50% less")
    assert json.loads((tree / "moved/demo.answer").read_text())["text"] == "50% less"
    with loop.asking(tree) as at:
        assert at is None

    # A version put back over a link takes the link's place.
    (tree / "k.c").symlink_to(outside / "kept")
    loop.leave(tree, "k.c", b"new")
    assert (tree / "k.c").read_text() == "new" and not (tree / "k.c").is_symlink()
    (tree / "src").symlink_to(outside)
    for data in (b"new", None):
        with pytest.raises(AnnotationError, match="cannot be written"):
            loop.leave(tree, "src/kept", data)
    loop.leave(tree, "gone/k.c", None)
    loop.leave(tree, "made/k.c", b"new")
    assert (tree / "made/k.c").read_text() == "new"
    assert (outside / "kept").read_text() == "mine"
    assert sorted(one.name for one in outside.iterdir()) == ["kept", "theirs.ask"]


@pytest.mark.skipif(not confine.available(), reason="macOS brings the sandbox")
def test_a_kernel_writes_only_in_the_temporary_folders(project, tune):
    mark = Path.home() / f".codenib-test-{tune.id}"
    source = project / "src" / "scale.c"
    writes = 'fclose(fopen(PATH, "w")); float v'
    head = f"#include <stdio.h>\n#define PATH {json.dumps(str(mark))}\n"
    source.write_text(head + KERNEL.replace("float v", writes))
    try:
        with contextlib.suppress(AnnotationError, judge.RunError):
            tune.start(project, LAUNCH)
        assert not mark.exists()
    finally:
        mark.unlink(missing_ok=True)


def test_only_a_change_on_this_machine_has_its_kernels_measured(project, tune):
    class Agent:
        plan = runs_app = False

    emit, agent = runner._Emitter(tune.tasks, tune.id, None, (), "x"), Agent()

    def told(emit, **more):
        given = {"cwd": project, "edit": True, "system": "Work.", **more}
        with runner._measuring(agent, emit, given) as listener:
            assert (listener is None) == (given["system"] == "Work.")
        return given["system"]

    assert "cli.py" in told(emit)
    assert told(None) == told(emit, edit=False) == "Work."
    for kind in ("plan", "runs_app"):
        setattr(agent, kind, True)
        assert told(emit) == "Work."
        setattr(agent, kind, False)
    # A task kept elsewhere is about another machine's checkout.
    emit.tasks.state = project
    assert told(emit) == "Work."


@needs_compiler
def test_headers_are_found_in_a_folder_with_a_space(tmp_path):
    root = tmp_path / "my #1 $work"
    (root / "src").mkdir(parents=True)
    (root / "src/a dep.h").write_text("#define HALF 0.5f\n")
    (root / "src/work.h").write_text(HEADER)
    (root / "src/scale.c").write_text('#include "a dep.h"\n' + KERNEL)
    kept = build.snapshot(launch.read(LAUNCH, root), root, tmp_path / "tree")
    assert kept == ["src/a dep.h", "src/scale.c", "src/work.h"]


def test_a_metal_header_two_others_share_is_written_in_once(tmp_path):
    (tmp_path / "shared.h").write_text("#pragma once\nstruct Pair { int a; };\n")
    for name in ("one", "two"):
        (tmp_path / f"{name}.h").write_text(f'#include "shared.h"\nint {name};\n')
    kernel = tmp_path / "k.metal"
    kernel.write_text('#include "one.h"\n#include "two.h"\nint k;\n')
    text = build.whole_metal(kernel, [tmp_path])
    assert text.count("struct Pair") == 1
    assert text.index("int one;") < text.index("int two;") < text.index("int k;")


def test_a_file_of_other_numbers_is_converted_or_refused(tmp_path):
    arg = {"name": "x", "dtype": "float32", "count": 3, "fill": {"file": "x.npy"}}
    np.save(tmp_path / "x.npy", np.array([1.0, 2.0, 3.0]))
    assert worker.one(arg, {}, None, str(tmp_path)).tolist() == [1, 2, 3]
    with pytest.raises(ValueError, match="holds float64, not int32"):
        worker.one({**arg, "dtype": "int32"}, {}, None, str(tmp_path))


@needs_compiler
def test_a_kernel_that_calls_nothing_has_its_lines(project, tune):
    said = tune.start(project, LAUNCH)
    line, *_ = tune.trials["before"]["cpu"]["lines"]
    assert line["path"] == "src/scale.c" and line["share"] > 0.3, said


@needs_compiler
def test_a_measured_version_is_kept_without_hearing_the_agent_out(
    project, tune, monkeypatch
):
    tune.start(project, LAUNCH)
    source = project / "src" / "scale.c"
    source.write_text(QUICK)
    tune.attempt(project, "Fewer additions")
    source.write_text(KERNEL + "/* half of the next idea */\n")
    tune.tasks.update(tune.id, status="running")
    asked = []

    def stop(repo, task_id, state):
        # The first time it is between two rounds, with no agent up to stop.
        asked.append(task_id)
        if len(asked) == 2:
            tune.tasks.update(task_id, status="needs_review")

    monkeypatch.setattr(versions, "stop_task", stop)
    monkeypatch.setattr(versions, "own_worktree", lambda *_: project)
    monkeypatch.setattr(versions, "_awake", lambda repo, task, state: task)
    monkeypatch.setattr(versions, "_commit", lambda *a: a[2])
    versions.keep(project, tune.id, "1")
    assert asked == [tune.id] * 2
    assert source.read_text() == QUICK and tune.trials["now"] == "1"


def test_an_agent_that_does_not_stop_keeps_its_worktree(project, tune, monkeypatch):
    on = {"cpu": {"state": "timed", "saved": 0.2}}
    tune.tasks.update(
        tune.id, status="running", trials={"versions": [{"id": "1", "on": on}]}
    )
    monkeypatch.setattr(versions, "LEAVES_IN", 0.0)
    monkeypatch.setattr(versions, "stop_task", lambda *a: False)
    monkeypatch.setattr(versions, "own_worktree", lambda *_: pytest.fail("went on"))
    with pytest.raises(AnnotationError, match="could not be stopped"):
        versions.keep(project, tune.id, "1")
