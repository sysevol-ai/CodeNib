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
from typing import Iterable, Optional, Union

from ..work.git import common_dir, git, toplevel, worktrees
from . import DEFAULT_COMMITS
from .history import CommitMemory, read_history
from .sessions import (
    Session,
    Turn,
    claude_project_dir,
    codex_sessions,
    read_session,
    session_files,
)
from .symbols import Anchors, SymbolTable, bare, is_test_path

INDEX_VERSION = 2  # 2: Codex sessions, cwd, subagent ids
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


def query_words(text: str, anchors: Anchors) -> list[str]:
    """The words a lexical search for ``text`` uses: its own, and the anchored names'."""

    return tokens(text) + [w for s in anchors.symbols for w in tokens(bare(s))]


def _relative(scores: list[float]) -> list[float]:
    """``scores`` as a share of the best one."""

    top = max(scores) or 1.0
    return [score / top for score in scores]


@dataclass
class SessionEntry:
    id: str
    source: str
    started: str
    title: str
    turns: list[Turn]
    anchors: Anchors
    turn_anchors: list[Anchors] = field(default_factory=list)
    #: The folder the agent ran in, when its transcript says.
    cwd: str = ""
    #: For a subagent's transcript, the session that started the subagent.
    parent: str = ""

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
            **({"cwd": self.cwd} if self.cwd else {}),
            **({"parent": self.parent} if self.parent else {}),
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
            data.get("cwd", ""),
            data.get("parent", ""),
        )


@dataclass
class Hit:
    key: str
    kind: str  # "session" or "commit"
    score: float
    shared: Anchors  # the anchors the record has in common with the query
    entry: Union[SessionEntry, CommitMemory]


class MemoryIndex:
    """Sessions and commits of one checkout, with the symbols they are anchored to.

    ``head`` is the commit the symbols and history were read at, ``spans`` the
    symbol table as of then, and ``sources`` what was read (session folders
    and their files' sizes and times, the number of commits), so a later
    build can tell what changed.
    """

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
        self.sessions = sessions
        self.commits = commits
        self.head = head
        self.built = built
        self.sources = sources or {}
        self.spans = spans or {}
        self._table: Optional[SymbolTable] = None
        self._bm25 = None
        self._commit_bm25 = None
        self._symbol_weights: Optional[dict[str, float]] = None
        self._file_weights: Optional[dict[str, float]] = None
        self._word_df: Optional[dict[str, int]] = None
        self._typical: Optional[float] = None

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

    def entry(self, key: str) -> Union[SessionEntry, CommitMemory, None]:
        """The record ``s:<session id>`` or ``c:<commit sha prefix>`` names."""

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

    def lexical_scores(self, query: list[str], *, commits: bool = False) -> list[float]:
        """BM25 score of each session (or commit) for ``query``, in index order."""

        entries = self.commits if commits else self.sessions
        bm25 = self._commits_bm25() if commits else self._session_bm25()
        if not query or bm25 is None:
            return [0.0] * len(entries)
        return [float(score) for score in bm25.get_scores(query)]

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

    def _symbol_weight(self, symbol: str) -> float:
        if self._symbol_weights is None:
            self._symbol_weights = self._weights(
                s.anchors.symbols for s in self.sessions
            )
        return self._symbol_weights.get(symbol, 0.0)

    def _file_weight(self, path: str) -> float:
        if self._file_weights is None:
            self._file_weights = self._weights(s.anchors.files for s in self.sessions)
        return self._file_weights.get(path, 0.0)

    def _rare(self) -> float:
        """The weight of an anchor at most a third of the sessions share.

        An anchor that common (a big shared module) says which part of the code
        a session is about, not which decision it holds.
        """

        return math.log(1 + len(self.sessions) / 3)

    def _breadth(self, entry: SessionEntry) -> float:
        """How much broader than a typical session ``entry`` is, at least 1.

        A long session that named hundreds of symbols shares rare code with
        almost any task, without being about it. A session naming more than
        twice as many symbols as the median session that names any has its
        code score divided by the square root of how far past that it goes;
        any other session, a follow-up a little longer than most included,
        keeps its score.
        """

        if self._typical is None:
            sizes = sorted(
                len(s.anchors.symbols) for s in self.sessions if s.anchors.symbols
            )
            self._typical = float(sizes[len(sizes) // 2]) if sizes else 1.0
        return max(1.0, math.sqrt(len(entry.anchors.symbols) / (2 * self._typical)))

    def recall_sessions(self, text: str, anchors: Anchors, k: int = 2) -> list[Hit]:
        """Sessions about the code ``anchors`` name, or failing that, about ``text``."""

        if not self.sessions:
            return []
        lexical = _relative(self.lexical_scores(query_words(text, anchors)))
        rare = self._rare()
        scored = []
        for entry, lex in zip(self.sessions, lexical, strict=True):
            shared = Anchors(
                anchors.files & entry.anchors.files,
                _within(entry.anchors.symbols, anchors),
            )
            # a shared file counts only when few sessions name it
            code = sum(self._symbol_weight(s) for s in shared.symbols) + 0.5 * sum(
                w for w in map(self._file_weight, shared.files) if w >= rare
            )
            code /= self._breadth(entry)
            scored.append((code, lex, entry, shared))
        top_code = max(code for code, *_ in scored)
        hits = []
        for code, lex, entry, shared in scored:
            if top_code and not code:
                continue  # some session is about this code; this one is not
            score = (code / top_code if top_code else 0.0) + 0.5 * lex
            hits.append(Hit(entry.key, "session", score, shared, entry))
        hits.sort(key=lambda h: -h.score)
        if top_code:
            best = hits[0].score
            return [h for h in hits[:k] if h.score >= 0.5 * best]
        return self._standout(hits)

    def _standout(self, hits: list[Hit]) -> list[Hit]:
        """With no code in common, the one session whose words clearly stand out.

        A session that names other code is about that code, whatever words it
        shares with the task. The best session must score half again as much as
        any other, not counting its own follow-ups, which share its words by
        design.
        """

        hits = [h for h in hits if not h.entry.anchors.symbols]
        if not hits or hits[0].score <= 0:
            return []
        follow = {e.key for e in self.related_sessions(hits[:1])}
        rest = [h for h in hits[1:] if h.key not in follow]
        if rest and hits[0].score < 1.5 * rest[0].score:
            return []
        return hits[:1]

    def related_sessions(self, chosen: list[Hit]) -> list[SessionEntry]:
        """Other sessions on the same decision as ``chosen``: follow-ups and amendments.

        A follow-up names the same rare symbols, or, since it often names no code at
        all ("the merge rule from last month"), shares the chosen session's
        distinctive words far more than any other session does. A session much
        broader than most must share proportionally more of them: naming
        everything, it names these too.
        """

        if not chosen:
            return []
        keys = {h.key for h in chosen}
        found: list[SessionEntry] = []
        focus = set().union(*(h.shared.symbols for h in chosen))
        rare = {s for s in focus if self._symbol_weight(s) >= self._rare()}
        for entry in self.sessions:
            if entry.key in keys:
                continue
            shared = len(entry.anchors.symbols & rare) / self._breadth(entry)
            if rare and shared >= max(1, min(2, len(rare))):
                found.append(entry)
        if len(self.sessions) >= 5:
            for hit in chosen:
                entry = self._far_ahead(hit.entry, keys)  # type: ignore[arg-type]
                if entry is not None and entry not in found:
                    found.append(entry)
        return found[:2]

    def _far_ahead(
        self, entry: SessionEntry, exclude: set[str]
    ) -> Optional[SessionEntry]:
        """The session that shares ``entry``'s distinctive words far more than any other.

        Far more: twice the runner-up's score and four times the median's.
        """

        scores = self.lexical_scores(self._distinctive(entry))
        others = sorted(
            (
                (score, other)
                for score, other in zip(scores, self.sessions, strict=True)
                if other.key not in exclude
            ),
            key=lambda pair: -pair[0],
        )
        if len(others) < 3:
            return None
        values = [score for score, _ in others]
        median = values[len(values) // 2] or 1e-9
        best, found = others[0]
        if best >= 2.0 * values[1] and best >= 4.0 * median:
            return found
        return None

    def _distinctive(self, entry: SessionEntry, k: int = 40) -> list[str]:
        """The words of ``entry`` that are rarest across sessions, weighted by use."""

        if self._word_df is None:
            df: dict[str, int] = {}
            for session in self.sessions:
                for word in set(tokens(session.text)):
                    df[word] = df.get(word, 0) + 1
            self._word_df = df
        counts: dict[str, int] = {}
        for word in tokens(entry.text):
            counts[word] = counts.get(word, 0) + 1
        n = len(self.sessions)
        ranked = sorted(
            counts, key=lambda w: -counts[w] * math.log(1 + n / self._word_df.get(w, 1))
        )
        return ranked[:k]

    def recall_commits(self, text: str, anchors: Anchors, k: int = 4) -> list[Hit]:
        """Commits that changed the code ``anchors`` name, most specific first.

        A commit whose lines there were rewritten later ranks higher: it may hold
        a decision that has since been undone.
        """

        if not self.commits or not anchors.symbols:
            return []
        lexical = _relative(
            self.lexical_scores(query_words(text, anchors), commits=True)
        )
        hits = []
        for commit, lex in zip(self.commits, lexical, strict=True):
            shared = _within(commit.symbols, anchors)
            if not shared:
                continue
            matched = {
                a for a in anchors.symbols if _within(shared, Anchors(set(), {a}))
            }
            score = len(matched) + (2.0 if set(commit.replaced) & shared else 0.0)
            score += 0.5 * lex
            if commit.files and all(map(is_test_path, commit.files)):
                score -= 1.0
            key = f"c:{commit.sha[:12]}"
            hits.append(Hit(key, "commit", score, Anchors(set(), shared), commit))
        hits.sort(key=lambda h: -h.score)
        return hits[:k]


def _within(symbols, anchors: Anchors) -> set[str]:
    """The ``symbols`` that are one of the anchored symbols or a member of one.

    A record about ``Retrier.run`` is about the class ``Retrier`` a task names."""

    named = anchors.symbols
    inside = tuple(a.removesuffix("()") + "." for a in named)
    return {s for s in symbols if s in named or (inside and s.startswith(inside))}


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
    return list({str(d): d for d in dirs}.values())


def _stamps(paths: Iterable[Path]) -> list[list]:
    found = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        found.append([str(path), stat.st_size, int(stat.st_mtime)])
    return found


def _fingerprint(dirs: list[Path]) -> list[list]:
    """``[path, size, mtime]`` of every session file under ``dirs``."""

    return _stamps(path for directory in dirs for path in session_files(directory))


def checkout_roots(root: Path) -> list[Path]:
    """The repository's checkouts: ``root`` and every worktree of it."""

    roots = [root, *(Path(w.path) for w in worktrees(root) if not w.bare)]
    return list({str(r): r for r in roots}.values())


#: What CodeNib itself told an agent, which its transcript then repeats.
_INJECTED = re.compile(r"<codenib_memory>.*?</codenib_memory>", re.S)


def _anchor_session(table: SymbolTable, session: Session) -> SessionEntry:
    """``session`` with the code each turn names, read in order.

    A bare name is resolved first among the files the session has already
    named, so ``run`` after ``retryx/retry.py`` is ``Retrier.run``.
    """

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
        session.cwd,
        session.parent,
    )


def build_index(
    root: Path | str,
    *,
    extra_sessions: Iterable[Path | str] = (),
    commits: int = DEFAULT_COMMITS,
    previous: Optional[MemoryIndex] = None,
) -> MemoryIndex:
    """Index ``root``'s past sessions and recent commits.

    With ``previous``, what has not changed is reused: the symbols and commits
    when HEAD is the same, and a session when its file has the same size and
    time as well. A commit it already read is never read again, so an index of
    another worktree saves most of the work too.
    """

    root = Path(toplevel(root) or root)
    dirs = session_dirs(root, extra_sessions)
    head = (git(root, "rev-parse", "HEAD") or "").strip()
    codex, codex_state = codex_sessions(
        checkout_roots(root), previous.sources.get("codex") if previous else None
    )
    files = _fingerprint(dirs) + _stamps(codex)
    same = previous is not None and previous.root == root and previous.head == head
    table = previous.table() if same and previous.spans else SymbolTable.build(root)
    known: dict[str, SessionEntry] = {}
    if same:
        stamps = {f[0]: f for f in previous.sources.get("files") or ()}
        current = {f[0]: f for f in files}
        known = {
            entry.source: entry
            for entry in previous.sessions
            if entry.source in stamps
            and stamps[entry.source] == current.get(entry.source)
        }
    sessions = list(known.values())
    for path in (Path(f[0]) for f in files if f[0] not in known):
        session = read_session(path)
        if session is not None:
            sessions.append(_anchor_session(table, session))
    sessions.sort(key=lambda e: (e.started, e.source))
    if same and previous.sources.get("commits") == commits:
        history = previous.commits
    else:
        known = previous.commits if previous is not None else ()
        history = read_history(root, commits, known) if commits else []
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
            "codex": codex_state,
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
    """Write ``index`` atomically to its checkout's file; None outside git."""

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


def nearest_index(root: Path | str) -> Optional[MemoryIndex]:
    """This checkout's index, or else the newest of the repository's others.

    A worktree made a moment ago has no index of its own yet. The records are
    the same ones, since every checkout reads every other's sessions and they
    share their history; only its latest commits may be missing.
    """

    top = Path(toplevel(root) or root)
    own = load_index(top)
    if own is not None:
        return own
    found: list[tuple[float, Path]] = []
    for checkout in checkout_roots(top):
        path = index_path(checkout)
        try:
            if path is not None:
                found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    for _, path in sorted(found, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        index = MemoryIndex.from_json(top, data)
        if index is not None:
            return index
    return None


def is_stale(index: MemoryIndex) -> bool:
    """New sessions or commits since the index was built."""

    head = (git(index.root, "rev-parse", "HEAD") or "").strip()
    if head and head != index.head:
        return True
    dirs = [Path(d) for d in index.sources.get("dirs") or ()]
    state = index.sources.get("codex") or {}
    codex, _state = codex_sessions(state.get("roots") or [index.root], state)
    return _fingerprint(dirs) + _stamps(codex) != index.sources.get("files")


__all__ = [
    "Hit",
    "MemoryIndex",
    "SessionEntry",
    "build_index",
    "index_dir",
    "index_path",
    "is_stale",
    "load_index",
    "nearest_index",
    "query_words",
    "save_index",
    "session_dirs",
    "tokens",
]
