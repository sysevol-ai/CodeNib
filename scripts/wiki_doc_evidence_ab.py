#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Write the same Wiki pages with and without document evidence, for a blind A/B.

Each page is generated twice from the same cached outline and retrieval: once
from code evidence alone, once with the repository's own document sections
as D# evidence. The two versions are saved as ``A.md`` and ``B.md`` in a
random order per page, a rating sheet lists the pairs, and the key that says
which is which is written apart from them, so a rater can judge the pages
before opening it.

This calls the configured Wiki model twice per page; it is opt-in and is never
run by the test suite. The outline must already be cached (prewarm first).
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import random
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

ARMS = ("code", "docs")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--repo", required=True, help="Repository id to compare")
    parser.add_argument(
        "--page",
        action="append",
        dest="pages",
        help="Page id (repeatable); default: every top-level page but Overview",
    )
    parser.add_argument("--max-pages", type=int, default=8)
    parser.add_argument("--out", required=True, help="Directory for pages and key")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--model")
    parser.add_argument("--api-base")
    parser.add_argument("--api-key-env")
    return parser


def page_metrics(page: dict[str, Any]) -> dict[str, Any]:
    """Model-independent signals for one generated page."""

    generation = page.get("generation") or {}
    grounding = page.get("grounding") or {}
    quality = page.get("quality") or {}
    items = (page.get("evidence") or {}).get("items") or []
    markdown = str(page.get("markdown") or "")
    documents = [
        str(item.get("id")) for item in items if item.get("kind") == "document"
    ]
    return {
        "mode": generation.get("mode"),
        "grounding_valid": grounding.get("valid"),
        "quality_valid": quality.get("valid"),
        "citation_coverage": grounding.get("citation_coverage"),
        "document_evidence": len(documents),
        "document_citations": sum(markdown.count(f"[{item}]") for item in documents),
        "markdown_chars": len(markdown),
    }


def compare_pages(
    page_ids: Iterable[str],
    generate: Callable[[str, str], dict[str, Any]],
    out: Path,
    *,
    seed: int,
) -> dict[str, Any]:
    """Generate each page in both arms and write the blinded pair.

    ``generate(arm, page_id)`` returns the page for arm ``code`` or ``docs``.
    Returns the key: per page, which arm each letter holds, and metrics.
    """

    rng = random.Random(seed)
    key: dict[str, Any] = {"seed": seed, "pages": {}}
    rows = []
    for page_id in page_ids:
        pages = {arm: generate(arm, page_id) for arm in ARMS}
        order = list(ARMS)
        rng.shuffle(order)
        folder = out / "pages" / page_id
        folder.mkdir(parents=True, exist_ok=True)
        for letter, arm in zip("AB", order, strict=True):
            (folder / f"{letter}.md").write_text(
                str(pages[arm].get("markdown") or ""), encoding="utf-8"
            )
        key["pages"][page_id] = {
            "A": order[0],
            "B": order[1],
            # A page the documents never reach is the same task twice.
            "comparable": page_metrics(pages["docs"])["document_evidence"] > 0,
            "metrics": {arm: page_metrics(pages[arm]) for arm in ARMS},
        }
        rows.append({"page": page_id, "preferred": "", "notes": ""})
    with (out / "rating.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["page", "preferred", "notes"])
        writer.writeheader()
        writer.writerows(rows)
    sealed = out / "key"
    sealed.mkdir(parents=True, exist_ok=True)
    (sealed / "key.json").write_text(
        json.dumps(key, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return key


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - model calls
    from codenib.llm.litellm_chat import LiteLLMChat
    from codenib.log_utils import set_console_log_level
    from codenib.web.config import load_config
    from codenib.web.native_authority import authorize_local_manifest_vector
    from codenib.web.repo_registry import RepoRegistry
    from codenib.wiki.agent_wiki import AgentWiki
    from codenib.wiki.doc_grounding import ground_repository_docs
    from codenib.wiki.sqlite_store import SQLiteWikiStore

    args = _parser().parse_args(argv)
    set_console_log_level("WARNING")
    config = load_config(args.config)
    model = args.model or config.wiki_generation_model
    api_base = args.api_base or config.wiki_generation_api_base
    api_key = (
        os.environ.get(args.api_key_env)
        if args.api_key_env
        else config.wiki_generation_api_key
    )
    registry = RepoRegistry(
        config,
        native_index_authorization_resolver=authorize_local_manifest_vector,
        allow_missing_native_index_authorization=True,
    )
    registry.load_all()
    bundle = registry.get(args.repo)
    if bundle is None:
        raise ValueError(f"unknown repository id: {args.repo!r}")
    production = SQLiteWikiStore(
        Path(os.path.abspath(config.data_dir)) / "wiki_cache" / "wiki.sqlite3"
    )
    outline = AgentWiki(bundle, model=model, store=production)._read_cache("outline")
    if not isinstance(outline, dict) or not outline.get("pages"):
        raise RuntimeError(f"{args.repo} has no cached outline; prewarm it first")
    reader = getattr(bundle, "source_reader", None)
    files = getattr(reader, "file_paths", None)
    docs = ground_repository_docs(
        bundle.entry.repo_dir, files=None if files is None else list(files)
    )
    page_ids = args.pages or [
        page["id"] for page in outline["pages"] if page.get("id") != "overview"
    ]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codenib-doc-ab-") as cache_root:
        wikis = {}
        for arm in ARMS:
            wiki = AgentWiki(
                bundle,
                model=model,
                store=SQLiteWikiStore(Path(cache_root) / arm / "wiki.sqlite3"),
                llm=LiteLLMChat(
                    model=model,
                    temperature=0.2,
                    max_tokens=4096,
                    api_base=api_base,
                    api_key=api_key,
                ),
                doc_evidence=arm == "docs",
                repo_docs=lambda: docs,
            )
            wiki._outline = copy.deepcopy(outline)
            wikis[arm] = wiki
        key = compare_pages(
            page_ids[: max(1, args.max_pages)],
            lambda arm, page_id: wikis[arm].page(page_id) or {},
            out,
            seed=args.seed,
        )
    comparable = sum(1 for item in key["pages"].values() if item["comparable"])
    print(
        f"Wrote {len(key['pages'])} page pairs to {out / 'pages'} "
        f"({comparable} with document evidence). Rate them in "
        f"{out / 'rating.csv'} before opening {out / 'key' / 'key.json'}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
