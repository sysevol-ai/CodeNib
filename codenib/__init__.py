# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Public CodeNib API.

Exports are resolved lazily so importing :mod:`codenib` or starting the CLI
does not initialize optional graph, embedding, and agent runtimes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ._lazy import exported_dir, load_export

if TYPE_CHECKING:  # pragma: no cover - imported only by static analyzers
    from codenib._captured_directory import PublishedWorkspaceReceiptOwner
    from codenib._local_workspace_provider import LocalWorkspaceProvider
    from codenib.agent.extract_agent import KeywordExtractor
    from codenib.agent.rerank_agent import RerankAgent
    from codenib.code_chunker import CodeChunker, RepoChunkingConfig
    from codenib.graph.code_graph import CodeGraph
    from codenib.index.embedding.vector_store import (
        CodeVectorStore,
        create_code_vector_store,
    )
    from codenib.index.regex_idx import RegexNodeIndex
    from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer
    from codenib.ls_router import LSIndexer
    from codenib.search import CodeSearchEngine

_EXPORTS = {
    "__version__": ("codenib._version", "__version__"),
    "PublishedWorkspaceReceiptOwner": (
        "codenib._captured_directory",
        "PublishedWorkspaceReceiptOwner",
    ),
    "LocalWorkspaceProvider": (
        "codenib._local_workspace_provider",
        "LocalWorkspaceProvider",
    ),
    "LSIndexer": ("codenib.ls_router", "LSIndexer"),
    "CodeGraph": ("codenib.graph.code_graph", "CodeGraph"),
    "BM25CodeIndexer": (
        "codenib.index.sparse_idx.bm25_index",
        "BM25CodeIndexer",
    ),
    "KeywordExtractor": ("codenib.agent.extract_agent", "KeywordExtractor"),
    "CodeSearchEngine": ("codenib.search", "CodeSearchEngine"),
    "RerankAgent": ("codenib.agent.rerank_agent", "RerankAgent"),
    "CodeChunker": ("codenib.code_chunker", "CodeChunker"),
    "RepoChunkingConfig": ("codenib.code_chunker", "RepoChunkingConfig"),
    "RegexNodeIndex": ("codenib.index.regex_idx", "RegexNodeIndex"),
    "CodeVectorStore": (
        "codenib.index.embedding.vector_store",
        "CodeVectorStore",
    ),
    "create_code_vector_store": (
        "codenib.index.embedding.vector_store",
        "create_code_vector_store",
    ),
}

__all__ = [
    "__version__",
    "PublishedWorkspaceReceiptOwner",
    "LocalWorkspaceProvider",
    "LSIndexer",
    "CodeGraph",
    "BM25CodeIndexer",
    "KeywordExtractor",
    "CodeSearchEngine",
    "RerankAgent",
    "CodeChunker",
    "RepoChunkingConfig",
    "RegexNodeIndex",
    "CodeVectorStore",
    "create_code_vector_store",
]


def __getattr__(name: str) -> Any:
    return load_export(globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return exported_dir(globals(), _EXPORTS)
