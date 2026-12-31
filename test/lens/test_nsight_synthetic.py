# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Small synthetic traces. Every timestamp in these tests is invented."""
import json
import os
import signal
import sqlite3
import subprocess
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from codenib.lens import _ncu, _nsys
from codenib.lens import _profile_guard as guard
from codenib.lens import experiment_v2, nsight
from codenib.web.datapath import told

# Deliberately independent of the reader's column list. Subset of export 3.16.1.
DDL = """
CREATE TABLE StringIds(id INTEGER PRIMARY KEY,value TEXT);
CREATE TABLE TARGET_INFO_GPU(id INTEGER,name TEXT);
CREATE TABLE CUPTI_ACTIVITY_KIND_KERNEL(
 start INTEGER,end INTEGER,deviceId INTEGER,streamId INTEGER,correlationId INTEGER,
 globalPid INTEGER,demangledName INTEGER,registersPerThread INTEGER,
 gridX INTEGER,gridY INTEGER,gridZ INTEGER,blockX INTEGER,blockY INTEGER,blockZ INTEGER,
 staticSharedMemory INTEGER,dynamicSharedMemory INTEGER,graphNodeId INTEGER,
 mangledName INTEGER, launchType INTEGER);
CREATE TABLE CUPTI_ACTIVITY_KIND_RUNTIME(
 start INTEGER,end INTEGER,globalTid INTEGER,correlationId INTEGER,nameId INTEGER);
CREATE TABLE NVTX_EVENTS(start INTEGER,end INTEGER,eventType INTEGER,
 text TEXT,globalTid INTEGER,endGlobalTid INTEGER,textId INTEGER,domainId INTEGER);
CREATE TABLE CUPTI_ACTIVITY_KIND_MEMCPY(start INTEGER,end INTEGER,deviceId INTEGER,
 streamId INTEGER,correlationId INTEGER,globalPid INTEGER,bytes INTEGER,copyKind INTEGER);
CREATE TABLE CUPTI_ACTIVITY_KIND_MEMSET(start INTEGER,end INTEGER,deviceId INTEGER,
 streamId INTEGER,correlationId INTEGER,globalPid INTEGER,bytes INTEGER,value INTEGER);
"""
PID = 71 << 24
TID = PID + 12


def synthetic(
    path, calls, *, ranges=(), api="cudaLaunchKernel_v7000", gpu="NVIDIA H100 PCIe"
):
    assert "synthetic" in path.name
    with closing(sqlite3.connect(path)) as db:
        db.executescript(DDL)
        db.execute("INSERT INTO TARGET_INFO_GPU VALUES(0,?)", (gpu,))
        for i, (name, start, end) in enumerate(calls, 1):
            db.execute("INSERT INTO StringIds VALUES(?,?)", (i, name))
            db.execute(
                "INSERT INTO CUPTI_ACTIVITY_KIND_KERNEL "
                "VALUES(?,?,0,?,?,?, ?,34,4,3,1,32,8,1,4096,128,?,NULL,?)",
                (
                    start,
                    end,
                    i % 2,
                    i,
                    PID,
                    i,
                    i if "Graph" in api else None,
                    2 if "Cooperative" in api else 0 if "Graph" in api else 1,
                ),
            )
            for tid, api_id in ((TID, 1000), (TID + (1 << 24), 1001)):
                db.execute(
                    "INSERT INTO CUPTI_ACTIVITY_KIND_RUNTIME VALUES(?,?,?,?,?)",
                    (10 * i, 10 * i + 2, tid, i, api_id),
                )
        db.executemany(
            "INSERT INTO StringIds VALUES(?,?)", [(1000, api), (1001, "wrongProcess")]
        )
        for i, (start, end, label) in enumerate(ranges, 2000):
            db.execute("INSERT INTO StringIds VALUES(?,?)", (i, label))
            db.execute(
                "INSERT INTO NVTX_EVENTS VALUES(?,?,59,NULL,?,NULL,?,0)",
                (start, end, TID, i),
            )
        db.commit()
    return path.name


def manifest(root, reports, **kwargs):
    p = root / "synthetic-manifest.json"
    p.write_text(
        json.dumps(dict(id="synthetic", synthetic=True, reports=reports, **kwargs))
    )
    return p


def pair(root, a, b, *, point=None, **kwargs):
    return manifest(
        root,
        [
            dict(
                variant=v,
                nsys=synthetic(root / f"synthetic-{v}.sqlite", calls, **kwargs),
                point=point,
            )
            for v, calls in (("base", a), ("candidate", b))
        ],
    )


def test_synthetic_kernel_name_pairing_top_k_and_sources(tmp_path):
    a = [("x", 1000, 2000), ("y", 3000, 3010), ("x", 5000, 7000), ("z", 7010, 7050)]
    b = [("z", 500, 550), ("x", 1000, 1200), ("y", 2100, 2110), ("x", 4000, 4300)]
    spec = pair(tmp_path, a, b, point={"M": 4, "N": 32, "K": 16})
    data = json.loads(spec.read_text())
    data["top_k"] = 1
    spec.write_text(json.dumps(data))
    out = tmp_path / "synthetic-result.json"
    nsight.main(["import", str(spec), "-o", str(out)])
    result = experiment_v2.read(out)
    assert result["schema"] == experiment_v2.SCHEMA and result["synthetic"]
    assert result["sweep"] == [{"K": 16, "M": 4, "N": 32}]
    first = result["reports"][0]
    assert first["hot"] == [
        dict(name="x", count=2, total_ns=3000),
        dict(name="+2 others", count=2, total_ns=50),
    ]
    k = first["kernels"][0]
    assert k["api_ns"] == 2 and k["api"] == "cudaLaunchKernel_v7000"
    assert k["grid"] == [4, 3, 1] and k["block"] == [32, 8, 1]
    assert k["stages"] == [dict(name="x", work=12, unit="blocks")]
    assert k["occupancy"]["blocks_per_sm"] == 6 and k["cooperative"] is False
    (row,) = result["comparisons"]
    assert row["name"] == "x" and row["scope"] == "kernel"
    assert row["summary_us"] == {"base": [1.5, 1, 2], "candidate": [0.25, 0.2, 0.3]}
    assert row["timing"] == "faster" and row["verdict"] == "correctness not checked"
    assert [s["kernels"] for s in row["samples"]["candidate"]] == [[2], [4]]
    for path, source in [
        ("/sweep/0/M", "manifest"),
        ("/reports/0/chip/sms", "rated"),
        ("/reports/0/kernels/0/grid/0", "nsys"),
        ("/reports/0/kernels/0/stages/0/work", "model"),
        ("/comparisons/0/summary_us/candidate/1", "nsys"),
        ("/comparisons/0/ratio", "model"),
    ]:
        assert experiment_v2.source_at(result, path) == source
    with pytest.raises(SystemExit):
        nsight.main(["import", str(spec), "-o", str(out)])
    row["verdict"] = "faster"
    out.write_text(json.dumps(result))
    with pytest.raises(ValueError, match="Inconsistent"):
        experiment_v2.read(out)


def test_synthetic_nvtx_projection_multiaxis_fusion_and_wrong_thread(tmp_path):
    # Overlapping GPU streams, CPU ranges ending before the GPU starts.
    base = synthetic(
        tmp_path / "synthetic-base.sqlite",
        [
            ("x", 1000, 2200),
            ("y", 1100, 1550),
            ("z", 1700, 2020),
            ("x", 3000, 3100),
            ("y", 3550, 3600),
            ("z", 4500, 4600),
            ("x", 7000, 7100),
        ],
        ranges=[
            (9, 32, "train M=4 N=8"),
            (39, 62, "train N=8 M=4"),
            (69, 73, "train M=2 N=8"),
        ],
    )
    cand = synthetic(
        tmp_path / "synthetic-candidate.sqlite",
        [("all", 1000, 1300), ("all", 2000, 2110), ("all", 3000, 3100)],
        ranges=[
            (0, 13, "train N=8 M=4"),
            (16, 23, "train M=4 N=8"),
            (24, 33, "train M=2 N=8"),
        ],
        api="cuLaunchCooperativeKernel",
    )
    with closing(sqlite3.connect(tmp_path / base)) as db:
        # A same-process range on the wrong CPU thread must not own these calls.
        db.execute(
            "INSERT INTO NVTX_EVENTS VALUES(0,99,60,'bad M=9',?,NULL,NULL,0)",
            (TID + 1,),
        )
        db.commit()
    obj = nsight.import_manifest(
        manifest(
            tmp_path,
            [
                dict(variant="base", nsys=base, correctness=True),
                dict(variant="candidate", nsys=cand, correctness=True),
            ],
        )
    )
    assert obj["sweep"] == [{"M": 4, "N": 8}, {"M": 2, "N": 8}]
    assert experiment_v2.source_at(obj, "/sweep/1/M") == "nsys"
    first, other = obj["comparisons"]
    assert first["scope"] == "nvtx" and first["name"] == "train"
    assert first["summary_us"]["base"] == [1.4, 1.2, 1.6]
    assert "kernels 3 → 1" in first["changes"]
    assert first["verdict"] == "faster" and other["verdict"] == "inconclusive"
    assert obj["reports"][2]["kernels"][0]["cooperative"] is True


def test_synthetic_process_fallback_graph_and_transfers(tmp_path):
    spec = pair(
        tmp_path,
        [("a", 100, 120), ("b", 200, 260)],
        [("c", 130, 140)],
        point={},
        api="cudaGraphLaunch",
    )
    with closing(sqlite3.connect(tmp_path / "synthetic-base.sqlite")) as db:
        db.execute("UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET correlationId=1")
        db.execute(
            "INSERT INTO CUPTI_ACTIVITY_KIND_MEMCPY VALUES(10,20,0,3,4,?,1024,1)",
            (PID,),
        )
        db.execute(
            "INSERT INTO CUPTI_ACTIVITY_KIND_MEMSET VALUES(290,310,0,3,5,?,2048,0)",
            (PID,),
        )
        db.commit()
    result = nsight.import_manifest(spec)
    (row,) = result["comparisons"]
    assert (
        row["scope"] == "process"
        and row["verdict"] == "unpaired · correctness not checked"
    )
    assert row["summary_us"]["base"] == [0.3] * 3
    view = experiment_v2.panel_data(result, 0)
    assert len(view["submissions"]["base"]) == 1
    assert len(view["launches"]["base"]) == 2
    assert set(view["missing"]) == {"counters", "effective_tb_s", "working_set"}
    assert not (set(view["missing"]) & view.keys())
    report = result["reports"][0]
    assert [k["bytes"] for k in report["memory"]] == [1024, 2048]
    assert {k["api_id"] for k in report["kernels"]} == {1}
    assert all(k["graph"] and k["cooperative"] is None for k in report["kernels"])


@pytest.mark.parametrize(
    "sql,expected",
    [
        ("DROP TABLE StringIds", "Missing table StringIds"),
        ("DROP TABLE NVTX_EVENTS", "Missing table NVTX_EVENTS"),
        (
            "ALTER TABLE CUPTI_ACTIVITY_KIND_KERNEL DROP COLUMN graphNodeId",
            "graphNodeId",
        ),
        ("ALTER TABLE CUPTI_ACTIVITY_KIND_RUNTIME DROP COLUMN nameId", "nameId"),
    ],
)
def test_synthetic_bad_export_schema(tmp_path, sql, expected):
    db = tmp_path / "synthetic-bad.sqlite"
    synthetic(db, [("x", 1, 2)])
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(sql)
        conn.commit()
    with pytest.raises(ValueError, match=expected):
        _nsys.read_nsys(db)


def test_synthetic_nsight_export_is_bounded(tmp_path, monkeypatch):
    report = tmp_path / "synthetic.nsys-rep"
    report.touch()

    def fake(argv, **kw):
        assert argv[:5] == [_nsys.NSYS, "export", "--type", "sqlite", "--lazy=false"]
        assert argv[-1] == str(report) and kw["timeout"] == 9
        export = Path(argv[-2])
        source = tmp_path / "synthetic-export.sqlite"
        synthetic(source, [("f", 1, 7)])
        source.rename(export)

    monkeypatch.setattr(subprocess, "run", fake)
    assert _nsys.read_nsys(report, timeout=9).kernels[0]["name"] == "f"


def test_synthetic_pair_identifies_round_mode_point_and_checks(tmp_path):
    rows = []
    for mode in ["eager", "graph"]:
        for run in (1, 2):
            for variant, delay in [("candidate", 900), ("base", 1100)]:
                path = tmp_path / f"synthetic-{variant}-{mode}-{run}.sqlite"
                rows.append(
                    dict(
                        variant=variant,
                        round=run,
                        mode=mode,
                        point={"n": 512},
                        correctness=run == 1,
                        nsys=synthetic(path, [("step", 100, 100 + delay)]),
                    )
                )
    result = nsight.import_manifest(manifest(tmp_path, rows))
    assert [(r["mode"], r["round"], r["verdict"]) for r in result["comparisons"]] == [
        (mode, run, status)
        for mode in ("eager", "graph")
        for run, status in [(1, "faster"), (2, "correctness failed")]
    ]
    for bad, match in [
        (rows[:-1], "counterpart"),
        (rows + [rows[-1]], "Duplicate report"),
    ]:
        with pytest.raises(ValueError, match=match):
            nsight.import_manifest(manifest(tmp_path, bad))


@pytest.mark.parametrize(
    "a,b,verdict",
    [
        ([103, 103, 103], [100, 100, 100], "inconclusive"),
        ([104, 104, 104], [100, 100, 100], "faster"),
        ([120, 101, 140], [100, 98, 101], "inconclusive"),
        ([100, 98, 101], [120, 105, 130], "slower"),
    ],
)
def test_synthetic_decision(a, b, verdict):
    assert experiment_v2.decision(a, b, [True, True])["verdict"] == verdict


def synthetic_action(**metrics):
    return SimpleNamespace(
        name=lambda: "f",
        metric_names=lambda: tuple(metrics),
        metric_by_name=lambda name: SimpleNamespace(value=lambda: metrics[name]),
    )


def test_synthetic_ncu_coverage_manifest_and_no_serialized_time(tmp_path, monkeypatch):
    metrics = {
        "launch__grid_size": 12,
        "launch__block_size": 256,
        "launch__registers_per_thread": 34,
        "launch__shared_mem_per_block_static": 4096,
        "launch__occupancy_limit_registers": 3,
        "launch__occupancy_limit_warps": 8,
        "launch__occupancy_limit_shared_mem": 4,
        "launch__occupancy_limit_blocks": 32,
        "launch__waves_per_multiprocessor": 0.04,
        "device__attribute_multiprocessor_count": 114,
        "device__attribute_l2_cache_size": 52428800,
        "device__attribute_max_shared_memory_per_multiprocessor": 233472,
        "device__attribute_max_registers_per_multiprocessor": 65536,
        "device__attribute_max_threads_per_multiprocessor": 2048,
        "device__attribute_display_name": "NVIDIA H100 PCIe",
        "sm__warps_active.avg.pct_of_peak_sustained_active": 41.5,
        "sm__throughput.avg.pct_of_peak_sustained_elapsed": 49.0,
        "dram__bytes.sum": 1024,
        "lts__t_bytes.sum": 2048,
        "l1tex__t_bytes.sum": None,
        "gpu__time_duration.sum": 1e10,
    }
    action = dict(_ncu.read_action(synthetic_action(**metrics)), range=1, action=2)
    assert "gpu__time_duration.sum" not in action["metrics"]
    assert "l1tex__t_bytes.sum" not in action["metrics"]
    assert len(action["metrics"]) == len(metrics) - 2
    monkeypatch.setattr(_ncu, "read_ncu", lambda *a, **kw: [action])
    entries = []
    for n in (256, 512):
        for v in ("base", "candidate"):
            path = tmp_path / f"synthetic-{n}-{v}.sqlite"
            entries.append(
                dict(
                    variant=v,
                    point={"n": n},
                    nsys=synthetic(path, [("f", 50, 1050)]),
                    ncu="synthetic.ncu-rep" if n == 256 else None,
                    stages={
                        "f": [
                            {"name": "first", "work": n, "unit": "rows"},
                            {"name": "last"},
                        ]
                    },
                )
            )
    obj = nsight.import_manifest(manifest(tmp_path, entries))
    first, _, other, _ = obj["reports"]
    panel = experiment_v2.panel_data(obj, 0)
    assert panel["counters"]["base"] == dict(
        dram_bytes=1024, l2_bytes=2048, occupancy=41.5, sm=49.0
    )
    assert "counters" not in experiment_v2.panel_data(obj, 1)
    assert first["chip"]["l2"] == 52428800
    row = first["kernels"][0]
    assert row["occupancy"]["blocks_per_sm"] == 3
    assert row["occupancy"]["limiting"] == ["registers"]
    assert row["profile"] == first["actions"][0]["profile"]
    assert first["actions"][0]["range"] == 1 and first["actions"][0]["action"] == 2
    assert row["stages"] == [
        dict(name="first", unit="rows", work=256),
        dict(name="last", unit="blocks", work=12),
    ]
    assert (
        other["actions"] == [] and other["kernels"][0]["occupancy"]["source"] == "model"
    )
    assert other["chip"]["l2"] == 50000000
    assert obj["comparisons"][0]["summary_us"]["base"] == [1, 1, 1]
    for pointer, expected in [
        ("chip/l2", "ncu"),
        ("chip/warp", "rated"),
        ("kernels/0/occupancy/limits/registers", "ncu"),
        ("kernels/0/stages/0/work", "manifest"),
        ("kernels/0/stages/1/work", "model"),
        ("actions/0/metrics/dram__bytes.sum", "ncu"),
    ]:
        assert experiment_v2.source_at(obj, "/reports/0/" + pointer) == expected


def test_synthetic_unknown_chip_and_unmatched_action(tmp_path, monkeypatch):
    path = pair(
        tmp_path, [("f", 1, 20)], [("f", 1, 10)], point={"n": 2}, gpu="unlisted"
    )
    spec = json.loads(path.read_text())
    spec["reports"][0]["ncu"] = "synthetic.ncu-rep"
    path.write_text(json.dumps(spec))
    monkeypatch.setattr(
        _ncu,
        "read_ncu",
        lambda *a, **kw: [
            dict(
                _ncu.read_action(synthetic_action(launch__grid_size=42)),
                range=0,
                action=0,
            )
        ],
    )
    report = nsight.import_manifest(path)["reports"][0]
    assert report["chip"] == {"name": "unlisted"}
    assert (
        "occupancy" not in report["kernels"][0]
        and "profile" not in report["kernels"][0]
    )


def test_synthetic_cli_dry_run_and_bounded_child(monkeypatch, capsys):
    log = []
    monkeypatch.setenv("NCU", "/bin/true")
    monkeypatch.setattr(guard, "require_idle", lambda: log.append("idle"))
    nsight.main(
        [
            "run",
            "--base",
            "python x.py '{M} {N}'",
            "--candidate",
            "python y.py {N}",
            "--point",
            "M=12,N=21",
            "--point",
            "M=4,N=5",
            "--rounds",
            "2",
            "--dry-run",
        ]
    )
    plan = json.loads(capsys.readouterr().out)
    assert len(plan) == 8 and not log
    entry, (systems, compute) = plan[0]
    assert systems == [
        _nsys.NSYS,
        "profile",
        "-t",
        "cuda,nvtx",
        "--cuda-graph-trace=node",
        "--sample=none",
        "--cpuctxsw=none",
        "-o",
        "base-0-1",
        "python",
        "x.py",
        "12 21",
    ]
    assert compute[0] == "/bin/true" and "LaunchStats" in compute
    assert compute[compute.index("--launch-count") + 1] == "8"
    assert entry["point"] == {"M": 12, "N": 21} and entry["round"] == 1

    class FakeJob:
        pid = 123

        def __init__(self, args, start_new_session):
            assert start_new_session
            log.append(args[0])

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def poll(self):
            return None

        def wait(self, timeout):
            log.append(timeout)
            if timeout == 10:
                raise subprocess.TimeoutExpired("synthetic", timeout)

    monkeypatch.setattr(guard, "_monitor", lambda: nullcontext(lambda pid: False))
    monkeypatch.setattr(subprocess, "Popen", FakeJob)
    monkeypatch.setattr(os, "killpg", lambda pid, sig: log.append((sig, pid)))
    monkeypatch.setattr(
        guard, "device_status", lambda: log.append("health") or {"foreign": 0}
    )
    with pytest.raises(subprocess.TimeoutExpired):
        guard.profile_command(compute, 0)
    assert log == [
        "idle",
        "/bin/true",
        (signal.SIGINT, 123),
        10,
        (signal.SIGKILL, 123),
        5,
        "health",
    ]


def test_synthetic_v1_board_roundtrip_all_programs(tmp_path):
    raw = told(Path(__file__).resolve().parents[2] / "desktop/examples/transpose")
    assert len({e["file"] for e in raw["experiments"]}) == 4
    path = tmp_path / "experiment.json"
    for before in raw["experiments"]:
        original = (
            Path(__file__).resolve().parents[2]
            / "desktop/examples/transpose"
            / before["source"]
        )
        direct = experiment_v2.read(original)
        assert direct["sweep"] == [{"n": n} for n in before["sweep"]]
        path.write_text(json.dumps(before))
        converted = experiment_v2.read(path)
        assert converted["sweep"] == [{"n": n} for n in before["sweep"]]
        assert converted["comparisons"]
        path.write_text(json.dumps(converted))
        assert experiment_v2.legacy_view(experiment_v2.read(path)) == before


def test_ncu_real_explicit_fixture_only():
    root = Path(__file__).resolve().parents[2]
    fixture = Path(__file__).parent / "fixtures/ade.ncu-rep"
    if not fixture.is_file():
        folder = root / "runs/ade-queue-1287/fixtures"
        paths = sorted(folder.glob("*/base-0-1.ncu-rep"))
        if not paths:
            pytest.skip("No project-owned .ncu-rep fixture")
        fixture = paths[0]
    actions = _ncu.read_ncu(fixture)
    trace = _nsys.read_nsys(fixture.with_suffix(".nsys-rep"))
    _ncu.profiles({}, trace.kernels, actions)
    assert any("profile" in k for k in trace.kernels)
    assert actions and all(
        a["name"] and "gpu__time_duration.sum" not in a["metrics"] for a in actions
    )


def test_synthetic_ncu_ambiguous_geometry_never_paired_by_order(tmp_path, monkeypatch):
    calls = [("f", 0, 100), ("f", 200, 250)]
    path = pair(tmp_path, calls, calls, point={"n": 512})
    spec = json.loads(path.read_text())
    for r in spec["reports"]:
        r.update(ncu="synthetic.ncu-rep")
        with closing(sqlite3.connect(tmp_path / r["nsys"])) as db:
            db.execute("UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET gridX=2 WHERE rowid=2")
            db.commit()
    path.write_text(json.dumps(spec))

    def fake(*args, **kwargs):
        return [
            dict(_ncu.read_action(synthetic_action(**metrics)), range=0, action=i)
            for i, metrics in enumerate(
                [
                    {"dram__bytes.sum": 0, "launch__grid_size": 6},
                    {"dram__bytes.sum": 123},
                ]
            )
        ]

    monkeypatch.setattr(_ncu, "read_ncu", fake)
    data = nsight.import_manifest(path)
    for r in data["reports"]:
        assert "profile" not in r["actions"][1]
        assert "profile" not in r["kernels"][0]
        assert r["kernels"][1]["profile"] == r["actions"][0]["profile"]
        assert "occupancy" not in r["kernels"][1]
    assert len(data["comparisons"]) == 2
    by_grid = {
        r["geometry"]["grid"][0]: experiment_v2.panel_data(data, i)
        for i, r in enumerate(data["comparisons"])
    }
    assert "counters" not in by_grid[4]
    assert by_grid[2]["counters"]["base"] == {"dram_bytes": 0}


def test_synthetic_sparse_memory_and_lazy_export(tmp_path):
    p = pair(tmp_path, [("a", 0, 2000)], [("a", 5000, 6000)], point={"n": 42})
    spec = json.loads(p.read_text())
    for r in spec["reports"]:
        r.update(lazy=True, bytes=2048, footprint=4096)
        with closing(sqlite3.connect(tmp_path / r["nsys"])) as conn:
            conn.execute("DROP TABLE CUPTI_ACTIVITY_KIND_MEMSET")
            conn.commit()
    p.write_text(json.dumps(spec))
    data = nsight.import_manifest(p)
    assert data["reports"][0]["missing_tables"] == [_nsys.SET]
    view = experiment_v2.panel_data(data, 0)
    assert view["effective_tb_s"] == dict(base=0.001024, candidate=0.002048)
    assert view["working_set"]["base"] == {"bytes": 4096, "capacity": 50000000}
    assert set(view["missing"]) == {"counters"}


def test_synthetic_explicit_range_nested_and_memory(tmp_path):
    ranges = [(1, 44, "outer n=512"), (9, 24, "inner")]
    calls = [("f", 200, 230), ("g", 300, 350), ("f", 360, 440)]
    p = pair(tmp_path, calls, calls, ranges=ranges)
    spec = json.loads(p.read_text())
    spec["range"] = "inner"
    for r in spec["reports"]:
        with closing(sqlite3.connect(tmp_path / r["nsys"])) as conn:
            conn.execute(
                "INSERT INTO CUPTI_ACTIVITY_KIND_MEMSET VALUES(99,199,0,3,1,?,16,0)",
                (PID,),
            )
            conn.commit()
    p.write_text(json.dumps(spec))
    data = nsight.import_manifest(p)
    assert data["reports"][0]["memory"][0]["bytes"] == 16
    (span,) = data["comparisons"]
    assert span["name"] == "inner" and span["summary_us"]["base"] == [0.15] * 3
    assert span["samples"]["base"][0]["duration_ns"] == 150
    spec["range"] = "wrong"
    p.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="No matching NVTX"):
        nsight.import_manifest(p)


def test_synthetic_ncu_sparse_axes_require_explicit_binding(tmp_path):
    p = pair(
        tmp_path,
        [("x", 1, 2), ("x", 3, 4)],
        [("y", 5, 6), ("y", 7, 8)],
        ranges=[(1, 12, "step n=2"), (13, 23, "step n=4")],
    )
    spec = json.loads(p.read_text())
    spec["reports"][0].update(footprint=16)
    p.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="explicit point"):
        nsight.import_manifest(p)
    for r in spec["reports"]:
        r.update(point={"n": 4})
    p.write_text(json.dumps(spec))
    data = nsight.import_manifest(p)
    assert data["sweep"] == [{"n": 4}]
    assert "kernel x → y" in data["comparisons"][0]["changes"]


def test_synthetic_shape_pairing_and_warmup(tmp_path):
    calls = [("x", 0, 900), ("x", 1000, 1900), ("x", 2000, 2200), ("x", 3000, 3400)]
    path = pair(tmp_path, calls, calls, point={"n": 512})
    spec = json.loads(path.read_text())
    for r in spec["reports"]:
        r.update(warmup=1)
        with closing(sqlite3.connect(tmp_path / r["nsys"])) as db:
            db.execute(
                "UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET gridX=8 WHERE rowid IN (2,4)"
            )
            db.commit()
    path.write_text(json.dumps(spec))
    rows = nsight.import_manifest(path)["comparisons"]
    assert {r["geometry"]["grid"][0]: r["summary_us"]["base"][0] for r in rows} == {
        4: 0.2,
        8: 0.4,
    }
    with closing(sqlite3.connect(tmp_path / spec["reports"][1]["nsys"])) as db:
        db.execute("UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET dynamicSharedMemory=256")
        db.commit()
    (row,) = nsight.import_manifest(path)["comparisons"]
    assert row["scope"] == "process" and "shared bytes 4224 → 4352" in row["changes"]


def test_synthetic_graph_launch_type_and_mangling(tmp_path):
    calls = [("float const*", 100 * i, 100 * i + 10) for i in range(4)]
    path = tmp_path / "synthetic-names.sqlite"
    synthetic(path, calls, api="cudaGraphLaunch")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO StringIds VALUES(200,'_Z1fPKf')")
        db.execute(
            "UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET mangledName=200, launchType=rowid-1"
        )
        db.commit()
    rows = _nsys.read_nsys(path).kernels
    assert [k["cooperative"] for k in rows] == [None, False, True, True]
    fake = synthetic_action(launch__grid_size=12)
    fake.NameBase_MANGLED = 1
    fake.NameBase_DEMANGLED = 2
    fake.name = lambda kind: "_Z1fPKf" if kind == 1 else "const float *"
    action = _ncu.read_action(fake)
    _ncu.profiles({}, rows, [action])
    assert all(r["profile"] == action["profile"] for r in rows)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE StringIds SET value='cudaLaunchKernelExC' WHERE id=1000")
        db.commit()
    assert _nsys.read_nsys(path).kernels[0]["cooperative"] is None


def test_synthetic_nvtx_cleanup_and_cli_bounds(monkeypatch):
    assert _nsys.range_label("a n=1 b") == ("a b", {"n": 1})
    assert _nsys.range_label("layer(n=1, m=2)")[0] == "layer"
    assert _nsys.range_label("layer(n=1, m=2) forward")[0] == "layer forward"
    monkeypatch.setenv("NCU", "/nonexistent/synthetic-ncu")
    with pytest.raises(FileNotFoundError, match="NCU"):
        list(nsight.capture_plan("a", "b", [{}]))
    monkeypatch.setenv("NCU", "/bin/true")
    _, (_, ncu) = next(
        nsight.capture_plan(
            "a",
            "b",
            [{}],
            launch_skip=6,
            launch_count=4,
            kernel="regex:^x",
            nvtx_include="scope/",
        )
    )
    assert ncu[1:10] == [
        "--launch-skip",
        "6",
        "--launch-count",
        "4",
        "-k",
        "regex:^x",
        "--nvtx",
        "--nvtx-include",
        "scope/",
    ]


def test_synthetic_interference_invalidates_decision(tmp_path, monkeypatch):
    spec = pair(tmp_path, [("x", 0, 60)], [("x", 0, 10)], point={"n": 1})
    data = json.loads(spec.read_text())
    data["reports"][1]["contaminated"] = True
    spec.write_text(json.dumps(data))
    (row,) = nsight.import_manifest(spec)["comparisons"]
    assert row["verdict"] == row["timing"] == "contaminated"
    monkeypatch.setattr(guard, "require_idle", lambda: None)
    monkeypatch.setattr(guard, "device_status", lambda: {"foreign": 0})
    monkeypatch.setattr(guard, "_monitor", lambda: nullcontext(lambda pid: True))
    record = guard.profile_command(["/bin/sleep", "0.12"], 3)
    assert record["contaminated"] and record["samples"] == 1


def test_synthetic_compact_event_roundtrip(tmp_path):
    calls = [("a" if j % 2 else "b", 1000 * j, 1000 * j + 100) for j in range(520)]
    path = pair(tmp_path, calls, calls, ranges=[(0, 6000, "step n=512")])
    expected = nsight.import_manifest(path)
    output = tmp_path / "synthetic-compact.json"
    nsight.main(["import", str(path), "-o", str(output)])
    raw = json.loads(output.read_text())
    assert raw["encoding"] == "launch-columns/1"
    assert len(raw["reports"][0]["plans"]) == 2
    assert len(raw["reports"][0]["events"]) == 520
    assert "samples" not in raw["comparisons"][0]
    assert experiment_v2.read(output) == expected


def test_synthetic_first_foreign_sample_interrupts_and_keeps_partial(
    tmp_path, monkeypatch
):
    from unittest.mock import Mock

    report = tmp_path / "synthetic.ncu-rep"
    report.write_bytes(b"synthetic incomplete report")
    child = Mock(pid=123, returncode=-signal.SIGINT)
    child.poll.return_value = None
    foreign = Mock(side_effect=[True, AssertionError("must stop on first sample")])
    stop = Mock()
    monkeypatch.setattr(guard, "require_idle", lambda: None)
    monkeypatch.setattr(guard, "_monitor", lambda: nullcontext(foreign))
    monkeypatch.setattr(guard, "device_status", lambda: {"foreign": 1})
    monkeypatch.setattr(guard, "_stop", stop)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: nullcontext(child))
    record = guard.profile_command(["ncu", "-o", str(report)], 5)
    stop.assert_called_once_with(child)
    child.wait.assert_not_called()
    assert record == dict(samples=1, contaminated=True)
    assert report.read_bytes() == b"synthetic incomplete report"
