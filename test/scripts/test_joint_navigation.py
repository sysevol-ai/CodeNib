# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Unit checks of the source-only joint navigation experiment."""
import pytest

from scripts.profiling.joint_navigation.callbacks import transfers
from scripts.profiling.joint_navigation.projection import (
    Adjacency,
    NativeFacts,
    Rows,
    project_files,
    receiver_scores,
    routed_lookup,
)


def empty_graph():
    return NativeFacts({}, set(), set(), set())


def index(files):
    return Rows(files, project_files(files))


def test_definition_projection_includes_decorators_and_last_line():
    data = (
        b"class A:\n    @property\n    def value(self):\n        return 1\n"
        b"\nclass B:\n    def value(self): return 2"
    )
    rows = index({"a.py": data})
    hits = rows.lookup("Where are B.value and A.value defined?", 2, rows.receipt)
    assert [hit.node_id for hit in hits] == ["a.py:B.value()", "a.py:A.value()"]
    assert hits[0].content == "    def value(self): return 2"
    assert hits[1].content == "    @property\n    def value(self):\n        return 1"
    assert (hits[1].start_line, hits[1].end_line) == (1, 3)


@pytest.mark.parametrize(
    "q,k",
    [
        ("Where is B.run defined?", 1),
        ("Where is A.run defined?", 1),
        ("Where are A.run and C.run defined?", 2),
        ("Where are C.run and C.run defined?", 2),
        ("Where is C.run defined?", 2),
        ("Who calls C.run?", 1),
    ],
)
def test_no_partial_or_ambiguous_answers(q, k):
    source = b"class A:\n    def run(self): pass\n"
    rows = index(
        {"x.py": source, "y.py": source + b"class C:\n    def run(self): pass\n"}
    )

    def fallback(query, *, top_k):
        return query, top_k

    assert routed_lookup(rows, q, k, rows.receipt, fallback) == (q, k)


def test_reuse_is_content_bound_and_dispatch_rejoins_both_directions():
    files = {
        "p/main.py": (
            b"from .dep import Service as S\nclass A:\n"
            b"    def setup(self): self.s=S()\n    def action(self): self.s.run()"
        ),
        "p/dep.py": b"class Service:\n    def run(self): pass",
    }
    rows = index(files)
    scores = receiver_scores(rows, empty_graph())
    edge = ("p/main.py:A.action()", "p/dep.py:Service.run()")
    assert set(scores) == {edge}
    graph = Adjacency(rows, scores)
    assert graph.query(edge[0], "callees", 5, rows.receipt)[0].node_id == edge[1]
    assert graph.query(edge[1], "callers", 5, rows.receipt)[0].node_id == edge[0]
    files["p/dep.py"] = files["p/dep.py"].replace(b"run", b"end")
    with pytest.raises(ValueError, match="snapshot"):
        Rows(files, rows.facts)
    updated = Rows(files, project_files(files, rows.facts))
    assert updated.facts["p/main.py"] is rows.facts["p/main.py"]
    assert rows.lookup("Where is A.action defined?", 1, updated.receipt) is None
    assert graph.query(edge[0], "callees", 5, updated.receipt) is None
    assert (
        receiver_scores(updated, empty_graph())
        == receiver_scores(index(files), empty_graph())
        == {}
    )


def test_receiver_rejects_ambiguous_instance_bindings():
    source = b"""class X:
    def run(self): pass
class Y:
    def run(self): pass
class Controller:
    def setup(self):
        self.item=X()
        self.item=Y()
    def run(self): self.item.run()
"""
    assert not receiver_scores(index({"ui.py": source}), empty_graph())


def test_callback_attribution_follows_invoked_slot():
    source = b"""class C:
    def f(self): pass
    def g(self): pass
    def apply(self, fn, ignored):
        fn()
        self.saved=ignored
    def batch(self, group):
        for fn in group:
            fn()
    def forward(self, fn):
        return fn
    def shadow(self, fn):
        fn = self.g
        fn()
    def invoke(self):
        self.apply(ignored=self.g, fn=self.f)
        self.batch([self.f,self.g])
        self.forward(self.f)
        self.shadow(self.f)
"""
    assert set(transfers(index({"c.py": source}), empty_graph())) == {
        ("c.py:C.apply()", "c.py:C.f()"),
        ("c.py:C.batch()", "c.py:C.f()"),
        ("c.py:C.batch()", "c.py:C.g()"),
    }


def test_ambiguous_callback_on_one_line_does_not_resolve_by_leaf():
    source = b"""def apply(cb): cb()
def f(): pass
class C:
    def f(self): pass
def entry(): apply(f)
"""
    refs = {("c.py:entry()", target): {4} for target in ("c.py:f()", "c.py:C.f()")}
    assert (
        list(transfers(index({"c.py": source}), NativeFacts(refs, set(), set(), set())))
        == []
    )


def test_capped_recall_keeps_missing_seeds_and_deduplicates_results():
    from scripts.profiling.joint_navigation.summarize import graph_summary

    records = [
        dict(
            seed="a:caller",
            gold=["a:x", "b:y"],
            runs={
                "v2": dict(ids=["b:y", "b:y"], uncapped_hits=2, abstain=False, ms=[0.1])
            },
        ),
        dict(
            seed="b:missing",
            gold=["a:z"],
            runs={"v2": dict(ids=[], uncapped_hits=0, abstain=True, ms=[0.2])},
        ),
    ]
    report = graph_summary(records, "v2")
    assert report["recall"] == 1 / 3
    assert (report["unresolved"], report["cross"], report["xc"]) == (1, 2, 1)
    assert report["ideal_with_k"] == 3
    assert report["ideal_with_candidates"] == 2
