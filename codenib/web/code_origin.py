# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Where some lines of code come from, and what depends on them.

Three questions a person has before they change code they did not write: what
was asked for when it was written, what uses it, and which documents describe
it. Each is answered from what is already kept: git blame and the threads'
own steps, the position index, and the documents' text.
"""

from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..annotations.places import Place

#: Commits, uses, documents and sessions told of one selection.
MAX_ORIGINS = 4
MAX_USES = 5
MAX_DOCS = 5
MAX_SESSIONS = 2
#: Characters of a person's words, and of a line, quoted.
MAX_WORDS = 400
MAX_TEXT = 200
_DOCUMENTS = (".md", ".mdx", ".markdown", ".rst")
_UNCOMMITTED = "0" * 40
_IMPORT = re.compile(r"^\s*(import|from|use|using|require|#include|export .* from)\b")


@dataclass(frozen=True)
class Symbol:
    """A definition of the file: its name with the type it belongs to."""

    name: str
    leaf: str
    owner: str
    kind: str
    line: int
    end_line: int


def symbol_of(items: Sequence[Any], start: int, end: int) -> Optional[Symbol]:
    """What a selection is about: the outermost definition whose name it
    holds, or else the innermost one it is inside of. A constructor is its
    type, which is what other code names."""

    def around(first: int, last: int, but: Any = None) -> Optional[Any]:
        there = [
            item
            for item in items
            if item is not but
            and item.kind != "value"
            and item.line <= first
            and item.end_line >= last
        ]
        return max(there, key=lambda i: (i.depth, i.line)) if there else None

    held = [item for item in items if start <= item.line <= end]
    if held:
        item = min(held, key=lambda i: (i.depth, i.line))
    else:
        item = around(start, end)
    if item is None:
        return None
    owner = around(item.line, item.end_line, item) if item.depth else None
    leaf = re.split(r"\.|::", item.name)[-1]
    if owner is not None and leaf in ("__init__", "__new__", "constructor"):
        item, owner, leaf = owner, None, owner.name
    typed = owner.name if owner is not None and owner.kind == "type" else ""
    return Symbol(
        f"{typed}.{leaf}" if typed else item.name,
        leaf,
        typed,
        item.kind,
        item.line,
        item.end_line,
    )


def _changed(lines: Iterable[str]) -> set:
    return {line for line in lines if line[:1] in ("+", "-") and line[1:].strip()}


def words_behind(
    events: Sequence[Dict[str, Any]], path: str, lines: Iterable[str]
) -> Optional[Tuple[bool, str]]:
    """What the person had said, in the turn that wrote these lines, by the
    time it did: a message heard while the agent worked adds to what the turn
    began with. True with it for a thread's first turn, whose beginning is
    the thread's request and not among its events. None when no edit of the
    file wrote them."""

    wanted = {f"+{line}" for line in lines if line.strip()}
    edits: Dict[str, Tuple[str, Tuple[bool, str]]] = {}
    said, found, best = (True, ""), None, 0
    for event in events:
        kind, call, diff = event.get("kind"), event.get("call"), None
        if kind == "you":
            text = str(event.get("text") or "")
            heard = f"{said[1]}\n{text}".strip()
            said = (said[0], heard) if call else (False, text)
            continue
        asked = said
        if kind == "edit":
            diff = event.get("diff") if event.get("path") == path else None
            if call:
                edits[call] = (str(event.get("path") or ""), said)
        elif kind == "out" and call in edits and not event.get("exit"):
            edited, asked = edits[call]
            diff = event.get("diff") if edited == path else None
        shared = len(_changed(str(diff).split("\n")) & wanted) if diff else 0
        if shared and shared >= best:
            found, best = asked, shared
    return found


def _thread_words(repo: Path, task_id: str, path: str, lines: List[str]) -> str:
    from ..annotations.events import EventLog
    from ..annotations.model import AnnotationError, AnnotationStore
    from ..annotations.runner import EVENTS_FILE
    from ..annotations.tasks import TaskStore

    tasks = TaskStore(repo)
    events = EventLog(tasks.run_dir(task_id) / EVENTS_FILE).read(limit=100_000)
    first, said = words_behind(events, path, lines) or (True, "")
    if first:
        asked = []
        for note in tasks.get(task_id).inputs:
            try:
                asked.append(AnnotationStore(repo).get(note).text)
            except AnnotationError:
                continue
        said = "\n".join([*asked, said])
    return said.strip()[:MAX_WORDS]


def _numbers(root: Path, shas: Sequence[str]) -> Dict[str, List[int]]:
    """The issues and pull requests each commit names."""

    if not shas:
        return {}
    done = subprocess.run(
        ["git", "-C", str(root), "log", "--no-walk", "--format=%H%x1f%B%x1e", *shas],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=20,
    )
    found = {}
    for entry in done.stdout.split("\x1e"):
        sha, _, body = entry.strip().partition("\x1f")
        named = (int(n) for n in re.findall(r"(?<![\w&/])#(\d{1,7})\b", body))
        found[sha] = list(dict.fromkeys(named))[:3]
    return found


def origins(
    place: Place, path: str, lines: Sequence[str], start: int, end: int, blame: dict
) -> List[Dict[str, Any]]:
    """The commits that last wrote lines ``start`` to ``end``, those with the
    most lines first; for one a thread made, what the person had asked."""

    wrote: Dict[str, List[int]] = {}
    for run in blame.get("runs") or []:
        # A blank line says nothing about who wrote the code around it.
        here = range(max(start, run["start"]), min(end, run["end"]) + 1)
        numbers = [n for n in here if n <= len(lines) and lines[n - 1].strip()]
        if numbers:
            wrote.setdefault(run["sha"], []).extend(numbers)
    # One thread is one origin, however many commits it made.
    merged: Dict[str, Dict[str, Any]] = {}
    for sha, numbers in wrote.items():
        commit = blame["commits"][sha]
        key = commit.get("task") or sha
        origin = merged.setdefault(key, {**commit, "numbers": []})
        if commit.get("date", "") > origin.get("date", ""):
            origin.update(commit)
        origin["numbers"] += numbers
    found = sorted(merged.values(), key=lambda o: -len(o["numbers"]))[:MAX_ORIGINS]
    root = Path(place.folder or place.repo)
    named = _numbers(root, [o["sha"] for o in found if o["sha"] != _UNCOMMITTED])
    for origin in found:
        numbers = sorted(origin.pop("numbers"))
        origin["lines"] = len(numbers)
        origin["line"] = numbers[0]
        origin["refs"] = named.get(origin["sha"], [])
        if origin.get("task"):
            own = [lines[n - 1] for n in numbers]
            try:
                origin["said"] = _thread_words(
                    Path(place.repo), origin["task"], path, own
                )
            except (OSError, ValueError, LookupError, RuntimeError):
                origin["said"] = ""
    return found


def uses(found: Optional[dict], path: str, symbol: Symbol) -> Dict[str, Any]:
    """The places that use a definition from outside it, code before tests.

    Found by name only, a word is a use where it is called, handed over,
    reached through a dot, or imported; with several definitions of the name there is no telling
    whose use it is, and none is listed (``shared``)."""

    from ..annotations.reach import _is_test

    guessed = bool(found) and found["precision"] == "name"
    if guessed and len(found["definitions"]) > 1:
        return {
            "total": 0,
            "tests": 0,
            "precision": "name",
            "shared": len(found["definitions"]),
            "places": [],
        }
    leaf = re.escape(symbol.leaf)
    if symbol.kind == "function":
        named = (
            rf"(?<![\w$]){leaf}\s*\(|\.{leaf}(?![\w$])|^\s*{leaf},?\s*$"
            # handed over: run(name, ...), [name], on_done=name
            rf"|[(\[{{=]\s*{leaf}(?![\w$])|(?<![\w$`]){leaf}\s*[)\]}}]"
        )
    else:
        named = rf"(?<![\w$`]){leaf}(?![\w$])"
    really = re.compile(named)
    places, total, tests = [], 0, 0
    for group in (found or {}).get("references", {}).get("files", []):
        file, rows = group["file"], []
        for row in group["lines"]:
            own = file == path and symbol.line <= row["line"] <= symbol.end_line
            text = row["text"]
            if own or row["definition"]:
                continue
            if guessed and not (_IMPORT.match(text) or really.search(text)):
                continue
            rows.append(row)
        # The import of a name that is used below it is not another use.
        rows = [r for r in rows if not _IMPORT.match(r["text"])] or rows[:1]
        total += len(rows)
        tests += len(rows) if _is_test(file) else 0
        places += [
            {
                "path": file,
                "line": row["line"],
                "text": row["text"].strip()[:MAX_TEXT],
                "test": _is_test(file),
            }
            for row in rows
        ]
    # One place of every file before a second of any.
    turn: Dict[str, int] = {}
    ranked = []
    for spot in places:
        turn[spot["path"]] = turn.get(spot["path"], 0) + 1
        ranked.append(((spot["test"], turn[spot["path"]]), spot))
    ranked.sort(key=lambda pair: pair[0])
    return {
        "total": total,
        "tests": tests,
        "precision": (found or {}).get("precision", ""),
        "shared": 0,
        "places": [spot for _, spot in ranked[:MAX_USES]],
    }


def _heading(lines: Sequence[str], line: int) -> str:
    """The title of the section a line of a document is in."""

    fenced = False
    title = ""
    for n, text in enumerate(lines[:line], 1):
        if re.match(r"\s*(```|~~~)", text):
            fenced = not fenced
        elif not fenced and (found := re.match(r"#{1,6}\s+(.+?)\s*#*$", text)):
            title = found.group(1)
        elif (
            not fenced
            and n > 1
            and re.match(r"([=\-~^*+#\"'])\1{2,}\s*$", text)
            and lines[n - 2].strip()
        ):
            title = lines[n - 2].strip()
    return title


def _last_written(place: Place, path: str, line: int) -> str:
    """When a line of a file was last committed; empty when it is not."""

    command = ["git", "-C", str(place.folder or place.repo), "blame", "--porcelain"]
    command += [f"-L{line},{line}", *([place.commit] if place.commit else [])]
    try:
        done = subprocess.run(
            [*command, "--", path],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if done.returncode or done.stdout.startswith(_UNCOMMITTED):
        return ""
    found = re.search(r"^author-time (\d+)$", done.stdout, re.M)
    if not found:
        return ""
    from datetime import datetime, timezone

    return datetime.fromtimestamp(int(found.group(1)), timezone.utc).isoformat()


def documents(
    place: Place,
    path: str,
    symbol: Optional[Symbol],
    alone: bool,
    changed: str,
    read: Callable[[str], str],
) -> List[Dict[str, Any]]:
    """The documents that describe a definition by name, or when none does
    those that name its file. ``alone`` says no other definition has the name: when one does,
    a document must name the owner or the file as well. ``older`` marks one
    whose line was written before the code was last ``changed``."""

    from ..wiki.left_behind import _HISTORY
    from .code_nav import _grep

    leaf = symbol.leaf if symbol else ""
    owner = symbol.owner if symbol else ""
    word = rf"(?<![\w$]){re.escape(leaf)}(?![\w$])"
    # In running text only code spans count: "run" is also a word.
    named = re.compile(rf"`[^`]*{word}[^`]*`|{word}\(")
    found: Dict[str, Dict[str, Any]] = {}
    texts: Dict[str, str] = {}

    def text_of(doc: str) -> str:
        if doc not in texts:
            try:
                texts[doc] = read(doc)
            except Exception:  # noqa: BLE001 - a document that cannot be read
                texts[doc] = ""
        return texts[doc]

    if len(leaf) > 2:
        for doc, line, text in _grep(place, leaf, _DOCUMENTS):
            if doc in found or _HISTORY.search(doc) or not named.search(text):
                continue
            if not alone:
                whole = text_of(doc)
                ours = path in whole or (
                    owner and re.search(rf"(?<!\w){re.escape(owner)}(?!\w)", whole)
                )
                if not ours:
                    continue
            found[doc] = {"path": doc, "line": line, "names": symbol.name}
    if not found:
        for doc, line, _ in _grep(place, path, _DOCUMENTS):
            if doc not in found and doc != path and not _HISTORY.search(doc):
                found[doc] = {"path": doc, "line": line, "names": ""}
    listed = list(found.values())[:MAX_DOCS]
    with ThreadPoolExecutor(max_workers=MAX_DOCS) as pool:
        dates = pool.map(
            lambda doc: _last_written(place, doc["path"], doc["line"]), listed
        )
        for doc, written in zip(listed, list(dates), strict=True):
            doc["section"] = _heading(text_of(doc["path"]).split("\n"), doc["line"])
            doc["older"] = bool(doc["names"] and written and written < changed)
    return listed


def newest(blame: dict, start: int, end: int) -> str:
    """When any of these lines was last written; "~" sorts after every date
    and stands for not committed yet."""

    dates = [
        "~" if run["sha"] == _UNCOMMITTED else blame["commits"][run["sha"]]["date"]
        for run in blame.get("runs") or []
        if run["start"] <= end and run["end"] >= start
    ]
    return max(dates, default="")


def sessions(root: Path, path: str, name: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Agent sessions run outside CodeNib that spoke of this definition, the
    latest first; and whether they are still being read."""

    from ..annotations.tasks import TaskStore
    from . import repo_memory

    if repo_memory._off():
        return [], False
    index, status = repo_memory._index(root)
    if index is None:
        return [], status == "building"
    ours = {task.session for task in TaskStore(root).list() if task.session}

    def about(entry) -> bool:
        return any(
            file == path and repo_memory._qualified(symbol) == name
            for symbol in entry.anchors.symbols
            for file in (symbol.rpartition(":")[0],)
        )

    found = [
        entry
        for entry in index.sessions
        if entry.id not in ours and not repo_memory._subagent(entry) and about(entry)
    ]
    found.sort(key=lambda entry: entry.started, reverse=True)
    where = repo_memory._session_dirs_by_checkout(root)
    source = repo_memory._real(index.root)
    kept = ("key", "agent", "started", "title")
    return [
        {
            key: value
            for key, value in repo_memory._session_summary(e, where, source).items()
            if key in kept
        }
        for e in found[:MAX_SESSIONS]
    ], False
