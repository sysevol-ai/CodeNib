# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run the frozen cross-file evaluation on private source copies."""
import json
import logging
import sys
import tempfile
from pathlib import Path

from scripts.profiling.check_patch_exactness import _build

from .callbacks import augmented
from .cross_cases import PACKAGES
from .cross_file import extend, static_channels, table_anchors, with_profile
from .extension import combined
from .fixtures import digest
from .measure import measure, navigation, retained, tree
from .projection import Adjacency, Rows, compose, native_facts, project_files
from .refill import append_spare, rare_calls, verify_prefix


def candidates(graph, root, rows, first, complete):
    native = native_facts(graph, root, rows)
    scores = {
        "impact": dict.fromkeys(native.impact, 1),
        "unique": dict.fromkeys(native.direct, 1),
        "composed": compose(native),
    }
    v4, prior_ms = measure(lambda: augmented(rows, native, combined(rows, native)))

    def build():
        evidence = static_channels(rows, table_anchors(graph.graph, rows))
        return evidence, extend(v4, evidence)

    (channels, v5), extra_ms = measure(build)
    v6, profile_ms = measure(lambda: with_profile(rows, v5, first))
    scores.update(
        v4=v4,
        v5=v5,
        v6=v6,
        profile=with_profile(rows, {}, first, promote_all=True),
        promote=with_profile(rows, v4, first, promote_all=True),
        promote_v5=with_profile(rows, v5, first, promote_all=True),
    )
    for excluded in channels:
        scores[f"without_{excluded}"] = extend(
            v4, {k: v for k, v in channels.items() if k != excluded}
        )
    costs = dict(prior_ms=prior_ms, extra_ms=extra_ms, profile_ms=profile_ms)
    indexes = {}
    for name, pairs in scores.items():

        def materialize(pairs=pairs):
            return Adjacency(rows, pairs)

        indexes[name], ms = measure(materialize)
        if name in ("v4", "v5", "v6"):
            costs[name] = dict(index_ms=ms, **retained(materialize))
    if complete:
        base = indexes["v4"]
        observed = sorted(scores["profile"])

        def fill():
            return append_spare(base, rare_calls(rows, v4), len(v4) // 5)

        indexes["v7"], costs["fill_ms"] = measure(fill)
        costs["v7"] = retained(fill)
        indexes["spare"] = append_spare(base, observed)
        indexes["v7_profile"], costs["append_ms"] = measure(
            lambda: append_spare(indexes["v7"], observed)
        )
        costs["prefix_slots"] = {
            name: verify_prefix(indexes[parent], indexes[name])
            for parent, name in (("v4", "v7"), ("v4", "spare"), ("v7", "v7_profile"))
        }
    return (
        indexes,
        costs,
        {name: sorted(pairs) for name, pairs in channels.items()},
        {k: sum(map(len, idx.postings.values())) // 2 for k, idx in indexes.items()},
    )


def for_subset(ranked, indexes, pairs):
    """Filter gold only. Keep every prediction, including already witnessed pairs."""
    by_seed = {}
    for a, b in pairs:
        by_seed.setdefault((a, "callees"), set()).add(b)
        by_seed.setdefault((b, "callers"), set()).add(a)
    result = []
    for row in ranked:
        key = row["seed"], row["direction"]
        targets = by_seed.get(key)
        if not targets:
            continue
        runs = {method: data.copy() for method, data in row["runs"].items()}
        for method, idx in indexes.items():
            ids = idx.postings.get((idx.rows.ids.get(key[0]), key[1]), ())
            runs[method]["uncapped_hits"] = sum(
                idx.rows.keys[i] in targets for i in ids
            )
        result.append(dict(row, gold=sorted(targets), runs=runs))
    if len(result) != len(by_seed):
        raise ValueError("missing queries in the ranked pool")
    return result


def evaluate(base, pkg, complete):
    root = base / "src" / pkg
    files = tree(root)
    rows = Rows(files, project_files(files))
    first, second = [
        json.loads((base / "runs" / f"{pkg}.{index}.json").read_text())
        for index in range(2)
    ]
    if (
        any(d["digest"] != rows.receipt for d in (first, second))
        or first["version"] != second["version"]
    ):
        raise ValueError("exercise source mismatch")
    with tempfile.TemporaryDirectory() as temp:
        _, graph, secs = _build(root, Path(temp) / "graph", "python")
        if digest(tree(root)) != rows.receipt:
            raise ValueError("compiler changed the source snapshot")
        indexes, costs, channels, counts = candidates(
            graph,
            root,
            rows,
            {"digest": first["digest"], "pairs": first["pairs"]},
            complete,
        )
        # Query once per distinct seed, then vary only the evaluation labels.
        ranked = navigation({"calls": [first, second]}, graph, rows, indexes)
        initial = set(map(tuple, first["pairs"]))
        target = set(map(tuple, second["pairs"]))
        if counts["profile"] != len(initial):
            raise ValueError("incomplete profile")
        # Omit profile-aware predictions on the union. It includes their input.
        union = [
            dict(
                r,
                runs={
                    k: v
                    for k, v in r["runs"].items()
                    if k
                    not in (
                        "promote",
                        "promote_v5",
                        "profile",
                        "v6",
                        "spare",
                        "v7_profile",
                    )
                },
            )
            for r in ranked
        ]
        return dict(
            digest=rows.receipt,
            version=first["version"],
            graph_ms=1000 * secs,
            costs=costs,
            channels=channels,
            counts=counts,
            union=union,
            second=for_subset(ranked, indexes, target),
            unseen=for_subset(ranked, indexes, target - initial),
        )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    work = Path(sys.argv[1]).resolve()
    from .refill_cases import FRESH

    args = sys.argv[2:]
    augment = "--complete" in args
    packages = [p for p in args if p != "--complete"] or (
        FRESH if augment else PACKAGES
    )
    for package in packages:
        report = evaluate(work, package, augment)
        (work / "runs" / f"{package}.cross.json").write_text(
            json.dumps(report, sort_keys=True)
        )
        print(package, flush=True)
