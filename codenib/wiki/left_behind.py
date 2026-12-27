# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The documents a change left wrong.

A document that links to edited code may still be right. This reports only
what certainly is not: a path, link or member that pointed at something before
the change and points at nothing after it, the name of a definition the
change took out that the code no longer contains anywhere, and the uses
``changed_use`` finds of arguments and options that are gone.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from .changed_use import changed_use
from .doc_updates import broken_docs, repository_files
from .repo_docs import MAX_DOCS, find_docs

#: Names looked up for one change; a sweeping change is read as a diff.
MAX_NAMES = 40
#: Documents read for uses of changed arguments and options.
MAX_USE_DOCS = 1000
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


def _still_in_code(root: Path, names: Sequence[str], docs: Set[str]) -> Set[str]:
    """Those of ``names`` that a file that is not a document says. A search
    that did not work counts as all: nothing is reported without proof."""

    if not names:
        return set()
    ran = subprocess.run(
        ["git", "grep", "-owFIz", "--untracked"]
        + [arg for name in names for arg in ("-e", name)],
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if ran.returncode not in (0, 1):
        return set(names)
    said = set()
    for line in ran.stdout.splitlines():
        path, _, name = line.partition("\0")
        if path not in docs and not path.lower().endswith((".md", ".mdx", ".rst")):
            said.add(name)
    return said


def left_behind(
    before: Path,
    after: Path,
    hunks: Iterable[Mapping[str, Any]],
    complete: Optional[Callable[[], None]] = None,
) -> List[Dict[str, Any]]:
    """``{"id", "path", "title", "broken": [{"text", "line", "reason"}]}`` of each
    document in ``after`` that this change made wrong; ``before`` is the
    checkout it started from. ``before`` need only hold the files the hunks
    touch and those naming programs, if ``complete`` adds the rest."""

    found: Dict[str, Dict[str, Any]] = {}

    def add(path: str, title: str, text: str, line: int, reason: str) -> None:
        new = {"id": ids.get(path, path), "path": path, "title": title, "broken": []}
        doc = found.setdefault(path, new)
        if all((b["text"], b["reason"]) != (text, reason) for b in doc["broken"]):
            doc["broken"].append({"text": text, "line": line, "reason": reason})

    hunks = list(hunks)
    before_files = repository_files(before)  # read before ``complete``
    after_files = repository_files(after)
    # Listing documents walks the tree, so once: the first MAX_DOCS are those
    # every check reads, and arguments and options are cheap to find in all.
    every = [
        doc
        for doc in find_docs(after, limit=MAX_USE_DOCS)
        if doc.source == "repository"
    ]
    docs = every[:MAX_DOCS]
    paths = {doc.path for doc in docs}
    ids = {doc.path: doc.id for doc in docs}

    now = broken_docs(after)
    if now:
        if complete:
            complete()
        had: Set[Tuple[str, str]] = {
            (doc["path"], b["text"])
            for doc in broken_docs(before, {d["path"] for d in now})
            for b in doc["broken"]
        }
        for doc in now:
            for b in doc["broken"]:
                if (doc["path"], b["text"]) not in had:
                    add(
                        doc["path"],
                        doc["title"],
                        b["text"],
                        int(b["doc_line"] or 1),
                        f"points at {b['text']}, which is gone",
                    )

    names = removed_names(hunks)
    said_by_code = _still_in_code(after, names, paths)
    gone = [name for name in names if name not in said_by_code]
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
                        said = f"names {name}, which this change took away"
                        add(doc.path, doc.title, name, number, said)

    ids.update((d.path, d.id) for d in every)
    titles = {d.path: d.title for d in every if not _HISTORY.search(d.path)}
    for path, line, text, reason in changed_use(
        before,
        after,
        hunks,
        list(titles),
        before_files,
        after_files,
    ):
        add(path, titles[path], text, line, reason)
    return sorted(found.values(), key=lambda doc: doc["path"])
