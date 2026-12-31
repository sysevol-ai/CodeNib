# Threads that work together

> **Status, 2026-12-31:** On main since #1271.

Status: built 2026-12-23, on the desktop branch. Code, all in
`codenib/annotations/`: `letters.py` (messages), `runner.py`
(`settle_with_parent`, `settled`), `travel.py` (machines), `workspace.py` and
`sharing.py` (disk). In the app: `lib/machines.ts`, `StepLetter.tsx`.

## Messages

An agent writes a file, `.codenib/send/<thread>.md`, so any agent that can
write a file can send. CodeNib takes it away and delivers it:

| The other thread | When it hears |
|---|---|
| Working | At its next step; an older Codex, when its turn ends |
| At rest | Now: it is given a turn |
| Its plan waits, or the person stopped it | Not until the person goes on |

Two threads stop after 8 messages without the person, whose word to either
lets them go on. A message is said to be
from an agent and is never the person's approval. In a real run the asked agent
kept silent because only a person could decide, and the asker waited for ever;
it is now told to answer that too.

## Forks and merging

A fork can go to Claude Code, Codex or both. Another kind of agent cannot read
the first one's session, so it is told what was said. A fork merges into its
parent when that rests. If they conflict, the fork's own agent, which knows why
it wrote its side, gets the merge in its worktree; CodeNib checks that no marker
is left and commits. If one is left, nothing is merged and the person decides.

A thread's change is normally committed anew each turn, so that "commit that"
means what it does in a terminal. Once a fork or another machine builds on those
commits they are kept; otherwise the shared part comes back as a conflict.

## Machines

Each machine has its own clone, service, environment and sign-in. The app is
connected to all of them and carries things between them, so they need no access
to each other. A thread travels as a git bundle of the commits the other side
lacks (48 MB at most) and what was said. Files git ignores stay behind. Nothing
moves while the app is closed: messages wait in the sender's outbox.

## Disk space

Not an overlay file system: macOS has none, and it would need a mount per
thread. Files are cloned instead (APFS, XFS, Btrfs), one copy until one changes.

| On XFS | Before | After |
|---|---|---|
| Each new thread of CodeNib itself | 164 MB | 18.5 MB |
| Three threads that each install the same packages | 1286 MB | 630 MB |

| Each thread idle for a week | 18.5 MB | 0.15 MB |

ext4 has no clones, so only the last row helps there. A finished change gives
its worktree back. One that waits for review keeps it while it is in use; once
nobody has opened the thread for seven days the folder is put away, and made
again when it is opened or goes on (1.9 s for CodeNib itself). A folder with an
edit, or an ignored file found nowhere else, stays, and so does one the person
locked. What was installed or built only there is not kept, and the agent is
told. A folder that was only half made, as when the disk was full, is made anew:
the next turn would commit what is missing as deleted.

## Not done

- The real Codex program has sent, heard, taken over and merged, but with a
  scripted model behind it. A run with its own model is still to do.
- The two-machine run used two services on one computer, with real Claude Code.
  Opening a clone on an SSH host from the fork box has not been clicked through.
- Disk use on APFS is not measured.
