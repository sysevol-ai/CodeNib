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

Whether a written lesson works shows in the threads after it. Each lesson
an accepted proposal wrote is shown, with an id (``l:...``), to the reader
of every later thread that started after it was written and touched the
files it is about; the reader lists those the thread hit again (the same
trap, the same rule broken, the same dead end tried). Per lesson, CodeNib
counts the later threads read on its code and those that hit it again
(``lesson_outcomes``): a lesson hit again was not found, not clear, or not
followed.

Documents also break on their own, as the code moves under them. CodeNib
checks the repository's documents against the checkout (``doc_grounding``,
which reports only a reference that certainly points at nothing: a path that
names no file, a member its file never mentions, a link to a missing file).
A document with such references gets a proposal of the same kind, from source
``docs``: the agent reads the code the references meant and corrects them,
nothing else, and the person reviews the edits as any others.

What lasts is what recurs. Before the agent reads a thread, CodeNib's session
memory (``codenib.memory``) finds the repository's other Claude Code and Codex
sessions on the code the thread touched, ranked by the rare code they share
with it; they are shown with their record ids. An update names the ones where
the same lesson came up again (``seen_in``), and the review shows them.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

try:  # POSIX; elsewhere the ledger is locked within one process only
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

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
#: Written lessons shown to a thread's reader, at most.
LESSONS_SHOWN = 6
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

You may also be shown lessons already written into the docs about this code, \
each with an id (`l:...`), from threads before this one. A lesson may hold \
several points: check each. List in `hit_again` those this thread hit again \
anyway (the same trap fallen into, the same rule broken or stated again, the \
same dead end tried), each with `evidence`, a short passage copied exactly \
from the thread that shows it; a hit with no such passage is not one. Only \
what the thread shows, not what it might have touched. Do not propose a \
lesson already written; when one was hit again because it is hard to find or unclear, you \
may propose an edit that makes it clearer or moves it nearer the code.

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
        "hit_again": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "The lesson's id"},
                    "evidence": {
                        "type": "string",
                        "description": "A short passage copied exactly from "
                        "the thread that shows the lesson hit again",
                    },
                },
                "required": ["id", "evidence"],
            },
            "description": "The written lessons shown that this thread hit "
            "again, or empty",
        },
    },
    "required": ["updates", "summary", "hit_again"],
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


# --- Lessons already written --------------------------------------------------


def lesson_id(proposal_id: str, index: int) -> str:
    return f"l:{proposal_id}:{index}"


def _anchor_files(anchors: Iterable[str]) -> List[str]:
    files = []
    for anchor in anchors:
        path = str(anchor).split("::", 1)[0].strip().strip("`").strip()
        path = path.lstrip("./") if path.startswith("./") else path
        if path and not path.startswith("/"):
            files.append(path.rstrip("/"))
    return list(dict.fromkeys(files))


def _rules_scope(path: str) -> str:
    """The folder a CLAUDE.md or AGENTS.md below the top governs: its rules
    hold for every file there. "" for any other document, and for the top
    one, whose rules hold everywhere and so say nothing about which code."""

    doc = PurePosixPath(path)
    if doc.name.lower() not in NEW_FILE_NAMES or str(doc.parent) in ("", "."):
        return ""
    return str(doc.parent)


def _added_lines(edit: Dict[str, Any]) -> List[str]:
    old = set(str(edit.get("old") or "").splitlines())
    return [
        line
        for line in str(edit.get("new") or "").splitlines()
        if line.strip() and line not in old
    ]


def written_lessons(proposals: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every edit an accepted thread proposal wrote, oldest first. A fix to a
    document's references (source ``docs``) teaches nothing of its own."""

    lessons = []
    for proposal in proposals:
        if proposal.get("status") != "applied":
            continue
        if (proposal.get("thread") or {}).get("source") == "docs":
            continue
        edits = proposal.get("edits") or []
        for index in proposal.get("applied") or ():
            if not 0 <= index < len(edits):
                continue
            edit = edits[index]
            lessons.append(
                {
                    "id": lesson_id(proposal["id"], index),
                    "proposal": proposal["id"],
                    "index": index,
                    "path": edit.get("path", ""),
                    "kind": edit.get("kind", "convention"),
                    "why": edit.get("why", ""),
                    "added": _added_lines(edit),
                    "files": _anchor_files(edit.get("anchors") or ()),
                    "scope": _rules_scope(edit.get("path", "")),
                    "written": float(
                        proposal.get("decided") or proposal.get("finished") or 0
                    ),
                    "thread": (proposal.get("thread") or {}).get("key", ""),
                    "seen_before": len(edit.get("recurs") or ()),
                }
            )
    lessons.sort(key=lambda lesson: lesson["written"])
    return lessons


def _touches(files: Sequence[str], touched: Iterable[str]) -> bool:
    for path in touched:
        for anchor in files:
            if path == anchor or path.startswith(anchor + "/"):
                return True
    return False


def lessons_for(
    thread: trajectories.Thread, proposals: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """The written lessons this thread's reader is shown: those written
    before the thread started, from another thread, about files it touched
    (its anchors, or the folder its rules file governs); the latest first."""

    started = trajectories._parse_time(thread.started)
    touched = list(dict.fromkeys([*thread.edited, *thread.read]))
    if not started or not touched:
        return []
    found = [
        lesson
        for lesson in written_lessons(proposals)
        if lesson["thread"] != thread.key
        and 0 < lesson["written"] < started
        and _touches([*lesson["files"], *filter(None, [lesson["scope"]])], touched)
    ]
    return list(reversed(found))[:LESSONS_SHOWN]


def render_lessons(lessons: Sequence[Dict[str, Any]]) -> str:
    blocks = []
    for lesson in lessons:
        text = "\n".join(lesson["added"])[:800]
        about = ", ".join(lesson["files"][:4]) or f"{lesson['scope']}/"
        blocks.append(
            f"[{lesson['id']}] {lesson['kind']} in `{lesson['path']}`, about "
            f"{about}:\n{text}"
        )
    return "\n\n".join(blocks)


def _plain(text: str) -> str:
    return " ".join(text.split()).casefold()


def check_hits(
    raw: Sequence[Any], shown: Sequence[str], thread_text: str
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """The hits the reader claimed on lessons it was shown, kept when their
    evidence is a passage of the thread (whitespace and case aside), and the
    others. One hit per lesson."""

    plain = _plain(thread_text)
    kept: List[Dict[str, str]] = []
    unproven: List[Dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or "").strip().strip("`[]")
        evidence = str(item.get("evidence") or "").strip().strip('"“”')[:600]
        if key not in shown or any(hit["id"] == key for hit in kept):
            continue
        quote = _plain(evidence)
        if len(quote) >= 12 and quote in plain:
            kept.append({"id": key, "evidence": evidence})
        else:
            unproven.append({"id": key, "evidence": evidence})
    return kept, unproven


def lesson_outcomes(
    repo: Path, proposals: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Each written lesson with the later threads read on its code and those
    that hit it again, each thread counted once however often it was read;
    and whether the lesson is still in its document."""

    by_thread: Dict[str, List[Dict[str, Any]]] = {}
    for proposal in proposals:
        if "lessons_shown" in proposal:
            key = (proposal.get("thread") or {}).get("key", "")
            by_thread.setdefault(key, []).append(proposal)
    texts: Dict[str, str] = {}
    outcomes = []
    for lesson in written_lessons(proposals):
        read = 0
        again = []
        for reads in by_thread.values():
            shown = [p for p in reads if lesson["id"] in p.get("lessons_shown", ())]
            if not shown:
                continue
            read += 1
            hit = next(
                (p for p in shown if lesson["id"] in (p.get("hit_again") or ())),
                None,
            )
            if hit is not None:
                evidence = next(
                    (
                        h.get("evidence", "")
                        for h in hit.get("hits") or ()
                        if h.get("id") == lesson["id"]
                    ),
                    "",
                )
                again.append(
                    {
                        "proposal": hit["id"],
                        "evidence": evidence,
                        "title": hit["thread"].get("title", ""),
                        "source": hit["thread"].get("source", ""),
                        "ended": hit["thread"].get("updated", ""),
                    }
                )
        if lesson["path"] not in texts:
            try:
                texts[lesson["path"]] = _read(doc_file(repo, lesson["path"])[1])
            except ValueError:
                texts[lesson["path"]] = ""
        body = texts[lesson["path"]]
        outcomes.append(
            {
                key: lesson[key]
                for key in (
                    "id",
                    "proposal",
                    "index",
                    "path",
                    "kind",
                    "why",
                    "written",
                    "seen_before",
                )
            }
            | {
                "threads": read,
                "hit_again": again,
                "in_docs": all(line in body for line in lesson["added"]),
            }
        )
    return outcomes


def build_prompt(
    repo: Path,
    thread: trajectories.Thread,
    from_request: int,
    others: str = "",
    lessons: str = "",
) -> str:
    touched = list(dict.fromkeys([*thread.edited, *thread.read]))
    shown = (
        "Other sessions in this repository on the same code (not this "
        f"thread):\n\n{others}\n\n"
        if others
        else ""
    )
    if lessons:
        shown += (
            "Lessons already written into the docs about the code this thread "
            f"touched, from threads before it:\n\n{lessons}\n\n"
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


def repository_files(repo: Path) -> List[str]:
    """The checkout's files as git sees them: tracked and still on disk, and
    untracked but not ignored. A bundle or build output git ignores is not
    the repository."""

    from .doc_grounding import walk_files

    try:
        listed = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z"],
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        listed = None
    if listed is None or listed.returncode != 0:
        return walk_files(repo)
    files = listed.stdout.decode("utf-8", "replace").split("\0")
    # The index still lists a file deleted but not yet removed with git.
    return [f for f in dict.fromkeys(files) if f and (repo / f).exists()]


def doc_grounder(repo: Path) -> Any:
    """A ``DocGrounder`` over the checkout as it is now (see ``doc_grounding``):
    it ties what a document names to the code and reports only references
    that certainly point at nothing."""

    from .doc_grounding import DocGrounder, read_repository_file, repository_file_exists
    from .repo_docs import mkdocs_site

    nav, generated = mkdocs_site(repo)
    return DocGrounder(
        repository_files(repo),
        read_file=read_repository_file(repo),
        file_exists=repository_file_exists(repo),
        nav_paths=nav,
        generated_docs=generated,
        repo_dir=str(repo),
    )


def _broken(grounding: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [b for section in grounding.get("sections") or () for b in section["broken"]]


def new_breakage(grounder: Any, path: str, before: str, after: str) -> List[str]:
    """References in ``after`` that point at nothing and did not in ``before``:
    paths, links and members an edit names that the checkout lacks."""

    had = {(b["kind"], b["text"]) for b in _broken(grounder.ground(path, before))}
    return list(
        dict.fromkeys(
            b["text"]
            for b in _broken(grounder.ground(path, after))
            if (b["kind"], b["text"]) not in had
        )
    )


def missing_names(repo: Path, new: str, old: str = "") -> List[str]:
    """Bare names the new passage puts in backticks that no file of this
    checkout contains or is named for (a module): what the agent took from a
    thread without checking. (Paths, links and members are
    ``new_breakage``'s.) A file the session made and did not commit counts."""

    missing = []
    stems: Optional[set] = None
    for token in dict.fromkeys(_TICKED.findall(new)):
        if f"`{token}`" in old:
            continue
        if _IDENT.match(token):
            name = token[:-2] if token.endswith("()") else token
            if stems is None:
                stems = {PurePosixPath(f).stem for f in repository_files(repo)}
            if name in stems:
                continue
            try:
                found = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "grep",
                        "--untracked",
                        "-q",
                        "-F",
                        "-w",
                        name,
                    ],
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
    grounder: Any = None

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

        def drop(reason: str, base: Dict[str, Any] = base) -> None:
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
        if grounder is None:
            grounder = doc_grounder(repo)
        try:
            broken = new_breakage(grounder, rel, before, after)
        except Exception:  # noqa: BLE001 - the edit is shown unchecked
            log.exception("could not check the references in %s", rel)
            broken = []
        edits.append(
            {
                **base,
                "path": rel,
                "old": passage,
                "new": new,
                "creates": not path.exists() and not before,
                "unverified": list(
                    dict.fromkeys([*missing_names(repo, new, passage), *broken])
                ),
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


class _StoreLock:
    """The lock on one repository's proposals and ledger: a thread lock in
    this process and a file lock across processes, so the app and a reader a
    session's hook started (``doc_watch``) change the ledger in turn. It can
    be taken again by the thread that holds it."""

    def __init__(self, repo: Path):
        self._thread = threading.RLock()
        self._path = repo / STORE_DIR / ".lock"
        self._depth = 0
        self._handle: Any = None

    def __enter__(self) -> "_StoreLock":
        self._thread.acquire()
        if self._depth == 0 and fcntl is not None:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(self._path, "a+")
                fcntl.flock(handle, fcntl.LOCK_EX)
                self._handle = handle
            except OSError:
                self._handle = None
        self._depth += 1
        return self

    def __exit__(self, *exc: Any) -> None:
        self._depth -= 1
        if self._depth == 0 and self._handle is not None:
            try:
                fcntl.flock(self._handle, fcntl.LOCK_UN)
            finally:
                self._handle.close()
                self._handle = None
        self._thread.release()


_locks: Dict[str, _StoreLock] = {}
_locks_lock = threading.Lock()


def _repo_lock(repo: Path) -> _StoreLock:
    """One lock per repository, so every store there (a request's, the
    background reader's) changes the ledger in turn."""

    key = str(repo.resolve())
    with _locks_lock:
        if key not in _locks:
            _locks[key] = _StoreLock(Path(key))
        return _locks[key]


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

    def has_ledger(self) -> bool:
        """Whether doc updates were ever used here (the app's Inbox, or
        ``codenib docs watch on``)."""

        return (self.directory / LEDGER).is_file()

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
        lessons = lessons_for(thread, store.list())
        prompt = build_prompt(
            repo,
            thread,
            proposal["thread"].get("from_request", 0),
            others,
            render_lessons(lessons),
        )
        answer = ask(agent, system_prompt(agent != "codex"), prompt, repo)
        edits, dropped = check_updates(repo, answer.get("updates") or [], shown)
        ids = [lesson["id"] for lesson in lessons]
        hits, unproven = check_hits(
            answer.get("hit_again") or [],
            ids,
            trajectories.condense(
                thread, from_request=proposal["thread"].get("from_request", 0)
            ),
        )
        proposal.update(
            status="needs_review" if edits else "nothing",
            summary=str(answer.get("summary") or "").strip()[:600],
            edits=edits,
            dropped=dropped,
            others=len(shown),
            lessons_shown=ids,
            hit_again=[hit["id"] for hit in hits],
            hits=hits,
            unproven_hits=unproven,
        )
    except Exception as exc:  # noqa: BLE001 - the proposal says why
        proposal.update(status="failed", error=str(exc)[:500] or exc.__class__.__name__)
    proposal["finished"] = time.time()
    store.save(proposal)
    store.note_thread(thread.key, status=proposal["status"])
    return proposal


# --- References in a document that no longer hold ---------------------------

_FIX_SYSTEM = """\
You fix a repository's own document where the code moved under it. You are \
given the document and its references that no longer hold, each found by \
checking the document against the repository: a path that names no file, a \
member its file does not define, a link to a missing file.

For each one, find what it refers to now (moved, renamed, merged into \
something else, or removed) and correct the passage to match the code. When \
the thing is gone, reword or drop the sentence so it says what the code does \
now. Change nothing else: no rewording beyond the fix, no new content; keep \
the document's language, tone and format. A reference that is a placeholder \
or a made-up example, not meant to name real code, stays as it is: say so in \
the summary.

Each update replaces `old`, a passage copied exactly from the document and \
found only once in it, with `new`; `kind` is "convention", `evidence` names \
the reference it fixes, `anchors` the files it now points at, `seen_in` is \
empty, and so is `hit_again`. {verify}"""

#: Lines of the document shown around each broken reference.
FIX_CONTEXT_LINES = 12
MAX_FIX_DOC_CHARS = 30_000


def doc_fix_key(path: str) -> str:
    return f"docs:{path}"


def broken_docs(repo: Path, only: Optional[Set[str]] = None) -> List[Dict[str, Any]]:
    """The repository's documents with references that no longer hold:
    ``{"path", "title", "hash", "broken": [...]}``, as ``doc_grounding``
    reports them. ``only`` limits the look to the documents at those paths."""

    from .doc_grounding import read_repository_file

    grounder = doc_grounder(repo)
    read = read_repository_file(repo)
    found = []
    for doc in find_docs(repo):
        if doc.source != "repository" or (only is not None and doc.path not in only):
            continue
        text = read(doc.path)
        if text is None:
            continue
        grounding = grounder.ground(doc.path, text, doc_id=doc.id)
        broken = _broken(grounding)
        if broken:
            found.append(
                {
                    "path": doc.path,
                    "title": doc.title,
                    # The text as it reads and what is broken in it: the
                    # same text breaks anew when the code moves again.
                    "hash": hashlib.sha256(
                        json.dumps(
                            [grounding.get("hash"), sorted(b["text"] for b in broken)]
                        ).encode()
                    ).hexdigest()[:16],
                    "broken": [
                        {
                            key: b.get(key)
                            for key in ("kind", "text", "reason", "doc_line", "section")
                        }
                        for b in broken
                    ],
                }
            )
    return found


def begin_fix(store: ProposalStore, doc: Dict[str, Any], agent: str) -> Dict[str, Any]:
    """A proposal waiting for the agent to fix ``doc``'s broken references."""

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    key = doc_fix_key(doc["path"])
    proposal = {
        "id": uuid.uuid4().hex[:20],
        "thread": {
            "key": key,
            "source": "docs",
            "id": doc["path"],
            "title": doc["path"],
            "started": now,
            "updated": now,
            "requests": 0,
            "from_request": 0,
        },
        "agent": agent,
        "status": "working",
        "created": time.time(),
        "broken": doc["broken"],
        "doc_hash": doc.get("hash"),
        "edits": [],
        "dropped": [],
    }
    store.save(proposal)
    store.note_thread(
        key, proposal=proposal["id"], status="working", hash=doc.get("hash")
    )
    return proposal


def _near(files: Sequence[str], text: str) -> List[str]:
    """Files whose names come close to a path that names none."""

    name = PurePosixPath(text.split("#")[0].split(":")[0]).name
    if not name:
        return []
    by_name: Dict[str, List[str]] = {}
    for f in files:
        by_name.setdefault(PurePosixPath(f).name, []).append(f)
    close = difflib.get_close_matches(name, list(by_name), n=3, cutoff=0.75)
    return [f for n in close for f in by_name[n]][:5]


def build_fix_prompt(repo: Path, doc: Dict[str, Any], text: str) -> str:
    lines = text.split("\n")
    if len(text) <= MAX_FIX_DOC_CHARS:
        shown = range(len(lines))
    else:
        keep: set = set()
        for b in doc["broken"]:
            at = int(b.get("doc_line") or 1) - 1
            keep.update(range(max(0, at - FIX_CONTEXT_LINES), at + FIX_CONTEXT_LINES))
        shown = sorted(i for i in keep if i < len(lines))
    body = []
    last = -1
    for i in shown:
        if last >= 0 and i != last + 1:
            body.append("   ...")
        body.append(f"{i + 1:>5}  {lines[i]}")
        last = i
    files = repository_files(repo)
    refs = []
    for b in doc["broken"]:
        line = (
            f"- line {b.get('doc_line')}: `{b.get('text')}` "
            f"({b.get('kind')}): {b.get('reason')}"
        )
        if b.get("kind") in ("path", "link"):
            near = _near(files, str(b.get("text") or ""))
            if near:
                line += "; files with close names: " + ", ".join(near)
        refs.append(line)
    return (
        f"The document `{doc['path']}` (line numbers are for reference, not part "
        "of the text):\n\n" + "\n".join(body) + "\n\nIts references that no "
        "longer hold:\n" + "\n".join(refs) + "\n\nPropose the updates that fix "
        "them, or none."
    )


def finish_fix(
    store: ProposalStore,
    proposal: Dict[str, Any],
    ask: Optional[Ask] = None,
) -> Dict[str, Any]:
    """Have the agent fix the document's broken references; keep the edits to
    that document that apply, and say which references still do not hold."""

    from .doc_grounding import read_repository_file

    ask = ask or ask_agent
    repo = store.repo
    agent = proposal["agent"]
    path = proposal["thread"]["id"]
    doc = {"path": path, "broken": proposal.get("broken") or []}
    try:
        text = read_repository_file(repo)(path)
        if text is None:
            raise RuntimeError(f"{path} is not in the checkout any more")
        system = _FIX_SYSTEM.format(
            verify=_VERIFY_WITH_TOOLS if agent != "codex" else _VERIFY_WITHOUT_TOOLS
        )
        answer = ask(agent, system, build_fix_prompt(repo, doc, text), repo)
        updates = [u for u in answer.get("updates") or [] if isinstance(u, dict)]

        def target(update: Dict[str, Any]) -> str:
            try:
                return doc_file(repo, update.get("path"))[0]
            except ValueError:
                return ""

        edits, dropped = check_updates(repo, [u for u in updates if target(u) == path])
        dropped += [
            {
                "path": str(u.get("path") or ""),
                "reason": "a fix edits only the document it fixes",
            }
            for u in updates
            if target(u) != path
        ]
        after = text
        for edit in edits:
            after = _splice(after, edit["old"], edit["new"])
        still = _broken(doc_grounder(repo).ground(path, after)) if edits else []
        proposal.update(
            status="needs_review" if edits else "nothing",
            summary=str(answer.get("summary") or "").strip()[:600],
            edits=edits,
            dropped=dropped,
            still_broken=[
                {k: b.get(k) for k in ("kind", "text", "reason", "doc_line")}
                for b in still
            ],
        )
    except Exception as exc:  # noqa: BLE001 - the proposal says why
        proposal.update(status="failed", error=str(exc)[:500] or exc.__class__.__name__)
    proposal["finished"] = time.time()
    store.save(proposal)
    store.note_thread(proposal["thread"]["key"], status=proposal["status"])
    return proposal


def next_doc_fix(
    store: ProposalStore, docs: Sequence[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """The first broken document not yet proposed for as it reads now."""

    seen = store.ledger().get("threads") or {}
    for doc in docs:
        entry = seen.get(doc_fix_key(doc["path"])) or {}
        if entry.get("hash") != doc.get("hash"):
            return doc
    return None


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
