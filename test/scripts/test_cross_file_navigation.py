# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Cross-file navigation study invariants."""

import pytest

from scripts.profiling.joint_navigation.cross_bench import for_subset
from scripts.profiling.joint_navigation.cross_file import (
    extend,
    static_channels,
    with_profile,
)
from scripts.profiling.joint_navigation.cross_report import group
from scripts.profiling.joint_navigation.projection import Adjacency, Rows, project_files


def project(files):
    return Rows(files, project_files(files))


def test_infer_slots_only_inside_an_unambiguous_untyped_method_family():
    user = b"""
class Reader:
    def read_header(self, x):
        x.move(x.offset())
    def read_body(self, x):
        x[0] = len(x) + x[1]
    def read_annotated(self, x: list):
        return x[1]
    def read_rebound(self, x):
        x = []
        return x[1]
    def other_body(self, x):
        return x[1]
"""
    api = b"""
class Token:
    def move(self, n): pass
    def offset(self): pass
    def __getitem__(self, n): pass
    def __setitem__(self, n, v): pass
    def __len__(self): pass
"""
    files = {"use.py": user, "api.py": api}
    assert static_channels(project(files), {})["protocol"] == {
        ("use.py:Reader.read_body()", f"api.py:Token.{slot}()")
        for slot in ("__getitem__", "__setitem__", "__len__")
    }
    files["ambiguous.py"] = api
    assert not static_channels(project(files), {})["protocol"]


def test_callback_requires_a_matching_column_field_and_compiler_location():
    files = {
        "lib.py": b"def first(): pass\ndef other(): pass",
        "dispatch.py": b"""TABLE = [('row', first, other)]
class Dispatcher:
    def load(self):
        for key, fn, ignored in TABLE:
            self.main.add(key, fn)
    def run(self):
        items = self.main.get()
        for fn in items:
            fn()
    def observe(self):
        for fn in self.main.get():
            print(fn)
    def wrong(self):
        for fn in self.alt.get():
            fn()
    def shadow(self):
        items = self.main.get()
        items = []
        for fn in items:
            fn()
""",
    }
    rows = project(files)
    anchors = {("dispatch.py", 0): {"lib.py:first()", "lib.py:other()"}}
    assert static_channels(rows, anchors)["registry"] == {
        ("dispatch.py:Dispatcher.run()", "lib.py:first()")
    }
    assert not static_channels(rows, {})["registry"]
    assert not static_channels(rows, {("dispatch.py", 1): anchors["dispatch.py", 0]})[
        "registry"
    ]


def test_dynamic_call_needs_invocation_and_rejects_unbounded_prefixes():
    files = {
        "base.py": b"""class Visitor:
    def run(self, name):
        handle = getattr(self, f'visit_{name}')
        return handle()
    def inspect(self, name):
        return getattr(self, 'visit_' + name)
    def shadow(self, name):
        handle = getattr(self, 'visit_' + name)
        handle = None
        return handle()
""",
        "child.py": (
            b"from base import Visitor\nclass Child(Visitor):\n"
            b"    def visit_ok(self): pass\n"
        ),
    }
    assert static_channels(project(files), {})["reflect"] == {
        ("base.py:Visitor.run()", "child.py:Child.visit_ok()")
    }
    files["child.py"] += b"".join(
        f"    def visit_{i}(self): pass\n".encode() for i in range(32)
    )
    assert not static_channels(project(files), {})["reflect"]


@pytest.fixture
def tiny():
    return project({"x.py": b"def a(): pass\ndef b(): pass\ndef c(): pass"})


def test_profile_rejects_whole_capture_on_stale_or_invalid_row(tiny):
    a, b, c = tiny.keys
    prior = {(a, b): 4}
    profile = dict(digest=tiny.receipt, pairs=[[a, b], [a, c], [a, c]])
    assert with_profile(tiny, prior, profile) == {(a, b): 5, (a, c): 2.75}
    assert with_profile(tiny, prior, profile, promote_all=True) == {
        (a, b): 5,
        (a, c): 5,
    }
    assert extend(prior, {"reflect": {(a, b), (a, c)}}) == {(a, b): 4, (a, c): 2.5}
    assert prior == {(a, b): 4}
    for bad in (
        None,
        dict(profile, digest="old"),
        dict(profile, pairs=[[a, b], [a, a]]),
        dict(profile, pairs=[[a, c], ["unknown", b]]),
        dict(profile, pairs=[None]),
    ):
        assert with_profile(tiny, prior, bad) is prior


def test_unseen_pairs_keep_competition_from_observed_hits(tiny):
    a, b, c = tiny.keys
    indexes = {"test": Adjacency(tiny, {(a, b): 5, (a, c): 3})}

    def row(seed, direction, hits):
        return dict(
            seed=seed,
            direction=direction,
            gold=hits,
            runs={"test": dict(ids=hits, uncapped_hits=len(hits))},
        )

    ranked = [row(a, "callees", [b, c]), row(b, "callers", [a]), row(c, "callers", [a])]
    filtered = for_subset(ranked, indexes, {(a, c)})
    assert filtered[0]["gold"] == [c]
    assert filtered[0]["runs"]["test"] == dict(ids=[b, c], uncapped_hits=1)
    assert len(filtered) == 2
    assert ranked[0]["runs"]["test"]["uncapped_hits"] == 2
    assert for_subset(ranked, indexes, set()) == []
    empty = group({"fixture": {"unseen": []}}, "unseen", "callers")
    assert empty == dict(empty=["fixture"], scores={}, passes=False)


def test_rare_dispatch_appends_symmetrically_with_a_frozen_prefix():
    from scripts.profiling.joint_navigation.refill import (
        append_spare,
        rare_calls,
        verify_prefix,
    )

    rows = project(
        {
            "use.py": b"def run(x): x.render()\n",
            "widget.py": b"".join(
                f"class W{i}:\n    def render(self): pass\n".encode() for i in range(7)
            ),
        }
    )
    caller = "use.py:run()"
    targets = rows.leaves["render"]
    prior = {(caller, dst): i + 1 for i, dst in enumerate(targets[:5])}
    base = Adjacency(rows, prior)
    proposals = list(rare_calls(rows, prior))
    assert proposals == [(caller, k) for k in targets[5:]]
    full = append_spare(base, proposals, 1)
    assert verify_prefix(base, full) == len(base.postings)
    assert (
        full.postings[rows.ids[targets[0]], "callers"]
        is base.postings[rows.ids[targets[0]], "callers"]
    )
    assert (rows.ids[targets[6]], "callers") not in full.postings
    assert full.postings[rows.ids[targets[5]], "callers"] == (rows.ids[caller],)
    assert full.postings[rows.ids[caller], "callees"][-1] == rows.ids[targets[5]]
    assert append_spare(full, proposals[:1]).postings == full.postings
    for k in range(1, 6):
        assert full.query(caller, "callees", k, rows.receipt) == base.query(
            caller, "callees", k, rows.receipt
        )
    assert full.query(caller, "callees", 5, "wrong source") is None


def test_completion_rejects_two_full_endpoints_and_preserves_cold_slots():
    from scripts.profiling.joint_navigation.refill import append_spare, verify_prefix

    rows = project({"m.py": b"".join(f"def f{i}(): pass\n".encode() for i in range(7))})
    a, b, *rest = rows.keys
    prior = {(a, t): 1 for t in rest}
    prior.update({(t, b): 1 for t in rest})
    base = Adjacency(rows, prior)
    assert append_spare(base, [(a, b)]).postings == base.postings
    extended = append_spare(base, [(b, a)])
    assert extended.postings[rows.ids[b], "callees"] == (rows.ids[a],)
    assert extended.postings[rows.ids[a], "callers"] == (rows.ids[b],)
    with pytest.raises(ValueError, match="displaced"):
        verify_prefix(extended, base)


def test_report_rejects_accidental_reuse_of_the_first_capture_as_unseen_gold():
    from scripts.profiling.joint_navigation.cross_report import check_targets

    def both(targets):
        return [dict(direction="callees", seed="a", gold=targets)] + [
            dict(direction="callers", seed=t, gold=["a"]) for t in targets
        ]

    first = {("a", "b")}
    second = first | {("a", "c")}
    report = dict(union=both(["b", "c"]), second=both(["b", "c"]), unseen=both(["c"]))
    check_targets(report, first, second)
    report["unseen"] = report["second"]
    with pytest.raises(ValueError, match="unseen"):
        check_targets(report, first, second)
