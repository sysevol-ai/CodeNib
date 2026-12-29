# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measurements of a kernel's data path, laid beside each other."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import HTTPException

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
