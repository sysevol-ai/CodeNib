# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Compressed sparse rows for the file-to-edge range index."""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Sequence

_MASK = (1 << 32) - 1


class AnchorRow(Sequence):
    """One file's slice of a shared sorted uint64 buffer (line, edge id)."""

    __slots__ = ("data", "start", "stop")

    def __init__(self, data, start, stop):
        self.data = data
        self.start = start
        self.stop = stop

    def __len__(self):
        return self.stop - self.start

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        pos = range(self.start, self.stop)[index]
        word = self.data[pos]
        return word >> 32, word & _MASK

    def __iter__(self):
        for i in range(self.start, self.stop):
            word = self.data[i]
            yield word >> 32, word & _MASK

    def __eq__(self, other):
        if isinstance(other, AnchorRow):
            return (
                self.data[self.start : self.stop]
                == other.data[other.start : other.stop]
            )
        if isinstance(other, Sequence):
            return len(self) == len(other) and all(
                a == b for a, b in zip(self, other, strict=True)
            )
        return NotImplemented

    def __reduce__(self):
        # Ordinary pickles must remain readable without this module.
        return list, (), None, iter(self)

    def edge_ids(self, start_line, end_line):
        lo = bisect_left(self.data, start_line << 32, self.start, self.stop)
        hi = bisect_left(self.data, (end_line + 1) << 32, lo, self.stop)
        return (self.data[i] & _MASK for i in range(lo, hi))


def pack_rows(files, lines):
    """Keep unusual legacy coordinates intact rather than truncating them."""
    if len(lines) > _MASK:
        return None
    rows = defaultdict(list)
    for eid, (path, line) in enumerate(zip(files, lines, strict=True)):
        if path and line is not None:
            if type(line) is not int or not 0 <= line <= _MASK:
                return None
            rows[path].append((line << 32) | eid)
    data = array("Q")
    anchors = {}
    for path, words in rows.items():
        start = len(data)
        words.sort()
        data.extend(words)
        words.clear()
        anchors[path] = AnchorRow(data, start, len(data))
    return anchors
