# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Google Antigravity's ``agy`` as a task's agent, over ``agy acp``.

It runs with the person's own sign-in and settings, and speaks the Agent
Client Protocol (``acp``). On a Mac the whole agent runs in the system's
sandbox (``confine``): a change writes only in its worktree, a question or a
plan writes nothing in the repository, and within that it is not asked about.
Its own *Auto* mode is not used there, because that puts a second sandbox
around each command, which macOS refuses inside the first.

Elsewhere ``agy`` decides itself: a change runs in its *Auto* mode and a
question in its default one. What it asks leave for is refused then, since
nobody is there to answer, and that ends its turn.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

from ..control import home
from . import confine
from .acp import AUTH_REQUIRED, AcpStream, AcpTalk, _paths, command_of, server_of
from .agents import (
    ASKS,
    CHANGE_TIMEOUT_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    NEW_SESSION,
    PLAN_FIRST,
    STOPPED,
    AgentRun,
    _change_env,
    _stream,
    _structured,
    _write_prompt,
    agent_env,
    task_shell,
)
from .events import OnEvent, parse_lines
from .live_input import end_talk, start_talk

log = logging.getLogger(__name__)

SIGN_IN = "agy login"
INSTALL = "curl -fsSL https://antigravity.google/cli/install.sh | bash"
#: How long ``agy models`` may take: it asks Google.
MODELS_SECONDS = 20.0

_IN_REPLY = (
    "Write what the person should read in your reply itself, in full: they do "
    "not see an artifact or any other file you write outside the repository."
)
_CONFINED = (
    "Only your working directory and temporary folders can be written here, not "
    "even the git directory: do not commit, and do not work around a refusal."
)
_READ_ONLY = (
    "Nothing in the repository can be written in this turn. Commands that only "
    "read run as usual."
)
#: Its turn ends at the first step it is refused.
_NO_SHELL = "You cannot run commands in this turn: do not try to."
_AS_JSON = (
    "End your reply with one JSON object in a ```json block, and write nothing "
    "after it. The program reads only that. It must match this JSON Schema:\n"
)

#: ``[calc.py](file:///…/calc.py#L1-L2)``, as it names code.
_LINK = re.compile(r"\[([^\]\n]+)\]\(file://([^)\s#]+)(?:#L(\d+)(?:-L?(\d+))?)?\)")
#: The result a reply ends with, whole or still being written.
_JSON_END = re.compile(r"(?:\A|\n)[ \t]*(?:```(?:json)?[ \t]*\n\s*)?\{.*\Z", re.DOTALL)


def executable() -> str:
    return os.environ.get("CODENIB_ANTIGRAVITY_EXECUTABLE") or "agy"


def data_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def _own_files(path: str) -> bool:
    """Whether a file is Antigravity's own business, not the repository's."""

    return Path(os.path.realpath(path)).is_relative_to(
        os.path.realpath(Path.home() / ".gemini")
    )


def tidy_links(text: str, cwd: Path) -> str:
    """Name code as ``path:line``, as the app does, not as a link to a file
    in a worktree that will be gone."""

    root = os.path.realpath(cwd)

    def named(found: "re.Match[str]") -> str:
        label, path, first, last = found.groups()
        real = os.path.realpath(unquote(path))
        if not real.startswith(root + os.sep):
            return found.group(0)
        name = os.path.relpath(real, root)
        lines = f":{first}" if first else ""
        lines += f"-{last}" if first and last and last != first else ""
        plain = label.strip("`")
        if plain in (name, os.path.basename(name)) or plain.startswith(name + ":"):
            return f"`{name}{lines}`"
        return f"{label} (`{name}{lines}`)"

    return _LINK.sub(named, text)


class Antigravity:
    """``agy acp`` on the person's own sign-in.

    ``mode`` as in ``agents.ASKS``: it then asks the person, in the
    conversation, for what it may not do by itself.
    """

    name = "antigravity"
    label = "Antigravity"

    def __init__(
        self,
        *,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        plan: bool = False,
        mode: str = "",
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        change_timeout: float = CHANGE_TIMEOUT_SECONDS,
    ):
        self.model = model
        self.effort = effort
        self.plan = plan
        self.mode = mode
        self.timeout = timeout
        self.change_timeout = change_timeout
        #: It works for the person at this machine, as in their terminal.
        self.trusted = False
        #: It is CodeNib itself: it has the app's tools (``control/home.py``).
        self.runs_app = False

    # --- What it may do ----------------------------------------------------------

    def _confines(self) -> bool:
        # The app's tools start services for other projects, which would live on
        # in a sandbox made for this one.
        return confine.available() and not self.runs_app

    def _own_mode(self, edit: bool, asks: bool) -> str:
        """The mode of its own that it runs in."""

        if asks:
            return "default" if self.mode == "manual" else "accept-edits"
        if self._confines():
            return "accept-edits"
        if edit and task_shell():
            return "auto"
        return "accept-edits" if edit else "default"

    def _may(
        self, call: Dict[str, Any], cwd: Path, edit: bool, asks: bool
    ) -> Optional[bool]:
        """Whether it may do what it asks leave for; None: the person says."""

        if self.runs_app and server_of(call) == home.SERVER:
            return True
        if command_of(call) and not (task_shell() if edit else self._confines()):
            return False
        if asks:
            return None
        if self._confines():
            return True  # the sandbox holds, and a refusal would end its turn
        if call.get("kind") in ("read", "search", "think"):
            return True
        paths = _paths(call)
        if not edit or call.get("kind") not in ("edit", "delete", "move") or not paths:
            return False
        root = Path(cwd).resolve()
        return all((root / path).resolve().is_relative_to(root) for path in paths)

    def _notes(self, edit: bool, schema: Optional[Dict[str, Any]]) -> List[str]:
        notes = [_IN_REPLY]
        if self._confines():
            notes.append(_CONFINED if edit else _READ_ONLY)
        if not (task_shell() if edit else self._confines()):
            notes.append(_NO_SHELL)
        if schema:
            notes.append(_AS_JSON + json.dumps(schema))
        return notes

    def _argv(self, cwd: Path, edit: bool) -> List[str]:
        argv = [executable(), "acp"]
        if not self._confines():
            return argv
        data = data_dir()
        kept = [data / "settings.json", data / "bin"]
        return confine.confined(argv, cwd, edit=edit, data=[data], kept=kept)

    def _servers(self) -> List[Dict[str, Any]]:
        if not self.runs_app:
            return []
        run, *args = home.command()
        env = [{"name": k, "value": v} for k, v in home.environment().items()]
        return [{"name": home.SERVER, "command": run, "args": args, "env": env}]

    # --- A run -------------------------------------------------------------------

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
        """Run to an end. ``session``: None keeps none, "" starts one that a
        later run can go on with, an id goes on with that."""

        if self.plan:
            # Plan first: this turn may only read; the plan is its answer.
            edit = False
            system = f"{system}\n\n{PLAN_FIRST}" if system else PLAN_FIRST
        attempt = _write_prompt(log_dir, system, prompt)
        if session and session.startswith(NEW_SESSION):
            session = ""  # it names its own sessions
        talks = edit and session is not None
        asks = talks and self.mode in ASKS
        # What may be done changes from turn to turn; the rest it has heard.
        words = [*([] if session else [system]), *self._notes(edit, schema), prompt]
        env = agent_env(cwd)
        env["CODENIB_TASK_EDIT"] = "1" if edit else "0"
        if edit:
            _change_env(env)
        if self._confines():
            env.update(confine.caches())

        def tidy(text: str) -> str:
            text = tidy_links(text, cwd)
            return _JSON_END.sub("", text) if schema else text

        stream = AcpStream(tidy=tidy, hidden=_own_files)
        talk = AcpTalk(
            str(Path(cwd).resolve()),
            stream,
            session=session or "",
            settings={
                "model": self.model or "",
                "thought_level": self.effort or "",
                "mode": self._own_mode(edit, asks),
            },
            permit=lambda call: self._may(call, cwd, edit, asks),
            servers=self._servers(),
        )

        def on_line(line: str) -> None:
            for record in parse_lines([line]):
                full = stream.context
                for event in talk.follow(record):
                    if on_event is not None:
                        on_event(event)
                if stream.context != full:
                    self._note_session(talk, stream, cwd, log_dir, attempt)

        missing = (
            f"{executable()} is not installed; install Antigravity with `{INSTALL}`"
        )
        if shutil.which(executable(), path=env.get("PATH")) is None:
            return AgentRun(None, error=missing)  # the sandbox would not say so
        timeout = self.change_timeout if edit else self.timeout
        argv = self._argv(cwd, edit)
        if talks:
            start_talk(cwd, talk)
        try:
            code, stdout, stderr, failure = _stream(
                argv,
                prompt="\n\n".join(word for word in words if word),
                cwd=cwd,
                env=env,
                timeout=timeout,
                on_line=on_line,
                talk=talk,
            )
        finally:
            if talks:
                end_talk(cwd, talk)
        if failure == "missing":
            return AgentRun(None, error=missing)
        (log_dir / f"acp-events-{attempt}.jsonl").write_text(stdout, encoding="utf-8")
        if stderr:
            (log_dir / f"stderr-{attempt}.txt").write_text(stderr, encoding="utf-8")
        run = AgentRun(
            None,
            text=tidy_links(stream.text, cwd),
            usage=dict(talk.usage),
            session=talk.session if session is not None else "",
        )
        before = [tidy_links(text, cwd) for text in talk.earlier]
        if schema:
            run.structured = _structured(run.text)
            run.earlier = [found for found in map(_structured, before) if found]
        else:
            run.earlier_text = before
        if failure == "stopped":
            run.error = STOPPED
        elif failure == "timeout":
            run.error = f"Antigravity ran longer than {int(timeout)} s"
        elif talk.reason and talk.refused and not run.text:
            # A refusal ends its turn without a word. That is no failure, and
            # trying again would only ask the same.
            run.text = f"I was not allowed to do this, and stopped: {talk.refused[-1]}"
        else:
            run.error = self._why(talk, run.text, stderr, code)
        return run

    def _note_session(
        self, talk: AcpTalk, stream: AcpStream, cwd: Path, log_dir: Path, attempt: int
    ) -> None:
        """What the app shows of the session (``session.session_view``)."""

        from .session import SessionInfo

        info = SessionInfo()
        info.data.update(
            model=str(talk.options.get("model") or ""),
            version=talk.version,
            cwd=str(cwd),
            context=stream.context,
            window=stream.window,
            calls=dict(stream.calls),
        )
        try:
            info.save(log_dir, attempt)
        except OSError:  # only shown to the person
            pass

    def _why(self, talk: AcpTalk, text: str, stderr: str, code: Optional[int]) -> str:
        """Why the run did not do what it was for; "" when it did."""

        if talk.code == AUTH_REQUIRED:
            return f"Antigravity is not signed in; run `{SIGN_IN}` in a terminal"
        if talk.error:
            return f"Antigravity: {talk.error}"
        if not talk.reason:  # it ended before it answered
            last = stderr.strip().splitlines()[-1:] or [f"it exited with status {code}"]
            return f"Antigravity ended early: {last[0][:300]}"
        if talk.reason in ("max_tokens", "max_turn_requests", "refusal", "cancelled"):
            return f"Antigravity ended early ({talk.reason.replace('_', ' ')})"
        return "" if text else "Antigravity returned no answer"


# --- What it offers --------------------------------------------------------------


def signed_in(command: str) -> bool:
    """Whether ``agy`` says it is signed in (``agy login --status``)."""

    try:
        done = subprocess.run(
            [command, "login", "--status"],
            capture_output=True,
            timeout=10,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def read_models(text: str, efforts: List[str]) -> List[Dict[str, Any]]:
    """The models ``agy models`` lists. It names each once for every effort,
    ``gemini-x-high<tab>Gemini X (High)``; here an effort is a choice of its own."""

    found: Dict[str, Dict[str, Any]] = {}
    for line in text.splitlines():
        ident, tab, label = line.partition("\t")
        if not tab or not re.fullmatch(r"[A-Za-z0-9][\w.:-]*", ident):
            continue
        base, _, effort = ident.rpartition("-")
        if not base or effort not in efforts:
            base, effort = ident, ""
        else:
            label = re.sub(r"\s*\([^()]*\)\s*$", "", label)
        model = found.setdefault(
            base,
            {
                "id": base,
                "label": label.strip(),
                "description": "",
                "efforts": [],
                "older": False,
            },
        )
        if effort and effort not in model["efforts"]:
            model["efforts"].append(effort)
    for model in found.values():
        model["efforts"].sort(key=efforts.index)
    return list(found.values())


def models(repo: Path, efforts: List[str]) -> List[Dict[str, Any]]:
    """The models of the person's account, as ``commands`` gives them."""

    command = shutil.which(executable())
    if command is None:
        return []
    try:
        done = subprocess.run(
            [command, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=MODELS_SECONDS,
            check=False,
            stdin=subprocess.DEVNULL,
            cwd=str(repo),
            env=agent_env(repo),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = read_models(done.stdout, efforts) if done.returncode == 0 else []
    if not found:
        return []
    first = {
        "id": "",
        "label": "Default",
        "description": "The model Antigravity is set to use",
        "efforts": found[0]["efforts"],
        "older": False,
    }
    return [first, *found]
