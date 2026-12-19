# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Rank source files by the commits that changed them.

Each commit is one row: the words of its message and the files it touched. An
issue that reads like an earlier commit points to the files of that commit,
also where the issue shares no word with the code itself.

A commit never changes once it exists, so a row is valid for every later
revision that still contains the commit. Reading a new revision therefore asks
Git only for the order of its commits and for the rows that are not known yet.
A rebase or a branch switch needs no special case.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Iterable

from ..git_snapshot import resolve_git_commit, run_git

HISTORY_SCHEMA = 1
MAX_COMMITS = 5000
# A commit that touches many files says little about any one of them.
MAX_COMMIT_FILES = 30
_MATCHED_COMMITS = 50
_K1, _B = 1.2, 0.75
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]+")
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")


def history_words(text: str) -> list[str]:
    """Lowercase words of *text*, with identifiers split at case changes."""

    return [
        part.lower()
        for word in _WORD.findall(text)
        for part in _PART.findall(word)
        if len(part) > 1
    ]


@dataclass(frozen=True, slots=True)
class CommitRow:
    """The words of one commit message and every file the commit touched."""

    commit: str
    words: dict[str, int]
    files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HistoryIndex:
    """The newest non-merge commits reachable from one revision, newest first."""

    head: str
    rows: tuple[CommitRow, ...]

    @classmethod
    def read(
        cls,
        repository: str | Path,
        revision: str = "HEAD",
        *,
        known: HistoryIndex | None = None,
    ) -> HistoryIndex:
        """Read *revision*, taking rows of commits that *known* already has."""

        head = resolve_git_commit(repository, revision)
        if known is not None and known.head == head:
            return known
        order = (
            run_git(
                repository,
                "log",
                "--no-merges",
                f"--max-count={MAX_COMMITS}",
                "--format=%H",
                head,
            )
            .decode("ascii")
            .split()
        )
        rows = {row.commit: row for row in known.rows} if known is not None else {}
        missing = [commit for commit in order if commit not in rows]
        rows.update((row.commit, row) for row in _read_rows(repository, missing))
        return cls(head=head, rows=tuple(rows[commit] for commit in order))

    def rank_files(
        self, query: str, files: Collection[str], *, top_k: int = 100
    ) -> list[str]:
        """Order *files* by the best matching commit that changed each one.

        Commits are scored with BM25 over their messages. A commit passes its
        score on to its files, divided by the logarithm of how many it touched.
        """

        visible = files if isinstance(files, (set, frozenset)) else set(files)
        rows = [
            (row.words, kept, len(row.files))
            for row in self.rows
            if len(row.files) <= MAX_COMMIT_FILES
            and (kept := [name for name in row.files if name in visible])
        ]
        if not rows:
            return []
        frequency = Counter(word for words, _, _ in rows for word in words)
        total = sum(sum(words.values()) for words, _, _ in rows)
        mean_length = max(total / len(rows), 1)
        # Sorted, so that sums of floats do not depend on the hash seed.
        wanted = sorted(set(history_words(query)) & frequency.keys())
        idf = {
            word: math.log(
                1 + (len(rows) - frequency[word] + 0.5) / (frequency[word] + 0.5)
            )
            for word in wanted
        }
        scored = []
        for words, kept, touched in rows:
            norm = _K1 * (1 - _B + _B * sum(words.values()) / mean_length)
            score = sum(
                idf[word] * words[word] * (_K1 + 1) / (words[word] + norm)
                for word in wanted
                if word in words
            )
            if score > 0:
                scored.append((score, kept, touched))
        scored.sort(key=lambda item: -item[0])
        best: dict[str, float] = defaultdict(float)
        for score, kept, touched in scored[:_MATCHED_COMMITS]:
            for name in kept:
                best[name] = max(best[name], score / math.log2(1 + touched))
        return sorted(best, key=lambda name: (-best[name], name))[:top_k]

    def save(self, path: str | Path) -> None:
        """Write the rows to *path* in one step."""

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": HISTORY_SCHEMA,
            "head": self.head,
            "rows": [[row.commit, row.words, list(row.files)] for row in self.rows],
        }
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, separators=(",", ":"))
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: str | Path) -> HistoryIndex | None:
        """Read saved rows, or return ``None`` when they cannot be used."""

        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data["schema"] != HISTORY_SCHEMA or not _OBJECT_ID.match(data["head"]):
                return None
            rows = tuple(
                CommitRow(
                    str(commit),
                    {str(word): int(count) for word, count in words.items()},
                    tuple(map(str, files)),
                )
                for commit, words, files in data["rows"]
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return cls(head=data["head"], rows=rows)


def _read_rows(repository: str | Path, commits: list[str]) -> Iterable[CommitRow]:
    if not commits:
        return
    output = run_git(
        repository,
        "-c",
        "core.quotePath=false",
        "log",
        "--no-walk=unsorted",
        "--stdin",
        "--no-renames",
        "--no-show-signature",
        "--name-only",
        # An index can cover a subdirectory, and its paths start there.
        "--relative",
        "--format=%x00%H%n%s%n%b%x02",
        stdin="\n".join(commits).encode("ascii"),
    ).decode("utf-8", "replace")
    found = set()
    # A message cannot contain NUL. It can contain the second mark, but Git
    # quotes control characters in paths, so the last mark ends the message.
    for record in output.split("\0")[1:]:
        commit, _, rest = record.partition("\n")
        message, _, names = rest.rpartition("\x02")
        found.add(commit)
        yield CommitRow(
            commit,
            dict(Counter(history_words(message))),
            tuple(name for name in names.split("\n") if name.strip()),
        )
    absent = len(set(commits) - found)
    if absent:
        raise ValueError(f"Git returned no record for {absent} commits")


__all__ = ["CommitRow", "HistoryIndex", "history_words"]
