# Mac app: a repository workbench centred on its Wiki

Design memo for turning the Mac app (`desktop/`) from "one folder, one Wiki"
into "one repository, many checkouts, one Wiki". Records the decisions made
with the user (2026-11-30), the architecture as built, and what is open.

## Decisions

1. **One Wiki per repository**, built on its Wiki source checkout (default
   branch). Every other checkout (worktree, task worktree, clone on this Mac
   or an SSH host) shows only how it differs: an overlay, never a second Wiki.
2. **A change task is a visible, persistent worktree** at
   `~/CodeNib/worktrees/<owner>/<repo>/<task>` on the Wiki's host, branch
   `codenib/task-<id>`. Finish: merge into the Wiki source's branch (the Mac
   app's default), push and open a PR, apply hunks, discard, or leave it.
   Remote tasks keep running while the Mac sleeps; a task never spans hosts.
3. **The agent pane belongs to a task**, not a terminal: structured events
   (read / edit / run, each with the pages citing the file), follow-ups that
   resume the same session, and every session ends as something to review.
   "Open in Terminal" is the escape hatch; no terminal emulator, no pane
   layout manager (that is herdr's ground).
4. **Repository docs are the Wiki's skeleton**; generated pages fill the gaps;
   citations join the two. Authority: intent and usage → docs; behaviour →
   code; generated pages are never authoritative. Freshness checks report
   **hard breakage only** (a file or a module member that is gone): the
   2026-11 OpenWiki claim probe found "a dependency changed" does not predict
   errors (13 % vs 10 %, p = 1.0).

## Architecture

| Piece | Where |
| --- | --- |
| Repository identity (normalised origin, else first commit), worktree discovery, a checkout's diff from the Wiki's commit, `~/.ssh/config` hosts, remote start/status/stop scripts, the SSH tunnel | `desktop/src-tauri/src/workbench.rs` (no Tauri; tests run anywhere, one against a real sshd when `CODENIB_TEST_SSH_*` is set) |
| Tauri commands for checkouts, worktrees, hosts; a Wiki source on a host (detached `codenib wiki --port 0 --api-port 0`, address read from its log, `ssh -N -L` per repository on its own connection) | `desktop/src-tauri/src/checkouts.rs`, `lib.rs` |
| Port 0 and the `CodeNib API is ready:` line | `codenib/web/ports.py`, `codenib/cli.py`, `codenib/web/launcher.py` |
| Overlay: patch + files + moved → pages and docs reached | `codenib/web/overlay.py` (`POST /api/repos/{id}/overlay`) |
| Persistent task worktrees, merge / PR / apply, events, follow-ups | `codenib/annotations/runner.py`, `agents.py`, `events.py`; routes in `codenib/web/annotations.py` |
| Threads in the Inbox | `codenib/threads/inbox.py`, `codenib/web/threads_inbox.py` |
| Docs grounded in code, hard breakage, placement and coverage, conventions, GitHub Wiki, promote | `codenib/wiki/doc_grounding.py`, `repo_docs.py`; routes in `codenib/web/app.py` |
| Window | `desktop/app/src/components/app/Checkouts.tsx`, `TaskPane.tsx`, `DocsChain.tsx`, `InboxView.tsx` |

The window still reaches every service only through `api`; a host's Wiki is a
local port like any other.

## Verified

- Python: wiki, web, annotations, threads and CLI tests on the merged tree.
- Rust: `workbench.rs` tests with real git; the SSH test against a user-level
  sshd (git over ssh, starting CodeNib there, `/api/health` through the
  tunnel, stopping it); `cargo check --tests` of the Tauri crate on Linux with
  stubbed GTK. The app itself was not run on a Mac in this round.
- Window: `tools/check.mjs` in Chromium, light and dark, against real
  `codenib wiki` services on a fixture: checkouts and overlay, Map marks,
  hosts, add on a host, a change task run by a stand-in streaming Claude Code
  (pane, follow-up, merge), threads in the Inbox, doc breakage and related
  docs.

## Open

- **No real model run** of stream-json with structured output, `--resume`
  and `codex exec resume`; checked from the CLIs' help and binaries only.
- **D# doc evidence and the doc-aware outline** are off by default
  (`wiki_doc_evidence`, `wiki_doc_outline`) until the blind A/B
  (`scripts/wiki_doc_evidence_ab.py`) is run.
- **herdr interop** ("open this worktree in herdr") is not decided.
- **Notes live in each checkout's `.codenib/`**, so switching the Wiki source
  leaves them with the old one.
- A writer for a host's Wiki is chosen from this Mac's agents, though it runs
  with the host's.
