# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Find issues and pull requests by what they say.

Two rankings are combined. Word matching (BM25) finds exact names: an error
message, a rule code, a function. Matching by meaning, with a local embedding
model, finds the same problem described in other words. Each ranking keeps its
fifty best threads and the two are merged by rank (reciprocal rank fusion), so
a thread near the top of either list comes out near the top.

The embedding model is optional. Without ``sentence-transformers`` installed,
or with ``words_only``, search uses word matching alone.

A result is a match, not a judgment: two threads that read alike may still be
different problems. Each result names the merged pull requests that closed it,
which is how a search leads from an old report to the code its fix changed.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence

from .catalog import Catalog, CatalogEntry

DEFAULT_EMBED_MODEL = "Qwen/Qwen3-Embedding-0.6B"
# Instructions for the query side of the embedding model; documents get none.
LIKE_PROMPT = (
    "Instruct: Given a newly reported GitHub issue, retrieve earlier issues that "
    "report the same problem or whose fix changed the same code\nQuery:"
)
SEARCH_PROMPT = (
    "Instruct: Given a short search query about a software project, retrieve "
    "GitHub issues that discuss the same problem\nQuery:"
)
VECTORS_DIR = "search"
_DOC_CHARS = 2500
_FUSION_DEPTH = 50
_RRF_K = 60

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]+|\d+")
_PART_RE = re.compile(r"[a-z]+|[A-Z][a-z]*|\d+")
_STOP = frozenset(
    "the a an and or of to in is it this that for on with be as are was not when "
    "if but have has from at by can i we you my".split()
)


def tokens(text: str) -> list[str]:
    """Lowercased words; ``parse_config`` and ``ParseConfig`` also give their parts."""

    out: list[str] = []
    for token in _TOKEN_RE.findall(text):
        low = token.lower()
        if low in _STOP or len(low) < 2:
            continue
        out.append(low)
        parts = [part.lower() for part in _PART_RE.findall(token)]
        if len(parts) > 1:
            out += [part for part in parts if len(part) > 2 and part not in _STOP]
    return out


class _BM25:
    def __init__(self, docs: Sequence[list[str]], k1: float = 1.2, b: float = 0.75):
        self._postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        lengths = []
        for index, doc in enumerate(docs):
            lengths.append(len(doc))
            for term, count in Counter(doc).items():
                self._postings[term].append((index, count))
        count = len(docs)
        average = (sum(lengths) / count if count else 0) or 1
        self._norm = [k1 * (1 - b + b * length / average) for length in lengths]
        self._idf = {
            term: math.log(1 + (count - len(hits) + 0.5) / (len(hits) + 0.5))
            for term, hits in self._postings.items()
        }
        self._k1 = k1

    def scores(self, query: list[str]) -> dict[int, float]:
        scores: dict[int, float] = defaultdict(float)
        for term in set(query):
            idf = self._idf.get(term)
            if idf is None:
                continue
            for index, count in self._postings[term]:
                scores[index] += (
                    idf * count * (self._k1 + 1) / (count + self._norm[index])
                )
        return scores


class Embedder(Protocol):
    """Turns texts into unit-length vectors; documents and queries differ."""

    name: str

    def documents(self, texts: list[str]) -> Any: ...

    def query(self, text: str, prompt: str) -> Any: ...


class SentenceTransformerEmbedder:
    """A local ``sentence-transformers`` model, on the GPU if there is one."""

    def __init__(self, model: str = DEFAULT_EMBED_MODEL, device: str | None = None):
        from sentence_transformers import SentenceTransformer

        self.name = model
        self._model = SentenceTransformer(model, device=device)
        self._model.max_seq_length = 512

    def documents(self, texts: list[str]):
        return self._model.encode(
            texts, batch_size=32, normalize_embeddings=True, convert_to_numpy=True
        )

    def query(self, text: str, prompt: str):
        return self._model.encode(
            [text], prompt=prompt, normalize_embeddings=True, convert_to_numpy=True
        )[0]


def load_embedder(model: str | None = None) -> Embedder | None:
    """The default embedder, or ``None`` when ``sentence-transformers`` is missing."""

    try:
        return SentenceTransformerEmbedder(model or DEFAULT_EMBED_MODEL)
    except ImportError:
        return None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _doc(entry: CatalogEntry) -> str:
    return entry.text[:_DOC_CHARS]


class _Vectors:
    """Embeddings of catalog records, kept on disk and redone only for changes."""

    def __init__(self, catalog: Catalog, embedder: Embedder) -> None:
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", embedder.name)
        self.path = catalog.store.dir / VECTORS_DIR / f"{slug}.npz"
        self.embedder = embedder

    def update(self, entries: dict[int, CatalogEntry], on_progress=None):
        """Vectors for ``entries``, as ``(numbers, matrix)``; embeds what changed."""

        import numpy as np

        known: dict[int, tuple[str, Any]] = {}
        if self.path.exists():
            with np.load(self.path) as data:
                for number, digest, vector in zip(
                    data["numbers"], data["digests"], data["vectors"], strict=True
                ):
                    known[int(number)] = (str(digest), vector)
        numbers = sorted(entries)
        digests = {n: _digest(_doc(entries[n])) for n in numbers}
        todo = [n for n in numbers if known.get(n, ("",))[0] != digests[n]]
        if todo:
            if on_progress:
                on_progress(f"embedding {len(todo)} threads with {self.embedder.name}")
            batch = 256
            for start in range(0, len(todo), batch):
                chunk = todo[start : start + batch]
                vectors = self.embedder.documents([_doc(entries[n]) for n in chunk])
                for number, vector in zip(chunk, vectors, strict=True):
                    known[number] = (digests[number], np.asarray(vector, np.float16))
                if on_progress and len(todo) > batch:
                    done = min(start + batch, len(todo))
                    on_progress(f"embedded {done} of {len(todo)}")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.stem}.tmp{os.getpid()}.npz")
            np.savez(
                tmp,
                numbers=np.array(numbers, np.int64),
                digests=np.array([digests[n] for n in numbers]),
                vectors=np.stack([known[n][1] for n in numbers]),
            )
            tmp.replace(self.path)
        matrix = np.stack([known[n][1] for n in numbers]).astype(np.float32)
        return numbers, matrix


@dataclass
class Hit:
    """One thread a search found, with how each ranking placed it."""

    entry: CatalogEntry
    score: float
    words_rank: int | None = None  # 1-based place in the word ranking
    meaning_rank: int | None = None  # 1-based place in the meaning ranking
    similarity: float | None = None  # cosine similarity, when meaning was used
    fixed_by: list[CatalogEntry] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        entry = self.entry
        return {
            "number": entry.number,
            "kind": "pr" if entry.is_pr else "issue",
            "title": entry.title,
            "state": entry.state,
            "state_reason": entry.state_reason,
            "created_at": entry.created_at,
            "closed_at": entry.closed_at,
            "labels": entry.labels,
            "score": round(self.score, 5),
            "words_rank": self.words_rank,
            "meaning_rank": self.meaning_rank,
            "similarity": (
                None if self.similarity is None else round(self.similarity, 4)
            ),
            "fixed_by": [pull.number for pull in self.fixed_by],
        }


class ThreadSearch:
    """Search over one repository's catalog; reloads when the catalog changes."""

    def __init__(self, catalog: Catalog, embedder: Embedder | None = None) -> None:
        self.catalog = catalog
        self.embedder = embedder
        self._stamp: tuple[float, int] | None = None
        self._entries: dict[int, CatalogEntry] = {}
        self._numbers: list[int] = []
        self._bm25: _BM25 | None = None
        self._vectors = None

    def _load(self, on_progress=None) -> None:
        stat = self.catalog.path.stat() if self.catalog.exists() else None
        stamp = (stat.st_mtime, stat.st_size) if stat else (0.0, 0)
        if stamp == self._stamp:
            return
        self._entries = self.catalog.entries()
        self._numbers = sorted(self._entries)
        self._bm25 = _BM25([tokens(_doc(self._entries[n])) for n in self._numbers])
        self._vectors = None
        if self.embedder is not None and self._entries:
            numbers, matrix = _Vectors(self.catalog, self.embedder).update(
                self._entries, on_progress
            )
            assert numbers == self._numbers
            self._vectors = matrix
        self._stamp = stamp

    def entry(self, number: int) -> CatalogEntry | None:
        self._load()
        return self._entries.get(number)

    def search(
        self,
        query: str = "",
        *,
        like: int | None = None,
        kind: str = "issue",
        state: str = "all",
        before: str | None = None,
        where: Callable[[CatalogEntry], bool] | None = None,
        limit: int = 10,
        on_progress=None,
    ) -> list[Hit]:
        """Threads that match ``query``, or that read like thread ``like``.

        ``kind`` is ``issue``, ``pr`` or ``all``; ``state`` is ``open``,
        ``closed`` (closed or merged) or ``all``; ``before`` keeps threads
        created before an ISO time; ``where`` keeps the threads it accepts.
        """

        self._load(on_progress)
        prompt = SEARCH_PROMPT
        if like is not None:
            target = self._entries.get(like)
            if target is None:
                raise KeyError(like)
            query, prompt = _doc(target), LIKE_PROMPT
        if not query.strip():
            raise ValueError("give words to search for, or a thread to match")

        def eligible(entry: CatalogEntry) -> bool:
            if entry.number == like:
                return False
            if kind == "issue" and entry.is_pr or kind == "pr" and not entry.is_pr:
                return False
            if state == "open" and entry.state != "open":
                return False
            if state == "closed" and entry.state == "open":
                return False
            if before and entry.created_at >= before:
                return False
            return where is None or where(entry)

        allowed = [i for i, n in enumerate(self._numbers) if eligible(self._entries[n])]
        if not allowed:
            return []
        allowed_set = set(allowed)
        word_scores = self._bm25.scores(tokens(query)) if self._bm25 else {}
        by_words = sorted(
            (i for i in word_scores if i in allowed_set and word_scores[i] > 0),
            key=lambda i: (-word_scores[i], i),
        )[:_FUSION_DEPTH]
        by_meaning: list[int] = []
        similarity: dict[int, float] = {}
        if self._vectors is not None:
            import numpy as np

            vector = np.asarray(self.embedder.query(query, prompt), np.float32)
            scores = (self._vectors @ vector)[allowed]
            order = np.argsort(-scores, kind="stable")[:_FUSION_DEPTH]
            by_meaning = [allowed[j] for j in order]
            similarity = {allowed[j]: float(scores[j]) for j in order}

        fused: dict[int, float] = defaultdict(float)
        for ranking in (by_words, by_meaning):
            for place, index in enumerate(ranking):
                fused[index] += 1 / (_RRF_K + place + 1)
        words_place = {index: place + 1 for place, index in enumerate(by_words)}
        meaning_place = {index: place + 1 for place, index in enumerate(by_meaning)}
        best = sorted(fused, key=lambda i: (-fused[i], i))[:limit]
        hits = []
        for index in best:
            entry = self._entries[self._numbers[index]]
            hits.append(
                Hit(
                    entry=entry,
                    score=fused[index],
                    words_rank=words_place.get(index),
                    meaning_rank=meaning_place.get(index),
                    similarity=similarity.get(index),
                    fixed_by=(
                        []
                        if entry.is_pr
                        else self.catalog.fixed_by(entry.number, self._entries)
                    ),
                )
            )
        return hits


def attach_fix_files(catalog: Catalog, hits: list[Hit], client=None) -> bool:
    """Fetch, once, the files each fixing pull request changed.

    Without a client only files fetched before are used. Returns ``False`` if
    GitHub could not be reached; results are then shown without those files.
    """

    from .catalog import fetch_pull_files

    if client is None:
        return True
    for hit in hits:
        for pull in hit.fixed_by:
            if catalog.pull_files(pull.number) is not None:
                continue
            try:
                paths = fetch_pull_files(client, catalog.store.repo, pull.number)
            except (RuntimeError, OSError):
                return False
            catalog.save_pull_files(pull.number, paths)
    return True


def render_hits(
    catalog: Catalog,
    hits: list[Hit],
    *,
    heading: str,
    max_files: int = 6,
    judged: bool = False,
) -> str:
    """Search results as Markdown for a person or an agent.

    ``judged`` says a model's verdict stands above the results, in the heading.
    """

    if not hits:
        return f"{heading}\n\nNo matching threads."
    lines = [heading, ""]
    for hit in hits:
        entry = hit.entry
        when = (entry.closed_at or entry.created_at)[:10]
        state = entry.state
        if entry.state_reason in ("duplicate", "not_planned"):
            state += f" as {entry.state_reason.replace('_', ' ')}"
        kind = "PR" if entry.is_pr else "issue"
        lines.append(f"- #{entry.number} ({kind}, {state}, {when}) {entry.title}")
        for pull in hit.fixed_by:
            files = catalog.pull_files(pull.number)
            line = f"  fixed by #{pull.number}, merged {pull.merged_at[:10]}"
            if files:
                shown = ", ".join(files[:max_files])
                more = len(files) - max_files
                line += f": {shown}" + (f" (+{more} more)" if more > 0 else "")
            lines.append(line)
    lines += [
        "",
        "Matched by wording"
        + (" and meaning" if any(h.meaning_rank for h in hits) else "")
        + ("; the verdict above is a model's" if judged else ", not judged")
        + ": read a thread before relying on it.",
    ]
    return "\n".join(lines)


__all__ = [
    "DEFAULT_EMBED_MODEL",
    "Embedder",
    "Hit",
    "SentenceTransformerEmbedder",
    "ThreadSearch",
    "attach_fix_files",
    "load_embedder",
    "render_hits",
    "tokens",
]
