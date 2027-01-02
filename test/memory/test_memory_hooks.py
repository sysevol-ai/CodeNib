# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json

import pytest

from codenib.memory.index import build_index, save_index
from codenib.work.git import APART
from codenib.work.hooks import run_hook

PROMPT = "Our Retrier retries past the window. A failing repro is at tests/test_regression.py."


def _hook(capsys, event, payload):
    assert run_hook("claude", event, json.dumps(payload)) == 0
    out = capsys.readouterr().out.strip()
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


def _indexed(memory_repo):
    save_index(build_index(memory_repo.repo, extra_sessions=[memory_repo.sessions]))
    return str(memory_repo.repo)


def test_first_prompt_gets_the_memory_once(capsys, memory_repo):
    cwd = _indexed(memory_repo)
    first = _hook(capsys, "prompt", {"session_id": "s1", "cwd": cwd, "prompt": PROMPT})
    assert "<codenib_memory>" in first and "an eighth trips it" in first
    again = _hook(capsys, "prompt", {"session_id": "s1", "cwd": cwd, "prompt": PROMPT})
    assert again == ""


def test_a_session_kept_apart_is_not_told(capsys, memory_repo):
    beside = memory_repo.repo.parent / "beside"
    index = build_index(memory_repo.repo, extra_sessions=[memory_repo.sessions])
    for entry in index.sessions:
        entry.cwd = str(beside / "src")
    save_index(index)
    asks = {"cwd": str(memory_repo.repo), "prompt": PROMPT}
    assert "an eighth trips it" in _hook(capsys, "prompt", {**asks, "session_id": "a"})
    # Those of a worktree on the same task, for the person to compare the two.
    (memory_repo.repo / ".git" / APART).write_text(f"{beside}\n")
    assert "an eighth" not in _hook(capsys, "prompt", {**asks, "session_id": "b"})
    read = {
        "session_id": "c",
        "cwd": str(memory_repo.repo),
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n 1,40p retryx/retry.py"},
    }
    assert "an eighth" not in _hook(capsys, "post-tool", read)


def test_opening_the_code_tells_what_the_prompt_did_not(capsys, memory_repo):
    cwd = _indexed(memory_repo)
    payload = {
        "session_id": "s2",
        "cwd": cwd,
        "tool_name": "Bash",
        "tool_input": {"command": "sed -n 1,40p retryx/retry.py"},
    }
    text = _hook(capsys, "post-tool", payload)
    assert "an eighth trips it" in text
    # told once per session
    assert _hook(capsys, "post-tool", payload) == ""


def test_after_the_prompt_reading_the_same_code_adds_nothing(capsys, memory_repo):
    cwd = _indexed(memory_repo)
    _hook(capsys, "prompt", {"session_id": "s3", "cwd": cwd, "prompt": PROMPT})
    read = {
        "session_id": "s3",
        "cwd": cwd,
        "tool_name": "Read",
        "tool_input": {"file_path": f"{cwd}/retryx/retry.py"},
    }
    # backoff_jitter() lives in the same file, but the task named other code
    assert "dashboards" not in _hook(capsys, "post-tool", read)


def test_opening_a_file_first_tells_about_all_of_its_code(capsys, memory_repo):
    cwd = _indexed(memory_repo)
    read = {
        "session_id": "s6",
        "cwd": cwd,
        "tool_name": "Read",
        "tool_input": {"file_path": f"{cwd}/retryx/retry.py"},
    }
    text = _hook(capsys, "post-tool", read)
    assert "dashboards" in text or "an eighth trips it" in text


def test_memory_can_be_turned_off(capsys, memory_repo, monkeypatch):
    cwd = _indexed(memory_repo)
    monkeypatch.setenv("CODENIB_MEMORY", "0")
    assert (
        _hook(capsys, "prompt", {"session_id": "s4", "cwd": cwd, "prompt": PROMPT})
        == ""
    )


def test_a_session_is_never_recalled_to_itself(capsys, memory_repo):
    cwd = _indexed(memory_repo)
    text = _hook(
        capsys, "prompt", {"session_id": "decision", "cwd": cwd, "prompt": PROMPT}
    )
    assert "an eighth trips it" not in text


def test_session_start_builds_a_missing_index(capsys, memory_repo):
    from codenib.memory.index import load_index

    # sessions live in Claude Code's own store for this checkout
    from codenib.memory.sessions import claude_project_dir

    store = claude_project_dir(memory_repo.repo)
    store.mkdir(parents=True)
    for path in memory_repo.sessions.iterdir():
        (store / path.name).write_text(path.read_text())
    _hook(capsys, "session-start", {"session_id": "s5", "cwd": str(memory_repo.repo)})
    index = load_index(memory_repo.repo)
    assert index is not None and len(index.sessions) == 12


def test_a_new_worktree_reads_another_checkouts_index(capsys, memory_repo, monkeypatch):
    from codenib.memory import hooks
    from codenib.memory.index import load_index

    from .conftest import git

    _indexed(memory_repo)
    other = memory_repo.root / "wt-new"
    git(memory_repo.repo, "worktree", "add", "-q", "-b", "new", str(other))
    # an agent waits for its hooks: none of them may build an index there
    monkeypatch.setenv("CODENIB_MEMORY_READ_ONLY", "1")
    monkeypatch.setattr(
        hooks, "build_index", lambda *a, **k: pytest.fail("built an index")
    )
    start = {"session_id": "n", "cwd": str(other)}
    assert _hook(capsys, "session-start", start) == ""
    text = _hook(capsys, "prompt", {**start, "prompt": PROMPT})
    assert "an eighth trips it" in text
    read = {
        "session_id": "m",
        "cwd": str(other),
        "tool_name": "Read",
        "tool_input": {"file_path": f"{other}/retryx/retry.py"},
    }
    assert "<codenib_memory>" in _hook(capsys, "post-tool", read)
    assert load_index(other) is None


def test_no_tool_call_waits_for_an_index_to_be_built(capsys, memory_repo, monkeypatch):
    from codenib.memory import hooks

    monkeypatch.setattr(
        hooks, "build_index", lambda *a, **k: pytest.fail("built an index")
    )
    read = {
        "session_id": "x",
        "cwd": str(memory_repo.repo),
        "tool_name": "Read",
        "tool_input": {"file_path": f"{memory_repo.repo}/retryx/retry.py"},
    }
    assert _hook(capsys, "post-tool", read) == ""


def test_each_worktree_keeps_its_own_index_and_reads_every_worktrees_sessions(
    capsys, memory_repo
):
    from codenib.memory.index import load_index
    from codenib.memory.sessions import claude_project_dir

    from .conftest import git

    other = memory_repo.root / "wt-other"
    git(memory_repo.repo, "worktree", "add", "-q", "-b", "other", str(other))
    # the decision was made in a session run in the main checkout
    store = claude_project_dir(memory_repo.repo)
    store.mkdir(parents=True)
    for path in memory_repo.sessions.iterdir():
        (store / path.name).write_text(path.read_text())
    _hook(capsys, "session-start", {"session_id": "a", "cwd": str(memory_repo.repo)})
    _hook(capsys, "session-start", {"session_id": "b", "cwd": str(other)})
    main_index, other_index = load_index(memory_repo.repo), load_index(other)
    assert main_index.root != other_index.root
    assert len(other_index.sessions) == len(main_index.sessions) == 12
    text = _hook(
        capsys, "prompt", {"session_id": "b", "cwd": str(other), "prompt": PROMPT}
    )
    assert "an eighth trips it" in text
