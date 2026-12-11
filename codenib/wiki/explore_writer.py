"""Wiki pages written by an agent that reads the repository itself.

The fact-plan writer hands a model retrieved evidence and checks every claim
against it; pages come out correct but thin, because the model cannot look
past what retrieval chose. Here the agent opens files, follows calls and
searches the repository on its own (read-only tools), then writes the page
and cites the lines each statement comes from as ``[path:start-end]``.

CodeNib keeps what can be checked: every citation must name a file in the
repository and lines inside it. Valid citations become the page's evidence
items (``E1``, ``E2``, ...), so excerpts are anchored and the source popovers
work as on any page; invalid ones are removed and counted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

EXPLORE_VERSION = "3"

# ``[httpie/core.py:12-40]`` or ``[httpie/core.py:12]``; a path has an extension.
_CITATION = re.compile(r"\[`?([\w./-]+\.[A-Za-z0-9]+)`?:(\d+)(?:\s*-\s*(\d+))?\]")
_MAX_FILES_LISTED = 40
# Marks where an invalid citation was removed, until the text is tidied.
_DROPPED = "\x00"

_PAGE_PROMPT = """\
You are writing one page of the developer Wiki for the repository in the \
current directory ({repo}). Read the code with your tools before you write: \
open the files, follow the calls that matter, and search for where this code \
is used from elsewhere in the repository.

The page: "{title}", about {scope}.
{files}
Write it in Markdown for a developer who has to work on this code:
{sections}

Rules:
- Put what matters first. A reader should learn the few rules and pitfalls \
that change how they use or edit this code before any detail; leave out \
trivia that changes nothing a caller or editor sees.
- Cite each sentence or bullet once, at its end, with the lines it comes \
from, as [path:start-end]: the path from the repository root and 1-based \
line numbers you read. A sentence without a citation states no fact about \
the code.
- State only what the code you read shows, with its real names, defaults, \
limits and messages. Never guess; leave a section out rather than pad it.
- Add two or three short code excerpts (at most 15 lines each), copied \
character for character, each in a fenced block with its language, and on \
the line right after it: Source excerpt from `path`. [path:start-end]
- 600 to 1000 words. Plain, concrete sentences, no filler. Name the file to \
open first in each section.
- Answer with the page only: no preamble, no closing remarks.
"""

_FOLDER_SECTIONS = """\
- Start with `# {title}`, then two or three sentences: what this code is for \
and the one thing to understand first.
- ## The parts: one bullet per main part (a subfolder, a file, or a main \
class that does one job): what it is for, what it holds or decides, and when \
a caller uses it rather than its neighbours. Cover every file with real \
logic, the largest first; small helpers may share a bullet.
- ## How they fit together: first a Mermaid `flowchart LR` of the parts \
(three to eight nodes, each named for its job); then which part owns control \
and which owns state, and how the parts hand work and data to each other. \
Calls are evidence for these sentences, not the subject.
- ## Using it: how a person or another part of the code starts this code: \
the command line (built only from options its parser defines, required ones \
first) or the call, its main arguments with defaults, and what it returns or \
writes where.
- ## When it fails: each check and the error, exception or exit status it \
leads to, and what is logged rather than raised.
- ## Changing it: where options, configuration and extension points live, \
and what to edit to add a variant."""

_OVERVIEW_SECTIONS = """\
- Start with `# Overview`, then two or three sentences: what this repository \
is for and who runs it, from its README and entry points.
- ## Running it: the command or call a user starts with, from the real entry \
point, and what happens first.
- ## Main parts: a table | Part | Folder | What it does |, one row per main \
folder or module, from the code each contains.
- ## How a request flows: first a Mermaid `flowchart LR` of the main parts \
a request passes through (five to eight nodes, each naming its folder or \
module); then one real request or command followed through them in the order \
the code runs, each step naming the function that hands it on.
- ## Where to start: which file to open first for the three most common \
changes."""


@dataclass
class Citation:
    """One checked ``[path:start-end]``: an evidence item for the page."""

    id: str
    file: str
    start_line: int
    end_line: int


@dataclass
class ExplorePage:
    markdown: str
    citations: List[Citation] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)


def page_prompt(meta: Dict, repo: str) -> str:
    """The agent's brief for one outline page (the Overview, or a folder)."""

    title = str(meta.get("title") or meta.get("id") or "")
    overview = meta.get("id") == "overview"
    if overview:
        scope = "the whole repository"
        sections = _OVERVIEW_SECTIONS
    else:
        target = str(meta.get("file") or meta.get("folder") or "")
        if meta.get("folder") and not meta.get("file"):
            target += "/"
        scope = f"`{target}`"
        summary = str(meta.get("summary") or "").strip()
        if summary:
            scope += f" ({summary.rstrip('.')})"
        sections = _FOLDER_SECTIONS.format(title=title)
    files = [str(f) for f in (meta.get("only_files") or meta.get("files") or [])]
    listed = ""
    if files and not overview:
        shown = ", ".join(files[:_MAX_FILES_LISTED])
        more = len(files) - _MAX_FILES_LISTED
        listed = (
            f"Its files: {shown}" + (f", and {more} more." if more > 0 else ".") + "\n"
        )
    return _PAGE_PROMPT.format(
        repo=repo or "this repository",
        title=title,
        scope=scope,
        files=listed,
        sections=sections,
    )


_REVISE_PROMPT = """\
The page you wrote about {repo} below did not pass the Wiki's readability
check. Rewrite it so a developer new to the code wants to keep reading:

{problems}

Keep every fact and every citation exactly as written, in the form
[path:start-end]; read the files again if you need to. Answer with the whole
page in Markdown and nothing else.

---
{page}
"""


def revise_prompt(page: str, problems: List[str], repo: str) -> str:
    """The agent's brief to rewrite its own page that failed readability."""

    return _REVISE_PROMPT.format(
        repo=repo or "this repository",
        problems="\n".join(f"- {p}" for p in problems),
        page=page.strip(),
    )


def resolve_citations(
    markdown: str, line_count: Callable[[str], Optional[int]]
) -> ExplorePage:
    """Replace each ``[path:start-end]`` with an evidence link, or drop it.

    ``line_count(path)`` is the number of lines of a repository file, or
    ``None`` when there is no such file. A range running past the end is cut
    to the file; one that starts past it is dropped. The same range cited
    twice is one evidence item.
    """

    ids: Dict[Tuple[str, int, int], Citation] = {}
    dropped: List[str] = []

    def replace(match: re.Match) -> str:
        path = match.group(1).lstrip("./")
        start = int(match.group(2))
        end = int(match.group(3) or start)
        if end < start:
            start, end = end, start
        total = line_count(path)
        if not total or start < 1 or start > total:
            dropped.append(match.group(0))
            return _DROPPED
        key = (path, start, min(end, total))
        cited = ids.get(key)
        if cited is None:
            cited = ids[key] = Citation(f"E{len(ids) + 1}", path, key[1], key[2])
        return f"[{cited.id}](#evidence-{cited.id})"

    text = _CITATION.sub(replace, markdown)
    # Tidy only where a citation went: "claim [x] ." -> "claim.", "( [x] )" ->
    # "". Code elsewhere keeps its own "()" and spacing.
    text = re.sub(rf"[ \t]*\(\s*{_DROPPED}\s*\)", "", text)
    text = re.sub(rf"[ \t]*{_DROPPED}[ \t]*(?=[.,;:])", "", text)
    text = re.sub(rf"[ \t]*{_DROPPED}", "", text)
    return ExplorePage(_clean(text), list(ids.values()), dropped)


def _clean(markdown: str) -> str:
    """The page alone: no outer fence or a preamble before the title."""

    text = markdown.strip()
    fenced = re.match(r"^```(?:markdown|md)?\n(.*)\n```$", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    title = re.search(r"^# ", text, re.MULTILINE)
    if title and title.start() > 0:
        text = text[title.start() :]
    return text + "\n"


def citation_lines(
    citations: Sequence[Citation], read: Callable[[str, int, int], Optional[str]]
) -> List[Tuple[Citation, str]]:
    """Each citation with its source text (empty when it cannot be read)."""

    return [(c, read(c.file, c.start_line, c.end_line) or "") for c in citations]
