# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""An update replaces the rows of changed files and equals a rebuild."""

import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from codenib.code_chunker import CodeChunker
from codenib.compiler.artifact_fingerprints import bm25_artifact_file_fingerprints
from codenib.compiler.index_builders import (
    BM25IndexBuilder,
    IndexBuilderRegistry,
    VectorIndexBuilder,
)
from codenib.compiler.index_compiler import IndexCompiler, IndexCompilerConfig
from codenib.index.embedding.vector_store import CodeVectorStore
from codenib.index.incremental import EmbeddingsCache

FILES = {
    "a.py": "def a():\n    return 1\n",
    "b.py": "def b():\n    return 2\n\n\ndef c():\n    return 3\n",
    "pkg/d.py": "class D:\n    def run(self):\n        return 4\n",
    "empty.py": "",
}


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "repo"
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _compiler(builder):
    registry = IndexBuilderRegistry()
    registry.register("bm25", builder)
    return IndexCompiler(
        registry, IndexCompilerConfig(index_types=["bm25"], languages=["python"])
    )


def _bm25():
    return _compiler(BM25IndexBuilder(languages=["python"]))


def _edit(root):
    (root / "b.py").write_text("def b():\n    return 20\n")
    (root / "a.py").unlink()
    (root / "aa.py").write_text("def added():\n    return 5\n")


def _artifact(cache):
    return bm25_artifact_file_fingerprints(cache / "bm25")


def test_replaced_rows_equal_a_rebuild(repository, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    _bm25().compile_repo(str(repository), cache_dir=str(cache))
    _edit(repository)
    chunked = []
    chunk = CodeChunker._chunk_file_with_language
    monkeypatch.setattr(
        CodeChunker,
        "_chunk_file_with_language",
        lambda self, path, *rest: chunked.append(path.name) or chunk(self, path, *rest),
    )

    manifest = _bm25().update_repo(str(repository), cache_dir=str(cache))

    # A file without rows is cheap to read again, so it needs no bookkeeping.
    assert chunked == ["aa.py", "b.py", "empty.py"]
    entry = manifest.indexes["bm25"]
    assert entry.metadata["update_mode"] == "incremental"
    assert manifest.index_is_current("bm25")
    rebuilt = _bm25().compile_repo(str(repository), cache_dir=str(tmp_path / "new"))
    assert _artifact(cache) == _artifact(tmp_path / "new")
    for count in ("chunk_count", "source_file_count"):
        assert entry.config[count] == rebuilt.indexes["bm25"].config[count]


def test_an_update_can_follow_an_update(repository, tmp_path):
    cache = tmp_path / "cache"
    _bm25().compile_repo(str(repository), cache_dir=str(cache))
    for step in range(3):
        (repository / "a.py").write_text(f"def a{step}():\n    return {step}\n")
        manifest = _bm25().update_repo(str(repository), cache_dir=str(cache))
        assert manifest.indexes["bm25"].metadata["update_mode"] == "incremental"

    _bm25().compile_repo(str(repository), cache_dir=str(tmp_path / "new"))
    assert _artifact(cache) == _artifact(tmp_path / "new")


def test_rows_that_do_not_match_their_receipt_are_not_kept(repository, tmp_path):
    cache = tmp_path / "cache"
    _bm25().compile_repo(str(repository), cache_dir=str(cache))
    documents = cache / "bm25" / "documents.json"
    rows = json.loads(documents.read_text())
    rows[-1]["page_content"] = "planted"
    documents.write_text(json.dumps(rows))
    _edit(repository)

    manifest = _bm25().update_repo(str(repository), cache_dir=str(cache))

    assert "update_mode" not in manifest.indexes["bm25"].metadata
    assert "planted" not in documents.read_text()


def test_other_settings_rebuild_every_row(repository, tmp_path):
    cache = tmp_path / "cache"
    _bm25().compile_repo(str(repository), cache_dir=str(cache))
    _edit(repository)

    manifest = _compiler(
        BM25IndexBuilder(languages=["python"], max_lines_per_chunk=50)
    ).update_repo(str(repository), cache_dir=str(cache))

    assert "update_mode" not in manifest.indexes["bm25"].metadata


class _Embedding:
    """Vectors that depend on the text alone; remembers what it embedded."""

    def __init__(self):
        self.asked = []

    def embed_query(self, text):
        return self._vectors([text])[0]

    def embed_documents(self, texts):
        self.asked += texts
        return self._vectors(texts)

    @staticmethod
    def _vectors(texts):
        return [
            [float(byte) for byte in hashlib.sha256(text.encode()).digest()[:16]]
            for text in texts
        ]


def _store(chunks, **options):
    embedding = _Embedding()
    store = CodeVectorStore(
        embedding_model="test", dimension=16, index_metric="ip", embedding=embedding
    )
    count = store.add_code_chunks(chunks, level="l2", **options)
    return store, embedding, count


def _chunk(text):
    return {
        "content": text,
        "file": "a.py",
        "name": text,
        "node_id": f"a.py:{text}",
        "chunk_type": "function",
        "start_line": 0,
        "end_line": 1,
    }


def test_only_new_text_is_embedded_and_every_vector_stays_in_place():
    first, _, _ = _store([_chunk("one"), _chunk("two")])
    known = first.get_embeddings_by_content_hash(level="l2")
    chunks = [_chunk("two"), _chunk("three"), _chunk("one")]

    updated, embedding, count = _store(chunks, known_vectors=known)

    assert embedding.asked == ["three"]
    assert count == 1
    rebuilt, _, _ = _store(chunks)
    for row in range(3):
        np.testing.assert_array_equal(
            updated.l2_index.reconstruct(row), rebuilt.l2_index.reconstruct(row)
        )


def test_vectors_without_a_valid_receipt_are_not_kept(tmp_path):
    builder = VectorIndexBuilder(languages=["python"])
    for config in ({}, {"kept_vector_fingerprints": {}}):
        assert (
            builder.patch_changed_files(
                "current_repo",
                repo_path=str(tmp_path),
                output_dir=str(tmp_path / "out"),
                changed_files={},
                previous_entry=SimpleNamespace(config=config, path=str(tmp_path)),
            )
            is None
        )


def test_kept_vectors_are_decoded_from_the_bytes_that_were_checked(
    tmp_path, monkeypatch
):
    cache = EmbeddingsCache()
    cache.put("one", np.asarray([1.0, 2.0], dtype=np.float32))
    cache.save(tmp_path / "embeddings_cache.pkl")
    builder = VectorIndexBuilder(languages=["python"], embedding_dimension=2)
    receipts = builder._kept_vector_fingerprints(tmp_path)
    built = []
    monkeypatch.setattr(
        builder, "build", lambda *_, **options: built.append(options["_known_vectors"])
    )

    def load(path):
        raise AssertionError("the files must not be opened a second time")

    monkeypatch.setattr(EmbeddingsCache, "load", load)

    def patch():
        return builder.patch_changed_files(
            "current_repo",
            repo_path=str(tmp_path),
            output_dir=str(tmp_path / "out"),
            changed_files={},
            previous_entry=SimpleNamespace(
                config={"kept_vector_fingerprints": receipts}, path=str(tmp_path)
            ),
        )

    patch()
    assert [list(vectors) for vectors in built] == [["one"]]
    np.testing.assert_array_equal(built[0]["one"], [1.0, 2.0])

    # Only the pickle is left: it has no receipt, so nothing is kept.
    (tmp_path / "embeddings_cache.json").unlink()
    (tmp_path / "embeddings_cache.npz").unlink()
    assert patch() is None
    assert len(built) == 1
