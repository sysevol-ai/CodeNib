# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Keep the repository's own docs current with what finished work taught.

When a work thread ends (see ``trajectories``), the person's own agent reads
it next to the repository's agent instruction files (``CLAUDE.md``,
``AGENTS.md``) and documents, and proposes at most a few edits to them: a
decision and its reason, a trap and how to avoid it, a rule the person
stated, an approach that does not work. Most threads teach nothing that
lasts, and then nothing is proposed.

A proposal is a list of edits, each replacing one exact passage of one file
(or adding to its end), checked against the file before it is shown and
again when the person applies it. Nothing is written until the person picks
the edits to keep. Proposals and the record of which threads were read are
files under ``.codenib/doc-updates/``.

What lasts is what recurs. Before the agent reads a thread, CodeNib's session
memory (``codenib.memory``) finds the repository's other Claude Code and Codex
sessions on the code the thread touched, ranked by the rare code they share
with it; they are shown with their record ids. An update names the ones where
the same lesson came up again (``seen_in``), and the review shows them.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import trajectories
from .repo_docs import find_conventions, find_docs

log = logging.getLogger(__name__)

STORE_DIR = Path(".codenib") / "doc-updates"
LEDGER = "ledger.json"
KINDS = ("decision", "gotcha", "convention", "dead-end")
MAX_UPDATES = 3
MAX_CONVENTION_CHARS = 40_000
DOC_SUFFIXES = (".md", ".mdx", ".rst")
#: The only files an update may create: a folder's own agent instructions.
NEW_FILE_NAMES = ("claude.md", "agents.md")
TIMEOUT_SECONDS = 600.0
#: Other sessions on the same code shown beside a thread, and their room.
OTHER_SESSIONS = 4
OTHER_SESSIONS_CHARS = 9_000
_ID = re.compile(r"\A[0-9a-f]{20}\Z")

STATUSES = ("working", "needs_review", "nothing", "failed", "applied", "rejected")

_SYSTEM = """\
You keep a repository's own documentation current with what its people and \
their coding agents learned while working. You are given one finished work \
thread (what a person asked, what their coding agent answered and did, the \
files it edited) and the repository's agent instruction files (CLAUDE.md, \
AGENTS.md) and documents.

Propose edits only for knowledge a future person or agent working on this code \
needs and cannot get by reading the code:
- decision: what the person chose, what they turned down, and why;
- gotcha: a trap that cost time, how to recognise it, what to do instead;
- convention: a rule the person stated for how work is done here;
- dead-end: an approach that was tried and does not work, and why.

Do not propose: a summary of what the thread did; anything the code, its \
tests, the git history or the existing docs already say; passing state \
(branch names, today's status, to-do lists, PR numbers, commit ids); personal \
details; guesses. A thread usually teaches nothing that lasts: then return no \
updates. At most {max_updates} updates; one good one beats three weak ones.

You may also be shown the repository's other sessions on the same code, each \
with a record id (`s:...`). A lesson that recurs there (the same trap hit \
again, the same rule stated again, the same approach given up again) is the \
strongest case for an update: list those ids in `seen_in`. A lesson seen in \
this thread alone needs a clear reason to last. Every update must still come \
from this thread; where the sessions disagree, the latest is the current \
decision.

Where it goes: rules for agents and contributors go in the CLAUDE.md or \
AGENTS.md nearest the code they govern (follow the repository's own layering \
of these files); explanations for readers go in the matching document. Prefer \
adding to an existing section over starting a new one. Create a file only when \
no existing one fits, and then only a CLAUDE.md or AGENTS.md in the folder \
the rule governs.

How to write: in the target file's language (English when the file is in \
English, whatever language the conversation used), tone, heading levels and \
bullet style. Short and concrete; rules in the imperative; names of files and \
functions in backticks. Each update replaces `old`, a passage copied exactly \
from the current file and found only once in it (usually a whole bullet or \
paragraph), with `new`, which keeps what was there and adds or corrects; \
leave `old` empty to add `new` at the end of the file. `anchors` lists the \
files (or `file::symbol`) the update is about, so it can be checked again \
when they change. {verify}"""

_VERIFY_WITH_TOOLS = (
    "You can read the repository: check the code before you state a fact "
    "about it, and read a document before you edit it. When the thread and "
    "the code disagree, the code wins."
)
_VERIFY_WITHOUT_TOOLS = (
    "State facts about the code only as the thread shows them; when unsure, "
    "leave the update out."
)

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "updates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Repository-relative path of the file to edit",
                    },
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "why": {
                        "type": "string",
                        "description": "One sentence: what a future reader gains",
                    },
                    "evidence": {
                        "type": "string",
                        "description": "Where the thread shows it, briefly quoted",
                    },
                    "old": {
                        "type": "string",
                        "description": "Exact current passage to replace, or empty",
                    },
                    "new": {"type": "string", "description": "The new passage"},
                    "anchors": {"type": "array", "items": {"type": "string"}},
                    "seen_in": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Record ids of the other sessions shown "
                        "where the same lesson came up, or empty",
                    },
                },
                "required": [
                    "path",
                    "kind",
                    "why",
                    "evidence",
                    "old",
                    "new",
                    "anchors",
                    "seen_in",
                ],
            },
        },
        "summary": {
            "type": "string",
            "description": "One sentence on what the thread taught, or why nothing",
        },
    },
    "required": ["updates", "summary"],
}

#: (agent, system, prompt, repo) -> the structured answer.
Ask = Callable[[str, str, str, Path], Dict[str, Any]]


class DocConflict(Exception):
    """A file changed since the edit was proposed."""


def system_prompt(can_read: bool) -> str:
    return _SYSTEM.format(
        max_updates=MAX_UPDATES,
        verify=_VERIFY_WITH_TOOLS if can_read else _VERIFY_WITHOUT_TOOLS,
    )


# --- What the agent is shown -------------------------------------------------


def _in_scope(scope: str, paths: Iterable[str]) -> bool:
    if not scope:
        return True
    prefix = scope.rstrip("/") + "/"
    return any(p.startswith(prefix) for p in paths)


def docs_context(repo: Path, touched: Sequence[str]) -> str:
    """The agent instruction files that govern the touched files, in full,
    and the names of every other one and of the documents."""

    conventions = find_conventions(repo)
    shown: List[str] = []
    named: List[str] = []
    used = 0
    for item in conventions:
        if _in_scope(item["scope"], touched) and used < MAX_CONVENTION_CHARS:
            text = item["markdown"][: MAX_CONVENTION_CHARS - used]
            used += len(text)
            shown.append(f"=== {item['path']} ===\n{text.rstrip()}\n=== end ===")
        else:
            named.append(item["path"])
    parts = ["Agent instruction files that govern the files this thread touched:"]
    parts.append("\n\n".join(shown) or "(none)")
    if named:
        parts.append("Other agent instruction files: " + ", ".join(named))
    try:
        docs = [d for d in find_docs(repo) if d.source == "repository"]
    except Exception:  # noqa: BLE001 - the list only helps choose a file
        docs = []
    if docs:
        parts.append(
            "Documents:\n" + "\n".join(f"- {d.path}: {d.title}" for d in docs[:60])
        )
    return "\n\n".join(parts)


def _own(thread: trajectories.Thread, entry: Any) -> bool:
    """Whether a memory record is the thread itself or one of its subagents."""

    ids = {thread.session} if thread.source == "codenib" else {thread.id}
    ids.discard("")
    return bool(
        (thread.path and entry.source == thread.path)
        or entry.id in ids
        or entry.parent in ids
    )


def _record(repo: Path, entry: Any) -> Dict[str, str]:
    """A session record as the review shows it, titled as the Inbox titles
    the same session."""

    source = Path(entry.source)
    agent = (
        "codex"
        if source.name.startswith("rollout-")
        else "claude-code" if source.suffix == ".jsonl" else "transcript"
    )
    title = entry.title
    if agent != "transcript" and source.is_file():
        listed = trajectories.session_title(repo, source, agent)
        title = title or listed
    if not title:
        title = next(
            (
                t.text.strip().split("\n", 1)[0]
                for t in entry.turns
                if t.role == "user" and trajectories.is_typed(t.text)
            ),
            "",
        )
    return {
        "key": entry.key,
        "agent": agent,
        "started": entry.started,
        "title": title[:120],
    }


def other_sessions(
    repo: Path, thread: trajectories.Thread
) -> Tuple[str, Dict[str, Dict[str, str]]]:
    """The repository's other sessions on the code ``thread`` touched, as text
    for the agent, and each shown record by its id. Nothing outside git, or
    when the memory index cannot be read or built."""

    from ..memory.index import (
        MemoryIndex,
        build_index,
        is_stale,
        nearest_index,
        save_index,
    )
    from ..memory.recall import Recall, file_anchors, render, task_anchors
    from ..work.git import toplevel

    if toplevel(repo) is None:
        return "", {}
    try:
        index = nearest_index(repo)
        if index is None or is_stale(index):
            index = build_index(repo, previous=index)
            save_index(index)
    except Exception:  # noqa: BLE001 - the thread is read without them
        log.exception("could not read the session memory of %s", repo)
        return "", {}
    # The thread itself would match its own code best of all.
    view = MemoryIndex(
        index.root,
        [e for e in index.sessions if not _own(thread, e)],
        index.commits,
        head=index.head,
        built=index.built,
        sources=index.sources,
        spans=index.spans,
    )
    asked = "\n".join(t.text for t in thread.turns if t.who == "person")[:4000]
    anchors = file_anchors(view, [*thread.edited, *thread.read])
    anchors.update(task_anchors(view, asked))
    # Only sessions that share code with the thread: memory's fallback to a
    # session whose words stand out serves a prompt, not "the same code".
    sessions = [
        h for h in view.recall_sessions(asked, anchors, k=OTHER_SESSIONS) if h.shared
    ]
    related = [
        e
        for e in view.related_sessions(sessions)
        if e.anchors.symbols & anchors.symbols or e.anchors.files & anchors.files
    ]
    found = Recall(anchors, sessions, related)
    if not found:
        return "", {}
    text = render(view, found, about=asked, budget=OTHER_SESSIONS_CHARS, commands=False)
    shown = [h.entry for h in found.sessions] + list(found.related)
    return text, {e.key: _record(repo, e) for e in shown}


def build_prompt(
    repo: Path,
    thread: trajectories.Thread,
    from_request: int,
    others: str = "",
) -> str:
    touched = list(dict.fromkeys([*thread.edited, *thread.read]))
    shown = (
        "Other sessions in this repository on the same code (not this "
        f"thread):\n\n{others}\n\n"
        if others
        else ""
    )
    return (
        f"{docs_context(repo, touched)}\n\n"
        f"{shown}"
        f"The work thread:\n\n"
        f"{trajectories.condense(thread, from_request=from_request)}\n\n"
        "Propose the updates the docs need after this thread, or none."
    )


# --- Asking the person's agent ----------------------------------------------


def default_agent() -> Optional[str]:
    from ..llm import claude_code, codex_cli

    if claude_code.available():
        return "claude-code"
    if codex_cli.available():
        return "codex"
    return None


def ask_agent(agent: str, system: str, prompt: str, repo: Path) -> Dict[str, Any]:
    """One structured answer from Claude Code (reading the repository) or
    Codex (from the prompt alone)."""

    if agent == "codex":
        from ..llm import codex_cli

        if not codex_cli.available():
            raise RuntimeError("Codex is not installed on this Mac")
        result = codex_cli.run(
            f"{system}\n\n{prompt}",
            model=codex_cli.DEFAULT_MODEL,
            json_schema=SCHEMA,
            timeout=TIMEOUT_SECONDS,
        )
    else:
        from ..llm import claude_code

        if not claude_code.available():
            raise RuntimeError("Claude Code is not installed on this Mac")
        result = claude_code.run(
            prompt,
            model=claude_code.DEFAULT_MODEL,
            system=system,
            json_schema=SCHEMA,
            timeout=TIMEOUT_SECONDS,
            read_dir=str(repo),
        )
    structured = result.get("structured")
    if not isinstance(structured, dict):
        try:
            structured = json.loads(result.get("text") or "")
        except ValueError:
            structured = None
    if not isinstance(structured, dict) or not isinstance(
        structured.get("updates"), list
    ):
        raise RuntimeError("The agent did not return a list of updates")
    return structured


# --- Checking and applying edits ---------------------------------------------


def doc_file(repo: Path, raw: Any) -> Tuple[str, Path]:
    """The repository-relative path and the file an update names; raises
    ``ValueError`` saying why it may not be edited."""

    text = str(raw or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    rel = PurePosixPath(text)
    if not text or rel.is_absolute() or ".." in rel.parts:
        raise ValueError("not a path inside the repository")
    if rel.parts[0] in (".git", ".codenib"):
        raise ValueError("not a document")
    if rel.suffix.lower() not in DOC_SUFFIXES:
        raise ValueError("only Markdown and reStructuredText documents are edited")
    root = repo.resolve()
    path = (root / rel.as_posix()).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        raise ValueError("not a path inside the repository") from None
    if not path.exists():
        if rel.name.lower() not in NEW_FILE_NAMES or not path.parent.is_dir():
            raise ValueError("no such document")
    elif not path.is_file():
        raise ValueError("not a file")
    return rel.as_posix(), path


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _locate(text: str, old: str) -> Tuple[Optional[str], str]:
    """The exact passage of ``text`` that ``old`` names, or why there is none.
    A quote whose only difference is the blank space at its ends still counts."""

    for candidate in dict.fromkeys([old, old.strip("\n"), old.strip()]):
        if not candidate:
            continue
        count = text.count(candidate)
        if count == 1:
            return candidate, ""
        if count > 1:
            return None, "the passage to replace is in the file more than once"
    return None, "the passage to replace is not in the file"


def _splice(text: str, old: str, new: str) -> str:
    if old:
        return text.replace(old, new, 1)
    if not text.strip():
        return new.strip("\n") + "\n"
    return text.rstrip("\n") + "\n\n" + new.strip("\n") + "\n"


def _diff(path: str, before: str, after: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=2,
    )
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


_TICKED = re.compile(r"`([^`\n]{2,80})`")
_IDENT = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]{2,}(?:\(\))?\Z")
_PATHLIKE = re.compile(
    r"\A[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+/?\Z|\A[A-Za-z0-9_-]+\.[a-z]{1,5}\Z"
)


def missing_names(repo: Path, new: str, old: str = "") -> List[str]:
    """Names and paths the new passage puts in backticks that this checkout
    does not have: what the agent took from the thread without checking."""

    missing = []
    for token in dict.fromkeys(_TICKED.findall(new)):
        if f"`{token}`" in old:
            continue
        if _PATHLIKE.match(token):
            # A path the docs name relative to the repository or a folder.
            if (repo / token).exists() or any(repo.glob(f"**/{token}")):
                continue
            missing.append(token)
        elif _IDENT.match(token):
            name = token[:-2] if token.endswith("()") else token
            try:
                found = subprocess.run(
                    ["git", "-C", str(repo), "grep", "-q", "-F", "-w", name],
                    capture_output=True,
                    timeout=20,
                )
            except (OSError, subprocess.TimeoutExpired):
                return []
            if found.returncode == 1:
                missing.append(token)
            elif found.returncode != 0:
                return []  # not a git checkout: nothing can be said
    return missing


def check_updates(
    repo: Path,
    updates: Sequence[Any],
    shown: Optional[Dict[str, Dict[str, str]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The updates that apply cleanly to the files as they are now (each
    with its diff, after the ones before it on the same file), and the others
    with the reason each was dropped. ``shown``: the other sessions the agent
    was shown, by id; an update keeps those it says the lesson recurs in."""

    shown = shown or {}

    edits: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    texts: Dict[str, str] = {}
    for raw in list(updates)[: MAX_UPDATES * 2]:
        if not isinstance(raw, dict):
            continue
        new = str(raw.get("new") or "")
        old = str(raw.get("old") or "")
        base = {
            "path": str(raw.get("path") or ""),
            "kind": raw.get("kind") if raw.get("kind") in KINDS else "convention",
            "why": str(raw.get("why") or "").strip()[:600],
            "evidence": str(raw.get("evidence") or "").strip()[:1200],
            "anchors": [
                str(a).strip()[:200]
                for a in (raw.get("anchors") or [])
                if isinstance(a, str) and a.strip()
            ][:8],
            "recurs": [
                shown[key]
                for key in dict.fromkeys(
                    str(k).strip().strip("`")
                    for k in (raw.get("seen_in") or [])
                    if isinstance(k, str)
                )
                if key in shown
            ],
        }

        def drop(reason: str) -> None:
            dropped.append({**base, "reason": reason})

        if len(edits) >= MAX_UPDATES:
            drop("more updates than one thread should make")
            continue
        try:
            rel, path = doc_file(repo, base["path"])
        except ValueError as exc:
            drop(str(exc))
            continue
        if not new.strip():
            drop("the new passage is empty")
            continue
        before = texts[rel] if rel in texts else _read(path)
        passage = ""
        if old.strip():
            found, reason = _locate(before, old)
            if found is None:
                drop(reason)
                continue
            passage = found
        after = _splice(before, passage, new)
        if after == before:
            drop("it changes nothing")
            continue
        texts[rel] = after
        edits.append(
            {
                **base,
                "path": rel,
                "old": passage,
                "new": new,
                "creates": not path.exists() and not before,
                "unverified": missing_names(repo, new, passage),
                "diff": _diff(rel, before, after),
            }
        )
    return edits, dropped


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.codenib-{uuid.uuid4().hex[:8]}")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def apply_edits(repo: Path, edits: Sequence[Dict[str, Any]]) -> List[str]:
    """Write the edits in order; nothing is written unless every one still
    finds its passage. Returns the files written."""

    texts: Dict[str, Tuple[Path, str]] = {}
    for edit in edits:
        try:
            rel, path = doc_file(repo, edit.get("path"))
        except ValueError as exc:
            raise DocConflict(f"{edit.get('path')}: {exc}") from None
        before = texts[rel][1] if rel in texts else _read(path)
        old = str(edit.get("old") or "")
        if old and before.count(old) != 1:
            raise DocConflict(
                f"{rel} changed since this was proposed: the passage to replace "
                "is no longer there once"
            )
        texts[rel] = (path, _splice(before, old, str(edit.get("new") or "")))
    for path, text in texts.values():
        _write(path, text)
    return list(texts)


# --- Proposals and the record of threads read -------------------------------


_locks: Dict[str, threading.RLock] = {}
_locks_lock = threading.Lock()


def _repo_lock(repo: Path) -> threading.RLock:
    """One lock per repository, so every store there (a request's, the
    background reader's) changes the ledger in turn."""

    key = str(repo.resolve())
    with _locks_lock:
        return _locks.setdefault(key, threading.RLock())


class ProposalStore:
    def __init__(self, repo: Path | str):
        self.repo = Path(repo)
        self.directory = self.repo / STORE_DIR
        self.lock = _repo_lock(self.repo)

    def save(self, proposal: Dict[str, Any]) -> Dict[str, Any]:
        self.directory.mkdir(parents=True, exist_ok=True)
        _write(
            self.directory / f"{proposal['id']}.json",
            json.dumps(proposal, indent=2, ensure_ascii=False),
        )
        return proposal

    def get(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        if not _ID.fullmatch(proposal_id or ""):
            return None
        try:
            return json.loads(
                (self.directory / f"{proposal_id}.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return None

    def list(self) -> List[Dict[str, Any]]:
        found = []
        if self.directory.is_dir():
            for file in self.directory.glob("*.json"):
                if file.name == LEDGER:
                    continue
                try:
                    found.append(json.loads(file.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        found.sort(key=lambda p: p.get("created", 0), reverse=True)
        return found

    def ledger(self) -> Dict[str, Any]:
        """``{"since", "watching", "threads": {key: {"proposal", "requests",
        "status", "at"}}}``; made on first use, so only threads that end after
        that are read on their own."""

        with self.lock:
            try:
                data = json.loads((self.directory / LEDGER).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict) or "since" not in data:
                data = {"since": time.time(), "watching": True, "threads": {}}
                self.save_ledger(data)
        data.setdefault("threads", {})
        data.setdefault("watching", True)
        return data

    def save_ledger(self, data: Dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        _write(self.directory / LEDGER, json.dumps(data, indent=2, ensure_ascii=False))

    def note_thread(self, key: str, **entry: Any) -> None:
        with self.lock:
            data = self.ledger()
            data["threads"][key] = {
                **data["threads"].get(key, {}),
                **entry,
                "at": time.time(),
            }
            self.save_ledger(data)


def begin(
    store: ProposalStore,
    thread: trajectories.Thread,
    agent: str,
    from_request: int = 0,
) -> Dict[str, Any]:
    """A proposal waiting for the agent to read the thread."""

    proposal = {
        "id": uuid.uuid4().hex[:20],
        "thread": {
            **trajectories.thread_json(thread),
            "from_request": from_request,
        },
        "agent": agent,
        "status": "working",
        "created": time.time(),
        "edits": [],
        "dropped": [],
    }
    store.save(proposal)
    store.note_thread(
        thread.key,
        proposal=proposal["id"],
        requests=thread.requests,
        status="working",
    )
    return proposal


def finish(
    store: ProposalStore,
    proposal: Dict[str, Any],
    thread: trajectories.Thread,
    ask: Optional[Ask] = None,
) -> Dict[str, Any]:
    """Have the agent read the thread and keep the edits that apply."""

    ask = ask or ask_agent
    repo = store.repo
    agent = proposal["agent"]
    try:
        others, shown = other_sessions(repo, thread)
        prompt = build_prompt(
            repo, thread, proposal["thread"].get("from_request", 0), others
        )
        answer = ask(agent, system_prompt(agent != "codex"), prompt, repo)
        edits, dropped = check_updates(repo, answer.get("updates") or [], shown)
        proposal.update(
            status="needs_review" if edits else "nothing",
            summary=str(answer.get("summary") or "").strip()[:600],
            edits=edits,
            dropped=dropped,
            others=len(shown),
        )
    except Exception as exc:  # noqa: BLE001 - the proposal says why
        proposal.update(status="failed", error=str(exc)[:500] or exc.__class__.__name__)
    proposal["finished"] = time.time()
    store.save(proposal)
    store.note_thread(thread.key, status=proposal["status"])
    return proposal


def decide(
    store: ProposalStore,
    proposal_id: str,
    decision: str,
    chosen: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Apply the chosen edits (all when ``chosen`` is None) or reject them.
    Raises ``KeyError`` for an unknown proposal, ``ValueError`` when it is not
    waiting, ``DocConflict`` when a file changed under it."""

    proposal = store.get(proposal_id)
    if proposal is None:
        raise KeyError(proposal_id)
    if proposal.get("status") != "needs_review":
        raise ValueError("This proposal is not waiting for review")
    if decision == "reject":
        proposal.update(status="rejected", decided=time.time())
    elif decision == "accept":
        edits = proposal.get("edits") or []
        picked = sorted(
            {
                i
                for i in (range(len(edits)) if chosen is None else chosen)
                if 0 <= i < len(edits)
            }
        )
        if not picked:
            raise ValueError("Pick at least one edit to apply")
        written = apply_edits(store.repo, [edits[i] for i in picked])
        proposal.update(
            status="applied", applied=picked, written=written, decided=time.time()
        )
    else:
        raise ValueError("Unknown decision")
    store.save(proposal)
    store.note_thread(proposal["thread"]["key"], status=proposal["status"])
    return proposal
