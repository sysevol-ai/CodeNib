# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A Python environment for a project's tests, where the project has none.

A checkout without a ``.venv`` on a machine whose Python has no pytest (a new
Mac, say) could never run its own tests. CodeNib then makes one environment
per repository in the person's state folder, never in the repository: the
project, the test dependencies it declares, and pytest. It is made once and
again only when those declarations change.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .person_env import person_path, user_state_dir

log = logging.getLogger(__name__)

#: Longest one step of making the environment may take.
STEP_SECONDS = 240.0
#: How long a failed attempt stands before another is made.
RETRY_SECONDS = 600.0
_TEST_GROUPS = ("test", "tests", "testing")
_DECLARED = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "requirements-test.txt",
    "requirements-tests.txt",
    "test-requirements.txt",
    "tests/requirements.txt",
    "requirements/test.txt",
    "requirements/tests.txt",
    "requirements-dev.txt",
    "dev-requirements.txt",
)
_COPY_SKIP = (".git", ".codenib", "node_modules", ".venv", "venv", "target", ".tox")
_locks: Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def read_pyproject(worktree: Path) -> Dict[str, Any]:
    """The checkout's ``pyproject.toml``, or ``{}``."""

    try:
        import tomllib  # Python 3.11+
    except ImportError:  # pragma: no cover - Python 3.10
        return {}
    try:
        return tomllib.loads((worktree / "pyproject.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _table(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def declared_test_dependencies(worktree: Path) -> List[str]:
    """What the project says its tests need: its ``test`` groups and extras,
    or its ``dev`` ones when it has no such."""

    data = read_pyproject(worktree)
    groups = _table(data.get("dependency-groups"))
    extras = _table(_table(data.get("project")).get("optional-dependencies"))

    def flat(name: str, seen: frozenset) -> List[str]:
        found: List[str] = []
        entries = groups.get(name)
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, str):
                found.append(entry)
            elif isinstance(entry, dict):
                other = str(entry.get("include-group", ""))
                if other and other not in seen:
                    found += flat(other, seen | {other})
        return found

    for names in (_TEST_GROUPS, ("dev",)):
        specs: List[str] = []
        for name in names:
            specs += flat(name, frozenset({name}))
            listed = extras.get(name)
            specs += (
                [s for s in listed if isinstance(s, str)]
                if isinstance(listed, list)
                else []
            )
        if specs:
            return list(dict.fromkeys(specs))[:60]
    return []


def _requirement_files(worktree: Path) -> List[Path]:
    found = [worktree / n for n in _DECLARED if n.endswith(".txt")]
    found = [f for f in found if f.is_file()]
    tests = [f for f in found if "test" in f.relative_to(worktree).as_posix()]
    dev = [f for f in found if "dev" in f.name]
    base = [f for f in found if f.name == "requirements.txt" and f.parent == worktree]
    return list(dict.fromkeys(base + (tests or dev)))


def _folder(repo: Path, worktree: Path) -> Path:
    """Where this repository's environment stands, by what it declares."""

    said = hashlib.sha256(str(repo).encode())
    for name in _DECLARED:
        path = worktree / name
        if path.is_file():
            said.update(name.encode() + b"\0" + path.read_bytes() + b"\0")
    return user_state_dir() / "test-envs" / said.hexdigest()[:20]


def env_python(repo: Path, worktree: Path) -> Path:
    """The interpreter of the repository's environment, made or not."""

    return _folder(repo, worktree) / "venv" / "bin" / "python"


def _bases(worktree: Path) -> List[str]:
    """Pythons to make it with: the person's, when the project takes that
    version, then CodeNib's own."""

    asked = str(_table(read_pyproject(worktree).get("project")).get("requires-python"))
    least = re.search(r">=?\s*3\.(\d+)", asked)
    search = person_path()
    found = []
    for name in ("python3", "python"):
        python = shutil.which(name, path=search)
        if not python:
            continue
        code = "import sys; print(sys.version_info[1] if sys.version_info[0]==3 else 0)"
        said = _run([python, "-c", code], None, 30)
        minor = int(said.stdout) if said and said.stdout.strip().isdigit() else 0
        # Below 3.10 few test dependencies still install.
        if minor >= max(10, int(least.group(1)) if least else 0):
            found.append(python)
            break
    return list(dict.fromkeys([*found, sys.executable]))


def _run(
    argv: List[str], cwd: Optional[Path], timeout: float
) -> Optional["subprocess.CompletedProcess[str]"]:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    # A copy without its history still has a version.
    env.setdefault("SETUPTOOLS_SCM_PRETEND_VERSION", "0.0.0")
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_NO_INPUT"] = "1"
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("%s: %s", argv[0], exc)
        return None


def _keep_generated(copy: Path, worktree: Path, kept: Path) -> None:
    """Keep the files the build wrote among the project's own, such as a
    ``_version.py``: the tests import the project from the worktree."""

    shutil.rmtree(kept, ignore_errors=True)
    skip = {"build", "dist", "__pycache__"}
    for path in copy.rglob("*"):
        relative = path.relative_to(copy)
        if (
            not path.is_file()
            or path.is_symlink()
            or skip.intersection(relative.parts)
            or any(part.endswith(".egg-info") for part in relative.parts)
            or (worktree / relative).exists()
        ):
            continue
        (kept / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, kept / relative)


def _place_generated(kept: Path, worktree: Path, repo: Path) -> None:
    """Put them in a task's worktree, where git ignores them and they are
    missing; never in the person's own checkout."""

    if not kept.is_dir() or worktree.resolve() == repo.resolve():
        return
    for path in kept.rglob("*"):
        relative = path.relative_to(kept)
        target = worktree / relative
        if not path.is_file() or target.exists():
            continue
        ignored = _run(["git", "check-ignore", "-q", str(relative)], worktree, 30)
        if ignored is not None and ignored.returncode == 0:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def _make(folder: Path, worktree: Path, installable: bool, plain: List[str]) -> str:
    """Make the environment; "" once it is there, or why it is not."""

    said = "no Python to make it with"
    # CodeNib's own pip fills it; a CodeNib without one lets it have its own.
    ours = importlib.util.find_spec("pip") is not None
    for base in _bases(worktree):
        shutil.rmtree(folder / "venv", ignore_errors=True)
        bare = ["--without-pip"] if ours else []
        made = _run([base, "-m", "venv", *bare, str(folder / "venv")], None, 60)
        if made is None or made.returncode:
            said = (made.stdout if made else "").strip()[-600:] or said
            continue
        python = str(folder / "venv" / "bin" / "python")
        pip = [sys.executable, "-m", "pip", "--python", python]
        pip = [*(pip if ours else [python, "-m", "pip"]), "install", "-q"]
        with tempfile.TemporaryDirectory(dir=folder) as work:
            specs = ["pytest", *declared_test_dependencies(worktree), *plain]
            for path in _requirement_files(worktree):
                specs += ["-r", str(path)]
            if installable:
                # Built from a copy: nothing is written into the checkout.
                copy = Path(work) / "project"
                shutil.copytree(
                    worktree,
                    copy,
                    symlinks=True,
                    ignore=shutil.ignore_patterns(*_COPY_SKIP),
                )
                specs.append(str(copy))
            done = _run([*pip, *specs], worktree, STEP_SECONDS)
            if installable:
                _keep_generated(copy, worktree, folder / "generated")
        if done is not None and done.returncode == 0:
            return ""
        said = (done.stdout if done else "it took too long").strip()[-600:]
    return said


def ensure(
    worktree: Path, repo: Path, installable: bool, dependencies: List[str]
) -> Optional[str]:
    """The interpreter of the repository's test environment, made now if it
    has none yet; None when it could not be made."""

    folder = _folder(repo, worktree)
    python = folder / "venv" / "bin" / "python"
    ready = folder / "ready"
    failed = folder / "failed.json"
    with _locks_guard:
        lock = _locks.setdefault(str(folder), threading.Lock())
    with lock:
        if ready.is_file() and os.access(python, os.X_OK):
            _place_generated(folder / "generated", worktree, repo)
            return str(python)
        if failed_lately(worktree, repo):
            return None
        folder.mkdir(parents=True, exist_ok=True)
        ready.unlink(missing_ok=True)
        why = _make(folder, worktree, installable, dependencies)
        if why:
            log.warning("No test environment for %s: %s", repo.name, why)
            shutil.rmtree(folder / "venv", ignore_errors=True)
            failed.write_text(json.dumps({"why": why}), encoding="utf-8")
            return None
        failed.unlink(missing_ok=True)
        ready.touch()
        _place_generated(folder / "generated", worktree, repo)
        return str(python)


def is_ready(worktree: Path, repo: Path) -> bool:
    """Whether the repository's environment is already made."""

    return (_folder(repo, worktree) / "ready").is_file()


def failed_lately(worktree: Path, repo: Path) -> bool:
    """Whether making it was just tried, in vain."""

    try:
        when = (_folder(repo, worktree) / "failed.json").stat().st_mtime
    except OSError:
        return False
    return time.time() - when < RETRY_SECONDS
