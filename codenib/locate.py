# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Rank the files an issue is about, and tell whether a search is needed.

Three views of the same commit rank files on their own evidence: the words of
the code (lexical), its meaning (dense), and the commits that changed it
(history). Their lists are fused into one. When the first file of the fused
list is also near the top of every single list, independent evidence points to
the same place. An agent can then name the files from the fused list in one
model call. Otherwise it should search, and the list is a starting point.

The rule looks at ranks only. It needs no labels, no training, and no model
call, and it is decided before an agent spends its first token.
:func:`build_prompt` writes the first message for either case.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol, Sequence

# Files a fix is not looked for in: tests, documentation, examples, and code that
# is vendored or generated.
_NOT_A_CANDIDATE = re.compile(
    r"(^|/)(tests?|__tests__|testing|specs?|e2e|docs?|examples?|fixtures?|benches"
    r"|benchmarks?|vendor|dist|node_modules|generated|snapshots?|migrations)/"
    r"|(^|/)(test_[^/]*\.[a-z]+|tests?\.rs|conftest\.py"
    r"|[^/]*(_tests?|\.test|\.spec|\.d|\.gen|\.config)\.[a-z]+)$",
    re.IGNORECASE,
)

# Chosen on earlier issues and kept fixed for every later test; see
# docs/guides/locate.md.
VIEW_WEIGHTS: Mapping[str, int] = {"lexical": 1, "dense": 2, "history": 1}
RRF_K = 10
AGREEMENT_DEPTH = 3
# How far down each view is read.
RANKED_FILES = 100
_DENSE_HITS = 2000
_DENSE_QUERY_CHARS = 8000

# What an agent is shown: every file of the fused list with a few lines when it
# answers from the list, only the first files when it searches.
ANSWER_FILES = 20
HINT_FILES = 10
MAX_ISSUE_CHARS = 24_000
_SHOWN_RANK = 30
_EXCERPT_LINES = 5
_EXCERPT_LINE_CHARS = 120
_SYMBOL_CHARS = 80


@dataclass(frozen=True, slots=True)
class Span:
    """The best matching lines of one file, 1-based and inclusive."""

    start_line: int
    end_line: int
    symbol: str


@dataclass(frozen=True, slots=True)
class LocatedFile:
    """One file of the fused list and its rank in every view that has it."""

    file: str
    ranks: Mapping[str, int]
    span: Span


@dataclass(frozen=True, slots=True)
class Location:
    """The fused list for one issue and whether the views agree on its top."""

    files: tuple[LocatedFile, ...]
    agree: bool
    views: tuple[str, ...]


class LexicalView(Protocol):
    """What locating needs from the keyword index."""

    def rank_files(
        self, query: str, *, keep: Callable[[str], bool], top_k: int
    ) -> Mapping[str, tuple[int, int, str]]: ...

    def first_chunks(self) -> Mapping[str, tuple[int, int, str]]: ...


class DenseView(Protocol):
    """What locating needs from the embedding index."""

    def search(self, query: str, top_k: int, *, level: str) -> Sequence[Any]: ...


class HistoryView(Protocol):
    """What locating needs from the commit history."""

    def rank_files(
        self, query: str, files: frozenset[str], *, top_k: int
    ) -> Sequence[str]: ...


def is_candidate(path: str) -> bool:
    """Whether a fix may have to change *path*: source code, not tests or docs."""

    return bool(path) and _NOT_A_CANDIDATE.search(path) is None


def fuse_files(rankings: Mapping[str, Sequence[str]]) -> list[str]:
    """Fuse ranked file lists with weighted reciprocal ranks.

    Equal scores are ordered by path, so the result depends on the lists alone.
    """

    unknown = rankings.keys() - VIEW_WEIGHTS.keys()
    if unknown:
        raise ValueError(f"unknown views: {sorted(unknown)}")
    scores: dict[str, float] = defaultdict(float)
    for view, weight in VIEW_WEIGHTS.items():
        for rank, name in enumerate(rankings.get(view, ()), start=1):
            scores[name] += weight / (RRF_K + rank)
    return sorted(scores, key=lambda name: (-scores[name], name))


def views_agree(
    rankings: Mapping[str, Sequence[str]],
    fused: Sequence[str],
    *,
    depth: int = AGREEMENT_DEPTH,
) -> bool:
    """Whether every view has the first fused file among its first *depth*.

    A missing or empty view is no evidence, so it can never count as agreement.
    """

    return bool(fused) and all(
        fused[0] in rankings.get(view, ())[:depth] for view in VIEW_WEIGHTS
    )


def locate(
    query: str,
    *,
    lexical: LexicalView,
    dense: DenseView | None = None,
    history: HistoryView | None = None,
    top_k: int = ANSWER_FILES,
) -> Location:
    """Rank source files for *query* and report whether the views agree.

    Only candidates for a change are ranked; see :func:`is_candidate`. Without
    a dense or a history view the remaining lists are still fused, but
    ``agree`` stays false.
    """

    spans = {
        name: lines
        for name, lines in lexical.first_chunks().items()
        if is_candidate(name)
    }
    files = frozenset(spans)
    found = lexical.rank_files(query, keep=is_candidate, top_k=RANKED_FILES)
    rankings: dict[str, Sequence[str]] = {"lexical": list(found)}
    spans.update(found)
    if dense is not None:
        found = _dense_files(dense, query)
        rankings["dense"] = list(found)
        spans.update(found)
    if history is not None:
        rankings["history"] = history.rank_files(query, files, top_k=RANKED_FILES)
    fused = fuse_files(rankings)
    places = {
        view: {name: rank for rank, name in enumerate(names, start=1)}
        for view, names in rankings.items()
    }
    return Location(
        files=tuple(
            LocatedFile(
                file=name,
                ranks={view: at[name] for view, at in places.items() if name in at},
                span=_span(spans[name]),
            )
            for name in fused[:top_k]
        ),
        agree=views_agree(rankings, fused),
        views=tuple(rankings),
    )


def _dense_files(dense: DenseView, query: str) -> dict[str, tuple[int, int, str]]:
    files: dict[str, tuple[int, int, str]] = {}
    for hit in dense.search(query[:_DENSE_QUERY_CHARS], _DENSE_HITS, level="l2"):
        if hit.file not in files and is_candidate(hit.file):
            files[hit.file] = (hit.start_line, hit.end_line, hit.node_name or "")
            if len(files) == RANKED_FILES:
                break
    return files


def _span(lines: tuple[int, int, str]) -> Span:
    # Stored chunks count lines from 0; everything shown to a reader from 1.
    start, end, symbol = lines
    return Span(start + 1, end + 1, symbol.split(":")[-1][:_SYMBOL_CHARS])


def excerpt(text: str, span: Span) -> list[str]:
    """The first lines of *span* that are not blank, each cut to a fixed width."""

    lines = text.split("\n")[span.start_line - 1 : span.end_line]
    return [line.rstrip()[:_EXCERPT_LINE_CHARS] for line in lines if line.strip()][
        :_EXCERPT_LINES
    ]


_ANSWER_FORMAT = (
    'End with exactly one JSON code block: ```json\n{"files": ["path/one.ext"]}\n```'
    " with at most 5 repository-relative paths, most certain first."
)


def build_prompt(issue: str, location: Location, read: Callable[[str], str]) -> str:
    """Write the first message to an agent that has to name the files to change.

    When the views agree, the message holds the candidates with a few lines of
    each, read through *read*, and asks for an answer without any tool. Send it
    with tools turned off. Otherwise it asks for a search and gives the first
    candidates as a hint. The wording is the one the rule was tested with.
    """

    issue_block = f"<issue>\n{issue[:MAX_ISSUE_CHARS]}\n</issue>\n\n"
    if not location.agree:
        listing = "\n".join(
            f"{at}. {_place(row)} ({row.span.symbol})"
            for at, row in enumerate(location.files[:HINT_FILES], start=1)
        )
        return (
            "Find the existing source files (not tests or docs) that have to be "
            f"changed to resolve the issue below.\n\n{issue_block}"
            "# Candidate files from a repository index\n"
            "Ranked by estimated relevance to the issue, each with the line range "
            "that matched best. The list can be incomplete or wrong. Use it "
            "together with your own search, and read the code before you decide.\n"
            f"{listing}\n\n{_ANSWER_FORMAT}"
        )
    entries = []
    for row in location.files[:ANSWER_FILES]:
        ranks = ", ".join(
            f"{view} #{row.ranks[view]}"
            for view in VIEW_WEIGHTS
            if row.ranks.get(view, _SHOWN_RANK + 1) <= _SHOWN_RANK
        )
        entry = f"- {_place(row)}" + (f" ({ranks})" if ranks else "")
        for line in excerpt(read(row.file), row.span):
            entry += f"\n    | {line}"
        entries.append(entry)
    return (
        "You are locating code for the issue below. You cannot open or search the "
        "repository: all you have is the list of candidate files after the issue, "
        "ranked by a repository index (index view and rank in parentheses), each "
        f"with its location and a few lines from it.\n\n{issue_block}"
        "Candidates:\n\n" + "\n".join(entries) + "\n\n"
        "Choose the existing source files (not tests or docs) that have to be "
        "changed to resolve the issue. Do not run any commands.\n\n" + _ANSWER_FORMAT
    )


def _place(row: LocatedFile) -> str:
    return f"{row.file}:{row.span.start_line}-{row.span.end_line}"


__all__ = [
    "AGREEMENT_DEPTH",
    "ANSWER_FILES",
    "HINT_FILES",
    "MAX_ISSUE_CHARS",
    "LocatedFile",
    "Location",
    "Span",
    "VIEW_WEIGHTS",
    "build_prompt",
    "excerpt",
    "fuse_files",
    "is_candidate",
    "locate",
    "views_agree",
]
