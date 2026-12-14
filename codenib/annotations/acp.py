# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Agents that speak the Agent Client Protocol: opencode and Antigravity.

The agent runs as ``<cli> acp`` and exchanges JSON-RPC messages, one a line,
on stdin and stdout (https://agentclientprotocol.com, version 1). One process
serves one turn, as with the other agents: it opens a session, or resumes the
task's, sends the prompt and ends with the turn.

Only a lead agent gives them work (``WORKERS``). They run with the
person's own sign-in and settings, and nobody is there to answer a question,
so what they ask leave for is refused, except an edit inside the worktree.
Neither is confined to the worktree: an edit outside it is refused (but
Antigravity writes to the temporary folder unasked), while a command they run
can write where the person can.
"""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .agents import (
    AGENTS,
    DEFAULT_TIMEOUT_SECONDS,
    NEW_SESSION,
    STOPPED,
    AgentRun,
    _write_prompt,
    agent_env,
    live_run,
    task_shell,
)
from .events import OnEvent, command_event, parse_lines

log = logging.getLogger(__name__)

#: The longest the agent may take to answer anything but the prompt.
START_SECONDS = 60.0
#: How long a stopped agent has to end its commands before it is killed.
CANCEL_SECONDS = 5.0

_AUTH_REQUIRED = -32000
_NO_METHOD = -32601

#: A task's answer is the agent's last words; there is no structured output.
PLAIN_ANSWER = (
    "There is no structured result to fill in here. Your last message is the "
    "answer: write only its Markdown, with no annotation id and no JSON. Name "
    "code as path:line from the repository root, not as a link to a file here."
)
#: Antigravity ends its turn at the first step it is refused.
NO_SHELL = "You cannot run commands in this turn: do not try to."


@dataclass(frozen=True)
class Harness:
    """What differs between the agents that speak the protocol."""

    name: str
    label: str
    executable: str
    #: What the person runs when it is not signed in.
    sign_in: str
    install: str
    #: The session mode a change runs in, with the shell and without it.
    modes: Tuple[str, str] = ("", "")
    #: Environment for a turn that may edit, and may run commands, or not.
    env: Callable[[bool, bool], Dict[str, str]] = lambda edit, shell: {}
    #: The oldest major version that works.
    oldest: int = 0


def _opencode_env(edit: bool, shell: bool) -> Dict[str, str]:
    # A path inside the worktree is matched relative to it, one outside by its
    # full name. These rules go after the person's own, and the last one wins.
    outside = "/*" if edit else "*"
    rules = [{"action": "edit", "resource": outside, "effect": "deny"}]
    if not shell:
        rules.append({"action": "shell", "resource": "*", "effect": "deny"})
    return {"OPENCODE_CONFIG_CONTENT": json.dumps({"permissions": rules})}


HARNESSES: Dict[str, Harness] = {
    "opencode": Harness(
        name="opencode",
        label="opencode",
        executable="opencode",
        sign_in="opencode auth login",
        install="curl -fsSL https://opencode.ai/v2/install | bash",
        env=_opencode_env,
        # Version 1 ends a failed model call as if it had gone well, and its
        # own ``opencode upgrade`` never leaves version 1.
        oldest=2,
    ),
    "antigravity": Harness(
        name="antigravity",
        label="Antigravity",
        executable="agy",
        sign_in="agy login",
        install="brew install --cask antigravity-cli",
        modes=("auto", "accept-edits"),
    ),
}


#: The agents a lead may give a task to.
WORKERS = AGENTS + tuple(HARNESSES)


class AcpError(Exception):
    """The agent answered a request with an error, or not at all."""

    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


class AcpStream:
    """``session/update`` notifications -> events, the answer and the cost."""

    def __init__(self) -> None:
        self.text = ""
        self.cost: Optional[float] = None
        self._saying: List[str] = []
        self._calls: Dict[str, Dict[str, Any]] = {}
        self._shown: set = set()

    def flush(self) -> List[Dict[str, Any]]:
        """What the agent said since its last step, as one event."""

        said, self._saying = "".join(self._saying).strip(), []
        if not said:
            return []
        self.text = said
        return [{"kind": "text", "text": said}]

    def __call__(self, update: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content")
            if isinstance(content, dict) and content.get("type") == "text":
                self._saying.append(str(content.get("text") or ""))
            return []
        if kind == "agent_thought_chunk":
            # What it says before and after a thought are two paragraphs.
            if self._saying and self._saying[-1] != "\n\n":
                self._saying.append("\n\n")
            return []
        if kind == "usage_update":
            cost = update.get("cost")
            if isinstance(cost, dict) and cost.get("currency") == "USD":
                self.cost = float(cost.get("amount") or 0)
            return []
        if kind not in ("tool_call", "tool_call_update"):
            return []
        ident = str(update.get("toolCallId") or "")
        # An update names only what changed.
        call = self._calls.setdefault(ident, {})
        call.update({k: v for k, v in update.items() if v not in (None, "", [], {})})
        events = self.flush()
        if ident not in self._shown:
            step = _step(call)
            if step:
                self._shown.add(ident)
                events += step
        return events


def _paths(call: Dict[str, Any]) -> List[str]:
    places = call.get("locations")
    return [
        str(place["path"])
        for place in (places if isinstance(places, list) else [])
        if isinstance(place, dict) and place.get("path")
    ]


def _step(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The events of one tool call; none while its details are still coming."""

    kind, given = call.get("kind"), call.get("rawInput")
    if kind == "execute":
        given = given if isinstance(given, dict) else {}
        command = given.get("command") or given.get("CommandLine")
        return [command_event(command)] if command else []
    if kind in ("edit", "delete", "move"):
        return [{"kind": "edit", "path": path} for path in _paths(call)]
    if kind == "read":
        return [{"kind": "read", "path": path} for path in _paths(call)]
    if kind == "search" and given and call.get("title"):
        return [{"kind": "read", "text": str(call["title"])}]
    return []


def allowed(call: Dict[str, Any], cwd: Path, edit: bool) -> bool:
    """Whether the agent may do what it asks leave for."""

    if call.get("kind") in ("read", "search", "think"):
        return True
    paths = _paths(call)
    if not edit or call.get("kind") not in ("edit", "delete", "move") or not paths:
        return False
    root = cwd.resolve()
    return all((root / path).resolve().is_relative_to(root) for path in paths)


class Connection:
    """One agent process: requests to it, and the answers it waits for."""

    def __init__(
        self,
        process: "subprocess.Popen[str]",
        *,
        on_update: Callable[[Dict[str, Any]], None],
        permit: Callable[[Dict[str, Any]], bool],
    ):
        self.process = process
        self.on_update = on_update
        self.permit = permit
        self.lines: List[str] = []
        self.ended = False
        self._last = 0
        self._inbox: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self._inbox.put(line)
        self._inbox.put(None)

    def _send(self, message: Dict[str, Any]) -> None:
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.process.stdin.flush()
        except OSError:
            pass  # it is gone, which reading its output tells

    def notify(self, method: str, params: Dict[str, Any]) -> None:
        self._send({"method": method, "params": params})

    def request(
        self,
        method: str,
        params: Dict[str, Any],
        *,
        timeout: Optional[float] = START_SECONDS,
        each: Callable[[], None] = lambda: None,
    ) -> Dict[str, Any]:
        """Send one request and wait for its result."""

        return self.answer(self.start(method, params), timeout=timeout, each=each)

    def start(self, method: str, params: Dict[str, Any]) -> int:
        """Send one request; its number, to wait for its ``answer`` by."""

        self._last += 1
        self._send({"id": self._last, "method": method, "params": params})
        return self._last

    def answer(
        self,
        ident: int,
        *,
        timeout: Optional[float] = None,
        each: Callable[[], None] = lambda: None,
    ) -> Dict[str, Any]:
        """The result of request ``ident``; what arrives meanwhile is handled.

        ``each`` is called a few times a second and may raise to give up.
        """

        until = None if timeout is None else time.monotonic() + timeout
        while True:
            each()
            if until is not None and time.monotonic() > until:
                raise AcpError(f"it did not answer within {int(timeout or 0)} s")
            try:
                line = self._inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                self.ended = True
                raise AcpError("it ended before it answered")
            self.lines.append(line)
            for message in parse_lines([line]):
                if "method" in message:
                    self._handle(message)
                elif message.get("id") == ident:
                    return _result(message)

    def _handle(self, message: Dict[str, Any]) -> None:
        method, params = message["method"], message.get("params") or {}
        if "id" not in message:
            if method == "session/update":
                try:
                    self.on_update(params.get("update") or {})
                except Exception:  # noqa: BLE001 - following must not stop it
                    log.exception("could not record a step of the agent")
            return
        if method != "session/request_permission":
            error = {"code": _NO_METHOD, "message": f"no method {method}"}
            self._send({"id": message["id"], "error": error})
            return
        wanted = "allow" if self.permit(params.get("toolCall") or {}) else "reject"
        # "Once" only: a standing answer would be written to their settings.
        chosen = next(
            (
                option.get("optionId")
                for option in params.get("options") or []
                if option.get("kind") == f"{wanted}_once"
            ),
            None,
        )
        outcome = (
            {"outcome": "selected", "optionId": chosen}
            if chosen
            else {"outcome": "cancelled"}
        )
        self._send({"id": message["id"], "result": {"outcome": outcome}})


def _result(message: Dict[str, Any]) -> Dict[str, Any]:
    error = message.get("error")
    if isinstance(error, dict):
        said = str(error.get("message") or "it answered with an error")
        raise AcpError(
            said.removeprefix("Internal error: "), int(error.get("code") or 0)
        )
    result = message.get("result")
    return result if isinstance(result, dict) else {}


def _option(opened: Dict[str, Any], ident: str) -> Any:
    for option in opened.get("configOptions") or []:
        if isinstance(option, dict) and option.get("id") == ident:
            return option.get("currentValue")
    return None


def _major(version: Any) -> int:
    head = str(version or "").split(".")[0]
    return int(head) if head.isdigit() else 0


def _cost_before(log_dir: Path) -> float:
    """What the task's earlier turns cost: a session reports its whole cost."""

    stream = AcpStream()
    for path in sorted(log_dir.glob("output-*.jsonl"), key=lambda p: p.stat().st_mtime):
        for message in parse_lines(path.read_text(encoding="utf-8").splitlines()):
            params = message.get("params")
            if isinstance(params, dict) and isinstance(params.get("update"), dict):
                if params["update"].get("sessionUpdate") == "usage_update":
                    stream(params["update"])
    return stream.cost or 0.0


def _tokens(usage: Any) -> Dict[str, Any]:
    usage = usage if isinstance(usage, dict) else {}
    keys = ("inputTokens", "cachedReadTokens", "cachedWriteTokens")
    read = sum(int(usage.get(key) or 0) for key in keys)
    # Some count what it thought in ``outputTokens``, some beside it.
    wrote = int(usage.get("totalTokens") or 0) - read
    return {
        "input_tokens": read,
        "output_tokens": max(wrote, int(usage.get("outputTokens") or 0)),
    }


class _Stopped(Exception):
    pass


class AcpAgent:
    """One of ``HARNESSES``, run on one task."""

    #: The runner takes the agent's last words as the answer (``run_task``).
    plain_answers = True

    def __init__(
        self,
        harness: Harness,
        *,
        model: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ):
        self.harness = harness
        self.name, self.label = harness.name, harness.label
        self.model = model
        self.timeout = timeout

    def run(
        self,
        prompt: str,
        *,
        cwd: Path,
        system: str,
        schema: Optional[Dict[str, Any]],
        edit: bool,
        log_dir: Path,
        session: Optional[str] = None,
        on_event: Optional[OnEvent] = None,
    ) -> AgentRun:
        if session and session.startswith(NEW_SESSION):
            session = ""  # the agent names its own sessions
        attempt = _write_prompt(log_dir, system, prompt)
        shell = edit and task_shell()
        env = {**agent_env(), **self.harness.env(edit, shell)}
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        stream = AcpStream()
        refused: List[str] = []

        def tell(events: List[Dict[str, Any]]) -> None:
            for event in events:
                if on_event is not None:
                    on_event(event)

        def permit(call: Dict[str, Any]) -> bool:
            if allowed(call, Path(cwd), edit):
                return True
            refused.append(str(call.get("title") or call.get("kind") or "a step"))
            return False

        stopped = threading.Event()
        errors: List[str] = []
        before = _cost_before(log_dir) if session else 0.0
        kept = session or ""
        turn = 0
        error = ""
        answer: Dict[str, Any] = {}
        try:
            process = subprocess.Popen(
                [self.harness.executable, "acp"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(cwd),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except FileNotFoundError:
            return AgentRun(
                None,
                error=f"{self.harness.executable} is not installed; install "
                f"{self.label} with `{self.harness.install}`",
            )

        def drain() -> None:
            assert process.stderr is not None
            errors.extend(process.stderr)

        drained = threading.Thread(target=drain, daemon=True)
        drained.start()
        link = Connection(process, on_update=lambda u: tell(stream(u)), permit=permit)
        until = time.monotonic() + self.timeout

        def check() -> None:
            if stopped.is_set():
                raise _Stopped
            if time.monotonic() > until:
                raise TimeoutError

        try:
            with live_run(cwd, stopped.set):
                try:
                    kept = self._open(link, cwd, session, edit, shell, check)
                    # A resumed session holds the instructions already.
                    words = [] if session else [system, PLAIN_ANSWER]
                    words += [prompt] if shell else [NO_SHELL, prompt]
                    said = [{"type": "text", "text": "\n\n".join(words)}]
                    turn = link.start(
                        "session/prompt", {"sessionId": kept, "prompt": said}
                    )
                    answer = link.answer(turn, each=check)
                except (_Stopped, TimeoutError) as exc:
                    error = (
                        STOPPED
                        if isinstance(exc, _Stopped)
                        else f"{self.label} ran longer than {int(self.timeout)} s"
                    )
                    if turn:
                        answer = self._cancel(link, kept, turn)
                except AcpError as exc:
                    error = self._explain(exc)
        finally:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            drained.join(timeout=5)
        if link.ended and errors:
            error = f"{error}: {errors[-1].strip()[:300]}"
        tell(stream.flush())
        (log_dir / f"output-{attempt}.jsonl").write_text(
            "".join(link.lines), encoding="utf-8"
        )
        if errors:
            (log_dir / f"stderr-{attempt}.txt").write_text(
                "".join(errors), encoding="utf-8"
            )
        if not error:
            error = _unfinished(self.label, answer, stream.text, refused)
        usage = _tokens(answer.get("usage"))
        if stream.cost is not None:
            usage["cost_usd"] = max(round(stream.cost - before, 6), 0.0)
        return AgentRun(
            None,
            text=stream.text,
            error=error,
            usage=usage,
            session=kept if session is not None else "",
        )

    def _open(
        self,
        link: Connection,
        cwd: Path,
        session: Optional[str],
        edit: bool,
        shell: bool,
        check: Callable[[], None],
    ) -> str:
        """Start the agent's session, or resume ``session``; its id."""

        from .. import __version__

        hello = link.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "codenib", "version": __version__},
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
            },
            each=check,
        )
        version = (hello.get("agentInfo") or {}).get("version")
        if _major(version) < self.harness.oldest:
            raise AcpError(
                f"{self.label} {version} is too old for this; remove it and "
                f"install version {self.harness.oldest} or later with "
                f"`{self.harness.install}`"
            )
        place = {"cwd": str(Path(cwd).resolve()), "mcpServers": []}
        if session:
            opened = link.request(
                "session/resume", {"sessionId": session, **place}, each=check
            )
        else:
            opened = link.request("session/new", place, each=check)
            session = str(opened.get("sessionId") or "")
            if not session:
                raise AcpError("it opened no session")
        wanted = {"model": self.model, "mode": ""}
        if edit:
            wanted["mode"] = self.harness.modes[0 if shell else 1]
        for ident, value in wanted.items():
            if value and _option(opened, ident) != value:
                link.request(
                    "session/set_config_option",
                    {"sessionId": session, "configId": ident, "value": value},
                    each=check,
                )
        return session

    def _cancel(self, link: Connection, session: str, turn: int) -> Dict[str, Any]:
        """End the turn, so that the commands it runs end with it: they would
        outlive an agent that is only killed."""

        link.notify("session/cancel", {"sessionId": session})
        try:
            return link.answer(turn, timeout=CANCEL_SECONDS)
        except AcpError:
            return {}

    def _explain(self, exc: AcpError) -> str:
        if exc.code == _AUTH_REQUIRED:
            return (
                f"{self.label} is not signed in ({exc}); run "
                f"`{self.harness.sign_in}` in a terminal"
            )
        said = str(exc)
        return said if self.label in said else f"{self.label}: {said}"


def _unfinished(
    label: str, answer: Dict[str, Any], text: str, refused: List[str]
) -> str:
    """Why a turn that ended did not finish the work; "" when it did."""

    reason = str(answer.get("stopReason") or "")
    if refused and (reason == "cancelled" or not text):
        return f"{label} stopped when it was not allowed to do this: {refused[-1]}"
    if reason in ("max_tokens", "max_turn_requests", "refusal", "cancelled"):
        return f"{label} ended early ({reason.replace('_', ' ')})"
    return "" if text else f"{label} returned no answer"
