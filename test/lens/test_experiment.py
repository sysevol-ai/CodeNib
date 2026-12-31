# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Read real measurements offline and check the runner/legacy boundary."""
import json
from pathlib import Path
from statistics import median

import pytest

from codenib.lens import experiment, pair, pipeline
from codenib.web.datapath import told

ROOT = Path(__file__).resolve().parents[2] / "desktop/examples/transpose"


def record(name):
    return json.loads((ROOT / f"measurements/h100-{name}.json").read_bytes())


def test_contract_for_all_programs():
    data = told(ROOT)
    programs = data["experiments"]
    assert len(programs) == 5
    assert len({p["file"] for p in programs}) == 4
    assert programs[0]["source"].endswith("pipeline-replay.json")
    for obj in programs:
        assert obj["schema"] == experiment.SCHEMA
        for target in obj.get("targets", [obj]):
            assert set(target["variants"]) == set(obj["chain"])
            for mode in target["modes"].values():
                assert set(mode["samples"]) == set(obj["chain"])
                for series in mode["samples"].values():
                    assert len(series) == len(obj["sweep"])
                    assert all(0 < low <= mid <= high for mid, low, high in series)


@pytest.mark.parametrize("name", ["padding", "register", "swizzle"])
def test_pair_plans(name):
    run = pair.Pair.model_validate(record(name))
    data = experiment.from_pair(run)
    for kernel, target in zip(run.kernels, data["targets"], strict=True):
        kernel.variants = experiment.matrix_plan(kernel, data["files"], run.sides)
        v = target["variants"]["candidate"]
        assert v["sass"] == kernel.candidate.sass
        assert v["bytes"] == [8 * n**2 for n in run.sides]
        assert v["launches"][0]["grid"] == [(n // 32) ** 2 for n in run.sides]
        assert target["modes"]["events"]["reference"][0][0] == median(
            kernel.points[0].copy_us
        )
        assert ("counters" in target) == bool(kernel.candidate.counters)
        target["recorded"] = True
    saved = run.model_dump(by_alias=True)
    assert experiment.from_pair(pair.Pair.model_validate(saved)) == data
    saved["kernels"][0]["variants"]["base"]["bytes"].pop()
    with pytest.raises(ValueError, match="sweep"):
        pair.Pair.model_validate(saved)


def test_partial_pair_preserves_unmeasured_tail():
    raw = record("padding")
    raw.update(chip="unknown", complete=False)
    raw["kernels"][1]["points"] = []
    data = experiment.from_pair(pair.Pair.model_validate(raw))
    assert data["chip"] == {"name": "unknown"}
    assert data["targets"][1]["name"] == "transpose_scaled"
    assert not data["targets"][1]["modes"]["events"]["samples"]["base"]


def test_pipeline_plan():
    run = pipeline.Pipeline.model_validate(record("pipeline-replay"))
    data = experiment.from_pipeline(run)
    assert data["notes"] == ["Graph outputs not checked against FP64"]
    assert (
        data["variants"]["fused"]["footprint"][data["sweep"].index(1536)]
        == 5 * 4 * 1536**2
    )
    launch = data["variants"]["persistent"]["launches"][0]
    i = data["sweep"].index(512)
    assert launch["grid"][i] == 456
    assert launch["stages"][1]["work"][i] == 256
    for key, rows in run.counters.items():
        counters = data["counters"]["values"][key]
        assert counters["dram_bytes"] == sum(r.read + r.write for r in rows)
        assert counters["warps"] == [
            min(r.active for r in rows),
            max(r.active for r in rows),
        ]
    run.variants = pipeline.launch_plan(run.trials, run.resources)
    saved = run.model_dump(by_alias=True)
    assert experiment.from_pipeline(pipeline.Pipeline.model_validate(saved)) == dict(
        data, recorded=True
    )
    saved["variants"]["persistent"]["launches"][0]["stages"][0]["work"].pop()
    with pytest.raises(ValueError, match="sweep"):
        pipeline.Pipeline.model_validate(saved)


def test_real_launch_bindings_agree_with_reported_plan():
    """Synthetic CPU launch recorder. Never import a CUDA runtime."""
    from types import SimpleNamespace

    import numpy as np

    class Generator:
        def random_sample(self, shape, dtype):
            return np.zeros(shape, dtype=dtype)

    cp = SimpleNamespace(
        random=SimpleNamespace(RandomState=lambda _: Generator()),
        float32=np.float32,
        empty_like=np.empty_like,
        int32=np.int32,
    )
    run = pipeline.Pipeline.model_validate(record("pipeline-replay"))
    variants = pipeline.launch_plan(run.trials, run.resources)
    seen = []

    def stub(name):
        def capture(grid, threads, params):
            seen.append((name, grid[0], threads[0], tuple(id(x) for x in params[:-1])))

        return capture

    functions = {k: stub(k) for k in run.resources}
    for i in (0, 3):
        t = run.trials[i]
        plans, arrays = pipeline._plans(cp, functions, t.side, t.blocks)
        for k, plan in plans.items():
            seen.clear()
            for launch in plan:
                launch()
            assert [entry[:3] for entry in seen] == [
                (launch.kernel, launch.grid[i], launch.threads)
                for launch in variants[k].launches
            ]
            assert seen[-1][-1][-1] == id(arrays[-1])
            if len(seen) > 1:
                for left, right in zip(seen, seen[1:], strict=False):
                    assert left[-1][-1] == right[-1][0]
