# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Bring the board to agents through their lifecycle hooks.

Agents seldom call a tool they were merely offered, so the board is handed to
them where they already are. Claude Code and Codex take the same hook output,
``{"hookSpecificOutput": {"hookEventName": ..., "additionalContext": ...}}``:

- **SessionStart**: who else is changing code in this repository, and merged
  work this checkout does not have yet. Silent when nobody else is.
- **UserPromptSubmit**: the first prompt of a session becomes this checkout's
  intent, so other agents can read what it is working on. When the board has
  changed since the agent last heard, the new board is added.
- **PreToolUse** on an edit: if another checkout is changing the same symbol,
  or merged work this checkout lacks changed it, say so once per session.
- **PostToolUse** on a tool that can change files, a shell command included:
  the same check for the checkout's whole change as it now stands, since an
  agent edits as often with a script as with an edit tool. Each symbol is
  told once per session, whichever hook told it.
- **Stop**: look at the checkout again, so committed work is seen before it
  is merged and its worktree removed.
- **SessionEnd** (Claude Code): nothing for the board; see doc updates below.

The same hooks keep the repository's docs from finished work
(``codenib.wiki.doc_watch``) where doc updates are on: SessionStart, Stop and
SessionEnd start ``codenib docs read`` in the background, which reads the
sessions that finished (one that just ended, at once), and SessionStart tells
the agent, and Claude Code the person, of edits waiting for review with
``codenib docs``. ``CODENIB_DOC_UPDATES=0`` leaves this out. The reader's own
agent runs these hooks too; they do nothing there.

The same hooks carry the repository's memory (``codenib.memory``): past
sessions and commits about the code a task names or a tool touches. Set
``CODENIB_MEMORY=0`` to leave it out.

A hook never fails the agent's turn: any error is logged and the hook exits 0.
"""

from __future__ import annotations

import hashlib
import json
import os
import traceback
from pathlib import Path
from typing import Any, Optional

from .board import Board, EditHit, load_board
from .render import edit_warning, session_brief
from .store import WorkStore, clip, utc_now

EVENTS = ("session-start", "prompt", "pre-edit", "post-tool", "stop", "session-end")
_EVENT_NAMES = {
    "session-start": "SessionStart",
    "prompt": "UserPromptSubmit",
    "pre-edit": "PreToolUse",
    "post-tool": "PostToolUse",
    "stop": "Stop",
    "session-end": "SessionEnd",
}
#: Events whose hook output can add to the agent's context.
_CONTEXT_EVENTS = ("session-start", "prompt", "pre-edit", "post-tool")
_AGENTS = {"claude": "claude-code", "codex": "codex"}
#: Claude Code's file tools and Codex's patch tool.
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "apply_patch")
#: Tools after which the checkout may have changed.
CHANGING_TOOLS = EDIT_TOOLS + ("Bash", "NotebookEdit", "shell", "exec_command")
#: The most files one hook tells about.
MAX_WARNED_FILES = 5
#: A prompt is a task headline, not a transcript.
MAX_PROMPT_INTENT = 240
_LOG_LIMIT = 200_000


def _output(event: str, text: str, notice: str = "") -> str:
    out: dict[str, Any] = {}
    if text and event in _CONTEXT_EVENTS:
        out["hookSpecificOutput"] = {
            "hookEventName": _EVENT_NAMES[event],
            "additionalContext": text[:9_500],
        }
    if notice:
        out["systemMessage"] = notice
    return json.dumps(out) if out else ""


#: What the person sees from this hook (Claude Code shows ``systemMessage``).
_notices: list[str] = []


def _signature(board: Board) -> str:
    """Changes to this when what others do changes, not when time passes."""

    digest = hashlib.sha256()
    for other in board.others():
        digest.update(f"{other.where}\0{other.intent}\0".encode())
        digest.update("\0".join(other.changes.symbols or other.changes.files).encode())
    return digest.hexdigest()[:20]


def _mark_active(board: Board, agent: str, session: str) -> None:
    here = board.here
    if here is None:
        return
    here.entry = board.store.update_checkout(
        here.path,
        branch=here.worktree.branch,
        agent=_AGENTS.get(agent, agent),
        session=session or None,
        active=utc_now(),
    )


def _brief_once(board: Board, session: str, *, update: bool) -> str:
    """The brief if the board changed since this session last heard it."""

    store = board.store
    state = store.session(session) if session else {}
    signature = _signature(board)
    if state.get("brief") == signature:
        return ""
    text = session_brief(board)
    heard_before = bool(state.get("brief"))
    state["brief"] = signature
    if session:
        store.save_session(session, state)
    if text and update and heard_before:
        text = text.replace(
            "CodeNib work: other checkouts", "CodeNib work (update): other checkouts", 1
        )
    return text


def _messages(board: Board, *, sync: bool = True) -> str:
    """Messages left for this checkout, shown once; starts a peer sync if due."""

    from .peers import mark_read, messages_text, sync_soon, unread

    if sync:
        sync_soon(board.store, board.root)
    found = unread(board)
    mark_read(board, found)
    return messages_text(found)


def _memory(event: str, payload: dict[str, Any]) -> tuple[str, str]:
    """The memory part of a hook; never lets a memory failure cost the work part."""

    if os.environ.get("CODENIB_MEMORY", "1").strip().lower() in (
        "0",
        "false",
        "no",
        "off",
    ):
        return "", "memory off"
    try:
        from ..memory import hooks as memory_hooks

        handler = {
            "session-start": memory_hooks.session_start,
            "prompt": memory_hooks.prompt,
            "post-tool": memory_hooks.post_tool,
        }.get(event)
        return handler(payload) if handler else ("", "")
    except Exception as exc:  # noqa: BLE001 - logged by run_hook's caller
        return "", f"memory error {exc!r}"


def _joined(*parts: tuple[str, str]) -> tuple[str, str]:
    text = "\n\n".join(t for t, _ in parts if t)
    reason = "; ".join(r for _, r in parts if r)
    return text, reason


def _doc_updates(event: str, agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    """The doc-updates part of a hook: start a reader, and at a session's
    start tell of edits waiting for review. Never costs the other parts."""

    try:
        from ..memory.hooks import READ_ONLY_ENV
        from ..wiki import doc_watch

        if not doc_watch.hooks_on():
            return "", "docs off"
        if os.environ.get(READ_ONLY_ENV, "").strip() == "1":
            # A change the app runs: the app reads it once it is finished.
            return "", "docs: the app's task"
        root = doc_watch.repository_root(str(payload.get("cwd") or os.getcwd()))
        if root is None or not doc_watch.watched(root):
            return "", "docs not on here"
        ended = []
        if event == "session-end" and agent == "claude":
            name = Path(str(payload.get("transcript_path") or "")).stem
            name = name or str(payload.get("session_id") or "")
            if name:
                ended.append(f"claude-code:{name}")
        did = doc_watch.spawn(root, ended)
        text = _doc_news(root, agent) if event == "session-start" else ""
        return text, f"docs: {did}"
    except Exception as exc:  # noqa: BLE001 - logged by run_hook's caller
        return "", f"docs error {exc!r}"


def _doc_news(root: Path, agent: str) -> str:
    """Edits waiting for review that no session was told of yet."""

    from ..wiki import doc_updates as core
    from ..wiki import doc_watch

    fresh = doc_watch.untold(core.ProposalStore(root))
    if not fresh:
        return ""
    lines = []
    for proposal in fresh[:5]:
        edits = proposal.get("edits") or []
        paths = sorted({str(e.get("path") or "") for e in edits})
        title = str((proposal.get("thread") or {}).get("title") or "").strip()
        lines.append(
            f"- {proposal['id']}: {len(edits)} edit"
            f"{'' if len(edits) == 1 else 's'} to {', '.join(paths)}"
            + (f", from {clip(title, 80)!r}" if title else "")
        )
    count = len(fresh)
    if agent == "claude":
        _notices.append(
            f"CodeNib: {count} doc update{'' if count == 1 else 's'} from finished "
            "work ready to review (codenib docs list)"
        )
    return (
        "CodeNib read finished work on this repository and proposes edits to "
        "its docs, waiting for the person's review:\n"
        + "\n".join(lines)
        + "\nMention this to the person once, in a line, where it fits; do not "
        "stop their task for it. `codenib docs show ID` prints an edit set, "
        "`codenib docs apply ID` writes it (`--keep 1,3` writes some of its "
        "edits) and `codenib docs reject ID` drops it. Apply or reject only "
        "when the person says so."
    )


def session_start(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    return _joined(
        _work_session_start(agent, payload),
        _memory("session-start", payload),
        _doc_updates("session-start", agent, payload),
    )


def _work_session_start(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    board = load_board(str(payload.get("cwd") or os.getcwd()))
    if board is None:
        return "", "skipped: not a git repository"
    session = str(payload.get("session_id") or "")
    _mark_active(board, agent, session)
    text = "\n\n".join(
        t for t in (_brief_once(board, session, update=False), _messages(board)) if t
    )
    return text, f"{len(board.others())} other busy checkouts"


def prompt(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    return _joined(_work_prompt(agent, payload), _memory("prompt", payload))


def _work_prompt(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    board = load_board(str(payload.get("cwd") or os.getcwd()))
    if board is None or board.here is None:
        return "", "skipped: not a git repository"
    session = str(payload.get("session_id") or "")
    here = board.here
    entry = here.entry
    text = str(payload.get("prompt") or "").strip()
    first_of_session = entry.get("intent_session") != session
    values: dict[str, Any] = {
        "branch": here.worktree.branch,
        "agent": _AGENTS.get(agent, agent),
        "session": session or None,
        "active": utc_now(),
    }
    if text and first_of_session and entry.get("intent_source") != "note":
        values.update(
            intent=clip(text, MAX_PROMPT_INTENT),
            intent_source="prompt",
            intent_session=session,
        )
    here.entry = board.store.update_checkout(here.path, **values)
    brief = "\n\n".join(
        t for t in (_brief_once(board, session, update=True), _messages(board)) if t
    )
    return brief, "intent recorded" if "intent" in values else "active"


def _line_range(source: str, needle: str) -> Optional[tuple[int, int]]:
    if not needle:
        return None
    index = source.find(needle)
    if index < 0:
        return None
    start = source.count("\n", 0, index) + 1
    return start, start + needle.count("\n")


def _patch_targets(patch: str) -> dict[str, list[str]]:
    """Codex ``apply_patch`` text: each file with the old lines of its hunks."""

    targets: dict[str, list[str]] = {}
    current: Optional[str] = None
    for line in patch.splitlines():
        for marker in ("*** Update File: ", "*** Add File: ", "*** Delete File: "):
            if line.startswith(marker):
                current = line[len(marker) :].strip()
                targets.setdefault(current, [])
                break
        else:
            if current and line[:1] in ("-", " ") and not line.startswith("*** "):
                targets[current].append(line[1:])
    return targets


def _edit_ranges(
    root: Path, tool: str, tool_input: dict[str, Any]
) -> list[tuple[str, list[tuple[int, int]]]]:
    """``(relative file, 1-based line ranges)`` an edit is about to change."""

    def relative(raw: str) -> Optional[str]:
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            path = root / path
        try:
            return path.resolve().relative_to(root).as_posix()
        except ValueError:
            return None

    def read(rel: str) -> Optional[str]:
        try:
            return (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    whole = (1, 10**9)
    found: list[tuple[str, list[tuple[int, int]]]] = []
    if tool == "apply_patch":
        patch = str(
            tool_input.get("input")
            or tool_input.get("patch")
            or tool_input.get("command")
            or ""
        )
        if isinstance(tool_input.get("command"), list):
            patch = "\n".join(str(p) for p in tool_input["command"])
        for name, old_lines in _patch_targets(patch).items():
            rel = relative(name)
            if rel is None:
                continue
            source = read(rel)
            ranges = []
            if source is not None:
                for old in old_lines:
                    if old.strip():
                        hit = _line_range(source, old)
                        if hit:
                            ranges.append(hit)
            found.append((rel, ranges or [whole]))
        return found
    rel = relative(str(tool_input.get("file_path") or ""))
    if rel is None:
        return found
    source = read(rel)
    if tool == "Write" or source is None:
        return [(rel, [whole])]
    olds = [str(tool_input.get("old_string") or "")]
    for edit in tool_input.get("edits") or ():
        if isinstance(edit, dict):
            olds.append(str(edit.get("old_string") or ""))
    ranges = [r for r in (_line_range(source, old) for old in olds) if r]
    return [(rel, ranges or [whole])]


def _untold(hits: list[EditHit], warned: set[str]) -> list[EditHit]:
    """``hits`` cut to the symbols this session has not been told about."""

    fresh = []
    for hit in hits:
        untold = set(hit.keys) - warned
        cut = hit.only(untold) if untold else None
        if cut is not None:
            fresh.append(cut)
            warned.update(cut.keys)
    return fresh


def _warn(board: Board, session: str, found: dict[str, list[EditHit]], *, after: bool):
    state = board.store.session(session) if session else {}
    warned = set(state.get("warned") or ())
    texts = []
    for rel, hits in found.items():
        fresh = _untold(hits, warned)
        if fresh and len(texts) < MAX_WARNED_FILES:
            texts.append(edit_warning(rel, fresh, board, after=after))
    if session and texts:
        state["warned"] = sorted(warned)[-500:]
        board.store.save_session(session, state)
    return texts


def pre_edit(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    tool = str(payload.get("tool_name") or "")
    if tool not in EDIT_TOOLS:
        return "", f"skipped: {tool or 'no tool'}"
    board = load_board(str(payload.get("cwd") or os.getcwd()), record=False)
    if board is None or board.here is None:
        return "", "skipped: not a git repository"
    if not board.others() and not board.store.merged(days=14):
        return "", "nobody else"
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return "", "skipped: no tool input"
    found = {
        rel: board.check_edit(rel, ranges)
        for rel, ranges in _edit_ranges(board.root, tool, tool_input)
    }
    session = str(payload.get("session_id") or "")
    texts = _warn(board, session, found, after=False)
    if not texts:
        return "", "no meeting"
    return "\n\n".join(texts), f"warned about {len(texts)} files"


def post_tool(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    return _joined(_work_post_tool(agent, payload), _memory("post-tool", payload))


def _work_post_tool(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    tool = str(payload.get("tool_name") or "")
    cwd = str(payload.get("cwd") or os.getcwd())
    if tool not in CHANGING_TOOLS:
        return _messages_only(cwd), f"skipped: {tool or 'no tool'}"
    board = load_board(cwd, record=False)
    if board is None or board.here is None:
        return "", "skipped: not a git repository"
    told = _messages(board)
    if not board.others() and not board.store.merged(days=14):
        return told, "nobody else"
    found: dict[str, list[EditHit]] = {}
    for hit in board.check_changes():
        found.setdefault(hit.file, []).append(hit)
    session = str(payload.get("session_id") or "")
    texts = _warn(board, session, found, after=True)
    if not texts:
        return told, "no meeting"
    return "\n\n".join([told] + texts if told else texts), (
        f"warned about {len(texts)} files"
    )


def _messages_only(cwd: str) -> str:
    """Messages after a tool that changes nothing, without building the board.

    A peer's message should reach an agent that is only reading, too, so this
    looks at the inbox (a file read) and builds the board only when it holds
    something.
    """

    from .git import common_dir

    common = common_dir(cwd)
    if common is None:
        return ""
    store = WorkStore(common)
    from .peers import peers, sync_soon

    root = Path(cwd)
    if peers(store):
        from .git import toplevel

        root = toplevel(cwd) or root
        sync_soon(store, root)
    inbox = store.dir / "inbox.jsonl"
    if not inbox.exists() or inbox.stat().st_size == 0:
        return ""
    board = load_board(cwd, record=False)
    return _messages(board, sync=False) if board is not None else ""


def stop(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    return _joined(_work_stop(agent, payload), _doc_updates("stop", agent, payload))


def _work_stop(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    board = load_board(str(payload.get("cwd") or os.getcwd()))
    if board is None:
        return "", "skipped: not a git repository"
    _mark_active(board, agent, str(payload.get("session_id") or ""))
    from .peers import sync_soon

    # Peers learn of the finished change now rather than at the next tool call.
    sync_soon(board.store, board.root)
    return "", "seen"


def session_end(agent: str, payload: dict[str, Any]) -> tuple[str, str]:
    return _doc_updates("session-end", agent, payload)


_HANDLERS = {
    "session-start": session_start,
    "prompt": prompt,
    "pre-edit": pre_edit,
    "post-tool": post_tool,
    "stop": stop,
    "session-end": session_end,
}


def detect_agent(payload: dict[str, Any]) -> str:
    """Which host ran the hook, when it was not said: Codex sends ``turn_id``."""

    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_PROJECT_DIR"):
        return "claude"
    if "turn_id" in payload or os.environ.get("CODEX_HOME"):
        return "codex"
    return "claude"


def run_hook(agent: str, event: str, stdin: str) -> int:
    """Entry point of ``codenib work hook``. Always exits 0."""

    from ..wiki.doc_watch import READER_ENV

    if os.environ.get(READER_ENV):
        # The agent of a doc-updates reader: CodeNib's own, not work.
        return 0
    del _notices[:]
    try:
        try:
            payload = json.loads(stdin or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if agent == "auto":
            agent = detect_agent(payload)
        text, reason = _HANDLERS[event](agent, payload)
        out = _output(event, text, " ".join(_notices))
        if out:
            print(out, flush=True)
        try:
            from .git import common_dir

            common = common_dir(str(payload.get("cwd") or os.getcwd()))
            if common is not None:
                _log_store(WorkStore(common), f"{agent} {event}: {reason}")
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001 - the contract is exit 0
        try:
            from .git import common_dir

            common = common_dir(os.getcwd())
            if common is not None:
                _log_store(
                    WorkStore(common),
                    f"{agent} {event}: error {exc}\n{traceback.format_exc()}",
                )
        except Exception:  # noqa: BLE001
            pass
    return 0


def _log_store(store: WorkStore, message: str) -> None:
    path = store.dir / "hooks.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _LOG_LIMIT:
            path.write_text("", encoding="utf-8")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{utc_now()} {message}\n")
    except OSError:
        pass


__all__ = ["CHANGING_TOOLS", "EDIT_TOOLS", "EVENTS", "detect_agent", "run_hook"]
