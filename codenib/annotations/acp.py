# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The Agent Client Protocol: one way to talk to many coding agents.

An agent that speaks it runs as ``<cli> acp`` and exchanges JSON-RPC messages,
one a line, on stdin and stdout (https://agentclientprotocol.com, version 1).

``AcpTalk`` is one such run: a ``Talk``, so whoever sends messages need not
know which agent reads them. It opens a session or resumes one, sets it up,
sends the prompt and ends when it is answered. A prompt sent while another
runs joins it: the agent answers the first at once, and goes on for both.

Nothing here knows a particular agent; see ``antigravity``.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import threading
import uuid
from collections import deque
from typing import IO, Any, Callable, Deque, Dict, List, Optional, Sequence, Set, Tuple

from . import pictures
from .doing import _Doing, _step
from .events import command_event, connector_event
from .live_input import Talk, _Message

log = logging.getLogger(__name__)

AUTH_REQUIRED = -32000
_NO_METHOD = -32601

_SAY = "say:"
_TURN = "turn"

#: The first line of a command's output, which says how it ended.
_EXITED = re.compile(
    r"\ACommand exited with code -?\d+\.\s*"
    r"(?:Command output:\n|No output from the command\.\s*)?"
)
_LINES_KEPT = 3
#: More than this may not fit in a pipe, and is written beside the reading.
_PIPE = 16_000


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _paths(call: Dict[str, Any]) -> List[str]:
    places = call.get("locations")
    return [
        str(place["path"])
        for place in (places if isinstance(places, list) else [])
        if isinstance(place, dict) and place.get("path")
    ]


def command_of(call: Dict[str, Any]) -> str:
    """The shell command a call runs; "" for any other call."""

    given = _dict(call.get("rawInput"))
    return str(given.get("command") or given.get("CommandLine") or "")


def server_of(call: Dict[str, Any]) -> str:
    """The MCP server a call goes to; "" for any other call."""

    return str(_dict(call.get("rawInput")).get("ServerName") or "")


def _patch(old: str, new: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(), new.splitlines(), lineterm="", n=_LINES_KEPT
    )
    return "\n".join(list(lines)[2:])  # without the names of the files


def _edits(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The files a call changes, with the lines where it tells them."""

    events: Dict[str, Dict[str, Any]] = {
        path: {"kind": "edit", "path": path} for path in _paths(call)
    }
    content = call.get("content")
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict) or part.get("type") != "diff":
            continue
        path = str(part.get("path") or "")
        lines = _patch(str(part.get("oldText") or ""), str(part.get("newText") or ""))
        if path:
            event = {"kind": "edit", "path": path}
            events[path] = {**event, "diff": lines} if lines else event
    return list(events.values())


def step_of(call: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What a call does, as one event; None while it is not told yet, or when
    it is nothing the person would call a step."""

    kind, title = call.get("kind"), str(call.get("title") or "")
    server = server_of(call)
    if server:
        given = _dict(call.get("rawInput"))
        tool = str(given.get("ToolName") or title)
        return connector_event(server, tool, given.get("Arguments"))
    command = command_of(call)
    if command:
        return command_event(command)
    paths = _paths(call)
    if kind in ("edit", "delete", "move"):
        return {"kind": "edit", "path": paths[0]} if paths else None
    if kind == "read":
        return {"kind": "read", "path": paths[0]} if paths else None
    if kind == "search" and title:
        return {"kind": "read", "text": title}
    if kind in ("think", "switch_mode") or not title:
        return None
    return {"kind": "run", "command": title}


def _output(call: Dict[str, Any]) -> Tuple[str, int]:
    """What a finished call printed, and how it ended."""

    raw = call.get("rawOutput")
    code = raw.get("exit_code") if isinstance(raw, dict) else None
    text = raw.get("output") if isinstance(raw, dict) else raw
    if not isinstance(text, str):
        content = call.get("content")
        text = "\n".join(
            str(_dict(part.get("content")).get("text") or "")
            for part in (content if isinstance(content, list) else [])
            if isinstance(part, dict) and part.get("type") == "content"
        )
    text = _EXITED.sub("", text.replace("\r\n", "\n"), count=1).rstrip()
    failed = call.get("status") == "failed"
    return text, code if isinstance(code, int) else int(failed)


class AcpStream(_Doing):
    """``session/update`` notifications -> events, and what was said last.

    ``tidy`` rewrites the agent's words for the person, ``hidden`` says which
    files are the agent's own business.
    """

    def __init__(
        self,
        *,
        tidy: Callable[[str], str] = str,
        hidden: Callable[[str], bool] = lambda path: False,
    ) -> None:
        super().__init__()
        self.tidy, self.hidden = tidy, hidden
        #: What it said last, as it said it: its answer, once it has ended.
        self.text = ""
        #: How full the session is, and how much it holds.
        self.context = self.window = 0
        self.calls: Dict[str, int] = {}
        self._saying: List[str] = []
        self._known: Dict[str, Dict[str, Any]] = {}
        self._begun: Set[str] = set()

    def flush(self) -> List[Dict[str, Any]]:
        """What the agent said since its last step, as one event."""

        said, self._saying = "".join(self._saying).strip(), []
        if not said:
            return []
        self.text = said
        shown = self.tidy(said).strip()
        return [{"kind": "text", "text": shown}] if shown else []

    def rest(self) -> List[Dict[str, Any]]:
        """The turn is over."""

        self._open.clear()
        self._told = {}
        return [{"kind": "doing", "what": ""}]

    def __call__(self, update: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = _dict(update.get("content"))
            if content.get("type") != "text":
                return []
            self._saying.append(str(content.get("text") or ""))
            words = self.tidy("".join(self._saying).strip()).strip()
            saying = [{"kind": "saying", "text": words}] if words else []
            return saying + self._tell({"what": "writing"})
        if kind == "agent_thought_chunk":
            # What it says before and after a thought are two paragraphs.
            if self._saying and self._saying[-1] != "\n\n":
                self._saying.append("\n\n")
            return self._tell({"what": "thinking"})
        if kind == "usage_update":
            self.context = int(update.get("used") or 0) or self.context
            self.window = int(update.get("size") or 0) or self.window
            for extra in _dict(update.get("_meta")).values():
                spent = _dict(_dict(extra).get("turnUsage")).get("outputTokens")
                self.tokens = int(spent or 0) or self.tokens
            return self._again()
        if kind in ("tool_call", "tool_call_update"):
            return self._call(update)
        return []

    def _call(self, update: Dict[str, Any]) -> List[Dict[str, Any]]:
        ident = str(update.get("toolCallId") or "")
        # An update names only what changed.
        call = self._known.setdefault(ident, {})
        call.update({k: v for k, v in update.items() if v not in (None, "", [], {})})
        step = step_of(call)
        if step is None:
            return self.flush()
        if step["kind"] in ("edit", "read") and self.hidden(str(step.get("path", ""))):
            return self.flush()
        events = self.flush()
        over = call.get("status") in ("completed", "failed")
        new = ident not in self._begun
        self._begun.add(ident)
        if new:
            name = str(call.get("name") or call.get("kind") or "tool")
            self.calls[name] = self.calls.get(name, 0) + 1
        if step["kind"] == "edit":
            # Told once it is made, with its lines; one that failed is not.
            if over and call.get("status") == "completed":
                events += _edits(call)
        elif new:
            told = step["kind"] == "run"
            events.append({**step, "call": ident} if told else step)
        if over and step["kind"] == "run":
            text, code = _output(call)
            events.append({"kind": "out", "call": ident, "output": text, "exit": code})
        if over:
            self._known.pop(ident, None)
            known = self._open.pop(ident, None) is not None
            return events + (self._next() if known else [])
        if ident not in self._open:
            self._open[ident] = _step(step)
            events += self._tell(self._open[ident])
        return events


def ask_event(ident: str, call: Dict[str, Any]) -> Dict[str, Any]:
    """What the agent wants to do, for the person to allow or not."""

    event: Dict[str, Any] = {
        "kind": "ask",
        "call": ident,
        "text": str(call.get("title") or call.get("name") or "a tool"),
    }
    command, edits = command_of(call), _edits(call)
    if server_of(call):
        event["command"] = str((step_of(call) or {}).get("command") or "")
    elif command:
        event["command"] = command
    elif edits and call.get("kind") in ("edit", "delete", "move"):
        event.update({k: v for k, v in edits[0].items() if k != "kind"})
    return event


def _content(text: str) -> List[Dict[str, Any]]:
    """A prompt, with the pictures it names."""

    parts: List[Dict[str, Any]] = [{"type": "text", "text": text}]
    for block in pictures.blocks(text):
        source = block["source"]
        parts.append(
            {"type": "image", "mimeType": source["media_type"], "data": source["data"]}
        )
    return parts


def _tokens(usage: Any) -> Dict[str, int]:
    usage = _dict(usage)
    keys = ("inputTokens", "cachedReadTokens", "cachedWriteTokens")
    read = sum(int(usage.get(key) or 0) for key in keys)
    # Some count what it thought in ``outputTokens``, some beside it.
    wrote = int(usage.get("totalTokens") or 0) - read
    return {
        "input_tokens": read,
        "output_tokens": max(wrote, int(usage.get("outputTokens") or 0)),
    }


class AcpTalk(Talk):
    """One run of ``<cli> acp`` for one session.

    ``settings`` are the session's options by id, set in their order. A call
    that needs leave is put to ``permit``: True, False, or None for the person
    to say. ``servers``: MCP servers, as the protocol names them.
    """

    def __init__(
        self,
        cwd: str,
        stream: AcpStream,
        *,
        session: str = "",
        settings: Optional[Dict[str, str]] = None,
        permit: Callable[[Dict[str, Any]], Optional[bool]] = lambda call: False,
        servers: Sequence[Dict[str, Any]] = (),
    ) -> None:
        super().__init__()
        self.stream = stream
        self.session = session
        self.permit = permit
        self._cwd, self._servers = cwd, list(servers)
        self._wanted = {k: v for k, v in (settings or {}).items() if v}
        self._prompt = ""
        #: Prompts not answered yet, oldest first; the last holds the turn.
        self._running: List[str] = []
        self._handed: Set[str] = set()
        #: Lines to write, in the order the prompts in them are counted in.
        self._lines: Deque[str] = deque()
        #: It may be given prompts: the session is open and set up.
        self._ready = False
        self._cancelled = False
        #: The session's options, as the agent last told them.
        self.options: Dict[str, Any] = {}
        self.version = ""
        self.error, self.code = "", 0
        #: Why the last turn ended, and the calls that were refused.
        self.reason = ""
        self.refused: List[str] = []
        #: The answers before the last one, oldest first.
        self.earlier: List[str] = []
        self.usage: Dict[str, int] = {}

    # --- What is written ---------------------------------------------------------

    def _line(self, **message: Any) -> str:
        return json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n"

    def _ask(self, ident: str, method: str, params: Dict[str, Any]) -> str:
        return self._line(id=ident, method=method, params=params)

    def open(self, stdin: IO[str], prompt: str) -> None:
        from .. import __version__

        hello = {
            "protocolVersion": 1,
            "clientInfo": {"name": "codenib", "version": __version__},
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
        }
        with self._changed:
            self._stdin, self._prompt = stdin, prompt
            self._lines.append(self._ask("init", "initialize", hello))
        self._drain()

    def _drain(self) -> None:
        """Write what waits to be written, one thread at a time. One that
        finds another at it leaves its lines to that and goes on: the agent may
        take the rest of a long line only once what it prints is read."""

        while self._lines and self._writing.acquire(blocking=False):
            try:
                while True:
                    with self._changed:
                        if not self._lines:
                            break
                        line, stdin = self._lines.popleft(), self._stdin
                    if stdin is not None:
                        self._put(stdin, line)
            finally:
                self._writing.release()

    def _give(self, ident: str, text: str) -> str:
        self._running.append(ident)
        params = {"sessionId": self.session, "prompt": _content(text)}
        return self._ask(ident, "session/prompt", params)

    def _hand(self, message: str) -> str:
        self._handed.add(message)
        return self._give(_SAY + message, self._unheard[message].prompt)

    def say(
        self,
        ident: str,
        text: str,
        prompt: str = "",
        given: str = "",
        event: Optional[Dict[str, Any]] = None,
    ) -> bool:
        with self._changed:
            if ident in self._heard or ident in self._unheard:
                return True
            if self._stdin is None:
                return False
            self._unheard[ident] = _Message(text, prompt or text, given, event)
            # Before the session is open, it is given once that is.
            if self._ready:
                self._lines.append(self._hand(ident))
        self._drain()
        return True

    def control(self, **request: Any) -> bool:
        return False  # its settings are given as it starts

    def take_back(self, ident: str) -> bool:
        """The protocol cannot take a prompt back; one that was not given yet
        can still be kept from the agent."""

        with self._changed:
            if ident in self._unheard and ident not in self._handed:
                self._unheard.pop(ident)
            return ident not in self._heard and ident not in self._unheard

    def _outcome(self, asked: Dict[str, Any], allow: Optional[bool]) -> str:
        """Answer a request for leave; None: the turn is given up."""

        wanted = "allow_once" if allow else "reject_once"
        # "Once" only: a standing answer would go into the person's settings.
        options = _dict(asked.get("params")).get("options")
        chosen = next(
            (
                option.get("optionId")
                for option in (options if isinstance(options, list) else [])
                if isinstance(option, dict) and option.get("kind") == wanted
            ),
            None,
        )
        outcome: Dict[str, Any] = {"outcome": "cancelled"}
        if chosen and allow is not None:
            outcome = {"outcome": "selected", "optionId": chosen}
        return self._line(id=asked["id"], result={"outcome": outcome})

    def answer(self, ident: str, allow: bool, always: bool = False) -> bool:
        with self._changed:
            asked = self._asks.pop(ident, None)
            if asked is None or self._stdin is None:
                return False
            call = _dict(_dict(asked.get("params")).get("toolCall"))
            if allow and always:
                self._allow_like(call)
            if not allow:
                self.refused.append(str(call.get("title") or "a step"))
            self._lines.append(self._outcome(asked, allow))
        self._drain()
        return True

    def _allow_like(self, call: Dict[str, Any]) -> None:
        """Do not ask again for the like of ``call`` in this run: any edit
        after an edit, but only the same command after a command."""

        before, like = self.permit, _like(call)
        self.permit = lambda other: _like(other) == like or before(other)

    def cancel(self) -> bool:
        """Have the turn given up, so that the commands it runs end with it:
        they outlive an agent that is only told to end. False without one."""

        with self._changed:
            if not self._running or self._stdin is None:
                return False
            self._cancelled = True
            asked, self._asks = list(self._asks.values()), {}
            gone = {"sessionId": self.session}
            self._lines.append(self._line(method="session/cancel", params=gone))
            self._lines += [self._outcome(each, None) for each in asked]
        self._drain()
        return True

    # --- What is read ------------------------------------------------------------

    def follow(self, record: Dict[str, Any], answer: str = "") -> List[Dict[str, Any]]:
        lines: List[str] = []
        over = None
        with self._changed:
            events, ends = self._read(record, lines)
            self._lines += lines
            if ends:
                over = self._let_go()
        if sum(map(len, lines)) > _PIPE:
            threading.Thread(target=self._drain, daemon=True).start()
        else:
            self._drain()
        self._shut(over)
        if ends:
            self.over()
        return events

    def _read(
        self, record: Dict[str, Any], out: List[str]
    ) -> Tuple[List[Dict[str, Any]], bool]:
        method, params = record.get("method"), _dict(record.get("params"))
        if method is None:
            return self._answered(record, out)
        if "id" in record:
            if method == "session/request_permission":
                return self._leave(record, out), False
            refusal = {"code": _NO_METHOD, "message": f"no method {method}"}
            out.append(self._line(id=record["id"], error=refusal))
            return [], False
        if (
            method == "session/update"
            and self._running
            and params.get("sessionId") == self.session
        ):
            heard = self._hear()
            return heard + self.stream(_dict(params.get("update"))), False
        return [], False

    def _leave(self, record: Dict[str, Any], out: List[str]) -> List[Dict[str, Any]]:
        call = _dict(_dict(record.get("params")).get("toolCall"))
        may = None if self._cancelled else self.permit(call)
        if may is None and not self._cancelled:
            # The agent counts its requests anew in each run.
            ident = f"ask-{uuid.uuid4()}"
            self._asks[ident] = record
            return [ask_event(ident, call)]
        if may is False:
            self.refused.append(str(call.get("title") or "a step"))
        out.append(self._outcome(record, may))
        return []

    def _hear(self) -> List[Dict[str, Any]]:
        """The oldest prompt not answered is the one it works on."""

        first = self._running[0] if self._running else ""
        ident = first[len(_SAY) :] if first.startswith(_SAY) else ""
        message = self._unheard.pop(ident, None)
        if message is None:
            return []
        self._heard.add(ident)
        self._changed.notify_all()
        events = [message.event or {"kind": "you", "text": message.text, "call": ident}]
        if message.given:
            events.append({"kind": "given", "text": message.given})
        return events

    def _answered(
        self, record: Dict[str, Any], out: List[str]
    ) -> Tuple[List[Dict[str, Any]], bool]:
        ident, failed = str(record.get("id") or ""), record.get("error")
        result = _dict(record.get("result"))
        if ident in self._running:
            return self._ended(ident, result, _dict(failed), out)
        if failed:
            return self._fail(_dict(failed))
        if ident == "init":
            self.version = str(_dict(result.get("agentInfo")).get("version") or "")
            place = {"cwd": self._cwd, "mcpServers": self._servers}
            if self.session:
                params = {"sessionId": self.session, **place}
                out.append(self._ask("session", "session/resume", params))
            else:
                out.append(self._ask("session", "session/new", place))
        elif ident in ("session", "set"):
            if ident == "session":
                self.session = str(result.get("sessionId") or self.session)
                if not self.session:
                    return self._fail({"message": "it opened no session"})
            for option in result.get("configOptions") or []:
                if isinstance(option, dict) and option.get("id"):
                    self.options[str(option["id"])] = option.get("currentValue")
            self._set_up(out)
        return [], False

    def _fail(self, error: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
        said = str(error.get("message") or "it answered with an error")
        self.error = said.removeprefix("Internal error: ")
        self.code = int(error.get("code") or 0)
        return self.stream.flush() + self.stream.rest(), True

    def _set_up(self, out: List[str]) -> None:
        """Set the next option that is not as wanted; then the prompt."""

        while self._wanted:
            name = next(iter(self._wanted))
            value = self._wanted.pop(name)
            if self.options.get(name) == value:
                continue
            params = {"sessionId": self.session, "configId": name, "value": value}
            out.append(self._ask("set", "session/set_config_option", params))
            return
        self._ready = True
        out.append(self._give(_TURN, self._prompt))
        out += [self._hand(i) for i in self._unheard if i not in self._handed]

    def _ended(
        self,
        ident: str,
        result: Dict[str, Any],
        failed: Dict[str, Any],
        out: List[str],
    ) -> Tuple[List[Dict[str, Any]], bool]:
        # One given to an agent that did nothing in between was heard too.
        heard = not failed and ident == self._running[0]
        events = self._hear() if heard else []
        self._running.remove(ident)
        if failed and self._running:
            return events, False  # not heard: it is sent again as a follow-up
        if failed:
            told, ends = self._fail(failed)
            return events + told, ends
        self.reason = str(result.get("stopReason") or "")
        for key, count in _tokens(result.get("usage")).items():
            self.usage[key] = self.usage.get(key, 0) + count
        said = self.stream.flush()
        events += said
        if self._cancelled or not self._running:
            return events + self.stream.rest(), True
        # Another prompt runs already: it joined this turn, or follows it.
        if said:
            self.earlier.append(self.stream.text)
            self.stream.text = ""
        return events + self._hear(), False


def _like(call: Dict[str, Any]) -> Tuple[str, str]:
    if server_of(call):
        return "tool", str((step_of(call) or {}).get("command") or "")
    kind = str(call.get("kind") or "")
    if kind in ("edit", "delete", "move"):
        return "edit", ""
    return kind, command_of(call) or str(call.get("title") or "")
