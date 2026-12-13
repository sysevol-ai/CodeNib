# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Cancel compiler subprocesses before their build releases its lock."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import IO, Callable, Iterator, Sequence

_cancelled: ContextVar[Callable[[], bool] | None] = ContextVar(
    "compilation_cancelled", default=None
)


class CompilationCancelled(BaseException):
    """Unwind the build instead of entering a provider's failure fallback."""


def check_compilation_cancelled() -> None:
    cancelled = _cancelled.get()
    if cancelled is not None and cancelled():
        raise CompilationCancelled("Graph preparation cancelled")


@contextmanager
def compilation_cancellation(cancelled: Callable[[], bool]) -> Iterator[None]:
    token = _cancelled.set(cancelled)
    try:
        check_compilation_cancelled()
        yield
        check_compilation_cancelled()
    finally:
        _cancelled.reset(token)


def run_compilation_process(cmd, *, timeout, check=True, **popen_kwargs):
    """Reap one process group before cancellation unwinds the compiler lock.

    The cancellation scope is local to the build thread. Synchronous callers
    retain the original single-communicate timeout behavior.
    """
    check_compilation_cancelled()
    if popen_kwargs.pop("capture_output", False):
        if "stdout" in popen_kwargs or "stderr" in popen_kwargs:
            raise ValueError("capture_output cannot be combined with stdout/stderr")
        popen_kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen(
        cmd, start_new_session=os.name == "posix", **popen_kwargs
    ) as proc:
        try:
            if _cancelled.get() is None:
                stdout, stderr = proc.communicate(timeout=timeout)
            else:
                deadline = time.monotonic() + timeout
                while True:
                    check_compilation_cancelled()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(cmd, timeout)
                    try:
                        stdout, stderr = proc.communicate(timeout=min(0.1, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            raise subprocess.TimeoutExpired(cmd, timeout) from None
        except BaseException:
            try:
                if os.name == "posix":
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:  # pragma: no cover - Windows runner
                    proc.kill()
            except ProcessLookupError:
                pass
            proc.communicate()
            raise
        retcode = proc.poll()
        if check and retcode:
            raise subprocess.CalledProcessError(
                retcode, cmd, output=stdout, stderr=stderr
            )
        return subprocess.CompletedProcess(cmd, retcode, stdout, stderr)


def run_compilation_processes(
    commands: Sequence[Sequence[str]],
    *,
    timeout: float,
    returncodes: Sequence[int] = (0,),
    cwd=None,
) -> list[subprocess.CompletedProcess]:
    """Run ``commands`` at once, and leave none of them running.

    Every command succeeds (exits with one of ``returncodes``), or the first
    failure, the shared ``timeout`` or a cancellation ends them all: each runs
    in a process group of its own, and every group is killed and reaped before
    the exception leaves. Results come back in the order of ``commands``.
    """

    check_compilation_cancelled()
    deadline = time.monotonic() + timeout
    # A file, unlike a pipe, never fills up while another process is waited on.
    started: list[tuple[Sequence[str], subprocess.Popen, IO[bytes]]] = []
    results: dict[int, subprocess.CompletedProcess] = {}
    try:
        for command in commands:
            errors = tempfile.TemporaryFile()
            try:
                process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=errors,
                    start_new_session=os.name == "posix",
                )
            except BaseException:
                errors.close()
                raise
            started.append((command, process, errors))
        while len(results) < len(started):
            check_compilation_cancelled()
            waiting = None
            for index, (command, process, errors) in enumerate(started):
                if index in results:
                    continue
                returncode = process.poll()
                if returncode is None:
                    waiting = waiting or process
                    continue
                errors.seek(0)
                stderr = errors.read()
                if returncode not in returncodes:
                    raise subprocess.CalledProcessError(
                        returncode, command, stderr=stderr
                    )
                results[index] = subprocess.CompletedProcess(
                    command, returncode, stderr=stderr
                )
            if waiting is None:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(waiting.args, timeout)
            try:
                waiting.wait(timeout=min(0.1, remaining))
            except subprocess.TimeoutExpired:
                pass
        return [results[index] for index in range(len(started))]
    finally:
        for _, process, _ in started:
            if process.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:  # pragma: no cover - Windows runner
                        process.kill()
                except ProcessLookupError:
                    pass
        for _, process, errors in started:
            process.wait()
            errors.close()
