# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measuring the versions of a kernel, with a real compiler and real runs.

Nothing here asserts how fast this machine is: only what holds on any, that a
version doing a third of the work is found faster and a wrong one is caught.
"""

import json
import shutil
import subprocess
import sys

import pytest

from codenib.annotations import versions
from codenib.annotations.model import AnnotationError
from codenib.annotations.tasks import TaskStore
from codenib.tune import build, cli, gpu, judge, launch, lens, loop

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
    assert tune.trials["now"] == "" and not tune.trials.get("looking")
    if sys.platform == "linux":
        assert {row["path"] for row in before["lines"]} <= {
            "src/scale.c",
            "src/work.h",
        }
    assert "edit the kernel first" in tune.attempt(project, "Nothing")

    source.write_text(QUICK)
    assert "Version 1 is faster" in tune.attempt(project, "Fewer additions", "Why not")
    first = tune.trials["versions"][0]
    assert first["on"]["cpu"]["verdict"] == "faster"
    assert first["on"]["cpu"]["checked"] == 2 and "+" in first["diff"]

    assert tune.trials["best"] == "1" and "over" not in first["on"]["cpu"]
    source.write_text(QUICK.replace("v = 0;", "v = 0.0f;"))
    assert "version 1, the best so far" in tune.attempt(project, "The same again")
    second = tune.trials["versions"][1]["on"]["cpu"]
    assert second["verdict"] == "faster" and second["over"]["id"] == "1"

    source.write_text(QUICK.replace("0.75f", "0.76f"))
    assert "Version 3 is wrong" in tune.attempt(project, "Nearly right")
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
    assert source.read_text() == KERNEL and tune.trials["now"] == ""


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
    assert source.read_text() == KERNEL and tune.trials["now"] == ""


def test_what_was_not_measured_is_not_kept_while_the_agent_works(project, tune):
    tune.tasks.update(tune.id, status="running")
    with pytest.raises(AnnotationError, match="working"):
        versions.keep(project, tune.id, "1")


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
