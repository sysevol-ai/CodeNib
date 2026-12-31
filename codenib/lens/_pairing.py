# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Pair by named coordinates, never launch index or manifest order."""

from __future__ import annotations

from collections import Counter, defaultdict
from math import prod

from .experiment import _summary
from .experiment_v2 import decision


def kernel_key(k):
    """Keep compiler register changes comparable, separate shape changes."""
    return (
        k.get("mangled") or k["name"],
        tuple(k["grid"]),
        tuple(k["block"]),
        k["staticSharedMemory"],
        k["dynamicSharedMemory"],
    )


def _group(report):
    by_name, by_range = defaultdict(list), defaultdict(list)
    skipped = Counter()
    for k in report["kernels"]:
        key = kernel_key(k)
        if skipped[key] < report["warmup"]:
            skipped[key] += 1
            continue
        by_name[key].append({"kernels": [k["id"]]})
    for span in report["ranges"]:
        by_range[span["name"]].append({"nvtx": span["id"], "kernels": span["kernels"]})
    return by_name, by_range


def _ns(sample, lookup, memory=()):
    events = [lookup[i] for i in sample["kernels"]]
    events.extend(memory)
    return max(e["end"] for e in events) - min(e["start"] for e in events)


def _extent(values):
    lo, hi = min(values), max(values)
    return str(lo) if lo == hi else f"{lo}–{hi}"


def _structure(samples, lookup):
    keys = {i for s in samples for i in s["kernels"]}
    rows = [lookup[k] for k in keys]
    fields = {
        "kernels": _extent([len(s["kernels"]) for s in samples]),
        "streams": _extent(
            [len({lookup[k]["streamId"] for k in s["kernels"]}) for s in samples]
        ),
        "grid blocks": _extent([prod(k["grid"]) for k in rows]),
        "threads per block": _extent([prod(k["block"]) for k in rows]),
        "registers": _extent([k["registersPerThread"] for k in rows]),
        "shared bytes": _extent(
            [k["staticSharedMemory"] + k["dynamicSharedMemory"] for k in rows]
        ),
        "graph": _extent([k["graph"] for k in rows]),
    }
    if all(k["cooperative"] is not None for k in rows):
        fields["cooperative"] = _extent([k["cooperative"] for k in rows])
    return fields


def _pair(a, b, reports, top_k, selected):
    left, right = reports[a], reports[b]
    if left["gpu"]["name"] != right["gpu"]["name"]:
        raise ValueError("Different GPU models in the same pair")
    by_name, by_range = _group(left)
    names, ranges = _group(right)
    lookups = [{k["id"]: k for k in r["kernels"]} for r in (left, right)]

    def compare(scope, name, x, y):
        summaries, samples, structure = {}, {}, []
        for idx, group, lookup in zip((a, b), (x, y), lookups, strict=True):
            report = reports[idx]
            memory = report["memory"] if scope == "process" else ()
            ns = [_ns(s, lookup, memory) for s in group]
            key = report["variant"]
            samples[key] = [
                dict(s, duration_ns=t) for s, t in zip(group, ns, strict=True)
            ]
            summaries[key] = _summary([t / 1000 for t in ns])
            structure.append(_structure(group, lookup))
        one, two = structure
        changes = [
            f"{k} {v} → {two[k]}" for k, v in one.items() if k in two and v != two[k]
        ]
        shapes = [
            {kernel_key(lookup[i])[1:] for s in g for i in s["kernels"]}
            for lookup, g in zip(lookups, (x, y), strict=True)
        ]
        if shapes[0] != shapes[1] and not any(
            field in changes_line
            for changes_line in changes
            for field in ("grid blocks", "threads per block", "shared bytes")
        ):
            changes.append("launch geometry changed")
        if scope == "nvtx":
            names = [
                {lookup[i]["name"] for s in g for i in s["kernels"]}
                for lookup, g in zip(lookups, (x, y), strict=True)
            ]
            if names[0] != names[1] and all(len(n) == 1 for n in names):
                changes.append(
                    f"kernel {next(iter(names[0]))} → {next(iter(names[1]))}"
                )
        return dict(
            point=left["point"],
            mode=left["mode"],
            round=left["round"],
            scope=scope,
            name=name,
            reports={left["variant"]: a, right["variant"]: b},
            samples=samples,
            summary_us=summaries,
            changes=changes,
            **decision(
                *summaries.values(),
                [left["correctness"], right["correctness"]],
                paired=scope != "process",
                contaminated=left["contaminated"] or right["contaminated"],
            ),
        )

    shared = by_range.keys() & ranges.keys()
    if selected is not None:
        if selected not in shared:
            raise ValueError(f"No matching NVTX range {selected!r}")
        yield compare("nvtx", selected, by_range[selected], ranges[selected])
        return
    for label in sorted(shared):
        yield compare("nvtx", label, by_range[label], ranges[label])
    if not shared and by_name.keys() != names.keys():
        # Keep the entire process as context even when a few helpers match.
        yield compare(
            "process", "unpaired", *([{"kernels": list(lookup)}] for lookup in lookups)
        )

    def cost(k):
        return sum(
            _ns(s, lookup)
            for group, lookup in zip((by_name, names), lookups, strict=True)
            for s in group[k]
        )

    common = by_name.keys() & names.keys()
    for key in sorted(common, key=lambda k: (-cost(k), k))[:top_k]:
        first = lookups[0][by_name[key][0]["kernels"][0]]
        yield dict(
            compare("kernel", first["name"], by_name[key], names[key]),
            geometry={
                k: first[k]
                for k in ("grid", "block", "staticSharedMemory", "dynamicSharedMemory")
            },
        )


def paired(data):
    sides = data["base"], data["candidate"]
    if sides[0] == sides[1]:
        raise ValueError("Two distinct variants required")
    pairs = defaultdict(dict)
    for i, r in enumerate(data["reports"]):
        key = (r["point"], r["mode"], r["round"])
        if r["variant"] not in sides or not 0 <= r["point"] < len(data["sweep"]):
            raise ValueError("Unexpected variant or point")
        if r["variant"] in pairs[key]:
            raise ValueError(f"Duplicate report at {key}. Specify distinct rounds")
        pairs[key][r["variant"]] = i
    rows = []
    for key, pair in pairs.items():
        if pair.keys() != set(sides):
            raise ValueError(f"Missing counterpart at point/mode/round {key}")
        rows.extend(
            _pair(
                pair[sides[0]],
                pair[sides[1]],
                data["reports"],
                data["top_k"],
                data.get("range"),
            )
        )
    if not rows:
        raise ValueError("No comparable reports")
    return rows


def hot_kernels(rows, top_k):
    """Rank cumulative device execution, not projected interval wall time."""
    by_name = {}
    for k in rows:
        item = by_name.setdefault(
            k["name"], {"name": k["name"], "count": 0, "total_ns": 0}
        )
        item["total_ns"] += k["end"] - k["start"]
        item["count"] += 1
    ranked = sorted(by_name.values(), key=lambda r: (-r["total_ns"], r["name"]))
    top = ranked[:top_k]
    rest = ranked[top_k:]
    if rest:
        top.append(
            dict(
                name=f"+{len(rest)} others",
                count=sum(r["count"] for r in rest),
                total_ns=sum(r["total_ns"] for r in rest),
            )
        )
    return top
