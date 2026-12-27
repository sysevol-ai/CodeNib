# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""What people told their agents while a project's commits were made.

The time machine plays commits back; this says which words led to each. It
reads the Claude Code and Codex transcripts of the repository's checkouts on
this machine, whichever app they ran in, and keeps for each thing the person
said the lines of text the agent then put into a tool call.

A commit is matched by its lines, not by its hash or its date: a line it added
goes to the last words, before the commit, after which an agent wrote that
line. So a branch that was squashed or rebased still finds its conversation,
and what nobody's agent wrote stays unclaimed.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .repo_memory import _agent, _asked, _clean, _clip, _line, _real

#: The person's words and the agent's last ones, as the window shows them.
MAX_SAID = 1_600
MAX_ANSWER = 700
#: Shorter lines are written by everyone: a brace, ``return None``.
MIN_LINE = 14
#: Words older than this did not lead to a commit.
MAX_AGE = timedelta(days=45)
#: A few lines alike prove nothing in a large change.
MIN_SHARE = 0.04
MIN_LINES = 3
#: And with less than this in all, nothing is claimed.
MIN_CLAIMED = 0.15
MAX_ASKS = 1_200

_MADE_COMMIT = re.compile(r"\[[^\]\n\\]{1,120} ([0-9a-f]{7,12})\] ")
_NOT_SAID = (
    "[Request interrupted",
    "This session is being continued from a previous conversation",
    "Caveat: The messages below were generated",
)


@dataclass
class Ask:
    """One thing the person said, and what the agent did about it."""

    at: datetime
    text: str
    answer: str = ""
    wrote: Set[int] = field(default_factory=set)
    commits: Set[str] = field(default_factory=set)


@dataclass
class Talk:
    id: str
    source: str
    cwd: str = ""
    #: Set for a subagent: the session whose agent sent it.
    parent: str = ""
    asks: List[Ask] = field(default_factory=list)


def when(date: str) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(date).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _key(line: str) -> Optional[int]:
    text = line.strip()
    return hash(text) if len(text) >= MIN_LINE else None


def line_keys(text: str) -> Set[int]:
    return {key for key in map(_key, text.split("\n")) if key is not None}


def _written(value: Any) -> Set[int]:
    """The lines of every text in a tool call's input. A patch's own signs are
    taken off, so that its lines are the file's."""

    if isinstance(value, str):
        keys = line_keys(value)
        if "*** Begin Patch" in value or "\n@@" in value:
            keys |= line_keys(
                "\n".join(ln[1:] for ln in value.split("\n") if ln[:1] == "+")
            )
        return keys
    parts: Iterable[Any] = ()
    if isinstance(value, dict):
        # What an edit takes out was not written by it.
        parts = (v for k, v in value.items() if k not in ("old_string", "old_str"))
    elif isinstance(value, list):
        parts = value
    found: Set[int] = set()
    for part in parts:
        found |= _written(part)
    return found


def _words(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("type") in ("text", "input_text")
        )
    return ""


def _said(text: str) -> str:
    """The person's own words in a user turn; "" when they said none."""

    text = _clean(_asked(text))
    return "" if text.startswith(_NOT_SAID) else text


def _records(path: Path) -> Iterable[Tuple[str, dict]]:
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                # The output of a tool is long and only its commits are told.
                if '"tool_result"' in line[:4000] and '"type":"user"' in line:
                    made = _MADE_COMMIT.findall(line)
                    if made:
                        yield "made", {"commits": made}
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield "record", record
    except OSError:
        return


def read_claude(path: Path) -> Optional[Talk]:
    talk = Talk(path.stem, str(path))
    for kind, record in _records(path):
        if kind == "made":
            if talk.asks:
                talk.asks[-1].commits.update(record["commits"])
            continue
        if record.get("isSidechain") and record.get("agentId") and not talk.parent:
            talk.parent = str(record.get("sessionId") or "")
        talk.cwd = talk.cwd or str(record.get("cwd") or "")
        at = when(record.get("timestamp") or "")
        if at is None or record.get("isMeta") or record.get("isCompactSummary"):
            continue
        message = record.get("message")
        added = record.get("attachment")
        if record.get("type") == "assistant" and isinstance(message, dict):
            if talk.parent and (not talk.asks or talk.asks[-1].at != at):
                # A subagent is asked by its lead, so its work is told by time.
                talk.asks.append(Ask(at, ""))
            if not talk.asks:
                continue
            ask = talk.asks[-1]
            for block in message.get("content") or ():
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and _clean(str(block.get("text"))):
                    ask.answer = str(block["text"])
                elif block.get("type") == "tool_use":
                    ask.wrote |= _written(block.get("input"))
        elif not talk.parent:
            text = ""
            if record.get("type") == "user" and isinstance(message, dict):
                text = _said(_words(message.get("content")))
            elif isinstance(added, dict) and added.get("type") == "queued_command":
                # Said while the agent was at work.
                text = _said(_words(added.get("prompt")))
            if text:
                talk.id = str(record.get("sessionId") or talk.id)
                talk.asks.append(Ask(at, text))
    return talk if talk.asks else None


def read_codex(path: Path) -> Optional[Talk]:
    from ..memory.sessions import codex_user_text

    talk = Talk(path.stem, str(path))
    meta = False
    own = True
    agent_path = ""
    for _kind, record in _records(path):
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        if record.get("type") == "session_meta":
            if not meta:
                talk.id = str(payload.get("id") or talk.id)
                talk.cwd = str(payload.get("cwd") or "")
                talk.parent = str(payload.get("parent_thread_id") or "")
                agent_path = str(payload.get("agent_path") or "")
                # It opens with a copy of what its lead had said and done.
                own = not (talk.parent and payload.get("forked_from_id"))
            meta = True
            continue
        at = when(record.get("timestamp") or "")
        if record.get("type") != "response_item" or at is None:
            continue
        kind = str(payload.get("type") or "")
        if kind == "agent_message" and payload.get("recipient") in (
            agent_path,
            None,
            "",
        ):
            own = True
        if not own:
            continue
        if kind == "message" and payload.get("role") == "user":
            text = _said(codex_user_text(_words(payload.get("content"))))
            if text and not talk.parent:
                talk.asks.append(Ask(at, text))
            continue
        if talk.parent and kind.endswith("call"):
            talk.asks.append(Ask(at, ""))
        if not talk.asks:
            continue
        ask = talk.asks[-1]
        if kind == "message" and payload.get("role") == "assistant":
            ask.answer = (
                "\n".join(
                    str(b.get("text") or "")
                    for b in payload.get("content") or ()
                    if isinstance(b, dict)
                )
                or ask.answer
            )
        elif kind.endswith("call_output"):
            output = payload.get("output")
            ask.commits.update(
                _MADE_COMMIT.findall(
                    output if isinstance(output, str) else json.dumps(output)
                )
            )
        elif kind.endswith("call"):
            raw = payload.get("arguments") or payload.get("input") or ""
            try:
                raw = json.loads(raw) if isinstance(raw, str) else raw
            except ValueError:
                pass
            ask.wrote |= _written(raw)
    return talk if talk.asks else None


_lock = threading.Lock()
#: Transcripts read, each with the size and time the file then had.
_read: Dict[str, Tuple[Tuple[int, int], Optional[Talk]]] = {}
_codex: Dict[str, dict] = {}


def _talk(path: Path) -> Optional[Talk]:
    from ..memory.sessions import is_codex_rollout

    try:
        at = path.stat()
    except OSError:
        return None
    stamp = (at.st_size, at.st_mtime_ns)
    with _lock:
        kept = _read.get(str(path))
    if kept is not None and kept[0] == stamp:
        return kept[1]
    talk = read_codex(path) if is_codex_rollout(path) else read_claude(path)
    with _lock:
        _read[str(path)] = (stamp, talk)
        while len(_read) > 2_000:
            _read.pop(next(iter(_read)))
    return talk


def talks(root: Path, places: Sequence[str], since: datetime) -> List[Talk]:
    """The conversations held in the repository's checkouts, and in *places*
    that may be gone by now, that went on after *since*. What a subagent wrote
    is given to the words its lead was working on."""

    from ..memory.index import checkout_roots
    from ..memory.sessions import claude_project_dir, codex_sessions

    roots = {_real(p) for p in checkout_roots(root)} | {_real(p) for p in places}
    files: List[Path] = []
    for folder in sorted({claude_project_dir(p) for p in roots}):
        if folder.is_dir():
            files += [
                p
                for p in folder.rglob("*.jsonl")
                if p.relative_to(folder).parts[0] != "memory"
            ]
    with _lock:
        state = _codex.get(str(root))
    ran, state = codex_sessions(sorted(roots), state)
    with _lock:
        _codex[str(root)] = state
    files += ran

    found: List[Talk] = []
    for path in files:
        try:
            if path.stat().st_mtime < since.timestamp():
                continue
        except OSError:
            continue
        talk = _talk(path)
        if talk is not None:
            found.append(talk)
    leads = {t.id: t for t in found if not t.parent}
    extra: Dict[Tuple[str, int], Ask] = {}
    for sub in found:
        lead = leads.get(sub.parent)
        if lead is None:
            continue
        for ask in sub.asks:
            at = _last(lead.asks, ask.at)
            if at is None:
                continue
            into = extra.setdefault((lead.id, at), Ask(ask.at, ""))
            into.wrote |= ask.wrote
            into.commits |= ask.commits
    told = []
    for lead in leads.values():
        asks = [
            (
                Ask(
                    a.at,
                    a.text,
                    a.answer,
                    a.wrote | more.wrote,
                    a.commits | more.commits,
                )
                if (more := extra.get((lead.id, n)))
                else a
            )
            for n, a in enumerate(lead.asks)
        ]
        told.append(Talk(lead.id, lead.source, lead.cwd, "", asks))
    return sorted(told, key=lambda t: t.asks[0].at)


def _last(asks: List[Ask], at: datetime) -> Optional[int]:
    before = [n for n, ask in enumerate(asks) if ask.at <= at]
    return before[-1] if before else None


def led(
    steps: List[Tuple[str, datetime, Set[int]]], told: List[Talk]
) -> Dict[str, Dict[str, Any]]:
    """For each commit ``(sha, when, its added lines)``: the asks that led to
    it as ``[talk, ask, lines]``, oldest first, and how many of its lines an
    agent wrote. A line goes to the last ask before the commit that wrote it.
    A commit that nothing speaks for is left out.
    """

    asks = sorted(
        (ask.at, t, a) for t, talk in enumerate(told) for a, ask in enumerate(talk.asks)
    )
    wanted: Set[int] = set().union(*(lines for _, _, lines in steps), set())
    # Every time a wanted line was written, oldest first.
    writers: Dict[int, List[Tuple[datetime, int, int]]] = {}
    for at, t, a in asks:
        for key in told[t].asks[a].wrote & wanted:
            writers.setdefault(key, []).append((at, t, a))
    made = [
        (sha, (t, a)) for _, t, a in asks for sha in sorted(told[t].asks[a].commits)
    ]
    out: Dict[str, Dict[str, Any]] = {}
    for sha, date, lines in steps:
        by: Dict[Tuple[int, int], int] = {}
        for key in lines:
            before = [
                (t, a)
                for at, t, a in writers.get(key, ())
                if date - MAX_AGE <= at <= date
            ]
            if before:
                by[before[-1]] = by.get(before[-1], 0) + 1
        own = {who for short, who in made if sha.startswith(short)}
        enough = max(MIN_LINES, len(lines) * MIN_SHARE)
        kept = {who: n for who, n in by.items() if n >= enough or who in own}
        if not own and sum(kept.values()) < len(lines) * MIN_CLAIMED:
            continue
        for who in own:
            kept.setdefault(who, 0)
        if not kept:
            continue
        out[sha] = {
            "asks": [
                [t, a, kept[(t, a)]]
                for t, a in sorted(kept, key=lambda w: told[w[0]].asks[w[1]].at)
            ],
            "lines": len(lines),
            "matched": sum(kept.values()),
        }
    return out


def shown(talk: Talk, task: Optional[Any], since: datetime) -> Dict[str, Any]:
    """A conversation as the window lists it. Words from before *since* keep
    their place, so that an ask is named by its number, but not their text."""

    title = _line(talk.asks[0].text, 120)
    return {
        "key": f"s:{talk.id}",
        "agent": _agent(talk.source),
        "title": title,
        "task": task.id if task is not None else "",
        "place": Path(talk.cwd).name if talk.cwd else "",
        "asks": [
            {
                "at": ask.at.isoformat(timespec="seconds"),
                "text": _clip(ask.text, MAX_SAID),
                "answer": _clip(ask.answer, MAX_ANSWER),
            }
            for ask in talk.asks[:MAX_ASKS]
            if ask.at >= since
        ],
        "earlier": sum(ask.at < since for ask in talk.asks[:MAX_ASKS]),
    }
