# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Running several compiler processes at once."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from codenib._compilation_process import (
    CompilationCancelled,
    compilation_cancellation,
    run_compilation_processes,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="process groups")


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _sleeper(path) -> list[str]:
    return _python(
        f"import os, time; open({str(path)!r}, 'w').write(str(os.getpid())); "
        "time.sleep(60)"
    )


def _started(path) -> bool:
    return path.exists() and bool(path.read_text())


def _gone(path) -> bool:
    try:
        os.kill(int(path.read_text()), 0)
    except ProcessLookupError:
        return True
    return False


def test_results_keep_the_order_of_the_commands():
    results = run_compilation_processes(
        [
            _python("import sys, time; time.sleep(0.3); sys.exit(1)"),
            # More than a pipe holds.
            _python("import sys; sys.stderr.write('x' * 300_000)"),
        ],
        timeout=30,
        returncodes=(0, 1),
    )
    assert [result.returncode for result in results] == [1, 0]
    assert results[1].stderr == b"x" * 300_000


def test_the_first_failure_ends_the_others(tmp_path):
    pid = tmp_path / "pid"
    wait = (
        f"import os, sys, time\nwhile not (os.path.exists({str(pid)!r}) and "
        f"os.path.getsize({str(pid)!r})): time.sleep(0.02)\n"
        "sys.stderr.write('broken'); sys.exit(7)"
    )
    started = time.monotonic()
    with pytest.raises(subprocess.CalledProcessError) as failure:
        run_compilation_processes([_sleeper(pid), _python(wait)], timeout=30)
    assert (failure.value.returncode, failure.value.stderr) == (7, b"broken")
    assert time.monotonic() - started < 25
    assert _gone(pid)


def test_the_timeout_is_shared_and_ends_every_process(tmp_path):
    pids = [tmp_path / "one", tmp_path / "two"]
    with pytest.raises(subprocess.TimeoutExpired):
        run_compilation_processes([_sleeper(pid) for pid in pids], timeout=3)
    assert all(_gone(pid) for pid in pids if _started(pid))


def test_cancellation_ends_every_process(tmp_path):
    pids = [tmp_path / "one", tmp_path / "two"]
    with pytest.raises(CompilationCancelled):
        with compilation_cancellation(lambda: all(map(_started, pids))):
            run_compilation_processes([_sleeper(pid) for pid in pids], timeout=30)
    assert all(_gone(pid) for pid in pids)


def test_a_command_that_cannot_start_ends_the_others(tmp_path):
    pid = tmp_path / "pid"
    with pytest.raises(OSError):
        run_compilation_processes(
            [_sleeper(pid), [str(tmp_path / "missing")]], timeout=30
        )
    time.sleep(0.2)
    assert not _started(pid) or _gone(pid)
