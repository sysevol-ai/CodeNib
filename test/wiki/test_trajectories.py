# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Work threads are read from Claude Code, Codex and CodeNib's own tasks."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from codenib.annotations.events import EVENTS_FILE
from codenib.annotations.model import AnnotationStore
from codenib.annotations.tasks import TaskStore
from codenib.wiki import trajectories


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    path = tmp_path / "repo"
    (path / "pkg").mkdir(parents=True)
    (path / "pkg" / "a.py").write_text("x = 1\n")
    return path


def _lines(records: list) -> str:
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records)


def _claude_session(repo: Path, session: str, records: list) -> Path:
    folder = (
        Path(os.environ["CLAUDE_CONFIG_DIR"])
        / "projects"
        / trajectories.claude_slug(repo.resolve())
    )
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session}.jsonl"
    path.write_text(_lines(records))
    return path


def _person(text: str, at: str = "2026-12-01T10:00:00Z", **extra) -> dict:
    return {
        "type": "user",
        "timestamp": at,
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": text},
        **extra,
    }


def _claude_records(repo: Path) -> list:
    return [
        {"type": "custom-title", "customTitle": "Fix the cache"},
        _person("Why does the cache go stale?"),
        {
            "type": "assistant",
            "timestamp": "2026-12-01T10:01:00Z",
            "message": {
                "content": [
                    {"type": "text", "text": "Looking at pkg/a.py."},
                    {
                        "type": "tool_use",
                        "name": "Edit",
                        "input": {"file_path": str(repo.resolve() / "pkg" / "a.py")},
                    },
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": "pytest -q\necho done"},
                    },
                ]
            },
        },
        {
            "type": "user",
            "timestamp": "2026-12-01T10:01:30Z",
            "message": {
                "content": [{"type": "tool_result", "content": "SECRET OUTPUT"}]
            },
        },
        _person("<system-reminder>injected</system-reminder>", isMeta=True),
        {
            "type": "user",
            "origin": {"kind": "task-notification"},
            "message": {"content": "<task-notification>x</task-notification>"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-12-01T10:02:00Z",
            "message": {
                "content": [{"type": "text", "text": "The key ignored the mtime."}]
            },
        },
        _person("Never key it on the path alone, then.", at="2026-12-01T10:03:00Z"),
        {
            "type": "assistant",
            "timestamp": "2026-12-01T10:04:00Z",
            "message": {"content": [{"type": "text", "text": "Agreed; fixed."}]},
        },
    ]


def test_claude_code_session_is_listed_and_read(repo: Path) -> None:
    _claude_session(repo, "s1", _claude_records(repo))

    [listed] = trajectories.list_threads(repo, now=_now())
    assert listed.key == "claude-code:s1"
    assert listed.title == "Fix the cache"
    assert listed.requests == 2

    thread = trajectories.load(repo, "claude-code:s1")
    assert thread is not None
    assert thread.edited == ["pkg/a.py"]
    assert [t.who for t in thread.turns] == [
        "person",
        "agent",
        "agent",
        "person",
        "agent",
    ]
    # The agent's last words before the person spoke again are its answer.
    assert [t.final for t in thread.turns] == [False, False, True, False, True]
    text = trajectories.condense(thread)
    assert "Why does the cache go stale?" in text
    assert "The key ignored the mtime." in text
    assert "SECRET OUTPUT" not in text
    assert "injected" not in text
    assert "- pytest -q" in text and "echo done" not in text


def test_a_growing_session_is_read_on_from_where_it_stopped(repo: Path) -> None:
    path = _claude_session(repo, "s1", _claude_records(repo))
    assert trajectories.list_threads(repo, now=_now())[0].requests == 2
    with path.open("a") as handle:
        handle.write(_lines([_person("One more thing", at="2026-12-01T11:00:00Z")]))
        # A line still being written is left for the next read.
        handle.write('{"type":"user","message":')
    assert trajectories.list_threads(repo, now=_now())[0].requests == 3


def test_condense_reads_on_from_a_request(repo: Path) -> None:
    _claude_session(repo, "s1", _claude_records(repo))
    thread = trajectories.load(repo, "claude-code:s1")
    text = trajectories.condense(thread, from_request=1)
    assert (
        "Earlier requests in this thread (already read):\n- Why does the cache" in text
    )
    assert "[person]\nNever key it on the path alone" in text
    assert "The key ignored the mtime." not in text


def test_condense_stays_within_its_budget(repo: Path) -> None:
    records = [_person("ask " + "x" * 9000)]
    for n in range(40):
        records.append(
            {
                "type": "assistant",
                "message": {
                    "content": [{"type": "text", "text": f"step {n} " + "y" * 3000}]
                },
            }
        )
        records.append(_person(f"next {n}"))
    _claude_session(repo, "long", records)
    thread = trajectories.load(repo, "claude-code:long")
    text = trajectories.condense(thread, budget=20_000)
    assert len(text) < 22_000
    assert "next 39" in text


def test_codex_sessions_in_the_repository_only(repo: Path, tmp_path: Path) -> None:
    sessions = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "01"
    sessions.mkdir(parents=True)

    def rollout(name: str, cwd: Path) -> None:
        (sessions / f"rollout-{name}.jsonl").write_text(
            _lines(
                [
                    {
                        "type": "session_meta",
                        "timestamp": "2026-12-01T09:00:00Z",
                        "payload": {"cwd": str(cwd)},
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_text",
                                    "text": "<environment_context>x</environment_context>",
                                }
                            ],
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {"type": "input_text", "text": "Rename the flag"}
                            ],
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "custom_tool_call",
                            "name": "apply_patch",
                            "input": (
                                "*** Begin Patch\n*** Update File: pkg/a.py\n"
                                "@@\n-x\n+y\n*** End Patch"
                            ),
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "Renamed."}],
                        },
                    },
                ]
            )
        )

    rollout("here", repo / "pkg")
    rollout("elsewhere", tmp_path)
    [listed] = trajectories.list_threads(repo, now=_now())
    assert listed.key == "codex:rollout-here"
    assert listed.title == "Rename the flag"
    thread = trajectories.load(repo, listed.key)
    assert thread.edited == ["pkg/a.py"]
    assert thread.turns[-1].text == "Renamed."


def test_codenib_task_is_a_thread_and_hides_its_own_session(repo: Path) -> None:
    notes = AnnotationStore(repo)
    asked = notes.create(
        kind="question", text="Where is x set?", on={"path": "pkg/a.py"}
    )
    tasks = TaskStore(repo)
    task = tasks.create([asked.id], "question")
    tasks.update(
        task.id, status="done", finished="2026-12-01T12:00:00Z", session="s-task"
    )
    run = tasks.run_dir(task.id)
    run.mkdir(parents=True)
    (run / EVENTS_FILE).write_text(
        _lines(
            [
                {"seq": 1, "kind": "read", "path": "pkg/a.py"},
                {"seq": 2, "kind": "result", "text": "In pkg/a.py, line 1."},
            ]
        )
    )
    # The same question, as Claude Code kept it: listed once, as the task.
    _claude_session(repo, "s-task", [_person("Where is x set?")])

    [listed] = trajectories.list_threads(repo, now=_now())
    assert listed.key == f"codenib:{task.id}"
    assert listed.outcome == "done"
    thread = trajectories.load(repo, listed.key)
    assert thread.read == ["pkg/a.py"]
    assert "In pkg/a.py, line 1." in trajectories.condense(thread)


def test_codenibs_own_codex_sessions_are_not_the_persons(repo: Path) -> None:
    from codenib.annotations.prompt import SYSTEM_PROMPT

    folder = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "01"
    folder.mkdir(parents=True)

    def rollout(session: str, text: str) -> None:
        message = {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        }
        (folder / f"rollout-2026-12-01T09-00-00-{session}.jsonl").write_text(
            _lines(
                [
                    {
                        "type": "session_meta",
                        "timestamp": "2026-12-01T09:00:00Z",
                        "payload": {"cwd": str(repo)},
                    },
                    {"type": "response_item", "payload": message},
                ]
            )
        )

    ran, left = (
        "0" * 8 + "-1111-7111-8111-" + "1" * 12,
        "0" * 8 + "-2222-7222-8222-" + "2" * 12,
    )
    tasks = TaskStore(repo)
    task = tasks.create([], "question")
    tasks.update(
        task.id,
        status="done",
        finished="2026-12-01T12:00:00Z",
        session="now-claude",
        others={"codex": {"session": ran}},
    )
    rollout(ran, "Rename the flag")
    rollout(left, SYSTEM_PROMPT)  # its task was deleted
    rollout("0" * 8 + "-3333-7333-8333-" + "3" * 12, "Add a flag")

    listed = trajectories.list_threads(repo, now=_now())
    assert sorted(t.title for t in listed) == ["Add a flag", f"Task {task.id}"]


def test_old_sessions_are_not_listed(repo: Path) -> None:
    path = _claude_session(repo, "old", [_person("hi", at="2026-01-01T00:00:00Z")])
    old = time.time() - (trajectories.MAX_AGE_DAYS + 5) * 86400
    os.utime(path, (old, old))
    assert trajectories.list_threads(repo) == []


def _now() -> float:
    return time.time()


def test_a_long_investigation_does_not_crowd_out_the_answer(repo: Path) -> None:
    said = [
        f"Hypothesis {n}: the cache key is wrong. " + "x" * 1500 for n in range(4)
    ] + ["Resolved: the key was right; the clock was skewed."]
    _claude_session(
        repo,
        "s3",
        [_person("Why does the cache go stale?")]
        + [
            {
                "type": "assistant",
                "timestamp": f"2026-12-01T10:0{n + 1}:00Z",
                "message": {"content": [{"type": "text", "text": text}]},
            }
            for n, text in enumerate(said)
        ],
    )

    thread = trajectories.load(repo, "claude-code:s3")
    assert thread is not None

    assert "Resolved: the key was right; the clock was skewed." in (
        trajectories.condense(thread)
    )


def _rollout(folder: Path, name: str, meta: list, items: list) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    records = [{"type": "session_meta", **m} for m in meta]
    records += [{"type": "response_item", "payload": item} for item in items]
    (folder / f"rollout-{name}.jsonl").write_text(_lines(records))


def _said(role: str, text: str) -> dict:
    kind = "input_text" if role == "user" else "output_text"
    return {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}


def test_codex_ide_context_is_not_the_request(repo: Path) -> None:
    folder = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "01"
    _rollout(
        folder,
        "ide",
        [{"timestamp": "2026-12-01T09:00:00Z", "payload": {"cwd": str(repo)}}],
        [
            _said(
                "user",
                "# Context from my IDE setup:\n\n## Active file: pkg/a.py\n\n"
                "## My request for Codex:\nWhy is x one?",
            ),
            _said("assistant", "It is a default."),
        ],
    )
    [listed] = trajectories.list_threads(repo, now=_now())
    assert listed.title == "Why is x one?"
    thread = trajectories.load(repo, listed.key)
    assert thread.turns[0].text == "Why is x one?"


def test_a_codex_subagent_rollout_is_not_a_thread_of_its_own(repo: Path) -> None:
    folder = Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "01"
    parent = {
        "timestamp": "2026-12-01T09:00:00Z",
        "payload": {"id": "p", "cwd": str(repo)},
    }
    _rollout(folder, "lead", [parent], [_said("user", "Rename the flag")])
    # A subagent's file repeats its parent's metadata and history after its own.
    _rollout(
        folder,
        "worker",
        [
            {
                "timestamp": "2026-12-01T09:01:00Z",
                "payload": {
                    "id": "w",
                    "cwd": str(repo),
                    "thread_source": "subagent",
                    "parent_thread_id": "p",
                },
            },
            parent,
        ],
        [_said("user", "Rename the flag")],
    )
    listed = trajectories.list_threads(repo, now=_now())
    assert [t.key for t in listed] == ["codex:rollout-lead"]


def test_sessions_of_every_worktree_count(repo: Path, tmp_path: Path) -> None:
    import subprocess

    def git(*args: str) -> None:
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            check=True,
            capture_output=True,
        )

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    tree = (tmp_path / "elsewhere" / "wt").resolve()
    git("worktree", "add", "-q", str(tree), "-b", "side")
    folder = (
        Path(os.environ["CLAUDE_CONFIG_DIR"])
        / "projects"
        / trajectories.claude_slug(tree)
    )
    folder.mkdir(parents=True)
    (folder / "s-wt.jsonl").write_text(
        _lines(
            [
                {**_person("Make x two"), "cwd": str(tree)},
                {
                    "type": "assistant",
                    "timestamp": "2026-12-01T10:01:00Z",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "Edit",
                                "input": {"file_path": str(tree / "pkg" / "a.py")},
                            },
                            {"type": "text", "text": "Done."},
                        ],
                    },
                },
            ]
        )
    )
    [listed] = trajectories.list_threads(repo, now=_now())
    assert listed.key == "claude-code:s-wt"
    thread = trajectories.load(repo, listed.key)
    # The worktree's file is the repository's file.
    assert thread.edited == ["pkg/a.py"]
    assert thread.path == str(folder / "s-wt.jsonl")
