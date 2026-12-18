# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Optional physical encoding of the ordinary CodeGraph pickle.

The pickle still starts with schema_version and unpickles to the same mapping,
including igraph and all derived tables. A memoized bundle lets multiple fields
reuse the same decoded columns. Only trusted, authenticated pickles may be read.
"""

from __future__ import annotations

import json
import operator
import sys
import zlib
from array import array
from dataclasses import dataclass
from itertools import accumulate, chain
from typing import Any

import igraph as ig

_CODEC_VERSION = 1
_MASK = (1 << 32) - 1


def _pack(values, *, delta=False):
    """Little-endian integers. Adjacent vertex ids use signed differences."""
    if delta:
        values = map(operator.sub, values, chain((0,), values))
    column = array("i" if delta else "I", values)
    if sys.byteorder != "little":
        column.byteswap()
    return zlib.compress(column, 1)


def _inflate(block: bytes, expected: int) -> bytes:
    reader = zlib.decompressobj()
    raw = reader.decompress(block, expected + 1)
    if len(raw) != expected or not reader.eof or reader.unused_data:
        raise ValueError("Invalid compact graph column length")
    return raw


def _unpack(block, n, *, delta=False):
    column = array("i" if delta else "I")
    column.frombytes(_inflate(block, n * column.itemsize))
    if sys.byteorder != "little":
        column.byteswap()
    if delta:
        return accumulate(column)
    return column


def _encode_edges(graph):
    pairs = graph.get_edgelist()
    sources = _pack([s for s, _ in pairs], delta=True)
    targets = _pack([t for _, t in pairs], delta=True)
    del pairs
    columns = {}
    for key in graph.es.attributes():
        values = graph.es[key]
        if key == "anchor_line" and all(
            v is None or (type(v) is int and 0 <= v < _MASK) for v in values
        ):
            columns[key] = ("line", _pack(0 if v is None else v + 1 for v in values))
        elif key in ("anchor_file", "type") and all(
            v is None or type(v) is str for v in values
        ):
            codes = dict.fromkeys(values)
            codes = {v: i for i, v in enumerate(codes)}
            columns[key] = (
                "dict",
                (list(codes), _pack(map(codes.__getitem__, values))),
            )
        else:
            columns[key] = ("raw", values)
    return sources, targets, columns


def _decode_edges(encoded, count):
    sources, targets, columns = encoded
    pairs = zip(
        _unpack(sources, count, delta=True),
        _unpack(targets, count, delta=True),
        strict=True,
    )
    attrs = {}
    for key, (tag, data) in columns.items():
        if tag == "line":
            attrs[key] = [v - 1 if v else None for v in _unpack(data, count)]
        elif tag == "dict":
            strings, block = data
            attrs[key] = [strings[i] for i in _unpack(block, count)]
        elif tag == "raw":
            attrs[key] = data
        else:
            raise ValueError(f"Unknown compact edge column {tag!r}")
    return pairs, attrs


def _encode_vertices(graph):
    # Restrict JSON to lossless scalar columns. Preserve arbitrary extension
    # attributes (e.g. tuples or bytes) using the outer pickle.
    plain, extra = {}, {}
    for key in graph.vs.attributes():
        values = graph.vs[key]
        if all(v is None or type(v) in (str, int, bool) for v in values):
            plain[key] = values
        else:
            extra[key] = values
    raw = json.dumps(plain, separators=(",", ":")).encode()
    return graph.vs.attributes(), len(raw), zlib.compress(raw, 1), extra


def _decode_vertices(encoded):
    keys, length, block, extra = encoded
    plain = json.loads(_inflate(block, length))
    for key in ("file", "type", "symbol_kind"):
        if key in plain:
            pool = {}
            plain[key] = [
                pool.setdefault(v, v) if isinstance(v, str) else v for v in plain[key]
            ]
    return {k: extra[k] if k in extra else plain[k] for k in keys}


def _derived(graph):
    from .code_graph import CodeGraph

    result = CodeGraph()
    result.graph = graph
    result.build_range_indexes(compact=True)
    attrs = set(graph.vs.attributes())
    names = graph.vs["name"] if "name" in attrs else []
    ranges = {}
    if {"name", "start_line", "end_line"} <= attrs:
        ranges = {
            name: (start, end)
            for name, start, end in zip(
                names, graph.vs["start_line"], graph.vs["end_line"], strict=True
            )
            if start is not None
        }
    return {
        "graph": graph,
        "name_to_vertex": {name: i for i, name in enumerate(names)},
        "symbol_ranges": ranges,
        "unified_to_names": result._unified_to_names,
        "file_nodes": result._file_nodes,
        "file_edge_anchors": result._file_edge_anchors,
    }


def _restore(version, n, m, directed, graph_attrs, state, vertices, edges):
    """Shared pickle entry point. Edge order is observable through edge ids."""
    if version != _CODEC_VERSION:
        raise ValueError(f"Unknown compact graph encoding {version!r}")
    pairs, attrs = _decode_edges(edges, m)
    vertex_attrs = _decode_vertices(vertices)
    if any(len(column) != n for column in vertex_attrs.values()) or any(
        len(column) != m for column in attrs.values()
    ):
        raise ValueError("Invalid compact graph attribute count")
    graph = ig.Graph(n, pairs, directed, graph_attrs, vertex_attrs, attrs)
    if graph.vcount() != n or graph.ecount() != m:
        raise ValueError("Invalid compact graph topology")
    graph.__dict__.update(state)
    return _derived(graph)


@dataclass
class _Bundle:
    graph: ig.Graph

    def __reduce__(self):
        g = self.graph
        return _restore, (
            _CODEC_VERSION,
            g.vcount(),
            g.ecount(),
            g.is_directed(),
            {key: g[key] for key in g.attributes()},
            g.__dict__,
            _encode_vertices(g),
            _encode_edges(g),
        )


@dataclass
class _Field:
    bundle: _Bundle
    name: str

    def __reduce__(self):
        return operator.getitem, (self.bundle, self.name)


def compact_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Omit only indexes reproducible from the graph, preserving partial ones."""
    graph = data["graph"]
    if (
        type(graph) is not ig.Graph
        or graph.vcount() > (1 << 31)
        or array("I").itemsize != 4
    ):
        raise ValueError("Unsupported graph for compact encoding")
    bundle = _Bundle(graph)
    packed = data.copy()
    for key, expected in _derived(graph).items():
        if key == "graph" or data[key] == expected:
            packed[key] = _Field(bundle, key)
    return packed
