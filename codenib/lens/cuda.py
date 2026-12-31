# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Compare two trusted CUDA translation units on the current GPU.

Run from a project root with python -m codenib.lens.cuda base.cu edit.cu.
Each entry transposes or otherwise transforms a float matrix into a fully
written matrix of the same length. A block of (32,8) covers a 32x32 tile.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .experiment import matrix_grid, matrix_plan
from .pair import SCHEMA, Counters, Image, Kernel, Pair, Point, Record, Source
from .sweep import CannotRun

SIDES = [
    512,
    768,
    1024,
    1280,
    1536,
    1792,
    2048,
    2304,
    2560,
    2816,
    3072,
    3584,
    4096,
    5120,
    6144,
    7168,
    8192,
]
METRICS = {
    "dram": "dram__throughput.avg.pct_of_peak_sustained_elapsed",
    "l2": "lts__throughput.avg.pct_of_peak_sustained_elapsed",
    "sm": "sm__throughput.avg.pct_of_peak_sustained_elapsed",
    "occupancy": "sm__warps_active.avg.pct_of_peak_sustained_active",
    "conflicts": "l1tex__data_bank_conflicts_pipe_lsu_mem_shared_op_ld.sum",
}


def device_status() -> dict:
    """Check the shared host without creating a CUDA context or exposing PIDs."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
            timeout=5,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        owners = {int(pid) for pid in out.splitlines() if pid.strip()}
    except (subprocess.SubprocessError, OSError, ValueError):
        return {}
    return {
        "foreign": len(owners - {os.getpid()}),
        "observed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def require_idle():
    status = device_status()
    if not status:
        raise CannotRun("Could not check GPU occupancy.")
    if status["foreign"]:
        raise CannotRun("GPU busy. Wait for other compute processes to exit.")


def _launch(fn, src, dst, width, height):
    import numpy as np

    fn(
        (matrix_grid(width), matrix_grid(height)),
        (32, 8),
        (src, dst, np.int32(width), np.int32(height)),
    )


def _profile_launch(binary: str, name: str, side: int):
    import cupy as cp

    fn = cp.RawModule(path=binary).get_function(name)
    src = cp.random.RandomState(1287).random_sample(side**2, dtype=cp.float32) * 2 - 1
    dst = cp.empty_like(src)
    _launch(fn, src, dst, side, side)
    cp.cuda.Device().synchronize()


def profile(binary: Path, name: str, side: int) -> Counters:
    """Profile one separate launch so profiler replay cannot affect event times."""
    require_idle()
    done = subprocess.run(
        [
            "ncu",
            "--csv",
            "--page",
            "raw",
            "--print-units",
            "base",
            "--metrics",
            ",".join(METRICS.values()),
            "-k",
            name,
            "-c",
            "1",
            sys.executable,
            "-c",
            "from codenib.lens.cuda import _profile_launch; import sys; "
            "_profile_launch(sys.argv[1],sys.argv[2],int(sys.argv[3]))",
            str(binary),
            name,
            str(side),
        ],
        capture_output=True,
        text=True,
        timeout=90,
        check=True,
    )
    rows = csv.DictReader(
        row for row in done.stdout.splitlines() if row.startswith('"')
    )
    for row in rows:
        if row.get("Kernel Name") == name:
            values = {
                k: (int(row[v]) if k == "conflicts" else float(row[v]))
                for k, v in METRICS.items()
            }
            return Counters(**values)
    raise CannotRun(f"No profiler row for {name}")


def _check(cp, functions, width, height):
    rng = cp.random.RandomState(1287)
    original = rng.random_sample(width * height, dtype=cp.float32) * 2 - 1
    src = original.copy()
    outputs = []
    for fn in functions:
        dst = cp.full_like(src, cp.nan)
        _launch(fn, src, dst, width, height)
        if not bool(cp.isfinite(dst).all()) or not bool(cp.array_equal(original, src)):
            raise ValueError(
                f"{width}×{height} has unwritten or nonfinite output, or changed input"
            )
        outputs.append(dst)
    if not bool(cp.array_equal(*outputs)):
        raise ValueError(f"{width}×{height} differs from the baseline")
    return src, outputs[-1]


def measure(cp, functions, copy, side: int, runs: int) -> Point:
    """Alternate A/B order, same buffers, same batch length and same stream."""
    src, dst = _check(cp, functions, side, side)
    repeats = min(256, max(8, 2**27 // (side * side)))
    graphs = []
    stream = cp.cuda.Stream(non_blocking=True)
    cp.cuda.Device().synchronize()
    with stream:
        for fn in (*functions, copy):
            _launch(fn, src, dst, side, side)
            stream.begin_capture()
            for _ in range(repeats):
                _launch(fn, src, dst, side, side)
            graph = stream.end_capture()
            graph.launch(stream)
            graphs.append(graph)
        start, end = cp.cuda.Event(), cp.cuda.Event()
        times = [[], [], []]
        for n in range(runs):
            for i in (0, 1, 2) if n % 2 == 0 else (1, 0, 2):
                start.record(stream)
                graphs[i].launch(stream)
                end.record(stream)
                end.synchronize()
                times[i].append(
                    round(cp.cuda.get_elapsed_time(start, end) * 1000 / repeats, 6)
                )
    return Point(
        side=side, repeats=repeats, base=times[0], candidate=times[1], copy_us=times[2]
    )


def _snapshot(root: Path, file: Path) -> tuple[Source, bytes]:
    file = root / file
    if file.suffix != ".cu" or not file.is_file() or file.stat().st_size > 1024 * 1024:
        raise CannotRun(f"Expected a CUDA file of at most 1 MiB: {file}")
    relative = file.resolve().relative_to(root.resolve())
    content = file.read_bytes()
    if any(line.lstrip().startswith(b"#") for line in content.splitlines()):
        raise CannotRun("Use self-contained kernels without preprocessor directives")
    return (
        Source(file=relative.as_posix(), sha256=hashlib.sha256(content).hexdigest()),
        content,
    )


def _publish(pair: Record, path: Path):
    # One unique filename per invocation. Readers see a whole prefix or the
    # completed pair at replace(). A stopped writer leaves an incomplete run.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(pair.model_dump_json(by_alias=True, indent=2).encode() + b"\n")
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def run(
    base: Path, candidate: Path, runs: int, sides: list[int], counters: bool, root: Path
) -> tuple[Pair, Path]:
    require_idle()
    try:
        import cupy as cp
    except ImportError as exc:
        raise CannotRun("Install CuPy for this CUDA toolkit to run GPU pairs") from exc
    from .impact import affected, compile_unit

    if not shutil.which("nvcc") or not shutil.which("nvdisasm"):
        raise CannotRun("Put nvcc and nvdisasm on PATH")
    a, src_a = _snapshot(root, base)
    b, src_b = _snapshot(root, candidate)
    device = cp.cuda.Device()
    props = cp.cuda.runtime.getDeviceProperties(device.id)
    folder = root / "measurements"
    if folder.is_symlink():
        raise CannotRun("Use a measurements directory inside the project")
    folder.mkdir(exist_ok=True)
    path = folder / f"cuda-{uuid4().hex}.json"
    with tempfile.TemporaryDirectory() as tmp:
        builds = [
            compile_unit(src, Path(tmp) / label, device.compute_capability)
            for label, src in (("a", src_a), ("b", src_b))
        ]
        plan = affected(*builds)
        modules = [cp.RawModule(path=str(build.binary)) for build in builds]
        kernels = []
        for name, links in plan.items():
            images = []
            for mod, build in zip(modules, builds, strict=True):
                attrs = mod.get_function(name).attributes
                images.append(
                    Image(
                        sass=build.sass[name],
                        registers=attrs["num_regs"],
                        shared=attrs["shared_size_bytes"],
                    )
                )
            kernels.append(
                Kernel(name=name, links=links, base=images[0], candidate=images[1])
            )
        for kernel in kernels:
            kernel.variants = matrix_plan(
                kernel, {"base": a.file, "candidate": b.file}, sides
            )
        pair = Pair(
            schema=SCHEMA,
            measured=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            chip=props["name"].decode(),
            base=a,
            candidate=b,
            runs=runs,
            sides=sides,
            environment={
                "os": platform.platform(),
                "arch": f"sm_{device.compute_capability}",
                "driver": str(cp.cuda.runtime.driverGetVersion()),
                "runtime": str(cp.cuda.runtime.runtimeGetVersion()),
                "cupy": cp.__version__,
                "nvcc": subprocess.check_output(
                    ["nvcc", "--version"], text=True, timeout=10
                ).splitlines()[-1],
            },
            kernels=kernels,
            skipped=sorted(builds[0].sass.keys() - plan.keys()),
        )
        _publish(pair, path)
        copy = cp.RawKernel(
            'extern "C" __global__ void copy_matrix(const float *src,float *dst,int w,int h) {'
            "int x=blockIdx.x*32+threadIdx.x;"
            "for(int y=blockIdx.y*32+threadIdx.y;y<(blockIdx.y+1)*32;y+=8)"
            "if(x<w && y<h) dst[y*w+x]=src[y*w+x];}",
            "copy_matrix",
        )
        for kernel in kernels:
            functions = [mod.get_function(kernel.name) for mod in modules]
            try:
                _check(cp, functions, 67, 41)
                for side in sides:
                    point = measure(cp, functions, copy, side, runs)
                    kernel.points.append(point)
                    print(kernel.name, side, point.result()["verdict"], flush=True)
                    _publish(pair, path)
            except ValueError as exc:
                kernel.failed = str(exc)[:400]
                _publish(pair, path)
        if counters:
            try:
                for kernel in kernels:
                    if not kernel.failed:
                        for img, build in zip(
                            (kernel.base, kernel.candidate), builds, strict=True
                        ):
                            img.counters = profile(build.binary, kernel.name, sides[-1])
                        _publish(pair, path)
            except (
                CannotRun,
                KeyError,
                ValueError,
                OSError,
                subprocess.SubprocessError,
            ) as exc:
                pair.profile_error = (
                    f"Nsight Compute unavailable ({type(exc).__name__})"
                )
        pair.complete = True
        _publish(pair, path)
        return pair, path.relative_to(root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="Trusted project directory"
    )
    parser.add_argument("--runs", type=int, default=9, choices=range(5, 32))
    parser.add_argument(
        "--profile", action="store_true", help="Also profile the largest size with ncu"
    )
    parser.add_argument("--largest", type=int, default=8192, choices=SIDES[2:])
    args = parser.parse_args()
    try:
        pair, path = run(
            args.base,
            args.candidate,
            args.runs,
            [s for s in SIDES if s <= args.largest],
            args.profile,
            args.root,
        )
    except (
        CannotRun,
        RuntimeError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        error = (
            exc.stderr if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        )
        print(str(error)[:600], file=sys.stderr)
        return 2
    result = pair.result()
    print(
        json.dumps(
            {
                "file": str(path),
                "verdict": result["verdict"],
                "skipped": pair.skipped,
                "kernels": [
                    {k: r[k] for k in ("name", "verdict", "wins", "losses", "failed")}
                    for r in result["kernels"]
                ],
            }
        )
    )
    return 1 if result["verdict"] in ("rejected", "regression") else 0


if __name__ == "__main__":
    sys.exit(main())
