# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""The desktop must never turn a missing replay into measured evidence."""

import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from codenib.lens import pipeline, system
from codenib.web import datapath

ROOT = Path(__file__).parents[2] / "desktop/examples/transpose"
DOC = ROOT / "measurements/h100-system.json"


def test_cpu_reader_replays_compiler_and_schedule_evidence(tmp_path):
    saved = system.System.model_validate_json(DOC.read_bytes())
    assert saved.lines == (ROOT / pipeline.FILE).read_text().splitlines()
    assert len(saved.grid_sync) == 2
    assert saved.stages == pipeline.STAGES
    assert all(saved.sass[name] for name in saved.anchors)
    assert saved.spec and saved.spec.document.startswith("https://")
    for line in saved.grid_sync:
        assert saved.sass_lines["persistent_rms"].count(line) == len(
            saved.sync_sites[str(line)]
        )
    datapath.keep(tmp_path, "source", json.loads(DOC.read_bytes()))
    (seen,) = datapath.told(tmp_path)["systems"]
    assert seen["program"]["sha256"] == saved.program.sha256
    assert seen["source"] == "measurements/source.json"


@pytest.mark.parametrize(
    "bad", ["edit", "sync", "launch", "line", "clock", "trace", "spec", "counters"]
)
def test_invalid_evidence_cannot_enter_board(tmp_path, bad):
    raw = json.loads(DOC.read_bytes())
    if bad == "edit":
        raw["lines"][0] = "different"
    elif bad == "sync":
        raw["grid_sync"].pop()
    elif bad == "line":
        raw["anchors"]["residual"] = 1
    elif bad == "launch":
        raw["stages"]["fused"].pop()
    elif bad == "clock":
        raw["sizes"] = {"512": {"stamps": [[0, 1, 5, 4, 8, 9, 10, 10, 10, 10]]}}
    elif bad == "trace":
        raw["sizes"] = {
            "512": {"traces": {"persistent": {"eager": {"cpu": [[4, 2]], "gpu": []}}}}
        }
    elif bad == "spec":
        raw["chip"] = "Other"
    else:
        raw["sizes"] = {"512": {"traffic": {"split": []}}}
    with pytest.raises(HTTPException, match="invalid system evidence"):
        datapath.keep(tmp_path, "bad", raw)
    assert not (tmp_path / "measurements").exists()


def test_legacy_samples_do_not_attest_to_graph_correctness():
    raw = json.loads((ROOT / "measurements/h100-pipeline.json").read_bytes())
    assert pipeline.Pipeline.model_validate(raw).trials[0].graph_error is None
    raw["trials"][0]["graph_error"] = 0.01
    with pytest.raises(ValueError):
        pipeline.Pipeline.model_validate(raw)


def test_partial_report_is_prefix_only(tmp_path):
    raw = json.loads((ROOT / "measurements/h100-pipeline.json").read_bytes())
    raw.update(complete=False, trials=raw["trials"][:3], failed="Interrupted")
    datapath.keep(tmp_path, "stopped", raw)
    (seen,) = datapath.told(tmp_path)["pipelines"]
    assert not seen["complete"] and seen["failed"] == "Interrupted"
    raw["trials"].pop(1)
    with pytest.raises(ValueError):
        pipeline.Pipeline.model_validate(raw)


def test_busy_device_keeps_gpu_subprocesses_off(monkeypatch, tmp_path):
    from codenib.lens import cuda

    monkeypatch.setattr(cuda, "device_status", lambda: {"foreign": 1})
    with pytest.raises(HTTPException, match="GPU busy"):
        datapath._run_cuda(tmp_path, False, [])
    monkeypatch.setattr(cuda, "device_status", lambda: {})
    with pytest.raises(HTTPException, match="Could not check"):
        datapath._run_cuda(tmp_path, False, [])


def test_nsys_parser_rejects_missing_node_in_synthetic_trace(tmp_path):
    import sqlite3

    from scripts.measure_system_ade import timeline

    path = tmp_path / "synthetic.sqlite"
    ids = {
        name: i
        for i, name in enumerate(
            [
                *dict.fromkeys(sum(pipeline.STAGES.values(), [])),
                "cuLaunchKernel",
                "cudaGraphLaunch",
            ]
        )
    }
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE StringIds (id, value)")
        db.executemany(
            "INSERT INTO StringIds VALUES (?,?)", [(i, n) for n, i in ids.items()]
        )
        db.execute(
            "CREATE TABLE CUPTI_ACTIVITY_KIND_KERNEL (start,end,shortName,streamId)"
        )
        db.execute(
            "CREATE TABLE CUPTI_ACTIVITY_KIND_RUNTIME (start,end,nameId,globalTid)"
        )
        t = 0
        for plan in pipeline.STAGES.values():
            for graph in [False, True]:
                for i, name in enumerate(plan):
                    if not graph or i == 0:
                        op = "cudaGraphLaunch" if graph else "cuLaunchKernel"
                        db.execute(
                            "INSERT INTO CUPTI_ACTIVITY_KIND_RUNTIME VALUES (?,?,?,9)",
                            (t, t + 1, ids[op]),
                        )
                    db.execute(
                        "INSERT INTO CUPTI_ACTIVITY_KIND_KERNEL VALUES (?,?,?,2)",
                        (t + 1, t + 3, ids[name]),
                    )
                    t += 4
    seen = timeline(path, [512])["512"]["fused"]
    assert seen["graph"].cpu == [[0, 1]]
    assert seen["eager"].gpu == seen["graph"].gpu == [[1, 3], [5, 7], [9, 11]]
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM CUPTI_ACTIVITY_KIND_KERNEL WHERE rowid=1")
    with pytest.raises(ValueError, match="order"):
        timeline(path, [512])


def test_missing_graph_write_cannot_reuse_valid_eager_output():
    """Exercise capture and replay with a synthetic stream without loading CUDA."""
    from types import SimpleNamespace

    import numpy as np

    class Stream:
        def __init__(self, non_blocking):
            self.recorded = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def begin_capture(self):
            self.recorded = True

        def end_capture(self):
            assert self.recorded
            # A broken graph silently omits all writes during replay.
            return SimpleNamespace(launch=lambda stream: None)

    cp = SimpleNamespace(
        cuda=SimpleNamespace(
            Stream=Stream,
            Device=lambda: SimpleNamespace(synchronize=lambda: None),
            Event=object,
        ),
        nan=np.nan,
        abs=np.abs,
        max=np.max,
        sqrt=np.sqrt,
        mean=np.mean,
        float64=np.float64,
    )
    arrays = [np.zeros((2, 2), dtype=np.float32) for _ in range(6)]
    plans = {"persistent": [lambda: arrays[-1].fill(0)]}
    assert pipeline._verify(cp, plans, arrays) == 0
    with pytest.raises(pipeline.CannotRun, match="persistent failed"):
        pipeline._sample(cp, plans, 1, 5, True, arrays)


def test_ncu_csv_binds_each_launch_to_one_stage():
    """Synthetic rows exercise unit parsing and rejection of unpaired launches."""
    import csv
    import io

    from scripts.measure_system_ade import FIELDS, records

    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(["Kernel Name", *FIELDS.values()])
    writer.writerow(["", *([""] * len(FIELDS))])
    for name in sum(pipeline.STAGES.values(), []):
        writer.writerow([name, *(["1,000"] * len(FIELDS))])
    result = records(output.getvalue(), [512])
    assert result["512"]["persistent"][0].dram == 1000
    assert len(result["512"]["split"]) == 4
    with pytest.raises(ValueError, match="order"):
        records(output.getvalue(), [512, 768])


def test_reject_double_counted_barrier_instruction():
    raw = json.loads(DOC.read_bytes())
    sites = list(raw["sync_sites"].values())
    sites[0].append(sites[1][0])
    with pytest.raises(ValueError, match="[Rr]epeated synchronization"):
        system.System.model_validate(raw)


def test_synthetic_block_placement_cannot_exceed_residency():
    raw = json.loads(DOC.read_bytes())
    raw.update(sms=2, resident=1, instrument_sha256="a" * 64)
    block = [0, 0, 1, 2, 3, 4, 5, 1, 1, 1]
    raw["sizes"] = {"128": {"stamps": [block, [1, *block[1:]]]}}
    assert system.System.model_validate(raw).sizes["128"].stamps[1][0] == 1
    raw["sizes"]["128"]["stamps"][1][0] = 0
    with pytest.raises(ValueError, match="instrumented grid"):
        system.System.model_validate(raw)


def test_busy_device_prevents_profiler_launch(monkeypatch):
    from scripts import measure_system_ade

    def busy(command, **kwargs):
        assert command[0] == "nvidia-smi"
        assert kwargs["timeout"] > 0
        return "123\n"

    monkeypatch.setattr(measure_system_ade.subprocess, "check_output", busy)
    with pytest.raises(SystemExit, match="GPU busy"):
        measure_system_ade.launch(["unreachable"])


def test_disassembly_maps_inline_frames_to_outer_calls_and_skips_padding():
    text = """
    .section .text.persistent_rms, "ax"
    //## File "normalize.cu", line 17 inlined at "normalize.cu", line 95
    //## File "normalize.cu", line 95
    /*0000*/ LDG.E R2, [R6] ;
    /*0010*/ NOP ;
    //## File "normalize.cu", line 96
    /*0020*/ BAR.SYNC 0x0 ;
    """
    sites, lines = {"96": []}, {}
    code = system.disassemble(text, sites, lines)
    assert code["persistent_rms"] == ["LDG.E R2, [R6]", "BAR.SYNC 0x0"]
    assert lines["persistent_rms"] == [95, 96]
    assert sites["96"] == [1]


def test_graph_node_overlap_on_one_h100_stream_preserves_trace():
    # Nsight Systems 2024.6.2, 4096² split graph, stream 13, correlation 77.
    # CUPTI kernel rows 27–30 relative to the start of the host call, in ns.
    nodes = [
        [22486, 146231],
        [146103, 215191],
        [215095, 298648],
        [298552, 370361],
    ]
    graph = system.Timeline(cpu=[[0, 18757]], gpu=nodes)
    assert graph.gpu_busy == [[22486, 370361]]
    assert graph.gpu == nodes
    assert system.Timeline.model_validate_json(graph.model_dump_json()).gpu == nodes
    assert sum(b - a for a, b in nodes) - (370361 - 22486) == 320
    with pytest.raises(ValueError, match="Invalid stream intervals"):
        system.Timeline(cpu=graph.cpu, gpu=nodes[::-1])
    with pytest.raises(ValueError, match="Invalid stream intervals"):
        system.Timeline(cpu=nodes, gpu=graph.gpu)
