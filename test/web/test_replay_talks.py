# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Which of the person's words led to which commit, from the transcripts."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from codenib.memory.sessions import claude_project_dir
from codenib.web import replay

TOTAL = "def total(cart):\n    amount = sum(line.price for line in cart)\n"
TAX = "TAX_RATE_PERCENT = 19\nROUNDING_DIGITS = 2\nCURRENCY_SIGN = 'EUR'\n"


def git(repo: Path, *args: str, at: str = "") -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at}
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        env=env if at else None,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.delenv("CODENIB_MEMORY", raising=False)
    path = tmp_path / "shop"
    path.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(path))
    (path / "README.md").write_text("A shop.\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "first", at="2026-12-01T08:00:00Z")
    return path


def commit(repo: Path, name: str, text: str, at: str) -> str:
    (repo / name).write_text(text)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", f"write {name}", at=at)
    return git(repo, "rev-parse", "HEAD")


def claude(repo: Path, name: str, *records: dict) -> None:
    path = claude_project_dir(repo) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    base = {"sessionId": "s1", "cwd": str(repo)}
    path.write_text("".join(json.dumps({**base, **r}) + "\n" for r in records))


def you(at: str, text: str, **more: object) -> dict:
    said = {"role": "user", "content": text}
    return {"type": "user", "timestamp": at, "message": said, **more}


def agent(at: str, *blocks: dict, **more: object) -> dict:
    said = {"role": "assistant", "content": list(blocks)}
    return {"type": "assistant", "timestamp": at, "message": said, **more}


def edit(**given: str) -> dict:
    return {"type": "tool_use", "name": "Edit", "input": given}


def words(told: dict, sha: str) -> list:
    """The words a commit is told to come of, each with its lines."""

    return [
        (told["talks"][t]["asks"][a]["text"], lines)
        for t, a, lines in told["steps"].get(sha, {"asks": []})["asks"]
    ]


def test_a_commit_is_led_by_the_words_its_lines_were_written_after(repo: Path) -> None:
    sums = commit(repo, "sums.py", TOTAL, "2026-12-01T10:00:00Z")
    tax = commit(repo, "tax.py", TAX, "2026-12-01T11:00:00Z")
    claude(
        repo,
        "s1.jsonl",
        you("2026-12-01T09:00:00Z", "Add up the cart"),
        agent(
            "2026-12-01T09:10:00Z",
            edit(file_path="sums.py", new_string=TOTAL),
            {"type": "text", "text": "It adds up now."},
        ),
        # Said while the agent was still at work.
        {
            "type": "attachment",
            "timestamp": "2026-12-01T09:20:00Z",
            "attachment": {"type": "queued_command", "prompt": "And the tax"},
        },
        agent("2026-12-01T09:30:00Z", edit(command=f"cat > tax.py <<E\n{TAX}E")),
        you("2026-12-01T09:40:00Z", "<system-reminder>x</system-reminder>"),
        you("2026-12-01T12:00:00Z", "Thanks"),
    )

    told = replay.talked(repo, 50)

    # Two lines are too few to be sure of, whatever was said before them.
    assert words(told, sums) == []
    assert words(told, tax) == [("And the tax", 3)]
    talk = told["talks"][0]
    assert talk["agent"] == "Claude Code"
    assert [a["text"] for a in talk["asks"]] == [
        "Add up the cart",
        "And the tax",
        "Thanks",
    ]
    assert talk["asks"][0]["answer"] == "It adds up now."


def test_a_commit_made_in_a_session_is_its_own_however_small(repo: Path) -> None:
    sha = commit(repo, "sums.py", TOTAL, "2026-12-01T10:00:00Z")
    out = {
        "type": "tool_result",
        "tool_use_id": "t",
        "content": f"[main {sha[:8]}] write sums.py\n 1 file changed",
    }
    claude(
        repo,
        "s1.jsonl",
        you("2026-12-01T09:00:00Z", "Add up the cart"),
        agent("2026-12-01T09:10:00Z", {"type": "text", "text": "Done."}),
        {
            "type": "user",
            "timestamp": "2026-12-01T10:00:01Z",
            "message": {"role": "user", "content": [out]},
        },
    )
    path = claude_project_dir(repo) / "s1.jsonl"
    # As Claude Code writes it, without spaces.
    path.write_text(
        "".join(
            json.dumps(json.loads(line), separators=(",", ":")) + "\n"
            for line in path.read_text().splitlines()
        )
    )

    assert words(replay.talked(repo, 50), sha) == [("Add up the cart", 0)]


def test_a_line_goes_to_the_last_words_before_the_commit(repo: Path) -> None:
    sha = commit(repo, "tax.py", TAX, "2026-12-01T11:00:00Z")
    write = edit(new_string=TAX)
    claude(
        repo,
        "s1.jsonl",
        you("2026-12-01T09:00:00Z", "Try a tax"),
        agent("2026-12-01T09:01:00Z", write),
        you("2026-12-01T10:00:00Z", "Do the tax again"),
        agent("2026-12-01T10:01:00Z", write),
        you("2026-12-01T12:00:00Z", "Copy it elsewhere"),
        agent("2026-12-01T12:01:00Z", write),
    )
    assert words(replay.talked(repo, 50), sha) == [("Do the tax again", 3)]


def test_what_an_edit_takes_out_is_not_written_by_it(repo: Path) -> None:
    sha = commit(repo, "tax.py", TAX, "2026-12-01T11:00:00Z")
    claude(
        repo,
        "s1.jsonl",
        you("2026-12-01T09:00:00Z", "Remove the tax"),
        agent("2026-12-01T09:01:00Z", edit(old_string=TAX, new_string="")),
    )
    assert words(replay.talked(repo, 50), sha) == []


def test_a_subagents_lines_go_to_what_its_lead_was_told(repo: Path) -> None:
    sha = commit(repo, "tax.py", TAX, "2026-12-01T11:00:00Z")
    claude(
        repo,
        "s1.jsonl",
        you("2026-12-01T09:00:00Z", "Send someone to do the tax"),
        agent("2026-12-01T09:01:00Z", {"type": "text", "text": "Sent."}),
    )
    side = {"isSidechain": True, "agentId": "a1"}
    claude(
        repo,
        "s1/subagents/agent-a1.jsonl",
        you("2026-12-01T09:02:00Z", "You write the tax", **side),
        agent("2026-12-01T09:03:00Z", edit(content=TAX), **side),
    )
    told = replay.talked(repo, 50)
    assert words(told, sha) == [("Send someone to do the tax", 3)]
    assert len(told["talks"]) == 1


def test_a_codex_session_is_read_with_its_patches(repo: Path) -> None:
    sha = commit(repo, "tax.py", TAX, "2026-12-01T11:00:00Z")
    plus = "".join(f"+{line}\n" for line in TAX.splitlines())
    patch = f"*** Begin Patch\n*** Add File: tax.py\n{plus}*** End Patch"
    folder = Path(os.environ["CODEX_HOME"]) / "sessions/2026/12/01"
    folder.mkdir(parents=True)
    at = "2026-12-01T09:00:00Z"

    def item(**payload: object) -> dict:
        return {"type": "response_item", "timestamp": at, "payload": payload}

    records = [
        {
            "type": "session_meta",
            "timestamp": at,
            "payload": {"id": "c1", "cwd": str(repo), "timestamp": at},
        },
        item(
            type="message",
            role="user",
            content=[{"type": "input_text", "text": "Do the tax, Codex"}],
        ),
        item(type="custom_tool_call", name="apply_patch", input=patch),
    ]
    (folder / "rollout-2026-12-01T09-00-00-c1.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records)
    )
    told = replay.talked(repo, 50)
    assert words(told, sha) == [("Do the tax, Codex", 3)]
    assert told["talks"][0]["agent"] == "Codex"


def test_nothing_is_read_with_memory_off(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude(repo, "s1.jsonl", you("2026-12-01T09:00:00Z", "Hello"))
    monkeypatch.setenv("CODENIB_MEMORY", "off")
    assert replay.talked(repo, 50) == {"talks": [], "steps": {}}
