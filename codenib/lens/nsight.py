# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Import independent Nsight reports into a paired System ADE experiment.

    python -m codenib.lens.nsight import manifest.json -o measurements/case.json
    python -m codenib.lens.nsight run --base 'python a.py {n}' \
        --candidate 'python b.py {n}' --point n=512 --dry-run

Paths are relative to the manifest. A minimal input is

    {"id":"case", "reports":[
      {"variant":"base", "nsys":"a.nsys-rep", "point":{"n":512}},
      {"variant":"candidate", "nsys":"b.nsys-rep", "point":{"n":512},
       "ncu":"b.ncu-rep", "stages":{"foo":[{"name":"reduce","work":512,"unit":"rows"}]}}
    ]}

Supply mode and round on each entry for multiple paired runs. Set correctness
on BOTH entries to a boolean when independently verified. Omit point to split
by numeric or categorical NVTX key=value coordinates, e.g. "step M=16 N=32".
Use point={} for a scalar workload. The optional top-level range selects one
named NVTX scope. A sparse NCU report belongs to one point only. For existing
lazy SQLite exports set lazy=true explicitly to allow absent activity tables.

Set warmup=N on an entry to omit the first N launches of each distinct
kernel shape from kernel timings. NVTX projections and unpaired process
spans always preserve complete boundaries. Use range for scoped timing.
A contaminated report is retained for diagnosis and cannot win.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import shutil
import sqlite3
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from . import _ncu, experiment
from ._nsys import NSYS, range_label, read_nsys
from ._pairing import hot_kernels, paired
from ._profile_guard import profile_command
from ._trace_columns import compact
from .experiment_v2 import SCHEMA

Name = Annotated[str, Field(min_length=1)]
Point = dict[Name, int | float | Name]


class Stage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Name
    work: int | None = Field(default=None, ge=0)
    unit: Name | None = None


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    variant: Name
    nsys: Name
    ncu: Name | None = None
    mode: Name = "default"
    round: Name | int = "default"
    point: Point | None = None
    pid: int | None = None
    device: int | None = None
    lazy: bool = False
    warmup: int = Field(default=0, ge=0)
    contaminated: bool = False
    stages: dict[Name, list[Stage]] = Field(default_factory=dict)
    correctness: bool | None = None
    bytes: int | None = Field(default=None, ge=0)
    footprint: int | None = Field(default=None, ge=0)


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: Name
    base: Name = "base"
    candidate: Name = "candidate"
    reports: list[Entry] = Field(min_length=2)
    top_k: int = Field(default=10, ge=1)
    synthetic: bool = False
    range: Name | None = None


def _partition(trace, entry):
    groups = defaultdict(list)
    for span in trace.ranges:
        if span["point"]:
            groups[tuple(sorted(span["point"].items()))].append(span)
    if not groups:
        if entry.point is None:
            raise ValueError("Provide point, or NVTX ranges with key=value coordinates")
        yield entry.point, trace.ranges, trace.kernels, trace.memory
        return
    if (
        entry.point is None
        and len(groups) > 1
        and (
            entry.ncu
            or entry.stages
            or entry.bytes is not None
            or entry.footprint is not None
        )
    ):
        raise ValueError("Bind counters, stages and memory to an explicit point")
    if entry.point is not None:
        key = tuple(sorted(entry.point.items()))
        if key not in groups:
            raise ValueError(f"Manifest point {entry.point} disagrees with NVTX")
        groups = {key: groups[key]}
    for key, spans in groups.items():
        ids = {k for r in spans for k in r["kernels"]}
        # Include nested named scopes, never unscoped warmups or other points.
        contained = [
            r for r in trace.ranges if not r["point"] and ids.issuperset(r["kernels"])
        ]
        kernels = [k for k in trace.kernels if k["id"] in ids]
        transfers = {tuple(link) for r in spans for link in r["memory"]}
        memory = [m for m in trace.memory if (m["table"], m["id"]) in transfers]
        yield dict(key), spans + contained, kernels, memory


def _stage_rows(entry, kernel, grid, path, sources):
    stages = entry.stages.get(kernel["name"])
    if not stages:
        sources[path + "/0/work"] = "model"
        sources[path + "/0/unit"] = "model"
        return [dict(name=kernel["name"], work=grid, unit="blocks")]
    sources[path] = "manifest"
    result = []
    for i, stage in enumerate(stages):
        if (stage.work is None) != (stage.unit is None):
            raise ValueError("Stage work and unit must be supplied together")
        if stage.work is None:
            sources[f"{path}/{i}/work"] = sources[f"{path}/{i}/unit"] = "model"
            result.append(dict(name=stage.name, work=grid, unit="blocks"))
        else:
            result.append(stage.model_dump())
    return result


def _profile(entry, trace, actions, rows, path, sources):
    device = _ncu.attributes(actions)
    name = trace.gpu["name"]
    if device.get("name", name) != name:
        raise ValueError("NCU device does not match nsys target")
    rated = experiment._chip(name)
    rated.pop("source", None)
    chip = {**rated, **device}
    sources[path + "/chip"] = "rated"
    sources[path + "/chip/name"] = "nsys"
    for key in device:
        sources[f"{path}/chip/{key}"] = "ncu"
    kernels = []
    for i, row in enumerate(rows):
        k = row.copy()
        prefix = f"{path}/kernels/{i}"
        k["stages"] = _stage_rows(
            entry, k, math.prod(k["grid"]), prefix + "/stages", sources
        )
        kernels.append(k)
    _ncu.profiles(chip, kernels, actions)
    for j, a in enumerate(actions):
        if "profile" in a:
            sources[f"{path}/actions/{j}/profile"] = "model"
    for i, k in enumerate(kernels):
        prefix = f"{path}/kernels/{i}"
        if "profile" in k:
            sources[prefix + "/profile"] = "model"
        if occ := k.get("occupancy"):
            sources[prefix + "/occupancy"] = occ["source"]
            if "limiting" in occ:
                sources[prefix + "/occupancy/limiting"] = "model"
    return chip, kernels


def _add(data, entry, index, trace, actions):
    sources = data["sources"]
    if entry.stages.keys() - {k["name"] for k in trace.kernels}:
        raise ValueError("Stage declarations must name kernels in the trace")
    for point, spans, rows, memory in _partition(trace, entry):
        if point not in data["sweep"]:
            data["sweep"].append(point)
            if entry.point is None:
                sources[f"/sweep/{len(data['sweep'])-1}"] = "nsys"
        path = f"/reports/{len(data['reports'])}"
        chip, kernels = _profile(entry, trace, actions, rows, path, sources)
        report = entry.model_dump(
            exclude={"stages", "pid", "device", "lazy", "point"}, exclude_none=True
        )
        report.update(
            manifest_index=index,
            point=data["sweep"].index(point),
            correctness=entry.correctness,
            chip=chip,
            gpu=trace.gpu,
            kernels=kernels,
            ranges=spans,
            memory=memory,
            export_version=trace.version,
            missing_tables=trace.missing,
            actions=actions,
            hot=hot_kernels(kernels, data["top_k"]),
        )
        for key in (
            "gpu",
            "kernels",
            "ranges",
            "memory",
            "export_version",
            "missing_tables",
        ):
            sources[f"{path}/{key}"] = "nsys"
        sources[path + "/actions"] = "ncu"
        sources[path + "/hot"] = "model"
        data["reports"].append(report)


def import_manifest(path: Path, *, timeout=60) -> dict:
    spec = Manifest.model_validate_json(path.read_bytes())
    data = spec.model_dump(exclude={"reports"}, exclude_none=True)
    data.update(
        schema=SCHEMA,
        manifest=path.name,
        sweep=[],
        reports=[],
        chain=[spec.base, spec.candidate],
        margin=0.03,
        sources={"": "manifest", "/margin": "model", "/comparisons": "model"},
    )
    for i, entry in enumerate(spec.reports):
        trace = read_nsys(
            path.parent / entry.nsys,
            pid=entry.pid,
            device=entry.device,
            lazy=entry.lazy,
            timeout=timeout,
        )
        actions = (
            _ncu.read_ncu(path.parent / entry.ncu, timeout=timeout) if entry.ncu else []
        )
        _add(data, entry, i, trace, actions)
    data["comparisons"] = paired(data)
    for i in range(len(data["comparisons"])):
        for field in ("samples", "summary_us"):
            data["sources"][f"/comparisons/{i}/{field}"] = "nsys"
        for field in ("mode", "round"):
            data["sources"][f"/comparisons/{i}/{field}"] = "manifest"
    return data


def ncu_binary():
    installed = Path("/opt/nvidia/nsight-compute/2025.2.0/ncu")
    requested = os.environ.get("NCU", str(installed) if installed.exists() else "ncu")
    found = shutil.which(requested)
    if not found:
        raise FileNotFoundError(
            f"Cannot execute {requested}. Set NCU to the ncu binary"
        )
    return found


def capture_plan(
    base,
    candidate,
    points,
    *,
    rounds=1,
    launch_skip=0,
    launch_count=8,
    kernel=None,
    nvtx=False,
    nvtx_include=None,
    warmup=0,
):
    """Build argv lists, never shell programs. Use {axis} placeholders."""
    if launch_skip < 0 or launch_count < 1 or warmup < 0:
        raise ValueError("Expected a positive launch count and nonnegative skips")
    options = ["--launch-skip", str(launch_skip), "--launch-count", str(launch_count)]
    if kernel:
        options.extend(["-k", kernel])
    if nvtx or nvtx_include:
        options.append("--nvtx")
    if nvtx_include:
        options.extend(["--nvtx-include", nvtx_include])
    ncu = ncu_binary()
    for run in range(1, rounds + 1):
        for i, point in enumerate(points):
            for variant, command in (("base", base), ("candidate", candidate)):
                stem = f"{variant}-{i}-{run}"
                args = shlex.split(command)
                if not args:
                    raise ValueError("Empty command")
                for key, value in point.items():
                    args = [a.replace("{" + key + "}", str(value)) for a in args]
                yield (
                    dict(
                        variant=variant,
                        round=run,
                        warmup=warmup,
                        point=point,
                        nsys=stem + ".nsys-rep",
                        ncu=stem + ".ncu-rep",
                    ),
                    [
                        [
                            NSYS,
                            "profile",
                            "-t",
                            "cuda,nvtx",
                            "--cuda-graph-trace=node",
                            "--sample=none",
                            "--cpuctxsw=none",
                            "-o",
                            stem,
                            *args,
                        ],
                        [
                            ncu,
                            *options,
                            "--target-processes",
                            "all",
                            "--section",
                            "LaunchStats",
                            "--section",
                            "Occupancy",
                            "--metrics",
                            ",".join(_ncu.COUNTERS),
                            "-o",
                            stem,
                            *args,
                        ],
                    ],
                )


def capture_entry(entry, commands, folder, timeout):
    """Run one variant in a private directory. Preserve contamination on disk."""
    for argv in commands:
        args = argv.copy()
        j = args.index("-o") + 1
        args[j] = str(folder / args[j])
        guard = profile_command(args, timeout)
        _save(guard, Path(args[j] + "." + args[0].split("/")[-1] + ".guard.json"))
        if guard["contaminated"]:
            entry["contaminated"] = True
            break
    return entry


def _point(label):
    rest, axes = range_label(label)
    if rest or not axes:
        raise argparse.ArgumentTypeError("Expected key=value[,key=value...]")
    return axes


def _save(data, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "measurement.json"
        staged.write_text(
            json.dumps(data, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
            + "\n"
        )
        os.link(staged, output)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="action", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("manifest", type=Path)
    imp.add_argument("-o", "--output", type=Path, required=True)
    run = sub.add_parser("run")
    for flag in ("--base", "--candidate"):
        run.add_argument(flag, required=True)
    run.add_argument("--point", action="append", type=_point, required=True)
    run.add_argument("--rounds", type=int, default=1)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--launch-skip", type=int, default=0)
    run.add_argument(
        "--launch-count", type=int, default=8, help="ncu launch limit (default 8)"
    )
    run.add_argument(
        "--warmup", type=int, default=0, help="Discard N timings per kernel shape"
    )
    run.add_argument("-k", "--kernel-name", help="ncu filter, e.g. regex:^reduce")
    run.add_argument("--nvtx", action="store_true")
    run.add_argument("--nvtx-include")
    run.add_argument(
        "-o", "--output", type=Path, default=Path("runs/nsight/measurement.json")
    )
    for cmd in (imp, run):
        cmd.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if args.timeout <= 0 or getattr(args, "rounds", 1) <= 0:
            raise ValueError("Timeout and rounds must be positive")
        if not getattr(args, "dry_run", False) and args.output.exists():
            raise FileExistsError(f"Refusing to overwrite {args.output}")
        if args.action == "import":
            manifest = args.manifest
        else:
            plan = capture_plan(
                args.base,
                args.candidate,
                args.point,
                rounds=args.rounds,
                warmup=args.warmup,
                launch_skip=args.launch_skip,
                launch_count=args.launch_count,
                kernel=args.kernel_name,
                nvtx=args.nvtx,
                nvtx_include=args.nvtx_include,
            )
            if args.dry_run:
                print(json.dumps(list(plan), indent=2))
                return
            folder = Path("runs/nsight") / (args.output.stem + "-reports")
            folder.mkdir(parents=True, exist_ok=False)
            entries = []
            for entry, commands in plan:
                capture_entry(entry, commands, folder, args.timeout)
                if entry.get("contaminated"):
                    _save(entry, folder / "contaminated.json")
                    raise RuntimeError("contaminated capture. No measurement published")
                entries.append(entry)
            manifest = folder / "manifest.json"
            _save(dict(id=args.output.stem, reports=entries), manifest)
        data = import_manifest(manifest, timeout=args.timeout)
        data["manifest"] = os.path.relpath(
            manifest.resolve(), args.output.parent.resolve()
        )
        _save(compact(data), args.output)
    except (
        sqlite3.Error,
        ValueError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
