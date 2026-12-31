# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Lossless transport for large /2 reports.

Store common launch attributes and their provenance once per plan. The
event table retains exact rowids and nanoseconds. Redundant sample and
range membership is reconstructed from API containment by the reader.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict

COLUMNS = (
    "id",
    "start",
    "end",
    "correlationId",
    "streamId",
    "graphNodeId",
    "api_id",
    "api_start",
    "api_end",
)
ENCODING = "launch-columns/1"


def _pack(report, sources, root):
    plans, events, indices = [], [], {}
    plan_fields = (
        set(report["kernels"][0]) - set(COLUMNS) - {"api_ns", "profile", "occupancy"}
    )
    for k in report.pop("kernels"):
        key = (
            k["name"],
            k["mangled"],
            tuple(k["grid"]),
            tuple(k["block"]),
            k["registersPerThread"],
            k["staticSharedMemory"],
            k["dynamicSharedMemory"],
            k["launchType"],
            k["api"],
            k["tid"],
            k["graph"],
        )
        index = indices.get(key)
        if index is None:
            index = indices[key] = len(plans)
            plans.append(
                {
                    c: k[c]
                    for c in sorted(plan_fields | {"profile", "occupancy"})
                    if c in k
                }
            )
        events.append([index, *(k[c] for c in COLUMNS)])
    # Map leaf overrides to the shared plan. All occurrences of a plan
    # have the same attribute provenance.
    for path in list(sources):
        if path.startswith(root + "/kernels/"):
            n, _, field = path[len(root + "/kernels/") :].partition("/")
            sources[f"{root}/plans/{events[int(n)][0]}/{field}"] = sources.pop(path)
    sources.pop(root + "/kernels")
    sources[root + "/events"] = sources[root + "/plans"] = "nsys"
    report.update(plans=plans, events=events)
    for span in report["ranges"]:
        del span["kernels"]


def compact(data):
    if sum(len(r["kernels"]) for r in data["reports"]) < 1024:
        return data
    data.update(encoding=ENCODING, columns=["plan", *COLUMNS])
    for i, r in enumerate(data["reports"]):
        _pack(r, data["sources"], f"/reports/{i}")
    for i, c in enumerate(data["comparisons"]):
        del c["samples"], data["sources"][f"/comparisons/{i}/samples"]
    return data


def expand(data):
    from ._pairing import paired

    if data.pop("encoding") != ENCODING or data.pop("columns") != ["plan", *COLUMNS]:
        raise ValueError("Unsupported launch columns")
    sources = data["sources"]
    for i, r in enumerate(data["reports"]):
        root = f"/reports/{i}"
        paths = defaultdict(dict)
        for path in list(sources):
            if path.startswith(root + "/plans/"):
                n, _, field = path[len(root + "/plans/") :].partition("/")
                paths[int(n)][field] = sources.pop(path)
        if (
            sources.pop(root + "/events") != "nsys"
            or sources.pop(root + "/plans") != "nsys"
        ):
            raise ValueError("Incorrect event provenance")
        sources[root + "/kernels"] = "nsys"
        plans = r.pop("plans")
        rows = r["kernels"] = []
        calls = defaultdict(list)
        for j, (plan, *values) in enumerate(r.pop("events")):
            if not 0 <= plan < len(plans):
                raise ValueError("Invalid launch plan")
            k = dict(plans[plan], **dict(zip(COLUMNS, values, strict=True)))
            if k["api_id"] is not None:
                k["api_ns"] = k["api_end"] - k["api_start"]
                calls[k["tid"]].append((k["api_start"], k["api_end"], k["id"]))
            rows.append(k)
            for field, source in paths[plan].items():
                sources[f"{root}/kernels/{j}/{field}"] = source
        for span in r["ranges"]:
            group = calls[span["globalTid"]]
            lo = bisect_left(group, (span["start"],))
            hi = bisect_left(group, (span["end"] + 1,))
            span["kernels"] = [k for _, end, k in group[lo:hi] if end <= span["end"]]
    for i, (c, rebuilt) in enumerate(
        zip(data["comparisons"], paired(data), strict=True)
    ):
        c["samples"] = rebuilt["samples"]
        sources[f"/comparisons/{i}/samples"] = "nsys"
