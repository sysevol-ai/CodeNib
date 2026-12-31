# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Named sweeps and paired evidence for System ADE.

`sources` uses JSON Pointer inheritance. The longest matching path wins,
so a trace with many samples needs no repeated source string on each number.
The original file, table rowid or ncu range and action indices stay in the
report. Sample groups link directly to those rows, even after aggregation.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from . import experiment

SCHEMA = "codenib.system-experiment/2"
SOURCES = {"nsys", "ncu", "model", "rated", "manifest"}


def source_at(data: dict, pointer: str) -> str:
    """Look up a value's origin, e.g. /reports/0/kernels/1/grid/0."""
    while pointer not in data["sources"]:
        if not pointer:
            raise ValueError("Missing root provenance")
        pointer = pointer.rpartition("/")[0]
    return data["sources"][pointer]


def decision(a, b, checks, *, paired=True, margin=0.03, contaminated=False):
    """Timing is independent of correctness. Only a checked pair may win."""
    if not checks or any(v is not None and type(v) is not bool for v in checks):
        raise ValueError("Correctness must be true, false or unknown")
    for mid, low, high in (a, b):
        if not 0 < low <= mid <= high or not math.isfinite(high):
            raise ValueError("Invalid timing interval")
    ratio = a[0] / b[0]
    timing = "inconclusive"
    if a[1] > b[2] and ratio > 1 + margin:
        timing = "faster"
    elif a[2] < b[1] and ratio < 1 / (1 + margin):
        timing = "slower"
    correctness = "checked"
    if False in checks:
        correctness = "correctness failed"
    elif None in checks:
        correctness = "correctness not checked"
    if not paired:
        timing = "unpaired"
    verdict = timing
    if correctness != "checked":
        verdict = correctness if paired else f"unpaired · {correctness}"
    if contaminated:
        verdict = timing = "contaminated"
    return dict(ratio=ratio, timing=timing, correctness=correctness, verdict=verdict)


def upgrade(old: dict) -> dict:
    """Lift a runner summary without misclassifying event timings as nsys."""
    if old["schema"] != experiment.SCHEMA:
        raise ValueError("Expected system-experiment/1")
    sources = {
        "": "manifest",
        "/chip": "rated",
        "/chip/name": "manifest",
        "/comparisons": "model",
        "/margin": "model",
    }
    if "digest" in old:
        sources["/chip/sms"] = "manifest"
    points = [{"n": n} for n in old["sweep"]]
    comparisons = []
    for j, t in enumerate(old.get("targets", [old])):
        prefix = f"/targets/{j}" if "targets" in old else ""
        if t.get("counters"):
            sources[prefix + "/counters/values"] = "ncu"
        for key, variant in t["variants"].items():
            path = prefix + "/variants/" + key
            for field in ("bytes", "footprint"):
                sources[path + "/" + field] = "model"
            if not t.get("recorded"):
                for k in range(len(variant["launches"])):
                    launch = f"{path}/launches/{k}"
                    sources[launch + "/grid"] = sources[launch + "/stages"] = "model"
        for mode, series in t["modes"].items():
            checked = not t.get("failed")
            if (
                checked
                and mode == "graph"
                and any("Graph outputs not checked" in note for note in old["notes"])
            ):
                checked = None
            for i, pair in enumerate(
                zip(
                    series["samples"][old["base"]],
                    series["samples"][old["candidate"]],
                    strict=True,
                )
            ):
                comparisons.append(
                    dict(
                        point=i,
                        mode=mode,
                        target=j,
                        scope="recorded",
                        summary_us=dict(
                            zip((old["base"], old["candidate"]), pair, strict=True)
                        ),
                        **decision(*pair, [checked], margin=old["margin"]),
                    )
                )
                sources[f"/comparisons/{len(comparisons)-1}/summary_us"] = "manifest"
    return {
        **old,
        "schema": SCHEMA,
        "sweep": points,
        "sources": sources,
        "comparisons": comparisons,
    }


def legacy_view(data: dict) -> dict:
    """Only the legacy contract has the dense, square grid required by /1."""
    if data["schema"] == experiment.SCHEMA:
        return data
    if data["schema"] != SCHEMA or "reports" in data:
        raise ValueError("Sparse report evidence requires a /2 renderer")
    old = {k: v for k, v in data.items() if k not in ("sources", "comparisons")}
    old["schema"] = experiment.SCHEMA
    old["sweep"] = [p["n"] for p in data["sweep"]]
    return old


def read(path: Path) -> dict:
    """Read both contracts. Recompute decisions instead of trusting file claims."""
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("Expected an experiment object")
    if data.get("schema") == "codenib.kernel-pair/1":
        from .pair import Pair

        data = experiment.from_pair(Pair.model_validate(data))
        data["source"] = path.name
    if data.get("schema") == "codenib.pipeline/1":
        from .pipeline import Pipeline

        data = experiment.from_pipeline(Pipeline.model_validate(data))
        data["source"] = path.name
    if data.get("schema") == experiment.SCHEMA:
        return upgrade(data)
    if data.get("schema") != SCHEMA:
        raise ValueError(f"Unsupported experiment schema {data.get('schema')}")
    if "reports" not in data:
        if upgrade(legacy_view(data)) != data:
            raise ValueError("Inconsistent runner evidence")
    else:
        try:
            if "encoding" in data:
                from ._trace_columns import expand

                expand(data)
            _validate_import(data)
        except (KeyError, TypeError, IndexError, AttributeError) as error:
            raise ValueError(f"Malformed /2 experiment: {error}") from error
    return data


def _validate_import(data):
    from ._pairing import hot_kernels, paired

    if set(data["sources"].values()) - SOURCES or source_at(data, "") != "manifest":
        raise ValueError("Unknown evidence source")
    if data["chain"] != [data["base"], data["candidate"]] or data["top_k"] < 1:
        raise ValueError("Invalid comparison configuration")
    if not all(isinstance(p, dict) for p in data["sweep"]):
        raise ValueError("Expected named coordinates")
    for i, report in enumerate(data["reports"]):
        prefix = f"/reports/{i}"
        rows = report["kernels"]
        ids = {k["id"] for k in rows}
        if (
            not rows
            or len(ids) != len(rows)
            or any(k["start"] >= k["end"] for k in rows)
        ):
            raise ValueError("Invalid or duplicate kernel rows")
        if any(
            not s["kernels"] or not ids.issuperset(s["kernels"])
            for s in report["ranges"]
        ):
            raise ValueError("Unknown kernel in NVTX range")
        if report["hot"] != hot_kernels(rows, data["top_k"]):
            raise ValueError("Inconsistent kernel counts")
        if (
            source_at(data, prefix + "/kernels") != "nsys"
            or source_at(data, prefix + "/actions") != "ncu"
        ):
            raise ValueError("Incorrect report provenance")
    if data["margin"] != 0.03 or data["comparisons"] != paired(data):
        raise ValueError("Inconsistent report timing or verdict")


def panel_data(data: dict, index: int) -> dict:
    """Project a single paired report comparison for a sparse renderer.

    Profile actions are independent observations, not positional matches to
    trace rows. An action reused by multiple iterations contributes once.
    Comparing a counter requires the same metric on both sides. Missing
    measurements never enter a plotted series as zero.
    """
    from ._ncu import COUNTERS

    comparison = data["comparisons"][index]
    view = {
        "point": data["sweep"][comparison["point"]],
        "verdict": comparison["verdict"],
        "summary_us": comparison["summary_us"],
        "changes": comparison["changes"],
        "launches": {},
        "submissions": {},
        "missing": {},
    }
    metrics, bandwidth, footprint = {}, {}, {}
    for key, idx in comparison["reports"].items():
        report = data["reports"][idx]
        ids = {i for group in comparison["samples"][key] for i in group["kernels"]}
        rows = [k for k in report["kernels"] if k["id"] in ids]
        view["launches"][key] = rows
        # One runtime call can correspond to many GPU operations.
        submissions = {k["api_id"]: k for k in rows if k["api_id"] is not None}
        view["submissions"][key] = list(submissions.values())
        links = {k.get("profile") for k in rows}
        actions = [
            a["metrics"]
            for a in report["actions"]
            if None not in links and a.get("profile") in links
        ]
        values = {}
        for name, label in COUNTERS.items():
            measured = [a[name] for a in actions if name in a]
            if measured and len(measured) == len(actions):
                lo, hi = min(measured), max(measured)
                values[label] = lo if lo == hi else [lo, hi]
        metrics[key] = values
        # A manifest byte count belongs to the declared workload, never
        # to an individual helper pulled out of a multi-kernel workload.
        if len(rows) == len(report["kernels"]) or data.get("range") is not None:
            if "bytes" in report:
                bandwidth[key] = (
                    report["bytes"] / comparison["summary_us"][key][0] / 1e6
                )
            if "footprint" in report and "l2" in report["chip"]:
                footprint[key] = {
                    "bytes": report["footprint"],
                    "capacity": report["chip"]["l2"],
                }
    common = set.intersection(*(set(v) for v in metrics.values()))
    if common:
        view["counters"] = {
            k: {m: v[m] for m in sorted(common)} for k, v in metrics.items()
        }
    else:
        view["missing"]["counters"] = "No matching ncu metrics"
    if len(bandwidth) == 2:
        view["effective_tb_s"] = bandwidth
    else:
        view["missing"]["effective_tb_s"] = "Logical bytes not declared for this scope"
    if len(footprint) == 2:
        view["working_set"] = footprint
    else:
        view["missing"]["working_set"] = "Working set or L2 capacity unavailable"
    return view
