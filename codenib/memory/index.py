# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The memory index: past sessions and commits, each anchored to code.

It is built from files and git alone and kept in the repository's shared git
directory, ``.git/codenib/memory/``, one file per worktree (each has its own
HEAD), where git never commits it. Every worktree reads the sessions run in
all of them. Recall ranks entries by the code they share with a query
first, its words second: a session about ``Retrier.run`` outranks a session
that merely uses the same words, which is what tells a decision apart from
the many conversations that look like one.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from ..work.git import common_dir, git, toplevel, worktrees
from .history import DEFAULT_COMMITS, CommitMemory, read_history
from .sessions import Session, Turn, claude_project_dir
from .symbols import Anchors, SymbolTable, bare

INDEX_VERSION = 1
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*|\d+(?:\.\d+)?")
_STOP = set(
    "a an and are as at be but by can do for from has have i if in into is it its "
    "just let me my no not of on or our so that the their them then there these "
    "they this to was we were what when which will with you your".split()
)


def tokens(text: str) -> list[str]:
    """Lower-case words, with ``snake_case`` and ``camelCase`` split as well."""

    out: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9_]+", text):
        parts = [p for p in raw.split("_") if p]
        pieces = []
        for part in parts:
            pieces.extend(
                re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b|\d)|[A-Z]?[a-z]+|[A-Z]+|\d+", part)
            )
        words = {raw.lower(), *(p.lower() for p in pieces)}
        out.extend(w for w in words if w not in _STOP and len(w) > 1)
    return out


@dataclass
class SessionEntry:
    id: str
    source: str
    started: str
    title: str
    turns: list[Turn]
    anchors: Anchors
    turn_anchors: list[Anchors] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"s:{self.id}"

    @property
    def text(self) -> str:
        return "\n".join(t.text for t in self.turns)

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "started": self.started,
            "title": self.title,
            "turns": [t.to_json() for t in self.turns],
            "anchors": self.anchors.to_json(),
            "turn_anchors": [a.to_json() for a in self.turn_anchors],
        }

    @classmethod
    def from_json(cls, data: dict) -> "SessionEntry":
        return cls(
            data["id"],
            data.get("source", ""),
            data.get("started", ""),
            data.get("title", ""),
            [Turn.from_json(t) for t in data.get("turns") or ()],
            Anchors.from_json(data.get("anchors")),
            [Anchors.from_json(a) for a in data.get("turn_anchors") or ()],
        )


@dataclass
class Hit:
    key: str
    kind: str  # "session" or "commit"
    score: float
    shared: Anchors
    entry: object


class MemoryIndex:
    def __init__(
        self,
        root: Path,
        sessions: list[SessionEntry],
        commits: list[CommitMemory],
        *,
        head: str = "",
        built: str = "",
        sources: Optional[dict] = None,
        spans: Optional[dict] = None,
    ):
        self.root = Path(root)
        self.spans = spans or {}
        self._table: Optional[SymbolTable] = None
        self.sessions = sessions
        self.commits = commits
        self.head = head
        self.built = built
        self.sources = sources or {}
        self._bm25 = None
        self._commit_bm25 = None

    # -- persistence -------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "version": INDEX_VERSION,
            "head": self.head,
            "built": self.built,
            "sources": self.sources,
            "spans": self.spans,
            "sessions": [s.to_json() for s in self.sessions],
            "commits": [c.to_json() for c in self.commits],
        }

    @classmethod
    def from_json(cls, root: Path, data: dict) -> Optional["MemoryIndex"]:
        if data.get("version") != INDEX_VERSION:
            return None
        return cls(
            root,
            [SessionEntry.from_json(s) for s in data.get("sessions") or ()],
            [CommitMemory.from_json(c) for c in data.get("commits") or ()],
            head=data.get("head", ""),
            built=data.get("built", ""),
            sources=data.get("sources") or {},
            spans={
                path: tuple(tuple(span) for span in spans)
                for path, spans in (data.get("spans") or {}).items()
            },
        )

    def table(self) -> SymbolTable:
        """The repository's symbols as of the build."""

        if self._table is None:
            self._table = SymbolTable(self.root, self.spans)
        return self._table

    def entry(self, key: str):
        if key.startswith("s:"):
            return next((s for s in self.sessions if s.key == key), None)
        if key.startswith("c:"):
            sha = key[2:]
            return next((c for c in self.commits if c.sha.startswith(sha)), None)
        return None

    # -- ranking -----------------------------------------------------------

    def _session_bm25(self):
        if self._bm25 is None and self.sessions:
            from rank_bm25 import BM25Okapi

            self._bm25 = BM25Okapi([tokens(s.text) or ["_"] for s in self.sessions])
        return self._bm25

    def _commits_bm25(self):
        if self._commit_bm25 is None and self.commits:
            from rank_bm25 import BM25Okapi

            docs = [
                tokens(f"{c.subject}\n{c.body}\n{' '.join(c.files)}") or ["_"]
                for c in self.commits
            ]
            self._commit_bm25 = BM25Okapi(docs)
        return self._commit_bm25

    @staticmethod
    def _weights(groups: Iterable[set[str]]) -> dict[str, float]:
        """Rarer anchors weigh more: an IDF over entries."""

        groups = list(groups)
        df: dict[str, int] = {}
        for group in groups:
            for item in group:
                df[item] = df.get(item, 0) + 1
        n = max(1, len(groups))
        return {item: math.log(1 + n / count) for item, count in df.items()}

    def recall_sessions(self, text: str, anchors: Anchors, k: int = 2) -> list[Hit]:
        """Sessions about the code ``anchors`` name, or failing that, about ``text``."""

        if not self.sessions:
            return []
        query = tokens(text) + [w for s in anchors.symbols for w in tokens(bare(s))]
        bm25 = self._session_bm25()
        lexical = (
            list(bm25.get_scores(query))
            if query and bm25
            else [0.0] * len(self.sessions)
        )
        top_lexical = max(lexical) or 1.0
        sym_w = self._weights(s.anchors.symbols for s in self.sessions)
        file_w = self._weights(s.anchors.files for s in self.sessions)
        # A file many sessions mention (a big shared module) says little about which
        # decision a session holds; only a file few sessions name counts on its own.
        rare_file = math.log(1 + len(self.sessions) / 3)
        scored = []
        for entry, lex in zip(self.sessions, lexical, strict=True):
            shared = Anchors(
                anchors.files & entry.anchors.files,
                _within(entry.anchors.symbols, anchors),
            )
            code = sum(sym_w.get(s, 0) for s in shared.symbols) + 0.5 * sum(
                file_w.get(f, 0) for f in shared.files if file_w.get(f, 0) >= rare_file
            )
            scored.append((code, lex / top_lexical, entry, shared))
        top_code = max(c for c, *_ in scored)
        hits = []
        for code, lex, entry, shared in scored:
            score = (code / top_code if top_code else 0.0) + 0.5 * lex
            if top_code and not code:
                continue  # some session is about this code; this one is not
            hits.append(Hit(entry.key, "session", score, shared, entry))
        hits.sort(key=lambda h: -h.score)
        if not hits:
            return []
        if not top_code:
            # words alone: only a session that clearly stands out from the rest,
            # not counting its own follow-ups, which share its words by design
            # A session that names other code is about that code, whatever words
            # it shares with the task.
            hits = [h for h in hits if not h.entry.anchors.symbols]
            if not hits or hits[0].score <= 0:
                return []
            follow = {e.key for e in self.related_sessions(hits[:1], anchors)}
            rest = [h for h in hits[1:] if h.key not in follow]
            if rest and hits[0].score < 1.5 * rest[0].score:
                return []
            return hits[:1]
        best = hits[0].score
        return [h for h in hits[:k] if h.score >= 0.5 * best]

    def related_sessions(
        self, chosen: list[Hit], anchors: Anchors
    ) -> list[SessionEntry]:
        """Other sessions on the same decision as ``chosen``: follow-ups and amendments.

        A follow-up names the same rare symbols, or, since it often names no code at
        all ("the merge rule from last month"), shares the chosen session's
        distinctive words far more than any other session does.
        """

        keys = {h.key for h in chosen}
        if not chosen:
            return []
        found: list[SessionEntry] = []
        focus = set().union(*(h.shared.symbols for h in chosen))
        sym_w = self._weights(s.anchors.symbols for s in self.sessions)
        # only anchors rare enough to mean "the same decision", not "the same module"
        rare = {
            s for s in focus if sym_w.get(s, 0) >= math.log(1 + len(self.sessions) / 3)
        }
        for entry in self.sessions:
            if entry.key in keys:
                continue
            if rare and len(entry.anchors.symbols & rare) >= max(1, min(2, len(rare))):
                found.append(entry)
        bm25 = self._session_bm25()
        if bm25 is not None and len(self.sessions) >= 5:
            for hit in chosen:
                query = self._distinctive(hit.entry)  # type: ignore[arg-type]
                scores = list(bm25.get_scores(query))
                others = sorted(
                    (
                        (score, entry)
                        for score, entry in zip(scores, self.sessions, strict=True)
                        if entry.key not in keys
                    ),
                    key=lambda pair: -pair[0],
                )
                if len(others) < 3:
                    continue
                values = [score for score, _ in others]
                median = values[len(values) // 2] or 1e-9
                best, entry = others[0]
                # one session far ahead of every other: twice the runner-up and
                # four times the median
                if (
                    best >= 2.0 * values[1]
                    and best >= 4.0 * median
                    and entry not in found
                ):
                    found.append(entry)
        return found[:2]

    def _distinctive(self, entry: SessionEntry, k: int = 40) -> list[str]:
        """The words of ``entry`` that are rarest across sessions, weighted by use."""

        if not hasattr(self, "_df"):
            df: dict[str, int] = {}
            for session in self.sessions:
                for word in set(tokens(session.text)):
                    df[word] = df.get(word, 0) + 1
            self._df = df
        counts: dict[str, int] = {}
        for word in tokens(entry.text):
            counts[word] = counts.get(word, 0) + 1
        n = len(self.sessions)
        ranked = sorted(
            counts, key=lambda w: -counts[w] * math.log(1 + n / self._df.get(w, 1))
        )
        return ranked[:k]

    def recall_commits(self, text: str, anchors: Anchors, k: int = 4) -> list[Hit]:
        if not self.commits or not anchors.symbols:
            return []
        bm25 = self._commits_bm25()
        query = tokens(text) + [w for s in anchors.symbols for w in tokens(bare(s))]
        lexical = (
            list(bm25.get_scores(query))
            if query and bm25
            else [0.0] * len(self.commits)
        )
        top_lexical = max(lexical) or 1.0
        hits = []
        for commit, lex in zip(self.commits, lexical, strict=True):
            shared_syms = _within(commit.symbols, anchors)
            if not shared_syms:
                continue
            matched = {
                a for a in anchors.symbols if _within(shared_syms, Anchors(set(), {a}))
            }
            score = len(matched) + (2.0 if set(commit.replaced) & shared_syms else 0.0)
            score += 0.5 * lex / top_lexical
            if _only_tests(commit.files):
                score -= 1.0
            hits.append(
                Hit(
                    f"c:{commit.sha[:12]}",
                    "commit",
                    score,
                    Anchors(set(), shared_syms),
                    commit,
                )
            )
        hits.sort(key=lambda h: -h.score)
        return hits[:k]


def _within(symbols, anchors: Anchors) -> set[str]:
    """The ``symbols`` that are one of the anchored symbols or a member of one.

    A record about ``Retrier.run`` is about the class ``Retrier`` a task names."""

    named = anchors.symbols
    inside = tuple(a.removesuffix("()") + "." for a in named)
    return {s for s in symbols if s in named or (inside and s.startswith(inside))}


def _only_tests(files: list[str]) -> bool:
    return bool(files) and all(re.search(r"(^|/)(tests?|spec)(/|_)", f) for f in files)


# -- building and storing ----------------------------------------------------


def index_dir(root: Path | str) -> Optional[Path]:
    common = common_dir(root)
    return common / "codenib" / "memory" if common is not None else None


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def session_dirs(root: Path, extra: Iterable[Path | str] = ()) -> list[Path]:
    """Where this repository's past sessions live, plus ``extra``.

    Claude Code keeps sessions per checkout, so a decision made in one worktree
    lives under that worktree's path; every worktree of the repository is read.
    """

    dirs = [claude_project_dir(root)]
    dirs.extend(claude_project_dir(w.path) for w in worktrees(root) if not w.bare)
    dirs.extend(Path(p) for p in extra)
    seen, unique = set(), []
    for d in dirs:
        if str(d) not in seen:
            seen.add(str(d))
            unique.append(d)
    return unique


def _fingerprint(dirs: list[Path]) -> list[list]:
    from .sessions import session_files

    found = []
    for directory in dirs:
        for path in session_files(directory):
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append([str(path), stat.st_size, int(stat.st_mtime)])
    return found


_INJECTED = re.compile(r"<codenib_memory>.*?</codenib_memory>", re.S)


def _anchor_session(table: SymbolTable, session: Session) -> SessionEntry:
    turn_anchors = []
    total = Anchors()
    for turn in session.turns:
        turn.text = _INJECTED.sub("", turn.text).strip()
        found = table.find(turn.text, near=total.files)
        for raw in turn.files:
            path = table.file_of(raw)
            if path:
                found.files.add(path)
        turn_anchors.append(found)
        total.update(found)
    return SessionEntry(
        session.id,
        session.source,
        session.started,
        session.title,
        session.turns,
        total,
        turn_anchors,
    )


def build_index(
    root: Path | str,
    *,
    extra_sessions: Iterable[Path | str] = (),
    commits: int = DEFAULT_COMMITS,
    skip_sessions: Iterable[str] = (),
    previous: Optional[MemoryIndex] = None,
) -> MemoryIndex:
    """Index ``root``'s past sessions and recent commits.

    With ``previous``, what has not changed is reused: commits when HEAD is the
    same, a session when its file has the same size and time.
    """

    root = Path(toplevel(root) or root)
    dirs = session_dirs(root, extra_sessions)
    head = (git(root, "rev-parse", "HEAD") or "").strip()
    files = _fingerprint(dirs)
    reuse = previous if previous is not None and previous.root == root else None
    if reuse is not None and reuse.head == head and reuse.spans:
        table = reuse.table()
    else:
        table = SymbolTable.build(root)
    known: dict[str, SessionEntry] = {}
    if reuse is not None and reuse.head == head:
        stamps = {f[0]: f for f in reuse.sources.get("files") or ()}
        current = {f[0]: f for f in files}
        for entry in reuse.sessions:
            if entry.source in stamps and stamps[entry.source] == current.get(
                entry.source
            ):
                known[entry.source] = entry
    skipped = set(skip_sessions)
    sessions: list[SessionEntry] = []
    fresh_paths = [Path(f[0]) for f in files if f[0] not in known]
    for entry in known.values():
        if entry.id not in skipped:
            sessions.append(entry)
    from .sessions import read_session

    for path in fresh_paths:
        session = read_session(path)
        if session is not None and session.id not in skipped:
            sessions.append(_anchor_session(table, session))
    sessions.sort(key=lambda e: (e.started, e.source))
    if (
        reuse is not None
        and reuse.head == head
        and reuse.sources.get("commits") == commits
    ):
        history = reuse.commits
    else:
        history = read_history(root, commits) if commits else []
    return MemoryIndex(
        root,
        sessions,
        history,
        head=head,
        built=_now(),
        spans=table.spans,
        sources={
            "dirs": [str(d) for d in dirs],
            "extra": [str(p) for p in extra_sessions],
            "commits": commits,
            "files": files,
        },
    )


def index_path(root: Path | str) -> Optional[Path]:
    """This checkout's index file: one per worktree, since each has its own HEAD."""

    target = index_dir(root)
    if target is None:
        return None
    digest = hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12]
    return target / f"index-{digest}.json"


def save_index(index: MemoryIndex) -> Optional[Path]:
    path = index_path(index.root)
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(index.to_json()), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_index(root: Path | str) -> Optional[MemoryIndex]:
    top = toplevel(root) or Path(root)
    path = index_path(top)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return MemoryIndex.from_json(Path(top), data)


def is_stale(index: MemoryIndex) -> bool:
    """New sessions or commits since the index was built."""

    head = (git(index.root, "rev-parse", "HEAD") or "").strip()
    if head and head != index.head:
        return True
    dirs = [Path(d) for d in index.sources.get("dirs") or ()]
    return _fingerprint(dirs) != index.sources.get("files")


__all__ = [
    "Hit",
    "MemoryIndex",
    "SessionEntry",
    "build_index",
    "index_dir",
    "index_path",
    "is_stale",
    "load_index",
    "save_index",
    "session_dirs",
    "tokens",
]
