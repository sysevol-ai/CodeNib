# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""End-to-end schedule comparisons and controls for the cooperative launch."""

import json
import shutil
from pathlib import Path

import pytest

from codenib.lens import pipeline, sweep
from codenib.web import datapath

EXAMPLE = Path(__file__).parents[2] / "desktop/examples/transpose"
REPORT = EXAMPLE / "measurements/h100-pipeline.json"


def test_submission_mode_reverses_the_conclusion_at_512(tmp_path):
    raw = json.loads(REPORT.read_bytes())
    datapath.keep(tmp_path, "pipeline", raw)
    (saved,) = datapath.told(tmp_path)["pipelines"]
    assert not saved["current"]
    point = next(t for t in saved["trials"] if t["side"] == 512)
    assert point["against"]["fused"]["eager"]["verdict"] == "faster"
    assert point["against"]["fused"]["graph"]["verdict"] == "slower"
    assert point["blocks"] == saved["sms"] * saved["resident"]
    assert saved["stages"]["fused"] == saved["stages"]["matched"]
    assert saved["counters"]["persistent"][0]["read"] > 0
    assert len(saved["counters"]["split"]) == 4
    assert max(t["error"] for t in saved["trials"]) <= pipeline.TOLERANCE
    shutil.copytree(EXAMPLE / "pipeline", tmp_path / "pipeline")
    replay = REPORT.with_name("h100-pipeline-replay.json")
    datapath.keep(tmp_path, "rerun", json.loads(replay.read_bytes()))
    recent, previous = datapath.told(tmp_path)["pipelines"]
    assert recent["current"] and previous["current"]
    assert recent["program"] == previous["program"]
    assert recent["measured"] > previous["measured"]
    assert recent["trials"][3]["against"]["fused"]["graph"]["verdict"] == "slower"


@pytest.mark.parametrize(
    "bad", ["oversubscribe", "missing", "unpaired", "error", "counter"]
)
def test_pipeline_will_not_compare_incomplete_or_invalid_controls(bad):
    raw = json.loads(REPORT.read_bytes())
    trial = raw["trials"][0]
    if bad == "oversubscribe":
        trial["blocks"] = raw["sms"] * raw["resident"] + 1
    elif bad == "missing":
        trial["eager"].pop("matched")
    elif bad == "unpaired":
        trial["graph"]["persistent"].pop()
    elif bad == "error":
        trial["error"] = 0.1
    else:
        raw["counters"]["fused"].pop()
    with pytest.raises(ValueError):
        pipeline.Pipeline.model_validate(raw)


def test_last_point_back_at_the_floor_is_not_a_sustained_step():
    raw = {
        "kernel": "k",
        "chip": "H",
        "points": [{"bytes": 2**i, "ns": v} for i, v in enumerate([1, 1.2, 3, 3, 1])],
    }
    assert "step" not in sweep.found(sweep.read(raw))


@pytest.mark.slow
def test_hardware_pipeline_matches_float64_for_all_schedules(tmp_path):
    cp = pytest.importorskip("cupy")
    if (
        not shutil.which("nvcc")
        or not cp.cuda.runtime.getDeviceProperties(0)["cooperativeLaunch"]
    ):
        pytest.skip("Requires nvcc and a cooperative launch device")
    shutil.copytree(EXAMPLE / "pipeline", tmp_path / "pipeline")
    output = pipeline.run(tmp_path, 8, False)
    report = pipeline.Pipeline.model_validate_json(output.read_bytes())
    assert report.trials[-1].side == 4096
    assert len(report.trials) == len(pipeline.SIDES)
    assert all(t.graph_error is not None for t in report.trials)
    assert not report.counters
