# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Deterministic quality reports for generated repository Wiki pages."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from time import perf_counter
from typing import Any, Iterable, List

from ..text_words import word_count
from .evidence import (
    describes_private_entry,
    evidence_matches_claim,
    infer_claim_role,
    interaction_rows,
    is_entry_only_section_title,
    is_interaction_claim,
    is_interaction_list,
    is_internal_wiki_navigation,
    is_journey_list,
    promotional_phrases,
    relation_endpoints_named,
    relation_matches_claim,
)
from .fences import count_code_fences, strip_code_fences
from .store import WikiStore
from .story import story_quality_report
from .visual_ir import page_visual_contract_report

_EVIDENCE_MARKER = re.compile(r"\[((?:E|R|D)\d+)\](?:\([^)]*\))?")
_CATALOG_SENTENCE = re.compile(
    r"^(?:the\s+)?(?:(?:class|function|method)\s+)?`[^`]+`"
    r"(?:\s+(?:class|function|method))?\s+"
    r"(?:builds?|constructs?|converts?|creates?|determines?|executes?|extracts?|"
    r"finds?|formats?|generates?|identifies?|initializes?|loads?|organizes?|"
    r"performs?|queries|ranks?|requires?|retrieves?|returns?|runs?|saves?|"
    r"serializes?|sets?|simplifies?|supports?|utilizes?|visualizes?)\b",
    re.IGNORECASE,
)


_RAW_EVIDENCE_ID = re.compile(r"(?<![\w`\[])\b(?:E|R)\d+\b(?![\w`])")
_SOURCE_FILE_SUBSYSTEM = re.compile(
    r"`?[\w./-]+\.(?:py|go|rs|ts|tsx|js|jsx|c|h|cc|cpp|java|rb|php|cs|"
    r"kt|kts)`?\s+(?:file\s+)?subsystem\b",
    re.IGNORECASE,
)
_REFERENCE_NARRATION = re.compile(
    r"\b(?:as (?:shown|indicated) by|according to) (?:the )?"
    r"(?:reference|relation)|"
    r"`[^`\n]+\.(?:py|pyi|go|rs|ts|tsx|js|jsx|c|h|cc|cpp|hpp|java|rb|php|"
    r"cs|kt|kts|swift|scala):\d+(?:-\d+)?`",
    re.IGNORECASE,
)
_FRAMING_SECTION_TITLES = frozenset({"purpose and scope", "at a glance"})
_PROTECTED_SENTENCE_FRAGMENT = re.compile(
    r"`[^`\n]*`|(?<!\w)'[^'\n]+'(?!\w)|(?<!\w)\"[^\"\n]+\"(?!\w)|"
    r"\b(?:e\.g|i\.e|vs|etc)\.",
    re.IGNORECASE,
)
_SENTENCE_LITERAL_TRANSLATION = str.maketrans(
    {
        ".": "\ue000",
        "!": "\ue001",
        "?": "\ue002",
        "\u3002": "\ue003",
        "\uff01": "\ue004",
        "\uff1f": "\ue005",
    }
)
_SENTENCE_LITERAL_RESTORE = str.maketrans(
    {
        "\ue000": ".",
        "\ue001": "!",
        "\ue002": "?",
        "\ue003": "\u3002",
        "\ue004": "\uff01",
        "\ue005": "\uff1f",
    }
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Chinese and Japanese end a sentence with a full-width stop, question or
# exclamation mark and no space after it; a second mark, closing quote or
# bracket stays with the sentence it closes.
_SENTENCE_END_WITH_FULL_WIDTH = re.compile(
    r"(?<=[.!?])\s+"
    r"|(?<=[\u3002\uff01\uff1f])"
    r"(?![\u3002\uff01\uff1f\u201d\u2019\u300d\u300f\uff09)])\s*"
    r"|(?<=[\u3002\uff01\uff1f][\u201d\u2019\u300d\u300f\uff09)])\s*"
)


def sentence_boundary_count(text: str) -> int:
    """Count prose sentence endings without treating literals as prose.

    Fact-plan claims routinely describe prompts such as ``'Overwrite? (y/N):'``
    or code containing punctuation.  Those literals belong to the surrounding
    sentence; counting their punctuation as another sentence creates an
    impossible repair loop for otherwise valid source-backed claims.
    """

    scrubbed = _PROTECTED_SENTENCE_FRAGMENT.sub(
        lambda match: re.sub(r"[.!?]", "", match.group(0)),
        text or "",
    )
    return len(re.findall(r"[.!?](?=\s|$)", scrubbed))


def _without_internal_wiki_navigation(
    markdown: str,
    *,
    keep_structure: bool = False,
) -> str:
    """Remove navigation-only blocks before measuring explanatory prose.

    ``keep_structure`` retains relation rows and the journey list: they are
    not sentences, but they are content, so section and block counts include
    them while sentence-level measurements do not.
    """

    blocks = re.split(r"\n\s*\n", markdown)

    def is_section_heading(block: str) -> bool:
        return bool(re.fullmatch(r"\s*#{2,6}\s+.+?\s*", block))

    explanatory_blocks: list[str] = []
    for index, block in enumerate(blocks):
        if is_internal_wiki_navigation(block.strip()):
            continue
        # Relation rows are graph structure rendered as a list; measuring
        # them as sentences would count every edge as a "catalog" line.
        if not keep_structure and (
            is_interaction_list(block.strip()) or is_journey_list(block.strip())
        ):
            continue
        if is_section_heading(block):
            section_body: list[str] = []
            for candidate in blocks[index + 1 :]:
                if is_section_heading(candidate):
                    break
                if candidate.strip():
                    section_body.append(candidate)
            # A heading whose entire body is internal navigation is chrome too.
            # Inspect the full section so a navigation list before real prose
            # cannot accidentally erase that prose's heading.
            if section_body and all(
                is_internal_wiki_navigation(candidate.strip())
                or (
                    not keep_structure
                    and (
                        is_interaction_list(candidate.strip())
                        or is_journey_list(candidate.strip())
                    )
                )
                for candidate in section_body
            ):
                continue
        explanatory_blocks.append(block)
    return "\n\n".join(explanatory_blocks)


def _prose_sentences(
    markdown: str, *, min_chars: int = 25, full_width_stops: bool = False
) -> list[str]:
    """Split prose into sentences.

    ``full_width_stops`` also ends a sentence at a Chinese or Japanese stop,
    question or exclamation mark. Only the readability measures ask for it;
    the other checks keep their measured behaviour.
    """

    without_fences = strip_code_fences(_without_internal_wiki_navigation(markdown))
    without_headings = re.sub(
        r"^#{1,6}\s+.*$",
        "",
        without_fences,
        flags=re.MULTILINE,
    )
    protected = _PROTECTED_SENTENCE_FRAGMENT.sub(
        lambda match: match.group(0).translate(_SENTENCE_LITERAL_TRANSLATION),
        without_headings,
    )
    sentences = []
    ends = _SENTENCE_END_WITH_FULL_WIDTH if full_width_stops else _SENTENCE_END
    for sentence in ends.split(protected):
        sentence = sentence.translate(_SENTENCE_LITERAL_RESTORE)
        cleaned = _EVIDENCE_MARKER.sub("", sentence)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        plain = re.sub(r"[`*_[\]()#>-]", "", cleaned).strip()
        if len(plain) >= min_chars:
            sentences.append(cleaned)
    return sentences


def prose_terms(text: str) -> set[str]:
    """Return stable content terms for conservative duplicate detection."""

    stopwords = {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "then",
        "this",
        "through",
        "to",
        "with",
    }
    plain = re.sub(r"\[((?:E|R|D)\d+)\](?:\([^)]*\))?", " ", text)
    plain = re.sub(r"[`*_[\]()#>/-]", " ", plain.lower())
    return {
        token
        for token in re.findall(r"[a-z0-9]+", plain)
        if len(token) > 1 and token not in stopwords
    }


def redundancy_terms(sentence: str) -> set[str]:
    """Normalize light inflections for same-subject redundancy checks."""

    terms = set()
    for token in prose_terms(sentence) - {"also", "function", "method"}:
        if token.endswith("ies") and len(token) > 4:
            token = token[:-3] + "y"
        elif token.endswith("ing") and len(token) > 6:
            token = token[:-3]
        elif token.endswith("ed") and len(token) > 5:
            token = token[:-2]
        elif token.endswith("s") and not token.endswith("ss") and len(token) > 4:
            token = token[:-1]
        terms.add(token)
    return terms


def leading_code_subject(text: str) -> str:
    """Return the first explicit code subject used by a prose block."""

    match = re.match(r"^\s*(?:the\s+)?`([^`\n]+)`", text, re.IGNORECASE)
    if not match:
        return ""
    return re.sub(r"\([^)]*\)$", "", match.group(1)).casefold()


def leading_parallel_subject(text: str) -> str:
    """Return a short subject from a leading ``For ...`` comparison clause."""

    match = re.match(r"^\s*for\s+([a-z][a-z0-9_-]*)\b", text, re.IGNORECASE)
    return match.group(1).casefold() if match else ""


def leading_condition_terms(text: str) -> set[str]:
    """Return normalized terms from a leading conditional clause."""

    match = re.match(
        r"^\s*(?:if|unless|when|while)\s+(.+?)(?:,\s|$)",
        text,
        re.IGNORECASE,
    )
    return redundancy_terms(match.group(1)) if match else set()


def duplicate_prose_blocks(markdown: str) -> List[List[int]]:
    """Find paragraph pairs where one largely restates the other."""

    without_fences = strip_code_fences(_without_internal_wiki_navigation(markdown))
    terms = []
    subjects = []
    identifiers = []
    for raw in re.split(r"\n\s*\n", without_fences):
        block = raw.strip()
        if not block or block.startswith("#"):
            continue
        block_terms = prose_terms(block)
        if len(block_terms) >= 6:
            terms.append(block_terms)
            subjects.append(leading_code_subject(block))
            identifiers.append(
                {
                    re.sub(r"\([^)]*\)$", "", item).casefold()
                    for item in re.findall(r"`([^`\n]+)`", block)
                }
            )

    duplicates: List[List[int]] = []
    for left in range(len(terms)):
        for right in range(left + 1, len(terms)):
            smaller = min(len(terms[left]), len(terms[right]))
            overlap = len(terms[left] & terms[right]) / smaller
            distinct_named_subjects = bool(
                subjects[left] and subjects[right] and subjects[left] != subjects[right]
            )
            named_elaboration = bool(
                (not identifiers[left] and len(identifiers[right]) >= 2)
                or (not identifiers[right] and len(identifiers[left]) >= 2)
            )
            expanded_named_context = bool(
                identifiers[left]
                and identifiers[right]
                and identifiers[left] != identifiers[right]
                and max(len(terms[left]), len(terms[right]))
                >= min(len(terms[left]), len(terms[right])) + 8
            )
            if (
                overlap >= 0.85
                and not distinct_named_subjects
                and not named_elaboration
                and not expanded_named_context
            ):
                duplicates.append([left + 1, right + 1])
    return duplicates


def section_evidence_report(markdown: str) -> dict[str, Any]:
    """Measure whether sections contribute evidence beyond the page intro."""

    without_fences = strip_code_fences(markdown)
    section_matches = list(
        re.finditer(r"^##\s+(.+?)\s*$", without_fences, flags=re.MULTILINE)
    )
    intro_end = section_matches[0].start() if section_matches else len(without_fences)
    intro_evidence = set(_EVIDENCE_MARKER.findall(without_fences[:intro_end]))
    seen = set(intro_evidence)
    evidence_by_section: dict[str, List[str]] = {}
    new_evidence_by_section: dict[str, List[str]] = {}
    sections_without_new_evidence: List[str] = []
    intro_only_sections: List[str] = []

    for index, match in enumerate(section_matches):
        end = (
            section_matches[index + 1].start()
            if index + 1 < len(section_matches)
            else len(without_fences)
        )
        title = match.group(1).strip()
        evidence = set(_EVIDENCE_MARKER.findall(without_fences[match.end() : end]))
        new_evidence = evidence - seen
        evidence_by_section[title] = sorted(evidence)
        new_evidence_by_section[title] = sorted(new_evidence)
        if evidence and not new_evidence:
            sections_without_new_evidence.append(title)
        if intro_evidence and evidence and evidence.issubset(intro_evidence):
            intro_only_sections.append(title)
        # These overview panels frame the page for scanning. Their citations
        # still belong in the report, but they must not make a later detail
        # section look source-stale merely because it expands the same facts.
        if title.casefold() not in _FRAMING_SECTION_TITLES:
            seen.update(evidence)

    return {
        "intro_evidence": sorted(intro_evidence),
        "evidence_by_section": evidence_by_section,
        "new_evidence_by_section": new_evidence_by_section,
        "sections_without_new_evidence": sections_without_new_evidence,
        "intro_only_sections": intro_only_sections,
    }


def section_narrative_report(markdown: str) -> dict[str, Any]:
    """Find sections that substantially restate the intro or an earlier section."""

    without_fences = strip_code_fences(_without_internal_wiki_navigation(markdown))
    section_matches = list(
        re.finditer(r"^##\s+(.+?)\s*$", without_fences, flags=re.MULTILINE)
    )
    intro_end = section_matches[0].start() if section_matches else len(without_fences)
    intro_body = without_fences[:intro_end]
    intro_terms = prose_terms(intro_body)
    intro_subjects = {
        subject
        for sentence in _prose_sentences(intro_body)
        if (subject := leading_code_subject(sentence))
    }
    prior = [("intro", intro_terms, intro_subjects)]
    redundant_sections: List[str] = []
    comparisons: dict[str, dict[str, Any]] = {}

    for index, match in enumerate(section_matches):
        end = (
            section_matches[index + 1].start()
            if index + 1 < len(section_matches)
            else len(without_fences)
        )
        title = match.group(1).strip()
        body = without_fences[match.end() : end]
        terms = prose_terms(body)
        subjects = {
            subject
            for sentence in _prose_sentences(body)
            if (subject := leading_code_subject(sentence))
        }
        best_against = ""
        best_overlap = 0.0
        for prior_title, prior_terms, prior_subjects in prior:
            smaller = min(len(terms), len(prior_terms))
            overlap = len(terms & prior_terms) / smaller if smaller >= 6 else 0.0
            if subjects and prior_subjects and subjects.isdisjoint(prior_subjects):
                overlap = 0.0
            if overlap > best_overlap:
                best_against = prior_title
                best_overlap = overlap
        comparisons[title] = {
            "against": best_against or None,
            "overlap": round(best_overlap, 3),
        }
        if best_overlap >= 0.8:
            redundant_sections.append(title)
        prior.append((title, terms, subjects))

    return {
        "redundant_sections": redundant_sections,
        "section_similarity": comparisons,
    }


def narrative_density_report(markdown: str) -> dict[str, Any]:
    """Detect pages that enumerate isolated symbols instead of explaining a system."""

    sentences = _prose_sentences(markdown)
    interactions = [
        sentence for sentence in sentences if is_interaction_claim(sentence)
    ]
    catalog = [
        sentence
        for sentence in sentences
        if _CATALOG_SENTENCE.search(sentence) and not is_interaction_claim(sentence)
    ]
    ratio = len(catalog) / len(sentences) if sentences else 0.0
    return {
        "narrative_sentence_count": len(sentences),
        "catalog_sentence_count": len(catalog),
        "catalog_sentence_ratio": round(ratio, 3),
        "interaction_sentence_count": len(interactions),
        "catalog_sentences": catalog,
        "interaction_sentences": interactions,
        "narrative_density_valid": not (len(sentences) >= 4 and ratio > 0.65),
    }


def section_synthesis_report(markdown: str) -> dict[str, Any]:
    """Find pages dominated by sections that only inventory local operations."""

    without_fences = strip_code_fences(_without_internal_wiki_navigation(markdown))
    section_matches = list(
        re.finditer(r"^##\s+(.+?)\s*$", without_fences, flags=re.MULTILINE)
    )
    isolated_sections: list[str] = []
    section_details: dict[str, dict[str, int]] = {}
    for index, match in enumerate(section_matches):
        end = (
            section_matches[index + 1].start()
            if index + 1 < len(section_matches)
            else len(without_fences)
        )
        title = match.group(1).strip()
        sentences = _prose_sentences(without_fences[match.end() : end])
        catalog_count = sum(bool(_CATALOG_SENTENCE.search(item)) for item in sentences)
        interaction_count = sum(is_interaction_claim(item) for item in sentences)
        section_details[title] = {
            "sentences": len(sentences),
            "catalog_sentences": catalog_count,
            "interactions": interaction_count,
        }
        if (
            len(sentences) >= 2
            and interaction_count == 0
            and catalog_count * 2 >= len(sentences)
        ):
            isolated_sections.append(title)

    section_count = len(section_matches)
    valid = not (section_count >= 3 and len(isolated_sections) * 2 > section_count)
    return {
        "isolated_catalog_sections": isolated_sections,
        "section_synthesis": section_details,
        "section_synthesis_valid": valid,
    }


def section_sentence_redundancy_report(markdown: str) -> dict[str, Any]:
    """Find near-duplicate explanatory sentences inside one section."""

    without_fences = strip_code_fences(markdown)
    section_matches = list(
        re.finditer(r"^##\s+(.+?)\s*$", without_fences, flags=re.MULTILINE)
    )
    repetitions: list[dict[str, Any]] = []
    for index, match in enumerate(section_matches):
        end = (
            section_matches[index + 1].start()
            if index + 1 < len(section_matches)
            else len(without_fences)
        )
        sentences = _prose_sentences(without_fences[match.end() : end])
        terms = [redundancy_terms(sentence) for sentence in sentences]
        identifiers = [
            {
                re.sub(r"\([^)]*\)$", "", item).casefold()
                for item in re.findall(r"`([^`\n]+)`", sentence)
            }
            for sentence in sentences
        ]
        subjects = [leading_code_subject(sentence) for sentence in sentences]
        parallel_subjects = [
            leading_parallel_subject(sentence) for sentence in sentences
        ]
        interactions = [is_interaction_claim(sentence) for sentence in sentences]
        conditional_terms = [
            leading_condition_terms(sentence) for sentence in sentences
        ]
        conditional_negations = [
            bool(item & {"invalid", "never", "no", "not", "without"})
            for item in conditional_terms
        ]
        for left in range(len(sentences)):
            for right in range(left + 1, len(sentences)):
                smaller = min(len(terms[left]), len(terms[right]))
                overlap = (
                    len(terms[left] & terms[right]) / smaller if smaller >= 5 else 0.0
                )
                distinct_handoffs = bool(
                    is_interaction_claim(sentences[left])
                    and is_interaction_claim(sentences[right])
                    and len(identifiers[left]) >= 2
                    and len(identifiers[right]) >= 2
                    and identifiers[left] != identifiers[right]
                )
                distinct_named_subjects = bool(
                    subjects[left]
                    and subjects[right]
                    and subjects[left] != subjects[right]
                )
                distinct_parallel_subjects = bool(
                    parallel_subjects[left]
                    and parallel_subjects[right]
                    and parallel_subjects[left] != parallel_subjects[right]
                )
                distinct_code_subjects = bool(
                    identifiers[left]
                    and identifiers[right]
                    and identifiers[left].isdisjoint(identifiers[right])
                )
                distinct_named_details = bool(
                    identifiers[left]
                    and identifiers[right]
                    and len(identifiers[left] ^ identifiers[right]) >= 2
                )
                named_sentence_elaboration = bool(
                    (
                        not identifiers[left]
                        and identifiers[right]
                        and len(terms[right]) >= len(terms[left]) + 4
                    )
                    or (
                        not identifiers[right]
                        and identifiers[left]
                        and len(terms[left]) >= len(terms[right]) + 4
                    )
                )
                # A handoff and a local responsibility can legitimately name
                # the same subject and data. Treating their shared vocabulary
                # as a duplicate rejects useful workflow prose such as "calls
                # print_file_ranges" followed by how diff ranges are built.
                distinct_claim_kinds = interactions[left] != interactions[right]
                distinct_conditional_kinds = bool(conditional_terms[left]) != bool(
                    conditional_terms[right]
                )
                distinct_conditional_branches = bool(
                    conditional_terms[left]
                    and conditional_terms[right]
                    and (
                        len(conditional_terms[left] ^ conditional_terms[right]) >= 2
                        or conditional_negations[left] != conditional_negations[right]
                    )
                )
                if (
                    overlap >= 0.7
                    and not distinct_handoffs
                    and not distinct_named_subjects
                    and not distinct_parallel_subjects
                    and not distinct_code_subjects
                    and not distinct_named_details
                    and not named_sentence_elaboration
                    and not distinct_claim_kinds
                    and not distinct_conditional_kinds
                    and not distinct_conditional_branches
                ):
                    repetitions.append(
                        {
                            "section": match.group(1).strip(),
                            "left": sentences[left],
                            "right": sentences[right],
                            "overlap": round(overlap, 3),
                        }
                    )
    return {
        "redundant_sentence_pairs": repetitions,
        "sentence_redundancy_valid": not repetitions,
    }


def prose_integrity_report(markdown: str) -> dict[str, Any]:
    """Detect prose artifacts that should never reach a published Wiki page."""

    without_citations = _EVIDENCE_MARKER.sub("", markdown)
    citation_only_blocks = []
    for raw in re.split(r"\n\s*\n", markdown):
        if not _EVIDENCE_MARKER.search(raw):
            continue
        plain = _EVIDENCE_MARKER.sub("", raw)
        plain = re.sub(r"[`*_[\]()#>-]", " ", plain)
        if not re.sub(r"\s+", " ", plain).strip():
            citation_only_blocks.append(raw.strip())
    narrated_ids = sorted(
        set(_RAW_EVIDENCE_ID.findall(strip_code_fences(without_citations)))
    )
    private_entries = [
        sentence
        for sentence in _prose_sentences(without_citations)
        if describes_private_entry(sentence)
    ]
    section_matches = list(
        re.finditer(r"^##\s+(.+?)\s*$", without_citations, flags=re.MULTILINE)
    )
    for index, match in enumerate(section_matches):
        if not is_entry_only_section_title(match.group(1)):
            continue
        end = (
            section_matches[index + 1].start()
            if index + 1 < len(section_matches)
            else len(without_citations)
        )
        for sentence in _prose_sentences(without_citations[match.end() : end]):
            if (
                not is_interaction_claim(sentence)
                and describes_private_entry(sentence, role="entry")
                and sentence not in private_entries
            ):
                private_entries.append(sentence)
    file_subsystems = [
        sentence
        for sentence in _prose_sentences(without_citations)
        if _SOURCE_FILE_SUBSYSTEM.search(sentence)
    ]
    reference_narration = [
        sentence
        for sentence in _prose_sentences(without_citations)
        if _REFERENCE_NARRATION.search(sentence)
    ]
    return {
        "citation_only_blocks": citation_only_blocks,
        "narrated_evidence_ids": narrated_ids,
        "private_entry_sentences": private_entries,
        "file_subsystem_sentences": file_subsystems,
        "reference_narration_sentences": reference_narration,
        "prose_integrity_valid": not (
            citation_only_blocks
            or narrated_ids
            or private_entries
            or file_subsystems
            or reference_narration
        ),
    }


def plan_narrative_report(
    plan: dict[str, Any],
    *,
    require_relation_backing: bool = False,
    relations: Iterable[Any] = (),
    evidence_items: Iterable[Any] = (),
) -> dict[str, Any]:
    """Summarize the semantic roles admitted by a structured fact plan."""

    claims = [
        claim
        for section in plan.get("sections") or []
        for claim in section.get("claims") or []
    ]
    roles: dict[str, int] = {}
    supported_interactions = 0
    invalid_flow_claims: list[str] = []
    invalid_source_claims: list[str] = []
    private_entry_claims: list[str] = []
    multi_sentence_claims: list[str] = []
    relations_by_id = {
        str(getattr(item, "id", "")): item
        for item in relations
        if str(getattr(item, "id", ""))
    }
    evidence_by_id = {
        str(getattr(item, "id", "")): item
        for item in evidence_items
        if str(getattr(item, "id", ""))
    }
    for claim in claims:
        statement = str(claim.get("statement") or "")
        if sentence_boundary_count(statement) > 1:
            multi_sentence_claims.append(statement)
        role = str(claim.get("role") or infer_claim_role(statement))
        roles[role] = roles.get(role, 0) + 1
        evidence = [str(item) for item in claim.get("evidence") or []]
        if role == "flow":
            explicit = is_interaction_claim(statement)
            cited_relations = [
                relations_by_id[item] for item in evidence if item in relations_by_id
            ]
            cited_evidence = [
                evidence_by_id[item] for item in evidence if item in evidence_by_id
            ]
            relation_backed = any(item.startswith("R") for item in evidence)
            relation_stated = (
                any(relation_matches_claim(statement, item) for item in cited_relations)
                if relations_by_id
                else relation_backed
            )
            source_stated = any(
                evidence_matches_claim(statement, item) for item in cited_evidence
            )
            known_relation_pair = any(
                relation_endpoints_named(statement, item)
                for item in relations_by_id.values()
            )
            support_catalog_available = bool(relations_by_id or evidence_by_id)
            if support_catalog_available:
                supported = explicit and (
                    (relation_backed and relation_stated)
                    or (
                        not relation_backed
                        and source_stated
                        and (not require_relation_backing or not known_relation_pair)
                    )
                )
            else:
                supported = explicit and (
                    not require_relation_backing or relation_backed
                )
            if supported:
                supported_interactions += 1
            else:
                invalid_flow_claims.append(statement)
        elif not any(item.startswith("E") for item in evidence):
            invalid_source_claims.append(statement)
        if describes_private_entry(statement, role=role):
            private_entry_claims.append(statement)

    thesis = plan.get("thesis") or {}
    thesis_evidence = (
        list(thesis.get("evidence") or []) if isinstance(thesis, dict) else []
    )
    thesis_statement = (
        str(thesis.get("statement") or "") if isinstance(thesis, dict) else ""
    )
    thesis_sentence_count = sentence_boundary_count(thesis_statement)
    thesis_grounded = bool(
        isinstance(thesis, dict)
        and thesis_statement.strip()
        and any(str(item).startswith("E") for item in thesis_evidence)
    )
    component_claims = roles.get("component", 0)
    component_ratio = component_claims / len(claims) if claims else 0.0
    component_dominated = bool(
        len(claims) >= 4 and component_ratio > 0.65 and supported_interactions == 0
    )
    return {
        "claim_roles": roles,
        "supported_interaction_claims": supported_interactions,
        "invalid_flow_claims": invalid_flow_claims,
        "invalid_source_claims": invalid_source_claims,
        "private_entry_claims": private_entry_claims,
        "multi_sentence_claims": multi_sentence_claims,
        "thesis_sentence_count": thesis_sentence_count,
        "component_claim_ratio": round(component_ratio, 3),
        "component_dominated": component_dominated,
        "plan_role_integrity_valid": not (
            invalid_flow_claims
            or invalid_source_claims
            or private_entry_claims
            or multi_sentence_claims
            or thesis_sentence_count > 1
        ),
        "thesis_grounded": thesis_grounded,
    }


# Readability gates, calibrated on 108 published pages of four prepared Wikis.
# A limit marks prose nobody wants to read, not a house style: most of those
# pages sat inside the ratio limits, while 97 carried the template headings and
# 75 opened on a code identifier.
READABILITY_MAX_CODE_SPANS_PER_100_WORDS = 15.0
READABILITY_MAX_CODE_LED_RATIO = 0.6
READABILITY_MIN_PLAIN_SENTENCE_RATIO = 0.15
READABILITY_MAX_SENTENCE_WORDS = 45
READABILITY_MAX_WORDS_OVERVIEW = 450
READABILITY_MAX_WORDS_PAGE = 800
# The shortest of those pages had 87 words. A page below this says nothing; an
# empty model reply otherwise leaves one sentence that passes every ratio.
READABILITY_MIN_WORDS = 40
# Ratios say little about a page of two or three sentences.
_READABILITY_MIN_SENTENCES_FOR_RATIOS = 4
READER_REVIEW_MIN_SCORE_OVERVIEW = 3
READER_REVIEW_MIN_SCORE_PAGE = 4

_TEMPLATE_SECTION_TITLES = _FRAMING_SECTION_TITLES
_READER_QUESTION_CALLOUT = re.compile(
    r"^>\s*\*\*Reader question:\*\*", flags=re.MULTILINE
)
_CODE_SPAN = re.compile(r"`[^`\n]+`")
_LEADING_MARKUP = re.compile(r"^[\s*_>#-]+")
# A sentence opening this way needs one before it to make sense.
LEANS_ON_EARLIER_SENTENCE = re.compile(
    r"^(?:it|its|they|their|these|those|also|then|next|however|instead)\b",
    re.IGNORECASE,
)


def _starts_with_code(sentence: str) -> bool:
    return _LEADING_MARKUP.sub("", sentence).startswith("`")


def readability_report(markdown: str, *, overview: bool = False) -> dict[str, Any]:
    """Measure whether a person would keep reading a page.

    Returns the measurements, the names of the failed limits in
    ``readability_failures``, and ``readability_valid``. Code excerpts, tables,
    relation rows, journey lists and navigation are not prose and are not
    measured. The opening must lead with what the code does and make sense on
    its own: it never begins with a pronoun, an Overview's first sentence has no
    code at all, and any other page's does not begin with an identifier.
    """

    body = re.sub(r"^#\s+.*$", "", markdown, count=1, flags=re.MULTILINE)
    template_sections = [
        title.strip()
        for title in re.findall(r"^#{2,6}\s+(.+?)\s*$", body, flags=re.MULTILINE)
        if title.strip().casefold() in _TEMPLATE_SECTION_TITLES
    ]
    question_callout = bool(_READER_QUESTION_CALLOUT.search(body))
    measured = re.sub(r"^\s*(?:>|\|).*$", "", body, flags=re.MULTILINE)
    # A transition is an italic line of its own. Left wrapped, its closing
    # asterisk hides the sentence end and it reads as one long sentence with the
    # paragraph below.
    measured = re.sub(r"^\*([^*\n]+)\*(?=\s|$)", r"\1", measured, flags=re.MULTILINE)
    # The other checks skip short fragments, but here a short sentence still
    # counts towards length and can be the opening a reader sees first.
    sentences = _prose_sentences(measured, min_chars=1, full_width_stops=True)
    first_section = re.search(r"^##\s+\S", measured, flags=re.MULTILINE)
    intro = measured[: first_section.start()] if first_section else measured
    intro_sentences = _prose_sentences(intro, min_chars=1, full_width_stops=True)
    opening = (intro_sentences or sentences or [""])[0]

    code_spans = 0
    words = 0
    code_led = 0
    plain = 0
    longest = 0
    for sentence in sentences:
        spans = len(_CODE_SPAN.findall(sentence))
        # Chinese and Japanese prose has no spaces between words; see
        # ``word_count``. Without it a Chinese page read as a few dozen words,
        # so its code spans looked dense and a short Overview looked empty.
        count = word_count(_CODE_SPAN.sub("x", sentence))
        code_spans += spans
        words += count
        code_led += int(_starts_with_code(sentence))
        plain += int(not spans)
        longest = max(longest, count)
    total = len(sentences)
    density = round(100 * code_spans / words, 1) if words else 0.0
    led_ratio = round(code_led / total, 2) if total else 0.0
    plain_ratio = round(plain / total, 2) if total else 0.0
    opening_plain = (
        bool(opening)
        and not LEANS_ON_EARLIER_SENTENCE.match(_LEADING_MARKUP.sub("", opening))
        and ("`" not in opening if overview else not _starts_with_code(opening))
    )
    word_limit = (
        READABILITY_MAX_WORDS_OVERVIEW if overview else READABILITY_MAX_WORDS_PAGE
    )

    failures = []
    if template_sections:
        failures.append("template_sections")
    if question_callout:
        failures.append("reader_question_callout")
    if not opening_plain:
        failures.append("opening_not_plain")
    if longest > READABILITY_MAX_SENTENCE_WORDS:
        failures.append("sentence_too_long")
    if words > word_limit:
        failures.append("page_too_long")
    # An Overview's numbered main path is content too, though not measured prose.
    has_main_path = any(is_journey_list(block.strip()) for block in body.split("\n\n"))
    if words < READABILITY_MIN_WORDS and not (overview and has_main_path):
        failures.append("too_little_prose")
    if total >= _READABILITY_MIN_SENTENCES_FOR_RATIOS:
        if density > READABILITY_MAX_CODE_SPANS_PER_100_WORDS:
            failures.append("code_density")
        if led_ratio > READABILITY_MAX_CODE_LED_RATIO:
            failures.append("code_led_sentences")
        if plain_ratio < READABILITY_MIN_PLAIN_SENTENCE_RATIO:
            failures.append("too_few_plain_sentences")
    return {
        "readability_valid": not failures,
        "readability_failures": failures,
        "template_sections": template_sections,
        "opening_sentence": opening[:300],
        "opening_plain": opening_plain,
        "prose_words": words,
        "code_spans_per_100_words": density,
        "code_led_sentence_ratio": led_ratio,
        "plain_sentence_ratio": plain_ratio,
        "longest_sentence_words": longest,
    }


def _reader_review_score(review: Mapping[str, Any]) -> int:
    try:
        return int(review.get("score") or 0)
    except (TypeError, ValueError):
        return 0


def reader_review_weak(
    review: Mapping[str, Any] | None,
    *,
    overview: bool = False,
) -> bool:
    """Return whether a reader review's complaints justify one rewrite."""

    if not isinstance(review, Mapping):
        return False
    floor = (
        READER_REVIEW_MIN_SCORE_OVERVIEW if overview else READER_REVIEW_MIN_SCORE_PAGE
    )
    return bool(
        _reader_review_score(review) < floor
        or review.get("jargon")
        or review.get("repetition")
    )


def reader_review_valid(
    review: Mapping[str, Any] | None,
    *,
    overview: bool = False,
) -> bool:
    """Apply the reader rubric's floor; a missing review blocks nothing.

    The model reviewer can be unavailable, and deterministic checks must hold
    without it. It never withholds an Overview: its questions about failure
    cases rarely fit a landing page, and without that page a reader has no way
    in. Jargon and repetition flags earn a rewrite but are too noisy to block on.
    """

    if overview or not isinstance(review, Mapping):
        return True
    return _reader_review_score(review) >= READER_REVIEW_MIN_SCORE_PAGE


def page_quality_report(
    markdown: str,
    plan: dict[str, Any],
    *,
    require_dense_sections: bool = False,
    require_cited_intro: bool = False,
    require_narrative_novelty: bool = False,
    require_narrative_density: bool = False,
    require_interaction: bool = False,
    require_grounded_thesis: bool = False,
    require_story: bool = False,
    require_readability: bool = False,
    readability_overview: bool = False,
    minimum_source_evidence: int = 0,
    maximum_planned_sections: int | None = None,
    maximum_planned_claims: int | None = None,
    maximum_claims_per_section: int | None = None,
    maximum_code_fences: int | None = None,
    required_claim_roles: Iterable[str] = (),
    relations: Iterable[Any] = (),
    evidence_items: Iterable[Any] = (),
) -> dict[str, Any]:
    """Measure whether a page represents its supported fact plan."""

    without_fences = strip_code_fences(
        _without_internal_wiki_navigation(markdown, keep_structure=True)
    )
    rendered_sections = len(
        re.findall(r"^#{2,6}\s+\S", without_fences, flags=re.MULTILINE)
    )
    substantive_blocks = 0
    for raw in re.split(r"\n\s*\n", without_fences):
        block = raw.strip()
        if block and not block.startswith("#"):
            plain = re.sub(r"[`*_[\]()#>-]", "", block).strip()
            if len(plain) >= 40:
                substantive_blocks += 1

    sections = plan.get("sections") or []
    section_claim_counts = [
        len([claim for claim in section.get("claims") or [] if claim.get("evidence")])
        for section in sections
    ]
    claims = [
        claim
        for section in sections
        for claim in section.get("claims") or []
        if claim.get("evidence")
    ]
    # Markers inside relation rows count: a flow claim whose edge is rendered
    # as a row is represented on the page even though it is not a sentence.
    cited = set(_EVIDENCE_MARKER.findall(strip_code_fences(markdown)))
    covered_claims = sum(
        1 for claim in claims if cited.intersection(claim.get("evidence") or [])
    )
    claim_coverage = covered_claims / len(claims) if claims else 0.0
    # How many sections say *why*: reported, not gated, because the evidence
    # may genuinely state no reason.
    rationale_claim_count = sum(
        1 for claim in claims if str(claim.get("role") or "") == "rationale"
    )
    sections_with_rationale = sum(
        1
        for section in sections
        if any(
            str(claim.get("role") or "") == "rationale"
            for claim in section.get("claims") or []
            if claim.get("evidence")
        )
    )
    duplicate_blocks = duplicate_prose_blocks(markdown)
    evidence_report = section_evidence_report(markdown)
    narrative_report = section_narrative_report(markdown)
    density_report = narrative_density_report(markdown)
    synthesis_report = section_synthesis_report(markdown)
    sentence_report = section_sentence_redundancy_report(markdown)
    integrity_report = prose_integrity_report(markdown)
    plan_report = plan_narrative_report(
        plan,
        require_relation_backing=require_interaction,
        relations=relations,
        evidence_items=evidence_items,
    )
    story_report = story_quality_report(plan)
    reading_report = readability_report(markdown, overview=readability_overview)
    # Relation rows are the rendered form of graph edges; a page that shows
    # its handoffs as rows has explained an interaction as surely as one that
    # narrates it.
    interaction_row_count = len(interaction_rows(markdown))
    reader_question_match = re.search(
        r"^>\s*\*\*Reader question:\*\*[^\n]+$",
        without_fences,
        flags=re.MULTILINE,
    )
    reader_question_rendered = bool(
        reader_question_match
        and reader_question_match.group(0).count("?") == 1
        and _EVIDENCE_MARKER.search(reader_question_match.group(0))
    )
    first_section = re.search(r"^##\s+\S", without_fences, flags=re.MULTILINE)
    intro_body = without_fences[: first_section.start()] if first_section else ""
    intro_plain = re.sub(r"^#\s+.*$", "", intro_body, flags=re.MULTILINE)
    intro_plain = re.sub(r"\[(?:E|R|D)\d+\](?:\([^)]*\))?", " ", intro_plain)
    intro_plain = re.sub(r"[`*_[\]()#>-]", " ", intro_plain)
    intro_plain = re.sub(r"\s+", " ", intro_plain).strip()
    cited_intro = bool(evidence_report["intro_evidence"]) and len(intro_plain) >= 40
    source_evidence_count = len({item for item in cited if str(item).startswith("E")})
    required_roles = tuple(dict.fromkeys(str(role) for role in required_claim_roles))
    missing_claim_roles = [
        role for role in required_roles if not plan_report["claim_roles"].get(role)
    ]
    code_fence_count = count_code_fences(markdown)
    overfull_sections = [
        str(section.get("title") or "untitled")
        for section, count in zip(sections, section_claim_counts, strict=True)
        if maximum_claims_per_section is not None and count > maximum_claims_per_section
    ]
    editorial_budget_valid = bool(
        (maximum_planned_sections is None or len(sections) <= maximum_planned_sections)
        and (maximum_planned_claims is None or len(claims) <= maximum_planned_claims)
        and not overfull_sections
        and (maximum_code_fences is None or code_fence_count <= maximum_code_fences)
    )
    thin_sections = []
    if require_dense_sections:
        section_matches = list(
            re.finditer(r"^##\s+(.+?)\s*$", without_fences, flags=re.MULTILINE)
        )
        for index, match in enumerate(section_matches):
            end = (
                section_matches[index + 1].start()
                if index + 1 < len(section_matches)
                else len(without_fences)
            )
            body = without_fences[match.end() : end]
            plain = re.sub(r"\[(?:E|R|D)\d+\](?:\([^)]*\))?", " ", body)
            plain = re.sub(r"[`*_[\]()#>-]", " ", plain)
            plain = re.sub(r"\s+", " ", plain).strip()
            # Recorded relation rows are content a reader can follow, even with
            # no sentence around them.
            if len(plain) < 60 and not interaction_rows(body):
                thin_sections.append(match.group(1).strip())
    required_sections = 2 if require_dense_sections else min(3, len(sections))
    required_blocks = required_sections + int(require_cited_intro)
    valid = (
        bool(sections)
        and rendered_sections >= required_sections
        and substantive_blocks >= required_blocks
        and claim_coverage >= 0.6
        and not duplicate_blocks
        and not thin_sections
        and (not require_cited_intro or cited_intro)
        and integrity_report["prose_integrity_valid"]
        and sentence_report["sentence_redundancy_valid"]
        and plan_report["plan_role_integrity_valid"]
        and (not require_grounded_thesis or plan_report["thesis_grounded"])
        and (not require_story or story_report["story_valid"])
        and (not require_readability or reading_report["readability_valid"])
        and source_evidence_count >= minimum_source_evidence
        and not missing_claim_roles
        and editorial_budget_valid
        and (
            not require_interaction
            or (
                plan_report["supported_interaction_claims"] >= 1
                and (
                    density_report["interaction_sentence_count"] >= 1
                    or interaction_row_count >= 1
                )
            )
        )
    )
    # These density and novelty heuristics are advice for operators and the
    # model-judged review. The measured limits in ``readability_report`` are
    # what decide whether a grounded page reads well enough to publish.
    narrative_advisories = []
    if require_narrative_novelty and narrative_report["redundant_sections"]:
        narrative_advisories.append(
            "sections restate the intro or an earlier section: "
            + ", ".join(narrative_report["redundant_sections"])
        )
    if require_narrative_density and not density_report["narrative_density_valid"]:
        narrative_advisories.append("prose reads as a symbol catalog")
    if require_narrative_density and not synthesis_report["section_synthesis_valid"]:
        narrative_advisories.append("most sections list facts without an interaction")
    if require_dense_sections and plan_report["component_dominated"]:
        narrative_advisories.append("plan is dominated by component claims")
    return {
        "valid": valid,
        "narrative_advisories": narrative_advisories,
        "interaction_row_count": interaction_row_count,
        "rationale_claim_count": rationale_claim_count,
        "sections_with_rationale": sections_with_rationale,
        "planned_sections": len(sections),
        "required_sections": required_sections,
        "rendered_sections": rendered_sections,
        "substantive_blocks": substantive_blocks,
        "required_blocks": required_blocks,
        "covered_claims": covered_claims,
        "planned_claims": len(claims),
        "claim_coverage": round(claim_coverage, 3),
        "duplicate_blocks": duplicate_blocks,
        "thin_sections": thin_sections,
        "cited_intro": cited_intro,
        "require_cited_intro": require_cited_intro,
        "require_narrative_novelty": require_narrative_novelty,
        "require_narrative_density": require_narrative_density,
        "require_interaction": require_interaction,
        "require_grounded_thesis": require_grounded_thesis,
        "require_story": require_story,
        "require_readability": require_readability,
        "reader_question_rendered": reader_question_rendered,
        "minimum_source_evidence": minimum_source_evidence,
        "source_evidence_count": source_evidence_count,
        "maximum_planned_sections": maximum_planned_sections,
        "maximum_planned_claims": maximum_planned_claims,
        "maximum_claims_per_section": maximum_claims_per_section,
        "maximum_code_fences": maximum_code_fences,
        "section_claim_counts": section_claim_counts,
        "overfull_sections": overfull_sections,
        "code_fence_count": code_fence_count,
        "editorial_budget_valid": editorial_budget_valid,
        "required_claim_roles": list(required_roles),
        "missing_claim_roles": missing_claim_roles,
        **evidence_report,
        **narrative_report,
        **density_report,
        **synthesis_report,
        **sentence_report,
        **integrity_report,
        **plan_report,
        **story_report,
        **reading_report,
    }


def audit_page(page: dict[str, Any]) -> dict[str, Any]:
    """Audit one serialized page, including pages produced by older prompts."""

    markdown = str(page.get("markdown") or "")
    grounding = page.get("grounding") or {}
    quality = page.get("quality") or {}
    generation = page.get("generation") or {}
    computed_visual = page_visual_contract_report(page)
    serialized_visual = page.get("visual_quality") or {}
    visual_contract_valid = bool(computed_visual["valid"]) and bool(
        serialized_visual.get("valid", True)
    )
    visual_required = bool(serialized_visual.get("required"))
    visual_ready = bool(
        not visual_required
        and visual_contract_valid
        or visual_contract_valid
        and serialized_visual.get("publication_ready") is True
    )
    serialized_evidence = page.get("evidence") or {}
    relation_count = len(serialized_evidence.get("relations") or [])
    evidence_count = len(serialized_evidence.get("items") or [])
    evidence = section_evidence_report(markdown)
    narrative = section_narrative_report(markdown)
    density = narrative_density_report(markdown)
    synthesis = section_synthesis_report(markdown)
    sentences = section_sentence_redundancy_report(markdown)
    integrity = prose_integrity_report(markdown)
    duplicate_blocks = duplicate_prose_blocks(markdown)
    grounding_valid = bool(grounding.get("valid"))
    # Praise in prose is a style problem; the word in a quoted excerpt is not.
    current_promotional_phrases = promotional_phrases(strip_code_fences(markdown))
    style_valid = not current_promotional_phrases
    reader_question_match = re.search(
        r"^>\s*\*\*Reader question:\*\*[^\n]+$",
        markdown,
        flags=re.MULTILINE,
    )
    reader_question_rendered = bool(
        reader_question_match
        and reader_question_match.group(0).count("?") == 1
        and _EVIDENCE_MARKER.search(reader_question_match.group(0))
    )
    require_story = bool(quality.get("require_story"))
    story_payload = page.get("story") if isinstance(page.get("story"), dict) else {}
    story_question = (story_payload or {}).get("reader_question") or {}
    story_question_present = bool(
        isinstance(story_question, dict)
        and str(story_question.get("statement") or "").strip()
    )
    if "valid" in quality:
        # A page generated before the callout was retired still has to show
        # the question its story planned; a newer page plans none for readers.
        structural_valid = bool(
            quality.get("valid")
            and (
                bool(quality.get("require_readability"))
                or not require_story
                or reader_question_rendered
                or not story_question_present
            )
        )
    else:
        structural_valid = bool(
            int(quality.get("rendered_sections") or 0)
            >= int(quality.get("required_sections") or 1)
            and int(quality.get("substantive_blocks") or 0)
            >= int(quality.get("required_blocks") or 1)
            and float(quality.get("claim_coverage") or 0.0) >= 0.6
            and not quality.get("thin_sections")
            and not duplicate_blocks
        )
    require_novelty = page.get("id") == "overview"
    reading = readability_report(markdown, overview=require_novelty)
    # Older cached pages are reported but not failed: they predate the limits
    # and are replaced when the page prompt version changes.
    require_readability = bool(quality.get("require_readability"))
    review_valid = reader_review_valid(
        quality.get("story_review"),
        overview=require_novelty,
    )
    readability_ready = not require_readability or bool(
        reading["readability_valid"] and review_valid
    )
    require_interaction = (
        bool(quality.get("require_interaction"))
        if "require_interaction" in quality
        else bool(relation_count and evidence_count >= 2)
    )
    interaction_valid = (
        not require_interaction or density["interaction_sentence_count"] >= 1
    )
    # Prose integrity and intra-section repetition are defects; density,
    # synthesis, novelty, and interaction counts are advice (see
    # ``page_quality_report``), reported but not gating.
    narrative_valid = (
        sentences["sentence_redundancy_valid"]
        and integrity["prose_integrity_valid"]
        and not duplicate_blocks
    )
    narrative_advisory = not (
        density["narrative_density_valid"]
        and synthesis["section_synthesis_valid"]
        and interaction_valid
        and (not require_novelty or not narrative["redundant_sections"])
    )
    return {
        "id": page.get("id"),
        "title": page.get("title"),
        "publishable": (
            grounding_valid
            and style_valid
            and structural_valid
            and narrative_valid
            and visual_contract_valid
            and visual_ready
            and readability_ready
        ),
        "readability_ready": readability_ready,
        "reader_review_valid": review_valid,
        "require_readability": require_readability,
        "grounding_valid": grounding_valid,
        "style_valid": style_valid,
        "promotional_phrases": current_promotional_phrases,
        "structural_valid": structural_valid,
        "reader_question_rendered": reader_question_rendered,
        "require_story": require_story,
        "narrative_valid": narrative_valid,
        "narrative_advisory": narrative_advisory,
        "visual_contract_valid": visual_contract_valid,
        "visual_required": visual_required,
        "visual_ready": visual_ready,
        "visual_errors": list(serialized_visual.get("errors") or ()),
        "interaction_valid": interaction_valid,
        "require_interaction": require_interaction,
        "citation_coverage": float(grounding.get("citation_coverage") or 0.0),
        "claim_coverage": float(quality.get("claim_coverage") or 0.0),
        "repaired": bool(generation.get("repaired")),
        "fallback": generation.get("fallback"),
        "generation_mode": generation.get("mode"),
        "markdown_chars": len(markdown),
        "duplicate_blocks": duplicate_blocks,
        **evidence,
        **narrative,
        **density,
        **synthesis,
        **sentences,
        **integrity,
        **reading,
    }


def summarize_page_audits(pages: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate deterministic quality gates over serialized Wiki pages."""

    details = [audit_page(page) for page in pages]
    count = len(details)
    return {
        "pages": count,
        "publishable": sum(bool(item["publishable"]) for item in details),
        "grounding_valid": sum(bool(item["grounding_valid"]) for item in details),
        "structural_valid": sum(bool(item["structural_valid"]) for item in details),
        "narrative_valid": sum(bool(item["narrative_valid"]) for item in details),
        "readability_ready": sum(bool(item["readability_ready"]) for item in details),
        "visual_contract_valid": sum(
            bool(item["visual_contract_valid"]) for item in details
        ),
        "visual_ready": sum(bool(item["visual_ready"]) for item in details),
        "repaired": sum(bool(item["repaired"]) for item in details),
        "fallbacks": sum(bool(item["fallback"]) for item in details),
        "details": details,
    }


def _wiki_page_ids(tree: Iterable[dict[str, Any]]) -> list[str]:
    """Flatten a Wiki page tree while preserving its visible order."""

    result: list[str] = []
    seen = set()

    def visit(items: Iterable[dict[str, Any]]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            page_id = str(item.get("id") or "").strip()
            if page_id and page_id not in seen:
                seen.add(page_id)
                result.append(page_id)
            children = item.get("children") or []
            if isinstance(children, list):
                visit(children)

    visit(tree)
    return result


def _readiness_failures(detail: dict[str, Any]) -> list[str]:
    failures = []
    if not detail.get("grounding_valid"):
        failures.append("grounding")
    if not detail.get("style_valid"):
        failures.append("style")
    if not detail.get("structural_valid"):
        failures.append("structure")
    if not detail.get("narrative_valid"):
        failures.append("narrative")
    if not detail.get("readability_ready", True):
        failures.append("readability")
    if not detail.get("visual_contract_valid"):
        failures.append("visual-contract")
    if not detail.get("visual_ready"):
        failures.append("visual-readiness")
    mode = str(detail.get("generation_mode") or "")
    if mode != "generated":
        failures.append(f"generation:{mode or 'missing'}")
    if detail.get("fallback"):
        failures.append("fallback")
    return failures


def _wiki_page_titles(tree: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Map each page id in a Wiki page tree to its planned title."""

    titles: dict[str, str] = {}

    def visit(items: Iterable[dict[str, Any]]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            page_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            if page_id and title:
                titles.setdefault(page_id, title)
            children = item.get("children") or []
            if isinstance(children, list):
                visit(children)

    visit(tree)
    return titles


def _audit_wiki_page(builder: Any, page_id: str) -> tuple[dict[str, Any], bool]:
    """Generate and audit one page; return its detail and whether it exists."""

    try:
        page = builder.page(page_id)
    except Exception as exc:  # noqa: BLE001 - report all page failures
        return (
            {
                "id": page_id,
                "title": page_id,
                "ready": False,
                "failures": ["generation:error"],
                "error": f"{type(exc).__name__}: {exc}",
            },
            False,
        )
    if not isinstance(page, dict):
        return (
            {
                "id": page_id,
                "title": page_id,
                "ready": False,
                "failures": ["generation:missing"],
                "error": "page builder returned no page",
            },
            False,
        )
    detail = audit_page(page)
    failures = _readiness_failures(detail)
    return {**detail, "ready": not failures, "failures": failures}, True


# A page whose generation lock wait timed out was not written; another page
# held a shared lock (evidence retrieval) for too long. Try it again.
_BUSY_ERROR_PREFIX = "WikiGenerationBusyError"
_BUSY_RETRIES = 2


def _write_wiki_page(builder: Any, page_id: str) -> tuple[dict[str, Any], bool, float]:
    started = perf_counter()
    from ..llm.usage import current_wiki_page_context

    token = current_wiki_page_context.set(page_id)
    try:
        for _attempt in range(_BUSY_RETRIES + 1):
            detail, generated = _audit_wiki_page(builder, page_id)
            if not str(detail.get("error") or "").startswith(_BUSY_ERROR_PREFIX):
                break
        return detail, generated, perf_counter() - started
    finally:
        current_wiki_page_context.reset(token)


def audit_wiki(
    builder: Any,
    *,
    progress: Callable[[dict[str, Any]], None] | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    """Generate and audit every page in the builder's current page tree.

    ``progress`` receives one ``outline`` event once the page tree is known,
    then one ``page`` event as each page is written and checked, so a caller
    can show how far a long run has got. With ``workers`` above one, pages are
    written concurrently; the builder serializes what pages share, and the
    report keeps the page tree's order.
    """

    started = perf_counter()
    tree = builder.page_tree()
    page_ids = _wiki_page_ids(tree)
    titles = _wiki_page_titles(tree)
    if progress is not None:
        progress(
            {
                "event": "outline",
                "total": len(page_ids),
                "seconds": perf_counter() - started,
            }
        )
    results: list[tuple[dict[str, Any], bool]] = [({}, False)] * len(page_ids)
    writing = perf_counter()
    done = 0

    def finish(index: int, written: tuple[dict[str, Any], bool, float]) -> None:
        nonlocal done
        detail, generated, seconds = written
        results[index] = (detail, generated)
        done += 1
        if progress is not None:
            page_id = page_ids[index]
            progress(
                {
                    "event": "page",
                    "done": done,
                    "total": len(page_ids),
                    "id": page_id,
                    "title": titles.get(page_id) or page_id,
                    "ready": bool(detail.get("ready")),
                    "failures": list(detail.get("failures") or []),
                    "seconds": seconds,
                    "elapsed": perf_counter() - writing,
                }
            )

    pool_size = min(max(1, int(workers)), len(page_ids))
    if pool_size <= 1:
        for index, page_id in enumerate(page_ids):
            finish(index, _write_wiki_page(builder, page_id))
    else:
        with ThreadPoolExecutor(
            max_workers=pool_size, thread_name_prefix="codenib-wiki-page"
        ) as executor:
            futures = {
                executor.submit(_write_wiki_page, builder, page_id): index
                for index, page_id in enumerate(page_ids)
            }
            # Progress is reported from this thread, as each page finishes.
            for future in as_completed(futures):
                finish(futures[future], future.result())
    details = [detail for detail, _generated in results]
    generated_pages = sum(generated for _detail, generated in results)

    expected_pages = len(page_ids)
    ready_pages = sum(bool(item.get("ready")) for item in details)
    return {
        "passed": bool(
            expected_pages
            and generated_pages == expected_pages
            and ready_pages == expected_pages
        ),
        "expected_pages": expected_pages,
        "generated_pages": generated_pages,
        "ready_pages": ready_pages,
        "grounding_valid": sum(bool(item.get("grounding_valid")) for item in details),
        "structural_valid": sum(bool(item.get("structural_valid")) for item in details),
        "narrative_valid": sum(bool(item.get("narrative_valid")) for item in details),
        "readability_ready": sum(
            bool(item.get("readability_ready")) for item in details
        ),
        "fallbacks": sum(bool(item.get("fallback")) for item in details),
        "details": details,
        "wall_clock_seconds": perf_counter() - started,
    }


def audit_cache(
    cache_dir: str | Path,
    *,
    store: WikiStore | None = None,
) -> dict[str, Any]:
    """Load and summarize pages from the canonical Wiki store."""

    pages = []
    cache_root = Path(cache_dir)
    database_path = cache_root / "wiki.sqlite3"
    if store is None and database_path.exists():
        # This function is the compatibility composition root for the historical
        # path-only audit API. Callers with another backend inject its WikiStore.
        from .sqlite_store import SQLiteWikiStore

        with SQLiteWikiStore._read_only_snapshot(database_path) as snapshot:
            entries = snapshot.scan()
    else:
        entries = () if store is None else store.scan()
    for entry in entries:
        payload = entry.envelope
        data = payload.get("data") if isinstance(payload, Mapping) else None
        if isinstance(data, dict) and data.get("id") and data.get("markdown"):
            pages.append(data)
    return summarize_page_audits(pages)


__all__ = [
    "LEANS_ON_EARLIER_SENTENCE",
    "readability_report",
    "reader_review_valid",
    "reader_review_weak",
    "audit_cache",
    "audit_page",
    "audit_wiki",
    "duplicate_prose_blocks",
    "leading_code_subject",
    "narrative_density_report",
    "page_quality_report",
    "plan_narrative_report",
    "prose_integrity_report",
    "prose_terms",
    "redundancy_terms",
    "section_evidence_report",
    "section_narrative_report",
    "section_sentence_redundancy_report",
    "section_synthesis_report",
    "sentence_boundary_count",
    "summarize_page_audits",
]


STORY_REVIEW_QUESTIONS = ("problem", "path", "decision", "failure")
STORY_REVIEW_MAX_SCORE = 2 * len(STORY_REVIEW_QUESTIONS)


def parse_story_review(text: str) -> dict[str, Any] | None:
    """Parse the reader-rubric JSON a model returned; ``None`` when unusable.

    Scores are clamped to 0-2 and summed into ``score`` out of
    ``STORY_REVIEW_MAX_SCORE``; ``passed`` is true when every question scored
    at least 1 and the page neither leaks pipeline jargon nor repeats itself.
    """

    cleaned = (text or "").strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        return None
    try:
        raw = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    answers: dict[str, dict[str, Any]] = {}
    for question in STORY_REVIEW_QUESTIONS:
        value = raw.get(question)
        score = 0
        quote = ""
        if isinstance(value, dict):
            try:
                score = int(value.get("score") or 0)
            except (TypeError, ValueError):
                score = 0
            quote = str(value.get("quote") or "").strip()[:300]
        elif isinstance(value, (int, float)):
            score = int(value)
        score = max(0, min(2, score))
        answers[question] = {"score": score, "quote": quote}
    total = sum(item["score"] for item in answers.values())
    jargon = bool(raw.get("jargon"))
    repetition = bool(raw.get("repetition"))
    return {
        "version": 1,
        "score": total,
        "max_score": STORY_REVIEW_MAX_SCORE,
        "answers": answers,
        "jargon": jargon,
        "repetition": repetition,
        "notes": str(raw.get("notes") or "").strip()[:300],
        "passed": bool(
            all(item["score"] >= 1 for item in answers.values())
            and not jargon
            and not repetition
        ),
    }
