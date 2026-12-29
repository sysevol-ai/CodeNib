# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Each line of a changed kernel says which memory it goes to."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from codenib.annotations.data_path import data_path

#: A softmax as Metal kernels are written: a pass that writes what it reads
#: back in a third one, with a threadgroup sum between.
METAL = """#include <metal_stdlib>
using namespace metal;

struct args_t { int n; float scale; };

template<typename T>
kernel void kernel_soft_max(
        constant args_t & args,
        device const char * src0,
        device       char * dst,
        threadgroup float * buf [[threadgroup(0)]],
        uint tpitg[[thread_position_in_threadgroup]],
        uint tptg[[threads_per_threadgroup]]) {
    device const float * psrc = (device const float *) src0;
    device       float * pdst = (device       float *) dst;

    float top = -INFINITY;
    for (int i = tpitg; i < args.n; i += tptg) {
        top = max(top, psrc[i]*args.scale); // first pass
    }

    buf[tpitg] = top;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    top = buf[0];

    float sum = 0.0f;
    for (int i = tpitg; i < args.n; i += tptg) {
        const float e = exp(psrc[i]*args.scale - top); // second pass
        sum += e;
        pdst[i] = e;
    }

    for (int i = tpitg; i < args.n; i += tptg) {
        pdst[i] /= sum; // third pass
    }
}

template [[host_name("kernel_soft_max_f32")]] kernel soft_max_t kernel_soft_max<float>;
"""

CUDA = {
    "src/tile.h": """#pragma once
#include <cute/tensor.hpp>

struct Params {
    float *out_ptr;
    const float *in_ptr;
    int n;
};

// Staged through shared memory by one kernel, straight to memory by another.
template <typename From, typename To>
__forceinline__ __device__ void put(From const &from, To &to) {
    for (int m = 0; m < 8; ++m) {
        cute::copy(from(_, m), to(_, m));
    }
}

__device__ float twice(const float *row, int i) {
    float x = row[i];
    __syncthreads();
    return x + row[i];
}
""",
    "src/run.cu": """#include "tile.h"

template <typename Layout>
__global__ void staged(Params params) {
    extern __shared__ char smem_[];
    Tensor tIgI = make_tensor(make_gmem_ptr(params.in_ptr), Layout{});
    Tensor tIsI = make_tensor(make_smem_ptr(reinterpret_cast<float *>(smem_)), Layout{});
    put(tIgI, tIsI);
}

template <typename Layout>
__global__ void straight(Params params) {
    Tensor tIgI = make_tensor(make_gmem_ptr(params.in_ptr), Layout{});
    Tensor tOgO = make_tensor(make_gmem_ptr(params.out_ptr), Layout{});
    put(tIgI, tOgO);
}

__global__ void sums(const float *x, float *y) {
    int i = threadIdx.x;
    y[i] = twice(x, i);
}

void run(Params p) {
    staged<L><<<1, 1>>>(p);
    straight<L><<<1, 1>>>(p);
    sums<<<1, 1>>>(p.in_ptr, p.out_ptr);
}
""",
}


def _repo(root: Path, files: dict) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "."], [*who, "commit", "-qm", "one"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def _edit(root: Path, name: str, old: str, new: str) -> list:
    """Edits a file, and gives the hunks as a review would."""

    from codenib.web.uncommitted import changes

    path = root / name
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")
    return changes(str(root), "HEAD")["hunks"]


def _line(root: Path, name: str, text: str) -> int:
    lines = (root / name).read_text(encoding="utf-8").split("\n")
    return next(i for i, had in enumerate(lines, start=1) if text in had)


def _moves(fn: dict) -> dict:
    return {
        line["line"]: [
            (move["way"], "/".join(move["memory"]), move["what"])
            for move in line["moves"]
        ]
        for line in fn["lines"]
    }


@pytest.fixture
def metal(tmp_path: Path) -> Path:
    return _repo(tmp_path, {"soft_max.metal": METAL})


@pytest.fixture
def cuda(tmp_path: Path) -> Path:
    return _repo(tmp_path, CUDA)


def test_each_line_of_a_metal_kernel_names_its_memory(metal):
    hunks = _edit(metal, "soft_max.metal", "sum = 0.0f", "sum = 0.f")
    found = data_path(metal, hunks)

    (fn,) = found["functions"]
    at = lambda text: _line(metal, "soft_max.metal", text)  # noqa: E731
    assert fn["name"] == "kernel_soft_max"
    assert fn["line"] == at("kernel void")
    assert fn["memories"] == ["threadgroup", "constant", "device"]
    assert _moves(fn) == {
        at("// first pass"): [("in", "device", "psrc[i]")],
        at("buf[tpitg] = top"): [("out", "threadgroup", "buf[tpitg]")],
        at("top = buf[0]"): [("in", "threadgroup", "buf[0]")],
        at("// second pass"): [("in", "device", "psrc[i]")],
        at("pdst[i] = e"): [("out", "device", "pdst[i]")],
        at("// third pass"): [
            ("in", "device", "pdst[i]"),
            ("out", "device", "pdst[i]"),
        ],
    }
    assert fn["unread"] == [] and found["whole"]


def test_a_read_of_what_was_read_or_written_before_names_the_line(metal):
    hunks = _edit(metal, "soft_max.metal", "sum = 0.0f", "sum = 0.f")
    (fn,) = data_path(metal, hunks)["functions"]
    at = lambda text: _line(metal, "soft_max.metal", text)  # noqa: E731

    assert [
        (one["line"], one["what"], one["first"]["way"], one["first"]["line"])
        for one in fn["again"]
    ] == [
        (at("// second pass"), "psrc[i]", "in", at("// first pass")),
        (at("// third pass"), "pdst[i]", "out", at("pdst[i] = e")),
    ]
    # They were there before the change, which did not touch them.
    assert not any(one.get("new") for one in fn["again"])


def test_a_change_says_which_repeated_reads_it_added_and_took_out(metal):
    hunks = _edit(
        metal,
        "soft_max.metal",
        "pdst[i] /= sum; // third pass",
        "pdst[i] = exp(psrc[i]*args.scale - top)/sum; // third pass",
    )
    found = data_path(metal, hunks)

    (fn,) = found["functions"]
    new = [one for one in fn["again"] if one.get("new")]
    third = _line(metal, "soft_max.metal", "// third pass")
    assert [(one["line"], one["what"]) for one in new] == [(third, "psrc[i]")]
    assert [(one["what"], one["way"]) for one in found["gone"]] == [("pdst[i]", "out")]
    # The line it took out says where it went, in the numbers of before.
    (was,) = found["before"]["soft_max.metal"]
    assert was["line"] == third
    assert [move["way"] for move in was["moves"]] == ["in", "out"]


def test_a_file_edited_after_the_change_was_made_is_named(metal):
    old, new = "pdst[i] /= sum; // third pass", "pdst[i] = 0; // third pass"
    hunks = _edit(metal, "soft_max.metal", old, new)
    assert data_path(metal, hunks)["edited_since"] == []

    path = metal / "soft_max.metal"
    path.write_text("// Its first line now.\n" + path.read_text(encoding="utf-8"))
    found = data_path(metal, hunks)
    assert found["edited_since"] == ["soft_max.metal"]
    # The lines are those of the file, so its marks do not fit the hunks.
    third = _line(metal, "soft_max.metal", "// third pass")
    assert _moves(found["functions"][0])[third] == [("out", "device", "pdst[i]")]


def test_an_element_that_is_not_the_same_is_not_said_to_be(metal):
    # Another start, another step, a condition: none of them is the same range.
    for old, new in (
        ("float sum = 0.0f;\n    for (int i = tpitg;", "for (int i = tpitg + 1;"),
        ("exp(psrc[i]*", "exp(psrc[i + 1]*"),
    ):
        hunks = _edit(metal, "soft_max.metal", old, new)
        (fn,) = data_path(metal, hunks)["functions"]
        assert "psrc" not in " ".join(one["what"] for one in fn["again"])
        subprocess.run(["git", "checkout", "-q", "."], cwd=metal, check=True)


def test_a_loop_that_may_end_early_is_not_the_same_range(metal):
    hunks = _edit(
        metal,
        "soft_max.metal",
        "args.scale); // first pass",
        "args.scale); // first pass\n        if (top > 100) break;",
    )
    (fn,) = data_path(metal, hunks)["functions"]
    assert "psrc[i]" not in [one["what"] for one in fn["again"]]


def test_which_memory_a_shared_function_goes_to_depends_on_its_caller(cuda):
    hunks = _edit(cuda, "src/tile.h", "m < 8", "m < 16")
    (fn,) = data_path(cuda, hunks)["functions"]

    assert fn["name"] == "put" and sorted(fn["kernels"]) == ["staged", "straight"]
    ((read, wrote),) = [line["moves"] for line in fn["lines"]]
    assert (read["way"], read["memory"]) == ("in", ["global"])
    assert "in" not in read
    assert (wrote["way"], wrote["memory"]) == ("out", ["shared", "global"])
    assert wrote["in"] == {"shared": ["staged"], "global": ["straight"]}


def test_a_function_is_read_through_the_kernel_that_calls_it(cuda):
    hunks = _edit(cuda, "src/tile.h", "float x = row[i];", "const float x = row[i];")
    (fn,) = data_path(cuda, hunks)["functions"]
    (one,) = fn["again"]
    assert one["what"] == "row[i]" and one["memory"] == "global"
    assert one["first"]["line"] == _line(cuda, "src/tile.h", "float x = row[i]")
    assert one["kernels"] == ["sums"]


def test_what_cannot_be_followed_is_counted_and_not_guessed(cuda):
    hunks = _edit(
        cuda,
        "src/run.cu",
        "y[i] = twice(x, i);",
        "y[i] = twice(x, i);\n    somewhere_else(x, i);",
    )
    (fn,) = data_path(cuda, hunks)["functions"]
    line = _line(cuda, "src/run.cu", "somewhere_else")
    assert fn["unread"] == [line]
    assert line not in _moves(fn)


def test_a_function_no_kernel_runs_says_only_what_it_names(tmp_path):
    root = _repo(
        tmp_path,
        {
            "a.metal": """void load(device const float * x, thread float & r, uint i) {
    r = x[i];
}

kernel void other(device float * y) {
    y[0] = 1;
}
"""
        },
    )
    hunks = _edit(root, "a.metal", "r = x[i];", "r = x[i + 1];")
    (fn,) = data_path(root, hunks)["functions"]
    assert fn["kernels"] == []
    assert _moves(fn) == {2: [("in", "device", "x[i + 1]")]}


def test_a_change_without_kernels_has_nothing_to_say(tmp_path):
    root = _repo(tmp_path, {"a.py": "x = 1\n", "b.cpp": "int f() { return 1; }\n"})
    hunks = _edit(root, "b.cpp", "return 1", "return 2")
    assert data_path(root, hunks) == {
        "functions": [],
        "before": {},
        "gone": [],
        "edited_since": [],
        "whole": True,
    }


def test_the_command_says_it_in_a_terminal_and_as_json(metal, capsys):
    from codenib.cli import build_parser

    _edit(
        metal,
        "soft_max.metal",
        "pdst[i] /= sum; // third pass",
        "pdst[i] = exp(psrc[i]*args.scale - top)/sum; // third pass",
    )
    ask = ["kernels", "--memory", "--repo", str(metal)]
    args = build_parser().parse_args(ask)
    assert args.handler(args) == 0
    said = capsys.readouterr().out
    first = _line(metal, "soft_max.metal", "// first pass")
    assert f"line {first} read it before, new" in said
    assert "kernel_soft_max no longer reads pdst[i] back from device memory" in said

    args = build_parser().parse_args([*ask, "--json"])
    assert args.handler(args) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["memory"]["functions"][0]["name"] == "kernel_soft_max"
    # Only what was asked for: the list alone stays as it was.
    args = build_parser().parse_args([*ask[:1], *ask[2:], "--json"])
    assert args.handler(args) == 0
    assert "memory" not in json.loads(capsys.readouterr().out)


def test_a_line_taken_out_keeps_the_number_the_review_gives_it(metal):
    path = metal / "soft_max.metal"
    third = _line(metal, "soft_max.metal", "// third pass")
    # Two lines someone else's commit put above, which the change came with.
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        "float sum = 0.0f;", "// one\n    // two\n    float sum = 0.0f;"
    )
    text = text.replace("pdst[i] /= sum; // third pass", "dst[i] = 0;\n        // done")
    path.write_text(text, encoding="utf-8")
    own = [
        {
            "path": "soft_max.metal",
            "header": f"@@ -{third} +{third + 2},2 @@",
            "lines": [
                "-        pdst[i] /= sum; // third pass",
                "+        dst[i] = 0;",
                "+        // done",
            ],
        }
    ]
    found = data_path(metal, own)
    (was,) = found["before"]["soft_max.metal"]
    assert was["line"] == third
    assert [move["what"] for move in was["moves"]] == ["pdst[i]", "pdst[i]"]
