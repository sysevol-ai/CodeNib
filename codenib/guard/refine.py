# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Propose strict subsets of one verified restoration, using current test calls."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from .impact import DiffHunk, file_hunks
from .isolate import _expand, _links


@dataclass(frozen=True)
class Edit:
    path: str
    hunk: DiffHunk | None
    current: range
    candidate: range


def edits(diff, files):
    """Map each selected hunk to both copies, accounting for earlier restorations."""
    by_path = {a: hs for a, b, hs in file_hunks(diff) if a == b}
    for path, selected in sorted(files.items()):
        hunks = by_path.get(path)
        if not hunks:
            # New or deleted files can only be kept or dropped in their entirety.
            yield Edit(path, None, range(0), range(0))
            continue
        offset = 0
        for h in hunks:
            if selected is not None and asdict(h) not in selected:
                continue
            # A Git insertion of zero current lines names the preceding line.
            start = h.current_start + int(not h.current_count)
            current = range(start, start + h.current_count)
            restored = range(start + offset, start + offset + h.base_count)
            yield Edit(path, h, current, restored)
            offset += h.base_count - h.current_count


def trace_lines(parts, stage):
    lines = defaultdict(list)
    for edit in parts:
        span = getattr(edit, stage)
        if span:
            lines[edit.path].extend(span)
    return dict(lines)


def _hits(run, edit, lines):
    if edit.hunk is None:
        return set(run["file_tests"].get(edit.path, ()))
    tests = run["hunk_tests"].get(edit.path, {})
    return {t for line in lines for t in tests.get(str(line), ())}


def _protect_declarations(root, parts, exposed):
    """Keep changed imports and parameters used by an executed feature edit."""
    by_path = defaultdict(dict)
    for edit in parts:
        if edit.hunk is not None:
            by_path[edit.path][edit.hunk] = edit
    protected = exposed.copy()
    for path, local in by_path.items():
        touched = {h for h, edit in local.items() if edit in exposed}
        if not touched or len(touched) == len(local):
            continue
        links = _links((root / path).read_bytes(), local, current=True)
        expanded, _ = _expand(touched, links)
        protected.update(local[h] for h in expanded)
    return protected


def _cuts(parts, current, candidate, restored, lost, root):
    """Calls guide the order only. Always retest the entire joint proposal."""
    risk, support = {}, {}
    for edit in parts:
        hits = _hits(current, edit, edit.current)
        risk[edit] = lost & hits
        support[edit] = restored & (hits | _hits(candidate, edit, edit.candidate))
    exposed = {e for e in parts if risk[e]}
    reached = {e for e in parts if support[e]}
    protected = _protect_declarations(root, parts, exposed)
    if protected != exposed:
        yield "protect_dependencies", protected
    yield "protect", exposed
    yield "protect_only", exposed - reached
    yield "keep_reached", set(parts) - reached

    # A test may also call a shared entry point or its dependencies. Keep
    # the other files fixed first, then try individual cuts within each.
    by_path = defaultdict(set)
    for edit in parts:
        by_path[edit.path].add(edit)
    order = sorted(parts, key=lambda e: (-len(risk[e]), len(support[e])))
    for path in dict.fromkeys(e.path for e in order):
        local = by_path[path]
        yield "protect_file", local & exposed
        yield "keep_reached_in_file", local - reached
        yield "keep_file", local
    for edit in order:
        yield "keep_edit", {edit}
    for edit in sorted(parts, key=lambda e: (-len(support[e]), len(risk[e]))):
        yield "restore_edit", by_path[edit.path] - {edit}
        yield "restore_only", set(parts) - {edit}


def proposals(parts, files, current, candidate, recovered, lost, root):
    """Never include an edit outside the selected cumulative diagnosis."""
    seen = set()
    for why, cut in _cuts(parts, current, candidate, set(recovered), set(lost), root):
        if not cut or len(cut) == len(parts):
            continue
        key = frozenset(cut)
        if key in seen:
            continue
        seen.add(key)
        result = files.copy()
        for path in sorted({e.path for e in cut}):
            kept = [asdict(e.hunk) for e in parts if e.path == path and e not in cut]
            if kept:
                result[path] = kept
            else:
                del result[path]
        yield why, result
