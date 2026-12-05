# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The repository's symbols, and the ones a piece of text names.

A memory is anchored to code by the files and symbols it mentions. Symbols are
chunk node ids (``path:Qualified.name()``), as in ``codenib work``, plus the
module-level assignments of Python files (``retryx/retry.py:MAX_ATTEMPTS``),
which the chunker leaves out but which decisions are often about.

Text names a symbol when it writes a qualified name (``Retrier.run``), a file
path or dotted module, or a bare name specific enough not to be a word: one
with an underscore, inner capitals or a call's parentheses, or any name in
backticks. A bare name shared by many symbols names none of them.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from ..threads.touched import _chunker, _is_anonymous, language_for_path
from ..work.git import git

MAX_FILES = 4000
_MAX_SOURCE_BYTES = 1_000_000
#: A bare name that more symbols share than this is too common to anchor.
MAX_AMBIGUITY = 4

_TOP_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=\n]+)?=(?!=)", re.M)
_IDENT = re.compile(
    r"`([^`\n]{1,120})`|([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(\(\))?"
)
_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]{1,5})(?![\w/])")
#: A file name anywhere in free text or a shell command, looser than ``_PATH``.
FILE_MENTION = re.compile(r"[\w./-]+\.[A-Za-z0-9]{1,5}\b")
_TEST_PATH = re.compile(r"(^|/)(tests?|spec)(/|_)|_test\.|\.test\.")
_PY_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import[ \t]+(\([^)]*\)|[\w \t,]+)"
    r"|import[ \t]+([\w., \t]+))",
    re.M,
)


@dataclass
class Anchors:
    """Files and symbols a text names."""

    files: set[str] = field(default_factory=set)
    symbols: set[str] = field(default_factory=set)

    def __bool__(self) -> bool:
        return bool(self.files or self.symbols)

    def update(self, other: "Anchors") -> None:
        self.files |= other.files
        self.symbols |= other.symbols

    def to_json(self) -> dict:
        return {"files": sorted(self.files), "symbols": sorted(self.symbols)}

    @classmethod
    def from_json(cls, data: Optional[dict]) -> "Anchors":
        data = data or {}
        return cls(set(data.get("files") or ()), set(data.get("symbols") or ()))


def is_test_path(path: str) -> bool:
    """A test file: under ``tests/`` or ``spec/``, or named ``test_*`` or ``*_test.*``."""

    return bool(_TEST_PATH.search(path))


def bare(node: str) -> str:
    """The bare name of a node.

    ``MAX_ATTEMPTS`` for ``retryx/retry.py:MAX_ATTEMPTS``; ``run`` for
    ``…:Retrier.run()``.
    """

    name = node.rpartition(":")[2]
    if name.endswith("()"):
        name = name[:-2]
    return name.rpartition(".")[2]


def qualified(node: str) -> str:
    """``Retrier.run`` for ``retryx/retry.py:Retrier.run()``."""

    name = node.rpartition(":")[2]
    return name[:-2] if name.endswith("()") else name


def node_file(node: str) -> str:
    """``retryx/retry.py`` for ``retryx/retry.py:Retrier.run()``."""

    return node.rpartition(":")[0]


@lru_cache(maxsize=4096)
def _spans(path: str, digest: str, language: str, source: str):
    del digest  # cache key only
    found: list[tuple[int, int, str]] = []
    try:
        chunks = _chunker(language).chunk_source(
            source, file_path=path, relative_path=path
        )
        found = [
            (chunk.start_line + 1, chunk.end_line + 1, chunk.node_id)
            for chunk in chunks
            if chunk.node_id and not _is_anonymous(chunk.node_id)
        ]
    except Exception:  # noqa: BLE001 - a parser failure leaves the file unanchored
        found = []
    if language == "python":
        covered = [(start, end) for start, end, _ in found]
        lines = source.count("\n") + 1
        for match in _TOP_ASSIGN.finditer(source):
            line = source.count("\n", 0, match.start()) + 1
            if any(start <= line <= end for start, end in covered):
                continue
            end = line
            # a value continued over several lines: up to the next unindented line
            rest = source[match.end() :].split("\n")
            for offset, text in enumerate(rest[1:], start=1):
                if (
                    text
                    and not text[0].isspace()
                    and not text.startswith((")", "]", "}"))
                ):
                    break
                end = line + offset
            end = min(end, lines)
            found.append((line, end, f"{path}:{match.group(1)}"))
    return tuple(found)


def source_spans(path: str, source: str):
    """``(start, end, node)`` symbols of one file's text, 1-based."""

    language = language_for_path(path)
    if language is None or len(source) > _MAX_SOURCE_BYTES:
        return ()
    digest = hashlib.sha1(source.encode("utf-8", "surrogateescape")).hexdigest()
    return _spans(path, digest, language, source)


def innermost(spans, lines: Iterable[int]) -> set[str]:
    """The innermost symbol enclosing each of ``lines``."""

    found: set[str] = set()
    for line in lines:
        best = None
        for start, end, node in spans:
            if start <= line <= end and (best is None or end - start < best[0]):
                best = (end - start, node)
        if best is not None:
            found.add(best[1])
    return found


def _module_names(path: str) -> list[str]:
    """Dotted names a file is imported by: ``retryx.retry``; ``retryx`` for its package."""

    pure = PurePosixPath(path)
    if pure.suffix != ".py":
        return []
    parts = list(pure.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts[start:]) for start in range(len(parts))]


class SymbolTable:
    """Every symbol of a repository's tracked source files."""

    def __init__(self, root: Path, spans: dict[str, tuple]):
        self.root = root
        self.spans = spans
        self.files = set(spans)
        self.by_name: dict[str, set[str]] = {}
        self.by_qual: dict[str, set[str]] = {}
        self.modules: dict[str, set[str]] = {}
        self.by_suffix: dict[str, set[str]] = {}
        for path, file_spans in spans.items():
            for name in _module_names(path):
                self.modules.setdefault(name, set()).add(path)
            parts = PurePosixPath(path).parts
            for start in range(len(parts)):
                self.by_suffix.setdefault("/".join(parts[start:]), set()).add(path)
            for _, _, node in file_spans:
                self.by_name.setdefault(bare(node), set()).add(node)
                qual = qualified(node)
                if "." in qual:
                    self.by_qual.setdefault(qual, set()).add(node)

    @classmethod
    def build(cls, root: Path, files: Optional[list[str]] = None) -> "SymbolTable":
        root = Path(root)
        if files is None:
            listed = git(root, "ls-files", "-z") or ""
            files = [f for f in listed.split("\0") if f]
        spans: dict[str, tuple] = {}
        for path in files[:MAX_FILES]:
            if language_for_path(path) is None:
                continue
            try:
                source = (root / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            spans[path] = source_spans(path, source)
        return cls(root, spans)

    def symbols_of(self, path: str) -> set[str]:
        return {node for _, _, node in self.spans.get(path, ())}

    def file_of(self, raw: str) -> Optional[str]:
        """A tracked file a written path names, by its unique tail."""

        raw = raw.strip().lstrip("./")
        # an absolute path under the checkout, which lstrip left without its "/"
        if raw.startswith(str(self.root).lstrip("/") + "/"):
            raw = raw[len(str(self.root).lstrip("/")) + 1 :]
        if raw in self.files:
            return raw
        hits = self.by_suffix.get(raw)
        if hits and len(hits) == 1:
            return next(iter(hits))
        return None

    def _name(
        self, token: str, *, quoted: bool, call: bool, near: set[str]
    ) -> set[str]:
        if token in self.by_qual:
            return set(self.by_qual[token])
        if "." in token:
            head, _, tail = token.rpartition(".")
            files = self.modules.get(head)
            if files:  # retryx.retry.Retrier, or module.function
                hits = {
                    node
                    for node in self.by_name.get(tail, ())
                    if node.rpartition(":")[0] in files
                }
                if hits:
                    return hits
            last = tail
        else:
            last = token
        candidates = self.by_name.get(last)
        if not candidates:
            return set()
        if near:
            close = {n for n in candidates if node_file(n) in near}
            if close:
                return close
        specific = (
            quoted
            or call
            or "_" in last.strip("_")
            or any(c.isupper() for c in last[1:])
            or (last[:1].isupper() and len(last) > 3)
            or bool(re.search(r"[A-Za-z]\d+[A-Za-z]", last))  # under2camel, b64encode
        )
        if not specific or len(candidates) > MAX_AMBIGUITY:
            return set()
        return set(candidates)

    def find(self, text: str, near: Optional[set[str]] = None) -> Anchors:
        """Files and symbols ``text`` names. ``near``: files already in view."""

        found = Anchors()
        for match in _PATH.finditer(text):
            path = self.file_of(match.group(1))
            if path:
                found.files.add(path)
        for module in re.findall(r"(?:from|import)\s+([\w.]+)", text):
            found.files |= self.modules.get(module, set())
        scope = set(near or ()) | found.files
        for match in _IDENT.finditer(text):
            quoted, token, call = match.group(1), match.group(2), match.group(3)
            if quoted is not None:
                inner = quoted.strip().rstrip("()")
                path = self.file_of(inner)
                if path:
                    found.files.add(path)
                    continue
                if re.fullmatch(r"[A-Za-z_][\w.]*", inner):
                    found.symbols |= self._name(
                        inner, quoted=True, call=False, near=scope
                    )
                continue
            if token:
                found.symbols |= self._name(
                    token, quoted=False, call=bool(call), near=scope
                )
        found.files |= {node_file(node) for node in found.symbols}
        return found

    def imported_by(self, path: str) -> Anchors:
        """What a Python file imports from this repository: files and named symbols."""

        found = Anchors()
        try:
            source = (self.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return found
        if not path.endswith(".py"):
            return self.find(source)
        for match in _PY_IMPORT.finditer(source):
            module, names, plain = match.group(1), match.group(2), match.group(3)
            if module:
                files = set(self.modules.get(module, ()))
                found.files |= files
                for part in (names or "").strip("()").split(","):
                    name = part.split()[0] if part.split() else ""
                    if not name:
                        continue
                    submodule = self.modules.get(f"{module}.{name}")
                    if submodule:
                        found.files |= submodule
                        continue
                    found.symbols |= self._resolve_export(files, name)
            for part in (plain or "").split(","):
                name = part.split()[0] if part.split() else ""
                found.files |= self.modules.get(name, set())  # import a.b as c
        found.files |= {node_file(node) for node in found.symbols}
        return found

    def _resolve_export(self, files: set[str], name: str) -> set[str]:
        """``name`` defined in ``files``, or re-exported from a sibling module."""

        hits = {n for n in self.by_name.get(name, ()) if node_file(n) in files}
        if hits:
            return hits
        packages = {
            str(PurePosixPath(f).parent) for f in files if f.endswith("__init__.py")
        }
        return {
            n
            for n in self.by_name.get(name, ())
            if str(PurePosixPath(node_file(n)).parent) in packages
        }


__all__ = [
    "Anchors",
    "SymbolTable",
    "FILE_MENTION",
    "bare",
    "innermost",
    "is_test_path",
    "node_file",
    "qualified",
    "source_spans",
]
