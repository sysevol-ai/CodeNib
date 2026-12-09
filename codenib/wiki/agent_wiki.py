# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Agent wiki pipeline: a DeepWiki-style, high-level conceptual wiki.

Stage 1 (:mod:`outline`) proposes a conceptual page tree. This module is stage
2: for each page it fuses the available retrieval views, builds source and
relationship evidence, asks an LLM for a fact plan, and then writes a page
whose citations are checked before publication. Outline + pages are persisted
through an injected Wiki store so generation can resume one page at a time.

Drop-in for the demo's ``WikiBuilder``: exposes ``page_tree`` / ``page`` /
``source`` so ``codenib/web/app.py`` can serve it unchanged.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import html
import json
import os
import re
import threading
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from pathlib import Path
from time import perf_counter, time
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from ..log_utils import get_logger
from ..repository_summary import readme_summary
from ..utils import is_test_file
from .architecture_map import ARCH_VERSION
from .architecture_map import SCHEMA as ARCHITECTURE_SCHEMA
from .architecture_map import brief as architecture_brief
from .architecture_map import check as check_architecture
from .architecture_map import verify_links as verify_architecture_links
from .builder import WikiBuilder
from .context_evidence import (
    covering_test_blocks,
    find_test_references,
    history_evidence_blocks,
)
from .doc_formats import to_markdown
from .doc_grounding import doc_outline_context, ground_repository_docs
from .evidence import (
    INTERACTION_LIST_LABEL,
    EvidenceItem,
    RelationItem,
    candidate_key,
    describes_private_entry,
    diversify_by_file,
    evidence_matches_claim,
    evidence_metadata,
    grounding_report,
    infer_claim_role,
    is_entry_only_section_title,
    is_interaction_claim,
    parse_fact_plan,
    promotional_phrases,
    reciprocal_rank_fuse,
    relation_endpoints_named,
    relation_matches_claim,
    remove_promotional_sentences,
)
from .explore_writer import (
    EXPLORE_VERSION,
    page_prompt,
    resolve_citations,
    revise_prompt,
)
from .fences import fence_marker as _fence_marker
from .folder_outline import folder_outline
from .folder_outline import is_code as is_folder_code
from .importance import (
    TIER_DETAIL,
    TIER_PRIMARY,
    file_weights,
    is_detail_step,
    is_peripheral_file,
    is_side_road,
    main_path_start,
    own_entry_files,
    page_tiers,
    path_stops,
    path_weight,
)
from .multimodal import MEDIA_PLAN_VERSION, plan_media_slots
from .outline import (
    README_DOOR_CHARS,
    _is_supporting_file,
    _overview_file_score,
    _page_allows_supporting_files,
    _read_readme,
    generate_outline,
    readme_calls,
    readme_code_words,
    readme_commands,
    readme_doors,
)
from .quality import LEANS_ON_EARLIER_SENTENCE
from .quality import duplicate_prose_blocks as _duplicate_prose_blocks
from .quality import leading_code_subject as _leading_code_subject
from .quality import narrative_density_report as _narrative_density_report
from .quality import page_quality_report as _page_quality_report
from .quality import readability_report
from .quality import parse_story_review
from .quality import prose_terms as _prose_terms
from .quality import reader_review_valid, reader_review_weak
from .quality import redundancy_terms as _redundancy_terms
from .quality import (
    section_sentence_redundancy_report as _section_sentence_redundancy_report,
)
from .quality import section_synthesis_report as _section_synthesis_report
from .quality import sentence_boundary_count as _sentence_boundary_count
from .source_excerpt import EXCERPT_VERSION, anchor_excerpts
from .store import (
    WikiGenerationBusyError,
    WikiStore,
    WikiStoreCorruptionError,
    WikiStoredEntry,
    WikiStoreError,
)
from .story import (
    STORY_BEAT_ROLES,
    STORY_SCHEMA_VERSION,
    finalize_story_ir,
    story_quality_report,
)
from .visual_ir import architecture_contract_from_plan

logger = get_logger(__name__)

_EXT_LANG = {
    "py": "python",
    "go": "go",
    "rs": "rust",
    "ts": "typescript",
    "tsx": "typescript",
    "js": "javascript",
    "jsx": "javascript",
    "c": "c",
    "h": "cpp",
    "cpp": "cpp",
    "cs": "csharp",
    "java": "java",
    "rb": "ruby",
    "php": "php",
    "kt": "kotlin",
    "kts": "kotlin",
}
_MAX_CONTEXT_CHARS = 14000
# Test names and commit subjects ride along after the source budget is spent.
_MAX_CONTEXT_EVIDENCE_CHARS = 2400
# Repository-document sections a page may cite as D# evidence.
_MAX_DOC_EVIDENCE_SECTIONS = 3
_MAX_DOC_EVIDENCE_SECTION_CHARS = 1500
_MAX_DOC_EVIDENCE_CHARS = 4500
#: Evidence kind (and citation type) of a repository-document section.
DOC_EVIDENCE_KIND = "document"
_DOC_EVIDENCE_NOTE = """\
Items labelled [D#] are sections of this repository's own documentation,
written by its maintainers: they state intent, intended use and design
rationale. The [E#] source evidence states what the code actually does.
Cite a D# item for why something exists or how it is meant to be used, never
as the only support for what the code does. When a D# section and the E#
source disagree, say so in one sentence that cites both, such as "The
documentation says X, but the code does Y [D1] [E2]"."""
# A quoted body should carry an idea, not reproduce a file.
_MAX_EXCERPT_LINES = 14
_OUTLINE_PROMPT_VERSION = "14"
_PAGE_PROMPT_VERSION = "145"
#: Seconds an optional call (review, rewrite, claim check) may take. A hung
#: call once held a page for the full 600 s; the page is fine without it.
_OPTIONAL_CALL_TIMEOUT = 150.0
#: Seconds a planning call may take. Plans take one to four minutes; one still
#: running at this point has hung, and a second try usually answers.
_PLANNING_CALL_TIMEOUT = 400.0
# An agent that reads the repository before writing needs longer than a plan.
_EXPLORE_TIMEOUT = 900.0
_MAX_PLAN_REPAIRS = 3
_MAX_FACT_PLAN_MODEL_CALLS = 3
_MAX_COMPOSITION_PLAN_REPAIRS = 1
_MAX_STYLE_REPAIRS = 2
_MAX_DEGRADED_PAGE_RETRIES = 2
_DEGRADED_PAGE_RETRY_COOLDOWN_SECONDS = 6 * 60 * 60
#: The first retry comes sooner: one hung or dropped call is usually a one-off.
_DEGRADED_PAGE_FIRST_RETRY_SECONDS = 15 * 60
# Waiting requests must not occupy a Web worker forever when the request that
# owns a generation lock is stuck in retrieval or a provider call.  This is a
# waiter budget only: timing out never steals the lock or interrupts its owner.
_GENERATION_LOCK_TIMEOUT_SECONDS = 30.0
# Retrieval stays broad so the editor can choose a representative path. The
# publication budget below deliberately prevents that evidence inventory from
# leaking into the Overview body.
_OVERVIEW_RETRIEVAL_LIMIT = 24
_OVERVIEW_MIN_SECTIONS = 2
_OVERVIEW_MAX_SECTIONS = 4
_OVERVIEW_MAX_CLAIMS = 4
_OVERVIEW_MAX_CLAIMS_PER_SECTION = 2
_SOFT_PLAN_WARNING_PREFIXES = ("page thesis must contain exactly one sentence",)
# Plan diagnostics come in three tiers. Soft ones are noise. *Composition* ones
# say the page could be organised better -- a section leans on helpers, an area
# has no section of its own -- but every sentence still says something real and
# cites it. Only the third tier, an unsupported or misattributed fact, means the
# page must not be published as written.
#
# Composition notes still steer the repair loop; they just no longer decide
# publishability. They used to, and a richer page -- more sections, so more
# surface for them to fire on -- was marked degraded even with a clean grounding
# report, which made the flag fire on everything and mean nothing.
_COMPOSITION_PLAN_WARNING_MARKERS = (
    # A missing or malformed architecture card costs the Overview its visual,
    # not its prose: the page is grounded without it.
    "needs one valid semantic architecture plan",
    "elevates incidental helpers",
    "is not an explicit component handoff",
    "dominated by isolated",
    "reads as a callable catalog",
    "grounded in its allocated evidence",
    "must use an allocated relation",
    "needs a section-level",
    "substantially repeat an admitted fact",
    "substantially repeats section",
    "needs one publishable, non-redundant claim",
    "needs at least two supported facts",
    "names a source file as a subsystem",
    "exceeds the editorial section budget",
    "exceeds the editorial claim budget",
    "exceeds the per-section claim budget",
)


_NARRATIVE_CALLABLE_KINDS = frozenset({"function", "method"})
_NARRATIVE_TYPE_KINDS = frozenset(
    {
        "class",
        "enum",
        "impl",
        "interface",
        "object",
        "struct",
        "trait",
    }
)
_GENERIC_PAGE_TERMS = frozenset(
    {
        "code",
        "component",
        "components",
        "data",
        "process",
        "processing",
        "representation",
        "source",
        "structure",
        "symbol",
        "symbols",
        "system",
    }
)
_OVERVIEW_SYMBOL_ROLE_WEIGHTS = {
    "main": 16,
    "run": 15,
    "serve": 14,
    "page": 14,
    "start": 13,
    "dispatch": 12,
    "query": 12,
    "request": 12,
    "resolve": 12,
    "route": 12,
    "search": 12,
    "handle": 11,
    "register": 11,
    "index": 10,
    "compile": 9,
    "generate": 12,
    "invoke": 12,
    "build": 8,
    "create": 7,
    "load": 7,
}


@contextmanager
def _bounded_generation_lock(lock: Any):
    """Acquire one process-local generation lock with a bounded wait.

    A successful acquire is the ownership linearization point; timeout leaves
    the current owner untouched. Nested acquisition order is outline/page-local
    before store, then page-evidence before global retrieval. Citation-only work
    starts at store, then follows page-evidence before retrieval. No caller
    acquires these locks in reverse order.
    """

    if not lock.acquire(timeout=_GENERATION_LOCK_TIMEOUT_SECONDS):
        raise WikiGenerationBusyError("Wiki generation lock wait timed out")
    try:
        yield
    finally:
        lock.release()


def _narrative_relation_endpoint(
    node: Dict[str, Any],
    *,
    allow_private: bool = False,
) -> bool:
    """Reject graph nodes whose inferred kind overstates a field or constant."""

    kind = str(node.get("kind") or "").lower()
    label = str(node.get("label") or node.get("short") or "")
    symbol = label.rsplit(":", 1)[-1].strip()
    leaf = symbol.removesuffix("()").rsplit(".", 1)[-1]
    if not allow_private and leaf.startswith("_") and not leaf.startswith("__"):
        return False
    if kind in _NARRATIVE_CALLABLE_KINDS:
        return symbol.endswith(")")
    if kind in _NARRATIVE_TYPE_KINDS:
        return bool(symbol and not re.fullmatch(r"[A-Z][A-Z0-9_]*", symbol))
    return False


def _overview_symbol_role_score(name: str) -> int:
    terminal = re.split(r"[:.]", name or "")[-1].split("(", 1)[0]
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", terminal).lower()
    tokens = re.findall(r"[a-z0-9]+", separated)
    normalized_tokens = list(tokens)
    for token in tokens:
        for suffix in ("ers", "ing", "ed", "er", "s"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 4:
                normalized_tokens.append(token[: -len(suffix)])
                break
    return max(
        (_OVERVIEW_SYMBOL_ROLE_WEIGHTS.get(token, 0) for token in normalized_tokens),
        default=0,
    )


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "page"


def _lang(file: str) -> str:
    return _EXT_LANG.get((file or "").rsplit(".", 1)[-1].lower(), "")


def _path_prefixes(path: str) -> List[str]:
    """``a/b/c.py`` -> ``a/b/c.py``, ``a/b``, ``a``: deepest first."""

    parts = path.strip("/").split("/")
    return ["/".join(parts[:n]) for n in range(len(parts), 0, -1)]


def _short_endpoint(endpoint: str) -> str:
    """``path/to/file.py:Thing.run()`` as a reader names it: ``Thing.run()``."""

    return (endpoint or "").rsplit(":", 1)[-1].strip() or endpoint


def _without_import_block(lines: List[str]) -> List[str]:
    """A file's lines after its docstring, imports and blank lines."""

    rest = list(lines)
    if rest and re.match(r"^\s*[rRuU]?(\"\"\"|\'\'\')", rest[0]):
        quote = re.match(r"^\s*[rRuU]?(\"\"\"|\'\'\')", rest[0]).group(1)
        closed = rest[0].count(quote) >= 2
        rest = rest[1:]
        while rest and not closed:
            closed = quote in rest[0]
            rest = rest[1:]
    skipping = re.compile(r"^\s*($|#|import\s|from\s+\S+\s+import\b)")
    depth = 0
    while rest and (depth or skipping.match(rest[0])):
        depth = max(depth + rest[0].count("(") - rest[0].count(")"), 0)
        rest = rest[1:]
    return rest


def _first_docstring_line(code: str) -> str:
    """The first line of a definition's own docstring, or ``""``."""

    match = re.search(
        r"^\s*(?:[rRuU]?)(\"\"\"|\'\'\')\s*(.*?)\s*(?:\1|$)",
        "\n".join((code or "").splitlines()[:8]),
        re.MULTILINE,
    )
    line = match.group(2).strip() if match else ""
    # A whole first sentence; not a field list (":param x:") or a cut line.
    if line.startswith((":", "@", "Args", "Parameters")) or not line.endswith("."):
        return ""
    return line if len(line.split()) >= 3 else ""


def _canonical_symbol(value: str) -> str:
    """Identity of a symbol across retrieval routes.

    The same definition reaches evidence under different spellings depending on
    which index found it -- a sparse hit names it ``path/to/file.ts:thing()``
    while a dense hit names it ``thing``. Strip the path qualifier and the
    argument list so the two collapse onto one identity.
    """

    name = (value or "").strip().rsplit(":", 1)[-1].strip()
    return re.sub(r"\([^)]*\)$", "", name).strip().casefold()


def _link_evidence_markers(markdown: str) -> str:
    """Turn plain evidence markers into links to the page evidence ledger."""

    return re.sub(
        r"\[((?:E|R|D)\d+)\](?!\()",
        lambda match: f"[{match.group(1)}](#evidence-{match.group(1)})",
        markdown,
    )


def _clean_markdown(markdown: str) -> str:
    """Remove a model-added outer Markdown fence without touching code blocks."""

    cleaned = (markdown or "").strip()
    match = re.fullmatch(r"```(?:markdown|md)?\s*\n([\s\S]*?)\n```", cleaned)
    return match.group(1).strip() if match else cleaned


def _prepare_evidence_content(file: str, content: str, limit: int = 1800) -> str:
    """Remove README chrome and truncate evidence at a natural boundary."""

    text = (content or "").strip()
    if os.path.basename(file).lower().startswith("readme"):
        text = re.sub(r"<!--[\s\S]*?-->", "", text)
        closing_div = re.search(r"</div\s*>", text, flags=re.IGNORECASE)
        if closing_div is not None:
            body = text[closing_div.end() :].strip()
            if len(body) >= 80:
                text = body
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
        text = re.sub(r"<img\b[^>]*>", "", text, flags=re.IGNORECASE)
        text = re.sub(r"</?[^>]+>", "\n", text)
        text = html.unescape(text)
        text = re.sub(r"(?m)^\s*(?:[·|]|\s)+\s*$", "", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if len(text) <= limit:
        return text
    prefix = text[:limit]
    minimum = int(limit * 0.6)
    boundaries = [
        prefix.rfind("\n\n"),
        max(
            (match.end() for match in re.finditer(r"[.!?](?=\s|$)", prefix)),
            default=-1,
        ),
        prefix.rfind("\n"),
    ]
    boundary = max((value for value in boundaries if value >= minimum), default=-1)
    return prefix[:boundary].rstrip() if boundary >= 0 else prefix.rstrip()


def _prune_uncited_blocks(markdown: str) -> str:
    """Drop unsupported prose blocks after a model repair attempt."""

    kept = []
    for block in re.split(r"\n\s*\n", markdown.strip()):
        stripped = block.strip()
        if (
            not stripped
            or stripped.startswith("#")
            # A fenced block is a diagram or a code excerpt; it states its
            # sources in the caption that follows, not inside the fence.
            or stripped.startswith("```")
            # A link list points at other pages of this wiki, which are named
            # rather than cited.
            or all(
                line.lstrip().startswith(("-", "*"))
                for line in stripped.splitlines()
                if line.strip()
            )
            or re.search(r"\[((?:E|R|D)\d+)\]", stripped)
            or len(re.sub(r"[`*_[\]()#>-]", "", stripped).strip()) < 40
        ):
            kept.append(stripped)
    return "\n\n".join(block for block in kept if block)


def _remove_orphan_headings(markdown: str) -> str:
    """Remove headings whose section contains no surviving prose."""

    blocks = [
        block.strip()
        for block in re.split(r"\n\s*\n", markdown.strip())
        if block.strip()
    ]
    heading_levels = []
    for block in blocks:
        match = re.match(r"^(#{1,6})\s+\S", block)
        heading_levels.append(len(match.group(1)) if match else None)

    kept = []
    for index, block in enumerate(blocks):
        level = heading_levels[index]
        if level is None:
            kept.append(block)
            continue
        has_content = False
        for later_index in range(index + 1, len(blocks)):
            later_level = heading_levels[later_index]
            if later_level is not None and later_level <= level:
                break
            if later_level is None:
                has_content = True
                break
        if has_content:
            kept.append(block)
    return "\n\n".join(kept)


def _format_supported_literals(text: str) -> str:
    """Render quoted commands, paths, and identifiers as inline code."""

    literal_re = re.compile(r"(?P<quote>['\"])(?P<value>[^'\"\n]{1,160})(?P=quote)")
    context_terms = re.compile(
        r"\b(class|command|directory|endpoint|file|flag|function|index|method|"
        r"module|option|path|profile|route|symbol|type|variable|view)\b",
        re.IGNORECASE,
    )

    def replace(match: re.Match[str]) -> str:
        value = match.group("value").strip()
        if not value or "`" in value:
            return match.group(0)
        before = text[max(0, match.start() - 28) : match.start()]
        after = text[match.end() : match.end() + 20]
        structural = any(marker in value for marker in ("/", "\\", ".", "_", "://"))
        contextual = bool(context_terms.search(before) or context_terms.search(after))
        if structural or contextual:
            return f"`{value}`"
        return match.group(0)

    return literal_re.sub(replace, text)


def _compact_overview_identifiers(text: str) -> str:
    """Hide source-path qualification that citations already communicate."""

    def replace(match: re.Match[str]) -> str:
        value = match.group("value")
        source, separator, symbol = value.rpartition(":")
        if not separator or not symbol:
            return match.group(0)
        if "/" not in source and not re.search(
            r"\.(?:py|go|rs|ts|tsx|js|jsx|c|h|cc|cpp|java|rb|php|cs|kt|kts)$",
            source,
            flags=re.IGNORECASE,
        ):
            return match.group(0)
        return f"`{symbol}`"

    return re.sub(r"`(?P<value>[^`\n]+)`", replace, text)


_CLAIM_SUPPORT_STOPWORDS = frozenset(
    {
        "based",
        "build",
        "builder",
        "builders",
        "builds",
        "call",
        "calls",
        "class",
        "code",
        "component",
        "create",
        "creates",
        "function",
        "handle",
        "handles",
        "initialize",
        "initializes",
        "invoke",
        "invokes",
        "maintain",
        "maintains",
        "manage",
        "manages",
        "method",
        "object",
        "objects",
        "perform",
        "performs",
        "process",
        "processes",
        "provided",
        "repository",
        "responsible",
        "retrieve",
        "retrieves",
        "return",
        "returns",
        "source",
        "specified",
        "system",
        "use",
        "used",
        "uses",
        "using",
        "value",
        "values",
        "various",
    }
)


def _normalized_support_terms(text: str) -> set[str]:
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text or "")
    expanded = expanded.replace("_", " ")
    terms = _prose_terms(expanded)
    normalized = set()
    for term in terms:
        if term in _CLAIM_SUPPORT_STOPWORDS:
            continue
        value = term
        if value.endswith("ies") and len(value) > 4:
            value = value[:-3] + "y"
        elif value.endswith(("sses", "xes", "zes", "ches", "shes")):
            value = value[:-2]
        elif value.endswith("ing") and len(value) >= 7:
            value = value[:-3]
        elif value.endswith("ed") and len(value) >= 6:
            value = value[:-2]
        elif value.endswith("s") and not value.endswith("ss") and len(value) >= 5:
            value = value[:-1]
        if (
            len(value) >= 4
            and len(value) >= 2
            and value[-1] == value[-2]
            and value[-1] not in "aeiou"
        ):
            value = value[:-1]
        if value.endswith("e") and len(value) >= 5:
            value = value[:-1]
        if value not in _CLAIM_SUPPORT_STOPWORDS:
            normalized.add(value)
    return normalized


def _claim_has_local_support(
    statement: str,
    evidence: Sequence[EvidenceItem],
) -> bool:
    """Require concrete prose terms to occur in the evidence it cites."""

    prose = re.sub(r"`[^`\n]+`", " ", statement or "")
    claim_terms = _normalized_support_terms(prose)
    if not claim_terms:
        return True
    source_terms = _normalized_support_terms(
        "\n".join(f"{item.symbol}\n{item.content}" for item in evidence)
    )
    required = min(2, len(claim_terms))
    return len(claim_terms & source_terms) >= required


def _is_evidence_provenance_claim(
    statement: str,
    evidence: Sequence[EvidenceItem],
) -> bool:
    """Accept fallback claims that restate exact EvidenceItem metadata."""

    match = re.fullmatch(
        r"\s*`(?P<symbol>[^`\n]+)`\s+is indexed from\s+"
        r"`(?P<file>[^`\n]+)`(?:\s+at lines\s+\d+(?:-\d+)?)?\.?\s*",
        statement or "",
        re.IGNORECASE,
    )
    if not match:
        return False
    symbol = match.group("symbol").strip()
    file = match.group("file").strip().replace("\\", "/").lstrip("./")
    return any(
        item.symbol == symbol and item.file.replace("\\", "/").lstrip("./") == file
        for item in evidence
    )


def _method_owner_generalizations(
    statement: str,
    evidence: Sequence[EvidenceItem],
) -> List[EvidenceItem]:
    """Return method items used to claim uncited owner-class behavior."""

    statement_identifiers = {
        re.sub(r"\([^)]*\)$", "", item.strip()).lower()
        for item in re.findall(r"`([^`\n]+)`", statement or "")
    }
    class_symbols = {
        re.sub(
            r"\([^)]*\)$",
            "",
            item.symbol.rsplit(":", 1)[-1],
        ).lower()
        for item in evidence
        if item.kind == "class"
    }
    generalizations = []
    for item in evidence:
        if item.kind != "method":
            continue
        method_symbol = re.sub(
            r"\([^)]*\)$",
            "",
            item.symbol.rsplit(":", 1)[-1],
        ).lower()
        if "." not in method_symbol:
            continue
        owner = method_symbol.rsplit(".", 1)[0]
        if (
            owner in statement_identifiers
            and method_symbol not in statement_identifiers
            and owner not in class_symbols
        ):
            generalizations.append(item)
    return generalizations


def _normalize_callable_command_labels(
    statement: str,
    evidence: Sequence[EvidenceItem],
) -> str:
    """Replace model callable labels with the kind recorded in source."""

    def recorded_label(identifier: str) -> str:
        leaf = re.sub(
            r"\([^)]*\)$",
            "",
            identifier.rsplit(":", 1)[-1],
        ).rsplit(
            ".", 1
        )[-1]
        kinds = {
            item.kind.lower()
            for item in evidence
            if item.kind.lower() in {"class", "function", "method"}
            and re.sub(
                r"\([^)]*\)$",
                "",
                item.symbol.rsplit(":", 1)[-1],
            ).rsplit(
                ".", 1
            )[-1]
            == leaf
        }
        if not kinds:
            return ""
        return next(iter(kinds)) if len(kinds) == 1 else "callable"

    def replace_command(match: re.Match[str]) -> str:
        identifier = match.group("identifier")
        label = recorded_label(identifier)
        return f"{label} `{identifier}`" if label else match.group(0)

    normalized = re.sub(
        r"\bcommand\s+`(?P<identifier>[^`\n]+)`",
        replace_command,
        statement,
        flags=re.IGNORECASE,
    )

    def replace_postpositive(match: re.Match[str]) -> str:
        identifier = match.group("identifier")
        label = recorded_label(identifier)
        return f"`{identifier}` {label}" if label else match.group(0)

    return re.sub(
        r"`(?P<identifier>[^`\n]+)`\s+(?:class|function|method)\b",
        replace_postpositive,
        normalized,
        flags=re.IGNORECASE,
    )


def _supported_thesis(
    thesis: Any,
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> tuple[str, list[str]] | None:
    """Return a thesis only when its cited source supports the concrete claim."""

    if not isinstance(thesis, dict):
        return None
    statement = re.sub(r"\s+", " ", str(thesis.get("statement") or "")).strip()
    allowed = {item.id for item in evidence} | {item.id for item in relations}
    ids = [str(item) for item in thesis.get("evidence") or [] if str(item) in allowed]
    cited_evidence = [item for item in evidence if item.id in ids]
    cited_relations = [item for item in relations if item.id in ids]
    if not statement or not cited_evidence:
        return None
    statement = _normalize_callable_command_labels(statement, cited_evidence)
    if len(re.findall(r"[.!?](?=\s|$)", statement)) > 1:
        return None
    if not _claim_has_local_support(statement, cited_evidence):
        return None
    if _method_owner_generalizations(statement, cited_evidence):
        return None
    candidate = f"{statement.rstrip('.')}." + "".join(f" [{item}]" for item in ids)
    report = grounding_report(candidate, cited_evidence, cited_relations)
    if any(
        report[key]
        for key in (
            "unknown_citations",
            "unknown_files",
            "unsupported_identifiers",
            "promotional_phrases",
        )
    ):
        return None
    return statement, ids


def _supported_framing_statements(
    statements: Sequence[Any],
    raw_ids: Sequence[Any],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> tuple[list[str], list[str]]:
    """Admit reader-facing framing with the same source checks as claims.

    Purpose text, scan-table rows, and section leads are model-authored facts,
    even though they are not part of ``sections[].claims``.  Treating an
    existing evidence id as sufficient let invented identifiers and marketing
    language bypass the claim admission path.
    """

    evidence_by_id = {item.id: item for item in evidence}
    relations_by_id = {item.id: item for item in relations}
    ids = [
        str(item)
        for item in raw_ids
        if str(item) in evidence_by_id or str(item) in relations_by_id
    ]
    cited_evidence = [evidence_by_id[item] for item in ids if item in evidence_by_id]
    cited_relations = [relations_by_id[item] for item in ids if item in relations_by_id]
    if not cited_evidence:
        return [], []

    admitted: list[str] = []
    for raw in statements:
        statement = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not statement:
            continue
        statement = _normalize_callable_command_labels(statement, cited_evidence)
        if not _claim_has_local_support(
            statement, cited_evidence
        ) or _method_owner_generalizations(statement, cited_evidence):
            continue
        candidate = (
            _format_supported_literals(statement).rstrip(".")
            + "."
            + "".join(f" [{item}]" for item in ids)
        )
        report = grounding_report(candidate, cited_evidence, cited_relations)
        if any(
            report[key]
            for key in (
                "unknown_citations",
                "unknown_files",
                "unsupported_identifiers",
                "promotional_phrases",
            )
        ):
            continue
        admitted.append(statement)
    return admitted, ids


def _supported_story_question(
    question: Any,
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> tuple[str, list[str]] | None:
    """Admit one concrete, cited question without treating it as a claim."""

    if not isinstance(question, dict):
        return None
    statement = re.sub(r"\s+", " ", str(question.get("statement") or "")).strip()
    if (
        not statement.endswith("?")
        or statement.count("?") != 1
        or _sentence_boundary_count(statement) != 1
    ):
        return None

    evidence_by_id = {item.id: item for item in evidence}
    relations_by_id = {item.id: item for item in relations}
    ids = [
        str(item)
        for item in question.get("evidence") or []
        if str(item) in evidence_by_id or str(item) in relations_by_id
    ]
    cited_evidence = [evidence_by_id[item] for item in ids if item in evidence_by_id]
    cited_relations = [relations_by_id[item] for item in ids if item in relations_by_id]
    if not cited_evidence:
        return None

    statement = _normalize_callable_command_labels(statement, cited_evidence)
    support_probe = re.sub(
        r"^(?:how|why|what|where|when|which)\s+(?:(?:does|do|is|are|can|will)\s+)?",
        "",
        statement.rstrip("?"),
        flags=re.IGNORECASE,
    )
    if not _claim_has_local_support(
        support_probe, cited_evidence
    ) or _method_owner_generalizations(statement, cited_evidence):
        return None
    candidate = statement + "".join(f" [{item}]" for item in ids)
    report = grounding_report(candidate, cited_evidence, cited_relations)
    if any(
        report[key]
        for key in (
            "unknown_citations",
            "unknown_files",
            "unsupported_identifiers",
            "promotional_phrases",
        )
    ):
        return None
    return statement, ids


def _admit_story(
    rendered: dict[str, Any],
    sections: Sequence[dict[str, Any]],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Validate story framing and order surviving sections by its beats."""

    raw_story = rendered.get("story")
    if not isinstance(raw_story, dict):
        return list(sections), None

    def title_key(value: Any) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip().casefold()

    sections_by_title = {
        title_key(section.get("title")): section for section in sections
    }
    ordered_sections: list[dict[str, Any]] = []
    admitted_beats: list[dict[str, Any]] = []
    used: set[str] = set()
    for raw_beat in raw_story.get("beats") or []:
        if not isinstance(raw_beat, dict):
            continue
        key = title_key(raw_beat.get("section"))
        section = sections_by_title.get(key)
        if section is None or key in used:
            continue
        used.add(key)
        ordered_sections.append(section)
        role = str(raw_beat.get("role") or "").strip().casefold()
        if role not in STORY_BEAT_ROLES:
            role = "mechanism"
        beat: dict[str, Any] = {
            "section": str(section.get("title") or "").strip(),
            "role": role,
        }

        # The first beat opens the story; later beats need a supported bridge
        # from what the reader just learned.  A malformed bridge is omitted and
        # made visible by the story quality report rather than rendered.
        transition = raw_beat.get("transition")
        if admitted_beats and isinstance(transition, dict):
            statements, ids = _supported_framing_statements(
                [transition.get("statement")],
                transition.get("evidence") or [],
                evidence,
                relations,
            )
            statement = statements[0] if statements else ""
            if statement and is_interaction_claim(statement):
                cited = {str(item) for item in ids}
                flow_supported = any(
                    item.id in cited and relation_matches_claim(statement, item)
                    for item in relations
                ) or any(
                    item.id in cited and evidence_matches_claim(statement, item)
                    for item in evidence
                )
                if not flow_supported:
                    statement = ""
            if statement and _sentence_boundary_count(statement) <= 1:
                section_statements = [
                    str(item)
                    for item in (section.get("lead") or {}).get("statements") or []
                ] + [
                    str(claim.get("statement") or "")
                    for claim in section.get("claims") or []
                ]
                if not any(
                    _substantially_repeats(statement, existing)
                    for existing in section_statements
                ):
                    beat["transition"] = {
                        "statement": statement,
                        "evidence": ids,
                    }
        admitted_beats.append(beat)

    ordered_sections.extend(
        section for section in sections if title_key(section.get("title")) not in used
    )
    story: dict[str, Any] = {
        "version": STORY_SCHEMA_VERSION,
        "origin": str(raw_story.get("origin") or "planned"),
        "beats": admitted_beats,
    }
    question = _supported_story_question(
        raw_story.get("reader_question"), evidence, relations
    )
    if question is not None:
        statement, ids = question
        story["reader_question"] = {"statement": statement, "evidence": ids}
    return ordered_sections, story


def _substantially_repeats(candidate: str, existing: str) -> bool:
    """Mirror the published-page redundancy rule before rendering prose."""

    candidate_terms = _redundancy_terms(candidate)
    existing_terms = _redundancy_terms(existing)
    smaller = min(len(candidate_terms), len(existing_terms))
    if smaller < 5:
        return False
    candidate_subject = _leading_code_subject(candidate)
    existing_subject = _leading_code_subject(existing)
    if candidate_subject and existing_subject and candidate_subject != existing_subject:
        return False
    return len(candidate_terms & existing_terms) / smaller >= 0.7


def _section_markdown(title: str, parts: Sequence[str]) -> str:
    return "\n\n".join([f"## {title}", *parts])


def _drop_duplicate_framing(
    title: str,
    parts: Sequence[str],
    framing_parts: Sequence[str],
) -> List[str]:
    """Remove framing paragraphs that the duplicate-block gate would reject.

    A part is dropped only when its presence adds a duplicate pair, judged
    by the same ``duplicate_prose_blocks`` rule the quality report applies,
    so the renderer and the gate cannot disagree about what repeats.
    """

    kept = list(parts)
    for framing in framing_parts:
        if framing not in kept:
            continue
        without = [part for part in kept if part != framing]
        with_pairs = len(_duplicate_prose_blocks(_section_markdown(title, kept)))
        without_pairs = len(_duplicate_prose_blocks(_section_markdown(title, without)))
        if with_pairs > without_pairs:
            kept = without
            continue
        # A transition that says what the next paragraph is about to say adds
        # nothing, even when the two are worded too differently to be duplicates.
        following = next((part for part in without if part not in framing_parts), "")
        framing_terms = _prose_terms(framing)
        if (
            len(framing_terms) >= 5
            and len(framing_terms & _prose_terms(following)) / len(framing_terms) >= 0.5
        ):
            kept = without
    return kept


def _admissible_excerpt_caption(
    title: str,
    parts: Sequence[str],
    captions: Sequence[str],
) -> str:
    """Pick the first excerpt caption that does not restate the section's prose.

    The ``why`` a plan gives for an excerpt is often the claim above it said
    again, and even ``Source excerpt from `a_b_c`.`` shares its identifier's
    words with a claim about that symbol. The sentence-redundancy and
    duplicate-block gates measure exactly that, so they decide here: a caption
    that would add a redundant pair or a duplicate block yields to the next,
    plainer candidate.
    """

    if not captions:
        return ""
    baseline = _section_markdown(title, parts)
    redundant_before = len(
        _section_sentence_redundancy_report(baseline)["redundant_sentence_pairs"]
    )
    duplicates_before = len(_duplicate_prose_blocks(baseline))
    for caption in captions:
        candidate = _section_markdown(title, [*parts, caption])
        redundant_after = len(
            _section_sentence_redundancy_report(candidate)["redundant_sentence_pairs"]
        )
        if redundant_after > redundant_before:
            continue
        if len(_duplicate_prose_blocks(candidate)) > duplicates_before:
            continue
        return caption
    return captions[-1]


def _framing_repeats_claim(framing: str, claim: str) -> bool:
    """Detect a transition that merely previews the claim below it."""

    if _substantially_repeats(framing, claim):
        return True
    framing_identifiers = {
        re.sub(r"\(.*\)$", "", item).casefold()
        for item in re.findall(r"`([^`\n]+)`", framing)
    }
    claim_identifiers = {
        re.sub(r"\(.*\)$", "", item).casefold()
        for item in re.findall(r"`([^`\n]+)`", claim)
    }
    if not framing_identifiers.intersection(claim_identifiers):
        return False
    framing_terms = _redundancy_terms(framing)
    claim_terms = _redundancy_terms(claim)
    smaller = min(len(framing_terms), len(claim_terms))
    return smaller >= 4 and len(framing_terms & claim_terms) / smaller >= 0.5


def _hard_plan_warnings(warnings: Sequence[str]) -> List[str]:
    """Return diagnostics that represent unsupported or incomplete facts."""

    return [
        warning
        for warning in warnings
        if not warning.startswith(_SOFT_PLAN_WARNING_PREFIXES)
    ]


def _composition_plan_warnings(warnings: Sequence[str]) -> List[str]:
    """Diagnostics about how the page is organised, not whether it is true."""

    return [
        warning
        for warning in warnings
        if any(marker in warning for marker in _COMPOSITION_PLAN_WARNING_MARKERS)
    ]


def _blocking_plan_warnings(warnings: Sequence[str]) -> List[str]:
    """Diagnostics that must stop a page from being published as written."""

    composition = set(_composition_plan_warnings(warnings))
    return [
        warning
        for warning in _hard_plan_warnings(warnings)
        if warning not in composition
    ]


def _plan_repair_limit(warnings: Sequence[str]) -> int:
    """Return the useful repair budget for the current diagnostics.

    Unsupported facts may need more than one structural correction. Pure
    composition feedback gets one chance: repeatedly asking a model to
    reorganise already-grounded prose is expensive and rarely changes whether
    the page is safe to publish.
    """

    if _blocking_plan_warnings(warnings):
        return _MAX_PLAN_REPAIRS
    if _composition_plan_warnings(warnings):
        return _MAX_COMPOSITION_PLAN_REPAIRS
    return 0


def _plan_repair_score(
    plan: dict[str, Any],
    warnings: Sequence[str],
) -> tuple[int, int, int, int, int, int, int]:
    """Rank admitted plans without rewarding an overfilled Overview."""

    sections = plan.get("sections") or []
    claims = [claim for section in sections for claim in section.get("claims") or []]
    roles = {
        str(claim.get("role") or infer_claim_role(str(claim.get("statement") or "")))
        for claim in claims
    }
    overview_feedback = any(warning.startswith("Overview") for warning in warnings)
    editorial_excess = 0
    if overview_feedback:
        editorial_excess = (
            max(0, len(sections) - _OVERVIEW_MAX_SECTIONS)
            + max(0, len(claims) - _OVERVIEW_MAX_CLAIMS)
            + sum(
                max(
                    0,
                    len(section.get("claims") or []) - _OVERVIEW_MAX_CLAIMS_PER_SECTION,
                )
                for section in sections
            )
        )
    return (
        int(not bool(sections)),
        len(_blocking_plan_warnings(warnings)),
        editorial_excess,
        len(warnings),
        -min(len(roles), 6),
        (
            abs(min(len(sections), _OVERVIEW_MAX_SECTIONS) - _OVERVIEW_MIN_SECTIONS)
            if overview_feedback
            else -min(len(sections), 5)
        ),
        (
            -min(len(claims), _OVERVIEW_MAX_CLAIMS)
            if overview_feedback
            else -min(len(claims), 12)
        ),
    )


def _condense_relation_free_overview(
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Keep one admitted boundary fact per overview topic without relations."""

    condensed = copy.deepcopy(plan)
    role_priority = {
        "flow": 0,
        "contract": 1,
        "responsibility": 2,
        "purpose": 3,
        "entry": 4,
        "component": 5,
    }
    for section in condensed.get("sections") or []:
        claims = list(section.get("claims") or [])
        if len(claims) < 2:
            continue

        def rank(claim: dict[str, Any]) -> tuple[int, int, int, int, int]:
            statement = str(claim.get("statement") or "")
            density = _narrative_density_report(statement)
            role = str(claim.get("role") or infer_claim_role(statement))
            return (
                int(bool(density["catalog_sentence_count"])),
                int(not is_interaction_claim(statement)),
                role_priority.get(role, 6),
                -len(_redundancy_terms(statement)),
                -len(statement),
            )

        section["claims"] = [min(claims, key=rank)]
    return condensed


def _apply_overview_editorial_budget(plan: dict[str, Any]) -> dict[str, Any]:
    """Compile an Overview down to one readable, source-backed argument.

    Planning may inspect broad evidence, but publication is deliberately
    selective.  This deterministic pass is the last line of defence against a
    model turning the repository outline into a symbol inventory.
    """

    concise = copy.deepcopy(plan)
    concise.pop("purpose", None)
    concise.pop("map", None)
    if concise.get("see_also"):
        concise["see_also"] = list(concise["see_also"])[:2]

    raw_sections = [
        section
        for section in concise.get("sections") or []
        if isinstance(section, dict) and section.get("claims")
    ]
    story = concise.get("story") or {}
    beats = {
        re.sub(r"\s+", " ", str(beat.get("section") or "")).strip().casefold(): beat
        for beat in story.get("beats") or []
        if isinstance(beat, dict)
    }
    story_role_priority = {
        "entry": 0,
        "mechanism": 1,
        "handoff": 1,
        "decision": 2,
        "outcome": 2,
        "boundary": 3,
        "orientation": 4,
    }
    claim_role_priority = {
        "flow": 0,
        "rationale": 1,
        "responsibility": 2,
        "contract": 3,
        "entry": 4,
        "purpose": 5,
        "component": 6,
    }

    def claim_rank(claim: dict[str, Any]) -> tuple[int, int, int]:
        statement = str(claim.get("statement") or "")
        role = str(claim.get("role") or infer_claim_role(statement))
        return (
            claim_role_priority.get(role, 7),
            int(not is_interaction_claim(statement)),
            -len(_redundancy_terms(statement)),
        )

    if len(raw_sections) > _OVERVIEW_MAX_SECTIONS:
        keep = {0, len(raw_sections) - 1}

        def section_rank(index: int) -> tuple[int, int, int, int]:
            section = raw_sections[index]
            title = re.sub(r"\s+", " ", str(section.get("title") or "")).strip()
            beat = beats.get(title.casefold()) or {}
            claims = list(section.get("claims") or [])
            best_claim = min(
                (claim_rank(claim) for claim in claims),
                default=(7, 1, 0),
            )
            return (
                story_role_priority.get(str(beat.get("role") or ""), 5),
                best_claim[0],
                best_claim[1],
                index,
            )

        candidates = sorted(
            (index for index in range(1, len(raw_sections) - 1)),
            key=section_rank,
        )
        keep.update(candidates[: max(0, _OVERVIEW_MAX_SECTIONS - len(keep))])
        raw_sections = [
            section for index, section in enumerate(raw_sections) if index in keep
        ]

    prepared_sections: list[dict[str, Any]] = []
    ranked_claims: list[list[tuple[int, dict[str, Any]]]] = []
    for section in raw_sections:
        prepared = copy.deepcopy(section)
        prepared.pop("excerpt", None)
        # The thesis and reader question already orient the landing page, while
        # transitions connect later beats. A separate lead sentence in every
        # section repeats the claim that follows and makes concise plans feel
        # longer than they are.
        prepared.pop("lead", None)
        claims = list(prepared.get("claims") or [])
        ranked_claims.append(
            sorted(enumerate(claims), key=lambda item: claim_rank(item[1]))
        )
        prepared_sections.append(prepared)

    selected: list[set[int]] = [set() for _ in prepared_sections]
    for section_index, candidates in enumerate(ranked_claims):
        if candidates:
            selected[section_index].add(candidates[0][0])
    remaining_budget = max(
        0,
        _OVERVIEW_MAX_CLAIMS - sum(len(items) for items in selected),
    )
    optional_claims = sorted(
        (
            (*claim_rank(claim), section_index, claim_index)
            for section_index, claims in enumerate(ranked_claims)
            for claim_index, claim in claims
            if claim_index not in selected[section_index]
        )
    )
    for *_rank, section_index, claim_index in optional_claims:
        if remaining_budget <= 0:
            break
        if len(selected[section_index]) >= _OVERVIEW_MAX_CLAIMS_PER_SECTION:
            continue
        selected[section_index].add(claim_index)
        remaining_budget -= 1

    final_sections = []
    for section_index, section in enumerate(prepared_sections):
        claims = list(section.get("claims") or [])
        section["claims"] = [
            claim
            for index, claim in enumerate(claims)
            if index in selected[section_index]
        ]
        if section["claims"]:
            final_sections.append(section)
    concise["sections"] = final_sections
    return concise


def _merge_fact_plans(
    base: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """Merge complementary admitted facts without replacing prior progress."""

    merged = copy.deepcopy(base)
    if not merged.get("thesis") and candidate.get("thesis"):
        merged["thesis"] = copy.deepcopy(candidate["thesis"])
    # A repair pass may be the first attempt that produced usable framing or a
    # scan table; keep it rather than losing it to the earlier plan.
    for key in (
        "story",
        "purpose",
        "map",
        "flow",
        "journey",
        "architecture",
        "see_also",
    ):
        if not merged.get(key) and candidate.get(key):
            merged[key] = copy.deepcopy(candidate[key])

    sections = merged.setdefault("sections", [])
    for incoming in candidate.get("sections") or []:
        incoming_title = re.sub(
            r"\s+",
            " ",
            str(incoming.get("title") or ""),
        ).strip()
        if not incoming_title:
            continue
        incoming_terms = _prose_terms(incoming_title)
        target = next(
            (
                section
                for section in sections
                if str(section.get("title") or "").strip().casefold()
                == incoming_title.casefold()
            ),
            None,
        )
        if target is None and incoming_terms:
            for section in sections:
                section_terms = _prose_terms(str(section.get("title") or ""))
                if (
                    section_terms
                    and len(section_terms & incoming_terms)
                    / min(len(section_terms), len(incoming_terms))
                    >= 0.6
                ):
                    target = section
                    break
        if target is None:
            if len(sections) >= 5:
                continue
            target = {"title": incoming_title, "claims": []}
            sections.append(target)

        claims = target.setdefault("claims", [])
        for claim in incoming.get("claims") or []:
            if len(claims) >= 3:
                break
            statement = re.sub(
                r"\s+",
                " ",
                str(claim.get("statement") or ""),
            ).strip()
            if not statement:
                continue
            role = str(claim.get("role") or infer_claim_role(statement))
            terms = _redundancy_terms(statement)
            duplicate = False
            for index, existing in enumerate(claims):
                existing_statement = re.sub(
                    r"\s+",
                    " ",
                    str(existing.get("statement") or ""),
                ).strip()
                existing_role = str(
                    existing.get("role") or infer_claim_role(existing_statement)
                )
                existing_terms = _redundancy_terms(existing_statement)
                semantic_duplicate = bool(
                    terms
                    and existing_terms
                    and len(terms & existing_terms)
                    / min(len(terms), len(existing_terms))
                    >= 0.8
                )
                if (
                    existing_statement.casefold() == statement.casefold()
                    or semantic_duplicate
                ):
                    duplicate = True
                    if existing_role == "component" and role != "component":
                        claims[index] = copy.deepcopy(claim)
                    break
            if not duplicate:
                claims.append(copy.deepcopy(claim))
    return merged


def _supplement_topic_relation_flows(
    meta: Dict[str, Any],
    plan: dict[str, Any],
    relations: Sequence[RelationItem],
    evidence: Sequence[EvidenceItem] = (),
) -> dict[str, Any]:
    """Align callable evidence on detail pages without polluting Overview."""

    if not relations:
        return plan

    supplemented = copy.deepcopy(plan)
    sections = supplemented.setdefault("sections", [])

    # The Overview owns a semantic architecture model. Raw callable handoffs
    # are inputs to that synthesis, not a second path visualization or an
    # interaction inventory alongside it.
    if meta.get("id") == "overview":
        for section in sections:
            section["claims"] = [
                claim
                for claim in section.get("claims") or []
                if str(claim.get("role") or "") != "flow"
            ]
        supplemented.pop("flow", None)
        supplemented.pop("journey", None)
        return supplemented

    def endpoint_symbol(endpoint: str) -> str:
        return endpoint.rsplit(":", 1)[-1].strip()

    def normalized_symbol(value: str) -> str:
        return re.sub(r"\([^)]*\)$", "", value.strip()).casefold()

    def canonical_relation_claim(
        statement: str,
        relation: RelationItem,
    ) -> Optional[str]:
        if relation_matches_claim(statement, relation):
            return statement
        if not is_interaction_claim(statement):
            return None

        identifiers = list(re.finditer(r"`([^`\n]+)`", statement))
        source = normalized_symbol(endpoint_symbol(relation.source))
        target = normalized_symbol(endpoint_symbol(relation.target))
        source_leaf = source.rsplit(".", 1)[-1]
        target_leaf = target.rsplit(".", 1)[-1]
        source_matches = [
            match
            for match in identifiers
            if normalized_symbol(match.group(1)) in {source, source_leaf}
        ]
        target_matches = [
            match
            for match in identifiers
            if normalized_symbol(match.group(1)) in {target, target_leaf}
        ]
        pair = next(
            (
                (source_match, target_match)
                for source_match in source_matches
                for target_match in target_matches
                if source_match.start() < target_match.start()
            ),
            None,
        )
        if pair is None:
            return None

        replacements = (
            (pair[0].start(1), pair[0].end(1), endpoint_symbol(relation.source)),
            (pair[1].start(1), pair[1].end(1), endpoint_symbol(relation.target)),
        )
        canonical = statement
        for start, end, replacement in sorted(replacements, reverse=True):
            canonical = canonical[:start] + replacement + canonical[end:]
        return canonical if relation_matches_claim(canonical, relation) else None

    for section in sections:
        for claim in section.get("claims") or []:
            statement = str(claim.get("statement") or "")
            matches = [
                (relation, canonical)
                for relation in relations
                if (canonical := canonical_relation_claim(statement, relation))
                is not None
            ]
            if len(matches) != 1:
                continue
            relation, canonical = matches[0]
            claim["statement"] = canonical
            claim["role"] = "flow"
            claim["evidence"] = list(
                dict.fromkeys(
                    [
                        *[str(item) for item in claim.get("evidence") or []],
                        relation.id,
                    ]
                )
            )

    if meta.get("id") != "overview":
        covered_relations = {
            str(item)
            for section in sections
            for claim in section.get("claims") or []
            if str(claim.get("role") or "") == "flow"
            for item in claim.get("evidence") or []
            if str(item).startswith("R")
        }
        if covered_relations:
            return supplemented

        evidence_by_id = {item.id: item for item in evidence}
        candidates = []
        for relation in relations:
            source = endpoint_symbol(relation.source)
            target = endpoint_symbol(relation.target)
            if not source.endswith("()") or not target.endswith("()"):
                continue
            source_file = AgentWiki._norm_hint_path(relation.source.split(":", 1)[0])
            target_file = AgentWiki._norm_hint_path(relation.target.split(":", 1)[0])
            for section_index, section in enumerate(sections):
                section_files = {
                    AgentWiki._norm_hint_path(evidence_by_id[item].file)
                    for claim in section.get("claims") or []
                    for item in claim.get("evidence") or []
                    if item in evidence_by_id
                }
                score = 2 * int(source_file in section_files) + int(
                    target_file in section_files
                )
                if score:
                    candidates.append((score, -section_index, relation, section))
        if not candidates:
            return supplemented
        _, _, relation, section = max(
            candidates,
            key=lambda item: (item[0], item[1], item[2].id),
        )
        claims = section.setdefault("claims", [])
        flow = {
            "role": "flow",
            "statement": (
                f"`{endpoint_symbol(relation.source)}` calls "
                f"`{endpoint_symbol(relation.target)}`"
            ),
            "evidence": [relation.id],
        }
        if len(claims) < 3:
            claims.append(flow)
        else:
            replaceable = next(
                (
                    index
                    for index, existing in enumerate(claims)
                    if str(existing.get("role") or "") == "component"
                ),
                None,
            )
            if replaceable is not None:
                claims[replaceable] = flow
        return supplemented

    return supplemented


def _relation_backed_recovery_plan(
    meta: Dict[str, Any],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> dict[str, Any]:
    """Build a minimal readable plan from fully evidenced call endpoints."""

    def endpoint_symbol(endpoint: str) -> str:
        return endpoint.rsplit(":", 1)[-1].strip()

    def symbol_leaf(symbol: str) -> str:
        value = re.sub(r"\([^)]*\)$", "", symbol.strip()).casefold()
        return re.split(r"::|\.", value)[-1]

    evidence_by_leaf: dict[str, list[str]] = {}
    for item in evidence:
        leaf = symbol_leaf(item.symbol.rsplit(":", 1)[-1])
        if leaf:
            evidence_by_leaf.setdefault(leaf, []).append(item.id)

    claims: list[dict[str, Any]] = []
    for relation in relations:
        source = endpoint_symbol(relation.source)
        target = endpoint_symbol(relation.target)
        source_ids = evidence_by_leaf.get(symbol_leaf(source), [])
        target_ids = evidence_by_leaf.get(symbol_leaf(target), [])
        if (
            not source.endswith("()")
            or not target.endswith("()")
            or not source_ids
            or not target_ids
        ):
            continue
        claims.append(
            {
                "role": "flow",
                "statement": f"`{source}` calls `{target}`",
                "evidence": list(
                    dict.fromkeys([relation.id, *source_ids, *target_ids])
                ),
            }
        )
        if len(claims) >= 3:
            break

    if not claims or not evidence:
        return {}
    plan = {
        "thesis": {
            "statement": str(meta.get("summary") or "").strip(),
            "evidence": [evidence[0].id],
        },
        "sections": [{"title": "Verified call path", "claims": claims}],
    }
    plan = _normalize_plan_support(plan, evidence, relations)
    return _renderable_plan(plan, evidence, relations)


def _renderable_plan(
    plan: dict[str, Any],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> dict[str, Any]:
    """Return the exact supported plan consumed by rendering and quality gates."""

    rendered = copy.deepcopy(plan)
    allowed = {item.id for item in evidence} | {item.id for item in relations}
    admitted_thesis = _supported_thesis(
        rendered.get("thesis"),
        evidence,
        relations,
    )
    if admitted_thesis is not None:
        thesis_statement, thesis_ids = admitted_thesis
        rendered["thesis"] = {
            "statement": thesis_statement,
            "evidence": thesis_ids,
        }
        intro = _format_supported_literals(thesis_statement).rstrip(".") + "."
    else:
        readme_intro = _readme_intro(list(evidence))
        intro = readme_intro[0] if readme_intro is not None else ""
    intro_terms = _prose_terms(intro)

    # Framing and the scan table are grounded like any claim: a statement or row
    # that cites nothing admissible is dropped rather than rendered unsupported.
    purpose = rendered.get("purpose") or {}
    purpose_statements, purpose_ids = _supported_framing_statements(
        purpose.get("statements") or [],
        purpose.get("evidence") or [],
        evidence,
        relations,
    )
    if intro:
        purpose_statements = [
            statement
            for statement in purpose_statements
            if not _substantially_repeats(statement, intro)
        ]
    if purpose_statements and purpose_ids:
        rendered["purpose"] = {
            "statements": purpose_statements[:3],
            "evidence": purpose_ids,
        }
    else:
        rendered.pop("purpose", None)

    rendered_map = []
    for row in rendered.get("map") or []:
        concern = re.sub(r"\s+", " ", str(row.get("concern") or "")).strip()
        entity = re.sub(r"\s+", " ", str(row.get("entity") or "")).strip()
        admitted, ids = _supported_framing_statements(
            [f"{concern}: {entity}"],
            row.get("evidence") or [],
            evidence,
            relations,
        )
        if not concern or not entity or not admitted or not ids:
            continue
        rendered_map.append({"concern": concern, "entity": entity, "evidence": ids})
    # A two-row table is not worth the chrome; below that, prose carries it.
    if len(rendered_map) >= 3:
        rendered["map"] = rendered_map[:6]
    else:
        rendered.pop("map", None)

    # Every diagram edge must be proven by the evidence id attached to that
    # exact step. Seeing both endpoint names somewhere in the repository does
    # not establish a relationship between them.
    flow = rendered.get("flow") or {}
    if flow:
        evidence_by_id = {item.id: item for item in evidence}
        relations_by_id = {item.id: item for item in relations}

        def endpoint_key(endpoint: str) -> str:
            name = endpoint.strip().strip("`").strip()
            name = re.sub(r":\d+(?:-\d+)?$", "", name)
            name = re.sub(r"\([^)]*\)$", "", name).strip()
            return re.split(r"::|\.", name)[-1].casefold()

        def admitted_step(step: dict[str, Any]) -> dict[str, Any] | None:
            source = str(step.get("from") or "").strip()
            target = str(step.get("to") or "").strip()
            if not source or not target or endpoint_key(source) == endpoint_key(target):
                return None
            statement = f"`{source.strip('`')}` calls `{target.strip('`')}`"
            supported_ids = []
            for raw_id in step.get("evidence") or []:
                item_id = str(raw_id)
                source_item = evidence_by_id.get(item_id)
                relation = relations_by_id.get(item_id)
                if source_item is not None and evidence_matches_claim(
                    statement,
                    source_item,
                ):
                    supported_ids.append(item_id)
                elif relation is not None and (
                    endpoint_key(source) == endpoint_key(relation.source)
                    and endpoint_key(target) == endpoint_key(relation.target)
                ):
                    supported_ids.append(item_id)
            if not supported_ids:
                return None
            return {**step, "evidence": supported_ids}

        steps = [
            admitted
            for step in flow.get("steps") or []
            if (admitted := admitted_step(step)) is not None
        ]

        # A flow is a directed path, not merely a weakly connected set. Pick the
        # longest simple directed path from the admitted edges and drop a lone
        # arrow rather than presenting it as a lifecycle.
        best_path: List[dict[str, Any]] = []

        def visit(
            path: List[dict[str, Any]],
            used_edges: set[int],
            seen_nodes: set[str],
        ) -> None:
            nonlocal best_path
            if len(path) > len(best_path):
                best_path = list(path)
            target = endpoint_key(str(path[-1].get("to") or ""))
            for index, candidate in enumerate(steps):
                if index in used_edges:
                    continue
                source = endpoint_key(str(candidate.get("from") or ""))
                next_target = endpoint_key(str(candidate.get("to") or ""))
                if source != target or next_target in seen_nodes:
                    continue
                visit(
                    [*path, candidate],
                    {*used_edges, index},
                    {*seen_nodes, next_target},
                )

        for index, step in enumerate(steps):
            source = endpoint_key(str(step.get("from") or ""))
            target = endpoint_key(str(step.get("to") or ""))
            visit([step], {index}, {source, target})
        steps = best_path
        if len(steps) >= 2:
            rendered["flow"] = {**flow, "steps": steps}
        else:
            rendered.pop("flow", None)

    # A journey stage is admitted like a claim: the named entity must be a
    # supported identifier and the sentence must be borne out by its citation.
    journey = rendered.get("journey") or {}
    if journey:
        admitted_stages = []
        seen_entities: set[str] = set()
        for stage in journey.get("stages") or []:
            entity = str(stage.get("stage") or "").strip().strip("`").strip()
            statement = re.sub(r"\s+", " ", str(stage.get("statement") or "")).strip()
            ids = [
                str(item)
                for item in stage.get("evidence") or []
                if str(item) in allowed
            ]
            cited_evidence = [item for item in evidence if item.id in ids]
            if (
                not entity
                or not statement
                or not ids
                or entity.casefold() in seen_entities
            ):
                continue
            if describes_private_entry(f"`{entity}`", role="entry"):
                continue
            candidate = (
                f"`{entity}`: "
                + _format_supported_literals(statement).rstrip(".")
                + "."
                + "".join(f" [{item}]" for item in ids)
            )
            report = grounding_report(candidate, evidence, relations)
            if any(
                report[key]
                for key in (
                    "unknown_citations",
                    "unknown_files",
                    "unsupported_identifiers",
                    "promotional_phrases",
                )
            ):
                continue
            if cited_evidence and not _claim_has_local_support(
                statement,
                cited_evidence,
            ):
                continue
            seen_entities.add(entity.casefold())
            admitted_stages.append(
                {"stage": entity, "statement": statement, "evidence": ids}
            )
        if len(admitted_stages) >= 3:
            rendered["journey"] = {
                "title": str(journey.get("title") or "").strip(),
                "stages": admitted_stages[:6],
            }
        else:
            rendered.pop("journey", None)

    rendered_sections = []
    for section in rendered.get("sections") or []:
        rendered_claims = []
        for claim in section.get("claims") or []:
            statement = re.sub(
                r"\s+",
                " ",
                str(claim.get("statement") or ""),
            ).strip()
            ids = [
                str(item)
                for item in claim.get("evidence") or []
                if str(item) in allowed
            ]
            if not statement or not ids:
                continue
            cited_evidence = [item for item in evidence if item.id in ids]
            statement = _normalize_callable_command_labels(
                statement,
                cited_evidence,
            )
            role = str(claim.get("role") or infer_claim_role(statement))
            if (
                role != "flow"
                and cited_evidence
                and not _claim_has_local_support(statement, cited_evidence)
                and not _is_evidence_provenance_claim(statement, cited_evidence)
            ):
                continue
            statement_terms = _prose_terms(statement)
            if (
                intro_terms
                and len(statement_terms) >= 4
                and len(statement_terms & intro_terms) / len(statement_terms) >= 0.8
            ):
                continue
            candidate = (
                _format_supported_literals(statement).rstrip(".")
                + "."
                + "".join(f" [{item}]" for item in ids)
            )
            report = grounding_report(candidate, evidence, relations)
            if any(
                report[key]
                for key in (
                    "unknown_citations",
                    "unknown_files",
                    "unsupported_identifiers",
                    "promotional_phrases",
                )
            ):
                continue
            rendered_claim = copy.deepcopy(claim)
            rendered_claim["statement"] = statement
            rendered_claim["evidence"] = ids
            rendered_claim["role"] = role
            rendered_claims.append(rendered_claim)
        deduplicated_claims = []
        for claim in rendered_claims:
            statement = str(claim.get("statement") or "")
            subject = _leading_code_subject(statement)
            terms = _redundancy_terms(statement)
            duplicate_index = None
            for index, existing in enumerate(deduplicated_claims):
                existing_statement = str(existing.get("statement") or "")
                existing_subject = _leading_code_subject(existing_statement)
                existing_terms = _redundancy_terms(existing_statement)
                smaller = min(len(terms), len(existing_terms))
                contained = (
                    len(terms & existing_terms) / smaller if smaller >= 5 else 0.0
                )
                if subject and subject == existing_subject and contained >= 0.7:
                    duplicate_index = index
                    break
            if duplicate_index is None:
                deduplicated_claims.append(claim)
                continue
            existing = deduplicated_claims[duplicate_index]
            existing_terms = _redundancy_terms(str(existing.get("statement") or ""))
            role_priority = {
                "flow": 0,
                "rationale": 1,
                "contract": 2,
                "responsibility": 3,
                "entry": 4,
                "purpose": 5,
                "component": 6,
            }
            candidate_score = (
                len(terms),
                -role_priority.get(str(claim.get("role") or ""), 7),
            )
            existing_score = (
                len(existing_terms),
                -role_priority.get(str(existing.get("role") or ""), 7),
            )
            if candidate_score > existing_score:
                deduplicated_claims[duplicate_index] = claim
        if deduplicated_claims:
            rendered_section = copy.deepcopy(section)
            rendered_section["claims"] = deduplicated_claims
            lead = rendered_section.get("lead") or {}
            lead_statements, lead_ids = _supported_framing_statements(
                lead.get("statements") or [],
                lead.get("evidence") or [],
                evidence,
                relations,
            )
            claim_statements = [
                str(claim.get("statement") or "") for claim in deduplicated_claims
            ]
            distinct_leads: list[str] = []
            for statement in lead_statements:
                if any(
                    _substantially_repeats(statement, other)
                    for other in (*claim_statements, *distinct_leads)
                ):
                    continue
                distinct_leads.append(statement)
            if distinct_leads and lead_ids:
                rendered_section["lead"] = {
                    "statements": distinct_leads,
                    "evidence": lead_ids,
                }
            else:
                rendered_section.pop("lead", None)
            rendered_sections.append(rendered_section)
    # Models commonly allocate the same high-level fact to several Overview
    # topics.  Per-section de-duplication above cannot catch that, and the
    # resulting page reads like a repeated symbol inventory even though every
    # sentence is individually grounded.  Keep the first distinct claim and
    # section globally, using the same conservative overlap floor as the
    # reader-facing quality report.  Distinct code subjects remain distinct
    # even when their surrounding workflow vocabulary is similar.
    distinct_sections = []
    admitted_claims: list[str] = []
    intro_subject = _leading_code_subject(intro)
    prior_sections: list[tuple[set[str], set[str]]] = (
        [(intro_terms, {intro_subject} if intro_subject else set())]
        if len(intro_terms) >= 6
        else []
    )
    for section in rendered_sections:
        distinct_claims = []
        for claim in section.get("claims") or []:
            statement = str(claim.get("statement") or "")
            terms = _redundancy_terms(statement)
            subject = _leading_code_subject(statement)
            duplicate = False
            for admitted in admitted_claims:
                admitted_terms = _redundancy_terms(admitted)
                smaller = min(len(terms), len(admitted_terms))
                admitted_subject = _leading_code_subject(admitted)
                if (
                    smaller >= 6
                    and len(terms & admitted_terms) / smaller >= 0.85
                    and not (
                        subject and admitted_subject and subject != admitted_subject
                    )
                ):
                    duplicate = True
                    break
            if not duplicate:
                distinct_claims.append(claim)
        if not distinct_claims:
            continue

        rendered_section = copy.deepcopy(section)
        rendered_section["claims"] = distinct_claims
        claim_statements = [
            str(claim.get("statement") or "") for claim in distinct_claims
        ]
        lead = rendered_section.get("lead") or {}
        lead_statements = [
            str(statement)
            for statement in lead.get("statements") or []
            if str(statement).strip()
        ]
        lead_statements = [
            statement
            for statement in lead_statements
            if not any(
                _substantially_repeats(statement, admitted)
                for admitted in (*admitted_claims, *claim_statements)
            )
        ]
        if lead_statements and lead.get("evidence"):
            rendered_section["lead"] = {
                "statements": lead_statements,
                "evidence": list(lead.get("evidence") or []),
            }
        else:
            rendered_section.pop("lead", None)

        section_terms = set().union(
            *(
                _prose_terms(statement)
                for statement in (*lead_statements, *claim_statements)
            )
        )
        section_subjects = {
            subject
            for statement in (*lead_statements, *claim_statements)
            if (subject := _leading_code_subject(statement))
        }
        repeats_prior_section = any(
            min(len(section_terms), len(prior_terms)) >= 6
            and len(section_terms & prior_terms)
            / min(len(section_terms), len(prior_terms))
            >= 0.8
            and not (
                section_subjects
                and prior_subjects
                and section_subjects.isdisjoint(prior_subjects)
            )
            for prior_terms, prior_subjects in prior_sections
        )
        if repeats_prior_section:
            continue
        distinct_sections.append(rendered_section)
        admitted_claims.extend(claim_statements)
        if section_terms:
            prior_sections.append((section_terms, section_subjects))
    distinct_sections, story = _admit_story(
        rendered,
        distinct_sections,
        evidence,
        relations,
    )
    rendered["sections"] = distinct_sections
    if story is not None:
        rendered["story"] = story
    else:
        rendered.pop("story", None)
    return rendered


_HANDOFF_LABEL_LEAD_RE = re.compile(
    r"^(?:,?\s*(?:to|so that|in order to|which|that|and then|then|before|after|"
    r"when|once|so)\s+)",
    re.IGNORECASE,
)


def _handoff_label(statement: str) -> str:
    """Pull the "what moves or why" clause out of a relation-backed claim.

    ``A() calls B() to adjust the method for the redirect`` keeps ``adjust the
    method for the redirect``; a bare ``A() calls B()`` keeps nothing. The
    clause was admitted with the claim, so it adds no fact.
    """

    match = re.match(r"^\s*`[^`\n]+`[^`\n]*`[^`\n]+`\s*(.*)$", statement or "")
    if not match:
        return ""
    clause = _HANDOFF_LABEL_LEAD_RE.sub("", match.group(1).strip())
    clause = clause.rstrip(".").strip()
    if not clause or len(clause) > 96 or "`" in clause:
        return ""
    return clause[0].lower() + clause[1:]


def _interaction_row(relation: RelationItem, label: str = "") -> str:
    """Render one graph edge as ``- src → tgt: label [R#]`` with code spans."""

    def leaf(endpoint: str) -> str:
        return endpoint.rsplit(":", 1)[-1].strip()

    row = f"- `{leaf(relation.source)}` → `{leaf(relation.target)}`"
    if label:
        row += f": {label}"
    return f"{row} [{relation.id}]"


def _excerpt_focus_terms(section: dict[str, Any], why: str = "") -> set[str]:
    """Identifier leaves and content words a section's claims mention."""

    texts = [why]
    for claim in section.get("claims") or []:
        texts.append(str(claim.get("statement") or ""))
    lead = section.get("lead") or {}
    texts.extend(str(item) for item in lead.get("statements") or [])
    terms: set[str] = set()
    for text in texts:
        for span in re.findall(r"`([^`\n]+)`", text):
            leaf = re.sub(r"\([^)]*\)$", "", span.strip()).rsplit(":", 1)[-1]
            leaf = re.split(r"::|\.", leaf)[-1].strip()
            if len(leaf) >= 3:
                terms.add(leaf.casefold())
        prose = re.sub(r"`[^`\n]+`", " ", text)
        for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", prose):
            lowered = word.casefold()
            if lowered not in _EXCERPT_STOPWORDS:
                terms.add(lowered)
    return terms


_EXCERPT_STOPWORDS = frozenset(
    {
        "that",
        "this",
        "with",
        "from",
        "when",
        "then",
        "into",
        "each",
        "which",
        "their",
        "there",
        "these",
        "those",
        "also",
        "only",
        "before",
        "after",
        "returns",
        "return",
        "calls",
        "call",
        "uses",
        "used",
        "value",
        "values",
        "object",
        "method",
        "function",
        "class",
        "true",
        "false",
        "none",
        "self",
        "will",
        "than",
        "them",
        "over",
        "through",
        "where",
        "while",
        "because",
        "otherwise",
        "whether",
        "would",
        "should",
        "could",
    }
)


def _excerpt_window(
    content: str,
    focus_terms: set[str],
    *,
    max_lines: int = _MAX_EXCERPT_LINES,
) -> tuple[list[str], list[int]]:
    """Pick the lines that carry a section's idea, not the top of the body.

    The window with the most lines mentioning a focus term wins; ties prefer
    the earliest window so a signature stays visible when nothing is named.
    The returned line numbers (1-based within the window) are the lines that
    mention a focus term, for the renderer to mark.
    """

    lines = [
        line.rstrip()
        for line in (content or "").splitlines()
        if line.strip() and not line.strip().startswith("…")
    ]
    if not lines:
        return [], []

    def hits(line: str) -> bool:
        lowered = line.casefold()
        return any(term in lowered for term in focus_terms)

    scores = [1 if focus_terms and hits(line) else 0 for line in lines]
    if len(lines) <= max_lines:
        window = lines
        offset = 0
    else:
        best_offset = 0
        best_score = -1
        for offset in range(0, len(lines) - max_lines + 1):
            score = sum(scores[offset : offset + max_lines])
            # Keep the definition line in view when the best window is close.
            if offset <= 2:
                score += 0.5
            if score > best_score:
                best_offset, best_score = offset, score
        offset = best_offset
        window = lines[offset : offset + max_lines]
    marked = [index + 1 for index, line in enumerate(window) if scores[offset + index]][
        :6
    ]
    return window, marked


_ADDS_OPTIONS = re.compile(
    r"\.add_argument\(|ArgumentParser\(|@click\.option\(|typer\.Option\("
)


def _option_parser(
    item: EvidenceItem, evidence: Sequence[EvidenceItem]
) -> EvidenceItem:
    """The function that defines a command's options, in place of one calling it.

    "Using it" shows how to start a command; ``main()`` that only calls
    ``parse_args()`` shows a bare ``def main():``. Prefer a parser in the same
    file, and keep *item* when it defines options itself or none is found.
    """

    if _ADDS_OPTIONS.search(item.content or ""):
        return item
    parsers = [
        other
        for other in evidence
        if other.id.startswith("E") and _ADDS_OPTIONS.search(other.content or "")
    ]
    same_file = [other for other in parsers if other.file == item.file]
    return (same_file or [item])[0]


def _caption_fits_window(why: str, item: EvidenceItem, window: Sequence[str]) -> bool:
    """Whether a "what to notice" note talks only about the lines shown.

    A note checked against the whole body could point at a retry counter the
    excerpt cut off; the reader then looks for lines that are not there.
    """

    shown = "\n".join(window)
    lowered = shown.casefold()
    own = item.symbol.rsplit(":", 1)[-1].casefold()
    for span in re.findall(r"`([^`\n]+)`", why):
        leaf = re.sub(r"\([^)]*\)$", "", span.strip()).rsplit(":", 1)[-1]
        leaf = re.split(r"::|\.", leaf)[-1].strip().casefold()
        if len(leaf) >= 3 and leaf not in lowered and leaf not in own:
            return False
    return _claim_has_local_support(why, [dataclasses.replace(item, content=shown)])


def _symbol_owner(symbol: str) -> str:
    """``pkg/agents.py:Agent.run()`` -> ``Agent``; ``""`` for a free function."""

    name = re.sub(r"\([^)]*\)$", "", symbol.rsplit(":", 1)[-1])
    return name.rsplit(".", 1)[0] if "." in name else ""


def _is_own_private_method(symbol: str, caller: str) -> bool:
    """Whether *symbol* is a private method of *caller*'s own class.

    The main path skips private helpers, but ``Agent.run()`` handing its work
    to ``self._run_stream()`` is the implementation itself, not a helper beside
    the path; without it the path wanders off into whatever public call
    ``run()`` makes next.
    """

    owner = _symbol_owner(symbol)
    leaf = re.sub(r"\([^)]*\)$", "", symbol.rsplit(":", 1)[-1]).rsplit(".", 1)[-1]
    return bool(owner) and leaf.startswith("_") and owner == _symbol_owner(caller)


def _same_definition(item: EvidenceItem, file: str, span: Sequence[int]) -> bool:
    """Whether evidence holds exactly one recorded definition (0-based span)."""

    return (
        item.file.replace("\\", "/") == file
        and item.start_line == span[0] + 1
        and item.end_line == span[1] + 1
    )


def _journey_starts_at(
    journey: Mapping[str, Any],
    evidence: Sequence[EvidenceItem],
    doors: set[str],
) -> bool:
    """Whether a model-chosen journey begins in one of the README's doors.

    True when there are no doors to hold it to. The first stage counts as
    starting there when any evidence it cites lives in a door file.
    """

    if not doors:
        return True
    stages = [stage for stage in journey.get("stages") or [] if isinstance(stage, dict)]
    if not stages:
        return True
    files = {item.id: item.file.replace("\\", "/") for item in evidence}
    cited = [files.get(str(item), "") for item in stages[0].get("evidence") or []]
    return any(file in doors for file in cited)


def _journey_flow(journey: Any) -> dict[str, Any] | None:
    """Express the recorded journey as flow steps for the visual fallback.

    Each hop is cited by the relation that reached the next stage, so the
    flow contract validates against the page's own evidence.
    """

    if not isinstance(journey, dict):
        return None
    stages = [
        stage
        for stage in journey.get("stages") or []
        if isinstance(stage, dict) and str(stage.get("stage") or "").strip()
    ]
    steps = []
    for previous, current in zip(stages, stages[1:], strict=False):
        if current.get("relation"):
            evidence = [str(current["relation"])]
        else:
            evidence = [str(item) for item in current.get("evidence") or []]
        if not evidence:
            continue
        steps.append(
            {
                "from": f"`{previous['stage']}`",
                "to": f"`{current['stage']}`",
                "label": "",
                "evidence": evidence,
            }
        )
    if len(steps) < 2:
        return None
    return {"title": str(journey.get("title") or "").strip(), "steps": steps}


def _journey_from_path(
    entry_path: Sequence[dict[str, Any]],
    narration: Mapping[str, str],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> dict[str, Any] | None:
    """Admit one sentence per recorded stage; fall back to its call site."""

    by_id = {item.id: item for item in evidence}
    relation_ids = {item.id for item in relations}
    stages: list[dict[str, Any]] = []
    for index, step in enumerate(entry_path):
        item = by_id.get(str(step.get("evidence") or ""))
        if item is None:
            continue
        leaf = item.symbol.rsplit(":", 1)[-1].strip()
        # The hop that reached this stage, kept so the visual fallback can
        # cite each arrow by its recorded call site.
        incoming = str(step.get("relation") or "")
        reached_by = {"relation": incoming} if incoming in relation_ids else {}
        statement = re.sub(r"\s+", " ", str(narration.get(item.id) or "")).strip()
        statement = statement.rstrip(".")
        admitted = False
        if statement and _claim_has_local_support(statement, [item]):
            candidate = (
                f"`{leaf}`: " + _format_supported_literals(statement) + f". [{item.id}]"
            )
            report = grounding_report(candidate, evidence, relations)
            admitted = not any(
                report[key]
                for key in (
                    "unknown_citations",
                    "unknown_files",
                    "unsupported_identifiers",
                    "promotional_phrases",
                )
            )
        if admitted:
            stages.append(
                {
                    "stage": leaf,
                    "statement": statement,
                    "evidence": [item.id],
                    **reached_by,
                }
            )
            continue
        following = entry_path[index + 1] if index + 1 < len(entry_path) else None
        relation_id = str((following or {}).get("relation") or "")
        if following is not None and relation_id in relation_ids:
            next_leaf = str(following.get("symbol") or "").rsplit(":", 1)[-1]
            stages.append(
                {
                    "stage": leaf,
                    "statement": f"hands off to `{next_leaf}`",
                    "evidence": [relation_id],
                    **reached_by,
                }
            )
        else:
            # The last stage has no outgoing hop; the hop that reached it is
            # the recorded fact to cite.
            previous = entry_path[index - 1] if index > 0 else None
            if previous is not None and incoming in relation_ids:
                prev_leaf = str(previous.get("symbol") or "").rsplit(":", 1)[-1]
                stages.append(
                    {
                        "stage": leaf,
                        "statement": f"receives the work from `{prev_leaf}`",
                        "evidence": [incoming],
                        "relation": incoming,
                    }
                )
    if len(stages) < 3:
        return None
    first = stages[0]["stage"]
    last = stages[-1]["stage"]
    return {"title": f"From `{first}` to `{last}`", "stages": stages[:6]}


def _owning_topic(
    files: Sequence[str],
    topics: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the outline area whose files include one of ``files``."""

    normalized = [file.replace("\\", "/").lstrip("./") for file in files if file]
    for topic in topics:
        topic_files = {
            str(item).replace("\\", "/").lstrip("./")
            for item in topic.get("files") or []
        }
        if any(file in topic_files for file in normalized):
            return topic
    return None


def _subsystem_table(overview_context: dict[str, Any]) -> str:
    """Render top-level areas as compact navigation, never a second architecture."""

    def cell(value: Any) -> str:
        return re.sub(r"\s+", " ", str(value or "")).replace("|", "\\|").strip()

    links = []
    for topic in overview_context.get("topics") or []:
        page_id = str(topic.get("id") or "").strip()
        title = cell(topic.get("title"))
        if not page_id or not title:
            continue
        links.append(f"- [{title}](?p={page_id})")
    if not links:
        return ""
    return "\n".join(links[:8])


def _without_path_only_sections(plan: dict[str, Any]) -> dict[str, Any]:
    """Drop Overview sections that only list calls the main path already draws.

    The last section stays when nothing else would, because a page needs one.
    """

    sections = plan.get("sections") or []
    kept = [
        section
        for section in sections
        if any(
            str(claim.get("role") or "") != "flow"
            for claim in section.get("claims") or []
        )
    ]
    if not kept or len(kept) == len(sections):
        return plan
    return {**plan, "sections": kept}


# Calls can be written without parentheses in these languages, so a line without
# them says nothing either way.
_CALLS_WITHOUT_PARENS = frozenset({".rb", ".kt", ".kts", ".swift", ".scala", ".lua"})
# A test marked where it is defined: ``#[test]``, ``#[tokio::test]``,
# ``#[cfg(test)]`` or a pytest decorator.
_TEST_MARKER_LINES = 12
# A README word steers a hop only to a callee with this much behind it.
# A main path reaches into the system: at least one call it makes leads on
# to this many functions within two hops.
_MIN_PATH_REACH = 10
_README_WORD_MIN_REACH = 10
_TEST_MARKER_RE = re.compile(
    r"#\[(?:[\w:]+::)?test\b|#\[cfg\(test\)\]|^\s*@pytest\.", re.MULTILINE
)


def _line_invokes(line: str, target_label: str) -> bool:
    """Return whether a source line calls ``target_label``, not just names it.

    The index records references, and a callback handed to another function
    is one. A call is the target's name followed by parentheses, allowing for
    generics. A constructor is called through its class's name.
    """

    name = re.sub(r"\([^)]*\)$", "", target_label.rsplit(":", 1)[-1]).strip()
    parts = name.split(".")
    leaf = parts[-1]
    if leaf in {"__init__", "__new__"} and len(parts) >= 2:
        leaf = parts[-2]
    if not leaf:
        return False
    return bool(
        re.search(
            rf"(?<![\w]){re.escape(leaf)}\s*(?:::)?(?:<[^<>()]*>)?\s*\(",
            line,
        )
    )


def _starts_with_code(text: str) -> bool:
    return re.sub(r"^[\s*_>#-]+", "", text).startswith("`")


def _without_repeated_subject(statement: str, entity: str) -> str:
    """Drop a stage sentence's leading subject when its row already names it."""

    match = re.match(rf"^`?{re.escape(entity)}`?\s+(\S.*)$", statement, flags=re.DOTALL)
    if match is None:
        return statement
    rest = match.group(1)
    return rest[:1].upper() + rest[1:]


def _fact_plan_markdown(
    plan: dict[str, Any],
    evidence: List[EvidenceItem],
    relations: List[RelationItem],
    *,
    concise_overview: bool = False,
    overview_context: dict[str, Any] | None = None,
) -> str:
    """Render an admitted fact plan as citation-stable Markdown.

    ``overview_context`` carries the deterministic skeleton of a landing page:
    the outline's top-level areas (with their files) and the manifest entry
    points. The journey links each stage to the area that owns its source.
    """

    finalized_story = copy.deepcopy(plan.get("story") or {})
    plan = _renderable_plan(plan, evidence, relations)
    if concise_overview:
        plan = _apply_overview_editorial_budget(plan)
        current_story = plan.setdefault("story", {})
        prior_question = finalized_story.get("reader_question") or {}
        prior_ids = [str(item) for item in prior_question.get("evidence") or []]
        allowed_ids = {item.id for item in (*evidence, *relations)}
        if (
            finalized_story.get("version") == STORY_SCHEMA_VERSION
            and finalized_story.get("origin") in {"planned", "mixed"}
            and not current_story.get("reader_question")
            and str(prior_question.get("statement") or "").strip().endswith("?")
            and prior_ids
            and set(prior_ids) <= allowed_ids
        ):
            # The runtime plan has already admitted this question once. Keep it
            # when a second renderer-normalization pass cannot re-prove a
            # repository-level synthesis from any one evidence body.
            current_story["reader_question"] = copy.deepcopy(prior_question)

    def display_statement(value: Any) -> str:
        rendered = _format_supported_literals(str(value or ""))
        return _compact_overview_identifiers(rendered) if concise_overview else rendered

    intro: tuple[str, list[str]] | None = None
    admitted_thesis = _supported_thesis(
        plan.get("thesis"),
        evidence,
        relations,
    )
    if admitted_thesis is not None:
        statement, ids = admitted_thesis
        intro = (display_statement(statement).rstrip(".") + ".", ids)
    if intro is None:
        readme_intro = _readme_intro(evidence)
        if readme_intro is not None:
            intro = (readme_intro[0], [readme_intro[1]])
    story = plan.get("story") or {}
    # What this area is for comes first and needs no heading of its own: a
    # reader who has not seen the codebase should learn it before any symbols.
    # The story's reader question stays in the plan, where it steers the
    # argument. Printed on the page it only repeated the opening sentence.
    purpose_block = ""
    moved_thesis = ""
    purpose = {} if concise_overview else plan.get("purpose") or {}
    purpose_statements = [str(item).strip() for item in purpose.get("statements") or []]
    purpose_statements = [item for item in purpose_statements if item]
    purpose_ids = [str(item) for item in purpose.get("evidence") or []]
    if purpose_statements:
        sentences = [
            display_statement(item).rstrip(".") + "." for item in purpose_statements
        ]
        # The purpose explains the thesis for a newcomer; a sentence that only
        # says the thesis (or an earlier purpose sentence) again is dropped.
        # Of two that repeat each other, keep one that stands on its own.
        kept: List[str] = []
        for item in sorted(
            sentences, key=lambda text: bool(LEANS_ON_EARLIER_SENTENCE.match(text))
        ):
            if intro is not None and _restates(item, intro[0]):
                continue
            if any(_restates(item, other) for other in kept):
                continue
            kept.append(item)
        sentences = [item for item in sentences if item in kept]
        # A sentence with no code at all opens best; failing that, one that does
        # not lead with an identifier still beats a thesis that does. Either way
        # it must make sense first, so a later "It also ..." cannot open a page.
        openers = [
            item for item in sentences if not LEANS_ON_EARLIER_SENTENCE.match(item)
        ]
        plain_opening = next((item for item in openers if "`" not in item), None)
        if plain_opening is None and intro and _starts_with_code(intro[0]):
            plain_opening = next(
                (item for item in openers if not _starts_with_code(item)), None
            )
        if (
            intro is not None
            and "`" in intro[0]
            and plain_opening is not None
            and purpose_ids
        ):
            # Open on the plain statement; the thesis follows as the argument,
            # still cited by its own evidence.
            sentences.remove(plain_opening)
            moved_thesis = f"{intro[0]} " + " ".join(f"[{item}]" for item in intro[1])
            intro = (plain_opening, purpose_ids)
        purpose_block = " ".join(sentences)
        if purpose_block and purpose_ids:
            purpose_block += " " + " ".join(f"[{item}]" for item in purpose_ids)
        if moved_thesis:
            purpose_block = f"{moved_thesis} {purpose_block}".strip()

    # Mermaid node ids must be opaque; the labels carry the real names.
    flow_block = ""
    flow_title = "How it fits together"
    flow = {} if concise_overview else plan.get("flow") or {}
    if flow.get("steps"):
        node_ids: dict[str, str] = {}

        def node_id(label: str) -> str:
            key = label.strip().strip("`").strip()
            if key not in node_ids:
                node_ids[key] = f"n{len(node_ids)}"
            return node_ids[key]

        lines = ["```mermaid", "flowchart LR"]
        edges = []
        for step in flow["steps"]:
            src = str(step.get("from") or "").strip().strip("`")
            tgt = str(step.get("to") or "").strip().strip("`")
            label = re.sub(r'["\n|]', " ", str(step.get("label") or "")).strip()
            sid, tid = node_id(src), node_id(tgt)
            edges.append((sid, tid, label))
        for name, ident in node_ids.items():
            safe = re.sub(r'["\n|]', " ", name)
            # Mermaid needs the label in literal double quotes, so build it
            # rather than let a repr choose the quoting.
            lines.append("  " + ident + '["' + safe + '"]')
        for sid, tid, label in edges:
            lines.append(
                f"  {sid} -->|{label}| {tid}" if label else f"  {sid} --> {tid}"
            )
        lines.append("```")
        caption_ids: List[str] = []
        for step in flow["steps"]:
            for item in step.get("evidence") or []:
                if item not in caption_ids:
                    caption_ids.append(str(item))
        flow_title = str(flow.get("title") or "").strip() or flow_title
        if caption_ids:
            # The fence is stripped before the prose checks run, so the caption
            # is where this block states its sources.
            lines.append("")
            # Reader-facing words only: "admitted" and "handoff" are names
            # from this pipeline, not from the repository.
            lines.append(
                flow_title.rstrip(".")
                + ". Each arrow is a call site recorded in the index. "
                + " ".join(f"[{item}]" for item in caption_ids)
            )
            flow_block = "\n".join(lines)

    journey_block = ""
    journey_title = ""
    journey = (plan.get("journey") or {}) if concise_overview else {}
    subsystem_block = ""
    if journey.get("stages"):
        journey_title = str(journey.get("title") or "").strip() or "How a request moves"
        evidence_files = {item.id: item.file for item in evidence}
        topics = list((overview_context or {}).get("topics") or [])
        lines = []
        for index, stage in enumerate(journey["stages"], start=1):
            entity = str(stage.get("stage") or "").strip().strip("`")
            statement = display_statement(str(stage.get("statement") or "")).rstrip(".")
            ids = [str(item) for item in stage.get("evidence") or []]
            owner = _owning_topic(
                [evidence_files.get(item, "") for item in ids],
                topics,
            )
            # The owning area sits with the entity, so every line still ends
            # in its citations and the block counts as cited.
            head = f"{index}. **`{entity}`**"
            if owner is not None:
                head += f" · [{owner['title']}](?p={owner['id']})"
            statement = _without_repeated_subject(statement, entity)
            statement = statement[:1].upper() + statement[1:]
            lines.append(
                f"{head}: {statement}. " + " ".join(f"[{item}]" for item in ids)
            )
        journey_block = "\n".join(lines)
        # A "From `a` to `b`" title names the stages it heads: when the
        # path was cut after the title was written, the title follows it.
        named = re.fullmatch(r"From `[^`]+` to `[^`]+`", journey_title)
        entities = [
            str(stage.get("stage") or "").strip().strip("`")
            for stage in journey["stages"]
        ]
        if named and len(entities) >= 2 and all(entities):
            journey_title = f"From `{entities[0]}` to `{entities[-1]}`"
    journey_statements = [
        str(stage.get("statement") or "") for stage in journey.get("stages") or []
    ]
    if concise_overview and overview_context:
        subsystem_block = _subsystem_table(overview_context)

    see_also_block = ""
    refs = [] if subsystem_block else plan.get("see_also") or []
    if refs:
        parts = []
        for ref in refs:
            page = str(ref.get("page") or "").strip()
            title = str(ref.get("title") or page).strip()
            link = f"[{title}](?p={page})"
            # This is navigation chrome, not a source-backed fact.  Rendering
            # the model-authored explanation made the list both factual and
            # uncited, so keep only outline-resolved page links here.
            parts.append(f"- {link}")
        see_also_block = "\n".join(parts)

    evidence_by_id = {item.id: item for item in evidence}

    def excerpt_block(section: dict[str, Any]) -> tuple[str, List[str]]:
        """Render the cited lines a section talks about, with those lines marked.

        Returns the fenced excerpt and caption candidates in preference
        order: the model's ``why`` note when it is admissible, the caption
        naming the excerpted symbol, then a bare label.  The section assembly
        picks the first one that does not restate the section's prose.
        """

        if concise_overview:
            return "", []
        spec = section.get("excerpt") or {}
        item = evidence_by_id.get(str(spec.get("evidence") or ""))
        if item is None or not (item.content or "").strip():
            return "", []
        if str(section.get("title") or "").strip().casefold().startswith("using"):
            item = _option_parser(item, evidence)
        why = re.sub(r"\s+", " ", str(spec.get("why") or "")).strip()
        focus_terms = _excerpt_focus_terms(section, why)
        window, _marked = _excerpt_window(item.content, focus_terms)
        if why and not _caption_fits_window(why, item, window):
            # The note was written before the body was cut to a window: try
            # the window its own words point at before giving the note up.
            noted, _ = _excerpt_window(item.content, _excerpt_focus_terms({}, why))
            if _caption_fits_window(why, item, noted):
                window = noted
        if len(window) < 2:
            return "", []
        # No ``hl=`` here: a line is marked only when the final caption names
        # what it uses, which anchoring decides (``source_excerpt``). Marks by
        # word overlap lit up comments and missed the lines the note was about.
        info = _lang(item.file)
        caption = ""
        if why and _caption_fits_window(why, item, window):
            candidate = _format_supported_literals(why).rstrip(".") + "."
            report = grounding_report(f"{candidate} [{item.id}]", evidence, relations)
            if not any(
                report[key]
                for key in (
                    "unknown_citations",
                    "unknown_files",
                    "unsupported_identifiers",
                    "promotional_phrases",
                )
            ):
                caption = f"*What to notice:* {candidate} [{item.id}]"
        leaf = item.symbol.rsplit(":", 1)[-1].strip()
        captions = [caption] if caption else []
        if leaf and leaf != item.file:
            captions.append(f"Source excerpt from `{leaf}`. [{item.id}]")
        captions.append(f"Source excerpt. [{item.id}]")
        # Source that itself contains ``` (a doc comment showing Markdown)
        # would close a plain fence early and spill code into the prose.
        marker = _fence_marker(window)
        return "\n".join([f"{marker}{info}", *window, marker]), captions

    story_beats = {
        re.sub(r"\s+", " ", str(beat.get("section") or "")).strip().casefold(): beat
        for beat in story.get("beats") or []
        if isinstance(beat, dict)
    }
    relation_by_id = {item.id: item for item in relations}
    # A flow step already says what moves along an edge; reuse that label
    # when the same relation appears in a section's list.
    flow_labels: dict[str, str] = {}
    for step in (plan.get("flow") or {}).get("steps") or []:
        label = re.sub(r"\s+", " ", str(step.get("label") or "")).strip()
        for item in step.get("evidence") or []:
            if label and str(item).startswith("R") and str(item) not in flow_labels:
                flow_labels[str(item)] = label
    listed_relations: set[str] = set()
    rendered_sections: List[tuple[str, List[str]]] = []
    for section in plan.get("sections") or []:
        claim_rows: list[tuple[str, str, list[str]]] = []
        interaction_lines: list[str] = []
        for claim in section.get("claims") or []:
            statement = re.sub(r"\s+", " ", str(claim.get("statement") or "")).strip()
            ids = [str(item) for item in claim.get("evidence") or []]
            relation_ids = [item for item in ids if item in relation_by_id]
            # The journey already told this step; a section that retells it
            # is the repetition a reader notices first.
            if journey_statements and any(
                _substantially_repeats(statement, told) for told in journey_statements
            ):
                continue
            if str(claim.get("role") or "") == "flow" and relation_ids:
                # A relation is graph structure. It is rendered as a row with
                # its call site, never as a sentence that restates the edge.
                for relation_id in relation_ids:
                    if relation_id in listed_relations:
                        continue
                    listed_relations.add(relation_id)
                    interaction_lines.append(
                        _interaction_row(
                            relation_by_id[relation_id],
                            flow_labels.get(relation_id) or _handoff_label(statement),
                        )
                    )
                continue
            rendered_statement = display_statement(statement)
            rendered_claim = rendered_statement.rstrip(".") + "."
            claim_rows.append((statement, rendered_claim, ids))
        title = re.sub(r"\s+", " ", str(section.get("title") or "")).strip()
        if not title or not (claim_rows or interaction_lines):
            continue
        parts: List[str] = []
        framing_parts: List[str] = []
        beat = story_beats.get(title.casefold()) or {}
        transition = beat.get("transition") or {}
        transition_statement = str(transition.get("statement") or "").strip()
        transition_ids = [str(item) for item in transition.get("evidence") or []]
        if transition_statement and transition_ids:
            transition_statement = (
                display_statement(transition_statement).rstrip(".") + "."
            )
            parts.append(
                f"*{transition_statement}* "
                + " ".join(f"[{item}]" for item in transition_ids)
            )
            framing_parts.append(parts[-1])
        lead = section.get("lead") or {}
        lead_sentences = [
            display_statement(str(item).strip()).rstrip(".") + "."
            for item in lead.get("statements") or []
            if str(item or "").strip()
        ]
        lead_ids = [str(item) for item in lead.get("evidence") or []]
        if lead_sentences and lead_ids:
            parts.append(
                " ".join(lead_sentences)
                + " "
                + " ".join(f"[{item}]" for item in lead_ids)
            )
            framing_parts.append(parts[-1])
        visible_claims = [
            row
            for row in claim_rows
            if not (
                transition_statement
                and _framing_repeats_claim(transition_statement, row[0])
            )
        ]
        if visible_claims:
            section_ids: list[str] = []
            for _statement, _rendered, ids in visible_claims:
                section_ids.extend(item for item in ids if item not in section_ids)
            paragraph = " ".join(row[1] for row in visible_claims)
            if section_ids:
                paragraph += " " + " ".join(f"[{item}]" for item in section_ids)
            parts.append(paragraph)
        if interaction_lines:
            parts.append("\n".join([INTERACTION_LIST_LABEL, *interaction_lines]))
        # Framing (a story transition or section lead) is editorial glue
        # written separately from the claims it introduces, so the model can
        # restate a claim there almost verbatim. The renderer owns that
        # layout, so it drops the restatement rather than publishing a page
        # the duplicate-block gate will reject.
        parts = _drop_duplicate_framing(title, parts, framing_parts)
        fence, captions = excerpt_block(section)
        if fence:
            parts.append(
                "\n".join(
                    [fence, "", _admissible_excerpt_caption(title, parts, captions)]
                )
            )
        rendered_sections.append((title, parts))

    if not rendered_sections and not journey_block:
        if intro is None:
            return ""
        return intro[0] + " " + " ".join(f"[{item}]" for item in intro[1])
    blocks = []
    if intro is not None:
        blocks.append(intro[0] + " " + " ".join(f"[{item}]" for item in intro[1]))
    if purpose_block and intro is not None:
        # A purpose restating the thesis is the page-level twin of a transition
        # restating its claim; the renderer keeps only the thesis.
        if _duplicate_prose_blocks("\n\n".join([blocks[0], purpose_block])):
            purpose_block = ""
    if purpose_block:
        blocks.append(purpose_block)
    if journey_block:
        blocks.extend((f"## {journey_title}", journey_block))
    if flow_block:
        blocks.extend((f"## {flow_title}", flow_block))
    for title, parts in rendered_sections:
        blocks.append(f"## {title}")
        blocks.extend(parts)
    if subsystem_block:
        blocks.extend(("## Explore the system", subsystem_block))
    if see_also_block:
        blocks.extend(("## Related pages", see_also_block))
    return "\n\n".join(blocks)


def _compact_dense_plan(
    plan: dict[str, Any],
    quality: dict[str, Any],
) -> dict[str, Any]:
    """Drop optional Overview sections that the rendered quality gate rejects."""

    rejected = {
        str(title)
        for title in (
            *(quality.get("thin_sections") or []),
            *(quality.get("redundant_sections") or []),
        )
    }
    if not rejected:
        return plan
    compacted = copy.deepcopy(plan)
    compacted["sections"] = [
        section
        for section in compacted.get("sections") or []
        if str(section.get("title") or "") not in rejected
    ]
    # Overview still needs two complementary areas. If pruning would erase
    # that floor, retain the auditable degraded candidate instead of making a
    # superficially green but empty landing page.
    if len(compacted["sections"]) < _OVERVIEW_MIN_SECTIONS:
        return plan
    return compacted


def _candidate_score(
    report: dict[str, Any],
    quality: dict[str, Any],
) -> tuple[int, int, int, int, int, int, float]:
    """Rank publishable page candidates with grounding as the hard boundary."""

    return (
        int(bool(report.get("valid"))),
        int(bool(quality.get("valid"))),
        -len(quality.get("readability_failures") or []),
        -len(report.get("promotional_phrases") or []),
        int(quality.get("rendered_sections") or 0),
        int(quality.get("substantive_blocks") or 0),
        float(quality.get("claim_coverage") or 0.0),
    )


def _readme_intro(evidence: List[EvidenceItem]) -> tuple[str, str] | None:
    """Return the first descriptive README paragraph and its evidence id."""

    for item in evidence:
        if not os.path.basename(item.file).lower().startswith("readme"):
            continue
        summary = readme_summary(item.content, limit=600)
        if summary:
            return summary, item.id
    return None


def _readme_sentence_without_praise(text: str) -> str:
    """Delete praise from inside a README sentence, keeping what it describes.

    Unlike cutting the sentence at the first flagged word, this keeps the noun:
    ``Requests is a simple, yet elegant, HTTP library`` says what Requests is
    once the adjectives are gone. Returns ``""`` unless that leaves one
    complete statement with no praise in it.
    """

    value = re.sub(r"\s+", " ", text).strip()
    phrases = promotional_phrases(value)
    if not phrases:
        return ""
    sentence = re.split(r"(?<=[.!?])\s", value, maxsplit=1)[0]
    for phrase in sorted(phrases, key=len, reverse=True):
        # A praise word takes its partner and its intensifier with it:
        # "simple, yet elegant," and "extremely fast" both go as one.
        sentence = re.sub(
            r"(?:\b(?:very|extremely|highly|blazingly|incredibly)\s+)?"
            r"(?:\b[\w-]+,?\s+(?:yet|and|but)\s+)?"
            rf"\b{re.escape(phrase)}\b"
            r"(?:,?\s+(?:yet|and|but)\s+[\w-]+)?,?\s*",
            "",
            sentence,
            flags=re.IGNORECASE,
        )
    sentence = re.sub(r"\s+", " ", sentence).strip(" ,;:-")
    if (
        promotional_phrases(sentence)
        or not re.search(
            r"\b(?:is|are)\s+(?:a|an|the)\s+\S+\s+\S", sentence, flags=re.IGNORECASE
        )
        or re.search(
            r"\b(?:a|an|the)\s+(?:and|or|yet|but)\b", sentence, flags=re.IGNORECASE
        )
    ):
        return ""

    def fix_article(match: re.Match[str]) -> str:
        word = match.group(2)
        acronym = word[:2].isupper() and word[:1] in "AEFHILMNORSX"
        vowel = word[:1].lower() in "aeiou" and not word.lower().startswith(
            ("uni", "use", "usa", "one", "eu")
        )
        return f"{'an' if acronym or vowel else 'a'} {word}"

    sentence = re.sub(r"\b(a|an) (\S+)", fix_article, sentence)
    return sentence.rstrip(".!?") + "."


def _canonical_readme_sentence(text: str, repository_name: str = "") -> str:
    """Turn a README heading into a neutral, grammatical repository statement."""

    value = re.sub(r"\s+", " ", text).strip()
    if not value:
        return ""
    phrases = promotional_phrases(value)
    complete_clause = re.compile(
        r"\b(?:is|are|provides?|implements?|builds?|compiles?|serves?|"
        r"manages?|contains?|offers?|uses?)\b",
        re.IGNORECASE,
    )

    def is_complete_clause(candidate: str) -> bool:
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9+{}_.-]*", candidate)
        return bool(
            len(words) >= 4
            and complete_clause.search(candidate)
            and not re.search(
                r"\b(?:a|an|and|are|is|or|providing|offering|featuring|with)\s*$",
                candidate,
                re.IGNORECASE,
            )
        )

    if phrases and is_complete_clause(value):
        starts = [
            match.start()
            for phrase in phrases
            for match in [re.search(rf"\b{re.escape(phrase)}\b", value, re.IGNORECASE)]
            if match is not None
        ]
        if starts:
            prefix = value[: min(starts)].rstrip(" ,;:-")
            previous = None
            while prefix != previous:
                previous = prefix
                prefix = re.sub(
                    r"(?:\b(?:a|an|and|or|providing|offering|featuring|with)\b"
                    r"|[\s,;:-])+$",
                    "",
                    prefix,
                    flags=re.IGNORECASE,
                ).rstrip()
            if is_complete_clause(prefix):
                return prefix.rstrip(".!?") + "."
        return ""
    if re.search(r"[.!?]\s*$", value):
        return value
    if is_complete_clause(value):
        return value.rstrip(".!?") + "."

    for phrase in sorted(phrases, key=len, reverse=True):
        value = re.sub(rf"\b{re.escape(phrase)}\b", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"^\s*(?:and|or)\b\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(?:and|or)\s*$", "", value, flags=re.IGNORECASE)
    value = value.strip(" ,;:-")
    value = re.sub(r"^(?:a|an|the)\s+", "", value, flags=re.IGNORECASE)
    if not value:
        return ""

    words = []
    for token in value.split():
        bare = re.sub(r"[^A-Za-z0-9]+", "", token)
        if bare.isupper() or any(char.isupper() for char in bare[1:]):
            words.append(token)
        else:
            words.append(token.lower())
    phrase = " ".join(words)

    subject = repository_name.strip().rstrip("/").rsplit("/", 1)[-1]
    if not subject:
        return phrase[:1].upper() + phrase[1:] + "."
    first = re.sub(r"[^A-Za-z]+", "", words[0])
    vowel_sound_acronym = first.isupper() and first[:1] in "AEFHILMNORSX"
    article = "an" if first[:1].lower() in "aeiou" or vowel_sound_acronym else "a"
    return f"{subject} is {article} {phrase}."


def _ensure_cited_intro(
    markdown: str,
    evidence: List[EvidenceItem],
    *,
    canonical_readme: bool = False,
    repository_name: str = "",
) -> str:
    """Prepend the README synopsis when a model starts directly with a section."""

    first_section = re.search(r"^##\s+\S", markdown, flags=re.MULTILINE)
    original_intro = markdown[: first_section.start()] if first_section else markdown
    intro = _readme_intro(evidence)
    if canonical_readme and intro is not None:
        text, evidence_id = intro
        without_praise = _readme_sentence_without_praise(text)
        if without_praise:
            thesis = re.sub(r"^#\s+.*$", "", original_intro, flags=re.MULTILINE).strip()
            thesis = " ".join(thesis.split())
            thesis_opening = re.split(r"(?<=[.!?])\s", thesis, maxsplit=1)[0]
            if thesis.startswith(without_praise) or (
                len(thesis_opening) >= 40 and "`" not in thesis_opening
            ):
                # Already applied, or the plan opens in plain words and saying
                # what the project is twice would only read worse.
                return markdown
            # A sentence this short says what the project is and little else,
            # so the plan's thesis stays beside it.
            if len(without_praise) >= 40 or thesis:
                sections = markdown[first_section.start() :] if first_section else ""
                sections = _drop_redundant_purpose_section(sections, without_praise)
                opening = f"{without_praise} [{evidence_id}]"
                if (
                    thesis
                    and len(_prose_terms(thesis) - _prose_terms(without_praise)) >= 3
                ):
                    opening += f" {thesis}"
                return f"{opening}\n\n{sections.lstrip()}".rstrip()
        canonical = _canonical_readme_sentence(text, repository_name)
        canonical_plain = re.sub(r"[`*_[\]()#>-]", " ", canonical)
        canonical_plain = re.sub(r"\s+", " ", canonical_plain).strip()
        # Removing a promotional tail can leave a grammatical but useless
        # fragment (for example, ``jq is a lightweight.``).  Such a fragment
        # must not replace the longer source-supported thesis already rendered
        # by the fact plan.
        # A sentence that starts in lower case is a wrapped fragment, not a
        # synopsis; keep the fact plan's thesis instead.
        if (
            canonical
            and len(canonical_plain) >= 40
            and not canonical_plain[:1].islower()
        ):
            sections = markdown[first_section.start() :] if first_section else ""
            sections = _drop_redundant_purpose_section(sections, canonical)
            opening = f"{canonical} [{evidence_id}]"
            return f"{opening}\n\n{sections.lstrip()}".rstrip()
        intro = None

    intro_body = markdown[: first_section.start()] if first_section else markdown
    intro_plain = re.sub(r"^#\s+.*$", "", intro_body, flags=re.MULTILINE)
    intro_plain = re.sub(r"\[(?:E|R|D)\d+\](?:\([^)]*\))?", " ", intro_plain)
    intro_plain = re.sub(r"[`*_[\]()#>-]", " ", intro_plain)
    if len(re.sub(r"\s+", " ", intro_plain).strip()) >= 40:
        return markdown
    if intro is None:
        return markdown
    text, evidence_id = intro
    return f"{text} [{evidence_id}]\n\n{markdown.lstrip()}"


def _drop_redundant_purpose_section(markdown: str, intro: str) -> str:
    """Drop a Purpose block that only restates the canonical Overview intro."""

    headings = list(re.finditer(r"^##\s+(.+?)\s*$", markdown, flags=re.MULTILINE))
    for index, heading in enumerate(headings):
        if heading.group(1).strip().casefold() != "purpose and scope":
            continue
        end = (
            headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        )
        body = markdown[heading.end() : end]
        intro_terms = _prose_terms(intro)
        body_terms = _prose_terms(body)
        smaller = min(len(intro_terms), len(body_terms))
        if smaller < 6 or len(intro_terms & body_terms) / smaller < 0.8:
            return markdown
        return (markdown[: heading.start()] + markdown[end:]).strip()
    return markdown


_STOP_WORDS = frozenset(
    "a an and are as at be by each for from has have in into is it its of on or "
    "so that the their them then this to was were when which while with".split()
)


def _content_words(text: str) -> set:
    return {
        word
        for word in re.findall(r"[a-z0-9_]+", text.lower())
        if len(word) > 2 and word not in _STOP_WORDS
    }


def _restates(sentence: str, earlier: str) -> bool:
    """Whether ``sentence`` mostly says again what ``earlier`` said."""

    words, seen = _content_words(sentence), _content_words(earlier)
    if len(words) < 4 or not seen:
        return False
    shared = len(words & seen)
    return shared / len(words) >= 0.6 or shared / len(words | seen) >= 0.5


_PLAN_PROMPT = """\
You are planning one source-grounded page of a developer wiki for the {repo}
codebase.

Page title: {title}
Outline topic hint (not source evidence; do not repeat it as a fact): {summary}
Planning guidance: {guidance}
Evidence allocation: {constraints}

Source evidence:
{evidence}

Static reference relations:
{relations}

Other pages of this wiki (do not restate what they own):
{wiki_pages}

Return ONLY JSON with this shape:
{{"thesis":{{"statement":"one concise supported thesis","evidence":["E1"]}},
"story":{{"reader_question":{{
"statement":"How does `Entry.start()` turn the input into the final result?",
"evidence":["E1","E2"]}},
"beats":[{{"section":"exact Section title","role":"entry"}},
{{"section":"exact Later section title","role":"handoff",
"transition":{{
"statement":"Once the entry has prepared the input, `Worker.run()` consumes it",
"evidence":["E1","E2"]}}}}]}},
"purpose":{{"statements":["what this area is responsible for",
"what a reader can do with it"],"evidence":["E1","E2"]}},
"flow":{{"title":"What the diagram shows","steps":[{{"from":"`Class.method()`",
"to":"`Other.call()`","label":"what moves","evidence":["R1"]}}]}},
"architecture":{{"title":"","components":[],"connections":[],
"primary_path":[],"boundaries":[]}},
"see_also":[{{"page":"page-id-from-the-list","why":"what that page covers"}}],
"sections":[{{"title":"Section title",
"lead":{{"statements":["what problem this part solves",
"how it is arranged"],"evidence":["E1"]}},
"excerpt":{{"evidence":"E2","why":"what to notice in these lines"}},
"claims":[{{"role":"flow",
"statement":"one concrete claim","evidence":["E1","E2","R1"]}}]}}]}}

Use the smallest number of sections and claims that answers the reader question.
Unless the page-specific planning guidance sets a tighter budget, use 2-5
sections and 1-3 claims per section. Never add a section or claim merely to use
available evidence. Every thesis, purpose, and claim statement must be exactly
one sentence, and every claim must cite one or more provided evidence IDs.

Plan the page's reading path in `story` before filling its sections. Ask one
concrete `reader_question` that this page's supplied evidence can answer. It
must end in one question mark, name the relevant code component or operation,
and cite the E# evidence that makes the question relevant.

Give every section exactly one story beat, using the exact section title and
the same order as `sections`. Assign each beat one editorial role from
`orientation`, `entry`, `mechanism`, `decision`, `handoff`, `boundary`, or
`outcome`. Vary the roles so the page progresses instead of repeating the same
kind of section. Every beat after the first must include one source-grounded
`transition`: a single sentence connecting what the reader just learned to
the next mechanism. Cite the evidence for that bridge. Do not restate either
section title or copy a section claim as the transition. The compiler derives
each beat's evidence budget from its final claims, leads, excerpt, and
transition; do not add a beat-level evidence field.

Write `purpose` for a reader who has not seen this codebase: two or three
sentences saying what this area is responsible for and what it does for the
caller, in plain language, before any symbol-by-symbol detail. Name concrete
components, but explain the responsibility rather than reciting a call. It is
still grounded -- cite the evidence the responsibility rests on.

For an Overview, omit `purpose`, `flow`, `journey`, every section `lead`,
and every section `excerpt`. Write exactly one `architecture` object for the
Overview. Its semantic primary path is the only Overview path visualization;
do not also produce a code-entity sequence or call path. Sections add only
what that architectural model cannot say, such as a boundary, a failure case,
or a source-stated reason. For every non-Overview page, omit `architecture`
entirely.

The Overview `architecture` is a repository-level explanation, not a call
graph and not a renamed subsystem map. Use 5-8 semantic roles that tell a new
reader what owns each architectural responsibility. Do not use method names,
file names, paths, or raw source symbols as component labels. Place each role
in one of `external`, `interface`, `coordination`, `execution`, or `data`, and
assign one kind from `external`, `frontend`, `backend`, `security`,
`messagebus`, `database`, or `cloud`. Use at least three layers. Every
component needs a plain-language responsibility and E# source evidence.
Populate every empty architecture collection in the JSON shape. Each component
object has `id`, `label`, `responsibility`, `layer`, `kind`, and `evidence`;
each connection has `source`, `target`, `label`, and `evidence`; each boundary
has `id`, `label`, `detail`, `members`, and `evidence`. Name roles for this
repository's actual domain and mechanisms; never return generic template roles
such as `Entry surfaces`, `Coordination core`, `Execution engine`, or `Result
store` unless those are literal concepts proven by the supplied source.

Choose one 3-7 component `primary_path` that explains how the system turns an
external input into its principal result. Connect every adjacent pair with an
authored semantic connection: say what control, data, ownership, or artifact
crosses the boundary. Never label a connection `calls`, `depends on`,
`imports`, or `references`; raw call pairs belong only to source evidence.
Connections must cite the E# body or R# relation that supports the handoff.
Add only genuinely supported external dependencies and at most three explicit
trust, process, persistence, or execution boundaries. Every boundary needs
members and E# evidence. Supporting detail belongs in component
responsibilities, not in more nodes or edges.

The no-evaluation rule below applies to `purpose` exactly as it does to claims:
describe what the code does and why, never how good it is. Do
not write that something is fast, flexible, easy, powerful, or efficient --
not even when the project's own README says so. Say what it does and what it
is for instead.

Write for a developer who has never opened this repository and is deciding
whether to keep reading:
- Say what the code does for its caller first, in plain words, and name an
  identifier only where the reader needs the name to find the code. Begin the
  thesis, the purpose and most claims with the behavior, not an identifier.
- The thesis is the page's first sentence, so it must make sense alone. Never
  begin it with It, They or These, and do not begin anything with "This area",
  "This module" or "This page": say what the code does, such as "Redirects are
  followed until a final response arrives".
- Keep several sentences on each page free of identifiers altogether, and use
  at most two identifiers in any sentence.
- Keep sentences under 30 words. Never write two sentences that say the same
  thing about the same code; a page makes each point once.
- On an Overview, the thesis says what the project is and who uses it, with no
  identifiers at all.

Open each section with `lead`: one or two sentences at the level of mechanism
-- what problem this part of the system solves and how it is arranged -- before
any symbol-by-symbol detail. A lead may reason across its sentences and does
not have to name two endpoints; it must still cite the evidence it rests on.
Write it for someone meeting this codebase for the first time. Do not restate
the section title, and do not simply name the callables the claims will cover.

Give a non-Overview section an `excerpt` when one cited body is worth reading directly,
naming the E# whose source shows it and one sentence on what to notice. Choose
the passage that carries the idea, not the longest one. At most two sections on
a page should carry an excerpt; a page of code excerpts is no better than
reading the file.

Write `flow` when the evidence supports an ordered path a reader can follow --
a request being handled, a value being transformed, a lifecycle advancing. Use
3-6 steps. Every `from` and `to` must be a symbol that appears in the supplied
evidence or relations, written the same way it appears there; a step that names
anything else is dropped. Prefer steps backed by an R# relation. Omit `flow`
entirely when the evidence shows no ordered path -- an invented sequence is
worse than none.

Write `see_also` to point at 1-3 of the other wiki pages listed below when a
responsibility genuinely belongs to them. Use their exact bracketed id. Never
name a page that is not listed, and do not point at this page.

Do not repeat a relation across sections: each source-to-target handoff belongs
to exactly one section, in the section whose responsibility it serves.

You are writing one page of a wiki, not a standalone document. When a
responsibility clearly belongs to another listed page, name that area in one
clause and move on instead of re-explaining it; spend this page's evidence on
what this page owns. Never invent a page that is not listed.

Do not invent files, symbols, APIs, relationships, or
behavior. State implementation facts and the reasons the evidence gives for
them, never a verdict on their quality. Write direct subject-verb-object
claims. A cause is welcome ("because", "so that", "to avoid", "otherwise");
an evaluation is not: do not call anything powerful, efficient, fast,
flexible, easy, robust, elegant, seamless, or user-friendly, and do not say a
component enables or allows something unless you then state what happens.
Put commands, paths, and code identifiers in backticks. Use the word
command only for literal CLI syntax shown in source evidence; a method or
function is a callable, not a command. When evidence is a method body, attribute
its behavior to the full method name, not to the owner class, unless separate
class evidence is provided. Omit a desired topic when the evidence does not
support it.

The thesis must name a concrete code component and its source-supported action.
Never say that a page documents, describes, covers, or explains a topic, and
never use the outline topic hint itself as the thesis.

Assign each claim exactly one role:
- purpose: the page or component's source-supported responsibility;
- entry: a real public command, endpoint, class, or callable;
- flow: an explicit handoff between at least two named components. A flow claim
  must cite either the matching source-to-target R# relation or, when no static
  relation exists for that endpoint pair, one E# source body that contains both
  endpoints and the handoff. A relation-backed flow claim is rendered as a
  relation row (`source → target: what moves`) with its call site, never as a
  sentence, so write it as "`Source()` calls `Target()` to <what moves or why,
  at most twelve words>" and put any further explanation of that step into a
  separate responsibility, contract, or rationale claim that cites E# source;
- responsibility: state or work owned by one component;
- contract: an input, output, invariant, failure, or compatibility boundary;
- rationale: the reason the code exists -- the problem it solves, the failure
  it prevents, or the case it must handle -- as stated by a docstring, a
  comment, a test name, or a commit subject in the evidence. Cite the E# that
  states the reason. Write it as a cause, not a compliment: "strips the header
  because a redirect to another host would forward the credentials", never
  "so that the library is secure";
- component: a supporting implementation fact that fits none of the above.

A page is a story only when it says why. Give every section one rationale
claim whenever its evidence states a reason; when no evidence states one,
omit it rather than inventing motivation. Evidence items of kind `test` list
the tests that pin a behaviour and evidence of kind `history` lists the
commits that last changed it. Use them only for a reason the code alone does
not give, such as why a check exists, and then say the reason, not the
artifact: never write that "a test pins" or "a commit added" something.

Write a system explanation, not a symbol catalog. Organize sections around a
request path, lifecycle stage, state transition, decision boundary, or shared
contract; do not mirror one method per section. When several operations access
the same object or state, explain that shared lifecycle instead of listing the
operations independently. Every section must combine facts into one
responsibility or flow. On a non-Overview page, a flow claim should use a
static relation that names the source before the target and says how work or
data moves between them. On the Overview, static relations ground semantic
architecture connections; do not turn them into prose call rows merely because
they are available. Only when no static relation exists for a non-Overview
endpoint pair may a flow instead cite one source body that contains both named
endpoints and the handoff. Every claim labeled flow must satisfy one of those
rules. Every cross-component call, transfer, read, or interaction that is
stated in prose must be a flow claim and must put both concrete code endpoints
in backticks; do not hide an unsupported handoff behind generic subsystem
names. Do not label an isolated "X does Y" sentence as flow. Use
responsibility or contract for a local behavior when neither a relation nor one
source body supports a handoff; never attach an unrelated R# relation. Never
create a workflow or integration section by combining separate source bodies
when the static reference relations are "(none)"; keep those components in
their independently grounded topic sections instead. Never
mention E# or R# IDs,
relation anchors, source line numbers, or phrases such as "as indicated by the
reference" inside a thesis or claim statement; record evidence only in the
corresponding evidence array.
"""


#: Functions a person or caller starts from, and files that hold them.
_ENTRY_NAME = re.compile(
    r"main|cli|run|serve|start|review|execute|parse_args|(?:build|make|create)_parser"
)
_ENTRY_FILE = re.compile(r"(?:^|/)(?:__main__|cli|main)\.py$")

_TRANSIENT_MODEL_ERROR = re.compile(
    r"connection (?:lost|reset|error|closed)|overloaded|\b529\b|\b503\b"
    r"|temporarily unavailable|ECONNRESET|socket hang up|did not answer within",
    re.IGNORECASE,
)


def _transient_model_error(exc: BaseException) -> bool:
    """A failure a second try may not meet: the network, a busy API, a hang."""

    return bool(_TRANSIENT_MODEL_ERROR.search(str(exc)))


def _overview_core_guidance(meta: Dict[str, Any]) -> str:
    """Point a folder outline's Overview at the product, not its launcher."""

    core = str(meta.get("core") or "").strip("/")
    if not core:
        return ""
    return (
        f" The product's own code is `{core}/`: the architecture is built "
        f"around it, and the path follows what that code does to one input, "
        f"each step tied to the function in `{core}/` that does it; the "
        "user-visible entry is where that path starts, not a launch script. "
        "Experiments, benchmarks and scripts get one claim in What is here: "
        "their pages cover them."
    )


def _page_planning_guidance(meta: Dict[str, Any]) -> str:
    if meta.get("id") == "overview":
        major_topics = [
            str(topic.get("title") or "").strip()
            for topic in meta.get("major_topics") or []
            if isinstance(topic, dict) and str(topic.get("title") or "").strip()
        ]
        topic_guidance = (
            " The repository's areas, from its outline: "
            + ", ".join(major_topics)
            + ". Name each of them once in What is here, grouping areas that "
            "share one job (several extensions of one core, say), so a reader "
            "sees the whole repository; their pages hold the details."
            if major_topics
            else ""
        )
        return (
            "Build the repository's map for a newcomer in four or five "
            "sections, with up to twelve claims in all. The first section is "
            "What is here: each main part of the repository in one claim "
            "apiece, by what it is for and how it relates to the core, so no "
            "major area is left out. The second is How it fits together: the "
            "architecture, naming the system's semantic roles, layers, which "
            "part owns control, how the other parts plug into it "
            "(registration, configuration, subclassing, a protocol), where "
            "state lives, and its external dependencies and boundaries. That "
            "architecture is a higher-level explanation of ownership and "
            "control, not a static call graph or a list of source subsystems. "
            "The third follows one path from a real user-visible entry or "
            "input, through the central mechanism, to the observable result, "
            "in three or four claims. The last is Where to start: the command "
            "or call that runs it, and which page to read first for the "
            "common goals. The reader question must ask about the whole "
            "repository; do not frame it as an arbitrary pair of internal "
            "methods. The intro thesis already states the repository purpose, "
            "so omit purpose, section leads, and code excerpts. Use relations only as "
            "evidence beneath the architecture; do not expose them as the "
            "architecture itself or add prose call rows just to consume them. "
            "Anchor the semantic path to a real user-visible input and result "
            "from the evidence; never present a private underscore-prefixed "
            "helper as a user entry. Name major components by "
            "their architectural responsibility in the visual plan, never as a "
            "filename subsystem or callable. Treat backends, decoders, patchers, "
            "private helpers, and "
            "secondary capabilities as details for child pages unless one is "
            "essential to the selected path. Point to those pages instead of "
            "summarizing them." + topic_guidance + _overview_core_guidance(meta)
        )
    guidance = (
        "Start from the page's source-supported purpose, then explain the path "
        "from a real entry point through the components that own the work and "
        "state. Use static relations for explicit handoffs when available. "
        "Include a public entry point only when the evidence shows a command, "
        "route, class, or non-underscore callable that serves that role. "
        "Otherwise describe the internal control or data flow without relabeling "
        "private helpers as APIs. Attribute behavior only to the function or "
        "class whose cited body implements it; a nearby field, constructor "
        "argument, or static relation does not establish purpose. Group related "
        "symbols by lifecycle, state, or request boundary; do not write one "
        "section per symbol or enumerate unrelated methods."
    )
    children = [
        str(child.get("title") or "").strip()
        for child in meta.get("children") or []
        if isinstance(child, dict) and str(child.get("title") or "").strip()
    ]
    if children:
        guidance += (
            " This is a parent page: explain orchestration, shared contracts, "
            "and boundaries across its child topics instead of repeating each "
            "child's implementation inventory. Give every child topic at least "
            "one section-level boundary or responsibility fact; mentioning it "
            "only in the intro does not establish coverage. Reserve detailed "
            "mechanics for: " + ", ".join(children) + "."
        )
    folder = str(meta.get("folder") or "").strip("/")
    if folder or meta.get("file"):
        scope = (
            f"the file `{meta['file']}`"
            if meta.get("file")
            else f"the code in the folder `{folder}/`"
        )
        guidance += _FOLDER_GUIDANCE.format(scope=scope)
        parts = [
            (
                f"`{sub['file']}`"
                if sub.get("file")
                else f"`{str(sub.get('folder') or '').strip('/')}/`"
            )
            for sub in meta.get("subfolders") or []
            if isinstance(sub, dict)
            and (sub.get("file") or str(sub.get("folder") or "").strip("/"))
        ]
        if parts:
            guidance += (
                " " + ", ".join(parts) + " have pages of their own: say where "
                "this code hands work to them, but do not explain their code here."
            )
    return guidance


def _is_folder_page(meta: Dict[str, Any]) -> bool:
    """A page of a folder outline other than the Overview: a folder or a file."""

    return bool(str(meta.get("folder") or "").strip("/") or meta.get("file"))


def _as_folder_page(meta: Dict[str, Any]) -> Dict[str, Any]:
    """A folder page explains its own files; its subfolders have their own pages.

    The parent-page rules (a few anchors per child, a section per child) were
    made for model-planned chapters whose children share the parent's files.
    A folder's subfolders hold other code, so under those rules the page
    starved: four excerpts, mostly from the subfolders, and a section owed to
    each. Here the subfolders become plain names the page may point to.
    """

    if not str(meta.get("folder") or "").strip("/") or not meta.get("children"):
        return meta
    subfolders = [
        {
            "id": child.get("id"),
            "title": child.get("title"),
            "folder": child.get("folder"),
            **({"file": child["file"]} if child.get("file") else {}),
        }
        for child in meta.get("children") or []
        if isinstance(child, dict)
    ]
    return {**meta, "children": [], "subfolders": subfolders}


#: A folder page serves a developer about to work in that folder.
_FOLDER_GUIDANCE = (
    " This page explains {scope} to a developer who has to understand it "
    "before working on it: its structure first, calls only as evidence. The "
    "first section is The parts: each main part of this code (a subfolder, a "
    "file, or a main class that does one job) in one claim apiece, saying "
    "what it is for, what it holds or decides, and when a caller would use "
    "it rather than its neighbours. Cover every file of this code that holds "
    "real logic, the largest first; small helpers may share one claim. A "
    "page that explains only one of several parts is wrong. The second "
    "section is How they fit together: which part owns control and which "
    "owns state, how the parts hand work and data to each other, and the one "
    "path through them that matters most, each claim saying what one part "
    "gives another and why. A call cited supports a claim; never list calls "
    "for their own sake. Then choose from this order, each only where the "
    "evidence supports it: Using it (the command a person runs or the call a "
    "caller makes to start this code, its required arguments or options with "
    "their defaults, and what it returns or writes where; its excerpt is "
    "that entry's argument parser (the function that adds the options, not a "
    "main() that only calls it) or signature. When the entry is a command, "
    "one claim gives an example command line built only from the script's "
    "path and options the cited parser shows, required ones first, such as "
    "`python path/to/script.py --output-root DIR`); Changing it (where "
    "options, configuration or extension points live, and what to edit to "
    "add a variant); When it fails (each check and the error or exit status "
    "it leads to, and what is recorded rather than raised). Name the file to "
    "open first for each. Use three to five sections with two to five claims "
    "each. State the code's actual rules: the condition and what follows "
    "from it, with defaults, limits and thresholds as the code has them, "
    "rather than listing helper names. Describe behaviour only from cited "
    "function and class bodies: a module header or docstring says what was "
    "intended, not what the code does."
)


_RAISES = re.compile(
    r"\b(?:raise|throw\s+new|throw)\s+([A-Z][\w.]*)|\bpanic!\(|\bErr\(([A-Z]\w*)"
)
_CATCHES = re.compile(
    r"\b(?:except|catch)\s*\(?\s*([A-Z][\w.]*(?:\s*,\s*[A-Z][\w.]*)*)"
)
_EXITS = re.compile(
    r"\b(?:sys\.exit|os\._exit|exit|process\.exit|SystemExit)\(\s*(\d+)"
)


def _failure_paths(evidence: Sequence[EvidenceItem], *, limit: int = 8) -> str:
    """Name what each evidence body raises, catches or exits with.

    A page about a command or package is judged on its failure cases; listing
    the ones the cited bodies actually contain lets the plan cover them from
    source instead of guessing, and keeps it from calling a partial list whole.
    """

    rows: list[str] = []
    for item in evidence:
        if not item.id.startswith("E"):
            continue
        body = item.content or ""
        raised = sorted(
            {
                name
                for match in _RAISES.finditer(body)
                for name in match.groups()
                if name
            }
        )
        caught = sorted(
            {
                name.strip()
                for match in _CATCHES.finditer(body)
                for name in match.group(1).split(",")
                if name.strip() and name.strip() not in {"Exception", "BaseException"}
            }
        )
        exits = sorted({match.group(1) for match in _EXITS.finditer(body)})
        parts = []
        if raised:
            parts.append("raises " + ", ".join(f"`{name}`" for name in raised[:4]))
        if caught:
            parts.append("catches " + ", ".join(f"`{name}`" for name in caught[:3]))
        if exits:
            parts.append("exits with " + ", ".join(exits))
        if parts:
            rows.append(f"{item.id} " + "; ".join(parts))
        if len(rows) >= limit:
            break
    return "; ".join(rows)


def _plan_evidence_constraints(
    meta: Dict[str, Any],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem] = (),
) -> str:
    """Describe evidence allocation rules before the model writes claims."""

    if meta.get("id") != "overview":
        constraint = "Match each claim to the source item that directly supports it."
        child_allocations = []
        for child in meta.get("children") or []:
            if not isinstance(child, dict):
                continue
            title = str(child.get("title") or "").strip()
            files = {
                AgentWiki._norm_hint_path(str(file))
                for file in child.get("files") or []
                if str(file).strip()
            }
            child_items = [
                item
                for item in evidence
                if AgentWiki._norm_hint_path(item.file) in files
            ]
            if title and child_items:
                child_allocations.append(
                    f"{title}="
                    + ", ".join(f"{item.id} (`{item.symbol}`)" for item in child_items)
                )
        if child_allocations:
            constraint += (
                " Child-topic evidence allocation: "
                + "; ".join(child_allocations)
                + ". Every child topic must contribute at least one allocated "
                "source fact in a section; intro evidence alone does not count."
            )
        failures = _failure_paths(evidence) if _is_folder_page(meta) else ""
        if failures:
            constraint += (
                f" Failure paths in the evidence: {failures}. When it fails "
                "covers the ones a caller meets, each with the condition that "
                "triggers it and whether it is raised, caught, recorded or "
                "turned into an exit status. Never call such a list complete "
                "(only, otherwise, always) unless the cited body handles every "
                "other case."
            )
        return constraint

    intro = _readme_intro(list(evidence))
    intro_id = intro[1] if intro is not None else None
    implementation = [
        item for item in evidence if item.id != intro_id and item.id.startswith("E")
    ]
    catalog = ", ".join(
        f"{item.id}=`{item.file}`::{item.symbol}" for item in implementation
    )
    topic_allocations = []
    for topic in meta.get("major_topics") or []:
        if not isinstance(topic, dict):
            continue
        title = str(topic.get("title") or "").strip()
        topic_files = {
            AgentWiki._norm_hint_path(str(file))
            for file in topic.get("files") or []
            if str(file).strip()
        }
        topic_items = [
            item
            for item in evidence
            if AgentWiki._norm_hint_path(item.file) in topic_files
        ]
        topic_relations = [
            item
            for item in relations
            if any(
                AgentWiki._norm_hint_path(
                    endpoint.split(":", 1)[0],
                )
                in topic_files
                for endpoint in (item.source, item.target)
            )
        ]
        if title and topic_items:
            allocation_items = ", ".join(
                f"{item.id} (`{item.symbol}`)" for item in topic_items
            )
            if topic_relations:
                allocation_items += ", " + ", ".join(
                    f"{item.id} (`{item.source.rsplit(':', 1)[-1]}` -> "
                    f"`{item.target.rsplit(':', 1)[-1]}`)"
                    for item in topic_relations
                )
            topic_allocations.append(f"{title}={allocation_items}")
    allocation = (
        " Candidate topic evidence (select only what serves the through-line): "
        + "; ".join(topic_allocations)
        + ". A selected topic must cite its own evidence, but unselected topics "
        "must not receive placeholder sections. R# relations may ground semantic "
        "architecture connections, but they do not require prose call claims. "
        "Use the listed symbol only when a prose claim genuinely needs it; do "
        "not shorten a method to its owner class."
        if topic_allocations
        else ""
    )
    relation_guidance = (
        ""
        if relations
        else (
            " No static relation facts are available. Do not fabricate a "
            "workflow between separate source items. Prefer a substantial "
            "source-supported mechanism, contract, or responsibility over "
            "sentences that only say what individual callables do; leave "
            "callable inventories to child pages."
        )
    )
    reserved = f"{intro_id} supplies the intro; " if intro_id else ""
    return (
        f"{reserved}a section may reuse an evidence item only for a different "
        "supported fact. Choose evidence for explanatory value, not quota: "
        "two or three well-chosen source items are enough for a normal Overview, and "
        "unallocated evidence should stay out of the prose. Sections may reuse "
        "a core implementation source when they make distinct claims about it. "
        "Keep sections semantically distinct and assign sources by their actual "
        "responsibility. "
        f"Implementation source catalog: "
        f"{catalog or '(none)'}.{allocation}{relation_guidance}"
    )


def _normalize_plan_support(
    plan: dict[str, Any],
    evidence: Sequence[EvidenceItem],
    relations: Sequence[RelationItem],
) -> dict[str, Any]:
    """Retain only claims and relation citations with executable evidence support."""

    evidence_by_id = {item.id: item for item in evidence}
    relations_by_id = {item.id: item for item in relations}
    normalized_sections = []
    for section in plan.get("sections") or []:
        normalized_claims = []
        for claim in section.get("claims") or []:
            ids = [str(item) for item in claim.get("evidence") or []]
            source_ids = [item for item in ids if item in evidence_by_id]
            relation_ids = [item for item in ids if item in relations_by_id]
            statement = str(claim.get("statement") or "")
            cited_evidence = [evidence_by_id[item] for item in source_ids]
            statement = _normalize_callable_command_labels(
                statement,
                cited_evidence,
            )
            claim["statement"] = statement
            role = str(claim.get("role") or infer_claim_role(statement))
            inferred_role = infer_claim_role(statement)
            code_identifiers = set(re.findall(r"`([^`\n]+)`", statement))
            if (
                role == "flow"
                and not is_interaction_claim(statement)
                and inferred_role != "flow"
                and len(code_identifiers) >= 2
            ):
                # Model role labels are hints, not evidence. A local statement
                # can name its owner and stored type without asserting a
                # component handoff; retain the source-backed fact under its
                # deterministic role instead of forcing an impossible repair.
                role = inferred_role
                claim["role"] = role
            if role != "flow":
                if (
                    not cited_evidence
                    or (
                        not _claim_has_local_support(statement, cited_evidence)
                        and not _is_evidence_provenance_claim(
                            statement,
                            cited_evidence,
                        )
                    )
                    or _method_owner_generalizations(statement, cited_evidence)
                    or describes_private_entry(statement, role=role)
                ):
                    continue
                if relation_ids and source_ids:
                    claim["evidence"] = [
                        item for item in ids if item not in relations_by_id
                    ]
                normalized_claims.append(claim)
                continue

            matching_relations = {
                item
                for item in relation_ids
                if relation_matches_claim(statement, relations_by_id[item])
            }
            known_relation_pair = any(
                relation_endpoints_named(statement, item) for item in relations
            )
            source_supported = not known_relation_pair and any(
                evidence_matches_claim(statement, evidence_by_id[item])
                for item in source_ids
            )
            if not matching_relations and not source_supported:
                continue
            claim["evidence"] = [
                item
                for item in ids
                if item not in relations_by_id or item in matching_relations
            ]
            normalized_claims.append(claim)
        section["claims"] = normalized_claims
        if normalized_claims:
            normalized_sections.append(section)
    plan["sections"] = normalized_sections

    admitted_thesis = _supported_thesis(plan.get("thesis"), evidence, relations)
    if admitted_thesis is None:
        candidates = [
            claim
            for section in normalized_sections
            for claim in section.get("claims") or []
        ]
        framing_sources = [plan.get("purpose") or {}] + [
            section.get("lead") or {} for section in normalized_sections
        ]
        candidates.extend(
            {
                "statement": statement,
                "evidence": list(framing.get("evidence") or []),
                "role": "purpose",
            }
            for framing in framing_sources
            for raw_statement in framing.get("statements") or []
            if (statement := str(raw_statement or "").strip())
        )
        role_priority = {
            "purpose": 0,
            "entry": 1,
            "responsibility": 2,
            "contract": 3,
            "flow": 4,
            "component": 5,
        }
        candidates.sort(
            key=lambda claim: role_priority.get(
                str(
                    claim.get("role")
                    or infer_claim_role(str(claim.get("statement") or ""))
                ),
                6,
            )
        )
        for claim in candidates:
            candidate = {
                "statement": claim.get("statement"),
                "evidence": list(claim.get("evidence") or []),
            }
            admitted_thesis = _supported_thesis(candidate, evidence, relations)
            if admitted_thesis is not None:
                plan["thesis"] = candidate
                break

    return plan


def _plan_quality_warnings(
    meta: Dict[str, Any],
    plan: dict[str, Any],
    evidence: List[EvidenceItem],
    relations: Sequence[RelationItem] = (),
) -> List[str]:
    """Validate whether a fact plan is dense enough for its page role."""

    sections = plan.get("sections") or []
    warnings = []
    if (
        meta.get("id") == "overview"
        and architecture_contract_from_plan(plan.get("architecture")) is None
    ):
        warnings.append(
            "Overview needs one valid semantic architecture plan with 4-10 "
            "evidence-backed roles, at least three layers, one connected "
            "primary path, and only supported boundaries"
        )
    story_origin = str((plan.get("story") or {}).get("origin") or "")
    if story_origin in {"planned", "mixed"}:
        finalized = finalize_story_ir(
            plan,
            available_ids=[item.id for item in (*evidence, *relations)],
        )
        for error in story_quality_report(finalized)["story_errors"]:
            warnings.append(f"story plan: {error}")
    page_title = str(meta.get("title") or "")
    page_is_about_helpers = bool(
        re.search(r"\b(?:helpers?|utilit(?:y|ies))\b", page_title, re.IGNORECASE)
    )
    declared_child_terms = [
        _prose_terms(str(child.get("title") or ""))
        for child in meta.get("children") or []
        if isinstance(child, dict)
    ]
    public_evidence = sum(
        not re.search(
            r"(?:^|[:.])_[A-Za-z]\w*(?:\(\))?$",
            item.symbol,
        )
        for item in evidence
    )
    for section in sections:
        title = str(section.get("title") or "untitled")
        entry_section = is_entry_only_section_title(title)
        if (
            not page_is_about_helpers
            and public_evidence >= 2
            and re.search(
                r"\b(?:helpers?|utilit(?:y|ies))\b",
                title,
                re.IGNORECASE,
            )
            and not any(
                terms and len(terms & _prose_terms(title)) / len(terms) >= 0.6
                for terms in declared_child_terms
            )
        ):
            warnings.append(
                f"section {title!r} elevates incidental helpers over the page's "
                "core responsibility"
            )
        for claim in section.get("claims") or []:
            statement = str(claim.get("statement") or "")
            role = str(claim.get("role") or infer_claim_role(statement))
            if describes_private_entry(statement, role=role) or (
                entry_section
                and not is_interaction_claim(statement)
                and describes_private_entry(statement, role="entry")
            ):
                warning = (
                    f"section {title!r} describes a private helper as a user "
                    "entry point"
                )
                if warning not in warnings:
                    warnings.append(warning)
            command_identifiers = re.findall(
                r"\bcommand\s+`([^`\n]+)`",
                statement,
                re.IGNORECASE,
            )
            if command_identifiers:
                cited = {str(item) for item in claim.get("evidence") or []}
                for identifier in command_identifiers:
                    leaf = re.sub(
                        r"\([^)]*\)$",
                        "",
                        identifier.rsplit(":", 1)[-1],
                    ).rsplit(".", 1)[-1]
                    matching = [
                        item
                        for item in evidence
                        if item.id in cited
                        and re.sub(
                            r"\([^)]*\)$",
                            "",
                            item.symbol.rsplit(":", 1)[-1],
                        ).rsplit(".", 1)[-1]
                        == leaf
                    ]
                    if matching and all(
                        item.kind in {"class", "function", "method"}
                        for item in matching
                    ):
                        warnings.append(
                            f"claim {statement!r} describes a code callable as "
                            "a CLI command"
                        )
            cited_evidence = [
                item
                for item in evidence
                if item.id in {str(value) for value in claim.get("evidence") or []}
            ]
            for item in _method_owner_generalizations(statement, cited_evidence):
                warnings.append(
                    f"claim {statement!r} generalizes method evidence "
                    f"`{item.symbol}` to its owner class"
                )
            for identifier, stated_kind in re.findall(
                r"`([^`\n]+)`\s+(class|function|method)\b",
                statement,
                re.IGNORECASE,
            ):
                normalized_identifier = re.sub(
                    r"\([^)]*\)$",
                    "",
                    identifier.rsplit(":", 1)[-1],
                ).lower()
                matching = [
                    item
                    for item in cited_evidence
                    if re.sub(
                        r"\([^)]*\)$",
                        "",
                        item.symbol.rsplit(":", 1)[-1],
                    ).lower()
                    == normalized_identifier
                ]
                actual_kinds = {
                    item.kind.lower()
                    for item in matching
                    if item.kind.lower() in {"class", "function", "method"}
                }
                if actual_kinds and stated_kind.lower() not in actual_kinds:
                    warnings.append(
                        f"claim {statement!r} labels `{identifier}` as "
                        f"{stated_kind.lower()}, but cited evidence records "
                        f"{'/'.join(sorted(actual_kinds))}"
                    )

    source_ids = {item.id for item in evidence}
    evidence_by_id = {item.id: item for item in evidence}
    relations_by_id = {item.id: item for item in relations}
    thesis = plan.get("thesis") or {}
    admitted_thesis = _supported_thesis(thesis, evidence, relations)
    if admitted_thesis is None:
        warnings.append("page thesis must be a source-grounded claim")
    else:
        thesis_statement, _thesis_ids = admitted_thesis
        if _sentence_boundary_count(thesis_statement) > 1:
            warnings.append("page thesis must contain exactly one sentence")

    claims = [claim for section in sections for claim in section.get("claims") or []]
    role_counts: dict[str, int] = {}
    supported_flows = []
    invalid_flows: list[tuple[str, list[str]]] = []
    invalid_source_claims: list[str] = []
    multi_sentence_claims = []
    narrates_evidence_ids = False
    narrates_relation_anchors = False
    require_relation_backing = meta.get("id") == "overview"
    for claim in claims:
        statement = str(claim.get("statement") or "")
        if _sentence_boundary_count(statement) > 1:
            multi_sentence_claims.append(statement)
        narrates_evidence_ids |= bool(re.search(r"(?<!\[)\b[ER]\d+\b", statement))
        narrates_relation_anchors |= bool(
            re.search(
                r"\b(?:as (?:shown|indicated) by|according to) (?:the )?"
                r"(?:reference|relation)|"
                r"`[^`\n]+\.(?:py|pyi|go|rs|ts|tsx|js|jsx|c|h|cc|cpp|hpp|"
                r"java|rb|php|cs|kt|kts|swift|scala):\d+(?:-\d+)?`",
                statement,
                re.IGNORECASE,
            )
        )
        role = str(claim.get("role") or infer_claim_role(statement))
        role_counts[role] = role_counts.get(role, 0) + 1
        claim_evidence = [str(item) for item in claim.get("evidence") or []]
        cited_source_items = [
            evidence_by_id[item] for item in claim_evidence if item in evidence_by_id
        ]
        if (
            role != "flow"
            and cited_source_items
            and not _claim_has_local_support(statement, cited_source_items)
        ):
            warnings.append(
                f"claim {statement!r} is not supported by concrete terms in "
                "its cited source evidence"
            )
        if role != "flow" and not any(item in source_ids for item in claim_evidence):
            invalid_source_claims.append(statement)
        if role == "flow":
            cited_relations = [
                relations_by_id[item]
                for item in claim_evidence
                if item in relations_by_id
            ]
            cited_evidence = [
                evidence_by_id[item]
                for item in claim_evidence
                if item in evidence_by_id
            ]
            known_relation_pair = any(
                relation_endpoints_named(statement, item) for item in relations
            )
            source_stated = any(
                evidence_matches_claim(statement, item) for item in cited_evidence
            )
            if is_interaction_claim(statement) and (
                (
                    bool(cited_relations)
                    and any(
                        relation_matches_claim(statement, item)
                        for item in cited_relations
                    )
                )
                or (
                    not cited_relations
                    and source_stated
                    and (not require_relation_backing or not known_relation_pair)
                )
            ):
                supported_flows.append(claim)
            else:
                invalid_flows.append((statement, claim_evidence))

    if narrates_evidence_ids:
        warnings.append(
            "claim statements must not narrate evidence IDs; use only the "
            "evidence array"
        )
    if narrates_relation_anchors:
        warnings.append(
            "claim statements must not narrate relation anchors or source line "
            "references"
        )
    if multi_sentence_claims:
        warnings.append(
            f"{len(multi_sentence_claims)} claim statement(s) contain multiple "
            "sentences; keep each claim to one sentence"
        )
    if invalid_flows:
        for statement, ids in invalid_flows:
            cited_relations = [
                relations_by_id[item] for item in ids if item in relations_by_id
            ]
            endpoints = "; ".join(
                f"{item.id}: `{item.source}` -> `{item.target}`"
                for item in cited_relations
            )
            detail = (
                f"; name both endpoints from {endpoints}"
                if endpoints
                else (
                    "; cite one matching source-to-target R# relation, or one E# "
                    "source body only when no static relation exists for the "
                    "named endpoint pair"
                )
            )
            warnings.append(
                f"flow claim {statement!r} is not an explicit component "
                f"handoff{detail}"
            )
    if invalid_source_claims:
        warnings.append(
            f"{len(invalid_source_claims)} non-flow claim(s) cite only static "
            "relations; purpose, responsibility, contract, entry, and component "
            "claims require E# source evidence"
        )
    section_evidence_ids = {
        str(item)
        for claim in claims
        for item in claim.get("evidence") or []
        if str(item).startswith("E")
    }
    for child in meta.get("children") or []:
        if not isinstance(child, dict):
            continue
        child_title = str(child.get("title") or "").strip()
        child_files = {
            AgentWiki._norm_hint_path(str(file))
            for file in child.get("files") or []
            if str(file).strip()
        }
        child_ids = {
            item.id
            for item in evidence
            if AgentWiki._norm_hint_path(item.file) in child_files
        }
        if child_title and child_ids and not child_ids & section_evidence_ids:
            warnings.append(
                f"parent page needs a section-level {child_title!r} fact "
                "grounded in its allocated evidence"
            )
    component_claims = role_counts.get("component", 0)
    if (
        meta.get("id") == "overview"
        and len(claims) >= 4
        and component_claims / len(claims) > 0.65
        and not supported_flows
    ):
        warnings.append(
            "page is dominated by isolated component facts instead of a system "
            "explanation"
        )
    plan_markdown = "\n\n".join(
        [
            f"## {section.get('title', '')}\n\n"
            + " ".join(
                str(claim.get("statement") or "").rstrip(".") + "."
                for claim in section.get("claims") or []
            )
            for section in sections
            if section.get("title") and section.get("claims")
        ]
    )
    supported_thesis = _supported_thesis(
        plan.get("thesis"),
        evidence,
        relations,
    )
    thesis_markdown = supported_thesis[0] if supported_thesis is not None else ""
    full_plan_markdown = "\n\n".join(
        item for item in (thesis_markdown, plan_markdown) if item
    )
    if _duplicate_prose_blocks(full_plan_markdown):
        warnings.append(
            "page thesis or sections substantially repeat an admitted fact; "
            "keep the richer fact once and use a distinct thesis"
        )
    synthesis = _section_synthesis_report(plan_markdown)
    if not synthesis["section_synthesis_valid"]:
        warnings.append(
            "page plan is dominated by isolated operation sections: "
            + ", ".join(synthesis["isolated_catalog_sections"])
            + "; reorganize around shared state, lifecycle, or request handoffs"
        )

    if meta.get("id") != "overview":
        density = _narrative_density_report(full_plan_markdown)
        if not density["narrative_density_valid"]:
            warnings.append(
                "page reads as a callable catalog; combine related operations "
                "around shared state, lifecycle, or request handoffs"
            )
        distinct_thesis = supported_thesis is not None
        if supported_thesis is not None:
            thesis_statement = supported_thesis[0]
            thesis_subject = _leading_code_subject(thesis_statement)
            thesis_terms = _redundancy_terms(thesis_statement)
            for claim in claims:
                claim_statement = str(claim.get("statement") or "")
                claim_terms = _redundancy_terms(claim_statement)
                smaller = min(len(thesis_terms), len(claim_terms))
                repeats_thesis = (
                    thesis_statement.strip().casefold()
                    == claim_statement.strip().casefold()
                ) or bool(
                    thesis_subject
                    and thesis_subject == _leading_code_subject(claim_statement)
                    and smaller >= 5
                    and len(thesis_terms & claim_terms) / smaller >= 0.8
                )
                if repeats_thesis:
                    distinct_thesis = False
                    break
        supported_facts = len(claims) + int(distinct_thesis)
        if len(evidence) >= 2 and supported_facts < 2:
            warnings.append(
                "page needs at least two supported facts when multiple source "
                "evidence items are available"
            )
        return warnings

    narrative_facts = len(claims) + int(supported_thesis is not None)
    if narrative_facts < _OVERVIEW_MIN_SECTIONS + 1:
        warnings.append(
            "Overview needs one thesis and at least two supported narrative claims"
        )
    density = _narrative_density_report(plan_markdown)
    if not density["narrative_density_valid"]:
        warnings.append(
            "Overview reads as a callable catalog; explain responsibilities, "
            "mechanisms, or handoffs instead of listing one operation per topic"
        )
    if len(sections) < _OVERVIEW_MIN_SECTIONS:
        warnings.append("Overview needs at least two complementary sections")
    if len(sections) > _OVERVIEW_MAX_SECTIONS:
        warnings.append(
            "Overview exceeds the editorial section budget of four; remove "
            "the least essential branch"
        )
    if len(claims) > _OVERVIEW_MAX_CLAIMS:
        warnings.append(
            "Overview exceeds the editorial claim budget of four; keep only "
            "claims required to answer the reader question"
        )
    for section in sections:
        section_claims = list(section.get("claims") or [])
        if len(section_claims) > _OVERVIEW_MAX_CLAIMS_PER_SECTION:
            warnings.append(
                f"Overview section {str(section.get('title') or 'untitled')!r} "
                "exceeds the per-section claim budget of two"
            )
    intro = _readme_intro(evidence)
    intro_terms = _prose_terms(intro[0]) if intro is not None else set()
    require_source_diversity = sum(item.id.startswith("E") for item in evidence) >= 2
    page_sources = (
        {item for item in supported_thesis[1] if str(item).startswith("E")}
        if supported_thesis is not None
        else set()
    )
    prior_section_terms: List[tuple[str, set[str]]] = []
    for section in sections:
        title = str(section.get("title") or "untitled")
        useful_claims = []
        for claim in section.get("claims") or []:
            statement = _format_supported_literals(
                str(claim.get("statement") or "").strip()
            )
            terms = _prose_terms(statement)
            redundant = (
                bool(intro_terms)
                and len(terms) >= 4
                and len(terms & intro_terms) / len(terms) >= 0.8
            )
            if redundant:
                continue
            role = str(claim.get("role") or infer_claim_role(statement))
            if describes_private_entry(statement, role=role):
                warning = f"section {title!r} describes a private helper as a user entry point"
                if warning not in warnings:
                    warnings.append(warning)
                continue
            if re.search(
                r"`?[\w./-]+\.(?:py|go|rs|ts|tsx|js|jsx|c|h|cc|cpp|java|rb|"
                r"php|cs|kt|kts)`?\s+(?:file\s+)?subsystem\b",
                statement,
                flags=re.IGNORECASE,
            ):
                warnings.append(f"section {title!r} names a source file as a subsystem")
                continue
            ids = [str(item) for item in claim.get("evidence") or []]
            candidate = f"{statement.rstrip('.')}." + "".join(
                f" [{item}]" for item in ids
            )
            claim_report = grounding_report(candidate, evidence, relations)
            if any(
                claim_report[key]
                for key in (
                    "unknown_citations",
                    "unknown_files",
                    "unsupported_identifiers",
                    "promotional_phrases",
                )
            ):
                continue
            useful_claims.append(claim)
            source_ids = {
                str(item)
                for item in claim.get("evidence") or []
                if str(item).startswith("E")
            }
            page_sources.update(source_ids)
        if not useful_claims:
            warnings.append(
                f"section {title!r} needs one publishable, non-redundant claim"
            )
        section_terms = set().union(
            *(
                _prose_terms(str(claim.get("statement") or ""))
                for claim in useful_claims
            )
        )
        for prior_title, prior_terms in prior_section_terms:
            smaller = min(len(section_terms), len(prior_terms))
            overlap = (
                len(section_terms & prior_terms) / smaller if smaller >= 6 else 0.0
            )
            if overlap >= 0.8:
                warnings.append(
                    f"section {title!r} substantially repeats section {prior_title!r}"
                )
                break
        prior_section_terms.append((title, section_terms))
    if require_source_diversity and len(page_sources) < 2:
        warnings.append("Overview must use at least two source evidence IDs")
    return warnings


_PLAN_REPAIR_PROMPT = """\
Revise the source-grounded fact plan below.

Page title: {title}
Planning guidance: {guidance}
Evidence allocation: {constraints}

Problems:
{problems}

Current plan:
{plan}

Source evidence:
{evidence}

Static reference relations:
{relations}

Return ONLY JSON with the same grounded thesis, story, architecture, and
sections/claims/role/evidence shape. Resolve every listed problem without
inventing files, symbols, APIs, relationships, or behavior. Respect the
page-specific editorial budget as a hard ceiling. A supported claim is eligible
for publication, not automatically entitled to space: delete lower-priority
detail when it does not answer the reader question. For missing roles or
relation use, replace a weaker claim before adding one. For repetition or
catalog-density problems, consolidate or delete claims instead of preserving an
inventory. Count the claims in the returned JSON before responding. Keep every
remaining claim concrete, use exactly one sentence per thesis or claim
statement, and cite only provided evidence IDs. A flow claim must
explicitly name at least two components,
describe their handoff in the listed source-to-target direction, and cite its
matching R# relation. Only when no static relation exists for that endpoint
pair may it cite one E# source body that contains both endpoints. Use
responsibility or contract when neither form of evidence supports a component
handoff; do not force such a claim into flow or attach an unrelated relation.
Use direct subject-verb-object facts; do not use allows, enables, facilitates,
efficient, optimize, quick, flexible, easy, powerful, or other benefit claims.
Put commands, paths, and code identifiers in backticks. Build a system
explanation rather than an inventory of isolated symbols. Never mention E# or
R# IDs, relation anchors, source line numbers, or phrases such as "as indicated
by the reference" inside a statement; record evidence only in the evidence
array.
When this is an Overview, preserve or repair its `architecture`: use 4-10
plain-language architectural roles across at least three layers, a connected
3-7 role primary path, semantic connection labels, and only evidence-backed
boundaries. Components name responsibilities, never files, callables, or
source subsystems. Do not label connections calls, depends on, imports, or
references. When this is not an Overview, omit `architecture`.
Keep one cited reader question and one ordered story beat for every returned
section. Use the exact section titles. Every beat after the first needs a
single cited transition that connects the prior beat to the next mechanism
without copying a claim. Use only the editorial roles orientation, entry,
mechanism, decision, handoff, boundary, and outcome.
When a problem reports isolated operation sections or component-dominated
facts, reorganize related calls around the state or lifecycle they implement.
Prefer one richer supported claim that connects sequential operations over
separate sentences that only list what each method does. Do not invent a call
edge when the evidence does not show one. When the thesis repeats a section
fact, keep the richer fact in its section and replace the thesis with a distinct
supported statement that scopes the whole page.
"""


_PAGE_PROMPT = """\
You are writing one page of a developer wiki for the {repo} codebase.

Page title: {title}
What it should cover: {summary}

Approved fact plan:
{plan}

Source evidence:
{evidence}

Static reference relations:
{relations}

Write the page as GitHub-flavored Markdown:
- Start with a short, cited intro paragraph that states only the repository
  purpose and page scope (no H1 title; the app adds it). Leave commands,
  execution steps, and subsystem details to their planned sections.
- Follow the approved fact plan. Explain the subsystem, its key pieces, and
  their interactions in clear prose with ## / ### subheadings.
- Render every planned claim exactly once as one concrete sentence. Use one
  paragraph per section and do not add sentences that are not themselves
  planned claims; a planned rationale claim is rendered as the reason it
  states, not softened into a benefit.
- Put an evidence marker such as [E1] or [R1] in every substantive paragraph.
- End each intro or section paragraph with its combined evidence markers; do
  not place citations only in the middle of a paragraph.
- Use `inline code` only for identifiers and paths present in the evidence.
- Do not invent files, symbols, APIs, relationships, or behavior.
- Use factual engineering language. Do not call anything powerful, efficient,
  comprehensive, crucial, flexible, responsive, user-friendly, invaluable, or
  productivity-enhancing. End a sentence after the supported mechanism instead
  of adding a generic benefit or justification clause.
- Name a subsystem by its concrete component or responsibility, not by appending
  "subsystem" to a source filename. Avoid "this page/document explains" prose.
- Do not draw a diagram; the application renders the static graph separately.
Return only the Markdown (no JSON, no commentary)."""


_REPAIR_PROMPT = """\
Revise the Markdown below so it satisfies the source-grounding checks.

Problems:
{problems}

Approved fact plan:
{plan}

Evidence:
{evidence}

Relations:
{relations}

Draft:
{draft}

Keep useful explanations, but remove unsupported names and paths. Put [E#] or
[R#] evidence markers in every substantive paragraph, including the intro.
Preserve the supported fact plan: write an intro and a prose section for every
planned section instead of deleting sections to fix wording. Render every
planned claim exactly once as one concrete sentence. Remove unplanned benefit
or justification clauses instead of paraphrasing them. Remove paragraphs that
merely restate the intro or another section. Reusing an evidence item is valid
when the paragraph states a different supported fact.
The revision must contain at least {required_sections} H2 sections and
{required_blocks} substantive evidence-cited paragraphs. End every substantive
paragraph with its evidence marker(s); do not append unsupported sentences
after a citation.
Do not wrap the response in a Markdown code fence. Return only Markdown.
"""

_JOURNEY_PROMPT = """\
You are narrating how one call moves through the {repo} codebase, for a
reader who has never seen it. The index recorded this call path, in order:

{path}

Source for each stage:
{evidence}

For every stage write ONE sentence (at most 25 words) saying what happens to
the work at that stage, in plain words, using only what its source shows.
Name the stage's own callable in backticks; do not evaluate, do not add
facts the source does not show, and do not describe the next stage.

Return ONLY JSON: {{"stages":[{{"evidence":"E1","statement":"..."}}]}}"""


_STORY_REVIEW_PROMPT = """\
You are reviewing one page of a developer wiki as a newcomer to the {repo}
codebase would read it. Judge only what the page says; do not add facts.

Page:
{markdown}

Answer each question with a score from 0 to 2 (0 = the page does not say,
1 = partly or vaguely, 2 = clearly) and quote the page's words that support
your score, or "" when the score is 0:
- problem: what does this part of the code do for whoever calls or runs it,
  in plain words?
- path: where does work or data enter this part, and where does it leave?
- decision: what is the key decision, rule, or invariant the code enforces?
- failure: what breaks, or which case is handled, when the rule is violated?
Also report:
- jargon: true when the page uses words that belong to a documentation
  pipeline rather than to the repository (for example "admitted", "evidence
  pack", "grounded", "handoff", "beat"); otherwise false.
- repetition: true when two sentences say the same thing about the same
  symbol; otherwise false.
- notes: one sentence naming the single change that would most help a reader.

Return ONLY JSON:
{{"problem":{{"score":0,"quote":""}},"path":{{"score":0,"quote":""}},
"decision":{{"score":0,"quote":""}},"failure":{{"score":0,"quote":""}},
"jargon":false,"repetition":false,"notes":""}}"""


def _symbol_owners(evidence: Sequence[EvidenceItem]) -> set[str]:
    """The class and module names of the cited code (DockerSandboxSession,
    docker_session), which a test of that code names."""

    owners: set[str] = set()
    for item in evidence:
        stem = os.path.splitext(os.path.basename(item.file or ""))[0]
        if stem and stem not in ("__init__", "index", "main", "mod", "lib"):
            owners.add(stem)
        name = str(item.symbol or "").rsplit(":", 1)[-1].replace("()", "")
        parts = [part for part in name.split(".") if part]
        if len(parts) > 1:
            owners.add(parts[-2])
        elif parts and item.kind == "class":
            owners.add(parts[0])
    return {owner for owner in owners if len(owner) > 3}


def _names_an_owner(content: str, owners: set[str]) -> bool:
    return any(re.search(rf"\b{re.escape(owner)}\b", content) for owner in owners)


_CLAIM_CHECK_PROMPT = """\
You are checking a developer wiki page about the {repo} codebase against the
code it cites, so a reader is never told something the code does not do.

Statements, each with the evidence ids it cites:
{statements}

Source evidence:
{evidence}

A statement is unsupported when the cited code contradicts it, or when what it
says (an order of steps, a caller, a condition, a reason, a result) cannot be
seen in the cited code: a name or a docstring alone does not show behaviour.
These are unsupported unless the cited code shows them:
- what would go wrong without this code ("without X, Y would happen");
- an absolute: never, always, every, only, cannot;
- one function calling, building or handling something, when no cited body
  makes that call;
- behaviour of a function whose body is not in the evidence (only its
  signature, a header, or an import is).
A statement that generalises fairly from code shown is supported.

Return ONLY JSON: {{"unsupported":[{{"id":"...","why":"<under 20 words>"}}]}}
Return {{"unsupported":[]}} when every statement holds."""


# What each readability limit means, in words a model can act on.
_READABILITY_PROBLEMS = {
    "opening_not_plain": (
        "The first sentence leads with a code identifier or a pronoun such as It. "
        "Open by saying in plain words what this code does."
    ),
    "code_density": "There are too many code identifiers per sentence.",
    "code_led_sentences": "Too many sentences begin with a code identifier.",
    "too_few_plain_sentences": "Too few sentences are free of code identifiers.",
    "sentence_too_long": "At least one sentence runs past 45 words.",
    "page_too_long": "The page is too long; each point should be made once.",
    "too_little_prose": (
        "The page says too little in plain sentences; explain what the code "
        "does and why in at least a short paragraph."
    ),
}

_READABILITY_REWRITE_PROMPT = """\
Rewrite the statements below so a developer new to {repo} wants to keep reading.

Page title: {title}

What is wrong with them now:
{problems}

Statements:
{statements}

Source evidence:
{evidence}

Keep every fact, and do not add a fact, file, symbol or benefit. Say what the
code does for its caller first, in plain words, and name an identifier only
where the reader needs it to find the code. Most statements must not begin with
an identifier, and several must contain none. The statement with id "thesis"
must make sense as the page's first sentence: it must not begin with an identifier
or a word such as It or They{overview_rule}. Use one sentence per statement,
under 30 words. Drop nothing, but when two statements say the same thing, make
the second one add what the first left out. Do not call anything fast, simple,
powerful or easy.

Return ONLY JSON: {{"statements":[{{"id":"thesis","statement":"..."}}]}}
"""


_STYLE_REPAIR_PROMPT = """\
Make a minimal style edit to the Markdown below.

Flagged phrases:
{phrases}

Draft:
{draft}

Remove a flagged clause or sentence when it contains only a generic benefit;
do not replace it with a synonym. Otherwise replace only the flagged wording
and minimum surrounding grammar needed for factual prose. Preserve every
heading, paragraph, identifier, path, concrete mechanism, and evidence marker.
Do not merge or reorder technical claims. Return only Markdown.
"""


class AgentWiki:
    """Generate + serve a conceptual wiki for one repo (outline + pages)."""

    def __init__(
        self,
        bundle: Any,
        model: str,
        *,
        store: Optional[WikiStore] = None,
        llm: Any = None,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        story_review: bool = False,
        claim_check: bool = False,
        folder_pages: bool = False,
        source_retriever: Optional[Callable[[str, int], List[Any]]] = None,
        retrieval_identity: str = "",
        progress: Optional[Callable[[str, str], None]] = None,
        concise: bool = False,
        focused: bool = False,
        doc_outline: bool = False,
        doc_evidence: bool = False,
        repo_docs: Optional[Callable[[], Sequence[Any]]] = None,
        explore: bool = False,
        explore_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        self._bundle = bundle
        self._model = model
        self._llm = llm
        # Pages written by an agent that reads the repository itself
        # (``explore_writer``); only a local Claude Code can do that.
        self._explore = bool(explore) and (
            explore_runner is not None or str(model).startswith("claude-code/")
        )
        self._explore_runner = explore_runner
        self._enclosing: Dict[str, List[tuple]] = {}
        # One extra model call per generated page that grades the rendered
        # page as a reader would. Off by default so unit fixtures that count
        # model calls are unaffected; the web app turns it on.
        self._story_review_enabled = bool(story_review)
        self._claim_check_enabled = bool(claim_check)
        self._folder_outline_enabled = bool(folder_pages)
        self._tiers: Optional[Dict[str, str]] = None
        self._cache_llm_identity = getattr(llm, "cache_identity", "")
        self._api_base = api_base
        self._api_key = api_key
        self._store = store
        self._source_retriever = source_retriever
        self._retrieval_identity = retrieval_identity
        self._progress = progress or (lambda _stage, _page: None)
        self._concise = concise
        self._focused = focused
        # The repository's own documents steer the outline toward the code
        # they leave unexplained. Off by default: it changes what the outline
        # model is asked, and its effect on page quality is not yet measured.
        self._doc_outline = bool(doc_outline)
        # Sections of those documents that reach a page's cited code join its
        # evidence as D# items. Off by default for the same reason.
        self._doc_evidence = bool(doc_evidence)
        # ``repo_docs()`` returns ``(ref, text, grounding)`` per document; see
        # ``doc_grounding.ground_repository_docs``, the default.
        self._repo_docs_source = repo_docs
        self._repo_docs_cache: Optional[List[Any]] = None
        if source_retriever is not None and not retrieval_identity:
            raise ValueError("An injected Wiki retriever needs a cache identity")
        self._wb = WikiBuilder(bundle)  # reuse source() + symbol/citation helpers
        self._outline: Optional[Dict[str, Any]] = None
        self._pages: Dict[str, Dict[str, Any]] = {}
        self._retrieval_routes: Dict[tuple, tuple[str, ...]] = {}
        # FastAPI serves Wiki work in a thread pool. Coalesce concurrent cold
        # requests so one page/outline costs one provider call and one cache
        # publication instead of generating duplicate prose in parallel.
        self._outline_generation_lock = threading.Lock()
        self._page_generation_locks_guard = threading.Lock()
        self._page_generation_locks: Dict[str, Any] = {}
        self._page_evidence_locks_guard = threading.Lock()
        self._page_evidence_locks: Dict[str, Any] = {}
        self._page_evidence: Dict[str, List[EvidenceItem]] = {}
        # ``_retrieve`` records route provenance on the instance before
        # ``_evidence_items`` consumes it. Keep that short pair atomic across
        # page workers so one page cannot inherit another page's route labels.
        self._evidence_retrieval_lock = threading.Lock()
        # Page generation runs in a FastAPI worker thread. Preserve planning
        # observations per thread so tests and extensions that replace
        # ``_fact_plan`` keep the long-standing three-argument call contract.
        self._fact_plan_observations = threading.local()

    # -- caching -----------------------------------------------------------

    def _source_selection_identity(self) -> str:
        """Return the persisted source-selection identity, when available."""

        manifest = getattr(self._bundle, "manifest", None)
        digest = getattr(manifest, "source_selection_digest", None)
        if isinstance(digest, str) and digest:
            return digest
        selection = getattr(manifest, "source_selection", None)
        digest = getattr(selection, "digest", None)
        return digest if isinstance(digest, str) else ""

    def _cache_identity(
        self, suffix: str, *, prompt_version: Optional[str] = None
    ) -> str:
        """Return the unhashed identity used by the Wiki store.

        *prompt_version* names an earlier page prompt, to find what an older
        CodeNib wrote for the same snapshot (``earlier_page``).
        """

        entry = self._bundle.entry
        commit = getattr(entry, "commit_short", "") or getattr(entry, "base_commit", "")
        manifest = getattr(self._bundle, "manifest", None)
        indexes = getattr(manifest, "indexes", {})
        view_parts = []
        for name, view in sorted(indexes.items()):
            config = getattr(view, "config", {}) or {}
            config_hash = hashlib.sha1(
                json.dumps(
                    config,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ).hexdigest()[:10]
            metadata = getattr(view, "metadata", {}) or {}
            receipt = {
                key: metadata[key]
                for key in (
                    "artifact_digest",
                    "artifact_schema",
                    "batch_digest",
                    "builder_schema",
                    "digest",
                    "payload_digest",
                    "reuse_key",
                    "schema_version",
                    "tree_digest",
                )
                if key in metadata
            }
            receipt_hash = hashlib.sha1(
                json.dumps(
                    receipt,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ).hexdigest()[:10]
            view_parts.append(
                f"{name}:{getattr(view, 'status', '')}:"
                f"{getattr(view, 'commit', '')}:"
                f"{getattr(view, 'source_fingerprint', '')}:"
                f"{config_hash}:{receipt_hash}"
            )
        view_identity = ",".join(view_parts)
        source_identity = (
            getattr(manifest, "source_fingerprint", "")
            or getattr(manifest, "last_indexed_source_fingerprint", "")
            or getattr(manifest, "commit", "")
            or commit
        )
        source_selection_identity = self._source_selection_identity()
        # Every outline, the folder one too, follows the outline prompt: keyed
        # by the page prompt, each page prompt change re-planned the folders,
        # renamed them and so moved every page to a new key.
        prompt_version = prompt_version or (
            _OUTLINE_PROMPT_VERSION
            if suffix.startswith("outline")
            else _PAGE_PROMPT_VERSION
        )
        # Deliberately model-independent: the key identifies *what* was asked
        # (prompt version + repo snapshot + index state), not *who* answered.
        # Binding the model/endpoint into the key made every backend swap
        # discard the whole corpus (~800 pages, hours of generation). The
        # producing model is recorded in the cache entry instead — see
        # ``_write_cache`` — mirroring EdgeLabeler's namespace-only keying.
        raw = (
            f"stable-v3/{prompt_version}/"
            f"{getattr(entry, 'instance_id', 'repo')}@{commit}/"
            f"{source_identity}/{source_selection_identity}/"
            f"{view_identity}/{suffix}"
        )
        return (
            raw
            + ("/concise-v1" if self._concise else "")
            + ("/focused-v1" if self._focused else "")
            + ("/doc-outline-v1" if self._doc_outline else "")
            + ("/doc-evidence-v1" if self._doc_evidence else "")
            + (
                f"/explore-v{EXPLORE_VERSION}"
                if self._explore and not suffix.startswith(("outline", "architecture"))
                else ""
            )
            + (
                f"/retrieval={self._retrieval_identity}"
                if self._retrieval_identity
                else ""
            )
        )

    def _store_entry_id(
        self, suffix: str, *, prompt_version: Optional[str] = None
    ) -> str:
        """Return the collision-resistant primary key used by Wiki stores."""

        identity = self._cache_identity(suffix, prompt_version=prompt_version)
        return hashlib.sha256(identity.encode()).hexdigest()

    def _carry_entry_id(self, page_id: str) -> str:
        """The key of a page's latest good version, whatever the commit.

        A page is keyed by its commit and index state, so each commit left
        every page unwritten. This second key leaves those out: it names the
        page and the prompt that wrote it, and the stored copy carries a hash
        of each file it cites, so a later commit can tell whether the page
        still explains the code on disk (``_carried``).
        """

        raw = self._cache_identity(f"page_{page_id}")
        # Keep the prompt version and the options, drop the snapshot: the
        # identity is ``stable-v3/<prompt>/<repo>@<commit>/<source>/<sel>/
        # <views>/<suffix><options>``.
        head, _, rest = raw.partition("@")
        options = rest.split(f"/page_{page_id}", 1)[-1]
        identity = f"carry-v1/{head}/{page_id}{options}"
        return hashlib.sha256(identity.encode()).hexdigest()

    def _page_fingerprint(self, page: Dict[str, Any]) -> Dict[str, str]:
        """A hash of each file ``page`` cites, as the files are on disk now."""

        repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "")
        files = sorted(
            {
                str(c.get("file") or "")
                for c in page.get("citations") or ()
                if isinstance(c, dict) and c.get("file")
            }
        )
        found: Dict[str, str] = {}
        for file in files:
            try:
                with open(os.path.join(repo_dir, file), "rb") as handle:
                    data = handle.read()
            except OSError:
                found[file] = "missing"
                continue
            found[file] = hashlib.sha1(data).hexdigest()
        return found

    def _remember_page(self, page: Dict[str, Any]) -> None:
        """Keep a good page under its commit-free key (``_carry_entry_id``)."""

        if (
            self._store is None
            or not str(page.get("markdown") or "").strip()
            or self._cached_page_is_degraded(page)
            or (page.get("generation") or {}).get("mode") in {"degraded", "draft"}
            or page.get("stale")
        ):
            return
        entry = self._bundle.entry
        commit = str(
            getattr(entry, "commit_short", "") or getattr(entry, "base_commit", "")
        )
        try:
            self._store.publish(
                entry_id=self._carry_entry_id(str(page.get("id") or "")),
                repository_id=self._repository_id(),
                envelope={
                    "model": self._model,
                    "api_base": self._api_base or "",
                    "llm_identity": self._cache_llm_identity,
                    "data": {
                        "page": page,
                        "files": self._page_fingerprint(page),
                        "commit": commit,
                    },
                },
            )
        except WikiStoreCorruptionError:
            raise
        except (WikiStoreError, TypeError, ValueError) as exc:
            logger.warning("Could not keep the page for later commits: %s", exc)

    def _carried(self, page_id: str) -> Optional[Tuple[Dict[str, Any], List[str], str]]:
        """The page's latest good version, the files that changed since, its commit.

        An empty list of changed files means every file it cites is as it was
        when the page was written: the page still holds.
        """

        if self._store is None:
            return None
        try:
            stored = self._store.read(self._carry_entry_id(page_id))
            data = self._stored_data(stored) if stored is not None else None
        except WikiStoreError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("page"), dict):
            return None
        page = data["page"]
        if page.get("id") != page_id or not str(page.get("markdown") or "").strip():
            return None
        then = data.get("files") if isinstance(data.get("files"), dict) else {}
        now = self._page_fingerprint(page)
        changed = sorted(f for f in set(then) | set(now) if then.get(f) != now.get(f))
        return copy.deepcopy(page), changed, str(data.get("commit") or "")

    def _repository_id(self) -> str:
        entry = self._bundle.entry
        repository_id = str(
            getattr(entry, "instance_id", "") or getattr(entry, "repo", "") or ""
        )
        if not repository_id:
            raise ValueError("Wiki store requires a stable repository identity")
        return repository_id

    def _read_repo(
        self,
        prompt: str,
        repo_dir: str,
        *,
        json_schema: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Run the Wiki's own agent once in *repo_dir*, allowed to read it
        and nothing else; ``{"text", "structured", ...}``.

        Claude Code for a ``claude-code/*`` Wiki, Codex (in its read-only
        sandbox) for a ``codex/*`` one, so each writer is handed a model it
        knows.
        """

        from ..llm import codex_cli

        if codex_cli.is_codex_model(self._model):
            name = self._model[len(codex_cli.PREFIX) :]
            answer = codex_cli.exec_codex(
                prompt,
                cwd=Path(repo_dir),
                sandbox="read-only",
                model=None if name in ("", "default") else name,
                json_schema=(
                    codex_cli.strict_schema(json_schema) if json_schema else None
                ),
                timeout=_EXPLORE_TIMEOUT,
            )
            if answer["error"]:
                raise codex_cli.CodexError(f"Codex failed: {answer['error']}")
            if isinstance(answer.get("structured"), dict):
                answer["structured"] = codex_cli.drop_nulls(answer["structured"])
            return answer
        from ..llm.claude_code import run as claude_run

        return claude_run(
            prompt,
            model=self._model,
            read_dir=repo_dir,
            json_schema=json_schema,
            timeout=_EXPLORE_TIMEOUT,
        )

    def can_read_repo(self) -> bool:
        """Whether the agent :meth:`_read_repo` runs is installed here."""

        from ..llm import claude_code, codex_cli

        if self._explore_runner is not None:
            return True
        if codex_cli.is_codex_model(self._model):
            return codex_cli.available()
        return claude_code.available()

    def _client(self):
        if self._llm is None:
            from ..llm.claude_code import chat_for

            self._llm = chat_for(
                self._model,
                temperature=0.2,
                max_tokens=4096,
                api_base=self._api_base,
                api_key=self._api_key,
            )
        return self._llm

    @staticmethod
    def _page_cache_suffix(meta: Dict[str, Any]) -> str:
        """Bind a cached page to the outline metadata that steered retrieval."""

        identity = hashlib.sha1(
            json.dumps(
                meta,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        ).hexdigest()[:12]
        return f"page_{meta.get('id', 'page')}_{identity}"

    def _read_cache(self, suffix: str) -> Optional[Any]:
        if self._store is None:
            return None
        stored = self._store.read(self._store_entry_id(suffix))
        return self._stored_data(stored) if stored is not None else None

    @staticmethod
    def _stored_data(entry: WikiStoredEntry) -> Any:
        envelope = entry.envelope
        if not isinstance(envelope, Mapping) or "data" not in envelope:
            raise WikiStoreCorruptionError(
                f"Wiki entry {entry.entry_id!r} has no data envelope"
            )
        return envelope["data"]

    def _cache_generation_lock(self, suffix: str) -> Any:
        if self._store is not None:
            return self._store.generation_guard(self._store_entry_id(suffix))
        return nullcontext()

    @staticmethod
    def _cached_page_is_degraded(page: Any) -> bool:
        """Return whether persisted prose is intentionally hidden from readers."""

        if not isinstance(page, dict):
            return False
        generation = page.get("generation") or {}
        grounding = page.get("grounding") or {}
        return bool(
            generation.get("mode") == "degraded"
            and (
                generation.get("fallback") == "fact_plan"
                or (page.get("quality") or {}).get("valid") is False
                or grounding.get("valid") is False
            )
        )

    @staticmethod
    def _cached_page_needs_operator_retry(page: Any) -> bool:
        """Return whether an operator should revisit any degraded generation."""

        if not isinstance(page, dict):
            return False
        return (page.get("generation") or {}).get("mode") == "degraded"

    @staticmethod
    def _cached_page_needs_regeneration(page: Any) -> bool:
        """Return whether a bad persisted page is due for a bounded retry.

        A failed planning pass still carries useful evidence metadata, so it is
        written for auditability.  It is not durable Wiki content, though: a
        later process may have a healthy provider response and should get a
        bounded, cooled-down chance to replace it instead of serving diagnostic
        prose forever or retrying it on every process restart.
        """

        if not AgentWiki._cached_page_is_degraded(page):
            return False
        generation = page.get("generation") or {}
        retry = generation.get("retry") or {}
        attempts = int(retry.get("attempts") or 0)
        if attempts >= _MAX_DEGRADED_PAGE_RETRIES:
            return False
        next_attempt_epoch = retry.get("next_attempt_epoch")
        return not isinstance(next_attempt_epoch, (int, float)) or time() >= float(
            next_attempt_epoch
        )

    @staticmethod
    def _record_page_retry(
        page: Any,
        *,
        previous: Any = None,
        now_epoch: Optional[float] = None,
    ) -> None:
        """Persist retry state on an attempted page without changing prose."""

        if not isinstance(page, dict):
            return
        generation = page.get("generation")
        if not isinstance(generation, dict):
            return
        previous_generation = (
            previous.get("generation") if isinstance(previous, dict) else None
        ) or {}
        previous_retry = previous_generation.get("retry") or {}
        previous_retryable = AgentWiki._cached_page_is_degraded(previous)
        attempts = int(previous_retry.get("attempts") or 0)
        if previous_retryable:
            attempts += 1
        retryable = AgentWiki._cached_page_is_degraded(page)
        if not retryable and not previous_retryable:
            return
        now = time() if now_epoch is None else float(now_epoch)
        if retryable and attempts < _MAX_DEGRADED_PAGE_RETRIES:
            state = "scheduled"
            next_attempt_epoch: Optional[float] = now + (
                _DEGRADED_PAGE_FIRST_RETRY_SECONDS
                if attempts == 0
                else _DEGRADED_PAGE_RETRY_COOLDOWN_SECONDS
            )
        elif retryable:
            state = "exhausted"
            next_attempt_epoch = None
        else:
            state = "recovered"
            next_attempt_epoch = None
        generation["retry"] = {
            "state": state,
            "attempts": attempts,
            "max_attempts": _MAX_DEGRADED_PAGE_RETRIES,
            "last_attempt_epoch": round(now, 3),
            "next_attempt_epoch": (
                round(next_attempt_epoch, 3) if next_attempt_epoch is not None else None
            ),
        }

    def _write_cache(self, suffix: str, data: Any) -> None:
        envelope = {
            # Provenance only — none of this is part of the cache key, so a
            # later backend swap reuses this entry.
            "model": self._model,
            "api_base": self._api_base or "",
            "llm_identity": self._cache_llm_identity,
            "data": data,
        }
        if self._store is None:
            return
        try:
            self._store.publish(
                entry_id=self._store_entry_id(suffix),
                repository_id=self._repository_id(),
                envelope=envelope,
            )
        except WikiStoreCorruptionError:
            raise
        except (WikiStoreError, TypeError, ValueError) as exc:
            logger.warning("Could not publish Wiki cache: %s", exc)

    # -- outline + nav -----------------------------------------------------

    def outline(self) -> Dict[str, Any]:
        if self._outline is not None:
            return self._outline
        with _bounded_generation_lock(self._outline_generation_lock):
            if self._outline is not None:
                return self._outline
            suffix = self._outline_suffix()
            with self._cache_generation_lock(suffix):
                cached = self._read_cache(suffix) or self._adopt_page_keyed_outline(
                    suffix
                )
                if cached and cached.get("pages") and not cached.get("error"):
                    self._outline = cached
                    return cached
                if self._folder_outline_enabled:
                    data = self._folder_outline()
                    if data.get("pages"):
                        self._normalize(data["pages"], seen=set(), first=True)
                        self._outline = data
                        self._write_cache(suffix, data)
                        return data
                options: Dict[str, Any] = (
                    {"concise": True} if self._concise or self._focused else {}
                )
                if self._doc_outline:
                    options["docs_context"] = self._docs_outline_context()
                data = generate_outline(
                    self._bundle, self._model, llm=self._client(), **options
                )
                self._normalize(data.get("pages", []), seen=set(), first=True)
                self._outline = data
                if data.get("pages") and not data.get("error"):
                    self._write_cache("outline", data)
                return data

    def _folder_map(self) -> str:
        """The Overview's map of a folder outline: each folder, its page and
        its largest files. Only facts read off the tree: a model's summary of
        a folder here would be a claim nothing on the page supports."""

        if not self._folder_outline_enabled or not self._outline:
            return ""
        rows: List[str] = []

        def walk(pages: List[Dict[str, Any]], depth: int) -> None:
            for page in pages:
                folder = str(page.get("folder") or "")
                if page.get("file"):
                    rows.append(
                        f"| `{page['file']}` | {'· ' * depth}"
                        f"[{page.get('title') or page['id']}](?p={page['id']}) | |"
                    )
                elif folder and page.get("id") != "overview":
                    files = ", ".join(
                        f"`{str(path).rsplit('/', 1)[-1]}`"
                        for path in (page.get("files") or [])[:3]
                    )
                    rows.append(
                        f"| `{folder}/` | {'· ' * depth}"
                        f"[{page.get('title') or page['id']}](?p={page['id']}) "
                        f"| {files} |"
                    )
                walk(page.get("children") or [], depth + 1)

        walk(self._outline.get("pages") or [], 0)
        if not rows:
            return ""
        return (
            "\n\n## Where things are\n\n"
            "| Folder | Page | Files |\n| --- | --- | --- |\n" + "\n".join(rows) + "\n"
        )

    def _stored_outline(self) -> Optional[Dict[str, Any]]:
        """The stored outline, adopting one kept under the page prompt."""

        suffix = self._outline_suffix()
        return self._read_cache(suffix) or self._adopt_page_keyed_outline(suffix)

    def _adopt_page_keyed_outline(self, suffix: str) -> Optional[Dict[str, Any]]:
        """Keep the folder outline an older CodeNib stored under the page prompt.

        Its pages are keyed by its folders; planning again would rename them
        and leave every written page unreachable. Read once, moved to its key.
        """

        if suffix == "outline" or self._store is None:
            return None
        try:
            stored = self._store.read(
                self._store_entry_id(suffix, prompt_version=_PAGE_PROMPT_VERSION)
            )
            data = self._stored_data(stored) if stored is not None else None
        except WikiStoreError:
            return None
        if not isinstance(data, dict) or not data.get("pages") or data.get("error"):
            return None
        self._write_cache(suffix, data)
        return data

    def _outline_suffix(self) -> str:
        """The outline's cache entry: folder plans and model plans never mix."""

        return "outline-folders" if self._folder_outline_enabled else "outline"

    def _folder_outline(self) -> Dict[str, Any]:
        """The outline read off the folders (``folder_outline``); never raises."""

        try:
            source_reader = getattr(self._bundle, "source_reader", None)
            paths = getattr(source_reader, "file_paths", None)
            symbols = list(self._wb._symbols())
            if paths is None:
                paths = {symbol.file for symbol in symbols if symbol.file}
            repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "")

            def lines_of(path: str) -> int:
                try:
                    # Size over a typical line length: close enough to weigh folders.
                    return os.path.getsize(os.path.join(repo_dir, path)) // 40
                except OSError:
                    return 1

            by_folder: Dict[str, List[str]] = {}
            for symbol in symbols:
                file = str(getattr(symbol, "file", "") or "")
                name = str(getattr(symbol, "name", "") or "").split(".")[-1]
                if file and name and not name.startswith("_"):
                    by_folder.setdefault(os.path.dirname(file), []).append(name)
                    # A large file may get its own page, named from its symbols.
                    by_folder.setdefault(file, []).append(name)
            readme = [
                p for p in paths if p.lower() in ("readme.md", "readme.rst", "readme")
            ]
            return folder_outline(
                str(getattr(self._bundle.entry, "repo", "") or ""),
                sorted(paths),
                lines_of,
                symbols_in=lambda folder: list(
                    dict.fromkeys(by_folder.get(folder, []))
                ),
                readme_files=readme[:1],
                llm=self._client(),
            )
        except Exception as exc:  # noqa: BLE001 - the planned outline still serves
            logger.warning("folder outline unavailable: %s", exc)
            return {"pages": []}

    def _repo_docs(self) -> List[Any]:
        """The repository's grounded documents, read once per instance."""

        if self._repo_docs_cache is not None:
            return self._repo_docs_cache
        found: List[Any] = []
        try:
            if self._repo_docs_source is not None:
                found = list(self._repo_docs_source() or ())
            else:
                repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "")
                if repo_dir:
                    source_reader = getattr(self._bundle, "source_reader", None)
                    files = getattr(source_reader, "file_paths", None)
                    found = ground_repository_docs(
                        repo_dir, files=None if files is None else list(files)
                    )
        except Exception as exc:  # noqa: BLE001 - documents only steer the Wiki
            logger.debug("repository documents unavailable: %s", exc)
            found = []
        self._repo_docs_cache = found
        return found

    def _docs_outline_context(self) -> str:
        source_reader = getattr(self._bundle, "source_reader", None)
        paths = getattr(source_reader, "file_paths", None)
        if paths is None:
            paths = {symbol.file for symbol in self._wb._symbols() if symbol.file}
        return doc_outline_context(self._repo_docs(), paths)

    def _normalize(self, pages: List[Dict[str, Any]], seen: set, first: bool) -> None:
        """Ensure unique slug ids; force the first page id to 'overview'."""
        for i, p in enumerate(pages):
            pid = (
                "overview"
                if (first and i == 0)
                else _slug(p.get("id") or p.get("title"))
            )
            while pid in seen:
                pid += "-x"
            seen.add(pid)
            p["id"] = pid
            self._normalize(p.get("children", []) or [], seen, first=False)

    def _page_tiers(
        self,
        outline_pages: List[Dict[str, Any]],
        *,
        compute: bool = True,
    ) -> Dict[str, str]:
        """Return each page's reading tier, ranked from the recorded call graph.

        The graph can be slow to load, so a cached-only read never computes it
        and keeps outline order until a tier has been stored. A failure to read
        the graph falls back to outline order and is not stored.
        """

        if self._tiers is not None:
            return self._tiers
        cached = self._read_cache("importance")
        if isinstance(cached, dict) and isinstance(cached.get("tiers"), dict):
            self._tiers = dict(cached["tiers"])
            return self._tiers
        if not compute:
            return page_tiers(outline_pages)
        try:
            graph = self._bundle.code_graph()
            raw_graph = graph.get_graph() if graph is not None else None
            weights = file_weights(
                raw_graph,
                relative_path=self._rel,
                is_test=is_test_file,
            )
        except Exception as exc:  # noqa: BLE001 - ranking is optional enrichment
            logger.debug("wiki page ranking unavailable: %s", exc)
            weights = {}
        # Remembered for this instance either way, so a broken index is not
        # reloaded on every request, but only a real ranking is stored.
        self._tiers = page_tiers(outline_pages, weights)
        if weights:
            self._write_cache("importance", {"tiers": self._tiers})
        return self._tiers

    def _page_tree_refs(
        self,
        outline_pages: List[Dict[str, Any]],
        *,
        compute_tiers: bool = True,
    ) -> List[dict]:
        tiers = self._page_tiers(outline_pages, compute=compute_tiers)

        def refs(pages: List[Dict[str, Any]], *, top_level: bool = False) -> List[dict]:
            return [
                {
                    "id": p["id"],
                    "title": p.get("title", p["id"]),
                    "tier": tiers.get(
                        p["id"], TIER_PRIMARY if top_level else TIER_DETAIL
                    ),
                    "cache_state": self._page_cache_state(
                        (
                            self._overview_page_meta(p, outline_pages[1:])
                            if top_level and p.get("id") == "overview"
                            else p
                        )
                    ),
                    "children": refs(p.get("children", []) or []),
                    # A folder page names the folder it explains.
                    **({"folder": p["folder"]} if "folder" in p else {}),
                    **({"file": p["file"]} if p.get("file") else {}),
                }
                for p in pages
            ]

        return refs(outline_pages, top_level=True)

    def page_tree(self) -> List[dict]:
        outline_pages = self.outline().get("pages", [])
        return self._page_tree_refs(outline_pages)

    def cached_outline(self) -> Optional[dict]:
        """Read outline metadata without generating pages or retrieving evidence."""
        outline = self._outline
        if outline is None:
            outline = self._stored_outline()
        if not isinstance(outline, dict) or not isinstance(outline.get("pages"), list):
            return None
        return outline

    def cached_page_tree(self) -> Optional[List[dict]]:
        """Return the cached page tree without generating or publishing data."""

        outline = self.cached_outline()
        if outline is None:
            return None
        return self._page_tree_refs(outline["pages"], compute_tiers=False)

    def cached_page(self, page_id: str) -> Optional[dict]:
        """Read a ready page without generation, media refresh or cache writes.

        Static publication injects a store backed by one immutable snapshot,
        so the outline and its pages describe the same captured database.
        Ordinary serving keeps using ``page`` and its existing retry policy.
        """

        outline = self._outline
        if outline is None:
            outline = self._stored_outline()
        pages = outline.get("pages") if isinstance(outline, dict) else None
        if not isinstance(pages, list):
            return None
        meta = self._find(page_id, pages)
        if meta is None:
            return None
        if page_id == "overview":
            meta = self._overview_page_meta(meta, pages[1:])
        page = self._pages.get(page_id)
        if page is None:
            page = self._read_cache(self._page_cache_suffix(meta))
        if page is None:
            carried = self._carried(page_id)
            if carried is not None and not carried[1]:
                page = carried[0]
                self._anchor_source_excerpts(page)
        if (
            not isinstance(page, dict)
            or page.get("id") != page_id
            or not str(page.get("markdown") or "").strip()
            or (page.get("generation") or {}).get("mode") == "degraded"
            or (page.get("quality") or {}).get("valid") is False
            or (page.get("grounding") or {}).get("valid") is False
        ):
            return None
        return page

    def earlier_page(self, page_id: str) -> Optional[dict]:
        """The page as an earlier page prompt wrote it for this same snapshot.

        A new prompt version makes every page unwritten until its writer gets
        to it, which takes an hour on a large repository. Until then a reader
        gets the last good version, marked ``stale``, instead of a wait. Only
        the same commit and index state count, so the code it explains is the
        code on disk; a degraded page is never shown.
        """

        if self._store is None or not _PAGE_PROMPT_VERSION.isdigit():
            return None
        outline = self._outline or self._stored_outline()
        pages = outline.get("pages") if isinstance(outline, dict) else None
        if not isinstance(pages, list):
            return None
        meta = self._find(page_id, pages)
        if meta is None:
            return None
        if page_id == "overview":
            meta = self._overview_page_meta(meta, pages[1:])
        suffix = self._page_cache_suffix(meta)
        current = int(_PAGE_PROMPT_VERSION)
        for version in range(current - 1, max(current - 6, 0), -1):
            try:
                stored = self._store.read(
                    self._store_entry_id(suffix, prompt_version=str(version))
                )
                page = self._stored_data(stored) if stored is not None else None
            except WikiStoreError:
                continue
            if (
                isinstance(page, dict)
                and page.get("id") == page_id
                and str(page.get("markdown") or "").strip()
                and not self._cached_page_is_degraded(page)
                and (page.get("generation") or {}).get("mode") != "degraded"
            ):
                earlier = copy.deepcopy(page)
                self._anchor_source_excerpts(earlier)
                return {**earlier, "stale": True}
        carried = self._carried(page_id)
        if carried is not None:
            # Written for an earlier commit; some files it cites changed since.
            page, changed, commit = carried
            self._anchor_source_excerpts(page)
            return {
                **page,
                "stale": True,
                "changed_files": changed,
                "written_at": commit,
            }
        return None

    def draft_page(self, page_id: str) -> Optional[dict]:
        """A page read straight off the code while its writer is at work.

        A written page takes one to three minutes of the person's agent; this
        takes the seconds retrieval does. It names the page's files, shows the
        code the writer was given and how those pieces call each other, and
        says nothing a model would have to vouch for. It is never cached: the
        written page replaces it as soon as it lands. ``None`` until the
        outline exists.
        """

        outline = self._outline or self._stored_outline()
        pages = outline.get("pages") if isinstance(outline, dict) else None
        if not isinstance(pages, list):
            return None
        meta = self._find(page_id, pages)
        if meta is None:
            return None
        if page_id == "overview":
            meta = self._overview_page_meta(meta, pages[1:])
        meta = _as_folder_page(meta)
        try:
            evidence = self._source_evidence(meta)
            relations = self._relation_items(evidence, meta)
        except Exception as exc:  # noqa: BLE001 - the wait screen still serves
            logger.warning("Draft of %s unavailable: %s", page_id, exc)
            return None
        title = str(meta.get("title") or page_id)
        parts = [f"# {title}"]
        summary = str(meta.get("summary") or "").strip()
        # The outline's stand-in ("What the code in pkg/ does.") says nothing.
        if summary and not re.match(r"^What (the code in )?\S+ does\.$", summary):
            parts.append(summary)
        if page_id == "overview":
            folder_map = self._folder_map().strip()
            if folder_map:
                parts.append(folder_map)
        else:
            files = self._draft_file_table(meta)
            if files:
                parts.append(files)
        # Definitions first: a whole-file item opens with its imports.
        shown = sorted(
            (item for item in evidence if item.file and item.content),
            key=lambda item: item.kind in {"header", "file", "module"},
        )[:4]
        if shown:
            parts.append("## Main code")
            for item in shown:
                name = item.symbol.rsplit(":", 1)[-1] or item.file
                whole_file = name == item.file
                block = [f"### `{name}`"]
                doc = _first_docstring_line(item.content)
                if doc:
                    block.append(doc)
                lines = item.content.splitlines()
                if whole_file:
                    lines = _without_import_block(lines)
                body = "\n".join(lines[:16])
                if not body.strip():
                    continue
                fence = _fence_marker(body.splitlines())
                language = _lang(item.file)
                block.append(f"{fence}{language}\n{body}\n{fence}")
                block.append(
                    f"Source excerpt from `{item.file}`"
                    + ("" if whole_file else f", `{name}`")
                    + f". [{item.id}](#evidence-{item.id})"
                )
                parts.append("\n\n".join(block))
        calls = [
            f"- `{_short_endpoint(rel.source)}` calls "
            f"`{_short_endpoint(rel.target)}`. [{rel.id}](#evidence-{rel.id})"
            for rel in relations[:8]
            if self._relation_is_invoked(rel)
        ]
        if calls:
            parts.append("## How these pieces call each other\n\n" + "\n".join(calls))
        page: Dict[str, Any] = {
            "id": page_id,
            "title": title,
            "markdown": "\n\n".join(parts) + "\n",
            "citations": self._citation_payload(evidence),
            "diagram": "",
            "media_slots": [],
            "evidence": evidence_metadata(evidence, relations),
            "generation": {"mode": "draft", "model": self._model, "reason": None},
        }
        self._anchor_source_excerpts(page)
        return {**page, "stale": True, "draft": True}

    def _draft_file_table(self, meta: Dict[str, Any]) -> str:
        """The page's files, their length and what each defines (from the index)."""

        files = [str(f) for f in (meta.get("only_files") or meta.get("files") or [])]
        if not files:
            return ""
        wanted = set(files[:12])
        found: Dict[str, List[tuple]] = {}
        try:
            graph = self._bundle.code_graph()
            vertices = graph.get_graph().vs if graph is not None else ()
        except Exception:  # noqa: BLE001 - the table still lists the files
            vertices = ()
        for vertex in vertices:
            attrs = vertex.attributes()
            file = attrs.get("file")
            if file not in wanted or attrs.get("type") not in {"class", "function"}:
                continue
            label = str(attrs.get("unified_name") or "").rpartition(":")[2]
            short = re.sub(r"\(\)$", "", label)
            # Top-level public definitions; a class's methods are its own.
            if short and "." not in short and not short.startswith("_"):
                found.setdefault(file, []).append((attrs.get("start_line") or 0, short))
        defines = {
            file: list(dict.fromkeys(name for _, name in sorted(items)))
            for file, items in found.items()
        }
        repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "")
        rows = []
        for path in files[:12]:
            try:
                with open(os.path.join(repo_dir, path), "rb") as handle:
                    size = f"{sum(1 for _ in handle)} lines"
            except OSError:
                size = ""
            names = ", ".join(f"`{n}`" for n in defines.get(path, [])[:6])
            rows.append(f"| `{path}` | {size} | {names} |")
        more = len(files) - 12
        tail = f"\n\nAnd {more} more files." if more > 0 else ""
        return (
            "## Files\n\n| File | Size | Defines |\n| --- | --- | --- |\n"
            + "\n".join(rows)
            + tail
        )

    def _page_cache_state(self, meta: Dict[str, Any]) -> str:
        """Return a reader-facing cache state without generating the page."""

        page_id = str(meta.get("id") or "")
        page = self._pages.get(page_id)
        if page is None:
            page = self._read_cache(self._page_cache_suffix(meta))
        if not isinstance(page, dict):
            return "cold"
        invalid = self._cached_page_is_degraded(page)
        if invalid:
            return (
                "retryable"
                if self._cached_page_needs_regeneration(page)
                else "degraded"
            )
        return "ready"

    def page_needs_operator_retry(self, page_id: str) -> bool:
        """Inspect one cache entry for maintenance without changing UI state."""

        outline = self._outline
        if outline is None:
            outline = self._stored_outline()
        pages = (
            outline.get("pages", [])
            if isinstance(outline, dict) and isinstance(outline.get("pages"), list)
            else []
        )
        meta = self._find(page_id, pages)
        if meta is None:
            return False
        if page_id == "overview":
            meta = self._overview_page_meta(meta, pages[1:])
        page = self._pages.get(page_id)
        if page is None:
            page = self._read_cache(self._page_cache_suffix(meta))
        return self._cached_page_needs_operator_retry(page)

    def _find(
        self, page_id: str, pages: Optional[List[Dict[str, Any]]] = None
    ) -> Optional[Dict[str, Any]]:
        if pages is None:
            pages = self.outline().get("pages", [])
        for p in pages:
            if p.get("id") == page_id:
                return p
            hit = self._find(page_id, p.get("children", []) or [])
            if hit:
                return hit
        return None

    # -- page generation ---------------------------------------------------

    def _page_generation_lock(self, page_id: str) -> Any:
        with self._page_generation_locks_guard:
            return self._page_generation_locks.setdefault(page_id, threading.Lock())

    def _page_evidence_lock(self, cache_suffix: str) -> Any:
        with self._page_evidence_locks_guard:
            return self._page_evidence_locks.setdefault(cache_suffix, threading.Lock())

    def _source_evidence(self, meta: Dict[str, Any]) -> List[EvidenceItem]:
        """Retrieve source evidence once per page through the selected route."""

        cache_suffix = self._page_cache_suffix(meta)
        cached = self._page_evidence.get(cache_suffix)
        if cached is not None:
            return cached
        with _bounded_generation_lock(self._page_evidence_lock(cache_suffix)):
            cached = self._page_evidence.get(cache_suffix)
            if cached is not None:
                return cached
            with _bounded_generation_lock(self._evidence_retrieval_lock):
                nodes = self._retrieve(
                    meta,
                    top_k=(
                        _OVERVIEW_RETRIEVAL_LIMIT
                        if meta.get("id") == "overview"
                        # A folder page covers a whole folder's code.
                        else 16 if _is_folder_page(meta) else 12
                    ),
                )
                # A folder page states its code's rules (conditions,
                # defaults, thresholds), which sit deep in function bodies:
                # it reads more of each body than a 45-line excerpt.
                folder_page = _is_folder_page(meta)
                evidence = self._evidence_items(
                    nodes,
                    item_chars=4000 if folder_page else 1800,
                    total_chars=30000 if folder_page else _MAX_CONTEXT_CHARS,
                )
            self._page_evidence[cache_suffix] = evidence
            return evidence

    @staticmethod
    def _is_stub_body(content: str) -> bool:
        """True when a callable's body only declares itself unimplemented.

        ``BaseAdapter.send`` is a signature, a docstring and ``raise
        NotImplementedError``; a journey that stops there ends on a method
        that does no work.
        """

        lines = [line.strip() for line in (content or "").splitlines()]
        # A signature can span several lines; the body starts after the line
        # that opens it (``) -> Response:`` in Python, ``{`` elsewhere).
        opener = next(
            (
                index
                for index, line in enumerate(lines)
                if line.endswith(":") or line.endswith("{")
            ),
            0,
        )
        body: List[str] = []
        in_doc = False
        for line in lines[opener + 1 :]:
            if not line or line.startswith(("#", "//", "@")):
                continue
            quotes = line.count('"""') + line.count("'''")
            if in_doc or line.startswith(('"""', "'''")):
                if quotes % 2 == 1:
                    in_doc = not in_doc
                continue
            body.append(line)
        if not body:
            return False
        stub = re.compile(
            r"^(?:pass|\.\.\.|raise\s+NotImplementedError\b.*"
            r"|throw\s+new\s+Error\(.*not\s+implemented.*"
            r"|unimplemented!\(.*|todo!\(.*|[{}])$",
            re.IGNORECASE,
        )
        return all(stub.match(line) for line in body)

    @staticmethod
    def _concrete_override(
        raw_graph: Any, method_vid: int, prefer: Collection[str] = ()
    ) -> Optional[tuple[int, int]]:
        """The subclass method that carries on from an unimplemented one.

        The index has no inheritance edge, but a subclass header
        (``class HTTPAdapter(BaseAdapter):``) records a reference to its base
        anchored on the subclass's own first line. Returns ``(override_vid,
        subclass_vid)`` for the subclass method of the same name. When several
        subclasses define one (``CodeAgent._step_stream`` and
        ``ToolCallingAgent._step_stream``), it is the one subclass named in
        *prefer*; otherwise None.
        """

        def contained_in(vid: int) -> Optional[int]:
            for edge in raw_graph.es.select(_target=vid):
                if edge["type"] == "contain":
                    return edge.source
            return None

        def leaf(vid: int) -> str:
            name = str(raw_graph.vs[vid]["unified_name"] or "")
            return re.sub(r"\([^)]*\)$", "", name.rsplit(":", 1)[-1]).rsplit(".", 1)[-1]

        base = contained_in(method_vid)
        if base is None or str(raw_graph.vs[base]["type"] or "").lower() != "class":
            return None
        wanted = leaf(method_vid)
        found: List[tuple[int, int]] = []
        for edge in raw_graph.es.select(_target=base):
            if edge["type"] != "reference":
                continue
            sub = raw_graph.vs[edge.source]
            if str(sub["type"] or "").lower() != "class":
                continue
            if edge["anchor_line"] != sub["start_line"]:
                continue
            for child in raw_graph.es.select(_source=sub.index):
                if child["type"] == "contain" and leaf(child.target) == wanted:
                    found.append((child.target, sub.index))
        if len(found) <= 1:
            return found[0] if found else None
        # Which subclass runs is the caller's choice; the README's examples
        # say which one a user makes (``CodeAgent(...)``).
        named = [
            pair
            for pair in found
            if leaf(pair[1]) in prefer and leaf(pair[1]) not in {leaf(method_vid)}
        ]
        return named[0] if len(named) == 1 else None

    def _anchor_invokes(
        self,
        file: Optional[str],
        line: int,
        target_label: str,
    ) -> Optional[bool]:
        """Check one 1-based line of source for a call to ``target_label``.

        Returns ``None`` when the source cannot settle it: the line cannot be
        read, or the language allows calls without parentheses.
        """

        relative = self._rel(file) or ""
        if not relative or os.path.splitext(relative)[1] in _CALLS_WITHOUT_PARENS:
            return None
        try:
            source = self._wb.source(relative, line, line)
        except Exception as exc:  # noqa: BLE001 - the answer is simply unknown
            logger.debug("wiki call check could not read %s: %s", relative, exc)
            return None
        text = (source or {}).get("content") if isinstance(source, Mapping) else None
        if not text:
            return None
        return _line_invokes(str(text), target_label)

    def _relation_is_invoked(self, relation: RelationItem) -> bool:
        """Return whether source shows a call at any of a relation's anchors."""

        for anchor in relation.anchors:
            file, separator, line = str(anchor).rpartition(":")
            if not separator or not line.isdigit():
                continue
            if self._anchor_invokes(file, int(line), relation.target):
                return True
        return False

    def _is_test_definition(self, vertex: Any) -> bool:
        """Whether a callable is marked as a test where it is defined.

        Rust keeps unit tests beside the code (``#[test]``, ``#[tokio::test]``)
        and Python may mark one with a decorator, so the file's name does not
        give them away. A recorded definition can begin at the comment above
        the attribute, so this reads a few lines on either side of its start.
        """

        file = self._rel(vertex["file"]) or ""
        start = vertex.attributes().get("start_line")
        if not file or not isinstance(start, int) or isinstance(start, bool):
            return False
        try:
            source = self._wb.source(
                file, max(1, start - 1), start + _TEST_MARKER_LINES
            )
        except Exception:  # noqa: BLE001 - an unreadable file is not a test
            return False
        text = (source or {}).get("content") if isinstance(source, Mapping) else None
        return bool(text and _TEST_MARKER_RE.search(str(text)))

    def _main_path_evidence(
        self,
        raw_graph: Any,
        by_symbol: Mapping[str, EvidenceItem],
        *,
        entry_files: set[str],
        next_id: int,
        doors: tuple[Sequence[str], Sequence[str]] = ((), ()),
        own_files: set[str] = frozenset(),
        program_files: set[str] = frozenset(),
        calls: Sequence[tuple[str, str]] = (),
        stops: Optional[set[int]] = None,
        is_test_callable: Optional[Callable[[int], bool]] = None,
    ) -> Optional[EvidenceItem]:
        """Return evidence for the callable where the main path starts.

        Reuses the page's evidence when it already cites that callable. Returns
        ``None`` when the graph has no answer or its source cannot be read.
        """

        try:
            vid = main_path_start(
                raw_graph,
                relative_path=self._rel,
                is_test=is_test_file,
                entry_files=entry_files,
                own_files=own_files,
                program_files=program_files,
                run_files=doors[0],
                linked_files=doors[1],
                readme_calls=calls,
                stops=stops,
                is_test_callable=is_test_callable,
            )
        except Exception as exc:  # noqa: BLE001 - the path has a fallback
            logger.debug("wiki main path ranking unavailable: %s", exc)
            return None
        if vid is None:
            return None
        vertex = raw_graph.vs[vid]
        target = self._graph_endpoint(vertex)
        target_file = self._rel(target["file"]) or ""
        attrs = vertex.attributes()
        span = (attrs.get("start_line"), attrs.get("end_line"))
        if not target_file or not all(
            isinstance(value, int) and not isinstance(value, bool) for value in span
        ):
            return None
        known = by_symbol.get(_canonical_symbol(target["label"]))
        # Evidence names collapse across files (``main()``); reuse it only for
        # the same definition, not another file's function of that name, and
        # only with the definition's own lines, since the path is read from
        # them and must not change with what a search retrieved.
        if known is not None and _same_definition(known, target_file, span):
            return known
        start_line, end_line = span[0] + 1, span[1] + 1
        source = self._wb.source(target_file, start_line, end_line)
        content = _prepare_evidence_content(
            target_file,
            (source or {}).get("content", "") if source else "",
        )
        if not content:
            return None
        return EvidenceItem(
            id=f"E{next_id}",
            file=target_file,
            start_line=start_line,
            end_line=end_line,
            symbol=target["label"],
            kind=target["kind"].lower(),
            content=content,
            routes=("entry path",),
        )

    def _readme_text(self) -> str:
        source_reader = getattr(self._bundle, "source_reader", None)
        if source_reader is None:
            return ""
        try:
            return _read_readme(source_reader, limit=README_DOOR_CHARS)
        except Exception:  # noqa: BLE001 - the README only refines the path
            return ""

    def _readme_doors(self) -> tuple[List[str], List[str]]:
        """Files the README tells a reader to run, and those it links to."""

        source_reader = getattr(self._bundle, "source_reader", None)
        if source_reader is None:
            return [], []
        try:
            readme = _read_readme(source_reader, limit=README_DOOR_CHARS)
            return readme_doors(source_reader.file_paths, readme)
        except Exception:  # noqa: BLE001 - the README only refines the start
            return [], []

    def _entry_path(
        self,
        evidence: Sequence[EvidenceItem],
        relations: Sequence[RelationItem],
        *,
        max_hops: int = 5,
    ) -> tuple[List[EvidenceItem], List[RelationItem], List[dict[str, Any]]]:
        """Follow recorded call sites from the public entry inward.

        Starting at the most entry-like cited callable, each hop takes the
        outgoing call whose target reaches furthest (largest fan-out), which
        is the mainline in most libraries: ``get() -> request() ->
        Session.request() -> Session.send() -> HTTPAdapter.send()``. Every
        hop yields the callee's body as evidence and the call site as a
        relation, so the journey the model narrates is one the index proves.
        """

        try:
            graph = self._bundle.code_graph()
            raw_graph = graph.get_graph() if graph is not None else None
        except Exception:  # noqa: BLE001 - the path is optional enrichment
            return [], [], []
        if raw_graph is None or not hasattr(graph, "query_range"):
            return [], [], []
        repo_dir = os.path.realpath(
            str(getattr(self._bundle.entry, "repo_dir", "") or "")
        )
        entry_files: set[str] = set()
        own_files: set[str] = set()
        program_files: set[str] = set()
        program_names: set[str] = set()
        try:
            from ..web.entrypoints import discover_entry_points

            declared = discover_entry_points(repo_dir or None)
            entry_files = {entry.path.replace("\\", "/") for entry in declared}
            own_files = {
                file.replace("\\", "/")
                for file in own_entry_files(
                    declared, str(getattr(self._bundle.entry, "repo", "") or "")
                )
            }
            programs = [e for e in declared if e.kind in {"binary", "script"}]
            program_files = {entry.path.replace("\\", "/") for entry in programs}
            program_names = {str(entry.label) for entry in programs}
        except Exception:  # noqa: BLE001 - manifests are optional
            entry_files, own_files, program_files = set(), set(), set()
        try:
            stops = path_stops(raw_graph, relative_path=self._rel, is_test=is_test_file)
        except Exception:  # noqa: BLE001 - without stops the path is as before
            stops = set()
        readme = self._readme_text()
        # The README's examples name the classes a user picks (``CodeAgent``)
        # and the subcommands they run (``ruff check``).
        readme_words = readme_code_words(readme)
        repository = str(getattr(self._bundle.entry, "repo", "") or "")
        commands = readme_commands(
            readme, {repository.rsplit("/", 1)[-1], *program_names}
        )

        def leaf_name(symbol: str) -> str:
            name = re.sub(r"\([^)]*\)$", "", symbol.rsplit(":", 1)[-1])
            return name.rsplit(".", 1)[-1]

        def is_public(symbol: str) -> bool:
            leaf = leaf_name(symbol)
            return not leaf.startswith("_") or leaf.startswith("__")

        starts = [
            item
            for item in evidence
            if item.kind in _NARRATIVE_CALLABLE_KINDS
            and item.start_line is not None
            and item.end_line is not None
            and is_public(item.symbol)
            and not is_test_file(item.file)
            and not is_peripheral_file(item.file)
        ]
        starts.sort(
            key=lambda item: (
                -int(item.file.replace("\\", "/") in entry_files),
                -_overview_file_score(item.file),
                -int(item.kind == "function"),
                len(item.symbol),
            )
        )
        by_symbol = {_canonical_symbol(item.symbol): item for item in evidence}
        existing_pairs = {(item.source, item.target) for item in relations}
        new_items: List[EvidenceItem] = []
        # The graph picks the path, so it does not change with what this page's
        # search retrieved. Cited evidence is the fallback when it cannot.
        ranked_start = self._main_path_evidence(
            raw_graph,
            by_symbol,
            entry_files=entry_files,
            next_id=len(evidence) + 1,
            doors=self._readme_doors(),
            own_files=own_files,
            program_files=program_files,
            calls=readme_calls(readme),
            stops=stops,
            is_test_callable=lambda vertex: self._is_test_definition(
                raw_graph.vs[vertex]
            ),
        )
        if ranked_start is not None:
            if ranked_start.routes == ("entry path",):
                new_items.append(ranked_start)
                by_symbol[_canonical_symbol(ranked_start.symbol)] = ranked_start
            current = ranked_start
        elif starts:
            current = starts[0]
        else:
            return [], [], []
        path: List[dict[str, Any]] = [
            {"evidence": current.id, "symbol": current.symbol, "relation": None}
        ]
        new_relations: List[RelationItem] = []
        # Names collapse across files (``Handle.spawn()`` is a method of each
        # scheduler), so a visited function is its file and its name.
        visited = {(current.file.replace("\\", "/"), _canonical_symbol(current.symbol))}
        # How far each step's callee reaches, to tell a path into the system
        # from one that only keeps books (None: a subclass's override).
        reaches: List[Optional[int]] = [None]
        vid_of: dict[str, int] = {}
        for _hop in range(max_hops):
            best = None
            # A call resolved to an unimplemented base method continues into
            # the one subclass that implements it; the hop's anchor is the
            # subclass header that records the inheritance.
            if self._is_stub_body(current.content):
                if not vid_of:
                    vid_of = {
                        str(v["unified_name"]): v.index
                        for v in raw_graph.vs
                        if v["unified_name"]
                    }
                base_vid = vid_of.get(current.symbol)
                override = (
                    self._concrete_override(raw_graph, base_vid, readme_words)
                    if base_vid is not None
                    else None
                )
                if override is not None:
                    override_vid, sub_vid = override
                    vertex = raw_graph.vs[override_vid]
                    target = self._graph_endpoint(vertex)
                    target_file = self._rel(target["file"]) or ""
                    attrs = vertex.attributes()
                    span = (attrs.get("start_line"), attrs.get("end_line"))
                    sub = raw_graph.vs[sub_vid]
                    header = sub["start_line"]
                    if (
                        target_file
                        and not is_test_file(target_file)
                        and (target_file, _canonical_symbol(target["label"]))
                        not in visited
                        and all(
                            isinstance(value, int) and not isinstance(value, bool)
                            for value in span
                        )
                        and isinstance(header, int)
                    ):
                        anchor = f"{self._rel(sub['file'])}:{header + 1}"
                        best = ((0,), target, target_file, span, anchor, None)
            try:
                result = graph.query_range(
                    current.file,
                    current.start_line - 1,
                    current.end_line - 1,
                )
            except Exception:  # noqa: BLE001 - stop at the last resolvable hop
                if best is None:
                    break
                result = None
            for edge in result.outgoing if result is not None and best is None else ():
                if edge.anchor_file is None or edge.anchor_line is None:
                    continue
                vertex = raw_graph.vs[edge.target_vid]
                target = self._graph_endpoint(vertex)
                if target["kind"].lower() not in _NARRATIVE_CALLABLE_KINDS:
                    continue
                if not target["label"] or not (
                    is_public(target["label"])
                    or _is_own_private_method(target["label"], current.symbol)
                ):
                    continue
                target_file = self._rel(target["file"]) or ""
                # A type stub declares; the code that runs is elsewhere.
                if (
                    not target_file
                    or is_test_file(target_file)
                    or target_file.endswith(".pyi")
                ):
                    continue
                # The path follows the project's own work: not into vendored
                # or tooling code, and not into a helper it only uses.
                if edge.target_vid in stops or is_peripheral_file(target_file):
                    continue
                # A reference is not a call: a callback handed along must not
                # become a step in the main path. An unreadable line stays in.
                if (
                    self._anchor_invokes(
                        edge.anchor_file, edge.anchor_line + 1, target["label"]
                    )
                    is False
                ):
                    continue
                if os.path.isabs(target["file"]) and repo_dir:
                    try:
                        if (
                            os.path.commonpath(
                                (repo_dir, os.path.realpath(target["file"]))
                            )
                            != repo_dir
                        ):
                            continue
                    except ValueError:
                        continue
                canonical = _canonical_symbol(target["label"])
                if (target_file, canonical) in visited:
                    continue
                attrs = vertex.attributes()
                span = (attrs.get("start_line"), attrs.get("end_line"))
                if not all(
                    isinstance(value, int) and not isinstance(value, bool)
                    for value in span
                ):
                    continue
                # Crossing into another file is the handoff a reader wants to
                # see; among same-file callees the one that reaches furthest
                # (largest fan-out) is the mainline.
                # How much of the system lies beyond this callee (two hops
                # out) is what separates the mainline from a leaf helper; a
                # cross-file hop is preferred only among callees that reach
                # comparably far.
                try:
                    reach = (
                        len(
                            raw_graph.neighborhood(edge.target_vid, order=2, mode="out")
                        )
                        - 1
                    )
                except Exception:  # noqa: BLE001 - degree is a fair fallback
                    reach = raw_graph.degree(edge.target_vid, mode="out")
                if reach == 0:
                    # An unimplemented method reaches as far as the subclass
                    # method the path would carry on into.
                    override = self._concrete_override(
                        raw_graph, edge.target_vid, readme_words
                    )
                    if override is not None:
                        reach = max(
                            0,
                            len(
                                raw_graph.neighborhood(override[0], order=2, mode="out")
                            )
                            - 1,
                        )
                # The README's examples name the command a reader runs (``ruff
                # check``); among callees that reach far, that one is the path.
                named = (
                    reach >= _README_WORD_MIN_REACH
                    and leaf_name(target["label"]) in commands
                )
                # Setting up (constructors, configuration, registration)
                # reaches far without being the work; it counts for a quarter,
                # so the call that does the work wins at comparable reach.
                worth = path_weight(target["label"], reach)
                score = (
                    int(named),
                    min(worth, 40),
                    int(target_file != current.file),
                    worth,
                    -len(target["label"]),
                )
                anchor = f"{self._rel(edge.anchor_file)}:{edge.anchor_line + 1}"
                if best is None or score > best[0]:
                    best = (score, target, target_file, span, anchor, reach)
            if best is None:
                break
            _score, target, target_file, span, anchor, hop_reach = best
            reaches.append(hop_reach)
            canonical = _canonical_symbol(target["label"])
            visited.add((target_file, canonical))
            item = by_symbol.get(canonical)
            if item is not None and not _same_definition(item, target_file, span):
                item = None
            if item is None:
                start_line, end_line = span[0] + 1, span[1] + 1
                source = self._wb.source(target_file, start_line, end_line)
                content = _prepare_evidence_content(
                    target_file,
                    (source or {}).get("content", "") if source else "",
                )
                if not content:
                    break
                item = EvidenceItem(
                    id=f"E{len(evidence) + len(new_items) + 1}",
                    file=target_file,
                    start_line=start_line,
                    end_line=end_line,
                    symbol=target["label"],
                    kind=target["kind"].lower(),
                    content=content,
                    routes=("entry path",),
                )
                new_items.append(item)
                by_symbol[canonical] = item
            pair = (current.symbol, target["label"])
            known = next(
                (
                    rel
                    for rel in (*relations, *new_relations)
                    if (rel.source, rel.target) == pair
                ),
                None,
            )
            if known is not None:
                relation_id: Optional[str] = known.id
            elif pair not in existing_pairs:
                relation = RelationItem(
                    id=f"R{len(relations) + len(new_relations) + 1}",
                    source=current.symbol,
                    target=target["label"],
                    anchors=(anchor,),
                )
                new_relations.append(relation)
                existing_pairs.add(pair)
                relation_id = relation.id
            else:
                relation_id = None
            path.append(
                {"evidence": item.id, "symbol": item.symbol, "relation": relation_id}
            )
            current = item
        # A path that ends setting something up ends on a detail: it stops
        # at its last step that works. One that is a third or more setting up (a
        # framework dispatches the commands, so the graph sees only their
        # wiring) is not told at all; the Overview shows its architecture.
        # Past a step that sets up, the path is inside the wiring (prometheus'
        # API.Register() into each handler's response): it ends before it.
        side = next(
            (
                index
                for index, step in enumerate(path)
                if index > 0 and is_side_road(step["symbol"])
            ),
            None,
        )
        if side is not None:
            del path[side:]
        items_by_id = {item.id: item for item in (*evidence, *new_items)}

        def forwards(step: dict[str, Any]) -> bool:
            # A body of a line or two only hands the call on (tokio's
            # Context.defer(), bat's Controller.run()): not a destination.
            item = items_by_id.get(step["evidence"])
            return item is not None and item.end_line - item.start_line <= 3

        while len(path) > 1 and (
            is_side_road(path[-1]["symbol"])
            or is_detail_step(path[-1]["symbol"])
            or forwards(path[-1])
        ):
            path.pop()
        # A path whose every call reaches only a few functions never enters
        # the system's work (babel's CLI keeping watch-mode books).
        known_reach = [value for value in reaches[1 : len(path)] if value is not None]
        # A small repository's calls all reach a few functions; the bar
        # scales with the graph, up to ten.
        floor = min(_MIN_PATH_REACH, raw_graph.vcount() // 200)
        if len(known_reach) == len(path) - 1 and max(known_reach, default=0) < floor:
            return [], [], []
        steps = path[1:]
        if steps and 3 * sum(is_side_road(step["symbol"]) for step in steps) >= len(
            steps
        ):
            return [], [], []
        if len(path) < 3:
            return [], [], []
        kept = {step["symbol"] for step in path}
        kept_ids = {step["evidence"] for step in path}
        new_items = [item for item in new_items if item.id in kept_ids]
        new_relations = [
            relation
            for relation in new_relations
            if relation.source in kept and relation.target in kept
        ]
        return new_items, new_relations, path

    def graph_main_path(
        self,
    ) -> tuple[List[EvidenceItem], List[RelationItem], List[dict[str, Any]]]:
        """The Overview's main path read off the graph alone, with no model.

        It is the walk ``_entry_path`` takes with no cited evidence, so the
        graph picks the start, and it reads only the graph, the README, the
        manifests and source lines. Empty when the graph records no path of
        three stops.
        """

        return self._entry_path([], [])

    def _overview_context(self, repo_dir: str) -> dict[str, Any]:
        """Deterministic landing-page skeleton: outline areas and entry points."""

        topics = []
        for page in self.outline().get("pages", [])[1:]:
            if not isinstance(page, dict) or not page.get("id"):
                continue
            files = [str(item) for item in page.get("files") or [] if item]
            for child in page.get("children") or []:
                if isinstance(child, dict):
                    files.extend(str(item) for item in child.get("files") or [] if item)
            topics.append(
                {
                    "id": str(page["id"]),
                    "title": str(page.get("title") or page["id"]),
                    "summary": str(page.get("summary") or ""),
                    "files": list(dict.fromkeys(files)),
                }
            )
        entry_points: list[dict[str, Any]] = []
        try:
            from ..web.entrypoints import discover_entry_points

            entry_points = [
                entry.to_dict() for entry in discover_entry_points(repo_dir or None)
            ]
        except Exception as exc:  # noqa: BLE001 - manifest reading is optional
            logger.debug("wiki entry points unavailable: %s", exc)
        return {"topics": topics, "entry_points": entry_points}

    def _context_evidence(
        self,
        evidence: Sequence[EvidenceItem],
        *,
        history: bool = True,
    ) -> List[EvidenceItem]:
        """Add test-name and commit-subject items for the cited symbols.

        A folder page leaves commit subjects out (``history=False``): "a
        refactor moved this" tells a developer about to work on the code
        nothing, and the code itself cannot show it.
        """

        if not evidence:
            return []
        repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "")
        if not repo_dir:
            return []
        symbols = [
            item.symbol
            for item in evidence
            if item.kind in _NARRATIVE_CALLABLE_KINDS or item.kind == "class"
        ]
        blocks: list[dict[str, Any]] = []
        try:
            owners = _symbol_owners(evidence)
            blocks.extend(
                block
                for block in covering_test_blocks(
                    find_test_references(repo_dir, symbols)
                )
                # A bare method name (run, __init__) matches tests of anything;
                # a test counts only when it names the class or module too.
                if _names_an_owner(str(block.get("content") or ""), owners)
            )
        except Exception as exc:  # noqa: BLE001 - optional evidence
            logger.debug("wiki test evidence unavailable: %s", exc)
        try:
            if not history:
                raise LookupError("history is left out of this page")
            spans = [
                (item.file, item.start_line, item.end_line, item.symbol)
                for item in evidence
                if item.start_line is not None
                and item.end_line is not None
                and item.kind != "code"
                and not os.path.basename(item.file).lower().startswith("readme")
            ]
            blocks.extend(history_evidence_blocks(repo_dir, spans))
        except Exception as exc:  # noqa: BLE001 - optional evidence
            logger.debug("wiki history evidence unavailable: %s", exc)
        items: List[EvidenceItem] = []
        total = 0
        for block in blocks:
            content = str(block.get("content") or "").strip()
            if not content:
                continue
            item = EvidenceItem(
                id=f"E{len(evidence) + len(items) + 1}",
                file=str(block["file"]),
                start_line=block.get("start_line"),
                end_line=block.get("end_line"),
                symbol=str(block["symbol"]),
                kind=str(block["kind"]),
                content=content,
                routes=("repository",),
            )
            block_size = len(item.prompt_block())
            if total + block_size > _MAX_CONTEXT_EVIDENCE_CHARS:
                continue
            items.append(item)
            total += block_size
        return items

    def _document_evidence(
        self,
        evidence: Sequence[EvidenceItem],
    ) -> List[EvidenceItem]:
        """Sections of the repository's documents that explain this page's code.

        A section qualifies when its links reach the files the page cites,
        more when a linked definition lies inside a cited span. The strongest
        few become D# items: human-written intent beside the E# code.
        """

        cited: Dict[str, List[tuple]] = {}
        for item in evidence:
            if item.id.startswith("E") and item.file:
                cited.setdefault(item.file, []).append((item.start_line, item.end_line))
        if not cited:
            return []
        ranked = []
        for doc_order, entry in enumerate(self._repo_docs()):
            try:
                ref, text, grounding = entry
            except (TypeError, ValueError):
                continue
            path = str(ref.get("path") or "")
            if not path or path in cited:
                continue  # already E# evidence, as the README is on the Overview
            for section_order, section in enumerate(grounding.get("sections") or ()):
                score = 0
                for link in section.get("links") or ():
                    spans = cited.get(str(link.get("file") or ""))
                    if spans is None:
                        continue
                    score += 1
                    start, end = link.get("start_line"), link.get("end_line")
                    if link.get("kind") in {"symbol", "command"} and start:
                        end = end or start
                        if any(
                            a is not None and b is not None and start <= b and a <= end
                            for a, b in spans
                        ):
                            score += 2
                if score >= 2:
                    ranked.append(
                        (-score, doc_order, section_order, ref, section, text)
                    )
        ranked.sort(key=lambda item: item[:3])
        items: List[EvidenceItem] = []
        total = 0
        for _score, _doc, _section, ref, section, text in ranked:
            if len(items) >= _MAX_DOC_EVIDENCE_SECTIONS:
                break
            lines = to_markdown(text, str(ref.get("path") or "")).split("\n")
            start, end = int(section["start_line"]), int(section["end_line"])
            body = "\n".join(lines[start - 1 : end]).strip()
            # The prompt fences evidence with backticks; keep a document's own
            # fences from closing it.
            body = re.sub(r"(?m)^(\s*)```", r"\1~~~", body)
            body = _prepare_evidence_content(
                str(ref.get("path") or ""), body, limit=_MAX_DOC_EVIDENCE_SECTION_CHARS
            )
            if not body:
                continue
            title = str(section.get("title") or ref.get("title") or ref["path"])
            item = EvidenceItem(
                id=f"D{len(items) + 1}",
                file=str(ref["path"]),
                start_line=start,
                end_line=end,
                symbol=f"{ref.get('title') or ref['path']} § {title}",
                kind=DOC_EVIDENCE_KIND,
                content=body,
                routes=("repository documentation",),
            )
            size = len(item.prompt_block())
            if total + size > _MAX_DOC_EVIDENCE_CHARS:
                continue
            items.append(item)
            total += size
        return items

    @staticmethod
    def _citation_payload(evidence: Sequence[EvidenceItem]) -> List[dict[str, Any]]:
        return [
            {
                "file": item.file,
                "start_line": item.start_line,
                "end_line": item.end_line,
                "node_name": item.symbol,
                "type": item.kind,
                "score": None,
                "content": None,
            }
            for item in evidence
        ]

    def cached_summary(self) -> Optional[str]:
        """The cached Overview's opening thesis, never generating anything.

        Returns None when the outline or the Overview is not cached yet, or
        when the cached Overview is degraded, so callers fall back quietly.
        """

        from .lead import overview_lead

        outline = self._outline or self._stored_outline()
        pages = outline.get("pages") if isinstance(outline, dict) else None
        if not pages:
            return None
        meta = self._overview_page_meta(pages[0], pages[1:])
        page = self._pages.get("overview") or self._read_cache(
            self._page_cache_suffix(meta)
        )
        if not isinstance(page, dict) or self._cached_page_is_degraded(page):
            return None
        return overview_lead(str(page.get("markdown") or ""))

    def page_citations(
        self, page_id: str, *, cached_only: bool = False
    ) -> Optional[List[dict[str, Any]]]:
        """Resolve graph seeds, optionally without outline or evidence work."""

        pages = None
        if cached_only:
            outline = self._outline or self._stored_outline()
            pages = outline.get("pages") if isinstance(outline, dict) else None
            if not isinstance(pages, list):
                return None
        meta = self._find(page_id, pages)
        if meta is None:
            return None
        if page_id == "overview":
            meta = self._overview_page_meta(
                meta,
                (pages if pages is not None else self.outline().get("pages", []))[1:],
            )
        page_suffix = self._page_cache_suffix(meta)
        page = self._pages.get(page_id) or self._read_cache(page_suffix)
        if isinstance(page, dict) and isinstance(page.get("citations"), list):
            return page["citations"]

        evidence_suffix = f"evidence_{page_suffix}"
        cached = self._read_cache(evidence_suffix)
        if isinstance(cached, dict) and isinstance(cached.get("citations"), list):
            return cached["citations"]
        if cached_only:
            return None
        with self._cache_generation_lock(evidence_suffix):
            cached = self._read_cache(evidence_suffix)
            if isinstance(cached, dict) and isinstance(cached.get("citations"), list):
                return cached["citations"]
            citations = self._citation_payload(self._source_evidence(meta))
            self._write_cache(
                evidence_suffix,
                {"id": page_id, "citations": citations},
            )
            return citations

    def page(
        self,
        page_id: str,
        *,
        retry_degraded_now: bool = False,
    ) -> Optional[dict]:
        """Return a page, optionally retrying degraded generation immediately.

        ``retry_degraded_now`` is an explicit operator action used by the cache
        prewarmer after an index or model upgrade. Normal reader traffic still
        observes the persisted cooldown and retry ceiling.
        """

        if self._serve_from_memory(page_id, retry_degraded_now):
            page = self._refresh_source_excerpts(
                self._refresh_media_plan(self._pages[page_id], tier_of=self._page_tier)
            )
            self._pages[page_id] = page
            return page
        meta = self._find(page_id)
        if meta is None:
            return None
        if page_id == "overview":
            meta = self._overview_page_meta(
                meta,
                self.outline().get("pages", [])[1:],
            )
        cache_suffix = self._page_cache_suffix(meta)
        with _bounded_generation_lock(self._page_generation_lock(page_id)):
            if self._serve_from_memory(page_id, retry_degraded_now):
                page = self._refresh_source_excerpts(
                    self._refresh_media_plan(
                        self._pages[page_id], meta, tier_of=self._page_tier
                    )
                )
                self._pages[page_id] = page
                return page
            with self._cache_generation_lock(cache_suffix):
                cached = self._read_cache(cache_suffix)
                force_retry = bool(
                    retry_degraded_now
                    and self._cached_page_needs_operator_retry(cached)
                )
                if (
                    cached
                    and not force_retry
                    and not self._cached_page_needs_regeneration(cached)
                ):
                    refreshed = self._refresh_source_excerpts(
                        self._refresh_media_plan(cached, meta, tier_of=self._page_tier)
                    )
                    if refreshed is not cached:
                        cached = refreshed
                        self._write_cache(cache_suffix, cached)
                    self._pages[page_id] = cached
                    return cached
                if cached:
                    logger.info(
                        "Regenerating degraded Wiki page for %s",
                        page_id,
                    )
                elif not force_retry:
                    carried = self._carried(page_id)
                    if carried is not None and not carried[1]:
                        # Written for an earlier commit, and none of the files
                        # it cites has changed since: it still holds.
                        page = carried[0]
                        self._anchor_source_excerpts(page)
                        self._pages[page_id] = page
                        self._write_cache(cache_suffix, page)
                        return page
                page = self._generate_page(meta)
                if "media_slots" not in page:
                    page["media_slots"] = plan_media_slots(
                        page_id=str(page.get("id") or meta.get("id") or ""),
                        title=str(page.get("title") or meta.get("title") or ""),
                        citations=page.get("citations") or (),
                        architecture=page.get("architecture"),
                        flow=_journey_flow(page.get("journey")),
                        relations=(page.get("evidence") or {}).get("relations") or (),
                        tier=self._page_tier(str(page.get("id") or meta.get("id"))),
                    )
                page["media_plan_version"] = MEDIA_PLAN_VERSION
                self._anchor_source_excerpts(page)
                self._record_page_retry(page, previous=cached)
                self._pages[page_id] = page
                self._write_cache(cache_suffix, page)
                self._remember_page(page)
                return page

    def _serve_from_memory(self, page_id: str, retry_degraded_now: bool) -> bool:
        """Return whether the in-process copy of a page is still the answer.

        A degraded page is held in memory like any other, but it must not
        outlive its retry window: the persisted cooldown is what promises a
        reader that a bad page gets another bounded chance, and the page
        tree reports ``retryable`` from that same rule.  Without this check
        the first read inside the cooldown pinned the diagnostic page for
        the life of the process.
        """

        page = self._pages.get(page_id)
        if page is None:
            return False
        if retry_degraded_now and self._cached_page_needs_operator_retry(page):
            return False
        return not self._cached_page_needs_regeneration(page)

    def _refresh_source_excerpts(self, page: Dict[str, Any]) -> Dict[str, Any]:
        """Return *page* with anchored excerpts, as a new dict when it changed.

        Cached pages are upgraded on read without regenerating prose; a new
        dict tells the caller to write the cache back.
        """

        if page.get("excerpt_version") == EXCERPT_VERSION:
            return page
        refreshed = dict(page)
        self._anchor_source_excerpts(refreshed)
        return refreshed if "excerpt_version" in refreshed else page

    def _anchor_source_excerpts(self, page: Dict[str, Any]) -> None:
        """Anchor code excerpts to real lines and their definition's signature.

        Only the code fences change, read from the pinned source. A failure
        leaves the page as it was, to be retried on a later read.
        """

        if page.get("excerpt_version") == EXCERPT_VERSION:
            return

        def read_lines(file: str, start: int, end: int) -> Optional[List[str]]:
            source = self._wb.source(file, start, end)
            if not source or source.get("start_line") != start:
                return None
            return source["content"].splitlines()

        markdown = page.get("markdown")
        items = (page.get("evidence") or {}).get("items") or []
        if isinstance(markdown, str) and items:
            try:
                page["markdown"] = anchor_excerpts(markdown, items, read_lines)
            except Exception as exc:  # noqa: BLE001 - never lose a page to this
                logger.warning(
                    "Source excerpt anchoring failed (%s)", type(exc).__name__
                )
                return
        page["excerpt_version"] = EXCERPT_VERSION

    def _page_tier(self, page_id: str) -> str:
        """Look up a page's tier without ever generating an outline."""

        outline = self.cached_outline()
        if outline is None:
            return TIER_DETAIL
        return self._page_tiers(outline["pages"]).get(page_id, TIER_DETAIL)

    @staticmethod
    def _refresh_media_plan(
        page: Dict[str, Any],
        meta: Optional[Dict[str, Any]] = None,
        *,
        tier_of: Optional[Callable[[str], str]] = None,
    ) -> Dict[str, Any]:
        """Refresh derived visual planning without regenerating page prose.

        ``tier_of`` is called only when a refresh is due, because ranking pages
        may load the code graph.
        """

        if (
            page.get("media_plan_version") == MEDIA_PLAN_VERSION
            and "media_slots" in page
        ):
            return page
        fallback = meta or {}
        page_id = str(page.get("id") or fallback.get("id") or "")
        return {
            **page,
            "media_slots": plan_media_slots(
                page_id=page_id,
                title=str(page.get("title") or fallback.get("title") or ""),
                citations=page.get("citations") or (),
                architecture=page.get("architecture"),
                flow=_journey_flow(page.get("journey")),
                relations=(page.get("evidence") or {}).get("relations") or (),
                tier=tier_of(page_id) if tier_of else TIER_DETAIL,
            ),
            "media_plan_version": MEDIA_PLAN_VERSION,
        }

    def _retrieve(self, meta: Dict[str, Any], top_k: int = 12) -> List[Any]:
        ensure_views = getattr(self._bundle, "ensure_views", None)
        if callable(ensure_views):
            ensure_views()
        else:
            ensure_runtime = getattr(self._bundle, "ensure_runtime", None)
            if callable(ensure_runtime):
                ensure_runtime()
        files = self._page_retrieval_files(meta)
        parent_page = bool(meta.get("children"))
        parent_boundary_files = self._parent_boundary_files(meta)
        parent_has_core_files = bool(
            parent_page
            and {
                self._norm_hint_path(file)
                for file in files
                if self._norm_hint_path(file) not in parent_boundary_files
            }
        )
        retrieval_meta = {
            **meta,
            "files": files,
            "_parent_boundary_fallback": parent_page and not parent_has_core_files,
        }
        query = " ".join(
            [meta.get("title", ""), meta.get("summary", "")]
            + (meta.get("keywords") or [])
            + files
        ).strip()
        pool_k = max(top_k, top_k * 4)
        store = self._bundle.vector_store
        routes: List[tuple[str, List[Any]]] = []
        if self._source_retriever is not None:
            routes.append(
                (self._retrieval_identity, self._source_retriever(query, pool_k))
            )
        try:
            if self._source_retriever is not None:
                pass
            elif store is not None and hasattr(store, "search_with_content"):
                routes.append(
                    ("dense", list(store.search_with_content(query, top_k=pool_k)))
                )
            elif store is not None:
                routes.append(("dense", list(store.search(query, top_k=pool_k))))
        except Exception as exc:  # noqa: BLE001 - fall back to BM25 below
            logger.warning("wiki retrieve (vector) failed: %s", exc)
        bm25 = self._bundle.bm25
        if bm25 is not None and self._source_retriever is None:
            try:
                try:
                    lexical = bm25.search(
                        query,
                        pool_k,
                        return_code_content=True,
                        wrap_with_ln=False,
                    )
                except TypeError:
                    lexical = bm25.search(query, pool_k)
                routes.append(("bm25", list(lexical)))
            except Exception as exc:  # noqa: BLE001 - retain another usable route
                logger.warning("wiki retrieve (BM25) failed: %s", exc)
        if not routes:
            return []

        fused = reciprocal_rank_fuse(
            routes,
            key=lambda node: candidate_key(node, self._node_attr),
        )
        folder = str(retrieval_meta.get("folder") or "").strip("/")
        if folder or retrieval_meta.get("file"):
            # A folder's page explains that folder's code: evidence comes from
            # inside it, never from tests or other areas a search also matched.
            # Subfolders with pages of their own are left to those pages.
            elsewhere = tuple(
                str(sub.get("folder") or "").strip("/") + "/"
                for sub in retrieval_meta.get("subfolders") or []
                if isinstance(sub, dict) and str(sub.get("folder") or "").strip("/")
            )

            only = {
                self._norm_hint_path(str(path))
                for path in retrieval_meta.get("only_files") or []
            }

            def own(path: str) -> bool:
                if only:  # the outline names exactly the files this page covers
                    return path in only and is_folder_code(path)
                return (
                    (path + "/").startswith(folder + "/")
                    and is_folder_code(path)
                    and not (elsewhere and path.startswith(elsewhere))
                )

            inside = [
                item
                for item in fused
                if own(
                    self._norm_hint_path(
                        self._rel(self._node_attr(item[0], "file")) or ""
                    )
                )
            ]
            chosen = self._folder_evidence(inside, own, top_k)
            if chosen:
                return chosen
            if inside:
                # Whole functions explain more than signatures and headers:
                # among what matched, a longer span ranks higher (to 80 lines).
                def weight(item: Any) -> float:
                    start = self._node_attr(item[0], "start_line")
                    end = self._node_attr(item[0], "end_line")
                    span = (
                        end - start + 1
                        if isinstance(start, int) and isinstance(end, int)
                        else 1
                    )
                    return float(item[2]) * (1.0 + min(max(span, 1), 80) / 20.0)

                fused = sorted(inside, key=weight, reverse=True)
        elif not _page_allows_supporting_files(retrieval_meta):
            fused = [
                item
                for item in fused
                if not _is_supporting_file(
                    self._norm_hint_path(
                        self._rel(self._node_attr(item[0], "file")) or ""
                    )
                )
            ]
        by_key = {
            candidate_key(node, self._node_attr): (route_names, score)
            for node, route_names, score in fused
        }
        reranked = self._rerank_for_page(
            retrieval_meta,
            [node for node, _, _ in fused],
        )
        reranked_with_routes = [
            (
                node,
                by_key[candidate_key(node, self._node_attr)][0],
                by_key[candidate_key(node, self._node_attr)][1],
            )
            for node in reranked
        ]
        selected = diversify_by_file(
            reranked_with_routes,
            file_of=lambda node: self._norm_hint_path(
                self._rel(self._node_attr(node, "file")) or ""
            ),
            limit=top_k,
        )
        self._retrieval_routes = {
            candidate_key(node, self._node_attr): route_names
            for node, route_names, _ in selected
        }
        selected_nodes = [node for node, _, _ in selected]

        # Outline files are explicit planning evidence. Ensure a bounded subset
        # reaches the writer even when lexical/semantic ranking favors generic
        # symbols elsewhere in the repository. This also admits README content,
        # which code-only indexes intentionally omit.
        selected_by_file: Dict[str, List[tuple[Any, tuple[str, ...]]]] = {}
        for node, route_names, _ in reranked_with_routes:
            selected_file = self._norm_hint_path(
                self._rel(self._node_attr(node, "file")) or ""
            )
            selected_by_file.setdefault(selected_file, []).append(
                (node, tuple(route_names))
            )
        outline_files = {self._norm_hint_path(file) for file in files}
        selected_keys_by_file = {
            file: {self._source_span_key(candidate) for candidate, _ in candidates}
            for file, candidates in selected_by_file.items()
        }
        try:
            for node in self._wb._symbols():
                selected_file = self._norm_hint_path(
                    self._rel(self._node_attr(node, "file")) or ""
                )
                if selected_file not in outline_files:
                    continue
                key = self._source_span_key(node)
                existing = selected_keys_by_file.setdefault(selected_file, set())
                if key not in existing:
                    selected_by_file.setdefault(selected_file, []).append(
                        (node, ("outline",))
                    )
                    existing.add(key)
        except Exception as exc:  # noqa: BLE001 - ranked retrieval remains usable
            logger.debug("wiki outline symbol enumeration unavailable: %s", exc)
        anchors = []
        promoted_source_keys = set()
        anchored_files = set()
        overview = retrieval_meta.get("id") == "overview"
        overview_topic_files = {
            self._norm_hint_path(file)
            for topic in retrieval_meta.get("major_topics") or []
            if isinstance(topic, dict)
            for file in topic.get("files") or []
            if isinstance(file, str)
        }
        if overview:
            anchor_limit = min(_OVERVIEW_RETRIEVAL_LIMIT, top_k)
        elif parent_page:
            if not parent_has_core_files:
                anchor_limit = min(top_k, min(6, max(4, len(files) * 2)))
            else:
                anchor_limit = min(
                    top_k,
                    min(4, len(files) * 2),
                )
        else:
            anchor_limit = min(4, max(1, top_k // 2))
        for raw_file in files:
            file = self._norm_hint_path(raw_file)
            if not file or file in anchored_files:
                continue
            matches = selected_by_file.get(file) or []
            if matches:
                anchor_meta = retrieval_meta
                if overview:
                    topic = next(
                        (
                            item
                            for item in retrieval_meta.get("major_topics") or []
                            if isinstance(item, dict)
                            and file
                            in {
                                self._norm_hint_path(str(topic_file))
                                for topic_file in item.get("files") or []
                            }
                        ),
                        None,
                    )
                    if topic is not None:
                        anchor_meta = {
                            **retrieval_meta,
                            "title": topic.get("title", ""),
                            "summary": topic.get("summary", ""),
                            "keywords": topic.get("keywords") or [],
                        }
                elif parent_page and len(files) > 1:
                    child = next(
                        (
                            item
                            for item in retrieval_meta.get("children") or []
                            if isinstance(item, dict)
                            and file
                            in {
                                self._norm_hint_path(str(child_file))
                                for child_file in item.get("files") or []
                            }
                        ),
                        None,
                    )
                    if child is not None:
                        anchor_meta = {
                            **retrieval_meta,
                            "title": child.get("title", ""),
                            "summary": child.get("summary", ""),
                            "keywords": child.get("keywords") or [],
                            "children": [],
                        }
                matches = sorted(
                    matches,
                    key=lambda item: self._outline_anchor_rank(
                        anchor_meta,
                        item[0],
                    ),
                    reverse=True,
                )
                # Dense, sparse, and symbol-table routes can spell the same
                # definition differently.  Apply the per-file quota to unique
                # source spans; otherwise two aliases of one method consume
                # both slots and hide the next relevant method in that file.
                unique_matches: List[tuple[Any, tuple[str, ...]]] = []
                match_index: Dict[tuple[str, Any, Any, str], int] = {}
                for node, route_names in matches:
                    source_key = self._source_span_key(node)
                    prior_index = match_index.get(source_key)
                    if prior_index is None:
                        match_index[source_key] = len(unique_matches)
                        unique_matches.append((node, tuple(route_names)))
                        continue
                    prior_node, prior_routes = unique_matches[prior_index]
                    unique_matches[prior_index] = (
                        prior_node,
                        tuple(dict.fromkeys((*prior_routes, *route_names))),
                    )
                matches = unique_matches
                if overview:
                    per_file_limit = 2 if file in overview_topic_files else 1
                elif parent_page and not parent_has_core_files:
                    per_file_limit = 4 if len(files) == 1 else 2
                else:
                    per_file_limit = 1 if file in parent_boundary_files else 2
                for node, route_names in matches[:per_file_limit]:
                    promoted_source_keys.add(self._source_span_key(node))
                    key = candidate_key(node, self._node_attr)
                    existing_routes = self._retrieval_routes.get(key, route_names)
                    self._retrieval_routes[key] = tuple(
                        dict.fromkeys(("outline", *existing_routes))
                    )
                    anchors.append(node)
                    if len(anchors) >= anchor_limit:
                        break
            else:
                source = self._wb.source(file)
                if not source or not source.get("content"):
                    continue
                node = {
                    "file": file,
                    "node_name": file,
                    "type": "file",
                    "start_line": 0,
                    "end_line": max(0, int(source.get("end_line") or 1) - 1),
                    "content": source["content"],
                }
                self._retrieval_routes[candidate_key(node, self._node_attr)] = (
                    "outline",
                )
                anchors.append(node)
            anchored_files.add(file)
            if len(anchors) >= anchor_limit:
                break
        if anchors:
            remaining = [
                node
                for node in selected_nodes
                if self._source_span_key(node) not in promoted_source_keys
                and (
                    not parent_page
                    or self._norm_hint_path(
                        self._rel(self._node_attr(node, "file")) or ""
                    )
                    in outline_files
                )
            ]
            remaining.sort(
                key=lambda node: self._outline_anchor_rank(
                    retrieval_meta,
                    node,
                ),
                reverse=True,
            )
            selected_nodes = anchors if parent_page else anchors + remaining
        core = str(retrieval_meta.get("core") or "").strip("/")
        if overview and core:
            # A folder outline's Overview walks the core package's path: its
            # largest bodies come first, so that path can be explained.
            core_nodes = self._folder_evidence(
                [],
                lambda path: path.rsplit("/", 1)[0] == core and is_folder_code(path),
                6,
                reset=False,
            )

            def span(node: Any) -> tuple:
                return (
                    self._norm_hint_path(
                        self._rel(self._node_attr(node, "file")) or ""
                    ),
                    self._node_attr(node, "start_line"),
                    self._node_attr(node, "end_line"),
                )

            spans = {span(node) for node in core_nodes}
            selected_nodes = [
                *core_nodes,
                *(node for node in selected_nodes if span(node) not in spans),
            ]
        return selected_nodes[:top_k]

    def _folder_evidence(
        self,
        matched: Sequence[tuple[Any, tuple[str, ...], float]],
        own: Callable[[str], bool],
        top_k: int,
        *,
        reset: bool = True,
    ) -> List[Any]:
        """The folder's substantial function bodies, spread across its files.

        Search ranks by name, so a folder page drew three-line property
        getters while the methods doing the work went unread. Here every
        function, method and small class in the folder's own files competes
        on the length of its body (to 120 lines); a private helper counts for
        less and a search match for more. Files take turns, a file's next pick
        weighed down by what it already gave, and no span overlaps another.
        """

        if reset:
            self._retrieval_routes = {}
        routes = {
            self._source_span_key(node): tuple(names) for node, names, _ in matched
        }
        try:
            symbols = list(self._wb._symbols())
        except Exception as exc:  # noqa: BLE001 - search results still serve
            logger.debug("wiki folder symbols unavailable: %s", exc)
            symbols = []
        by_file: Dict[str, List[tuple[float, int, int, Any]]] = defaultdict(list)
        seen: set = set()
        for node in [*(node for node, _, _ in matched), *symbols]:
            path = self._norm_hint_path(self._rel(self._node_attr(node, "file")) or "")
            if not path or not own(path):
                continue
            start = self._node_attr(node, "start_line")
            end = self._node_attr(node, "end_line")
            if not isinstance(start, int) or not isinstance(end, int):
                continue
            span = end - start + 1
            kind = str(self._node_attr(node, "type") or "").lower()
            if span < 4 or kind in {"module", "file"}:
                continue
            if kind in {"class", "interface", "struct"} and span > 120:
                continue  # its methods compete on their own
            key = self._source_span_key(node)
            if key in seen:
                continue
            seen.add(key)
            name = str(
                self._node_attr(node, "node_name")
                or self._node_attr(node, "name")
                or ""
            )
            terminal = re.split(r"[:.]", name)[-1].split("(", 1)[0]
            private = terminal.startswith("_") and not terminal.startswith("__")
            score = min(span, 120) * (0.6 if private else 1.0)
            score *= 1.5 if key in routes else 1.0
            # Where a person or caller starts: the page's "Using it" needs it.
            if _ENTRY_NAME.fullmatch(terminal) or _ENTRY_FILE.search(path):
                score *= 2.0
            by_file[path].append((score, start, end, node))
        if not by_file:
            return []
        for candidates in by_file.values():
            candidates.sort(key=lambda item: -item[0])
        taken: Dict[str, List[tuple[int, int]]] = defaultdict(list)
        chosen: List[Any] = []
        while len(chosen) < top_k:
            best = None
            for path, candidates in by_file.items():
                while candidates and any(
                    candidates[0][1] <= e and s <= candidates[0][2]
                    for s, e in taken[path]
                ):
                    candidates.pop(0)
                if candidates:
                    weight = candidates[0][0] / (1 + len(taken[path]))
                    if best is None or weight > best[0]:
                        best = (weight, path)
            if best is None:
                break
            _, start, end, node = by_file[best[1]].pop(0)
            taken[best[1]].append((start, end))
            chosen.append(node)
            key = candidate_key(node, self._node_attr)
            self._retrieval_routes[key] = (
                "folder",
                *routes.get(self._source_span_key(node), ()),
            )
        return chosen

    @staticmethod
    def _norm_hint_path(path: str) -> str:
        return path.replace("\\", "/").strip().strip("/")

    @staticmethod
    def _page_retrieval_files(meta: Dict[str, Any]) -> List[str]:
        """Keep parent-owned files plus one boundary file from each child."""

        files = [file for file in meta.get("files") or [] if isinstance(file, str)]
        child_files = {
            file
            for child in meta.get("children") or []
            if isinstance(child, dict)
            for file in child.get("files") or []
            if isinstance(file, str)
        }
        parent_files = [file for file in files if file not in child_files]
        boundaries = [
            file
            for child in meta.get("children") or []
            if isinstance(child, dict)
            for file in (child.get("files") or [])[:1]
            if isinstance(file, str)
        ]
        return list(dict.fromkeys([*parent_files, *boundaries])) or files

    @classmethod
    def _parent_boundary_files(cls, meta: Dict[str, Any]) -> set[str]:
        return {
            cls._norm_hint_path(file)
            for child in meta.get("children") or []
            if isinstance(child, dict)
            for file in (child.get("files") or [])[:1]
            if isinstance(file, str)
        }

    @classmethod
    def _overview_page_meta(
        cls,
        meta: Dict[str, Any],
        topic_pages: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Bind each top-level outline area to one representative core file."""

        def representative_file(page: Dict[str, Any]) -> str | None:
            page_files = [
                file
                for file in page.get("files") or []
                if isinstance(file, str)
                and (
                    not _is_supporting_file(file) or _page_allows_supporting_files(page)
                )
            ]
            child_files = {
                file
                for child in page.get("children") or []
                if isinstance(child, dict)
                for file in child.get("files") or []
                if isinstance(file, str)
            }

            def internal_implementation(file: str) -> bool:
                return bool(
                    re.search(
                        r"(?:^|[/_.-])(?:detail|impl|inl|internal|private)"
                        r"(?:[/_.-]|$)",
                        file,
                        re.IGNORECASE,
                    )
                )

            ranked = sorted(
                enumerate(page_files),
                key=lambda item: (
                    internal_implementation(item[1]),
                    item[1] in child_files,
                    -_overview_file_score(item[1]),
                    item[0],
                ),
            )
            return ranked[0][1] if ranked else None

        major_topics = []
        topic_files = []
        for page in topic_pages:
            if not isinstance(page, dict):
                continue
            representative = representative_file(page)
            files = [representative] if representative else []
            major_topics.append(
                {
                    "title": page.get("title", page.get("id", "")),
                    "summary": page.get("summary", ""),
                    "keywords": page.get("keywords") or [],
                    "files": files,
                }
            )
            topic_files.extend(files)

        base_files = [file for file in meta.get("files") or [] if isinstance(file, str)]
        readmes = [
            file
            for file in base_files
            if os.path.basename(file).lower().startswith("readme")
        ][:1]
        core = str(meta.get("core") or "").strip("/")
        # A folder outline names the product's core package: its largest
        # files come first, and launch scripts take no slot of their own.
        documented_entries = (
            [file for file in base_files if file.startswith(core + "/")][:3]
            if core
            else [
                file
                for file in base_files
                if file not in readmes and _is_supporting_file(file)
            ][:2]
        )
        topic_file_set = set(topic_files)
        entry_files = sorted(
            (
                file
                for file in base_files
                if file not in readmes
                and file not in topic_file_set
                and file not in documented_entries
                and _overview_file_score(file) > 0
            ),
            key=lambda file: (-_overview_file_score(file), base_files.index(file)),
        )[:3]
        files = list(
            dict.fromkeys([*readmes, *documented_entries, *topic_files, *entry_files])
        )[:8]
        if not files:
            files = base_files[:8]
        return {
            **meta,
            "files": files,
            "major_topics": major_topics,
        }

    @classmethod
    def _child_specific_terms(cls, meta: Dict[str, Any]) -> set[str]:
        if not meta.get("children"):
            return set()
        parent_terms = set(
            cls._keyword_terms(
                [
                    str(meta.get("title") or ""),
                    *[str(value) for value in meta.get("keywords") or []],
                ]
            )
        )
        child_terms = set()
        for child in meta.get("children") or []:
            if not isinstance(child, dict):
                continue
            child_terms.update(
                cls._keyword_terms(
                    [
                        str(child.get("title") or ""),
                        *[str(value) for value in child.get("keywords") or []],
                    ]
                )
            )
        return child_terms - parent_terms - _GENERIC_PAGE_TERMS

    def _outline_anchor_score(self, node: Any) -> int:
        """Prefer repository-facing symbols when anchoring an outline file."""

        raw_name = str(
            self._node_attr(node, "node_name") or self._node_attr(node, "name") or ""
        )
        terminal = re.split(r"[:.]", raw_name)[-1].split("(", 1)[0]
        if terminal.startswith("_") and not terminal.startswith("__"):
            return 0
        kind = str(self._node_attr(node, "type") or "").lower()
        return 2 if kind in {"class", "interface", "module"} else 1

    def _source_span_key(self, node: Any) -> tuple[str, Any, Any, str]:
        start = self._node_attr(node, "start_line")
        end = self._node_attr(node, "end_line")
        # Missing, reversed, and 0/0 spans cannot identify a definition.  The
        # latter is the no-line-data signature used by older indexes.  Keep
        # route aliases collapsed in that case, but include the canonical
        # symbol so distinct definitions in one file do not share a quota key.
        reliable = (
            isinstance(start, int)
            and not isinstance(start, bool)
            and isinstance(end, int)
            and not isinstance(end, bool)
            and start >= 0
            and end >= start
            and (start, end) != (0, 0)
        )
        raw_symbol = (
            self._node_attr(node, "node_name") or self._node_attr(node, "name") or ""
        )
        return (
            self._norm_hint_path(self._rel(self._node_attr(node, "file")) or ""),
            start,
            end,
            "" if reliable else _canonical_symbol(str(raw_symbol)),
        )

    def _outline_anchor_rank(
        self,
        meta: Dict[str, Any],
        node: Any,
    ) -> tuple[int, int, int, int, int, int, int, int]:
        raw_name = str(
            self._node_attr(node, "node_name") or self._node_attr(node, "name") or ""
        ).lower()
        content = str(self._node_attr(node, "content") or "").lower()
        terms = self._keyword_terms(
            [
                str(meta.get("title") or ""),
                *[str(value) for value in meta.get("keywords") or []],
            ]
        )
        name_hits = sum(term in raw_name for term in terms)
        content_hits = sum(term in content for term in terms)
        child_hits = sum(term in raw_name for term in self._child_specific_terms(meta))
        overview_role = (
            _overview_symbol_role_score(raw_name) if meta.get("id") == "overview" else 0
        )
        parent_role = (
            _overview_symbol_role_score(raw_name)
            if meta.get("children") and meta.get("id") != "overview"
            else 0
        )
        start = self._node_attr(node, "start_line")
        end = self._node_attr(node, "end_line")
        span = (
            max(1, end - start + 1)
            if isinstance(start, int) and isinstance(end, int)
            else 1
        )
        substantive_body = int(
            bool(meta.get("id") == "overview" or meta.get("children")) and span >= 3
        )
        return (
            -child_hits,
            substantive_body,
            name_hits,
            overview_role,
            self._outline_anchor_score(node),
            parent_role,
            content_hits,
            min(span, 500),
        )

    @staticmethod
    def _path_matches_hint(file: str, hint: str) -> bool:
        if not file or not hint:
            return False
        hint = hint.rstrip("/")
        return (
            file == hint
            or file.endswith("/" + hint)
            or file.startswith(hint + "/")
            or ("/" + hint + "/") in ("/" + file)
        )

    @staticmethod
    def _keyword_terms(keywords: List[str]) -> List[str]:
        terms: List[str] = []
        seen = set()
        for keyword in keywords:
            for term in re.findall(r"[a-zA-Z0-9_]{3,}", keyword.lower()):
                if term not in seen:
                    seen.add(term)
                    terms.append(term)
        return terms

    def _candidate_hint_score(
        self, meta: Dict[str, Any], node: Any, file_hints: List[str], terms: List[str]
    ) -> float:
        file = self._norm_hint_path(self._rel(self._node_attr(node, "file")) or "")
        name = self._node_attr(node, "node_name") or self._node_attr(node, "name") or ""
        content = (self._node_attr(node, "content") or "")[:1200]
        haystack = f"{file} {name} {content}".lower()
        score = 0.0

        for hint in file_hints:
            if self._path_matches_hint(file, hint):
                score += 5.0
            else:
                base = hint.rsplit("/", 1)[-1]
                if base and base in file:
                    score += 1.0

        phrase_hits = 0
        for keyword in meta.get("keywords") or []:
            phrase = str(keyword).strip().lower()
            if len(phrase) >= 3 and phrase in haystack:
                phrase_hits += 1
        score += min(4.0, phrase_hits * 2.0)

        term_hits = sum(1 for term in terms if term in haystack)
        score += min(3.0, term_hits * 0.5)
        child_hits = sum(term in haystack for term in self._child_specific_terms(meta))
        score -= min(4.0, child_hits * 2.0)
        return score

    def _rerank_for_page(self, meta: Dict[str, Any], nodes: List[Any]) -> List[Any]:
        file_hints = [
            self._norm_hint_path(f)
            for f in meta.get("files") or []
            if isinstance(f, str) and f.strip()
        ]
        terms = self._keyword_terms(
            [str(k) for k in meta.get("keywords") or [] if str(k).strip()]
        )
        if not file_hints and not terms:
            return nodes

        scored: List[tuple[float, int, Any]] = []
        seen = set()
        for i, node in enumerate(nodes):
            file = self._norm_hint_path(self._rel(self._node_attr(node, "file")) or "")
            key = (
                file,
                self._node_attr(node, "start_line"),
                self._node_attr(node, "end_line"),
                self._node_attr(node, "node_name")
                or self._node_attr(node, "name")
                or "",
            )
            if key in seen:
                continue
            seen.add(key)
            scored.append(
                (self._candidate_hint_score(meta, node, file_hints, terms), i, node)
            )
        if any(score > 0 for score, _, _ in scored):
            scored = [item for item in scored if item[0] > 0]
            scored.sort(key=lambda item: (-item[0], item[1]))
        return [node for _, _, node in scored]

    def _node_attr(self, node: Any, key: str, default: Any = None) -> Any:
        if isinstance(node, dict):
            return node.get(key, default)
        return getattr(node, key, default)

    def _evidence_items(
        self,
        nodes: List[Any],
        *,
        item_chars: int = 1800,
        total_chars: int = _MAX_CONTEXT_CHARS,
    ) -> List[EvidenceItem]:
        items: List[EvidenceItem] = []
        by_identity: Dict[tuple[str, str], int] = {}
        total = 0
        for node in nodes:
            raw_file = self._node_attr(node, "file") or ""
            file = self._rel(raw_file) or ""
            if not file:
                continue
            start = self._node_attr(node, "start_line")
            end = self._node_attr(node, "end_line")
            has_complete_span = (
                isinstance(start, int)
                and not isinstance(start, bool)
                and isinstance(end, int)
                and not isinstance(end, bool)
                and start >= 0
                and end >= start
                and (start != 0 or end != 0)
            )
            # A 0/0 span is the "no line data" signature of an index whose
            # document metadata carries no spans (``_compute_symbols`` coerces
            # a missing span to 0). Emitting it would cite line 1 of the file
            # with false confidence; a citation without a line anchor is the
            # honest degradation. A genuine whole-file anchor pairs start 0
            # with the file's real end line, so it is unaffected.
            if start == 0 and end == 0:
                start = end = None
            start_line = (start + 1) if isinstance(start, int) else None
            end_line = (end + 1) if has_complete_span else start_line
            content = ""
            if has_complete_span and start_line is not None and end_line is not None:
                source = self._wb.source(file, start_line, end_line)
                content = (source or {}).get("content", "") if source else ""
                if content:
                    # A tree-sitter endpoint at column zero after the final
                    # newline can be one line beyond EOF. Cite the lines the
                    # source reader actually returned, not the requested span.
                    start_line = source.get("start_line", start_line)
                    end_line = source.get("end_line", end_line)
            if not content:
                content = self._node_attr(node, "content") or ""
            content = _prepare_evidence_content(file, content, limit=item_chars)
            if not content:
                continue
            symbol = (
                self._node_attr(node, "node_name")
                or self._node_attr(node, "name")
                or file
            )
            routes = self._retrieval_routes.get(
                candidate_key(node, self._node_attr),
                (),
            )
            # One definition can surface once per retrieval route. Keeping both
            # copies spends the context budget twice and, when the extra copy
            # came from a span-less index, leaves the page citing the same
            # symbol once with a line anchor and once without.
            identity = (file, _canonical_symbol(str(symbol)))
            seen_at = by_identity.get(identity)
            if seen_at is not None:
                prior = items[seen_at]
                merged_routes = tuple(dict.fromkeys((*prior.routes, *routes)))
                if prior.start_line is None and start_line is not None:
                    # This copy knows where it lives; prefer it, and take the
                    # content that matches the span it reports.
                    upgraded = dataclasses.replace(
                        prior,
                        start_line=start_line,
                        end_line=end_line,
                        content=content,
                        routes=merged_routes,
                    )
                elif merged_routes != prior.routes:
                    upgraded = dataclasses.replace(prior, routes=merged_routes)
                else:
                    continue
                total += len(upgraded.prompt_block()) - len(prior.prompt_block())
                items[seen_at] = upgraded
                continue

            item = EvidenceItem(
                id=f"E{len(items) + 1}",
                file=file,
                start_line=start_line,
                end_line=end_line,
                symbol=str(symbol),
                kind=str(self._node_attr(node, "type") or "code"),
                content=content,
                routes=routes,
            )
            block_size = len(item.prompt_block())
            if items and total + block_size > total_chars:
                break
            items.append(item)
            by_identity[identity] = len(items) - 1
            total += block_size
        return items

    @staticmethod
    def _evidence_context(evidence: List[EvidenceItem]) -> str:
        blocks = "\n\n".join(item.prompt_block() for item in evidence) or "(none)"
        if any(item.kind == DOC_EVIDENCE_KIND for item in evidence):
            return f"{_DOC_EVIDENCE_NOTE}\n\n{blocks}"
        return blocks

    @staticmethod
    def _graph_endpoint(vertex: Any) -> dict[str, str]:
        attrs = vertex.attributes()
        return {
            "label": str(attrs.get("unified_name") or attrs.get("name") or ""),
            "kind": str(attrs.get("type") or ""),
            "file": str(attrs.get("file") or ""),
        }

    @staticmethod
    def _relation_action_score(label: str) -> int:
        terminal = re.split(r"[:.]", label or "")[-1].split("(", 1)[0]
        separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", terminal).lower()
        tokens = set(re.findall(r"[a-z0-9]+", separated))
        return sum(_OVERVIEW_SYMBOL_ROLE_WEIGHTS.get(token, 0) for token in tokens)

    def _anchored_relation_items(
        self,
        graph: Any,
        evidence: Sequence[EvidenceItem],
        relations: Sequence[RelationItem],
        *,
        limit: int,
    ) -> List[RelationItem]:
        """Select one source-range-anchored callable handoff per evidence item."""

        if limit <= 0 or not hasattr(graph, "query_range"):
            return []
        try:
            raw_graph = graph.get_graph()
        except Exception:  # noqa: BLE001 - optional graph enrichment
            return []

        existing = {(item.source, item.target) for item in relations}
        selected: List[RelationItem] = []
        source_reader = getattr(self._bundle, "source_reader", None)
        repo_dir = (
            ""
            if source_reader is not None
            else os.path.realpath(
                str(getattr(self._bundle.entry, "repo_dir", "") or "")
            )
        )
        for item in evidence:
            if item.start_line is None or item.end_line is None:
                continue
            try:
                result = graph.query_range(
                    item.file,
                    item.start_line - 1,
                    item.end_line - 1,
                )
            except Exception as exc:  # noqa: BLE001 - retain other evidence
                logger.debug(
                    "wiki anchored relations unavailable for %s: %s",
                    item.symbol,
                    exc,
                )
                continue

            candidates: dict[tuple[str, str], dict[str, Any]] = {}
            for edge in result.outgoing:
                if edge.anchor_file is None or edge.anchor_line is None:
                    continue
                source = self._graph_endpoint(raw_graph.vs[edge.source_vid])
                target = self._graph_endpoint(raw_graph.vs[edge.target_vid])
                if (
                    source["kind"].lower() not in _NARRATIVE_CALLABLE_KINDS
                    or target["kind"].lower() not in _NARRATIVE_CALLABLE_KINDS
                    or not _narrative_relation_endpoint(
                        source,
                        allow_private=True,
                    )
                    or not _narrative_relation_endpoint(
                        target,
                        allow_private=True,
                    )
                ):
                    continue
                target_file = target["file"]
                if not target_file:
                    continue
                target_relative = self._rel(target_file)
                if not target_relative:
                    continue
                if os.path.isabs(target_file) and repo_dir:
                    try:
                        if (
                            os.path.commonpath(
                                (repo_dir, os.path.realpath(target_file))
                            )
                            != repo_dir
                        ):
                            continue
                    except ValueError:
                        continue
                key = (source["label"], target["label"])
                if not all(key) or key in existing:
                    continue
                anchor_file = self._rel(edge.anchor_file)
                if not anchor_file:
                    continue
                leaf = target["label"].rsplit(":", 1)[-1].removesuffix("()")
                public = int(
                    not leaf.rsplit(".", 1)[-1].startswith("_")
                    or leaf.rsplit(".", 1)[-1].startswith("__")
                )
                score = (
                    self._relation_action_score(target["label"]),
                    int(target["kind"].lower() == "method"),
                    int(target_relative == item.file),
                    public,
                )
                candidate = candidates.setdefault(
                    key,
                    {
                        "score": score,
                        "anchors": set(),
                    },
                )
                candidate["score"] = max(candidate["score"], score)
                candidate["anchors"].add(f"{anchor_file}:{edge.anchor_line + 1}")

            if not candidates:
                continue
            (source, target), candidate = min(
                candidates.items(),
                key=lambda entry: (
                    tuple(-value for value in entry[1]["score"]),
                    entry[0],
                ),
            )
            selected.append(
                RelationItem(
                    id=f"R{len(relations) + len(selected) + 1}",
                    source=source,
                    target=target,
                    anchors=tuple(sorted(candidate["anchors"])),
                )
            )
            existing.add((source, target))
            if len(selected) >= limit:
                break
        return selected

    def _relation_items(
        self,
        evidence: List[EvidenceItem],
        meta: Optional[Dict[str, Any]] = None,
    ) -> List[RelationItem]:
        if not evidence:
            return []
        try:
            graph = self._bundle.code_graph()
        except Exception:  # noqa: BLE001 - graph evidence is optional
            graph = None
        if graph is None:
            return []
        try:
            from ..web.codemap import build_page_subgraph

            citations = [
                {
                    "file": item.file,
                    "start_line": item.start_line,
                    "end_line": item.end_line,
                    "node_name": item.symbol,
                }
                for item in evidence
            ]
            result = build_page_subgraph(
                graph,
                citations,
                max_nodes=18,
                repo_dir=getattr(self._bundle.entry, "repo_dir", None),
                source_reader=getattr(self._bundle, "source_reader", None),
            )
        except Exception as exc:  # noqa: BLE001 - source evidence remains usable
            logger.debug("wiki relationship evidence unavailable: %s", exc)
            result = {}
        nodes = {node["id"]: node for node in result.get("nodes") or []}
        relations = []
        for edge in result.get("edges") or []:
            source = nodes.get(edge.get("source"))
            target = nodes.get(edge.get("target"))
            if not source or not target:
                continue
            if not _narrative_relation_endpoint(
                source
            ) or not _narrative_relation_endpoint(target):
                continue
            anchors = tuple(
                f"{self._rel(anchor.get('file'))}:{anchor.get('line')}"
                for anchor in edge.get("anchors") or []
                if anchor.get("file")
            )
            relations.append(
                RelationItem(
                    id=f"R{len(relations) + 1}",
                    source=source.get("label") or source.get("short") or "",
                    target=target.get("label") or target.get("short") or "",
                    anchors=anchors,
                )
            )
            if len(relations) >= 12:
                break
        if meta and (meta.get("id") == "overview" or meta.get("children")):
            relations.extend(
                self._anchored_relation_items(
                    graph,
                    evidence,
                    relations,
                    limit=12 - len(relations),
                )
            )
        return relations

    @staticmethod
    def _relations_context(relations: List[RelationItem]) -> str:
        return "\n".join(item.prompt_line() for item in relations) or "(none)"

    def _resolve_page_references(
        self,
        plan: Dict[str, Any],
        current_id: str,
    ) -> Dict[str, Any]:
        """Keep only cross-references that name a real page of this wiki.

        The model is given the page list, but a link to a page that does not
        exist is a dead end for the reader, so ids are checked rather than
        trusted. Titles come from the outline so the link text stays correct
        even if the model paraphrased.
        """

        refs = plan.get("see_also") or []
        if not refs:
            return plan
        titles: Dict[str, str] = {}

        def walk(pages: Sequence[Dict[str, Any]]) -> None:
            for page in pages:
                if not isinstance(page, dict):
                    continue
                page_id = str(page.get("id") or "")
                if page_id:
                    titles[page_id] = str(page.get("title") or page_id)
                walk(page.get("children") or [])

        walk((self._outline or {}).get("pages") or [])
        if not titles:
            return plan
        resolved = []
        seen = set()
        for ref in refs:
            page_id = str(ref.get("page") or "").strip()
            if page_id not in titles or page_id == current_id or page_id in seen:
                continue
            seen.add(page_id)
            resolved.append({**ref, "page": page_id, "title": titles[page_id]})
        plan = dict(plan)
        if resolved:
            plan["see_also"] = resolved
        else:
            plan.pop("see_also", None)
        return plan

    def _wiki_context(self, current_id: str) -> str:
        """The other pages of this wiki, so a page knows where it sits.

        Pages are planned independently from their own retrieved evidence, which
        left every page re-explaining whatever its neighbours had already
        covered and never pointing at them. This is derived from the outline,
        so it costs no extra model call.
        """

        lines: List[str] = []

        def walk(pages: Sequence[Dict[str, Any]], depth: int) -> None:
            for page in pages:
                if not isinstance(page, dict):
                    continue
                page_id = str(page.get("id") or "")
                title = str(page.get("title") or "").strip()
                if not title:
                    continue
                marker = " (this page)" if page_id == current_id else ""
                indent = "  " * depth
                # Outline summaries are generated hints, not source evidence.
                # Give the planner only the stable identity it needs for a
                # cross-reference so those hints cannot leak into page facts.
                lines.append(f"{indent}- [{page_id}] {title}{marker}")
                walk(page.get("children") or [], depth + 1)

        # Read the resolved outline only. Generating one here would make page
        # rendering depend on an outline round-trip it does not otherwise need.
        outline = self._outline or {}
        try:
            walk(outline.get("pages") or [], 0)
        except Exception:  # noqa: BLE001 - context is an enhancement, never fatal
            return "(unavailable)"
        return "\n".join(lines) or "(none)"

    def _fact_plan(
        self,
        meta: Dict[str, Any],
        evidence: List[EvidenceItem],
        relations: List[RelationItem],
        *,
        metrics: Optional[Dict[str, Any]] = None,
    ) -> tuple[dict[str, Any], List[str]]:
        planning_started = perf_counter()
        if metrics is None:
            metrics = {}
        else:
            metrics.clear()
        metrics.update(
            {
                "model_calls": 0,
                "model_failures": 0,
                "model_call_ms": 0.0,
                "initial_attempts": 0,
                "fresh_replans": 0,
                "repair_attempts": 0,
            }
        )

        def complete_plan(
            content: str,
            *,
            phase: str,
            max_tokens: int,
        ) -> str:
            if self._concise:
                content += (
                    "\nReader scope: a concise, source-grounded introduction. "
                    "Aim for 180-300 words of rendered prose in 2-3 sections, "
                    "with at most two claims per section. Prioritize the main "
                    "entry, mechanism and result. Omit optional scan tables, "
                    "code excerpts and secondary implementation details. "
                    "Keep all required evidence, story and architecture fields; "
                    "brevity must not remove source support."
                )
            elif self._focused:
                content += (
                    "\nReader scope: a focused guide with a small chapter list, "
                    "but complete explanations within each chapter. Explain the "
                    "entry, central mechanism, data handed between stages, "
                    "source-supported design reasons, result and constraints. "
                    "Use 3-4 complementary sections and roughly 350-550 words "
                    "when the evidence supports that depth; Overview stays "
                    "shorter with its semantic architecture. Every section's "
                    "claims must answer its heading. If a section compares "
                    "several variants, name the comparison in its heading, "
                    "rather than naming just one variant. Omit purpose, map "
                    "and excerpts. A brief section lead may explain the "
                    "mechanism before precise implementation claims. "
                    "Avoid a list of function names and repeated introductions. "
                    "Preserve relevant contracts, examples "
                    "and tradeoffs rather than cutting the explanation to a "
                    "fixed claim count. Do not invent reasons absent from source."
                )
            call_started = perf_counter()
            metrics["model_calls"] += 1
            if phase == "initial":
                metrics["initial_attempts"] += 1
            elif phase == "fresh_replan":
                metrics["fresh_replans"] += 1
            elif phase == "repair":
                metrics["repair_attempts"] += 1
            try:
                for attempt in (1, 2):
                    try:
                        return self._client().complete(
                            [{"role": "user", "content": content}],
                            max_tokens=max_tokens,
                            temperature=0.0,
                            timeout=_PLANNING_CALL_TIMEOUT,
                        )
                    except Exception as exc:
                        metrics["model_failures"] += 1
                        # A dropped connection is not the page's fault: one
                        # more try, then the page degrades as before.
                        if attempt == 2 or not _transient_model_error(exc):
                            raise
                        logger.info("wiki planning retrying after: %s", exc)
                raise AssertionError("unreachable")
            finally:
                metrics["model_call_ms"] += (perf_counter() - call_started) * 1000

        def finish_metrics() -> None:
            metrics["planning_ms"] = (perf_counter() - planning_started) * 1000
            for key in ("model_call_ms", "planning_ms"):
                metrics[key] = round(float(metrics[key]), 1)
            self._fact_plan_observations.latest = dict(metrics)

        prompt = _PLAN_PROMPT.format(
            repo=getattr(self._bundle.entry, "repo", "this repository"),
            title=meta.get("title", ""),
            summary=meta.get("summary", ""),
            guidance=_page_planning_guidance(meta),
            constraints=_plan_evidence_constraints(meta, evidence, relations),
            evidence=self._evidence_context(evidence),
            relations=self._relations_context(relations),
            wiki_pages=self._wiki_context(str(meta.get("id") or "")),
        )
        allowed = [item.id for item in evidence] + [item.id for item in relations]
        errors: List[str] = []
        sticky_blocks: dict[str, Any] = {}
        try:
            text = complete_plan(
                prompt,
                phase="initial",
                # Non-Overview plans can still carry framing, a scan table, and
                # several sections; 1200 previously truncated the JSON
                # mid-object and sent pages through unnecessary repair.
                max_tokens=3800,
            )
            plan, errors = parse_fact_plan(text, allowed)
            # Framing and the scan table are validated on their own evidence and
            # are orthogonal to the section repairs that follow. Repairs rewrite
            # sections and can drop them, so hold the first admitted copy and put
            # it back on whichever plan finally wins.
            sticky_blocks = {
                key: copy.deepcopy(plan[key])
                for key in (
                    "purpose",
                    "map",
                    "flow",
                    "architecture",
                    "see_also",
                )
                if plan.get(key)
            }
            plan = _normalize_plan_support(plan, evidence, relations)
            plan = _renderable_plan(plan, evidence, relations)
        except Exception as exc:  # noqa: BLE001 - use structural fallback
            logger.warning("wiki fact planning failed: %s", exc)
            plan = {
                "thesis": {"statement": "", "evidence": []},
                "sections": [],
            }
            errors = ["model planning unavailable"]
        empty_warning = (
            "page plan has no claims that survived source-support admission; "
            "rebuild it from the concrete symbols and actions in the evidence"
        )
        quality_warnings = (
            _plan_quality_warnings(meta, plan, evidence, relations)
            if plan.get("sections")
            else [empty_warning]
        )
        warnings = [*errors, *quality_warnings]
        best_plan = plan
        best_warnings = warnings
        best_score = _plan_repair_score(plan, warnings)
        catalog_warnings = (
            "page reads as a callable catalog",
            "page plan is dominated by isolated operation sections:",
            "Overview reads as a callable catalog",
        )
        if (
            meta.get("id") == "overview"
            and not relations
            and any(warning.startswith(catalog_warnings) for warning in best_warnings)
        ):
            condensed_plan = _condense_relation_free_overview(best_plan)
            condensed_warnings = [
                *errors,
                *_plan_quality_warnings(
                    meta,
                    condensed_plan,
                    evidence,
                    relations,
                ),
            ]
            condensed_score = _plan_repair_score(
                condensed_plan,
                condensed_warnings,
            )
            if condensed_score < best_score:
                best_plan = condensed_plan
                best_warnings = condensed_warnings
                best_score = condensed_score
                plan = best_plan
                warnings = best_warnings
        supplemented_plan = _supplement_topic_relation_flows(
            meta,
            best_plan,
            relations,
            evidence,
        )
        if supplemented_plan != best_plan:
            supplemented_plan = _normalize_plan_support(
                supplemented_plan,
                evidence,
                relations,
            )
            supplemented_plan = _renderable_plan(
                supplemented_plan,
                evidence,
                relations,
            )
            supplemented_warnings = [
                *errors,
                *_plan_quality_warnings(
                    meta,
                    supplemented_plan,
                    evidence,
                    relations,
                ),
            ]
            supplemented_score = _plan_repair_score(
                supplemented_plan,
                supplemented_warnings,
            )
            if supplemented_score < best_score:
                best_plan = supplemented_plan
                best_warnings = supplemented_warnings
                best_score = supplemented_score
                plan = best_plan
                warnings = best_warnings
        planning_unavailable = "model planning unavailable" in errors
        # A repair prompt is useful when a plan has a few bad claims.  When
        # source admission removed every claim, however, repeatedly revising
        # that empty/poisoned plan tends to preserve the original mistake.
        # Retry once from the original evidence before entering the repair
        # loop. Hosted models occasionally produce one malformed or
        # over-generalized response even at temperature zero; a clean replan is
        # both faster and more reliable than three repairs of an empty plan.
        if not best_plan.get("sections") and not planning_unavailable:
            logger.info(
                "Wiki fact plan for %s had no admissible claims; replanning "
                "from source evidence",
                meta.get("id"),
            )
            try:
                replanned_text = complete_plan(
                    prompt,
                    phase="fresh_replan",
                    max_tokens=3800,
                )
                replanned_plan, replanned_errors = parse_fact_plan(
                    replanned_text,
                    allowed,
                )
                replanned_sticky_blocks = {
                    key: copy.deepcopy(replanned_plan[key])
                    for key in (
                        "purpose",
                        "map",
                        "flow",
                        "architecture",
                        "see_also",
                    )
                    if replanned_plan.get(key)
                }
                replanned_plan = _normalize_plan_support(
                    replanned_plan,
                    evidence,
                    relations,
                )
                replanned_plan = _renderable_plan(
                    replanned_plan,
                    evidence,
                    relations,
                )
                replanned_plan = _supplement_topic_relation_flows(
                    meta,
                    replanned_plan,
                    relations,
                    evidence,
                )
                replanned_plan = _normalize_plan_support(
                    replanned_plan,
                    evidence,
                    relations,
                )
                replanned_plan = _renderable_plan(
                    replanned_plan,
                    evidence,
                    relations,
                )
                replanned_quality_warnings = (
                    _plan_quality_warnings(
                        meta,
                        replanned_plan,
                        evidence,
                        relations,
                    )
                    if replanned_plan.get("sections")
                    else [empty_warning]
                )
                replanned_warnings = [
                    *replanned_errors,
                    *replanned_quality_warnings,
                ]
                replanned_score = _plan_repair_score(
                    replanned_plan,
                    replanned_warnings,
                )
                if replanned_score < best_score:
                    best_plan = replanned_plan
                    best_warnings = replanned_warnings
                    best_score = replanned_score
                    sticky_blocks = replanned_sticky_blocks
            except Exception as exc:  # noqa: BLE001 - continue to plan repair
                logger.debug("wiki clean fact replan unavailable: %s", exc)
            plan = best_plan
            warnings = best_warnings
        repairs = 0
        hard_warnings = _hard_plan_warnings(best_warnings)
        while (
            hard_warnings
            and not planning_unavailable
            and repairs < _plan_repair_limit(best_warnings)
            and metrics["model_calls"] < _MAX_FACT_PLAN_MODEL_CALLS
        ):
            repairs += 1
            repair_prompt = _PLAN_REPAIR_PROMPT.format(
                title=meta.get("title", ""),
                guidance=_page_planning_guidance(meta),
                constraints=_plan_evidence_constraints(
                    meta,
                    evidence,
                    relations,
                ),
                problems=json.dumps(warnings, indent=2),
                plan=json.dumps(plan, indent=2),
                evidence=self._evidence_context(evidence),
                relations=self._relations_context(relations),
            )
            try:
                repaired_text = complete_plan(
                    repair_prompt,
                    phase="repair",
                    max_tokens=3400,
                )
                repaired_plan, repaired_errors = parse_fact_plan(repaired_text, allowed)
                repaired_plan = _normalize_plan_support(
                    repaired_plan,
                    evidence,
                    relations,
                )
                repaired_plan = _renderable_plan(
                    repaired_plan,
                    evidence,
                    relations,
                )
                merged_plan = _merge_fact_plans(best_plan, repaired_plan)
                variants = [repaired_plan, merged_plan]
                variants.extend(
                    _supplement_topic_relation_flows(
                        meta,
                        admitted_plan,
                        relations,
                        evidence,
                    )
                    for admitted_plan in tuple(variants)
                )
                for admitted_plan in variants:
                    admitted_plan = _normalize_plan_support(
                        admitted_plan,
                        evidence,
                        relations,
                    )
                    admitted_plan = _renderable_plan(
                        admitted_plan,
                        evidence,
                        relations,
                    )
                    admitted_quality_warnings = (
                        _plan_quality_warnings(
                            meta,
                            admitted_plan,
                            evidence,
                            relations,
                        )
                        if admitted_plan.get("sections")
                        else [empty_warning]
                    )
                    admitted_warnings = [
                        *repaired_errors,
                        *admitted_quality_warnings,
                    ]
                    admitted_score = _plan_repair_score(
                        admitted_plan,
                        admitted_warnings,
                    )
                    if admitted_score < best_score:
                        best_plan = admitted_plan
                        best_warnings = admitted_warnings
                        best_score = admitted_score
                plan = best_plan
                warnings = best_warnings
                hard_warnings = _hard_plan_warnings(best_warnings)
            except Exception as exc:  # noqa: BLE001 - retain usable first plan
                logger.debug("wiki fact-plan repair unavailable: %s", exc)
                break
        if best_plan.get("sections"):
            for key, value in sticky_blocks.items():
                best_plan.setdefault(key, value)
            if (
                self._focused
                and meta.get("id") != "overview"
                and not _hard_plan_warnings(best_warnings)
                and metrics["model_calls"] < _MAX_FACT_PLAN_MODEL_CALLS
            ):
                # Source admission cannot detect a supported fact filed under
                # the wrong heading. Review the admitted argument once, using
                # the same evidence and ordinary publication checks.
                try:
                    self._progress("editing", str(meta.get("id") or ""))
                    reader_context = ""
                    if self._story_review_enabled:
                        preview_plan = copy.deepcopy(best_plan)
                        preview_plan.pop("purpose", None)
                        preview_plan.pop("map", None)
                        for section in preview_plan.get("sections", []):
                            section.pop("excerpt", None)
                        reader_context = (
                            "\nRead the rendered draft below before editing. "
                            "A newcomer should understand the problem, the "
                            "input-to-result path, the important decision and "
                            "a concrete boundary or failure case. Choose one "
                            "representative source-supported path to explain "
                            "step by step; compare other variants only where "
                            "their behavior differs. Do not turn a section into "
                            "one long claim listing every helper. Keep each "
                            "paragraph about one idea. Remove facts repeated "
                            "between the thesis, section lead, claims and "
                            "story transitions; do not merely rephrase them. "
                            "An extra sentence must teach something new. "
                            "Keep domain terms; omit documentation-pipeline "
                            "terms such as evidence pack, admitted or beat. "
                            "Do not invent a trace or rationale missing from "
                            "source.\nRendered draft:\n"
                            + _fact_plan_markdown(preview_plan, evidence, relations)
                        )
                    edited = complete_plan(
                        "Edit this chapter plan for a reader trying to understand "
                        "the mechanism, not memorize function names. Audit every "
                        "section: its heading must describe ALL of its claims. "
                        "Move misplaced examples to the section they explain, "
                        "or broaden the heading when it is a real comparison. "
                        "Keep source-supported design reasons, data handoffs, "
                        "outputs and boundaries. Remove repeated framing and "
                        "unrelated symbol inventories. Keep essential explanation "
                        "in a short lead where a list of calls alone is unclear. "
                        "Do not add facts beyond the evidence. Return the complete "
                        "corrected plan as JSON in the same schema, including "
                        "aligned story beats.\nTitle: "
                        + str(meta.get("title", ""))
                        + reader_context
                        + "\nPlan:\n"
                        + json.dumps(best_plan)
                        + "\nSource evidence:\n"
                        + self._evidence_context(evidence)
                        + "\nRelations:\n"
                        + self._relations_context(relations),
                        phase="editorial",
                        max_tokens=3800,
                    )
                    candidate, edit_errors = parse_fact_plan(edited, allowed)
                    candidate = _normalize_plan_support(candidate, evidence, relations)
                    candidate = _renderable_plan(candidate, evidence, relations)
                    edit_warnings = _plan_quality_warnings(
                        meta, candidate, evidence, relations
                    )
                    if (
                        candidate.get("sections")
                        and not edit_errors
                        and not _hard_plan_warnings(edit_warnings)
                    ):
                        best_plan, best_warnings = candidate, edit_warnings
                except Exception as exc:  # noqa: BLE001 - preserve admitted plan
                    logger.debug(
                        "Focused Wiki editorial revision unavailable: %s",
                        type(exc).__name__,
                    )
            finish_metrics()
            return best_plan, best_warnings

        relation_recovery = (
            _relation_backed_recovery_plan(
                meta,
                evidence,
                relations,
            )
            if meta.get("id") != "overview"
            else {}
        )
        relation_recovery_warnings = (
            _plan_quality_warnings(
                meta,
                relation_recovery,
                evidence,
                relations,
            )
            if relation_recovery.get("sections")
            else [empty_warning]
        )
        if relation_recovery.get("sections") and not relation_recovery_warnings:
            finish_metrics()
            return relation_recovery, []

        claims = [
            {
                "role": "component",
                "statement": (
                    f"`{item.symbol}` is indexed from `{item.file}`"
                    + (
                        f" at lines {item.start_line}-{item.end_line}"
                        if item.start_line is not None
                        else ""
                    )
                    + "."
                ),
                "evidence": [item.id],
            }
            for item in evidence[:6]
        ]
        thesis_evidence = [evidence[0].id] if evidence else []
        fallback = {
            "thesis": {
                "statement": meta.get("summary", ""),
                "evidence": thesis_evidence,
            },
            "sections": [{"title": "Source-backed components", "claims": claims}],
        }
        fallback = _normalize_plan_support(fallback, evidence, relations)
        fallback = _renderable_plan(fallback, evidence, relations)
        finish_metrics()
        return fallback, best_warnings

    def _rel(self, file: Optional[str]) -> Optional[str]:
        """Normalize an index path to repo-relative — the longest suffix that
        exists under the repo dir (handles ``.codenib/`` and ``/repo/`` roots
        alike). The resolved prefix is cached after the first lookup."""
        if not file:
            return file
        source_reader = getattr(self._bundle, "source_reader", None)
        if source_reader is not None:
            # A manifest-bound Wiki must never use ``exists`` as a second,
            # ambient source authority. The borrowed reader resolves legacy
            # absolute builder labels against the captured inventory and
            # returns ``None`` for excluded or unauthenticated paths.
            return source_reader.captured_relative_path(file)
        p = file.replace("\\", "/")
        root = getattr(self, "_iroot", None)
        if root is not None:
            return p[len(root) :] if root and p.startswith(root) else p.lstrip("/")
        repo_dir = getattr(self._bundle.entry, "repo_dir", "") or ""
        if repo_dir:
            rd = repo_dir.replace("\\", "/").rstrip("/") + "/"
            if p.startswith(rd):
                self._iroot = rd
                return p[len(rd) :]
            parts = [x for x in p.split("/") if x]
            for i in range(len(parts)):
                rel = "/".join(parts[i:])
                if os.path.exists(os.path.join(repo_dir, rel)):
                    prefix = p[: len(p) - len(rel)]
                    # Only cache a real prefix. An already-relative input (a
                    # sparse hit) matches at i=0 with an empty prefix, and
                    # caching that would make every later absolute path (a
                    # dense hit, indexed under the builder's own root) fall
                    # through unstripped.
                    if prefix:
                        self._iroot = prefix
                    return rel
        mi = p.rfind("/repo/")
        if mi != -1:
            self._iroot = p[: mi + 6]
            return p[mi + 6 :]
        self._iroot = ""
        return p.lstrip("/")

    def _citation(self, node: Any) -> dict:
        start = self._node_attr(node, "start_line")
        end = self._node_attr(node, "end_line")
        return {
            "file": self._rel(self._node_attr(node, "file")),
            "start_line": (start + 1) if isinstance(start, int) else None,
            "end_line": (end + 1) if isinstance(end, int) else None,
            "node_name": self._node_attr(node, "node_name")
            or self._node_attr(node, "name")
            or "",
            "type": self._node_attr(node, "type") or "",
            "score": self._node_attr(node, "score"),
            "content": None,
        }

    def _narrate(
        self,
        meta: Dict[str, Any],
        evidence: List[EvidenceItem],
        relations: List[RelationItem],
        plan: dict[str, Any],
    ) -> tuple[str, bool]:
        prompt = _PAGE_PROMPT.format(
            repo=getattr(self._bundle.entry, "repo", "this repository"),
            title=meta.get("title", ""),
            summary=meta.get("summary", ""),
            plan=json.dumps(plan, indent=2),
            evidence=self._evidence_context(evidence),
            relations=self._relations_context(relations),
        )
        try:
            return (
                _clean_markdown(
                    self._client().complete(
                        [{"role": "user", "content": prompt}],
                        max_tokens=2200,
                        temperature=0.1,
                    )
                ),
                False,
            )
        except Exception as exc:  # noqa: BLE001 - fail soft to a stub page
            logger.warning("wiki page narration failed: %s", exc)
            first = evidence[0]
            return (
                f"{meta.get('summary', '')} [{first.id}]\n\n"
                "## Source evidence\n\n"
                f"`{first.symbol}` is defined in `{first.file}`. [{first.id}]",
                True,
            )

    def _repair_markdown(
        self,
        draft: str,
        report: dict[str, Any],
        evidence: List[EvidenceItem],
        relations: List[RelationItem],
        plan: dict[str, Any],
    ) -> str:
        problems = {
            key: value
            for key, value in report.items()
            if key != "valid" and value not in ([], 0, 0.0, None)
        }
        prompt = _REPAIR_PROMPT.format(
            problems=json.dumps(problems, indent=2),
            plan=json.dumps(plan, indent=2),
            evidence=self._evidence_context(evidence),
            relations=self._relations_context(relations),
            draft=draft,
            required_sections=(report.get("coverage", {}).get("required_sections", 1)),
            required_blocks=report.get("coverage", {}).get("required_blocks", 2),
        )
        try:
            repaired = _clean_markdown(
                self._client().complete(
                    [{"role": "user", "content": prompt}],
                    max_tokens=2200,
                    temperature=0.0,
                )
            )
            return repaired or draft
        except Exception as exc:  # noqa: BLE001 - retain the first usable draft
            logger.warning("wiki grounding repair failed: %s", exc)
            return draft

    def _narrated_journey(
        self,
        entry_path: Sequence[dict[str, Any]],
        evidence: Sequence[EvidenceItem],
        relations: Sequence[RelationItem],
    ) -> dict[str, Any] | None:
        """Turn the recorded entry path into the Overview journey.

        The stages are the index's, not the model's. One small call asks for
        a sentence per stage; each sentence is admitted against that stage's
        own source, and a stage whose sentence fails falls back to the call
        site the index holds for it.
        """

        by_id = {item.id: item for item in evidence}
        stages = [
            step
            for step in entry_path
            if isinstance(step, dict) and step.get("evidence") in by_id
        ]
        if len(stages) < 3:
            return None
        narration: dict[str, str] = {}
        # A reply that cannot be read gets one more try: without these sentences
        # the main path is only a list of names.
        for _attempt in range(2):
            try:
                prompt = _JOURNEY_PROMPT.format(
                    repo=str(getattr(self._bundle.entry, "repo", "") or ""),
                    path=" -> ".join(
                        f"{step['evidence']} `{str(step['symbol']).rsplit(':', 1)[-1]}`"
                        for step in stages
                    ),
                    evidence="\n\n".join(
                        by_id[step["evidence"]].prompt_block() for step in stages
                    ),
                )
                text = self._client().complete(
                    [{"role": "user", "content": prompt}],
                    max_tokens=1200,
                    temperature=0.0,
                )
                match = re.search(r"\{.*\}", text or "", re.DOTALL)
                raw = json.loads(match.group(0)) if match else {}
                for stage in raw.get("stages") or []:
                    if isinstance(stage, dict):
                        narration[str(stage.get("evidence") or "")] = str(
                            stage.get("statement") or ""
                        ).strip()
            except Exception as exc:  # noqa: BLE001 - the path renders without it
                logger.debug("wiki journey narration unavailable: %s", exc)
            if narration:
                break
        return _journey_from_path(stages, narration, evidence, relations)

    def _review_story(self, markdown: str) -> dict[str, Any] | None:
        """Grade the rendered page with the reader rubric; never raises.

        The result is diagnostic: it is stored with the page and shown in the
        provenance line, and it feeds the operator audit. Grounding stays a
        deterministic gate; this is the judgement the regex heuristics could
        not make.
        """

        if not self._story_review_enabled or not markdown.strip():
            return None
        prompt = _STORY_REVIEW_PROMPT.format(
            repo=str(getattr(self._bundle.entry, "repo", "") or ""),
            markdown=markdown[:12000],
        )
        try:
            text = self._client().complete(
                [{"role": "user", "content": prompt}],
                max_tokens=600,
                temperature=0.0,
                timeout=_OPTIONAL_CALL_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - review is optional
            logger.debug("wiki story review unavailable: %s", exc)
            return None
        review = parse_story_review(text)
        # Zero on every question is not a verdict. Asked six times about one page
        # at temperature 0, the demo model scored it 6, 8, 6, 0, 0, 0.
        if review is not None and review["score"] == 0:
            logger.debug("wiki story review discarded: scored nothing at all")
            return None
        return review

    def _rewrite_for_readers(
        self,
        meta: Dict[str, Any],
        plan: Dict[str, Any],
        problems: Sequence[str],
        evidence: List[EvidenceItem],
        relations: List[RelationItem],
        *,
        overview: bool,
    ) -> Optional[Dict[str, Any]]:
        """Return a copy of ``plan`` whose sentences were rewritten for readers.

        Only the wording changes, and each new sentence must pass the same
        source-support check as the one it replaces; a rejected sentence keeps
        its old wording. Returns ``None`` when the model changed nothing usable.
        """

        rewritten = copy.deepcopy(plan)
        targets: Dict[str, tuple[Any, Any, List[str]]] = {}

        def add_statements(prefix: str, block: Any) -> None:
            """Collect the several sentences a purpose or a section lead holds."""

            if not isinstance(block, dict):
                return
            ids = [str(item) for item in block.get("evidence") or []]
            sentences = block.get("statements")
            for index, statement in enumerate(
                sentences if isinstance(sentences, list) else []
            ):
                if statement:
                    targets[f"{prefix}.{index}"] = (sentences, index, ids)

        thesis = rewritten.get("thesis")
        if isinstance(thesis, dict) and thesis.get("statement"):
            targets["thesis"] = (
                thesis,
                "statement",
                [str(item) for item in thesis.get("evidence") or []],
            )
        add_statements("p", rewritten.get("purpose"))
        for section_index, section in enumerate(rewritten.get("sections") or []):
            add_statements(f"l{section_index}", section.get("lead"))
            for claim_index, claim in enumerate(section.get("claims") or []):
                # A flow claim has to name both ends of a call, so plain wording
                # would turn a valid claim into an invalid one.
                if claim.get("statement") and claim.get("role") != "flow":
                    targets[f"c{section_index}.{claim_index}"] = (
                        claim,
                        "statement",
                        [str(item) for item in claim.get("evidence") or []],
                    )
        if not targets:
            return None
        statements = [
            {
                "id": key,
                "statement": str(holder[field]),
                "evidence": ids,
            }
            for key, (holder, field, ids) in targets.items()
        ]
        prompt = _READABILITY_REWRITE_PROMPT.format(
            repo=str(getattr(self._bundle.entry, "repo", "") or ""),
            title=str(meta.get("title") or ""),
            problems=json.dumps(list(problems), indent=2),
            statements=json.dumps(statements, indent=2),
            evidence=self._evidence_context(evidence),
            overview_rule=" and must contain none" if overview else "",
        )
        try:
            text = self._client().complete(
                [{"role": "user", "content": prompt}],
                max_tokens=2400,
                temperature=0.0,
                timeout=_OPTIONAL_CALL_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - the original plan still stands
            logger.debug("wiki readability rewrite unavailable: %s", exc)
            return None
        match = re.search(r"\{.*\}", text or "", re.DOTALL)
        if match is None:
            return None
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        changed = False
        by_id = {item.id: item for item in evidence}
        for item in payload.get("statements") or []:
            if not isinstance(item, dict):
                continue
            target = targets.get(str(item.get("id")))
            statement = re.sub(r"\s+", " ", str(item.get("statement") or "")).strip()
            if target is None or not statement:
                continue
            holder, field, ids = target
            # The plan's shape is one sentence per statement, and its role check
            # withholds a page that breaks that.
            if statement == holder[field] or (
                len(re.findall(r"[.!?](?=\s|$)", statement)) > 1
            ):
                continue
            cited = [by_id[key] for key in ids if key in by_id]
            if str(item.get("id")) == "thesis":
                admitted = (
                    _supported_thesis(
                        {"statement": statement, "evidence": ids},
                        evidence,
                        relations,
                    )
                    is not None
                )
            else:
                # A claim that cites only relations has no body to re-check
                # against, so it keeps the sentence the plan already admitted.
                admitted = bool(cited) and _claim_has_local_support(statement, cited)
            if not admitted or promotional_phrases(statement):
                continue
            holder[field] = statement
            changed = True
        return rewritten if changed else None

    def _check_claims(
        self,
        plan: Dict[str, Any],
        evidence: List[EvidenceItem],
    ) -> tuple[Optional[Dict[str, Any]], List[Dict[str, str]]]:
        """Drop the plan's statements that the code they cite does not support.

        The reader review only reads the page; this reads each statement beside
        its cited code. Returns the trimmed plan (``None`` when nothing was
        dropped) and what was dropped and why. Never raises.
        """

        by_id = {item.id: item for item in evidence}
        targets: Dict[str, tuple[Any, Any]] = {}
        statements: List[Dict[str, Any]] = []

        def add(key: str, holder: Any, field: Any, ids: List[str], text: Any) -> None:
            cited = [i for i in ids if i in by_id]
            if text and cited:
                targets[key] = (holder, field)
                statements.append(
                    {"id": key, "statement": str(text), "evidence": cited}
                )

        def add_block(prefix: str, block: Any) -> None:
            if not isinstance(block, dict) or not isinstance(
                block.get("statements"), list
            ):
                return
            ids = [str(item) for item in block.get("evidence") or []]
            for index, text in enumerate(block["statements"]):
                add(f"{prefix}.{index}", block["statements"], index, ids, text)

        thesis = plan.get("thesis")
        if isinstance(thesis, dict):
            add(
                "t.0",
                thesis,
                "statement",
                [str(item) for item in thesis.get("evidence") or []],
                thesis.get("statement"),
            )
        add_block("p", plan.get("purpose"))
        for section_index, section in enumerate(plan.get("sections") or []):
            add_block(f"l{section_index}", section.get("lead"))
            for claim_index, claim in enumerate(section.get("claims") or []):
                if claim.get("role") == "flow":
                    continue
                add(
                    f"c{section_index}.{claim_index}",
                    section["claims"],
                    claim_index,
                    [str(item) for item in claim.get("evidence") or []],
                    claim.get("statement"),
                )
        if not statements:
            return None, []
        used = {i for st in statements for i in st["evidence"]}
        prompt = _CLAIM_CHECK_PROMPT.format(
            repo=str(getattr(self._bundle.entry, "repo", "") or ""),
            statements=json.dumps(statements, indent=1),
            evidence=self._evidence_context([e for e in evidence if e.id in used]),
        )
        try:
            text = self._client().complete(
                [{"role": "user", "content": prompt}],
                max_tokens=1200,
                temperature=0.0,
                timeout=_OPTIONAL_CALL_TIMEOUT,
            )
            match = re.search(r"\{.*\}", text or "", re.DOTALL)
            payload = json.loads(match.group(0)) if match else {}
        except Exception as exc:  # noqa: BLE001 - the plan stands unchecked
            logger.debug("wiki claim check unavailable: %s", exc)
            return None, []
        dropped = [
            {"id": str(item.get("id")), "why": str(item.get("why") or "")}
            for item in payload.get("unsupported") or []
            if isinstance(item, dict) and str(item.get("id")) in targets
        ]
        # Never empty a page: keep it when the check would take most of it.
        if not dropped or len(dropped) > max(2, len(statements) // 2):
            return None, dropped
        trimmed = copy.deepcopy(plan)
        remap: Dict[str, tuple[Any, Any]] = {}
        # Re-find the holders in the copy, by the same walk.
        for key in targets:
            kind, _, rest = key.partition(".")
            if kind == "t":
                continue
            if kind == "p":
                remap[key] = (trimmed["purpose"]["statements"], int(rest))
            elif kind.startswith("l"):
                remap[key] = (
                    trimmed["sections"][int(kind[1:])]["lead"]["statements"],
                    int(rest),
                )
            else:
                remap[key] = (trimmed["sections"][int(kind[1:])]["claims"], int(rest))
        # Delete from the end of each list so earlier indexes stay right.
        if any(d["id"] == "t.0" for d in dropped):
            # The opening sentence goes; the first purpose statement that
            # holds opens the page instead. With none, the opening stays.
            purpose = trimmed.get("purpose") or {}
            kept = [
                text
                for index, text in enumerate(purpose.get("statements") or [])
                if f"p.{index}" not in {d["id"] for d in dropped}
            ]
            if kept:
                trimmed["thesis"] = {
                    "statement": kept[0],
                    "evidence": list(purpose.get("evidence") or []),
                }
        for key in sorted(
            (d["id"] for d in dropped if d["id"] != "t.0"),
            key=lambda k: remap[k][1],
            reverse=True,
        ):
            holder, index = remap[key]
            if 0 <= index < len(holder):
                del holder[index]
        return trimmed, dropped

    def _repair_style(
        self,
        draft: str,
        phrases: Sequence[str],
    ) -> str:
        prompt = _STYLE_REPAIR_PROMPT.format(
            phrases=json.dumps(list(phrases), indent=2),
            draft=draft,
        )
        try:
            repaired = _clean_markdown(
                self._client().complete(
                    [{"role": "user", "content": prompt}],
                    max_tokens=2200,
                    temperature=0.0,
                )
            )
            return repaired or draft
        except Exception as exc:  # noqa: BLE001 - style is a soft constraint
            logger.debug("wiki style repair unavailable: %s", exc)
            return draft

    def _generate_page(self, meta: Dict[str, Any]) -> dict:
        generation_started = perf_counter()
        meta = _as_folder_page(meta)
        if self._explore:
            return self._explore_page(meta)
        self._progress("retrieving", meta["id"])
        repo_dir = str(getattr(self._bundle.entry, "repo_dir", "") or "").rstrip(os.sep)
        # The project's own name is the last segment of ``owner/name``; a
        # checkout directory such as ``axios_axios`` is not what a README
        # sentence should be rewritten around.
        repository_name = (
            str(getattr(self._bundle.entry, "repo", "") or "")
            .rstrip("/")
            .rsplit("/", 1)[-1]
            or os.path.basename(repo_dir)
            or str(getattr(self._bundle.entry, "instance_id", "") or "")
        )
        retrieval_started = perf_counter()
        evidence = self._source_evidence(meta)
        retrieval_ms = (perf_counter() - retrieval_started) * 1000
        if not evidence:
            total_ms = (perf_counter() - generation_started) * 1000
            return {
                "id": meta["id"],
                "title": meta.get("title", meta["id"]),
                "markdown": (
                    f"# {meta.get('title', '')}\n\n"
                    "_No source evidence was available for this page._"
                ),
                "citations": [],
                "diagram": "",
                "media_slots": [],
                "story": finalize_story_ir({"sections": []})["story"],
                "generation": {
                    "mode": "degraded",
                    "model": self._model,
                    "reason": "no_source_evidence",
                    "metrics": {
                        "total_ms": round(total_ms, 1),
                        "retrieval_ms": round(retrieval_ms, 1),
                        "relation_ms": 0.0,
                        "planning_ms": 0.0,
                        "model_call_ms": 0.0,
                        "model_calls": 0,
                        "model_failures": 0,
                        "initial_attempts": 0,
                        "fresh_replans": 0,
                        "repair_attempts": 0,
                    },
                },
                "grounding": {
                    "valid": False,
                    "citation_coverage": 0.0,
                    "evidence_count": 0,
                    "relation_count": 0,
                },
            }

        relation_started = perf_counter()
        relations = self._relation_items(evidence, meta)
        relation_ms = (perf_counter() - relation_started) * 1000
        # Tests and commit subjects are where a repository states *why* its
        # code exists. They join the pack after graph relations are resolved
        # so a test file never seeds a relation query.
        overview_context = None
        plan_meta = meta
        if meta.get("id") == "overview":
            # The landing page's spine is the call path the index records from
            # the public entry inward. The model writes one sentence per stage;
            # it does not choose the stages.
            path_items, path_relations, entry_path = self._entry_path(
                evidence,
                relations,
            )
            evidence = [*evidence, *path_items]
            relations = [*relations, *path_relations]
            overview_context = {
                **self._overview_context(repo_dir),
                "path": entry_path,
            }
            plan_meta = {**meta, "entry_path": entry_path}
        evidence = [
            *evidence,
            *self._context_evidence(evidence, history="folder" not in meta),
        ]
        if self._doc_evidence:
            # Last, so E# ids keep matching citation positions.
            evidence = [*evidence, *self._document_evidence(evidence)]
        self._fact_plan_observations.latest = {}
        self._progress("planning_page", meta["id"])
        plan, plan_warnings = self._fact_plan(plan_meta, evidence, relations)
        self._progress("writing", meta["id"])
        if overview_context and len(overview_context.get("path") or []) >= 3:
            journey = self._narrated_journey(
                overview_context["path"],
                evidence,
                relations,
            )
            if journey:
                plan["journey"] = journey
            else:
                plan.pop("journey", None)
        elif overview_context and plan.get("journey"):
            # No path could be traced, so the model chose the stages. When the
            # README names the doors, a journey that starts elsewhere (a data
            # generator, a demo) tells the reader the wrong way in.
            run, linked = self._readme_doors()
            if not _journey_starts_at(plan["journey"], evidence, {*run, *linked}):
                plan.pop("journey", None)
        planning_metrics: Dict[str, Any] = {
            "planning_ms": 0.0,
            "model_call_ms": 0.0,
            "model_calls": 0,
            "model_failures": 0,
            "initial_attempts": 0,
            "fresh_replans": 0,
            "repair_attempts": 0,
            **getattr(self._fact_plan_observations, "latest", {}),
        }
        plan = self._resolve_page_references(plan, str(meta.get("id") or ""))
        # Reference resolution and repair merging can leave a claim that no
        # longer carries executable support in its final form.  Re-run the
        # same admission and global de-duplication consumed by the renderer so
        # the quality report evaluates exactly what readers will see.
        plan = _normalize_plan_support(plan, evidence, relations)
        plan = _renderable_plan(plan, evidence, relations)
        dense_sections = meta.get("id") == "overview"
        if dense_sections and plan.get("journey"):
            plan = _without_path_only_sections(plan)
        if dense_sections or self._concise:
            plan = _apply_overview_editorial_budget(plan)
            # ``journey`` here is the call path the index recorded from the
            # public entry inward (``_entry_path``), narrated one admitted
            # sentence per stage. It is deterministic structure, not the
            # model-planned code-entity sequence the plan prompt forbids, and
            # it complements the semantic ``architecture`` visual.
        elif self._focused:
            # Cut duplicated presentation, not the supported argument. The
            # old concise pass retained only four claims even on detail pages.
            plan.pop("purpose", None)
            plan.pop("map", None)
            for section in plan.get("sections", []):
                section.pop("excerpt", None)
        plan = finalize_story_ir(
            plan,
            available_ids=[item.id for item in (*evidence, *relations)],
        )
        if not dense_sections:
            plan.pop("architecture", None)
        model_planning_failed = "model planning unavailable" in plan_warnings
        story_origin = str((plan.get("story") or {}).get("origin") or "")
        quality_requirements = {
            "require_dense_sections": dense_sections,
            "require_cited_intro": True,
            "require_narrative_novelty": dense_sections,
            "require_narrative_density": True,
            # The Overview's semantic architecture primary path owns the
            # through-line. Static calls may support that model, but they do not
            # require a duplicate prose interaction row. Detail pages may also
            # legitimately explain a local contract without a call inventory.
            "require_interaction": False,
            "require_grounded_thesis": True,
            # A newly authored story is a publication contract. Older model
            # fixtures and deterministic pages receive an inferred IR in
            # shadow mode so the schema can roll out without hiding them.
            "require_story": bool(
                dense_sections and story_origin in {"planned", "mixed"}
            ),
            "require_readability": True,
            "readability_overview": dense_sections,
            "minimum_source_evidence": (min(2, len(evidence)) if dense_sections else 0),
            "maximum_planned_sections": (
                _OVERVIEW_MAX_SECTIONS if dense_sections else None
            ),
            "maximum_planned_claims": (
                _OVERVIEW_MAX_CLAIMS if dense_sections else None
            ),
            "maximum_claims_per_section": (
                _OVERVIEW_MAX_CLAIMS_PER_SECTION if dense_sections else None
            ),
            "maximum_code_fences": (0 if dense_sections else None),
            "required_claim_roles": (),
            "relations": relations,
            "evidence_items": evidence,
        }
        structured_render = True
        if structured_render:
            markdown = _fact_plan_markdown(
                plan,
                evidence,
                relations,
                overview_context=overview_context,
                concise_overview=dense_sections,
            )
            model_failed = not bool(markdown)
            if model_failed and not model_planning_failed:
                markdown, model_failed = self._narrate(
                    meta,
                    evidence,
                    relations,
                    plan,
                )
                structured_render = False
        else:
            markdown, model_failed = self._narrate(
                meta,
                evidence,
                relations,
                plan,
            )
        markdown = _ensure_cited_intro(
            markdown,
            evidence,
            canonical_readme=dense_sections,
            repository_name=repository_name,
        )
        report = grounding_report(markdown, evidence, relations)
        quality = _page_quality_report(
            markdown,
            plan,
            **quality_requirements,
        )
        repaired = False
        if structured_render and dense_sections and not quality["valid"]:
            compacted_plan = _compact_dense_plan(plan, quality)
            if compacted_plan is not plan:
                compacted_plan = _renderable_plan(
                    compacted_plan,
                    evidence,
                    relations,
                )
                compacted_plan = finalize_story_ir(
                    compacted_plan,
                    available_ids=[item.id for item in (*evidence, *relations)],
                )
                compacted_markdown = _fact_plan_markdown(
                    compacted_plan,
                    evidence,
                    relations,
                    overview_context=overview_context,
                    concise_overview=True,
                )
                compacted_markdown = _ensure_cited_intro(
                    compacted_markdown,
                    evidence,
                    canonical_readme=True,
                    repository_name=repository_name,
                )
                compacted_report = grounding_report(
                    compacted_markdown,
                    evidence,
                    relations,
                )
                compacted_quality = _page_quality_report(
                    compacted_markdown,
                    compacted_plan,
                    **quality_requirements,
                )
                if _candidate_score(
                    compacted_report,
                    compacted_quality,
                ) > _candidate_score(report, quality):
                    plan = compacted_plan
                    markdown = compacted_markdown
                    report = compacted_report
                    quality = compacted_quality
                    repaired = True
        logger.debug(
            "wiki page candidate %s: grounding=%s quality=%s",
            meta.get("id"),
            report,
            quality,
        )
        best = (markdown, report, quality)
        if (
            (
                not report["valid"]
                or not quality["valid"]
                or report["promotional_phrases"]
            )
            and not structured_render
            and not model_failed
            and not model_planning_failed
        ):
            style_only = bool(
                report["valid"] and quality["valid"] and report["promotional_phrases"]
            )
            if style_only:
                repaired_markdown = markdown
                remaining_phrases = list(report["promotional_phrases"])
                for _ in range(_MAX_STYLE_REPAIRS):
                    candidate = self._repair_style(
                        repaired_markdown,
                        remaining_phrases,
                    )
                    candidate_report = grounding_report(
                        candidate,
                        evidence,
                        relations,
                    )
                    candidate_phrases = list(candidate_report["promotional_phrases"])
                    if len(candidate_phrases) >= len(remaining_phrases):
                        break
                    repaired_markdown = candidate
                    remaining_phrases = candidate_phrases
                    if not remaining_phrases:
                        break
            else:
                repaired_markdown = self._repair_markdown(
                    markdown,
                    {"grounding": report, "coverage": quality},
                    evidence,
                    relations,
                    plan,
                )
            repaired_markdown = _ensure_cited_intro(
                repaired_markdown,
                evidence,
                canonical_readme=dense_sections,
                repository_name=repository_name,
            )
            repaired = True
            repaired_report = grounding_report(repaired_markdown, evidence, relations)
            if (
                not repaired_report["valid"]
                and repaired_report["citation_coverage"] < 1.0
                and not repaired_report["unknown_citations"]
                and not repaired_report["unknown_files"]
                and not repaired_report["unsupported_identifiers"]
                and not repaired_report["promotional_phrases"]
            ):
                repaired_markdown = _prune_uncited_blocks(repaired_markdown)
                repaired_report = grounding_report(
                    repaired_markdown, evidence, relations
                )
            repaired_markdown = _remove_orphan_headings(repaired_markdown)
            repaired_quality = _page_quality_report(
                repaired_markdown,
                plan,
                **quality_requirements,
            )
            logger.debug(
                "wiki page repaired candidate %s: grounding=%s quality=%s",
                meta.get("id"),
                repaired_report,
                repaired_quality,
            )
            if _candidate_score(repaired_report, repaired_quality) > _candidate_score(
                best[1], best[2]
            ):
                best = (repaired_markdown, repaired_report, repaired_quality)

        fallback_used = any(
            warning.startswith(
                "page plan has no claims that survived source-support admission"
            )
            for warning in plan_warnings
        )
        if not best[1]["valid"] or not best[2]["valid"]:
            fallback = _fact_plan_markdown(
                plan,
                evidence,
                relations,
                overview_context=overview_context,
                concise_overview=dense_sections,
            )
            if fallback:
                fallback_report = grounding_report(fallback, evidence, relations)
                fallback_quality = _page_quality_report(
                    fallback,
                    plan,
                    **quality_requirements,
                )
                if _candidate_score(
                    fallback_report, fallback_quality
                ) > _candidate_score(best[1], best[2]):
                    best = (fallback, fallback_report, fallback_quality)
                    fallback_used = True

        markdown, report, quality = best
        markdown = _remove_orphan_headings(markdown)
        report = grounding_report(markdown, evidence, relations)
        markdown = _ensure_cited_intro(
            markdown,
            evidence,
            canonical_readme=dense_sections,
            repository_name=repository_name,
        )
        report = grounding_report(markdown, evidence, relations)
        quality = _page_quality_report(
            markdown,
            plan,
            **quality_requirements,
        )
        if (
            report["promotional_phrases"]
            and not structured_render
            and not model_failed
            and not model_planning_failed
        ):
            remaining_phrases = list(report["promotional_phrases"])
            for _ in range(_MAX_STYLE_REPAIRS):
                candidate = self._repair_style(markdown, remaining_phrases)
                candidate = _remove_orphan_headings(
                    _ensure_cited_intro(
                        candidate,
                        evidence,
                        canonical_readme=dense_sections,
                        repository_name=repository_name,
                    )
                )
                candidate_report = grounding_report(
                    candidate,
                    evidence,
                    relations,
                )
                candidate_quality = _page_quality_report(
                    candidate,
                    plan,
                    **quality_requirements,
                )
                candidate_phrases = list(candidate_report["promotional_phrases"])
                if (
                    candidate_report["valid"]
                    and candidate_quality["valid"]
                    and len(candidate_phrases) < len(remaining_phrases)
                ):
                    markdown = candidate
                    report = candidate_report
                    quality = candidate_quality
                    remaining_phrases = candidate_phrases
                    repaired = True
                    if not remaining_phrases:
                        break
                else:
                    break

            if report["promotional_phrases"]:
                candidate = remove_promotional_sentences(markdown)
                candidate = _remove_orphan_headings(
                    _ensure_cited_intro(
                        candidate,
                        evidence,
                        canonical_readme=dense_sections,
                        repository_name=repository_name,
                    )
                )
                candidate_report = grounding_report(
                    candidate,
                    evidence,
                    relations,
                )
                candidate_quality = _page_quality_report(
                    candidate,
                    plan,
                    **quality_requirements,
                )
                if (
                    candidate_report["valid"]
                    and candidate_quality["valid"]
                    and len(candidate_report["promotional_phrases"])
                    < len(report["promotional_phrases"])
                ):
                    markdown = candidate
                    report = candidate_report
                    quality = candidate_quality
                    repaired = True
        can_rewrite = bool(
            structured_render and not model_failed and not model_planning_failed
        )

        def render_rewrite(
            problems: Sequence[str],
        ) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, Any]] | None:
            """Rewrite the plan's sentences and render them for comparison."""

            rewritten = self._rewrite_for_readers(
                meta,
                plan,
                problems,
                evidence,
                relations,
                overview=dense_sections,
            )
            if rewritten is None:
                return None
            candidate = _fact_plan_markdown(
                rewritten,
                evidence,
                relations,
                overview_context=overview_context,
                concise_overview=dense_sections,
            )
            candidate = _remove_orphan_headings(candidate)
            candidate = _ensure_cited_intro(
                candidate,
                evidence,
                canonical_readme=dense_sections,
                repository_name=repository_name,
            )
            return (
                rewritten,
                candidate,
                grounding_report(candidate, evidence, relations),
                _page_quality_report(candidate, rewritten, **quality_requirements),
            )

        if (
            can_rewrite
            and quality.get("require_readability")
            and quality.get("readability_failures")
        ):
            attempt = render_rewrite(
                [
                    _READABILITY_PROBLEMS.get(failure, failure)
                    for failure in quality["readability_failures"]
                ]
            )
            if attempt is not None and _candidate_score(
                attempt[2], attempt[3]
            ) > _candidate_score(report, quality):
                plan, markdown, report, quality = attempt
                repaired = True
        linked_markdown = _link_evidence_markers(markdown)
        review_started = perf_counter()
        if self._story_review_enabled:
            self._progress("reviewing", str(meta.get("id") or ""))
        story_review = self._review_story(linked_markdown)
        if (
            can_rewrite
            and story_review is not None
            and reader_review_weak(story_review, overview=dense_sections)
        ):
            # A reviewer's complaint gets one rewrite. The new text is kept only
            # when it still passes every check and the reviewer rates it higher.
            problems = [
                "The reader review found: "
                + (str(story_review.get("notes") or "").strip() or "weak explanation"),
            ]
            if story_review.get("repetition"):
                problems.append("Two sentences say the same thing about the same code.")
            attempt = render_rewrite(problems)
            if attempt is not None and _candidate_score(
                attempt[2], attempt[3]
            ) >= _candidate_score(report, quality):
                candidate_review = self._review_story(
                    _link_evidence_markers(attempt[1])
                )
                if candidate_review is not None and (
                    int(candidate_review.get("score") or 0),
                    not candidate_review.get("repetition"),
                ) > (
                    int(story_review.get("score") or 0),
                    not story_review.get("repetition"),
                ):
                    plan, markdown, report, quality = attempt
                    story_review = candidate_review
                    repaired = True
                    linked_markdown = _link_evidence_markers(markdown)
        claims_dropped: List[Dict[str, str]] = []
        if can_rewrite and self._claim_check_enabled:
            self._progress("checking", str(meta.get("id") or ""))
            trimmed, claims_dropped = self._check_claims(plan, evidence)
            if trimmed is not None:
                candidate = _fact_plan_markdown(
                    trimmed,
                    evidence,
                    relations,
                    overview_context=overview_context,
                    concise_overview=dense_sections,
                )
                candidate = _remove_orphan_headings(candidate)
                candidate = _ensure_cited_intro(
                    candidate,
                    evidence,
                    canonical_readme=dense_sections,
                    repository_name=repository_name,
                )
                candidate_report = grounding_report(candidate, evidence, relations)
                candidate_quality = _page_quality_report(
                    candidate, trimmed, **quality_requirements
                )
                # A shorter true page beats a longer one, as long as it still
                # passes the structural checks.
                if candidate_report["valid"] and candidate_quality["valid"]:
                    plan, markdown, report, quality = (
                        trimmed,
                        candidate,
                        candidate_report,
                        candidate_quality,
                    )
                    linked_markdown = _link_evidence_markers(markdown)
                    repaired = True
                else:
                    claims_dropped = [
                        {**d, "kept": "page checks"} for d in claims_dropped
                    ]
        markdown = linked_markdown
        review_ms = (perf_counter() - review_started) * 1000
        if claims_dropped:
            quality = {**quality, "claims_dropped": claims_dropped}
        if story_review is not None:
            quality = {**quality, "story_review": story_review}
            if not reader_review_valid(story_review, overview=dense_sections):
                quality = {**quality, "valid": False, "reader_review_failed": True}
        blocking_plan_warnings = _blocking_plan_warnings(plan_warnings)
        # Keep the generation label aligned with the public audit.  A readable
        # grounding floor remains useful as a diagnostic, but it must not call
        # a page generated when strict citations or structural integrity fail.
        publishable = bool(
            report["valid"]
            and report.get("grounded", True)
            and quality["valid"]
            and not blocking_plan_warnings
        )
        generated = publishable and not model_failed and not model_planning_failed
        if generated:
            generation_reason = None
        elif model_failed or model_planning_failed:
            generation_reason = "model_unavailable"
        else:
            generation_reason = "quality_guard"

        citations = self._citation_payload(evidence)
        # ``RelationItem`` is a frozen, slotted dataclass and intentionally has
        # no ``__dict__``.  Reuse the canonical evidence serializer so a cold
        # page with graph relations cannot finish an otherwise successful model
        # call and then fail while planning its optional media metadata.
        evidence_payload = evidence_metadata(evidence, relations)
        for payload, relation in zip(
            evidence_payload["relations"], relations, strict=True
        ):
            payload["invoked"] = self._relation_is_invoked(relation)
        total_ms = (perf_counter() - generation_started) * 1000
        generation_metrics = {
            "total_ms": round(total_ms, 1),
            "retrieval_ms": round(retrieval_ms, 1),
            "relation_ms": round(relation_ms, 1),
            "review_ms": round(review_ms, 1),
            **planning_metrics,
        }
        return {
            "id": meta["id"],
            "title": meta.get("title", meta["id"]),
            "markdown": f"# {meta.get('title', '')}\n\n{markdown}"
            + (self._folder_map() if meta.get("id") == "overview" else ""),
            "citations": citations,
            "diagram": "",
            "media_slots": plan_media_slots(
                page_id=str(meta.get("id") or ""),
                title=str(meta.get("title") or meta.get("id") or ""),
                citations=citations,
                architecture=plan.get("architecture"),
                flow=_journey_flow(plan.get("journey")),
                relations=evidence_payload["relations"],
                tier=self._page_tier(str(meta.get("id") or "")),
            ),
            **(
                {"journey": copy.deepcopy(plan.get("journey"))}
                if dense_sections and plan.get("journey")
                else {}
            ),
            **(
                {"architecture": copy.deepcopy(plan.get("architecture"))}
                if dense_sections and plan.get("architecture")
                else {}
            ),
            "story": copy.deepcopy(plan.get("story") or {}),
            "evidence": evidence_payload,
            "generation": {
                "mode": "generated" if generated else "degraded",
                "model": self._model,
                "repaired": repaired,
                "fallback": (
                    "fact_plan" if fallback_used or model_planning_failed else None
                ),
                "renderer": "fact_plan" if structured_render else "narrative",
                "plan_warnings": plan_warnings,
                "reason": generation_reason,
                "metrics": generation_metrics,
                **(
                    {
                        "documents": [
                            item.id
                            for item in evidence
                            if item.kind == DOC_EVIDENCE_KIND
                        ]
                    }
                    if self._doc_evidence
                    else {}
                ),
            },
            "grounding": report,
            "quality": quality,
        }

    # -- the architecture map ---------------------------------------------

    def _architecture_entry(self, scope: Optional[str] = None) -> str:
        suffix = f"architecture/{scope}" if scope else "architecture"
        return self._store_entry_id(suffix, prompt_version=f"arch{ARCH_VERSION}")

    def _latest_architecture_entry(self, scope: Optional[str] = None) -> str:
        """The latest drawing, whatever the commit (see ``cached_architecture``)."""

        identity = f"carry-arch-v1/arch{ARCH_VERSION}/{self._repository_id()}"
        if scope:
            identity += f"/page/{scope}"
        return hashlib.sha256(identity.encode()).hexdigest()

    @staticmethod
    def _architecture_scope(page_id: Optional[str]) -> Optional[str]:
        """The page a drawing is of; the Overview's is the repository's."""

        page_id = str(page_id or "").strip()
        return None if page_id in ("", "overview") else page_id

    def _scope_page(self, page_id: str) -> Dict[str, Any]:
        """The outline page *page_id*, for a drawing of its own code."""

        def find(pages: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            for page in pages:
                if page.get("id") == page_id:
                    return page
                hit = find(page.get("children") or [])
                if hit is not None:
                    return hit
            return None

        page = find(self.outline().get("pages") or [])
        if page is None:
            raise KeyError(f"No page {page_id!r} in this Wiki")
        return page

    def cached_architecture(self, page: Optional[str] = None) -> Optional[dict]:
        """The checked architecture map, if one was drawn.

        The one drawn for this snapshot, else the latest one: a repository's
        parts change far more slowly than its commits, so a drawing is kept
        across them, with the commit it was drawn at (``commit``), until the
        person draws it again.
        """

        if self._store is None:
            return None
        scope = self._architecture_scope(page)
        for entry_id in (
            self._architecture_entry(scope),
            self._latest_architecture_entry(scope),
        ):
            try:
                stored = self._store.read(entry_id)
            except WikiStoreError:
                continue
            data = self._stored_data(stored) if stored is not None else None
            if data:
                return data
        return None

    def write_architecture(
        self,
        runner: Optional[Callable[[str, str], Dict[str, Any]]] = None,
        page: Optional[str] = None,
    ) -> dict:
        """Have the agent draw the architecture, check it, and store it.

        One agent run that reads the repository (read-only tools), answering
        with ``architecture_map.SCHEMA``. ``runner(prompt, repo_dir)`` stands
        in for Claude Code in tests. With ``page`` (other than the Overview)
        it draws that page's own code: the parts inside its folder or file.
        """

        scope = self._architecture_scope(page)

        started = perf_counter()
        entry = self._bundle.entry
        repo_dir = str(getattr(entry, "repo_dir", "") or "")
        repo = str(getattr(entry, "repo", "") or "") or os.path.basename(repo_dir)
        source_reader = getattr(self._bundle, "source_reader", None)
        known = getattr(source_reader, "file_paths", None)
        if known is None:
            known = {s.file for s in self._wb._symbols() if s.file}
        files = sorted(str(f) for f in known)
        file_set = set(files)

        outline = self.outline()
        folders: List[Dict[str, Any]] = []

        def walk(pages: List[Dict[str, Any]]) -> None:
            for page in pages:
                folder = page.get("folder")
                if folder and not page.get("file") and page.get("id") != "overview":
                    folders.append(
                        {
                            "path": folder,
                            "page": page.get("id"),
                            "summary": page.get("summary"),
                            "files": len(page.get("only_files") or []),
                        }
                    )
                walk(page.get("children") or [])

        walk(outline.get("pages") or [])
        folders.sort(key=lambda f: -int(f["files"] or 0))
        try:
            graph = self._bundle.code_graph()
        except Exception:  # noqa: BLE001 - every link is then inferred
            graph = None

        def under(path: str) -> List[str]:
            return [
                f
                for f in files
                if f.startswith(path.rstrip("/") + "/") and is_folder_code(f)
            ]

        def recorded(groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            if graph is None or not groups:
                return []
            from ..web.codemap import build_area_map

            try:
                return build_area_map(
                    graph, groups, repo_dir=repo_dir, source_reader=source_reader
                ).get("links", [])
            except Exception as exc:  # noqa: BLE001 - links stay unverified
                logger.warning("Architecture links not checked: %s", exc)
                return []

        inside: Optional[set] = None
        scope_note: Optional[Dict[str, Any]] = None
        if scope is not None:
            meta = self._scope_page(scope)
            path = str(meta.get("file") or meta.get("folder") or "").strip("/")
            if meta.get("file"):
                inside = {path} & file_set
            elif path:
                inside = set(under(path))
            else:  # a planned chapter: the files it was given
                inside = {
                    str(f)
                    for f in (meta.get("only_files") or meta.get("files") or [])
                    if str(f) in file_set
                }
                path = os.path.commonpath(sorted(inside)) if inside else ""
            if not inside:
                raise ValueError(f"The page {scope!r} has no code of its own to draw")
            title = str(meta.get("title") or path)
            scope_note = {"page": scope, "title": title, "path": path}
            rows = [
                f
                for f in folders
                if f["path"].startswith(path + "/") and f["page"] != scope
            ]
            covered = {f for row in rows for f in under(row["path"])}
            own = []
            for name in sorted(inside - covered):
                try:
                    with open(os.path.join(repo_dir, name), "rb") as handle:
                        own.append((name, handle.read().count(b"\n")))
                except OSError:
                    continue
            own.sort(key=lambda item: -item[1])
            rows += [{"path": f, "lines": n, "summary": ""} for f, n in own[:20]]
            hints = recorded(
                [
                    {
                        "id": row["path"],
                        "title": row["path"],
                        "files": (
                            [row["path"]] if "lines" in row else under(row["path"])
                        ),
                    }
                    for row in rows[:14]
                ]
            )
            prompt = architecture_brief(
                repo, rows, hints, scope={"path": path or ".", "title": title}
            )
        else:
            tops = [f for f in folders if "/" not in f["path"]] or folders[:8]
            hints = recorded(
                [
                    {"id": f["path"], "title": f["path"], "files": under(f["path"])}
                    for f in tops
                ]
            )
            prompt = architecture_brief(repo, folders, hints)
        if runner is not None:
            answer = runner(prompt, repo_dir)
        else:
            answer = self._read_repo(
                prompt, repo_dir, json_schema=ARCHITECTURE_SCHEMA
            )
        spec = answer.get("structured")
        if not isinstance(spec, dict):
            text = str(answer.get("text") or "")
            start, end = text.find("{"), text.rfind("}")
            spec = json.loads(text[start : end + 1]) if start >= 0 else {}

        symbols: Dict[str, List[tuple]] = {}
        for vertex in graph.get_graph().vs if graph is not None else ():
            attrs = vertex.attributes()
            if attrs.get("type") not in {"class", "function", "method"}:
                continue
            label = str(attrs.get("unified_name") or "").rpartition(":")[2]
            line = attrs.get("start_line")
            if label and isinstance(line, int):
                key = re.sub(r"\(\)$", "", label).lower()
                record = (re.sub(r"\(\)$", "", label), attrs.get("file"), line + 1)
                symbols.setdefault(key, []).append(record)
                symbols.setdefault(key.rsplit(".", 1)[-1], []).append(record)

        def find_symbol(name: str, within: List[str]) -> Optional[Dict[str, Any]]:
            key = re.sub(r"\(\)$", "", name.strip().rpartition(":")[2]).lower()
            hits = symbols.get(key) or symbols.get(key.rsplit(".", 1)[-1]) or []
            if not hits:
                return None
            # Only a definition in the component's own files is its own: a
            # third-party library's "Session" is not this repository's.
            inside = [h for h in hits if h[1] in within]
            if not inside:
                return None
            label, file, line = inside[0]
            return {"name": label, "file": file, "line": line}

        def in_scope(path: str) -> bool:
            return inside is None or path in inside

        checked = check_architecture(
            spec,
            is_file=lambda path: path in file_set and in_scope(path),
            files_under=lambda path: [f for f in under(path) if in_scope(f)],
            find_symbol=find_symbol,
        )
        verify_architecture_links(
            checked,
            recorded(
                [
                    {"id": c["id"], "title": c["name"], "files": c["files"]}
                    for c in checked["components"]
                    if c["files"]
                ]
            ),
        )
        by_path = {f["path"]: f["page"] for f in folders}
        for component in checked["components"]:
            component["page"] = next(
                (
                    by_path[prefix]
                    for path in component["paths"]
                    for prefix in _path_prefixes(path)
                    if prefix in by_path
                ),
                None,
            )
            component["files"] = len(component["files"])
        checked.update(
            model=self._model,
            commit=str(getattr(entry, "commit_short", "") or ""),
            seconds=round(perf_counter() - started, 1),
        )
        if scope_note is not None:
            checked["scope"] = scope_note
        if self._store is not None:
            for entry_id in (
                self._architecture_entry(scope),
                self._latest_architecture_entry(scope),
            ):
                try:
                    self._store.publish(
                        entry_id=entry_id,
                        repository_id=self._repository_id(),
                        envelope={"model": self._model, "data": checked},
                    )
                except (WikiStoreError, TypeError, ValueError) as exc:
                    logger.warning("Could not store the architecture map: %s", exc)
        return checked

    # -- pages an agent writes by reading the repository -------------------

    def _explore_page(self, meta: Dict[str, Any]) -> dict:
        """Have the agent read the repository and write *meta*'s page."""

        started = perf_counter()
        page_id = str(meta.get("id") or "")
        entry = self._bundle.entry
        repo_dir = str(getattr(entry, "repo_dir", "") or "")
        repo = str(getattr(entry, "repo", "") or "") or os.path.basename(repo_dir)
        self._progress("writing", page_id)
        failure = None
        ask = self._explore_runner or (
            lambda prompt, folder: self._read_repo(prompt, folder)
        )
        try:
            text = str(ask(page_prompt(meta, repo), repo_dir).get("text") or "")
        except Exception as exc:  # noqa: BLE001 - a degraded page, retried later
            logger.warning("Explore writer failed for %s: %s", page_id, exc)
            text, failure = "", str(exc)
        model_calls = 1

        def line_count(path: str) -> Optional[int]:
            try:
                with open(os.path.join(repo_dir, path), "rb") as handle:
                    return sum(1 for _ in handle)
            except OSError:
                return None

        written = resolve_citations(text, line_count) if text else None
        overview = page_id == "overview"
        # How a page reads is a publication gate (AGENTS.md): a page that
        # fails gets one rewrite by the same agent, told what failed.
        readability = (
            readability_report(written.markdown, overview=overview)
            if written and written.markdown.strip()
            else None
        )
        if readability and readability["readability_failures"]:
            problems = [
                _READABILITY_PROBLEMS.get(f, f)
                for f in readability["readability_failures"]
            ]
            try:
                model_calls += 1
                again = str(
                    ask(revise_prompt(text, problems, repo), repo_dir).get("text")
                    or ""
                )
                rewritten = resolve_citations(again, line_count) if again else None
                if rewritten and rewritten.citations:
                    better = readability_report(rewritten.markdown, overview=overview)
                    if len(better["readability_failures"]) < len(
                        readability["readability_failures"]
                    ):
                        written, readability = rewritten, better
            except Exception as exc:  # noqa: BLE001 - the first draft stands
                logger.warning("Explore rewrite failed for %s: %s", page_id, exc)
        readable = bool(readability and not readability["readability_failures"])
        evidence: List[EvidenceItem] = []
        for cited in written.citations if written else []:
            source = self._wb.source(cited.file, cited.start_line, cited.end_line)
            symbol, kind = self._enclosing_symbol(
                cited.file, cited.start_line, cited.end_line
            )
            evidence.append(
                EvidenceItem(
                    id=cited.id,
                    file=cited.file,
                    start_line=cited.start_line,
                    end_line=cited.end_line,
                    symbol=symbol,
                    kind=kind,
                    content=str((source or {}).get("content") or ""),
                    routes=("agent",),
                )
            )
        ok = bool(written and written.markdown.strip() and evidence)
        # A page that still reads badly is published (a withheld page is
        # worse than an imperfect one) but not called generated.
        generated = ok and readable
        markdown = (
            written.markdown
            if ok
            else (
                f"# {meta.get('title') or page_id}\n\n"
                "_The writer did not finish this page; it is tried again later._\n"
            )
        )
        if ok and page_id == "overview":
            markdown = markdown.rstrip("\n") + self._folder_map()
        total_ms = (perf_counter() - started) * 1000
        page: Dict[str, Any] = {
            "id": page_id,
            "title": meta.get("title", page_id),
            "markdown": markdown,
            "citations": self._citation_payload(evidence),
            "diagram": "",
            "evidence": evidence_metadata(evidence, []),
            "quality": dict(readability or {}),
            "generation": {
                "mode": "generated" if generated else "degraded",
                "model": self._model,
                "renderer": "explore",
                "reason": (
                    None
                    if generated
                    else "quality_guard" if ok else "model_unavailable"
                ),
                "fallback": None,
                "metrics": {
                    "total_ms": round(total_ms, 1),
                    "model_call_ms": round(total_ms, 1),
                    "model_calls": model_calls,
                    "model_failures": 0 if failure is None else 1,
                    "citations_dropped": len(written.dropped) if written else 0,
                },
            },
            "grounding": {
                "valid": ok,
                "grounded": ok,
                "evidence_count": len(evidence),
                "unknown_citations": (written.dropped if written else [])[:20],
            },
        }
        return page

    def _enclosing_symbol(self, file: str, start: int, end: int) -> tuple:
        """The smallest definition holding lines *start*-*end* (1-based)."""

        if file not in self._enclosing:
            spans: List[tuple] = []
            try:
                graph = self._bundle.code_graph()
                vertices = graph.get_graph().vs if graph is not None else ()
            except Exception:  # noqa: BLE001 - the file names the item then
                vertices = ()
            for vertex in vertices:
                attrs = vertex.attributes()
                first, last = attrs.get("start_line"), attrs.get("end_line")
                if (
                    attrs.get("file") == file
                    and attrs.get("type") in {"class", "function", "method"}
                    and isinstance(first, int)
                    and isinstance(last, int)
                ):
                    # The graph counts lines from zero.
                    spans.append(
                        (
                            first + 1,
                            last + 1,
                            str(attrs.get("unified_name") or ""),
                            str(attrs.get("type")),
                        )
                    )
            self._enclosing[file] = spans
        holding = [
            span
            for span in self._enclosing[file]
            if span[0] <= start and end <= span[1]
        ]
        if not holding:
            return file, "file"
        first, last, name, kind = min(holding, key=lambda span: span[1] - span[0])
        return (name if ":" in name else f"{file}:{name}"), kind

    # -- passthrough -------------------------------------------------------

    def source(self, file: str, start: Optional[int] = None, end: Optional[int] = None):
        return self._wb.source(file, start, end)
