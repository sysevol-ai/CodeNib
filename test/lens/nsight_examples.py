# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Short independent clients for the queued Nsight fixture collection.

Each invocation exercises just one implementation and one named point. Use
with lens.nsight.capture_plan and the host's idle queue. Compilation, warmup
and correctness checks stay outside the seven measured NVTX regions.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "desktop/examples/transpose"
REPEATS = 7


def label(program, n):
    axis = "length" if program == "vector" else "n"
    return f"step {axis}={n}"


def repeat(call, push, pop, name):
    for _ in range(3):
        call()
    for _ in range(REPEATS):
        push(name)
        try:
            result = call()
        finally:
            pop()
    return result


def vector(candidate, length):
    import torch

    x = torch.linspace(-2, 2, length, device="cuda")
    y = torch.linspace(1, -1, length, device="cuda")
    bias = torch.linspace(-0.25, 0.75, length, device="cuda")

    def launch():
        v = torch.addcmul(bias, x, y) if candidate else x * y + bias
        return torch.relu(v)

    got = repeat(
        launch,
        torch.cuda.nvtx.range_push,
        torch.cuda.nvtx.range_pop,
        label("vector", length),
    )
    reference = (x.double() * y.double() + bias.double()).clamp_min(0)
    torch.testing.assert_close(got.double(), reference, atol=1e-6, rtol=0)
    return (got.double() - reference).abs().max().item()


def matrix(program, candidate, n):
    import cupy as cp
    import numpy as np

    from codenib.lens import pipeline

    if n not in (512, 4096):
        raise ValueError("Expected one of the two fixture sizes")
    source = (
        pipeline.FILE
        if program == "pipeline"
        else ("kernels/padded.cu" if candidate else "kernels/tiled.cu")
    )
    device = cp.cuda.Device()
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "fixture.cubin"
        subprocess.run(
            [
                "nvcc",
                "-arch=sm_" + device.compute_capability,
                "-lineinfo",
                "-cubin",
                str(ROOT / source),
                "-o",
                str(binary),
            ],
            check=True,
            timeout=12,
        )
        if program == "pipeline":
            funcs = pipeline._load(cp, binary)
            blocks = cp.cuda.driver.occupancyMaxActiveBlocksPerMultiprocessor(
                funcs["persistent_rms"].kernel.ptr, 256, 0
            )
            if blocks < 1:
                raise RuntimeError("No resident block fits")
            grid = min(n, blocks * device.attributes["MultiProcessorCount"])
            plans, arrays = pipeline._plans(cp, funcs, n, grid)
            plan = plans["persistent" if candidate else "fused"]
            x, skip, *_, out = arrays

            def launch():
                for fn in plan:
                    fn()

        else:
            fn = cp.RawModule(path=str(binary)).get_function("transpose")
            x = cp.random.RandomState(1287).random_sample((n, n), dtype=cp.float32)
            out = cp.empty_like(x)

            def launch():
                fn((n // 32, n // 32), (32, 8), (x, out, np.int32(n), np.int32(n)))

        out.fill(cp.nan)
        repeat(launch, cp.cuda.nvtx.RangePush, cp.cuda.nvtx.RangePop, label(program, n))
        ref = x.astype(cp.float64)
        if program == "pipeline":

            def norm(v):
                return v / cp.sqrt(cp.mean(v * v, axis=1, keepdims=True) + 1e-5)

            ref = norm(norm(ref + skip).T)
        else:
            ref = ref.T
        error = float(cp.max(cp.abs(out - ref)))
        if not 0 <= error <= (pipeline.TOLERANCE if program == "pipeline" else 0):
            raise RuntimeError(f"FP64 comparison failed with error {error}")
        return error


def main():
    from codenib.lens.cuda import require_idle

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", choices=["transpose", "pipeline", "vector"])
    parser.add_argument("variant", choices=["base", "candidate"])
    parser.add_argument("size", type=int)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    require_idle()
    candidate = args.variant == "candidate"
    if args.program == "vector":
        error = vector(candidate, args.size)
    else:
        error = matrix(args.program, candidate, args.size)
    result = dict(
        program=args.program,
        variant=args.variant,
        point=args.size,
        repeats=REPEATS,
        max_abs_error_fp64=error,
    )
    with args.receipt.open("x") as f:
        json.dump(result, f, allow_nan=False)


if __name__ == "__main__":
    main()
