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

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional

from ..threads.touched import language_for_path, parse_unified_diff
from ..work.git import git
from . import DEFAULT_COMMITS
from .symbols import innermost, node_file, source_spans

_MAX_DIFF = 400_000
_SEP, _END = "\x1f", "\x1e"
#: Git processes at once; nearly all of a build is waiting for git.
_WORKERS = 8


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


class _Files:
    """Files of a repository's commits, read through one ``git cat-file``.

    A process for each file would be most of the time an index takes.
    """

    def __init__(self, root: Path):
        self._git = subprocess.Popen(
            ["git", "-C", str(root), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def __enter__(self) -> "_Files":
        return self

    def __exit__(self, *_exc: object) -> None:
        for pipe in (self._git.stdin, self._git.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        self._git.kill()
        self._git.wait()

    def read(self, ref: str, path: str) -> Optional[str]:
        """A file's text at ``ref``; None when it is not a file there."""

        if "\n" in path:
            return None
        ask, answer = self._git.stdin, self._git.stdout
        assert ask is not None and answer is not None
        try:
            ask.write(f"{ref}:{path}\n".encode("utf-8", "surrogateescape"))
            ask.flush()
            head = answer.readline().split()
            if len(head) != 3 or not head[2].isdigit():
                return None  # "<name> missing"
            data = answer.read(int(head[2]) + 1)[:-1]
        except (OSError, ValueError):
            return None
        if head[1] != b"blob":
            return None
        return data.decode("utf-8", "surrogateescape").replace("\r\n", "\n")


def _diff_of(root: Path, sha: str) -> Optional[str]:
    return git(root, "show", "--format=", "-U0", "--no-color", "--no-renames", sha)


def _symbols_of_commit(
    files: _Files, sha: str, parent: Optional[str], diff: Optional[str]
) -> dict[str, int]:
    if not diff or len(diff) > _MAX_DIFF:
        return {}
    found: dict[str, int] = {}
    for change in parse_unified_diff(diff):
        new_path, old_path = change.new_path, change.old_path
        if new_path and language_for_path(new_path) and change.new_ranges:
            source = files.read(sha, new_path)
            if source is not None:
                spans = source_spans(new_path, source)
                for start, end in change.new_ranges:
                    for line in range(start, min(end, start + 2000) + 1):
                        for node in innermost(spans, [line]):
                            found[node] = found.get(node, 0) + 1
        if parent and old_path and language_for_path(old_path) and change.old_ranges:
            source = files.read(parent, old_path)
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


def read_history(
    root: Path,
    limit: int = DEFAULT_COMMITS,
    known: Iterable[CommitMemory] = (),
) -> list[CommitMemory]:
    """The newest ``limit`` commits reachable from HEAD, newest first.

    What a commit changed never changes, so a commit among ``known`` (from an
    earlier index, of this or another worktree) is not read again; whether
    its lines still stand at this HEAD always is.
    """

    root = Path(root)
    read_before: Mapping[str, CommitMemory] = {c.sha: c for c in known}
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
    parents_of: dict[str, Optional[str]] = {}
    for record in log.split(_END):
        fields = record.strip("\n").split(_SEP)
        if len(fields) < 6:
            continue
        sha, parents, date, author, subject, body = fields[:6]
        parents_of[sha] = parents.split()[0] if parents.split() else None
        commit = CommitMemory(
            sha,
            date,
            author,
            subject.strip(),
            body.strip()[:4000],
            [],
        )
        commits.append(commit)
    fresh = []
    for commit in commits:
        before = read_before.get(commit.sha)
        if before is None:
            fresh.append(commit)
        else:
            commit.files, commit.symbols = list(before.files), dict(before.symbols)
    with ThreadPoolExecutor(_WORKERS) as pool, _Files(root) as files:
        names = pool.map(
            lambda c: git(root, "show", "--format=", "--name-only", c.sha) or "", fresh
        )
        diffs = pool.map(lambda c: _diff_of(root, c.sha), fresh)
        for commit, listed, diff in zip(fresh, names, diffs, strict=True):
            commit.files = [n for n in listed.splitlines() if n][:200]
            commit.symbols = _symbols_of_commit(
                files, commit.sha, parents_of[commit.sha], diff
            )
        _mark_replaced(root, commits, files, pool)
    return commits


def _mark_replaced(
    root: Path, commits: list[CommitMemory], files: _Files, pool: ThreadPoolExecutor
) -> None:
    """For each commit's symbols: later commits that rewrote lines it wrote there."""

    order = {c.sha: i for i, c in enumerate(commits)}  # 0 = newest
    head_spans: dict[str, tuple] = {}
    blames: dict[str, list[str]] = {}
    # (commit, symbol, lines it added, where the symbol is now, later commits)
    doubtful: list[tuple[CommitMemory, str, int, tuple, list[str]]] = []
    for commit in commits:
        for node, added in commit.symbols.items():
            if not added:
                continue
            later = [
                c.sha
                for c in commits[: order[commit.sha]]
                if node in c.symbols and c.sha != commit.sha
            ]
            if not later:
                continue
            path = node_file(node)
            if path not in head_spans:
                source = files.read("HEAD", path)
                head_spans[path] = source_spans(path, source) if source else ()
            span = next((s for s in head_spans[path] if s[2] == node), None)
            if span is None:
                continue  # the symbol is gone; nothing at HEAD to compare
            doubtful.append((commit, node, added, span, later))
    paths = sorted({node_file(node) for _, node, _, _, _ in doubtful})
    blames.update(zip(paths, pool.map(lambda p: _blame(root, p), paths), strict=True))
    for commit, node, added, span, later in doubtful:
        lines = blames[node_file(node)][span[0] - 1 : span[1]]
        kept = sum(1 for sha in lines if sha == commit.sha)
        if kept < added:
            commit.replaced[node] = list(reversed(later))[:5]
            commit.kept[node] = [kept, added]


__all__ = ["CommitMemory", "DEFAULT_COMMITS", "read_history"]
