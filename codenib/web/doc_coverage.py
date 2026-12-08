# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Which area of the code each repository document is about, and what no
document covers.

A document's sections link to code (see ``wiki.doc_grounding``); generated
pages cite code. Where the two meet, the document and the page explain the
same code. A document belongs to the outline area whose pages most of its
links reach, and an area or file that no document's links reach is what the
generated pages exist for.

Matching is by citation, as the thread overlay matches issues to pages: a
link that reaches a cited line range or names the cited symbol is a strong
match, one that only reaches the cited file a weak one. No model is called.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from ..threads.wiki_overlay import PageIndex, WikiPage

#: Pages that cite the whole repository say nothing about any one document.
_BROAD_PAGES = frozenset({"overview"})
MAX_DOC_PAGES = 8
MAX_UNDOCUMENTED_FILES = 50
_STRONG, _WEAK = 2, 1


def _top_levels(tree: Sequence[Mapping[str, Any]]) -> Dict[str, str]:
    """Every page id of the tree, mapped to its top-level area."""

    found: Dict[str, str] = {}

    def walk(nodes: Iterable[Mapping[str, Any]], top: str) -> None:
        for node in nodes or ():
            found[str(node["id"])] = top
            walk(node.get("children") or (), top)

    for node in tree or ():
        found[str(node["id"])] = str(node["id"])
        walk(node.get("children") or (), str(node["id"]))
    return found


def _links(grounding: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for section in grounding.get("sections") or ():
        yield from section.get("links") or ()


def doc_coverage(
    docs: Sequence[Mapping[str, Any]],
    groundings: Mapping[str, Mapping[str, Any]],
    pages: Sequence[Mapping[str, Any]],
    tree: Sequence[Mapping[str, Any]],
    *,
    min_share: float = 0.5,
) -> Dict[str, Any]:
    """Place documents among the generated pages.

    ``docs`` are document refs (``id``, ``title``, ``path``), ``groundings``
    their grounding by id, ``pages`` the generated pages with their
    citations, and ``tree`` the outline's page tree. Returns ``docs`` (per
    document: ``area`` and related ``pages``), ``pages`` (per page id: related
    document ids) and ``coverage``.
    """

    doc_paths = {str(doc.get("path") or "") for doc in docs}
    top_of = _top_levels(tree)
    order = {page_id: index for index, page_id in enumerate(top_of)}
    usable = [
        page
        for page in pages
        if str(page.get("id")) in top_of and str(page.get("id")) not in _BROAD_PAGES
    ]
    index = PageIndex(WikiPage.from_json(page) for page in usable)

    placed: Dict[str, Dict[str, Any]] = {}
    #: How much of each document is about each page: its weight there over
    #: all its weight. A document whose links all reach one page comes before
    #: a README that reaches every page.
    focus: Dict[str, Dict[str, float]] = {}
    linked_files: set[str] = set()
    for doc in docs:
        doc_id = str(doc["id"])
        page_scores: Counter[str] = Counter()
        area_scores: Counter[str] = Counter()
        for link in _links(groundings.get(doc_id) or {}):
            file = str(link.get("file") or "")
            if not file or file in doc_paths:
                continue
            linked_files.add(file)
            start, end = link.get("start_line"), link.get("end_line")
            precise = link.get("kind") in {"symbol", "command"} and start
            matches = index.match(
                file,
                ranges=[(int(start), int(end or start))] if precise else (),
                names=[str(link["symbol"])] if link.get("symbol") else (),
            )
            best_by_area: Dict[str, int] = {}
            for page_id, (strength, _names) in matches.items():
                weight = _STRONG if strength == "symbol" else _WEAK
                page_scores[page_id] += weight
                area = top_of[page_id]
                best_by_area[area] = max(best_by_area.get(area, 0), weight)
            area_scores.update(best_by_area)
        total = sum(area_scores.values())
        area: Optional[str] = None
        if total:
            best, score = min(
                area_scores.items(), key=lambda item: (-item[1], order[item[0]])
            )
            # One weak link is enough only when it is the document's only
            # place; a README naming one file in each of two areas is about
            # the project, not either area.
            share = score / total
            if share >= min_share and (score >= _STRONG or share == 1.0):
                area = best
        related = [
            page_id
            for page_id, score in sorted(
                page_scores.items(), key=lambda item: (-item[1], order[item[0]])
            )
            if score >= _STRONG or (area is not None and top_of[page_id] == area)
        ][:MAX_DOC_PAGES]
        placed[doc_id] = {"area": area, "pages": related}
        weight = sum(page_scores.values()) or 1
        focus[doc_id] = {
            page_id: score / weight for page_id, score in page_scores.items()
        }

    by_page: Dict[str, List[str]] = defaultdict(list)
    doc_order = {str(doc["id"]): index for index, doc in enumerate(docs)}
    for doc in docs:
        for page_id in placed[str(doc["id"])]["pages"]:
            by_page[page_id].append(str(doc["id"]))
    for page_id, doc_ids in by_page.items():
        doc_ids.sort(
            key=lambda doc_id: (-focus[doc_id].get(page_id, 0.0), doc_order[doc_id])
        )

    cited: Counter[str] = Counter()
    for page in usable:
        for file in {
            str(citation.get("file") or "")
            for citation in page.get("citations") or ()
            if citation.get("file")
        }:
            if file not in doc_paths:
                cited[file] += 1
    documented_areas = {
        top_of[page_id] for page_id, doc_ids in by_page.items() if doc_ids
    } | {item["area"] for item in placed.values() if item["area"]}
    areas = []
    for node in tree or ():
        area_id = str(node["id"])
        if area_id in _BROAD_PAGES:
            continue
        docs_here = [
            str(doc["id"]) for doc in docs if placed[str(doc["id"])]["area"] == area_id
        ]
        areas.append(
            {
                "id": area_id,
                "title": node.get("title") or area_id,
                "docs": docs_here,
                "documented": area_id in documented_areas,
            }
        )
    undocumented = sorted(
        (file for file in cited if file not in linked_files),
        key=lambda file: (-cited[file], file),
    )
    return {
        "docs": placed,
        "pages": dict(by_page),
        "coverage": {
            "areas": areas,
            "undocumented_areas": [a["id"] for a in areas if not a["documented"]],
            "files": {
                "cited": len(cited),
                "documented": sum(1 for file in cited if file in linked_files),
            },
            "undocumented_files": undocumented[:MAX_UNDOCUMENTED_FILES],
        },
    }


def annotate_tree(
    tree: Sequence[Mapping[str, Any]], by_page: Mapping[str, Sequence[str]]
) -> List[Dict[str, Any]]:
    """A copy of the page tree with each page's related document ids."""

    return [
        {
            **node,
            "docs": list(by_page.get(str(node["id"]), ())),
            "children": annotate_tree(node.get("children") or (), by_page),
        }
        for node in tree or ()
    ]


__all__ = ["annotate_tree", "doc_coverage"]
