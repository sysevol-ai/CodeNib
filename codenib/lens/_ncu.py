# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Isolate the native Nsight Compute reader from the host Python ABI.

Only the standard library is needed in the worker. Kernel durations are
intentionally outside the allowlist. Replay and clock policy affect them.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

LIBRARY = "/opt/nvidia/nsight-compute/2025.2.0/extras/python"
ATTRIBUTES = {
    "display_name": "name",
    "multiprocessor_count": "sms",
    "l2_cache_size": "l2",
    "max_registers_per_multiprocessor": "regs",
    "max_shared_memory_per_multiprocessor": "smem",
    "max_threads_per_multiprocessor": "threads",
    "max_blocks_per_multiprocessor": "blocks",
    "max_warps_per_multiprocessor": "warps",
    "warp_size": "warp",
}
COUNTERS = {
    "dram__bytes.sum": "dram_bytes",
    "lts__t_bytes.sum": "l2_bytes",
    "l1tex__t_bytes.sum": "l1_bytes",
    "sm__warps_active.avg.pct_of_peak_sustained_active": "occupancy",
    "sm__throughput.avg.pct_of_peak_sustained_elapsed": "sm",
    "gpu__compute_memory_throughput.avg.pct_of_peak_sustained_elapsed": "memory",
    "dram__throughput.avg.pct_of_peak_sustained_elapsed": "dram",
    "lts__throughput.avg.pct_of_peak_sustained_elapsed": "l2",
    "l1tex__data_bank_conflicts_pipe_lsu_mem_shared_op_ld.sum": "conflicts",
}


def read_action(action) -> dict:
    metrics = {}
    for name in action.metric_names():
        if name not in COUNTERS and not name.startswith(
            ("device__attribute_", "launch__")
        ):
            continue
        metric = action.metric_by_name(name)
        if metric is None:
            continue
        value = metric.value()
        if value is None or isinstance(value, float) and not math.isfinite(value):
            continue
        metrics[name] = value
    kind = getattr(action, "NameBase_DEMANGLED", None)
    mangled = getattr(action, "NameBase_MANGLED", None)
    return {
        "mangled": action.name(mangled) if mangled is not None else None,
        "name": action.name(kind) if kind is not None else action.name(),
        "metrics": metrics,
    }


def _load(path):
    sys.path.insert(0, os.environ.get("NCU_PYTHON_PATH", LIBRARY))
    import ncu_report

    ctx = ncu_report.load_report(str(path))
    for i in range(ctx.num_ranges()):
        region = ctx.range_by_idx(i)
        for j in range(region.num_actions()):
            action = region.action_by_idx(j)
            if action.workload_type() == action.WorkloadType_KERNEL:
                yield dict(read_action(action), range=i, action=j)


def read_ncu(path: Path, *, timeout=60) -> list[dict]:
    path = path.resolve(strict=True)
    if path.suffix != ".ncu-rep":
        raise ValueError(f"Expected .ncu-rep, got {path.name}")
    system = "/usr/bin/python3"
    python = os.environ.get(
        "NCU_PYTHON", system if Path(system).exists() else sys.executable
    )
    result = subprocess.run(
        [python, "-IB", __file__, str(path)],
        text=True,
        capture_output=True,
        env=dict(os.environ, CUDA_VISIBLE_DEVICES=""),
        timeout=timeout,
    )
    if result.returncode:
        raise ValueError(f"ncu_report failed for {path}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def attributes(actions):
    chip = {}
    for action in actions:
        for attr, key in ATTRIBUTES.items():
            v = action["metrics"].get("device__attribute_" + attr)
            if v is None:
                continue
            if key in chip and chip[key] != v:
                raise ValueError(f"Conflicting ncu device attribute {attr}")
            chip[key] = v
    return chip


def _geometry(kernel):
    fields = {
        "launch__grid_size": math.prod(kernel["grid"]),
        "launch__block_size": math.prod(kernel["block"]),
        "launch__registers_per_thread": kernel["registersPerThread"],
        "launch__shared_mem_per_block_static": kernel["staticSharedMemory"],
        "launch__shared_mem_per_block_dynamic": kernel["dynamicSharedMemory"],
    }
    for dim in ("grid", "block"):
        for axis, size in zip("xyz", kernel[dim], strict=True):
            fields[f"launch__{dim}_dim_{axis}"] = size
    return tuple(fields.items())


def profiles(chip, kernels, actions):
    """Link by name and compatible geometry. Ambiguous actions stay unlinked.

    Repeated launches share a profile key, so N repeats in both reports
    do not require N squared action links in the measurement.
    """
    groups = defaultdict(dict)
    representatives = []
    for kernel in kernels:
        variants = groups[kernel.get("mangled") or kernel["name"]]
        geometry = _geometry(kernel)
        if geometry not in variants:
            variants[geometry] = len(representatives)
            representatives.append(kernel)
    matches = defaultdict(list)
    for action in actions:
        metrics = action["metrics"]
        compatible = [
            key
            for geometry, key in groups[action.get("mangled") or action["name"]].items()
            if all(k not in metrics or metrics[k] == v for k, v in geometry)
        ]
        if len(compatible) == 1:
            key = compatible[0]
            action["profile"] = key
            matches[key].append(action)
    limits = [occupancy(chip, k, matches[i]) for i, k in enumerate(representatives)]
    for kernel in kernels:
        key = groups[kernel.get("mangled") or kernel["name"]][_geometry(kernel)]
        if matches[key]:
            kernel["profile"] = key
        if limits[key]:
            kernel["occupancy"] = limits[key]


def occupancy(chip, kernel, actions):
    prefix = "launch__occupancy_limit_"
    observed = [
        {k[len(prefix) :]: v for k, v in a["metrics"].items() if k.startswith(prefix)}
        for a in actions
    ]
    limits = [row for row in observed if row]
    if limits:
        if any(row != limits[0] for row in limits):
            return {"source": "ncu", "status": "conflicting occupancy limits"}
        values = limits[0]
        if not {"blocks", "registers", "warps", "shared_mem"} <= values.keys():
            return {
                "source": "ncu",
                "limits": values,
                "status": "incomplete occupancy limits",
            }
        source = "ncu"
    elif actions:
        return None
    else:
        required = (
            "blocks",
            "threads",
            "warps",
            "warp",
            "reg_unit",
            "regs",
            "smem",
            "reserved",
        )
        if not all(k in chip for k in required):
            return None
        threads = math.prod(kernel["block"])
        warps = math.ceil(threads / chip["warp"])
        reg = kernel["registersPerThread"] * chip["warp"]
        alloc = math.ceil(reg / chip["reg_unit"]) * chip["reg_unit"] * warps
        shared = (
            kernel["staticSharedMemory"]
            + kernel["dynamicSharedMemory"]
            + chip["reserved"]
        )
        values = {
            "blocks": chip["blocks"],
            "threads": chip["threads"] // threads,
            "warps": chip["warps"] // warps,
        }
        if alloc:
            values["registers"] = chip["regs"] // alloc
        if shared:
            values["shared_mem"] = chip["smem"] // shared
        source = "model"
    per = min(values.values())
    return dict(
        source=source,
        limits=values,
        blocks_per_sm=per,
        limiting=[k for k, v in values.items() if v == per],
    )


if __name__ == "__main__":
    print(json.dumps(list(_load(sys.argv[1])), allow_nan=False))
