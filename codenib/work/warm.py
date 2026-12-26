# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib work hook`` without starting Python for each step of an agent.

A hook runs before and after every tool call, and most of its time went into
importing CodeNib. While the app runs agents it keeps one helper process that
has the modules loaded and forks for each hook. The hook's command is then
``ask.py``, which hands its input and environment to the helper, or runs the
usual command when the helper does not answer.
"""

from __future__ import annotations

import atexit
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

ASK = Path(__file__).with_name("ask.py")

_lock = threading.Lock()
_helper: Optional["subprocess.Popen[bytes]"] = None
_socket = ""


def address() -> str:
    """The helper's socket, starting the helper if none runs; "" where there
    cannot be one. It may not listen yet: ``ask.py`` does not wait for it."""

    global _helper, _socket
    if not hasattr(os, "fork") or not hasattr(socket, "AF_UNIX"):
        return ""
    with _lock:
        if _helper is not None and _helper.poll() is None:
            return _socket
        try:
            if not _socket:
                # Private to this user: hooks send their environment here.
                folder = tempfile.mkdtemp(prefix="codenib-")
                atexit.register(shutil.rmtree, folder, ignore_errors=True)
                _socket = str(Path(folder) / "hooks")
            package = str(Path(__file__).resolve().parents[2])
            path = os.pathsep.join(
                p for p in (package, os.environ.get("PYTHONPATH")) if p
            )
            _helper = subprocess.Popen(
                [sys.executable, "-m", "codenib.work.warm", _socket],
                # It ends when this pipe closes, so when this process does.
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(Path(_socket).parent),
                env={**os.environ, "PYTHONPATH": path, "PYTHONSAFEPATH": "1"},
                start_new_session=True,
            )
        except OSError:
            return ""
        return _socket


def _answer(connection: socket.socket) -> None:
    """In a fork: run one hook as its own process would."""

    from .hooks import run_hook

    with connection.makefile("rb") as stream:
        asked = json.loads(stream.read())
    os.environ.clear()
    os.environ.update(asked["env"])
    os.chdir(asked["cwd"])
    os.dup2(connection.fileno(), 1)
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", closefd=False)
    run_hook(asked["agent"], asked["event"], asked["stdin"])
    sys.stdout.flush()


def serve(path: str) -> None:
    # What the hooks import when they run, loaded once.
    from ..memory import hooks as _memory  # noqa: F401
    from ..wiki import doc_watch as _docs  # noqa: F401
    from . import board as _board  # noqa: F401
    from . import hooks as _hooks  # noqa: F401
    from . import peers as _peers  # noqa: F401

    Path(path).unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    listener.listen(64)
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    while True:
        ready, _, _ = select.select([listener, sys.stdin], [], [])
        if sys.stdin in ready:  # nothing is ever written: the app is gone
            return
        connection, _ = listener.accept()
        if os.fork() == 0:
            try:
                signal.signal(signal.SIGCHLD, signal.SIG_DFL)
                listener.close()
                _answer(connection)
            finally:
                os._exit(0)
        connection.close()


if __name__ == "__main__":
    serve(sys.argv[1])
