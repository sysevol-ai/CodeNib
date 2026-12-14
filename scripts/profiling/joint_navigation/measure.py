# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Evaluate the frozen candidate and controls on the same graph and snapshots."""
from __future__ import annotations

import argparse
import gc
import json
import logging
import tempfile
import time
import tracemalloc
from collections import defaultdict
from pathlib import Path

from codenib.agent.skills._graphnav import resolve
from codenib.agent.skills.find_callees.executor import create_executor as callees
from codenib.agent.skills.find_callers.executor import create_executor as callers
from codenib.graph.identity import strip_position_markers
from codenib.ops.expand import ExpandContext
from scripts.profiling.check_patch_exactness import _build

from .callbacks import CHECK, augmented
from .extension import EXTRA, combined
from .fixtures import DEV, HELD, digest
from .native_search import elapsed, inputs
from .projection import (
    Adjacency,
    Rows,
    bind,
    compose,
    definition_keys,
    initial_scores,
    native_facts,
    project_files,
    receiver_scores,
)


def tree(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*.py"))
    }


def measure(fn):
    start = time.perf_counter_ns()
    result = fn()
    return result, elapsed(start)


def retained(fn):
    gc.collect()
    tracemalloc.start()
    try:
        value = fn()
        current, peak = tracemalloc.get_traced_memory()
        del value
    finally:
        tracemalloc.stop()
    return {"retained": current, "peak": peak}


def native_query(skill, seed):
    try:
        return skill(seed, top_k=5)
    except ValueError:
        return None


def navigation(case, graph, rows, controls):
    ctx = ExpandContext(code_graph=graph)
    seeds = defaultdict(set)
    for exercise in case["calls"]:
        for a, b in exercise["pairs"]:
            seeds[a, "callees"].add(b)
            seeds[b, "callers"].add(a)
    skills = {"callees": callees(ctx), "callers": callers(ctx)}
    records = []
    for (seed, side), gold in sorted(seeds.items()):
        methods = ["skill", *controls]
        row = dict(seed=seed, direction=side, gold=sorted(gold), runs={})
        for i in range(6):
            for name in methods:
                t = time.perf_counter_ns()
                if name == "skill":
                    nodes = native_query(skills[side], seed)
                else:
                    nodes = controls[name].query(seed, side, 5, rows.receipt)
                ms = elapsed(t)
                ids = [
                    strip_position_markers(n.node_id) for n in nodes or [] if n.node_id
                ]
                if i == 0:
                    row["runs"][name] = dict(ids=ids, abstain=nodes is None, ms=[])
                else:
                    row["runs"][name]["ms"].append(ms)
            methods = methods[1:] + methods[:1]
        for label, idx in controls.items():
            indices = idx.postings.get((idx.rows.ids.get(seed), side), ())
            row["runs"][label]["uncapped_hits"] = len(
                gold.intersection(idx.rows.keys[i] for i in indices)
            )
        records.append(row)
    return records


def symbol_graph(graph, names):
    found = []
    for name in names:
        canonical, choices = resolve(graph, name)
        if canonical:
            found.append(strip_position_markers(choices[0]))
    return found


def search(base, case, graph, rows):
    raw = {}
    for tag in ("main", "accelerated", "paired"):
        path = base / "runs" / f"{case['pkg']}.{tag}.json"
        data = json.loads(path.read_text())
        if data["digest"] != rows.receipt:
            raise ValueError("native results refer to different sources")
        raw[tag] = data["results"]
    samples = []
    targets = dict(case["definitions"])
    visited = {c["query"]: c["visits"] for c in case["calls"]}
    for q, k in inputs(case):
        main, pr = raw["main"][q], raw["accelerated"][q]

        control, joint = raw["paired"][q], raw["paired"]["joint:" + q]
        direct = rows.lookup(q, k, rows.receipt)
        if control["sha"] != pr["sha"]:
            raise ValueError("inconsistent native result between paired runs")
        if direct is None:
            if joint["sha"] != control["sha"]:
                raise ValueError("fallback changed a native result")
        elif [n.node_id for n in direct] != joint["ids"]:
            raise ValueError("direct lookup differs from the online run")
        names = definition_keys(q, k)
        samples.append(
            dict(
                query=q,
                k=k,
                kind="definition" if names else "behavior",
                expected=targets.get(q, visited.get(q)),
                main=main["ids"],
                pr=pr["ids"],
                same_response=main["sha"] == pr["sha"],
                direct=direct is not None,
                graph=symbol_graph(graph, names),
                exact_map=[rows.exact[n] for n in names if n in rows.exact],
                joint=joint["ids"],
                joint_ms=joint["ms"],
                pr_ms=control["ms"],
                main_ms=main["ms"],
            )
        )
    return samples


def project(rows, native):
    return Adjacency(rows, receiver_scores(rows, native))


def verify_edit(root, original, rows, index, work):
    """Make a private cross-file change. Recompute graph facts before rejoining."""
    changed = root / "navigation_probe"
    changed.mkdir(exist_ok=False)
    (changed / "__init__.py").write_text("")
    path = changed / "example.py"
    path.write_text("class Task:\n    def run(self): return 1\n")
    user = changed / "user.py"
    user.write_text(
        "from .example import Task\nclass Worker:\n"
        "    def __init__(self): self.task = Task()\n"
        "    def start(self): return self.task.run()\n"
    )
    try:
        before = tree(root)
        first = Rows(before, project_files(before, rows.facts))
        _, g, _ = _build(root, work / "first", "python")
        first_index = project(first, native_facts(g, root, first))
        key = "navigation_probe/user.py:Worker.start()"
        old = "navigation_probe/example.py:Task.run()"
        if old not in [
            n.node_id for n in first_index.query(key, "callees", 5, first.receipt)
        ]:
            raise AssertionError("missing control edge")
        path.write_text("class Task:\n    def finish(self): return 2\n")
        updated = tree(root)
        if first_index.query(key, "callees", 5, digest(updated)) is not None:
            raise AssertionError("stale graph accepted")
        if first.lookup("Where is Task.run defined?", 1, digest(updated)) is not None:
            raise AssertionError("stale symbol accepted")
        _, g, seconds = _build(root, work / "second", "python")
        partial, patch_ms = measure(
            lambda: Rows(updated, project_files(updated, first.facts))
        )
        fresh, full_ms = measure(lambda: Rows(updated, project_files(updated)))
        facts = native_facts(g, root, fresh)
        updated_index = project(partial, facts)
        full_index = project(fresh, facts)
        assert partial.facts == fresh.facts and partial.keys == fresh.keys
        assert (
            partial.exact == fresh.exact
            and updated_index.postings == full_index.postings
        )
        assert old not in partial.ids
        assert index.query(next(iter(rows.keys)), "callers", 5, partial.receipt) is None
        return dict(
            files=len(updated),
            reused=sum(v is first.facts.get(p) for p, v in partial.facts.items()),
            patch_ms=patch_ms,
            full_ms=full_ms,
            graph_build_ms=1000 * seconds,
            global_rejoin=True,
            stale_rejected=True,
            same=True,
        )
    finally:
        for p in (user, path, changed / "__init__.py"):
            p.unlink()
        changed.rmdir()
        assert tree(root) == original


def evaluate(base, pkg):
    root = base / "src" / pkg
    case = json.loads((base / "runs" / f"{pkg}.inputs").read_text())
    files, read_ms = measure(lambda: tree(root))
    receipt, hash_ms = measure(lambda: digest(files))
    if receipt != case["digest"]:
        raise ValueError("unverified input")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        _, graph, seconds = _build(root, work / "graph", "python")
        rows, row_ms = measure(lambda: Rows(files, project_files(files)))
        native, native_ms = measure(lambda: native_facts(graph, root, rows))
        methods = {
            "unique": {p: 1 for p in native.direct},
            "impact": {p: 1 for p in native.impact},
            "composed": compose(native),
            "v1": initial_scores(rows, native),
            "no_receiver": receiver_scores(rows, native, dispatch=False),
        }
        controls = {name: Adjacency(rows, scores) for name, scores in methods.items()}
        controls["v2"], join_ms = measure(lambda: project(rows, native))
        if pkg in EXTRA + CHECK:
            controls["v3"], join_ms = measure(
                lambda: Adjacency(rows, combined(rows, native))
            )
            controls["v4"], join_ms = measure(
                lambda: Adjacency(rows, augmented(rows, native, combined(rows, native)))
            )

        def allocate():
            candidate = Rows(files, project_files(files))
            return (
                Adjacency(
                    candidate, augmented(candidate, native, combined(candidate, native))
                )
                if pkg in EXTRA + CHECK
                else project(candidate, native)
            )

        memory = retained(allocate)
        if tree(root) != files:
            raise ValueError("changed during graph build")
        report = dict(
            digest=receipt,
            declared=len(rows.keys),
            bound=len(bind(graph.graph, rows)),
            costs=dict(
                read_ms=read_ms,
                hash_ms=hash_ms,
                graph_ms=1000 * seconds,
                syntax_ms=row_ms,
                composed_ms=native_ms,
                join_ms=join_ms,
                projection_bytes=memory,
            ),
            pairs={
                label: sum(map(len, arm.postings.values())) // 2
                for label, arm in controls.items()
            },
            navigation=navigation(case, graph, rows, controls),
            search=[] if pkg in EXTRA + CHECK else search(base, case, graph, rows),
        )
        if pkg == "requests":
            report["edit"] = verify_edit(root, files, rows, controls["v2"], work)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--packages", nargs="+", default=DEV + HELD + EXTRA + CHECK)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    for package in args.packages:
        result = evaluate(args.root.resolve(), package)
        (args.root / "runs" / f"{package}.study.json").write_text(
            json.dumps(result, sort_keys=True)
        )
        print(package, len(result["navigation"]), result.get("edit"), flush=True)
