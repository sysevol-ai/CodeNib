# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The hooks of the app's tasks: the helper that answers them, and without it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codenib.annotations.agents import work_hooks_settings
from codenib.work import warm

pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")


def _command(event: str) -> str:
    settings = json.loads(work_hooks_settings() or "{}")
    return settings["hooks"][event][0]["hooks"][0]["command"]


def _run(command: str, cwd: Path, session: str) -> str:
    payload = json.dumps({"cwd": str(cwd), "session_id": session})
    done = subprocess.run(
        command, shell=True, cwd=cwd, input=payload, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def two(tmp_path: Path) -> Path:
    """A checkout, with another one whose agent has changed a file."""

    script = """
    git init -q -b main one && cd one
    printf 'def f():\\n    return 1\\n' > a.py
    git add . && git -c user.name=t -c user.email=t@e commit -qm i
    git worktree add -q -b other ../two
    printf 'def f():\\n    return 2\\n' > ../two/a.py
    """
    subprocess.run(["sh", "-ec", script], cwd=tmp_path, check=True)
    return tmp_path / "one"


def test_the_helper_says_what_the_command_says(two: Path) -> None:
    command = _command("SessionStart")
    until = time.monotonic() + 30
    while not Path(warm.address()).exists():
        assert time.monotonic() < until
        time.sleep(0.05)
    fast = _run(command, two, "one")
    usual = _run(command.replace(warm.address(), "/nowhere"), two, "two")
    assert "other" in fast
    assert json.loads(fast) == json.loads(usual)


def test_the_helper_ends_with_the_app(tmp_path: Path) -> None:
    code = (
        "import time; from pathlib import Path; from codenib.work import warm\n"
        "path = warm.address()\n"
        "while not Path(path).exists(): time.sleep(0.05)\n"
        "print(warm._helper.pid)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    pid = int(done.stdout.split()[-1])
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        try:
            state = Path(f"/proc/{pid}/stat").read_text()
        except ProcessLookupError:  # it ended since the look above
            return
        except FileNotFoundError:  # so it did, or this system has no /proc
            state = ""
        if state and state.rsplit(")", 1)[1].split()[0] == "Z":
            return
        time.sleep(0.05)
    pytest.fail("the helper still runs")
