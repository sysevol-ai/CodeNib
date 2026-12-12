# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""How a builder patch carries the position index of files it did not rebuild."""

from __future__ import annotations

from codenib.graph.incremental.builder_patch import _merged_occurrences
from codenib.scip_interface.lsp_occurrence_index import (
    SCIPOccurrence,
    SCIPOccurrenceIndex,
)

PREFIX = "scip-python python shop 1 "
DEFINITION, REFERENCE = 1, 8


def _at(path, line, symbol, roles=REFERENCE, column=4):
    return SCIPOccurrence(path, line, column, line, column + 5, symbol, roles)


def _debug(line):
    return f"{PREFIX}`shop.app`/App#debug(_codenib_l{line}_c8)."


def _merge(old, new):
    return sorted(
        _merged_occurrences(
            SCIPOccurrenceIndex(old),
            SCIPOccurrenceIndex(new),
            {"shop/app.py"},
            was=PREFIX,
            now=PREFIX,
        ).occurrences,
        key=repr,
    )


def test_a_site_refers_once_to_each_moved_same_named_definition():
    # A getter and a setter named debug both moved; run.py, not rebuilt,
    # refers to both from one site.
    old = [
        _at("shop/app.py", 5, _debug(5), DEFINITION),
        _at("shop/app.py", 9, _debug(9), DEFINITION),
        _at("shop/run.py", 3, _debug(5)),
        _at("shop/run.py", 3, _debug(9)),
    ]
    new = [
        _at("shop/app.py", 8, _debug(8), DEFINITION),
        _at("shop/app.py", 12, _debug(12), DEFINITION),
    ]

    merged = _merge(old, new)

    assert [o for o in merged if o.file_path == "shop/run.py"] == sorted(
        [_at("shop/run.py", 3, _debug(8)), _at("shop/run.py", 3, _debug(12))],
        key=repr,
    )


def test_a_repeated_reference_to_a_local_symbol_is_kept():
    # pyrefly can report one local reference twice. Local symbols are named
    # per file, so a rebuilt file defining its own "local 3" says nothing
    # about run.py's.
    old = [
        _at("shop/app.py", 2, "local 3", DEFINITION),
        _at("shop/run.py", 1, "local 3", DEFINITION),
        _at("shop/run.py", 4, "local 3"),
        _at("shop/run.py", 4, "local 3"),
    ]
    new = [_at("shop/app.py", 2, "local 3", DEFINITION)]

    merged = _merge(old, new)

    assert merged.count(_at("shop/run.py", 4, "local 3")) == 2
