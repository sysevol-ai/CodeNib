# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Run the person's own coding agent headless on one task.

CodeNib starts the agent itself with a prompt that already holds the
annotations and their context, so nothing depends on the agent choosing to
call a tool. The agent returns its results as structured output checked
against a JSON schema.

On the person's own machine Claude Code runs as it does in their terminal:
with their settings, the repository's ``CLAUDE.md``, skills and MCP servers.
A repository's settings can run commands, so they count only where the person
has told Claude Code itself that they trust the folder; elsewhere the agent is
given the text of ``CLAUDE.md`` alone. Without them the same agent works to
other rules than the person's, or cannot reach the model at all when an
endpoint or a proxy is in their settings. For the hosted Wiki, which runs what
strangers ask, it runs in restricted mode with none of that
(``ClaudeCode.trusted``).

A question may read, search, and run commands that only read (``git log``). A
change adds Edit, Write and every command, and runs in a worktree of its own
in Claude Code's ``auto`` permission mode: it can run the tests and other
commands, as in a terminal, while Claude Code's own checks refuse what is
risky, since nobody is there to approve a prompt. ``CODENIB_TASK_SHELL=0``
takes the shell away again (with ``acceptEdits``);
``CODENIB_TASK_PERMISSION_MODE`` picks another mode.

The agent gets the project's own Python and the person's proxy settings (see
``person_env``). When the connection to the model stays down past the agent's
own retries, its session is resumed after a pause (``RECONNECT_DELAYS``).

Google's Antigravity is a third agent, over the Agent Client Protocol (see
``antigravity`` and ``acp``), and on a Mac inside a sandbox (``confine``).

A message can reach an agent while it works on a change (see ``live_input``,
``codex_live`` for Codex and ``acp`` for Antigravity); a slash command and a
question are one prompt.

A running agent can be stopped (``stop_agent``); what it changed so far stays
in its worktree, and a follow-up message continues its session.

The agent's output streams (Claude Code ``--output-format stream-json``,
Codex ``exec --json``): each record is turned into an event as it arrives
(see ``events``) and the structured result is read from the final record.
A change keeps its agent session, so the person can send follow-up messages
that continue it (Claude Code ``--resume``, Codex ``exec resume``); a
question saves no session.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Set, Tuple

from ..control import home
from ..paths import repo_state_dir
from . import pictures
from .codex_live import PIECES, CodexTalk, exec_record
from .doing import ClaudeDoing, CodexDoing
from .events import ClaudeStream, CodexStream, OnEvent, is_api_error, parse_lines
from .live_input import Talk, end_talk, start_talk
from .person_env import bundled_bin, person_env
from .session import SessionInfo

log = logging.getLogger(__name__)

READ_TOOLS = "Read,Grep,Glob"
EDIT_TOOLS = "Read,Grep,Glob,Edit,Write"
#: A change in the person's own worktree may also run commands, hand work to
#: subagents and keep a to-do list, as in the person's own Claude Code.
CODE_TOOLS = (
    EDIT_TOOLS + ",Bash,Agent,Task,TaskCreate,TaskUpdate,TaskList,TaskGet,TodoWrite"
)
#: Its script starts subagents in phases. Claude Code asks before it starts one,
#: or judges by itself, as the permission mode says.
WORKFLOW_TOOL = ",Workflow"
#: What else Claude Code has in the person's own terminal. Left out are the
#: tools for a session somebody sits at: schedules, notices, more worktrees.
OWN_TOOLS = ",WebFetch,WebSearch,Skill,NotebookEdit,ToolSearch,TaskStop"
#: A question's, on the person's own machine: Claude Code itself lets through
#: only the commands that read, in the ``default`` permission mode.
ASK_TOOLS = READ_TOOLS + ",Bash,Agent,Task,WebFetch,WebSearch,Skill,ToolSearch"
#: Claude Code lets a plain ``git log`` through by itself, but not a search of
#: the history (``-S``, ``-L``). The denied form is the one that writes a file.
_READ_HISTORY = (
    "--allowedTools",
    "Bash(git log *)",
    "--disallowedTools",
    "Bash(git log *--ou*)",
)
_ONLY_READ = (
    "In this turn, commands that only read run (git log, git show, git blame, "
    "grep, ls); any other is denied. If one is denied, use a simpler one that "
    "only reads."
)
#: The error of a run the person stopped.
STOPPED = "stopped by you"


def _flag(name: str, default: str) -> str:
    return os.environ.get(name, default).strip().lower()


def task_shell() -> bool:
    """Whether a change's agent may run commands in its worktree."""

    return _flag("CODENIB_TASK_SHELL", "1") not in ("0", "false", "no", "off")


def _change_env(env: Dict[str, str]) -> None:
    for name, value in _QUIET_ENV.items():
        if name == "PYTEST_ADDOPTS" and env.get(name):
            value = f"{env[name]} {value}"
        env[name] = value


def _timeouts() -> Tuple[float, float]:
    """``(question, change)`` timeouts; ``CODENIB_TASK_TIMEOUT_SECONDS`` sets
    the change's."""

    value = os.environ.get("CODENIB_TASK_TIMEOUT_SECONDS", "").strip()
    try:
        change = float(value) if value else CHANGE_TIMEOUT_SECONDS
    except ValueError:
        change = CHANGE_TIMEOUT_SECONDS
    return DEFAULT_TIMEOUT_SECONDS, max(change, 60.0)


#: Added to the instructions of a change's first turn in plan-first mode.
PLAN_FIRST = (
    "Plan first: do not change any file in this turn. Read what you need, "
    "then reply with a short, numbered plan of the change: the files and "
    "what you would do in each. The person reads it and tells you to go "
    "ahead, or what to do differently, in their next message."
)


#: How a change's agent may act, as the person chose: "" leaves it to
#: ``task_permission_mode``, and ``plan`` only reads until told to go ahead.
#: The two that ask do so in the conversation.
ASKS = {"manual": "default", "acceptEdits": "acceptEdits"}
MODES = ("", "plan", *ASKS, "auto", "bypassPermissions")


def task_permission_mode(chosen: str = "") -> str:
    explicit = os.environ.get("CODENIB_TASK_PERMISSION_MODE", "").strip()
    chosen = ASKS.get(chosen, chosen)
    return chosen or explicit or ("auto" if task_shell() else "acceptEdits")


#: Claude Code events that carry the parallel-agent board (``codenib work``).
_WORK_HOOKS = {
    "SessionStart": ("session-start", None),
    "UserPromptSubmit": ("prompt", None),
    "PreToolUse": ("pre-edit", "Edit|Write|MultiEdit"),
    "PostToolUse": ("post-tool", "Bash|Edit|Write|MultiEdit|Read|Grep|Glob"),
    "Stop": ("stop", None),
}


def work_hooks_settings() -> Optional[str]:
    """``--settings`` JSON that runs ``codenib work``'s hooks; None when off.

    A change then sees what agents in the repository's other worktrees, and
    on peer machines, are changing, gets their notes, and is seen by them,
    as a Claude Code session with the CodeNib plugin is.
    ``CODENIB_TASK_WORK_HOOKS=0`` leaves them out.
    """

    if os.environ.get("CODENIB_TASK_WORK_HOOKS", "1").strip().lower() in (
        "0",
        "false",
        "no",
        "off",
    ):
        return None
    import shlex
    import sys

    from ..memory.hooks import READ_ONLY_ENV
    from ..work import warm

    # The Wiki keeps the repository's memory index; building one for each
    # task's worktree would hold up every tool call until the hook gave up.
    # The hook runs in the worktree: PYTHONSAFEPATH keeps the modules there
    # (CodeNib's own source, when that is the repository) out of its way.
    prefix = ["env", f"{READ_ONLY_ENV}=1", "PYTHONSAFEPATH=1"]
    if bundled_bin():
        # The agent's environment is the person's; the hook is the app's.
        prefix += ["PYTHONNOUSERSITE=1", "PYTHONDONTWRITEBYTECODE=1"]
    path = os.environ.get("PYTHONPATH")
    if path:
        prefix.append(f"PYTHONPATH={path}")
    run = [sys.executable, "-m", "codenib", "work", "hook"]
    helper = warm.address()
    hooks: Dict[str, Any] = {}
    for name, (event, matcher) in _WORK_HOOKS.items():
        usual = run + [event, "--agent", "claude"]
        if helper:
            ask = [sys.executable, "-I", "-S", str(warm.ASK), helper]
            usual = ask + [event, "claude", "--"] + usual
        command = shlex.join(prefix + usual)
        entry: Dict[str, Any] = {
            "hooks": [{"type": "command", "command": command, "timeout": 30}]
        }
        if matcher:
            entry["matcher"] = matcher
        hooks[name] = [entry]
    return json.dumps({"hooks": hooks}, separators=(",", ":"))


# Agents running now, by working directory: a change has a worktree of its own.
_LIVE_RUNS: Dict[str, Tuple["subprocess.Popen[str]", threading.Event, Any]] = {}
# Runs waiting for the connection to come back, by working directory.
_WAITING: Dict[str, threading.Event] = {}
# Working directories whose next agent is not to start: the person stopped the
# run while it was still being prepared.
_NOT_TO_START: Set[str] = set()
_LIVE_LOCK = threading.Lock()


def stop_agent(cwd: Path | str) -> bool:
    """Stop the agent running in ``cwd``; whether one was running."""

    key = str(Path(cwd).resolve())
    with _LIVE_LOCK:
        live = _LIVE_RUNS.get(key)
        waiting = _WAITING.get(key)
    if waiting is not None:
        waiting.set()
        return True
    if live is None:
        return False
    process, stopped, talk = live
    stopped.set()
    _give_up(process, talk)
    return True


def is_stopping(cwd: Path | str) -> bool:
    """Whether the agent running in ``cwd`` was told to stop: a command that
    ends now was cut off, and did not fail."""

    with _LIVE_LOCK:
        live = _LIVE_RUNS.get(str(Path(cwd).resolve()))
    return live is not None and live[1].is_set()


def stop_before_start(cwd: Path | str) -> bool:
    """Have the agent about to run in ``cwd`` end as stopped, without starting;
    False when one is there already, for ``stop_agent`` to stop. The caller
    takes this back with ``may_start`` once its run is over."""

    key = str(Path(cwd).resolve())
    with _LIVE_LOCK:
        if key in _LIVE_RUNS or key in _WAITING:
            return False
        _NOT_TO_START.add(key)
        return True


def may_start(cwd: Path | str) -> None:
    with _LIVE_LOCK:
        _NOT_TO_START.discard(str(Path(cwd).resolve()))


#: Seconds to wait before each time a run that lost its connection goes on.
#: Claude Code has by then retried for a few minutes by itself.
RECONNECT_DELAYS = (5.0, 20.0, 60.0)
RECONNECTED = (
    "The connection dropped before you finished. Go on from where you stopped; "
    "do not repeat what you already did or said."
)


def _wait_to_reconnect(cwd: Path, seconds: float) -> bool:
    """Wait before trying again; False when the person stopped it meanwhile."""

    key = str(Path(cwd).resolve())
    stopped = threading.Event()
    with _LIVE_LOCK:
        _WAITING[key] = stopped
    try:
        return not stopped.wait(seconds)
    finally:
        with _LIVE_LOCK:
            if _WAITING.get(key) is stopped:
                del _WAITING[key]


#: How long an agent asked to end may take to end its commands and itself.
STOP_GRACE_SECONDS = 5.0


def _end(process: "subprocess.Popen[str]") -> None:
    """Ask an agent to end, and kill it if it has not after a moment.

    Asked, it also ends the command it is running, which is in a process group
    of its own; killed, it leaves that running.
    """

    def kill_left() -> None:
        if process.poll() is None:
            process.kill()

    if process.poll() is not None:
        return
    process.terminate()
    last = threading.Timer(STOP_GRACE_SECONDS, kill_left)
    last.daemon = True
    last.start()


def _give_up(process: "subprocess.Popen[str]", talk: Optional[Talk]) -> None:
    """End a run, by its own way to give up a turn where it has one."""

    if talk is None or not talk.cancel():
        _end(process)
        return
    _end_soon(process)


def _end_soon(process: "subprocess.Popen[str]") -> None:
    """End an agent that has nothing more to do, if it does not by itself."""

    later = threading.Timer(STOP_GRACE_SECONDS, _end, [process])
    later.daemon = True
    later.start()


#: A question; a change may take much longer: it plans, edits and runs tests.
DEFAULT_TIMEOUT_SECONDS = 900.0
#: A change is stopped by the person, not by a clock: with ``/goal`` it may
#: work for hours. This only ends one that nobody looks after any more.
CHANGE_TIMEOUT_SECONDS = 12 * 3600.0
#: What the agent's own test runs must not leave in the worktree, where the
#: change is committed from.
_QUIET_ENV = {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider"}
_SECRET_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")


@dataclass
class AgentRun:
    structured: Optional[Dict[str, Any]]
    text: str = ""
    error: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    #: The agent session this run saved or continued; empty when none was saved.
    session: str = ""
    #: It ended because the model could not be reached, not for what it did.
    lost: bool = False
    #: The agent called the run an error, yet it gave its whole answer.
    recovered: bool = False
    #: Structured results before the last one: a message that came as the
    #: agent finished is answered in a further turn of the same run.
    earlier: List[Dict[str, Any]] = field(default_factory=list)
    #: The same for a run asked for words, not a structured result.
    earlier_text: List[str] = field(default_factory=list)
    #: The id its last message was saved under; a copy can end there.
    message: str = ""


def answer_of(run: AgentRun) -> str:
    """What a run answered, in words."""

    answers = [
        str(item.get("answer")).strip()
        for item in (run.structured or {}).get("results") or []
        if isinstance(item, dict) and str(item.get("answer") or "").strip()
    ]
    if answers:
        return "\n\n".join(answers)
    text = run.text.strip()
    try:
        # A structured result with nothing in it says nothing.
        return "" if isinstance(json.loads(text), dict) else text
    except ValueError:
        return text


def said_in(run: AgentRun) -> List[str]:
    """Every answer of a run, oldest first: one that heard a message as it
    finished answers again."""

    parts = []
    for structured in (*run.earlier, run.structured):
        for item in (structured or {}).get("results") or []:
            if isinstance(item, dict):
                parts.append(str(item.get("answer") or ""))
    parts += run.earlier_text
    if not parts or run.structured is None:
        parts.append(answer_of(run))
    return [text for text in parts if text.strip()]


class Agent(Protocol):
    """What the runner needs from an agent.

    The agents here also take ``session`` and ``on_event`` keywords (see
    ``ClaudeCode.run``); the runner passes them only to an agent whose
    ``run`` accepts them, so an agent without sessions still works.
    """

    name: str

    def run(
        self,
        prompt: str,
        *,
        cwd: Path,
        system: str,
        schema: Dict[str, Any],
        edit: bool,
        log_dir: Path,
    ) -> AgentRun: ...


def agent_env(cwd: Optional[Path] = None) -> Dict[str, str]:
    env = person_env(cwd)
    for name in _SECRET_ENV:
        env.pop(name, None)
    return env


def _last_json_object(text: str) -> Optional[Dict[str, Any]]:
    """The last object that stands by itself, not one inside another."""

    decoder = json.JSONDecoder()
    found = None
    index = text.find("{")
    while index >= 0:
        try:
            found, end = decoder.raw_decode(text, index)
        except ValueError:
            end = index + 1
        index = text.find("{", end)
    return found


def parse_claude_output(stdout: str) -> AgentRun:
    """Read ``claude -p --output-format json``: one result record, or a list."""

    try:
        data: Any = json.loads(stdout)
    except ValueError:
        return AgentRun(None, error="the agent printed no JSON result")
    records = data if isinstance(data, list) else [data]
    result = next(
        (
            r
            for r in reversed(records)
            if isinstance(r, dict) and r.get("type") == "result"
        ),
        None,
    )
    if result is None:
        return AgentRun(None, error="the agent printed no result record")
    return _from_result(result)


def parse_claude_stream(stdout: str) -> AgentRun:
    """Read ``--output-format stream-json``: the last ``result`` record.

    With ``--json-schema`` the result record carries ``structured_output``,
    as it does with ``--output-format json``. Output that is not one record
    per line (a command printing one JSON document) is read as ``json``.
    """

    runs: List[AgentRun] = []
    said: List[str] = []
    for record in parse_lines(stdout.splitlines()):
        if record.get("type") == "result":
            runs.append(_from_result(record, said))
        elif record.get("type") == "assistant" and not is_api_error(record):
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "text":
                    said.append(str(block.get("text") or "").strip())
    if not runs:
        return parse_claude_output(stdout)
    last = runs[-1]
    for run in runs[:-1]:
        # Each result counts its own turn, but the cost of all so far.
        last.usage = add_usage(last.usage, {**run.usage, "cost_usd": 0.0})
        if run.structured and not run.error:
            last.earlier.append(run.structured)
        elif run.text.strip() and not run.error:
            last.earlier_text.append(run.text.strip())
    return last


_UNREACHABLE = re.compile(
    r"API Error: (?:Connection|Unable to connect|Request timed out|5\d\d\b)|"
    r"ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|fetch failed",
    re.IGNORECASE,
)


def _unreachable(result: Dict[str, Any], error: str) -> bool:
    """Whether a failed run ended because the model could not be reached."""

    if result.get("api_error") == "connection_failed":
        return True
    status = result.get("api_error_status")
    if isinstance(status, int):
        return status >= 500
    return bool(_UNREACHABLE.search(error))


def _from_result(result: Dict[str, Any], said: Sequence[str] = ()) -> AgentRun:
    """``said``: the model's own words in the run. A connection that drops as
    a run ends can mark it an error although the answer is all there."""

    usage = result.get("usage") or {}
    tokens_in = sum(
        int(usage.get(key) or 0)
        for key in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
    )
    summary = {
        "input_tokens": tokens_in,
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cost_usd": float(result.get("total_cost_usd") or 0.0),
        "turns": int(result.get("num_turns") or 0),
        "duration_ms": int(result.get("duration_ms") or 0),
    }
    text = str(result.get("result") or "")
    structured = result.get("structured_output")
    if not isinstance(structured, dict):
        structured = _last_json_object(text)
    error = ""
    succeeded = result.get("subtype") in (None, "success")
    recovered = bool(
        result.get("is_error")
        and succeeded
        and (
            isinstance(result.get("structured_output"), dict)
            or (text.strip() and text.strip() in said)
        )
    )
    if (result.get("is_error") and not recovered) or not succeeded:
        # A resume of a session Claude Code no longer has, for one, ends with
        # ``errors`` and no ``result`` text.
        errors = result.get("errors")
        listed = "; ".join(str(e) for e in errors) if isinstance(errors, list) else ""
        error = (
            text
            or listed
            or str(result.get("subtype") or "the agent stopped with an error")
        )
    session = result.get("session_id")
    return AgentRun(
        structured,
        text=text,
        error=error,
        usage=summary,
        session=session if isinstance(session, str) else "",
        lost=bool(error) and _unreachable(result, error),
        recovered=recovered,
    )


def add_usage(total: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(total)
    for key, value in run.items():
        merged[key] = (merged.get(key) or 0) + value
    if "cost_usd" in merged:
        merged["cost_usd"] = round(float(merged["cost_usd"]), 6)
    return merged


#: Set to ``0``, a Mac may fall asleep while an agent works on it.
KEEP_AWAKE = "CODENIB_KEEP_AWAKE"
CAFFEINATE = "/usr/bin/caffeinate"


def _keep_awake(pid: int) -> "Optional[subprocess.Popen[bytes]]":
    """Keep this Mac from falling asleep by itself until ``pid`` ends.

    Left alone, a Mac sleeps a minute after its screen goes dark, and an
    agent at work loses its connection each time. The screen may still go
    dark, and closing the lid still puts it to sleep.
    """

    if sys.platform != "darwin" or os.environ.get(KEEP_AWAKE, "").strip() == "0":
        return None
    try:
        return subprocess.Popen(
            [CAFFEINATE, "-i", "-w", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:  # the agent works all the same
        return None


def _stream(
    argv: Sequence[str],
    *,
    prompt: str,
    cwd: Path,
    env: Dict[str, str],
    timeout: float,
    on_line: Callable[[str], None],
    talk: Optional[Talk] = None,
) -> Tuple[Optional[int], str, str, str]:
    """Run ``argv`` with ``prompt`` on stdin, handing on each line it prints.
    With ``talk``, stdin stays open for more messages until that closes it.

    Returns the exit status, stdout, stderr and ``""``, ``"missing"`` (not
    installed), ``"timeout"`` (ended after ``timeout`` seconds) or
    ``"stopped"`` (ended by ``stop_agent``, or not to start).
    """

    timed_out = threading.Event()
    stopped = threading.Event()
    key = str(Path(cwd).resolve())
    try:
        # Together, so that a stop either finds the process or keeps it away.
        with _LIVE_LOCK:
            if key in _NOT_TO_START:
                return None, "", "", "stopped"
            process = subprocess.Popen(
                list(argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(cwd),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _LIVE_RUNS[key] = (process, stopped, talk)
    except FileNotFoundError:
        return None, "", "", "missing"

    if talk is not None:
        talk.over = lambda: _end_soon(process)

    def kill() -> None:
        timed_out.set()
        _give_up(process, talk)

    errors: List[str] = []

    def drain() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            errors.append(line)

    def feed() -> None:
        assert process.stdin is not None
        if talk is not None:
            talk.open(process.stdin, prompt)
            return
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except OSError:  # it exited before reading all of it
            pass

    awake = _keep_awake(process.pid)
    timer = threading.Timer(timeout, kill)
    timer.daemon = True
    helpers = [
        threading.Thread(target=drain, daemon=True),
        threading.Thread(target=feed, daemon=True),
    ]
    timer.start()
    for helper in helpers:
        helper.start()
    lines: List[str] = []
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if not line.startswith(('{"type":"stream_event"', *PIECES)):
                lines.append(line)  # half sentences are not worth keeping
            try:
                on_line(line)
            except Exception:  # noqa: BLE001 - following along must not stop it
                log.exception("could not record an event of the agent")
        process.wait()
    finally:
        timer.cancel()
        with _LIVE_LOCK:
            if _LIVE_RUNS.get(key, (None,))[0] is process:
                del _LIVE_RUNS[key]
        if process.poll() is None:
            process.kill()
            process.wait()
        if awake is not None:
            awake.terminate()
            awake.wait()
        if talk is not None:
            talk.close()
        for helper in helpers:
            helper.join(timeout=5)
    failure = ""
    if stopped.is_set():
        failure = "stopped"
    elif timed_out.is_set():
        failure = "timeout"
    return (process.returncode, "".join(lines), "".join(errors), failure)


def _write_prompt(log_dir: Path, system: str, prompt: str) -> int:
    log_dir.mkdir(parents=True, exist_ok=True)
    attempt = len(list(log_dir.glob("prompt-*.txt"))) + 1
    (log_dir / f"prompt-{attempt}.txt").write_text(
        f"# system\n{system}\n\n# prompt\n{prompt}", encoding="utf-8"
    )
    return attempt


#: ``session`` of ``new:<uuid>`` starts a saved session with that id;
#: ``new:<uuid>@<id>`` starts it as a copy of the conversation of ``id``, and
#: ``new:<uuid>@<id>@<message>`` of that conversation up to one message.
NEW_SESSION = "new:"


def new_session_id(session: Optional[str]) -> str:
    """The id a new session was given; "" for any other ``session``."""

    if not session or not session.startswith(NEW_SESSION):
        return ""
    return session[len(NEW_SESSION) :].partition("@")[0]


def saved_conversation(session: str) -> bool:
    """Whether Claude Code still has this session's conversation."""

    if not re.fullmatch(r"[0-9A-Za-z-]+", session or ""):
        return False
    home = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    projects = (Path(home) if home else Path.home() / ".claude") / "projects"
    return any(projects.glob(f"*/{session}.jsonl"))


def session_cost(log_dir: Path, session: str) -> float:
    """What Claude Code last said ``session`` had cost, from the runs in
    ``log_dir``. It counts on from there when the session goes on."""

    cost = 0.0
    for path in log_dir.glob("output-*.jsonl"):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for record in parse_lines(lines):
            if record.get("type") == "result" and record.get("session_id") == session:
                cost = max(cost, float(record.get("total_cost_usd") or 0.0))
    return cost


def carry_cost(log_dir: Path, session: str, cost: float) -> None:
    """Note what the conversation a new session copies had cost already."""

    record = {"type": "result", "session_id": session, "total_cost_usd": cost}
    path = log_dir / "output-0.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")


def _session_flags(session: Optional[str]) -> Tuple[List[str], str]:
    """Claude Code's session flags, and the id a new session will have.

    ``None``: save nothing. ``""``: start a saved session. An id: resume it.
    """

    if session is None:
        return ["--no-session-persistence"], ""
    if session.startswith(NEW_SESSION):
        # A new session whose id the caller chose, so it can be resumed even
        # when this process does not live to record it.
        fresh = new_session_id(session)
        source, _, until = session.partition("@")[2].partition("@")
        copied = ["--resume", source, "--fork-session"] if source else []
        if until:
            copied += ["--resume-session-at", until]
        return [*copied, "--session-id", fresh], fresh
    if session:
        return ["--resume", session], session
    fresh = str(uuid.uuid4())
    return ["--session-id", fresh], fresh


def _recall_plan(
    stream: ClaudeStream, log_dir: Path, session: str, attempt: int
) -> None:
    """Give ``stream`` the to-do list that ``session`` left in earlier runs.

    The agent keeps its list, and the numbers of its items, when its session is
    resumed; each run's output is kept here, so the list is read from there.
    """

    for earlier in range(1, attempt):
        try:
            text = (log_dir / f"output-{earlier}.jsonl").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for record in parse_lines(text.splitlines()):
            if record.get("session_id") == session:
                stream(record)


class _ProcessAgent:
    name = "agent"
    label = "The agent"
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    change_timeout: float = CHANGE_TIMEOUT_SECONDS
    #: Whether the command line takes Claude Code's session flags.
    session_flags = True

    def _talks(self, prompt: str, edit: bool, session: Optional[str]) -> bool:
        """Whether this run takes messages while it works."""

        return False

    def _argv(
        self, *, system: str, schema: Optional[Dict[str, Any]], edit: bool
    ) -> List[str]:
        raise NotImplementedError

    def _extra_env(
        self,
        *,
        system: str,
        schema: Optional[Dict[str, Any]],
        session: str,
        resume: bool,
    ) -> Dict[str, str]:
        return {}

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
        """Run to an end; ``session`` as in ``_session_flags``, events to
        ``on_event``. A run that lost its connection goes on after a pause."""

        if not self._talks(prompt, edit, session):
            return self._run(
                prompt, None, cwd, system, schema, edit, log_dir, session, on_event
            )
        talk = start_talk(cwd)
        try:
            return self._run(
                prompt, talk, cwd, system, schema, edit, log_dir, session, on_event
            )
        finally:
            end_talk(cwd, talk)

    def _run(
        self,
        prompt: str,
        talk: Optional[Talk],
        cwd: Path,
        system: str,
        schema: Optional[Dict[str, Any]],
        edit: bool,
        log_dir: Path,
        session: Optional[str],
        on_event: Optional[OnEvent],
    ) -> AgentRun:
        usage: Dict[str, Any] = {}
        earlier: List[Dict[str, Any]] = []
        earlier_text: List[str] = []
        for delay in (*RECONNECT_DELAYS, None):
            run = self._run_once(
                prompt,
                cwd=cwd,
                system=system,
                schema=schema,
                edit=edit,
                log_dir=log_dir,
                session=session,
                on_event=on_event,
                talk=talk,
            )
            usage = add_usage(usage, run.usage)
            run.usage = usage
            earlier += run.earlier
            run.earlier = earlier
            earlier_text += run.earlier_text
            run.earlier_text = earlier_text
            if not run.lost or delay is None:
                return run
            if on_event is not None:
                text = f"Still no connection; going on in {int(delay)} s"
                try:
                    on_event({"kind": "wait", "text": text})
                except Exception:  # noqa: BLE001 - following along only
                    log.exception("could not record a wait for the connection")
            if not _wait_to_reconnect(cwd, delay):
                run.error, run.lost = STOPPED, False
                return run
            if run.session:
                # What it did so far is in its session; without one, ask anew.
                session, prompt = run.session, RECONNECTED
        raise AssertionError("unreachable")

    def _run_once(
        self,
        prompt: str,
        *,
        cwd: Path,
        system: str,
        schema: Optional[Dict[str, Any]],
        edit: bool,
        log_dir: Path,
        session: Optional[str],
        on_event: Optional[OnEvent],
        talk: Optional[Talk] = None,
    ) -> AgentRun:
        attempt = _write_prompt(log_dir, system, prompt)
        flags, session_id = _session_flags(session)
        resumes = bool(session) and not session.startswith(NEW_SESSION)
        argv = self._argv(system=system, schema=schema, edit=edit)
        if self.session_flags:
            argv += flags
        if talk is not None and getattr(self, "mode", "") in ASKS:
            # What needs a yes is asked on stdout and answered on stdin.
            at = argv.index("--permission-prompts")
            argv[at : at + 2] = ["--permission-prompt-tool", "stdio"]
        if talk is not None:
            argv += ["--input-format", "stream-json", "--replay-user-messages"]
        env = agent_env(cwd)
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        if edit:
            _change_env(env)
        env.update(
            self._extra_env(
                system=system,
                schema=schema,
                session=session_id,
                resume=resumes,
            )
        )
        # Its subagents' words too, not only what they do. A variable and not
        # the flag: an older Claude Code would refuse to start with that.
        env["CLAUDE_CODE_FORWARD_SUBAGENT_TEXT"] = "1"
        timeout = self.change_timeout if edit else self.timeout
        # Else it gives up on agents that still work ten minutes after its answer.
        env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = str(int(timeout * 1000))
        # A saved session is a change on the person's own machine.
        stream = ClaudeStream(outputs=session is not None)
        if resumes:
            _recall_plan(stream, log_dir, session_id, attempt)
        now = ClaudeDoing()
        before = session_cost(log_dir, session_id) if session_id else 0.0
        seen = [False]
        info = SessionInfo()

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                seen[0] = True
                if info.take(record):
                    try:
                        info.save(log_dir, attempt)
                    except OSError:  # only shown to the person
                        pass
                events = stream(record)
                if talk is not None:
                    ends = record.get("type") == "result"
                    answer = answer_of(_from_result(record)) if ends else ""
                    events += talk.follow(record, answer)
                events += now(record)
                for event in events:
                    if event["kind"] == "ask":
                        # Which subagent asks: only the step it asks for tells.
                        event["within"] = stream.inside(event.pop("step", ""))
                    if on_event is not None:
                        on_event(event)

        if talk is None and self.session_flags and pictures.named(prompt):
            # Only this form of its input carries pictures.
            argv += ["--input-format", "stream-json"]
            prompt = pictures.user_line(prompt)
        code, stdout, stderr, failure = _stream(
            argv,
            prompt=prompt,
            cwd=cwd,
            env=env,
            timeout=timeout,
            on_line=on_line,
            talk=talk,
        )
        if failure == "missing":
            return AgentRun(None, error=f"{argv[0]} is not installed")
        (log_dir / f"output-{attempt}.jsonl").write_text(stdout, encoding="utf-8")
        if stderr:
            (log_dir / f"stderr-{attempt}.txt").write_text(stderr, encoding="utf-8")
        # A session exists once the agent printed anything; a run that never
        # started leaves none to resume.
        kept = (stream.session or session_id) if session is not None and seen[0] else ""
        if failure == "stopped":
            return AgentRun(None, error=STOPPED, session=kept)
        if failure == "timeout":
            return AgentRun(
                None,
                error=f"the agent ran longer than {int(timeout)} s",
                session=kept,
            )
        run = parse_claude_stream(stdout)
        run.session = kept
        run.message = stream.message
        if run.usage.get("cost_usd", 0.0) >= before:
            # The cost is the whole session's; earlier turns are counted.
            run.usage["cost_usd"] = run.usage.get("cost_usd", 0.0) - before
        if code != 0 and not run.error and not run.recovered:
            run.error = (
                stderr.strip().splitlines()[-1]
                if stderr.strip()
                else f"the agent exited with status {code}"
            )
        return run


class ClaudeCode(_ProcessAgent):
    """``claude -p``, streaming, with structured output when asked for it.

    A question saves no session. A change starts a saved session whose id is
    kept on the task, and a follow-up message resumes it.
    """

    name = "claude-code"
    label = "Claude Code"

    def __init__(
        self,
        executable: str = "claude",
        *,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        plan: bool = False,
        mode: str = "",
        max_budget_usd: Optional[float] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        change_timeout: float = CHANGE_TIMEOUT_SECONDS,
    ):
        #: One of ``MODES``; what it may do without asking.
        self.mode = "" if mode == "plan" else mode
        self.executable = executable
        self.model = model
        self.effort = effort
        #: A folder its edit tools may not write in: a fork's conversation
        #: names files of the change it was copied from.
        self.keep_out = ""
        self.plan = plan
        self.max_budget_usd = max_budget_usd
        self.timeout = timeout
        self.change_timeout = change_timeout
        #: It works for the person whose machine this is: their settings and
        #: the repository's apply. The runner says so; a hosted Wiki never does.
        self.trusted = False
        #: The person trusts this repository in Claude Code, so its settings
        #: (hooks, MCP servers, skills) apply too.
        self.project = False
        #: Its ``CLAUDE.md``, for a repository they have not trusted there.
        self.notes = ""
        #: It is CodeNib itself: it has the app's tools (``control/home.py``).
        self.runs_app = False
        #: Folders outside its worktree it may read without asking: what the
        #: person added to their messages.
        self.given: Tuple[Path, ...] = ()

    def _tools(self, edit: bool) -> str:
        if self.runs_app:
            # The work is done in the projects' own threads, not from here.
            return READ_TOOLS + (OWN_TOOLS if self.trusted else "")
        if edit:
            tools = CODE_TOOLS if task_shell() else EDIT_TOOLS
        elif self.trusted and task_shell():
            return ASK_TOOLS
        else:
            tools = READ_TOOLS
        if edit and self.trusted and task_shell():
            tools += WORKFLOW_TOOL
        return tools + OWN_TOOLS if self.trusted else tools

    def _talks(self, prompt: str, edit: bool, session: Optional[str]) -> bool:
        # A change on the person's own machine. A turn that only plans, and most
        # slash commands, are answered before anything else is said.
        from .commands import is_command, works

        if not edit or session is None or self.plan:
            return False
        return works(prompt) or not is_command(prompt)

    def _argv(
        self, *, system: str, schema: Optional[Dict[str, Any]], edit: bool
    ) -> List[str]:
        if self.plan:
            # Plan first: this turn may only read; the plan is its answer.
            edit = False
            system = f"{system}\n\n{PLAN_FIRST}" if system else PLAN_FIRST
        partial = ["--include-partial-messages"] if self.trusted else []
        if self.trusted and not edit:
            system = f"{system}\n\n{_ONLY_READ}".strip()
        if self.trusted and self.notes and not self.project:
            system = f"{system}\n\n{self.notes}".strip()
        # stream-json needs --verbose with -p; the final ``result`` record
        # still carries ``structured_output`` when --json-schema is given.
        argv = [self.executable, "-p", "--output-format", "stream-json", "--verbose"]
        argv += partial
        if schema:
            argv += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
        argv += (
            ["--setting-sources", "user,project,local" if self.project else "user"]
            if self.trusted
            else ["--restricted", "--strict-mcp-config"]
        )
        argv += [
            "--tools",
            self._tools(edit),
            "--permission-prompts",
            "none",
            "--append-system-prompt",
            system,
        ]
        if edit:
            argv += ["--permission-mode", task_permission_mode(self.mode)]
            if self.keep_out:
                argv += ["--disallowedTools", f"Edit(/{self.keep_out}/**)"]
            settings = work_hooks_settings()
            if settings:
                argv += ["--settings", settings]
        elif self.trusted:
            argv += ["--permission-mode", "default", *_READ_HISTORY]
        for folder in self.given:
            # A rule and not --add-dir, which would let it change them too.
            argv += ["--allowedTools", f"Read(/{folder}/**)"]
        if self.runs_app:
            argv += ["--mcp-config", json.dumps(home.claude_config())]
            argv += ["--allowedTools", f"mcp__{home.SERVER}"]
        if self.model:
            argv += ["--model", self.model]
        if self.effort:
            argv += ["--effort", self.effort]
        if self.max_budget_usd:
            argv += ["--max-budget-usd", str(self.max_budget_usd)]
        return argv


def trusted_folder(folder: Path) -> bool:
    """Whether the person has accepted Claude Code's "do you trust this
    folder?" for this folder or one it is in."""

    home = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    config = (Path(home) if home else Path.home()) / ".claude.json"
    try:
        projects = json.loads(config.read_text(encoding="utf-8")).get("projects")
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(projects, dict):
        return False
    for path in {folder.absolute(), Path(os.path.realpath(folder))}:
        for each in (path, *path.parents):
            known = projects.get(str(each))
            if isinstance(known, dict) and known.get("hasTrustDialogAccepted"):
                return True
    return False


def _project_notes(folder: Path) -> str:
    parts = []
    for name in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"):
        path = folder / name
        try:
            if not Path(os.path.realpath(path)).is_relative_to(
                os.path.realpath(folder)
            ):
                continue  # a link out of the repository is not its notes
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            parts.append(f"# {name} of this repository\n\n{text[:40_000]}")
    return "\n\n".join(parts)


def work_for(agent: Any, checkout: Path, repo: Optional[Path] = None) -> None:
    """Let an agent run as it does in the terminal of the person whose
    ``checkout`` this is. Never for a hosted Wiki's tasks. ``repo`` is the
    repository its messages are kept with, where ``checkout`` is another
    worktree of it."""

    from .antigravity import Antigravity

    if isinstance(agent, (ClaudeCode, Codex, Antigravity)):
        agent.runs_app = home.is_home(repo or checkout)
    if isinstance(agent, Antigravity):
        agent.trusted = True
    if isinstance(agent, ClaudeCode):
        agent.trusted = True
        kept = repo_state_dir(repo or checkout)
        # It asks for a path as written and for where its links lead.
        agent.given = tuple(
            at / name
            for at in dict.fromkeys((kept, Path(os.path.realpath(kept))))
            for name in (pictures.FILES, pictures.FOLDER)
        )
        agent.project = trusted_folder(checkout)
        agent.notes = "" if agent.project else _project_notes(checkout)


class CommandAgent(_ProcessAgent):
    """Any command that reads the prompt on stdin and prints Claude's JSON.

    Used by tests and by agents CodeNib has no adapter for yet. It may print
    one result record or Claude Code's ``stream-json`` lines. The schema and
    the system prompt arrive as the environment variables
    ``CODENIB_TASK_SCHEMA`` and ``CODENIB_TASK_SYSTEM``; a change's session as
    ``CODENIB_TASK_SESSION``, with ``CODENIB_TASK_RESUME=1`` when the command
    should continue it.
    """

    session_flags = False

    def __init__(
        self,
        argv: Sequence[str],
        *,
        name: str = "command",
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        change_timeout: Optional[float] = None,
    ):
        self.command = list(argv)
        self.name = name
        self.label = name
        self.timeout = timeout
        self.change_timeout = timeout if change_timeout is None else change_timeout

    def _argv(
        self, *, system: str, schema: Optional[Dict[str, Any]], edit: bool
    ) -> List[str]:
        return list(self.command)

    def _extra_env(
        self,
        *,
        system: str,
        schema: Optional[Dict[str, Any]],
        session: str,
        resume: bool,
    ) -> Dict[str, str]:
        env = {
            "CODENIB_TASK_SCHEMA": json.dumps(schema) if schema else "",
            "CODENIB_TASK_SYSTEM": system,
        }
        if session:
            env["CODENIB_TASK_SESSION"] = session
            env["CODENIB_TASK_RESUME"] = "1" if resume else "0"
        return env


#: How long Codex may take to answer that it speaks the live protocol.
CODEX_HELLO_SECONDS = 10.0


class Codex:
    """``codex exec --json`` on the person's own Codex sign-in.

    A question runs in Codex's read-only sandbox and saves no session
    (``--ephemeral``); a change runs with workspace-write inside the task's
    own worktree and keeps its session, which ``codex exec resume`` continues.
    Structured output comes from ``--output-schema``.
    """

    name = "codex"
    label = "Codex"

    def __init__(
        self,
        *,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        plan: bool = False,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        change_timeout: float = CHANGE_TIMEOUT_SECONDS,
    ):
        self.model = model
        self.effort = effort
        self.plan = plan
        self.timeout = timeout
        self.change_timeout = change_timeout
        #: It is CodeNib itself: it has the app's tools (``control/home.py``).
        self.runs_app = False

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
        from ..llm.codex_cli import _failure, _usage, executable, strict_schema

        if self.plan:
            # Plan first: this turn may only read; the plan is its answer.
            edit = False
            system = f"{system}\n\n{PLAN_FIRST}" if system else PLAN_FIRST
        attempt = _write_prompt(log_dir, system, prompt)
        if session and session.startswith(NEW_SESSION):
            # Codex names its own threads; the id is known once it starts.
            session = ""
        command = executable()
        sandbox = "workspace-write" if edit else "read-only"
        timeout = self.change_timeout if edit else self.timeout
        env = agent_env(cwd)
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        if edit:
            _change_env(env)
        if edit and session is not None:
            live = self._run_live(
                command,
                prompt if session else f"{system}\n\n{prompt}",
                cwd=cwd,
                env=env,
                schema=strict_schema(schema) if schema else None,
                log_dir=log_dir,
                attempt=attempt,
                session=session,
                on_event=on_event,
            )
            if live is not None:
                return live
        stream, now = CodexStream(outputs=session is not None), CodexDoing()

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                for event in [*stream(record), *now(record)]:
                    if on_event is not None:
                        on_event(event)

        with tempfile.TemporaryDirectory(prefix="codenib-codex-") as scratch:
            last = Path(scratch) / "last-message.txt"
            if session:
                # ``exec resume`` has no --sandbox or --cd: the sandbox comes
                # from config, and the session runs where it is started.
                argv: List[str] = [
                    command,
                    "exec",
                    "resume",
                    "--json",
                    "--skip-git-repo-check",
                    "-c",
                    'approval_policy="never"',
                    "-c",
                    "sandbox_mode=" + json.dumps(sandbox),
                    "--output-last-message",
                    str(last),
                ]
                text_in = prompt  # the session already holds the instructions
            else:
                argv = [command, "exec", "--json"]
                if session is None:
                    argv.append("--ephemeral")
                argv += [
                    "--skip-git-repo-check",
                    "--color",
                    "never",
                    "--sandbox",
                    sandbox,
                    "-c",
                    'approval_policy="never"',
                    "--cd",
                    str(cwd),
                    "--output-last-message",
                    str(last),
                ]
                text_in = f"{system}\n\n{prompt}"
            if schema:
                schema_file = Path(scratch) / "schema.json"
                schema_file.write_text(
                    json.dumps(strict_schema(schema)), encoding="utf-8"
                )
                argv += ["--output-schema", str(schema_file)]
            if self.runs_app:
                argv += home.codex_config()
            if self.model:
                argv += ["--model", self.model]
            if self.effort:
                argv += ["-c", f"model_reasoning_effort={json.dumps(self.effort)}"]
            argv += [f"--image={path}" for path in pictures.named(prompt)]
            if session:
                argv.append(session)
            argv.append("-")
            code, stdout, stderr, failure = _stream(
                argv,
                prompt=text_in,
                cwd=cwd,
                env=env,
                timeout=timeout,
                on_line=on_line,
            )
            text = last.read_text(encoding="utf-8").strip() if last.is_file() else ""
        if failure == "missing":
            return AgentRun(
                None, error=f"{command} is not installed; install Codex and sign in"
            )
        (log_dir / f"codex-events-{attempt}.jsonl").write_text(stdout, encoding="utf-8")
        if stderr:
            (log_dir / f"stderr-{attempt}.txt").write_text(stderr, encoding="utf-8")
        kept = (stream.session or session or "") if session is not None else ""
        if failure == "stopped":
            return AgentRun(None, error=STOPPED, session=kept)
        if failure == "timeout":
            return AgentRun(
                None,
                error=f"Codex did not answer within {int(timeout)} s",
                session=kept,
            )
        structured = _structured(text) if schema else None
        error = ""
        if code != 0:
            error = _failure(stdout, stderr) or f"Codex exited with status {code}"
        elif not text:
            error = _failure(stdout, stderr) or "Codex returned no answer"
        usage = _usage(stdout)
        return AgentRun(
            structured,
            text=text,
            error=error,
            usage={
                "input_tokens": int(usage.get("input_tokens") or 0),
                "output_tokens": int(usage.get("output_tokens") or 0),
            },
            session=kept,
        )

    def _run_live(
        self,
        command: str,
        prompt: str,
        *,
        cwd: Path,
        env: Dict[str, str],
        schema: Optional[Dict[str, Any]],
        log_dir: Path,
        attempt: int,
        session: str,
        on_event: Optional[OnEvent],
    ) -> Optional[AgentRun]:
        """A turn that hears messages while it works (``codex_live``). None
        when this Codex has no such mode, and nothing was begun."""

        thread = {
            "cwd": str(cwd),
            "sandbox": "workspace-write",
            "approvalPolicy": "never",
            **({"model": self.model} if self.model else {}),
        }
        turn = {
            **({"outputSchema": schema} if schema else {}),
            **({"model": self.model} if self.model else {}),
            **({"effort": self.effort} if self.effort else {}),
        }
        talk = CodexTalk(thread, turn, session)
        stream, now = CodexStream(outputs=True), CodexDoing()

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                events = talk.follow(record)
                method = str(record.get("method") or "")
                if method in ("item/started", "item/completed"):
                    params = record.get("params") or {}
                    item, within = params.get("item") or {}, talk.within(params)
                    if item.get("type") != "fileChange" and within is not None:
                        kind = method.replace("/", ".")
                        steps = stream(exec_record(kind, item))
                        mark = {"within": within} if within else {}
                        events += [{**step, **mark} for step in steps]
                if talk.within(record.get("params") or {}) == "":
                    events += now(record)
                for event in events:
                    if on_event is not None:
                        on_event(event)

        # One that never answers the first line is of another kind.
        silent = threading.Timer(
            CODEX_HELLO_SECONDS, lambda: None if talk.met else talk.close()
        )
        silent.daemon = True
        start_talk(cwd, talk)
        silent.start()
        try:
            code, stdout, stderr, failure = _stream(
                [
                    command,
                    "app-server",
                    *(home.codex_config() if self.runs_app else []),
                ],
                prompt=prompt,
                cwd=cwd,
                env=env,
                timeout=self.change_timeout,
                on_line=on_line,
                talk=talk,
            )
        finally:
            silent.cancel()
            end_talk(cwd, talk)
        if failure == "missing" or (not failure and not talk.began):
            if stdout or stderr:
                log.warning("codex app-server did not start a turn: %s", talk.error)
            return None
        (log_dir / f"codex-events-{attempt}.jsonl").write_text(stdout, encoding="utf-8")
        if stderr:
            (log_dir / f"stderr-{attempt}.txt").write_text(stderr, encoding="utf-8")
        run = AgentRun(None, usage=talk.usage, session=talk.session)
        if failure == "stopped":
            run.error = STOPPED
            return run
        if failure == "timeout":
            run.error = f"Codex did not answer within {int(self.change_timeout)} s"
            return run
        *before, run.text = talk.answers or [""]
        if schema:
            run.structured = _structured(run.text)
            run.earlier = [found for found in map(_structured, before) if found]
        else:
            run.earlier_text = before
        run.error = talk.error
        if not run.error and not run.text:
            run.error = "Codex returned no answer"
        return run


def _structured(text: str) -> Optional[Dict[str, Any]]:
    """The structured result in Codex's last message."""

    from ..llm.codex_cli import drop_nulls

    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        return drop_nulls(parsed)
    return _last_json_object(text)


_SIGN_IN_CACHE_SECONDS = 60.0
_sign_in_cache: Dict[str, Any] = {}


def _signed_in(agent_id: str, executable: Optional[str]) -> bool:
    """Whether the agent's own CLI says it is signed in (cached briefly)."""

    if not executable:
        return False
    import time

    cached = _sign_in_cache.get(agent_id)
    now = time.monotonic()
    if cached and now - cached[0] < _SIGN_IN_CACHE_SECONDS:
        return cached[1]
    if agent_id == "antigravity":
        from .antigravity import signed_in

        signed = signed_in(executable)
        _sign_in_cache[agent_id] = (now, signed)
        return signed
    argv = (
        [executable, "auth", "status", "--json"]
        if agent_id == "claude-code"
        else [executable, "login", "status"]
    )
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        signed = False
    else:
        if agent_id == "claude-code":
            try:
                signed = bool(json.loads(completed.stdout).get("loggedIn"))
            except (ValueError, AttributeError):
                signed = False
        else:
            said = f"{completed.stdout}\n{completed.stderr}".lower()
            signed = completed.returncode == 0 and "not logged in" not in said
    _sign_in_cache[agent_id] = (now, signed)
    return signed


def detect_agents() -> List[Dict[str, Any]]:
    """The agent CLIs on this machine, in the order the picker shows them."""

    from ..llm.codex_cli import executable as codex_executable
    from . import antigravity

    claude = shutil.which("claude")
    agy = shutil.which(antigravity.executable())
    codex = shutil.which(codex_executable())
    return [
        {
            "id": "claude-code",
            "name": "Claude Code",
            "available": claude is not None,
            "signed_in": _signed_in("claude-code", claude),
            "install": "curl -fsSL https://claude.ai/install.sh | bash",
        },
        {
            "id": "codex",
            "name": "Codex",
            "available": codex is not None,
            "signed_in": _signed_in("codex", codex),
            "install": "npm install -g @openai/codex",
        },
        {
            "id": "antigravity",
            "name": "Antigravity",
            "available": agy is not None,
            "signed_in": _signed_in("antigravity", agy),
            "install": antigravity.INSTALL,
        },
    ]


AGENTS = ("claude-code", "codex", "antigravity")
#: Those that also answer a single question with a structured result and no
#: tools (``codenib.llm``), as the pages that explain and write do.
READERS = ("claude-code", "codex")


def reader_for(agent: str) -> str:
    """Who writes an explanation in a thread or a page that is ``agent``'s."""

    if agent not in AGENTS or agent in READERS:
        return agent
    from ..llm import claude_code, codex_cli

    if not claude_code.available() and codex_cli.available():
        return "codex"
    return "claude-code"


#: A model name as an agent's ``--model`` takes it: an alias or a full id.
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}$")


#: The effort each agent takes: Claude Code's ``--effort`` levels, Codex's
#: ``model_reasoning_effort``.
EFFORTS: Dict[str, Tuple[str, ...]] = {
    "claude-code": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh", "max", "ultra", "persistent"),
    "antigravity": ("none", "low", "medium", "high", "xhigh", "max"),
}


def modes_of(agent: str) -> Tuple[str, ...]:
    """What a change's agent may be told it may do without asking."""

    if agent == "claude-code":
        return MODES
    return ("", "plan", *ASKS) if agent == "antigravity" else ("", "plan")


def agent_for(
    name: str = "claude-code",
    model: str = "",
    effort: str = "",
    plan: bool = False,
    mode: str = "",
) -> Agent:
    """The agent a task runs with; ``model`` and ``effort`` (chosen for the
    task) win over the service's ``CODENIB_TASK_MODEL`` setting. With
    ``plan``, it only plans: it reads, and changes nothing. ``mode``: what
    else it may do without asking (``MODES``)."""

    command = os.environ.get("CODENIB_TASK_AGENT_COMMAND", "").strip()
    if command:
        import shlex

        return CommandAgent(
            shlex.split(command), name="command", change_timeout=_timeouts()[1]
        )
    if model and not MODEL_NAME.match(model):
        raise ValueError(f"not a model name: {model!r}")
    if mode not in modes_of(name):
        raise ValueError(f"{name} has no mode {mode!r}")
    if effort and effort not in EFFORTS.get(name, ()):
        raise ValueError(f"{name} takes no effort {effort!r}")
    question_timeout, change_timeout = _timeouts()
    if name == "codex":
        return Codex(
            model=model or os.environ.get("CODENIB_TASK_CODEX_MODEL") or None,
            effort=effort or None,
            plan=plan,
            timeout=question_timeout,
            change_timeout=change_timeout,
        )
    if name == "antigravity":
        from .antigravity import Antigravity

        return Antigravity(
            model=model or None,
            effort=effort or None,
            plan=plan,
            mode=mode,
            timeout=question_timeout,
            change_timeout=change_timeout,
        )
    model = model or os.environ.get("CODENIB_TASK_MODEL") or ""
    if name != "claude-code":
        raise ValueError(f"no adapter for agent {name!r}")
    budget = os.environ.get("CODENIB_TASK_MAX_BUDGET_USD")
    return ClaudeCode(
        os.environ.get("CODENIB_CLAUDE_EXECUTABLE") or "claude",
        model=model or None,
        effort=effort or None,
        plan=plan,
        mode=mode,
        max_budget_usd=float(budget) if budget else None,
        timeout=question_timeout,
        change_timeout=change_timeout,
    )
