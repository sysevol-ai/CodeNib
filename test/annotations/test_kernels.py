# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change says which GPU kernels the code it edited is compiled into."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

import codenib.annotations.kernels as module
from codenib.annotations.kernels import kernels

CUDA = {
    "src/softmax.h": """#pragma once

__forceinline__ __device__ float scale(float x) {
    return expf(x);
}

__device__ void rescale(float *row, int n) {
    for (int i = 0; i < n; i++) row[i] = scale(row[i]);
}
""",
    # The head of a kernel written by a macro, as FlashAttention does.
    "src/forward.h": """#include "softmax.h"

#define FORWARD_KERNEL(kernelName, ...) \\
template<typename T, __VA_ARGS__> \\
__global__ void kernelName(float *x)

FORWARD_KERNEL(forward_kernel, bool Dropout) {
    rescale(x, 64);
}

template<typename T> void run_forward(float *x) {
    auto kernel = &forward_kernel<T, false>;
    kernel<<<1, 1>>>(x);
}
""",
    "src/forward_64.cu": '#include "forward.h"\ntemplate<> void run_forward<A>(float *);\n',
    "src/forward_128.cu": '#include "forward.h"\n'
    "template<> void run_forward<B>(float *);\n",
    "src/backward.cu": """#include "softmax.h"

__launch_bounds__(128) __global__ void backward_kernel(float *x) {
    // scale() again: the gradient is of the softmax itself.
    x[0] = scale(x[0]);
}

template<typename T>
__global__ void old_backward_kernel(float *x) {
    x[0] = scale(x[0]);
}

void run_backward(float *x) {
    backward_kernel<<<1, 1>>>(x);
}
""",
    # Another function of the same name, in a file that reads neither.
    "src/audio.cu": """__device__ float scale(float x) { return x * 2; }

__global__ void audio_kernel(float *x) {
    x[0] = scale(x[0]);
}

void run_audio(float *x) { audio_kernel<<<1, 1>>>(x); }
""",
}

METAL = {
    "dequantize.h": """void dequantize_q4(device const uchar * xb, thread float4 & reg) {
    reg = float4(xb[0]);
}
""",
    "mul.metal": """#include "dequantize.h"

template <void (*dequantize)(device const uchar *, thread float4 &)>
kernel void kernel_mul(device float * dst [[buffer(0)]]) {
    dst[0] = 1;
}

template [[host_name("kernel_mul_q4_f32")]] kernel mul_t kernel_mul<dequantize_q4>;
template [[host_name("kernel_mul_q4_f16")]] kernel mul_t kernel_mul<dequantize_q4>;
template [[host_name("kernel_mul_f32")]] kernel mul_t kernel_mul<dequantize_f32>;

kernel void copy_q4(device uchar * src [[buffer(0)]]) {
    float4 reg;
    dequantize_q4(src, reg);
}
""",
    "main.swift": 'let f = library.makeFunction(name: "copy_\\(kind)")\n',
}


#: Two functions of one name, told apart only by their types.
HALVES = {
    "a.h": "__device__ float half(float x) {\n    return x / 2;\n}\n",
    "b.h": "__device__ int half(int x) {\n    return x / 2;\n}\n",
    "run.cu": '#include "a.h"\n#include "b.h"\n\n'
    "__global__ void floats(float *x) {\n    x[0] = half(x[0]);\n}\n\n"
    "__global__ void ints(int *x) {\n    x[0] = half(x[0]);\n}\n\n"
    "template<typename T>\n__global__ void any(T *x) {\n"
    "    x[0] = half(x[0]);\n}\n\nvoid run(float *f, int *i) {\n"
    "    floats<<<1, 1>>>(f);\n    ints<<<1, 1>>>(i);\n"
    "    any<<<1, 1>>>(f);\n}\n",
}


def _repo(root: Path, files: dict) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def _edited(root: Path, name: str, text: str) -> list:
    """The hunk of a change to the line that holds ``text``."""

    lines = (root / name).read_text(encoding="utf-8").split("\n")
    line = next(i for i, had in enumerate(lines, start=1) if text in had)
    return [
        {"path": name, "header": f"@@ -{line} +{line} @@", "lines": ["-old", "+new"]}
    ]


@pytest.fixture
def cuda(tmp_path: Path) -> Path:
    return _repo(tmp_path, CUDA)


def test_a_shared_function_names_every_kernel_that_runs_it(cuda):
    found = kernels(cuda, _edited(cuda, "src/softmax.h", "return expf"))

    assert found["whole"]
    assert [(k["name"], k["builds"], k["unused"]) for k in found["kernels"]] == [
        ("forward_kernel", 2, False),
        ("backward_kernel", 1, False),
        ("old_backward_kernel", 0, True),
    ]
    forward = found["kernels"][0]
    assert forward["by"] == ["rescale"] and forward["uses"] == "scale"
    assert forward["at"] == {"path": "src/softmax.h", "line": 8}


def test_a_function_one_kernel_uses_does_not_name_the_others(cuda):
    found = kernels(cuda, _edited(cuda, "src/softmax.h", "for (int i"))

    assert [k["name"] for k in found["kernels"]] == ["forward_kernel"]


def test_a_function_of_the_same_name_elsewhere_is_another(cuda):
    found = kernels(cuda, _edited(cuda, "src/audio.cu", "return x * 2"))

    assert [k["name"] for k in found["kernels"]] == ["audio_kernel"]


def test_a_kernel_started_by_a_macro_of_another_header(tmp_path):
    launch = "#define LAUNCH(SIZE) \\\n    void start_##SIZE(float *x) { \\\n"
    root = _repo(
        tmp_path,
        {
            "launch.h": launch + "        launch_<SIZE>(x); \\\n    }\n",
            "norm.h": '#include "launch.h"\n\ntemplate<int N>\n'
            "__global__ void norm_kernel(float *x) {\n    x[0] = N;\n}\n\n"
            "template<int N>\nvoid launch_(float *x) {\n"
            "    norm_kernel<N><<<1, 1>>>(x);\n}\n",
            "other.h": '#include "launch.h"\n\ntemplate<int N>\n'
            "void launch_(float *x) {\n    x[0] = 0;\n}\n",
            "norm_256.cu": '#include "norm.h"\nLAUNCH(256);\n',
            "norm_512.cu": '#include "norm.h"\nLAUNCH(512);\n',
            "other_256.cu": '#include "other.h"\nLAUNCH(256);\n',
        },
    )

    found = kernels(root, _edited(root, "norm.h", "x[0] = N"))

    # Not other_256.cu, which starts something else by the same macro.
    assert [(k["name"], k["builds"]) for k in found["kernels"]] == [("norm_kernel", 2)]


def test_metal_kernels_named_from_a_template(tmp_path):
    root = _repo(tmp_path, METAL)

    found = kernels(root, _edited(root, "dequantize.h", "reg = float4"))

    # Two of the template's three use it. Its host builds the names as it
    # runs, so nothing is said of whether a kernel is started.
    assert [(k["name"], k["builds"], k["unused"]) for k in found["kernels"]] == [
        ("kernel_mul", 2, False),
        ("copy_q4", 1, False),
    ]


def test_a_metal_kernel_in_a_header_is_not_called_unused(tmp_path):
    root = _repo(
        tmp_path,
        {
            "sum.h": "float add(float a, float b) {\n    return a + b;\n}\n\n"
            "[[kernel]] void sum_f32(device float * x [[buffer(0)]]) {\n"
            "    x[0] = add(x[0], x[1]);\n}\n",
            "sum.metal": '#include "sum.h"\n',
        },
    )

    found = kernels(root, _edited(root, "sum.h", "return a + b"))

    assert [(k["name"], k["unused"]) for k in found["kernels"]] == [("sum_f32", False)]


def test_a_kernel_the_agent_put_in_a_new_file(cuda):
    (cuda / "src/fast.cu").write_text(
        '#include "softmax.h"\n\n__global__ void fast_kernel(float *x) {\n'
        "    rescale(x, 8);\n}\n\nvoid run_fast(float *x) {\n"
        "    fast_kernel<<<1, 1>>>(x);\n}\n",
        encoding="utf-8",
    )

    found = kernels(cuda, _edited(cuda, "src/softmax.h", "for (int i"))

    names = [(k["name"], k["unused"]) for k in found["kernels"]]
    assert names == [("forward_kernel", False), ("fast_kernel", False)]
    # Edited itself, it is found where it stands.
    found = kernels(cuda, _edited(cuda, "src/fast.cu", "rescale(x, 8)"))
    assert [k["name"] for k in found["kernels"]] == ["fast_kernel"]


def test_a_name_that_could_be_many_functions_says_there_may_be_more(
    tmp_path, monkeypatch
):
    root = _repo(tmp_path, HALVES)
    monkeypatch.setattr(module, "MAX_HOMES", 1)

    found = kernels(root, _edited(root, "a.h", "return x / 2"))

    assert found == {"kernels": [], "edited": [], "whole": False}


def test_code_outside_a_function_and_other_languages_name_none(cuda):
    (cuda / "setup.py").write_text("x = 1\n", encoding="utf-8")
    nothing = {"kernels": [], "edited": [], "whole": True}

    assert kernels(cuda, _edited(cuda, "src/softmax.h", "#pragma once")) == nothing
    assert kernels(cuda, _edited(cuda, "setup.py", "x = 1")) == nothing


def test_a_project_without_kernels_loads_no_graph(tmp_path):
    root = _repo(tmp_path, {"a.h": "int one() {\n    return 1;\n}\n"})

    def graph():
        raise AssertionError("not needed")

    found = kernels(root, _edited(root, "a.h", "return 1"), graph)

    assert found == {"kernels": [], "edited": [], "whole": True}


def test_the_graph_settles_a_name_two_files_define(tmp_path):
    root = _repo(tmp_path, HALVES)
    hunks = _edited(root, "a.h", "return x / 2")

    def names(graph=None):
        return [k["name"] for k in kernels(root, hunks, graph)["kernels"]]

    # By name alone both may be meant. A compiler's index tells them apart, and
    # says nothing of the call in a template.
    seen = {"a.h:half()": [("run.cu", 5)], "b.h:half()": [("run.cu", 9)]}
    assert names() == ["any", "floats", "ints"]
    assert names(lambda: seen.get) == ["any", "floats"]


def test_an_answer_cut_short_says_so(cuda, monkeypatch):
    monkeypatch.setattr(module, "MAX_SECONDS", 0.0)

    assert not kernels(cuda, _edited(cuda, "src/softmax.h", "return expf"))["whole"]


def test_the_index_and_the_threads_read_kernel_files():
    from codenib.languages import extension_to_language_map
    from codenib.threads.touched import language_for_path

    known = extension_to_language_map("chunker")
    for name in ("a.cu", "a.cuh", "a.metal"):
        assert language_for_path(name) == "cpp"
        assert known[Path(name).suffix] == "cpp"


LAUNCH = "void launch(float *o) {{ {0}<<<1, 1>>>(o, 1.0f); }}\n"


def _names(root, path, text):
    found = kernels(root, _edited(root, path, text))
    return [(k["name"], k["builds"]) for k in found["kernels"]], found["whole"]


def test_a_star_begins_code_as_well_as_a_comment(tmp_path):
    kernel = """#include "h.h"
__global__ void writes(float *out, float x) {
  *out = twice(x);
}
/* An old kernel said
 * twice(x) here
   twice(x) and here */
__global__ void does_not(float *out, float x) {
  *out = x;  // not twice(x)
  /* nor twice(x) */ out[1] = x;
}
"""
    root = _repo(
        tmp_path,
        {
            "h.h": "__device__ float twice(float x) { return x * 2; }\n",
            "k.cu": kernel + LAUNCH.format("writes") + LAUNCH.format("does_not"),
        },
    )

    assert _names(root, "h.h", "float twice") == ([("writes", 1)], True)


def test_a_short_name_is_followed_where_it_is_called(tmp_path):
    kernel = """__device__ float op(float x) { return x * 2; }
__global__ void calls(float *out, float x) { out[0] = op(x); }
__global__ void names(float *out, float op) { out[0] = op; }
"""
    root = _repo(
        tmp_path,
        {"k.cu": kernel + LAUNCH.format("calls") + LAUNCH.format("names")},
    )

    # It may be used in ways a call does not show, so more are possible.
    assert _names(root, "k.cu", "float op(") == ([("calls", 1)], False)


def test_a_kernel_a_script_starts_by_name_is_not_called_unused(tmp_path):
    kernel = """__device__ float twice(float x) { return x * 2; }
__global__ void from_script(float *out, float x) { out[0] = twice(x); }
__global__ void from_nowhere(float *out, float x) { out[0] = twice(x); }
"""
    root = _repo(
        tmp_path,
        {"k.cu": kernel, "run.py": "run = module.get_function('from_script')\n"},
    )

    assert _names(root, "k.cu", "float twice") == (
        [("from_script", 1), ("from_nowhere", 0)],
        True,
    )


def test_a_functor_is_followed_by_its_class(tmp_path):
    kernel = """struct Twice {
  __device__ float operator()(float x) const { return x * 2; }
};
__global__ void inside(float *out, float x) { out[0] = Twice()(x); }
__device__ float half(float x) { return x / 2; }
template <float (*F)(float)>
__global__ void given(float *out, float x) { out[0] = F(x); }
"""
    root = _repo(
        tmp_path,
        {"k.cu": kernel + LAUNCH.format("inside") + LAUNCH.format("given<half>")},
    )

    assert _names(root, "k.cu", "operator()") == ([("inside", 1)], False)
    # What a launch builds into a template is not followed, and it says so.
    assert _names(root, "k.cu", "float half(") == ([], False)


def test_two_files_may_each_have_a_template_of_one_name(tmp_path):
    template = """#include "h.h"
template <typename T>
kernel void mul(device T *out [[buffer(0)]], uint i [[thread_position_in_grid]]) {{
  out[i] = twice(out[i]);
}}
typedef decltype(mul<float>) mul_t;
template [[host_name("{0}_f32")]] kernel mul_t mul<float>;
template [[host_name("{0}_f16")]] kernel mul_t mul<half>;
"""
    root = _repo(
        tmp_path,
        {
            "h.h": "inline float twice(float x) { return x * 2; }\n",
            "one.metal": template.format("one"),
            "two.metal": template.format("two"),
        },
    )
    found = kernels(root, _edited(root, "h.h", "float twice"))

    assert [(k["path"], k["builds"]) for k in found["kernels"]] == [
        ("one.metal", 2),
        ("two.metal", 2),
    ]


def _told(capsys, *args):
    from codenib.cli import run

    assert run(["kernels", *args]) == 0
    return capsys.readouterr().out


def test_the_command_lists_the_kernels_of_a_function(cuda, capsys):
    out = _told(capsys, "scale", "--repo", str(cuda / "src"))

    assert out.startswith("scale runs in 3 kernels, 4 builds\n")
    assert "  forward_kernel  (2 builds)\n    src/forward.h:" in out
    assert "    calls rescale > scale\n" in out
    assert "  old_backward_kernel  (not started)\n" in out


def test_the_command_reads_a_line_from_where_one_stands(cuda, capsys):
    out = _told(capsys, "softmax.h:8", "--repo", str(cuda / "src"))

    assert out.startswith("rescale runs in 1 kernel, 2 builds\n")


def test_the_command_reads_what_changed(cuda, capsys):
    def git(*args):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        command = ["git", "-C", str(cuda), *who, *args]
        subprocess.run(command, check=True, capture_output=True)

    git("add", "-A")
    git("commit", "-qm", "one")
    git("branch", "before")
    assert _told(capsys, "--repo", str(cuda)).startswith("Nothing has changed.")

    softmax = cuda / "src/softmax.h"
    softmax.write_text(softmax.read_text().replace("i < n; i++", "i < n; ++i"))
    out = _told(capsys, "--repo", str(cuda))
    assert out.startswith("rescale runs in 1 kernel, 2 builds\n")

    git("commit", "-qam", "two")
    assert _told(capsys, "--repo", str(cuda)).startswith("Nothing has changed.")
    found = json.loads(
        _told(capsys, "--repo", str(cuda), "--since", "before", "--json")
    )
    assert [k["name"] for k in found["kernels"]] == ["forward_kernel"]
    assert found["whole"]


@pytest.mark.parametrize(
    "args, reason",
    [
        (["nosuch"], "no function named nosuch"),
        (["src/none.h:3"], "no file src/none.h"),
        (["README.md:1"], "README.md is not a C++ or kernel file"),
        (["--since", "nosuch"], "no commit nosuch"),
        (["scale", "--since", "HEAD"], "not both"),
    ],
)
def test_the_command_says_what_is_wrong(cuda, args, reason):
    from codenib.cli import run

    (cuda / "README.md").write_text("x\n")
    with pytest.raises(SystemExit, match=re.escape(reason)):
        run(["kernels", *args, "--repo", str(cuda)])


def test_the_command_does_not_call_a_missing_grammar_an_answer(
    cuda, capsys, monkeypatch
):
    from codenib.cli import run
    from codenib.parser_errors import ParserUnavailableError

    def missing(language):
        raise ParserUnavailableError(f"no {language} grammar")

    monkeypatch.setattr("codenib.memory.symbols._chunker", missing)

    assert run(["kernels", "scale", "--repo", str(cuda)]) != 0
    assert "no cpp grammar" in capsys.readouterr().err


def test_a_project_without_kernels_says_so(tmp_path):
    from codenib.cli import run

    root = _repo(tmp_path, {"a.h": "int one() { return 1; }\n"})
    with pytest.raises(SystemExit, match="no .cu or .metal file"):
        run(["kernels", "one", "--repo", str(root)])
