# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A lead agent starts tasks, sends them back, merges them, over real HTTP.

The stand-in for ``claude`` reads its ``--mcp-config`` as Claude Code does,
starts the tool server it names, and calls the tools a scenario lists.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Optional

import pytest
import uvicorn
from fastapi.testclient import TestClient

from codenib.annotations import AnnotationStore, TaskStore
from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"

FAKE_CLAUDE = textwrap.dedent(
    """
    #!PYTHON
    import json, os, re, subprocess, sys, time
    from pathlib import Path
    argv = sys.argv[1:]
    prompt = sys.stdin.read()
    flag = lambda name: argv[argv.index(name) + 1] if name in argv else ""
    session = flag("--resume") or flag("--session-id") or "none"

    def emit(record):
        print(json.dumps({**record, "session_id": session}), flush=True)

    def obey(text):
        # A task's instructions, one a line: WRITE path text | SLEEP seconds
        for line in text.splitlines():
            word, _, rest = line.partition(" ")
            if word == "WRITE":
                path, _, body = rest.partition(" ")
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_text(body + chr(10))
            elif word == "SLEEP":
                time.sleep(float(rest))

    class Tools:
        def __init__(self, config):
            server = json.loads(config)["mcpServers"]["codenib_lead"]
            env = {k: os.path.expandvars(v) for k, v in server["env"].items()}
            self.process = subprocess.Popen(
                [server["command"], *server["args"]], text=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                env={**os.environ, **env})
            self.last = 0
            self.ask("initialize", {"protocolVersion": "2025-06-18"})
            self.names = [t["name"] for t in self.ask("tools/list", {})["tools"]]

        def ask(self, method, params):
            self.last += 1
            self.process.stdin.write(json.dumps(
                {"jsonrpc": "2.0", "id": self.last, "method": method,
                 "params": params}) + chr(10))
            self.process.stdin.flush()
            return json.loads(self.process.stdout.readline())["result"]

        def __call__(self, name, **arguments):
            emit({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t", "name": "mcp__codenib_lead__" + name,
                 "input": arguments}]}})
            result = self.ask("tools/call", {"name": name, "arguments": arguments})
            text = result["content"][0]["text"]
            with open(os.environ["LEAD_LOG"], "a") as log:
                log.write(json.dumps([name, bool(result.get("isError")), text]) + chr(10))
            return text

    emit({"type": "system", "subtype": "init"})
    answer = "Did my part."
    if "--mcp-config" in argv:
        tool = Tools(flag("--mcp-config"))
        ID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
        start = lambda title, text: ID.search(
            tool("start_task", title=title, instructions=text)).group()
        exec(Path(os.environ["LEAD_SCENARIO"]).read_text())
        answer = "Led it."
    elif "while your plan waits" in prompt:
        words = prompt.rpartition("Their message:")[2].lower()
        says = "go ahead" in words and "CODENIB_GO_AHEAD" in prompt
        answer = "CODENIB_GO_AHEAD" if says else "1. The plan, revised."
        emit({"type": "assistant", "message": {"content": [
            {"type": "text", "text": answer}]}})
    else:
        obey(prompt)
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    result = {"type": "result", "subtype": "success", "result": answer,
              "usage": {"input_tokens": 1, "output_tokens": 1}}
    if "--json-schema" in argv:
        result["structured_output"] = {
            "results": [{"annotation": i, "answer": answer} for i in ids]}
    emit(result)
    """
).lstrip()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "maintenance.auto=false", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class Wiki:
    """A local Wiki on a real port, with a repository and the fake agent."""

    def __init__(self, repo: Path, tmp_path: Path, base: str):
        self.repo, self.base = repo, base
        self.scenario, self.log = tmp_path / "scenario.py", tmp_path / "lead.log"
        self.client = TestClient(
            web_app.app, base_url=base, headers={"X-CodeNib-Session": TOKEN}
        )
        self.tasks = TaskStore(repo)
        self.store = AnnotationStore(repo)

    def send(self, scenario: str, seed: Optional[dict] = None, **body) -> str:
        for name, text in (seed or {}).items():
            (self.repo / name).write_text(text + "\n")
            _git(self.repo, "add", name)
            who = ("-c", "user.name=t", "-c", "user.email=t@t")
            _git(self.repo, *who, "commit", "-qm", f"add {name}")
        self.scenario.write_text(textwrap.dedent(scenario))
        note = self.client.post(
            "/api/repos/calc/annotations", json={"kind": "request", "text": "Build it"}
        ).json()
        sent = self.client.post(
            "/api/repos/calc/tasks",
            json={"annotations": [note["id"]], "lead": True, **body},
        )
        assert sent.status_code == 200, sent.text
        return sent.json()["id"]

    def wait(self, *task_ids: str):
        until = time.time() + 60
        while time.time() < until:
            found = [self.tasks.get(i) for i in task_ids]
            if all(t.status not in ("queued", "running") for t in found):
                return found[0]
            time.sleep(0.05)
        raise AssertionError(f"still working: {found}")

    def children(self, lead: str):
        return [t for t in self.tasks.list() if t.parent == lead]

    def said(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def wiki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "shared.txt").write_text("start\n")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    script = tmp_path / "claude"
    script.write_text(FAKE_CLAUDE.replace("PYTHON", sys.executable, 1))
    script.chmod(0o755)
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    monkeypatch.setenv("CODENIB_CLAUDE_EXECUTABLE", str(script))
    monkeypatch.setenv("CODENIB_TASK_WORK_HOOKS", "0")
    monkeypatch.setenv("LEAD_SCENARIO", str(tmp_path / "scenario.py"))
    monkeypatch.setenv("LEAD_LOG", str(tmp_path / "lead.log"))
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (repo, "t/calc"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [],
        ),
    )
    server = uvicorn.Server(
        uvicorn.Config(web_app.app, port=0, log_level="error", lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until = time.time() + 10
    while not server.started and time.time() < until:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("CODENIB_API_BASE", base)
    yield Wiki(repo, tmp_path, base)
    server.should_exit = True
    thread.join(timeout=5)


def test_a_lead_runs_tasks_at_once_and_one_change_is_left_to_review(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        Path("plan.txt").write_text("agreed" + chr(10))
        one = start("First part", "WRITE one.txt 1")
        two = start("Second part", "WRITE two.txt 2")
        while "working" in tool("wait_for_tasks") or "free place" in tool("list_tasks"):
            pass
        tool("read_task", task=one)
        tool("merge_task", task=one)
        tool("merge_task", task=two)
        after = start("On top", "WRITE seen.txt ok")
        tool("wait_for_tasks", tasks=[after])
        tool("merge_task", task=after)
        """
    )
    task = wiki.wait(lead)
    assert task.status == "needs_review", (task.error, wiki.said())
    assert {f["path"] for f in task.diff["files"]} == {
        "plan.txt",
        "one.txt",
        "two.txt",
        "seen.txt",
    }
    assert not any(failed for _, failed, _ in wiki.said())
    read = next(text for name, _, text in wiki.said() if name == "read_task")
    assert "Did my part." in read and "+1" in read

    parts = wiki.children(lead)
    assert [t.status for t in parts] == ["done"] * 3
    assert {t.diff["merged_into"] for t in parts} == {task.branch}
    assert not any(Path(t.worktree).is_dir() for t in parts if t.worktree)
    asked = wiki.store.get(parts[0].inputs[0])
    assert asked.author == "agent" and asked.text.startswith("First part")
    # The last task began from what was merged before it.
    prompt = next(wiki.tasks.run_dir(parts[2].id).glob("prompt*")).read_text()
    assert "A lead agent is working on a larger request" in prompt
    steps = wiki.client.get(f"/api/repos/calc/tasks/{lead}/events").json()["events"]
    assert "Starting “First part”" in [e.get("text") for e in steps]
    # Nothing reached the person's checkout.
    assert _git(wiki.repo, "status", "--porcelain", "--", "*.txt") == ""
    merged = wiki.client.post(
        f"/api/repos/calc/tasks/{lead}/accept", json={"mode": "merge"}
    )
    assert merged.status_code == 200, merged.text
    assert (wiki.repo / "two.txt").read_text() == "2\n"


def test_a_conflict_is_refused_then_fixed_by_the_lead(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE shared.txt one")
        two = start("Two", "WRITE shared.txt two")
        tool("wait_for_tasks", tasks=[one]); tool("wait_for_tasks", tasks=[two])
        tool("merge_task", task=one)
        tool("merge_task", task=two)
        tool("merge_task", task=two, keep_conflicts=True)
        tool("merge_task", task=two)
        Path("shared.txt").write_text("one and two" + chr(10))
        tool("merge_task", task=two)
        """
    )
    task = wiki.wait(lead)
    merges = [(failed, text) for name, failed, text in wiki.said() if "merge" in name]
    assert [failed for failed, _ in merges] == [False, True, False, True, False]
    assert "nothing was changed" in merges[1][1]
    assert "not settled yet: shared.txt" in merges[3][1]
    assert task.status == "needs_review"
    assert (Path(task.worktree) / "shared.txt").read_text() == "one and two\n"
    assert [t.status for t in wiki.children(lead)] == ["done", "done"]


def test_a_merge_left_half_done_is_undone(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE shared.txt one")
        two = start("Two", "WRITE shared.txt two")
        tool("wait_for_tasks", tasks=[one]); tool("wait_for_tasks", tasks=[two])
        tool("merge_task", task=one)
        tool("merge_task", task=two, keep_conflicts=True)
        """
    )
    task = wiki.wait(lead)
    assert (Path(task.worktree) / "shared.txt").read_text() == "one\n"
    # The other one is still there for the person to take.
    assert sorted(t.status for t in wiki.children(lead)) == ["done", "needs_review"]


def _merging(worktree: str) -> bool:
    found = subprocess.run(
        ["git", "-C", worktree, "rev-parse", "-q", "--verify", "MERGE_HEAD"],
        capture_output=True,
    )
    return found.returncode == 0


def test_a_conflict_settled_by_keeping_the_lead_s_side_ends_the_merge(
    wiki: Wiki,
) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE shared.txt one")
        two = start("Two", "WRITE shared.txt two")
        tool("wait_for_tasks", tasks=[one]); tool("wait_for_tasks", tasks=[two])
        tool("merge_task", task=one)
        tool("merge_task", task=two, keep_conflicts=True)
        Path("shared.txt").write_text("one" + chr(10))
        tool("merge_task", task=two)
        three = start("Three", "WRITE three.txt 3")
        tool("wait_for_tasks", tasks=[three])
        tool("merge_task", task=three)
        """
    )
    task = wiki.wait(lead)
    # The files are as they were before the merge, and it has ended all the
    # same: the lead could start and merge another task after it.
    assert not any(failed for _, failed, _ in wiki.said()), wiki.said()
    assert not _merging(task.worktree)
    assert (Path(task.worktree) / "shared.txt").read_text() == "one\n"
    assert (Path(task.worktree) / "three.txt").read_text() == "3\n"
    assert [t.status for t in wiki.children(lead)] == ["done"] * 3


def test_a_merge_waits_while_a_conflict_is_staged_or_has_no_markers(
    wiki: Wiki,
) -> None:
    lead = wiki.send(
        """
        git = lambda *a: subprocess.run(["git", *a], check=True, capture_output=True)
        one = start("One", "WRITE shared.txt one")
        two = start("Two", "WRITE shared.txt two")
        gone = start("Gone", "WRITE other.txt changed")
        tool("wait_for_tasks", tasks=[one]); tool("wait_for_tasks", tasks=[two])
        tool("wait_for_tasks", tasks=[gone])
        tool("merge_task", task=one)
        tool("merge_task", task=two, keep_conflicts=True)
        git("add", "shared.txt")
        tool("merge_task", task=two)
        Path("shared.txt").write_text("both" + chr(10))
        tool("merge_task", task=two)
        os.remove("other.txt")
        tool("merge_task", task=gone, keep_conflicts=True)
        tool("merge_task", task=gone)
        git("add", "other.txt")
        tool("merge_task", task=gone)
        """,
        seed={"other.txt": "start"},
    )
    task = wiki.wait(lead)
    merges = [(failed, text) for name, failed, text in wiki.said() if "merge" in name]
    # Staged with its markers, then fixed; deleted on one side, then kept.
    refused = [failed for failed, _ in merges]
    assert refused == [False, False, True, False, False, True, False], merges
    assert "not settled yet: shared.txt" in merges[2][1]
    assert "not settled yet: other.txt" in merges[5][1]
    assert not _merging(task.worktree)
    assert (Path(task.worktree) / "shared.txt").read_text() == "both\n"
    assert (Path(task.worktree) / "other.txt").read_text() == "changed\n"


def test_a_binary_conflict_waits_for_git_add(tmp_path: Path) -> None:
    from codenib.annotations.lead import conflicted

    repo = tmp_path / "repo"
    repo.mkdir()
    who = ("-c", "user.name=t", "-c", "user.email=t@t")
    _git(repo, "init", "-q", "-b", "main")
    (repo / "blob.bin").write_bytes(b"\0start")
    _git(repo, "add", ".")
    _git(repo, *who, "commit", "-qm", "init")
    _git(repo, "checkout", "-q", "-b", "theirs")
    (repo / "blob.bin").write_bytes(b"\0theirs")
    _git(repo, *who, "commit", "-qam", "theirs")
    _git(repo, "checkout", "-q", "main")
    (repo / "blob.bin").write_bytes(b"\0ours")
    _git(repo, *who, "commit", "-qam", "ours")
    merged = subprocess.run(
        ["git", "-C", str(repo), *who, "merge", "theirs"], capture_output=True
    )
    assert merged.returncode != 0

    assert conflicted(repo) == ["blob.bin"]
    _git(repo, "add", "blob.bin")
    assert conflicted(repo) == []


def test_only_true_lifts_the_check_of_failed_tests(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt 1")
        tool("wait_for_tasks", tasks=[one])
        time.sleep(4)
        """
    )
    until = time.time() + 30
    while time.time() < until:
        parts = wiki.children(lead)
        if parts and parts[0].status == "needs_review":
            break
        time.sleep(0.05)
    one = wiki.children(lead)[0].id
    wiki.tasks.update(one, checks={"status": "failed", "summary": "1 failed"})
    plain = TestClient(web_app.app, base_url=wiki.base)

    def merge(**arguments):
        return plain.post(
            f"/api/repos/calc/tasks/{lead}/lead",
            json={"tool": "merge_task", "arguments": {"task": one, **arguments}},
            headers={"X-CodeNib-Lead": routes._lead_key("calc", lead)},
        )

    for said in ({}, {"despite_failed_tests": "false"}, {"despite_failed_tests": 1}):
        refused = merge(**said)
        assert refused.status_code == 409, said
        assert "its tests did not pass" in refused.json()["detail"]
    assert merge(despite_failed_tests=True).status_code == 200
    wiki.wait(lead)
    assert wiki.tasks.get(one).status == "done"


def test_a_lead_leaves_a_task_whose_hunks_the_person_is_deciding(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt 1")
        tool("wait_for_tasks", tasks=[one])
        time.sleep(4)
        """
    )
    until = time.time() + 30
    while time.time() < until:
        parts = wiki.children(lead)
        if parts and parts[0].status == "needs_review":
            break
        time.sleep(0.05)
    one = wiki.children(lead)[0]
    wiki.tasks.update(one.id, diff={**one.diff, "rejected": ["a-hunk"]})
    plain = TestClient(web_app.app, base_url=wiki.base)

    def call(tool, **arguments):
        return plain.post(
            f"/api/repos/calc/tasks/{lead}/lead",
            json={"tool": tool, "arguments": {"task": one.id, **arguments}},
            headers={"X-CodeNib-Lead": routes._lead_key("calc", lead)},
        )

    # Another turn of its agent would make the diff anew and lose the choice.
    told = call("message_task", text="Explain it")
    assert told.status_code == 409 and "hunk by hunk" in told.json()["detail"]
    assert call("merge_task").status_code == 409
    wiki.wait(lead)
    assert wiki.tasks.get(one.id).diff["rejected"] == ["a-hunk"]


def test_a_message_with_an_unusual_line_break_stays_one_record(tmp_path: Path) -> None:
    from codenib.annotations.events import EventLog

    # The limit on a lead's messages counts these records.
    log = EventLog(tmp_path / "events.jsonl")
    log.append("lead", text="first\u2028second")
    log.append("you", text="one\u0085two")
    assert [r["kind"] for r in log._records()] == ["lead", "you"]


def test_a_message_that_waited_and_was_stopped_leaves_the_task_as_it_was(
    wiki: Wiki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_PARALLEL", "1")
    lead = wiki.send(
        """
        asked = start("Asked", "Which file is it?")
        tool("wait_for_tasks", tasks=[asked])
        busy = start("Busy", "SLEEP 30")
        tool("message_task", task=asked, text="And why?")
        tool("stop_task", task=asked)
        tool("stop_task", task=busy)
        """
    )
    wiki.wait(lead)
    asked, busy = wiki.children(lead)
    wiki.wait(busy.id)
    said = {name: text for name, _, text in wiki.said()}
    assert "waits for a free place" in said["message_task"]
    # It had answered: stopping the message that waited takes nothing back.
    assert (asked.status, asked.error) == ("done", "")
    assert wiki.store.get(asked.inputs[0]).status != "failed"


def test_a_task_is_sent_back_with_a_message_a_few_times(
    wiki: Wiki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_LEAD_MAX_MESSAGES", "1")
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt wrong")
        tool("wait_for_tasks", tasks=[one])
        tool("message_task", task=one, text="Please fix it:\\nWRITE one.txt right")
        tool("wait_for_tasks", tasks=[one])
        tool("message_task", task=one, text="Once more")
        tool("merge_task", task=one)
        """
    )
    task = wiki.wait(lead)
    assert (Path(task.worktree) / "one.txt").read_text() == "right\n"
    refused = [text for _, failed, text in wiki.said() if failed]
    assert len(refused) == 1 and "has had 1 messages" in refused[0]
    # Its agent is told who sent the message: the lead, not the person.
    one = wiki.children(lead)[0]
    prompts = [p.read_text() for p in wiki.tasks.run_dir(one.id).glob("prompt*")]
    sent = [p for p in prompts if "Please fix it" in p]
    assert sent and all("The lead agent that gave you this part" in p for p in sent)
    assert not any("The person you are working for sent" in p for p in sent)


def test_a_message_to_a_finished_lead_lets_it_start_tasks_again(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt 1")
        tool("wait_for_tasks", tasks=[one])
        tool("merge_task", task=one)
        """
    )
    assert wiki.wait(lead).status == "needs_review"
    wiki.scenario.write_text(
        textwrap.dedent(
            """
        two = start("Two", "WRITE two.txt 2")
        tool("wait_for_tasks", tasks=[two])
        tool("merge_task", task=two)
        """
        )
    )
    sent = wiki.client.post(
        f"/api/repos/calc/tasks/{lead}/messages", json={"text": "And the second part"}
    )
    assert sent.status_code == 200, sent.text
    task = wiki.wait(lead)
    assert {f["path"] for f in task.diff["files"]} == {"one.txt", "two.txt"}
    assert [t.status for t in wiki.children(lead)] == ["done", "done"]


def test_leads_do_not_take_their_tasks_places(
    wiki: Wiki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_PARALLEL", "1")
    monkeypatch.setenv("CODENIB_LEAD_MAX_TASKS", "2")
    lead = wiki.send(
        """
        ids = [start(n, "SLEEP 0.3\\nWRITE " + n + ".txt x") for n in "ab"]
        tool("start_task", title="c", instructions="too many")
        for i in ids:
            tool("wait_for_tasks", tasks=[i])
            tool("merge_task", task=i)
        """
    )
    task = wiki.wait(lead)
    assert {f["path"] for f in task.diff["files"]} == {"a.txt", "b.txt"}
    said = wiki.said()
    assert "waits for a free place" in said[1][2]
    assert said[2][1] and "the most one lead may" in said[2][2]


#: An agent on the Agent Client Protocol: writes the files its prompt names.
FAKE_ACP = textwrap.dedent(
    """
    #!PYTHON
    import json, sys
    from pathlib import Path

    def send(**message):
        print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

    for line in sys.stdin:
        message = json.loads(line)
        result = {"agentInfo": {"name": "Fake", "version": "2.5.1"}}
        if message["method"] in ("session/new", "session/resume"):
            result = {"sessionId": "s1"}
        elif message["method"] == "session/prompt":
            text = message["params"]["prompt"][0]["text"]
            wrote = []
            for step in text.splitlines():
                if step.startswith("WRITE "):
                    _, path, body = step.split(" ", 2)
                    Path(path).write_text(body + chr(10))
                    wrote.append(path)
            said = "Wrote " + ", ".join(wrote) + " by another hand."
            send(method="session/update", params={"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": said}}})
            result = {"stopReason": "end_turn"}
        send(id=message["id"], result=result)
    """
).lstrip()


def test_a_lead_gives_work_to_opencode(
    wiki: Wiki, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "opencode"
    script.write_text(FAKE_ACP.replace("PYTHON", sys.executable, 1))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    lead = wiki.send(
        """
        give = lambda agent: tool("start_task", title="Part", agent=agent,
                                  instructions="WRITE one.txt 1", model="lab/small")
        give("antigravity")
        part = ID.search(give("opencode")).group()
        tool("wait_for_tasks")
        tool("read_task", task=part)
        tool("message_task", task=part, text="WRITE two.txt 2")
        tool("wait_for_tasks")
        tool("merge_task", task=part)
        """
    )
    task = wiki.wait(lead)
    said = wiki.said()
    assert task.status == "needs_review", (task.error, said)
    assert said[0][1] and "Antigravity is not installed here" in said[0][2]
    assert not any(failed for _, failed, _ in said[1:]), said
    assert "Wrote one.txt by another hand." in said[3][2]
    assert {f["path"] for f in task.diff["files"]} == {"one.txt", "two.txt"}
    (part,) = wiki.children(lead)
    assert (part.agent, part.model, part.attempts) == ("opencode", "lab/small", 1)


def test_only_a_lead_uses_opencode(wiki: Wiki) -> None:
    note = wiki.client.post(
        "/api/repos/calc/annotations", json={"kind": "request", "text": "Build it"}
    ).json()
    sent = wiki.client.post(
        "/api/repos/calc/tasks",
        json={"annotations": [note["id"]], "agent": "opencode"},
    )
    assert sent.status_code == 400


def _until(ready) -> None:
    until = time.time() + 20
    while not ready():
        assert time.time() < until, "nothing happened"
        time.sleep(0.05)


def _wrote(wiki: Wiki, lead: str, count: int, name: str) -> bool:
    """Whether the lead has ``count`` tasks and the first one wrote ``name``."""

    parts = wiki.children(lead)
    folder = parts[0].worktree if len(parts) == count else ""
    return bool(folder) and (Path(folder) / name).exists()


def test_stop_all_stops_a_lead_and_its_tasks(
    wiki: Wiki, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_PARALLEL", "1")
    lead = wiki.send(
        """
        start("Slow", "WRITE slow.txt x\\nSLEEP 60")
        start("Waits", "WRITE waits.txt x")
        tool("wait_for_tasks")
        """
    )
    _until(lambda: _wrote(wiki, lead, 2, "slow.txt"))
    url = f"/api/repos/calc/tasks/{lead}/stop?everything=true"
    assert wiki.client.post(url).json() == {"stopped": True}
    ids = [t.id for t in wiki.children(lead)]
    assert wiki.wait(lead, *ids).error == "stopped by you"
    slow, waits = (wiki.tasks.get(i) for i in ids)
    assert slow.status == "needs_review" and slow.error == "stopped by you"
    assert waits.status == "failed" and waits.error == "stopped by you"
    _until(lambda: not routes._running)
    assert not routes._busy and not routes._waiting
    assert wiki.client.post(url).json() == {"stopped": False}


def test_a_stopped_lead_s_tasks_go_on_and_it_can_take_them_up_again(
    wiki: Wiki,
) -> None:
    lead = wiki.send(
        """
        start("Slow", "WRITE slow.txt x\\nSLEEP 2")
        tool("wait_for_tasks")
        """
    )
    _until(lambda: _wrote(wiki, lead, 1, "slow.txt"))
    stop = f"/api/repos/calc/tasks/{lead}/stop"
    assert wiki.client.post(stop).json() == {"stopped": True}
    task = wiki.wait(lead)
    (slow,) = wiki.children(lead)
    assert task.error == "stopped by you" and slow.status == "running"
    # It changed nothing itself, yet its tasks still merge into its worktree.
    assert Path(task.worktree).is_dir()
    assert wiki.wait(slow.id).status == "needs_review"
    assert not wiki.tasks.get(slow.id).error

    wiki.scenario.write_text(f"""tool("merge_task", task={slow.id!r})""")
    sent = wiki.client.post(
        f"/api/repos/calc/tasks/{lead}/messages", json={"text": "Go on"}
    )
    assert sent.status_code == 200, sent.text
    task = wiki.wait(lead)
    assert [f["path"] for f in task.diff["files"]] == ["slow.txt"]
    assert wiki.tasks.get(slow.id).diff["merged_into"] == task.branch


def test_stop_all_reaches_the_tasks_of_a_lead_that_was_stopped(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        start("Slow", "WRITE slow.txt x\\nSLEEP 60")
        tool("wait_for_tasks")
        """
    )
    _until(lambda: _wrote(wiki, lead, 1, "slow.txt"))
    stop = f"/api/repos/calc/tasks/{lead}/stop"
    wiki.client.post(stop)
    wiki.wait(lead)
    (slow,) = wiki.children(lead)
    assert slow.status == "running"
    assert wiki.client.post(stop).json() == {"stopped": False}
    assert wiki.tasks.get(slow.id).status == "running"
    sent = wiki.client.post(stop, params={"everything": True})
    assert sent.json() == {"stopped": True}
    assert wiki.wait(slow.id).error == "stopped by you"


def test_a_lead_s_key_opens_only_its_own_tools(wiki: Wiki) -> None:
    other = wiki.send("""tool("list_tasks")""")
    wiki.wait(other)
    lead = wiki.send(
        """
        start("Mine", "SLEEP 1")
        tool("wait_for_tasks")
        """
    )
    until = time.time() + 20
    while not wiki.children(lead) and time.time() < until:
        time.sleep(0.05)
    mine = wiki.children(lead)[0].id
    url = f"/api/repos/calc/tasks/{lead}/lead"
    key = {"X-CodeNib-Lead": routes._lead_key("calc", lead)}
    plain = TestClient(web_app.app, base_url=wiki.base)

    def call(headers, tool="list_tasks", path=url, **arguments):
        return plain.post(
            path, json={"tool": tool, "arguments": arguments}, headers=headers
        )

    assert call(key).status_code == 200
    assert call({}).status_code == 403
    assert call({"X-CodeNib-Lead": routes._lead_key("calc", other)}).status_code == 403
    # Not the session's own routes, and not another task of the repository.
    assert plain.get("/api/repos/calc/annotations", headers=key).status_code == 403
    assert "you started no task" in call(key, "stop_task", task=other).json()["detail"]
    # A task it started cannot lead in turn.
    theirs = {"X-CodeNib-Lead": routes._lead_key("calc", mine)}
    refused = call(theirs, path=url.replace(lead, mine))
    assert refused.status_code == 409 and "does not lead" in refused.json()["detail"]
    wiki.wait(lead, mine)
    assert "not running" in call(key).json()["detail"]


def test_an_agent_is_not_given_the_session_s_own_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.annotations.agents import agent_env

    # With it, a lead or any task could call every route as the person does.
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    assert routes.TOKEN_ENV not in agent_env()


def test_a_fork_the_person_made_is_not_the_lead_s(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt 1")
        tool("wait_for_tasks", tasks=[one])
        tool("merge_task", task=one)
        """
    )
    wiki.wait(lead)
    note = wiki.client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "WRITE mine.txt 1"},
    ).json()
    fork = wiki.client.post(
        "/api/repos/calc/tasks", json={"annotations": [note["id"]], "parent": lead}
    ).json()["id"]
    wiki.wait(fork)
    prompt = next(wiki.tasks.run_dir(fork).glob("prompt*")).read_text()
    assert "lead agent" not in prompt
    wiki.scenario.write_text(
        """tool("list_tasks"); tool("stop_task", task=%r)""" % fork
    )
    wiki.client.post(
        f"/api/repos/calc/tasks/{lead}/messages", json={"text": "What is left?"}
    )
    wiki.wait(lead)
    listed, stopped = wiki.said()[-2:]
    assert "One" in listed[2] and fork not in listed[2]
    assert stopped[1] and "you started no task" in stopped[2]
    # The app is told which of the lead's forks its agent asked for.
    shown = wiki.client.get("/api/repos/calc/annotations").json()["tasks"]
    by_lead = {t["id"]: t.get("by_lead", False) for t in shown if t["parent"] == lead}
    assert by_lead.pop(fork) is False and list(by_lead.values()) == [True]


def test_only_claude_code_leads(wiki: Wiki) -> None:
    note = wiki.client.post(
        "/api/repos/calc/annotations", json={"kind": "request", "text": "Build it"}
    ).json()
    sent = wiki.client.post(
        "/api/repos/calc/tasks",
        json={"annotations": [note["id"]], "lead": True, "agent": "codex"},
    )
    assert sent.status_code == 422 and "Only Claude Code" in sent.json()["detail"]


def test_a_lead_that_plans_first_starts_tasks_once_told_to(wiki: Wiki) -> None:
    lead = wiki.send(
        """
        one = start("One", "WRITE one.txt 1")
        tool("wait_for_tasks")
        tool("merge_task", task=one)
        """,
        mode="plan",
    )
    planned = wiki.wait(lead)
    # The planning turn had no way to start one, and the route refuses it too.
    assert (planned.status, planned.mode, planned.lead) == ("done", "plan", True)
    assert not wiki.children(lead) and not wiki.log.exists()

    sent = wiki.client.post(
        f"/api/repos/calc/tasks/{lead}/messages", json={"text": "Go ahead"}
    )
    assert sent.status_code == 200, sent.text
    task = wiki.wait(lead)
    assert task.status == "needs_review", task.error
    assert {f["path"] for f in task.diff["files"]} == {"one.txt"}


def _events(wiki: Wiki, task_id: str):
    said = wiki.client.get(f"/api/repos/calc/tasks/{task_id}/events").json()
    return [(e["kind"], e.get("text", "")) for e in said["events"]]


def _message(wiki: Wiki, task_id: str, text: str, **body):
    sent = wiki.client.post(
        f"/api/repos/calc/tasks/{task_id}/messages", json={"text": text, **body}
    )
    assert sent.status_code == 200, sent.text
    return wiki.wait(task_id)


def test_a_plan_is_revised_until_its_agent_is_told_to_start(wiki: Wiki) -> None:
    lead = wiki.send('start("One", "WRITE one.txt 1")', mode="plan")
    wiki.wait(lead)

    for _ in range(2):  # no number of messages is a go-ahead by itself
        task = _message(wiki, lead, "Do step 2 another way")
        assert (task.status, task.approved, task.diff) == ("done", False, {})
        assert task.planning and Path(task.worktree).is_dir()
    assert not wiki.children(lead) and not wiki.log.exists()
    assert ("result", "1. The plan, revised.") in _events(wiki, lead)

    task = _message(wiki, lead, "Go ahead")
    wiki.wait(*(t.id for t in wiki.children(lead)))
    assert task.approved and len(wiki.children(lead)) == 1
    # The word that says so is for CodeNib, not for the person.
    assert not any("CODENIB_GO_AHEAD" in text for _, text in _events(wiki, lead))


def test_the_button_starts_a_plan_without_asking_its_agent(wiki: Wiki) -> None:
    lead = wiki.send('start("One", "WRITE one.txt 1")', mode="plan")
    wiki.wait(lead)

    # Words the fake agent would not take as a go-ahead.
    task = _message(wiki, lead, "Carry it out", go=True)
    wiki.wait(*(t.id for t in wiki.children(lead)))

    assert task.approved and len(wiki.children(lead)) == 1


def test_a_restart_does_not_tell_a_planning_agent_to_start() -> None:
    from codenib.annotations.prompt import GO_AHEAD, planning_prompt, says_go

    assert GO_AHEAD in planning_prompt("Carry on")
    assert GO_AHEAD not in planning_prompt(routes.RESUME_MESSAGE, may_go=False)
    assert says_go(GO_AHEAD) and says_go(f"You said yes.\n\n`{GO_AHEAD}`")
    assert not says_go(f"I would reply {GO_AHEAD} once you agree.")
    assert not says_go("")


def test_a_lead_cannot_start_tasks_while_it_plans(wiki: Wiki) -> None:
    from codenib.annotations.lead import LeadDesk
    from codenib.annotations.model import AnnotationError

    note = wiki.store.create(kind="request", text="Build it")
    task = wiki.tasks.create([note.id], "change", mode="plan", lead=True)
    wiki.tasks.update(task.id, status="running")
    never = lambda *_: pytest.fail("ran")  # noqa: E731
    desk = LeadDesk(wiki.repo, task.id, never, never, never)

    with pytest.raises(AnnotationError, match="plan first"):
        desk.call("start_task", {"title": "One", "instructions": "WRITE one.txt 1"})


def test_a_task_saved_while_leading_was_a_mode_still_leads(wiki: Wiki) -> None:
    from codenib.annotations.tasks import Task

    task = wiki.tasks.create(["x"], "change")
    old = {**task.to_json(), "mode": "lead"}
    del old["lead"]

    read = Task.from_json(old)

    assert (read.mode, read.lead) == ("", True)


def test_a_plan_carried_out_before_go_aheads_were_kept_is_not_one_again() -> None:
    from codenib.annotations.tasks import Task

    old = Task(id="0" * 26, inputs=["x"], kind="change", mode="plan").to_json()
    del old["approved"]

    assert Task.from_json(old).planning
    assert not Task.from_json({**old, "diff": {"files": [{"path": "a"}]}}).planning
