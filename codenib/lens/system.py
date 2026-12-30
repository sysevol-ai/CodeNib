# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Source and independent replays for the normalization pipeline.

Keep these separate from CUDA event samples. A profile can be reused across
runs of the same program and device, never as a missing timing sample.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from .pair import Record, Source
from .pipeline import FILE, SIDES, STAGES

SCHEMA = "codenib.system/1"
# Useful element work only. Reduction, padding and synchronization are excluded.
# Logical global reads, writes and FLOPs per element from normalize.cu.
WORK = {
    "residual": [2, 1, 1],
    "rms": [1, 1, 3],
    "residual_rms": [2, 1, 4],
    "transpose_stage": [1, 1, 0],
    "persistent_rms": [4, 3, 7],
}


class Spec(Record):
    document: str
    fp32_tflops: float = Field(gt=0)
    bandwidth_gbs: float = Field(gt=0)


class Traffic(Record):
    dram: int = Field(ge=0)
    l2: int = Field(ge=0)
    l1: int = Field(ge=0)
    ns: float = Field(gt=0)
    fadd: int = Field(ge=0)
    fmul: int = Field(ge=0)
    ffma: int = Field(ge=0)
    conflicts: int = Field(ge=0)
    cycles_min: float = Field(ge=0)
    cycles_avg: float = Field(ge=0)
    cycles_max: float = Field(ge=0)
    waves: float = Field(ge=0)
    registers: int = Field(ge=0)
    warps: int = Field(ge=0)
    shared: int = Field(ge=0)
    blocks: int = Field(ge=0)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not self.cycles_min <= self.cycles_avg <= self.cycles_max:
            raise ValueError("Invalid active cycle range")
        return self


class Timeline(Record):
    cpu: list[list[int]]
    gpu: list[list[int]]

    @model_validator(mode="after")
    def intervals(self) -> Self:
        # CPU calls are already de-nested by the collector. Graph nodes
        # on a single stream can have overlapping reported timestamps.
        for events, serial in ((self.cpu, True), (self.gpu, False)):
            earliest = 0
            for pair in events:
                if len(pair) != 2 or not earliest <= pair[0] < pair[1]:
                    raise ValueError("Invalid stream intervals")
                earliest = pair[1] if serial else pair[0]
        return self

    @property
    def gpu_busy(self) -> list[list[int]]:
        """Union for idle-gap analysis. Keep one raw interval per graph node."""
        merged: list[list[int]] = []
        for start, end in self.gpu:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        return merged


class Capture(Record):
    traffic: dict[str, list[Traffic]] = Field(default_factory=dict)
    traces: dict[str, dict[str, Timeline]] = Field(default_factory=dict)
    stamps: list[list[int]] = Field(default_factory=list)
    stalls: dict[str, list[dict[str, int]]] = Field(default_factory=dict)
    unmapped: dict[str, list[int]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check(self) -> Self:
        for collection in (self.traffic, self.traces, self.stalls, self.unmapped):
            if collection and collection.keys() != STAGES.keys():
                raise ValueError("Missing schedule")
        for key, stages in STAGES.items():
            for collection in (self.traffic, self.stalls, self.unmapped):
                if collection and len(collection[key]) != len(stages):
                    raise ValueError("Wrong launch count")
            if self.traces:
                if set(self.traces[key]) != {"graph", "eager"}:
                    raise ValueError("Submission mode missing")
                for mode, events in self.traces[key].items():
                    if len(events.gpu) != len(stages) or len(events.cpu) != (
                        1 if mode == "graph" else len(stages)
                    ):
                        raise ValueError("Incomplete launch trace")
        if bool(self.stalls) != bool(self.unmapped) or any(
            hits < 0 for counts in self.unmapped.values() for hits in counts
        ):
            raise ValueError("Unaccounted PC samples")
        for row in self.stamps:
            if len(row) != 10 or min(row) < 0 or row[1:7] != sorted(row[1:7]):
                raise ValueError("Invalid per-block phase timestamps")
        return self


class Limits(Record):
    source: str
    threads_per_warp: int = Field(gt=0)
    registers_per_sm: int = Field(gt=0)
    reg_allocation_unit_size: int = Field(gt=0)
    max_threads_per_sm: int = Field(gt=0)
    threads_per_block: Literal[256]


class System(Record):
    format: Literal["codenib.system/1"] = Field(alias="schema")
    chip: str
    arch: str
    program: Source
    lines: list[str]
    stages: dict[str, list[str]]
    element_bytes: Literal[4]
    work: dict[str, list[int]]
    grid_sync: list[int]
    anchors: dict[str, int]
    spec: Spec | None = None
    compiler: str = ""
    limits: Limits | None = None
    sync_sites: dict[str, list[int]] = Field(default_factory=dict)
    sass_lines: dict[str, list[int]] = Field(default_factory=dict)
    sass: dict[str, list[str]] = Field(default_factory=dict)
    probes: dict[str, Traffic] = Field(default_factory=dict)
    sizes: dict[str, Capture] = Field(default_factory=dict)
    origins: dict[str, str] = Field(default_factory=dict)
    sms: int = Field(default=0, ge=0)
    resident: int = Field(default=0, ge=0)
    instrument_sha256: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        body = ("\n".join(self.lines) + "\n").encode()
        if (
            self.program.file != FILE
            or hashlib.sha256(body).hexdigest() != self.program.sha256
        ):
            raise ValueError("Source mismatch")
        if self.work != WORK:
            raise ValueError("Unexpected useful work model")
        if (
            self.stages != STAGES
            or self.grid_sync
            != [
                i
                for i, line in enumerate(self.lines, 1)
                if line.strip() == "grid.sync();"
            ]
            or len(self.grid_sync) != 2
        ):
            raise ValueError("Unexpected pipeline layout")
        if set(self.anchors) != set(sum(STAGES.values(), [])) or any(
            not 1 <= i <= len(self.lines) or f"void {key}(" not in self.lines[i - 1]
            for key, i in self.anchors.items()
        ):
            raise ValueError("Unbound CUDA stage")
        if self.probes and set(self.probes) != {"dram", "l2", "l1", "fma"}:
            raise ValueError("Missing microbenchmark")
        if self.probes and (
            not self.probes["fma"].ffma
            or any(
                not getattr(self.probes[level], level) for level in ("dram", "l2", "l1")
            )
        ):
            raise ValueError("Empty microbenchmark")
        if self.sass and (
            self.sass.keys() != self.anchors.keys() or not all(self.sass.values())
        ):
            raise ValueError("Incomplete disassembly")
        if self.sass_lines:
            if self.sass_lines.keys() != self.sass.keys() or any(
                len(lines) != len(self.sass[key])
                or any(n < 0 or n > len(self.lines) for n in lines)
                for key, lines in self.sass_lines.items()
            ):
                raise ValueError("Unbound SASS source location")
            expected = {
                str(line): [
                    i
                    for i, n in enumerate(self.sass_lines["persistent_rms"])
                    if n == line
                ]
                for line in self.grid_sync
            }
            if self.sync_sites != expected:
                raise ValueError("Invalid or repeated synchronization instruction")
        locations = [i for indices in self.sync_sites.values() for i in indices]
        if len(set(locations)) != len(locations):
            raise ValueError("Repeated synchronization instruction")
        for line, offsets in self.sync_sites.items():
            if line not in {str(n) for n in self.grid_sync} or any(
                not 0 <= idx < len(self.sass.get("persistent_rms", []))
                for idx in offsets
            ):
                raise ValueError("Unbound synchronization instruction")
        if self.spec and self.chip != "NVIDIA H100 PCIe":
            raise ValueError("Specifications are for the PCIe model only")
        for n, capture in self.sizes.items():
            if n not in {str(i) for i in SIDES}:
                raise ValueError("Unrecognized side")
            if capture.stamps:
                placement = Counter(row[0] for row in capture.stamps)
                if len(capture.stamps) != min(int(n), self.sms * self.resident):
                    raise ValueError("Unexpected grid size")
                if (
                    len(placement) > self.sms
                    or max(placement.values()) > self.resident
                    or min(row[1] for row in capture.stamps) != 0
                    or not re.fullmatch("[0-9a-f]{64}", self.instrument_sha256)
                ):
                    raise ValueError("Invalid instrumented grid")
            for counts in capture.stalls.values():
                if any(
                    not line.isdecimal()
                    or not 1 <= int(line) <= len(self.lines)
                    or hits < 0
                    for group in counts
                    for line, hits in group.items()
                ):
                    raise ValueError("Invalid line attribution")
        return self


def disassemble(
    text: str, sites: dict[str, list[int]], lines: dict[str, list[int]]
) -> dict[str, list[str]]:
    """Map each non-padding instruction to the outermost CUDA call site.

    nvdisasm -gi lists inline frames from callee to caller before each
    instruction. Zero denotes a missing location in the example source.
    """
    code = {}
    entry = ""
    anchor = ""
    for line in text.splitlines():
        if section := re.match(r"\s*\.section\s+\.text\.([^,]+),", line):
            entry = section[1]
            code[entry] = []
            lines[entry] = []
            anchor = ""
        elif "//## File " in line:
            matched = re.findall(r'"[^"]*normalize\.cu", line (\d+)', line)
            anchor = matched[-1] if matched else ""
        elif entry and (
            instr := re.match(r"\s*/\*[a-fA-F0-9]+\*/\s+([@A-Z].*?);", line)
        ):
            body = " ".join(instr[1].split())
            if body != "NOP":
                if entry == "persistent_rms" and anchor in sites:
                    sites[anchor].append(len(code[entry]))
                lines[entry].append(int(anchor or 0))
                code[entry].append(body)
    return code


def layout(root: Path, chip: str, arch: str) -> System:
    source = (root / FILE).read_bytes()
    lines = source.decode().splitlines()
    return System(
        schema=SCHEMA,
        chip=chip,
        arch=arch,
        program=Source(file=FILE, sha256=hashlib.sha256(source).hexdigest()),
        lines=lines,
        stages=STAGES,
        element_bytes=4,
        work=WORK,
        grid_sync=[
            i for i, line in enumerate(lines, 1) if line.strip() == "grid.sync();"
        ],
        anchors={
            key: next(i for i, line in enumerate(lines, 1) if f"void {key}(" in line)
            for key in sorted(set(sum(STAGES.values(), [])))
        },
    )
