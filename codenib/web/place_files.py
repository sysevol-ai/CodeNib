# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Files of the worktree or branch a person is looking at.

A worktree's are read from disk, a branch's from git. ``line_edit`` says what
can be shown (size, encoding, kinds of picture) for both.
"""

from __future__ import annotations

import base64
import re
from pathlib import PurePosixPath
from typing import Dict, Optional

from ..annotations.places import Place
from .line_edit import (
    IMAGE_TYPES,
    MAX_EDIT_BYTES,
    MAX_IMAGE_BYTES,
    LineEditError,
    read_file,
    read_image,
)
from .repository_files import _git_blob, git_source_slice, live_source_slice

READ_ONLY = (
    "This branch is read from git and has no files on disk to edit; make a "
    "worktree for it first"
)


def writable(place: Place) -> str:
    """The folder an edit goes to; a branch has none."""

    if place.folder is None:
        raise LineEditError(READ_ONLY)
    return str(place.folder)


def _blob(place: Place, path: str, limit: int) -> bytes:
    rel = PurePosixPath(str(path or "").strip())
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        raise LineEditError("Name a file inside the repository")
    raw = _git_blob(str(place.repo), place.commit, rel.as_posix(), limit)
    if raw is None:
        raise LineEditError(
            f"No file {rel} on {place.branch}, or it is too large to show here"
        )
    return raw


def read_text(place: Place, path: str) -> Dict[str, int | str]:
    if place.folder is not None:
        return read_file(str(place.folder), path)
    try:
        content = _blob(place, path, MAX_EDIT_BYTES).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LineEditError(f"{path} is not UTF-8 text") from exc
    return {"path": path, "content": content.replace("\r\n", "\n")}


def read_picture(place: Place, path: str) -> Dict[str, int | str]:
    if place.folder is not None:
        return read_image(str(place.folder), path)
    kind = IMAGE_TYPES.get(PurePosixPath(path).suffix.lower())
    if not kind:
        raise LineEditError(f"{path} is not a picture")
    raw = _blob(place, path, MAX_IMAGE_BYTES)
    return {
        "path": path,
        "type": kind,
        "data": base64.b64encode(raw).decode("ascii"),
    }


def source_slice(
    place: Place, path: str, start: Optional[int], end: Optional[int]
) -> Optional[dict]:
    if place.folder is not None:
        return live_source_slice(str(place.folder), path, start, end)
    return git_source_slice(str(place.repo), place.commit, path, start, end)


def line_of(place: Place, path: str, name: str, near: int) -> Optional[int]:
    """Where a definition the index found at line ``near`` of the Wiki's code
    is here: the closest line that names it, the file's first when none does,
    None when the file is not here."""

    try:
        text = str(read_text(place, path)["content"])
    except (LineEditError, OSError):
        return None
    leaf = re.split(r"\.|::", re.sub(r"\(.*\)$", "", name))[-1]
    word = re.compile(rf"(?<![\w$]){re.escape(leaf)}(?![\w$])")
    lines = [n for n, line in enumerate(text.split("\n"), 1) if word.search(line)]
    return min(lines, key=lambda n: abs(n - near)) if lines else 1
