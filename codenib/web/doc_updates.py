# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Doc updates from finished work, over HTTP, for the Wiki on the person's
machine (behind the same session key and loopback check as annotations).

``GET /doc-updates`` lists the proposals and the recent work threads on the
repository: CodeNib tasks, Claude Code sessions and Codex sessions. While the
person keeps watching on (the default), the same call starts reading the next
thread that ended since watching began: a task once the person finished it,
a session once it has been quiet for ``IDLE_SECONDS``, and a session again
when it went on for more requests after it was read. One thread is read at a
time per repository, by the person's own agent, in the background; a
reader a session's hook started (``wiki.doc_watch``) counts as that one.

The same call checks the repository's documents against the checkout, at
most every ``DOC_CHECK_SECONDS``, and lists as ``broken`` those with
references that no longer hold and no fix proposed for as they read now
(``core.broken_docs``). The check asks no agent; a document is fixed when the
person asks for it.

The overview also counts, per lesson written, the later threads read on
its code and those that hit it again (``core.lesson_outcomes``).

``POST /doc-updates`` reads a thread the person picks (an older one, or one
read before), or with ``docs:<path>`` fixes that document's references.
``.../{id}/accept`` writes the edits they kept into the repository's files;
``.../{id}/reject`` drops the proposal.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..annotations.agents import READERS, reader_for
from ..wiki import doc_updates as core
from ..wiki import doc_watch, trajectories
from . import annotations as local

log = logging.getLogger(__name__)
router = APIRouter()

IDLE_SECONDS = doc_watch.IDLE_SECONDS
MORE_REQUESTS = doc_watch.MORE_REQUESTS
MAX_THREADS_SHOWN = 30
DOC_CHECK_SECONDS = doc_watch.DOC_CHECK_SECONDS
AGENTS = READERS

#: repository folder -> the thread key being read now.
_reading: Dict[str, str] = {}
_reading_lock = threading.Lock()
#: repository folder -> when its documents were last checked.
_docs_checked: Dict[str, float] = {}
#: repository folder -> the documents that check found broken.
_broken: Dict[str, List[Dict[str, Any]]] = {}


class ReadIn(BaseModel):
    thread: str = Field(min_length=3, max_length=260)
    agent: Optional[str] = None
    #: Read from this request on (a retry of a later part, say).
    from_request: int = Field(default=0, ge=0)


class WatchIn(BaseModel):
    on: bool


class AcceptIn(BaseModel):
    edits: Optional[List[int]] = None


def _let_go(key: str, held: Any) -> None:
    with _reading_lock:
        _reading.pop(key, None)
        held.close()


def _start(
    repo: Path,
    thread: trajectories.Thread,
    agent: str,
    from_request: int = 0,
) -> Optional[Dict[str, Any]]:
    """Begin reading ``thread``; None when another is being read here."""

    key = str(repo.resolve())
    with _reading_lock:
        if key in _reading:
            return None
        held = doc_watch.reader_lock(repo)
        if held is None:
            return None
        _reading[key] = thread.key
    store = core.ProposalStore(repo)
    try:
        full = trajectories.load(repo, thread.key) or thread
        proposal = core.begin(store, full, agent, from_request)
    except Exception:
        _let_go(key, held)
        raise

    def work() -> None:
        try:
            core.finish(store, dict(proposal), full)
        except Exception:  # noqa: BLE001 - finish records its own failures
            log.exception("reading thread %s failed", thread.key)
        finally:
            _let_go(key, held)

    threading.Thread(target=work, name="codenib-doc-updates", daemon=True).start()
    return proposal


def _start_fix(repo: Path, doc: Dict[str, Any], agent: str) -> Optional[Dict[str, Any]]:
    """Begin fixing ``doc``'s broken references; None when another thread or
    document is being read here."""

    key = str(repo.resolve())
    with _reading_lock:
        if key in _reading:
            return None
        held = doc_watch.reader_lock(repo)
        if held is None:
            return None
        _reading[key] = core.doc_fix_key(doc["path"])
    store = core.ProposalStore(repo)
    try:
        proposal = core.begin_fix(store, doc, agent)
    except Exception:
        _let_go(key, held)
        raise

    def work() -> None:
        try:
            core.finish_fix(store, dict(proposal))
        except Exception:  # noqa: BLE001 - finish_fix records its own failures
            log.exception("fixing %s failed", doc["path"])
        finally:
            _let_go(key, held)

    threading.Thread(target=work, name="codenib-doc-fix", daemon=True).start()
    return proposal


def _check_docs(repo: Path) -> None:
    """In the background, unless checked lately: find the documents with
    references that no longer hold."""

    key = str(repo.resolve())
    now = time.time()
    with _reading_lock:
        if now - _docs_checked.get(key, 0.0) < DOC_CHECK_SECONDS:
            return
        _docs_checked[key] = now

    def work() -> None:
        try:
            _broken[key] = core.broken_docs(repo)
        except Exception:  # noqa: BLE001 - checked again next time
            log.exception("could not check the documents of %s", repo)

    threading.Thread(target=work, name="codenib-doc-check", daemon=True).start()


def _settle_interrupted(
    repo: Path, store: core.ProposalStore, proposals: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Mark proposals cut off by a restart as failed: they will never finish.

    ``proposals`` may be older than the files. The reader saves its proposal
    before it lets go of ``_reading``, so under that lock a proposal still
    working on disk with no reader for its thread is truly cut off."""

    key = str(repo.resolve())
    if not any(p.get("status") == "working" for p in proposals):
        return proposals
    with _reading_lock:
        ours = key in _reading
    if not ours and doc_watch.reader_busy(repo):
        # A reader in another process (a session's hook started it) is at it.
        return proposals
    settled = []
    for proposal in proposals:
        if proposal.get("status") == "working":
            with _reading_lock:
                if _reading.get(key) != proposal["thread"]["key"]:
                    now = store.get(proposal["id"]) or proposal
                    if now.get("status") == "working":
                        now.update(status="failed", error="Stopped when CodeNib closed")
                        store.save(now)
                        store.note_thread(now["thread"]["key"], status="failed")
                    proposal = now
        settled.append(proposal)
    return settled


def _unfixed(repo: Path, seen: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The broken documents last found, but for those a fix was proposed for
    as they read now, whatever became of it."""

    return [
        {"path": doc["path"], "title": doc["title"], "references": len(doc["broken"])}
        for doc in _broken.get(str(repo.resolve()), [])
        if (seen.get(core.doc_fix_key(doc["path"])) or {}).get("hash")
        != doc.get("hash")
    ]


_next = doc_watch.next_thread


def _overview(repo: Path, watch: bool) -> Dict[str, Any]:
    store = core.ProposalStore(repo)
    ledger = store.ledger()
    threads = trajectories.list_threads(repo)
    if watch and ledger.get("watching"):
        with _reading_lock:
            busy = str(repo.resolve()) in _reading
        if not busy and not doc_watch.reader_busy(repo):
            picked = _next(threads, ledger, time.time())
            agent = core.default_agent()
            if picked and agent:
                try:
                    _start(repo, picked[0], agent, picked[1])
                except Exception:  # noqa: BLE001 - the list is still shown
                    log.exception("could not start reading %s", picked[0].key)
                ledger = store.ledger()
        _check_docs(repo)
    proposals = _settle_interrupted(repo, store, store.list())
    # A thread may have been renamed since it was read.
    names = {t.key: t.title for t in threads if t.title}
    if any(p["thread"].get("source") == "codenib" for p in proposals):
        names.update(trajectories.task_names(repo))
    for proposal in proposals:
        kept = proposal["thread"]
        kept["title"] = names.get(kept.get("key"), kept.get("title"))
        # One read before CodeNib's own sessions were left out of the list.
        if trajectories.is_own_prompt(str(proposal["thread"].get("title") or "")):
            proposal["thread"]["title"] = "A CodeNib thread"
    with _reading_lock:
        reading = _reading.get(str(repo.resolve()))
    seen = ledger.get("threads") or {}
    # The ledger was read before the proposals were listed: a reader that
    # finished in between left its proposal newer than the ledger's word.
    by_id = {p.get("id"): p for p in proposals}
    shown = []
    for thread in threads[:MAX_THREADS_SHOWN]:
        entry = seen.get(thread.key) or {}
        proposal = by_id.get(entry.get("proposal"))
        status = (proposal or {}).get("status") or entry.get("status") or "new"
        if thread.key == reading and (proposal is None or status == "working"):
            status = "working"
        shown.append(
            {
                **trajectories.thread_json(thread),
                "state": status,
                "proposal": entry.get("proposal"),
                "read_requests": entry.get("requests", 0),
            }
        )
    try:
        lessons = core.lesson_outcomes(repo, proposals)
    except Exception:  # noqa: BLE001 - the rest is still shown
        log.exception("could not count the lessons of %s", repo)
        lessons = []
    return {
        "watching": bool(ledger.get("watching")),
        "since": ledger.get("since"),
        "proposals": proposals,
        "threads": shown,
        "lessons": lessons,
        "broken": _unfixed(repo, seen),
    }


@router.get("/api/repos/{repo_id}/doc-updates")
async def overview(repo_id: str, request: Request, watch: int = 1) -> dict:
    space = await local._space(request, repo_id)
    local._local_only(space)
    return await asyncio.to_thread(_overview, Path(space.repo), bool(watch))


@router.post("/api/repos/{repo_id}/doc-updates")
async def read_thread(repo_id: str, body: ReadIn, request: Request) -> dict:
    """Read one thread the person picked, from its start."""

    space = await local._space(request, repo_id)
    local._local_only(space)
    agent = reader_for(body.agent) if body.agent else core.default_agent()
    if agent not in AGENTS:
        raise HTTPException(
            status_code=400, detail="Sign in to Claude Code or Codex to read threads"
        )
    repo = Path(space.repo)

    def go() -> Dict[str, Any]:
        if body.thread.startswith("docs:"):
            path = body.thread[len("docs:") :]
            doc = next((d for d in core.broken_docs(repo) if d["path"] == path), None)
            if doc is None:
                raise HTTPException(
                    status_code=404,
                    detail="Every reference in this document holds now",
                )
            fixing = _start_fix(repo, doc, agent)
            if fixing is None:
                raise HTTPException(
                    status_code=409,
                    detail="Another thread is being read; try again when it finishes",
                )
            return fixing
        thread = trajectories.load(repo, body.thread)
        if thread is None:
            raise HTTPException(status_code=404, detail="No such thread here")
        proposal = _start(repo, thread, agent, body.from_request)
        if proposal is None:
            raise HTTPException(
                status_code=409,
                detail="Another thread is being read; try again when it finishes",
            )
        return proposal

    return await asyncio.to_thread(go)


@router.post("/api/repos/{repo_id}/doc-updates/watch")
async def watch(repo_id: str, body: WatchIn, request: Request) -> dict:
    space = await local._space(request, repo_id)
    local._local_only(space)
    store = core.ProposalStore(Path(space.repo))

    def save() -> dict:
        with store.lock:
            ledger = store.ledger()
            ledger["watching"] = body.on
            if body.on and not ledger.get("since"):
                ledger["since"] = time.time()
            store.save_ledger(ledger)
        return {"watching": body.on}

    return await asyncio.to_thread(save)


@router.post("/api/repos/{repo_id}/doc-updates/{proposal_id}/{decision}")
async def decide(
    repo_id: str,
    proposal_id: str,
    decision: str,
    request: Request,
    body: Optional[AcceptIn] = None,
) -> dict:
    space = await local._space(request, repo_id)
    local._local_only(space)
    if decision not in ("accept", "reject"):
        raise HTTPException(status_code=404, detail="Unknown decision")
    store = core.ProposalStore(Path(space.repo))

    def act() -> dict:
        try:
            return core.decide(
                store, proposal_id, decision, body.edits if body else None
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown proposal") from None
        except (ValueError, core.DocConflict) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return await asyncio.to_thread(act)
