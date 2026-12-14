# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The tools of a lead agent, as a small MCP server on stdin and stdout.

Claude Code starts this file by its path with ``python -I`` for a task in
lead mode. It imports only the standard library: the Mac app ships without
the ``mcp`` package, and the folder it starts in is the lead's worktree,
whose own modules must not be picked up. Each call is passed to the local
Wiki (``CODENIB_LEAD_URL``), which holds the tasks; see ``lead.py``.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

NAME = "codenib_lead"
#: The longest one ``wait_for_tasks`` call may wait, in seconds.
MAX_WAIT = 1800
DEFAULT_WAIT = 900
POLL_SECONDS = 2.0

_TASK = {"type": "string", "description": "The task's 26-character id"}

TOOLS = [
    {
        "name": "start_task",
        "description": (
            "Give one part of the work to another agent. It starts in a git "
            "worktree of its own, from your worktree as it is when it starts, "
            "and you get its id at once. It sees the repository, the first "
            "lines of the request you were given and what you write here, not "
            "your conversation: name the files, what to do, what not to "
            "touch, and how to tell that it is done. Tasks over the limit "
            "wait for a free place."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "What it does, in a few words",
                },
                "instructions": {
                    "type": "string",
                    "description": "Everything the agent needs to know",
                },
                "agent": {
                    "type": "string",
                    "enum": ["claude-code", "codex", "opencode", "antigravity"],
                    "description": (
                        "Who does it; your own kind when left out. Use opencode "
                        "or antigravity (Google's agy) only when the person "
                        "asked for it"
                    ),
                },
                "model": {
                    "type": "string",
                    "description": (
                        "Such as opus, sonnet or haiku, or provider/model for "
                        "opencode; by default yours, or the other agent's own"
                    ),
                },
            },
            "required": ["title", "instructions"],
        },
    },
    {
        "name": "list_tasks",
        "description": "Every task you started: its state, tests and files.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "wait_for_tasks",
        "description": (
            "Wait until one of these tasks ends (all that are working, when "
            "you name none), then list them. Use this instead of sleeping or "
            "asking again and again."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasks": {"type": "array", "items": {"type": "string"}},
                "seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_WAIT,
                    "description": f"The longest to wait; {DEFAULT_WAIT} by default",
                },
            },
        },
    },
    {
        "name": "read_task",
        "description": (
            "What a task's agent answered, how its tests went, and its diff."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"task": _TASK},
            "required": ["task"],
        },
    },
    {
        "name": "message_task",
        "description": (
            "Send a task that ended back to its agent with a message: what is "
            "wrong, or what to do next. It goes on in its own session and "
            "worktree."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"task": _TASK, "text": {"type": "string"}},
            "required": ["task", "text"],
        },
    },
    {
        "name": "merge_task",
        "description": (
            "Merge a finished task's change into your worktree and close the "
            "task. Read it first. On a conflict nothing is changed, unless "
            "keep_conflicts is true: then the conflicts are left in your "
            "files for you to fix, and the same call again completes the "
            "merge. A change whose tests failed is refused unless "
            "despite_failed_tests is true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": _TASK,
                "keep_conflicts": {"type": "boolean"},
                "despite_failed_tests": {"type": "boolean"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "stop_task",
        "description": "Stop a task that is working, or waiting for a place.",
        "inputSchema": {
            "type": "object",
            "properties": {"task": _TASK},
            "required": ["task"],
        },
    },
]


class CallError(Exception):
    pass


def call(tool, arguments):
    """One call to the Wiki; its JSON reply ``{"text", "working"}``."""

    request = urllib.request.Request(
        os.environ["CODENIB_LEAD_URL"],
        data=json.dumps({"tool": tool, "arguments": arguments}).encode(),
        headers={
            "Content-Type": "application/json",
            "X-CodeNib-Lead": os.environ["CODENIB_LEAD_TOKEN"],
        },
    )
    # A proxy set for the internet must not see a call to this machine.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=120) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc).get("detail")
        except ValueError:
            detail = None
        raise CallError(str(detail or f"CodeNib answered {exc.code}")) from exc
    except OSError as exc:
        raise CallError(f"CodeNib does not answer: {exc}") from exc


def wait(arguments, parent=None):
    seconds = min(max(int(arguments.get("seconds") or DEFAULT_WAIT), 1), MAX_WAIT)
    until = time.monotonic() + seconds
    first = call("list_tasks", {})
    working = set(first["working"])
    named = [str(t).strip().upper() for t in arguments.get("tasks") or []]
    waiting = set(named) if named else set(working)
    if not waiting:
        return "None of your tasks is working.\n\n" + first["text"]
    while waiting <= working:
        if time.monotonic() >= until:
            return f"Still working after {seconds} s.\n\n" + first["text"]
        if parent is not None and os.getppid() != parent:
            raise CallError("the agent that waited is gone")
        time.sleep(POLL_SECONDS)
        first = call("list_tasks", {})
        working = set(first["working"])
    return first["text"]


def answer(message, parent=None):
    """The reply to one JSON-RPC message; None for a notification."""

    method, ident = message.get("method"), message.get("id")
    if ident is None:
        return None
    params = message.get("params") or {}
    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion") or "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": NAME, "version": "1"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments") or {}
        try:
            if name == "wait_for_tasks":
                text = wait(arguments, parent)
            else:
                text = call(name, arguments)["text"]
            result = {"content": [{"type": "text", "text": text}]}
        except (CallError, TypeError, ValueError) as exc:
            result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    else:
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "error": {"code": -32601, "message": f"no method {method}"},
        }
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def main():
    parent = os.getppid()
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = answer(message, parent) if isinstance(message, dict) else None
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
