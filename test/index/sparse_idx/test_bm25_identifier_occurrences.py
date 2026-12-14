# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Unit coverage for exact identifier occurrences over BM25 chunk metadata."""

from pathlib import Path

from codenib.code_chunking.base import CodeChunk
from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer


def _chunk(
    file: str,
    name: str,
    start_line: int,
    end_line: int,
    content: str,
) -> CodeChunk:
    return CodeChunk(
        content=content,
        start_line=start_line,
        end_line=end_line,
        chunk_type="function",
        name=name,
        file=file,
        node_id=f"{file}:{name}()",
    )


def test_identifier_occurrences_return_callers_not_definition(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    source = repo / "pkg" / "runtime.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "def index_is_current(name):\n"
        "    return name == 'fresh'\n"
        "\n"
        "def load_vector(manifest):\n"
        "    if not manifest.index_is_current('vector'):\n"
        "        return None\n"
        "    return open_vector()\n"
        "\n"
        "def unrelated():\n"
        "    index_is_currently = False\n"
        "    return index_is_currently\n",
        encoding="utf-8",
    )
    indexer = BM25CodeIndexer(
        chunks=[
            _chunk(
                "pkg/runtime.py",
                "index_is_current",
                0,
                1,
                "def index_is_current(name): ...",
            ),
            _chunk(
                "pkg/runtime.py",
                "load_vector",
                3,
                6,
                "def load_vector(manifest): ...",
            ),
            _chunk(
                "pkg/runtime.py",
                "unrelated",
                8,
                10,
                "def unrelated(): ...",
            ),
        ],
        project_root=str(repo),
    )

    results = indexer.search_identifier_occurrences("index_is_current")

    assert [node.node_name for node in results] == ["pkg/runtime.py:load_vector()"]
    assert results[0].start_line == 3
    assert "5 |     if not manifest.index_is_current('vector'):" in (
        results[0].content or ""
    )


def test_identifier_occurrences_reject_invalid_identifier(tmp_path: Path) -> None:
    indexer = BM25CodeIndexer(chunks=[], project_root=str(tmp_path))

    try:
        indexer.search_identifier_occurrences("index-is-current")
    except ValueError as exc:
        assert "single code identifier" in str(exc)
    else:
        raise AssertionError("expected an invalid identifier to be rejected")


def test_identifier_occurrences_rank_by_query_context(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    source = repo / "pkg" / "loaders.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "def load_graph(manifest):\n"
        "    return manifest.index_is_current('graph')\n"
        "\n"
        "def load_vector(manifest):\n"
        "    return manifest.index_is_current('vector')\n",
        encoding="utf-8",
    )
    indexer = BM25CodeIndexer(
        chunks=[
            _chunk("pkg/loaders.py", "load_graph", 0, 1, "load graph"),
            _chunk("pkg/loaders.py", "load_vector", 3, 4, "load vector"),
        ],
        project_root=str(repo),
    )

    results = indexer.search_identifier_occurrences(
        "index_is_current",
        context_query="index_is_current vector runtime load",
    )

    assert [node.node_name for node in results] == [
        "pkg/loaders.py:load_vector()",
        "pkg/loaders.py:load_graph()",
    ]


def test_batch_reads_once_and_honors_skeletons_and_changed_source(
    tmp_path, monkeypatch
):
    source = tmp_path / "calls.py"
    source.write_text("alpha_call()\nbeta_call()\nalpha_call()\n", encoding="utf-8")
    index = BM25CodeIndexer(
        chunks=[_chunk("calls.py", f"f{i}", i, i, "signature") for i in range(3)],
        project_root=str(tmp_path),
    )
    reads = []
    read = index._read_result_source

    def counted(path):
        reads.append(path)
        return read(path)

    monkeypatch.setattr(index, "_read_result_source", counted)
    first, second = index.search_identifier_occurrences_batch(
        ["pkg.alpha_call()", "beta_call"], top_k=1, wrap_with_ln=False
    )
    assert reads == ["calls.py"]
    assert [node.content for node in first] == ["alpha_call()\n"]
    assert [node.start_line for node in second] == [1]

    source.write_text("beta_call()\n", encoding="utf-8")
    first, second = index.search_identifier_occurrences_batch(
        ["alpha_call", "beta_call"]
    )
    assert first == []
    assert [node.start_line for node in second] == [0]
    assert reads == ["calls.py", "calls.py"]


def test_batch_keeps_original_document_order_when_files_are_interleaved(tmp_path):
    (tmp_path / "a.py").write_text("pass\nrun_task()\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("run_task()\n", encoding="utf-8")
    index = BM25CodeIndexer(
        chunks=[
            _chunk("a.py", "first", 0, 0, "pass"),
            _chunk("b.py", "second", 0, 0, "run_task()"),
            _chunk("a.py", "third", 1, 1, "run_task()"),
        ],
        project_root=str(tmp_path),
    )
    (result,) = index.search_identifier_occurrences_batch(["run_task"], top_k=1)
    assert result[0].file == "b.py"


def test_batch_rejects_source_changes_before_returning_hits(tmp_path, monkeypatch):
    import pytest

    from codenib.source_fingerprint import (
        RepositoryChangedError,
        capture_repository_source,
    )

    path = tmp_path / "file.py"
    path.write_text("check_one(); check_two()\n", encoding="utf-8")
    index = BM25CodeIndexer(
        chunks=[_chunk("file.py", "use", 0, 0, "check_one(); check_two()")],
        project_root=str(tmp_path),
    )
    binding = capture_repository_source(tmp_path)
    try:
        index.bind_repository_source(binding)
        read = index._read_result_source

        def read_then_change(name):
            text = read(name)
            path.write_text("changed\n", encoding="utf-8")
            return text

        monkeypatch.setattr(index, "_read_result_source", read_then_change)
        with pytest.raises(RepositoryChangedError):
            index.search_identifier_occurrences_batch(["check_one", "check_two"])
    finally:
        binding.close()


def test_batch_uses_persisted_text_and_preserves_duplicate_queries(tmp_path):
    from codenib.index.sparse_idx.bm25_index import SOURCE_MODE_PERSISTED_ONLY

    index = BM25CodeIndexer(
        chunks=[_chunk("a.py", "run", 3, 3, "run() alpha() beta beta_call()")],
        project_root=str(tmp_path),
    )
    index.source_mode = SOURCE_MODE_PERSISTED_ONLY
    index.documents[0].page_content = "run() alpha() beta beta_call()"
    groups = index.search_identifier_occurrences_batch(
        ["run", "pkg.alpha()", "beta", "alpha", "bet"]
    )
    assert [len(group) for group in groups] == [0, 1, 1, 1, 0]
    assert groups[1] == groups[3]
    assert groups[1][0] is not groups[3][0]
    assert "4 | run()" in groups[2][0].content
