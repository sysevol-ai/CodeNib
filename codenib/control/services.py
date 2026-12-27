# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Which projects are open on this machine, and how to reach each.

A running local service leaves one file in ``<CODENIB_HOME>/running/``, for its
own user only. Its key opens ``/api/control`` and nothing else: with it threads
are started, read, told things and stopped. What only the person may do (merge,
apply, answer a permission, let a plan go ahead) needs the window's key, which
is never written down.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List

from ..paths import user_state_dir
from .home import is_home

#: The service's own copy of the key.
KEY_ENV = "CODENIB_CONTROL_TOKEN"
HEADER = "x-codenib-control"
#: Says which app takes requests to open a project, by its process id.
APP_FILE = "app.json"
#: The app starts a project in this time, or says why not.
OPEN_SECONDS = 180.0


class ControlError(Exception):
    """Something the caller can read and act on."""


@dataclass(frozen=True)
class Service:
    path: str
    name: str
    repo_id: str
    api: str
    key: str
    pid: int


def folder() -> Path:
    return user_state_dir() / "running"


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    draft = path.with_name(f".{path.name}.{os.getpid()}")
    # Made with its mode, so the key is never readable by others for a moment.
    fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(data, out)
    os.replace(draft, path)


def announce(service: Service) -> Path:
    """Say that a project is open; the caller removes the file when it ends."""

    path = folder() / f"{service.pid}.json"
    _write(path, asdict(service))
    return path


def running() -> List[Service]:
    """The projects open now. A file whose process is gone is taken away."""

    found = []
    for path in sorted(folder().glob("[0-9]*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            service = Service(**{k: data[k] for k in Service.__dataclass_fields__})
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if _alive(service.pid):
            if not is_home(service.path):
                found.append(service)
        else:
            path.unlink(missing_ok=True)
    return found


def _same(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def find(project: str = "") -> Service:
    """The open project named so: its folder, one inside it, its name, or the
    last part of that. "" for the one this folder is in, or the only one."""

    there = running()
    if not there:
        raise ControlError(
            "No project is open in CodeNib. Start the app, or open one with "
            "`codenib app open <folder>`."
        )
    named = project.strip()
    if named:
        at = os.path.realpath(os.path.expanduser(named))
        fits = [s for s in there if _same(s.path, at)]
        fits = fits or [s for s in there if s.name.lower() == named.lower()]
        fits = fits or [
            s
            for s in there
            if named.lower()
            in (s.name.lower().rsplit("/", 1)[-1], Path(s.path).name.lower())
        ]
    else:
        at = os.path.realpath(os.getcwd())
        fits = [s for s in there if Path(at).is_relative_to(os.path.realpath(s.path))]
        fits = sorted(fits, key=lambda s: -len(s.path))[:1]
        fits = fits or (there if len(there) == 1 else [])
    if len(fits) == 1:
        return fits[0]
    names = ", ".join(f"{s.name} ({s.path})" for s in (fits or there))
    if len(fits) > 1:
        raise ControlError(f"Several projects fit; give the folder: {names}")
    what = f"{named!r} is not open" if named else "Say which project"
    raise ControlError(f"{what}. Open now: {names}")


def _app_runs() -> bool:
    try:
        data = json.loads((folder() / APP_FILE).read_text(encoding="utf-8"))
        return _alive(int(data["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def open_project(what: str, timeout: float = OPEN_SECONDS) -> Service:
    """Have the app open a folder, or a GitHub repository it clones first."""

    asked = what.strip()
    path = Path(os.path.expanduser(asked))
    local = path.is_dir()
    if local:
        asked = os.path.realpath(path)
        for service in running():
            if _same(service.path, asked):
                return service
    elif asked.startswith(("/", "~", ".")) or "/" not in asked:
        raise ControlError(f"{what} is not a folder here, nor owner/repo on GitHub")
    if not _app_runs():
        raise ControlError("The CodeNib app is not running; start it first.")
    ident = uuid.uuid4().hex
    said = folder() / "open" / f"{ident}.said.json"
    _write(folder() / "open" / f"{ident}.json", {"open": asked})
    ends = time.monotonic() + timeout
    at = asked if local else ""
    try:
        while time.monotonic() < ends:
            if said.exists():
                answer = json.loads(said.read_text(encoding="utf-8"))
                if answer.get("error"):
                    raise ControlError(str(answer["error"]))
                at = str(answer.get("path") or at)
            for service in running():
                if at and _same(service.path, at):
                    return service
            time.sleep(0.3)
    finally:
        (folder() / "open" / f"{ident}.json").unlink(missing_ok=True)
        said.unlink(missing_ok=True)
    raise ControlError(
        f"{what} did not open in {int(timeout)} seconds; look at the app"
    )
