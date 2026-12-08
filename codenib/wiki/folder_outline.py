# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A Wiki outline read off the repository's folders, not planned by a model.

A model-planned outline drifts from the code: chapters named after concepts
mix files from anywhere, some code is never explained, and every repository
plans differently. Here the folders are the plan. Each folder that holds real
code gets one page about that folder; a folder with too little code rolls into
its parent's page; pages nest as the folders do; the repository's top-level
code and README make the Overview. The window shows each page inside the
folder it explains, beside the files it covers.

The only model call names the pages: one short title and one sentence for
each folder, from its file names and symbols. Without a model the folder's
own name is the title.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

_SOURCE = re.compile(
    r"\.(py|pyi|go|rs|ts|tsx|js|jsx|mjs|c|cc|cpp|cxx|h|hpp|java|kt|rb|swift|cs|php|scala|sh)$"
)
_TEST = re.compile(
    r"(^|/)(tests?|__tests__|spec|testing|testdata|fixtures?)/|(^|/)test_[^/]*$"
    r"|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$|(^|/)conftest\.py$"
)
_SKIP = re.compile(
    r"(^|/)(archive|archived|attic|deprecated|vendor|third_party|node_modules|dist|build"
    r"|\.[^/]+)/|(^|/)\d{4}-\d{2}(-\d{2})?[-_]"
)

#: Folders that support the product rather than being it. Below one of them
#: the code gets one page per tool (``scripts/deepswe``), not one per subfolder,
#: so the pages go to the product's own code.
SUPPORTING = frozenset(
    "scripts script tools tool bin examples example samples benchmarks benchmark "
    "bench evaluation eval evals experiments docs doc demo demos".split()
)

#: A folder needs this much of its own code to get its own page.
MIN_FILES = 4
MIN_LINES = 150
#: ...or this much code in any number of files.
MIN_HEAVY_LINES = 400
#: Pages, Overview included; the smallest folders merge upward past this.
MAX_PAGES = 30
#: Files a page names for retrieval, largest first.
PAGE_FILES = 14
#: A folder with this much code of its own (a flat package) gives each of its
#: large files a page, up to MAX_FILE_PAGES; its own page keeps the rest. A
#: file needs FILE_PAGE_LINES and FILE_PAGE_SHARE of the folder's code: a
#: package's few core modules, not every big file of a UI or a data folder,
#: which made one thin page per file.
SPLIT_LINES = 2000
FILE_PAGE_LINES = 400
FILE_PAGE_SHARE = 0.15
MAX_FILE_PAGES = 4

_TITLE_PROMPT = """\
Name the folders and files of the {repo} codebase for a developer wiki. Each
gets one page that explains what its code does.

{folders}

For each folder or file give a title of 2 to 5 plain words naming what the code does
(not the folder's name repeated, no "Module" or "Package"), and one sentence,
under 25 words, saying what a developer would come to this code for. Say only
what the file and symbol names show.

Return ONLY JSON: {{"<path>": {{"title": "...", "summary": "..."}}, ...}}"""


def is_code(path: str) -> bool:
    return (
        bool(_SOURCE.search(path)) and not _TEST.search(path) and not _SKIP.search(path)
    )


def page_folder(path: str) -> str:
    """The folder whose page covers ``path``'s code, before small ones merge."""

    parts = path.split("/")[:-1]
    for index, part in enumerate(parts):
        if part.lower() in SUPPORTING:
            return "/".join(parts[: index + 2])
    return "/".join(parts)


def _supporting(folder: str) -> bool:
    return any(part.lower() in SUPPORTING for part in folder.split("/"))


def _parent(folder: str) -> str:
    return folder.rsplit("/", 1)[0] if "/" in folder else ""


def _slug(folder: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", folder.lower()).strip("-") or "root"


def _humanize(folder: str) -> str:
    name = folder.rsplit("/", 1)[-1]
    if _SOURCE.search(name):
        name = name.rsplit(".", 1)[0]
    words = re.sub(r"[-_.]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)).strip()
    return words[:1].upper() + words[1:] if words else folder


def choose_folders(
    files: Iterable[str],
    lines_of: Callable[[str], int],
    *,
    max_pages: int = MAX_PAGES,
) -> Dict[str, List[str]]:
    """Map each folder that gets a page to the code files it covers.

    ``""`` is the repository's top level (the Overview). A folder without
    enough code of its own gives its files to its nearest chosen ancestor.
    """

    direct: Dict[str, List[str]] = defaultdict(list)
    for path in files:
        if is_code(path):
            direct[page_folder(path)].append(path)
    weight = {f: sum(max(1, lines_of(p)) for p in ps) for f, ps in direct.items()}
    chosen = {
        f
        for f, ps in direct.items()
        if f
        and (
            (len(ps) >= MIN_FILES and weight[f] >= MIN_LINES)
            or weight[f] >= MIN_HEAVY_LINES
        )
    }

    def owner(folder: str) -> str:
        while folder and folder not in chosen:
            folder = _parent(folder)
        return folder

    def covered() -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = defaultdict(list)
        for folder, paths in direct.items():
            out[owner(folder)].extend(paths)
        out.setdefault("", [])
        return out

    # Too many pages: fold the lightest leaf folders into their parents.
    while len(chosen) + 1 > max_pages:
        pages = covered()
        leaves = [f for f in chosen if not any(o.startswith(f + "/") for o in chosen)]
        lightest = min(
            leaves or chosen,
            key=lambda f: (
                sum(max(1, lines_of(p)) for p in pages.get(f, [])),
                -f.count("/"),
                f,
            ),
        )
        chosen.discard(lightest)
    pages = covered()
    for folder in pages:
        pages[folder].sort(key=lambda p: (-lines_of(p), p))
    return dict(pages)


def split_files(
    pages: Dict[str, List[str]],
    lines_of: Callable[[str], int],
    *,
    budget: int,
) -> Dict[str, str]:
    """Large files of flat folders that get pages of their own: file -> folder.

    A folder whose own code passes SPLIT_LINES gives its files of at least
    FILE_PAGE_LINES a page each (two at least, MAX_FILE_PAGES at most); what
    remains must still make a page, so the smallest of them stays when the rest
    would be too little. Heaviest folders first, within ``budget`` pages.
    """

    out: Dict[str, str] = {}
    for folder in sorted(pages, key=lambda f: -sum(lines_of(p) for p in pages[f])):
        files = pages[folder]
        total = sum(lines_of(p) for p in files)
        # Examples, scripts and docs keep one page: a page per example
        # file is clutter, not explanation.
        if total < SPLIT_LINES or len(files) < 5 or _supporting(folder):
            continue
        heavy = [
            p
            for p in files
            if lines_of(p) >= FILE_PAGE_LINES and lines_of(p) >= FILE_PAGE_SHARE * total
        ][:MAX_FILE_PAGES]
        rest = [p for p in files if p not in heavy]
        if sum(lines_of(p) for p in rest) < MIN_LINES and heavy:
            heavy = heavy[:-1]
        heavy = heavy[: max(0, budget - len(out))]
        if len(heavy) >= 2:
            out.update({p: folder for p in heavy})
    return out


def _nest(folders: Sequence[str]) -> Dict[str, List[str]]:
    """Each chosen folder's chosen children (by nearest chosen ancestor)."""

    chosen = set(folders)
    kids: Dict[str, List[str]] = defaultdict(list)
    for f in sorted(folders):
        if not f:
            continue
        up = _parent(f)
        while up and up not in chosen:
            up = _parent(up)
        kids[up].append(f)
    return kids


def name_folders(
    repo: str,
    pages: Dict[str, List[str]],
    symbols_in: Callable[[str], List[str]],
    llm: Any = None,
) -> Dict[str, Dict[str, str]]:
    """A title and a sentence for each folder, from one model call."""

    names = {f: {"title": _humanize(f), "summary": ""} for f in pages if f}
    if llm is None or not names:
        return names
    blocks = []
    for f in sorted(names):
        syms = ", ".join(symbols_in(f)[:14])
        if pages[f] == [f]:  # one file's own page
            blocks.append(
                f"- {f} (one file)" + (f"\n  symbols: {syms}" if syms else "")
            )
            continue
        files = ", ".join(p.rsplit("/", 1)[-1] for p in pages[f][:12])
        blocks.append(
            f"- {f}/\n  files: {files}" + (f"\n  symbols: {syms}" if syms else "")
        )
    prompt = _TITLE_PROMPT.format(repo=repo or "this", folders="\n".join(blocks))
    try:
        text = llm.complete(
            [{"role": "user", "content": prompt}], max_tokens=4000, temperature=0.0
        )
        start, end = text.find("{"), text.rfind("}")
        answer = json.loads(text[start : end + 1])
    except Exception:  # noqa: BLE001 - the folder names still serve
        return names
    for f, value in (answer or {}).items():
        key = str(f).strip().rstrip("/")
        if key in names and isinstance(value, dict):
            title = re.sub(r"\s+", " ", str(value.get("title") or "")).strip()
            if 1 <= len(title.split()) <= 7:
                names[key]["title"] = title
            names[key]["summary"] = re.sub(
                r"\s+", " ", str(value.get("summary") or "")
            ).strip()
    return names


def folder_outline(
    repo: str,
    files: Iterable[str],
    lines_of: Callable[[str], int],
    *,
    symbols_in: Optional[Callable[[str], List[str]]] = None,
    readme_files: Sequence[str] = (),
    llm: Any = None,
    max_pages: int = MAX_PAGES,
) -> Dict[str, Any]:
    """The outline: Overview first, then one page per chosen folder, nested."""

    pages = choose_folders(files, lines_of, max_pages=max_pages)
    covered = {f: list(ps) for f, ps in pages.items()}
    split = split_files(pages, lines_of, budget=max_pages - len(pages))
    for path, folder in split.items():
        pages[folder] = [p for p in pages[folder] if p != path]
    symbols_in = symbols_in or (lambda _f: [])
    names = name_folders(repo, {**pages, **{p: [p] for p in split}}, symbols_in, llm)
    kids = _nest(list(pages))
    file_kids: Dict[str, List[str]] = defaultdict(list)
    for path, folder in split.items():
        file_kids[folder].append(path)
    own = {f: sum(max(1, lines_of(p)) for p in ps) for f, ps in covered.items()}

    def subtree(folder: str) -> int:
        return own.get(folder, 0) + sum(subtree(k) for k in kids.get(folder, []))

    def squash(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())

    repo_name = squash((repo or "").rstrip("/").rsplit("/", 1)[-1])

    def rank(folder: str) -> tuple:
        # The package named after the repository is its product; then the
        # product's folders by how much code they hold; scripts and
        # benchmarks last. The Overview reads them in this order.
        named = bool(repo_name) and squash(folder.rsplit("/", 1)[-1]) == repo_name
        return (_supporting(folder), not named, -subtree(folder), folder)

    for folder in kids:
        kids[folder].sort(key=rank)

    def file_page(path: str) -> Dict[str, Any]:
        name = names[path]
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return {
            "id": _slug(path.rsplit(".", 1)[0]),
            "title": name["title"],
            "summary": name["summary"] or f"What {path} does.",
            "keywords": [stem],
            "files": [path],
            "only_files": [path],
            "folder": split[path],
            "file": path,
            "children": [],
        }

    titles_seen: Counter = Counter()

    def page(folder: str) -> Dict[str, Any]:
        name = names[folder]
        title = name["title"]
        titles_seen[title.lower()] += 1
        if titles_seen[title.lower()] > 1:
            # Two "Harness" pages: say whose (benchmarks/harbor/harness -> harbor).
            parts = folder.split("/")
            title = f"{title} ({parts[-2] if len(parts) > 1 else parts[-1]})"
        stems = [p.rsplit("/", 1)[-1].rsplit(".", 1)[0] for p in pages[folder][:6]]
        return {
            "id": _slug(folder),
            "title": title,
            "summary": name["summary"] or f"What the code in {folder}/ does.",
            "keywords": [folder.rsplit("/", 1)[-1], *stems],
            "files": pages[folder][:PAGE_FILES],
            "only_files": pages[folder],
            "folder": folder,
            "children": [
                *(file_page(p) for p in file_kids.get(folder, [])),
                *(page(k) for k in kids.get(folder, [])),
            ],
        }

    # The Overview reads the README, the top-level code, and the largest
    # files of the product's own folders (not scripts or benchmarks), so it
    # explains what the repository does rather than how it is launched.
    product = sorted((f for f in pages if f and not _supporting(f)), key=rank)
    # The core package (first in rank) gives its three largest files; the
    # Overview walks the product's own path through them.
    core = product[0] if product else ""
    overview_files = list(
        dict.fromkeys(
            [
                *readme_files,
                *(covered[core][:3] if core else []),
                *covered.get("", [])[:4],
                *(p for f in product[1:5] for p in covered[f][:2]),
            ]
        )
    )[:PAGE_FILES]
    return {
        "pages": [
            {
                "id": "overview",
                "title": "Overview",
                "summary": (
                    "What the repository is for, how it is laid out, "
                    "and where to start."
                ),
                "keywords": ["architecture", "entry point"],
                "files": overview_files,
                "folder": "",
                "core": core,
                "children": [],
            },
            *[file_page(p) for p in file_kids.get("", [])],
            *[page(k) for k in kids.get("", [])],
        ],
        "mode": "folders",
        "quality": {"valid": True, "warnings": [], "folders": len(pages) - 1},
    }
