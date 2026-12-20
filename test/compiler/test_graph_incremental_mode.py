# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A stale Python graph is patched by default; CODENIB_GRAPH_INCREMENTAL=off stops it."""

from __future__ import annotations

import logging

import pytest

from codenib.compiler import index_compiler as index_compiler_module
from codenib.compiler import source_inventory
from codenib.compiler.index_builders import IndexBuilderRegistry
from codenib.compiler.index_compiler import (
    GRAPH_INCREMENTAL_ENV,
    IndexCompiler,
    graph_incremental_mode,
)
from codenib.compiler.manifest import IndexEntry
from codenib.repository_source_selection import RepositorySourceSelection


@pytest.mark.parametrize("value", [None, "", "builder", "Builder", " on ", "1"])
def test_patching_is_on_unless_turned_off(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(GRAPH_INCREMENTAL_ENV, raising=False)
    else:
        monkeypatch.setenv(GRAPH_INCREMENTAL_ENV, value)

    assert graph_incremental_mode() == "builder"


@pytest.mark.parametrize("value", ["off", "OFF", "0", "false", "no", "full"])
def test_off_turns_patching_off(monkeypatch, value):
    monkeypatch.setenv(GRAPH_INCREMENTAL_ENV, value)

    assert graph_incremental_mode() is None


def test_an_unknown_value_turns_patching_off_and_says_so(monkeypatch, caplog):
    monkeypatch.setenv(GRAPH_INCREMENTAL_ENV, "disabled")
    logger = logging.getLogger(index_compiler_module.__name__)
    logger.addHandler(caplog.handler)
    caplog.set_level(logging.WARNING, logger=logger.name)
    try:
        assert graph_incremental_mode() is None
    finally:
        logger.removeHandler(caplog.handler)

    assert "disabled" in caplog.text


class _PatchingBuilder:
    def patch_changed_files(self, *arguments, **options):  # pragma: no cover
        raise AssertionError("the compiler only asks which files changed")


def _changed_files(monkeypatch, tmp_path):
    """Run the compiler's gate and report whether it read the previous inventory."""

    selection = RepositorySourceSelection()
    previous = IndexEntry(
        index_type="symbol_graph",
        path=str(tmp_path / "symbol_graph"),
        built_at="",
        built_at_epoch=0.0,
        status="fresh",
        source_fingerprint="sha256-v2:previous",
        source_selection_digest=selection.digest,
    )
    read = []

    def load(*arguments, **options):
        read.append(arguments)
        raise ValueError("no inventory in this test")

    monkeypatch.setattr(source_inventory, "load_source_inventory", load)
    compiler = IndexCompiler(IndexBuilderRegistry())
    changed = compiler._changed_files(
        "symbol_graph",
        _PatchingBuilder(),
        previous,
        repo_path=str(tmp_path),
        cache=str(tmp_path),
        source_selection=selection,
        source_fingerprint="sha256-v2:current",
    )
    return changed, bool(read)


def test_by_default_the_compiler_looks_for_changed_files(monkeypatch, tmp_path):
    monkeypatch.delenv(GRAPH_INCREMENTAL_ENV, raising=False)

    changed, read_inventory = _changed_files(monkeypatch, tmp_path)

    # The inventory is unreadable here, so the graph is rebuilt; but the
    # compiler went looking, which it does only when it may patch.
    assert changed is None
    assert read_inventory


def test_off_rebuilds_without_looking_for_changed_files(monkeypatch, tmp_path):
    monkeypatch.setenv(GRAPH_INCREMENTAL_ENV, "off")

    changed, read_inventory = _changed_files(monkeypatch, tmp_path)

    assert changed is None
    assert not read_inventory
