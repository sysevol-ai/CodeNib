# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""One version of a kernel, compiled with what runs it into one library.

The file that holds the kernel is included in a small generated one, so a
static function, a template or a mangled name can be called like any other.
No shell is involved, and nothing is written into the project.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Callable, List, Optional, Set

from ..annotations import confine
from ..annotations.person_env import own_environ
from .launch import TYPES, Launch, LaunchError

DEVICE = Path(__file__).parent / "device"
TIMEOUT = 180
#: Asked while a kernel is built or run: whether nobody waits for it any more.
STOPPED: ContextVar[Callable[[], bool]] = ContextVar("stopped", default=lambda: False)
_CPP = (".cc", ".cpp", ".cxx", ".hpp")
#: Never the person's to set: they decide what is built, not how fast it is.
_LAST = ("-gdwarf-4", "-fPIC", "-shared")


class BuildError(RuntimeError):
    """The compiler's own words."""


def _quoted(name: object) -> str:
    """A path, or a name, as a C string."""

    return '"' + str(name).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _call(launch: Launch) -> str:
    """The kernel's arguments, as C writes them."""

    passed: List[str] = []
    at = 0
    for a in launch.args:
        kind = a.cast or TYPES[a.type][0]
        if a.count:
            passed.append(f"({kind} *)cn_b[{at}]")
            at += 1
        else:
            passed.append(f"({kind})({_plain(launch, a.value)})")
    return ", ".join(passed)


def _plain(launch: Launch, value: str) -> str:
    try:
        return launch.c(value)
    except LaunchError:
        return value  # a number with a fraction


def _named(launch: Launch) -> str:
    names = "".join(
        f"  const long {name} = cn_s[{i}]; (void){name};\n"
        for i, name in enumerate(launch.sizes)
    )
    return names


def _dim(launch: Launch, texts: tuple) -> str:
    three = [launch.c(t) for t in texts] + ["1"] * (3 - len(texts))
    return ", ".join(f"(unsigned)({t})" for t in three)


def entry(launch: Launch, kernel: Path) -> str:
    """The generated file: the kernel's own, then one plain function."""

    say = f"#include {_quoted(kernel)}\n#include <stdint.h>\n"
    if launch.chip == "metal":
        return _metal_entry(launch)
    plain = '#ifdef __cplusplus\nextern "C"\n#endif\n'
    head = plain + "void cn_call(void **cn_b, const long *cn_s) {\n" + _named(launch)
    if launch.chip == "cuda" and launch.grid:
        grid = f"dim3({_dim(launch, launch.grid)}), dim3({_dim(launch, launch.group)})"
        return f"{say}{head}  {launch.function}<<<{grid}>>>({_call(launch)});\n}}\n"
    return f"{say}{head}  {launch.function}({_call(launch)});\n}}\n"


def _metal_entry(launch: Launch) -> str:
    """How the kernel is dispatched, for ``metal.m`` to read."""

    lines = ["#include <stdint.h>", "#include <string.h>", ""]
    lines.append(f"const char *cn_kernel = {_quoted(launch.function)};")
    lines.append("void cn_shape(const long *cn_s, unsigned *cn_to) {")
    lines.append(_named(launch).rstrip("\n"))
    three = [*launch.grid, *["1"] * (3 - len(launch.grid))]
    three += [*launch.group, *["1"] * (3 - len(launch.group))]
    for i, text in enumerate(three):
        lines.append(f"  cn_to[{i}] = (unsigned)({launch.c(text)});")
    lines += ["}", "/* the bytes of a plain number, or 0 for the next buffer */"]
    lines.append("int cn_argument(int i, const long *cn_s, void *cn_to) {")
    lines.append(_named(launch).rstrip("\n"))
    for i, a in enumerate(launch.args):
        if a.count:
            continue
        kind = TYPES[a.type][0]
        lines.append(
            f"  if (i == {i}) {{ {kind} v = ({kind})({_plain(launch, a.value)});"
            " memcpy(cn_to, &v, sizeof v); return (int)sizeof v; }"
        )
    lines += ["  return 0;", "}", f"int cn_arguments = {len(launch.args)};"]
    lines.append(
        "/* the pixels of buffer i, if it is a picture: 1, 2 or 4 bytes a number */"
    )
    lines.append("int cn_picture(int i, const long *cn_s, unsigned *cn_to) {")
    lines.append(_named(launch).rstrip("\n"))
    for i, a in enumerate(launch.data):
        if a.picture:
            w, h = (launch.c(side) for side in a.picture)
            wide = {"uint8": 1, "half": 2, "float": 4}[a.type]
            lines.append(
                f"  if (i == {i}) {{ cn_to[0] = (unsigned)({w}); "
                f"cn_to[1] = (unsigned)({h}); return {wide}; }}"
            )
    lines += ["  return 0;", "}"]
    lines.append("/* the bytes of threadgroup buffer i, or 0 */")
    lines.append("long cn_threadgroup(int i, const long *cn_s) {")
    lines.append(_named(launch).rstrip("\n"))
    for i, text in launch.threadgroup.items():
        lines.append(f"  if (i == {i}) return (long)({launch.c(text)});")
    lines += ["  return 0;", "}", ""]
    return "\n".join(lines)


def _run(argv: List[str], cwd: Path) -> str:
    try:
        process = subprocess.Popen(
            boxed(argv, cwd),
            cwd=cwd,
            env=own_environ(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            # A compiler starts others: they end with it.
            start_new_session=True,
        )
    except FileNotFoundError:
        raise BuildError(f"{argv[0]} is not installed on this machine") from None
    until = time.monotonic() + TIMEOUT
    with process:
        while True:
            try:
                out, said = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                late = time.monotonic() > until
                if late or STOPPED.get()():
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                    why = f"did not end within {TIMEOUT} s" if late else "was stopped"
                    raise BuildError(f"{argv[0]} {why}") from None
    if process.returncode:
        words = (said or out).strip()
        raise BuildError(words[:4000] or f"{argv[0]} failed")
    return out


def boxed(argv: List[str], folder: Path) -> List[str]:
    """``argv`` so that it writes only in ``folder`` and the temporary ones: an
    agent wrote what is built and run here. Only macOS brings what that takes."""

    if not confine.available():
        return argv
    return confine.confined(argv, folder, edit=True)


def _compiler(*names: str) -> str:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return names[0]


def _nvcc() -> str:
    found = shutil.which("nvcc")
    if found:
        return found
    for home in (os.environ.get("CUDA_HOME"), "/usr/local/cuda"):
        if home and (Path(home) / "bin/nvcc").is_file():
            return str(Path(home) / "bin/nvcc")
    return "nvcc"


def _cupti(nvcc: Path) -> List[str]:
    """What finds the lines a GPU spends its time on, if the toolkit has it."""

    home = nvcc.parent.parent
    for root in (home / "extras" / "CUPTI", home):
        if not (root / "include" / "cupti_pcsampling.h").is_file():
            continue
        for folder in (root / "lib64", root / "lib", home / "lib64"):
            for library in sorted(folder.glob("libcupti.so*")):
                found = ["-DCN_CUPTI", "-I", str(root / "include")]
                for word in (str(library), "-rpath", str(folder)):
                    found += ["-Xlinker", word]
                return found
    return []


def _compile(launch: Launch) -> List[str]:
    """The compiler and the flags that decide what the kernel becomes."""

    if launch.chip == "cuda":
        return [_nvcc(), *launch.flags]
    flags = list(launch.flags) or ["-O3", "-march=native"]
    if Path(launch.file).suffix in _CPP:
        return [_compiler("c++", "g++", "clang++"), *flags]
    return [_compiler("cc", "gcc", "clang"), *flags]


def _folders(launch: Launch, *roots: Path) -> List[str]:
    out = []
    for root in roots:
        out += ["-I", str((root / launch.file).parent), "-I", str(root)]
    return [*out, "-I", str(DEVICE)]


def _entry_file(launch: Launch, kernel: Path, into: Path) -> Path:
    ending = {"cuda": ".cu", "metal": ".c"}.get(launch.chip)
    ending = ending or (".cpp" if Path(launch.file).suffix in _CPP else ".c")
    source = into / f"entry{ending}"
    source.write_text(entry(launch, kernel), "utf-8")
    return source


def _made_from(rule: str) -> List[Path]:
    """The files a compiler's Makefile rule names; it escapes spaces in them."""

    words = re.findall(r"(?:\\.|[^\s\\])+", rule.partition(":")[2])
    return [Path(re.sub(r"\\([ #])", r"\1", w).replace("$$", "$")) for w in words]


def snapshot(launch: Launch, root: Path, tree: Path) -> List[str]:
    """Copy the kernel's file, and every file of the project it is built from,
    to ``tree``. Returns their paths."""

    root = root.resolve()
    named = [launch.file, *launch.sources]
    if launch.chip == "metal":
        found = _metal_files(root / launch.file, [(root / launch.file).parent, root])
    else:
        found = []
        tree.mkdir(parents=True, exist_ok=True)
        source = _entry_file(launch, root / launch.file, tree)
        try:
            for one in (source, *(root / s for s in launch.sources)):
                argv = [*_compile(launch), *_folders(launch, root), "-MM", str(one)]
                found += _made_from(_run(argv, tree))
        finally:
            source.unlink(missing_ok=True)
    for path in found:
        path = path.resolve()
        if path.is_relative_to(root) and path.is_file():
            named.append(path.relative_to(root).as_posix())
    kept = sorted(set(named))
    for name in kept:
        to = tree / name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, to)
    return kept


def build(launch: Launch, root: Path, tree: Path, into: Path) -> Path:
    """The library of the version in ``tree`` (see ``snapshot``); ``root`` is
    the checkout, for what is not the project's own."""

    into.mkdir(parents=True, exist_ok=True)
    library, kernel = into / "kernel.so", (tree / launch.file).resolve()
    beside = _folders(launch, tree, root)
    others = [str(tree / s) for s in launch.sources]
    source = _entry_file(launch, kernel, into)
    if launch.chip == "cuda":
        argv = [*_compile(launch), "-lineinfo", *beside, "--compiler-options"]
        argv += ["-fPIC", "-shared", "-g", "-o", str(library), str(source)]
        argv += [str(DEVICE / "cuda.cu"), *others, "-lcuda"]
        sampling = _cupti(Path(shutil.which(argv[0]) or argv[0]).resolve())
        try:
            _run([*argv, *sampling], into)
        except BuildError:
            if not sampling:
                raise
            _run(argv, into)  # and no lines are found, but the rest is
        return library
    if launch.chip == "metal":
        if sys.platform != "darwin":
            raise BuildError("Metal runs on a Mac only")
        given = [f[2:].partition("=") for f in launch.flags if f.startswith("-D")]
        head = "".join(f"#define {name} {value or 1}\n" for name, _, value in given)
        text = whole_metal(kernel, [kernel.parent, tree])
        (into / "kernel.metal").write_text(head + text, "utf-8")
        argv = ["clang", "-fobjc-arc", "-O2", *beside, *_LAST, "-o", str(library)]
        argv += [str(source), str(DEVICE / "metal.m")]
        _run([*argv, "-framework", "Metal", "-framework", "Foundation"], into)
        return library
    device = into / "device.o"
    openmp = [f for f in launch.flags if f == "-fopenmp"]
    only_c = ["-O3", "-march=native", "-fPIC", *openmp]
    c = _compiler("cc", "gcc", "clang")
    _run([c, *only_c, "-c", "-o", str(device), str(DEVICE / "cpu.c")], into)
    argv = [*_compile(launch), *beside, *_LAST, "-o", str(library), str(source)]
    argv += [str(device), *others, "-lm"]
    if sys.platform != "darwin":
        argv += ["-lpthread", "-lrt"]
    _run(argv, into)
    return library


def _metal_files(kernel: Path, folders: List[Path]) -> List[Path]:
    out, todo = [], [kernel]
    while todo:
        path = todo.pop()
        if path in out or not path.is_file():
            continue
        out.append(path)
        for name in re.findall(
            r'^\s*#include "([^"]+)"', path.read_text("utf-8"), re.M
        ):
            todo += [(f / name).resolve() for f in (path.parent, *folders)]
    return out


def whole_metal(
    kernel: Path, folders: List[Path], seen: Optional[Set[Path]] = None
) -> str:
    """The file with its own includes written in, each once: a Mac without Xcode
    compiles Metal from one text only. Lines keep the numbers they have in the
    file."""

    seen = {kernel.resolve()} if seen is None else seen
    out = [f"#line 1 {_quoted(kernel.name)}"]
    for n, line in enumerate(kernel.read_text("utf-8").splitlines(), 1):
        name = line.split('"')[1] if line.lstrip().startswith('#include "') else ""
        found = next(
            (
                f / name
                for f in (kernel.parent, *folders)
                if name and (f / name).is_file()
            ),
            None,
        )
        if found is None:
            out.append(line)
        elif found.resolve() not in seen:
            seen.add(found.resolve())
            out.append(whole_metal(found, folders, seen))
            out.append(f"#line {n + 1} {_quoted(kernel.name)}")
    return "\n".join(out) + "\n"
