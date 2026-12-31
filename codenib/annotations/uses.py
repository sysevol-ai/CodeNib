# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Where a symbol of a repository is, and who uses it, read from its files.

``Code`` answers from the text of the tracked files as they are now. Given the
repository's symbol graph (``graph_uses``), it takes from there which uses are
the symbol's own and not another's of the same name.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

#: A name found in more places than this says nothing about who uses it.
MAX_USES = 200

#: ``(path, line)`` of each use of a symbol; None when it cannot tell.
Uses = Callable[[str], Optional[List[Tuple[str, int]]]]


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout


class Code:
    """The tracked files of a repository, each read when it is first asked for."""

    def __init__(self, root: Path, uses: Optional[Uses] = None):
        self.root = Path(root)
        self._uses = uses
        self._spans: Dict[str, List[Tuple[int, int, str]]] = {}
        self._found: Dict[str, List[Tuple[str, int]]] = {}

    def spans(self, path: str) -> List[Tuple[int, int, str]]:
        from ..memory.symbols import source_spans

        if path not in self._spans:
            try:
                text = (self.root / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            self._spans[path] = sorted(source_spans(path, text))
        return self._spans[path]

    def span(self, node: str) -> Tuple[int, int]:
        from ..memory.symbols import node_file

        for start, end, name in self.spans(node_file(node)):
            if name == node:
                return start, end
        return 0, 0

    def uses(self, node: str) -> List[Tuple[str, int]]:
        """Where a symbol is used outside its own body: from the symbol graph
        when there is one, else every place that has its name."""

        from ..memory.symbols import bare, node_file

        if node in self._found:
            return self._found[node]
        known = self._uses(node) if self._uses is not None else None
        if known is not None and not self._current(bare(node), known):
            known = None  # the graph is of an older commit
        if known is None:
            known = []
            name = bare(node)
            # A name defined in several places would tie together strangers.
            if len(name) >= 3 and not name.startswith("__"):
                hits = _git(
                    self.root, "grep", "-nwzIF", "-e", name, "--", "."
                ).splitlines()
                if len(hits) <= MAX_USES:
                    for hit in hits:
                        path, _, rest = hit.partition("\0")
                        line, _, text = rest.partition("\0")
                        if line.isdigit() and self.spans(path) and _is_code(text):
                            known.append((path, int(line)))
                    home = node_file(node)
                    met = {p: p == home or self._brings_in(p, name) for p, _ in known}
                    known = [(p, n) for p, n in known if met[p]]
                    if self._homes(name, {p for p, _ in known}) > 1:
                        known = []
        home = node_file(node)
        low, high = self.span(node)
        self._found[node] = [
            (p, n) for p, n in known if not (p == home and low <= n <= high)
        ]
        return self._found[node]

    def _current(self, name: str, places: Sequence[Tuple[str, int]]) -> bool:
        lines: Dict[str, List[str]] = {}
        for path, line in places:
            if path not in lines:
                try:
                    text = (self.root / path).read_text("utf-8", errors="replace")
                except OSError:
                    text = ""
                lines[path] = text.split("\n")
            if line > len(lines[path]) or name not in lines[path][line - 1]:
                return False
        return True

    def _brings_in(self, path: str, name: str) -> bool:
        """Whether a file can mean another file's ``name`` by that word. In
        Python and JavaScript it imports the name or reaches it with a dot; a
        file that does neither has a word, or a variable, of its own."""

        if not path.endswith(_IMPORTS):
            return True
        try:
            text = (self.root / path).read_text("utf-8", errors="replace")
        except OSError:
            return False
        if path.endswith((".py", ".pyi")):
            # A comment may hold a bracket; a backslash carries an import on.
            text = re.sub(r"#[^\n]*", "", text).replace("\\\n", " ")
        word = rf"\b{re.escape(name)}\b"
        return bool(
            re.search(
                rf"\bimport\b[^\n({{;]*{word}|\bimport\s*(?:\w+\s*,\s*)?"
                rf"(?:type\s*)?[({{][^)}}]*{word}|\.{word}|\bimport \*"
                # const { name } = require("./there"), or await import(...)
                rf"|\b(?:const|let|var)\s+(?:{word}|{{[^}}]*{word}[^}}]*}})\s*="
                r"\s*(?:await\s+)?(?:require|import)\s*\(",
                text,
            )
        )

    def _homes(self, name: str, paths: Iterable[str]) -> int:
        from ..memory.symbols import bare

        return sum(
            1 for p in paths for _, _, node in self.spans(p) if bare(node) == name
        )

    def at(self, path: str, line: int) -> str:
        """The innermost symbol around a line, or ""."""

        from ..memory.symbols import innermost

        return next(iter(innermost(self.spans(path), [line])), "")


_IMPORTS = (".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")


def _is_code(line: str) -> bool:
    """Not an import or a comment: those name a symbol without using it."""

    text = line.strip()
    return not re.match(r"(#|//|\*|/\*|from\s|import\s|use\s|export\s*\{)", text)


def short(node: str) -> str:
    """A symbol's name as people say it, without its file."""

    from ..memory.symbols import qualified

    return qualified(node)


def graph_uses(graph: Any) -> Uses:
    """``Uses`` from CodeNib's symbol graph: the exact places a compiler's
    index found, so two functions of one name are not mixed up."""

    by_place: Dict[str, List[str]] = {}
    for vertex in graph.graph.vs:
        attributes = vertex.attributes()
        shown = str(attributes.get("unified_name") or "")
        if ":" in shown:
            by_place.setdefault(shown, []).append(str(attributes.get("name")))

    def uses(node: str) -> Optional[List[Tuple[str, int]]]:
        names = by_place.get(node) or by_place.get(
            node[:-2] if node[-2:] == "()" else node
        )
        if not names or len(names) != 1:
            return None
        vertex = graph.name_to_vertex.get(names[0])
        if vertex is None:
            return None
        found: Set[Tuple[str, int]] = set()
        for edge_id in graph.graph.incident(vertex, mode="in"):
            edge = graph.graph.es[edge_id].attributes()
            if edge.get("anchor_file") and edge.get("anchor_line") is not None:
                found.add((str(edge["anchor_file"]), int(edge["anchor_line"]) + 1))
        return sorted(found)

    return uses
