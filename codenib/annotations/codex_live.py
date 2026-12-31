# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Say something to Codex while it works.

``codex exec`` reads its input once. ``codex app-server`` speaks JSON lines on
stdin and stdout instead: it starts or resumes a thread, runs a turn in it, and
``turn/steer`` adds a message to the turn that runs, which the model gets with
its next step. It also prints the words of a reply as they come, and the lines
of each edit.

``CodexTalk`` is one such run: a ``Talk``, so whoever sends messages need not
know which agent reads them. A message that comes as the turn ends starts a
turn of its own in the same run.
"""

from __future__ import annotations

import json
import re
from typing import IO, Any, Dict, List, Optional, Set

from . import pictures
from .events import subagent_event
from .live_input import Talk

#: Its output lines that repeat what a later one has whole.
PIECES = ('{"method":"item/agentMessage/delta"', '{"method":"item/reasoning/')

_SAY = "say:"
#: What the agent is told when the subagents it did not wait for are done.
_THEY_ARE_DONE = (
    "(From CodeNib: the agents you started are done. Take up what they did, "
    "check it, and finish the work.)"
)


def _input(text: str) -> List[Dict[str, Any]]:
    parts: List[Dict[str, Any]] = [{"type": "text", "text": text, "text_elements": []}]
    return parts + [
        {"type": "localImage", "path": str(path)} for path in pictures.named(text)
    ]


def exec_record(kind: str, item: Dict[str, Any]) -> Dict[str, Any]:
    """An item as ``codex exec --json`` prints it, for ``CodexStream``."""

    names = {
        "commandExecution": "command_execution",
        "fileChange": "file_change",
        "agentMessage": "agent_message",
    }
    return {
        "type": kind,
        "item": {
            **item,
            "type": names.get(str(item.get("type")), item.get("type")),
            "aggregated_output": item.get("aggregatedOutput"),
            "exit_code": item.get("exitCode"),
        },
    }


def _patch(change: Dict[str, Any]) -> str:
    """The lines of one edit; a new or deleted file comes as its text."""

    text = str(change.get("diff") or "")
    kind = (change.get("kind") or {}).get("type")
    if text and kind in ("add", "delete") and not text.startswith("@@"):
        sign, lines = ("+" if kind == "add" else "-"), text.splitlines()
        span = f"1,{len(lines)}"
        head = f"@@ -0,0 +{span} @@" if kind == "add" else f"@@ -{span} +0,0 @@"
        return "\n".join([head, *(sign + line for line in lines)])
    return re.sub(r"(?m)^\\ No newline.*\n?", "", text).rstrip("\n")


def _edits(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    events = []
    for change in item.get("changes") or []:
        event = {"kind": "edit", "path": str(change.get("path") or "")}
        lines = _patch(change)
        if event["path"] and item.get("status") == "completed":
            events.append({**event, "diff": lines} if lines else event)
    return events


class CodexTalk(Talk):
    """One run of ``codex app-server`` for one thread."""

    def __init__(
        self,
        thread: Dict[str, Any],
        turn: Dict[str, Any],
        session: str = "",
    ) -> None:
        super().__init__()
        #: What the thread is started or resumed with, and each turn.
        self._thread, self._turn = thread, turn
        self.session = session
        self._prompt = ""
        self._active = ""
        #: Messages Codex was given and has not refused.
        self._handed: Set[str] = set()
        #: Those that began a turn, which cannot be refused as a steer can.
        self._begun: Set[str] = set()
        #: A turn was asked for and has not started yet.
        self._starting = False
        self._words = ""
        #: It answered the first line; a turn began.
        self.met = self.began = False
        self.error = ""
        #: The last message of each turn that ended well, oldest first.
        self.answers: List[str] = []
        self._last = ""
        #: Subagents' threads: id -> the call that started it, the call that
        #: one was made within, and the last thing it said.
        self._subs: Dict[str, List[str]] = {}
        #: Those of them that still work, and whether the agent answered
        #: without waiting for them: the run then goes on until they are done.
        self._at_work: Set[str] = set()
        #: Threads that were done before their start was told.
        self._done: Set[str] = set()
        self._waits = False
        #: The tokens of each thread, and what a resumed one had before.
        self._used: Dict[str, Dict[str, int]] = {}
        self._before: Dict[str, Dict[str, int]] = {}
        self.usage: Dict[str, int] = {}

    # --- What is written ---------------------------------------------------------

    def _ask(self, ident: str, method: str, params: Dict[str, Any]) -> str:
        return json.dumps({"id": ident, "method": method, "params": params}) + "\n"

    def open(self, stdin: IO[str], prompt: str) -> None:
        with self._writing:
            with self._changed:
                self._stdin, self._prompt = stdin, prompt
            client = {"name": "codenib", "title": "CodeNib", "version": "1"}
            self._put(
                stdin,
                self._ask(
                    "init", "initialize", {"clientInfo": client, "capabilities": None}
                ),
            )

    def _steer(self, ident: str) -> str:
        """The line that gives one message to the turn that runs."""

        self._handed.add(ident)
        return self._ask(
            _SAY + ident,
            "turn/steer",
            {
                "threadId": self.session,
                "clientUserMessageId": ident,
                "input": _input(self._unheard[ident].prompt),
                "expectedTurnId": self._active,
            },
        )

    def _begin(self, text: str, ident: Optional[str] = None) -> str:
        params = {"threadId": self.session, "input": _input(text), **self._turn}
        self._starting = True
        if ident:
            self._begun.add(ident)
            self._handed.add(ident)
            params["clientUserMessageId"] = ident
        return self._ask("turn", "turn/start", params)

    def say(
        self,
        ident: str,
        text: str,
        prompt: str = "",
        given: str = "",
        event: Optional[Dict[str, Any]] = None,
    ) -> bool:
        from .live_input import _Message

        with self._changed:
            if ident in self._heard or ident in self._unheard:
                return True
            stdin = self._stdin
            if stdin is None:
                return False
            self._unheard[ident] = _Message(text, prompt or text, given, event)
            # Without a turn to add it to, it is given once there is one.
            line = self._steer(ident) if self._active else ""
            if self._waits and not self._starting:
                line = self._begin(prompt or text, ident)
        if not line or self._write(stdin, line):
            return True
        with self._changed:
            self._unheard.pop(ident, None)
            return ident in self._heard

    def control(self, **request: Any) -> bool:
        return False  # its settings are given with each turn

    def take_back(self, ident: str) -> bool:
        """Codex cannot be asked to give one back; one it has not been given
        can still be kept from it."""

        with self._changed:
            if ident in self._unheard and ident not in self._handed:
                self._unheard.pop(ident)
            return ident not in self._heard and ident not in self._unheard

    # --- What is read ------------------------------------------------------------

    def follow(self, record: Dict[str, Any], answer: str = "") -> List[Dict[str, Any]]:
        lines: List[str] = []
        over = None
        with self._changed:
            events, ends = self._read(record, lines)
            stdin = self._stdin
            if ends:
                over = self._let_go()
        for line in lines:
            self._write(stdin, line)
        self._shut(over)
        return events

    def _read(self, record: Dict[str, Any], out: List[str]) -> Any:
        method, params = record.get("method"), record.get("params")
        params = params if isinstance(params, dict) else {}
        if method is None:
            return self._answered(record, out)
        if "id" in record:
            # Nothing is asked of the person: its sandbox decides.
            refusal = {"code": -32601, "message": "not supported"}
            out.append(json.dumps({"id": record["id"], "error": refusal}) + "\n")
            return [], False
        if method in ("item/started", "item/completed"):
            begun = self._handed_out(method, params)
            if begun:
                return begun, False
        if method == "thread/tokenUsage/updated":
            self._count(params)
        if params.get("threadId", self.session) != self.session:
            return self._subagent(method, params, out), False
        if method == "turn/started":
            self.began, self._starting, self._waits = True, False, False
            self._active = str((params.get("turn") or {}).get("id") or "")
            out += [self._steer(i) for i in self._unheard if i not in self._handed]
        elif method == "item/agentMessage/delta":
            self._words += str(params.get("delta") or "")
            if not self._words.lstrip().startswith("{"):
                return [{"kind": "saying", "text": self._words}], False
        elif method in ("item/started", "item/completed"):
            return self._item(method, params.get("item") or {}), False
        elif method == "error":
            said = str((params.get("error") or {}).get("message") or "")
            if params.get("willRetry") and said:
                return [{"kind": "wait", "text": said}], False
        elif method == "turn/completed":
            return self._ended(params.get("turn") or {}, out)
        return [], False

    # --- Subagents: threads of their own beside this one ---------------------------

    def within(self, params: Dict[str, Any]) -> Optional[str]:
        """The call that started the subagent a notice is about; "" for the
        agent's own, None for a thread it knows nothing of."""

        thread = str(params.get("threadId") or self.session)
        if thread == self.session:
            return ""
        return self._subs[thread][0] if thread in self._subs else None

    def _handed_out(self, method: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The step that starts a subagent, in either of Codex's two ways."""

        item, prompt = params.get("item") or {}, ""
        kind, within = item.get("type"), self.within(params)
        if within is None or method != "item/completed":
            return []
        if kind == "collabAgentToolCall" and item.get("tool") == "spawnAgent":
            threads = item.get("receiverThreadIds") or []
            what = prompt = str(item.get("prompt") or "")
        elif kind == "subAgentActivity" and item.get("kind") == "started":
            threads = [item.get("agentThreadId")]
            what = str(item.get("agentPath") or "").rsplit("/", 1)[-1]
            what = what.replace("_", " ").capitalize()
        else:
            return []
        if not threads or not threads[0] or str(threads[0]) in self._subs:
            return []
        call = str(item.get("id") or threads[0])
        self._subs[str(threads[0])] = [call, within, ""]
        if str(threads[0]) not in self._done:
            self._at_work.add(str(threads[0]))
        step = {**subagent_event(what or "Part of the work", prompt), "call": call}
        return [{**step, "within": within} if within else step]

    def _subagent(
        self, method: str, params: Dict[str, Any], out: List[str]
    ) -> List[Dict[str, Any]]:
        thread = str(params.get("threadId"))
        sub = self._subs.get(thread)
        if sub is None:
            if method == "turn/completed":
                self._done.add(thread)
            return []
        if method == "turn/started":
            self._at_work.add(thread)
        elif method in ("turn/completed", "thread/closed"):
            self._at_work.discard(thread)
            if self._waits and not self._at_work and not self._starting:
                out.append(self._begin(_THEY_ARE_DONE))
        call, within, last = sub
        item = params.get("item") or {}
        if method == "item/completed" and item.get("type") == "agentMessage":
            sub[2] = str(item.get("text") or "")
        elif method == "item/completed" and item.get("type") == "fileChange":
            return [{**edit, "within": call} for edit in _edits(item)]
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            well = turn.get("status") == "completed"
            said = last if well else str((turn.get("error") or {}).get("message") or "")
            ended = {"kind": "out", "call": call, "output": said, "exit": int(not well)}
            return [{**ended, "within": within} if within else ended]
        return []

    def _answered(self, record: Dict[str, Any], out: List[str]) -> Any:
        ident, failed = str(record.get("id") or ""), record.get("error")
        if ident.startswith(_SAY):
            message = ident[len(_SAY) :]
            if failed and message not in self._begun:
                # The turn it was for has ended: another one takes it.
                self._handed.discard(message)
                if not self._active and not self._starting:
                    self._next(out)
            return [], False
        if failed:
            self.error = str(failed.get("message") or "Codex refused to start")
            return [], True
        if ident == "init":
            self.met = True
            out.append(json.dumps({"method": "initialized"}) + "\n")
            resumes = {"threadId": self.session, "excludeTurns": True}
            method = "thread/resume" if self.session else "thread/start"
            params = {**self._thread, **(resumes if self.session else {})}
            out.append(self._ask("thread", method, params))
        elif ident == "thread":
            thread = (record.get("result") or {}).get("thread") or {}
            self.session = str(thread.get("id") or self.session)
            out.append(self._begin(self._prompt))
        return [], False

    def _item(self, method: str, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = item.get("type")
        if kind == "userMessage":
            ident = str(item.get("clientId") or "")
            message = self._unheard.pop(ident, None)
            if message is None:
                return []
            self._heard.add(ident)
            self._changed.notify_all()
            said = {"kind": "you", "text": message.text, "call": ident}
            events = [message.event or said]
            if message.given:
                events.append({"kind": "given", "text": message.given})
            return events
        if method == "item/completed" and kind == "agentMessage":
            self._words, self._last = "", str(item.get("text") or "")
        if method == "item/completed" and kind == "fileChange":
            return _edits(item)
        return []

    def _count(self, params: Dict[str, Any]) -> None:
        """What each thread used, the subagents' included."""

        told, thread = params.get("tokenUsage") or {}, str(params.get("threadId") or "")
        total, last = told.get("total") or {}, told.get("last") or {}
        names = {"input_tokens": "inputTokens", "output_tokens": "outputTokens"}
        if thread not in self._before:  # a resumed thread counts from its start
            self._before[thread] = {
                k: int(total.get(v) or 0) - int(last.get(v) or 0)
                for k, v in names.items()
            }
        before = self._before[thread]
        self._used[thread] = {
            k: int(total.get(v) or 0) - before[k] for k, v in names.items()
        }
        self.usage = {k: sum(u[k] for u in self._used.values()) for k in names}

    def _next(self, out: List[str]) -> bool:
        """Begin a turn with what came as the last one ended."""

        waits = [i for i in self._unheard if i not in self._handed]
        if waits:
            out.append(self._begin(self._unheard[waits[0]].prompt, waits[0]))
        return bool(waits)

    def _ended(self, turn: Dict[str, Any], out: List[str]) -> Any:
        self._active = ""
        if turn.get("status") != "completed":
            told = turn.get("error") or {}
            self.error = str(told.get("message") or "Codex stopped before it was done")
            return [], True
        answer, self._last = self._last, ""
        if answer:
            self.answers.append(answer)
        self._handed -= set(self._unheard)  # one given as it ended is refused
        if self._next(out):
            return ([{"kind": "result", "text": answer}] if answer else []), False
        # Codex keeps its subagents only as long as it runs.
        self._waits = bool(self._at_work)
        return [], not self._waits
