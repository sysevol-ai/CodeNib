# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Read finished work for doc updates without the app open.

The desktop app reads the next finished thread while its Inbox is open
(``codenib.web.doc_updates``). A person who works only in Claude Code or
Codex gets the same through the agent's own hooks (``codenib work hook``):
when a session starts, stops or ends, the hook starts ``codenib docs read``
in the background, which reads what has finished since and leaves the
proposals for review with ``codenib docs``.

What counts as finished is the same in both places (``next_thread``): a
CodeNib task once the person finished it, a session once it has been quiet
for ``IDLE_SECONDS`` or, with Claude Code, once it ended, and a session
again once it went on for ``MORE_REQUESTS`` more requests after it was read.
One reader runs per repository at a time, whichever process started it
(``reader_lock``).

Nothing is read in a repository where doc updates were never turned on, in
the app's Inbox or with ``codenib docs watch on``: a read uses the person's
own agent. ``CODENIB_DOC_UPDATES=0`` turns the hooks' part off.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple

try:  # POSIX; elsewhere one reader per process only
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from . import doc_updates as core
    from .trajectories import Thread

# A hook runs on every turn of a session: what it calls here imports only the
# standard library, and the reader (``doc_updates``) is loaded to read.

log = logging.getLogger(__name__)

#: Where the proposals and the ledger live (``doc_updates.STORE_DIR``).
STORE_DIR = Path(".codenib") / "doc-updates"

#: A Claude Code or Codex session this quiet is taken as finished.
IDLE_SECONDS = 15 * 60
#: A session read before is read again after this many more requests.
MORE_REQUESTS = 2
#: How often, at most, the repository's documents are checked.
DOC_CHECK_SECONDS = 10 * 60
#: How often, at most, a hook starts a reader (a session's end always may).
SPAWN_SECONDS = 5 * 60
#: The most threads one ``codenib docs read`` reads before it stops.
MAX_READS = 3
#: Set for the reader and the agent it runs, whose own hooks then do nothing.
READER_ENV = "CODENIB_DOC_READER"
OFF_ENV = "CODENIB_DOC_UPDATES"

_READING = ".reading"
_SPAWNED = ".spawned"
_LOG = "reader.log"
_LOG_LIMIT = 200_000


def next_thread(
    threads: List["Thread"],
    ledger: Dict[str, Any],
    now: float,
    ended: Iterable[str] = (),
) -> Optional[Tuple["Thread", int]]:
    """The oldest thread that ended since watching began and was not read
    (or went on since), with the request to read it from. A thread whose key
    is in ``ended`` is known to have ended, quiet or not."""

    from . import trajectories

    ended = set(ended)
    since = float(now if ledger.get("since") is None else ledger["since"])
    seen = ledger.get("threads") or {}
    for thread in sorted(threads, key=trajectories.updated_seconds):
        updated = trajectories.updated_seconds(thread)
        if updated < since:
            continue
        if thread.source == "codenib":
            if thread.outcome not in ("done", "rejected"):
                continue
        elif thread.key not in ended and now - updated < IDLE_SECONDS:
            continue
        entry = seen.get(thread.key)
        if entry is None:
            return thread, 0
        if thread.source == "codenib" or entry.get("status") == "working":
            continue
        done = int(entry.get("requests") or 0)
        if thread.requests - done >= MORE_REQUESTS:
            return thread, done
    return None


def reader_lock(repo: Path) -> Optional[IO[str]]:
    """Hold the repository's reader lock until the returned file is closed;
    None when a reader holds it already (in this process or another)."""

    path = Path(repo) / STORE_DIR / _READING
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+")
    except OSError:
        return None
    if fcntl is None:  # pragma: no cover - Windows: this process only
        return handle
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def reader_busy(repo: Path) -> bool:
    """Whether a reader holds the repository's lock now."""

    if not (Path(repo) / STORE_DIR / _READING).exists():
        return False
    handle = reader_lock(repo)
    if handle is None:
        return True
    handle.close()
    return False


def _docs_due(store: "core.ProposalStore", now: float) -> bool:
    """Take the turn to check the documents, unless they were checked lately."""

    with store.lock:
        ledger = store.ledger()
        if now - float(ledger.get("docs_checked") or 0) < DOC_CHECK_SECONDS:
            return False
        ledger["docs_checked"] = now
        store.save_ledger(ledger)
    return True


def read_one(
    repo: Path, agent: str, ended: Iterable[str] = ()
) -> Optional[Dict[str, Any]]:
    """Read the next finished thread; the proposal, or None when there was
    nothing to read or another reader is at work. With no thread, a person who
    asked for this read themselves gets the first document that no longer
    holds fixed. A reader started on its own does not: a repository can hold
    many such documents, and each fix uses the person's agent. The caller
    holds no reader lock."""

    from . import doc_updates as core
    from . import trajectories

    repo = Path(repo)
    handle = reader_lock(repo)
    if handle is None:
        return None
    try:
        store = core.ProposalStore(repo)
        ledger = store.ledger()
        if not ledger.get("watching"):
            return None
        now = time.time()
        picked = next_thread(trajectories.list_threads(repo), ledger, now, ended)
        if picked is not None:
            thread, start = picked
            full = trajectories.load(repo, thread.key) or thread
            proposal = core.begin(store, full, agent, start)
            return core.finish(store, dict(proposal), full)
        if os.environ.get(READER_ENV) or not _docs_due(store, now):
            return None
        doc = core.next_doc_fix(store, core.broken_docs(repo))
        if doc is None:
            return None
        proposal = core.begin_fix(store, doc, agent)
        return core.finish_fix(store, dict(proposal))
    finally:
        handle.close()


def read_finished(
    repo: Path, agent: Optional[str] = None, ended: Iterable[str] = ()
) -> List[Dict[str, Any]]:
    """Read up to ``MAX_READS`` finished threads (what ``codenib docs read``
    does); the proposals made."""

    from . import doc_updates as core

    agent = agent or core.default_agent()
    if agent is None:
        return []
    ended = list(ended)
    made = []
    for _ in range(MAX_READS):
        proposal = read_one(repo, agent, ended)
        if proposal is None:
            break
        made.append(proposal)
        if str(proposal.get("thread", {}).get("source")) == "docs":
            break
    return made


def repository_root(cwd: str) -> Optional[Path]:
    """The main checkout of the repository ``cwd`` is in, where the app keeps
    the ledger; None outside a repository."""

    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                cwd,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    common = Path(out.stdout.strip()) if out.returncode == 0 else None
    if common is None or not str(common):
        return None
    if common.name == ".git":
        return common.parent
    try:
        top = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(top.stdout.strip()) if top.returncode == 0 else None


def hooks_on() -> bool:
    return not os.environ.get(READER_ENV) and os.environ.get(
        OFF_ENV, "1"
    ).strip().lower() not in ("0", "false", "no", "off")


def watched(repo: Path) -> bool:
    """Whether doc updates are on here (never made by asking)."""

    try:
        ledger = json.loads(
            (Path(repo) / STORE_DIR / "ledger.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    return isinstance(ledger, dict) and bool(ledger.get("watching", True))


def spawn(repo: Path, ended: Iterable[str] = ()) -> str:
    """Start ``codenib docs read`` in the background, unless the hooks' part
    is off, doc updates are off here, a reader is at work, or one was started
    lately (a session that ended is always read). Says what it did."""

    ended = [key for key in ended if key]
    if not hooks_on():
        return "doc updates off"
    if not watched(repo):
        return "doc updates not on here"
    directory = Path(repo) / STORE_DIR
    stamp = directory / _SPAWNED
    now = time.time()
    try:
        if not ended and now - stamp.stat().st_mtime < SPAWN_SECONDS:
            return "reader started lately"
    except OSError:
        pass
    if reader_busy(repo):
        return "reader at work"
    argv = [sys.executable, "-m", "codenib", "docs", "read", "--repo", str(repo)]
    for key in ended:
        argv += ["--ended", key]
    # The hook runs in the repository: PYTHONSAFEPATH keeps its modules
    # (CodeNib's own source, when that is the repository) out of the way.
    env = {**os.environ, READER_ENV: "1", "PYTHONSAFEPATH": "1"}
    log_path = directory / _LOG
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > _LOG_LIMIT:
            log_path.write_text("", encoding="utf-8")
        with open(log_path, "a", encoding="utf-8") as out:
            subprocess.Popen(
                argv,
                cwd=str(repo),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        stamp.touch()
    except OSError as exc:
        return f"could not start the reader: {exc}"
    return "reader started" + (f" for {', '.join(ended)}" if ended else "")


def waiting(store: "core.ProposalStore") -> List[Dict[str, Any]]:
    """Proposals with edits for the person to review, newest first."""

    return [
        p
        for p in store.list()
        if p.get("status") == "needs_review" and (p.get("edits") or [])
    ]


def untold(store: "core.ProposalStore") -> List[Dict[str, Any]]:
    """Proposals waiting for review that no session was told of yet; they
    count as told from now on."""

    found = waiting(store)
    if not found:
        return []
    with store.lock:
        ledger = store.ledger()
        told = list(ledger.get("told") or [])
        fresh = [p for p in found if p.get("id") not in told]
        if fresh:
            ledger["told"] = (told + [p["id"] for p in fresh])[-200:]
            store.save_ledger(ledger)
    return fresh


__all__ = [
    "IDLE_SECONDS",
    "MORE_REQUESTS",
    "READER_ENV",
    "next_thread",
    "read_finished",
    "read_one",
    "reader_busy",
    "reader_lock",
    "repository_root",
    "spawn",
    "untold",
    "waiting",
    "watched",
]
