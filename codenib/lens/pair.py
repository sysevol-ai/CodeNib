# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""Portable CUDA pair evidence and the same decision for CLI and desktop."""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .experiment import Variant, check_plan
from .sweep import found

SCHEMA = "codenib.kernel-pair/1"
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Size = Annotated[int, Field(ge=1, le=8192)]
Time = Annotated[float, Field(ge=1e-9, lt=1e9)]
Samples = Annotated[list[Time], Field(min_length=5, max_length=31)]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, str_max_length=400)


class Source(Record):
    file: str
    sha256: Digest

    @model_validator(mode="after")
    def relative(self) -> Self:
        path = Path(self.file)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.suffix != ".cu"
            or "\x00" in self.file
        ):
            raise ValueError("Expected a project-relative CUDA file")
        return self


class Link(Record):
    symbol: str
    side: Literal["base", "candidate"]
    line: int = Field(gt=0)
    code: str
    call: int = Field(gt=0)


class Counters(Record):
    dram: float = Field(ge=0)
    l2: float = Field(ge=0)
    sm: float = Field(ge=0)
    occupancy: float = Field(ge=0)
    conflicts: int = Field(ge=0)


class Image(Record):
    sass: Digest
    registers: int = Field(ge=0)
    shared: int = Field(ge=0)
    counters: Counters | None = None


class Point(Record):
    """Each sample is microseconds per launch over a warm CUDA graph replay."""

    side: Size
    repeats: int = Field(ge=1)
    base: Samples
    candidate: Samples
    copy_us: Samples

    def result(self) -> dict:
        return {**self.model_dump(), **comparison(self.base, self.candidate)}


def comparison(base: list[float], candidate: list[float]) -> dict:
    ratio = statistics.median(base) / statistics.median(candidate)
    # No claim on overlapping envelopes. Additionally require a 3% margin
    # between medians, symmetrically in either direction.
    verdict = "overlap"
    if min(base) > max(candidate) and ratio > 1.03:
        verdict = "faster"
    elif max(base) < min(candidate) and ratio < 1 / 1.03:
        verdict = "slower"
    return {"ratio": ratio, "verdict": verdict}


class Kernel(Record):
    name: str = Field(pattern=r"^[A-Za-z_]\w*$")
    links: list[Link] = Field(max_length=200)
    base: Image
    candidate: Image
    points: list[Point] = Field(default_factory=list)
    failed: str = ""
    variants: dict[str, Variant] | None = None

    def result(self, complete: bool) -> dict:
        points = [point.result() for point in self.points]
        wins = sum(p["verdict"] == "faster" for p in points)
        losses = sum(p["verdict"] == "slower" for p in points)
        verdict = "incomplete"
        if self.failed:
            verdict = "rejected"
        elif complete:
            verdict = "regression" if losses else "gain" if wins else "no gain"
        # Apply the existing step detector to typical, not minimum, costs.
        levels = []
        for p in self.points:
            ns = statistics.median(p.candidate) * 1000 / p.side**2
            levels.append({"bytes": p.side**2 * 8, "ns": {"best": ns, "worst": ns}})
        step = found({"points": levels}).get("step") if len(levels) >= 4 else None
        return {
            **self.model_dump(),
            "points": points,
            "wins": wins,
            "losses": losses,
            "verdict": verdict,
            "step": step,
        }


class Pair(Record):
    format: Literal["codenib.kernel-pair/1"] = Field(alias="schema")
    measured: str
    chip: str
    environment: dict[str, str] = Field(max_length=32)
    base: Source
    candidate: Source
    runs: int = Field(ge=5, le=31)
    sides: list[Size] = Field(min_length=3, max_length=64)
    kernels: list[Kernel] = Field(min_length=1, max_length=64)
    skipped: list[str] = Field(max_length=200)
    complete: bool = False
    profile_error: str = ""

    @model_validator(mode="after")
    def paired(self) -> Self:
        if self.sides != sorted(set(self.sides)):
            raise ValueError("Sizes must be distinct and increasing")
        names = [k.name for k in self.kernels]
        if len(names) != len(set(names)) or set(names).intersection(self.skipped):
            raise ValueError("Conflicting kernel names")
        for kernel in self.kernels:
            if kernel.variants is not None:
                check_plan(kernel.variants, {"base", "candidate"}, len(self.sides))
                for key, variant in kernel.variants.items():
                    if variant.sass != getattr(kernel, key).sass:
                        raise ValueError("Launch plan contradicts compiled code")
            expected = (
                self.sides
                if self.complete and not kernel.failed
                else self.sides[: len(kernel.points)]
            )
            if [p.side for p in kernel.points] != expected:
                raise ValueError("Missing or unexpected problem size")
            for p in kernel.points:
                if {len(p.base), len(p.candidate), len(p.copy_us)} != {self.runs}:
                    raise ValueError("Missing samples")
        return self

    def result(self) -> dict:
        kernels = [kernel.result(self.complete) for kernel in self.kernels]
        statuses = {k["verdict"] for k in kernels}
        verdict = next(
            v
            for v in ("rejected", "incomplete", "regression", "gain", "no gain")
            if v in statuses
        )
        return {
            **self.model_dump(by_alias=True, exclude={"kernels"}),
            "kernels": kernels,
            "verdict": verdict,
        }
