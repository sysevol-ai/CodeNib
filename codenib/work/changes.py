# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""What one checkout has changed since it left the trunk, down to symbols.

The change is everything from the checkout's base (its newest merge base with
the trunk) to its working tree: commits, staged and unstaged edits, and
untracked files. A changed line is attributed to the innermost chunk that
encloses it, on its own side of the diff, as ``codenib threads`` does: removed
lines in the base file, added lines in the working file. Symbols are chunk
node ids (``path:qualified.name``), so two checkouts on different bases agree
on what they touch.

Parsing is the slow part, so results are cached per checkout under a
fingerprint of the diff and of the untracked files' sizes and times.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

from ..threads.touched import (
    _blob_id,
    _chunk_spans,
    _chunker,
    _is_anonymous,
    language_for_path,
    parse_unified_diff,
)
from .git import untracked, working_diff

#: A whole file, in the 1-based inclusive ranges below.
WHOLE_FILE = (1, 10**9)
#: Files beyond this many are kept at file level: no symbols, to stay fast.
MAX_SYMBOL_FILES = 300
_MAX_SOURCE_BYTES = 2_000_000
CACHE_VERSION = 3


@dataclass
class Changes:
    """One checkout's change against its base."""

    files: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    #: Changed line ranges of each file as it is in the working tree.
    ranges: dict[str, list[list[int]]] = field(default_factory=dict)
    #: Files that only exist in the working tree, not in git.
    untracked: list[str] = field(default_factory=list)
    #: Files that did not exist at the base: committed, staged or untracked.
    added: list[str] = field(default_factory=list)
    #: Where each base file is changed, for telling whether a merge will conflict;
    #: see ``base_regions``.
    regions: dict[str, list[list[int]]] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.files

    def symbols_in(self, path: str) -> list[str]:
        prefix = path + ":"
        return [s for s in self.symbols if s.startswith(prefix)]

    def to_json(self) -> dict:
        return {
            "files": self.files,
            "symbols": self.symbols,
            "ranges": self.ranges,
            "untracked": self.untracked,
            "added": self.added,
            "regions": self.regions,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Changes":
        return cls(
            files=list(data.get("files") or []),
            symbols=list(data.get("symbols") or []),
            ranges={
                k: [list(r) for r in v] for k, v in (data.get("ranges") or {}).items()
            },
            untracked=list(data.get("untracked") or []),
            added=list(data.get("added") or []),
            regions={
                k: [list(r) for r in v] for k, v in (data.get("regions") or {}).items()
            },
        )


def symbol_name(symbol: str, path: str = "") -> str:
    """The qualified name of a node id, without its file path."""

    if path and symbol.startswith(path + ":"):
        return symbol[len(path) + 1 :]
    head, sep, tail = symbol.partition(":")
    return tail if sep and "." in Path(head).name else symbol


def symbol_path(symbol: str) -> str:
    head, sep, _ = symbol.partition(":")
    return head if sep else ""


@lru_cache(maxsize=2048)
def _source_spans(path: str, digest: str, language: str, source: str):
    del digest  # part of the cache key only
    try:
        chunks = _chunker(language).chunk_source(
            source, file_path=path, relative_path=path
        )
    except Exception:  # noqa: BLE001 - a parser failure degrades to file level
        return ()
    return tuple(
        (chunk.start_line + 1, chunk.end_line + 1, chunk.node_id)
        for chunk in chunks
        if chunk.node_id and not _is_anonymous(chunk.node_id)
    )


def file_spans(root: Path, path: str):
    """Chunks of a working-tree file as ``(start, end, node_id)``, 1-based."""

    language = language_for_path(path)
    if language is None:
        return ()
    target = root / path
    try:
        if not target.is_file() or target.stat().st_size > _MAX_SOURCE_BYTES:
            return ()
        source = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    digest = hashlib.sha1(source.encode("utf-8", "surrogateescape")).hexdigest()
    return _source_spans(path, digest, language, source)


def symbols_at(spans, ranges) -> set[str]:
    """Innermost symbols enclosing any line of ``ranges``."""

    found: set[str] = set()
    for start, end in ranges:
        if (start, end) == WHOLE_FILE:
            found.update(node for _, _, node in spans)
            continue
        for line in range(start, min(end, start + 5000) + 1):
            best = None
            for span_start, span_end, node in spans:
                if span_start <= line <= span_end and (
                    best is None or span_end - span_start < best[0]
                ):
                    best = (span_end - span_start, node)
            if best is not None:
                found.add(best[1])
    return found


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
_DIFF_FILE = re.compile(r"^diff --git ")
#: A region covering the whole file: a file both sides create or delete.
WHOLE_REGION = [0, 2**31]


def base_regions(diff: str) -> dict[str, list[list[int]]]:
    """Where a ``git diff -U0`` changes each base file, in half-line units.

    A changed line ``L`` covers ``[2L-1, 2L+1]`` and an insertion after line
    ``L`` is the point ``2L+1``, so two sides' regions meet exactly when git's
    three-way merge finds their changes overlapping or adjacent, which is when
    ``git merge`` stops with a conflict (unless both sides made the same edit).
    """

    regions: dict[str, list[list[int]]] = {}
    path: Optional[str] = None
    old: Optional[str] = None
    for line in diff.splitlines():
        if _DIFF_FILE.match(line):
            path = old = None
        elif line.startswith("--- "):
            old = _side_path(line[4:], "a/")
        elif line.startswith("+++ "):
            new = _side_path(line[4:], "b/")
            path = old or new
            if path and (old is None or new is None):
                regions[path] = [list(WHOLE_REGION)]
                path = None  # the whole file is the region; skip its hunks
        elif path:
            match = _HUNK.match(line)
            if match:
                start, count = int(match.group(1)), int(match.group(2) or 1)
                if count:
                    span = [2 * start - 1, 2 * (start + count - 1) + 1]
                else:
                    span = [2 * start + 1, 2 * start + 1]
                regions.setdefault(path, []).append(span)
    return regions


def regions_meet(mine: list[list[int]], theirs: list[list[int]]) -> Optional[int]:
    """The first base line where two sides' regions meet, or ``None``."""

    for lo, hi in mine:
        for their_lo, their_hi in theirs:
            if lo <= their_hi and their_lo <= hi:
                return max(1, (max(lo, their_lo) + 1) // 2)
    return None


def _side_path(raw: str, prefix: str) -> Optional[str]:
    raw = raw.split("\t", 1)[0].strip()
    if raw == "/dev/null":
        return None
    if raw.startswith('"') and raw.endswith('"'):
        raw = codecs.escape_decode(raw[1:-1].encode("utf-8"))[0].decode(
            "utf-8", errors="surrogateescape"
        )
    return raw[len(prefix) :] if raw.startswith(prefix) else raw


def _fingerprint(root: Path, base: str, diff: str, new_files: list[str]) -> str:
    digest = hashlib.sha256()
    digest.update(f"{CACHE_VERSION}\0{base}\0".encode())
    digest.update(diff.encode("utf-8", "surrogateescape"))
    for name in sorted(new_files):
        try:
            stat = (root / name).stat()
            digest.update(f"\0{name}\0{stat.st_size}\0{stat.st_mtime_ns}".encode())
        except OSError:
            digest.update(f"\0{name}\0-".encode())
    return digest.hexdigest()


def compute(root: Path, base: str) -> Changes:
    """The change of the checkout at ``root`` since ``base``, uncached."""

    diff = working_diff(root, base)
    if diff is None:
        return Changes()
    return _compute(root, base, diff, untracked(root))


def _compute(root: Path, base: str, diff: str, new_files: list[str]) -> Changes:
    files: set[str] = set()
    symbols: set[str] = set()
    ranges: dict[str, list[list[int]]] = {}
    added: set[str] = set(new_files)
    parsed = 0
    for change in parse_unified_diff(diff):
        for path in (change.old_path, change.new_path):
            if path:
                files.add(path)
        if change.new_path and not change.old_path:
            added.add(change.new_path)
        if change.new_path:
            spans = list(change.new_ranges) or ([] if change.old_path else [WHOLE_FILE])
            if not spans and change.old_ranges:
                # A pure deletion leaves no new lines; mark where it was.
                spans = [(max(1, a - 1), max(1, a)) for a, _ in change.old_ranges]
            ranges[change.new_path] = [list(r) for r in spans]
        if parsed >= MAX_SYMBOL_FILES:
            continue
        parsed += 1
        if change.old_path and change.old_ranges:
            language = language_for_path(change.old_path)
            blob = _blob_id(root, base, change.old_path) if language else None
            if blob:
                spans = _chunk_spans(str(root), blob, change.old_path, language)
                symbols |= symbols_at(spans, change.old_ranges)
        if change.new_path and change.new_ranges:
            symbols |= symbols_at(file_spans(root, change.new_path), change.new_ranges)
    regions = base_regions(diff)
    for name in new_files:
        regions[name] = [list(WHOLE_REGION)]
        files.add(name)
        ranges[name] = [list(WHOLE_FILE)]
        if parsed < MAX_SYMBOL_FILES:
            parsed += 1
            symbols |= symbols_at(file_spans(root, name), [WHOLE_FILE])
    return Changes(
        files=sorted(files),
        symbols=sorted(symbols),
        ranges=dict(sorted(ranges.items())),
        untracked=sorted(new_files),
        added=sorted(added),
        regions=dict(sorted(regions.items())),
    )


def checkout_changes(root: Path, base: str, cache: Optional[Path] = None) -> Changes:
    """The change of one checkout, reusing ``cache`` when nothing moved."""

    diff = working_diff(root, base)
    if diff is None:
        return Changes()
    new_files = untracked(root)
    if not diff.strip() and not new_files:
        return Changes()
    fingerprint = _fingerprint(root, base, diff, new_files)
    if cache is not None:
        try:
            stored = json.loads(cache.read_text("utf-8"))
            if stored.get("fingerprint") == fingerprint:
                return Changes.from_json(stored["changes"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    changes = _compute(root, base, diff, new_files)
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(f"{cache.name}.{os.getpid()}.tmp")
            tmp.write_text(
                json.dumps({"fingerprint": fingerprint, "changes": changes.to_json()}),
                encoding="utf-8",
            )
            tmp.replace(cache)
        except OSError:
            pass
    return changes


__all__ = [
    "Changes",
    "MAX_SYMBOL_FILES",
    "WHOLE_FILE",
    "checkout_changes",
    "compute",
    "file_spans",
    "symbol_name",
    "symbol_path",
    "symbols_at",
]
