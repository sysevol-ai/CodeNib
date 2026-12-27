# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Shared repository traversal policy for user-facing index builders."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator

from .repository_source_selection import (
    DEFAULT_REPOSITORY_SOURCE_SELECTION,
    REPOSITORY_SOURCE_SELECTION_POLICY_VERSION,
    RepositorySourceSelection,
)

REPOSITORY_FILTER_POLICY_VERSION = REPOSITORY_SOURCE_SELECTION_POLICY_VERSION

logger = logging.getLogger(__name__)


def detect_repository_languages(
    repo_path: str | os.PathLike[str],
    *,
    surface: str,
    source_selection: RepositorySourceSelection = DEFAULT_REPOSITORY_SOURCE_SELECTION,
) -> list[str]:
    """Count registered source languages using the shared traversal policy."""
    from collections import Counter

    from .languages import extension_to_language_map
    from .source_fingerprint import lexical_repository_path

    root = lexical_repository_path(repo_path)
    extension_map = extension_to_language_map(surface)
    counts: Counter[str] = Counter()
    for path in walk_repository_files(root, selection=source_selection):
        language = extension_map.get(path.suffix.lower())
        if language:
            counts[language] += 1
    return [
        language
        for language, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


DEFAULT_IGNORED_DIRS = frozenset(
    {
        ".codenib_cache",
        ".env",
        ".git",
        ".hg",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        ".svn",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "env",
        "htmlcov",
        "node_modules",
        "site",
        "target",
        "third_party",
        "vendor",
        "venv",
    }
)


def default_exclude_patterns() -> list[str]:
    """Return backend-neutral glob patterns for generated or vendored trees."""

    return [
        pattern
        for name in sorted(DEFAULT_IGNORED_DIRS)
        for pattern in (f"{name}/**", f"**/{name}/**")
    ]


def _validated_selection(
    selection: RepositorySourceSelection,
) -> RepositorySourceSelection:
    if type(selection) is not RepositorySourceSelection:
        raise TypeError("selection must be a RepositorySourceSelection")
    return selection


def repository_path_is_visible(
    path: str | Path,
    *,
    selection: RepositorySourceSelection = DEFAULT_REPOSITORY_SOURCE_SELECTION,
) -> bool:
    """Whether a repository-relative path survives the shared directory policy."""

    selected = _validated_selection(selection)
    relative = path.as_posix() if isinstance(path, Path) else path
    if type(relative) is not str:
        return False
    try:
        allowed = selected.allows(relative)
    except (TypeError, ValueError):
        return False
    parts = PurePosixPath(relative).parts
    return allowed and not any(
        part in DEFAULT_IGNORED_DIRS or part.startswith(".codenib") for part in parts
    )


# A Git answer longer than this is cut, folders first, so one scan stays
# bounded. The cut is the same for every reader of the same checkout.
_MAX_GIT_IGNORED_PATHS = 4096
_GIT_IGNORED_TIMEOUT_SECONDS = 30


# What ``git rev-parse --local-env-vars`` lists: set by a hook or a parent
# Git command, these would point Git at another repository than the one asked.
_GIT_REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_INTERNAL_SUPER_PREFIX",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)


def _git_environment() -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _GIT_REPOSITORY_VARIABLES
    }
    # Reading must not take the index lock another process may need.
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    return environment


def _inside_git_work_tree(root: Path) -> bool:
    # Git finds a work tree only through a ``.git`` entry at or above it;
    # without one, no Git process is started at all.
    directory = Path(os.path.abspath(root))
    for candidate in (directory, *directory.parents):
        if os.path.lexists(candidate / ".git"):
            return True
    return False


def git_own_paths(root: str | os.PathLike[str]) -> frozenset[str] | None:
    """Return the files under *root* that belong to its repository, relative
    to it: those Git tracks and new ones it does not ignore.

    What an ignored folder holds is left out, and so is another repository or
    worktree kept inside this one. ``None`` when Git cannot tell: *root* is in
    no work tree, or an enclosing repository ignores it.
    """

    root = Path(root)
    if not _inside_git_work_tree(root):
        return None
    command = [
        "git",
        "-c",
        "core.fsmonitor=false",
        "-C",
        os.fspath(root),
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
    ]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_git_environment(),
            timeout=_GIT_IGNORED_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    # A repository inside this one is listed as its folder: "name/".
    return (
        frozenset(
            os.fsdecode(record)
            for record in completed.stdout.split(b"\0")
            if record and not record.endswith(b"/")
        )
        or None
    )


def git_ignored_paths(root: str | os.PathLike[str]) -> tuple[str, ...]:
    """Return the untracked paths Git ignores under *root*, relative to it.

    A working checkout holds more than the project: nested worktrees, build
    output, bundled runtimes. Git already knows which of these the project
    leaves out, from ``.gitignore``, ``.git/info/exclude`` and the user's
    global excludes, so the answer is Git's rather than a copy of its rules.

    A folder is returned whole only when it holds no tracked file, so a file
    the project tracks stays in scope even where an ignore rule matches it.
    Paths the fixed policy already leaves out (``node_modules``,
    ``__pycache__``) are not repeated. The result is empty when *root* is not
    inside a Git work tree, when Git is missing, or when it fails.
    """

    if not _inside_git_work_tree(Path(root)):
        return ()
    command = [
        "git",
        # A repository's own config can name an fsmonitor program; listing
        # files must not run it.
        "-c",
        "core.fsmonitor=false",
        "-C",
        os.fspath(root),
        "ls-files",
        "-z",
        "--others",
        "--ignored",
        "--exclude-standard",
        # A whole folder rather than its files. Not --no-empty-directory:
        # Git counts a folder that holds only a nested worktree as empty.
        "--directory",
    ]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_git_environment(),
            timeout=_GIT_IGNORED_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    if completed.returncode != 0:
        return ()

    folders: set[str] = set()
    files: set[str] = set()
    for record in completed.stdout.split(b"\0"):
        if not record:
            continue
        value = os.fsdecode(record)
        is_folder = value.endswith("/")
        value = value.rstrip("/")
        # "./" means an enclosing repository ignores the root itself. The
        # folder was opened on purpose, so it is indexed as before.
        if (
            not value
            or value.startswith("/")
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            continue
        if not repository_path_is_visible(value):
            continue
        (folders if is_folder else files).add(value)

    ordered = sorted(folders) + sorted(files)
    if len(ordered) > _MAX_GIT_IGNORED_PATHS:
        logger.warning(
            "Git ignores %d paths under %s; leaving out the first %d",
            len(ordered),
            os.fspath(root),
            _MAX_GIT_IGNORED_PATHS,
        )
        ordered = ordered[:_MAX_GIT_IGNORED_PATHS]
    return tuple(sorted(ordered))


def path_is_within(relative: str, prefixes: frozenset[str]) -> bool:
    """Whether a root-relative POSIX path is one of *prefixes* or below one."""

    if not prefixes:
        return False
    parts = relative.split("/")
    return any(
        "/".join(parts[:count]) in prefixes for count in range(1, len(parts) + 1)
    )


def _is_within(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or root in path.parents for root in roots)


def walk_repository_files(
    root: str | Path,
    *,
    exclude_roots: Iterable[str | Path] = (),
    selection: RepositorySourceSelection = DEFAULT_REPOSITORY_SOURCE_SELECTION,
) -> Iterator[Path]:
    """Yield files under *root* after applying the shared directory policy.

    Paths Git ignores are left out too (see :func:`git_ignored_paths`).
    """

    selected = RepositorySourceSelection(
        _validated_selection(selection).exclude_subtrees
    )
    root_path = Path(root).expanduser().resolve()
    excluded = tuple(Path(path).expanduser().resolve() for path in exclude_roots)
    # An excluded or ignored folder is never entered, so below the root only a
    # path's own name and full path can leave it out, not its parents again.
    left_out = frozenset(selected.exclude_subtrees) | frozenset(
        git_ignored_paths(root_path)
    )

    def is_kept(current: Path, prefix: str, name: str) -> bool:
        return (
            name not in DEFAULT_IGNORED_DIRS
            and not name.startswith(".codenib")
            and prefix + name not in left_out
            and not (excluded and _is_within(current / name, excluded))
        )

    for current_root, dirs, files in os.walk(root_path):
        current = Path(current_root)
        relative = current.relative_to(root_path).as_posix()
        prefix = "" if relative == "." else f"{relative}/"
        dirs[:] = sorted(name for name in dirs if is_kept(current, prefix, name))
        for filename in sorted(files):
            if is_kept(current, prefix, filename):
                yield current / filename


def count_repository_files(
    root: str | Path,
    *,
    selection: RepositorySourceSelection = DEFAULT_REPOSITORY_SOURCE_SELECTION,
) -> int:
    """Count files visible to the default repository traversal policy."""

    return sum(1 for _ in walk_repository_files(root, selection=selection))


__all__ = [
    "DEFAULT_IGNORED_DIRS",
    "REPOSITORY_FILTER_POLICY_VERSION",
    "count_repository_files",
    "default_exclude_patterns",
    "git_ignored_paths",
    "path_is_within",
    "repository_path_is_visible",
    "walk_repository_files",
]
