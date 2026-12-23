# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A project's web page, served from one of its checkouts while it is looked at.

The person picks a command or types one; CodeNib runs it in the checkout, reads
the address it prints, and the window shows that address in a tab. One server
runs per checkout. All end with CodeNib.

What is offered comes from ``.claude/launch.json`` (as Claude Code's own app
reads it), the ``dev``-like scripts of ``package.json``, and the command used
here last. Nothing runs until the person starts it.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from ..paths import repo_state_dir

_URL = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d+)?[^\s\"'<>()\[\]]*"
)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SCRIPTS = ("dev", "start", "serve", "preview", "storybook")
_LOCKS = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "bun.lockb": "bun",
    "bun.lock": "bun",
}
#: Serves the files as they are, for pages that need no build.
FILES = "files"
_LOG_CHARS = 4000


class PreviewError(Exception):
    """A server that cannot be started, in words for the person."""


class _Server:
    def __init__(self, folder: Path, command: str, port: Optional[int]) -> None:
        from .agents import agent_env

        self.command = command
        self.port = port
        self.log = tempfile.TemporaryFile()  # noqa: SIM115 - closed in stop()
        argv: Any = ["/bin/sh", "-c", command]
        if command == FILES:
            argv = [sys.executable, "-I", "-u", "-m", "http.server", "0"]
            argv += ["--bind", "127.0.0.1"]
        env = agent_env(folder)
        env.update(BROWSER="none", PYTHONUNBUFFERED="1", NO_COLOR="1")
        if port:
            env["PORT"] = str(port)
        self.process = subprocess.Popen(
            argv,
            cwd=str(folder),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def said(self) -> str:
        size = os.fstat(self.log.fileno()).st_size
        start = max(0, size - 200_000)
        text = os.pread(self.log.fileno(), size - start, start)
        return _ANSI.sub("", text.decode("utf-8", "replace"))

    def url(self) -> str:
        """Where it answers; "" until it does."""

        if self.port:
            url = f"http://localhost:{self.port}/"
        else:
            found = _URL.search(self.said())
            url = found[0].rstrip(".,;:") if found else ""
            url = re.sub(r"//(0\.0\.0\.0|\[::\])", "//localhost", url)
        return url if url and _answers(url) else ""

    def running(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        for sign in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.process.pid, sign)
            except OSError:
                break
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                continue
        self.log.close()


_servers: Dict[str, _Server] = {}
_lock = threading.Lock()


def _answers(url: str) -> bool:
    at = urlsplit(url)
    try:
        port = at.port or (443 if at.scheme == "https" else 80)
        with socket.create_connection((at.hostname or "", port), timeout=0.5):
            return True
    except (OSError, ValueError):
        return False


def _read(path: Path) -> Dict[str, Any]:
    try:
        found = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _kept(repo: Path) -> Path:
    return repo_state_dir(repo) / "preview.json"


def commands(repo: Path, folder: Path) -> List[Dict[str, Any]]:
    """What can serve the project's pages: ``{"name", "command", "port"}``."""

    found: List[Dict[str, Any]] = []

    def offer(name: str, command: str, port: Optional[int] = None) -> None:
        if command and all(command != each["command"] for each in found):
            found.append({"name": name, "command": command, "port": port})

    last = _read(_kept(repo))
    if isinstance(last.get("command"), str):
        port = last.get("port")
        offer("Last used", last["command"], port if isinstance(port, int) else None)
    listed = _read(folder / ".claude" / "launch.json").get("configurations")
    for each in listed if isinstance(listed, list) else []:
        program = each.get("runtimeExecutable") if isinstance(each, dict) else None
        if not isinstance(program, str):
            continue
        given = each.get("runtimeArgs")
        words = [program, *map(str, given if isinstance(given, list) else [])]
        port = each.get("port")
        offer(
            str(each.get("name") or program),
            shlex.join(words),
            port if isinstance(port, int) and 0 < port < 65536 else None,
        )
    scripts = _read(folder / "package.json").get("scripts")
    if isinstance(scripts, dict):
        run = next((r for f, r in _LOCKS.items() if (folder / f).is_file()), "npm")
        for name in _SCRIPTS:
            if name in scripts:
                offer(name, f"{run} run {name}")
    return found


def status(repo: Path, folder: Path) -> Dict[str, Any]:
    """The server of a checkout: where it answers, or what it last said."""

    with _lock:
        server = _servers.get(str(folder))
    shown: Dict[str, Any] = {
        "commands": commands(repo, folder),
        "running": False,
        "command": "",
        "url": "",
        "log": "",
    }
    if server is not None:
        shown.update(
            running=server.running(),
            command=server.command,
            url=server.url() if server.running() else "",
            log=server.said()[-_LOG_CHARS:],
        )
    return shown


def start(
    repo: Path, folder: Path, command: str, port: Optional[int] = None
) -> Dict[str, Any]:
    """Run ``command`` in the checkout, in place of what ran there."""

    command = command.strip()
    if not command:
        raise PreviewError("Type the command that serves the page")
    stop(folder)
    if port and _answers(f"http://localhost:{port}/"):
        raise PreviewError(
            f"Port {port} is in use already. Open http://localhost:{port}/ to see "
            "what is there, or stop it first"
        )
    with _lock:
        _servers[str(folder)] = _Server(folder, command, port)
    if command != FILES:
        kept = _kept(repo)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text(json.dumps({"command": command, "port": port}), "utf-8")
    # Most answer within a moment; the window asks again for the others.
    until = time.monotonic() + 1.5
    while time.monotonic() < until:
        shown = status(repo, folder)
        if shown["url"] or not shown["running"]:
            return shown
        time.sleep(0.1)
    return status(repo, folder)


def stop(folder: Path) -> None:
    with _lock:
        server = _servers.pop(str(folder), None)
    if server is not None:
        server.stop()


def stop_all() -> None:
    for folder in list(_servers):
        stop(Path(folder))


atexit.register(stop_all)
