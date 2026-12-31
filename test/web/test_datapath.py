# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measurements of a kernel's data path, laid beside each other."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from codenib.lens import sweep as lens
from codenib.web import datapath


def measured(name: str, used: dict, ms: float, **more) -> dict:
    version = {"name": name, **more.pop("version", {})}
    return {
        "schema": datapath.SCHEMA,
        "kernel": "conv3x3",
        "chip": more.pop("chip", "Apple M3 Max"),
        "version": version,
        "speed": {"value": ms, "unit": "ms"},
        "path": [
            {"name": part, "used": share, "at": "kernels/conv.metal:42-44"}
            for part, share in used.items()
        ],
        **more,
    }


def put(root: Path, name: str, content) -> None:
    folder = root / datapath.PATHS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(content))


def test_the_fullest_part_is_the_tightest_and_of_equals_the_first():
    parts = datapath.read_one(
        measured("v", {"VRAM": 0.9, "L2": 0.9, "Compute": 0.4}, 10), "f"
    )["path"]
    assert datapath.tightest(parts) == "vram"


def test_versions_are_set_against_the_one_they_came_from(tmp_path: Path):
    put(
        tmp_path,
        "a.json",
        [
            measured(
                "baseline",
                {"VRAM": 0.94, "L2": 0.6, "Compute": 0.38},
                50,
                environment={"driver": "1.0"},
            ),
            measured(
                "one read",
                {"VRAM": 0.55, "L2": 0.81, "Compute": 0.62},
                40,
                version={"from": "baseline", "aims": "VRAM", "aim": "read once"},
                environment={"driver": "1.1"},
            ),
        ],
    )
    told = datapath.told(tmp_path)
    assert told["problems"] == []
    [kernel] = told["kernels"]
    [chip] = kernel["chips"]
    base, after = chip["versions"]
    assert base["tightest"] == "vram" and base["against"] == ""
    assert after["against"] == "baseline"
    assert after["faster"] == pytest.approx(1.25)
    assert after["tightest"] == "l2" and after["moved_from"] == "vram"
    assert after["aimed"] == {"id": "vram", "before": 0.94, "after": 0.55}
    assert after["changed"] == ["driver"]
    assert after["path"][0]["at"] == [
        {"file": "kernels/conv.metal", "line": 42, "end": 44, "why": ""}
    ]
    assert [p["id"] for p in chip["parts"]] == ["vram", "l2", "compute"]


def test_a_higher_speed_can_be_the_better_one():
    now = {"value": 30.0, "unit": "GB/s", "better": "higher"}
    before = {"value": 20.0, "unit": "GB/s", "better": "higher"}
    assert datapath._faster(now, before) == pytest.approx(1.5)
    assert datapath._faster(now, {**before, "unit": "ms"}) is None


def test_each_chip_keeps_its_own_versions(tmp_path: Path):
    put(tmp_path, "mac.json", measured("baseline", {"VRAM": 0.9}, 50))
    put(
        tmp_path,
        "server.json",
        measured("baseline", {"VRAM": 0.4, "L2": 0.95}, 12, chip="NVIDIA H100"),
    )
    [kernel] = datapath.told(tmp_path)["kernels"]
    assert [c["chip"] for c in kernel["chips"]] == ["Apple M3 Max", "NVIDIA H100"]
    assert [c["versions"][0]["tightest"] for c in kernel["chips"]] == ["vram", "l2"]


def test_a_version_never_stands_before_the_one_it_came_from(tmp_path: Path):
    put(
        tmp_path,
        "a.json",
        [
            measured("later", {"VRAM": 0.5}, 40, version={"from": "baseline"}),
            measured("baseline", {"VRAM": 0.9}, 50),
        ],
    )
    [chip] = datapath.told(tmp_path)["kernels"][0]["chips"]
    assert [v["name"] for v in chip["versions"]] == ["baseline", "later"]
    assert chip["versions"][1]["faster"] == pytest.approx(1.25)


@pytest.mark.parametrize(
    "change, said",
    [
        ({"path": []}, "no path"),
        ({"chip": ""}, "which chip"),
        ({"schema": "codenib.datapath/9"}, "schema"),
        ({"path": [{"name": "VRAM", "used": 94}]}, "0 to 1"),
        ({"path": [{"name": "VRAM", "used": 0.5, "at": "../x.c:1"}]}, "inside"),
        ({"path": [{"name": "A", "used": 0.5}, {"name": "a", "used": 0.1}]}, "both"),
    ],
)
def test_a_file_that_does_not_read_says_why(tmp_path: Path, change: dict, said: str):
    put(tmp_path, "bad.json", {**measured("v", {"VRAM": 0.5}, 10), **change})
    put(tmp_path, "good.json", measured("v", {"VRAM": 0.5}, 10))
    (tmp_path / datapath.PATHS_DIR / "broken.json").write_text("{")
    told = datapath.told(tmp_path)
    assert len(told["kernels"]) == 1
    problems = {p["file"]: p["problem"] for p in told["problems"]}
    assert said in problems["measurements/bad.json"]
    # What is not a measurement is the project's own business.
    assert "measurements/broken.json" not in problems


def test_nothing_measured_is_nothing_told(tmp_path: Path):
    assert datapath.told(tmp_path) == {
        "folder": "measurements",
        "schema": datapath.SCHEMA,
        "sweeps": [],
        "kernels": [],
        "problems": [],
    }


def test_a_chosen_file_is_checked_and_kept_beside_the_others(tmp_path: Path):
    one = measured("baseline", {"VRAM": 0.9}, 50)
    kept = datapath.keep(tmp_path, "My Trace.json", one)
    assert kept == {
        "file": "measurements/my-trace.json",
        "kernel": "conv3x3",
        "count": 1,
    }
    again = datapath.keep(tmp_path, "My Trace.json", one)
    assert again["file"] == "measurements/my-trace-2.json"
    with pytest.raises(HTTPException) as refused:
        datapath.keep(tmp_path, "x.json", {"schema": datapath.SCHEMA, "kernel": "k"})
    assert refused.value.status_code == 422
    assert len(list((tmp_path / datapath.PATHS_DIR).iterdir())) == 2


def test_a_worktree_adds_the_versions_only_it_has(tmp_path: Path):
    import subprocess

    def git(cwd: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t"]
            + ["-c", "commit.gpgsign=false", *args],
            check=True,
            capture_output=True,
        )

    root = tmp_path / "k"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    put(root, "base.json", measured("baseline", {"VRAM": 0.9, "L2": 0.5}, 50))
    put(root, "other.json", {"rows": [1, 2]})
    git(root, "add", ".")
    git(root, "commit", "-qm", "init")
    tree = tmp_path / "k-fast"
    git(root, "worktree", "add", "-q", "-b", "fast", str(tree))
    put(
        tree,
        "fast.json",
        measured(
            "one read", {"VRAM": 0.5, "L2": 0.8}, 40, version={"from": "baseline"}
        ),
    )
    told = datapath.told(root)
    assert told["problems"] == []
    [chip] = told["kernels"][0]["chips"]
    base, fast = chip["versions"]
    assert (base["at"], base["branch"]) == ("", "")
    assert (fast["at"], fast["branch"]) == (str(tree), "fast")
    assert fast["faster"] == pytest.approx(1.25) and fast["moved_from"] == "vram"


# ---------- sweeps ----------

REPO = Path(__file__).parents[2]
# Synthetic shapes live only in tests. The upstream Mac JSON was not tracked.
EXAMPLE = Path(__file__).parent / "fixtures/datapath"


def _measured(name: str) -> dict:
    return json.loads((EXAMPLE / name).read_text())


def test_a_sweep_says_where_an_element_comes_to_cost_more():
    from codenib.lens import sweep as lens

    base = lens.read(_measured("blur-baseline-sweep.json"))
    found = lens.found(base)
    # Cheapest at 8 MB, about twice as dear from 64 MB on.
    assert found["floor"]["bytes"] == 8 * 2**20
    assert found["step"]["from"] == 8 * 2**20 and 1.8 < found["step"]["times"] < 2.6
    # Below the step the kernel's own work shows; above it, it runs like a copy.
    assert found["small"]["own_work"] and not found["large"]["own_work"]
    assert found["start"]["bytes"] < found["floor"]["bytes"]


def test_a_version_no_faster_than_the_runs_differ_is_called_the_same():
    from codenib.lens import sweep as lens

    base = lens.read(_measured("blur-baseline-sweep.json"))
    one = lens.read(_measured("blur-one-read-sweep.json"))
    told = lens.against(one, base)
    assert told["against"] == "baseline"
    assert told["small"]["same"] and told["large"]["same"]
    twice = json.loads(json.dumps(one))
    for point in twice["points"]:
        point["ns"] = {k: v / 2 for k, v in point["ns"].items()}
    fast = lens.against(twice, base)
    assert not fast["small"]["same"] and 1.9 < fast["small"]["faster"] < 2.1


def test_a_flat_sweep_has_no_step():
    from codenib.lens import sweep as lens

    flat = {
        "schema": "codenib.sweep/1",
        "kernel": "k",
        "chip": "c",
        "points": [{"bytes": 2**n, "ns": 1.0 + n / 1000} for n in range(10, 20)],
    }
    found = lens.found(lens.read(flat))
    assert "step" not in found and "large" not in found


@pytest.mark.parametrize(
    "change, why",
    [
        ({"points": []}, "three"),
        ({"chip": ""}, "chip"),
        ({"points": [{"bytes": 1, "ns": -1}] * 3}, "not a time"),
        ({"points": [{"ns": 1}] * 3}, "bytes"),
    ],
)
def test_a_sweep_that_does_not_read_says_why(change, why):
    from codenib.lens import sweep as lens

    with pytest.raises(lens.Unreadable, match=why):
        lens.read({**_measured("blur-baseline-sweep.json"), **change})


def test_sweeps_are_told_with_the_measurements(tmp_path: Path):
    folder = tmp_path / "measurements"
    folder.mkdir()
    for name in ("blur-baseline-sweep.json", "blur-one-read-sweep.json"):
        (folder / name).write_text((EXAMPLE / name).read_text())
    (folder / "bad-sweep.json").write_text('{"schema": "codenib.sweep/1"}')
    told = datapath.told(tmp_path)
    (kernel,) = told["sweeps"]
    (chip,) = kernel["chips"]
    assert kernel["kernel"] == "blur" and chip["chip"] == "Apple M6"
    assert [v["name"] for v in chip["versions"]] == ["baseline", "one read"]
    assert chip["versions"][1]["against"]["small"]["same"]
    assert chip["versions"][0]["found"]["step"]
    assert [p["file"] for p in told["problems"]] == ["measurements/bad-sweep.json"]


def test_the_sweep_says_why_it_cannot_run_off_a_mac(tmp_path: Path, monkeypatch):
    from codenib.lens import sweep as lens

    monkeypatch.setattr(lens.platform, "system", lambda: "Linux")
    with pytest.raises(lens.CannotRun, match="on a Mac"):
        lens.run(tmp_path / "k.metal")


def _stub_sweep(monkeypatch, pause: str = "0") -> None:
    stub = REPO / "desktop/app/tools/stub-sweep.py"
    recorded = EXAMPLE / "blur-baseline-sweep.json"
    monkeypatch.setenv("CODENIB_SWEEP_PROGRAM", f"{sys.executable} {stub} {recorded}")
    monkeypatch.setenv("STUB_SWEEP_PAUSE", pause)


def test_a_sweep_is_heard_point_by_point(tmp_path, monkeypatch):
    _stub_sweep(monkeypatch)
    heard = []
    sweep = lens.run(
        tmp_path / "k.metal", name="again", heard=lambda w, v: heard.append((w, v))
    )
    assert heard[0][0] == "sizes" and len(heard[0][1]) == len(sweep["points"])
    assert [v for w, v in heard if w == "point"] == sweep["points"]
    assert sweep["version"] == {"name": "again"}


def test_a_runner_that_fails_says_its_last_word(tmp_path, monkeypatch):
    script = tmp_path / "bad.py"
    script.write_text("import sys; sys.stderr.write('no such kernel\\n'); sys.exit(2)")
    monkeypatch.setenv("CODENIB_SWEEP_PROGRAM", f"{sys.executable} {script}")
    with pytest.raises(lens.CannotRun, match="no such kernel"):
        lens.run(tmp_path / "k.metal")


@pytest.mark.parametrize(
    "error, says",
    [(PermissionError(13, "Permission denied"), "denied"), (KeyError("x"), "stopped")],
)
def test_a_sweep_that_cannot_be_kept_ends(tmp_path, monkeypatch, error, says):
    """One said to run on would be waited for, and refuse every next one."""

    import subprocess
    import time

    def full(*_):
        raise error

    _stub_sweep(monkeypatch)
    monkeypatch.setattr(datapath, "keep", full)
    monkeypatch.setattr(datapath.threading, "excepthook", lambda _: None)
    (tmp_path / "blur.metal").write_text("// a kernel\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for _ in range(2):
        datapath.sweep(tmp_path, "blur.metal", "baseline", "")
        until = time.monotonic() + 20
        while datapath.sweeping(tmp_path)["state"] == "running":
            assert time.monotonic() < until, "it never ended"
            time.sleep(0.02)
        stands = datapath.sweeping(tmp_path)
        assert stands["state"] == "failed" and says in stands["error"]


def test_the_service_says_how_a_sweep_stands(tmp_path, monkeypatch):
    import subprocess
    import time

    _stub_sweep(monkeypatch, "0.02")
    root = tmp_path / "project"
    (root / "kernels").mkdir(parents=True)
    (root / "kernels/blur.metal").write_text("// a kernel\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    assert datapath.sweeping(root) == {"state": "none"}
    began = datapath.sweep(root, "kernels/blur.metal", "baseline", "")
    assert began["state"] == "running"
    with pytest.raises(HTTPException) as twice:
        datapath.sweep(root, "kernels/blur.metal", "other", "")
    assert twice.value.status_code == 409
    for _ in range(200):
        stands = datapath.sweeping(root)
        if stands["state"] != "running":
            break
        time.sleep(0.05)
    assert stands["state"] == "done", stands
    assert stands["kept"] == "measurements/blur-baseline-sweep.json"
    assert len(stands["points"]) == len(stands["sizes"]) > 5
    assert datapath.told(root)["sweeps"][0]["kernel"] == "blur"
