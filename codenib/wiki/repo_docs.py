# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The repository's own documents as Wiki pages.

A local Wiki shows the README, the files under ``docs/`` (or ``doc/``,
``documentation/``), the well-known guides at the root (``CONTRIBUTING``,
``ARCHITECTURE``, ``DESIGN``) and the READMEs of source packages beside the
pages it builds or writes: they are what the people behind the code wrote for
readers, and they are there from the first second, before any page is
generated. Markdown, MDX and reStructuredText are read. Each document is one
page, read from the checkout, cleaned of what a Wiki page cannot show (raw
HTML), with links between documents turned into page links. Pictures stay:
an image of the repository, written as Markdown or as an HTML ``<img>`` (a
``<picture>``'s dark version too), becomes a ``?img=`` link the window reads
from the checkout.

``AGENTS.md`` and ``CLAUDE.md`` are instructions for coding agents, not pages
for readers: ``find_conventions`` returns them for agent prompts instead.

Page ids are ``doc--<path>``, so they never collide with generated pages.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import quote, urlencode

import yaml

from ..repository_filters import git_own_paths
from .doc_formats import front_matter_end, to_markdown, wiki_links_to_markdown

PREFIX = "doc--"
DOC_DIRS = ("docs", "doc", "documentation")
README_NAMES = (
    "README.md",
    "readme.md",
    "Readme.md",
    "README.markdown",
    "README.mdx",
    "README.rst",
    "readme.rst",
)
DOC_SUFFIXES = (".md", ".markdown", ".mdx", ".rst")
#: Guides a repository keeps at its root (or in ``.github/``), in this order.
WELL_KNOWN = (
    "ARCHITECTURE",
    "DESIGN",
    "CONTRIBUTING",
    "HACKING",
    "DEVELOPMENT",
    "DEVELOPING",
    "INTERNALS",
)
#: Instructions for coding agents: conventions, not pages.
CONVENTION_NAMES = ("AGENTS.md", "CLAUDE.md")
MAX_DOCS = 60
MAX_CONVENTIONS = 20
MAX_BYTES = 300_000
_SKIP_PARTS = {
    "node_modules",
    "vendor",
    "third_party",
    "site",
    "_build",
    "build",
    "dist",
    "generated",
    "_autosummary",
    "_static",
    "_templates",
}
# Folders of documents kept for the record, not about the code as it is now:
# an archive of old experiments, a deprecated design. They never become pages.
_ARCHIVE_PARTS = {
    "archive",
    "archived",
    "archives",
    "attic",
    "deprecated",
    "legacy",
    "obsolete",
    "old",
}
# A dated file name (``results_20260916.md``, ``2026-09-16-notes.md``) is a
# record of one run or meeting: a few may be pages, after every real doc.
_DATED = re.compile(
    r"(?<!\d)(?:19|20)\d\d-?(?:0[1-9]|1[0-2])-?(?:0[1-9]|[12]\d|3[01])(?!\d)"
)
MAX_RECORDS = 8
# Directories whose READMEs describe fixtures or tests, not the code.
_NOT_PACKAGES = {"test", "tests", "testdata", "testing", "fixtures", "__snapshots__"}
_PACKAGE_MARKERS = {
    "__init__.py",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pyproject.toml",
    "setup.py",
}
_SOURCE_SUFFIXES = {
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
    ".metal",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".scala",
    ".swift",
    ".ts",
    ".tsx",
}
_PACKAGE_DEPTH = 4
_MAX_WALKED_DIRS = 5000
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_LINK = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_DARK_SOURCE = re.compile(
    r"<source\b[^>]*prefers-color-scheme:\s*dark[^>]*>", re.IGNORECASE
)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# CommonMark's HTML blocks: a line that opens one of these block tags, or holds
# nothing but one tag after a blank line, starts raw HTML that runs to the next
# blank line. Its indentation is layout, never an indented code block. Not so
# in a <pre>, whose indentation is its text.
_HTML_BLOCK_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|"
    "colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|"
    "form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|"
    "menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|"
    "summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul"
)
_HTML_BLOCK_START = re.compile(
    rf"^ {{0,3}}</?(?:{_HTML_BLOCK_TAGS})(?:\s|/?>|$)", re.IGNORECASE
)
_HTML_TAG_LINE = re.compile(
    r"^ {0,3}</?(?!(?:pre|script|style|textarea)\b)"
    r"[A-Za-z][A-Za-z0-9-]*(?:\s[^>]*)?/?>\s*$",
    re.IGNORECASE,
)
_HTML_HEADING = re.compile(r"^\s*<h([1-6])\b[^>]*>(.*?)</h\1\s*>\s*$", re.IGNORECASE)
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")

#: Pictures a page shows from the repository, by file suffix.
IMAGE_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".avif",
    ".bmp",
    ".ico",
)
_ADMONITION = re.compile(r'^(\s*)(!!!|\?\?\?\+?)\s+(\w+)(?:\s+"([^"]*)")?\s*$')


@dataclass(frozen=True)
class RepoDoc:
    id: str
    title: str
    path: str  # repository-relative, POSIX
    #: Where the document lives: "repository" (the checkout) or
    #: "github_wiki" (the project's GitHub Wiki, see ``github_wiki``).
    source: str = "repository"
    #: The directory ``path`` is relative to when it is not the checkout.
    root: str = ""
    #: The commit of that other source, when it has one.
    revision: str = ""

    def to_json(self) -> Dict[str, str]:
        found = {
            "id": self.id,
            "title": self.title,
            "path": self.path,
            "source": self.source,
        }
        if self.revision:
            found["commit"] = self.revision
        return found


def doc_id(path: str) -> str:
    stem = re.sub(r"\.(md|markdown|mdx|rst)$", "", path, flags=re.IGNORECASE)
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    return PREFIX + (slug or "readme")


def is_doc_id(page_id: str) -> bool:
    return page_id.startswith(PREFIX)


def _visible(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return not any(part.startswith(".") or part in _SKIP_PARTS for part in parts)


def _title(path: Path, text: str, *, root: Optional[Path] = None) -> str:
    lines = text.splitlines()
    text = to_markdown("\n".join(lines[front_matter_end(lines) :]), path.name)
    fenced = False
    for line in text.splitlines()[:80]:
        if _FENCE.match(line):
            fenced = not fenced
            continue
        match = None if fenced else _HEADING.match(line)
        if match:
            title = _TAG.sub("", match.group(1)).strip().strip("*_` ")
            if title:
                return title[:120]
    if path.name.lower().startswith("readme"):
        if root is not None and path.parent != root:
            return f"{path.parent.name} README"
        return "README"
    name = path.stem if path.stem.lower() != "index" else path.parent.name or "Home"
    return re.sub(r"[-_]+", " ", name).strip().capitalize() or path.name


def _mkdocs_nav(root: Path) -> Dict[str, Optional[str]]:
    """Paths in the order ``mkdocs.yml``'s nav lists them, with their labels."""

    config = root / "mkdocs.yml"
    if not config.is_file():
        return {}
    try:
        data = yaml.load(config.read_text(encoding="utf-8"), Loader=_LenientLoader)
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    docs_dir = str(data.get("docs_dir") or "docs").strip("/")
    order: Dict[str, Optional[str]] = {}

    def add(target: str, label: Optional[str]) -> None:
        if target.lower().endswith((".md", ".markdown")) and "://" not in target:
            order.setdefault(f"{docs_dir}/{target.lstrip('./')}", label)

    def walk(node: Any) -> None:
        if isinstance(node, str):
            add(node, None)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str):
                    add(value, str(key))
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data.get("nav"))
    return order


#: mkdocs plugins that write pages at build time, so a link into the docs
#: directory may name a page the checkout does not hold.
_PAGE_WRITING_PLUGINS = {"api-autonav", "gen-files", "literate-nav"}


def mkdocs_site(repo_dir: Path | str) -> tuple[set[str], Optional[str]]:
    """The documents ``mkdocs.yml`` lists, and its docs directory when a plugin
    writes pages into it (else None)."""

    root = Path(repo_dir)
    nav = set(_mkdocs_nav(root))
    try:
        data = yaml.load(
            (root / "mkdocs.yml").read_text(encoding="utf-8"), Loader=_LenientLoader
        )
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return nav, None
    if not isinstance(data, dict):
        return nav, None
    names = set()
    for plugin in data.get("plugins") or []:
        if isinstance(plugin, str):
            names.add(plugin)
        elif isinstance(plugin, dict):
            names.update(str(key) for key in plugin)
    docs_dir = str(data.get("docs_dir") or "docs").strip("/")
    return nav, (docs_dir if names & _PAGE_WRITING_PLUGINS else None)


class _LenientLoader(yaml.SafeLoader):
    """Safe loading that ignores mkdocs' Python tags (``!!python/name:...``)."""


_LenientLoader.add_multi_constructor("", lambda loader, suffix, node: None)


_CONVENTIONS = {name.lower() for name in CONVENTION_NAMES}


def _is_convention(path: Path) -> bool:
    return path.name.lower() in _CONVENTIONS


def _archived(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts[:-1]
    return any(part.lower() in _ARCHIVE_PARTS for part in parts)


def _record(path: Path) -> bool:
    """A dated record of one run or meeting, not a doc about the code."""

    return any(_DATED.search(part) for part in (*path.parent.parts[-3:], path.stem))


def _document_file(path: Path, root: Path) -> bool:
    try:
        return (
            path.is_file()
            and path.suffix.lower() in DOC_SUFFIXES
            and not _is_convention(path)
            and _visible(path, root)
            and not _archived(path, root)
            and path.stat().st_size <= MAX_BYTES
        )
    except OSError:
        return False


def _well_known(root: Path) -> List[Path]:
    """Root guides such as ARCHITECTURE.md, in ``WELL_KNOWN`` order."""

    listings = []
    for directory in (root, root / ".github"):
        try:
            listings.append(
                {entry.name.upper(): entry for entry in directory.iterdir()}
            )
        except OSError:
            continue
    found: List[Path] = []
    for stem in WELL_KNOWN:
        for names in listings:
            entry = next(
                (
                    names[f"{stem}{suffix.upper()}"]
                    for suffix in DOC_SUFFIXES
                    if f"{stem}{suffix.upper()}" in names
                ),
                None,
            )
            if (
                entry is not None
                and entry.is_file()
                and entry.stat().st_size <= MAX_BYTES
            ):
                found.append(entry)
                break
    return found


def _walk_dirs(root: Path, own: Optional[frozenset], *, skip_docs: bool):
    """Directories below *root* a person keeps documents in, depth-bounded:
    of its *own* files where Git told them, else of what is on disk."""

    def kept(name: str, depth: int) -> bool:
        return (
            not name.startswith(".")
            and name not in _SKIP_PARTS
            and not (skip_docs and depth == 0 and name in DOC_DIRS)
        )

    if own is not None:
        folders: Dict[tuple, List[str]] = {}
        for path in own:
            *parents, name = path.split("/")
            if len(parents) <= _PACKAGE_DEPTH and all(
                kept(part, depth) for depth, part in enumerate(parents)
            ):
                folders.setdefault(tuple(parents), []).append(name)
        for parts in sorted(folders):
            yield root.joinpath(*parts), Path(*parts), folders[parts]
        return
    visited = 0
    for current, dirs, files in os.walk(root):
        relative = Path(current).relative_to(root)
        depth = len(relative.parts)
        dirs[:] = sorted(
            d
            for d in dirs
            # A folder with a ``.git`` of its own is another checkout.
            if kept(d, depth) and not os.path.lexists(os.path.join(current, d, ".git"))
        )
        if depth >= _PACKAGE_DEPTH:
            dirs[:] = []
        visited += 1
        if visited > _MAX_WALKED_DIRS:
            return
        yield Path(current), relative, files


def _package_readmes(root: Path, own: Optional[frozenset]) -> List[Path]:
    """READMEs of source packages: a directory with code or a package manifest."""

    found: List[Path] = []
    for current, relative, files in _walk_dirs(root, own, skip_docs=True):
        if not relative.parts or any(
            part.lower() in _NOT_PACKAGES for part in relative.parts
        ):
            continue
        names = set(files)
        is_package = bool(names & _PACKAGE_MARKERS) or any(
            Path(name).suffix.lower() in _SOURCE_SUFFIXES for name in names
        )
        if not is_package:
            continue
        readme = next((name for name in README_NAMES if name in names), None)
        if readme is not None and _document_file(current / readme, root):
            found.append(current / readme)
    return found


def find_docs(repo_dir: Path | str, *, limit: int = MAX_DOCS) -> List[RepoDoc]:
    """The README first, then the docs in nav order, the root guides, the
    other docs by path, and last the source packages' READMEs.

    Only the repository's own files count (see ``git_own_paths``): a worktree,
    a clone or an installed tool kept in an ignored folder is not about it.
    A document kept twice, word for word, is listed where it comes first.
    """

    root = Path(repo_dir)
    own = git_own_paths(root)
    found: List[Path] = []
    readme = next((root / n for n in README_NAMES if (root / n).is_file()), None)
    if readme is not None:
        found.append(readme)
    for name in DOC_DIRS:
        directory = root / name
        if not directory.is_dir():
            continue
        inside = (
            directory.rglob("*")
            if own is None
            else (root / path for path in own if path.startswith(f"{name}/"))
        )
        for path in sorted(inside):
            if _document_file(path, root):
                found.append(path)
    guides = _well_known(root)
    found.extend(path for path in guides if path not in found)
    packages = _package_readmes(root, own)
    found.extend(path for path in packages if path not in found)
    nav = _mkdocs_nav(root)
    order = {path: index for index, path in enumerate(nav)}
    guide_order = {path: index for index, path in enumerate(guides)}
    package_set = set(packages)

    def rank(path: Path) -> tuple:
        rel = path.relative_to(root).as_posix()
        if path == readme:
            return (0, 0, 0, "")
        if rel in order:
            return (1, order[rel], 0, rel)
        if path in guide_order:
            return (2, guide_order[path], 0, rel)
        if path in package_set:
            return (4, 0, 0, rel)
        if _record(path):
            return (5, 0, 0, rel)
        is_index = (
            path.stem.lower() in ("index", "readme") and path.parent.name in DOC_DIRS
        )
        # Shallow docs (docs/launching.md) before deep folders of them; a
        # folder's index or README stands at its folder's depth.
        depth = len(path.relative_to(root).parts)
        if path.stem.lower() in ("index", "readme"):
            depth -= 1
        return (3, 0 if is_index else 1, min(depth, 3), rel)

    docs: List[RepoDoc] = []
    seen = set()
    texts = set()
    records = 0
    for path in sorted(found, key=rank):
        if len(docs) >= limit:
            break
        rel = path.relative_to(root).as_posix()
        if rel not in order and path != readme and _record(path):
            records += 1
            if records > MAX_RECORDS:
                continue
        page_id = doc_id(rel)
        if page_id in seen:
            continue
        seen.add(page_id)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if rel not in order and text.strip() and text in texts:
            continue
        texts.add(text)
        title = nav.get(rel) or _title(path, text, root=root)
        docs.append(RepoDoc(id=page_id, title=title[:120], path=rel))
    return docs


def find_conventions(
    repo_dir: Path | str, *, limit: int = MAX_CONVENTIONS
) -> List[Dict[str, Any]]:
    """``AGENTS.md`` and ``CLAUDE.md`` files: how agents must work here.

    The root ones first (and ``.claude/CLAUDE.md``), then the ones a
    directory keeps for itself, with that directory as their ``scope``.
    """

    root = Path(repo_dir)
    paths: List[Path] = []
    for candidate in (
        *(root / name for name in CONVENTION_NAMES),
        root / ".claude" / "CLAUDE.md",
    ):
        if candidate.is_file():
            paths.append(candidate)
    own = git_own_paths(root)
    for current, relative, files in _walk_dirs(root, own, skip_docs=False):
        if not relative.parts:
            continue
        for name in sorted(files):
            if name.lower() in _CONVENTIONS:
                paths.append(current / name)
    found: List[Dict[str, Any]] = []
    for path in paths[:limit]:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        scope = str(PurePosixPath(rel).parent)
        found.append(
            {
                "path": rel,
                "title": path.name,
                "scope": "" if scope in (".", ".claude") else scope,
                "markdown": raw[:MAX_BYTES].decode("utf-8", errors="replace"),
                "bytes": len(raw),
                "truncated": len(raw) > MAX_BYTES,
            }
        )
    return found


def _resolve(base: str, target: str) -> Optional[str]:
    """A link target relative to ``base``, as a repository path."""

    target = target.split("#", 1)[0].split("?", 1)[0]
    if not target:
        return None
    parts: List[str] = []
    for part in (PurePosixPath(base).parent / target).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in (".", ""):
            parts.append(part)
    return "/".join(parts)


def _attr(tag: str, name: str) -> str:
    found = re.search(
        rf"\b{name}\s*=\s*([\"'])(.*?)\1", tag, flags=re.IGNORECASE | re.DOTALL
    )
    return found.group(2).strip() if found else ""


def _image(
    alt: str, src: str, path: str, *, dark: str = "", width: str = "", height: str = ""
) -> str:
    """A picture as Markdown: remote ones as they are (the window shows only
    their words), a repository file as a ``?img=`` link, else nothing."""

    alt = " ".join(re.sub(r"[\[\]]", " ", alt).split())
    src = src.split()[0] if src.split() else ""
    if _SCHEME.match(src):
        return f"![{alt}]({src})" if src.startswith(("http://", "https://")) else ""
    resolved = _resolve(path, src)
    if not resolved or not resolved.lower().endswith(IMAGE_SUFFIXES):
        return ""
    query = {"img": resolved}
    dark_path = _resolve(path, dark.split()[0]) if dark.split() else None
    if dark_path and dark_path.lower().endswith(IMAGE_SUFFIXES):
        query["dark"] = dark_path
    for key, value in (("w", width), ("h", height)):
        if value.isdigit():
            query[key] = value
    return f"![{alt}](?{urlencode(query, safe='/', quote_via=quote)})"


def _drop_comments(line: str, open_: bool) -> tuple[str, bool]:
    """*line* without its HTML comments, and whether one is still open at its
    end (*open_*: one was open at its start). Inline code keeps its text."""

    kept: List[str] = []
    code = False
    i = 0
    while i < len(line):
        if open_:
            end = line.find("-->", i)
            if end < 0:
                break
            i = end + 3
            open_ = False
            continue
        if line[i] == "`":
            code = not code
        elif not code and line.startswith("<!--", i):
            open_ = True
            i += 4
            continue
        kept.append(line[i])
        i += 1
    return "".join(kept), open_


def clean_markdown(text: str, path: str, docs_by_path: Dict[str, RepoDoc]) -> str:
    """Markdown a Wiki page can show, with document links as page links.

    HTML is reduced to its words and pictures: comments go, an ``<h1>``-``<h6>``
    on a line of its own becomes a heading, and lines of an HTML block lose the
    indentation that would otherwise make them a code block.
    """

    out: List[str] = []
    fenced = False
    in_admonition: Optional[str] = None
    in_comment = False
    in_html = False
    after_blank = True
    # A <picture>'s dark version, for the <img> that follows it.
    dark = ""
    for line in text.replace("\r\n", "\n").splitlines():
        if not fenced and (in_comment or "<!--" in line):
            line, in_comment = _drop_comments(line, in_comment)
            if not line.strip():
                # Only a comment, which ends a paragraph as an HTML block does.
                out.append("")
                continue
        if _FENCE.match(line):
            fenced = not fenced
            in_html = False
            out.append(line)
            continue
        if fenced:
            out.append(line)
            continue
        if not line.strip():
            in_html = False
        elif _HTML_BLOCK_START.match(line) or (
            after_blank and _HTML_TAG_LINE.match(line)
        ):
            in_html = True
        after_blank = not line.strip()
        admonition = _ADMONITION.match(line)
        if admonition:
            label = admonition.group(4) or admonition.group(3).capitalize()
            out.append(f"> **{label}**")
            in_admonition = admonition.group(1) + "    "
            continue
        if in_admonition is not None:
            if line.startswith(in_admonition) or not line.strip():
                out.append(("> " + line[len(in_admonition) :]).rstrip())
                continue
            in_admonition = None

        def link(match: re.Match) -> str:
            image, label, target = match.groups()
            if image:
                return (
                    match.group(0)
                    if target.startswith("?img=")
                    else _image(label, target, path)
                )
            if _SCHEME.match(target):
                return match.group(0)
            resolved = _resolve(path, target)
            if resolved is None:
                return label
            if not resolved.lower().endswith(DOC_SUFFIXES):
                # A folder link opens its index; a bare name (a Sphinx
                # ``:doc:`` or a GitHub Wiki page) is a document first.
                base = resolved.rstrip("/")
                folder = target.split("#", 1)[0].split("?", 1)[0].endswith("/")
                candidates = (
                    [] if folder else [base + suffix for suffix in DOC_SUFFIXES]
                )
                for name in ("index", "README"):
                    candidates += [f"{base}/{name}{suffix}" for suffix in DOC_SUFFIXES]
                resolved = next((c for c in candidates if c in docs_by_path), resolved)
            doc = docs_by_path.get(resolved)
            return f"[{label}](?p={doc.id})" if doc else label

        source = _DARK_SOURCE.search(line)
        if source:
            dark = _attr(source.group(0), "srcset")

        def img_tag(match: re.Match) -> str:
            nonlocal dark
            tag = match.group(0)
            made = _image(
                _attr(tag, "alt"),
                _attr(tag, "src"),
                path,
                dark=dark,
                width=_attr(tag, "width"),
                height=_attr(tag, "height"),
            )
            dark = ""
            return made

        heading = _HTML_HEADING.match(line) if in_html else None
        if heading:
            line = heading.group(2)
        line = _IMG_TAG.sub(img_tag, line)
        if re.search(r"</picture>", line, flags=re.IGNORECASE):
            dark = ""
        line = _LINK.sub(link, line)
        line = _TAG.sub("", line).rstrip()
        if in_html:
            line = line.lstrip()
        # A heading of words; one that only holds a logo stays a picture.
        if heading and _MD_IMAGE.sub("", line).strip():
            line = f"{'#' * int(heading.group(1))} {line}"
        out.append(line)
    cleaned = "\n".join(out)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def doc_page(
    repo_dir: Path | str,
    page_id: str,
    docs: Optional[Iterable[RepoDoc]] = None,
    *,
    grounding: Optional[Callable[[RepoDoc, str], Optional[Dict[str, Any]]]] = None,
) -> Optional[Dict[str, Any]]:
    """The page for one document, or None when there is no such document.

    The page cites the document itself. With *grounding* (a function of the
    document and its text, see ``doc_grounding.DocGrounder.ground``) it also
    cites the code each section links to, as ``doc_link`` citations after
    the document's own, and reports ``doc_health``: those links per section
    and the references that certainly broke.
    """

    root = Path(repo_dir)
    docs = list(docs) if docs is not None else find_docs(root)
    doc = next((d for d in docs if d.id == page_id), None)
    if doc is None:
        return None
    base = Path(doc.root) if doc.root else root
    try:
        text = (base / doc.path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    same_source = {d.path: d for d in docs if d.source == doc.source}
    readable = to_markdown(text, doc.path)
    if doc.source == "github_wiki":
        readable = wiki_links_to_markdown(readable)
    markdown = clean_markdown(readable, doc.path, same_source)
    if not markdown.startswith("# "):
        if markdown.startswith("````yaml front-matter"):
            # Its own title comes after the front matter: said once, on top.
            own = rf"(?m)\A(````.*?^````\n\s*)# +{re.escape(doc.title)}[ \t]*$"
            markdown = re.sub(own, r"\1", markdown, count=1, flags=re.DOTALL)
        markdown = f"# {doc.title}\n\n{markdown}"
    lines = max(1, text.count("\n") + 1)
    citations: List[Dict[str, Any]] = [
        {
            "file": doc.path,
            "start_line": 1,
            "end_line": lines,
            "node_name": doc.path,
            "type": "document",
            "score": None,
            "content": None,
            # Not a file of the checkout: the source view cannot open it.
            **({"source": doc.source} if doc.source != "repository" else {}),
        }
    ]
    health: Optional[Dict[str, Any]] = None
    if grounding is not None:
        from .doc_grounding import doc_health, doc_link_citations

        try:
            grounded = grounding(doc, text)
        except Exception:  # noqa: BLE001 - the document still shows without links
            grounded = None
        if grounded:
            citations.extend(doc_link_citations(grounded))
            health = doc_health(grounded)
    page: Dict[str, Any] = {
        "id": doc.id,
        "title": doc.title,
        "markdown": markdown,
        "citations": citations,
        "diagram": "",
        "media_slots": [],
        "generation": {
            "mode": "document",
            "model": None,
            "repaired": False,
            "path": doc.path,
            "source": doc.source,
            **({"commit": doc.revision} if doc.revision else {}),
        },
    }
    if health is not None:
        page["doc_health"] = health
    return page
