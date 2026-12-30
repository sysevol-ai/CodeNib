# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a size sweep says of a changed kernel, without a GPU to run it on."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

from codenib.annotations import measuring
from codenib.annotations.measuring import as_it_is, can_measure, measure
from codenib.lens import sweep

BLUR = Path(__file__).parents[2] / "desktop/examples/blur/kernels"
NOW = (BLUR / "blur-one-read.metal").read_text()
BEFORE = (BLUR / "blur.metal").read_text()

#: Stands in for the Swift runner: times made up from what it is asked to run.
RUNNER = """import json, sys
from pathlib import Path
new = Path(sys.argv[1]).read_text()
old = Path(sys.argv[sys.argv.index("--against") + 1]).read_text()
if "BROKEN" in new:
    print("warning: something of the compiler's", file=sys.stderr)
    sys.exit("lens: the kernel does not compile: no such name")
gain = {"SLOW": (0.9, 1.2)}.get(new.split()[1], (1.0, 1.0))
def point(side, ns, over):
    n = side * side
    turns = [[ns * n / 1e9, ns * over * n / 1e9 * (1 + d / 100)] for d in range(-4, 5)]
    three = lambda x: {"best": x, "median": x, "worst": x}
    return {"side": side, "elements": n, "ns": three(ns * over),
            "before_ns": three(ns), "copy_ns": three(ns / 2), "turns": turns}
right = "WRONG" not in new
points = [point(64, 4, 1), point(512, 1, gain[0]), point(8192, 2, gain[1])]
if "--sides" in sys.argv:
    at = sys.argv[sys.argv.index("--sides") + 1].split(",")
    points = [one for one in points if str(one["side"]) in at]
    assert len(points) == len(at) == 2
print(json.dumps({"kernel": sys.argv[sys.argv.index("--function") + 1],
    "chip": "Stand-in",
    "answers": {"apart": 0 if right else 0.5, "most": 1, "broken": 0, "right": right},
    "points": points if right else []}))
"""


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "runner.py"
    script.write_text(RUNNER)
    monkeypatch.setenv(sweep.STAND_IN, shlex.join([sys.executable, str(script)]))
    # Tests that run beside this one have a GPU of their own.
    monkeypatch.setattr(measuring, "_gpu_lock", lambda: tmp_path / "gpu.lock")


def _change(root: Path, before: str, now: str) -> tuple:
    (root / "blur.metal").write_text(now)
    was, is_ = before.splitlines(), now.splitlines()
    hunk = {
        "path": "blur.metal",
        "header": f"@@ -1,{len(was)} +1,{len(is_)} @@",
        "lines": [f"-{line}" for line in was] + [f"+{line}" for line in is_],
    }
    return root, [hunk], [{"path": "blur.metal", "name": "blur"}]


def test_only_a_kernel_it_can_feed_is_offered():
    assert sweep.fits(NOW, "blur") and sweep.fits(BEFORE, "blur")
    assert not sweep.fits(NOW, "other")
    head = "kernel void k(texture2d<float, access::read> a [[texture(0)]], "
    out = "texture2d<float, access::write> b [[texture(1)]], "
    at = "uint2 p [[thread_position_in_grid]]) {}"
    assert sweep.fits(head + out + at, "k")
    assert not sweep.fits(head + out + "constant float &x [[buffer(0)]], " + at, "k")
    assert not sweep.fits(head + out + "sampler s [[sampler(0)]], " + at, "k")
    assert not sweep.fits(head + at, "k")
    assert not sweep.fits(
        head + out + "uint2 g [[threadgroup_position_in_grid]]) {}", "k"
    )
    assert not sweep.fits("kernel void k(device float *a [[buffer(0)]]) {}", "k")


def test_a_change_no_faster_is_told_as_such_at_two_sizes(tmp_path, runner):
    told = measure(*_change(tmp_path, BEFORE, NOW), {}, "Read each texel once")
    small, large = told["chips"]
    assert [one["name"] for one in told["chips"]] == [
        "Stand-in, 512×512",
        "Stand-in, 8192×8192",
    ]
    assert small["before"] == pytest.approx(512 * 512 / 1e6)
    assert large["limit"]["ms"] == pytest.approx(large["before"] / 2)
    (version,) = told["versions"]
    assert told["now"] == version["id"] and version["title"] == "Read each texel once"
    for chip in told["chips"]:
        result = version["on"][chip["id"]]
        assert result["saved"] == pytest.approx(0)
        assert result["range"][0] < 0 < result["range"][1]


def test_versions_stand_beside_each_other_and_one_goes_stale(tmp_path, runner):
    first = measure(*_change(tmp_path, BEFORE, NOW), {}, "one")
    slow = _change(tmp_path, BEFORE, "// SLOW\n" + NOW)
    second = measure(*slow, first, "two")
    assert [one["title"] for one in second["versions"]] == ["one", "two"]
    assert second["chips"] == first["chips"]
    saved = [one["saved"] for one in second["versions"][1]["on"].values()]
    assert saved == [pytest.approx(0.1), pytest.approx(-0.2)]
    # Measured again it is still the one version, and other code is neither.
    again = measure(*slow, second, "two")
    assert len(again["versions"]) == 2
    assert as_it_is(again, slow[1])["now"] == again["versions"][1]["id"]
    other = _change(tmp_path, BEFORE, "// OTHER\n" + NOW)[1]
    assert as_it_is(again, other)["now"] == ""


def test_a_wrong_answer_is_not_timed(tmp_path, runner):
    wrong = measure(*_change(tmp_path, BEFORE, "// WRONG\n" + NOW), {}, "one")
    (result,) = wrong["versions"][0]["on"].values()
    assert result["state"] == "wrong" and "0.5" in result["note"]
    # Once another is timed, it is wrong at each of its sizes.
    both = measure(*_change(tmp_path, BEFORE, NOW), wrong, "two")
    assert len(both["chips"]) == 2
    first = both["versions"][0]["on"]
    assert {first[chip["id"]]["state"] for chip in both["chips"]} == {"wrong"}


def test_what_stops_it_is_said_in_its_own_words(tmp_path, runner):
    with pytest.raises(sweep.CannotRun, match="^The kernel does not compile: no such"):
        measure(*_change(tmp_path, BEFORE, "// BROKEN\n" + NOW), {}, "")


def test_nothing_is_offered_off_a_mac(tmp_path, monkeypatch):
    monkeypatch.delenv(sweep.STAND_IN, raising=False)
    monkeypatch.setattr(sweep.platform, "system", lambda: "Linux")
    change = _change(tmp_path, BEFORE, NOW)
    assert can_measure(*change) == []
    with pytest.raises(sweep.CannotRun, match="on a Mac only"):
        measure(*change, {}, "")
    monkeypatch.setattr(sweep.platform, "system", lambda: "Darwin")
    assert can_measure(*change) == ["blur"]


def test_the_runner_is_shipped():
    assert sweep.RUNNER.is_file()
    text = (Path(__file__).parents[2] / "pyproject.toml").read_text()
    assert '"codenib.lens" = ["*.swift"]' in text
