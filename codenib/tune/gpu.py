# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Which of a machine's NVIDIA GPUs a kernel is measured on.

A server's GPUs are shared. One that somebody else uses gives uneven times,
and measuring on it is in their way, so an idle one is taken where there is
one, and the same one for every version of a kernel.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import List, Optional

#: More of its memory in use than this, in MB, and somebody works on it.
IDLE_MB = 600


@dataclass(frozen=True)
class Gpu:
    uuid: str
    #: What nvcc calls its kind: ``sm_90``.
    arch: str
    used_mb: float
    percent: float

    @property
    def busy(self) -> bool:
        return self.used_mb > IDLE_MB or self.percent > 5


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return 0.0


def read(listed: str) -> List[Gpu]:
    """The GPUs in what ``nvidia-smi`` prints for ``all_of``."""

    out = []
    for row in listed.splitlines():
        cells = [cell.strip() for cell in row.split(",")]
        if len(cells) == 4 and cells[0].startswith("GPU-"):
            uuid, kind, used, percent = cells
            arch = f"sm_{kind.replace('.', '')}" if _number(kind) else ""
            out.append(Gpu(uuid, arch, _number(used), _number(percent)))
    return out


def all_of() -> List[Gpu]:
    asked = "--query-gpu=uuid,compute_cap,memory.used,utilization.gpu"
    argv = ["nvidia-smi", asked, "--format=csv,noheader,nounits"]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return read(done.stdout) if done.returncode == 0 else []


def pick() -> Optional[Gpu]:
    """The one least in use; None where the person chose, or none is known."""

    found = [] if os.environ.get("CUDA_VISIBLE_DEVICES") else all_of()
    return min(found, key=lambda g: (g.busy, g.percent, g.used_mb), default=None)
