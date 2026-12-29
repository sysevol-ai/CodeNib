# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Measure residual addition, row RMSNorm, transpose and a second RMSNorm.

Run with python -m codenib.lens.pipeline --root desktop/examples/transpose --profile.
All four schedules use the same source, arrays, stream and numerical contract.
CUDA imports stay local so a saved report can be read without a GPU.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Self
from uuid import uuid4

from pydantic import Field, model_validator

from .cuda import _publish
from .pair import Record, Samples, Source, comparison
from .sweep import CannotRun

SCHEMA = "codenib.pipeline/1"
FILE = "pipeline/normalize.cu"
SIDES = (
    128,
    256,
    384,
    512,
    768,
    1024,
    1280,
    1536,
    1792,
    2048,
    2304,
    2560,
    3072,
    3584,
    4096,
)
STAGES = {
    "split": ["residual", "rms", "transpose_stage", "rms"],
    "fused": ["residual_rms", "transpose_stage", "rms"],
    "matched": ["residual_rms", "transpose_stage", "rms"],
    "persistent": ["persistent_rms"],
}
METRICS = {
    "read": "dram__bytes_read.sum",
    "write": "dram__bytes_write.sum",
    "active": "sm__warps_active.avg.pct_of_peak_sustained_active",
    "sm": "sm__throughput.avg.pct_of_peak_sustained_elapsed",
}
TOLERANCE = 2e-5


class Counts(Record):
    read: int = Field(ge=0)
    write: int = Field(ge=0)
    active: float = Field(ge=0)
    sm: float = Field(ge=0)


class Resources(Record):
    registers: int
    shared: int
    local: int


class Trial(Record):
    side: int
    blocks: int = Field(gt=0)
    repeats: int = Field(gt=0)
    error: float = Field(ge=0, le=TOLERANCE)
    graph: dict[str, Samples]
    eager: dict[str, Samples]


class Pipeline(Record):
    format: Literal["codenib.pipeline/1"] = Field(alias="schema")
    chip: str
    measured: str
    environment: dict[str, str]
    program: Source
    sms: int = Field(gt=0)
    resident: int = Field(gt=0)
    runs: int = Field(ge=5, le=31)
    resources: dict[str, Resources]
    trials: list[Trial]
    counters: dict[str, list[Counts]] = Field(default_factory=dict)
    profile_error: str = ""

    @model_validator(mode="after")
    def contract(self) -> Self:
        if self.program.file != FILE:
            raise ValueError("Unexpected pipeline program")
        if [t.side for t in self.trials] != list(SIDES):
            raise ValueError("Missing problem sizes")
        if set(self.resources) != set(sum(STAGES.values(), [])):
            raise ValueError("Missing compiled stages")
        if self.counters and (
            self.counters.keys() != STAGES.keys()
            or any(len(self.counters[k]) != len(v) for k, v in STAGES.items())
        ):
            raise ValueError("Incomplete profiler replay")
        for trial in self.trials:
            if trial.blocks != min(self.resident * self.sms, trial.side):
                raise ValueError("Unexpected persistent grid")
            for mode in (trial.graph, trial.eager):
                if mode.keys() != STAGES.keys() or any(
                    len(xs) != self.runs for xs in mode.values()
                ):
                    raise ValueError("Unmatched samples")
        return self

    def result(self):
        data = self.model_dump(by_alias=True)
        for trial in data["trials"]:
            trial["against"] = {
                key: {
                    mode: comparison(trial[mode][key], trial[mode]["persistent"])
                    for mode in ("graph", "eager")
                }
                for key in STAGES
                if key != "persistent"
            }
        return {**data, "stages": STAGES}


def _plans(cp, modules, n: int, blocks: int):
    import numpy as np

    rng = cp.random.RandomState(1287)
    x, skip = [rng.random_sample((n, n), dtype=cp.float32) * 2 - 1 for _ in range(2)]
    tmp, a, b, out = [cp.empty_like(x) for _ in range(4)]
    width = np.int32(n)

    def call(kernel, grid, *args):
        fn = modules[kernel]
        packed = (*args, width)
        return lambda: fn((grid,), (256,), packed)

    split = [call("residual", n * n // 256, x, skip, tmp), call("rms", n, tmp, a)]

    def last(grid, tiles):
        return [call("transpose_stage", tiles, a, b), call("rms", grid, b, out)]

    plans = {
        "split": split + last(n, (n // 32) ** 2),
        "fused": [call("residual_rms", n, x, skip, a)] + last(n, (n // 32) ** 2),
        "matched": [call("residual_rms", blocks, x, skip, a)] + last(blocks, blocks),
        "persistent": [call("persistent_rms", blocks, x, skip, a, b, out)],
    }
    return plans, (x, skip, tmp, a, b, out)


def _verify(cp, plans, arrays):
    """Check every element against an independent float64 array expression."""
    x, skip, *outputs = arrays

    def norm(v):
        return v / cp.sqrt(cp.mean(v * v, axis=1, keepdims=True) + 1e-5)

    reference = norm(norm(x.astype(cp.float64) + skip).T)
    worst = 0.0
    for key, plan in plans.items():
        for dst in outputs:
            dst.fill(cp.nan)
        for fn in plan:
            fn()
        error = float(cp.max(cp.abs(outputs[-1] - reference)))
        if not 0 <= error <= TOLERANCE:
            raise CannotRun(f"{key} failed at {x.shape}: max absolute error {error}")
        worst = max(worst, error)
    return worst


def _sample(cp, plans, repeats, runs, graph_mode):
    """Time the whole chain, never the sum of separately profiled stages."""
    stream = cp.cuda.Stream(non_blocking=True)
    cp.cuda.Device().synchronize()
    records = {k: [] for k in plans}
    with stream:
        start, end = cp.cuda.Event(), cp.cuda.Event()
        graphs = {}
        for key, plan in plans.items():
            if graph_mode:
                stream.begin_capture()
                for fn in plan:
                    fn()
                graphs[key] = stream.end_capture()

        def batch(key):
            if graph_mode:
                for _ in range(repeats):
                    graphs[key].launch(stream)
            else:
                for _ in range(repeats):
                    for fn in plans[key]:
                        fn()

        for key in plans:
            batch(key)
        stream.synchronize()
        order = list(plans)
        for _ in range(runs):
            for key in order:
                start.record(stream)
                batch(key)
                end.record(stream)
                end.synchronize()
                records[key].append(
                    round(cp.cuda.get_elapsed_time(start, end) * 1000 / repeats, 6)
                )
            order = order[1:] + order[:1]
    return records


def _load(cp, binary):
    ordinary = cp.RawModule(path=str(binary))
    coop = cp.RawModule(path=str(binary), enable_cooperative_groups=True)
    return {
        name: (coop if name == "persistent_rms" else ordinary).get_function(name)
        for name in sorted(set(sum(STAGES.values(), [])))
    }


def _replay(binary, blocks):
    import cupy as cp

    plans, arrays = _plans(cp, _load(cp, binary), SIDES[-1], blocks)
    _verify(cp, plans, arrays)
    cp.cuda.runtime.profilerStart()
    for plan in plans.values():
        for fn in plan:
            fn()
    cp.cuda.Device().synchronize()
    cp.cuda.runtime.profilerStop()


def _counts(binary: Path, blocks: int):
    result = subprocess.run(
        [
            "ncu",
            "--csv",
            "--page",
            "raw",
            "--print-units",
            "base",
            "--profile-from-start",
            "off",
            "--metrics",
            ",".join(METRICS.values()),
            sys.executable,
            "-c",
            "from codenib.lens.pipeline import _replay; import sys; "
            "_replay(sys.argv[1],int(sys.argv[2]))",
            str(binary),
            str(blocks),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=150,
    )
    rows = csv.DictReader(
        line for line in result.stdout.splitlines() if line.startswith('"')
    )
    launches = [row for row in rows if row.get("Kernel Name")]
    if [row["Kernel Name"] for row in launches] != sum(STAGES.values(), []):
        raise CannotRun("Profiler launches do not match the schedules")
    counters = {}
    for key, stages in STAGES.items():
        counters[key] = []
        for _ in stages:
            row = launches.pop(0)
            counters[key].append(
                Counts(
                    **{
                        k: (int(row[m]) if k in ("read", "write") else float(row[m]))
                        for k, m in METRICS.items()
                    }
                )
            )
    return counters


def run(root: Path, runs: int, profile: bool):
    import cupy as cp

    device = cp.cuda.Device()
    props = cp.cuda.runtime.getDeviceProperties(device.id)
    sms = props["multiProcessorCount"]
    if not props["cooperativeLaunch"]:
        raise CannotRun("Cooperative launch is unavailable on this GPU")
    path = (root / FILE).resolve()
    if (
        not path.is_relative_to(root.resolve())
        or not path.is_file()
        or path.stat().st_size > 1024 * 1024
    ):
        raise CannotRun(f"Expected {FILE} inside the trusted project")
    program = path.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        unit = Path(tmp) / "normalize.cu"
        unit.write_bytes(program)
        binary = unit.with_suffix(".cubin")
        subprocess.run(
            [
                "nvcc",
                f"-arch=sm_{device.compute_capability}",
                "-lineinfo",
                "-cubin",
                str(unit),
                "-o",
                str(binary),
            ],
            check=True,
            timeout=60,
        )
        funcs = _load(cp, binary)
        resident = cp.cuda.driver.occupancyMaxActiveBlocksPerMultiprocessor(
            funcs["persistent_rms"].kernel.ptr, 256, 0
        )
        if resident < 1:
            raise CannotRun("No resident block fits")
        resources = {
            k: Resources(
                registers=fn.attributes["num_regs"],
                shared=fn.attributes["shared_size_bytes"],
                local=fn.attributes["local_size_bytes"],
            )
            for k, fn in funcs.items()
        }
        trials = []
        for n in SIDES:
            blocks = min(sms * resident, n)
            plans, arrays = _plans(cp, funcs, n, blocks)
            error = _verify(cp, plans, arrays)
            repeats = max(4, min(64, 2**26 // (n * n)))
            graph = _sample(cp, plans, repeats, runs, True)
            eager = _sample(cp, plans, repeats, runs, False)
            trials.append(
                Trial(
                    side=n,
                    blocks=blocks,
                    repeats=repeats,
                    error=error,
                    graph=graph,
                    eager=eager,
                )
            )
            print(n, comparison(graph["fused"], graph["persistent"]), flush=True)
        counters = {}
        issue = ""
        if profile:
            try:
                counters = _counts(binary, trials[-1].blocks)
            except (
                CannotRun,
                subprocess.SubprocessError,
                OSError,
                ValueError,
                KeyError,
            ) as exc:
                issue = f"Nsight Compute unavailable ({type(exc).__name__})"
                print(issue, file=sys.stderr)
        pipeline = Pipeline(
            schema=SCHEMA,
            chip=props["name"].decode(),
            measured=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            environment={
                "os": platform.platform(),
                "arch": "sm_" + device.compute_capability,
                "driver": str(cp.cuda.runtime.driverGetVersion()),
                "cupy": cp.__version__,
                "nvcc": subprocess.check_output(
                    ["nvcc", "--version"], text=True
                ).splitlines()[-1],
            },
            program=Source(file=FILE, sha256=hashlib.sha256(program).hexdigest()),
            sms=sms,
            resident=resident,
            runs=runs,
            trials=trials,
            resources=resources,
            counters=counters,
            profile_error=issue,
        )
        folder = root / "measurements"
        if folder.is_symlink():
            raise CannotRun("Use a local measurements folder")
        folder.mkdir(exist_ok=True)
        path = folder / f"pipeline-{uuid4().hex}.json"
        _publish(pipeline, path)
        return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--runs", type=int, choices=range(5, 32), default=12)
    args = parser.parse_args()
    try:
        print(run(args.root, args.runs, args.profile).relative_to(args.root))
    except (
        OSError,
        ImportError,
        CannotRun,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
