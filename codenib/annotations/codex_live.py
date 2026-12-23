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
from .live_input import Talk

#: Its output lines that repeat what a later one has whole.
PIECES = ('{"method":"item/agentMessage/delta"', '{"method":"item/reasoning/')

_SAY = "say:"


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
        self._before: Optional[Dict[str, int]] = None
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
        if params.get("threadId", self.session) != self.session:
            return [], False  # a subagent's
        if method == "turn/started":
            self.began, self._starting = True, False
            self._active = str((params.get("turn") or {}).get("id") or "")
            out += [self._steer(i) for i in self._unheard if i not in self._handed]
        elif method == "thread/tokenUsage/updated":
            self._count(params.get("tokenUsage") or {})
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
            events = []
            for change in item.get("changes") or []:
                event = {"kind": "edit", "path": str(change.get("path") or "")}
                lines = _patch(change)
                if event["path"] and item.get("status") == "completed":
                    events.append({**event, "diff": lines} if lines else event)
            return events
        return []

    def _count(self, told: Dict[str, Any]) -> None:
        total, last = told.get("total") or {}, told.get("last") or {}
        names = {"input_tokens": "inputTokens", "output_tokens": "outputTokens"}
        if self._before is None:  # a resumed thread counts from its start
            self._before = {
                k: int(total.get(v) or 0) - int(last.get(v) or 0)
                for k, v in names.items()
            }
        self.usage = {
            k: int(total.get(v) or 0) - self._before[k] for k, v in names.items()
        }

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
        if not self._next(out):
            return [], True
        return ([{"kind": "result", "text": answer}] if answer else []), False
