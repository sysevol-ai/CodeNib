# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run unchanged CodeNib hybrid search on isolated sources, with live CPU encoding."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import time
from pathlib import Path

from .fixtures import DEV, HELD, digest


def chunks_for(root):
    from codenib.code_chunker import CodeChunker

    chunker = CodeChunker("python", max_lines_per_chunk=300)
    return [
        chunk
        for path in sorted(root.rglob("*.py"))
        for chunk in chunker.chunk_file(
            str(path), relative_path=path.relative_to(root).as_posix()
        )
    ]


def build(root, embed):
    from codenib.agent.skills.context import ComposerContexts
    from codenib.agent.skills.repository_search.executor import create_executor
    from codenib.index.embedding.model_policy import DEFAULT_EMBEDDING_MODEL
    from codenib.index.embedding.vector_store import CodeVectorStore
    from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer
    from codenib.ops.retrieve import RetrieveContext

    chunks = chunks_for(root)
    sparse = BM25CodeIndexer(chunks=chunks, project_root=str(root), max_k=128)
    dense = CodeVectorStore(
        embedding_model=DEFAULT_EMBEDDING_MODEL,
        embedding_provider="huggingface",
        dimension=768,
        index_type="flat",
        index_metric="ip",
        embedding=embed,
    )
    fields = (
        "file",
        "start_line",
        "end_line",
        "name",
        "node_id",
        "content",
        "chunk_type",
    )
    dense.add_code_chunks(
        [{k: getattr(c, k) for k in fields} for c in chunks], level="l2"
    )
    return create_executor(
        ComposerContexts(retrieve=RetrieveContext(bm25=sparse, vector_store=dense))
    ), len(chunks)


def response(nodes):
    encoded = json.dumps(
        [n.model_dump(mode="json") for n in nodes], sort_keys=True
    ).encode()
    return dict(ids=[n.node_id for n in nodes], sha=hashlib.sha256(encoded).hexdigest())


def inputs(case):
    for q, targets in case["definitions"]:
        yield q, len(targets)
    for exercise in case["calls"]:
        yield exercise["query"], 10


def elapsed(start):
    return round((time.perf_counter_ns() - start) / 1e6, 6)


def run(base, tag, packages, repeats):
    import torch

    from codenib import __file__ as location
    from codenib.index.embedding.model_policy import (
        DEFAULT_EMBEDDING_MODEL,
        DEFAULT_EMBEDDING_REVISION,
    )
    from codenib.index.embedding.vector_store import _HuggingFaceEmbeddingWrapper

    from .projection import Rows, project_files, routed_lookup

    print(
        tag, location, DEFAULT_EMBEDDING_MODEL, DEFAULT_EMBEDDING_REVISION, flush=True
    )
    torch.set_num_threads(5)
    embed = _HuggingFaceEmbeddingWrapper(
        DEFAULT_EMBEDDING_MODEL,
        device="cpu",
        max_seq_length=256,
        default_batch_size=16,
        local_files_only=True,
    )
    with torch.inference_mode(), torch.autocast("cpu", dtype=torch.bfloat16):
        for pkg in packages:
            case = json.loads((base / "runs" / f"{pkg}.inputs").read_text())
            root = base / "src" / pkg
            files = {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*.py")
            }
            receipt = digest(files)
            if receipt != case["digest"]:
                raise ValueError("source changed")
            started = time.perf_counter_ns()
            execute, count = build(root, embed)
            data = dict(
                digest=case["digest"],
                chunks=count,
                build_ms=elapsed(started),
                results={},
            )
            rows = Rows(files, project_files(files)) if tag == "paired" else None
            queries = list(inputs(case))
            execute(queries[0][0], top_k=queries[0][1])
            for rep in range(repeats):
                for pos, (q, k) in enumerate(queries):
                    order = (
                        [False]
                        if rows is None
                        else ([False, True] if (rep + pos) % 2 else [True, False])
                    )
                    for routed in order:
                        start = time.perf_counter_ns()
                        result = (
                            routed_lookup(rows, q, k, receipt, execute)
                            if routed
                            else execute(q, top_k=k)
                        )
                        ms = elapsed(start)
                        record = response(result)
                        key = ("joint:" if routed else "") + q
                        entry = data["results"].setdefault(key, dict(ms=[], **record))
                        if entry["sha"] != record["sha"]:
                            raise ValueError("unstable native response")
                        entry["ms"].append(ms)
                queries.reverse()
            (base / "runs" / f"{pkg}.{tag}.json").write_text(
                json.dumps(data, sort_keys=True)
            )
            print(pkg, count, len(queries), data["build_ms"], flush=True)
            del execute


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("tag", choices=("main", "accelerated", "paired"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--packages", nargs="+", default=DEV + HELD)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    run(args.root.resolve(), args.tag, args.packages, args.repeats)
