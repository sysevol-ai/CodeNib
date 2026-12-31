#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for shared code chunker behavior."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import List, Optional, Tuple

import pytest

from codenib.code_chunking.base import (
    DEFAULT_L0_RAW_FALLBACK_MAX_LINES,
    BaseCodeChunker,
)


class StubCodeChunker(BaseCodeChunker):
    """Minimal concrete chunker for base-class tests."""

    def _build_file_skeleton(
        self,
        definitions: List[Tuple],
        code_content: str,
        include_l2: Optional[bool] = None,
    ) -> str:
        return ""

    def _find_top_level_definitions(
        self, root_node, include_l2_in_file_skeleton: bool = False
    ) -> List[Tuple]:
        return []

    def _extract_signature_text(self, node, def_type: str, code_content: str) -> str:
        return ""

    def _extract_function_name(self, node) -> Optional[str]:
        return None

    def _extract_class_name(self, node) -> Optional[str]:
        return None


@pytest.fixture(autouse=True)
def clear_language_cache():
    BaseCodeChunker._language_cache.clear()
    yield
    BaseCodeChunker._language_cache.clear()


def test_tree_sitter_language_load_is_cached_per_language(monkeypatch):
    calls = []
    languages = {"python": object(), "go": object()}

    def fake_get_language(language: str):
        calls.append(language)
        return languages[language]

    monkeypatch.setattr("codenib.code_chunking.base.get_language", fake_get_language)
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda language: object()),
    )

    first = StubCodeChunker("python")
    second = StubCodeChunker("python")
    third = StubCodeChunker("go")

    assert calls == ["python", "go"]
    assert first.tree_sitter_language is second.tree_sitter_language
    assert third.tree_sitter_language is languages["go"]


def test_l0_empty_skeleton_falls_back_to_full_file(monkeypatch, tmp_path):
    source = tmp_path / "declarations.h"
    content = "#define VALUE 1\n"
    source.write_text(content, encoding="utf-8")

    parser = SimpleNamespace(parse=lambda _code: SimpleNamespace(root_node=object()))
    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: parser),
    )

    chunker = StubCodeChunker("cpp", chunk_depth=0, skeleton_mode=True)
    chunks = chunker.chunk_file(str(source), relative_path="include/declarations.h")

    assert len(chunks) == 1
    assert chunks[0].chunk_type == "file"
    assert chunks[0].content == f"include/declarations.h\n{content}"
    assert chunks[0].node_id == "include/declarations.h"


def test_chunk_file_replaces_invalid_utf8_bytes(monkeypatch, tmp_path):
    source = tmp_path / "legacy.py"
    source.write_bytes(b"value = b\x80\n")

    parser = SimpleNamespace(parse=lambda _code: SimpleNamespace(root_node=object()))
    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: parser),
    )

    chunker = StubCodeChunker("python", chunk_depth=0)
    chunks = chunker.chunk_file(str(source), relative_path="legacy.py")

    assert len(chunks) == 1
    assert "\ufffd" in chunks[0].content


def test_chunk_source_reuses_parser_without_reopening_a_path(monkeypatch):
    parser = SimpleNamespace(parse=lambda _code: SimpleNamespace(root_node=object()))
    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: parser),
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_read_source",
        staticmethod(lambda _path: pytest.fail("chunk_source reopened a path")),
    )

    chunker = StubCodeChunker("python", chunk_depth=0)
    chunks = chunker.chunk_source(
        "value = 1\n",
        file_path="src/app.py",
        relative_path="src/app.py",
    )

    assert len(chunks) == 1
    assert chunks[0].file == "src/app.py"
    assert chunks[0].node_id == "src/app.py"
    assert chunks[0].content == "src/app.py\nvalue = 1\n"


@pytest.mark.parametrize(
    ("content", "file_path", "relative_path", "message"),
    [
        (b"value = 1", "src/app.py", "src/app.py", "exact text"),
        ("value = 1", "", "src/app.py", "file path"),
        ("value = 1", "src/app.py", "", "relative path"),
    ],
)
def test_chunk_source_rejects_noncanonical_inputs(
    monkeypatch,
    content,
    file_path,
    relative_path,
    message,
):
    parser = SimpleNamespace(parse=lambda _code: SimpleNamespace(root_node=object()))
    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: parser),
    )
    chunker = StubCodeChunker("python", chunk_depth=0)

    with pytest.raises(TypeError, match=message):
        chunker.chunk_source(
            content,
            file_path=file_path,
            relative_path=relative_path,
        )


def test_tree_walkers_handle_deeper_trees_than_python_recursion_limit():
    target = SimpleNamespace(type="target", children=[])
    branch = target
    for _ in range(1500):
        branch = SimpleNamespace(type="nested", children=[branch])
    later_target = SimpleNamespace(type="target", children=[])
    root = SimpleNamespace(type="root", children=[branch, later_target])
    chunker = object.__new__(StubCodeChunker)

    assert chunker._find_first_child(root, ("target",)) is target
    assert chunker._find_nodes_by_type(root, "target") == [target, later_target]


def test_two_threads_can_read_with_one_chunker(monkeypatch):
    """A tree-sitter parser refuses a second text while it is at one."""

    busy = threading.Lock()

    def parse(_code):
        if not busy.acquire(blocking=False):
            raise RuntimeError("the parser is already in use")
        time.sleep(0.02)
        busy.release()
        return SimpleNamespace(root_node=object())

    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: SimpleNamespace(parse=parse)),
    )
    chunker = StubCodeChunker("cpp", chunk_depth=0)

    def read(name):
        return chunker.chunk_source("int a;\n", file_path=name, relative_path=name)

    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(read, ["a.metal", "b.metal", "c.metal", "d.metal"]))
    assert [chunks[0].node_id for chunks in found] == [
        "a.metal",
        "b.metal",
        "c.metal",
        "d.metal",
    ]


@pytest.mark.parametrize(
    ("configured_limit", "expected_limit"),
    [(None, DEFAULT_L0_RAW_FALLBACK_MAX_LINES), (100, 100)],
)
def test_l0_empty_skeleton_fallback_is_bounded(
    monkeypatch, tmp_path, configured_limit, expected_limit
):
    source = tmp_path / "generated.h"
    source.write_text(
        "".join(f"#define VALUE_{line} {line}\n" for line in range(5000)),
        encoding="utf-8",
    )

    parser = SimpleNamespace(parse=lambda _code: SimpleNamespace(root_node=object()))
    monkeypatch.setattr(
        "codenib.code_chunking.base.get_language", lambda _lang: object()
    )
    monkeypatch.setattr(
        BaseCodeChunker,
        "_create_parser",
        staticmethod(lambda _language: parser),
    )

    chunker = StubCodeChunker(
        "cpp",
        max_lines_per_chunk=configured_limit,
        chunk_depth=0,
        skeleton_mode=True,
    )
    chunks = chunker.chunk_file(str(source), relative_path="include/generated.h")

    assert len(chunks) == (5001 + expected_limit - 1) // expected_limit
    assert all(
        chunk.end_line - chunk.start_line + 1 <= expected_limit for chunk in chunks
    )
    assert all(chunk.node_id == "include/generated.h" for chunk in chunks)
