# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Lossless compact storage, using the ordinary graph reader and schema."""

import io
import pickle

import pytest

from codenib.graph._anchor_rows import AnchorRow
from codenib.graph._compact import _pack, _unpack
from codenib.graph.code_graph import (
    CodeGraph,
    current_graph_schema_version,
    persisted_graph_schema_version,
)
from codenib.scip_interface.scip_decode_core import _build_code_graph
from codenib.types import (
    EDGE_TYPE_CONTAIN,
    EDGE_TYPE_IMPORT,
    EDGE_TYPE_REFERENCE,
    NODE_TYPE_FILE,
    NODE_TYPE_FUNCTION,
)


def _native_graph():
    # Mirror the 5-field edge transport returned by core/bindings/pybind_module.cpp.
    names = ["lib.py", "lib.py:f:1", "lib.py:f:6", "别名.py:g:0"]
    vertices = [
        {
            "name": name,
            "type": NODE_TYPE_FILE if i == 0 else NODE_TYPE_FUNCTION,
            "file": name.split(":")[0],
            "unified_name": name.rsplit(":", 1)[0] if i else None,
            "start_line": line,
            "end_line": line + 4 if line is not None else None,
            "selection_line": line,
            "has_definition": i != 3,
        }
        for i, (name, line) in enumerate(zip(names, [None, 1, 6, 0], strict=True))
    ]
    edges = [
        (names[1], names[3], EDGE_TYPE_REFERENCE, "lib.py", 4),
        (names[0], names[1], EDGE_TYPE_CONTAIN, None, None),
        (names[3], names[2], EDGE_TYPE_IMPORT, "别名.py", 0),
        (names[1], names[3], EDGE_TYPE_REFERENCE, "lib.py", 2),
        (names[2], names[2], EDGE_TYPE_REFERENCE, "lib.py", 6),
        (names[1], names[2], EDGE_TYPE_REFERENCE, "lib.py", 2),
        (names[1], names[2], EDGE_TYPE_REFERENCE, None, None),
    ]
    graph = _build_code_graph(vertices, edges, "/example")
    graph.build_range_indexes()
    return graph


def _assert_equal(before, after):
    a, b = before.graph, after.graph
    assert a.is_directed() == b.is_directed()
    assert a.get_edgelist() == b.get_edgelist()
    assert [v.attributes() for v in a.vs] == [v.attributes() for v in b.vs]
    assert [e.attributes() for e in a.es] == [e.attributes() for e in b.es]
    for attr in (
        "project_root",
        "symbol_ranges",
        "name_to_vertex",
        "_file_nodes",
        "_unified_to_names",
        "_file_edge_anchors",
    ):
        assert getattr(before, attr) == getattr(after, attr)
    for file in ("lib.py", "别名.py", "missing.py"):
        for start, end in ((0, 0), (2, 2), (-1, 4), (3, 9), (7, 10)):
            assert after.query_range(
                file, start, end, layer="all"
            ) == before.query_range(file, start, end, layer="all")


def test_compact_roundtrip_and_export_to_legacy(tmp_path):
    graph = _native_graph()
    graph.graph["description"] = "古"
    graph.graph.vs["extra"] = [(1, 2)] * graph.graph.vcount()
    graph.graph.es["other"] = [b"x"] * graph.graph.ecount()
    path = tmp_path / "graph.pkl"
    graph.save_graph(path, compact=True)
    assert persisted_graph_schema_version(path) == current_graph_schema_version()
    loaded = CodeGraph.load_graph_stream(io.BytesIO(path.read_bytes()))
    _assert_equal(graph, loaded)
    assert loaded.graph["description"] == "古"
    rows = loaded._file_edge_anchors
    assert isinstance(rows["lib.py"], AnchorRow)
    assert rows["lib.py"].data is rows["别名.py"].data
    assert rows["lib.py"][-1] == (6, 4)
    assert rows["lib.py"][::-1] == graph._file_edge_anchors["lib.py"][::-1]
    # Legacy export must not require a compact-aware reader.
    ordinary = tmp_path / "ordinary.pkl"
    loaded.save_graph(ordinary)
    assert b"codenib.graph._" not in ordinary.read_bytes()
    legacy = pickle.loads(ordinary.read_bytes())
    assert set(legacy) == set(pickle.loads(path.read_bytes()))
    assert type(legacy["file_edge_anchors"]["lib.py"]) is list
    _assert_equal(graph, CodeGraph.load_graph(ordinary))


def test_compact_preserves_noncanonical_tables(tmp_path):
    g = _native_graph()
    g._file_nodes.clear()
    g.symbol_ranges["custom"] = (5, 9)
    g._file_edge_anchors["lib.py"] = [(4, 0)]
    g._unified_to_names["alias"] = ["lib.py:f:1"]
    g.save_graph(tmp_path / "graph.pkl", compact=True)
    _assert_equal(g, CodeGraph.load_graph(tmp_path / "graph.pkl"))


@pytest.mark.parametrize("line", [-1, 0, 2**32 - 1, 2**32, None])
def test_compact_range_coordinates_and_incremental_update(tmp_path, line):
    g = _native_graph()
    g._add_edge("lib.py:f:1", "lib.py:f:6", EDGE_TYPE_REFERENCE, "lib.py", line)
    g.build_range_indexes()
    path = tmp_path / "graph.pkl"
    g.save_graph(path, compact=True)
    updated = CodeGraph.load_graph(path)
    _assert_equal(g, updated)
    for graph in (g, updated):
        graph._add_edge("lib.py:f:1", "lib.py:f:6", EDGE_TYPE_REFERENCE, "lib.py", 20)
        graph.build_range_indexes()
    _assert_equal(g, updated)
    assert updated.query_range("lib.py", 20, 20).outgoing
    updated.save_graph(path, compact=True)
    _assert_equal(g, CodeGraph.load_graph(path))


def test_compact_empty_and_symbol_only(tmp_path):
    g = CodeGraph()
    path = tmp_path / "graph.pkl"
    g.save_graph(path, compact=True)
    _assert_equal(g, CodeGraph.load_graph(path))
    g.add_file_node("lib.py")
    g.add_symbol_node("lib.py:f", 0, 0, 9, NODE_TYPE_FUNCTION)
    g.build_range_indexes()
    g.save_graph(path, compact=True)
    _assert_equal(g, CodeGraph.load_graph(path))


def test_compact_columns_reject_bad_lengths():
    block = _pack([1, 2, 3])
    for broken in (block[:-1], block + block):
        with pytest.raises(ValueError, match="column length"):
            _unpack(broken, 3)
    with pytest.raises(ValueError, match="column length"):
        _unpack(block, 2)


def test_encoding_failure_preserves_previous_graph(tmp_path, monkeypatch):
    graph = _native_graph()
    path = tmp_path / "graph.pkl"
    graph.save_graph(path)
    previous = path.read_bytes()

    def fail_encoding(graph):
        raise ValueError("cannot encode")

    monkeypatch.setattr("codenib.graph._compact._encode_vertices", fail_encoding)
    with pytest.raises(ValueError, match="cannot encode"):
        graph.save_graph(path, compact=True)
    assert path.read_bytes() == previous
