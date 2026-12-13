"""Read and save a file of the person's checkout, as they edit it whole.

The file view opens a file to edit, as an editor would: no agent, no
worktree. Saving names the text the person opened; when the file on disk no
longer has that text (it changed since), nothing is written.
"""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path
from typing import Dict


class LineEditError(ValueError):
    """The edit cannot be applied; the message says why, for the person."""


class LineEditConflict(LineEditError):
    """The lines on disk are not the ones the person edited."""


def _inside(repo_dir: str, rel: str) -> Path:
    root = Path(repo_dir).resolve()
    rel = str(rel or "").strip()
    if not rel or os.path.isabs(rel):
        raise LineEditError("Name a file inside the repository")
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise LineEditError(f"{rel} is outside the repository")
    if not target.is_file():
        raise LineEditError(f"No file {rel} in the repository")
    return target


def _write(target: Path, text: str) -> None:
    """Write the file whole, by rename, keeping its mode."""

    mode = target.stat().st_mode
    handle, temp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(text.encode("utf-8"))
        os.chmod(temp, mode & 0o7777)
        os.replace(temp, target)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


#: The largest file the file view opens to edit whole.
MAX_EDIT_BYTES = 2_000_000


def read_file(repo_dir: str, path: str) -> Dict[str, int | str]:
    """A file of the checkout as it is on disk now, to edit whole."""

    target = _inside(repo_dir, path)
    raw = target.read_bytes()
    if len(raw) > MAX_EDIT_BYTES:
        raise LineEditError(f"{path} is too large to edit here; open it in your editor")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LineEditError(f"{path} is not UTF-8 text") from exc
    return {"path": path, "content": content.replace("\r\n", "\n")}


#: Pictures a page or a file shows, by suffix, and the largest one sent.
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
}
MAX_IMAGE_BYTES = 8_000_000


def read_image(repo_dir: str, path: str) -> Dict[str, int | str]:
    """A picture of the checkout, as base64, for a page or file to show."""

    target = _inside(repo_dir, path)
    kind = IMAGE_TYPES.get(target.suffix.lower())
    if not kind:
        raise LineEditError(f"{path} is not a picture")
    if target.stat().st_size > MAX_IMAGE_BYTES:
        raise LineEditError(f"{path} is too large to show here")
    data = base64.b64encode(target.read_bytes()).decode("ascii")
    return {"path": path, "type": kind, "data": data}


def write_file(
    repo_dir: str, path: str, expect: str, text: str
) -> Dict[str, int | str]:
    """Replace the whole of *path* by *text*.

    *expect* is the file as the person opened it (as ``read_file`` gave it);
    a file changed on disk since is left alone. Windows line endings stay.
    """

    target = _inside(repo_dir, path)
    content = target.read_bytes().decode("utf-8", errors="strict")
    if content.replace("\r\n", "\n") != expect.replace("\r\n", "\n"):
        raise LineEditConflict(
            f"{path} changed on disk since you opened it: reload it and edit again"
        )
    text = text.replace("\r\n", "\n")
    if "\r\n" in content:
        text = text.replace("\n", "\r\n")
    _write(target, text)
    return {"path": path, "lines": len(text.splitlines())}
