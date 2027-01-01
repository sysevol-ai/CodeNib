# A measuring service: kernels that are measured elsewhere

**Status: first cut on a branch (2026-12-31).** A thread can show and follow a
search that a measuring service holds. Handing the service's tools to the
thread's agent, and the readings of [kernel-instrument.md](kernel-instrument.md),
are not built.

## The point

CodeNib measures a kernel itself on the machine it runs on (`codenib/tune`):
CPU, Metal, and CUDA where that machine has an NVIDIA GPU. A kernel for a
server GPU, worked on from a Mac, is measured by something else: a service
that owns the GPU, compiles each version, checks its answer and times it.

Such a service is the engine, and CodeNib is the window. CodeNib does not grow
a second engine beside it, and the service does not ship a screen. What crosses
between them is **one record**: the same record the thread's sheet already
draws for a kernel measured here.

## Decisions

- **The service has two faces on one MCP server.** *Tools* are for the model:
  the agent of a thread proposes versions and asks for measurements through
  them, in any agent and any ADE. *Resources* are for the application: CodeNib
  reads them, the model never sees them. A service that has only tools can be
  driven from CodeNib's threads, but its readings stay text in a conversation.
- **Data crosses, not pictures.** The service sends numbers and words; CodeNib
  draws them in its own sheet. No screen comes from the service (no embedded
  page), and no model reads a chart back into numbers.
- **CodeNib owns the contract.** `codenib/tune/record.py` says what a record
  is and refuses the rest. A key it does not name is dropped, so nothing is
  drawn that was not looked at here. The service follows the window, not the
  other way round.
- **A reading says who measured it.** A record read from a service carries
  `source` (set by CodeNib, never believed from the answer), and the sheet says
  "Measured by NAME on MACHINE, not by CodeNib". Its versions cannot be kept
  from the window, and the thread offers no measurement on this machine.
- **A service is the person's own command.** It is named in `measuring.json`
  in the person's CodeNib folder (`~/.codenib`), never in a project: opening a
  project only reads it. The command runs where CodeNib's own service runs. For
  a project opened on the GPU machine that is that machine; from a Mac the
  command can be `ssh HOST …`.
- **One command for one read.** CodeNib starts the command, reads one resource
  and lets it end. Nothing is kept running, so there is no owner to recover.

## How a thread comes to show a search

1. The person names a service: `{"services": {"gpu-box": {"command": [...]}}}`.
2. Every thread's agent is then told that the service exists, and that it says
   which search it works in with `tune show SERVICE SEARCH`
   (`codenib/tune/cli.py`, answered by `Tune.show`).
3. CodeNib reads that search at the service and keeps the checked record as the
   thread's `trials`. A name the service does not hold is answered with the
   searches it does hold. The thread shows the search from that first reading
   on, also while nothing in it has a time yet.
4. While the thread is looked at, the window asks for the search to be read
   again (`POST …/tasks/{id}/search`): every 5 s while it runs, and once a
   minute after it has ended, since a search may be taken up again. One read
   at a time: a tick is skipped while the read before it has not answered. A
   read that fails leaves what was shown, and the sheet says since when and
   why. A read is kept only while the thread still follows the search it set
   out to read: the service can take seconds to answer, and an answer that
   comes after the agent named another search would undo that choice, and be
   the search read again from then on. `service.show` is given the source the
   read set out from and compares it under the lock of the thread's store, in
   the same step as the write (found in review of the pull request that added
   this).

## What is kept apart, and why

A thread either holds what CodeNib measured in it or shows what a service
holds. It never holds both.

- **What was measured here is never replaced.** `service.show` looks at
  `source` under the lock of the thread's store in the same step as the
  write, so a search read while the thread began to measure here is dropped.
- **Nothing here measures into a search or moves its files.** In a thread
  that shows a search, `Tune._own` refuses `start`, `try`, `probe` and `use`,
  and keeping a version from the window is refused before an agent is stopped
  for it. The reason is not tidiness: `Tune.put` puts a version's files into
  the worktree from the folder CodeNib keeps of each version, and of a
  service's versions it keeps none. Without the refusal, `use 0` would take
  every file the record names out of the worktree. A new way to act on a
  thread's versions has to call `_own` first.
- **The review is of the worktree's change.** It shows none of a service's
  versions: they are not in the worktree.

## The record a service sends

Two resources, JSON, over MCP:

- `measure://searches` → `{"schema": 1, "searches": [{"id", "title", "state"}]}`
- `measure://searches/ID` → the record below. `state` is `running` or `ended`.

| Where | Field | Meaning |
|---|---|---|
| top | `schema` | `1`. Another number is refused |
| top | `title`, `state`, `total` | The search's name, `running` or `ended`, and how many versions it has when not all are sent (at most 400: those that took the lead and the newest) |
| top | `kernel` | `{function, path}` |
| top | `chips[]` | At least one: what it was measured on |
| chip | `id`, `name` | A short id (`cuda`) and the name shown (`H100 PCIe`) |
| chip | `before` | What the baseline takes, in ms. It may be missing until the baseline is timed; no version is `timed` on a chip that lacks it, since every time shown is a share of it |
| chip | `baseline` | What every version is checked against and timed beside, where it is not the code before: `the reference` |
| chip | `machine`, `how` | Where, and the timing rule in one sentence |
| chip | `input`, `also[].at` | The main workload in words, and the other workloads |
| chip | `limit` | `{ms, name, why}`: a least time that was measured |
| top | `versions[]` | In the order tried |
| version | `id`, `title`, `why` | The service's own id, one line of what it does, and the reason given |
| version | `path`, `diff`, `files[]` | The file it changes and its change as a unified diff against what it was made from |
| version | `parent`, `by` | The version it was made from, and who made it |
| version | `on.CHIP` | What was found, below |
| result | `state` | `timed`, `wrong` (its answer), `failed` (not measurable, with `stage`), `measuring`, `none` |
| result | `saved`, `verdict` | The share of the baseline's time it saves, as the service compared them itself, and `faster`, `same` or `slower`. A `timed` result must say `saved` |
| result | `over` | `{id, verdict, saved}` beside the best version until then |
| result | `at[]` | `{at, verdict, saved}` at each other workload |
| result | `evidence`, `note`, `stage` | The service's name for the measurement, a sentence, and where a failed one stopped |
| result | `range`, `won`, `turns`, `pairs`, `checked` | Optional: what a measurer that counts turns knows |
| top | `best`, `before`, `probes` | The leading version; where the baseline's time goes; experiments that need not answer right |

`timed` means the answer was checked first. A service that times a version
whose answer it did not check must not call it `timed`.

## Not built

- **The agent's tools.** CodeNib does not hand a service's tools to the
  thread's agent. An agent has them only if the person set the service up in
  that agent's own settings. Next: pass them with the thread, and give each
  thread a name of its own at the service.
- **That the search is this thread's.** `show` takes the agent's word for
  which search the thread is about. Nothing ties the search to the thread's
  code yet.
- **A search no thread started.** A person cannot open a service's search from
  the window; the list resource is read only to answer an agent that named a
  search wrongly. Whether such a search may be shown at all is the person's
  decision (see kernel-instrument.md, "only from a thread").
- **A version's change.** The diff is in the record; the sheet does not show
  it, and a version cannot be taken as a branch. That needs the files of a
  version from the service.
- **The readings.** Least times, the tight resource, the flow between stages
  and the roles of warps are not in the record. They come as new optional
  fields once a service measures them; a field is added here only with the
  part of the sheet that draws it.
- **Public pages.** Nothing in `docs/` describes this while no service that
  people can install speaks it.

## Checks

- `test/tune/test_kernel_record.py`: what is kept, what is refused and why.
- `test/tune/test_tune.py`: what CodeNib measures itself is a record a
  service could send.
- `test/tune/test_measuring_service.py`: the reader against a real MCP server
  in a child process: a list, a record, a refusal, a command that quits or
  never answers.
- `test/web/test_measuring_route.py`: the agent's `show`, the re-read, that a
  thread's own measurement is kept, and that nothing measures into a search
  or takes a file out of the worktree.
- `desktop/app/tools/trials-check.mts` and steps `19-*` of `window-check.sh`,
  with `stub-measuring.py`: a service written by hand, with no MCP package,
  whose search goes on each time it is read, and one that has only begun.
- The reader was run on `mcp` 2.0.0, 2.3.0 and 2.4.1, the range
  `pyproject.toml` allows: the unit gate and the app's bundle install the
  newest of it, not the one `uv.lock` pins.
