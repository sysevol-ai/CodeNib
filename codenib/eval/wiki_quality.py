# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""How good a repository's Wiki is, in numbers that can be compared run to run.

Each page is measured for what a reader trips over:

- code blocks that do not match the file they claim to quote ("runaway code"),
- evidence that points at missing files, lines past the end of a file, or a
  symbol that is not in the cited lines,
- citations to tests, archives and dated records instead of the code itself,
- sentences that say again what an earlier one said,
- citation marks piled on every sentence, and prose with none,
- stock filler phrases and very long sentences.

The repository gets the share of its source files some page explains.

``score`` folds these into a 0-10 number so iterations can be compared; the
parts stay in the report so a change in the score can be traced to its cause.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional

ReadFile = Callable[[str], Optional[str]]

_FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```", re.M | re.S)
_CITE = re.compile(r"\[(?:E|R)\d+\]\(#evidence-[^)]*\)")
_CITE_ID = re.compile(r"\[(E\d+)\]\(#evidence-")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*(])")
_WORD = re.compile(r"[A-Za-z0-9_]+")
_TEST = re.compile(
    r"(^|/)(tests?|__tests__|spec|testing)/|(^|/)test_[^/]*$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$"
)
_RECORD = re.compile(
    r"(^|/)(archive|archived|attic|old|deprecated|history|studies|reports?|notes|scratch)/"
    r"|(^|/)\d{4}-\d{2}(-\d{2})?[-_]"
)
_SOURCE_EXT = re.compile(
    r"\.(py|go|rs|ts|tsx|js|jsx|c|cc|cpp|h|hpp|java|kt|rb|swift|cs|php|scala|sh)$"
)
_FILLER = (
    "plays a crucial role",
    "plays a key role",
    "plays an important role",
    "it is important to note",
    "it is worth noting",
    "seamlessly",
    "robust and",
    "a wide range of",
    "various aspects",
    "in summary",
    "overall,",
    "leverages",
    "comprehensive",
    "serves as the backbone",
    "at its core",
    "under the hood",
)
_STOP = frozenset(
    "a an and are as at be by each for from has have in into is it its of on or "
    "so that the their them then this to was were when which while with not can "
    "does do will would".split()
)


def _words(text: str) -> List[str]:
    return _WORD.findall(text)


def _content(text: str) -> set:
    return {
        w for w in (x.lower() for x in _words(text)) if len(w) > 2 and w not in _STOP
    }


def _repeats(sentence: str, earlier: str) -> bool:
    a, b = _content(sentence), _content(earlier)
    if len(a) < 5 or not b:
        return False
    shared = len(a & b)
    return shared / len(a) >= 0.7 or shared / len(a | b) >= 0.55


def _norm(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


def is_test(path: str) -> bool:
    return bool(_TEST.search(path))


def is_record(path: str) -> bool:
    return bool(_RECORD.search(path))


def is_source(path: str) -> bool:
    return bool(_SOURCE_EXT.search(path)) and not is_test(path)


def split_prose(markdown: str) -> tuple[str, List[tuple[str, str]]]:
    """The page's prose (code blocks removed) and its code blocks as (info, body)."""

    fences = [(m.group(1).strip(), m.group(2)) for m in _FENCE.finditer(markdown)]
    prose = _FENCE.sub("", markdown)
    return prose, fences


def paragraphs(prose: str) -> List[List[str]]:
    """The prose paragraphs, each as its sentences (citation marks kept)."""

    out: List[List[str]] = []
    for para in re.split(r"\n\s*\n", prose):
        para = para.strip()
        # Headings, list items of interactions and tables are not prose.
        if not para or para.startswith(("#", "|", "<", "**Interactions**")):
            continue
        lines = [
            ln
            for ln in para.splitlines()
            if not ln.lstrip().startswith(("- ", "* ", "|"))
        ]
        text = " ".join(lines).strip()
        if not text:
            continue
        said = [
            s.strip()
            for s in _SENTENCE.split(text)
            if len(_words(_CITE.sub("", s))) >= 4
        ]
        if said:
            out.append(said)
    return out


def sentences(prose: str) -> List[str]:
    return [s for para in paragraphs(prose) for s in para]


@dataclass
class PageScore:
    id: str
    title: str
    mode: str = ""
    words: int = 0
    sentences: int = 0
    long_sentences: int = 0
    paragraphs: int = 0
    uncited_paragraphs: int = 0
    cites_per_sentence: float = 0.0
    repeated_sentences: int = 0
    filler: int = 0
    fences: int = 0
    fence_lines: int = 0
    longest_fence: int = 0
    fence_lines_unmatched: int = 0
    evidence: int = 0
    evidence_broken: int = 0
    evidence_symbol_missing: int = 0
    evidence_noise: int = 0
    total_ms: float = 0.0
    problems: List[str] = field(default_factory=list)


def score_page(page: Dict, read_file: ReadFile) -> PageScore:
    markdown = str(page.get("markdown") or "")
    gen = page.get("generation") or {}
    out = PageScore(
        id=str(page.get("id")),
        title=str(page.get("title") or ""),
        mode=str(gen.get("mode") or ""),
    )
    out.total_ms = float((gen.get("metrics") or {}).get("total_ms") or 0.0)
    prose, fences = split_prose(markdown)
    out.words = len(_words(_CITE.sub("", prose)))
    paras = paragraphs(prose)
    said = [s for para in paras for s in para]
    out.sentences = len(said)
    out.paragraphs = len(paras)
    # A paragraph's citations usually close it and cover all its sentences.
    out.uncited_paragraphs = sum(
        1 for para in paras if not any(_CITE.search(s) for s in para)
    )
    cites = 0
    for i, s in enumerate(said):
        marks = _CITE.findall(s)
        cites += len(marks)
        bare = _CITE.sub("", s)
        if len(_words(bare)) > 38:
            out.long_sentences += 1
        if any(_repeats(bare, _CITE.sub("", e)) for e in said[max(0, i - 6) : i]):
            out.repeated_sentences += 1
            out.problems.append(f"repeats: {bare[:90]}")
        low = bare.lower()
        out.filler += sum(low.count(f) for f in _FILLER)
    out.cites_per_sentence = round(cites / len(said), 2) if said else 0.0

    items = {
        str(i.get("id")): i for i in ((page.get("evidence") or {}).get("items") or [])
    }
    cache: Dict[str, Optional[List[str]]] = {}

    def lines_of(path: str) -> Optional[List[str]]:
        if path not in cache:
            text = read_file(path)
            cache[path] = None if text is None else text.splitlines()
        return cache[path]

    for item in items.values():
        out.evidence += 1
        path = str(item.get("file") or "")
        lines = lines_of(path)
        start, end = int(item.get("start_line") or 0), int(item.get("end_line") or 0)
        if lines is None or start < 1 or start > len(lines) or end < start:
            out.evidence_broken += 1
            out.problems.append(
                f"broken evidence {item.get('id')}: {path}:{start}-{end}"
            )
            continue
        symbol = str(item.get("symbol") or "")
        name = ""
        if ":" in symbol and str(item.get("kind") or "") not in (
            "module",
            "file",
            "test",
        ):
            # "path/to/file.py:Class.method()" names Class.method.
            name = symbol.rsplit(":", 1)[-1].replace("()", "").split(".")[-1].strip()
        if name and re.match(r"^[A-Za-z_]\w*$", name):
            window = "\n".join(lines[start - 1 : min(end, len(lines))])
            if not re.search(rf"\b{re.escape(name)}\b", window):
                out.evidence_symbol_missing += 1
                out.problems.append(
                    f"{item.get('id')}: {name} not in {path}:{start}-{end}"
                )
        if is_test(path) or is_record(path):
            out.evidence_noise += 1

    for info, body in fences:
        if info.split(" ")[0] in ("mermaid", "text", ""):
            continue
        body_lines = [
            ln
            for ln in body.splitlines()
            if _norm(ln) and _norm(ln) not in ("⋯", "...", "…")
        ]
        out.fences += 1
        out.fence_lines += len(body_lines)
        out.longest_fence = max(out.longest_fence, len(body_lines))
        cited = _CITE_ID_FENCE.search(info)
        if not cited:
            continue
        item = items.get(cited.group(1))
        lines = lines_of(str(item.get("file"))) if item else None
        if lines is None:
            out.fence_lines_unmatched += len(body_lines)
            continue
        have = {_norm(ln) for ln in lines}
        missing = [ln for ln in body_lines if _norm(ln) not in have]
        out.fence_lines_unmatched += len(missing)
        if missing:
            out.problems.append(
                f"code block {cited.group(1)}: {len(missing)} of "
                f"{len(body_lines)} lines not in {item.get('file')}"
            )
    return out


_CITE_ID_FENCE = re.compile(r"cite=(E\d+)")


@dataclass
class WikiScore:
    repo: str
    pages: int
    written: int
    degraded: int
    docs: int
    source_files: int
    source_files_cited: int
    score: float
    parts: Dict[str, float]
    page_scores: List[PageScore]

    def as_dict(self) -> Dict:
        d = asdict(self)
        return d


_PARTS = (
    "code_fidelity",
    "evidence_valid",
    "evidence_on_code",
    "no_repeats",
    "readable",
    "citation_calm",
    "grounded",
    "short_code",
    "coverage",
)


def _ratio(a: float, b: float) -> float:
    return a / b if b else 0.0


def score(
    pages: Iterable[PageScore], *, source_files: int, source_files_cited: int
) -> tuple[float, Dict[str, float]]:
    """A 0-10 score and its parts, each part 0-1 (1 is best)."""

    pages = list(pages)
    pages = [p for p in pages if p.mode != "degraded"] or pages
    if not pages:
        # Nothing written is nothing to read: every ratio below would divide
        # by zero and count as perfect.
        return 0.0, {k: 0.0 for k in _PARTS}
    s = sum(p.sentences for p in pages)
    ev = sum(p.evidence for p in pages)
    fl = sum(p.fence_lines for p in pages)
    parts = {
        # Code a page shows must be the file's code.
        "code_fidelity": 1 - _ratio(sum(p.fence_lines_unmatched for p in pages), fl),
        # Evidence must point at real lines holding the named symbol.
        "evidence_valid": 1
        - _ratio(sum(p.evidence_broken + p.evidence_symbol_missing for p in pages), ev),
        # Explain the code, not its tests or old records.
        "evidence_on_code": 1 - _ratio(sum(p.evidence_noise for p in pages), ev),
        # Each sentence says something new.
        "no_repeats": 1
        - min(1.0, 3 * _ratio(sum(p.repeated_sentences for p in pages), s)),
        # Readable: few very long sentences, no filler.
        "readable": 1
        - min(
            1.0,
            _ratio(
                sum(p.long_sentences for p in pages) + 2 * sum(p.filler for p in pages),
                s,
            ),
        ),
        # One or two citations a sentence; piles of marks are noise.
        "citation_calm": 1
        - min(
            1.0,
            max(
                0.0,
                _ratio(sum(p.cites_per_sentence * p.sentences for p in pages), s) - 1.5,
            )
            / 2,
        ),
        # Most prose rests on code.
        "grounded": 1
        - _ratio(
            sum(p.uncited_paragraphs for p in pages), sum(p.paragraphs for p in pages)
        ),
        # Code blocks short enough to read.
        "short_code": 1
        - min(
            1.0,
            _ratio(
                sum(max(0, p.longest_fence - 25) for p in pages),
                25 * max(1, len(pages)),
            ),
        ),
        # Some page explains most source files.
        "coverage": min(1.0, _ratio(source_files_cited, source_files) / 0.6),
    }
    weights = {
        "code_fidelity": 2.0,
        "evidence_valid": 1.5,
        "evidence_on_code": 1.0,
        "no_repeats": 1.5,
        "readable": 1.0,
        "citation_calm": 0.5,
        "grounded": 0.5,
        "short_code": 0.5,
        "coverage": 1.5,
    }
    total = sum(weights[k] * parts[k] for k in weights) / sum(weights.values())
    return round(10 * total, 2), {k: round(v, 3) for k, v in parts.items()}


def score_wiki(
    repo: str,
    pages: List[Dict],
    files: List[Dict],
    read_file: ReadFile,
    *,
    docs: int = 0,
) -> WikiScore:
    """Score a Wiki from its page payloads and its file list (``/files``)."""

    scored = [score_page(p, read_file) for p in pages if p.get("markdown")]
    source = [f for f in files if is_source(str(f.get("path")))]
    cited = [f for f in source if f.get("cited_by")]
    total, parts = score(
        scored, source_files=len(source), source_files_cited=len(cited)
    )
    return WikiScore(
        repo=repo,
        pages=len(pages),
        written=len(scored),
        degraded=sum(1 for p in scored if p.mode == "degraded"),
        docs=docs,
        source_files=len(source),
        source_files_cited=len(cited),
        score=total,
        parts=parts,
        page_scores=scored,
    )
