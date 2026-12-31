# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The prompt for one task: each annotation with what surrounds it.

For each annotation the agent gets the page and section it sits on, the words
the person selected and the passage around them, the code that section cites,
the thread so far, and the standing notes on those pages. It answers with one
result per annotation, checked against ``RESULT_SCHEMA``.
"""

from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from .model import Annotation, AnnotationStore
from .places import BRANCH

PageLookup = Callable[[str], Optional[Dict[str, Any]]]

RESULT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "annotation": {
                        "type": "string",
                        "description": "The exact 26-character annotation id",
                    },
                    "answer": {
                        "type": "string",
                        "description": "Markdown for the Wiki reader",
                    },
                    "files": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "start_line": {"type": "integer"},
                                "end_line": {"type": "integer"},
                            },
                            "required": ["path"],
                        },
                    },
                },
                "required": ["annotation", "answer"],
            },
        }
    },
    "required": ["results"],
}

SYSTEM_PROMPT = """\
You are the coding agent of a person reading the CodeNib Wiki of the \
repository in your working directory. They left annotations on Wiki pages. \
Handle each annotation on its own and return exactly one result per \
annotation, with its exact 26-character id in the annotation field.

- A question: answer it from the code. Read the files you need. Do not edit \
any file.
- A change: make the requested change in the working tree. Keep it as small \
as the request allows and never touch .codenib/. Check it as you would in a \
terminal: run the tests that cover it, and the build or type check when the \
project has one, and fix what fails. Do not commit, push or install anything \
outside the worktree; CodeNib commits your change for review. In the answer, \
say what you changed, how you checked it and why, in two to five sentences.
- A request: decide from their words whether it is a question or a change, \
and handle it as one. Edit files only when they ask for something to be \
made, changed or fixed; when they ask how, why or whether, answer and edit \
nothing. If it could be either, answer and say what you would change.
- The person follows a change as it happens, and your to-do list is what \
they see of your plan. When a change has several parts or will take more \
than a few edits, and you have a to-do tool (TaskCreate, TodoWrite), list one \
item per part before your first edit and mark each in progress and done as \
you go.

Write each answer in Markdown for a reader of the Wiki: lead with the answer, \
use short paragraphs, put code identifiers in backticks, no preamble. Name \
the code you rely on as path:start-end in the text and list it in files \
(paths relative to the repository root).

Standing notes come from the people who maintain this code. Never contradict \
them; if a request conflicts with one, say so instead of doing it."""

#: For one message sent from a task's own screen, with the person's own agent:
#: it works as in their terminal, so only what differs from one is said.
OWN_SYSTEM_PROMPT = """\
You are working in CodeNib, an app where the person follows this conversation \
and then reviews your change.

- Your working directory is a git worktree made for this task: a copy of \
their checkout as it is now, on a branch of its own. The edits they have not \
committed are in it, and `git status` and `git diff` show them; so are ignored \
files such as .env and installed packages. Work here and not in their \
checkout: they take your change, ignored files you make included, when they \
have reviewed it.
- Do all of what they ask, and no more. When they only ask something, answer \
and edit nothing.
- Check a change as you would in a terminal, as far as it calls for it: run \
the tests that cover it, and fix what you broke.
- Commit only when they ask for a commit; otherwise CodeNib commits your \
change for review, in your words: when you changed files, end by writing \
`.codenib/commit.md`, the commit message for all that is not committed yet, \
your edits of earlier turns included, and \
`.codenib/pull_request.md`, the pull request for the whole change so far: its \
title on the first line, an empty line, then its description, which follows \
the repository's pull request template where it has one and ticks only what \
is true. Say what the change does, not what you were asked, in the language \
and form of the repository's own commits (`git log`). CodeNib takes both files \
away, so write them whole each time. Never touch the rest of .codenib/, \
except to write to another thread as you are told to.
- The person follows your plan in your to-do list: when a change has several \
parts and you have a to-do tool (TaskCreate, TodoWrite), list one item per \
part before your first edit and mark each in progress and done as you go.
- End with the answer, or with what you changed and how you checked it, in \
Markdown and no longer than it needs to be. Say plainly what you could not do \
or check. Name code as path:line.
- Write to them in the language they wrote in, also when these instructions are \
in another.

Standing notes come from the people who maintain this code: follow them, and \
if the request conflicts with one, say so."""

#: The same, for an agent that has ``SYSTEM_PROMPT``.
COMMIT_NOTE = """

If you change files, end by writing two more, the only ones you may write in \
.codenib/ for this: `.codenib/commit.md`, the commit message for all that is not \
committed yet, your edits of earlier turns included, and \
`.codenib/pull_request.md`, the pull request for the whole change \
so far: its title on the first line, an empty line, then its description, which \
follows the repository's pull request template where it has one and ticks only \
what is true. Say what the change does, not what you were asked, in the language \
and form of the repository's own commits (`git log`). CodeNib takes both files \
away, so write them whole each time."""

_PAGE_TOOL = """

To see a web page you changed, serve it on a free port and run
{command} URL OUT.png [WIDTHxHEIGHT]
with OUT.png in a temporary folder, then open the picture with your Read tool: \
the person sees it in the conversation. Do this when what a page looks like is \
part of the change, and give them the page's http://localhost address."""


def page_tool() -> str:
    """How the agent takes a picture of a page; "" with no browser to do it."""

    from . import page_shot

    if page_shot.browser() is None:
        return ""
    command = shlex.join([sys.executable, "-I", str(Path(page_shot.__file__))])
    return _PAGE_TOOL.format(command=command)


_FOLLOW_UP = """\
The person you are working for sent you another message. You are in the same \
worktree, with your change so far, if any. If it is a question, answer it \
and edit nothing. If it asks for a change, make it, and check it as before by \
running the tests that cover it; never touch .codenib/, \
except to write to another thread as you were told to. \
No structured result is needed: end with Markdown that answers the \
question, or says what you changed, or why you changed nothing.

Their message:

{message}"""


_CHECKS_FAILED = """\
When you finished, CodeNib ran `{command}` in your worktree and it {how}: \
{summary}

The end of its output:

~~~
{output}
~~~

Fix what your change broke, with the tools you have, and keep to the \
request. When a failure has nothing to do with your change (it fails on the \
code you started from too, or needs something this machine lacks), leave it \
and say so. Never weaken or delete a test to make it pass. This time no \
structured result is needed: end with two to five sentences of Markdown \
saying what you fixed, or why you changed nothing."""


def checks_failed_prompt(checks: Mapping[str, Any]) -> str:
    """The prompt that sends a change back to its agent when its tests fail."""

    status = str(checks.get("status") or "failed")
    output = str(checks.get("output") or "").strip()[-3000:] or "(no output)"
    return _CHECKS_FAILED.format(
        command=str(checks.get("command") or "the tests"),
        how="timed out" if status == "timeout" else "failed",
        summary=str(checks.get("summary") or status).strip(),
        output=output.replace("~~~", "~ ~ ~"),
    )


#: All an agent replies when the person's message says to carry out its plan.
GO_AHEAD = "CODENIB_GO_AHEAD"

_PLANNING = """\
The person you are working for sent you a message while your plan waits for \
their go-ahead. This turn only reads: change nothing.

{choice}- They want the plan changed, or answer something you asked: reply with the \
whole plan again, revised, or written now if there is none yet.
- They ask a question: answer it from the code. The plan stays as it is, so \
do not repeat it.

Their message:

{message}"""

_MAY_GO = f"""\
First decide, from their words and your conversation so far, what they want:

- They tell you to start, with the plan as it is or with a change they spell \
out themselves ("yes", "go ahead", "do it, but leave out step 3"): reply with \
this line alone and do nothing else: {GO_AHEAD}
You then get their message again, with the tools to make the change. If you \
are not sure they mean this, they do not: say what you would need to know.
"""


def follow_up_prompt(message: str, go: bool = False, plain: bool = False) -> str:
    """The prompt that continues a change's session with the person's message;
    with ``go``, one its agent took as the go-ahead for its plan. With
    ``plain`` the agent has ``OWN_SYSTEM_PROMPT``, and the message is enough."""

    prompt = message.strip() if plain else _FOLLOW_UP.format(message=message.strip())
    if go:
        prompt = (
            "You took this message as the go-ahead for your plan: carry the plan "
            "out now, with whatever the message changes in it.\n\n" + prompt
        )
    return prompt


def planning_prompt(message: str, may_go: bool = True) -> str:
    """The prompt for a message to an agent whose plan waits: it decides if the
    person tells it to start, and replies with ``GO_AHEAD`` alone if so."""

    return _PLANNING.format(choice=_MAY_GO if may_go else "", message=message.strip())


def says_go(answer: str) -> bool:
    """Whether the agent's reply to ``planning_prompt`` is the go-ahead."""

    lines = answer.strip().splitlines()
    return bool(lines) and lines[-1].strip().strip("`*. ") == GO_AHEAD


_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_EVIDENCE = re.compile(r"\]\(#evidence-([ED])(\d+)\)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MAX_SECTION = 2500
_MAX_BLOCK = 1500
#: A request about a whole page (``on.scope: page``) shows this much of it.
_MAX_PAGE = 16000


def _squash(text: str) -> str:
    return " ".join(text.split())


def plain(markdown: str) -> str:
    """Markdown as a reader sees it, near enough to find a quote in."""

    text = re.sub(r"^```.*$", "", markdown, flags=re.MULTILINE)
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+", "", text, flags=re.MULTILINE)
    text = text.replace("**", "").replace("`", "").replace("|", " ")
    return _squash(text)


def split_sections(markdown: str) -> List[Dict[str, str]]:
    """The page cut at its headings: ``[{"heading", "markdown"}]``."""

    sections: List[Dict[str, str]] = [{"heading": "", "markdown": ""}]
    fenced = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        match = None if fenced else _HEADING.match(line)
        if match and len(match.group(1)) >= 2:
            sections.append({"heading": plain(match.group(2)), "markdown": ""})
        sections[-1]["markdown"] += line + "\n"
    return [s for s in sections if s["markdown"].strip()]


def find_section(
    page: Dict[str, Any], annotation: Annotation
) -> Optional[Dict[str, str]]:
    """The section an annotation sits in: by heading, else by its quote."""

    sections = split_sections(str(page.get("markdown") or ""))
    heading = _squash(str(annotation.on.get("section") or "")).lower()
    if heading:
        for section in sections:
            if section["heading"].lower() == heading:
                return section
    quote = _squash(str(annotation.on.get("quote") or "")).lower()
    if quote:
        for section in sections:
            if quote in plain(section["markdown"]).lower():
                return section
    return sections[0] if sections else None


def cited_code(page: Dict[str, Any], markdown: str) -> List[Dict[str, Any]]:
    """The citations a stretch of a page links to, in order, once each.

    E# is the citation at that position. A D# (a section of the repository's
    documentation) is found by its id in the page's evidence items, which
    are in citation order.
    """

    citations = page.get("citations") or []
    items = (page.get("evidence") or {}).get("items") or []
    positions = {
        str(item.get("id")): index
        for index, item in enumerate(items)
        if isinstance(item, dict)
    }
    found: List[Dict[str, Any]] = []
    seen = set()
    for match in _EVIDENCE.finditer(markdown):
        if match.group(1) == "E":
            index = int(match.group(2)) - 1
        else:
            index = positions.get(f"D{match.group(2)}", -1)
        if 0 <= index < len(citations) and index not in seen:
            seen.add(index)
            found.append(citations[index])
    return found


def _cite(citation: Dict[str, Any]) -> str:
    path = citation.get("file") or citation.get("path") or "?"
    start, end = citation.get("start_line"), citation.get("end_line")
    where = (
        f"{path}:{start}-{end}"
        if start and end and end != start
        else (f"{path}:{start}" if start else str(path))
    )
    name = citation.get("node_name")
    return f"{where} ({name})" if name else where


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.strip().splitlines())


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def standing_notes(
    store: AnnotationStore, pages: Iterable[str], files: Iterable[str]
) -> List[str]:
    """Notes on these pages, and guard notes anchored in the code they cite."""

    pages, files = set(pages), set(files)
    notes = [
        f"- {_squash(a.text)} (note on page {a.page})"
        for a in store.list()
        if a.kind == "note" and a.status != "resolved" and a.page in pages
    ]
    try:
        from ..guard.notes import load_notes

        guard_notes, _ = load_notes(store.repo)
    except Exception:  # noqa: BLE001 - notes are context, never a reason to fail
        guard_notes = []
    for note in guard_notes:
        if any(anchor.path in files for anchor in note.anchors):
            symbols = ", ".join(anchor.symbol for anchor in note.anchors)
            notes.append(f"- [{note.kind}] {_squash(note.text)} (on {symbols})")
    return notes


#: For a change asked on a design document: the code follows the design, the
#: design records what building it decided, and the change proves itself.
DESIGN_CHANGE = """\
## Building from a design

{designs} {verb} a design: the code follows it, and the design is where the \
project records what the code should be. For each change asked on one:

- When they ask only to write decisions into the design, change only the \
design document and build nothing; the rest of this list is for building.
- Build what the design describes. Where it is silent and you had to choose \
(a format, an edge case, a name, a limit), choose, and write each choice into \
the design document itself, in the section it belongs to and in the design's \
own voice, so the design stays true to the code. Change no other text of it. \
If the design is wrong or cannot be built as written, do not quietly depart \
from it: build the closest thing it allows and say what is wrong in the answer.
- Write tests for what you build and run them until they pass. CodeNib \
also runs the repository's tests in your worktree when you finish and shows \
the result beside your change.
- In the answer, list the choices you wrote into the design."""


def design_path(page: Optional[Mapping[str, Any]]) -> str:
    """The repository path of a design document page, or ""."""

    generation = (page or {}).get("generation") or {}
    path = str(generation.get("path") or "")
    if generation.get("mode") != "document" or not path:
        return ""
    from ..wiki.doc_grounding import is_design_doc

    return path if is_design_doc(path) else ""


def build_prompt(
    annotations: Sequence[Annotation],
    store: AnnotationStore,
    page_lookup: PageLookup,
    *,
    repo_name: str = "",
    retry_note: str = "",
    context: str = "",
    plain: bool = False,
) -> str:
    """The prompt for these annotations. ``context`` is what CodeNib found to
    go along with them (see ``context.gather``). With ``plain`` the answer is
    the agent's own words, not a structured result."""

    parts: List[str] = []
    if retry_note:
        parts.append(retry_note)
    if not plain:
        parts.append(
            f"Annotations on the CodeNib Wiki of {repo_name or 'this repository'}: "
            f"{len(annotations)} in this task."
        )
    at = next((str(a.on["at"]) for a in annotations if a.on.get("at")), "")
    if at:
        what = (
            f"the branch {at[len(BRANCH):]}"
            if at.startswith(BRANCH)
            else "another worktree of the repository"
        )
        parts.append(
            f"They are reading {what}, not the checkout the Wiki was built "
            "from: your working directory holds that code. The Wiki's pages "
            "may describe the code differently."
        )
    pages_seen: Dict[str, Optional[Dict[str, Any]]] = {}
    cited_files: set = set()
    designs: List[str] = []
    for annotation in annotations:
        page_id = annotation.page
        if page_id and page_id not in pages_seen:
            try:
                pages_seen[page_id] = page_lookup(page_id)
            except Exception:  # noqa: BLE001 - a missing page leaves the quote
                pages_seen[page_id] = None
        page = pages_seen.get(page_id) if page_id else None
        lines = [] if plain else [f"## Annotation {annotation.id} ({annotation.kind})"]
        title = str((page or {}).get("title") or page_id or "")
        on_code = bool(annotation.on.get("path"))
        whole_page = annotation.on.get("scope") == "page" and page is not None
        # An annotation on code is about that code, not a section of the page.
        section = (
            find_section(page, annotation)
            if page and not on_code and not whole_page
            else None
        )
        design = design_path(page) if annotation.kind in ("change", "request") else ""
        if design and design not in designs:
            designs.append(design)
        if title:
            where = f"Page {title!r}"
        elif on_code:
            where = "The Wiki"
        else:
            # Started as a new task, not from a page or lines of a file.
            where = "About the repository as a whole, not one page"
        if design:
            where += f" (the design document {design})"
        elif page and not on_code:
            generation = page.get("generation") or {}
            if generation.get("mode") == "document" and generation.get("path"):
                # A repository document: name its file, so it can be read.
                where += f" (the repository document {generation['path']})"
        heading = (section or {}).get("heading") or annotation.on.get("section")
        if heading:
            where += f", section {heading!r}"
        if not plain or title or on_code or heading:
            lines.append(where + ".")
        if annotation.on.get("path"):
            span = annotation.on.get("start_line")
            end = annotation.on.get("end_line")
            cited_files.add(str(annotation.on["path"]))
            lines.append(
                f"On the code {annotation.on['path']}"
                + (f":{span}-{end}" if span and end else "")
            )
        quote = annotation.on.get("quote")
        if on_code and annotation.anchor_state == "changed":
            lines.append(
                "The code there has been edited since they selected it; the "
                "lines above are where the closest match is now."
            )
        elif on_code and annotation.anchor_state == "detached":
            lines.append("That code is no longer in the file.")
        if quote and on_code:
            lines.append(
                "They selected this code:\n```\n" + _clip(quote, 1500) + "\n```"
            )
        elif quote:
            lines.append("They selected:\n" + _quote(_clip(quote, 600)))
        block = annotation.on.get("block")
        if block and _squash(block) != _squash(quote or ""):
            lines.append("In this passage:\n" + _quote(_clip(block, _MAX_BLOCK)))
        if whole_page:
            markdown = str((page or {}).get("markdown") or "")
            lines.append("The page reads:\n" + _quote(_clip(markdown, _MAX_PAGE)))
            code = cited_code(page or {}, markdown)
            if code:
                lines.append(
                    "Code the page cites:\n"
                    + "\n".join(f"- {_cite(c)}" for c in code[:40])
                )
                cited_files.update(str(c.get("file") or "") for c in code)
        if section:
            lines.append(
                "The section reads:\n"
                + _quote(_clip(section["markdown"], _MAX_SECTION))
            )
            code = cited_code(page or {}, section["markdown"])
            if code:
                lines.append(
                    "Code this section cites:\n"
                    + "\n".join(f"- {_cite(c)}" for c in code[:12])
                )
                cited_files.update(str(c.get("file") or "") for c in code)
        thread = store.thread(annotation.id)[:-1]
        if thread:
            lines.append(
                "Earlier in this thread:\n"
                + "\n".join(
                    f"- {'agent' if a.author == 'agent' else 'person'} ({a.kind}): "
                    # An answer is what a later change builds on: keep it whole.
                    + _clip(_squash(a.text), 4000 if a.author == "agent" else 800)
                    for a in thread
                )
            )
        ask = {
            "question": "Their question",
            "request": "Their message",
        }.get(annotation.kind, "The change they ask for")
        text = annotation.text.strip()
        # With nothing around it, their message is the prompt, as in a terminal.
        lines.append(f"{ask}:\n{text}" if lines else text)
        parts.append("\n\n".join(lines))
    if designs:
        named = ", ".join(designs)
        parts.append(
            DESIGN_CHANGE.format(
                designs=named, verb="is" if len(designs) == 1 else "are"
            )
        )
    notes = standing_notes(store, pages_seen, cited_files)
    if notes:
        parts.append("## Standing notes\n" + "\n".join(notes))
    if context:
        parts.append(context)
    if not plain:
        ids = ", ".join(a.id for a in annotations)
        parts.append(f"Return one result for each of: {ids}.")
    return "\n\n".join(parts) + "\n"
