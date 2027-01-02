# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Where a name in the code is defined and used, by its position.

The Wiki's index records the exact place of every name it resolved. That
index is of one state of the code, and a person reads several: a worktree, a
branch, a file saved a moment ago. A file that is the same there is answered
as it is. In a file that differs, a line that is unchanged keeps its answer,
moved to where the line is now. And where the files are on disk, the graph's
builder checks just the ones that differ, in the background: a second or two,
after which every line there has its own exact answer.

A language with no such index is answered by name instead, and says so.
"""

from __future__ import annotations

import ast
import difflib
import gc
import hashlib
import os
import re
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from ..annotations.places import Place, PlaceError
from ..annotations.places import files as place_paths
from ..log_utils import get_logger
from .line_edit import MAX_EDIT_BYTES, LineEditError, _inside
from .place_files import line_of
from .repository_files import _git_blob

logger = get_logger(__name__)

MAX_DEFINITIONS = 8
MAX_REFERENCES = 300
MAX_FIELDS = 24
#: A place's files are compared with the index again after this long.
RECHECK_SECONDS = 2.0
#: Past this many differing files, checking the whole place is as quick.
MAX_PATCHED_FILES = 150
_PYTHON = (".py", ".pyi")
_MAX_OVERLAYS = 6
_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _lines(text: str) -> List[str]:
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def read_bytes(place: Place, path: str) -> Optional[bytes]:
    """A file of the place, or None when it is not there or too large."""

    try:
        if place.folder is not None:
            target = _inside(str(place.folder), path)
            if target.stat().st_size > MAX_EDIT_BYTES:
                return None
            return target.read_bytes()
    except (LineEditError, OSError):
        return None
    rel = PurePosixPath(path)
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        return None
    return _git_blob(str(place.repo), place.commit, rel.as_posix(), MAX_EDIT_BYTES)


def _read_branch(place: Place, paths: Iterable[str]) -> Dict[str, Optional[bytes]]:
    """Several files of a branch, with one git process for all of them."""

    wanted = [p for p in paths if "\n" not in p and ".." not in PurePosixPath(p).parts]
    found: Dict[str, Optional[bytes]] = {}
    try:
        done = subprocess.run(
            ["git", "-C", str(place.repo), "cat-file", "--batch"],
            input="".join(f"{place.commit}:{p}\n" for p in wanted).encode(),
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return found
    out, at = done.stdout, 0
    for path in wanted:
        end = out.find(b"\n", at)
        if end < 0:
            break
        head = out[at:end].split(b" ")
        at = end + 1
        if len(head) != 3 or head[1] != b"blob" or not head[2].isdigit():
            found[path] = None
            continue
        size = int(head[2])
        found[path] = out[at : at + size] if size <= MAX_EDIT_BYTES else None
        at += size + 1
    return found


def _text(raw: Optional[bytes]) -> Optional[str]:
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


# -- columns --------------------------------------------------------------
# An index counts columns in its own units; a browser counts UTF-16 ones.


def _units(encoding: str) -> Tuple[str, int]:
    name = str(encoding or "").upper()
    if name.startswith("UTF16"):
        return "utf-16-le", 2
    if name.startswith("UTF32"):
        return "utf-32-le", 4
    return "utf-8", 1


def to_browser(line: str, column: int, encoding: str) -> int:
    codec, width = _units(encoding)
    if line.isascii() or codec == "utf-16-le":
        return column
    before = line.encode(codec)[: column * width].decode(codec, "ignore")
    return len(before.encode("utf-16-le")) // 2


def from_browser(line: str, column: int, encoding: str) -> int:
    codec, width = _units(encoding)
    if line.isascii() or codec == "utf-16-le":
        return column
    before = line.encode("utf-16-le")[: column * 2].decode("utf-16-le", "ignore")
    return len(before.encode(codec)) // width


# -- lines that moved -----------------------------------------------------


class LineMap:
    """Where each unchanged line of one text is in another (from zero)."""

    def __init__(self, old: List[str], new: List[str]):
        self.forward: Dict[int, int] = {}
        head = 0
        while head < min(len(old), len(new)) and old[head] == new[head]:
            head += 1
        tail = 0
        while (
            tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]
        ):
            tail += 1
        for n in range(head):
            self.forward[n] = n
        for n in range(1, tail + 1):
            self.forward[len(old) - n] = len(new) - n
        matcher = difflib.SequenceMatcher(
            None,
            old[head : len(old) - tail],
            new[head : len(new) - tail],
            # Blank and repeated lines are dropped from the search in a long
            # text, which keeps a large rewrite from taking seconds.
            autojunk=True,
        )
        for a, b, size in matcher.get_matching_blocks():
            for n in range(size):
                self.forward[head + a + n] = head + b + n
        self.back = {new_n: old_n for old_n, new_n in self.forward.items()}


# -- one state of the code, and what is known about it --------------------


@dataclass
class Snapshot:
    """An occurrence index and the text of the files it describes."""

    index: Any
    #: What each file held, by its sha256.
    digests: Dict[str, str]
    #: The text a file held, when it can still be had.
    text_of: Callable[[str], Optional[str]]

    @property
    def encoding(self) -> str:
        return str(getattr(self.index, "position_encoding", "") or "UTF8")

    def covers(self, path: str) -> bool:
        return path in self.index._by_file


@dataclass
class _FileView:
    lines: List[str]
    #: None: the snapshot describes exactly this text.
    moved: Optional[LineMap] = None


class View:
    """A snapshot's answers, in the lines of one place."""

    def __init__(self, snapshot: Snapshot, place: Place):
        self.snapshot = snapshot
        self.place = place
        self._files: Dict[str, Optional[_FileView]] = {}

    def file(self, path: str) -> Optional[_FileView]:
        if path not in self._files:
            self._files[path] = self._read(path)
        return self._files[path]

    def preload(self, paths: Iterable[str]) -> None:
        """Read a branch's files together: one at a time is a process each."""

        missing = [p for p in dict.fromkeys(paths) if p not in self._files]
        if self.place.folder is None and len(missing) > 1:
            for path, raw in _read_branch(self.place, missing).items():
                self._files[path] = self._view(path, raw)

    def _read(self, path: str) -> Optional[_FileView]:
        return self._view(path, read_bytes(self.place, path))

    def _view(self, path: str, raw: Optional[bytes]) -> Optional[_FileView]:
        text = _text(raw)
        if raw is None or text is None:
            return None
        lines = _lines(text)
        if self.snapshot.digests.get(path) == _sha(raw):
            return _FileView(lines)
        was = self.snapshot.text_of(path)
        # Not known what the index read: no line of it can be trusted.
        return _FileView(lines, LineMap(_lines(was) if was is not None else [], lines))

    def exact(self, path: str) -> bool:
        """The index read this very text."""

        found = self.file(path)
        return found is not None and found.moved is None

    def shown_line(self, path: str, line: int) -> Optional[int]:
        """A line the index names, where it is here; None when it changed."""

        found = self.file(path)
        if found is None:
            return None
        if found.moved is None:
            return line if line < len(found.lines) else None
        return found.moved.forward.get(line)

    def spans(self, path: str) -> List[list]:
        """Every name in a file that leads somewhere: its line (from one),
        the columns it spans, 1 where it is the definition itself, and what it
        is ("class"; "local" for a name of one function's own)."""

        found = self.file(path)
        if found is None:
            return []
        index = self.snapshot.index
        encoding = self.snapshot.encoding
        rows: Dict[Tuple[int, int, int], Tuple[int, str]] = {}
        kinds: Dict[str, str] = {}
        for number in index._by_file.get(path, ()):
            it = index.occurrences[number]
            if it.start_line != it.end_line or it.end_character <= it.start_character:
                continue
            same = index._by_symbol.get(index._symbol_key(path, it.symbol), ())
            if not any(index.occurrences[n].is_definition for n in same):
                continue
            line = self.shown_line(path, it.start_line)
            if line is None:
                continue
            text = found.lines[line]
            key = (
                line + 1,
                to_browser(text, it.start_character, encoding),
                to_browser(text, it.end_character, encoding),
            )
            kind = kinds.get(it.symbol)
            if kind is None:
                local = it.symbol.startswith("local ")
                kind = kinds[it.symbol] = "local" if local else describe(it.symbol)[0]
            flag, was = rows.get(key, (0, kind))
            rows[key] = (max(flag, 1 if it.is_definition else 0), was)
        return [[*key, *rest] for key, rest in sorted(rows.items())]

    def lookup(self, path: str, line: int, column: int) -> Optional[dict]:
        """What is at a position of the place (line from one, UTF-16 column)."""

        found = self.file(path)
        if found is None or not 1 <= line <= len(found.lines):
            return None
        there = line - 1
        if found.moved is not None:
            if there not in found.moved.back:
                return None
            there = found.moved.back[there]
        encoding = self.snapshot.encoding
        text = found.lines[line - 1]
        spot = from_browser(text, column, encoding)
        index = self.snapshot.index
        try:
            named = index._require_occurrences(path, there, spot)
        except ValueError:
            return None
        symbols = list(
            dict.fromkeys(index._symbol_key(path, it.symbol) for it in named)
        )
        first = named[0]
        defined, used = [], []
        seen = set()
        for symbol in symbols:
            for number in index._by_symbol.get(symbol, ()):
                it = index.occurrences[number]
                key = (it.file_path, it.start_line, it.start_character)
                if it.is_definition:
                    defined.append(it)
                if key not in seen and it.end_character > it.start_character:
                    seen.add(key)
                    used.append(it)
        if not defined:
            return None
        kind, label = describe(next((s for _, s in symbols if s), ""))
        token = text[
            to_browser(text, first.start_character, encoding) : to_browser(
                text, first.end_character, encoding
            )
        ]
        label = label or token
        definitions, marks = [], set()
        for it in sorted(
            defined, key=lambda it: (it.file_path, it.start_line, it.start_character)
        ):
            spot_here = self._here(it)
            if spot_here is None:
                near = line_of(
                    self.place, it.file_path, label or token, it.start_line + 1
                )
                if near is None:
                    continue
                spot_here = (near, 0, 0)
            key = (it.file_path, spot_here[0], spot_here[1])
            if key in marks:
                continue
            marks.add(key)
            definitions.append(self._definition(it.file_path, spot_here, kind, label))
        uses: Dict[str, List[dict]] = {}
        # This file's own first, then the rest by path; past the most that are
        # listed they are only counted.
        used.sort(
            key=lambda it: (
                it.file_path != path,
                it.file_path,
                it.start_line,
                it.start_character,
            )
        )
        total = max(0, len(used) - MAX_REFERENCES)
        used = used[:MAX_REFERENCES]
        self.preload(it.file_path for it in used)
        for it in used:
            spot_here = self._here(it)
            if spot_here is None:
                continue
            total += 1
            n, start, end = spot_here
            uses.setdefault(it.file_path, []).append(
                {
                    "line": n,
                    "start": start,
                    "end": end,
                    "text": self.file(it.file_path).lines[n - 1][:400],
                    "definition": it.is_definition,
                }
            )
        return {
            "name": label,
            "word": token,
            "kind": kind,
            "precision": "exact",
            "definitions": definitions[:MAX_DEFINITIONS],
            "references": {
                "total": total,
                "files": [{"file": f, "lines": rows} for f, rows in uses.items()],
            },
        }

    def _here(self, it) -> Optional[Tuple[int, int, int]]:
        line = self.shown_line(it.file_path, it.start_line)
        if line is None:
            return None
        found = self.file(it.file_path)
        text = found.lines[line]
        return (
            line + 1,
            to_browser(text, it.start_character, self.snapshot.encoding),
            to_browser(text, it.end_character, self.snapshot.encoding),
        )

    def _definition(self, path: str, spot: Tuple[int, int, int], kind: str, name: str):
        found = self.file(path)
        lines = found.lines if found else []
        return {
            "file": path,
            "line": spot[0],
            "column": spot[1],
            "kind": kind,
            "name": name,
            # A module is its whole file: its first line says nothing.
            "code": "" if kind == "module" else declared(path, lines, spot[0], kind),
            "doc": (
                docstring(path, lines, 0 if kind == "module" else spot[0])
                if kind in ("module", "class", "function", "method")
                else ""
            ),
        }


# -- what a symbol is called ----------------------------------------------

_MARKER = re.compile(r"\(_codenib_[^)]*\)")


def describe(symbol: str) -> Tuple[str, str]:
    """A SCIP symbol's kind and the name a person would write."""

    if not symbol or symbol.startswith("local "):
        return ("variable" if symbol else ""), ""
    last = _MARKER.sub("()", symbol.split(" ", 4)[-1])
    module, slash, path = last.rpartition("/")
    if not slash:
        module, path = "", last
    module = module.strip("`")
    if path in ("", "__init__:") or path.endswith(":"):
        return "module", module or path.rstrip(":")
    param = re.search(r"\.?\((\w+)\)$", path)
    if param:
        return "parameter", param.group(1)
    if path.endswith("#"):
        kind = "class"
    elif path.endswith("()."):
        kind = "method" if "#" in path else "function"
    else:
        kind = "attribute" if "#" in path else "variable"
    name = path.replace("()", "").replace("#", ".").replace("`", "").strip(".")
    return kind, name


def signature(path: str, lines: List[str], line: int) -> str:
    """The definition's own lines, up to where its body starts."""

    if not 1 <= line <= len(lines):
        return ""
    taken: List[str] = []
    depth = 0
    for text in lines[line - 1 : line + 9]:
        taken.append(text.rstrip()[:300])
        code = text.split("#")[0] if path.endswith(_PYTHON) else text
        depth += sum(code.count(c) for c in "([") - sum(code.count(c) for c in ")]")
        if depth <= 0:
            break
    indent = len(taken[0]) - len(taken[0].lstrip())
    return "\n".join(row[indent:] if not row[:indent].strip() else row for row in taken)


def declared(path: str, lines: List[str], line: int, kind: str) -> str:
    """A definition as its card shows it: the signature, and for a Python
    class the fields it has, or what it is made with."""

    head = signature(path, lines, line)
    if kind != "class" or not head or not path.endswith(_PYTHON):
        return head
    margin = len(lines[line - 1]) - len(lines[line - 1].lstrip())
    block = [lines[line - 1][margin:]]
    for text in lines[line:]:
        if text.strip() and len(text) - len(text.lstrip()) <= margin:
            # A signature over several lines closes at the class's margin.
            if not text.lstrip().startswith((")", "#")):
                break
        block.append(text[margin:])
    try:
        body = ast.parse("\n".join(block)).body
    except (SyntaxError, ValueError):
        return head
    if not body or not isinstance(body[0], ast.ClassDef):
        return head
    cls = body[0]

    def short(node: ast.AST) -> str:
        text = ast.unparse(node)
        return text if len(text) <= 60 and "\n" not in text else "..."

    enum = any(short(b).endswith(("Enum", "Flag")) for b in cls.bases)
    rows = []
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            row = f"{node.target.id}: {short(node.annotation)}"
            rows.append(row + (f" = {short(node.value)}" if node.value else ""))
        elif enum and isinstance(node, ast.Assign):
            rows.append(f"{short(node.targets[0])} = {short(node.value)}")
    if not rows:
        made = [n for n in cls.body if getattr(n, "name", "") == "__init__"]
        if not made:
            return head
        return f"{head}\n{_indent(signature(path, lines, line - 1 + made[0].lineno))}"
    if len(rows) > MAX_FIELDS:
        rows = [*rows[: MAX_FIELDS - 1], f"...  # {len(rows) - MAX_FIELDS + 1} more"]
    return f"{head}\n{_indent(chr(10).join(rows))}"


def _indent(text: str) -> str:
    return "\n".join(f"    {row}" for row in text.split("\n"))


def docstring(path: str, lines: List[str], line: int) -> str:
    """The first paragraph of what a Python definition says of itself."""

    if not path.endswith(_PYTHON):
        return ""
    if line and not re.match(r"\s*(async\s+)?(def|class)\b", lines[line - 1]):
        return ""
    at = line + (len(signature(path, lines, line).split("\n")) - 1 if line else 0)
    while at < len(lines) and at < line + 14:
        text = lines[at].strip()
        if text and not (text.startswith("#") and not line):
            break
        at += 1
    if at >= len(lines):
        return ""
    opened = re.match(r"""\s*[rRuU]?("{3}|'{3})""", lines[at])
    if not opened:
        return ""
    quote = opened.group(1)
    said: List[str] = []
    for n, text in enumerate(lines[at : at + 12]):
        row = text[opened.end() :] if n == 0 else text
        closed = quote in row
        row = row.split(quote)[0].strip()
        if not row and said:
            break
        if row:
            said.append(row)
        if closed:
            break
    return " ".join(said)[:400]


# -- a language with no index: by name ------------------------------------

_FAMILIES = (
    (".py", ".pyi"),
    (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"),
    (".rs",),
    (".go",),
    (
        *(".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".m", ".mm"),
        *(".cu", ".cuh", ".metal"),
    ),
    (".java", ".kt", ".kts", ".scala"),
    (".cs",),
    (".rb",),
    (".php",),
    (".swift",),
    (".lua",),
)
#: Words no definition is named.
_RESERVED = frozenset(
    "if else for while return switch case break continue new await async import from "
    "export default const let var function class def in of is not and or self this "
    "super true false null None True False undefined void try except catch finally "
    "with as pass raise throw yield pub use mod fn struct enum impl match type".split()
)


def family(path: str) -> Tuple[str, ...]:
    suffix = PurePosixPath(path).suffix.lower()
    return next((f for f in _FAMILIES if suffix in f), ())


def _defines(word: str) -> re.Pattern:
    w = re.escape(word)
    return re.compile(
        # def name, class Name, pub async fn name, func (r *T) name, ...
        r"(?:\b(?P<kw>def|class|function\*?|func|fn|fun|struct|enum|trait|interface|"
        r"type|const|let|var|val|static|mod|module|namespace|object|record|protocol|"
        r"extension|package|union|macro_rules!)|#\s*(?P<macro>define))"
        rf"\s+(?:\([^)]*\)\s*)?(?:mut\s+)?(?:[\w:.]+\.)?{w}(?![\w$])"
        # NAME = ... at the start of a line
        rf"|^(?P<plain>){w}\s*(?::[^=]+)?=(?!=)"
        # a method's own line: name(...) {
        r"|^\s+(?P<method>)(?!(?:if|else|while|for|return|switch|match|new|await|"
        r"throw|catch|elif|unless|guard)\b)(?:(?:public|private|protected|static|"
        r"async|get|set|override|readonly|final|virtual|inline)\s+)*"
        rf"(?:[\w<>\[\],.?]+\s+)?{w}\s*(?:<[^>]*>)?\([^;]*\)\s*"
        r"(?::[^{;]+)?\{\s*$"
        # int name(...) at the start of a line (C, Java)
        rf"|^(?P<c>)[A-Za-z_][\w:<>,*&\s]*[\s*&]{w}\s*\([^;]*$"
    )


_KINDS = {
    "def": "function",
    "fn": "function",
    "fun": "function",
    "func": "function",
    "function": "function",
    "function*": "function",
    "const": "constant",
    "let": "variable",
    "var": "variable",
    "val": "variable",
    "static": "variable",
    "mod": "module",
}


def by_name(place: Place, path: str, word: str) -> Optional[dict]:
    """Definitions and uses of a word in files of the same language."""

    suffixes = family(path)
    if not suffixes or word in _RESERVED or not _WORD.fullmatch(word):
        return None
    rows = _grep(place, word, suffixes)
    if not rows:
        return None
    defines = _defines(word)
    lone = re.compile(rf"(?<![\w$]){re.escape(word)}(?![\w$])")
    found, uses = [], {}
    for file, line, text in rows:
        spot = lone.search(text)
        if spot is None:
            continue
        defined = defines.search(text)
        if defined:
            kw = (defined.group("kw") or "").strip()
            kind = _KINDS.get(kw, kw)
            if not kind:
                plain = defined.group("plain") is not None
                kind = (
                    "macro"
                    if defined.group("macro")
                    else "variable" if plain else "function"
                )
            found.append((file, line, spot.start(), kind, text))
        uses.setdefault(file, []).append(
            {
                "line": line,
                "start": len(text[: spot.start()].encode("utf-16-le")) // 2,
                "end": len(text[: spot.end()].encode("utf-16-le")) // 2,
                "text": text[:400],
                "definition": bool(defined),
            }
        )
    if not found:
        return None
    here = PurePosixPath(path).parts

    def distance(file: str) -> Tuple[bool, int, str]:
        there = PurePosixPath(file).parts
        shared = 0
        for a, b in zip(here, there, strict=False):
            if a != b:
                break
            shared += 1
        return (file != path, len(here) + len(there) - 2 * shared, file)

    found.sort(key=lambda row: (distance(row[0]), row[1]))
    return {
        "name": word,
        "word": word,
        "kind": found[0][3],
        "precision": "name",
        "definitions": [
            {
                "file": file,
                "line": line,
                "column": column,
                "kind": kind,
                "name": word,
                "code": text.strip()[:300],
                "doc": "",
            }
            for file, line, column, kind, text in found[:MAX_DEFINITIONS]
        ],
        "references": {
            "total": sum(len(r) for r in uses.values()),
            "files": [{"file": f, "lines": r} for f, r in uses.items()],
        },
    }


def _grep(
    place: Place, word: str, suffixes: Iterable[str]
) -> List[Tuple[str, int, str]]:
    command = ["git", "-C", str(place.folder or place.repo), "grep"]
    command += ["-n", "-z", "-I", "-w", "-F", "--no-color"]
    if place.folder is not None:
        command.append("--untracked")
    command += ["-e", word]
    if place.folder is None:
        command.append(place.commit)
    command += ["--", *(f"*{suffix}" for suffix in suffixes)]
    # The notes that CodeNib keeps in the project are no part of it: they were
    # listed, by their random names, among the documents that describe a line.
    command.append(":(exclude).codenib")
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except OSError:
        return []
    timer = threading.Timer(5.0, process.kill)
    timer.start()
    found: List[Tuple[str, int, str]] = []
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            parts = raw.decode("utf-8", "replace").rstrip("\r\n").split("\0", 2)
            if len(parts) != 3 or not parts[1].isdigit():
                continue
            file = parts[0]
            if place.folder is None:
                file = file.split(":", 1)[-1]
            found.append((file, int(parts[1]), parts[2]))
            if len(found) >= MAX_REFERENCES:
                break
    finally:
        timer.cancel()
        process.kill()
        process.wait()
        if process.stdout is not None:
            process.stdout.close()
    return found


# -- following the place shown --------------------------------------------


@dataclass
class Base:
    """The Wiki's own index: the state every place is compared with."""

    key: Any
    snapshot: Snapshot
    #: The folder its graph is in, and the manifest's record of it.
    folder: Path
    entry: Any
    #: Whether a path is one the Wiki indexes.
    allows: Callable[[str], bool]
    #: The graph the Wiki serves, only ever read here.
    graph: Any = None
    #: Its symbol table as it stood then (see ``_mark``).
    table: Any = None


@dataclass
class _Overlay:
    key: Any
    snapshot: Optional[Snapshot] = None
    #: The differing files it was made for; what it was last asked to be.
    changed: Dict[str, Optional[str]] = field(default_factory=dict)
    failed: Dict[str, Optional[str]] = field(default_factory=dict)
    checked: Optional[float] = None
    working: bool = False


_lock = threading.Lock()
#: One check of one place at a time: the builder uses every core.
_one_at_a_time = threading.Lock()
_overlays: "OrderedDict[Tuple[str, str], _Overlay]" = OrderedDict()
_digest_cache: Dict[str, Tuple[Tuple[int, int], str]] = {}


def base_of(bundle: Any, repo_dir: str) -> Optional[Base]:
    """The index the Wiki serves now; None while there is none to serve."""

    graph = bundle.code_graph()
    index = getattr(graph, "lsp_occurrence_index", None)
    entry = bundle.manifest.indexes.get("symbol_graph")
    if index is None or entry is None or not getattr(index, "_by_file", None):
        return None
    cached = getattr(bundle, "_code_nav_base", None)
    if cached is not None and cached.key == id(index):
        return cached
    from ..compiler.source_inventory import (
        SOURCE_INVENTORY_METADATA_KEY,
        load_source_inventory,
    )

    folder = Path(entry.path)
    if folder.suffix == ".pkl":
        folder = folder.parent
    try:
        digests = load_source_inventory(
            folder.parent,
            entry.metadata.get(SOURCE_INVENTORY_METADATA_KEY),
            source_fingerprint=entry.source_fingerprint,
        )
    except (OSError, ValueError) as exc:
        logger.info("code navigation: no record of the indexed files (%s)", exc)
        return None
    commit = str(bundle.manifest.commit or "")
    source = Place(Path(repo_dir), Path(repo_dir))
    indexed = Place(Path(repo_dir), None, "", commit)

    def text_of(path: str) -> Optional[str]:
        wanted = digests.get(path)
        if wanted is None:
            return None
        for where in (source, indexed) if commit else (source,):
            raw = read_bytes(where, path)
            if raw is not None and _sha(raw) == wanted:
                return _text(raw)
        return None

    selection = getattr(bundle.manifest, "source_selection", None)
    allows = getattr(selection, "allows", None)
    base = Base(
        key=id(index),
        snapshot=Snapshot(index, digests, text_of),
        folder=folder,
        entry=entry,
        allows=allows if callable(allows) else lambda path: True,
        graph=graph,
    )
    base.table = _mark(_symbol_table(base))
    try:
        bundle._code_nav_base = base
    except AttributeError:
        pass
    return base


def _digest(folder: Path, path: str) -> Optional[str]:
    """A file's sha256, read again only when its time or size changed."""

    target = folder / path
    try:
        stat = target.stat()
    except OSError:
        return None
    key = str(target)
    mark = (stat.st_mtime_ns, stat.st_size)
    was = _digest_cache.get(key)
    if was is not None and was[0] == mark:
        return was[1]
    try:
        found = _sha(target.read_bytes())
    except OSError:
        return None
    if len(_digest_cache) > 50_000:
        _digest_cache.clear()
    _digest_cache[key] = (mark, found)
    return found


def differing(base: Base, place: Place) -> Dict[str, Optional[str]]:
    """The place's Python files that are not as indexed, with what they hold
    now; None for one that is gone."""

    assert place.folder is not None
    known = base.snapshot.digests
    changed: Dict[str, Optional[str]] = {}
    for path in base.snapshot.index._by_file:
        if path.endswith(_PYTHON):
            now = _digest(place.folder, path)
            if now != known.get(path):
                changed[path] = now
    try:
        here = place_paths(place)
    except PlaceError:
        here = []
    for path in here:
        if path.endswith(_PYTHON) and path not in known and base.allows(path):
            now = _digest(place.folder, path)
            if now is not None:
                changed[path] = now
    return changed


def _symbol_table(base: Base) -> Path:
    """What the Python build left for a later one to resolve names with; a
    repository of several languages has a folder for each."""

    from ..scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME

    alone = base.folder / SYMBOL_TABLE_NAME
    beside = base.folder / "graphs" / "python" / SYMBOL_TABLE_NAME
    return alone if alone.is_file() else beside


def _mark(path: Path) -> Optional[Tuple[int, int, int]]:
    """Which file this is, to tell when an index put another in its place."""

    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _can_check(base: Base) -> bool:
    from ..scip_interface.pyrefly_provider import (
        PYREFLY_PROVIDER,
        select_python_graph_provider,
    )

    if not _symbol_table(base).is_file():
        return False
    provider = select_python_graph_provider()
    return provider.name == PYREFLY_PROVIDER and provider.ready


def _check(base: Base, place: Place, changed: Dict[str, Optional[str]]) -> Snapshot:
    """The graph's builder on a place's differing files alone."""

    from ..graph.incremental.builder_patch import (
        BuilderPatchUnavailable,
        rebuild_changed_files,
    )
    from ..scip_interface.lsp_occurrence_index import SCIPOccurrenceIndex
    from ..scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME
    from ..scip_interface.scip_indexer_python import SCIPPythonIndexer

    config = base.entry.config if isinstance(base.entry.config, dict) else {}
    excluded = [str(p) for p in config.get("exclude_patterns") or ()]
    known = base.snapshot.digests
    texts = {
        path: _text(read_bytes(place, path))
        for path, now in changed.items()
        if now is not None
    }
    index = None
    with tempfile.TemporaryDirectory(prefix="codenib-nav-") as scratch:
        if len(changed) <= MAX_PATCHED_FILES:
            table = Path(scratch) / SYMBOL_TABLE_NAME
            try:
                graph = base.graph.copy()
                table.write_bytes(_symbol_table(base).read_bytes())
                # The table goes with the graph: one an index has just
                # replaced is refused, and tried again at the next look.
                if _mark(_symbol_table(base)) != base.table:
                    raise RuntimeError("the index is being replaced")
                rebuild_changed_files(
                    graph,
                    place.folder,
                    {
                        "modified": [
                            p for p, now in changed.items() if now and p in known
                        ],
                        "added": [
                            p for p, now in changed.items() if now and p not in known
                        ],
                        "deleted": [p for p, now in changed.items() if now is None],
                    },
                    symbol_table=table,
                    exclude_patterns=excluded,
                )
                index = graph.lsp_occurrence_index
            except BuilderPatchUnavailable as exc:
                logger.info("code navigation: checking the whole place (%s)", exc)
        if index is None:
            graph = SCIPPythonIndexer(
                project_root=place.folder,
                output_dir=Path(scratch) / "whole",
                exclude_patterns=excluded,
            ).run_pipeline(
                output_file=str(Path(scratch) / "whole" / "graph.pkl"),
                skip_level=None,
                report_profile=False,
            )
            index = getattr(graph, "lsp_occurrence_index", None)
            if index is not None:
                was = base.snapshot.index
                others = [
                    o for o in was.occurrences if not o.file_path.endswith(_PYTHON)
                ]
                index = SCIPOccurrenceIndex(
                    [*others, *index.occurrences],
                    position_encoding=index.position_encoding,
                )
    if index is None:
        raise RuntimeError("the builder gave no positions")
    digests = {p: d for p, d in known.items() if p not in changed}
    digests.update({p: d for p, d in changed.items() if d is not None})

    def text_of(path: str) -> Optional[str]:
        return texts[path] if path in texts else base.snapshot.text_of(path)

    return Snapshot(index, digests, text_of)


@contextmanager
def _no_collector() -> Iterator[None]:
    """Pause the cyclic garbage collector.

    A check makes a record of every name in the repository, all of them kept;
    looking through them for cycles, again and again, took a third of its time.
    """

    if not gc.isenabled():
        yield
        return
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


def _work(overlay: _Overlay, base: Base, place: Place, changed: dict) -> None:
    try:
        with _one_at_a_time:
            started = time.monotonic()
            with _no_collector():
                overlay.snapshot = _check(base, place, changed)
            overlay.changed, overlay.failed = changed, {}
        logger.info(
            "code navigation: checked %d file(s) of %s in %.1f s",
            len(changed),
            place.folder,
            time.monotonic() - started,
        )
    except Exception as exc:  # noqa: BLE001 - unchanged lines still lead on
        logger.warning("code navigation: could not check %s: %s", place.folder, exc)
        overlay.failed = changed
    finally:
        overlay.checked = time.monotonic()
        overlay.working = False


def view(repo_id: str, base: Base, place: Place) -> Tuple[View, bool]:
    """The place's view, and whether a closer one is being made."""

    if place.folder is None:
        return View(base.snapshot, place), False
    name = (repo_id, str(place.folder))
    with _lock:
        overlay = _overlays.get(name)
        if overlay is None or overlay.key != base.key:
            overlay = _overlays[name] = _Overlay(base.key)
        _overlays.move_to_end(name)
        while len(_overlays) > _MAX_OVERLAYS:
            _overlays.popitem(last=False)
        due = not overlay.working and (
            overlay.checked is None
            or time.monotonic() - overlay.checked > RECHECK_SECONDS
        )
        if due:
            overlay.working = True
    if due:
        started = False
        try:
            changed = differing(base, place)
            if not changed:
                overlay.snapshot, overlay.changed = None, {}
            elif changed not in (overlay.changed, overlay.failed) and _can_check(base):
                threading.Thread(
                    target=_work, args=(overlay, base, place, changed), daemon=True
                ).start()
                started = True
        finally:
            if not started:
                overlay.checked = time.monotonic()
                overlay.working = False
    return View(overlay.snapshot or base.snapshot, place), overlay.working
