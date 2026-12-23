# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""reStructuredText and MDX documents as Markdown, line for line.

The Wiki reads every repository document as Markdown. A ``.rst`` file gets a
basic conversion (headings, code blocks, admonitions, links, roles and
lists) and an ``.mdx`` file loses its imports, exports and JSX. Neither needs
a parser library.

Both conversions keep line *n* of the output on line *n* of the source, so
the line numbers a document's links and sections report point into the file
as it is checked in. Lines that have no Markdown form become empty.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Dict, List, Optional

_FENCE = re.compile(r"^\s*(```|~~~)")
_ADORNMENT = re.compile(r"^([=\-~^\"'`#*+<>:._])\1{2,}\s*$")
_DIRECTIVE = re.compile(r"^(\s*)\.\.\s+([A-Za-z][\w:-]*)::\s*(.*)$")
_COMMENT_OR_TARGET = re.compile(r"^(\s*)\.\.(?:\s|$)")
_CODE_DIRECTIVES = {"code", "code-block", "sourcecode", "testcode", "doctest"}
_API_DIRECTIVES = re.compile(
    r"^(?:auto)?(?:py:)?(?:module|class|function|method|exception|attribute|data)$"
)
_ADMONITIONS = {
    "attention",
    "caution",
    "danger",
    "error",
    "hint",
    "important",
    "note",
    "seealso",
    "tip",
    "todo",
    "warning",
    "deprecated",
    "versionadded",
    "versionchanged",
}
_CODE_ROLES = {
    "attr",
    "class",
    "command",
    "const",
    "data",
    "envvar",
    "exc",
    "file",
    "func",
    "meth",
    "mod",
    "obj",
    "option",
    "program",
    "samp",
    "type",
}
_ROLE = re.compile(r":(?:(?P<domain>[a-z]+):)?(?P<role>[a-z][\w-]*):`(?P<body>[^`]+)`")
_TITLED = re.compile(r"^(?P<title>.*?)\s*<(?P<target>[^<>]+)>$", re.DOTALL)
_RST_LINK = re.compile(r"`(?P<text>[^`<]+?)\s*<(?P<url>[^`>]+)>`__?")
_RST_REF = re.compile(r"`(?P<text>[^`<]+?)`__?(?![\w`])")
_LITERAL = re.compile(r"``(?P<code>[^`]+?)``")


def _role(match: re.Match) -> str:
    role = match.group("role")
    body = match.group("body").strip()
    titled = _TITLED.match(body)
    title = titled.group("title").strip() if titled else ""
    target = titled.group("target").strip() if titled else body
    target = target.lstrip("~!")
    if role == "doc":
        path = target if PurePosixPath(target).suffix else target
        return f"[{title or target}]({path})"
    if role in _CODE_ROLES or match.group("domain"):
        return f"`{target}`"
    return title or target


def _inline(line: str) -> str:
    line = _LITERAL.sub(lambda m: f"`{m.group('code')}`", line)
    line = _ROLE.sub(_role, line)
    line = _RST_LINK.sub(
        lambda m: f"[{m.group('text').strip()}]({m.group('url')})", line
    )
    line = _RST_REF.sub(lambda m: m.group("text"), line)
    return line


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def rst_to_markdown(text: str) -> str:
    """Basic reStructuredText to Markdown, keeping every line where it was."""

    lines = text.replace("\r\n", "\n").split("\n")
    out: List[str] = list(lines)
    levels: Dict[tuple, int] = {}
    index = 0
    total = len(lines)

    def heading_level(char: str, overline: bool) -> int:
        key = (char, overline)
        if key not in levels:
            levels[key] = min(6, len(levels) + 1)
        return levels[key]

    def block_end(start: int, base: int) -> int:
        """First line after an indented block that begins at *start*."""

        end = start
        while end < total and (not lines[end].strip() or _indent(lines[end]) > base):
            end += 1
        return end

    def fence(start: int, end: int, language: str, opener: int) -> None:
        """Turn lines[start:end] into a fenced block opened at *opener*."""

        body = [i for i in range(start, end) if lines[i].strip()]
        if not body:
            out[opener] = ""
            return
        depth = min(_indent(lines[i]) for i in body)
        out[opener] = f"```{language}"
        last = body[-1]
        for i in range(opener + 1, last + 1):
            out[i] = lines[i][depth:] if lines[i].strip() else ""
        close = last + 1
        if close < total and not lines[close].strip():
            out[close] = "```"
        else:
            out[last] = out[last] + "\n```"

    while index < total:
        line = lines[index]
        stripped = line.strip()
        # Headings: optional overline, title, underline.
        if (
            _ADORNMENT.match(stripped or " ")
            and index + 2 < total
            and lines[index + 1].strip()
            and lines[index + 2].strip() == stripped
        ):
            level = heading_level(stripped[0], True)
            out[index] = ""
            out[index + 1] = "#" * level + " " + _inline(lines[index + 1].strip())
            out[index + 2] = ""
            index += 3
            continue
        if (
            stripped
            and index + 1 < total
            and _ADORNMENT.match(lines[index + 1].strip() or " ")
            and len(lines[index + 1].strip()) >= min(len(stripped), 3)
            and _indent(line) == 0
            and not _DIRECTIVE.match(line)
        ):
            level = heading_level(lines[index + 1].strip()[0], False)
            out[index] = "#" * level + " " + _inline(stripped)
            out[index + 1] = ""
            index += 2
            continue
        directive = _DIRECTIVE.match(line)
        if directive:
            base = len(directive.group(1))
            name = directive.group(2).lower()
            argument = directive.group(3).strip()
            end = block_end(index + 1, base)
            if name in _CODE_DIRECTIVES:
                # Options (``:linenos:``) come first; the code follows them.
                start = index + 1
                while start < end and lines[start].strip().startswith(":"):
                    out[start] = ""
                    start += 1
                fence(start, end, argument.split()[0] if argument else "", index)
            elif name in _ADMONITIONS:
                label = name.capitalize()
                out[index] = f"> **{label}**" + (
                    f" {_inline(argument)}" if argument else ""
                )
                for i in range(index + 1, end):
                    body = lines[i].strip()
                    out[i] = f"> {_inline(body)}" if body else ">"
                # A blank line ends the quote.
                while end - 1 > index and not lines[end - 1].strip():
                    out[end - 1] = ""
                    end -= 1
                end = max(end, index + 1)
            elif _API_DIRECTIVES.match(name) and argument:
                out[index] = f"`{argument.split('(')[0].strip()}`"
                for i in range(index + 1, end):
                    out[i] = ""
            else:
                for i in range(index, end):
                    out[i] = ""
            index = max(end, index + 1)
            continue
        comment = _COMMENT_OR_TARGET.match(line)
        if comment:
            end = block_end(index + 1, len(comment.group(1)))
            for i in range(index, end):
                out[i] = ""
            index = max(end, index + 1)
            continue
        if stripped.endswith("::") and not stripped.startswith(".."):
            # A literal block follows a paragraph ending in "::".
            out[index] = _inline(line.rstrip()[:-1].rstrip(":") + ":").rstrip()
            if stripped == "::":
                out[index] = ""
            start = index + 1
            while start < total and not lines[start].strip():
                start += 1
            if start < total and _indent(lines[start]) > _indent(line):
                end = block_end(start, _indent(line))
                opener = index + 1 if index + 1 < start else None
                if opener is not None:
                    fence(start, end, "", opener)
                    index = max(end, index + 1)
                    continue
            index += 1
            continue
        if stripped.startswith(">>>") and (index == 0 or not lines[index - 1].strip()):
            end = index
            while end < total and lines[end].strip():
                end += 1
            if index > 0:
                out[index - 1] = "```python"
                for i in range(index, end):
                    out[i] = lines[i]
                if end < total:
                    out[end] = "```"
                else:
                    out[end - 1] += "\n```"
                index = end + 1
                continue
        listed = re.match(r"^(\s*)#\.\s+", line)
        if listed:
            out[index] = listed.group(1) + "1. " + _inline(line[listed.end() :])
        elif stripped.startswith("| "):
            out[index] = _inline(line.replace("| ", "", 1))
        else:
            out[index] = _inline(line)
        index += 1
    return "\n".join(out)


_JSX_OPEN = re.compile(r"^\s*<([A-Z][\w.]*)\b")
_JSX_COMMENT = re.compile(r"\{/\*.*?\*/\}")
_JSX_EXPRESSION_LINE = re.compile(r"^\s*\{.*\}\s*$")
_ESM = re.compile(r"^(?:import|export)\s")


def mdx_to_markdown(text: str) -> str:
    """MDX without its imports, exports, JSX components and expressions.

    The text inside a component stays; fenced code is never touched.
    """

    lines = text.replace("\r\n", "\n").split("\n")
    out: List[str] = []
    fenced = False
    skipping: Optional[str] = None  # what ends the construct being dropped
    depth = 0
    for line in lines:
        if _FENCE.match(line) and skipping is None:
            fenced = not fenced
            out.append(line)
            continue
        if fenced:
            out.append(line)
            continue
        if skipping == "esm":
            depth += line.count("{") - line.count("}")
            out.append("")
            if depth <= 0 and (
                re.search(r"\bfrom\s+['\"]", line) or line.rstrip().endswith(";")
            ):
                skipping = None
            elif depth <= 0 and not line.strip():
                skipping = None
            continue
        if skipping == "tag":
            out.append("")
            if ">" in line:
                skipping = None
            continue
        if _ESM.match(line):
            depth = line.count("{") - line.count("}")
            out.append("")
            finished = depth <= 0 and (
                re.search(r"\bfrom\s+['\"]", line)
                or line.rstrip().endswith((";", "'", '"'))
                or not line.rstrip().endswith(("{", ",", "(", "="))
            )
            if not finished:
                skipping = "esm"
            continue
        line = _JSX_COMMENT.sub("", line)
        if _JSX_EXPRESSION_LINE.match(line):
            out.append("")
            continue
        opened = _JSX_OPEN.match(line)
        if opened and ">" not in line[opened.end() :]:
            out.append("")
            skipping = "tag"
            continue
        line = re.sub(r"</?[A-Z][\w.]*(?:\s[^<>]*)?/?>", "", line)
        out.append(line if line.strip() else "")
    return "\n".join(out)


_WIKI_LINK = re.compile(r"\[\[(?:(?P<text>[^\]|]*)\|)?(?P<page>[^\]]+)\]\]")


def wiki_links_to_markdown(text: str) -> str:
    """GitHub Wiki links (``[[Page Name]]``, ``[[text|Page]]``) as Markdown."""

    def link(match: re.Match) -> str:
        page = match.group("page").strip()
        shown = (match.group("text") or page).strip()
        return f"[{shown}]({page.replace(' ', '-')})"

    return _WIKI_LINK.sub(link, text)


_FRONT_MATTER_KEY = re.compile(r"^[A-Za-z_][\w .-]*:(\s|$)")


def front_matter_end(lines: List[str]) -> int:
    """How many lines a leading YAML front matter block takes; 0 for none.

    A document may also open with a rule, so the block has to say something."""

    if not lines or lines[0].rstrip() != "---":
        return 0
    for index, line in enumerate(lines[1:], start=1):
        if line.rstrip() in ("---", "..."):
            said = any(_FRONT_MATTER_KEY.match(row) for row in lines[1:index])
            return index + 1 if said else 0
    return 0


def _fence_front_matter(text: str) -> str:
    """Front matter as a YAML code block on the same lines. Read as Markdown,
    its closing ``---`` makes the whole block one large heading."""

    lines = text.replace("\r\n", "\n").split("\n")
    end = front_matter_end(lines)
    if not end:
        return text
    lines[0], lines[end - 1] = "````yaml front-matter", "````"
    return "\n".join(lines)


def to_markdown(text: str, path: str) -> str:
    """A document's text as Markdown, by its file extension."""

    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".rst":
        return rst_to_markdown(text)
    text = _fence_front_matter(text)
    if suffix == ".mdx":
        return mdx_to_markdown(text)
    return text


__all__ = [
    "front_matter_end",
    "mdx_to_markdown",
    "rst_to_markdown",
    "to_markdown",
    "wiki_links_to_markdown",
]
