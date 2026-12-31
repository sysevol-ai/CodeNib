# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Project CUDA inline locations onto a transient CodeGraph for each build.

A reference here means that instructions in an entry were attributed to a
source function. It does not imply a runtime call or complete line coverage.
Only single translation units with distinct, top-level functions are supported.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..code_chunking.cpp_chunker import CppCodeChunker
from ..graph.code_graph import CodeGraph
from ..types import EDGE_TYPE_REFERENCE, NODE_TYPE_FUNCTION
from .sweep import CannotRun

# One explicit ABI. Never guess the arguments of an arbitrary .cu entry.
_ENTRY = re.compile(
    r'extern\s+"C"\s+__global__\s+void\s+(\w+)\s*\(\s*'
    r"const\s+float\s*\*\s*\w+\s*,\s*float\s*\*\s*\w+\s*,"
    r"\s*int\s+\w+\s*,\s*int\s+\w+\s*\)\s*{"
)


@dataclass
class Build:
    binary: Path
    graph: CodeGraph
    bodies: dict[str, list[str]]
    sass: dict[str, str]
    anchors: dict[tuple[str, str], int]
    outside: list[str]


def project(source: str, unit: Path, binary: Path, disassembly: str) -> Build:
    """Use the same bytes for line mapping and compilation, with 0-based anchors."""
    plain = re.sub(
        r'extern\s+"C"|__global__|__device__|__forceinline__',
        lambda m: re.sub(r"[^\n]", " ", m[0]),
        source,
    )
    chunks = CppCodeChunker(chunk_depth=1).chunk_source(plain, file_path=unit.name)
    graph = CodeGraph()
    graph.add_file_node(unit.name)
    lines = source.splitlines()
    owner = {}
    bodies = {}
    for chunk in chunks:
        if chunk.chunk_type != "function":
            continue
        name, start, end = chunk.name, chunk.start_line, chunk.end_line
        if name in bodies or start in owner:
            raise CannotRun("Use distinct top-level CUDA functions on separate lines")
        graph.add_symbol_node(name, start, start, end, symbol_type=NODE_TYPE_FUNCTION)
        bodies[name] = lines[start : end + 1]
        owner.update(dict.fromkeys(range(start, end + 1), name))

    entries = set(_ENTRY.findall(source))
    code: dict[str, list[str]] = {}
    anchors = {}
    entry = ""
    for row in disassembly.splitlines():
        section = re.match(r"\s*\.section\s+\.text\.([^,]+),", row)
        if section:
            entry = section[1]
            code[entry] = []
            graph.update_current_scope(entry)
        if not entry:
            continue
        if "STO_CUDA_ENTRY" in row and entry not in entries:
            raise CannotRun(f"Unsupported entry {entry}. Use the float matrix ABI.")
        if re.match(r"\s*/\*[0-9a-fA-F]+\*/", row):
            code[entry].append(row.strip())
        if "//## File " not in row or entry not in entries:
            continue
        trace = [
            int(line) - 1
            for file, line in re.findall(r'"([^"]+)", line (\d+)', row)
            if Path(file) == unit
        ]
        if not trace or owner.get(trace[-1]) != entry:
            continue
        for line in trace[:-1]:
            target = owner.get(line)
            if target and target != entry and (entry, target) not in anchors:
                anchors[entry, target] = trace[-1]
                graph.add_symbol_reference(target, anchor_line=trace[-1])

    if (
        not entries
        or set(code) != entries
        or not entries <= bodies.keys()
        or not all(code.values())
    ):
        raise CannotRun(
            "Expected self-contained float matrix kernels with inlined helpers"
        )
    sass = {
        k: hashlib.sha256("\n".join(v).encode()).hexdigest() for k, v in code.items()
    }
    outside = [s for n, s in enumerate(lines) if n not in owner and s.strip()]
    return Build(binary, graph, bodies, sass, anchors, outside)


def compile_unit(source: bytes, directory: Path, arch: str) -> Build:
    directory.mkdir()
    unit = directory / "unit.cu"
    unit.write_bytes(source)
    binary = directory / "unit.cubin"
    subprocess.run(
        [
            "nvcc",
            f"-arch=sm_{arch}",
            "-lineinfo",
            "-cubin",
            str(unit),
            "-o",
            str(binary),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    listing = subprocess.run(
        ["nvdisasm", "-gi", "-c", str(binary)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return project(source.decode(), unit, binary, listing.stdout.decode())


def affected(base: Build, candidate: Build) -> dict[str, list[dict]]:
    """Union both builds' witnesses, including helpers removed in the edit.

    Always include changed instructions, even without line information. An
    unplaced edit or a changed helper with no witnesses widens to every entry.
    """
    if base.sass.keys() != candidate.sass.keys():
        raise CannotRun("Both files must export the same CUDA entries")
    changed = sorted(
        key
        for key in base.bodies.keys() | candidate.bodies.keys()
        if base.bodies.get(key) != candidate.bodies.get(key)
    )
    hits: dict[str, list[dict]] = {}
    unknown = base.outside != candidate.outside
    for symbol in changed:
        seen = False
        for side, build in (("candidate", candidate), ("base", base)):
            if symbol not in build.bodies:
                continue
            graph = build.graph
            vertices = graph.get_predecessors(symbol, [EDGE_TYPE_REFERENCE])
            callers = [graph.graph.vs[v]["name"] for v in vertices]
            if symbol in build.sass:
                callers.append(symbol)
            for kernel in callers:
                seen = True
                links = hits.setdefault(kernel, [])
                if any(link["symbol"] == symbol for link in links):
                    continue
                start = graph.symbol_ranges[symbol][0]
                other = base if side == "candidate" else candidate
                before = other.bodies.get(symbol, [])
                after = build.bodies[symbol]
                offset = next(
                    (
                        n
                        for n, s in enumerate(after)
                        if n >= len(before) or before[n] != s
                    ),
                    0,
                )
                links.append(
                    dict(
                        symbol=symbol,
                        side=side,
                        line=start + offset + 1,
                        code=after[offset].strip()[:250],
                        call=build.anchors.get((kernel, symbol), start) + 1,
                    )
                )
        if not seen:
            unknown = True
    for kernel in base.sass:
        if unknown or base.sass[kernel] != candidate.sass[kernel]:
            hits.setdefault(kernel, [])
    if not hits:
        raise CannotRun("No source change found. Choose two different versions.")
    return dict(sorted(hits.items()))
