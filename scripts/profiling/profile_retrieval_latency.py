# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Offline retrieval diagnostics on a fixed CodeNib Python source tree.

Run from the implementation checkout with
`python -m scripts.profiling.profile_retrieval_latency --repo /path/to/snapshot`.
The snapshot supplies source only. No saved index, model, or network is used.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import math
import tracemalloc
from pathlib import Path
from statistics import median
from time import perf_counter

from codenib.agent.skills.context import ComposerContexts
from codenib.agent.skills.repository_search.executor import create_executor
from codenib.code_chunker import CodeChunker
from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer, BM25Retriever
from codenib.ops.retrieve import RetrieveContext, merge_hybrid
from codenib.types import QueriedNode
from scripts.check_ask_retrieval import DEFAULT_CASES, evaluate_case

_MULTI = (
    "Where does IndexCompiler._compile use RepoManifest.save?",
    "How do RepoManifest.load and RepoManifest.index_is_current interact?",
    "Where are merge_hybrid and queried_node_key used?",
)


def _measure(operation, inputs, repeats):
    for value in inputs:
        operation(value)
    samples = []
    for _ in range(repeats):
        for value in inputs:
            start = perf_counter()
            operation(value)
            samples.append(1000 * (perf_counter() - start))
    return {
        "n": len(samples),
        "p50_ms": round(median(samples), 4),
        "p95_ms": round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 4),
    }


def run(repo: Path, repeats: int) -> dict:
    chunker = CodeChunker("python", max_lines_per_chunk=300)
    chunks = [
        chunk
        for path in sorted((repo / "codenib").rglob("*.py"))
        for chunk in chunker.chunk_file(
            str(path), relative_path=path.relative_to(repo).as_posix()
        )
    ]
    index = BM25CodeIndexer(
        chunks=chunks, project_root=str(repo), max_k=128, prepare_only=True
    )
    build_times = []
    for _ in range(repeats):
        gc.collect()
        start = perf_counter()
        rank = BM25Retriever.from_documents(index.documents, k=index.max_k)
        build_times.append(1000 * (perf_counter() - start))
        del rank
    # Exclude chunking and canonical document preparation. Measure memory
    # separately so tracing does not distort either build or query timings.
    gc.collect()
    tracemalloc.start()
    try:
        index.retriever = BM25Retriever.from_documents(index.documents, k=index.max_k)
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    execute = create_executor(ComposerContexts(retrieve=RetrieveContext(bm25=index)))
    queries = [case.query for case in DEFAULT_CASES] + list(_MULTI)
    tokens = [index._apply_stemming(query) for query in queries]
    nodes = [QueriedNode(node_id=str(i)) for i in range(192)]
    branches = [nodes[:128], nodes[64:]]
    timings = {
        "bm25": _measure(index.retriever.invoke, tokens, repeats * 5),
        "rrf_2x128": _measure(
            lambda b: merge_hybrid(b, fusion="rrf", top_k=10), [branches], repeats * 100
        ),
        "ask": _measure(execute, queries[: len(DEFAULT_CASES)], repeats),
        "two_symbols": _measure(execute, _MULTI, repeats),
    }
    checks = [evaluate_case(case, execute(case.query)) for case in DEFAULT_CASES]
    # Include order, scores and source excerpts, not just the best hit.
    outputs = [
        [node.model_dump(mode="json") for node in execute(query)] for query in queries
    ]
    fingerprint = hashlib.sha256(json.dumps(outputs, sort_keys=True).encode())
    return {
        "documents": len(index.documents),
        "rank_build_p50_ms": round(median(build_times), 2),
        "rank_traced_bytes": {"retained": retained, "peak": peak},
        "timings": timings,
        "ask": {check.name: check.passed for check in checks},
        "output_sha256": fingerprint.hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    logging.disable(logging.CRITICAL)
    print(json.dumps(run(args.repo.resolve(), args.repeats), indent=2))
