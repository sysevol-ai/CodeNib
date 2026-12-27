# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Pictures and files in a conversation: what the person adds and the agent sees.

A pasted picture is kept beside the repository's tasks, and the message names
it as ``![picture](/…/pictures/<name>)``. Claude Code is sent the picture
itself, as its own terminal does, Codex gets it as ``--image``, and any other
agent can open the file. What an agent reads as a picture is kept in the
task's own folder, for the conversation to show.

Any other file is kept whole under its own name and named as a link,
``[data.csv](/…/files/<key>/data.csv)``: the agent opens it there.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

#: The largest picture kept; the window sends a pasted one scaled down.
MAX_BYTES = 5_000_000
#: Pictures sent with one message.
MAX_SENT = 10

FOLDER = "pictures"
TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_NAME = r"[0-9a-f]{16}\.(?:png|jpg|gif|webp)"
_MARK = re.compile(rf"!\[[^\]\n]*\]\((/[^()\n]*/{FOLDER}/{_NAME})\)")

FILES = "files"
#: The largest file taken.
MAX_FILE = 20_000_000
_FILE_MARK = re.compile(
    rf"\n*(?<!!)\[[^\]\n]*\]\(/[^()\n]*/{FILES}/[0-9a-f]{{16}}/[^()\n/]+\)"
)


def _suffix(data: bytes) -> str:
    """The kind of picture the bytes are, whatever they were called."""

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def save(folder: Path, encoded: str) -> Optional[Path]:
    """Keep a base64 picture in ``folder``; None when it is not one."""

    if len(encoded) > MAX_BYTES * 4 // 3 + 4:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    suffix = _suffix(data)
    if not suffix:
        return None
    path = folder / (hashlib.sha256(data).hexdigest()[:16] + suffix)
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def save_file(folder: Path, name: str, encoded: str) -> Optional[Path]:
    """Keep a base64 file in ``folder`` under its own name, less what would
    break the link to it; None when it is too large or not base64."""

    if len(encoded) > MAX_FILE * 4 // 3 + 4:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    name = re.sub(r"[\x00-\x1f/\\()\[\]]+", "_", name).strip(" .")[-120:] or "file"
    path = folder / hashlib.sha256(data).hexdigest()[:16] / name
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def read_file(folder: Path, key: str) -> Optional[str]:
    """A file kept in ``folder``, as base64. Its key says what is in it, so
    two names under one key are the same file."""

    if not re.fullmatch(r"[0-9a-f]{16}", key):
        return None
    try:
        for path in (folder / key).iterdir():
            return base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError:
        pass
    return None


def read(folder: Path, name: str) -> Optional[Dict[str, str]]:
    """``{"type", "data"}`` of a picture kept in ``folder``."""

    if not re.fullmatch(_NAME, name):
        return None
    try:
        data = (folder / name).read_bytes()
    except OSError:
        return None
    return {
        "type": TYPES[Path(name).suffix],
        "data": base64.b64encode(data).decode("ascii"),
    }


def named(text: str) -> List[Path]:
    """The kept pictures a message names, in its order."""

    paths = [Path(found) for found in dict.fromkeys(_MARK.findall(text))]
    return [path for path in paths if path.is_file()][:MAX_SENT]


def without(text: str) -> str:
    """The message's words alone."""

    return re.sub(r"\n{3,}", "\n\n", _FILE_MARK.sub("", _MARK.sub("", text))).strip()


def blocks(text: str) -> List[Dict[str, Any]]:
    """The pictures a message names, as the model takes them."""

    found = []
    for path in named(text):
        kept = read(path.parent, path.name)
        if kept:
            source = {
                "type": "base64",
                "media_type": kept["type"],
                "data": kept["data"],
            }
            found.append({"type": "image", "source": source})
    return found


def user_line(text: str, ident: str = "") -> str:
    """A message as a line of Claude Code's ``stream-json`` input."""

    record: Dict[str, Any] = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": text}, *blocks(text)],
        },
    }
    if ident:
        record["uuid"] = ident
    return json.dumps(record, ensure_ascii=False) + "\n"
