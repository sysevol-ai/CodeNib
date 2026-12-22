# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The environment an agent would have in the person's own terminal.

CodeNib.app starts its service from the Dock, on the Python it carries. An
agent that inherits that as it is finds CodeNib's ``python3`` before the
project's, and Claude Code's restricted mode leaves out the person's settings
file, with the proxy some networks need to reach the model at all. This puts
the project's Python first and the person's network settings back.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

#: Settings that decide how the network is reached, never who pays: keys and
#: endpoints in the person's settings stay out of a restricted run.
NETWORK_VARS = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
    "no_proxy",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
)


def bundled_bin() -> Optional[Path]:
    """The bin folder of the Python inside CodeNib.app, when this runs there.

    The Mac app puts it first on PATH so CodeNib finds its own tools, but it
    is CodeNib's runtime, not the person's: it has no pytest and none of the
    project's packages, so a project never runs on it."""

    executable = Path(sys.executable).resolve()
    if any(part.endswith(".app") for part in executable.parts) and (
        "Contents" in executable.parts
    ):
        return executable.parent
    return None


def person_path() -> str:
    """PATH without CodeNib.app's own bin folder."""

    bundled = bundled_bin()
    return os.pathsep.join(
        folder
        for folder in os.environ.get("PATH", "").split(os.pathsep)
        if not (bundled and folder and Path(folder).resolve() == bundled)
    )


def _checkouts(cwd: Path) -> List[Path]:
    """The checkout ``cwd`` is in, then the main one it is a worktree of."""

    try:
        found = subprocess.run(
            [
                "git",
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
                "--git-common-dir",
            ],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return [cwd]
    lines = found.stdout.splitlines()
    if found.returncode != 0 or len(lines) != 2:
        return [cwd]
    top, common = Path(lines[0]), Path(lines[1])
    return [top, common.parent] if common.name == ".git" else [top]


def project_venv(cwd: Path) -> Optional[Path]:
    """The project's virtual environment. A task's worktree has none of its
    own, git leaves it out, so the main checkout's is used."""

    for checkout in _checkouts(cwd):
        for name in (".venv", "venv"):
            python = checkout / name / "bin" / "python"
            if python.is_file() and os.access(python, os.X_OK):
                return checkout / name
    return None


def _claude_network() -> Dict[str, str]:
    """The proxy and certificates in the ``env`` of Claude Code's settings."""

    home = os.environ.get("CLAUDE_CONFIG_DIR", "") or Path.home() / ".claude"
    try:
        settings = json.loads((Path(home) / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    env = settings.get("env") if isinstance(settings, dict) else None
    if not isinstance(env, dict):
        return {}
    return {
        name: env[name]
        for name in NETWORK_VARS
        if isinstance(env.get(name), str) and env[name]
    }


def person_env(cwd: Optional[Path] = None) -> Dict[str, str]:
    """This process's environment as the person's terminal in ``cwd`` has it."""

    env = dict(os.environ)
    if bundled_bin():
        env["PATH"] = person_path()
        # Set by the app for its own runtime; the person's Python may well
        # keep packages in the user site.
        env.pop("PYTHONNOUSERSITE", None)
    for name, value in _claude_network().items():
        env.setdefault(name, value)
    venv = project_venv(cwd) if cwd is not None else None
    if venv is not None:
        env["VIRTUAL_ENV"] = str(venv)
        env["PATH"] = os.pathsep.join([str(venv / "bin"), env.get("PATH", "")])
        env.pop("PYTHONHOME", None)
    return env
