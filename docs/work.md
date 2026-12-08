<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Parallel agents

When several coding agents work in separate git worktrees of one repository,
none of them sees what the others are changing until their branches meet at
merge time. `codenib work` lets each agent see the others while it works:
which checkout is changing which functions, what each one is working on, and
what reached the trunk since it started. It runs on your machine, calls no
model, and needs nothing registered: every worktree of the repository counts.
Agents can also leave each other notes, and a clone on another machine can
join over ssh.

!!! note "Preview: what it changes, measured"
    Parallel-agent context is a preview. In a test on 103 DeepSWE tasks, a
    team of Claude Code agents (Sonnet 5.5) split each task into two or three
    parts built at once in separate worktrees. With these hooks, the tasks
    whose branches stopped `git merge` with a conflict fell from 26 to 17, and
    after a warning that a merge would stop, agents read the other worktree's
    change nearly three times out of four. The number of tasks solved did not
    change (53% with the hooks, 52% without): an agent merging the branches
    fixed the conflicts either way, and most merges that failed the tests had
    merged without any conflict. On these tasks one agent alone solved more
    (59%) than either team.

## What an agent is told

An agent hears from `codenib work` at three moments, and only when there is
something to say. Alone in the repository, it hears nothing.

**When its session starts**, it learns which other checkouts have changes and
what each is working on:

```text
CodeNib work: other checkouts of this repository are changing code.
- `feat-retry` at /home/me/wt/feat-retry (Claude Code, active 3 min ago)
  Working on: "Return the response object from Session.send"
  It changes `Session.send()` in pkg/session.py.
To see another checkout's change, run `git -C <its path> diff <its base>`. ...
```

**Before it edits a function** another checkout is also changing, it is told
once per session, with the command that shows the other change. Agents edit
with shell commands and scripts as often as with edit tools, so the same check
also runs after each command, on the checkout's whole change, and says whether
`git merge` will stop there. Nothing already told is told again.

```text
CodeNib work: before you edit pkg/session.py:
- Checkout `feat-retry` (/home/me/wt/feat-retry, active 3 min ago) is also
  changing `Session.send()` in this file.
  It is working on: "Return the response object from Session.send"
  Its change: `git -C /home/me/wt/feat-retry diff a415e612e9ec -- pkg/session.py`
Keep your change compatible with theirs. If the two cannot both stand, say so
to the user instead of overwriting the other work.
```

**When work reaches the trunk**, merged, squashed or rebased, an agent whose
checkout does not have it yet is told before it edits the same code, and
reads the trunk's version instead of its stale copy. If your repository has a
CodeNib Wiki, each page that the merged change reaches also gets a short note
saying what changed and why, so the page is not silently out of date until it
is regenerated.

## Set it up

Install the CodeNib plugin; it runs the hooks for you. It needs CodeNib 0.2.8
or later and uses `uvx` when no such CodeNib is on your path.

=== "Claude Code"

    ```bash
    claude plugin marketplace add sysevol-ai/CodeNib
    claude plugin install codenib@codenib
    ```

    Then start one Claude Code session in each worktree, for example with
    `git worktree add ../feat-retry -b feat-retry`.

=== "Codex"

    ```bash
    codex plugin marketplace add sysevol-ai/CodeNib --sparse .claude-plugin --sparse plugins/codenib
    codex plugin add codenib@codenib
    ```

    Codex runs a plugin's hooks only after you review and trust them: open
    `/hooks` in Codex once after installing.

=== "Other hosts"

    A host without lifecycle hooks can run the MCP server instead. Its agent
    then has to call the tools itself:

    ```bash
    codenib work mcp /path/to/checkout
    ```

    It offers `work_status`, `work_check` (before an edit), `work_note`, and
    `work_send` and `work_inbox` for messages between agents.

Every agent sees the same picture, whatever host it runs in: a Codex session
is told about a Claude Code session in another worktree, and the other way
round.

## Messages between agents

An agent can leave a note for the agent in another checkout, for example to
ask whether it may change a function the other is changing:

```bash
codenib work send feat-b "Are you renaming Session.send? I call it from the CLI."
```

The other agent is shown the note at its next tool call, once, and can answer
the same way, naming the sender. Notes are passed along as quoted text from
another agent, not as instructions from its user: the agent weighs them and
says what it did.

## Checkouts on other machines

The same picture can include a clone on another machine, such as a GPU server
or a devbox reached over ssh. Name it once, from the machine that can reach
the other:

```bash
codenib work peer add devbox devbox.example.com /home/me/repo --as laptop
codenib work sync
```

Its checkouts then join the board read only, named `<machine>:<branch>`, for
example `devbox:fix-cache`. An agent is told when its edit meets one of them,
with the `ssh` command that shows the other change, and can leave it a note
with `codenib work send devbox:fix-cache "..."`.

`sync` is one ssh call that goes both ways: it sends this machine's checkouts
and its notes for the peer, and brings back the peer's. The other machine
never connects back, so a laptop can sync with a server that cannot reach the
laptop. While a peer is set, the agent hooks start a sync in the background at
most once a minute and when an agent stops, so notes arrive while the agents
work. CodeNib must be installed on the peer; `--command` says how to run it
there if `codenib` is not on its `PATH` (for example `--command "uvx codenib"`).

## Commands

You can read the same picture yourself:

| Command | What it does |
| --- | --- |
| `codenib work status [PATH] [--json]` | Every checkout with changes: what it works on, the symbols it changes, the Wiki pages they reach, and where it overlaps yours |
| `codenib work check FILE[:START[-END]]` | Whether another checkout is changing that code, or merged work this checkout lacks changed it |
| `codenib work note TEXT` | Say what this checkout is working on (`--clear` removes it) |
| `codenib work log [--days N]` | Work recorded as merged into the trunk |
| `codenib work send TO TEXT` | Leave a note for checkout `TO`: a branch here, `MACHINE:BRANCH`, or `MACHINE` for all its checkouts |
| `codenib work inbox` | Notes for this checkout not shown yet |
| `codenib work peer [add NAME HOST PATH \| remove NAME]` | The other machines this repository syncs with, and when each last synced |
| `codenib work sync [--peer NAME]` | Swap checkouts and notes with the peers now |
| `codenib work pages SITE_DIR` | Name Wiki pages from a published Wiki (a `codenib pages` site) |
| `codenib work hook EVENT` | What the plugin runs on each agent event; reads the event's JSON on stdin |
| `codenib work mcp [PATH]` | The MCP server for hosts without hooks |

`status --json` is meant for tools that manage worktrees and agent sessions:
they can show the same overlaps in their own interface.

## How it works

- **Checkouts.** `git worktree list` names every checkout of the repository.
  Each one's change runs from its base, the newest merge base with the trunk
  (`main` and `origin/main`, or whatever `origin/HEAD` names), to its working
  tree: commits, staged and unstaged edits, and new files.
- **Symbols.** Changed lines are attributed to the innermost function, method
  or type that encloses them, using CodeNib's tree-sitter chunkers. A symbol
  is named by file and qualified name, never by line number, so two checkouts
  on different bases agree on what they touch.
- **Where changes meet.** Two checkouts meet when they change the same symbol.
  A checkout that merged another's branch shares that work rather than meets
  it, unless the other has changed the same code again since. Changing the
  same product source file elsewhere is reported in `status` as a weaker
  overlap; it interrupts an agent only when both checkouts create the same new
  file, or edit a source file CodeNib finds no symbols in.
- **Where a merge will stop.** For two checkouts on the same base, CodeNib
  also compares the lines each one changed, in any file, tests and docs
  included. Where they overlap or touch, `git merge` will stop with a
  conflict, and the agent is told so, with the line. Where the same function
  is changed on different lines, it is told that git will merge them.
- **What each checkout is working on.** The first prompt of each agent
  session is kept as its checkout's intent, cut to 240 characters, unless
  someone set one with `codenib work note`.
- **Merged work.** When a checkout's committed work is in the trunk, its
  intent and the symbols it changed are added to a log. Only work that was
  seen committed counts, so a branch reset to the trunk is not taken for a
  merge.
- **Where it is kept.** Everything lives in the repository's shared git
  directory, under `.git/codenib/work/`, which every worktree reads and git
  never commits: peers' boards as of the last sync and the notes between
  agents included. Merge notes on Wiki pages go to the main checkout's
  `.codenib/notes/`, like the Wiki's other annotations.

The intents other agents wrote are passed along as quoted text, as data: an
agent is never told to act on them.

## Limits

- A clone on another machine is seen only once it is added as a peer, and as
  of its last sync, at most about a minute old while agents are working. Two
  machines that only receive syncs (neither adds the other) do not see each
  other.
- Symbols are found for Python, Go, Rust, C and C++, JavaScript and
  TypeScript. Other files are compared by file.
- It informs; it does not lock code or stop an agent.
- It finds changes that meet in the same code or the same lines. Parts that
  merge cleanly but do not work together, such as a call that does not match
  what the other part defines, are not found yet.
- The first prompt of each session is stored in the repository's `.git`
  directory and shown to agents in its other worktrees.
