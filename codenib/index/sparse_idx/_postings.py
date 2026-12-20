# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from array import array
from collections import Counter, defaultdict
from collections.abc import Iterable

import numpy as np
from rank_bm25 import BM25Okapi


class BM25Postings(BM25Okapi):
    """Build term-major Okapi postings from a stream of documents.

    Override rank_bm25's frequency builder, retaining its IDF calculation
    (including the epsilon floor). One entry per distinct term and document
    makes indexed addition safe. Neither raw counts nor source are retained.
    """

    def _initialize(self, corpus: Iterable[list[str]]) -> dict[str, int]:
        rows = defaultdict(lambda: array("I"))
        for position, words in enumerate(corpus):
            self.doc_len.append(len(words))
            for term, count in Counter(words).items():
                row = rows[term]
                row.append(position)
                row.append(count)
        self.corpus_size = len(self.doc_len)
        self.avgdl = sum(self.doc_len) / self.corpus_size
        # Dict insertion order is also the reference IDF summation order.
        frequencies = {term: len(row) // 2 for term, row in rows.items()}
        self._slices = {}
        offset = 0
        for term, length in frequencies.items():
            self._slices[term] = slice(offset, offset + length)
            offset += length
        pairs = np.frombuffer(b"".join(rows.values()), dtype=np.uintc)
        self._positions = pairs[::2].copy()
        self._counts = pairs[1::2].copy()
        return frequencies

    def __init__(self, corpus: Iterable[list[str]]) -> None:
        super().__init__(corpus)
        norm = self.k1 * (1 - self.b + self.b * np.asarray(self.doc_len) / self.avgdl)
        counts = self._counts
        del self._counts
        # Precompute each nonzero term contribution in float64. Keep the
        # reference operation order so even near-ties have identical ranks.
        self._values = counts * (self.k1 + 1) / (counts + norm[self._positions])
        for term, span in self._slices.items():
            self._values[span] *= self.idf[term]

    def get_scores(self, query: list[str]) -> np.ndarray:
        scores = np.zeros(self.corpus_size)
        for term in query:
            span = self._slices.get(term)
            if span is not None:
                scores[self._positions[span]] += self._values[span]
        return scores

    def matching(self, query: list[str]) -> np.ndarray:
        """Which documents contain a term of *query*, whatever their score."""
        found = np.zeros(self.corpus_size, dtype=bool)
        for term in query:
            span = self._slices.get(term)
            if span is not None:
                found[self._positions[span]] = True
        return found

    def get_batch_scores(self, query: list[str], doc_ids: list[int]) -> list[float]:
        # Mirror the supported rank_bm25 subset contract, including duplicates.
        assert all(i < self.corpus_size for i in doc_ids)
        return self.get_scores(query)[doc_ids].tolist()
