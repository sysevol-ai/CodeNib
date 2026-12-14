# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Run the person's own coding agent headless on one task.

CodeNib starts the agent itself with a prompt that already holds the
annotations and their context, so nothing depends on the agent choosing to
call a tool. The agent returns its results as structured output checked
against a JSON schema.

Claude Code runs in restricted mode: no MCP servers and no settings of the
person's own. A question gets Read, Grep and Glob. A change adds Edit, Write
and the shell, and runs in a worktree of its own in Claude Code's ``auto``
permission mode: it can run the tests and other commands, as in a terminal,
while Claude Code's own checks refuse what is risky, since nobody is there to
approve a prompt. ``CODENIB_TASK_SHELL=0`` takes the shell away again (with
``acceptEdits``); ``CODENIB_TASK_PERMISSION_MODE`` picks another mode.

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
import tempfile
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from .events import ClaudeStream, CodexStream, OnEvent, parse_lines

log = logging.getLogger(__name__)

READ_TOOLS = "Read,Grep,Glob"
EDIT_TOOLS = "Read,Grep,Glob,Edit,Write"
#: A change in the person's own worktree may also run commands.
CODE_TOOLS = EDIT_TOOLS + ",Bash"
#: The error of a run the person stopped.
STOPPED = "stopped by you"


def _flag(name: str, default: str) -> str:
    return os.environ.get(name, default).strip().lower()


def task_shell() -> bool:
    """Whether a change's agent may run commands in its worktree."""

    return _flag("CODENIB_TASK_SHELL", "1") not in ("0", "false", "no", "off")


#: Added to the instructions of a change's first turn in plan-first mode.
PLAN_FIRST = (
    "Plan first: do not change any file in this turn. Read what you need, "
    "then reply with a short, numbered plan of the change: the files and "
    "what you would do in each. The person reads it and tells you to go "
    "ahead, or what to do differently, in their next message."
)


#: Added to a plan whose agent will lead others once told to go ahead.
PLAN_LEAD = (
    "Once told to go ahead you may hand parts of the work to other agents, each "
    "in a git worktree of its own, and merge what they did. Say in the plan which "
    "parts you would hand out, if any, and which you would do yourself."
)

#: Added to the instructions of a change whose agent leads others.
LEAD = """\
You lead this work: you may hand parts of it to other agents with the \
codenib_lead tools. Each task you start runs in its own git worktree, made \
from yours, and changes nothing in yours until you merge it.

- Decide first whether to split at all. Do a small or tightly coupled request \
yourself. Split when parts are independent, when one part can be checked \
before the next builds on it, or when a second agent should review the work.
- Start tasks together only when they touch different files. Start a task that \
builds on another after you merged that one.
- The agents do not see this conversation. Put everything they need in the \
instructions, including names and signatures two parts must agree on.
- Wait with wait_for_tasks. Read a task's answer, tests and diff before you \
merge it. Send it back with message_task when it is wrong or unfinished.
- Once everything is merged, check the whole in your worktree: run the tests, \
and look for parts that merged cleanly but do not fit together.
- Before you end, every task must be merged, stopped or explained. The person \
reviews one change, yours. In your answer say what each task did and what \
you left out.
- If you were cut off and start again, call list_tasks first."""

#: The longest a lead may run (``CODENIB_LEAD_TIMEOUT_SECONDS``): most of it
#: is spent waiting for its tasks.
LEAD_TIMEOUT_SECONDS = 4 * 3600.0


@dataclass(frozen=True)
class LeadLink:
    """Where a lead's tools reach the Wiki, and the key for this lead alone."""

    url: str
    token: str

    def config(self) -> str:
        """``--mcp-config`` JSON that starts ``lead_server.py``.

        The key is named, not written: a command line is readable by every
        process on the machine. Claude Code fills it in from its environment.
        """

        import sys

        server = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-I", str(Path(__file__).with_name("lead_server.py"))],
            "env": {
                "CODENIB_LEAD_URL": self.url,
                "CODENIB_LEAD_TOKEN": "${CODENIB_LEAD_TOKEN}",
            },
        }
        return json.dumps(
            {"mcpServers": {"codenib_lead": server}}, separators=(",", ":")
        )


def lead_timeout() -> float:
    try:
        return max(60.0, float(os.environ.get("CODENIB_LEAD_TIMEOUT_SECONDS", "")))
    except ValueError:
        return LEAD_TIMEOUT_SECONDS


def task_permission_mode() -> str:
    explicit = os.environ.get("CODENIB_TASK_PERMISSION_MODE", "").strip()
    return explicit or ("auto" if task_shell() else "acceptEdits")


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

    # The Wiki keeps the repository's memory index; building one for each
    # task's worktree would hold up every tool call until the hook gave up.
    # The hook runs in the worktree: PYTHONSAFEPATH keeps the modules there
    # (CodeNib's own source, when that is the repository) out of its way.
    prefix = ["env", f"{READ_ONLY_ENV}=1", "PYTHONSAFEPATH=1"]
    path = os.environ.get("PYTHONPATH")
    if path:
        prefix.append(f"PYTHONPATH={path}")
    prefix += [sys.executable, "-m", "codenib", "work", "hook"]
    hooks: Dict[str, Any] = {}
    for name, (event, matcher) in _WORK_HOOKS.items():
        command = shlex.join(prefix + [event, "--agent", "claude"])
        entry: Dict[str, Any] = {
            "hooks": [{"type": "command", "command": command, "timeout": 30}]
        }
        if matcher:
            entry["matcher"] = matcher
        hooks[name] = [entry]
    return json.dumps({"hooks": hooks}, separators=(",", ":"))


# How to stop each agent running now, by its working directory: a change has a
# worktree of its own.
_LIVE_RUNS: Dict[str, Callable[[], None]] = {}
_LIVE_LOCK = threading.Lock()


@contextmanager
def live_run(cwd: Path | str, stop: Callable[[], None]) -> Iterator[None]:
    """While this lasts, ``stop_agent(cwd)`` calls ``stop``."""

    key = str(Path(cwd).resolve())
    with _LIVE_LOCK:
        _LIVE_RUNS[key] = stop
    try:
        yield
    finally:
        with _LIVE_LOCK:
            if _LIVE_RUNS.get(key) is stop:
                del _LIVE_RUNS[key]


def stop_agent(cwd: Path | str) -> bool:
    """Stop the agent running in ``cwd``; whether one was running."""

    key = str(Path(cwd).resolve())
    with _LIVE_LOCK:
        stop = _LIVE_RUNS.get(key)
    if stop is None:
        return False
    stop()
    return True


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


DEFAULT_TIMEOUT_SECONDS = 900.0
#: Kept from an agent: the person's GitHub credentials, and the key of the
#: local Wiki's own routes (``web.tokens.TOKEN_ENV``), which would let it act
#: there as the person does.
_SECRET_ENV = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GH_ENTERPRISE_TOKEN",
    "CODENIB_LOCAL_SESSION_TOKEN",
)


@dataclass
class AgentRun:
    structured: Optional[Dict[str, Any]]
    text: str = ""
    error: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    #: The agent session this run saved or continued; empty when none was saved.
    session: str = ""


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


def agent_env() -> Dict[str, str]:
    env = dict(os.environ)
    for name in _SECRET_ENV:
        env.pop(name, None)
    return env


def _last_json_object(text: str) -> Optional[Dict[str, Any]]:
    decoder = json.JSONDecoder()
    found = None
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except ValueError:
            continue
        if isinstance(value, dict):
            found = value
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

    result = None
    for record in parse_lines(stdout.splitlines()):
        if record.get("type") == "result":
            result = record
    if result is None:
        return parse_claude_output(stdout)
    return _from_result(result)


def _from_result(result: Dict[str, Any]) -> AgentRun:
    usage = result.get("usage") or {}
    tokens_in = sum(
        int(usage.get(key) or 0)
        for key in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
    )
    # This run's own tokens. ``modelUsage`` counts from the session's start:
    # added up over the runs of a session that goes on, it would count the
    # earlier ones again.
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
    if result.get("is_error") or result.get("subtype") not in (None, "success"):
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
    )


def add_usage(total: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(total)
    for key, value in run.items():
        merged[key] = (merged.get(key) or 0) + value
    if "cost_usd" in merged:
        merged["cost_usd"] = round(float(merged["cost_usd"]), 6)
    return merged


def _stream(
    argv: Sequence[str],
    *,
    prompt: str,
    cwd: Path,
    env: Dict[str, str],
    timeout: float,
    on_line: Callable[[str], None],
) -> Tuple[Optional[int], str, str, str]:
    """Run ``argv`` with ``prompt`` on stdin, handing on each line it prints.

    Returns the exit status, stdout, stderr and ``""``, ``"missing"`` (not
    installed), ``"timeout"`` (ended after ``timeout`` seconds) or
    ``"stopped"`` (ended by ``stop_agent``).
    """

    try:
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
    except FileNotFoundError:
        return None, "", "", "missing"
    timed_out = threading.Event()
    stopped = threading.Event()

    def kill() -> None:
        timed_out.set()
        _end(process)

    def stop() -> None:
        stopped.set()
        _end(process)

    errors: List[str] = []

    def drain() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            errors.append(line)

    def feed() -> None:
        assert process.stdin is not None
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except OSError:  # it exited before reading all of it
            pass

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
        with live_run(cwd, stop):
            for line in process.stdout:
                lines.append(line)
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001 - following must not stop it
                    log.exception("could not record an event of the agent")
            process.wait()
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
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


#: ``session`` of ``new:<uuid>`` starts a saved session with that id.
NEW_SESSION = "new:"


def _session_flags(session: Optional[str]) -> Tuple[List[str], str]:
    """Claude Code's session flags, and the id a new session will have.

    ``None``: save nothing. ``""``: start a saved session. An id: resume it.
    """

    if session is None:
        return ["--no-session-persistence"], ""
    if session.startswith(NEW_SESSION):
        # A new session whose id the caller chose, so it can be resumed even
        # when this process does not live to record it.
        fresh = session[len(NEW_SESSION) :]
        return ["--session-id", fresh], fresh
    if session:
        return ["--resume", session], session
    fresh = str(uuid.uuid4())
    return ["--session-id", fresh], fresh


class _ProcessAgent:
    name = "agent"
    label = "The agent"
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    #: Whether the command line takes Claude Code's session flags.
    session_flags = True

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
        """Run once; ``session`` as in ``_session_flags``, events to ``on_event``."""

        attempt = _write_prompt(log_dir, system, prompt)
        flags, session_id = _session_flags(session)
        argv = self._argv(system=system, schema=schema, edit=edit)
        if self.session_flags:
            argv += flags
        env = agent_env()
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        env.update(
            self._extra_env(
                system=system,
                schema=schema,
                session=session_id,
                resume=bool(session) and not session.startswith(NEW_SESSION),
            )
        )
        stream = ClaudeStream()
        seen = [False]

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                seen[0] = True
                for event in stream(record):
                    if on_event is not None:
                        on_event(event)

        code, stdout, stderr, failure = _stream(
            argv,
            prompt=prompt,
            cwd=cwd,
            env=env,
            timeout=self.timeout,
            on_line=on_line,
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
                error=f"the agent ran longer than {int(self.timeout)} s",
                session=kept,
            )
        run = parse_claude_stream(stdout)
        run.session = kept
        if code != 0 and not run.error:
            run.error = (
                stderr.strip().splitlines()[-1]
                if stderr.strip()
                else f"the agent exited with status {code}"
            )
        return run


class ClaudeCode(_ProcessAgent):
    """``claude -p`` in restricted mode, streaming, with structured output.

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
        lead: Optional[LeadLink] = None,
        max_budget_usd: Optional[float] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ):
        self.executable = executable
        self.model = model
        self.effort = effort
        self.plan = plan
        self.lead = lead
        self.max_budget_usd = max_budget_usd
        self.timeout = timeout

    def _argv(
        self, *, system: str, schema: Optional[Dict[str, Any]], edit: bool
    ) -> List[str]:
        if self.plan:
            # Plan first: this turn may only read; the plan is its answer.
            edit = False
            more = [PLAN_FIRST, PLAN_LEAD] if self.lead else [PLAN_FIRST]
        elif edit:
            more = [LEAD] if self.lead else []
        else:
            more = []
        system = "\n\n".join(part for part in (system, *more) if part)
        tools = READ_TOOLS
        if edit:
            tools = CODE_TOOLS if task_shell() else EDIT_TOOLS
        # stream-json needs --verbose with -p; the final ``result`` record
        # still carries ``structured_output`` when --json-schema is given.
        argv = [self.executable, "-p", "--output-format", "stream-json", "--verbose"]
        if schema:
            argv += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
        argv += [
            "--restricted",
            "--tools",
            tools,
            "--strict-mcp-config",
            "--permission-prompts",
            "none",
            "--append-system-prompt",
            system,
        ]
        if edit:
            if self.lead:
                argv += ["--mcp-config", self.lead.config()]
                argv += ["--allowedTools", "mcp__codenib_lead"]
            argv += ["--permission-mode", task_permission_mode()]
            settings = work_hooks_settings()
            if settings:
                argv += ["--settings", settings]
        if self.model:
            argv += ["--model", self.model]
        if self.effort:
            argv += ["--effort", self.effort]
        if self.max_budget_usd:
            argv += ["--max-budget-usd", str(self.max_budget_usd)]
        return argv

    def _extra_env(self, **_: Any) -> Dict[str, str]:
        if not self.lead or self.plan:
            return {}
        from .lead_server import MAX_WAIT

        return {
            "CODENIB_LEAD_TOKEN": self.lead.token,
            # One wait_for_tasks call is quiet for as long as it waits.
            "MCP_TOOL_TIMEOUT": str((MAX_WAIT + 60) * 1000),
        }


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
    ):
        self.command = list(argv)
        self.name = name
        self.label = name
        self.timeout = timeout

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
    ):
        self.model = model
        self.effort = effort
        self.plan = plan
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
        from ..llm.codex_cli import (
            _failure,
            _usage,
            drop_nulls,
            executable,
            strict_schema,
        )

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
        env = agent_env()
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        stream = CodexStream()

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                for event in stream(record):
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
            if self.model:
                argv += ["--model", self.model]
            if self.effort:
                argv += ["-c", f"model_reasoning_effort={json.dumps(self.effort)}"]
            if session:
                argv.append(session)
            argv.append("-")
            code, stdout, stderr, failure = _stream(
                argv,
                prompt=text_in,
                cwd=cwd,
                env=env,
                timeout=self.timeout,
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
                error=f"Codex did not answer within {int(self.timeout)} s",
                session=kept,
            )
        structured = None
        if schema and text:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                structured = drop_nulls(parsed)
        if structured is None and schema:
            structured = _last_json_object(text)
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

    claude = shutil.which("claude")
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
    ]


#: The agents a person picks from; a lead may also use ``acp.WORKERS``.
AGENTS = ("claude-code", "codex")


#: A model name as an agent takes it: an alias, a full id or, for opencode,
#: ``provider/model``.
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,127}$")


#: The effort each agent takes: Claude Code's ``--effort`` levels, Codex's
#: ``model_reasoning_effort``.
EFFORTS: Dict[str, Tuple[str, ...]] = {
    "claude-code": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high"),
}


def agent_for(
    name: str = "claude-code",
    model: str = "",
    effort: str = "",
    plan: bool = False,
    lead: Optional[LeadLink] = None,
) -> Agent:
    """The agent a task runs with; ``model`` and ``effort`` (chosen for the
    task) win over the service's ``CODENIB_TASK_MODEL`` setting. With
    ``plan``, it only plans: it reads, and changes nothing. With ``lead``, it
    may start tasks of its own, though not while it plans; only Claude Code
    takes that."""

    command = os.environ.get("CODENIB_TASK_AGENT_COMMAND", "").strip()
    if command:
        import shlex

        return CommandAgent(shlex.split(command), name="command")
    if model and not MODEL_NAME.match(model):
        raise ValueError(f"not a model name: {model!r}")
    if effort and effort not in EFFORTS.get(name, ()):
        raise ValueError(f"{name} takes no effort {effort!r}")
    if name == "codex":
        return Codex(
            model=model or os.environ.get("CODENIB_TASK_CODEX_MODEL") or None,
            effort=effort or None,
            plan=plan,
        )
    from .acp import HARNESSES, AcpAgent

    if name in HARNESSES and not plan and lead is None:
        return AcpAgent(HARNESSES[name], model=model or None)
    model = model or os.environ.get("CODENIB_TASK_MODEL") or ""
    if name != "claude-code":
        raise ValueError(f"no adapter for agent {name!r}")
    budget = os.environ.get("CODENIB_TASK_MAX_BUDGET_USD")
    return ClaudeCode(
        os.environ.get("CODENIB_CLAUDE_EXECUTABLE") or "claude",
        model=model or None,
        effort=effort or None,
        plan=plan,
        lead=lead,
        max_budget_usd=float(budget) if budget else None,
        timeout=lead_timeout() if lead and not plan else DEFAULT_TIMEOUT_SECONDS,
    )
