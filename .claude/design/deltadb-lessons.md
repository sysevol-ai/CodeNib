# What DeltaDB suggests for CodeNib

> **Status, 2026-12-31:** A proposal, not started: `codenib/annotations` has no turn fencing yet.

Notes of 2026-12-22. What is said of Delta comes from notes the user gave us
(Zed's blog posts and delta.dev/docs); only the thread, subagent, worktree and
review pages of its docs were read again here.

## In one line

Take the event log, the turn numbers and the link from a line to the step that
wrote it. Do not build a replicated store: git and a worktree per task already
do that job for one person's machine.

## Where CodeNib stands

| Idea | CodeNib today | Judgement |
|---|---|---|
| Event log is the record, screens are drawn from it | Each task has an append-only `events.jsonl` with sequence numbers; the conversation and the crew's tracks are drawn from it. The task's state is a separate JSON file | Extend: make state follow from the log |
| Fenced turns: recorded, duplicate, fenced | None. A task could be started twice and the two runs removed each other's worktree; the start now refuses a task that already runs, in this process only | First |
| Line to the tool call that wrote it | `git blame` to a commit, repository memory to a session | Second; edits made through a shell need a diff after each command, since edit calls alone miss them |
| Anchors to spans with an identity | Notes are found again by their snippet and the lines around it | Later: needs every edit recorded, people's own included. Until then, a hybrid: follow recorded edits, fall back to the snippet |
| Copy-on-write checkouts | `git worktree` | Measure first; worth it if large repositories start slowly |
| `.agents/prepare`, `.agents/linked` | A change uses the project's `.venv`; nothing is prepared | Cheap to read the same files; would let one setup serve both tools |
| Replicated worktrees, several people in one file | None | Not ours: private and local is the point |

## Fencing, concretely

Every start of a turn takes the next number of its task, kept in the task's
record under its lock. Every write by that run carries the number. A write with
an older number is refused as `fenced`, and its run stops its agent and leaves
the worktree alone. The same rule covers a restart, two windows, two services
on one repository, and several agents that go for one candidate or one branch.

It does not replace every lock: taking the next number must itself be atomic
(a compare-and-swap), and an outside effect, such as removing a folder or
moving a branch, has to check the number at that moment. For a branch, git has
this built in: `git update-ref <ref> <new> <old>`.

## Naming a state: base commit + edits + environment

Good as the name of a candidate, as it says where the candidate came from. Not
good as the key of a compile cache:

- Two lists of edits can end in the same text. Keyed by edits, the second one
  compiles again; keyed by content, it is a hit.
- A set of edits names a state only if each edit records what it was made on.

So keep two:

- **Lineage**: base commit + edit ids + environment id. For replay and for
  asking which edit helped.
- **Cache key**: hash of the build's input files (git's tree hash is one, if
  all inputs are tracked) + hash of the environment + the build command and
  its flags.

The environment hash is of contents: lockfile, compiler and its version,
driver and runtime libraries, target device. A version typed by hand goes
stale without anyone noticing. A result measured on hardware also needs the
machine in its record, not in the compile key.
