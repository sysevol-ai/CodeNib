# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The documents a change left wrong.

A document that links to edited code may still be right. This reports only
what certainly is not: a path, link or member that pointed at something before
the change and points at nothing after it, and the name of a definition the
change took out that the code no longer contains anywhere.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple

from .doc_updates import broken_docs
from .repo_docs import find_docs

#: Names looked up for one change; a sweeping change is read as a diff.
MAX_NAMES = 40
_DEFINES = re.compile(
    r"^\s*(?:(?:export|default|pub(?:\([^)]*\))?|public|private|protected|static"
    r"|final|abstract|async|unsafe)\s+)*"
    r"(?:def|class|func|fn|function|struct|enum|trait|interface|type)\s+"
    r"(?:\([^)]*\)\s*)?([A-Za-z_]\w{2,})"
)
#: What was, is what these are about.
_HISTORY = re.compile(
    r"(^|[/_.-])(change|changelog|changes|history|news|release|releases|migrat\w*"
    r"|upgrad\w*)([/_.-]|$)",
    re.I,
)
_CODE = re.compile(r"`([^`\n]+)`")


def removed_names(hunks: Iterable[Mapping[str, Any]]) -> List[str]:
    """Names whose definitions a change took out and did not write again."""

    gone: Dict[str, None] = {}
    written: Set[str] = set()
    for hunk in hunks:
        for line in hunk.get("lines") or []:
            found = _DEFINES.match(line[1:]) if line[:1] in "+-" else None
            if found and line[0] == "-":
                gone[found.group(1)] = None
            elif found:
                written.add(found.group(1))
    return [name for name in gone if name not in written][:MAX_NAMES]


def _still_in_code(root: Path, name: str, docs: Set[str]) -> bool:
    """Whether a file that is not a document says ``name``. A search that did
    not work counts as yes: nothing is reported without proof."""

    ran = subprocess.run(
        ["git", "grep", "-lwFI", "--untracked", "-e", name],
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if ran.returncode not in (0, 1):
        return True
    return any(
        path not in docs and not path.lower().endswith((".md", ".mdx", ".rst"))
        for path in ran.stdout.splitlines()
    )


def left_behind(
    before: Path, after: Path, hunks: Iterable[Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    """``{"path", "title", "broken": [{"text", "line"}]}`` of each document in
    ``after`` that this change made wrong; ``before`` is the checkout it
    started from."""

    found: Dict[str, Dict[str, Any]] = {}

    def add(path: str, title: str, text: str, line: int) -> None:
        doc = found.setdefault(path, {"path": path, "title": title, "broken": []})
        if all(b["text"] != text for b in doc["broken"]):
            doc["broken"].append({"text": text, "line": line})

    now = broken_docs(after)
    if now:
        had: Set[Tuple[str, str]] = {
            (doc["path"], b["text"])
            for doc in broken_docs(before)
            for b in doc["broken"]
        }
        for doc in now:
            for b in doc["broken"]:
                if (doc["path"], b["text"]) not in had:
                    add(doc["path"], doc["title"], b["text"], int(b["doc_line"] or 1))

    docs = [doc for doc in find_docs(after) if doc.source == "repository"]
    paths = {doc.path for doc in docs}
    gone = [
        name for name in removed_names(hunks) if not _still_in_code(after, name, paths)
    ]
    for doc in docs if gone else ():
        if _HISTORY.search(doc.path):
            continue
        try:
            text = (after / doc.path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for code in _CODE.findall(line):
                for name in gone:
                    if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", code):
                        add(doc.path, doc.title, name, number)
    return sorted(found.values(), key=lambda doc: doc["path"])
