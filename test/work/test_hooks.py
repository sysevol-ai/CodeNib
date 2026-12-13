# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess
from pathlib import Path

import pytest

from codenib.work.board import load_board
from codenib.work.hooks import _patch_targets, detect_agent, run_hook
from codenib.work.store import WorkStore

from .conftest import edit, git

SEND = "        return adapter.send(request)"


def _hook(capsys, event, payload, agent="claude"):
    assert run_hook(agent, event, json.dumps(payload)) == 0
    out = capsys.readouterr().out.strip()
    if not out:
        return ""
    data = json.loads(out)
    names = {
        "session-start": "SessionStart",
        "prompt": "UserPromptSubmit",
        "pre-edit": "PreToolUse",
        "post-tool": "PostToolUse",
    }
    assert data["hookSpecificOutput"]["hookEventName"] == names[event]
    return data["hookSpecificOutput"]["additionalContext"]


def _edit_payload(tree, session="s-b", old=SEND):
    return {
        "session_id": session,
        "cwd": str(tree),
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(tree / "pkg" / "session.py"),
            "old_string": old,
            "new_string": "x",
        },
    }


@pytest.fixture()
def busy(repo):
    edit(
        repo.a / "pkg" / "session.py",
        SEND,
        "        response = adapter.send(request)\n        return response",
    )
    return repo


def test_alone_in_the_repository_the_hooks_say_nothing(capsys, repo):
    assert _hook(capsys, "session-start", {"session_id": "s", "cwd": str(repo.a)}) == ""
    assert _hook(capsys, "pre-edit", _edit_payload(repo.a, "s")) == ""


def test_session_start_names_the_other_checkout_and_what_it_works_on(capsys, busy):
    _hook(
        capsys,
        "prompt",
        {
            "session_id": "s-a",
            "cwd": str(busy.a),
            "prompt": "Keep the response  object\nfor callers",
        },
    )
    text = _hook(capsys, "session-start", {"session_id": "s-b", "cwd": str(busy.b)})
    assert "`feat-a`" in text and str(busy.a) in text
    assert 'Working on: "Keep the response object for callers"' in text
    assert "`Session.send()`" in text
    assert "(Claude Code, active just now)" in text
    # Nothing changed since: no repeat on the next prompt.
    assert (
        _hook(
            capsys, "prompt", {"session_id": "s-b", "cwd": str(busy.b), "prompt": "go"}
        )
        == ""
    )


def test_the_board_comes_again_when_it_changes(capsys, busy):
    _hook(capsys, "session-start", {"session_id": "s-b", "cwd": str(busy.b)})
    edit(
        busy.a / "pkg" / "session.py",
        "url.startswith(prefix)",
        "url.lower().startswith(prefix)",
    )
    text = _hook(
        capsys, "prompt", {"session_id": "s-b", "cwd": str(busy.b), "prompt": "next"}
    )
    assert text.startswith("CodeNib work (update):")
    assert "`Session.get_adapter()`" in text


def test_editing_a_symbol_another_checkout_changes_warns_once(capsys, busy):
    text = _hook(capsys, "pre-edit", _edit_payload(busy.b))
    assert text.startswith("CodeNib work: before you edit pkg/session.py:")
    assert "Checkout `feat-a`" in text and "`Session.send()`" in text
    assert f"git -C {busy.a} diff" in text and "-- pkg/session.py" in text
    assert _hook(capsys, "pre-edit", _edit_payload(busy.b)) == ""
    # Another session is told again.
    assert _hook(capsys, "pre-edit", _edit_payload(busy.b, "s-b2")) != ""


def test_editing_another_symbol_in_the_same_file_is_quiet(capsys, busy):
    assert (
        _hook(capsys, "pre-edit", _edit_payload(busy.b, old="    return times")) == ""
    )


def test_writing_a_new_file_another_checkout_also_created(capsys, repo):
    (repo.a / "pkg" / "cache.py").write_text("X = 1\n")
    payload = {
        "session_id": "s",
        "cwd": str(repo.b),
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(repo.b / "pkg" / "cache.py"),
            "content": "Y = 2\n",
        },
    }
    text = _hook(capsys, "pre-edit", payload)
    assert "Checkout `feat-a`" in text and "is also changing this file" in text


def test_merged_work_this_checkout_lacks_is_raised_until_it_has_it(capsys, busy):
    git(busy.a, "commit", "-qam", "keep response")
    load_board(busy.a)
    git(busy.main, "merge", "--squash", "-q", "feat-a")
    git(busy.main, "commit", "-qm", "squash a")
    load_board(busy.main)
    assert len(WorkStore(busy.main / ".git").merged()) == 1

    text = _hook(capsys, "pre-edit", _edit_payload(busy.b))
    assert "`feat-a`, merged into `main`" in text
    assert (
        "does not have that work yet" in text and "git show main:pkg/session.py" in text
    )

    git(busy.b, "rebase", "-q", "main")
    assert (
        _hook(
            capsys,
            "pre-edit",
            _edit_payload(busy.b, "s-new", old="        return response"),
        )
        == ""
    )


def test_the_first_prompt_of_a_session_is_the_intent_and_a_note_wins(capsys, repo):
    store = WorkStore(repo.main / ".git")
    _hook(
        capsys,
        "prompt",
        {"session_id": "s1", "cwd": str(repo.a), "prompt": "Fix the adapter lookup"},
    )
    _hook(
        capsys,
        "prompt",
        {"session_id": "s1", "cwd": str(repo.a), "prompt": "also run the tests"},
    )
    entry = store.checkout(repo.a)
    assert (
        entry["intent"] == "Fix the adapter lookup" and entry["agent"] == "claude-code"
    )
    _hook(
        capsys, "prompt", {"session_id": "s2", "cwd": str(repo.a), "prompt": "New task"}
    )
    assert store.checkout(repo.a)["intent"] == "New task"
    store.update_checkout(repo.a, intent="Rename Session.send", intent_source="note")
    _hook(
        capsys,
        "prompt",
        {"session_id": "s3", "cwd": str(repo.a), "prompt": "Something else"},
        agent="codex",
    )
    entry = store.checkout(repo.a)
    assert entry["intent"] == "Rename Session.send" and entry["agent"] == "codex"


def test_a_hook_never_fails_or_prints_on_bad_input(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run_hook("claude", "pre-edit", "not json") == 0
    assert run_hook("claude", "session-start", "[]") == 0
    assert (
        run_hook("claude", "prompt", json.dumps({"cwd": str(tmp_path / "missing")}))
        == 0
    )
    assert capsys.readouterr().out == ""


def test_an_import_line_in_a_file_another_checkout_changes_is_quiet(capsys, busy):
    edit(
        busy.b / "pkg" / "session.py", "class Session:", "import os\n\n\nclass Session:"
    )
    payload = _edit_payload(busy.b, old="import os")
    assert _hook(capsys, "pre-edit", payload) == ""


def test_two_checkouts_editing_one_file_without_symbols_meet(capsys, repo):
    for tree in (repo.a, repo.b):
        (tree / "pkg" / "query.sql").write_text("select 1;\n")
    git(repo.main, "add", ".")
    payload = {
        "session_id": "s",
        "cwd": str(repo.b),
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(repo.b / "pkg" / "query.sql"),
            "old_string": "select 1;",
            "new_string": "select 2;",
        },
    }
    text = _hook(capsys, "pre-edit", payload)
    assert "Checkout `feat-a`" in text


def test_codex_patches_are_read_for_their_files_and_old_lines(capsys, busy):
    patch = (
        "*** Begin Patch\n*** Update File: pkg/session.py\n@@\n"
        f"-{SEND}\n+        return adapter.send(request, timeout=5)\n*** End Patch\n"
    )
    assert _patch_targets(patch) == {"pkg/session.py": [SEND]}
    payload = {
        "session_id": "c1",
        "turn_id": "t1",
        "cwd": str(busy.b),
        "tool_name": "apply_patch",
        "tool_input": {"command": patch},
    }
    text = _hook(capsys, "pre-edit", payload, agent="auto")
    assert "Checkout `feat-a`" in text


def _bash_payload(tree, session="s-b", tool="Bash"):
    return {
        "session_id": session,
        "cwd": str(tree),
        "tool_name": tool,
        "tool_input": {"command": "python3 fix.py"},
        "tool_response": {"stdout": ""},
    }


def test_a_shell_edit_that_meets_another_checkout_is_told_after_it(capsys, busy):
    # Before this checkout changes anything, a shell command is quiet.
    assert _hook(capsys, "post-tool", _bash_payload(busy.b)) == ""
    edit(busy.b / "pkg" / "session.py", SEND, "        return adapter.send(request, 5)")
    text = _hook(capsys, "post-tool", _bash_payload(busy.b))
    assert text.startswith(
        "CodeNib work: your change to pkg/session.py meets other work:"
    )
    assert "Checkout `feat-a`" in text and "`Session.send()`" in text
    assert f"git -C {busy.a} diff" in text
    assert _hook(capsys, "post-tool", _bash_payload(busy.b)) == ""
    # The other checkout hears about it on its own next command.
    text = _hook(capsys, "post-tool", _bash_payload(busy.a, "s-a"))
    assert "Checkout `feat-b`" in text


def test_a_symbol_told_before_an_edit_is_not_told_again_after_it(capsys, busy):
    assert "`Session.send()`" in _hook(capsys, "pre-edit", _edit_payload(busy.b))
    edit(busy.b / "pkg" / "session.py", SEND, "        return adapter.send(request, 5)")
    # What is new after the edit is that the merge will stop there.
    text = _hook(capsys, "post-tool", _bash_payload(busy.b, tool="Edit"))
    assert "`git merge` will stop on this file" in text
    assert "`Session.send()`" not in text
    assert _hook(capsys, "post-tool", _bash_payload(busy.b, tool="Edit")) == ""


def test_a_new_symbol_meeting_later_is_told_on_its_own(capsys, busy):
    edit(busy.b / "pkg" / "session.py", SEND, "        return adapter.send(request, 5)")
    assert "`Session.send()`" in _hook(capsys, "post-tool", _bash_payload(busy.b))
    edit(
        busy.a / "pkg" / "session.py",
        "    def get_adapter(self, url):\n",
        "    def get_adapter(self, url):\n        url = url.strip()\n",
    )
    edit(
        busy.b / "pkg" / "session.py",
        "    def get_adapter(self, url):\n",
        "    def get_adapter(self, url):\n        url = str(url)\n",
    )
    text = _hook(capsys, "post-tool", _bash_payload(busy.b))
    assert "`Session.get_adapter()`" in text and "`Session.send()`" not in text


def test_post_tool_ignores_tools_that_change_nothing(capsys, busy):
    edit(busy.b / "pkg" / "session.py", SEND, "        return adapter.send(request, 5)")
    assert _hook(capsys, "post-tool", _bash_payload(busy.b, tool="Read")) == ""


def test_detect_agent(monkeypatch):
    for name in ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    assert detect_agent({"turn_id": "x"}) == "codex"
    assert detect_agent({}) == "claude"
    monkeypatch.setenv("CLAUDECODE", "1")
    assert detect_agent({"turn_id": "x"}) == "claude"


def test_merging_another_checkouts_branch_is_not_a_meeting(capsys, busy):
    git(busy.a, "commit", "-qam", "send returns the response")
    git(busy.b, "merge", "-q", "--no-edit", "feat-a")
    assert _hook(capsys, "post-tool", _bash_payload(busy.b)) == ""
    # New, uncommitted work in that file still meets.
    edit(
        busy.a / "pkg" / "session.py",
        "        return response",
        "        return response or None",
    )
    edit(
        busy.b / "pkg" / "session.py",
        "        return response",
        "        return response  # merged",
    )
    assert "Checkout `feat-a`" in _hook(capsys, "post-tool", _bash_payload(busy.b))


def test_lines_that_will_conflict_are_told_in_any_file(capsys, repo):
    # Both add a test at the end of one test file: no shared symbol, but
    # `git merge` stops there.
    for tree, test in ((repo.a, "test_send"), (repo.b, "test_get")):
        with open(tree / "tests" / "test_session.py", "a") as handle:
            handle.write(f"\n\ndef {test}():\n    pass\n")
    text = _hook(capsys, "post-tool", _bash_payload(repo.b))
    assert text.startswith("CodeNib work: your change to tests/test_session.py")
    assert "`git merge` will stop on this file" in text
    assert "make your copy identical to theirs" in text


def test_the_same_function_on_different_lines_will_merge(capsys, busy):
    # feat-a changed the last line of send(); one unchanged line lies between.
    edit(
        busy.b / "pkg" / "session.py",
        "    def send(self, request):",
        "    def send(self, request, timeout=None):",
    )
    text = _hook(capsys, "post-tool", _bash_payload(busy.b))
    assert "`Session.send()`" in text
    assert "on different lines, so git will merge them" in text
    assert "`git merge` will stop" not in text


def test_a_merge_in_progress_of_another_branch_is_not_a_meeting(capsys, busy):
    git(busy.a, "commit", "-qam", "send returns the response")
    edit(busy.b / "pkg" / "session.py", SEND, "        return adapter.send(request, 5)")
    git(busy.b, "commit", "-qam", "send with a timeout")
    # The same identity the git helper passes: without one, as on CI, `git merge`
    # refuses to start and no merge is in progress.
    merge = subprocess.run(
        ["git", "-C", str(busy.b), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["merge", "--no-edit", "feat-a"],
        capture_output=True,
    )
    assert merge.returncode != 0  # stopped on the conflict, being resolved
    assert git(busy.b, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    assert _hook(capsys, "post-tool", _bash_payload(busy.b)) == ""


# --- Doc updates from finished work (codenib.wiki.doc_watch) ----------------


@pytest.fixture()
def docs(monkeypatch):
    from codenib.wiki import doc_watch

    monkeypatch.delenv(doc_watch.READER_ENV, raising=False)
    monkeypatch.delenv(doc_watch.OFF_ENV, raising=False)
    monkeypatch.delenv("CODENIB_MEMORY_READ_ONLY", raising=False)
    started = []
    monkeypatch.setattr(
        doc_watch,
        "spawn",
        lambda root, ended=(): started.append((Path(root).resolve(), list(ended)))
        or "reader started",
    )
    return started


def _turn_on(root):
    from codenib.wiki.doc_updates import ProposalStore

    store = ProposalStore(root)
    store.ledger()
    return store


def _waiting(store, title="Push rules"):
    import time
    import uuid

    return store.save(
        {
            "id": uuid.uuid4().hex[:20],
            "status": "needs_review",
            "created": time.time(),
            "thread": {"key": "claude-code:x", "title": title, "source": "claude-code"},
            "edits": [{"path": "CLAUDE.md", "kind": "gotcha", "old": "", "new": "x"}],
        }
    )


def test_a_session_that_ends_starts_a_reader_for_it(capsys, repo, docs):
    end = {
        "session_id": "s1",
        "cwd": str(repo.a),
        "transcript_path": "/home/p/.claude/projects/x/s1.jsonl",
    }
    assert _hook(capsys, "session-end", end) == ""
    assert docs == []  # doc updates are not on in this repository

    _turn_on(repo.main)
    assert _hook(capsys, "session-end", end) == ""
    # The ledger is the main checkout's, whichever worktree the session ran in.
    assert docs == [(repo.main.resolve(), ["claude-code:s1"])]
    _hook(capsys, "stop", {"session_id": "s1", "cwd": str(repo.b)})
    assert docs[-1] == (repo.main.resolve(), [])


def test_session_start_tells_of_doc_updates_waiting_once(capsys, repo, docs):
    store = _turn_on(repo.main)
    waiting = _waiting(store)
    start = {"session_id": "s", "cwd": str(repo.a)}
    assert run_hook("claude", "session-start", json.dumps(start)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["systemMessage"].startswith("CodeNib: 1 doc update from finished work")
    told = out["hookSpecificOutput"]["additionalContext"]
    assert waiting["id"] in told and "1 edit to CLAUDE.md" in told
    assert "Apply or reject only when the person says so" in told
    assert _hook(capsys, "session-start", start) == ""  # told once

    # Codex shows no system message; its agent is told.
    other = _waiting(store, title="Another")
    assert other["id"] in _hook(capsys, "session-start", start, agent="codex")


def test_the_hooks_do_nothing_for_a_doc_readers_own_agent(
    capsys, busy, docs, monkeypatch
):
    from codenib.wiki import doc_watch

    _waiting(_turn_on(busy.main))
    monkeypatch.setenv(doc_watch.READER_ENV, "1")
    start = {"session_id": "s-b", "cwd": str(busy.b)}
    assert run_hook("claude", "session-start", json.dumps(start)) == 0
    assert capsys.readouterr().out == "" and docs == []
    # Nor is the reader's agent marked busy on the board.
    assert run_hook("claude", "stop", json.dumps(start)) == 0
    assert docs == []


def test_a_change_the_app_runs_leaves_doc_updates_to_the_app(
    capsys, repo, docs, monkeypatch
):
    _waiting(_turn_on(repo.main))
    monkeypatch.setenv("CODENIB_MEMORY_READ_ONLY", "1")
    assert _hook(capsys, "session-start", {"session_id": "s", "cwd": str(repo.a)}) == ""
    assert docs == []
