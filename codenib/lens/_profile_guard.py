# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Supervise one profiler and its client process group on the shared host."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from .cuda import device_status, require_idle


def _owned(pid, leader):
    # Some profilers start their target in a distinct session.
    while pid > 1:
        if pid == leader or os.getsid(pid) == leader:
            return True
        pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    return False


@contextmanager
def _monitor():
    import pynvml as nv

    nv.nvmlInit()
    try:
        devices = [
            nv.nvmlDeviceGetHandleByIndex(i) for i in range(nv.nvmlDeviceGetCount())
        ]

        def foreign(leader):
            for device in devices:
                for item in nv.nvmlDeviceGetComputeRunningProcesses(device):
                    try:
                        if not _owned(item.pid, leader):
                            return True
                    except (OSError, ValueError, IndexError):
                        # A client we could not attribute cannot yield clean data.
                        return True
            return False

        yield foreign
    finally:
        nv.nvmlShutdown()


def _stop(p):
    try:
        os.killpg(p.pid, signal.SIGINT)
    except ProcessLookupError:
        return
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait(timeout=5)


def profile_command(argv, timeout):
    """Check before and after every command, and every 50 ms during it.

    The caller owns the private reports. It may promote only a clean pair.
    Only the newly created session's process group receives stop signals.
    """
    require_idle()
    contaminated = False
    samples = 0
    with _monitor() as foreign, subprocess.Popen(argv, start_new_session=True) as p:
        deadline = time.monotonic() + timeout
        try:
            while p.poll() is None:
                samples += 1
                if foreign(p.pid):
                    contaminated = True
                    _stop(p)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    p.wait(timeout=min(0.05, remaining))
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            _stop(p)
            raise
        finally:
            status = device_status()
            contaminated = contaminated or bool(status.get("foreign"))
            if not status:
                raise RuntimeError("Could not verify GPU after profiling")
        if p.returncode and not contaminated:
            raise subprocess.CalledProcessError(p.returncode, argv)
    return {"samples": samples, "contaminated": contaminated}
