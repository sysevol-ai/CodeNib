# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""CUDA evidence stays readable and reviewable without the GPU runtime."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException

from codenib.lens import cuda, impact, pair
from codenib.web import datapath

EXAMPLE = Path(__file__).parents[2] / "desktop/examples/transpose"


def evidence(name="padding"):
    return json.loads((EXAMPLE / f"measurements/h100-{name}.json").read_text())


def test_real_h100_comparisons_include_the_failed_idea_and_control(tmp_path):
    shutil.copytree(EXAMPLE / "kernels", tmp_path / "kernels")
    for name in ("padding", "register", "swizzle"):
        datapath.keep(tmp_path, name, evidence(name))
    view = datapath.told(tmp_path)
    assert not view["problems"]
    runs = {p["candidate"]["file"]: p for p in view["pairs"]}
    assert len(runs) == 3 and all(p["current"] for p in runs.values())
    gain = runs["kernels/padded.cu"]
    assert gain["skipped"] == ["negate"] and gain["verdict"] == "gain"
    assert [k["name"] for k in gain["kernels"]] == ["transpose", "transpose_scaled"]
    for k in gain["kernels"]:
        assert k["links"][0]["line"] == 8
        assert (
            k["base"]["counters"]["conflicts"] > k["candidate"]["counters"]["conflicts"]
        )
        assert k["wins"] == len(gain["sides"]) and k["step"]
    regression = runs["kernels/swizzled.cu"]
    assert regression["verdict"] == "regression"
    assert regression["kernels"][0]["points"][-1]["verdict"] == "overlap"
    control = runs["kernels/register.cu"]
    assert control["verdict"] == "no gain"
    assert all(k["base"]["sass"] == k["candidate"]["sass"] for k in control["kernels"])


@pytest.mark.parametrize(
    "after, expected",
    [
        ([5] * 5, "faster"),
        ([9.9] * 5, "overlap"),
        ([5] * 4 + [10], "overlap"),
        ([12] * 5, "slower"),
    ],
)
def test_point_needs_separation_and_margin(after, expected):
    point = pair.Point(
        side=512, repeats=16, base=[10] * 5, candidate=after, copy_us=[3] * 5
    )
    assert point.result()["verdict"] == expected


def test_a_single_regression_or_failure_blocks_overall_gain():
    raw = evidence()
    k = raw["kernels"][-1]
    p = k["points"][-1]
    p["candidate"] = [2 * max(p["base"])] * raw["runs"]
    raw["verdict"] = "gain"  # the reader always recomputes
    assert pair.Pair.model_validate(raw).result()["verdict"] == "regression"
    k["failed"] = "wrong answer"
    k["points"] = []
    assert pair.Pair.model_validate(raw).result()["verdict"] == "rejected"


def test_partial_checkpoint_survives_reopen_without_a_gain(tmp_path):
    raw = evidence()
    raw["complete"] = False
    raw["kernels"][0]["points"] = raw["kernels"][0]["points"][:2]
    raw["kernels"][1]["points"] = []
    folder = tmp_path / "measurements"
    folder.mkdir()
    path = folder / "test.json"
    cuda._publish(pair.Pair.model_validate(raw), path)
    (saved,) = datapath.told(tmp_path)["pairs"]
    assert saved["verdict"] == "incomplete" and len(saved["kernels"][0]["points"]) == 2
    assert saved["current"] is False
    raw["complete"] = True
    with pytest.raises(ValueError, match="Missing"):
        pair.Pair.model_validate(raw)
    cuda._publish(pair.Pair.model_validate(evidence()), path)
    assert datapath.told(tmp_path)["pairs"][0]["verdict"] == "gain"
    assert list(folder.iterdir()) == [path]


@pytest.mark.parametrize("problem", ["path", "nan", "sample", "order"])
def test_invalid_import_is_not_kept(tmp_path, problem):
    raw = evidence()
    if problem == "path":
        raw["base"]["file"] = "../other.cu"
    if problem == "nan":
        raw["kernels"][0]["points"][0]["base"][0] = float("nan")
    if problem == "sample":
        raw["kernels"][0]["points"][0]["copy_us"].pop()
    if problem == "order":
        raw["sides"].reverse()
    with pytest.raises(HTTPException, match="invalid CUDA pair"):
        datapath.keep(tmp_path, "bad", raw)
    assert not (tmp_path / "measurements").exists()


def test_source_anchor_expires_on_a_same_size_edit(tmp_path):
    shutil.copytree(EXAMPLE / "kernels", tmp_path / "kernels")
    datapath.keep(tmp_path, "result", evidence())
    assert datapath.told(tmp_path)["pairs"][0]["current"]
    path = tmp_path / "kernels/padded.cu"
    path.write_text(path.read_text().replace("[33]", "[32]"))
    assert not datapath.told(tmp_path)["pairs"][0]["current"]


def _build(name, *, lines=True):
    path = EXAMPLE / f"kernels/{name}.cu"
    location = json.dumps(str(path))
    items = []
    for key, line in (("transpose", 24), ("transpose_scaled", 29), ("negate", 37)):
        items.append(f".section .text.{key},x")
        if lines and key != "negate":
            items.append(
                f"//## File {location}, line 13 inlined at {location}, line {line}"
            )
        items.append("  /*0000*/ LDG R1;")
    return impact.project(
        path.read_text(), path, path.with_suffix(".cubin"), "\n".join(items)
    )


def test_graph_uses_both_compiler_maps_even_if_disassembly_is_unchanged():
    a, b = _build("tiled"), _build("padded", lines=False)
    plan = impact.affected(a, b)
    assert list(plan) == ["transpose", "transpose_scaled"]
    assert plan["transpose"][0]["side"] == "base"
    assert plan["transpose"][0]["line"] == 8
    assert plan["transpose_scaled"][0]["call"] == 29
    b.sass["negate"] = "changed"
    assert "negate" in impact.affected(a, b)


def test_unplaced_change_runs_all_entries_and_mismatched_entries_refuse():
    a, b = _build("tiled", lines=False), _build("padded", lines=False)
    assert impact.affected(a, b).keys() == a.sass.keys()
    b.sass.pop("negate")
    with pytest.raises(impact.CannotRun, match="same CUDA entries"):
        impact.affected(a, b)


def test_project_opt_in_does_not_authorize_other_paths(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.cu").touch()
    (tmp_path / "link.cu").symlink_to(EXAMPLE / "kernels/padded.cu")
    monkeypatch.delenv("CODENIB_CUDA_PROJECT", raising=False)
    assert datapath.cuda_files(tmp_path) == []
    monkeypatch.setenv("CODENIB_CUDA_PROJECT", str(tmp_path))
    assert datapath.cuda_files(tmp_path) == ["a.cu"]
    with pytest.raises(HTTPException):
        datapath.cuda_pair(tmp_path, "a.cu", "link.cu", False)


@pytest.mark.slow
def test_device_rejects_wrong_result_even_when_the_other_entry_is_correct(tmp_path):
    cp = pytest.importorskip("cupy")
    if (
        not shutil.which("nvcc")
        or not shutil.which("nvdisasm")
        or not cp.cuda.runtime.getDeviceCount()
    ):
        pytest.skip("Requires NVIDIA toolkit and GPU")
    source = (EXAMPLE / "kernels/padded.cu").read_text()
    (tmp_path / "a.cu").write_text(source)
    (tmp_path / "b.cu").write_text(
        source.replace("gain * tile[x][row]", "tile[x][row]")
    )
    report, path = cuda.run(
        Path("a.cu"), Path("b.cu"), 5, [512, 768, 1024], False, tmp_path
    )
    assert report.result()["verdict"] == "rejected"
    assert report.kernels[0].points and not report.kernels[1].points
    assert "67×41" in report.kernels[1].failed
    assert (tmp_path / path).is_file()
