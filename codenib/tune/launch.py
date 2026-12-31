# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""How one kernel is called: a small JSON file the agent writes once.

It names the function, its arguments in order, the sizes they depend on, and
how far an answer may be from the one the code gave before. CodeNib keeps its
own copy from the first measurement on, so what counts as right cannot move
with the versions that are tried.
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

#: By the ending of the file that holds the kernel.
CHIPS = {".c": "cpu", ".cc": "cpu", ".cpp": "cpu", ".cxx": "cpu"}
CHIPS.update({".h": "cpu", ".hpp": "cpu", ".cu": "cuda", ".cuh": "cuda"})
CHIPS[".metal"] = "metal"

#: Types by the name used in a launch: (in C, in numpy).
TYPES = {
    "half": ("half", "float16"),
    "float": ("float", "float32"),
    "double": ("double", "float64"),
    "char": ("char", "int8"),
    "bool": ("bool", "bool"),
    "int": ("int", "int32"),
    "uint": ("unsigned int", "uint32"),
    "long": ("long", "int64"),
    "size_t": ("size_t", "uint64"),
}
for _bits in (8, 16, 32, 64):
    TYPES[f"int{_bits}"] = (f"int{_bits}_t", f"int{_bits}")
    TYPES[f"uint{_bits}"] = (f"uint{_bits}_t", f"uint{_bits}")

ROLES = ("in", "out", "inout", "scratch")
FILLS = ("uniform", "normal", "integers", "file", "value")
MOST_BYTES = 8 << 30
#: What a picture's pixel may hold, on Metal: 4 of one of these.
PIXELS = ("uint8", "half", "float")
#: The longest side of a picture on any of Apple's GPUs.
MOST_SIDE = 16384
_NAME = re.compile(r"[A-Za-z_]\w*\Z")
_FUNCTION = re.compile(r"[A-Za-z_][\w:]*(?:\s*<[\w\s:,<>*&.+-]*>)?\Z")
_CAST = re.compile(r"[A-Za-z_][\w: ]*\Z")
_GPU = re.compile(r"[A-Za-z0-9-]+\Z")
_FLAG = re.compile(r"-(?:[A-Za-z0-9_][\w=+.,:/@%-]*)\Z")
_KEYS = {
    "function",
    "file",
    "sizes",
    "args",
    "also",
    "tolerance",
    "flags",
    "sources",
    "inputs",
    "grid",
    "group",
    "threadgroup",
    "chip",
    "gpu",
}


class LaunchError(ValueError):
    """A launch that cannot be used, in words for the agent."""


def _number(text: Any, names: Mapping[str, Any], what: str) -> ast.expr:
    """Whole-number arithmetic on the sizes, and nothing else."""

    try:
        tree = ast.parse(str(text), mode="eval").body
    except (SyntaxError, ValueError):
        raise LaunchError(f"{what}: cannot read {text!r}") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in names:
                known = ", ".join(names) or "none"
                raise LaunchError(f"{what}: no size {node.id!r} (sizes: {known})")
        elif isinstance(node, ast.Constant):
            if type(node.value) is not int:
                raise LaunchError(f"{what}: {node.value!r} is not a whole number")
        elif not isinstance(
            node,
            (ast.BinOp, ast.UnaryOp, ast.USub, ast.Add, ast.Sub, ast.Mult)
            + (ast.Div, ast.FloorDiv, ast.Mod, ast.Load),
        ):
            raise LaunchError(f"{what}: only + - * / % of sizes, not {text!r}")
    return tree


def _value(node: ast.expr, sizes: Mapping[str, int]) -> int:
    if isinstance(node, ast.Constant):
        return int(node.value)  # type: ignore[arg-type]
    if isinstance(node, ast.Name):
        return int(sizes[node.id])
    if isinstance(node, ast.UnaryOp):
        return -_value(node.operand, sizes)
    assert isinstance(node, ast.BinOp)
    a, b = _value(node.left, sizes), _value(node.right, sizes)
    if isinstance(node.op, ast.Add):
        return a + b
    if isinstance(node.op, ast.Sub):
        return a - b
    if isinstance(node.op, ast.Mult):
        return a * b
    if not b:
        raise LaunchError("a size is divided by 0")
    return a % b if isinstance(node.op, ast.Mod) else a // b


def _c(node: ast.expr) -> str:
    return ast.unparse(node).replace("//", "/")


@dataclass(frozen=True)
class Arg:
    name: str
    type: str
    #: For data: how many of ``type``; "" for a plain number.
    count: str = ""
    role: str = "in"
    #: For a plain number: arithmetic on the sizes, or the number itself.
    value: str = ""
    #: The type it is passed as, where that is another one (``float4``).
    cast: str = ""
    fill: Dict[str, Any] = field(default_factory=dict)
    #: For a picture: its width and its height, 4 numbers to a pixel.
    picture: Tuple[str, ...] = ()

    @property
    def dtype(self) -> str:
        return TYPES[self.type][1]

    @property
    def is_float(self) -> bool:
        return self.dtype.startswith("float")


@dataclass(frozen=True)
class Launch:
    function: str
    file: str
    chip: str
    sizes: Dict[str, int]
    args: Tuple[Arg, ...]
    #: Other sizes at which the answer must hold too.
    also: Tuple[Dict[str, int], ...] = ()
    #: How far an answer may be off: ``{"relative", "absolute"}``.
    tolerance: Dict[str, float] = field(default_factory=dict)
    flags: Tuple[str, ...] = ()
    sources: Tuple[str, ...] = ()
    #: A Python file with ``inputs(sizes, rng)``, for data no fill describes:
    #: CodeNib's own copy of the agent's.
    inputs: str = ""
    #: On a GPU: how many groups, and how many threads in one.
    grid: Tuple[str, ...] = ()
    group: Tuple[str, ...] = ()
    #: On Metal: bytes of each threadgroup buffer, by its index.
    threadgroup: Dict[str, str] = field(default_factory=dict)
    #: Which NVIDIA GPU, by its number or its UUID; "" for the first.
    gpu: str = ""

    @property
    def data(self) -> List[Arg]:
        return [a for a in self.args if a.count]

    def at(self, text: str, sizes: Optional[Mapping[str, int]] = None) -> int:
        sizes = sizes or self.sizes
        return _value(_number(text, self.sizes, "launch"), sizes)

    def c(self, text: str) -> str:
        """The same arithmetic as C writes it."""

        return _c(_number(text, self.sizes, "launch"))

    def bytes(self, sizes: Optional[Mapping[str, int]] = None) -> List[int]:
        import numpy as np

        return [self.at(a.count, sizes) * np.dtype(a.dtype).itemsize for a in self.data]

    def input_words(self) -> str:
        """The problem in a few words: ``rows 64, n 4,096``."""

        return words(self.sizes)

    def apart(self, sizes: Mapping[str, int]) -> str:
        """What sets other sizes apart from the real ones: ``n 8,192``."""

        return words({k: v for k, v in sizes.items() if v != self.sizes[k]})


def words(sizes: Mapping[str, int]) -> str:
    return ", ".join(f"{k} {v:,}" for k, v in sizes.items())


def _sizes(given: Any, what: str) -> Dict[str, int]:
    if not isinstance(given, dict) or not given:
        raise LaunchError(f'{what}: name at least one size, as {{"n": 4096}}')
    for name, value in given.items():
        if not _NAME.match(str(name)):
            raise LaunchError(f"{what}: {name!r} is not a name")
        if type(value) is not int or value < 1:
            raise LaunchError(f"{what}: {name} must be a whole number above 0")
    return {str(k): int(v) for k, v in given.items()}


def _arg(given: Any, at: int, sizes: Mapping[str, int]) -> Arg:
    what = f"args[{at}]"
    if not isinstance(given, dict):
        raise LaunchError(f"{what}: an object is needed")
    name = str(given.get("name") or f"arg{at}")
    what = f"args[{at}] ({name})"
    kind = str(given.get("type") or "")
    if kind not in TYPES:
        raise LaunchError(f"{what}: type must be one of {', '.join(TYPES)}")
    if sum(key in given for key in ("count", "value", "texture")) != 1:
        raise LaunchError(
            f"{what}: give count for data, texture for a picture, or value for a "
            "plain number"
        )
    picture = (
        _picture(given["texture"], kind, sizes, what) if "texture" in given else ()
    )
    if picture:
        given = {**given, "count": f"({picture[0]})*({picture[1]})*4"}
    cast = str(given.get("as") or "")
    if cast and not _CAST.match(cast):
        raise LaunchError(f"{what}: as is not a type: {cast!r}")
    if "value" in given:
        value = given["value"]
        if isinstance(value, float) and TYPES[kind][1].startswith("float"):
            if not math.isfinite(value):
                raise LaunchError(f"{what}: {value!r} is not a number")
            return Arg(name, kind, value=repr(value), cast=cast)
        if isinstance(value, bool):
            value = int(value)
        _number(value, sizes, what)
        return Arg(name, kind, value=str(value), cast=cast)
    _number(given["count"], sizes, what)
    role = str(given.get("role") or "in")
    if role not in ROLES:
        raise LaunchError(f"{what}: role must be one of {', '.join(ROLES)}")
    fill = given.get("fill") or {}
    if fill in ("normal", "uniform"):
        fill = {fill: [0, 1]}
    if not isinstance(fill, dict) or len(fill) > 1 or set(fill) - set(FILLS):
        raise LaunchError(
            f'{what}: fill is one of {", ".join(FILLS)}, as {{"normal": [0, 1]}}'
        )
    if "integers" in fill:
        low, high = _two(fill["integers"], what)
        _number(low, sizes, what)
        _number(high, sizes, what)
    elif "uniform" in fill or "normal" in fill:
        pair = _two(next(iter(fill.values())), what)
        if not all(isinstance(v, (int, float)) for v in pair):
            raise LaunchError(f"{what}: two numbers are needed")
    elif not fill and role in ("in", "inout") and not kind.startswith(("f", "d", "h")):
        raise LaunchError(
            f'{what}: say what whole numbers it holds, as {{"integers": [0, "n"]}}'
        )
    return Arg(
        name,
        kind,
        str(given["count"]),
        role,
        cast=cast,
        fill=dict(fill),
        picture=picture,
    )


def _picture(
    given: Any, kind: str, sizes: Mapping[str, int], what: str
) -> Tuple[str, ...]:
    if kind not in PIXELS:
        raise LaunchError(f"{what}: a texture holds {', '.join(PIXELS)}, 4 to a pixel")
    if not isinstance(given, (list, tuple)) or len(given) != 2:
        raise LaunchError(f'{what}: texture is its width and height, as ["w", "h"]')
    for side in given:
        _number(side, sizes, what)
    return tuple(str(side) for side in given)


def _two(pair: Any, what: str) -> Tuple[Any, Any]:
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        raise LaunchError(f"{what}: two bounds are needed, as [0, 1]")
    return pair[0], pair[1]


def _inside(name: str, root: Path, what: str) -> str:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise LaunchError(f"{what}: no file {name!r} in this project")
    return path.relative_to(root.resolve()).as_posix()


def read(given: Mapping[str, Any], root: Path, inputs: str = "") -> Launch:
    """A launch as the agent wrote it, checked against the project. ``inputs``
    is the path of the script that makes its data, if it came with one."""

    if not isinstance(given, Mapping):
        raise LaunchError("a launch is one JSON object")
    unknown = set(given) - _KEYS
    if unknown:
        raise LaunchError(f"unknown: {', '.join(sorted(unknown))}")
    function = str(given.get("function") or "").strip()
    if not _FUNCTION.match(function):
        raise LaunchError(f"function: {function!r} is not a function's name")
    file = _inside(str(given.get("file") or ""), root, "file")
    chip = str(given.get("chip") or CHIPS.get(Path(file).suffix, ""))
    if chip not in ("cpu", "cuda", "metal"):
        raise LaunchError(f"file: {file} is not C, C++, CUDA or Metal")
    sizes = _sizes(given.get("sizes"), "sizes")
    args = tuple(_arg(a, i, sizes) for i, a in enumerate(given.get("args") or ()))
    if not any(a.role in ("out", "inout") for a in args if a.count):
        raise LaunchError(
            "args: no argument has role out or inout, so nothing could be checked"
        )
    also = []
    for i, other in enumerate(given.get("also") or ()):
        found = {**sizes, **_sizes(other, f"also[{i}]")}
        if set(found) != set(sizes):
            raise LaunchError(f"also[{i}]: a size that sizes does not name")
        also.append(found)
    slack = given.get("tolerance") or {}
    if not isinstance(slack, dict) or set(slack) - {"relative", "absolute"}:
        raise LaunchError("tolerance: relative and absolute, as numbers")
    for name, value in slack.items():
        if not isinstance(value, (int, float)) or not 0 <= value <= 0.1:
            raise LaunchError(f"tolerance: {name} must be between 0 and 0.1")
    flags = tuple(str(f) for f in given.get("flags") or ())
    for flag in flags:
        if not _FLAG.match(flag) or flag.startswith(("-o", "-fplugin", "-specs")):
            raise LaunchError(f"flags: {flag!r} is not taken")
    gpu = str(given.get("gpu", ""))
    if gpu and not _GPU.match(gpu):
        raise LaunchError(f"gpu: {gpu!r} is not a GPU's number or UUID")
    if chip != "metal" and any(a.picture for a in args):
        raise LaunchError("args: only Metal's textures can be made here")
    launch = Launch(
        function=function,
        file=file,
        chip=chip,
        sizes=sizes,
        args=args,
        also=tuple(also),
        tolerance={k: float(v) for k, v in slack.items()},
        flags=flags,
        sources=tuple(
            _inside(str(s), root, "sources") for s in given.get("sources") or ()
        ),
        inputs=inputs,
        grid=tuple(str(v) for v in given.get("grid") or ()),
        group=tuple(str(v) for v in given.get("group") or ()),
        threadgroup={
            str(int(k)): str(v) for k, v in (given.get("threadgroup") or {}).items()
        },
        gpu=gpu,
    )
    # A CUDA function without them is one that launches the kernel itself.
    either = launch.grid or launch.group or chip == "metal"
    if chip != "cpu" and either and not (1 <= len(launch.grid) <= 3 and launch.group):
        raise LaunchError(
            'grid and group: how many groups, and threads in one, as ["rows"], [256]'
        )
    for text in (*launch.grid, *launch.group, *launch.threadgroup.values()):
        _number(text, sizes, "grid")
    for case in (sizes, *also):
        amounts = [launch.at(a.count, case) for a in launch.data]
        if min(amounts) < 1:
            raise LaunchError(f"a buffer is empty at {case}")
        sides = [launch.at(side, case) for a in launch.data for side in a.picture]
        if sides and not 1 <= min(sides) <= max(sides) <= MOST_SIDE:
            raise LaunchError(f"a texture's side is 1 to {MOST_SIDE:,}, not at {case}")
        if sum(launch.bytes(case)) > MOST_BYTES:
            raise LaunchError(f"more than 8 GB of data at {case}")
    return launch
