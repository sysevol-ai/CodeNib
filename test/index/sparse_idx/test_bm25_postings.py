# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Serving-time postings must preserve rank_bm25's scores and tie order."""

import random

import numpy as np
import pytest
from rank_bm25 import BM25Okapi

from codenib.index.sparse_idx.bm25_index import BM25Retriever, Document


@pytest.mark.parametrize("size", [1, 2, 31, 512])
def test_postings_equal_okapi_with_ties_common_terms_and_repeated_tokens(size):
    rng = random.Random(23)
    vocab = [f"word{i}" for i in range(50)]
    corpus = [["common", *rng.choices(vocab, k=rng.randrange(35))] for _ in range(size)]
    documents = [
        Document(" ".join(tokens), {"node_id": i}) for i, tokens in enumerate(corpus)
    ]
    reference = BM25Okapi(corpus)
    retriever = BM25Retriever(documents, k=16)
    for query in (
        [],
        ["missing"],
        ["common"],
        ["word4", "word4", "word5", "common"],
        vocab,
    ):
        np.testing.assert_array_equal(
            retriever._index.get_scores(query), reference.get_scores(query)
        )
        subset = [size - 1, 0, size - 1]
        assert retriever._index.get_batch_scores(
            query, subset
        ) == reference.get_batch_scores(query, subset)
        assert retriever.invoke(" ".join(query)) == reference.get_top_n(
            query, documents, n=16
        )


def test_empty_corpus_has_no_candidates():
    assert BM25Retriever([], k=1).invoke("current") == []


def test_filter_before_candidate_limit_preserves_unfiltered_results():
    docs = [
        Document("marker " * 10, {"node_id": f"tests/test_{i}.py:handle()"})
        for i in range(4)
    ]
    implementation = Document("marker " + "other " * 40, {"file": "src/use.py"})
    docs.extend([implementation, *[Document("other") for _ in range(8)]])
    retriever = BM25Retriever(docs, k=2)

    before = retriever.invoke("marker")
    assert all(doc.metadata["node_id"].startswith("tests/") for doc in before)
    assert retriever.invoke("marker", filter_test=True)[0] == implementation
    assert retriever.invoke("marker") == before
