# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""/ in the agent panel lists the agent's own commands and runs them as typed."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from codenib.annotations import AnnotationStore
from codenib.annotations import commands as agent_commands
from codenib.annotations.agents import ClaudeCode
from codenib.annotations.runner import dispatch, follow_up, run_task, start_follow_up

PAGE = {"id": "math", "title": "Math", "markdown": "# Math\n", "citations": []}

# Claude Code's stream-json, canned: its init record lists its commands; a
# message that is a command gets the command's own output and nothing else.
FAKE_CLAUDE = textwrap.dedent(
    """
    import json, os, re, sys
    from pathlib import Path
    argv = sys.argv[1:]
    if "--input-format" in argv:  # a live turn: stdin stays open
        prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    else:
        prompt = sys.stdin.read()
    log = Path(os.environ["FAKE_CLAUDE_LOG"])
    calls = json.loads(log.read_text()) if log.exists() else []
    calls.append({"argv": argv, "prompt": prompt})
    log.write_text(json.dumps(calls))
    session = (argv[argv.index("--session-id") + 1] if "--session-id" in argv
               else argv[argv.index("--resume") + 1] if "--resume" in argv
               else "x")
    def emit(record):
        record["session_id"] = session
        print(json.dumps(record), flush=True)
    emit({"type": "system", "subtype": "init",
          "slash_commands": ["goal", "context", "compact", "color", "__internal",
                             "tidy", "plug:review"],
          "skills": ["tidy", "plug:review"]})
    if prompt.startswith("/broken"):
        emit({"type": "result", "subtype": "success", "is_error": True,
              "result": "Unknown command: /broken"})
        sys.exit(0)
    if prompt.startswith("/"):
        emit({"type": "result", "subtype": "success", "is_error": False,
              "result": "Context: 3% used"})
        sys.exit(0)
    if os.environ.get("CODENIB_TASK_EDIT") == "1":
        Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n")
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    structured = {"results": [{"annotation": i, "answer": "Done."} for i in ids]}
    emit({"type": "result", "subtype": "success", "is_error": False,
          "result": "Done.", "structured_output": structured})
    """
)


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    log = tmp_path / "claude.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    script = tmp_path / "claude.py"
    script.write_text(FAKE_CLAUDE)
    launcher = tmp_path / "bin" / "claude"
    launcher.parent.mkdir()
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CODENIB_CLAUDE_EXECUTABLE", str(launcher))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    agent_commands._cache.clear()
    agent = ClaudeCode(str(launcher))
    agent.calls = lambda: json.loads(log.read_text())  # type: ignore[attr-defined]
    return agent


@pytest.mark.parametrize(
    "text, command",
    [
        ("/goal tests pass", True),
        ("  /context", True),
        ("/plug:review", True),
        ("/", False),
        ("/Users/me/file.py is wrong", False),
        ("see /goal", False),
        ("why?", False),
    ],
)
def test_is_command(text: str, command: bool) -> None:
    # A path such as /Users/me/file.py is not a command: a name ends at a space.
    assert agent_commands.is_command(text) is command


def test_the_list_is_what_a_task_s_claude_code_reports(git_repo: Path, claude) -> None:
    skill = git_repo / ".claude" / "skills" / "tidy" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: tidy\ndescription: Tidy the imports.\n---\nBody\n")

    found = agent_commands.agent_commands("claude-code", git_repo)

    listed = {c["name"]: c for c in found["commands"]}
    assert list(listed) == ["goal", "context", "compact", "tidy", "plug:review"]
    assert listed["goal"]["kind"] == "command"
    assert listed["goal"]["description"].startswith("Keep working until")
    assert listed["tidy"] == {
        "name": "tidy",
        "insert": "/tidy",
        "kind": "skill",
        "description": "Tidy the imports.",
    }
    # Probed with the flags a task runs with, and never kept as a session.
    (call,) = claude.calls()
    assert "--restricted" not in call["argv"]
    assert call["argv"][call["argv"].index("--setting-sources") + 1] == "user"
    assert "--no-session-persistence" in call["argv"]
    # Asked once, then kept.
    agent_commands.agent_commands("claude-code", git_repo)
    assert len(claude.calls()) == 1


def test_codex_lists_its_skills_as_dollar_mentions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "codex"
    mine = home / "skills" / ".system" / "review-agent" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text('---\nname: review-agent\ndescription: "Review a diff."\n---\n')
    repo = tmp_path / "repo"
    theirs = repo / ".agents" / "skills" / "release" / "SKILL.md"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("---\ndescription: Cut a release.\n---\n")
    monkeypatch.setenv("CODEX_HOME", str(home))
    agent_commands._cache.clear()

    found = agent_commands.agent_commands("codex", repo)["commands"]

    assert [(c["insert"], c["description"]) for c in found] == [
        ("$release", "Cut a release."),
        ("$review-agent", "Review a diff."),
    ]


def test_a_command_starts_a_conversation_as_typed(git_repo: Path, claude) -> None:
    store = AnnotationStore(git_repo)
    asked = store.create(kind="question", text="/context", on={"page": "math"})
    task = dispatch(git_repo, [asked.id])

    done = run_task(git_repo, task.id, agent=claude, page_lookup=lambda _: PAGE)

    assert done.status == "done", done.error
    (call,) = claude.calls()
    assert call["prompt"] == "/context"
    # Its own output is the answer: no second try asking for one.
    [answer] = [a for a in store.list() if a.author == "agent"]
    assert answer.text == "Context: 3% used"


def test_a_failed_command_is_not_an_answer(git_repo: Path, claude) -> None:
    store = AnnotationStore(git_repo)
    asked = store.create(kind="question", text="/broken", on={"page": "math"})
    task = dispatch(git_repo, [asked.id])

    done = run_task(git_repo, task.id, agent=claude, page_lookup=lambda _: PAGE)

    assert done.status == "failed"
    assert "Unknown command" in done.error
    assert not [a for a in store.list() if a.author == "agent"]


def test_a_command_carries_a_conversation_on_as_typed(git_repo: Path, claude) -> None:
    store = AnnotationStore(git_repo)
    change = store.create(kind="change", text="Make add add.", on={"page": "math"})
    task = dispatch(git_repo, [change.id])
    done = run_task(git_repo, task.id, agent=claude, page_lookup=lambda _: PAGE)
    assert done.status == "needs_review", done.error

    start_follow_up(git_repo, done.id, "/compact")
    follow_up(git_repo, done.id, "/compact", agent=claude, pages_citing=lambda r: [])

    assert claude.calls()[-1]["prompt"] == "/compact"


def test_a_question_on_a_document_names_its_file(git_repo: Path) -> None:
    from codenib.annotations.prompt import build_prompt

    doc = {
        "id": "doc--contributing",
        "title": "Contribution Guidelines",
        "markdown": "# Contribution Guidelines\n",
        "generation": {"mode": "document", "path": "docs/CONTRIBUTING.md"},
    }
    store = AnnotationStore(git_repo)
    asked = store.create(
        kind="question", text="Is this still right?", on={"page": "doc--contributing"}
    )
    prompt = build_prompt([asked], store, lambda _: doc, repo_name="t/x")
    assert (
        "Page 'Contribution Guidelines' (the repository document "
        "docs/CONTRIBUTING.md)" in prompt
    )
