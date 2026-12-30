# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The things ``codenib app`` can do, each one a function that returns text.

The command line prints it and the MCP server hands it to an agent, so both say
the same. A thread is named ``<project>#<id>``: enough to use it again from
anywhere, and what the app's window turns into a link.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .services import HEADER, ControlError, Service, find, open_project, running

#: Longest one call waits, so that a client's own limit does not cut it off.
MAX_WAIT = 600.0
_NAMES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
}
_AGENTS = {
    "claude": "claude-code",
    "claude code": "claude-code",
    "claude-code": "claude-code",
    "codex": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
}


def agent_id(name: str) -> str:
    found = _AGENTS.get(name.strip().lower())
    if found is None:
        raise ControlError(f"no agent {name!r}; use claude, codex or antigravity")
    return found


def _call(
    service: Service,
    path: str = "",
    body: Optional[Dict[str, Any]] = None,
    *,
    post: bool = False,
) -> Dict[str, Any]:
    repo = urllib.parse.quote(service.repo_id, safe="")
    data = json.dumps(body or {}).encode() if post or body is not None else None
    request = urllib.request.Request(
        f"{service.api}/api/control/{repo}{path}",
        data=data,
        headers={HEADER: service.key, "Content-Type": "application/json"},
    )
    # The service is on this machine: a proxy set for the network is not asked.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=60) as answer:
            return json.loads(answer.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise ControlError(str(detail or f"CodeNib answered {exc.code}")) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ControlError(f"{service.name} does not answer: {exc}") from exc


def split(thread: str, project: str = "") -> Tuple[Service, str]:
    """The project and the id in ``<project>#<id>``, or in a bare id."""

    where, mark, ident = thread.strip().rpartition("#")
    if not mark or not where:
        where, ident = project, thread.strip().lstrip("#")
    if where:
        return find(where), ident
    there = running()
    if len(there) > 1:
        holds = []
        for service in there:
            threads = _call(service).get("threads") or []
            if any(t["id"].lower().endswith(ident.lower()) for t in threads):
                holds.append(service)
        if len(holds) == 1:
            return holds[0], ident
    return find(""), ident


def _ref(service: Service, thread: Dict[str, Any]) -> str:
    return f"{service.name}#{thread['short']}"


def _line(service: Service, t: Dict[str, Any]) -> str:
    agent = _NAMES.get(t["agent"], t["agent"])
    model = f" {t['model']}" if t.get("model") else ""
    doing = f" ({t['doing']})" if t.get("doing") else ""
    came = f", from #{t['parent']}" if t.get("parent") else ""
    return (
        f"{_ref(service, t)}  {t['title']}  [{agent}{model}{came}] {t['state']}{doing}"
    )


def projects() -> str:
    there = running()
    if not there:
        return "No project is open in CodeNib."
    lines = []
    for service in there:
        try:
            state = _call(service)
        except ControlError as exc:
            lines.append(f"{service.name}  {service.path}  ({exc})")
            continue
        working = sum(1 for t in state["threads"] if t["working"])
        ready = ", ".join(a["name"] for a in state["agents"] if a["ready"])
        lines.append(
            f"{service.name}  {service.path}\n"
            f"  {len(state['threads'])} threads, {working} working. "
            f"Agents ready: {ready or 'none'}."
        )
    return "\n".join(lines)


def open_(what: str) -> str:
    service = open_project(what)
    return f"Open: {service.name}  {service.path}"


def threads(project: str = "") -> str:
    there = [find(project)] if project else running()
    if not there:
        return "No project is open in CodeNib."
    lines: List[str] = []
    for service in there:
        lines += [_line(service, t) for t in _call(service)["threads"][:30]]
    return "\n".join(lines) or "No threads yet."


def start(
    text: str,
    project: str = "",
    *,
    agent: str = "claude",
    model: str = "",
    effort: str = "",
    plan: bool = False,
    parent: str = "",
) -> str:
    if parent:
        service, parent = split(parent, project)
        if project and find(project) != service:
            raise ControlError("a thread goes on only within its own project")
    else:
        service = find(project)
    made = _call(
        service,
        "/threads",
        {
            "text": text,
            "agent": agent_id(agent),
            "model": model,
            "effort": effort,
            "mode": "plan" if plan else "",
            "parent": parent,
        },
    )
    return f"Started {_line(service, made)}"


def _shown(service: Service, t: Dict[str, Any]) -> str:
    parts = [_line(service, t)]
    if t.get("error"):
        parts.append(f"Error: {t['error']}")
    for each in t["said"]:
        parts.append(f"--- {each['who']}:\n{each['text']}")
    if t["files"]:
        parts.append(
            "Changed files:\n"
            + "\n".join(
                f"  {f['path']} +{f.get('added') or 0} -{f.get('removed') or 0}"
                for f in t["files"]
            )
        )
    if t.get("tests"):
        parts.append(f"Tests: {t['tests']}")
    parts.append(f"(Read to {t['seq']}; {t['steps']} steps not shown.)")
    return "\n\n".join(parts)


def _at(ident: str) -> str:
    return f"/threads/{urllib.parse.quote(ident, safe='')}"


def _get(service: Service, ident: str, since: int = 0) -> Dict[str, Any]:
    return _call(service, f"{_at(ident)}?since={since}")


def read(thread: str, project: str = "", *, since: int = 0) -> str:
    service, ident = split(thread, project)
    return _shown(service, _get(service, ident, since))


def wait(
    names: Sequence[str],
    project: str = "",
    *,
    timeout: float = 300.0,
    all_: bool = True,
) -> str:
    """Wait until the threads rest (or one does), and say how each stands."""

    if not names:
        raise ControlError("name the threads to wait for")
    at = [split(name, project) for name in names]
    ends = time.monotonic() + max(0.0, min(float(timeout), MAX_WAIT))
    while True:
        states = [(service, _get(service, ident)) for service, ident in at]
        # One that waits for the person does not go on by itself either.
        rest = [
            not t["working"] or t["state"].startswith("waiting for the person")
            for _, t in states
        ]
        if (all(rest) if all_ else any(rest)) or time.monotonic() >= ends:
            break
        time.sleep(1.0)
    lines = []
    for (service, t), rests in zip(states, rest, strict=True):
        lines.append(_line(service, t))
        answers = [s["text"] for s in t["said"] if s["who"] == "agent"]
        if rests and answers:
            lines.append(f"  Last answer: {answers[-1][:1500]}")
    if not all(rest):
        lines.append("Not all of them rest yet.")
    return "\n".join(lines)


def send(thread: str, text: str, project: str = "") -> str:
    service, ident = split(thread, project)
    told = _call(service, f"{_at(ident)}/messages", {"text": text})
    return f"Told {_line(service, told)}"


def hand_over(thread: str, agent: str, text: str, project: str = "") -> str:
    service, ident = split(thread, project)
    told = _call(
        service, f"{_at(ident)}/messages", {"text": text, "agent": agent_id(agent)}
    )
    return f"Handed over: {_line(service, told)}"


def stop(thread: str, project: str = "") -> str:
    service, ident = split(thread, project)
    ended = _call(service, f"{_at(ident)}/stop", post=True)
    return f"{'Stopped' if ended['stopped'] else 'Not working'}: {_ref(service, ended)}"
