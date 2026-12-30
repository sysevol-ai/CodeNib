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


def _cuda(root: Path, load: str, run: str) -> dict:
    """What is said of ``load.cuh`` after a change to its lines that end in
    ``// edited``, by function, where ``run`` is what the one kernel does."""

    files = {
        "load.cuh": load,
        "run.cu": '#include "load.cuh"\n\n'
        "__global__ void work(const float *x, float *y, int n) {\n"
        "    extern __shared__ float tile[];\n"
        f"    {run}\n}}\n\n"
        "void start(float *x, float *y, int n) {\n    work<<<1, 1>>>(x, y, n);\n}\n",
    }
    _repo(root, files)
    path = root / "load.cuh"
    path.write_text(load.replace("// edited", "// was edited"), encoding="utf-8")
    from codenib.web.uncommitted import changes

    found = data_path(root, changes(str(root), "HEAD")["hunks"])
    return {fn["name"]: fn for fn in found["functions"]}


def _seen(root: Path, fn: dict) -> dict:
    """``{text of the line: [way memory, …]}`` of a function."""

    lines = (root / fn["path"]).read_text(encoding="utf-8").split("\n")
    return {
        lines[line - 1].strip(): [f"{way} {memory}" for way, memory, _ in moves]
        for line, moves in _moves(fn).items()
    }


UNROLL = """template <int n>
struct unroll {
    template <typename Func, typename... Args>
    __device__ void operator()(const Func & f, Args... args) const {
        f(n - 1, args...);
        unroll<n - 1>{}(f, args...);
    }
};

template <>
struct unroll<1> {
    template <typename Func, typename... Args>
    __device__ void operator()(const Func & f, Args... args) const {
        f(0, args...);
    }
};
"""


def test_a_lambda_given_to_a_temporary_object_is_read_where_it_is_run(tmp_path):
    load = (
        UNROLL
        + """
__device__ void load_tile(const float * from, float * to) {
    auto load = [&] __device__ (const int n) {
        const float held = from[n]; // edited
        to[n] = held;
    };
    unroll<6>{}(load);
}
"""
    )
    fn = _cuda(tmp_path, load, "load_tile(x + blockIdx.x, tile);")["load_tile"]
    assert _seen(tmp_path, fn) == {
        "const float held = from[n]; // was edited": ["in global"],
        "to[n] = held;": ["out shared"],
        "unroll<6>{}(load);": ["in global", "out shared"],
    }
    assert fn["followed"] and fn["unread"] == [] and fn["missed"] == []


def test_a_lambda_nobody_runs_is_not_followed(tmp_path):
    load = """__device__ void load_tile(const float * from, float * to) {
    auto load = [&] __device__ (const int n) {
        to[n] = from[n]; // edited
    };
    somebody_elses(load);
}
"""
    fn = _cuda(tmp_path, load, "load_tile(x, tile);")["load_tile"]
    assert not fn["followed"] and fn["lines"] == []
    assert _line(tmp_path, "load.cuh", "to[n] = from[n]") in fn["unread"]


def test_a_call_that_was_not_come_to_counts_by_the_addresses_it_is_given(tmp_path):
    load = """__device__ float first(const float * row) {
    return row[0];
}

__device__ void load_tile(const float * from, float * to) {
    auto later = [&] __device__ (const int n) {
        const float * row = from + n;
        const float held = first(row);
    };
    to[0] = 1; // edited
}
"""
    fn = _cuda(tmp_path, load, "load_tile(x, tile);")["load_tile"]
    assert _seen(tmp_path, fn) == {"to[0] = 1; // was edited": ["out shared"]}
    assert fn["unread"] == [_line(tmp_path, "load.cuh", "first(row);")]


GETTER = """typedef void (*load_t)(const float * from, float * to);

__device__ void load_near(const float * from, float * to) {
    to[0] = from[0]; // edited
}

__device__ void load_far(const float * from, float * to) {
    to[1] = from[1]; // edited
    to[2] = 0;
}

template <int type>
static constexpr __device__ load_t get_load() {
    if constexpr (type == 0) {
        return load_near;
    } else {
        return load_far;
    }
}

template <int type>
__device__ void through(const float * from, float * to) {
    constexpr load_t load = get_load<type>();
    load(from, to); // edited
}
"""


def test_a_function_a_getter_chose_is_one_or_the_other(tmp_path):
    found = _cuda(tmp_path, GETTER, "through<1>(x, tile);")

    assert _seen(tmp_path, found["load_near"]) == {
        "to[0] = from[0]; // was edited": ["in global", "out shared"]
    }
    assert _seen(tmp_path, found["load_far"]) == {
        "to[1] = from[1]; // was edited": ["in global", "out shared"],
        "to[2] = 0;": ["out shared"],
    }
    assert all(fn["followed"] for fn in found.values())


def test_functions_far_down_a_file_are_told_apart(tmp_path):
    # Both read one address, after other waits: what chose them is compared.
    load = GETTER.replace(
        "    to[1] = from[1]; // edited",
        "    __syncthreads();\n    to[1] = from[0]; // edited",
    )
    found = _cuda(tmp_path, "\n" * 3000 + load, "through<1>(x, tile);")
    assert all(fn["followed"] and not fn["again"] for fn in found.values())


def test_a_getter_that_may_give_something_unknown_is_not_followed(tmp_path):
    load = GETTER.replace("return load_near;", "return somebody_elses;")
    through = _cuda(tmp_path, load, "through<1>(x, tile);")["through"]
    assert not through["followed"]
    assert _line(tmp_path, "load.cuh", "load(from, to);") in through["unread"]


def test_an_edited_function_that_was_never_entered_says_so(tmp_path):
    # What a template is given to run is not followed.
    load = """__device__ void convert(const float * from, float * to) {
    to[0] = from[0]; // edited
}

template <void (*act)(const float *, float *)>
__device__ void each(const float * from, float * to) {
    act(from, to); // edited
}
"""
    found = _cuda(tmp_path, load, "each<convert>(x, y);")
    convert, each = found["convert"], found["each"]
    assert convert["lines"] == [] and not convert["followed"]
    assert (convert["kernels"], convert["missed"]) == ([], ["work"])
    assert not each["followed"]
    assert each["unread"] == [_line(tmp_path, "load.cuh", "act(from, to)")]


def test_a_function_given_to_a_metal_template_reads_what_it_may_not_change(tmp_path):
    root = _repo(
        tmp_path,
        {
            "mul.metal": """
template <void (*dequantize)(device const uchar *, short, thread float4 &)>
kernel void kernel_mul(
        device const uchar * src,
        device float4 * dst,
        uint i[[thread_position_in_grid]]) {
    float4 held;
    dequantize(src + i, 0, held);
    dst[i] = held;
}
"""
        },
    )
    hunks = _edit(root, "mul.metal", "src + i, 0", "src + i, 1")
    (fn,) = data_path(root, hunks)["functions"]
    assert _seen(root, fn) == {
        "dequantize(src + i, 1, held);": ["in device"],
        "dst[i] = held;": ["out device"],
    }


def test_a_function_read_to_the_end_that_touches_no_memory_is_followed(tmp_path):
    load = """__device__ float shift(const float * row, int i) {
    float held[2] = {1, 2}; // edited
    return held[i & 1] * i;
}
"""
    fn = _cuda(tmp_path, load, "y[n] = shift(x, n);")["shift"]
    assert (fn["kernels"], fn["missed"]) == (["work"], [])
    assert fn["followed"] and fn["lines"] == [] and fn["unread"] == []


def test_a_function_for_the_chip_that_no_kernel_runs_is_listed(tmp_path):
    load = """__device__ void idle(float * to) {
    to[0] = 1; // edited
}

void on_the_host(float * to) {
    to[0] = 1; // edited
}
"""
    found = _cuda(tmp_path, load, "y[n] = x[n];")
    # A pointer says no memory by itself, and the host's code is not asked of.
    assert list(found) == ["idle"]
    assert (found["idle"]["kernels"], found["idle"]["missed"]) == ([], [])
    assert found["idle"]["lines"] == [] and not found["idle"]["followed"]


@pytest.mark.parametrize("limit, to", [("MAX_SECONDS", 0.0), ("MAX_EVENTS", 1)])
def test_a_limit_that_cuts_a_kernel_short_shows_on_the_function(
    tmp_path, monkeypatch, limit, to
):
    from codenib.annotations import data_path as module

    load = """__device__ void move(const float * from, float * to) {
    to[0] = from[0]; // edited
    to[1] = from[1];
}
"""
    monkeypatch.setattr(module, limit, to)
    fn = _cuda(tmp_path, load, "move(x, y);")["move"]
    assert not fn["followed"] and fn["missed"] == ["work"]


def test_lines_there_was_no_room_for_are_not_passed_over(tmp_path, monkeypatch):
    from codenib.annotations import data_path as module

    load = """__device__ void move(const float * from, float * to) {
    to[0] = from[0]; // edited
    to[1] = from[1];
    to[2] = from[2];
}
"""
    monkeypatch.setattr(module, "MAX_LISTED", 2)
    fn = _cuda(tmp_path, load, "move(x, y);")["move"]
    assert [line["line"] for line in fn["lines"]] == [2, 3]
    assert fn["unread"] == [4] and not fn["followed"]


def test_which_of_two_functions_is_run_is_told_only_as_far_as_they_agree(tmp_path):
    load = """__device__ void move(const float * from, float * to) {
    to[0] = from[0]; // edited
}

__device__ void move(const float * from, double * to) {
    to[0] = from[1]; // edited
}

__device__ void mark(const float * from, int * to) {
    to[0] = 1; // edited
}

__device__ void mark(const float * from, long * to) {
    to[0] = from[0]; // edited
}

template <typename T>
__device__ void both(const float * from, T * to) {
    move(from, to); // edited
    mark(from, to);
}
"""
    root = _repo(
        tmp_path,
        {
            "load.cuh": load,
            "run.cu": '#include "load.cuh"\n\ntemplate <typename T>\n'
            "__global__ void work(const float *x, T *y) {\n    both(x, y);\n}\n\n"
            "void start(float *x, int *y) {\n    work<<<1, 1>>>(x, y);\n}\n",
        },
    )
    hunks = _edit(root, "load.cuh", "move(from, to); // edited", "move(from, to);")
    (fn,) = data_path(root, hunks)["functions"]
    assert _seen(root, fn)["move(from, to);"] == ["in global", "out global"]
    # One of the two reads ``from``, the other does not.
    assert "in global" not in _seen(root, fn).get("mark(from, to);", [])
    assert fn["unread"] == [_line(root, "load.cuh", "mark(from, to);")]
    assert not fn["followed"]


def test_a_condition_known_where_a_template_is_named_takes_one_way(tmp_path):
    load = """template <typename T, bool scaled>
__device__ void put(const float * from, const float * by, T * to) {
    const float scale = scaled && by ? *by : 1.0f; // edited
    if constexpr (std::is_same_v<T, float>) {
        to[0] = from[0];
    } else {
        to[0] = from[1]*scale;
    }
}
"""
    fn = _cuda(tmp_path, load, "put<float, false>(x, x, tile);")["put"]
    assert _seen(tmp_path, fn) == {"to[0] = from[0];": ["in global", "out shared"]}
    # The other way is not compiled here, and is not said to be read either.
    assert not fn["followed"]
    assert _line(tmp_path, "load.cuh", "to[0] = from[1]*scale;") in fn["unread"]

    other = tmp_path / "other"
    fn = _cuda(other, load, "put<half, true>(x, x, tile);")["put"]
    assert _seen(other, fn) == {
        "const float scale = scaled && by ? *by : 1.0f; // was edited": ["in global"],
        "to[0] = from[1]*scale;": ["in global", "out shared"],
    }


def test_arguments_a_macro_holds_and_arrays_of_a_thread_are_followed(tmp_path):
    load = """#define ARGS from, to

__device__ void fill(float (&row)[2], const float * from) {
    row[0] = from[0]; // edited
}

__device__ void inner(const float * from, float * to) {
    float rows[2][2];
    fill(rows[1], from); // edited
    to[0] = rows[1][0];
}

__device__ void outer(const float * from, float * to) {
    inner(ARGS); // edited
}
"""
    found = _cuda(tmp_path, load, "outer(x, tile);")
    assert _seen(tmp_path, found["fill"]) == {
        "row[0] = from[0]; // was edited": ["in global"]
    }
    assert _seen(tmp_path, found["inner"]) == {
        "fill(rows[1], from); // was edited": ["in global"],
        "to[0] = rows[1][0];": ["out shared"],
    }
    assert _seen(tmp_path, found["outer"]) == {
        "inner(ARGS); // was edited": ["in global", "out shared"]
    }
    assert all(fn["followed"] for fn in found.values())


def test_memory_that_is_a_register_from_one_caller_is_said_to_be(tmp_path):
    load = """__device__ void set(float * to) {
    to[0] = 1; // edited
}
"""
    fn = _cuda(tmp_path, load, "float own[1]; set(own); set(tile);")["set"]
    ((_, memory, _),) = _moves(fn)[2]
    assert sorted(memory.split("/")) == ["registers", "shared"]


def test_a_macro_a_kernel_uses_is_not_followed_by_itself(tmp_path):
    load = """#define PUT(at, what) at = (what) // edited

__device__ void one(float * to) {
    PUT(to[0], 1);
}
"""
    fn = _cuda(tmp_path, load, "one(y);")["PUT"]
    assert fn["missed"] == ["work"] and not fn["followed"]


def test_assembly_names_the_memory_of_both_its_sides(tmp_path):
    load = """__device__ void copy(unsigned to, const float * from) {
    asm volatile("cp.async.cg.shared.global [%0], [%1], 16;" // edited
        :: "r"(to), "l"(from));
}
"""
    fn = _cuda(tmp_path, load, "copy(__cvta_generic_to_shared(tile), x);")["copy"]
    assert fn["followed"]
    assert list(_moves(fn).values()) == [
        [("out", "shared", "to"), ("in", "global", "from")]
    ]


def test_an_address_kept_in_an_object_is_not_followed(tmp_path):
    load = """struct view {
    const float * from;
    __device__ view(const float * f) : from(f) {}
    __device__ float at(int i) const {
        return from[i]; // edited
    }
};

__device__ float through(const float * p) {
    view v(p);
    return v.at(0); // edited
}
"""
    found = _cuda(tmp_path, load, "y[0] = through(x);")
    assert not found["at"]["followed"] and not found["through"]["followed"]
    assert found["at"]["unread"] == [5] and found["through"]["unread"] == [11]


def test_a_kernel_whose_ifs_hold_half_a_block_is_still_found(tmp_path):
    load = """__device__ void move(const float * from, float * to) {
    to[0] = from[0]; // edited
}
"""
    run = """#ifdef FAST
    if (n > 1) {
#else
    if (n > 2) {
#endif
        move(x, y);
    }"""
    fn = _cuda(tmp_path, load, run)["move"]
    assert fn["kernels"] == ["work"] and fn["followed"]
    assert _seen(tmp_path, fn) == {
        "to[0] = from[0]; // was edited": ["in global", "out global"]
    }


def test_a_line_taken_out_that_was_not_followed_is_marked(tmp_path):
    root = _repo(
        tmp_path,
        {
            "run.cu": """__global__ void work(const float *x, float *y) {
    y[0] = x[0];
    somebody_elses(x);
}

void start(float *x) { work<<<1, 1>>>(x, x); }
"""
        },
    )
    hunks = _edit(root, "run.cu", "    somebody_elses(x);\n", "")
    found = data_path(root, hunks)
    assert found["before"] == {"run.cu": [{"line": 3, "moves": [], "unread": True}]}
    assert found["functions"][0]["followed"]


def _command(root: Path, capsys) -> str:
    from codenib.cli import build_parser

    args = build_parser().parse_args(["kernels", "--memory", "--repo", str(root)])
    assert args.handler(args) == 0
    return capsys.readouterr().out


def test_the_command_does_not_pass_over_what_was_not_followed(tmp_path, capsys):
    load = """__device__ float shift(int i) {
    return i * 2.0f; // edited
}

__device__ void convert(const float * from, float * to) {
    to[0] = from[0]; // edited
}

__device__ void idle(float * to) {
    to[0] = 1; // edited
}

template <void (*act)(const float *, float *)>
__device__ void each(const float * from, float * to) {
    act(from, to); // edited
    act(from, to);
    to[4] = 0;
    act(from, to);
}
"""
    _cuda(tmp_path, load, "each<convert>(x, y); y[1] = shift(n);")
    said = {
        part.split(" ")[0]: part for part in _command(tmp_path, capsys).split("\n\n")
    }
    assert "No line of it was seen to go to memory." in said["shift"]
    assert "Not followed from the kernels that run it" in said["convert"]
    assert "No kernel was seen to run it" in said["idle"]
    assert "Not followed to the end: lines 15-16, 18" in said["each"]
    # The sentence stands only where the function was read to its end.
    assert [name for name in said if "No line of it" in said[name]] == ["shift"]


TEXTURES = """#include <metal_stdlib>
using namespace metal;

static float4 fetch(texture2d<float, access::read> from, uint2 p) {
    return from.read(p);
}

kernel void spread(texture2d<float, access::read> src [[texture(0)]],
                   texture2d<float, access::read_write> dst [[texture(1)]],
                   texture2d<float> soft [[texture(2)]],
                   array<texture2d<float>, 4> many [[texture(3)]],
                   sampler s [[sampler(0)]],
                   uint2 at [[thread_position_in_grid]]) {
    float4 top = 0;
    uint wide = src.get_width();
    for (uint i = 0; i < wide; i++) {
        top = max(top, src.read(uint2(i, at.y)) + src.read(uint2(i, at.y)).a);
    }
    float4 sum = soft.sample(s, float2(at));
    for (uint i = 0; i < wide; i++) {
        sum += fetch(src, uint2(i, at.y)) / top; // again
    }
    dst.write(sum, at);
    dst.fence();
    sum += dst.read(at); // back
    dst.write(sum + many[1].read(at), at + 1); // which
}
"""


def test_a_texture_is_device_memory(tmp_path):
    _repo(tmp_path, {"spread.metal": TEXTURES})
    hunks = _edit(tmp_path, "spread.metal", "float4 top = 0;", "float4 top = 0.0;")
    (fn,) = data_path(tmp_path, hunks)["functions"]

    at = lambda text: _line(tmp_path, "spread.metal", text)  # noqa: E731
    moves = _moves(fn)
    assert at("get_width") not in moves
    assert moves[at("top = max")] == [("in", "device", "src.read(uint2(i, at.y))")]
    assert moves[at("soft.sample")] == [("in", "device", "soft.sample(s, float2(at))")]
    assert moves[at("dst.write(sum, at)")] == [("out", "device", "dst")]
    assert moves[at("// back")] == [("in", "device", "dst.read(at)")]
    # Two reads side by side are one to a compiler; those of two loops are not.
    assert [(one["line"], one["first"]["line"]) for one in fn["again"]] == [
        (at("// again"), at("top = max")),
        (at("// back"), at("dst.write(sum, at)")),
    ]
    # Which of several textures a line takes is not followed, and says so.
    assert fn["unread"] == [at("// which")] and not fn["followed"]


def test_a_cuda_texture_is_not_followed_and_says_so(tmp_path):
    kernel = """__global__ void k(cudaTextureObject_t t, float *y) {
    float a = tex2D<float>(t, threadIdx.x, 0);
    y[0] = a; // edited
}

void run(cudaTextureObject_t t, float *y) { k<<<1, 1>>>(t, y); }
"""
    _repo(tmp_path, {"tex.cu": kernel})
    (fn,) = data_path(tmp_path, _edit(tmp_path, "tex.cu", "// edited", "//"))[
        "functions"
    ]
    assert fn["unread"] == [2] and not fn["followed"]
