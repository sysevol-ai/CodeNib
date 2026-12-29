#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Bounded, independent replays for the checked-in FP32 example.

Run from this checkout with PYTHONPATH=. and one visible H100 PCIe.
A busy device defers collection. Each completed pass atomically replaces
the report. The uninstrumented timing command remains a separate process.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from codenib.lens import pipeline as pipe
from codenib.lens import system
from codenib.lens.cuda import METRICS as PAIR

ROOT = Path(__file__).resolve().parents[1] / "desktop/examples/transpose"
FIELDS = {
    "dram": "dram__bytes.sum",
    "l2": "lts__t_bytes.sum",
    "l1": "l1tex__t_bytes.sum",
    "ns": "gpu__time_duration.sum",
    **{
        op: f"smsp__sass_thread_inst_executed_op_{op}_pred_on.sum"
        for op in ("fadd", "fmul", "ffma")
    },
    "conflicts": PAIR["conflicts"],
    **{f"cycles_{r}": f"sm__cycles_active.{r}" for r in ("min", "avg", "max")},
    "waves": "launch__waves_per_multiprocessor",
    "registers": "launch__occupancy_limit_registers",
    "warps": "launch__occupancy_limit_warps",
    "shared": "launch__occupancy_limit_shared_mem",
    "blocks": "launch__occupancy_limit_blocks",
}
PROBES = ["dram", "l2", "l1", "fma"]


def check_idle():
    owners = subprocess.check_output(
        ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
        timeout=5,
        text=True,
    )
    if owners.strip():
        raise SystemExit("GPU busy. Retry when all compute processes have exited.")


def launch(cmd, timeout=60):
    check_idle()
    return subprocess.run(
        cmd, check=True, timeout=timeout, capture_output=True, text=True
    ).stdout


def prepare(directory):
    for filename, name in (("normalize", "timing"), ("instrument", "observe")):
        subprocess.run(
            [
                "nvcc",
                "-arch=sm_90",
                "-cubin",
                "-lineinfo",
                str(ROOT / "pipeline" / (filename + ".cu")),
                "-o",
                str(directory / (name + ".cubin")),
            ],
            check=True,
            timeout=25,
        )


def records(text, sides):
    rows = csv.DictReader(line for line in text.splitlines() if line.startswith('"'))
    launches = [r for r in rows if r.get("Kernel Name")]
    names = (
        sum(pipe.STAGES.values(), []) * len(sides)
        if sides
        else ["copy_probe"] * 3 + ["fma_probe"]
    )
    if [r["Kernel Name"] for r in launches] != names:
        raise ValueError("Missing profiler launches or unexpected order")

    def read():
        r = launches.pop(0)
        data = {}
        for key, metric in FIELDS.items():
            value = float(r[metric].replace(",", ""))
            data[key] = value if key in ("ns", "cycles_avg", "waves") else int(value)
        return system.Traffic(**data)

    if not sides:
        return {key: read() for key in PROBES}
    return {
        str(n): {k: [read() for _ in plan] for k, plan in pipe.STAGES.items()}
        for n in sides
    }


def timeline(path, sides):
    """One isolated profiler range, one stream, one chain per submission."""
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        names = dict(db.execute("SELECT id,value FROM StringIds"))
        kernels = list(
            db.execute(
                "SELECT start,end,shortName,streamId FROM "
                "CUPTI_ACTIVITY_KIND_KERNEL ORDER BY start"
            )
        )
        events = []
        for table in ("RUNTIME", "DRIVER"):
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name=?",
                ("CUPTI_ACTIVITY_KIND_" + table,),
            ).fetchone():
                continue
            for a, b, key, tid in db.execute(
                f"SELECT start,end,nameId,globalTid FROM CUPTI_ACTIVITY_KIND_{table}"
            ):
                if re.match(
                    r"^(?:cu|cuda)(?:GraphLaunch|Launch(?:Cooperative)?Kernel)",
                    names[key],
                ):
                    events.append((a, b, "GraphLaunch" in names[key], tid))
    # Runtime wrappers can enclose a driver call. Preserve only the outer call.
    cpu = []
    for e in sorted(events, key=lambda r: (r[0], -r[1])):
        if not cpu or e[0] >= cpu[-1][1]:
            cpu.append(e)
        elif e[1] > cpu[-1][1] or e[3] != cpu[-1][3]:
            raise ValueError("Unexpected concurrent launch calls")
    if len({r[3] for r in cpu}) != 1 or len({r[3] for r in kernels}) != 1:
        raise ValueError("Expected one host thread and one stream")
    result = {}
    for n in sides:
        result[str(n)] = {}
        for k, plan in pipe.STAGES.items():
            modes = {}
            for mode in ("eager", "graph"):
                if len(kernels) < len(plan) or len(cpu) < (
                    len(plan) if mode == "eager" else 1
                ):
                    raise ValueError("Incomplete trace")
                calls = [cpu.pop(0) for _ in range(len(plan) if mode == "eager" else 1)]
                work = [kernels.pop(0) for _ in plan]
                if [names[e[2]] for e in work] != plan or any(
                    e[2] != (mode == "graph") for e in calls
                ):
                    raise ValueError("Unexpected trace order")
                start = min(calls[0][0], work[0][0])
                modes[mode] = system.Timeline(
                    cpu=[[a - start, b - start] for a, b, *_ in calls],
                    gpu=[[a - start, b - start] for a, b, *_ in work],
                )
            result[str(n)][k] = modes
    if cpu or kernels:
        raise ValueError("Unaccounted trace events")
    return result


def source_samples(path):
    import ncu_report

    report = ncu_report.load_report(str(path))
    actions = []
    for index in range(report.num_ranges()):
        group = report.range_by_idx(index)
        actions.extend(group.action_by_idx(i) for i in range(group.num_actions()))
    if len(actions) != sum(map(len, pipe.STAGES.values())):
        raise ValueError("Missing source-counter launches")
    counts, unknown = {}, {}
    for k, names in pipe.STAGES.items():
        counts[k], unknown[k] = [], []
        for name in names:
            action = actions.pop(0)
            if not re.search(rf"\b{re.escape(name)}\b", action.name()):
                raise ValueError("Source-counter order changed")
            hits = Counter()
            missed = 0
            for label in action.metric_names():
                if (
                    not label.startswith("smsp__pcsamp_warps_issue_stalled_")
                    or "not_issued" in label
                    or label.endswith("_selected")
                ):
                    continue
                metric = action.metric_by_name(label)
                if not metric.has_correlation_ids():
                    continue
                addresses = metric.correlation_ids()
                for i in range(metric.num_instances()):
                    pos = action.source_info(addresses.as_uint64(i))
                    count = int(metric.as_uint64(i))
                    if (
                        pos
                        and Path(pos.file_name()).name == "normalize.cu"
                        and pos.line() > 0
                    ):
                        hits[str(pos.line())] += count
                    else:
                        missed += count
            counts[k].append(dict(hits))
            unknown[k].append(missed)
    if not sum(sum(group.values()) for stack in counts.values() for group in stack):
        raise ValueError("No mapped PC samples")
    return counts, unknown


def worker(kind, directory, sides):
    import cupy as cp
    import numpy as np

    device = cp.cuda.Device()
    props = cp.cuda.runtime.getDeviceProperties(device.id)
    if (
        props["name"].decode() != "NVIDIA H100 PCIe"
        or device.compute_capability != "90"
    ):
        raise ValueError("Expected H100 PCIe")
    funcs = pipe._load(cp, directory / "timing.cubin")
    obs = cp.RawModule(
        path=str(directory / "observe.cubin"), enable_cooperative_groups=True
    )
    sms = int(props["multiProcessorCount"])

    def limit(fn):
        return cp.cuda.driver.occupancyMaxActiveBlocksPerMultiprocessor(
            fn.kernel.ptr, 256, 0
        )

    resident = limit(funcs["persistent_rms"])
    if kind == "probes":
        kernels = cp.RawModule(path=str(directory / "observe.cubin"))
        copy = kernels.get_function("copy_probe")
        fma = kernels.get_function("fma_probe")
        x = cp.ones(2**26, dtype=cp.float32)
        y = cp.empty_like(x)

        def probes():
            for count, repeats in ((2**18, 1), (8192, 32), (sms * 4, 256)):
                copy((count,), (256,), (x, y, np.int32(repeats)))
            fma((sms * 8,), (256,), (x, y))

        probes()
        device.synchronize()
        cp.cuda.runtime.profilerStart()
        probes()
        device.synchronize()
        cp.cuda.runtime.profilerStop()
        return
    if kind == "stamps":
        fn = obs.get_function("observe")
        capacity = min(resident, limit(fn))
        out = {"resident": capacity, "sms": sms, "sizes": {}}
        for n in sides:
            blocks = min(n, capacity * sms)
            _, arrays = pipe._plans(cp, funcs, n, blocks)
            x, skip, _, a, b, y = arrays
            log = cp.empty((blocks, 13), dtype=cp.uint64)

            instrument = partial(
                fn, (blocks,), (256,), (x, skip, a, b, y, np.int32(n), log)
            )

            pipe._verify(cp, {"instrumented": [instrument]}, arrays)
            stamps = log.get().astype(np.int64)
            stamps[:, 1:7] -= stamps[:, 1].min()
            durations = stamps[:, 8::2] - stamps[:, 7::2]
            out["sizes"][str(n)] = np.column_stack((stamps[:, :7], durations)).tolist()
        (directory / "stamps.json").write_text(json.dumps(out))
        return
    stream = cp.cuda.Stream(non_blocking=True)
    jobs = []
    with stream:
        for n in sides:
            plans, arrays = pipe._plans(cp, funcs, n, min(n, resident * sms))
            pipe._verify(cp, plans, arrays)
            graphs = {}
            if kind == "timeline":
                for k, plan in plans.items():
                    stream.begin_capture()
                    for fn in plan:
                        fn()
                    graphs[k] = stream.end_capture()
                pipe._verify(
                    cp,
                    {k: [lambda g=g: g.launch(stream)] for k, g in graphs.items()},
                    arrays,
                )
            jobs.append((plans, graphs, arrays))
        stream.synchronize()
        cp.cuda.runtime.profilerStart()
        for plans, graphs, _ in jobs:
            for key, plan in plans.items():
                for fn in plan:
                    fn()
                if graphs:
                    stream.synchronize()
                    graphs[key].launch(stream)
                    stream.synchronize()
        stream.synchronize()
        cp.cuda.runtime.profilerStop()


def collect(kind, folder, sides, report):
    args = [
        sys.executable,
        str(Path(__file__).resolve()),
        kind,
        "--worker",
        str(folder),
        "--sizes",
        *map(str, sides),
    ]
    profile = ["ncu", "--profile-from-start", "off", "--kernel-name-base", "function"]
    captured = {}
    if kind == "stamps":
        launch(args)
        result = json.loads((folder / "stamps.json").read_bytes())
        report.sms = result["sms"]
        report.resident = result["resident"]
        report.instrument_sha256 = hashlib.sha256(
            (ROOT / "pipeline/instrument.cu").read_bytes()
        ).hexdigest()
        captured = result["sizes"]
    elif kind == "timeline":
        launch(
            [
                "nsys",
                "profile",
                "-t",
                "cuda",
                "--cuda-graph-trace=node",
                "--sample=none",
                "--cpuctxsw=none",
                "--capture-range=cudaProfilerApi",
                "--capture-range-end=stop",
                "--export=sqlite",
                "--force-overwrite=true",
                "-o",
                str(folder / "trace"),
                *args,
            ]
        )
        captured = timeline(folder / "trace.sqlite", sides)
    elif kind == "stalls":
        launch(
            [
                *profile,
                "--section",
                "SourceCounters",
                "--section",
                "WarpStateStats",
                "--import-source",
                "yes",
                "-f",
                "-o",
                str(folder / "lines"),
                *args,
            ]
        )
        hits, unmapped = source_samples(folder / "lines.ncu-rep")
        captured = {str(sides[0]): hits}
        report.sizes.setdefault(str(sides[0]), system.Capture()).unmapped = unmapped
    else:
        raw = launch(
            [
                *profile,
                "--csv",
                "--page",
                "raw",
                "--print-units",
                "base",
                "--metrics",
                ",".join(FIELDS.values()),
                *args,
            ]
        )
        if kind == "probes":
            report.probes = records(raw, [])
        else:
            captured = records(raw, sides)
    for key, value in captured.items():
        item = report.sizes.setdefault(key, system.Capture())
        setattr(item, "traces" if kind == "timeline" else kind, value)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if kind == "probes":
        report.origins[kind] = now
    else:
        for side in sides:
            report.origins[f"{kind}_{side}"] = now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "kind", choices=["compile", "stamps", "timeline", "probes", "traffic", "stalls"]
    )
    parser.add_argument(
        "--sizes", nargs="+", type=int, choices=pipe.SIDES, default=[512, 4096]
    )
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if len(set(args.sizes)) != len(args.sizes):
        parser.error("Each matrix side must be unique")
    if args.worker:
        signal.alarm(55)
        worker(args.kind, args.worker, args.sizes)
        return
    if args.kind == "stalls" and len(args.sizes) != 1:
        parser.error("Collect line counters for one size at a time")
    path = ROOT / "measurements/h100-system.json"
    current = system.layout(ROOT, "NVIDIA H100 PCIe", "sm_90")
    report = (
        system.System.model_validate_json(path.read_bytes())
        if path.exists()
        else current
    )
    if report.program != current.program:
        raise ValueError("Source changed. Archive the old report before measuring.")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        prepare(folder)
        text = subprocess.check_output(
            ["nvdisasm", "-gi", str(folder / "timing.cubin")], timeout=15, text=True
        )
        report.sync_sites = {str(n): [] for n in report.grid_sync}
        report.sass_lines = {}
        code = system.disassemble(text, report.sync_sites, report.sass_lines)
        if report.sass and report.sass != code:
            raise ValueError("Compiler output differs from this report")
        report.sass = code
        report.compiler = subprocess.check_output(
            ["nvcc", "--version"], text=True, timeout=5
        ).splitlines()[-1]
        if args.kind != "compile":
            collect(args.kind, folder, args.sizes, report)
    body = report.model_dump_json(by_alias=True, exclude_none=True) + "\n"
    system.System.model_validate_json(body)
    if len(body.encode()) > 2_000_000:
        raise ValueError("Split the capture before exceeding the reader limit")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(body.encode())
        os.fchmod(handle.fileno(), 0o644)
    os.replace(handle.name, path)
    print(path)


if __name__ == "__main__":
    main()
