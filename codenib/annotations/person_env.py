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
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import user_state_dir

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


#: What the service is started with, for itself. A project that reads the same
#: names, CodeNib's own checkout for one, would test itself against them.
SERVICE_VARS = (
    "CODENIB_API_BASE",
    "CODENIB_LOCAL_SESSION_TOKEN",
    "CODENIB_CONTROL_TOKEN",
    "CODENIB_LOCAL_WIKI",
    "CODENIB_EMBEDDING_API_KEY",
)


def own_environ() -> Dict[str, str]:
    """This process's environment without what is only the service's."""

    return {
        name: value
        for name, value in os.environ.items()
        if name not in SERVICE_VARS and not name.startswith("CODENIB_DEMO_")
    }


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


def _has_python(folder: Path) -> bool:
    python = folder / "bin" / "python"
    return python.is_file() and os.access(python, os.X_OK)


#: In place of a folder: the first Python on the person's PATH.
SYSTEM = "system"


def _choices_file() -> Path:
    return user_state_dir() / "environments.json"


def _choices() -> Dict[str, str]:
    try:
        found = json.loads(_choices_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def chosen_python(cwd: Path) -> str:
    """The environment the person chose for this repository: a folder,
    ``SYSTEM``, or "" to have it found. One that is gone counts as not chosen."""

    chosen = _choices().get(str(_checkouts(cwd)[-1]), "")
    if not isinstance(chosen, str):
        return ""
    return chosen if chosen == SYSTEM or _has_python(Path(chosen)) else ""


def choose_python(cwd: Path, chosen: str) -> None:
    """Keep the person's choice, one of ``pythons(cwd)``, or "" to forget it.

    It is kept in the person's own folder, never the repository's: a clone
    cannot name the program its tasks run."""

    if chosen and chosen not in {p["id"] for p in pythons(cwd)}:
        raise ValueError(f"No Python environment at {chosen}")
    choices = _choices()
    key = str(_checkouts(cwd)[-1])
    choices.pop(key, None)
    if chosen:
        choices[key] = chosen
    path = _choices_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    partial.write_text(json.dumps(choices, indent=2), encoding="utf-8")
    partial.replace(path)


def project_venv(cwd: Path) -> Optional[Path]:
    """The project's Python environment: the one the person chose, else the
    checkout's own. A task's worktree may have none, git leaves it out, so
    the main checkout's is used."""

    checkouts = _checkouts(cwd)
    chosen = chosen_python(cwd)
    if chosen == SYSTEM:
        return None
    if chosen:
        folder = Path(chosen)
        # The worktree's copy of the chosen one, when it was brought along.
        if folder.parent == checkouts[-1] and _has_python(checkouts[0] / folder.name):
            return checkouts[0] / folder.name
        return folder
    for checkout in checkouts:
        for name in (".venv", "venv"):
            if _has_python(checkout / name):
                return checkout / name
    return None


def _version(folder: Path) -> str:
    """An environment's Python version from its own files; nothing is run."""

    try:
        for line in (folder / "pyvenv.cfg").read_text("utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() in ("version", "version_info"):
                return ".".join(value.strip().split(".")[:3])
    except (OSError, ValueError):
        pass
    for found in sorted((folder / "conda-meta").glob("python-[0-9]*.json")):
        return found.name.split("-")[1]
    return ""


def pythons(cwd: Path) -> List[Dict[str, str]]:
    """What a task here can run on: the project's environments, the person's
    conda ones, then the Python on their PATH."""

    main = _checkouts(cwd)[-1]
    found = [
        {"id": str(main / name), "name": name, "version": _version(main / name)}
        for name in (".venv", "venv")
        if _has_python(main / name)
    ]
    try:
        listed = (Path.home() / ".conda" / "environments.txt").read_text("utf-8")
    except (OSError, ValueError):
        listed = ""
    for line in dict.fromkeys(filter(None, map(str.strip, listed.splitlines()))):
        folder = Path(line)
        if folder.is_absolute() and _has_python(folder):
            name = f"conda: {folder.name}"
            found.append({"id": line, "name": name, "version": _version(folder)})
    search = person_path()
    system = shutil.which("python3", path=search) or shutil.which("python", path=search)
    if system:
        found.append({"id": SYSTEM, "name": "System Python", "version": ""})
    return found


def uses_python(cwd: Path) -> bool:
    """Whether the project has Python in it, by its files git knows."""

    if project_venv(cwd) is not None:
        return True
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard", "--", "*.py"]
            + ["pyproject.toml", "*requirements*.txt", "Pipfile", "environment.yml"],
            cwd=str(cwd),
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return listed.returncode != 0 or bool(listed.stdout.strip())


def describe(cwd: Path) -> Dict[str, Any]:
    """What a task started here would run in, to show before it starts."""

    choices = pythons(cwd)
    venv = project_venv(cwd)
    using = str(venv) if venv is not None else SYSTEM
    settings = _claude_network()
    names = [n for n in NETWORK_VARS if n.lower().endswith("s_proxy")]
    proxy = ""
    if any(os.environ.get(n) for n in names):
        proxy = "your shell"
    elif any(settings.get(n) for n in names):
        proxy = "Claude Code settings"
    return {
        "python": using if any(c["id"] == using for c in choices) else "",
        "chosen": chosen_python(cwd),
        "pythons": choices,
        "uses_python": uses_python(cwd),
        "proxy": proxy,
    }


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

    env = own_environ()
    if bundled_bin():
        env["PATH"] = person_path()
        # Set by the app for its own runtime; the person's Python may well
        # keep packages in the user site.
        env.pop("PYTHONNOUSERSITE", None)
    for name, value in _claude_network().items():
        env.setdefault(name, value)
    venv = project_venv(cwd) if cwd is not None else None
    if venv is not None:
        conda = (venv / "conda-meta").is_dir()
        env.pop("VIRTUAL_ENV" if conda else "CONDA_PREFIX", None)
        env["CONDA_PREFIX" if conda else "VIRTUAL_ENV"] = str(venv)
        env["PATH"] = os.pathsep.join([str(venv / "bin"), env.get("PATH", "")])
        env.pop("PYTHONHOME", None)
    return env
