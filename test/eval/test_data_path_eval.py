# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The data path eval's own parts: its cases, its prompt and its scoring."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from codenib.eval.experiments.data_path import run
from codenib.web import datapath

CASES = sorted(p for p in run.CASES.iterdir() if (p / "case.json").is_file())


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_a_case_is_held_up_where_it_says(case: Path, tmp_path: Path):
    shutil.copy(case / "kernel.py", tmp_path / "kernel.py")
    measured = run.measure(case, tmp_path, "baseline")
    told = json.loads((case / "case.json").read_text())
    part = run.tightest(measured)
    # The seeded stage sets the speed by a wide margin, and the answer is right.
    assert part["name"] == told["stage"] and part["used"] > 0.6
    assert measured["error"]["value"] <= measured["error"]["limit"]
    # What it prints is a measurement the Data path screen reads.
    assert datapath.read_one(measured, "baseline")["path"][0]["name"]


def test_the_path_arm_says_what_the_screen_would():
    measured = {
        "kernel": "blur 3x3",
        "chip": "arm64",
        "version": {"name": "baseline"},
        "error": {"value": 0.0, "limit": 1e-9},
        "path": [
            {"name": "weights", "used": 0.01},
            {
                "name": "gather",
                "used": 0.94,
                "of": "the time",
                "at": [{"file": "kernel.py", "line": 30, "end": 42}],
            },
        ],
    }
    said = run.about(measured, "measurements/baseline.json")
    assert "held up at gather: it is 94% of the time in" in said
    assert "@kernel.py (line 30 to 42)" in said
    assert '"from": "baseline"' in said and "within 1e-09" in said


def test_only_a_function_that_does_something_else_counts_as_changed():
    before = "def a(x):\n    return x + 1\n\n\ndef b(x):\n    return x\n"
    after = (
        "def a(x):\n    # the same\n    return x + 1\n\n\n"
        "def b(x):\n    return x * 1\n\n\ndef c():\n    pass\n"
    )
    assert run.changed(before, after) == ["b", "c"]
    assert run.changed(before, "def broken(:") == ["a", "b"]


def test_speed_is_summed_over_right_answers_only():
    rows = [
        {
            "arm": "path",
            "right": True,
            "faster": 3.0,
            "aimed": True,
            "beside": 0,
            "seconds": 9,
        },
        {
            "arm": "path",
            "right": False,
            "faster": 50.0,
            "aimed": True,
            "beside": 2,
            "seconds": 5,
        },
        {"arm": "request", "right": None, "faster": None, "aimed": False, "seconds": 1},
    ]
    arms = run.summed(rows)
    assert arms["path"] == {
        "runs": 2,
        "right": 1,
        "aimed": 2,
        "beside": 2,
        "faster_median": 3.0,
        "seconds_median": 7.0,
    }
    assert arms["request"]["faster_median"] is None
