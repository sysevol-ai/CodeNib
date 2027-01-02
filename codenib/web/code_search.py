# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Words in the checkout's files, for the search palette.

An editor's project search: the lines of the person's files that hold the
words, as they are on disk now, saved edits and new files included. It runs
``git grep`` over tracked and untracked files, so ignored files (builds,
virtual environments), binary files and CodeNib's own folder are left out, and
it stops reading as soon as it has enough lines to show.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import PurePosixPath
from typing import Any, Dict, List

MAX_HITS = 50
PER_FILE = 5
MAX_LINE = 240
MIN_QUERY = 2
TIMEOUT_SECONDS = 5.0


class CodeSearchError(RuntimeError):
    """The checkout could not be searched; the message says why."""


def _is_git(repo_dir: str) -> bool:
    try:
        done = subprocess.run(
            ["git", "-C", repo_dir, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip() == "true"


def search_text(
    repo_dir: str, query: str, limit: int = MAX_HITS, commit: str = ""
) -> Dict[str, object]:
    """Lines holding *query* (as written, any case), at most *limit*; those
    of the files on disk, or with *commit*, of the files in that commit.

    Each hit is ``{"file", "line", "text", "column"}``: the path from the
    checkout's root, the 1-based line, the line's text (cut to MAX_LINE
    characters) and where the words start in it. No file gives more than
    PER_FILE lines, so one file full of matches does not hide the rest.
    """

    words = query.strip()
    if len(words) < MIN_QUERY:
        return {"hits": [], "truncated": False}
    limit = max(1, min(limit, 200))
    if commit:
        scope = []
    else:
        scope = ["--untracked"] if _is_git(repo_dir) else ["--no-index"]
    command = [
        "git",
        "-C",
        repo_dir,
        "grep",
        *scope,
        "-I",  # no binary files
        "-n",
        "-z",  # NUL after the path and the line number
        "-i",
        "-F",  # the words as written, not a pattern
        "--full-name",
        "--no-color",
        "-e",
        words,
        *([commit] if commit else []),
        "--",
        ".",
        # What CodeNib keeps of its own work in the project is no part of it:
        # a machine's name was found in the record of every thread it ran.
        ":(exclude).codenib",
    ]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
    except OSError as exc:
        raise CodeSearchError(f"Could not run git: {exc}") from exc

    hits: List[Dict[str, object]] = []
    per_file: Dict[str, int] = {}
    truncated = False
    started = time.monotonic()
    needle = words.lower()
    assert process.stdout is not None
    try:
        for raw in process.stdout:
            if time.monotonic() - started > TIMEOUT_SECONDS:
                truncated = True
                break
            parts = raw.rstrip(b"\n").split(b"\0", 2)
            if len(parts) != 3:
                continue
            file = parts[0].decode("utf-8", errors="replace")
            if commit:
                file = file[len(commit) + 1 :]  # git names it "<commit>:<path>"
            if per_file.get(file, 0) >= PER_FILE:
                truncated = True
                continue
            try:
                line = int(parts[1])
            except ValueError:
                continue
            text = parts[2].decode("utf-8", errors="replace").rstrip("\r")
            column = text.lower().find(needle)
            # A long line is shown around the words, not from its start.
            if len(text) > MAX_LINE:
                start = max(0, column - 40) if column >= 0 else 0
                text = text[start : start + MAX_LINE]
                column = column - start if column >= 0 else -1
            per_file[file] = per_file.get(file, 0) + 1
            hits.append({"file": file, "line": line, "text": text, "column": column})
            if len(hits) >= limit:
                truncated = True
                break
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            error = process.stderr.read().decode("utf-8", errors="replace").strip()
            process.stderr.close()
        else:
            error = ""
    # git grep answers 1 when nothing matched; anything else is a failure,
    # unless the search was cut short on purpose.
    if not hits and process.returncode not in (0, 1) and not truncated:
        raise CodeSearchError(error or "git grep failed")
    return {"hits": hits, "truncated": truncated}


def related_code(bm25: Any, query: str, limit: int = 6) -> List[dict]:
    """The definitions a phrase is most likely about, best first.

    Where :func:`search_text` needs the exact words on one line, this ranks
    the Wiki's code by the words it shares with the phrase, so a question
    ("where is a task stopped") finds the function. One word is a name, which
    the other searches answer better. Code comes before its tests. Each hit is
    ``{"name", "kind", "file", "line"}``, as the index saw it.
    """

    from ..utils import is_test_file

    if bm25 is None or len(query.split()) < 2:
        return []
    limit = max(1, min(limit, 50))
    found = []
    for tests in (False, True):
        found += bm25.matching_chunks(
            query,
            limit=limit - len(found),
            keep=lambda file, tests=tests: is_test_file(file) is tests,
        )
        if len(found) >= limit:
            break
    hits = []
    for document in found:
        about = document.metadata
        name = str(about.get("node_id") or "").partition(":")[2]
        hits.append(
            {
                "name": name or PurePosixPath(about["file"]).name,
                "kind": str(about.get("type") or "") if name else "file",
                "file": about["file"],
                "line": int(about.get("start_line") or 0) + 1,
            }
        )
    return hits
