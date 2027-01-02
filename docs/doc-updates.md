<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Doc updates

What you teach an agent in a session usually stays in that session: why a
setting has the value it has, a trap that cost an afternoon, a rule you set.
Doc updates has your own agent read each session once it has finished and
propose edits to the repository's own docs, such as `CLAUDE.md`, `AGENTS.md`
and pages under `docs/`. You review each edit, and nothing is written until
you accept it. The docs stay in git, so every agent and every teammate reads
what was learned.

## What gets proposed

An edit records something a reader of the code could not work out alone:

| Kind | What it records |
| --- | --- |
| Decision | A choice and the reason for it |
| Gotcha | A trap and how to avoid it |
| Convention | A rule you set for the repository |
| Dead end | An approach that was tried and does not work |

A session gives three edits at most, and most give none. A summary of what a
session did, or anything the code or git history already shows, is not
proposed. Each edit names the file and the passage it changes, and CodeNib
checks that the passage is still there and that the code names in the new
text exist before it shows you the edit.

Doc updates also checks the docs against the code. When a page points to a
file or a function that has moved or gone, the app lists that page: open
**Board**, then **List**. Finding these pages uses no agent. Your agent proposes
a fix when you press **Fix** beside a page, or when you run `codenib docs read`
and no session is waiting to be read.

## Turning it on

In the desktop app, doc updates is on once you open a repository. Proposals
appear on the board, in the Review column.

Without the app, run this once in the repository:

```bash
codenib docs watch on
```

With the CodeNib plugin installed in Claude Code or Codex, the plugin then
reads sessions as they finish. A Claude Code session is read when it ends, and
any session is read after it has been quiet for 15 minutes. Only work that
finishes after you turn doc updates on is read.

Each read runs on your own Claude Code or Codex sign-in, in the background.
The sessions are read from the transcripts Claude Code and Codex already keep
on your machine.

## Reviewing in a terminal

When edits are waiting, the next session in the repository says so: Claude
Code shows a line, and the agent is told too, so you can ask it to show or
apply them. You can also review them yourself:

```bash
codenib docs list
```

| Command | What it does |
| --- | --- |
| `codenib docs list` | Edits waiting for review (`--all` for every proposal) |
| `codenib docs show ID` | One proposal's edits as a diff, with the reason for each |
| `codenib docs apply ID` | Write its edits into the docs (`--keep 1,3` writes only those) |
| `codenib docs reject ID` | Drop it |
| `codenib docs watch [on \| off]` | Turn doc updates on or off here, or say which |
| `codenib docs read` | Read the sessions that have finished now, instead of waiting for the plugin |

`apply` writes nothing if a file has changed since the edit was proposed, so
an edit never lands on text it was not written for.

Set `CODENIB_DOC_UPDATES=0` to stop the plugin from starting reads. The app's
board and the commands above still work.
