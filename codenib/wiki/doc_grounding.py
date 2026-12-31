# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Tie a repository's own documents to its code, and find where they broke.

A README or a page under ``docs/`` names code all the time: a path in
backticks, a call in an example, ``tool serve`` in a shell block. This module
reads each heading section of a document for those names. A name that
resolves to a file or a definition of the repository becomes a link from the
section to the code; a name that certainly points at nothing becomes a
breakage.

Only hard breakage is reported, and precision comes before recall:

- a path with a directory and a source or document extension, in a directory
  the repository has, that names no file;
- a qualified name whose module is a file of the repository but whose member
  that file never mentions;
- a relative Markdown link to a repository file that does not exist.

A name that resolves to nothing (``json.loads``, ``Session``) is not broken:
it may belong to another project. Nothing here judges whether a statement is
still true. A dependency changing under a document did not predict that the
document went wrong, so a change alone is never reported.

No model is called and no index is built: names resolve against the
repository's file list and the symbol index the Wiki already has.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)
from urllib.parse import unquote

from .doc_formats import to_markdown
from .outline import (
    RUN_COMMAND_RE,
    SOURCE_PATH_RE,
    code_calls,
    command_regex,
    is_code_fence,
)

#: Citation type of a link from a document section to the code it names.
DOC_LINK_TYPE = "doc_link"
_SOURCE_EXTENSIONS = frozenset(
    {
        ".bash",
        ".c",
        ".cc",
        ".cpp",
        ".cs",
        ".cu",
        ".cuh",
        ".go",
        ".h",
        ".hpp",
        ".java",
        ".js",
        ".jsx",
        ".kt",
        ".kts",
        ".metal",
        ".mjs",
        ".php",
        ".py",
        ".rb",
        ".rs",
        ".scala",
        ".sh",
        ".swift",
        ".ts",
        ".tsx",
    }
)
_DOC_EXTENSIONS = frozenset({".md", ".markdown", ".mdx", ".rst"})
#: A missing path is broken only when it names one of these.
KNOWN_EXTENSIONS = _SOURCE_EXTENSIONS | _DOC_EXTENSIONS
MAX_LINKS_PER_SECTION = 40
MAX_LINKS_PER_DOC = 400
MAX_BROKEN_PER_DOC = 100
_MAX_TEXT_BYTES = 2_000_000
_TEXT_CACHE = 256

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*#*[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\n`]*)$")
_LIST_OR_QUOTE = re.compile(r"^\s*(?:[-*+>|]|\d+[.)])\s")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MD_LINK = re.compile(r"(!?)\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_REFERENCE_LINK = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
_GITHUB_BLOB = re.compile(r"^https?://github\.com/[^/]+/[^/]+/blob/[^/]+/")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED = re.compile(r"^[A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w*)+$")
_PATH_MEMBER = re.compile(
    r"^(?P<path>[\w.@+/-]+\.[A-Za-z0-9]+)(?:::?)(?P<member>[A-Za-z_][\w.:]*)$"
)
_LINE_SUFFIX = re.compile(r"(?::|#L)(\d+)(?:-L?(\d+))?$")
_CLASS_LIKE = re.compile(
    r"(?<![\w.])([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[A-Z]\w*_\w+)"
)
# ``pkg.module.call(``: a call through two or more dots.
_DOTTED_CALL = re.compile(r"(?<![\w.])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){2,})\s*\(")
_FROM_IMPORT = re.compile(r"^\s*from\s+([A-Za-z_][\w.]*)\s+import\s+\(?([^)#]+)")
_IMPORT = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*)")
_GENERATED_SEGMENTS = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        "_build",
        "build",
        "coverage",
        "dist",
        "htmlcov",
        "node_modules",
        "out",
        "site",
        "target",
        "venv",
    }
)
_PLACEHOLDER_SEGMENTS = frozenset(
    {"bar", "baz", "dir", "folder", "foo", "my", "some", "your", "xxx", "yyy"}
)
_PLACEHOLDER_CHARS = set("<>{}*?$%|[]~")
_PYTHON_FENCES = frozenset({"", "py", "python", "python3", "pycon", "ipython"})


class SymbolLookup(Protocol):
    """What resolving a name needs from the Wiki's symbol index."""

    def definitions(self, name: str) -> List[Dict[str, Any]]: ...


@dataclass(frozen=True)
class DocSection:
    """One heading section of a document, 1-based and inclusive."""

    id: str
    title: str
    level: int
    start_line: int
    end_line: int


@dataclass(frozen=True)
class _Line:
    kind: str  # text | fence | meta
    language: str = ""


def _classify(lines: Sequence[str]) -> List[_Line]:
    """Each line's place: prose, inside a fence (with its language) or metadata."""

    kinds: List[_Line] = []
    fence: Optional[str] = None
    language = ""
    start = 0
    if lines and lines[0].strip() == "---":
        # Front matter (mkdocs, Jekyll): a YAML block, not prose.
        close = next(
            (i for i in range(1, min(len(lines), 60)) if lines[i].strip() == "---"),
            None,
        )
        if close is not None:
            kinds.extend(_Line("meta") for _ in range(close + 1))
            start = close + 1
    for line in lines[start:]:
        if fence is None:
            match = _FENCE_OPEN.match(line)
            if match:
                fence = match.group(1)
                info = match.group(2).strip().lower()
                language = re.split(r"[\s,{]", info or " ")[0]
                kinds.append(_Line("meta", language))
                continue
            kinds.append(_Line("text"))
            continue
        stripped = line.strip()
        if (
            stripped.startswith(fence[0] * len(fence))
            and not stripped.strip(fence[0]).strip()
        ):
            fence = None
            kinds.append(_Line("meta"))
            continue
        kinds.append(_Line("fence", language))
    return kinds


def _heading_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw or "")
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.strip().strip("*_` ").strip()


def _slug(title: str) -> str:
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to ``-``."""

    text = re.sub(r"[^\w\- ]", "", title.lower(), flags=re.UNICODE)
    return re.sub(r"\s", "-", text.strip()) or "section"


def split_sections(text: str) -> List[DocSection]:
    """A document cut at its headings; fenced code never holds a heading.

    Text before the first heading is a section with an empty title when it
    holds anything. Every heading starts a section that runs to the next
    heading of any level, so a name belongs to the nearest heading above it.
    """

    lines = text.replace("\r\n", "\n").split("\n")
    kinds = _classify(lines)
    starts: List[tuple[int, int, str]] = []  # (0-based line, level, title)
    for index, line in enumerate(lines):
        if kinds[index].kind != "text":
            continue
        atx = _ATX.match(line)
        if atx:
            starts.append((index, len(atx.group(1)), _heading_text(atx.group(2))))
            continue
        setext = _SETEXT.match(line)
        if (
            setext
            and index > 0
            and kinds[index - 1].kind == "text"
            and lines[index - 1].strip()
            and not _ATX.match(lines[index - 1])
            and not _LIST_OR_QUOTE.match(lines[index - 1])
            and not _SETEXT.match(lines[index - 1])
            and (not starts or starts[-1][0] != index - 1)
        ):
            level = 1 if setext.group(1).startswith("=") else 2
            starts.append((index - 1, level, _heading_text(lines[index - 1])))
    total = len(lines)
    while total > 1 and not lines[total - 1].strip():
        total -= 1
    sections: List[DocSection] = []
    used: Dict[str, int] = {}

    def add(first: int, last: int, level: int, title: str) -> None:
        base = _slug(title) if title else "top"
        count = used.get(base, 0)
        used[base] = count + 1
        sections.append(
            DocSection(
                id=base if count == 0 else f"{base}-{count}",
                title=title,
                level=level,
                start_line=first + 1,
                end_line=max(first + 1, last + 1),
            )
        )

    first_heading = starts[0][0] if starts else total
    if any(
        lines[index].strip() and kinds[index].kind != "meta"
        for index in range(first_heading)
    ):
        add(0, first_heading - 1, 0, "")
    for position, (index, level, title) in enumerate(starts):
        following = starts[position + 1][0] if position + 1 < len(starts) else total
        add(index, following - 1, level, title)
    return sections


# --------------------------------------------------------------- mentions ---


@dataclass(frozen=True)
class _Mention:
    kind: str  # path | name | dotted | link | command | program
    text: str
    line: int  # 0-based line of the document
    strict: bool = False  # an import or run: a missing member is certain


def _strip_token(token: str) -> str:
    return token.strip().strip("'\"").rstrip(".,;:)]").lstrip("([")


def _span_mentions(span: str, line: int, command: Any) -> List[_Mention]:
    """What one inline code span names."""

    token = span.strip()
    if token.startswith("$ "):
        token = token[2:].strip()
    if not token or len(token) > 200:
        return []
    if command is not None:
        found = command.match(" " + token)
        if found:
            return [_Mention("command", token, line)]
    run = RUN_COMMAND_RE.search(token)
    if run:
        if run.group("module"):
            return [_Mention("dotted", run.group("module"), line, strict=True)]
        return [_Mention("path", run.group("path"), line)]
    if " " in token:
        return [
            _Mention("path", match.group(0), line)
            for match in SOURCE_PATH_RE.finditer(token)
        ]
    if _PATH_MEMBER.match(token.rstrip("()")):
        return [_Mention("path", token.rstrip("()"), line)]
    bare = re.sub(r"\(.*\)$", "", token)
    if "/" in bare or PurePosixPath(bare).suffix.lower() in KNOWN_EXTENSIONS:
        return [_Mention("path", bare, line)]
    if _QUALIFIED.match(bare):
        return [_Mention("dotted", bare, line)]
    if _IDENTIFIER.match(bare) and len(bare) >= 3:
        return [_Mention("name", bare, line)]
    return []


def _fence_mentions(
    body_lines: Sequence[tuple[int, str]], language: str, command: Any
) -> List[_Mention]:
    """What one fenced block names: imports, calls, classes, paths, commands."""

    found: List[_Mention] = []
    code = is_code_fence(language)
    imported: set[str] = set()
    for index, line in body_lines:
        stripped = re.sub(r"^\s*(?:\$|>>>|\.\.\.|>)\s+", "", line)
        if command is not None:
            for match in command.finditer(stripped):
                start = match.start(0) + (
                    1 if stripped[match.start(0)] in " /$>" else 0
                )
                found.append(_Mention("command", stripped[start : match.end(0)], index))
        for run in RUN_COMMAND_RE.finditer(stripped):
            if run.group("module"):
                found.append(_Mention("dotted", run.group("module"), index, True))
        for match in SOURCE_PATH_RE.finditer(stripped):
            found.append(_Mention("path", match.group(0), index))
        if not code:
            continue
        if language in _PYTHON_FENCES:
            from_import = _FROM_IMPORT.match(stripped)
            if from_import and not from_import.group(1).startswith("."):
                module = from_import.group(1)
                for part in from_import.group(2).split(","):
                    name = part.strip().split(" as ")[0].strip()
                    if _IDENTIFIER.match(name):
                        found.append(
                            _Mention("dotted", f"{module}.{name}", index, True)
                        )
                        imported.add(name)
                continue
            plain_import = _IMPORT.match(stripped)
            if plain_import:
                for module in plain_import.group(1).split(","):
                    module = module.strip()
                    imported.add(module.split(".")[0])
                    found.append(_Mention("dotted", module, index, True))
                continue
        for match in _DOTTED_CALL.finditer(stripped):
            head = match.group(1).split(".")[0]
            found.append(_Mention("dotted", match.group(1), index, head in imported))
        for owner, name, _offset in code_calls(stripped):
            if owner:
                strict = owner in imported
                found.append(_Mention("dotted", f"{owner}.{name}", index, strict))
            else:
                found.append(_Mention("name", name, index))
        for match in _CLASS_LIKE.finditer(stripped):
            found.append(_Mention("name", match.group(1), index))
    return found


def _mentions(lines: Sequence[str], kinds: Sequence[_Line], command: Any):
    """Every mention of a document, by 0-based line."""

    found: List[_Mention] = []
    block: List[tuple[int, str]] = []
    language = ""
    for index, line in enumerate(lines):
        kind = kinds[index]
        if kind.kind == "fence":
            block.append((index, line))
            language = kind.language
            continue
        if block:
            found.extend(_fence_mentions(block, language, command))
            block = []
        if kind.kind != "text":
            continue
        rest = line
        reference = _REFERENCE_LINK.match(line)
        if reference:
            found.append(_Mention("link", reference.group(1), index))
            continue
        for match in _MD_LINK.finditer(line):
            if not match.group(1):
                found.append(_Mention("link", match.group(3), index))
        rest = _MD_LINK.sub(" ", rest)
        for match in _CODE_SPAN.finditer(rest):
            found.extend(_span_mentions(match.group(2), index, command))
        prose = _CODE_SPAN.sub(" ", rest)
        for match in SOURCE_PATH_RE.finditer(prose):
            if "/" in match.group(0):
                found.append(_Mention("path", match.group(0), index))
    if block:
        found.extend(_fence_mentions(block, language, command))
    return found


# ---------------------------------------------------------------- resolve ---


class _Files:
    """The repository's file list, with the directories it implies."""

    def __init__(self, files: Iterable[str]) -> None:
        normalized = set()
        for file in files:
            if not isinstance(file, str) or not file:
                continue
            path = file.replace("\\", "/")
            while path.startswith("./"):
                path = path[2:]
            if path and not path.startswith("/"):
                normalized.add(path)
        self.files = frozenset(normalized)
        # The top folder holds files too: a link to a missing top-level file
        # is as broken as one into a subfolder.
        dirs: set[str] = {"."} if self.files else set()
        by_name: Dict[str, List[str]] = {}
        for path in self.files:
            parts = path.split("/")
            for depth in range(1, len(parts)):
                dirs.add("/".join(parts[:depth]))
            by_name.setdefault(parts[-1], []).append(path)
        self.dirs = frozenset(dirs)
        self._by_name = by_name

    def suffix_matches(self, path: str) -> List[str]:
        name = path.rsplit("/", 1)[-1]
        return sorted(
            file
            for file in self._by_name.get(name, ())
            if file == path or file.endswith("/" + path)
        )


def _join(base_dir: str, target: str) -> Optional[str]:
    parts: List[str] = []
    for part in (PurePosixPath(base_dir) / target).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in (".", "", "/"):
            parts.append(part)
    return "/".join(parts) or None


def _segments(path: str) -> List[str]:
    return [part for part in path.lower().split("/") if part not in ("", ".", "..")]


def _placeholder(token: str) -> bool:
    if any(char in _PLACEHOLDER_CHARS for char in token):
        return True
    segments = _segments(token)
    if "path" in segments and "to" in segments:
        return True
    directories = segments[:-1]
    return any(
        part in _PLACEHOLDER_SEGMENTS
        or part.startswith(("your_", "your-", "my_", "my-"))
        or part in _GENERATED_SEGMENTS
        for part in directories
    ) or any(part in _GENERATED_SEGMENTS for part in segments[:1])


def _section_of(sections: Sequence[DocSection], line: int) -> Optional[int]:
    """Index of the section holding a 1-based line."""

    for position, section in enumerate(sections):
        if section.start_line <= line <= section.end_line:
            return position
    return None


#: Folders whose modules are samples, not what a doc's dotted name means.
_PERIPHERAL_DIRS = frozenset(
    {
        "test",
        "tests",
        "testing",
        "example",
        "examples",
        "docs",
        "doc",
        "samples",
        "fixtures",
        "benchmarks",
    }
)


#: Folders whose documents describe code to be written, not code that is.
DESIGN_DIRS = frozenset({"design", "designs", "spec", "specs", "rfc", "rfcs"})


def is_design_doc(path: str) -> bool:
    """True for a design document: one under a ``design/`` (or ``specs/``,
    ``rfcs/``) folder, or a ``DESIGN`` file. What it names may not exist yet,
    so a missing file or name there is planned work, not breakage."""

    pure = PurePosixPath(path)
    if pure.suffix.lower() not in (".md", ".markdown", ".mdx", ".rst"):
        return False
    if any(part.lower() in DESIGN_DIRS for part in pure.parts[:-1]):
        return True
    return pure.stem.upper() == "DESIGN"


class DocGrounder:
    """Ground documents of one repository generation; results are cached.

    ``files`` is the repository's file list (repository-relative POSIX
    paths). ``symbols`` answers ``definitions(name)`` from the Wiki's symbol
    index, and may be absent. ``read_file`` returns a repository file's text
    or None; ``file_exists`` checks the working tree, so a file the list does
    not hold yet is not reported missing. ``programs`` maps the commands the
    repository installs to the file each runs. ``nav_paths`` are documents a
    site generator lists, which may be generated rather than checked in, and
    ``generated_docs`` names a docs directory whose pages a plugin writes.
    """

    def __init__(
        self,
        files: Iterable[str],
        *,
        symbols: Optional[SymbolLookup] = None,
        read_file: Optional[Callable[[str], Optional[str]]] = None,
        file_exists: Optional[Callable[[str], bool]] = None,
        programs: Optional[Mapping[str, str]] = None,
        nav_paths: Iterable[str] = (),
        generated_docs: Optional[str] = None,
        repo_dir: Optional[str] = None,
    ) -> None:
        self._files = _Files(files)
        self._symbols = symbols
        self._read = read_file
        self._exists = file_exists
        self._programs = {
            str(name): str(path).replace("\\", "/")
            for name, path in (programs or {}).items()
            if name and path
        }
        self._command = command_regex(self._programs)
        self._program_word = (
            re.compile(
                r"^(?:"
                + "|".join(re.escape(n) for n in sorted(self._programs))
                + r")\b"
            )
            if self._programs
            else None
        )
        self._nav = frozenset(nav_paths)
        self._generated_docs = (generated_docs or "").strip("/") or None
        self._repo_dir = (repo_dir or "").replace("\\", "/").rstrip("/")
        self._texts: "OrderedDict[str, Optional[str]]" = OrderedDict()
        #: Where a file's text defines a name, with the text it was found in.
        self._defined: "OrderedDict[Tuple[str, str], Tuple[str, Any]]" = OrderedDict()
        self._results: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()
        self._lock = threading.Lock()

    # -- reading -----------------------------------------------------------

    def _text(self, path: str) -> Optional[str]:
        with self._lock:
            if path in self._texts:
                self._texts.move_to_end(path)
                return self._texts[path]
        text = None
        if self._read is not None:
            try:
                text = self._read(path)
            except Exception:  # noqa: BLE001 - an unreadable file stays unknown
                text = None
            if text is not None and len(text) > _MAX_TEXT_BYTES:
                text = text[:_MAX_TEXT_BYTES]
        with self._lock:
            self._texts[path] = text
            while len(self._texts) > _TEXT_CACHE:
                self._texts.popitem(last=False)
        return text

    def _line_count(self, path: str) -> Optional[int]:
        text = self._text(path)
        if text is None:
            return None
        return max(1, text.count("\n") + (0 if text.endswith("\n") else 1))

    def _on_disk(self, path: str) -> bool:
        if self._exists is None:
            return False
        try:
            return bool(self._exists(path))
        except Exception:  # noqa: BLE001 - an unreadable path is not proof
            return False

    def _known(self, path: str) -> bool:
        return path in self._files.files or self._on_disk(path)

    def _relative(self, file: str) -> str:
        path = file.replace("\\", "/")
        if path in self._files.files:
            return path
        if self._repo_dir and path.startswith(self._repo_dir + "/"):
            return path[len(self._repo_dir) + 1 :]
        matches = self._files.suffix_matches(path.lstrip("/"))
        return matches[0] if len(matches) == 1 else path

    # -- links ---------------------------------------------------------------

    def _file_link(
        self,
        text: str,
        file: str,
        start: Optional[int] = None,
        end: Optional[int] = None,
    ) -> Dict[str, Any]:
        if start is None:
            count = self._line_count(file)
            start, end = (1, count) if count else (None, None)
        return {
            "kind": "file",
            "text": text,
            "file": file,
            "start_line": start,
            "end_line": end if end is not None else start,
        }

    def _symbol_link(self, text: str, definition: Mapping[str, Any]) -> Dict[str, Any]:
        file = self._relative(str(definition["file"]))
        start = definition.get("line")
        end = definition.get("end_line") or start
        return {
            "kind": "symbol",
            "text": text,
            "file": file,
            "start_line": start,
            "end_line": end,
            "symbol": str(definition.get("name") or text),
        }

    def _definitions(self, name: str, file: Optional[str] = None) -> List[Dict]:
        if self._symbols is None:
            return []
        try:
            found = list(self._symbols.definitions(name))
            if "::" in name:
                found += list(self._symbols.definitions(name.replace("::", ".")))
        except Exception:  # noqa: BLE001 - names stay unresolved
            return []
        if file is not None:
            found = [
                item for item in found if self._relative(str(item["file"])) == file
            ]
        return found

    def _unique_definition(self, name: str) -> Optional[Dict[str, Any]]:
        found = self._definitions(name)
        own = [item for item in found if not item.get("peripheral")] or found
        places = {(self._relative(str(item["file"])), item.get("line")) for item in own}
        if len(places) == 1:
            return own[0]
        files = {place[0] for place in places}
        if len(files) == 1 and own:
            return min(own, key=lambda item: item.get("line") or 0)
        return None

    def _defined_in(self, file: str, member: str) -> Optional[Dict[str, Any]]:
        """Where *file* defines *member*: the index first, then its text."""

        found = self._definitions(member, file)
        if found:
            return min(found, key=lambda item: item.get("line") or 0)
        text = self._text(file)
        if text is None or member not in text:
            return None
        # A project's documents name the same few commands over and over.
        with self._lock:
            kept = self._defined.get((file, member))
        if kept is not None and kept[0] is text:
            return kept[1] and dict(kept[1])
        found_here = self._defined_in_text(file, member, text)
        with self._lock:
            self._defined[(file, member)] = (text, found_here)
            while len(self._defined) > _TEXT_CACHE:
                self._defined.popitem(last=False)
        return found_here and dict(found_here)

    @staticmethod
    def _defined_in_text(file: str, member: str, text: str) -> Optional[Dict[str, Any]]:
        pattern = re.compile(
            r"^[ \t]*(?:async\s+def|def|class|fn|func|function|const|let|var|"
            r"type|struct|enum|trait|interface|pub\s+fn)\s+"
            + re.escape(member)
            + r"\b|^[ \t]*"
            + re.escape(member)
            + r"\s*[:=]",
            re.MULTILINE,
        )
        match = pattern.search(text)
        if match is None:
            return None
        line = text.count("\n", 0, match.start()) + 1
        return {"name": member, "file": file, "line": line, "end_line": line}

    def _module_file(self, parts: Sequence[str]) -> Optional[str]:
        stem = "/".join(parts)
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            for prefix in ("", "src/", "lib/", "python/"):
                if f"{prefix}{candidate}" in self._files.files:
                    return f"{prefix}{candidate}"
        # Elsewhere only where Python could import it under this name: the
        # directory above the module's first part must not be a package
        # itself, or ``sglang`` would resolve to ``pkg/server/sglang.py``.
        importable = []
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            for match in self._files.suffix_matches(candidate):
                base = match[: -len(candidate)].rstrip("/")
                # Tests, examples and docs hold sample modules with generic
                # names (``hello``, ``app``); a doc's ``hello.create_app`` is
                # the reader's own module, not Flask's test fixture.
                if _PERIPHERAL_DIRS.intersection(base.split("/")):
                    continue
                package = f"{base}/__init__.py" if base else "__init__.py"
                if package not in self._files.files:
                    importable.append(match)
        return importable[0] if len(importable) == 1 else None

    # -- one mention ---------------------------------------------------------

    def _path(self, mention: _Mention, doc_path: str):
        token = _strip_token(mention.text)
        if not token or "://" in token or token.startswith(("/", "~")):
            return None, None
        member = None
        match = _PATH_MEMBER.match(token)
        if match and PurePosixPath(match.group("path")).suffix.lower() in (
            KNOWN_EXTENSIONS
        ):
            token, member = match.group("path"), match.group("member")
        start = end = None
        lines = _LINE_SUFFIX.search(token)
        if lines and PurePosixPath(token[: lines.start()]).suffix:
            start = int(lines.group(1))
            end = int(lines.group(2) or lines.group(1))
            token = token[: lines.start()]
        doc_dir = str(PurePosixPath(doc_path).parent)
        doc_dir = "" if doc_dir == "." else doc_dir
        relative = token.startswith(("./", "../"))
        candidates = [_join(doc_dir, token)]
        if not token.startswith("../"):
            candidates.insert(0 if not relative else 1, _join("", token))
        candidates = [c for c in dict.fromkeys(candidates) if c]
        file = next((c for c in candidates if self._known(c)), None)
        if file is None and not relative:
            matches = self._files.suffix_matches(token.lstrip("./"))
            if len(matches) == 1:
                file = matches[0]
            elif matches:
                return None, None  # exists, but where is ambiguous
        if file is not None:
            if member:
                return self._member_of_file(mention, file, member)
            return self._file_link(mention.text, file, start, end), None
        suffix = PurePosixPath(token).suffix.lower()
        if (
            "/" not in token.strip("./")
            or suffix not in KNOWN_EXTENSIONS
            or _placeholder(token)
        ):
            return None, None
        parents = {str(PurePosixPath(c).parent) for c in candidates}
        if not is_design_doc(doc_path) and not any(
            parent in self._files.dirs for parent in parents
        ):
            return None, None
        shown = candidates[0]
        return None, {
            "kind": "path",
            "text": mention.text,
            "file": shown,
            "reason": f"no file {shown} in the repository",
        }

    def _member_of_file(self, mention: _Mention, file: str, member: str):
        parts = [part for part in re.split(r"\.|::", member) if part]
        text = self._text(file)
        if not parts or text is None:
            return self._file_link(mention.text, file), None
        missing = [
            part for part in parts if not re.search(rf"\b{re.escape(part)}\b", text)
        ]
        if missing:
            return None, {
                "kind": "member",
                "text": mention.text,
                "file": file,
                "reason": f"{file} has no {missing[0]}",
            }
        found = self._defined_in(file, parts[-1])
        if found is not None:
            return self._symbol_link(mention.text, found), None
        return self._file_link(mention.text, file), None

    def _dotted(self, mention: _Mention):
        name = mention.text.rstrip("()")
        if "::" in name:
            found = self._unique_definition(name)
            return (
                (self._symbol_link(mention.text, found), None)
                if found
                else (
                    None,
                    None,
                )
            )
        parts = name.split(".")
        if PurePosixPath(name).suffix.lower() in KNOWN_EXTENSIONS | {
            ".json",
            ".toml",
            ".yaml",
            ".yml",
            ".txt",
            ".cfg",
            ".ini",
        }:
            matches = self._files.suffix_matches(name)
            if len(matches) == 1:
                return self._file_link(mention.text, matches[0]), None
            return None, None
        module = None
        depth = 0
        for depth in range(len(parts), 0, -1):
            module = self._module_file(parts[:depth])
            if module:
                break
        if module is None:
            found = self._unique_definition(name)
            return (
                (self._symbol_link(mention.text, found), None)
                if found
                else (
                    None,
                    None,
                )
            )
        if depth == len(parts):
            return self._file_link(mention.text, module), None
        member = parts[depth]
        package_dir = str(PurePosixPath(module).parent)
        if module.endswith("__init__.py") and f"{package_dir}/{member}" in (
            self._files.dirs
        ):
            return None, None  # a namespace sub-package
        text = self._text(module)
        if text is None:
            return None, None
        if re.search(rf"\b{re.escape(member)}\b", text):
            found = self._defined_in(module, member)
            if found is None:
                found = self._unique_definition(".".join(parts[depth:])) or (
                    self._unique_definition(member)
                )
            if found is not None:
                return self._symbol_link(mention.text, found), None
            return self._file_link(mention.text, module), None
        # The module never says the name. Certain only for an import or a run,
        # or a name qualified by two or more module parts; a single word before
        # the dot may be a variable that shares a package's name.
        certain = mention.strict or depth >= 2
        dynamic = "import *" in text or re.search(r"\bdef __getattr__\b", text)
        if not certain or dynamic or not _IDENTIFIER.match(member):
            return None, None
        return None, {
            "kind": "member",
            "text": mention.text,
            "reason": f"{module} defines no {member}",
        }

    def _name(self, mention: _Mention):
        found = self._unique_definition(mention.text)
        if found is None:
            return None, None
        return self._symbol_link(mention.text, found), None

    def _command_link(self, mention: _Mention):
        text = " ".join(mention.text.split())
        word = self._program_word.search(text) if self._program_word else None
        if word is None:
            words = text.split()
            program = next((w for w in words if w in self._programs), None)
        else:
            program = word.group(0)
        if program is None:
            return None, None
        file = self._programs[program]
        rest = text.split(program, 1)[1].split()
        sub = rest[0] if rest and re.match(r"^[a-z][a-z0-9_-]+$", rest[0]) else ""
        shown = f"{program} {sub}".strip()
        if sub:
            for name in (sub.replace("-", "_"), f"cmd_{sub.replace('-', '_')}"):
                found = self._defined_in(file, name)
                if found is not None:
                    link = self._symbol_link(shown, found)
                    link["kind"] = "command"
                    return link, None
        link = self._file_link(shown, file)
        link["kind"] = "command"
        return link, None

    def _link(self, mention: _Mention, doc_path: str, source: str):
        target = mention.text.strip()
        blob = _GITHUB_BLOB.match(target)
        if blob:
            path = unquote(target[blob.end() :].split("#", 1)[0].split("?", 1)[0])
            if path in self._files.files:
                return self._file_link(target, path), None
            return None, None
        if (
            not target
            or target.startswith(("#", "/"))
            or _SCHEME.match(target)
            or source != "repository"
        ):
            return None, None
        clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
        lines = re.search(r"#L(\d+)(?:-L(\d+))?$", target)
        doc_dir = str(PurePosixPath(doc_path).parent)
        resolved = _join("" if doc_dir == "." else doc_dir, clean)
        if resolved is None:
            return None, None
        if self._known(resolved):
            if PurePosixPath(resolved).suffix.lower() in _DOC_EXTENSIONS:
                return None, None  # another document: a page link already
            start = int(lines.group(1)) if lines else None
            end = int(lines.group(2) or lines.group(1)) if lines else None
            return self._file_link(clean, resolved, start, end), None
        if resolved in self._files.dirs or clean.endswith("/"):
            return None, None
        suffix = PurePosixPath(resolved).suffix
        parent = str(PurePosixPath(resolved).parent)
        if (
            not suffix
            or _placeholder(clean)
            or parent not in self._files.dirs
            or resolved in self._nav
            or (
                self._generated_docs is not None
                and resolved.startswith(self._generated_docs + "/")
            )
        ):
            return None, None
        return None, {
            "kind": "link",
            "text": target,
            "reason": f"the link points at {resolved}, which does not exist",
        }

    def _resolve(self, mention: _Mention, doc_path: str, source: str):
        if mention.kind == "path":
            return self._path(mention, doc_path)
        if mention.kind == "link":
            return self._link(mention, doc_path, source)
        if mention.kind == "dotted":
            return self._dotted(mention)
        if mention.kind == "command":
            return self._command_link(mention)
        return self._name(mention)

    # -- one document --------------------------------------------------------

    def ground(
        self,
        path: str,
        text: str,
        *,
        doc_id: str = "",
        source: str = "repository",
    ) -> Dict[str, Any]:
        """Sections of one document, each with the code it links to and breakage.

        Lines are 1-based. A link's ``start_line``/``end_line`` are lines of
        the linked file; ``doc_line`` is where the document names it. Each
        breakage carries an ``anchor`` a change annotation can sit on.
        """

        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]
        key = (path, digest, source, doc_id)
        with self._lock:
            cached = self._results.get(key)
            if cached is not None:
                self._results.move_to_end(key)
                return cached
        # reStructuredText and MDX convert line for line, so lines still
        # point into the file as checked in.
        result = self._ground(
            path, to_markdown(text, path), doc_id=doc_id, source=source
        )
        result["hash"] = digest
        with self._lock:
            self._results[key] = result
            while len(self._results) > 512:
                self._results.popitem(last=False)
        return result

    def _ground(
        self, path: str, text: str, *, doc_id: str, source: str
    ) -> Dict[str, Any]:
        lines = text.replace("\r\n", "\n").split("\n")
        kinds = _classify(lines)
        sections = split_sections(text)
        links: List[List[Dict[str, Any]]] = [[] for _ in sections]
        broken: List[List[Dict[str, Any]]] = [[] for _ in sections]
        # A design names code before it exists: what it names and the
        # repository lacks is work to do, offered as "build this".
        planned: List[List[Dict[str, Any]]] = [[] for _ in sections]
        design = is_design_doc(path)
        seen_links: List[set] = [set() for _ in sections]
        seen_broken: set = set()
        total_links = total_broken = 0
        for mention in _mentions(lines, kinds, self._command):
            position = _section_of(sections, mention.line + 1)
            if position is None:
                continue
            try:
                link, problem = self._resolve(mention, path, source)
            except Exception:  # noqa: BLE001 - one odd name must not lose the rest
                continue
            if link is not None and link.get("file"):
                identity = (
                    link["kind"],
                    link["file"],
                    link.get("start_line"),
                    link.get("symbol") or "",
                )
                if (
                    identity in seen_links[position]
                    or len(links[position]) >= MAX_LINKS_PER_SECTION
                    or total_links >= MAX_LINKS_PER_DOC
                ):
                    continue
                seen_links[position].add(identity)
                links[position].append({**link, "doc_line": mention.line + 1})
                total_links += 1
            elif problem is not None:
                identity = (problem["kind"], problem["text"], mention.line)
                if identity in seen_broken or total_broken >= MAX_BROKEN_PER_DOC:
                    continue
                seen_broken.add(identity)
                section = sections[position]
                quote = lines[mention.line].strip()[:300]
                to_build = design and problem["kind"] in ("path", "member")
                if to_build:
                    problem = {**problem, "reason": "not built yet"}
                (planned if to_build else broken)[position].append(
                    {
                        **problem,
                        "doc_line": mention.line + 1,
                        "section": section.title,
                        # Text for a change request on the anchor below.
                        "request": (
                            f"Build `{problem['text']}` as the "
                            f"{section.title or 'opening'} section of this "
                            "design describes."
                            if to_build
                            else f"Fix the reference to `{problem['text']}` in "
                            f"this section: {problem['reason']}."
                        ),
                        "anchor": {
                            **({"page": doc_id} if doc_id else {}),
                            **({"section": section.title} if section.title else {}),
                            "quote": quote,
                            # Only a checked-in file can hold a line anchor.
                            **(
                                {
                                    "path": path,
                                    "start_line": mention.line + 1,
                                    "end_line": mention.line + 1,
                                }
                                if source == "repository"
                                else {}
                            ),
                        },
                    }
                )
                total_broken += 1
        return {
            "path": path,
            "source": source,
            "sections": [
                {
                    "id": section.id,
                    "title": section.title,
                    "level": section.level,
                    "start_line": section.start_line,
                    "end_line": section.end_line,
                    "links": links[position],
                    "broken": broken[position],
                    "planned": planned[position],
                }
                for position, section in enumerate(sections)
            ],
            "design": design,
            "link_count": total_links,
            "broken_count": sum(len(items) for items in broken),
            "planned_count": sum(len(items) for items in planned),
        }


def doc_link_citations(grounding: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """A grounded document's links as page citations, once each, in order."""

    citations: List[Dict[str, Any]] = []
    seen = set()
    for section in grounding.get("sections") or ():
        for link in section.get("links") or ():
            identity = (link.get("file"), link.get("start_line"), link.get("end_line"))
            if not link.get("file") or identity in seen:
                continue
            seen.add(identity)
            citations.append(
                {
                    "file": link["file"],
                    "start_line": link.get("start_line"),
                    "end_line": link.get("end_line"),
                    "node_name": link.get("symbol") or link.get("text") or "",
                    "type": DOC_LINK_TYPE,
                    "score": None,
                    "content": None,
                    "section": section.get("id"),
                    "doc_line": link.get("doc_line"),
                }
            )
    return citations


def doc_health(grounding: Mapping[str, Any]) -> Dict[str, Any]:
    """What a document page reports about its links to code and its breakage."""

    sections = grounding.get("sections") or ()
    return {
        "checked": True,
        "hash": grounding.get("hash"),
        "links": int(grounding.get("link_count") or 0),
        "broken": [item for section in sections for item in section["broken"]],
        "design": bool(grounding.get("design")),
        "planned": [
            item for section in sections for item in section.get("planned") or ()
        ],
        "sections": [
            {
                key: section[key]
                for key in ("id", "title", "level", "start_line", "end_line")
            }
            | {
                "links": len(section["links"]),
                "broken": len(section["broken"]),
                "planned": len(section.get("planned") or ()),
            }
            for section in sections
        ],
    }


#: A grounded document as the Wiki writer receives it: its ref (``id``,
#: ``title``, ``path``, ``source``), its text and its grounding.
GroundedDoc = tuple  # (Dict[str, Any], str, Dict[str, Any])


def ground_repository_docs(
    repo_dir: Path | str,
    *,
    files: Optional[Iterable[str]] = None,
    symbols: Optional[SymbolLookup] = None,
    programs: Optional[Mapping[str, str]] = None,
) -> List[GroundedDoc]:
    """Every document of a checkout, grounded; for callers without a web app.

    The Wiki app grounds documents with its per-generation grounder instead;
    this builds a grounder from the checkout's own files.
    """

    from .repo_docs import find_docs, mkdocs_site

    root = Path(repo_dir)
    nav, generated = mkdocs_site(root)
    grounder = DocGrounder(
        list(files) if files is not None else walk_files(root),
        symbols=symbols,
        read_file=read_repository_file(root),
        file_exists=repository_file_exists(root),
        programs=programs,
        nav_paths=nav,
        generated_docs=generated,
        repo_dir=str(root),
    )
    read = read_repository_file(root)
    found: List[GroundedDoc] = []
    for doc in find_docs(root):
        text = read(doc.path)
        if text is None:
            continue
        found.append(
            (doc.to_json(), text, grounder.ground(doc.path, text, doc_id=doc.id))
        )
    return found


def doc_outline_context(
    docs: Sequence[GroundedDoc],
    source_paths: Iterable[str],
    *,
    max_docs: int = 30,
    max_areas: int = 16,
) -> str:
    """The repository's documentation, as the outline planner reads it.

    Each document is listed with the code areas its sections link to, in the
    order the Wiki shows documents; then the areas no document links to,
    largest first. Areas are those of the outline's structure listing.
    Returns "" when the repository has no documents.
    """

    from .outline import repository_area

    if not docs:
        return ""
    sizes: Dict[str, int] = {}
    for path in source_paths:
        if isinstance(path, str) and path:
            area = repository_area(path)
            sizes[area] = sizes.get(area, 0) + 1
    documented: set[str] = set()
    lines = []
    for ref, _text, grounding in docs[:max_docs]:
        reached: Dict[str, int] = {}
        for section in grounding.get("sections") or ():
            for link in section.get("links") or ():
                file = str(link.get("file") or "")
                if file and file != ref.get("path"):
                    area = repository_area(file)
                    reached[area] = reached.get(area, 0) + 1
        documented.update(reached)
        ranked = sorted(reached, key=lambda area: (-reached[area], area))[:4]
        where = ", ".join(ranked) if ranked else "no code links"
        lines.append(
            f"- {ref.get('title') or ref.get('path')} ({ref.get('path')}): {where}"
        )
    undocumented = sorted(
        (area for area in sizes if area not in documented),
        key=lambda area: (-sizes[area], area),
    )[:max_areas]
    lines.append(
        "Areas the documents link to: "
        + (", ".join(sorted(documented)) if documented else "(none)")
    )
    lines.append(
        "Areas no document links to: "
        + (
            ", ".join(f"{area} ({sizes[area]} files)" for area in undocumented)
            if undocumented
            else "(none)"
        )
    )
    return "\n".join(lines)


def walk_files(root: Path | str, *, limit: int = 50_000) -> List[str]:
    """Repository-relative files under *root*, skipping hidden and built trees."""

    base = Path(root)
    found: List[str] = []
    stack = [base]
    while stack and len(found) < limit:
        directory = stack.pop()
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name in _GENERATED_SEGMENTS:
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    stack.append(entry)
                elif entry.is_file():
                    found.append(entry.relative_to(base).as_posix())
            except OSError:
                continue
    return found


def read_repository_file(root: Path | str) -> Callable[[str], Optional[str]]:
    """A reader of repository files that never leaves *root*."""

    base = Path(root).resolve()

    def read(path: str) -> Optional[str]:
        target = (base / path).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return None
        try:
            if not target.is_file() or target.stat().st_size > _MAX_TEXT_BYTES:
                return None
            return target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    return read


def repository_file_exists(root: Path | str) -> Callable[[str], bool]:
    base = Path(root).resolve()

    def exists(path: str) -> bool:
        target = (base / path).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return False
        return target.is_file()

    return exists


__all__ = [
    "DOC_LINK_TYPE",
    "DocGrounder",
    "DocSection",
    "GroundedDoc",
    "KNOWN_EXTENSIONS",
    "SymbolLookup",
    "doc_health",
    "doc_link_citations",
    "doc_outline_context",
    "ground_repository_docs",
    "read_repository_file",
    "repository_file_exists",
    "split_sections",
    "walk_files",
]
