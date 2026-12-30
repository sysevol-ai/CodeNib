# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""An agent measures the versions of a kernel it tries, while it works."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from codenib.annotations import AnnotationStore, agent_measuring, measuring
from codenib.annotations.agents import CommandAgent
from codenib.annotations.runner import dispatch, review, run_task
from codenib.lens import sweep

KERNELS = Path(__file__).parents[2] / "desktop/examples/blur/kernels"
BEFORE = (KERNELS / "blur.metal").read_text()
NOW = (KERNELS / "blur-one-read.metal").read_text()

#: Stands in for the GPU: the versions marked so are quicker or slower.
RUNNER = """import json, sys
from pathlib import Path
new = Path(sys.argv[1]).read_text()
over = 0.5 if "QUICK" in new else 1.5
def point(side):
    n = side * side
    three = lambda x: {"best": x, "median": x, "worst": x}
    return {"side": side, "elements": n, "ns": three(4 * over),
            "before_ns": three(4), "copy_ns": three(1), "turns": [[4.0, 4 * over]] * 7}
print(json.dumps({"kernel": "blur", "chip": "Stand-in",
    "answers": {"apart": 0, "most": 1, "broken": 0, "right": True},
    "points": [point(512), point(8192)]}))
"""

#: Tries a quicker version and a slower one, and leaves what it is told to.
AGENT = """import json, os, re, shlex, subprocess, sys
from pathlib import Path
prompt = sys.stdin.read()
system = os.environ["CODENIB_TASK_SYSTEM"]
Path(os.environ["SEEN"]).write_text(system)
found = re.search(r"^(.*measure_kernel\\.py) '", system, re.M)
kernel = Path("blur.metal")
was = kernel.read_text()
said = []
def measure(title):
    ran = subprocess.run([*shlex.split(found.group(1)), title],
                         capture_output=True, text=True)
    said.append([ran.returncode, ran.stdout, ran.stderr])
if found:
    measure("nothing yet")
    for mark in ("QUICK", "SLOW"):
        kernel.write_text(f"// {mark}\\n" + was)
        measure(f"the {mark} one")
Path(os.environ["SAID"]).write_text(json.dumps(said))
left = os.environ["LEAVE"]
kernel.write_text(f"// {left}\\n" + was if left else was)
ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
print(json.dumps({"type": "result", "subtype": "success", "result": "done",
    "structured_output": {"results": [{"annotation": i, "answer": "Tried two."} for i in ids]}}))
"""


@pytest.fixture
def kernel_repo(git_repo: Path, tmp_path: Path, monkeypatch) -> Path:
    (git_repo / "blur.metal").write_text(BEFORE)
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["add", "."], [*who, "commit", "-qm", "kernel"]):
        subprocess.run(["git", "-C", str(git_repo), *args], check=True)
    gpu = tmp_path / "gpu.py"
    gpu.write_text(RUNNER)
    monkeypatch.setenv(sweep.STAND_IN, shlex.join([sys.executable, str(gpu)]))
    # Tests that run beside this one have a GPU of their own.
    monkeypatch.setattr(measuring, "_gpu_lock", lambda: tmp_path / "gpu.lock")
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    monkeypatch.setenv("SAID", str(tmp_path / "said"))
    return git_repo


def _run(repo: Path, tmp_path: Path, monkeypatch, leave: str):
    monkeypatch.setenv("LEAVE", leave)
    script = tmp_path / "agent.py"
    script.write_text(AGENT)
    asked = AnnotationStore(repo).create(
        kind="request", text="Make blur faster", on={"page": "math"}
    )
    task = dispatch(repo, [asked.id])
    agent = CommandAgent([sys.executable, str(script)], timeout=120)
    page = {"id": "math", "title": "Math", "markdown": "# Math\n", "citations": []}
    done = run_task(repo, task.id, agent=agent, page_lookup=lambda _: page)
    assert not done.error
    return done


@pytest.mark.parametrize("leave", ["QUICK", "", "OTHER"])
def test_what_an_agent_tries_is_kept(kernel_repo, tmp_path, monkeypatch, leave):
    done = _run(kernel_repo, tmp_path, monkeypatch, leave)
    nothing, quick, slow = json.loads((tmp_path / "said").read_text())
    assert nothing[0] == 1 and "Save your version" in nothing[1]
    assert quick[0] == 0 and "blur at 512×512: 50.0% less time" in quick[1]
    assert slow[0] == 0 and "blur at 8192×8192: 50.0% more time" in slow[1]
    versions = done.trials["versions"]
    assert [one["title"] for one in versions] == ["the QUICK one", "the SLOW one"]
    assert "+// QUICK" in versions[0]["diff"] and "+// SLOW" in versions[1]["diff"]
    # The one it left is the one in the change; none, where it left another.
    assert done.trials["now"] == (versions[0]["id"] if leave == "QUICK" else "")
    assert done.status == ("needs_review" if leave else "done")
    paths = [hunk["path"] for hunk in review(kernel_repo, done.id)["hunks"]]
    assert paths == (["blur.metal"] if leave else [])


def test_an_agent_is_told_only_of_kernels_that_can_be_measured(
    kernel_repo, tmp_path, monkeypatch
):
    told = agent_measuring.tool(kernel_repo)
    assert "`blur` in blur.metal" in told and "measure_kernel.py" in told
    (kernel_repo / "blur.metal").write_text("kernel void k(device float *a) {}")
    assert agent_measuring.tool(kernel_repo) == ""
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    commit = ["git", "-C", str(kernel_repo), *who, "commit", "-qam", "b"]
    subprocess.run(commit, check=True)
    _run(kernel_repo, tmp_path, monkeypatch, "")
    assert "measure_kernel" not in (tmp_path / "seen").read_text()
    monkeypatch.delenv(sweep.STAND_IN)
    monkeypatch.setattr(sweep.platform, "system", lambda: "Linux")
    (kernel_repo / "blur.metal").write_text(BEFORE)
    assert agent_measuring.tool(kernel_repo) == ""


def test_a_measurement_ends_with_the_turn(tmp_path, monkeypatch):
    slow = tmp_path / "slow.py"
    slow.write_text("import time; time.sleep(60)")
    monkeypatch.setenv(sweep.STAND_IN, shlex.join([sys.executable, str(slow)]))
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    start = time.monotonic()
    with pytest.raises(sweep.CannotRun, match="stopped"):
        sweep.run(BEFORE, NOW, "blur", stop=stop)
    assert time.monotonic() - start < 10


def test_the_command_says_when_nobody_listens(tmp_path, monkeypatch, capsys):
    from codenib.annotations import measure_kernel

    (tmp_path / ".git").mkdir()
    (tmp_path / "deep").mkdir()
    monkeypatch.chdir(tmp_path / "deep")
    monkeypatch.setattr(measure_kernel, "TAKEN_SECONDS", 0.3)
    assert measure_kernel.main(["one read"]) == 1
    assert "not there" in capsys.readouterr().err
    assert not list((tmp_path / ".codenib/measure").iterdir())
    assert measure_kernel.main([]) == 2


def test_what_the_agent_left_there_leads_nowhere_else(tmp_path):
    """CodeNib may write where the agent's sandbox may not."""

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("mine")
    (outside / "theirs.ask").write_text('{"title": "x"}')
    tree = tmp_path / "tree"
    folder = tree / ".codenib/measure"
    folder.mkdir(parents=True)
    (folder / ".demo").symlink_to(outside / "kept")
    (folder / "demo.json").symlink_to(outside / "kept")
    (folder / "demo.ask").write_text('{"title": "one read"}')
    (folder / "link.ask").symlink_to(outside / "theirs.ask")
    os.mkfifo(folder / "pipe.ask")
    with agent_measuring._folder(tree) as at:
        assert list(agent_measuring._requests(at)) == [("demo", "one read")]
        # Swapped for a link while it is measured: the answer stays in the tree.
        folder.rename(tree / "moved")
        folder.symlink_to(outside)
        agent_measuring._answer(at, "demo", True, "50% less")
    assert json.loads((tree / "moved/demo.json").read_text())["text"] == "50% less"
    assert not (tree / "moved/demo.json").is_symlink()
    assert (outside / "kept").read_text() == "mine"
    assert sorted(one.name for one in outside.iterdir()) == ["kept", "theirs.ask"]
    with agent_measuring._folder(tree) as at:
        assert at is None


def test_one_measurement_at_a_time_on_the_machine(tmp_path, monkeypatch):
    """Another project's service, a process of its own, waits for this one."""

    monkeypatch.setattr(measuring, "_gpu_lock", lambda: tmp_path / "gpu.lock")
    other = """import fcntl, os, sys
file = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
fcntl.flock(file, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.read()
"""
    held = subprocess.Popen(
        [sys.executable, "-c", other, str(tmp_path / "gpu.lock")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert held.stdout.readline() == b"held\n"
        with pytest.raises(sweep.CannotRun, match="Another kernel"):
            with measuring._alone(None):
                pass
        got = threading.Event()

        def wait() -> None:
            with measuring._alone(threading.Event()):
                got.set()

        waiting = threading.Thread(target=wait)
        waiting.start()
        assert not got.wait(0.8)
    finally:
        held.communicate()
    waiting.join(timeout=10)
    assert got.is_set()


def test_the_same_edit_in_two_files_is_two_versions(kernel_repo):
    hunk = {"header": "@@ -1 +1 @@", "lines": ["-a", "+b"]}
    one, two = ({**hunk, "path": path} for path in ("a.metal", "b.metal"))
    ids = [
        measuring._id(h["path"], measuring._diff([h], h["path"])) for h in (one, two)
    ]
    assert ids[0] != ids[1]
    trials = {"versions": [{"id": ids[0], "path": "a.metal"}]}
    assert measuring.as_it_is(trials, [one])["now"] == ids[0]
    assert measuring.as_it_is(trials, [two])["now"] == ""
