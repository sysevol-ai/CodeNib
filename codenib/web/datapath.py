# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""How data moves through a chip while a kernel runs, and where it is held up.

A systems engineer does not start from the code. They start from the path the
data takes: out of device memory, through the caches, into the registers and
at last to the units that compute. Each part of that path has a capacity, and
the fullest part sets the speed.

A *measurement* is one version of one kernel on one chip: how full each part
of the path was, how fast the kernel ran, and the lines of code that load each
part. Measurements are files the person (or an agent) keeps in the
project's ``measurements/`` folder, beside the code they measured, so that a
branch carries its own and a change shows them. This module reads them,
from the checkout and from every worktree of it, says which part is the
tightest, and lays versions side by side. The local sweep routes also run
Metal kernels or paired CUDA experiments in a trusted project.

The file format, ``codenib.datapath/1``, is told in ``desktop/README.md`` under *Data path*.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request

from ..lens import cuda, experiment, pair, pipeline
from ..lens import sweep as lens
from ..lens import system
from . import annotations as wiki_annotations
from .repo_memory import _checkout

router = APIRouter()

SCHEMA = "codenib.datapath/1"
#: Beside the code and kept by git, not in ``.codenib/``: a task's worktree
#: is given the project's files, and what an agent measures there is part of
#: its change.
PATHS_DIR = Path("measurements")
#: Files read, measurements in all, parts of one path, and places of one part.
MAX_FILES = 400
MAX_MEASUREMENTS = 2_000
MAX_PARTS = 40
MAX_PLACES = 20
MAX_BYTES = 2_000_000
_NAME = re.compile(r"[^a-z0-9]+")
_PLACE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?:-(?P<end>\d+))?$")


class Unreadable(ValueError):
    """A measurement that cannot be shown, with the reason in plain words."""


def slug(words: str) -> str:
    return _NAME.sub("-", words.strip().lower()).strip("-")


def _text(value: Any, what: str, *, needed: bool = False, limit: int = 400) -> str:
    if value is None or value == "":
        if needed:
            raise Unreadable(f"it does not say {what}")
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise Unreadable(f"{what} is not text")
    return str(value).strip()[:limit]


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Unreadable(f"{what} is not a number")
    if value != value or value in (float("inf"), float("-inf")):
        raise Unreadable(f"{what} is not a number")
    return float(value)


def _place(value: Any) -> Dict[str, Any]:
    """A place in the code: ``"file:42"``, ``"file:42-48"`` or the same as an
    object, with why those lines load this part of the path."""

    why = ""
    if isinstance(value, str):
        found = _PLACE.match(value.strip())
        if not found:
            raise Unreadable(f"`{value[:80]}` is not a place such as `file.c:42`")
        file, line, end = found["file"], int(found["line"]), found["end"]
        last = int(end) if end else line
    elif isinstance(value, dict):
        file = _text(value.get("file"), "the file of a place", needed=True)
        line = int(_number(value.get("line"), "the line of a place"))
        last = int(_number(value.get("end", line), "the last line of a place"))
        why = _text(value.get("why"), "why a place matters")
    else:
        raise Unreadable("a place in the code is neither text nor an object")
    if file.startswith("/") or ".." in Path(file).parts:
        raise Unreadable(f"`{file[:80]}` is not a path inside the project")
    if line < 1 or last < line:
        raise Unreadable(f"`{file[:80]}` has no such lines")
    return {"file": file, "line": line, "end": last, "why": why}


def _part(value: Any, seen: set) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise Unreadable("a part of the path is not an object")
    name = _text(
        value.get("name") or value.get("id"), "the name of a part", needed=True
    )
    key = slug(_text(value.get("id"), "the id of a part") or name)
    if not key or key in seen:
        raise Unreadable(f"two parts of the path are both called `{name}`")
    seen.add(key)
    used = _number(value.get("used"), f"how full `{name}` was")
    if not 0 <= used <= 1:
        raise Unreadable(
            f"`{name}` is {used:g} full; write a share from 0 to 1, as 0.94 for 94%"
        )
    places = value.get("at") or []
    if isinstance(places, (str, dict)):
        places = [places]
    if not isinstance(places, list) or len(places) > MAX_PLACES:
        raise Unreadable(f"the places of `{name}` are not a short list")
    return {
        "id": key,
        "name": name,
        "used": used,
        "of": _text(value.get("of"), f"the capacity of `{name}`"),
        "at": [_place(p) for p in places],
    }


def read_one(value: Any, fallback: str) -> Dict[str, Any]:
    """One measurement, checked. *fallback* names a version that has no name."""

    if not isinstance(value, dict):
        raise Unreadable("it is not an object")
    schema = value.get("schema", SCHEMA)
    if schema != SCHEMA:
        raise Unreadable(f"its schema is `{schema}`, and this reads `{SCHEMA}`")
    parts_in = value.get("path")
    if not isinstance(parts_in, list) or not parts_in:
        raise Unreadable("it has no path: a list of the parts the data goes through")
    if len(parts_in) > MAX_PARTS:
        raise Unreadable(f"its path has more than {MAX_PARTS} parts")
    seen: set = set()
    parts = [_part(p, seen) for p in parts_in]

    version_in = value.get("version") or {}
    if isinstance(version_in, str):
        version_in = {"name": version_in}
    if not isinstance(version_in, dict):
        raise Unreadable("its version is neither text nor an object")
    commit = _text(version_in.get("commit"), "the commit of the version", limit=40)
    aims = slug(_text(version_in.get("aims"), "the part the version aims at"))
    if aims and aims not in seen:
        raise Unreadable(f"it aims at `{aims}`, which is not a part of its path")

    speed: Optional[Dict[str, Any]] = None
    speed_in = value.get("speed")
    if speed_in is not None:
        if not isinstance(speed_in, dict):
            raise Unreadable("its speed is not an object")
        amount = _number(speed_in.get("value"), "the speed")
        if amount <= 0:
            raise Unreadable("its speed is not above zero")
        better = _text(speed_in.get("better"), "which speed is better") or "lower"
        if better not in ("lower", "higher"):
            raise Unreadable("`better` is neither `lower` nor `higher`")
        speed = {
            "value": amount,
            "unit": _text(speed_in.get("unit"), "the unit of the speed", limit=24),
            "better": better,
            "runs": (
                int(_number(speed_in["runs"], "the number of runs"))
                if speed_in.get("runs") is not None
                else None
            ),
        }

    error: Optional[Dict[str, Any]] = None
    error_in = value.get("error")
    if error_in is not None:
        if not isinstance(error_in, dict):
            raise Unreadable("its error is not an object")
        amount = _number(error_in.get("value"), "the error")
        limit = (
            _number(error_in["limit"], "the limit of the error")
            if error_in.get("limit") is not None
            else None
        )
        error = {
            "value": amount,
            "limit": limit,
            "within": None if limit is None else amount <= limit,
        }

    environment_in = value.get("environment") or {}
    if not isinstance(environment_in, dict) or len(environment_in) > 40:
        raise Unreadable("its environment is not a short object")
    environment = {
        _text(k, "a name in the environment", limit=60): _text(
            v, "a value in the environment", limit=120
        )
        for k, v in environment_in.items()
    }

    return {
        "kernel": _text(value.get("kernel"), "which kernel it measured", needed=True),
        "chip": _text(value.get("chip"), "which chip it ran on", needed=True),
        "name": _text(version_in.get("name"), "the name of the version")
        or commit[:7]
        or fallback,
        "commit": commit,
        "from": _text(version_in.get("from"), "the version it came from"),
        "aim": _text(version_in.get("aim"), "what the version set out to do"),
        "aims": aims,
        "speed": speed,
        "error": error,
        "environment": environment,
        "measured": _text(value.get("measured"), "when it was measured", limit=40),
        "tool": _text(value.get("tool"), "what measured it", limit=120),
        "path": parts,
    }


def read_all(content: Any, fallback: str) -> List[Dict[str, Any]]:
    """Every measurement of one file: an object, a list, or ``measurements``."""

    if isinstance(content, dict) and isinstance(content.get("measurements"), list):
        content = content["measurements"]
    many = content if isinstance(content, list) else [content]
    if not many:
        raise Unreadable("it holds no measurement")
    if len(many) > MAX_MEASUREMENTS:
        raise Unreadable(f"it holds more than {MAX_MEASUREMENTS} measurements")
    return [
        read_one(one, fallback if len(many) == 1 else f"{fallback} {n + 1}")
        for n, one in enumerate(many)
    ]


def tightest(parts: List[Dict[str, Any]]) -> str:
    """The fullest part, and of equals the one the data reaches first."""

    return max(parts, key=lambda p: p["used"])["id"]


def _faster(now: Optional[dict], before: Optional[dict]) -> Optional[float]:
    """How many times as fast *now* is: 1.3 is thirty percent faster."""

    if not now or not before or now["unit"] != before["unit"]:
        return None
    if now["better"] != before["better"]:
        return None
    if now["better"] == "lower":
        return before["value"] / now["value"]
    return now["value"] / before["value"]


def _compared(versions: List[Dict[str, Any]]) -> None:
    """Set each version against the one it came from, in place."""

    by_name: Dict[str, Dict[str, Any]] = {}
    for version in versions:
        by_name.setdefault(version["name"], version)
    first = versions[0]
    for version in versions:
        version["tightest"] = tightest(version["path"])
    for version in versions:
        base = by_name.get(version["from"]) if version["from"] else None
        if base is None and version is not first and not version["from"]:
            base = first
        if base is None or base is version:
            version.update(
                against="", faster=None, moved_from="", changed=[], aimed=None
            )
            continue
        was = {p["id"]: p for p in base["path"]}
        keys = set(version["environment"]) | set(base["environment"])
        aimed = None
        if version["aims"] and version["aims"] in was:
            now = next(p for p in version["path"] if p["id"] == version["aims"])
            aimed = {
                "id": version["aims"],
                "before": was[version["aims"]]["used"],
                "after": now["used"],
            }
        version.update(
            against=base["name"],
            faster=_faster(version["speed"], base["speed"]),
            moved_from=(
                base["tightest"] if base["tightest"] != version["tightest"] else ""
            ),
            # The same code under another driver or compiler is another result.
            changed=sorted(
                k
                for k in keys
                if version["environment"].get(k) != base["environment"].get(k)
            ),
            aimed=aimed,
        )


def laid_out(found: List[Tuple[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Measurements by kernel, then by chip, each chip's versions in the order
    they were measured (the files' own order when they do not say)."""

    kernels: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for file, one in found:
        kernels.setdefault(one["kernel"], {}).setdefault(one["chip"], []).append(
            {**one, "file": file}
        )
    told = []
    for kernel, chips in kernels.items():
        shown = []
        for chip, versions in chips.items():
            order = sorted(
                range(len(versions)), key=lambda n: (versions[n]["measured"] or "~", n)
            )
            # One that says where it came from never stands before that one.
            versions = [versions[n] for n in order]
            names = [v["name"] for v in versions]
            for version in list(versions):
                if version["from"] in names:
                    at, parent = versions.index(version), names.index(version["from"])
                    if at < parent:
                        versions.insert(parent, versions.pop(at))
                        names = [v["name"] for v in versions]
            _compared(versions)
            parts: List[Dict[str, str]] = []
            for version in versions:
                for part in version["path"]:
                    if all(p["id"] != part["id"] for p in parts):
                        parts.append({"id": part["id"], "name": part["name"]})
            shown.append({"chip": chip, "parts": parts, "versions": versions})
        told.append({"name": kernel, "chips": shown})
    return told


def _folder(root: Path) -> Path:
    return root / PATHS_DIR


def _ours(content: Any) -> bool:
    """Whether a JSON file in the folder is a measurement at all: the folder
    is the project's own, and may hold other things."""

    if isinstance(content, dict) and isinstance(content.get("measurements"), list):
        content = content["measurements"]
    many = content if isinstance(content, list) else [content]
    return any(
        isinstance(one, dict)
        and str(one.get("schema", "")).startswith("codenib.datapath/")
        for one in many
    )


def _sweep(content: Any) -> bool:
    return isinstance(content, dict) and str(content.get("schema", "")).startswith(
        "codenib.sweep/"
    )


def swept(found: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sweeps by kernel and chip, each version with what its times show and
    how it stands beside the version it came from."""

    kernels: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for one in found:
        kernels.setdefault(one["kernel"], {}).setdefault(one["chip"], []).append(one)
    out = []
    for kernel, chips in kernels.items():
        laid = []
        for chip, versions in chips.items():
            by_name = {v["name"]: v for v in versions}
            for version in versions:
                version["found"] = lens.found(version)
                before = by_name.get(version["from"])
                version["against"] = (
                    lens.against(version, before)
                    if before and before is not version
                    else {}
                )
            laid.append({"chip": chip, "versions": versions})
        out.append({"kernel": kernel, "chips": laid})
    return out


def _checkouts(root: Path) -> List[Tuple[Path, str]]:
    """The checkout and its other worktrees, each with its branch: a version
    an agent is still working on stands beside the ones already merged."""

    from ..work.git import worktrees

    places: List[Tuple[Path, str]] = [(root, "")]
    try:
        listed = worktrees(root)
    except Exception:  # noqa: BLE001 - a folder without git has only itself
        listed = []
    for tree in listed:
        path = Path(tree.path)
        if path.resolve() != root.resolve() and path.is_dir():
            places.append((path, tree.branch or path.name))
    return places


def told(root: Path) -> Dict[str, Any]:
    """Everything measured in this project, and the files that did not read."""

    found: List[Tuple[str, Dict[str, Any]]] = []
    sweeps: List[Dict[str, Any]] = []
    pairs = []
    pipelines = []
    systems = []
    experiments = []
    problems: List[Dict[str, str]] = []
    seen: set = set()
    for place, branch in _checkouts(root):
        folder = _folder(place)
        files = sorted(folder.glob("*.json"))[:MAX_FILES] if folder.is_dir() else []
        for path in files:
            name = f"{PATHS_DIR.as_posix()}/{path.name}"
            try:
                if path.stat().st_size > MAX_BYTES:
                    continue
                content = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                # Not ours to judge: the folder may hold the project's own files.
                continue
            if isinstance(content, dict) and content.get("schema") in (
                pair.SCHEMA,
                pipeline.SCHEMA,
                system.SCHEMA,
            ):
                try:
                    if content["schema"] == pair.SCHEMA:
                        run = pair.Pair.model_validate(content)
                        collection, sources = pairs, (run.base, run.candidate)
                    elif content["schema"] == system.SCHEMA:
                        evidence = system.System.model_validate(content)
                        key = (
                            system.SCHEMA,
                            name,
                            evidence.program.sha256,
                            evidence.chip,
                        )
                        if key not in seen:
                            seen.add(key)
                            systems.append(
                                {
                                    **evidence.model_dump(by_alias=True),
                                    "source": name,
                                    "branch": branch,
                                }
                            )
                        continue
                    else:
                        run = pipeline.Pipeline.model_validate(content)
                        collection, sources = pipelines, (run.program,)
                except ValueError:
                    problems.append({"file": name, "problem": "invalid CUDA evidence"})
                    continue
                key = (
                    content["schema"],
                    run.measured,
                    name,
                    run.chip,
                    *(s.sha256 for s in sources),
                )
                if key not in seen:
                    seen.add(key)
                    origin = dict(
                        source=name,
                        branch=branch,
                        at=str(place) if branch else "",
                        current=all(_matches(place, item) for item in sources),
                    )
                    collection.append({**run.result(), **origin})
                    summary = (
                        experiment.from_pair(run)
                        if isinstance(run, pair.Pair)
                        else experiment.from_pipeline(run)
                    )
                    code = {}
                    if isinstance(run, pair.Pair):
                        # Only the text that was measured: a file that has
                        # changed since is left out, not shown as if it ran.
                        code = {
                            item.file: (place / item.file).read_text(errors="replace")
                            for item in sources
                            if _matches(place, item)
                        }
                    experiments.append({**summary, **origin, "code": code})
                continue
            if _sweep(content):
                try:
                    one = lens.read(content, path.stem)
                except lens.Unreadable as exc:
                    if not branch:
                        problems.append({"file": name, "problem": str(exc)})
                    continue
                key = ("sweep", one["kernel"], one["chip"], one["name"])
                if key not in seen:
                    seen.add(key)
                    one.update(
                        source=name, at=str(place) if branch else "", branch=branch
                    )
                    sweeps.append(one)
                continue
            if not _ours(content):
                continue
            try:
                many = read_all(content, path.stem)
            except Unreadable as exc:
                if not branch:
                    problems.append({"file": name, "problem": str(exc)})
                continue
            for one in many:
                # A worktree has the files of the branch it came from as well.
                key = (one["kernel"], one["chip"], one["name"])
                if key in seen:
                    continue
                seen.add(key)
                one["at"] = str(place) if branch else ""
                one["branch"] = branch
                found.append((name, one))
    # Group repeats by program in the UI. Prefer the latest measurement
    # within each group, independent of directory enumeration order.
    experiments.sort(key=lambda e: e["measured"], reverse=True)
    experiments.sort(key=lambda e: ("targets" in e, e["file"]))
    return {
        "folder": PATHS_DIR.as_posix(),
        **({"experiments": experiments} if experiments else {}),
        "schema": SCHEMA,
        "kernels": laid_out(found[:MAX_MEASUREMENTS]),
        "sweeps": swept(sweeps[:MAX_MEASUREMENTS]),
        "problems": problems,
        **({"systems": systems} if systems else {}),
        **(
            {"pipelines": sorted(pipelines, key=lambda p: p["measured"], reverse=True)}
            if pipelines
            else {}
        ),
        **(
            {"pairs": sorted(pairs, key=lambda p: p["measured"], reverse=True)}
            if pairs
            else {}
        ),
    }


def keep(root: Path, name: str, content: Any) -> Dict[str, Any]:
    """Check a measurement the person chose and put it with the others."""

    stem = slug(Path(name).stem) or "measurement"
    try:
        if isinstance(content, dict) and content.get("schema") == pair.SCHEMA:
            try:
                run = pair.Pair.model_validate(content)
            except ValueError as exc:
                raise Unreadable("invalid CUDA pair") from exc
            many = [{"kernel": kernel.name} for kernel in run.kernels]
        elif isinstance(content, dict) and content.get("schema") == system.SCHEMA:
            try:
                system.System.model_validate(content)
            except ValueError as exc:
                raise Unreadable("invalid system evidence") from exc
            many = [{"kernel": "persistent_rms"}]
        elif isinstance(content, dict) and content.get("schema") == pipeline.SCHEMA:
            try:
                pipeline.Pipeline.model_validate(content)
            except ValueError as exc:
                raise Unreadable("invalid pipeline") from exc
            many = [{"kernel": "persistent_rms"}]
        elif _sweep(content):
            many = [lens.read(content, stem)]
        elif not _ours(content):
            raise Unreadable(f"expected schema {SCHEMA}")
        else:
            many = read_all(content, stem)
    except (Unreadable, lens.Unreadable) as exc:
        raise HTTPException(
            status_code=422, detail=f"Not a measurement: {exc}."
        ) from exc
    folder = _folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}.json"
    count = 2
    while path.exists():
        path = folder / f"{stem}-{count}.json"
        count += 1
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
    return {
        "file": f"{PATHS_DIR.as_posix()}/{path.name}",
        "kernel": many[0]["kernel"],
        "count": len(many),
    }


@router.get("/api/repos/{repo_id}/datapaths")
async def datapaths(repo_id: str, request: Request) -> dict:
    """The measurements of the Wiki source's checkout, laid beside each other."""

    wiki_annotations._authorize(request)
    return await asyncio.to_thread(told, _checkout(repo_id))


@router.post("/api/repos/{repo_id}/datapaths")
async def add_datapath(repo_id: str, request: Request, body: Dict[str, Any]) -> dict:
    """Keep a measurement file the person chose in the window."""

    wiki_annotations._authorize(request)
    name = body.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise HTTPException(status_code=422, detail="The file has no name.")
    return await asyncio.to_thread(keep, _checkout(repo_id), name, body.get("content"))


def kernels(root: Path) -> List[str]:
    """The kernels of the project a lens can run: its Metal files."""

    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "*.metal"],
        capture_output=True,
        text=True,
    )
    return sorted(line for line in listed.stdout.splitlines() if line)[:200]


#: The sweep under way, or the last one, of each checkout: one at a time, since
#: two on one GPU would time each other.
_SWEEPS: Dict[str, Dict[str, Any]] = {}
_SWEEPS_LOCK = threading.Lock()


def sweeping(root: Path) -> Dict[str, Any]:
    """How the checkout's sweep stands: the sizes it will measure, the points
    it has, and how it ended if it has."""

    with _SWEEPS_LOCK:
        job = _SWEEPS.get(str(root))
        return json.loads(json.dumps(job)) if job else {"state": "none"}


def sweep(root: Path, file: str, name: str, parent: str) -> Dict[str, Any]:
    """Start the size sweep on one of the project's kernels. It runs on after
    this returns; `sweeping` says how far it is, and the result is kept."""

    if file not in kernels(root):
        raise HTTPException(status_code=422, detail=f"{file} is not a kernel here.")
    try:
        lens.program()
    except lens.CannotRun as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    job: Dict[str, Any] = {
        "state": "running",
        "file": file,
        "name": name,
        "sizes": [],
        "points": [],
    }
    with _SWEEPS_LOCK:
        if _SWEEPS.get(str(root), {}).get("state") == "running":
            raise HTTPException(status_code=409, detail="A sweep is running here.")
        _SWEEPS[str(root)] = job

    def heard(word: str, value: Any) -> None:
        with _SWEEPS_LOCK:
            if word == "sizes" and isinstance(value, list):
                job["sizes"] = value
            elif word == "point" and isinstance(value, dict):
                job["points"].append(value)

    def work() -> None:
        # Whatever goes wrong it is over: one that seems to run on is waited
        # for, and no other can be started.
        ended = {"state": "failed", "error": "The sweep stopped"}
        try:
            result = lens.run(
                root / file, name=name, parent=parent, cwd=root, heard=heard
            )
            result["file"] = file  # as the project names it, not this machine
            kept = keep(root, f"{result['kernel']}-{name}-sweep", result)
            ended = {"state": "done", "kept": kept["file"]}
        except (
            lens.CannotRun,
            lens.Unreadable,
            HTTPException,
            OSError,
            ValueError,
        ) as exc:
            ended = {"state": "failed", "error": str(getattr(exc, "detail", exc))}
        finally:
            with _SWEEPS_LOCK:
                job.update(ended)

    threading.Thread(target=work, daemon=True).start()
    return sweeping(root)


@router.get("/api/repos/{repo_id}/datapaths/kernels")
async def datapath_kernels(repo_id: str, request: Request) -> dict:
    wiki_annotations._authorize(request)
    root = _checkout(repo_id)
    available = await asyncio.to_thread(cuda_files, root)
    return {
        "kernels": await asyncio.to_thread(kernels, root),
        "cuda": [file for file in available if file != pipeline.FILE],
        "pipeline": pipeline.FILE in available,
        "gpu": await asyncio.to_thread(cuda.device_status) if available else {},
    }


@router.post("/api/repos/{repo_id}/datapaths/sweep")
async def run_sweep(repo_id: str, request: Request, body: Dict[str, Any]) -> dict:
    """Run the size sweep on a kernel of the project, on this machine."""

    wiki_annotations._authorize(request)
    file, name = body.get("file"), body.get("name") or "baseline"
    parent = body.get("from") or ""
    if not all(isinstance(v, str) and len(v) <= 200 for v in (file, name, parent)):
        raise HTTPException(status_code=422, detail="Name a kernel and a version.")
    return await asyncio.to_thread(sweep, _checkout(repo_id), file, name, parent)


def _matches(root: Path, version: pair.Source) -> bool:
    path = root / version.file
    try:
        return (
            path.resolve().is_relative_to(root.resolve())
            and path.is_file()
            and path.stat().st_size <= 1024 * 1024
            and hashlib.sha256(path.read_bytes()).hexdigest() == version.sha256
        )
    except (OSError, RuntimeError, ValueError):
        return False


def cuda_files(root: Path) -> list[str]:
    """An operator opts one trusted checkout into GPU execution, never all repos."""
    trusted = os.environ.get("CODENIB_CUDA_PROJECT")
    if (
        not trusted
        or not Path(trusted).is_absolute()
        or Path(trusted).resolve() != root.resolve()
    ):
        return []
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z", "*.cu"],
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted(
        file
        for file in listed.stdout.split("\0")
        if file
        and file != "pipeline/instrument.cu"
        and (root / file).is_file()
        and (root / file).resolve().is_relative_to(root.resolve())
    )[:200]


def cuda_pair(root: Path, base: str, candidate: str, profile: bool) -> dict:
    allowed = [file for file in cuda_files(root) if file != pipeline.FILE]
    if (
        not isinstance(base, str)
        or not isinstance(candidate, str)
        or base == candidate
        or base not in allowed
        or candidate not in allowed
    ):
        raise HTTPException(
            422, "Choose two different CUDA files in an enabled project."
        )
    return _run_cuda(root, profile, [base, candidate])


def _run_cuda(root: Path, profile: bool, files: list[str]) -> dict:
    # Keep project paths out of Python's import path. Only compiled device code
    # is loaded, in a separate process, with the same fixed ABI as the CLI.
    try:
        cuda.require_idle()
    except lens.CannotRun as exc:
        raise HTTPException(409, str(exc)) from exc
    module = "codenib.lens.cuda" if files else "codenib.lens.pipeline"
    cmd = [sys.executable, "-m", module, "--root", str(root.resolve())]
    if profile:
        cmd.append("--profile")
    try:
        done = subprocess.run(
            [*cmd, "--", *files] if files else cmd,
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=900,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            422, "CUDA comparison timed out. Any partial results are kept."
        ) from exc
    if (done.returncode and (not files or done.returncode != 1)) or not done.stdout:
        raise HTTPException(
            422, done.stderr.strip()[-500:] or "CUDA comparison failed."
        )
    if not files:
        return {"file": done.stdout.splitlines()[-1]}
    try:
        return json.loads(done.stdout.splitlines()[-1])
    except ValueError as exc:
        raise HTTPException(422, "CUDA comparison stopped before a verdict.") from exc


@router.post("/api/repos/{repo_id}/datapaths/cuda")
async def compare_cuda(repo_id: str, request: Request, body: Dict[str, Any]) -> dict:
    wiki_annotations._authorize(request)
    return await asyncio.to_thread(
        cuda_pair,
        _checkout(repo_id),
        body.get("base"),
        body.get("candidate"),
        body.get("profile") is True,
    )


@router.post("/api/repos/{repo_id}/datapaths/pipeline")
async def run_pipeline(repo_id: str, request: Request) -> dict:
    wiki_annotations._authorize(request)
    root = _checkout(repo_id)
    if pipeline.FILE not in await asyncio.to_thread(cuda_files, root):
        raise HTTPException(
            422, "Enable a trusted project containing the normalization pipeline."
        )
    return await asyncio.to_thread(_run_cuda, root, True, [])


@router.get("/api/repos/{repo_id}/datapaths/sweep")
async def sweep_stands(repo_id: str, request: Request) -> dict:
    """How the sweep started here stands, with the points measured so far."""

    wiki_annotations._authorize(request)
    return sweeping(_checkout(repo_id))
