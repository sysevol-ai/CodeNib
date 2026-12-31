# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the person can type after ``/``, and the models a task can run on: as
the agent itself lists them.

Claude Code answers an ``initialize`` request on its ``stream-json`` input
with its slash commands and skills (what each takes and does) and the models
of the person's account. ``claude_offers`` starts it with the very flags a
task runs with, reads that answer and stops it before it asks the model
anything, so the list is what a task's Claude Code will really run. One too
old to answer still names its commands in its ``init`` record. A message that
starts with a command is sent to Claude Code as it is (see ``is_command``),
and Claude Code runs it, as in its own terminal.

``codex exec`` runs no slash commands, but Codex takes a skill named in the
message as ``$name``. ``codex_skills`` lists the skills Codex finds: the
person's (``$CODEX_HOME/skills``) and the repository's (``.agents/skills``,
``.codex/skills``). Its models are those ``codex app-server`` lists for the
account, asked of it before any model runs.

Lists are kept for ``TTL_SECONDS`` per agent and folder.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

TTL_SECONDS = 600.0
PROBE_SECONDS = 20.0

#: Commands a terminal session has that make no sense in the panel.
HIDDEN = frozenset(
    {
        "color",
        "heapdump",
        "focus",
        "rename",
        "workflow-launch-exec",
        "design-consent",
        "design-revoke",
        "auto-mode-setup",
    }
)

#: Built-in commands, said the way the panel shows them.
DESCRIPTIONS: Dict[str, str] = {
    "goal": "Keep working until a condition holds: /goal <condition>",
    "compact": "Summarize the conversation so far to free context",
    "context": "Show what fills the context window",
    "init": "Write a CLAUDE.md that describes this repository",
    "clear": "Forget the conversation so far",
    "model": "Show or set the model",
    "effort": "Show or set the reasoning effort",
    "fast": "Turn fast mode on or off",
    "usage": "Show plan usage",
    "recap": "Recap what this session did",
    "insights": "Report on how sessions went",
    "agents": "List the subagents",
    "list-agents": "List the subagents",
    "mcp": "Show the MCP servers",
    "security-review": "Review the pending changes for security problems",
    "ultrareview": "Deep multi-agent review in the cloud",
    "code-review": "Review the current diff for bugs",
    "simplify": "Clean up the changed code",
    "verify": "Check that a change works",
    "debug": "Debug a problem step by step",
    "advisor": "Ask a stronger model for advice",
    "autocompact": "Turn automatic compaction on or off",
    "output-style": "Set the output style",
    "skill-doctor": "Check the skills for problems",
    "reload-skills": "Read the skills again",
    "reload-plugins": "Read the plugins again",
    "import": "Import from another tool",
    "config": "Show the settings",
}

#: What a command takes, for those that do not say.
HINTS: Dict[str, str] = {"goal": "<condition>"}

#: Commands that set the agent to work, and so hear the person meanwhile. Most
#: others answer by themselves, which Claude Code does only once its input ends.
WORKING = frozenset({"goal"})

_cache: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def is_command(text: str) -> bool:
    """A message that is a slash command: ``/name`` first, then anything."""

    return bool(re.match(r"\A/[A-Za-z][\w:.-]*(?:\s|\Z)", text.lstrip()))


def works(text: str) -> bool:
    """Whether a command keeps the agent at work, as ``/goal <condition>``."""

    name, _, rest = text.strip().partition(" ")
    return name[1:] in WORKING and rest.strip() not in ("", "clear")


def _frontmatter(path: Path) -> Dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return {}
    match = re.match(r"\A---\s*\n(.*?)\n---", text, re.S)
    if not match:
        return {}
    found: Dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("name", "description") and key == key.lstrip():
            found[key.strip()] = value.strip().strip("\"'")
    return found


def _short(text: str, most: int = 140) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= most else text[: most - 3].rstrip() + "…"


def _claude_skill_files(repo: Path) -> Dict[str, Path]:
    """Skill name -> its SKILL.md, for the skills that have one on disk."""

    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", "") or Path.home() / ".claude")
    found: Dict[str, Path] = {}
    for root in (repo / ".claude" / "skills", config / "skills"):
        if root.is_dir():
            for skill in root.glob("*/SKILL.md"):
                found.setdefault(skill.parent.name, skill)
    commands = (repo / ".claude" / "commands", config / "commands")
    for root in commands:
        if root.is_dir():
            for command in root.glob("*.md"):
                found.setdefault(command.stem, command)
    plugins = config / "plugins"
    if plugins.is_dir():
        for skill in plugins.glob("*/*/*/skills/*/SKILL.md"):
            found.setdefault(skill.parent.name, skill)
    return found


def _probe(argv: List[str], cwd: Path) -> Dict[str, Any]:
    """Claude Code's answer to ``initialize``, or its ``init`` record from a
    version that gives none; read before it asks the model."""

    from .agents import _end, agent_env

    try:
        process = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=agent_env(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return {}
    # Asked to end, a launcher (npm's, for Codex) ends the program it started;
    # killed, it leaves that with the pipe that is read here.
    timer = threading.Timer(PROBE_SECONDS, _end, [process])
    timer.start()
    context = {"role": "user", "content": [{"type": "text", "text": "/context"}]}
    asked = {
        "type": "control_request",
        "request_id": "offers",
        "request": {"subtype": "initialize"},
    }

    def write(record: Dict[str, Any]) -> None:
        assert process.stdin is not None
        try:
            process.stdin.write(json.dumps(record) + "\n")
            process.stdin.flush()
        except OSError:
            pass

    try:
        assert process.stdout is not None
        write(asked)
        for line in process.stdout:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            if record.get("type") == "control_response":
                response = record.get("response") or {}
                found = response.get("response")
                if isinstance(found, dict) and found.get("commands"):
                    return found
                write({"type": "user", "message": context})
            if record.get("type") == "system" and record.get("subtype") == "init":
                return record
        return {}
    finally:
        timer.cancel()
        process.kill()
        process.wait()


def _commands(record: Dict[str, Any], repo: Path) -> List[Dict[str, Any]]:
    skills = set(record.get("skills") or [])
    files = _claude_skill_files(repo)
    listed = record.get("commands") or [
        {"name": name} for name in record.get("slash_commands") or []
    ]
    found = []
    for each in listed:
        name = each.get("name") if isinstance(each, dict) else None
        if not isinstance(name, str) or name.startswith("_") or name in HIDDEN:
            continue
        short = name.split(":")[-1]
        says = str(each.get("description") or "")
        description = DESCRIPTIONS.get(name, "") or says
        if not description and short in files:
            description = _frontmatter(files[short]).get("description", "")
        source = str(each.get("source") or "")
        # Its own commands come without a source; "(project)" is said there.
        description = re.sub(r"\s*\((?:project|user|local)\)\s*\Z", "", description)
        skill = name in skills or bool(source) or (says and short in files)
        found.append(
            {
                "name": name,
                "insert": f"/{name}",
                "kind": "skill" if skill else "command",
                "description": _short(description, 700),
                "hint": _short(
                    str(each.get("argumentHint") or "") or HINTS.get(name, "")
                ),
                "aliases": [a for a in each.get("aliases") or [] if isinstance(a, str)],
                "source": source,
            }
        )
    return found


def _models(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The account's models: ``id`` is what ``--model`` takes, "" the default."""

    found = []
    for each in record.get("models") or []:
        value = each.get("value") if isinstance(each, dict) else None
        if not isinstance(value, str) or not value:
            continue
        levels = each.get("supportedEffortLevels") or []
        found.append(
            {
                "id": "" if value == "default" else value,
                "label": str(each.get("displayName") or value),
                "description": str(each.get("description") or ""),
                "efforts": [level for level in levels if isinstance(level, str)],
                #: An earlier one, listed after the others.
                "older": bool(each.get("overflow")),
            }
        )
    return found


def claude_offers(repo: Path, argv: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    """``{"commands": [...], "models": [...]}`` of the person's Claude Code."""

    record = _probe(
        [*argv, "--input-format", "stream-json", "--no-session-persistence"], repo
    )
    return {"commands": _commands(record, repo), "models": _models(record)}


def codex_skills(repo: Path) -> List[Dict[str, str]]:
    home = Path(os.environ.get("CODEX_HOME", "") or Path.home() / ".codex")
    roots = [repo / ".agents" / "skills", repo / ".codex" / "skills", home / "skills"]
    found: Dict[str, Dict[str, str]] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for skill in sorted(root.rglob("SKILL.md")):
            meta = _frontmatter(skill)
            name = meta.get("name") or skill.parent.name
            if name in found:
                continue
            found[name] = {
                "name": name,
                "insert": f"${name}",
                "kind": "skill",
                "description": _short(meta.get("description", "")),
            }
    return list(found.values())


def _codex_list(command: str, cwd: Path) -> List[Dict[str, Any]]:
    """What Codex answers to ``model/list``; [] from one that has no such."""

    from .agents import _end, agent_env

    try:
        process = subprocess.Popen(
            [command, "app-server"],
            cwd=str(cwd),
            env=agent_env(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return []
    # Asked to end, a launcher (npm's, for Codex) ends the program it started;
    # killed, it leaves that with the pipe that is read here.
    timer = threading.Timer(PROBE_SECONDS, _end, [process])
    timer.start()

    def write(record: Dict[str, Any]) -> None:
        assert process.stdin is not None
        try:
            process.stdin.write(json.dumps(record) + "\n")
            process.stdin.flush()
        except OSError:
            pass

    client = {"name": "codenib", "title": "CodeNib", "version": "1"}
    hello = {"clientInfo": client, "capabilities": None}
    try:
        write({"id": "hello", "method": "initialize", "params": hello})
        assert process.stdout is not None
        for line in process.stdout:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            if record.get("id") == "hello":
                write({"method": "initialized"})
                write({"id": "models", "method": "model/list", "params": {}})
            if record.get("id") == "models":
                found = (record.get("result") or {}).get("data")
                return [m for m in found or [] if isinstance(m, dict)]
        return []
    finally:
        timer.cancel()
        process.kill()
        process.wait()


def codex_models(repo: Path) -> List[Dict[str, Any]]:
    """The models of the person's Codex account, as ``_models`` gives them."""

    from ..llm.codex_cli import executable

    found = []
    default: List[str] = []
    for each in _codex_list(executable(), repo):
        name = each.get("model") or each.get("id")
        if not isinstance(name, str) or not name or each.get("hidden"):
            continue
        efforts = [
            str(level["reasoningEffort"])
            for level in each.get("supportedReasoningEfforts") or []
            if isinstance(level, dict) and level.get("reasoningEffort")
        ]
        if each.get("isDefault"):
            default = efforts
        found.append(
            {
                "id": name,
                "label": str(each.get("displayName") or name),
                "description": str(each.get("description") or ""),
                "efforts": efforts,
                "older": bool(each.get("upgrade")),
            }
        )
    if not found:
        return []
    first = {
        "id": "",
        "label": "Default",
        "description": "The model Codex is set to use",
        "efforts": default or found[0]["efforts"],
        "older": False,
    }
    return [first, *found]


def agent_commands(agent: str, repo: Path) -> Dict[str, Any]:
    """``{"agent", "commands", "models"}``, as the agent lists them here."""

    key = (agent, str(repo))
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL_SECONDS:
            return hit[1]
    offers: Dict[str, Any] = {"commands": [], "models": []}
    if agent == "codex":
        offers = {"commands": codex_skills(repo), "models": codex_models(repo)}
    elif agent == "antigravity":
        from .agents import EFFORTS
        from .antigravity import models

        offers["models"] = models(repo, list(EFFORTS[agent]))
    else:
        from .agents import ClaudeCode, agent_for, work_for

        made = agent_for("claude-code")
        work_for(made, repo)
        if isinstance(made, ClaudeCode):
            argv = made._argv(system="", schema=None, edit=True)
            offers = claude_offers(repo, argv)
    answer = {"agent": agent, **offers}
    if offers["models"] or (agent != "codex" and offers["commands"]):
        with _cache_lock:
            _cache[key] = (now, answer)
    return answer
