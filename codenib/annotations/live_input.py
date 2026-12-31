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
from typing import IO, Any, Callable, Dict, List, Optional, Set

from .events import beside, workflow_step
from .pictures import user_line

log = logging.getLogger(__name__)

#: How long the agent may take to say whether a message could be taken back.
TAKE_BACK_SECONDS = 3.0
#: How long the agent may take to go on by itself, once what worked beside it
#: is over: it then reads what came of that.
GOES_ON_SECONDS = 10.0


@dataclass
class _Message:
    text: str
    #: What is written for the agent: the words, and context found for them.
    prompt: str
    #: What the person is told about that context.
    given: str = ""
    #: What the log says once it is heard; None: the person said it.
    event: Optional[Dict[str, Any]] = None


def _line(record: Dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False) + "\n"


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
        "step": str(request.get("tool_use_id") or ""),
    }
    path = data.get("file_path") or data.get("notebook_path")
    if request.get("tool_name") == "Workflow":
        step = workflow_step(data)
        event.update(command=step["command"], text=step["text"])
    elif data.get("command"):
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
    """The stdin of a running agent, open for more messages.

    A picture is longer than a pipe holds, and the agent may read the rest of
    it only once what it prints is read. So nothing is written, or closed,
    while holding ``_changed``, which reading what it prints needs.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        #: Held for a whole line; taken before ``_changed``, never after.
        self._writing = threading.Lock()
        self._stdin: Optional[IO[str]] = None
        self._unheard: Dict[str, _Message] = {}
        self._heard: Set[str] = set()
        #: Messages the agent would not give back.
        self._kept: Set[str] = set()
        #: Permissions it waits for: request id -> what it asked.
        self._asks: Dict[str, Dict[str, Any]] = {}
        #: It answered, and goes on only for what is still unheard, or once
        #: the agents that work beside it are done.
        self._idle = False
        self._beside = False
        #: They are, and it is about to go on.
        self._goes_on: Optional[threading.Timer] = None
        #: Called by a talk that ends its run itself.
        self.over: Callable[[], None] = lambda: None

    def open(self, stdin: IO[str], prompt: str) -> None:
        """Start a run with ``prompt``, and what an earlier one left unheard."""

        with self._writing:
            with self._changed:
                self._stdin, self._idle, self._beside = stdin, False, False
                if self._goes_on is not None:
                    self._goes_on.cancel()
                    self._goes_on = None
                unheard = list(self._unheard.items())
            self._put(stdin, user_line(prompt))
            for ident, message in unheard:
                self._put(stdin, user_line(message.prompt, ident))

    def close(self) -> None:
        """No more input: the agent ends once it has answered."""

        with self._changed:
            stdin = self._let_go()
        self._shut(stdin)

    def _let_go(self) -> Optional[IO[str]]:
        """Take no more messages; ``_changed`` is held, so the caller closes
        what this returns afterwards."""

        stdin, self._stdin = self._stdin, None
        self._changed.notify_all()
        return stdin

    def _shut(self, stdin: Optional[IO[str]]) -> None:
        if stdin is None:
            return
        with self._writing:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass

    @staticmethod
    def _put(stdin: IO[str], line: str) -> bool:
        try:
            stdin.write(line)
            stdin.flush()
        except (OSError, ValueError):  # it ended meanwhile
            return False
        return True

    def _write(self, stdin: Optional[IO[str]], line: str) -> bool:
        if stdin is None:
            return False
        with self._writing:
            return self._put(stdin, line)

    def say(
        self,
        ident: str,
        text: str,
        prompt: str = "",
        given: str = "",
        event: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Send a message; False when nobody reads any more. Safe to repeat."""

        message = _Message(text, prompt or text, given, event)
        with self._changed:
            if ident in self._heard or ident in self._unheard:
                return True
            stdin = self._stdin
            if stdin is None:
                return False
            # Before it is written: a run that ends meanwhile stays for it.
            self._unheard[ident] = message
        if self._write(stdin, user_line(message.prompt, ident)):
            return True
        with self._changed:
            if self._stdin is not None and self._stdin is not stdin:
                return True  # the next run was given it as it started
            self._unheard.pop(ident, None)
            return ident in self._heard

    def control(self, **request: Any) -> bool:
        """Change a setting of the running agent, such as its model."""

        ident = f"set-{uuid.uuid4()}"
        with self._changed:
            stdin = self._stdin
        return self._write(
            stdin,
            _line({"type": "control_request", "request_id": ident, "request": request}),
        )

    def answer(self, ident: str, allow: bool, always: bool = False) -> bool:
        """Answer a permission the agent asked for; False when it is not
        waiting for this one (any more). ``always``: for the rest of the run."""

        with self._changed:
            asked = self._asks.pop(ident, None)
            stdin = self._stdin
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
            stdin, _line({"type": "control_response", "response": response})
        )

    def cancel(self) -> bool:
        """Have the agent give up its turn itself; False when it has no way to,
        and is simply told to end."""

        return False

    def take_back(self, ident: str) -> bool:
        """Whether the agent will not hear this message after all."""

        with self._changed:
            if ident not in self._unheard:
                return ident not in self._heard
            stdin = self._stdin
        cancel = {"subtype": "cancel_async_message", "message_uuid": ident}
        asked = self._write(
            stdin,
            _line({"type": "control_request", "request_id": ident, "request": cancel}),
        )
        with self._changed:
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
        unless a message is still unheard, which the agent then takes up, or
        agents of its own still work: they may ask the person for something,
        and it goes on by itself once they are done.
        """

        over = None
        with self._changed:
            events = self._take(record, answer)
            if self._done():
                over = self._let_go()
        self._shut(over)
        return events

    def _done(self) -> bool:
        waits = self._unheard or self._beside or self._goes_on
        return self._idle and not waits

    def _stays(self) -> None:
        """It did not go on after all."""

        over = None
        with self._changed:
            self._goes_on = None
            if self._done():
                over = self._let_go()
        self._shut(over)

    def _take(self, record: Dict[str, Any], answer: str) -> List[Dict[str, Any]]:
        kind = record.get("type")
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
        if kind == "system" and record.get("subtype") == "background_tasks_changed":
            before, self._beside = self._beside, bool(beside(record))
            if self._idle and before and not self._beside:
                self._goes_on = threading.Timer(GOES_ON_SECONDS, self._stays)
                self._goes_on.daemon = True
                self._goes_on.start()
            return []
        if kind == "system" and record.get("subtype") == "init":
            self._idle = False
            if self._goes_on is not None:
                self._goes_on.cancel()
                self._goes_on = None
            return []
        if kind == "user" and record.get("isReplay"):
            self._idle = False
            ident = str(record.get("uuid") or "")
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
        if kind == "control_response":
            response = record.get("response")
            response = response if isinstance(response, dict) else {}
            ident = str(response.get("request_id") or "")
            said = response.get("response")
            if isinstance(said, dict) and said.get("cancelled"):
                self._unheard.pop(ident, None)
            else:
                self._kept.add(ident)
            self._changed.notify_all()
            return []
        if kind == "result":
            self._idle = True
            if self._unheard and answer:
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


def start_talk(cwd: Path | str, talk: Optional[Talk] = None) -> Talk:
    talk = talk or Talk()
    with _TALKS_LOCK:
        _TALKS[_key(cwd)] = talk
    return talk


def end_talk(cwd: Path | str, talk: Talk) -> None:
    talk.close()
    with _TALKS_LOCK:
        if _TALKS.get(_key(cwd)) is talk:
            del _TALKS[_key(cwd)]
