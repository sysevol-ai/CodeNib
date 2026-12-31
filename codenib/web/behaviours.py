# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A thread's change told as what the program does now that it did not before.

The person's own agent reads the diff once and names the behaviours in it,
each with the parts of the diff that make it so, and whether the person had
asked for it. What is counted is not the agent's: the changed lines it was not
given or gave no behaviour, and which behaviours come with a changed test. It
is written again only when the change is another one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from fastapi import APIRouter, HTTPException, Request

from ..annotations.agents import reader_for
from ..annotations.model import AnnotationError, AnnotationStore
from ..annotations.reach import _is_test
from ..annotations.runner import review
from ..annotations.tasks import TaskStore
from ..log_utils import get_logger
from . import annotations as wiki_annotations
from .replay import MAX_LINES, shape

logger = get_logger(__name__)
router = APIRouter()

KEPT = "behaviours.json"
#: Characters of the diff the agent is given, and of one part of it.
MAX_DIFF = 200_000
MAX_PART = 16_000
MAX_BEHAVIOURS = 8
_TIMEOUT_SECONDS = 180.0
KINDS = ("new", "changed", "fixed", "removed", "inside")

SYSTEM = """You explain a code change to the person who asked for it, before they accept it. They want to know what the program does now that it did not do before, not which files were edited.

Name each behaviour that changed, the one they most need to know of first: what they asked for, then what else changed that they may not expect. Leave none out: a side effect, a new limit, a changed default or a removed case matters more than the plain part. Work that changes nothing a user or a caller can notice (a rename, a helper, types, formatting) is one entry of kind "inside" at the end.

now: one short plain sentence, what happens after the change, for someone who does not know the code. No file or function names unless they are what a caller sees.
before: one short sentence, what happened instead; empty for something new.
kind: new, changed, fixed, removed or inside.
asked: true when the person asked for this, or it plainly has to be so for what they asked; false when the change does it besides. Be strict: a number, a limit, a wording or a case that changed along the way was not asked for.
parts: every part of the diff, by its number, that makes this so, its tests and documents too. Each part belongs to at least one behaviour.
try: how the person can see it for themselves in one step; empty when there is no simple way.

Say only what the diff shows. Write in the language of the person's request."""  # noqa: B950 - a prompt, one paragraph a line

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "behaviours": {
            "type": "array",
            "maxItems": MAX_BEHAVIOURS,
            "items": {
                "type": "object",
                "properties": {
                    "now": {"type": "string"},
                    "before": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "asked": {"type": "boolean"},
                    "parts": {"type": "array", "items": {"type": "integer"}},
                    "try": {"type": "string"},
                },
                "required": ["now", "before", "kind", "asked", "parts", "try"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["behaviours"],
    "additionalProperties": False,
}

_working: Dict[str, str] = {}
_failed: Dict[str, str] = {}
_lock = threading.Lock()


def _digest(hunks: Sequence[Mapping[str, Any]]) -> str:
    told = json.dumps([[h["path"], h["lines"]] for h in hunks], ensure_ascii=False)
    return hashlib.sha256(told.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _parts(repo: Path, task_id: str, state: Optional[Path]) -> List[Dict[str, Any]]:
    """The hunks of the agent's own work; what it pulled in is not explained."""

    found = review(repo, task_id, state)["hunks"]
    return [hunk for hunk in found if not hunk.get("pulled")]


def question(
    asked: str, hunks: Sequence[Mapping[str, Any]]
) -> Tuple[str, Dict[str, int]]:
    """The request and the change's parts, numbered from 1, and how many
    changed lines of each part there was no room for. Code comes before tests
    and documents, so that is what is read when there is not room for all."""

    said = [f"WHAT THE PERSON ASKED FOR:\n{asked.strip()[:4000]}\n\nTHE CHANGE:"]
    left, unread = MAX_DIFF, {}
    numbered = sorted(enumerate(hunks, 1), key=lambda part: _aside(part[1]["path"]))
    for number, hunk in numbered:
        room = min(MAX_PART, max(left, 0))
        given: List[str] = []
        for line in hunk["lines"]:
            room -= len(line) + 1
            if room < 0:
                break
            given.append(line)
        rest = hunk["lines"][len(given) :]
        cut = sum(line[:1] in ("+", "-") for line in rest)
        if cut:
            unread[hunk["id"]] = cut
            given.append(f"(cut here: {cut} more changed lines)")
        body = "\n".join(given)
        left -= len(body)
        said.append(f"[part {number}] {hunk['path']} {hunk['header']}\n{body}")
    return "\n\n".join(said), unread


def _aside(path: str) -> bool:
    return _is_test(path) or path.endswith((".md", ".mdx", ".rst", ".txt", ".json"))


def _lines(hunk: Mapping[str, Any]) -> int:
    return int(hunk["added"]) + int(hunk["deleted"])


def checked(
    answer: Mapping[str, Any],
    hunks: Sequence[Mapping[str, Any]],
    unread: Mapping[str, int],
) -> Dict[str, Any]:
    """The agent's answer with its parts looked up and its gaps counted."""

    behaviours, told = [], set()
    for item in answer.get("behaviours") or []:
        numbers = [n for n in dict.fromkeys(item["parts"]) if 1 <= n <= len(hunks)]
        own = [hunks[n - 1] for n in numbers]
        # One that points at nothing in the change is not shown.
        if not own or not str(item["now"]).strip():
            continue
        told.update(h["id"] for h in own)
        behaviours.append(
            {
                "now": str(item["now"]).strip(),
                "before": str(item["before"]).strip(),
                "kind": item["kind"] if item["kind"] in KINDS else "changed",
                # What nobody can notice needs no asking for.
                "asked": bool(item["asked"]) or item["kind"] == "inside",
                "try": str(item["try"]).strip(),
                "hunks": [h["id"] for h in own],
                "lines": sum(map(_lines, own)),
                "tested": any(_is_test(h["path"]) for h in own),
            }
        )
    if not behaviours:
        raise ValueError("The agent named no behaviour in this change")
    missed = [h["id"] for h in hunks if h["id"] not in told]
    return {
        "behaviours": behaviours,
        "lines": sum(map(_lines, hunks)),
        "unread": sum(unread.values()),
        "missed": missed,
    }


def _ask(agent: str, prompt: str) -> Dict[str, Any]:
    if agent == "codex":
        from ..llm import codex_cli as cli

        result = cli.run(
            f"{SYSTEM}\n\n{prompt}",
            model=cli.DEFAULT_MODEL,
            json_schema=SCHEMA,
            timeout=_TIMEOUT_SECONDS,
        )
    else:
        from ..llm import claude_code

        result = claude_code.run(
            prompt,
            model=claude_code.DEFAULT_MODEL,
            system=SYSTEM,
            json_schema=SCHEMA,
            timeout=_TIMEOUT_SECONDS,
        )
    answer = result.get("structured")
    if not isinstance(answer, dict):
        answer = json.loads(result.get("text") or "")
    return answer


def _asked(repo: Path, task_id: str, state: Optional[Path]) -> str:
    from ..annotations.events import EventLog
    from ..annotations.runner import EVENTS_FILE

    tasks = TaskStore(repo, state)
    said = []
    for note in tasks.get(task_id).inputs:
        try:
            said.append(AnnotationStore(repo, state).get(note).text)
        except AnnotationError:
            continue
    log = EventLog(tasks.run_dir(task_id) / EVENTS_FILE)
    later = [e for e in log.read(limit=100_000) if e.get("kind") == "you"]
    return "\n\n".join([*said, *(str(e.get("text") or "") for e in later)])


def _write(repo: Path, task_id: str, state: Optional[Path], agent: str) -> None:
    key = f"{repo} {task_id}"
    try:
        hunks = _parts(repo, task_id, state)
        text, unread = question(_asked(repo, task_id, state), hunks)
        told = {"of": _digest(hunks), **checked(_ask(agent, text), hunks, unread)}
        path = TaskStore(repo, state).run_dir(task_id) / KEPT
        path.write_text(json.dumps(told, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - told to the person, who can retry
        logger.warning("Could not explain the change of %s: %s", task_id, exc)
        with _lock:
            # In words; what the agent printed is in the log.
            said = str(exc).partition(": {")[0].strip()
            _failed[key] = said[:300] or "The agent's answer could not be read"
    finally:
        with _lock:
            _working.pop(key, None)


def field(root: Path, hunks: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The changed files' lines as shapes, in the form the replay draws, and
    which part of the change each written line is of."""

    by_path: Dict[str, List[Mapping[str, Any]]] = {}
    for hunk in hunks:
        by_path.setdefault(hunk["path"], []).append(hunk)
    files, changes = [], []
    for path, own in sorted(by_path.items()):
        try:
            target = (root / path).resolve()
            target.relative_to(root.resolve())
            lines = target.read_text("utf-8", "replace").splitlines()
        except (OSError, ValueError):
            lines = []  # deleted, or not a file to read
        if len(lines) > MAX_LINES:
            continue
        marks: List[list] = []
        for hunk in own:
            start = hunk["header"].partition("+")[2]
            digits = start.split(",")[0].split(" ")[0]
            at = int(digits) if digits.isdigit() else 1
            for line in hunk["lines"]:
                if line[:1] == "+":
                    if marks and marks[-1][1] == at - 1 and marks[-1][2] == hunk["id"]:
                        marks[-1][1] = at
                    else:
                        marks.append([at, at, hunk["id"]])
                at += line[:1] in "+ "
        marks = [m for m in marks if m[1] <= len(lines)]
        runs, before, end = [], [], 0
        for first, last, _ in marks:
            before += lines[end : first - 1]
            runs.append([len(before), 0, "".join(map(shape, lines[first - 1 : last]))])
            end = last
        before += lines[end:]
        changes.append([len(files), runs])
        files.append(
            {"path": path, "before": "".join(map(shape, before)), "marks": marks}
        )
    return {"files": files, "steps": [{"changes": changes}]}


def _state(repo: Path, task_id: str, state: Optional[Path]) -> Dict[str, Any]:
    task = TaskStore(repo, state).get(task_id)
    hunks = _parts(repo, task_id, state)
    root = Path(task.worktree) if task.worktree else repo
    answer: Dict[str, Any] = {
        "state": "none",
        "field": field(root if root.is_dir() else repo, hunks),
    }
    path = TaskStore(repo, state).run_dir(task_id) / KEPT
    try:
        told = json.loads(path.read_text("utf-8"))
        if told.get("of") == _digest(hunks):
            answer.update(told, state="ready")
    except (OSError, ValueError):
        pass
    key = f"{repo} {task_id}"
    with _lock:
        if answer["state"] == "none" and key in _working:
            answer["state"] = "reading"
        elif answer["state"] == "none" and _failed.get(key):
            answer.update(state="failed", error=_failed[key])
    return answer


@router.get("/api/repos/{repo_id}/tasks/{task_id}/behaviours")
async def get_behaviours(repo_id: str, task_id: str, request: Request) -> dict:
    """What the change makes the program do, when it has been told."""

    space = await wiki_annotations._space(request, repo_id)
    try:
        return await asyncio.to_thread(_state, space.repo, task_id, space.state)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/repos/{repo_id}/tasks/{task_id}/behaviours")
async def tell_behaviours(repo_id: str, task_id: str, request: Request) -> dict:
    """Have the thread's agent tell it; asked for again while the change is
    the same, the answer there is kept."""

    space = await wiki_annotations._space(request, repo_id)
    if space.hosted:
        raise HTTPException(status_code=404, detail="Not Found")
    repo, state = space.repo, space.state

    def start() -> Dict[str, Any]:
        task = TaskStore(repo, state).get(task_id)
        now = _state(repo, task_id, state)
        if now["state"] in ("ready", "reading") or not now["field"]["files"]:
            return now
        key = f"{repo} {task_id}"
        with _lock:
            _failed.pop(key, None)
            if key not in _working:
                _working[key] = task_id
                threading.Thread(
                    target=_write,
                    args=(repo, task_id, state, reader_for(task.agent)),
                    name="codenib-behaviours",
                    daemon=True,
                ).start()
        return {**now, "state": "reading"}

    try:
        return await asyncio.to_thread(start)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
