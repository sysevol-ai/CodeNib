# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""System ADE interchange. Readers never import a GPU library.

Launch plans describe the work submitted by the runner. Logical byte counts
and working sets are source-level models, never profiler traffic. The legacy
readers use exactly the same plan builders as the corresponding runners.
"""
from __future__ import annotations

from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from .pair import Kernel, Pair
    from .pipeline import Pipeline

SCHEMA = "codenib.system-experiment/1"
Count = Annotated[int, Field(ge=0)]
Vector = Annotated[list[Count], Field(min_length=1, max_length=64)]


class Stage(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_max_length=400)
    name: str
    work: Vector
    unit: str


class Launch(BaseModel):
    model_config = Stage.model_config
    kernel: str
    regs: Count
    smem: Count
    threads: int = Field(gt=0)
    grid: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=64)
    cooperative: bool
    stages: list[Stage] = Field(min_length=1, max_length=64)


class Variant(BaseModel):
    model_config = Stage.model_config
    label: str
    launches: list[Launch] = Field(min_length=1, max_length=64)
    bytes: Vector
    footprint: Vector
    sass: str | None = None
    barrier: str | None = None


def check_plan(plan: dict[str, Variant], names: set[str], sizes: int):
    if set(plan) != names:
        raise ValueError("Launch plan variants do not match timings")
    for variant in plan.values():
        columns = [variant.bytes, variant.footprint]
        for launch in variant.launches:
            columns.append(launch.grid)
            columns.extend(stage.work for stage in launch.stages)
        if any(len(col) != sizes for col in columns):
            raise ValueError("Launch plan does not match sweep")


def matrix_grid(n: int) -> int:
    return (n + 31) // 32


def matrix_plan(kernel: Kernel, files: dict[str, str], sides: list[int]):
    grid = [matrix_grid(n) ** 2 for n in sides]
    traffic = [8 * n**2 for n in sides]
    plan = {}
    for key, path in files.items():
        image = getattr(kernel, key)
        plan[key] = Variant(
            label=Path(path).name,
            sass=image.sass,
            bytes=traffic,
            footprint=traffic,
            launches=[
                Launch(
                    kernel=kernel.name,
                    regs=image.registers,
                    smem=image.shared,
                    threads=256,
                    grid=grid,
                    cooperative=False,
                    stages=[Stage(name=kernel.name, work=grid, unit="tiles")],
                )
            ],
        )
    return plan


def _chip(name: str) -> dict:
    # PCIe SKU only. Never project this capacity onto another device.
    if name != "NVIDIA H100 PCIe":
        return {"name": name}
    return dict(
        name=name,
        source="rated · H100 PCIe and SM 9.0 occupancy limits",
        sms=114,
        l2=50_000_000,
        dram=2_000_000_000_000,
        warps=64,
        threads=2048,
        blocks=32,
        regs=65536,
        smem=233472,
        warp=32,
        reg_unit=256,
        reserved=1024,
    )


def _summary(xs: list[float]):
    return [median(xs), min(xs), max(xs)]


def _variants(plan):
    return {k: v.model_dump(exclude_none=True) for k, v in plan.items()}


def _common(run: Pipeline | Pair):
    notes = []
    if not run.complete:
        notes.append("Incomplete measurement")
    if run.profile_error:
        notes.append(run.profile_error)
    return dict(
        schema=SCHEMA,
        arch=run.environment.get("arch"),
        measured=run.measured,
        runs=run.runs,
        chip=_chip(run.chip),
        complete=run.complete,
        notes=notes,
        margin=0.03,
    )


def from_pair(run: Pair) -> dict:
    files = {"base": run.base.file, "candidate": run.candidate.file}
    targets = []
    for kernel in run.kernels:
        plan = kernel.variants or matrix_plan(kernel, files, run.sides)
        samples = {k: [_summary(getattr(p, k)) for p in kernel.points] for k in plan}
        mode = dict(
            label="Events",
            samples=samples,
            reference=[_summary(p.copy_us) for p in kernel.points],
        )
        target = dict(
            name=kernel.name,
            variants=_variants(plan),
            modes={"events": mode},
            links=[link.model_dump() for link in kernel.links],
            failed=kernel.failed,
            recorded=kernel.variants is not None,
        )
        if kernel.base.counters and kernel.candidate.counters:
            target["counters"] = dict(
                at=run.sides[-1],
                values={k: getattr(kernel, k).counters.model_dump() for k in plan},
            )
        targets.append(target)
    data = _common(run)
    if run.skipped:
        data["notes"].append("Skipped " + ", ".join(run.skipped))
    return dict(
        **data,
        file=run.candidate.file,
        files=files,
        sweep=run.sides,
        base="base",
        candidate="candidate",
        chain=list(files),
        reference_label="Copy kernel",
        reference_bytes=[8 * n * n for n in run.sides],
        targets=targets,
    )


def from_pipeline(run: Pipeline) -> dict:
    from .pipeline import STAGES, launch_plan

    plan = run.variants or launch_plan(run.trials, run.resources)
    modes = {
        mode: dict(
            label=mode.capitalize(),
            samples={
                k: [_summary(getattr(t, mode)[k]) for t in run.trials] for k in plan
            },
        )
        for mode in ("graph", "eager")
    }
    data = _common(run)
    if any(t.graph_error is None for t in run.trials):
        data["notes"].append("Graph outputs not checked against FP64")
    if run.counters:
        values = {}
        for key, rows in run.counters.items():
            values[key] = dict(
                dram_bytes=sum(r.read + r.write for r in rows),
                warps=[min(r.active for r in rows), max(r.active for r in rows)],
                sm=[min(r.sm for r in rows), max(r.sm for r in rows)],
            )
        data["counters"] = dict(at=run.trials[-1].side, values=values)
    data["chip"]["sms"] = run.sms
    return dict(
        **data,
        file=run.program.file,
        digest=run.program.sha256,
        sweep=[t.side for t in run.trials],
        variants=_variants(plan),
        recorded=run.variants is not None,
        base="fused",
        candidate="persistent",
        chain=list(STAGES),
        modes=modes,
        failed=run.failed,
        error=max(max(t.error, t.graph_error or 0) for t in run.trials),
    )
