# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Say something to an agent while it works.

Claude Code run with ``--input-format stream-json`` keeps reading its stdin. A
message written there while it works reaches the model with the next tool
result; one that comes as it ends is answered in a turn of its own. With
``--replay-user-messages`` it prints each message back once the model has it.

A ``Talk`` is one such run. A message has an id, chosen by whoever sends it,
and is *unheard* until it is printed back: only then is it part of the
conversation, and until then it can be taken back. Whoever sent a message
that was still unheard when the run ended sends it again as a follow-up.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Set

log = logging.getLogger(__name__)

#: How long the agent may take to say whether a message could be taken back.
TAKE_BACK_SECONDS = 3.0


@dataclass
class _Message:
    text: str
    #: What is written for the agent: the words, and context found for them.
    prompt: str
    #: What the person is told about that context.
    given: str = ""


def _line(record: Dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False) + "\n"


def _user(text: str, ident: str = "") -> str:
    record: Dict[str, Any] = {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }
    if ident:
        record["uuid"] = ident
    return _line(record)


def ask_event(ident: str, request: Dict[str, Any]) -> Dict[str, Any]:
    """What the agent wants to do, for the person to allow or not: the
    command, or the file and the lines it would change."""

    data = request.get("input")
    data = data if isinstance(data, dict) else {}
    event: Dict[str, Any] = {
        "kind": "ask",
        "call": ident,
        "text": str(
            request.get("display_name") or request.get("tool_name") or "a tool"
        ),
    }
    path = data.get("file_path") or data.get("notebook_path")
    if data.get("command"):
        event["command"] = str(data["command"])
    elif path:
        event["path"] = str(path)
        edits = data.get("edits") if isinstance(data.get("edits"), list) else [data]
        lines: List[str] = []
        for edit in edits:
            if not isinstance(edit, dict):
                continue
            new = edit.get("new_string", edit.get("content", edit.get("new_source")))
            lines += [f"-{x}" for x in str(edit.get("old_string") or "").splitlines()]
            lines += [f"+{x}" for x in str(new or "").splitlines()]
        if lines:
            event["diff"] = "\n".join(["@@ -1 +1 @@", *lines])
    elif data:
        event["command"] = json.dumps(data, ensure_ascii=False)
    return event


class Talk:
    """The stdin of a running agent, open for more messages."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._stdin: Optional[IO[str]] = None
        self._unheard: Dict[str, _Message] = {}
        self._heard: Set[str] = set()
        #: Messages the agent would not give back.
        self._kept: Set[str] = set()
        #: Permissions it waits for: request id -> what it asked.
        self._asks: Dict[str, Dict[str, Any]] = {}
        #: It answered, and goes on only for what is still unheard.
        self._idle = False

    def open(self, stdin: IO[str], prompt: str) -> None:
        """Start a run with ``prompt``, and what an earlier one left unheard."""

        with self._changed:
            self._stdin, self._idle = stdin, False
            self._write(_user(prompt))
            for ident, message in self._unheard.items():
                self._write(_user(message.prompt, ident))

    def close(self) -> None:
        """No more input: the agent ends once it has answered."""

        with self._changed:
            stdin, self._stdin = self._stdin, None
            if stdin is not None:
                try:
                    stdin.close()
                except (OSError, ValueError):
                    pass
            self._changed.notify_all()

    def _write(self, line: str) -> bool:
        if self._stdin is None:
            return False
        try:
            self._stdin.write(line)
            self._stdin.flush()
        except (OSError, ValueError):  # it ended meanwhile
            return False
        return True

    def say(self, ident: str, text: str, prompt: str = "", given: str = "") -> bool:
        """Send a message; False when nobody reads any more. Safe to repeat."""

        with self._changed:
            if ident in self._heard or ident in self._unheard:
                return True
            message = _Message(text, prompt or text, given)
            if not self._write(_user(message.prompt, ident)):
                return False
            self._unheard[ident] = message
            return True

    def control(self, **request: Any) -> bool:
        """Change a setting of the running agent, such as its model."""

        ident = f"set-{uuid.uuid4()}"
        with self._changed:
            return self._write(
                _line(
                    {
                        "type": "control_request",
                        "request_id": ident,
                        "request": request,
                    }
                )
            )

    def answer(self, ident: str, allow: bool, always: bool = False) -> bool:
        """Answer a permission the agent asked for; False when it is not
        waiting for this one (any more). ``always``: for the rest of the run."""

        with self._changed:
            asked = self._asks.pop(ident, None)
            if asked is None:
                return False
            said: Dict[str, Any] = {
                "behavior": "deny",
                "message": "The person said no to this. Do it another way, or "
                "stop and ask them what they want.",
            }
            if allow:
                said = {"behavior": "allow", "updatedInput": asked.get("input") or {}}
                rules = [
                    {**each, "destination": "session"}
                    for each in asked.get("permission_suggestions") or []
                    if isinstance(each, dict)
                ]
                if always and rules:
                    said["updatedPermissions"] = rules
            response = {"subtype": "success", "request_id": ident, "response": said}
            return self._write(
                _line({"type": "control_response", "response": response})
            )

    def take_back(self, ident: str) -> bool:
        """Whether the agent will not hear this message after all."""

        with self._changed:
            if ident not in self._unheard:
                return ident not in self._heard
            asked = self._write(
                _line(
                    {
                        "type": "control_request",
                        "request_id": ident,
                        "request": {
                            "subtype": "cancel_async_message",
                            "message_uuid": ident,
                        },
                    }
                )
            )
            if asked:
                self._changed.wait_for(
                    lambda: ident not in self._unheard
                    or ident in self._kept
                    or self._stdin is None,
                    TAKE_BACK_SECONDS,
                )
                if self._stdin is not None and ident in self._unheard:
                    return False
            self._unheard.pop(ident, None)
            return ident not in self._heard

    def follow(self, record: Dict[str, Any], answer: str = "") -> List[Dict[str, Any]]:
        """Read one record of the agent's; the events that it makes.

        ``answer``: what a ``result`` record answers. The run ends with it
        unless a message is still unheard, which the agent then takes up.
        """

        kind = record.get("type")
        with self._changed:
            if kind == "control_request":
                request = record.get("request")
                ident = str(record.get("request_id") or "")
                if not isinstance(request, dict) or not ident:
                    return []
                if request.get("subtype") != "can_use_tool":
                    return []
                self._asks[ident] = request
                return [ask_event(ident, request)]
            if kind == "control_cancel_request":
                ident = str(record.get("request_id") or "")
                if self._asks.pop(ident, None) is None:
                    return []
                return [{"kind": "asked", "call": ident, "text": "withdrawn"}]
            if kind == "user" and record.get("isReplay"):
                self._idle = False
                ident = str(record.get("uuid") or "")
                message = self._unheard.pop(ident, None)
                if message is None:
                    return []
                self._heard.add(ident)
                self._changed.notify_all()
                events = [{"kind": "you", "text": message.text, "call": ident}]
                if message.given:
                    events.append({"kind": "given", "text": message.given})
                return events
            if kind == "control_response":
                response = record.get("response")
                response = response if isinstance(response, dict) else {}
                ident = str(response.get("request_id") or "")
                said = response.get("response")
                if isinstance(said, dict) and said.get("cancelled"):
                    self._unheard.pop(ident, None)
                    if self._idle and not self._unheard:
                        self.close()
                else:
                    self._kept.add(ident)
                self._changed.notify_all()
                return []
            if kind == "result":
                self._idle = True
                if not self._unheard:
                    self.close()
                elif answer:
                    return [{"kind": "result", "text": answer}]
        return []


_TALKS: Dict[str, Talk] = {}
_TALKS_LOCK = threading.Lock()


def _key(cwd: Path | str) -> str:
    return str(Path(cwd).resolve())


def talk_in(cwd: Path | str) -> Optional[Talk]:
    """The talk with the agent working in ``cwd``, if it can be talked to."""

    with _TALKS_LOCK:
        return _TALKS.get(_key(cwd))


def start_talk(cwd: Path | str) -> Talk:
    talk = Talk()
    with _TALKS_LOCK:
        _TALKS[_key(cwd)] = talk
    return talk


def end_talk(cwd: Path | str, talk: Talk) -> None:
    talk.close()
    with _TALKS_LOCK:
        if _TALKS.get(_key(cwd)) is talk:
            del _TALKS[_key(cwd)]
