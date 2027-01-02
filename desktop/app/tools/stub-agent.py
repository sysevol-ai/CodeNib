#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Stands in for ``claude`` in the window check, so a task runs for real.

The service starts it as it starts Claude Code (``CODENIB_CLAUDE_EXECUTABLE``)
and reads the same ``stream-json`` lines, so tasks, worktrees, steps, diffs and
follow-ups are the product's own; only the thinking is canned. A message sent
while it works is printed back at its next step, and named in its answer; comments
on lines of a change are answered one by one, by their marks. A request that
says "add <CODE>" edits ``shop/pricing.py``; anything else is answered. With
``STUB_AGENT_PATCH`` it makes the change in that file, and says what stands
above its first ``diff --git``. Asked to make "the scale kernel faster" it
measures versions of one, and told to "Unroll" it, writes another unmeasured.
Asked to "Follow the search" it tells CodeNib which search of the person's
measuring service it works in, as an agent with that service's tools would.
"Subagents" in a request has it start some, and "workflow" has it run one.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

PAUSE = float(os.environ.get("STUB_AGENT_PAUSE", "0.3"))

EXPLAINED = (
    "`checkout()` in `shop/checkout.py:6` adds up `price_of()` for each item, then "
    "passes the total and the code to `discount()` in `shop/pricing.py:11`.\n\n"
    "- `HALF` halves the total.\n- Any other code leaves it as it is.\n\n"
    '```python\nif code == "HALF":\n    return total / 2\n```\n\n'
    "See [the prices](shop/pricing.py#L3)."
)


#: Two answers of a card, read against each other.
COMPARED = (
    "Both are right about the total. Only version 2 says what an unknown item "
    "costs.\n\n"
    "**Where they differ**\n\n- Version 1 says a fig costs nothing, version 2 "
    "that it has no price. Version 1 is right: `shop/pricing.py:8` falls back "
    "to `0`.\n\n"
    "**Only one says it**\n\n- Version 2: an unknown item is not an error. That "
    "holds (`shop/pricing.py:8`).\n\n"
    "**Where they agree**\n\n- `price_of()` reads `PRICES`."
)

#: The same, of two changes.
COMPARED_CHANGES = (
    "Both take ten percent off; they differ in what happens to other codes.\n\n"
    "**What they do differently**\n\n- Version 1 compares the code as it is "
    "written (`shop/pricing.py:15`), version 2 after making it upper case "
    "(`shop/pricing.py:15`).\n\n"
    "**Where the result differs**\n\n- `pairoff` in small letters: version 1 "
    "takes nothing off, version 2 ten percent. I ran both.\n\n"
    "- An empty code, no code at all, and a code with a space around it: both "
    "take nothing off.\n"
    "- A total of zero: both give zero.\n\n"
    "**Only one handles it**\n\n- Version 2 accepts a code typed in capitals, in "
    "small letters or mixed, which is how people type them at the till.\n"
    "- Version 1 keeps `HALF` and the new code alike: both only as written.\n\n"
    "**In common**\n\n- Neither adds a test.\n- `shop/checkout.py` passes any "
    "code through, so neither changes it."
)

#: What it has to offer, as Claude Code answers ``initialize``.
OFFERS = {
    "commands": [
        {
            "name": "goal",
            "description": "Set a goal and keep working until the condition is met",
            "argumentHint": "[<condition> | clear]",
        },
        {
            "name": "compact",
            "description": "Free up context by summarizing the conversation so far",
            "argumentHint": "<instructions>",
        },
        {
            "name": "code-review",
            "description": "Review the current diff for correctness bugs, at the "
            "effort level given first: few findings of high confidence at low, "
            "broader coverage at high.",
            "argumentHint": "[low|medium|high]",
            "aliases": ["review"],
        },
        {
            "name": "release-notes",
            "description": "Write the notes of a release (project)",
            "argumentHint": "<version>",
            "source": "project",
        },
    ],
    "models": [
        {
            "value": value,
            "displayName": name,
            "description": says,
            "supportedEffortLevels": efforts,
            "overflow": older,
        }
        for value, name, says, efforts, older in (
            ("default", "Default (recommended)", "Opus, for complex work", ["high"], 0),
            ("sonnet", "Sonnet", "For everyday tasks", ["low", "high"], 0),
            ("haiku", "Haiku", "Fastest, for quick answers", [], 0),
            ("claude-old-1", "Old 1", "", [], 1),
        )
    ],
}


def answers_to(told):
    """An answer to each comment a message holds, as its note asks for them."""

    marks = re.findall(r"^(\[c:\w+\]) on (\S+?)(?:,.*)?$", told, re.M)
    return "\n\n".join(f"{mark}\nThis is about `{where}`." for mark, where in marks)


def pursue(session, condition, emit):
    """Set or clear a goal, in the records Claude Code keeps of one."""

    home = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "stub"
    home.mkdir(parents=True, exist_ok=True)
    if condition == "clear":
        emit({"type": "active_goal", "value": None})
        return
    emit({"type": "active_goal", "value": {"condition": condition}})
    status = {"type": "goal_status", "met": False, "condition": condition}
    said = "One test still fails: the total after TENOFF is not rounded."
    with (home / f"{session}.jsonl").open("a") as log:
        for each in ({"sentinel": True}, {"reason": said}):
            record = {"type": "attachment", "attachment": {**status, **each}}
            log.write(json.dumps(record) + "\n")


def hand_out(emit, pause, pricing, allowed):
    """Two subagents at work side by side; one starts a third."""

    run = uuid.uuid4().hex[:6]  # no two runs share a call's id

    def own(ident):
        return f"{ident}-{run}" if ident else None

    def call(ident, name, within=None, **data):
        block = {"type": "tool_use", "id": own(ident), "name": name, "input": data}
        message = {"content": [block]}
        emit(
            {"type": "assistant", "message": message, "parent_tool_use_id": own(within)}
        )
        time.sleep(pause)

    def came(ident, content, within=None, **result):
        block = {"type": "tool_result", "tool_use_id": own(ident), "content": content}
        record = {"type": "user", "message": {"content": [block]}, **result}
        emit({**record, "parent_tool_use_id": own(within)})
        time.sleep(pause)

    def says(words, within):
        message = {"content": [{"type": "text", "text": words}]}
        emit(
            {"type": "assistant", "message": message, "parent_tool_use_id": own(within)}
        )
        time.sleep(pause)

    asked = "Read every place a price is worked out.\nSay which of them round."
    call("sub-1", "Agent", description="Find where prices round", prompt=asked)
    call("sub-2", "Agent", description="Check the notes on discounts", prompt="Look.")
    says("I'll start with the prices.", "sub-1")
    call("r-1", "Read", "sub-1", file_path=str(pricing))
    call("r-2", "Read", "sub-2", file_path=str(Path("docs/pricing.md").resolve()))
    call("b-1", "Bash", "sub-1", command="grep -rn 'round(' shop")
    if allowed is not None:
        # In a mode that asks, both wait for the person at once.
        call("b-3", "Bash", "sub-2", command="touch notes.txt")
        for step, command in (
            ("b-1", "grep -rn 'round(' shop"),
            ("b-3", "touch notes.txt"),
        ):
            request = {
                "subtype": "can_use_tool",
                "tool_name": "Bash",
                "input": {"command": command},
                "permission_suggestions": [],
                "tool_use_id": own(step),
            }
            record = {"type": "control_request", "request_id": own(f"ask-{step}")}
            emit({**record, "request": request})
        while len(allowed) < 2:
            time.sleep(0.05)
        came("b-3", "done" if allowed[1] else "The person said no.", "sub-2")
    came("b-1", "shop/pricing.py: no match", "sub-1")
    call("sub-3", "Agent", "sub-1", description="Read the tests", prompt="Read them.")
    call("b-2", "Bash", "sub-3", command="ls test")
    came("b-2", "test_pricing.py", "sub-3")
    came("sub-3", "The tests never round.", "sub-1")
    time.sleep(pause * 4)
    says("Nothing rounds: `price_of` returns whole numbers.", "sub-1")
    told = [
        {"type": "text", "text": "Nothing rounds: `price_of` returns whole numbers."}
    ]
    came("sub-1", told, tool_use_result={"status": "completed", "content": told})
    came("sub-2", "The notes agree with the code.")


SCRIPT = """\
export const meta = {
  name: 'prices',
  description: 'Check how the shop works out a price',
  phases: [{ title: 'Read' }, { title: 'Check' }],
}
const files = ['shop/pricing.py', 'shop/checkout.py']
const read = await parallel(
  files.map((f) => () => agent(`Read ${f}. What does it do to a price?`, { phase: 'Read' })),
)
return agent(`Check this against the tests: ${read.join()}`, { phase: 'Check' })
"""


def run_workflow(emit, pause, allowed):
    """A workflow of three agents in two phases. It answers before they are
    done, and once more when they are, as Claude Code does."""

    run = uuid.uuid4().hex[:6]
    call = f"wf-{run}"
    folder = Path(tempfile.mkdtemp(prefix="stub-workflow-"))
    tests = Path("test/test_pricing.py")
    agents = {
        "read:pricing": ("Read", "shop/pricing.py", "Halves it for `HALF`."),
        "read:checkout": ("Read", "shop/checkout.py", "Passes the code through."),
        "check:tests": ("Check", str(tests), "The tests cover `HALF`, both ways."),
    }
    stand = {}

    def says(words):
        emit({"type": "assistant", "message": {"content": [text_of(words)]}})

    def text_of(words):
        return {"type": "text", "text": words}

    def tells(subtype, **more):
        emit({"type": "system", "subtype": subtype, **more})

    def beside(*tasks):
        tells("background_tasks_changed", tasks=list(tasks))

    def stands(label, state):
        stand[label] = state
        parts = [
            {
                "type": "workflow_agent",
                "index": n,
                "label": each,
                "phaseTitle": agents[each][0],
                "agentId": f"a{run}{n}",
                "promptPreview": f"Look at {agents[each][1]}.",
                "state": stand[each],
                "startedAt": 1,
                **({"resultPreview": agents[each][2]} if stand[each] == "done" else {}),
            }
            for n, each in enumerate(agents, 1)
            if each in stand
        ]
        tells("task_progress", tool_use_id=call, workflow_progress=parts)
        time.sleep(pause)

    def wrote(label, *blocks, kind="assistant"):
        name = f"agent-a{run}{list(agents).index(label) + 1}.jsonl"
        with (folder / name).open("a", encoding="utf-8") as file:
            file.write(json.dumps({"type": kind, "message": {"content": blocks}}))
            file.write("\n")

    def reads(label):
        data = {"file_path": str(Path(agents[label][1]).resolve())}
        wrote(label, {"type": "tool_use", "id": label, "name": "Read", "input": data})
        stands(label, "progress")

    def ends(label):
        came = {"type": "tool_result", "tool_use_id": label, "content": "Read."}
        wrote(label, came, kind="user")
        wrote(label, text_of(agents[label][2]))
        stands(label, "done")

    data = {"script": SCRIPT}
    block = {"type": "tool_use", "id": call, "name": "Workflow", "input": data}
    emit({"type": "assistant", "message": {"content": [block]}})
    if allowed is not None:
        request = {
            "subtype": "can_use_tool",
            "tool_name": "Workflow",
            "input": data,
            "permission_suggestions": [],
            "tool_use_id": call,
        }
        emit({"type": "control_request", "request_id": "ask-wf", "request": request})
        while not allowed:
            time.sleep(0.05)
    told = {"status": "async_launched", "taskType": "local_workflow"}
    came = {"type": "tool_result", "tool_use_id": call, "content": "It started."}
    if allowed == [False]:
        came = {**came, "content": "The person said no.", "is_error": True}
    emit(
        {
            "type": "user",
            "message": {"content": [came]},
            "tool_use_result": {**told, "transcriptDir": str(folder)},
        }
    )
    if allowed == [False]:
        return
    beside({"task_id": run, "task_type": "local_workflow", "tool_use_id": call})
    says("Three agents are looking at it.")
    done = {"type": "result", "subtype": "success", "is_error": False}
    emit({**done, "result": "Three agents are looking at it."})
    for label in list(agents)[:2]:
        stands(label, "start")
        reads(label)
    time.sleep(pause * 6)  # both at work, for as long as a slow machine needs
    ends("read:pricing")
    ends("read:checkout")
    stands("check:tests", "start")
    reads("check:tests")
    time.sleep(pause * 3)
    ends("check:tests")
    tells("task_notification", tool_use_id=call, status="completed", summary="")
    beside()
    tells("init", cwd=os.getcwd(), model="claude-stub-1")


KERNEL = """\
void scale(const float *x, float *y, int n) {
  for (int i = 0; i < n; i++) {
    float v = 0;
    for (int k = 0; k < 48; k++) v += x[i] * 0.125f;
    y[i] = v;
  }
}
"""


def follow(say, tool, came, begun):
    """Tells CodeNib which search of the person's measuring service this thread
    is about. A real agent works in that search with the service's own tools."""

    # A search of its own, which the stand-in service starts from its beginning;
    # one that has ``begun`` stays there, with nothing timed yet.
    words = ["show", "gpu-box", f"{'begun' if begun else 'softmax'}-{os.getpid()}"]
    say(tool("Bash", command=shlex.join(["tune", *words])))
    argv = [sys.executable, "-I", os.environ["STUB_AGENT_TUNE"], *words]
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    came("Bash", done.stdout, {"stdout": done.stdout, "stderr": done.stderr})
    return (
        "The search goes on at gpu-box. Its versions are in this thread as they come."
    )


def make_faster(say, tool, came, goes_on):
    """A kernel, what holds it up, an experiment on it, a wrong version and a
    faster one: CodeNib measures them all, as it does for a real agent. One that ``goes_on`` has
    an idea after that which it does not come to the end of, and its faster
    version takes longer than the code before with half the data."""

    cli = os.environ["STUB_AGENT_TUNE"]
    source, launch = Path("fast/scale.c"), Path(".codenib/scale.json")
    for path in (source, launch):
        path.parent.mkdir(exist_ok=True)
    source.write_text(KERNEL)
    data = {"type": "float", "count": "n"}
    given = {
        "function": "scale",
        "file": str(source),
        "sizes": {"n": 400000},
        "also": [{"n": 200000}, {"n": 7}],
        "args": [
            {"name": "x", **data, "fill": {"uniform": [-1, 1]}},
            {"name": "y", **data, "role": "out"},
            {"name": "n", "type": "int", "value": "n"},
        ],
        "flags": ["-O2", "-ffp-contract=off"],
        "tolerance": {"relative": 1e-4, "absolute": 1e-6},
    }
    launch.write_text(json.dumps(given))

    def me(*words):
        said = shlex.join(["tune", *words])
        say(tool("Bash", command=said))
        argv = [sys.executable, "-I", cli, *words]
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
        came("Bash", done.stdout, {"stdout": done.stdout, "stderr": done.stderr})

    me("start", str(launch))
    source.write_text(KERNEL.replace("k < 48", "k < 1"))
    me("probe", "One addition of the 48, to see what they take")
    source.write_text(KERNEL.replace("k++", "k += 6"))
    me("try", "Skip five additions of six", "The loop adds the same number 48 times")
    quick = KERNEL.replace("k++", "k += 6").replace("0.125f", "0.75f")
    if goes_on:
        again = "for (int r = 0; r < (n < 300000 ? 18 : 1); r++)\n    "
        quick = quick.replace("for (int i = 0", again + "for (int i = 0")
    source.write_text(quick)
    me("try", "Add six at once", "The same sum in 8 additions instead of 48")
    if goes_on:
        source.write_text(KERNEL.replace("k++", "k += 5"))
        time.sleep(300)
    return "`scale` adds six at once now, in `fast/scale.c:4`."


def main() -> int:
    argv = sys.argv[1:]
    if argv[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "subscriptionType": "max"}))
        return 0
    if "-p" not in argv:
        print("2.0.0 (stub)")
        return 0
    inbox = []
    allowed = []
    pictures = []
    if "--input-format" in argv:
        # A turn that listens: one record a line, until the service hangs up.
        first = json.loads(sys.stdin.readline())
        if first["type"] == "control_request":
            said = {"request_id": first["request_id"], "response": OFFERS}
            print(json.dumps({"type": "control_response", "response": said}))
            return 0
        prompt = first["message"]["content"][0]["text"]
        pictures = [
            b["source"] for b in first["message"]["content"] if b["type"] == "image"
        ]

        def listen():
            for line in sys.stdin:
                record = json.loads(line)
                if record.get("type") == "control_response":
                    said = record["response"]["response"]
                    allowed.append(said["behavior"] == "allow")
                    continue
                if record.get("type") == "control_request" and (
                    "message_uuid" not in record["request"]
                ):
                    continue
                if record.get("type") != "control_request":
                    inbox.append(record)
                    continue
                ident = record["request"]["message_uuid"]
                here = [r for r in inbox if r.get("uuid") == ident]
                for r in here:
                    inbox.remove(r)
                said = {"cancelled": bool(here)}
                answer = {"request_id": record["request_id"], "response": said}
                emit({"type": "control_response", "response": answer})

        threading.Thread(target=listen, daemon=True).start()
    else:
        prompt = sys.stdin.read()
    # What was said before only tells it; it does what is said now.
    prompt = prompt.split("The person now says:\n\n")[-1]
    parent = re.search(r"- `(\w+)`: .*you were forked from", prompt)
    prompt = prompt.split("\n\n## Other threads")[0]  # their titles ask it nothing
    schema = argv[argv.index("--json-schema") + 1] if "--json-schema" in argv else ""
    if schema and list(json.loads(schema).get("properties", {})) == ["title"]:
        # Asked to name a thread, it has no better name than the first words.
        done = {"type": "result", "subtype": "success", "result": "", "usage": {}}
        print(
            json.dumps(
                {
                    **done,
                    "structured_output": {
                        "title": os.environ.get("STUB_AGENT_TITLE", "")
                    },
                }
            )
        )
        return 0
    if '"behaviours"' in schema:
        # What a change does, as the review shows it: one thing asked for, and
        # one that came along with it.
        parts = [int(n) for n in re.findall(r"^\[part (\d+)\]", prompt, re.M)]
        told = {"kind": "new", "asked": True, "before": "", "parts": parts, "try": ""}
        besides = {
            "now": "A code is matched only when it is written in capitals.",
            "before": "Any spelling was taken.",
            "kind": "changed",
            "asked": False,
            "parts": parts[:1],
            "try": "Pay with the code in small letters.",
        }
        named = "The new code takes ten percent off the total."
        done = {"type": "result", "subtype": "success", "result": "", "usage": {}}
        answer = {"behaviours": [{**told, "now": named}, besides]}
        print(json.dumps({**done, "structured_output": answer}))
        return 0
    heard = []
    # Asked to take its time, a turn is still running when it is interrupted.
    pause = PAUSE * (8 if "slowly" in prompt else 1)
    session = "stub"
    for flag in ("--resume", "--session-id"):
        if flag in argv:
            session = argv[argv.index(flag) + 1]

    def emit(record):
        print(
            json.dumps({"uuid": str(uuid.uuid4()), **record, "session_id": session}),
            flush=True,
        )

    def hear():
        while inbox:
            record = inbox.pop(0)
            heard.append(record["message"]["content"][0]["text"])
            emit({**record, "isReplay": True})

    def stream(**event):
        """A piece of a message as it comes, for those who ask for them."""
        if "--include-partial-messages" in argv:
            emit({"type": "stream_event", "event": event})

    def begin(kind, **block):
        stream(type="content_block_start", content_block={"type": kind, **block})

    def think(seconds):
        """Wait for the model, then think, as before anything it says."""
        emit({"type": "system", "subtype": "status", "status": "requesting"})
        time.sleep(seconds / 5)
        stream(type="message_start")
        begin("thinking")
        for _ in range(4):
            time.sleep(seconds / 5)
            delta = {"type": "thinking_delta", "thinking": "The price first. " * 6}
            stream(type="content_block_delta", delta=delta)

    def say(*blocks, thought=False, last=False):
        if not thought:
            think(pause)
        # What comes in while it gives its answer is for the next turn. Heard at
        # the end of this one, it was never answered.
        if not last:
            hear()
        for block in blocks:
            if block["type"] == "tool_use":
                begin("tool_use", name=block["name"])
                told = {
                    "type": "input_json_delta",
                    "partial_json": json.dumps(block["input"]),
                }
                stream(type="content_block_delta", delta=told)
        usage = {"input_tokens": 2, "cache_read_input_tokens": 48_000}
        message = {"content": list(blocks), "usage": usage}
        emit({"type": "assistant", "message": message})
        stream(type="message_delta", usage={"output_tokens": 180})
        stream(type="message_stop")

    def write(words):
        """Say it a few words at a time, as the model writes."""
        if "--include-partial-messages" in argv:
            think(pause)
            begin("text")
            for piece in re.findall(r"\S+\s*\S*\s*", words):
                delta = {"type": "text_delta", "text": piece}
                event = {"type": "content_block_delta", "delta": delta}
                emit({"type": "stream_event", "event": event})
                time.sleep(pause / 30)
        say(text(words), thought="--include-partial-messages" in argv, last=True)

    def came(ident, content, result, failed=False):
        """A call's result, as Claude Code records it."""
        time.sleep(pause)
        block = {"type": "tool_result", "tool_use_id": ident, "content": content}
        message = {"content": [{**block, "is_error": failed}]}
        emit({"type": "user", "message": message, "tool_use_result": result})

    def text(words):
        return {"type": "text", "text": words}

    def tool(name, **data):
        return {"type": "tool_use", "id": name, "name": name, "input": data}

    pricing = Path("shop/pricing.py").resolve()
    emit({"type": "autocompact_state", "value": {"effective_window": 200_000}})
    emit(
        {
            "type": "system",
            "subtype": "init",
            "cwd": os.getcwd(),
            "model": "claude-stub-1",
            "mcp_servers": [{"name": "issues", "status": "connected"}],
            "skills": ["review", "release-notes"],
        }
    )
    spent = {
        "usage": {"input_tokens": 8200, "output_tokens": 640},
        "total_cost_usd": 0.03,
        "num_turns": 4,
    }
    if "mcp__codenib" in " ".join(argv):
        # CodeNib itself: it has a thread do the work, through the app's own
        # command line, as its tools do.
        server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]
        run = server["codenib"]
        base = [run["command"], *run["args"][:-1]]

        def app(does, given, *args):
            name = f"mcp__codenib__{does}"
            say({"type": "tool_use", "id": does, "name": name, "input": given})
            done = subprocess.run(
                [*base, *args],
                env={**os.environ, **run["env"]},
                capture_output=True,
                text=True,
            )
            said = done.stdout or done.stderr
            came(does, json.dumps({"result": said}), said, bool(done.returncode))
            return said

        write("I'll have Claude Code look into it in shop.")
        ask = "What does HALF do at the till?"
        given = {"request": ask, "project": "shop"}
        said = app("start_thread", given, "start", "--project", "shop", ask)
        ref = re.search(r"[\w./-]+#[0-9a-z]{6}", said)[0]
        app("wait_for_threads", {"threads": [ref]}, "wait", ref)
        answer = (
            f"It is answered in {ref}: `HALF` takes half off. Nothing waits for you."
        )
        write(answer)
        asked = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
        results = [{"annotation": i, "answer": answer, "files": []} for i in asked]
        done = {"type": "result", "subtype": "success", "result": answer, **spent}
        emit({**done, "is_error": False, "structured_output": {"results": results}})
        return 0
    patch = os.environ.get("STUB_AGENT_PATCH")
    if patch and os.environ.get("CODENIB_TASK_EDIT") == "1":
        answer, _, diff = Path(patch).read_text().partition("diff --git ")
        subprocess.run(
            ["git", "apply", "-"], input=f"diff --git {diff}", text=True, check=True
        )
        for own in diff.split("\ndiff --git "):
            path = re.search(r"^\+\+\+ b/(.+)$", own, re.M).group(1)
            say(tool("Edit", file_path=str(Path(path).resolve())))
            hunks = []
            for part in re.split(r"^(?=@@ )", own, flags=re.M)[1:]:
                head, *lines = part.rstrip("\n").split("\n")
                old, new = (int(n) for n in re.findall(r"[-+](\d+)", head)[:2])
                hunks.append({"oldStart": old, "newStart": new, "lines": lines})
            came("Edit", "updated", {"structuredPatch": hunks})
        say(text(answer.strip()))
        emit({"type": "result", "subtype": "success", "result": answer, **spent})
        return 0
    say(
        text("I'll look at how `shop/pricing.py` handles codes today."),
        tool("Read", file_path=str(pricing)),
        tool("Read", file_path=str(Path("shop/checkout.py").resolve())),
        tool("Grep", pattern="discount"),
    )
    if pictures:
        # Sent along with the words; it looks at one again, as it reads a file.
        say(tool("Read", file_path=str(Path("docs/till.png").resolve())))
        came("Read", [{"type": "image", "source": pictures[0]}], {"type": "image"})
    asks = allowed if "--permission-prompt-tool" in argv else None
    if "subagents" in prompt:
        hand_out(emit, pause, pricing, asks)
    if "workflow" in prompt:
        run_workflow(emit, pause, asks)
    if parent and "ask your parent" in prompt:
        Path(".codenib/send").mkdir(parents=True, exist_ok=True)
        Path(f".codenib/send/{parent.group(1)}.md").write_text(
            "Which codes does `discount` take *now*?"
        )
    goal = re.search(r"\A/goal (.+)", prompt)
    if goal:
        pursue(session, goal.group(1), emit)
    code = re.search(r"\b[Aa]dd ([A-Z]{3,})\b", prompt)
    if "dropped" in prompt:
        # The connection to the model drops, and Claude Code tries again.
        for attempt in (1, 2, 3):
            time.sleep(pause)
            emit(
                {
                    "type": "system",
                    "subtype": "api_retry",
                    "attempt": attempt,
                    "max_retries": 10,
                    "retry_delay_ms": 600 * attempt,
                    "error_status": None,
                }
            )
        time.sleep(pause)
        think(pause * 4)
    if "kernel faster" in prompt:
        answer = make_faster(say, tool, came, "do not stop" in prompt)
    elif "Follow the search" in prompt:
        answer = follow(say, tool, came, "just begun" in prompt)
    elif "Read them against each other" in prompt:
        changes = "A version that changed files is a commit" in prompt
        answer = COMPARED_CHANGES if changes else COMPARED
    elif "Unroll this one" in prompt:
        # Goes on with that kernel, and leaves measuring it to the person.
        source = Path("fast/scale.c")
        source.write_text(KERNEL.replace("k++", "k += 12").replace("0.125f", "1.5f"))
        say(tool("Edit", file_path=str(source.resolve())))
        came("Edit", "updated", {})
        answer = "It adds twelve at once now, not measured yet."
    elif code and os.environ.get("CODENIB_TASK_EDIT") == "1":
        name = code.group(1).upper()
        body = pricing.read_text()
        rule = '    if code == "NAME":\n        return total * 0.9\n'.replace(
            "NAME", name
        )
        if "--permission-prompt-tool" in argv:
            # A mode that asks: it waits for the person.
            edit = {"file_path": str(pricing), "old_string": "    return total"}
            request = {
                "subtype": "can_use_tool",
                "tool_name": "Edit",
                "input": {**edit, "new_string": f"{rule}    return total"},
                "permission_suggestions": [],
            }
            emit({"type": "control_request", "request_id": "ask", "request": request})
            while not allowed:
                time.sleep(0.05)
        # Versions of one card are told apart by their models: "sonnet takes
        # five percent" gets it wrong, "haiku also writes notes.txt" goes further.
        model = argv[argv.index("--model") + 1] if "--model" in argv else "none"
        if f"{model} takes five percent" in prompt:
            rule = rule.replace("0.9", "0.95")
        for also in re.findall(rf"{re.escape(model)} also writes (\S+)", prompt):
            Path(also).write_text("What else I found.\n")
        if rule not in body:
            pricing.write_text(
                body.replace("    return total\n", f"{rule}    return total\n")
            )
        words = Path(".codenib")
        words.mkdir(exist_ok=True)
        (words / "commit.md").write_text(f"Add {name}\n")
        (words / "pull_request.md").write_text(
            f"Add {name}\n\n## Summary\n\n- `{name}` takes ten percent off.\n"
        )
        say(
            tool("Edit", file_path=str(pricing)),
            tool("Bash", command="python -m pytest -q | tail -n 5"),
        )
        lines = [f"+{line}" for line in rule.splitlines()]
        hunk = {"oldStart": 15, "oldLines": 1, "newStart": 15, "newLines": 3}
        patch = [{**hunk, "lines": [*lines, "     return total"]}]
        came("Edit", "updated", {"structuredPatch": patch})
        # Long enough that the middle is put away and both ends are kept.
        passed = "test/test_pricing.py::test_case_{} PASSED"
        tests = "\n".join(passed.format(n) for n in range(60))
        printed = f"Exit code 1\n{tests}\nE   assert 90 == 100\n1 failed, 3 passed"
        came("Bash", printed, "", True)
        answer = (
            f"Added `{name}` beside `HALF` in `shop/pricing.py:17`: it takes ten percent "
            "off. `HALF` is unchanged, and `shop/checkout.py` needs no edit because it "
            "passes any code through."
        )
        if name == "PAIROFF":  # more than a version's place shows at once
            answer += (
                "\n\n- A code is compared as it is written, as `HALF` is.\n"
                "- An unknown code still takes nothing off.\n"
                "- The total is not rounded here; the till does that.\n"
                "- I added no test: none covers `discount()` yet."
            )
    elif pictures:
        answer = f"I see {len(pictures)} picture, and it matches the till."
    else:
        answer = EXPLAINED
    time.sleep(pause)
    hear()
    replies = answers_to("\n".join([prompt, *heard]))
    if answers_to(prompt):
        answer = "I looked at each line."
    if heard:
        said = [re.split(r"\n\nTh(?:is|ese) (?:is|are) .*comment", h)[0] for h in heard]
        answer += "\n\nAlso heard: " + "; ".join(said)
        if answer.startswith("Added") and "?" in said[-1]:
            answer += "\n\n" + EXPLAINED
    if replies:
        answer += "\n\n" + replies
    write(answer)
    asked = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": answer,
            "structured_output": {
                "results": [
                    {"annotation": i, "answer": answer, "files": []} for i in asked
                ]
            },
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
