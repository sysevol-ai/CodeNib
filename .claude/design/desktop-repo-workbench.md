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

- Python: wiki, web, annotations, threads, llm and CLI tests on the merged
  tree; the unit tier (its only failures also fail on main, from this
  machine's umask and editable install).
- Rust: `workbench.rs` tests with real git; the SSH test against a user-level
  sshd (git over ssh, starting CodeNib there, `/api/health` through the
  tunnel, stopping it); `cargo check --tests` of the Tauri crate on Linux with
  stubbed GTK.
- Window: `tools/check.mjs` in Chromium, light and dark, against real
  `codenib wiki` services: checkouts and overlay, Map marks, hosts, add on a
  host, task pane with follow-up and merge, threads in the Inbox, doc
  breakage and related docs, the herdr menu item.
- **Real agents:** on a fixture, Claude Code 2.1.333 (a question; a change,
  a `--resume` follow-up, a merge) and Codex 0.172.0 (a change and an
  `exec resume` follow-up): events streamed, structured results landed as
  answers, sessions resumed with their context.
- **Real repositories:** Flask (60 docs, 278 links) and Requests (17 docs,
  86 links) through `codenib wiki --generate --model
  anthropic/claude-sonnet-5-5`; doc breakage 0 after fixing a false positive
  (`hello.create_app` resolved into a test fixture).
- **Blind A/B** of document evidence and the docs-aware outline
  (`docs/experiments/wiki_doc_evidence_ab_2026_12.md`): `wiki_doc_outline`
  is now on for new local Wikis, `wiki_doc_evidence` stays off.

Bugs found by these runs and fixed: current Claude models refuse
`temperature` (LiteLLMChat now drops it); the doc grounder's test-fixture
false positive; task events showing the agent reading `.codenib/` notes.

## Open

- **Built and tested on macOS; not yet clicked through by a person.** The
  Desktop workflow on Apple silicon (run 46672985134, ad hoc signed, no
  notarization secrets) passed: the Rust tests, bundling Python and this
  CodeNib, building CodeNib.app and the disk image, the bundle and
  notarization-readiness checks, and the app's own CodeNib on a repository.
  Its first run (46671129290) caught a Mac-only bug, now fixed: macOS's
  `cp -n` exits 1 when it skips a file, so carrying notes failed there. The
  disk image is in that run's artifacts for a person to open; the window
  itself has been checked in Chromium against real services, not in macOS's
  WebKit view.
- **herdr: run, except the remote attach.** With herdr 0.9.5 (release
  binary, checksum-verified, isolated home): the app's local line made a
  focused workspace labelled with the repository and branch, rooted at the
  worktree (no server running: it started one first), and attached in a
  terminal; its remote line, over ssh to a test sshd, made the workspace on
  the host and left herdr's server running there. `herdr --remote <alias>`
  itself was not run end to end here, because the test host's alias lives in
  a separate ssh config herdr's own ssh does not read; a real alias in
  `~/.ssh/config` has no such gap.
- `wiki_doc_evidence`: before trying again, require both a `D#` and an `E#`
  citation for any docs/code disagreement.
