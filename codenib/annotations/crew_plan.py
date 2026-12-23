# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Whether to split a goal between agents, and which part waits for which.

An agent proposes the split; this module checks it against the code, without
a model. Each part names the files and symbols it will change. From those:

- parts that change the **same symbol** become one part: two agents there
  would write the same lines twice, and one of them for nothing;
- a part that **uses** a symbol another part changes waits for it, and starts
  from its finished work instead of guessing at it;
- parts in the **same file** run side by side only when each names other
  symbols of it, which git merges by itself; otherwise one waits;
- parts that wait for each other in a circle become one part.

What is left decides if several agents are worth it at all. On 103 real tasks
a team solved fewer than one agent did, at half again the cost (see
``docs/work.md``), so a split that leaves nothing to do side by side goes to
one agent.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

MAX_PARTS = 6
#: A name found in more places than this says nothing about who uses it.
MAX_USES = 200
#: Files read to find where a symbol named without its file is defined.
MAX_HOMES = 20

#: ``(path, line)`` of each use of a symbol; None when it cannot tell.
Uses = Callable[[str], Optional[List[Tuple[str, int]]]]

PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "One sentence: how the goal is met",
        },
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Two to six words"},
                    "task": {
                        "type": "string",
                        "description": "All its agent needs to know to do it alone",
                    },
                    "files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Paths it will edit or create",
                    },
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Existing functions, classes or methods it "
                        "will change, as path:Name or path:Class.method",
                    },
                    "after": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Numbers (from 1) of parts it must wait for",
                    },
                },
                "required": ["title", "task", "files", "symbols", "after"],
            },
        },
    },
    "required": ["summary", "parts"],
}

PLAN_SYSTEM = f"""\
You plan work for coding agents in the repository in your working directory. \
You only read: change nothing. Read as little as you need to name the code \
each part changes.

One agent does most work best: it keeps the whole change in mind. Propose \
more than one part only when the goal holds separate pieces of work that \
change different code and are each worth an agent's time. Never split by \
activity (no part for "tests", "docs" or "review" of another part): a part \
owns its code, its tests and its docs. At most {MAX_PARTS} parts.

For each part give the paths it edits or creates and the existing symbols it \
changes, exactly as the code names them. CodeNib checks these against the \
code to decide which parts can run side by side. Write each task so that an \
agent who sees nothing else can do it: what to change, how it should behave, \
and any name or signature another part relies on."""


def plan_prompt(goal: str, context: str = "") -> str:
    more = f"\n\n{context}" if context else ""
    return f"The goal:\n\n{goal.strip()}{more}\n\nReturn the plan."


@dataclass
class Part:
    id: str
    title: str
    text: str
    #: Tracked files it changes, and paths it says it will create.
    files: List[str] = field(default_factory=list)
    creates: List[str] = field(default_factory=list)
    #: The symbols it changes, as ``path:Class.method()``.
    symbols: List[str] = field(default_factory=list)
    after: List[str] = field(default_factory=list)
    #: How many parts, one behind the other, come before it.
    wave: int = 0
    #: Where its symbols are: ``{"path", "start", "end", "name", "uses"}``.
    places: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Arrangement:
    parts: List[Part]
    #: ``{"from", "to", "kind", "why"}``: ``to`` waits for ``from``, or, for
    #: the kind ``beside``, both change one file at the same time.
    links: List[Dict[str, str]] = field(default_factory=list)
    #: What was changed of the proposed split, and why, for the person.
    notes: List[str] = field(default_factory=list)
    solo: bool = False
    why: str = ""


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
    """The code a plan is checked against, read only where the plan points."""

    def __init__(self, root: Path, uses: Optional[Uses] = None):
        self.root = Path(root)
        self.tracked = [f for f in _git(self.root, "ls-files", "-z").split("\0") if f]
        self._known = set(self.tracked)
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

    def file(self, raw: str) -> Tuple[str, bool]:
        """``(path, exists)`` for a path as the plan writes it; "" for one
        outside the repository."""

        path = raw.strip().strip("`").split(":", 1)[0].replace("\\", "/")
        root = str(self.root) + "/"
        path = path[len(root) :] if path.startswith(root) else path
        while path.startswith("./"):
            path = path[2:]
        if not path or path.startswith("/") or ".." in path.split("/"):
            return "", False
        if path in self._known:
            return path, True
        ends = [f for f in self.tracked if f.endswith("/" + path)]
        return (ends[0], True) if len(ends) == 1 else (path, False)

    def symbol(self, raw: str, near: Sequence[str]) -> str:
        """The symbol a plan names (``path:Class.method``, ``method()``), or ""."""

        from ..memory.symbols import qualified

        text = raw.strip().strip("`")
        head, _, name = text.rpartition(":")
        name = name.split("(", 1)[0].strip()
        if not re.fullmatch(r"[A-Za-z_$][\w$.]*", name):
            return ""
        path, exists = self.file(head) if head else ("", False)
        last = name.rpartition(".")[2]
        places = [path] if exists else [f for f in near if f in self._known]
        for homes in (places, None):
            if homes is None:
                hits = _git(self.root, "grep", "-lwzF", "-e", last, "--", ".")
                homes = [f for f in hits.split("\0") if f][:MAX_HOMES]
            found = {
                node
                for f in homes
                for _, _, node in self.spans(f)
                if qualified(node) == name or qualified(node).endswith("." + name)
            }
            if len(found) == 1:
                return found.pop()
            if found or exists:
                return ""  # several of that name: not a guess to act on
        return ""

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

    def meet(self, a: str, b: str) -> bool:
        """Whether two symbols are one, or one holds the other."""

        from ..memory.symbols import node_file

        if a == b:
            return True
        if node_file(a) != node_file(b):
            return False
        (a0, a1), (b0, b1) = self.span(a), self.span(b)
        return bool(a0 and b0) and a0 <= b1 and b0 <= a1


#: Languages whose files say which names they take from another.
_IMPORTS = (".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")


def _is_code(line: str) -> bool:
    """Not an import or a comment: those name a symbol without using it."""

    text = line.strip()
    return not re.match(r"(#|//|\*|/\*|from\s|import\s|use\s|export\s*\{)", text)


def read_parts(code: Code, data: Dict[str, Any]) -> List[Part]:
    """The plan's parts with their files and symbols found in the code."""

    raw = [p for p in (data.get("parts") or []) if isinstance(p, dict)][:MAX_PARTS]
    parts: List[Part] = []
    for index, item in enumerate(raw, start=1):
        text = str(item.get("task") or item.get("title") or "").strip()
        if not text:
            continue
        part = Part(
            id=f"p{index}",
            title=" ".join(str(item.get("title") or text).split())[:80],
            text=text[:12_000],
        )
        for name in item.get("files") or []:
            path, exists = code.file(str(name))
            bucket = part.files if exists else part.creates
            if path and path not in bucket:
                bucket.append(path)
        for name in item.get("symbols") or []:
            node = code.symbol(str(name), part.files)
            if node and node not in part.symbols:
                part.symbols.append(node)
                home = node.rpartition(":")[0]
                if home not in part.files:
                    part.files.append(home)
        for number in item.get("after") or []:
            if isinstance(number, int) and 1 <= number <= len(raw) and number != index:
                part.after.append(f"p{number}")
        parts.append(part)
    known = {p.id for p in parts}
    for part in parts:
        part.after = [a for a in dict.fromkeys(part.after) if a in known]
    return parts


def _join(into: Part, other: Part) -> None:
    into.title = f"{into.title} + {other.title}"[:120]
    into.text = f"{into.text}\n\nAlso, as part of the same work:\n\n{other.text}"
    for name in ("files", "creates", "symbols", "after"):
        merged = dict.fromkeys([*getattr(into, name), *getattr(other, name)])
        setattr(into, name, list(merged))


def _short(node: str) -> str:
    from ..memory.symbols import qualified

    return qualified(node)


def _links(code: Code, parts: Sequence[Part]) -> List[Dict[str, str]]:
    links: Dict[Tuple[str, str], Dict[str, str]] = {}

    def link(first: str, then: str, kind: str, why: str) -> None:
        links.setdefault(
            (first, then), {"from": first, "to": then, "kind": kind, "why": why}
        )

    for part in parts:
        for node in part.symbols:
            for path, line in code.uses(node):
                user = code.at(path, line)
                for other in parts:
                    if other is part or path not in other.files:
                        continue
                    own = [s for s in other.symbols if s.startswith(path + ":")]
                    if own and not any(code.meet(user, s) for s in own if user):
                        continue
                    where = _short(user) if user else path
                    link(
                        part.id,
                        other.id,
                        "uses",
                        f"`{where}` uses `{_short(node)}` ({path}:{line})",
                    )
    for part in parts:
        for first in part.after:
            link(first, part.id, "after", "the plan puts it later")
    for i, a in enumerate(parts):
        for b in parts[i + 1 :]:
            tied = (a.id, b.id) in links or (b.id, a.id) in links
            for path in [f for f in a.files + a.creates if f in b.files + b.creates]:
                named = all(
                    any(s.startswith(path + ":") for s in p.symbols) for p in (a, b)
                )
                if named and not tied:
                    link(
                        a.id,
                        b.id,
                        "beside",
                        f"both change {path}, in different symbols",
                    )
                elif not tied:
                    link(a.id, b.id, "file", f"both change {path}")
                tied = True
    return list(links.values())


def _behind(links: Sequence[Dict[str, str]], start: str) -> Set[str]:
    seen: Set[str] = set()
    todo = [start]
    while todo:
        here = todo.pop()
        for link in links:
            if link["from"] == here and link["kind"] != "beside":
                if link["to"] not in seen:
                    seen.add(link["to"])
                    todo.append(link["to"])
    return seen


def arrange(code: Code, parts: Sequence[Part]) -> Arrangement:
    """Join the parts that must not be apart and order the others."""

    parts = [Part(**{**vars(p)}) for p in parts]
    notes: List[str] = []

    def join(a: Part, b: Part, why: str) -> None:
        notes.append(f"Joined “{a.title}” and “{b.title}”: {why}")
        _join(a, b)
        parts.remove(b)
        for part in parts:
            after = [a.id if x == b.id else x for x in part.after]
            part.after = [x for x in dict.fromkeys(after) if x != part.id]

    def same() -> Optional[Tuple[Part, Part, str]]:
        for i, a in enumerate(parts):
            for b in parts[i + 1 :]:
                for x in a.symbols:
                    for y in b.symbols:
                        if code.meet(x, y):
                            return a, b, f"both change `{_short(x)}`"
        return None

    def circle() -> Optional[Tuple[Part, Part, str]]:
        behind = {p.id: _behind(links, p.id) for p in parts}
        for i, a in enumerate(parts):
            for b in parts[i + 1 :]:
                if b.id in behind[a.id] and a.id in behind[b.id]:
                    return a, b, "each needs what the other changes"
        return None

    while found := same():
        join(*found)
    links = _links(code, parts)
    while found := circle():
        join(*found)
        links = _links(code, parts)

    waits: Dict[str, Set[str]] = {p.id: set() for p in parts}
    for link in links:
        if link["kind"] != "beside":
            waits[link["to"]].add(link["from"])
    for part in parts:
        part.after = [p.id for p in parts if p.id in waits[part.id]]
    done: Dict[str, int] = {}
    while len(done) < len(parts):
        for part in parts:
            if part.id not in done and all(a in done for a in part.after):
                done[part.id] = 1 + max((done[a] for a in part.after), default=-1)
    for part in parts:
        part.wave = done[part.id]
        part.places = [_place(code, node) for node in part.symbols]
    parts.sort(key=lambda p: (p.wave, int(p.id[1:])))

    result = Arrangement(parts, links, notes)
    widest = max((sum(p.wave == w for p in parts) for w in done.values()), default=0)
    if len(parts) < 2:
        result.solo = True
        result.why = (
            notes[-1] if notes else "The work is one piece: splitting it gains nothing."
        )
    elif widest < 2:
        result.solo = True
        result.why = (
            "Every part waits for the one before it, so more agents would only "
            "wait. One agent keeps the whole change in mind."
        )
    else:
        result.why = f"Up to {widest} of {len(parts)} parts can run side by side."
    return result


def _place(code: Code, node: str) -> Dict[str, Any]:
    start, end = code.span(node)
    uses = []
    for path, line in code.uses(node):
        user = code.at(path, line)
        uses.append({"path": path, "line": line, "in": _short(user) if user else ""})
    return {
        "path": node.rpartition(":")[0],
        "start": start,
        "end": end,
        "name": _short(node),
        "uses": uses[:8],
        "more": max(0, len(uses) - 8),
    }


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
