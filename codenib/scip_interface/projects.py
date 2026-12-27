# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The projects inside a repository that its root does not declare.

A repository often keeps its TypeScript under ``web/`` or its Rust under
``src-tauri/``. The indexers take one project, so each is found, indexed by
itself, and the results are put together as one SCIP index whose paths are
relative to the repository.
"""

from __future__ import annotations

import os
import re
import tomllib
from fnmatch import fnmatch
from pathlib import Path
from typing import Iterable, List, Sequence, Set, Tuple

from ..repository_filters import DEFAULT_IGNORED_DIRS

#: Repositories of examples hold hundreds; the ones nearest the root count.
MAX_PROJECTS = 200


def _walk(root: Path) -> Iterable[Tuple[Path, List[str]]]:
    """Folders of the repository's own code with their files, nearest first."""

    level = [root]
    while level:
        below = []
        for folder in level:
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name)
            except OSError:
                continue
            files = []
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in DEFAULT_IGNORED_DIRS:
                        below.append(folder / entry.name)
                elif entry.is_file(follow_symlinks=False):
                    files.append(entry.name)
            yield folder, files
        level = below


def nested_ts_configs(root: Path) -> List[Path]:
    """The ``tsconfig.json`` or ``jsconfig.json`` of each folder below the root,
    the deepest first: a file belongs to the nearest one."""

    found = []
    for folder, files in _walk(root):
        if folder == root:
            continue
        for name in ("tsconfig.json", "jsconfig.json"):
            if name in files:
                found.append(folder / name)
                break
        if len(found) >= MAX_PROJECTS:
            break
    return sorted(found, key=lambda p: (-len(p.parts), str(p)))


_TS_SOURCE = re.compile(r"\.(?:[cm]?[jt]s|[jt]sx)$")


def ts_sources(root: Path) -> Set[str]:
    """Every TypeScript and JavaScript file of the repository's own."""

    return {
        (folder / name).relative_to(root).as_posix()
        for folder, files in _walk(root)
        for name in files
        if _TS_SOURCE.search(name) and not name.endswith(".min.js")
    }


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}


def cargo_manifests(root: Path) -> List[Path]:
    """Every ``Cargo.toml`` of the repository's own, nearest the root first."""

    found = []
    for folder, files in _walk(root):
        if "Cargo.toml" in files:
            found.append(folder / "Cargo.toml")
            if len(found) >= MAX_PROJECTS * 5:
                break
    return found


def cargo_workspaces(root: Path) -> List[Path]:
    """The folders to index Rust from: each workspace, and each package that
    is in none. A package inside a workspace is indexed with it, unless the
    workspace says it is not one of its own."""

    roots: List[Tuple[Path, List[str]]] = []
    for manifest in cargo_manifests(root):
        folder = manifest.parent
        told = _toml(manifest)
        space = told.get("workspace")
        if not isinstance(space, dict):
            if "package" not in told:
                continue
            above = next((r for r in reversed(roots) if r[0] in folder.parents), None)
            if above is not None and not _left_out(above, folder):
                continue
        # A package alone takes in nothing below it.
        out = list(space.get("exclude", ())) if isinstance(space, dict) else ["*"]
        roots.append((folder, out))
    return [folder for folder, _ in roots[:MAX_PROJECTS]]


def _left_out(above: Tuple[Path, List[str]], folder: Path) -> bool:
    path = folder.relative_to(above[0]).as_posix()
    return any(
        fnmatch(path, str(pattern).rstrip("/"))
        or path.startswith(str(pattern).rstrip("/") + "/")
        for pattern in above[1]
    )


#: What has a program load a library, or choose another toolchain, before it
#: does anything of its own.
_LOADS = re.compile(r"(LD_|DYLD_|GCONV_|RUSTUP_|PATH$)", re.IGNORECASE)


def cargo_config_runs(root: Path, folder: Path) -> str:
    """Why reading the Rust project in *folder* could run something of the
    repository's own; empty when it could not.

    Cargo takes the settings of a folder and of all above it, and starts rustc
    with their ``[env]``, which nothing outside can take back. The programs and
    flags that settings name are taken back by ``read_only_cargo``.
    """

    for place in [folder, *folder.parents]:
        for name in ("config.toml", "config"):
            path = place / ".cargo" / name
            if not path.is_file():
                continue
            shown = path.relative_to(root).as_posix()
            try:
                told = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                # Cargo may still make something of it.
                return f"{shown} could not be read"
            if "include" in told:
                return f"{shown} takes in other settings"
            env = told.get("env")
            for variable in env if isinstance(env, dict) else ():
                if _LOADS.match(variable):
                    return f"{shown} sets {variable}"
        if place == root:
            break
    return ""


def cargo_packages(root: Path) -> Set[str]:
    """The names of the repository's own Rust packages."""

    names = set()
    for manifest in cargo_manifests(root):
        package = _toml(manifest).get("package")
        if isinstance(package, dict) and isinstance(package.get("name"), str):
            names.add(package["name"])
    return names


def merge_indexes(parts: Sequence[Tuple[Path, str]], output: Path) -> int:
    """Write one index from several, each given with the folder its paths are
    relative to. A document two of them have is taken from the first. Returns
    how many documents there are."""

    from .scip_pb2 import Index

    whole = Index()
    seen: Set[str] = set()
    packages: Set[Tuple[str, str]] = set()
    for path, folder in parts:
        part = Index()
        part.ParseFromString(path.read_bytes())
        if not whole.HasField("metadata"):
            whole.metadata.CopyFrom(part.metadata)
        apart = _apart(part, packages, folder)
        for document in part.documents:
            name = document.relative_path
            if folder and name:
                name = f"{folder}/{name}"
            if not name or name in seen or name.startswith("../"):
                continue
            seen.add(name)
            document.relative_path = name
            for old, new in apart:
                for occurrence in document.occurrences:
                    if occurrence.symbol.startswith(old):
                        occurrence.symbol = new + occurrence.symbol[len(old) :]
                for info in document.symbols:
                    if info.symbol.startswith(old):
                        info.symbol = new + info.symbol[len(old) :]
            whole.documents.append(document)
    output.write_bytes(whole.SerializeToString())
    return len(whole.documents)


_CARGO = re.compile(r"rust-analyzer cargo (\S+) (\S+) ")


def _apart(part, packages: Set[Tuple[str, str]], folder: str) -> List[Tuple[str, str]]:
    """Two crates of one name and version, as examples are, would be taken for
    one another: how to tell a later one from those before it."""

    own: Set[Tuple[str, str]] = set()
    for document in part.documents:
        for occurrence in document.occurrences:
            if occurrence.symbol_roles & 1:
                found = _CARGO.match(occurrence.symbol)
                if found:
                    own.add((found[1], found[2]))
    clash = own & packages
    packages |= own
    place = folder.replace("/", "-").replace(" ", "-")
    return [
        (
            f"rust-analyzer cargo {name} {version} ",
            f"rust-analyzer cargo {name} {version}+{place} ",
        )
        for name, version in sorted(clash)
    ]
