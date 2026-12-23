# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The code a change reaches without touching it.

A change is easy to read where it was made and easy to miss where it lands: a
function that now returns something else is called from files the diff never
names. This looks up the functions a change edited and lists the places that
use them and were left as they are, so a person can look there next.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .crew_plan import Code, Uses, _short

#: Functions looked up for one change; a sweeping change is read as a diff.
MAX_CHANGED = 12
#: Places listed for one change.
MAX_PLACES = 24
#: Characters of a line quoted for one place.
MAX_TEXT = 200


def changed_lines(hunk: Mapping[str, Any]) -> List[int]:
    """The lines a hunk wrote, as the file has them now. Where lines were only
    taken out, the line that closed over them stands in."""

    start = re.search(r"\+(\d+)", str(hunk.get("header") or ""))
    at = int(start.group(1)) if start else 1
    found = set()
    for line in hunk.get("lines") or []:
        if line.startswith("+"):
            found.add(at)
            at += 1
        elif line.startswith("-"):
            found.add(max(1, at))
        elif not line.startswith("\\"):
            at += 1
    return sorted(found)


def reach(
    root: Path, hunks: Iterable[Mapping[str, Any]], uses: Optional[Uses] = None
) -> List[Dict[str, Any]]:
    """``{"path", "line", "in", "uses", "text"}`` of each place outside the
    change that uses a function it edited; ``uses`` names those functions and
    ``text`` is the line that does."""

    lines: Dict[str, List[int]] = {}
    for hunk in hunks:
        lines.setdefault(str(hunk["path"]), []).extend(changed_lines(hunk))
    code = Code(root, uses)
    edited = {
        path: {node for n in numbers if (node := code.at(path, n))}
        for path, numbers in lines.items()
    }
    places: Dict[tuple, Dict[str, Any]] = {}
    nodes = [node for path in edited for node in sorted(edited[path])]
    for node in nodes[:MAX_CHANGED]:
        for path, line in code.uses(node):
            user = code.at(path, line)
            if user and user in edited.get(path, ()):
                continue  # it was changed along with what it uses
            key = (path, user or line)
            place = places.setdefault(
                key,
                {
                    "path": path,
                    "line": line,
                    "in": _short(user) if user else "",
                    "uses": [],
                },
            )
            if _short(node) not in place["uses"]:
                place["uses"].append(_short(node))
    # Code before its tests: a test that breaks says so by itself.
    found = sorted(
        places.values(), key=lambda p: (_is_test(p["path"]), p["path"], p["line"])
    )
    found = found[:MAX_PLACES]
    read: Dict[str, List[str]] = {}
    for place in found:
        path = place["path"]
        if path not in read:
            read[path] = _lines(root, path)
        at = place["line"] - 1
        text = read[path][at] if 0 <= at < len(read[path]) else ""
        place["text"] = text.strip()[:MAX_TEXT]
    return found


def _lines(root: Path, path: str) -> List[str]:
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _is_test(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_|[._]test\.", path))
