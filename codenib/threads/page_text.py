# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""What people wrote on GitHub, as HTML that is safe inside our own page.

Anyone can write in a thread, so nothing they wrote is passed through. The
Markdown is rendered, HTML in it included, and the result is read again by
:class:`_Rebuild`, which writes a new document from the few elements it knows
and escapes everything else. It closes every element it opened, so one post
can never swallow or restyle the rest of the page, and it loads nothing: an
image becomes a link to it.
"""

from __future__ import annotations

import re
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit

# Kept as they are, without attributes.
_PLAIN = frozenset(
    "p ul ol li blockquote pre code strong b em i del s ins sub sup kbd "
    "table thead tbody tr th td details summary dl dt dd".split()
)
_VOID = frozenset({"br", "hr"})
# A post sits under the page's own headings.
_HEADINGS = {"h1": "h4", "h2": "h5", "h3": "h6", "h4": "h6", "h5": "h6", "h6": "h6"}
# Their text is code for a browser, not words for a person.
_DROPPED = frozenset({"script", "style", "template", "title", "svg", "math"})
# An element that is only kept inside one of these. A stray cell would
# otherwise end the part of the page the post sits in.
_NEEDS = {
    "li": {"ul", "ol"},
    "summary": {"details"},
    "thead": {"table"},
    "tbody": {"table"},
    "tr": {"table"},
    "th": {"tr"},
    "td": {"tr"},
    "dt": {"dl"},
    "dd": {"dl"},
}
_BADGE_HOSTS = frozenset({"img.shields.io", "badgen.net", "badge.fury.io"})
_ALIGN_RE = re.compile(r"text-align:\s*(left|right|center)")
_ALERT_RE = re.compile(r"^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]")
_TASK_RE = re.compile(r"^\[([ xX])\]\s")
_LINKABLE_RE = re.compile(
    r"(?P<url>https?://[^\s<>\"'`]+)"
    r"|(?<![\w/#&.-])(?P<repo>[\w.-]+/[\w.-]+)?#(?P<number>\d{1,7})\b"
)


@lru_cache(maxsize=1)
def _markdown():
    from markdown_it import MarkdownIt

    # A line break in a GitHub comment is a line break on the page.
    parser = MarkdownIt("commonmark", {"html": True, "breaks": True})
    return parser.enable(["table", "strikethrough"])


def safe_href(url: str) -> str | None:
    """The address if a page may link to it: absolute http(s), or mail."""

    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme in ("http", "https") and parts.netloc:
        return url.strip()
    if parts.scheme == "mailto" and parts.path:
        return url.strip()
    return None


def attr(value: str) -> str:
    """An attribute's value, escaped and quoted."""

    return '"' + escape(value) + '"'


def link(url: str, text: str) -> str:
    """A link with the text escaped. The address must be safe already."""

    return f'<a href={attr(url)} rel="nofollow noopener">{escape(text)}</a>'


class _Rebuild(HTMLParser):
    def __init__(self, repo_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self._repo_url = repo_url
        self._out: list[str] = []
        self._open: list[str] = []
        self._dropping = ""
        self._item_start = False

    def html(self, source: str) -> str:
        self.feed(source)
        self.close()
        while self._open:
            self._out.append(f"</{self._open.pop()}>")
        return "".join(self._out).strip()

    def handle_starttag(self, tag: str, attrs) -> None:
        if self._dropping:
            return
        if tag in _DROPPED:
            self._dropping = tag
            return
        values = {name: value or "" for name, value in attrs}
        if tag == "img":
            self._image(values)
            return
        if tag in _VOID:
            self._out.append(f"<{tag}>")
            return
        if tag == "a":
            href = safe_href(values.get("href", ""))
            if href is None or "a" in self._open:
                return
            self._out.append(f'<a href={attr(href)} rel="nofollow noopener">')
            self._open.append("a")
            return
        shown = _HEADINGS.get(tag, tag)
        if shown == tag and tag not in _PLAIN:
            return
        if tag in _NEEDS and not _NEEDS[tag] & set(self._open):
            return
        if tag in ("sub", "sup") and tag in self._open:
            return  # small print inside small print cannot be read
        extra = ""
        if tag == "ol" and re.fullmatch(r"\d{1,9}", values.get("start", "")):
            extra = f" start={attr(values['start'])}"
        elif tag in ("th", "td"):
            align = _ALIGN_RE.search(values.get("style", ""))
            extra = f' style="text-align:{align.group(1)}"' if align else ""
        elif tag == "details" and "open" in values:
            extra = " open"
        self._out.append(f"<{shown}{extra}>")
        self._open.append(shown)
        if tag == "li":
            self._item_start = True
        elif tag != "p":
            self._item_start = False

    def handle_startendtag(self, tag: str, attrs) -> None:
        # <br/> and <img/>; <details/> is a start tag to a browser too.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if self._dropping:
            if tag == self._dropping:
                self._dropping = ""
            return
        shown = _HEADINGS.get(tag, tag)
        if shown not in self._open:
            return
        while True:
            closed = self._open.pop()
            self._out.append(f"</{closed}>")
            if closed == shown:
                return

    def handle_data(self, data: str) -> None:
        if self._dropping or not data:
            return
        if {"a", "code", "pre"} & set(self._open):
            self._out.append(escape(data, quote=False))
            self._item_start = False
            return
        if self._item_start and data.strip():
            task = _TASK_RE.match(data)
            if task:
                done = task.group(1) != " "
                self._out.append("☑ " if done else "☐ ")
                data = data[task.end() :]
            self._item_start = False
        alert = _ALERT_RE.match(data) if "blockquote" in self._open else None
        if alert:
            self._out.append(f"<strong>{alert.group(1).capitalize()}</strong>")
            data = data[alert.end() :]
        self._linked(data)

    def _linked(self, text: str) -> None:
        cursor = 0
        for match in _LINKABLE_RE.finditer(text):
            shown = match.group(0)
            if match.group("url"):
                shown = shown.rstrip(".,;:!?*_~")
                while shown.endswith(")") and shown.count(")") > shown.count("("):
                    shown = shown[:-1]
                target = safe_href(shown)
            else:
                base = self._repo_url
                if match.group("repo"):
                    base = f"{base.rsplit('/', 2)[0]}/{match.group('repo')}"
                target = f"{base}/issues/{match.group('number')}"
            if target is None:
                continue
            self._out.append(escape(text[cursor : match.start()], quote=False))
            self._out.append(link(target, shown))
            cursor = match.start() + len(shown)
        self._out.append(escape(text[cursor:], quote=False))

    def _image(self, values: dict[str, str]) -> None:
        href = safe_href(values.get("src", ""))
        name = " ".join(values.get("alt", "").split())
        self._item_start = False
        if href and (urlsplit(href).hostname or "") in _BADGE_HOSTS:
            # A badge is a word drawn as a picture.
            self._out.append(escape(re.sub(r"(?i)\s*badge$", "", name), quote=False))
        elif href is None or "a" in self._open:
            self._out.append(escape(f"[image: {name or 'untitled'}]", quote=False))
        else:
            self._out.append(link(href, f"Image: {name or 'untitled'}"))


def render(text: str, repo_url: str) -> str:
    """One post's Markdown as safe HTML. ``repo_url`` is what ``#12`` is in."""

    return _Rebuild(repo_url).html(_markdown().render(text or ""))


__all__ = ["attr", "link", "render", "safe_href"]
