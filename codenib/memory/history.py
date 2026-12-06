# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Recent commits, each tied to the symbols it changed, and whether it still stands.

A commit message is often the only place a decision was written down. It is
tied to the symbols whose lines the commit changed, on each side of its diff.
Then ``git blame`` of the current file says whether the commit's lines in a
symbol are still there: when none are and later commits changed the symbol,
the decision may have been undone, possibly by a commit whose message says
something else entirely (``perf: simplify``). That is read from git alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..threads.touched import language_for_path, parse_unified_diff
from ..work.git import git
from . import DEFAULT_COMMITS
from .symbols import innermost, node_file, source_spans

_MAX_DIFF = 400_000
_SEP, _END = "\x1f", "\x1e"


@dataclass
class CommitMemory:
    sha: str
    date: str
    author: str
    subject: str
    body: str
    files: list[str]
    #: symbol -> lines the commit added in it (0 when it only removed lines)
    symbols: dict[str, int] = field(default_factory=dict)
    #: symbol -> later commits that rewrote lines this commit wrote there
    replaced: dict[str, list[str]] = field(default_factory=dict)
    #: symbol -> [lines of this commit still there at HEAD, lines it wrote]
    kept: dict[str, list[int]] = field(default_factory=dict)

    def to_json(self) -> dict:
        return {
            "sha": self.sha,
            "date": self.date,
            "author": self.author,
            "subject": self.subject,
            "body": self.body,
            "files": self.files,
            "symbols": self.symbols,
            "replaced": self.replaced,
            "kept": self.kept,
        }

    @classmethod
    def from_json(cls, data: dict) -> "CommitMemory":
        return cls(
            data["sha"],
            data.get("date", ""),
            data.get("author", ""),
            data.get("subject", ""),
            data.get("body", ""),
            list(data.get("files") or ()),
            dict(data.get("symbols") or {}),
            {k: list(v) for k, v in (data.get("replaced") or {}).items()},
            {k: list(v) for k, v in (data.get("kept") or {}).items()},
        )


def _show(root: Path, ref: str, path: str) -> Optional[str]:
    return git(root, "show", f"{ref}:{path}")


def _symbols_of_commit(root: Path, sha: str, parent: Optional[str]) -> dict[str, int]:
    diff = git(root, "show", "--format=", "-U0", "--no-color", "--no-renames", sha)
    if not diff or len(diff) > _MAX_DIFF:
        return {}
    found: dict[str, int] = {}
    for change in parse_unified_diff(diff):
        new_path, old_path = change.new_path, change.old_path
        if new_path and language_for_path(new_path) and change.new_ranges:
            source = _show(root, sha, new_path)
            if source is not None:
                spans = source_spans(new_path, source)
                for start, end in change.new_ranges:
                    for line in range(start, min(end, start + 2000) + 1):
                        for node in innermost(spans, [line]):
                            found[node] = found.get(node, 0) + 1
        if parent and old_path and language_for_path(old_path) and change.old_ranges:
            source = _show(root, parent, old_path)
            if source is not None:
                spans = source_spans(old_path, source)
                lines = [
                    line
                    for start, end in change.old_ranges
                    for line in range(start, min(end, start + 2000) + 1)
                ]
                for node in innermost(spans, lines):
                    found.setdefault(node, 0)
    return found


def _blame(root: Path, path: str) -> list[str]:
    """The commit of each line of ``path`` at HEAD, index 0 = line 1."""

    out = git(root, "blame", "--porcelain", "HEAD", "--", path, timeout=60)
    if not out:
        return []
    shas: list[str] = []
    for line in out.splitlines():
        head = line.split(" ", 3)
        if len(head) >= 3 and len(head[0]) == 40 and head[1].isdigit():
            final = int(head[2])
            while len(shas) < final:
                shas.append("")
            shas[final - 1] = head[0]
    return shas


def read_history(root: Path, limit: int = DEFAULT_COMMITS) -> list[CommitMemory]:
    """The newest ``limit`` commits reachable from HEAD, newest first."""

    root = Path(root)
    log = git(
        root,
        "log",
        f"-n{limit}",
        "--no-merges",
        f"--format=%H{_SEP}%P{_SEP}%aI{_SEP}%an{_SEP}%s{_SEP}%b{_END}",
        timeout=60,
    )
    if not log:
        return []
    commits: list[CommitMemory] = []
    for record in log.split(_END):
        fields = record.strip("\n").split(_SEP)
        if len(fields) < 6:
            continue
        sha, parents, date, author, subject, body = fields[:6]
        parent = parents.split()[0] if parents.split() else None
        names = git(root, "show", "--format=", "--name-only", sha) or ""
        commit = CommitMemory(
            sha,
            date,
            author,
            subject.strip(),
            body.strip()[:4000],
            [n for n in names.splitlines() if n][:200],
        )
        commit.symbols = _symbols_of_commit(root, sha, parent)
        commits.append(commit)
    _mark_replaced(root, commits)
    return commits


def _mark_replaced(root: Path, commits: list[CommitMemory]) -> None:
    """For each commit's symbols: later commits that rewrote lines it wrote there."""

    order = {c.sha: i for i, c in enumerate(commits)}  # 0 = newest
    head_spans: dict[str, tuple] = {}
    blames: dict[str, list[str]] = {}
    for commit in commits:
        for node, added in commit.symbols.items():
            if not added:
                continue
            path = node_file(node)
            if path not in head_spans:
                source = _show(root, "HEAD", path)
                head_spans[path] = source_spans(path, source) if source else ()
            span = next((s for s in head_spans[path] if s[2] == node), None)
            if span is None:
                continue  # the symbol is gone; nothing at HEAD to compare
            if path not in blames:
                blames[path] = _blame(root, path)
            lines = blames[path][span[0] - 1 : span[1]]
            kept = sum(1 for sha in lines if sha == commit.sha)
            if kept >= added:
                continue
            later = [
                c.sha
                for c in commits[: order[commit.sha]]
                if node in c.symbols and c.sha != commit.sha
            ]
            if later:
                commit.replaced[node] = list(reversed(later))[:5]
                commit.kept[node] = [kept, added]


__all__ = ["CommitMemory", "DEFAULT_COMMITS", "read_history"]
