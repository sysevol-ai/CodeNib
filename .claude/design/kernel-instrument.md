# The kernel instrument

> **Status, 2026-12-31:** three directions of the user's from one day, and the
> first cut that follows them. The user chose to merge that cut before the
> later stages. Those stages and the removals under **Open** wait for the
> user's word.

The instrument is how CodeNib shows kernel work: what was measured of a kernel,
which version is faster and why. This note says where it lives in the window,
where its readings may come from, and which questions it has to answer.

## What the user decided

- **No place of its own.** The page called System ADE was a screen apart from
  threads, opened from a project's first page and from ⌘K, with no conversation
  beside it. The user: "我觉得不应该单独开一个system ade 这样跟codenib兼容性太差了
  你看看怎么做design打通，整体ui 什么的也要接纳并蓄", and later "至少不要再出现
  system ade". The name is not used in the window.
- **No recorded readings.** Shown the transpose example in their own app, whose
  first page listed an H100 run though no thread had run, the user asked
  "这个怎么是没有thread跑就生成了？从哪冒出来的？" and then said "我觉得不应该有
  这种录好的东西，太诡异了". The reading of it here: the window shows something
  as measured only when a thread of the app measured it, in that thread. The
  files of a project's `measurements/` folder are not a source of readings,
  whoever wrote them.
- **Start from the tuning engineer's day.** "我觉得我们还需要重点思考性能调优工程师
  的日常，计算图是怎么流动的？warp specilaztion怎么体现？是否到达sol了？各种
  寄存器压力瓶颈在哪？我们需要的不仅是profiler和ade的结合，更是一种超越".
- **Cut now, then merge.** Told that this cut takes the size sweep out of the
  window until a thread can run one, and that public pages said the screen was
  in the app, the user answered: "我们codenib ADE现在应该立刻切离独立的system ade
  界面，然后merge". The app is the ADE; the board is not a screen of it.

Do not bring back a screen that draws measurement files, an import of them, or
a list of them on a project's first page.

## What a session gives today

One channel measures for a thread: `codenib/tune`. A change task on the
person's machine tells its agent of it (`tune.hint`), the agent asks through
files in its worktree, and CodeNib itself builds, checks the answer and times,
one kernel at a time on a machine. What it finds is kept with the task
(`Task.trials`), outside the worktree, so an agent cannot write a number.

| The agent asks | CodeNib measures | Shown in the thread |
| --- | --- | --- |
| `start` | the kernel as it is; the least it could take (a kernel that only moves the data); the share of the time that waits for memory, by line | the sheet's head and its held lines |
| `try` | a version against the code before, in turns, until the difference is told from chance; a faster one at up to three other sizes | a row for each version, with its verdict and range |
| `probe` | the kernel with something left out | what that part costs |

`Versions.tsx` draws this at the end of the conversation and in review.

The removed screen read only `measurements/*.json`
(`codenib/web/datapath.py::told`). Nothing in a session writes those files
(the agent's measuring of #1298 was removed in #1301). Their writers were the screen's
own buttons, a script run by hand, and files checked in with an example. That
is why its panels appeared with no thread.

## The questions, and where each answer is to come from

The instrument is laid out by what the engineer asks, not by what each tool
prints. Each answer is one sentence, the reading under it, and the lines of
code it points to.

| The engineer asks | The reading | A thread has it today |
| --- | --- | --- |
| Has it reached the speed of light? | The time against the least it could take at this size, and which bound holds it: memory, arithmetic or the launch | Yes, for memory: `start` measures the copy |
| Which resource is the tight one? | Registers a thread, and how many blocks an SM holds by registers, shared memory, warps and blocks; the smallest is the tight one, with how many registers to shed for the next block | No. `lens/_ncu.py` reads it from Nsight; no thread asks for it |
| How does the graph flow? | The stages of a pipeline as lanes, with the time in each and what passes between them; the same graph as separate launches, fused, and as one persistent kernel | No. The lanes exist (`ade/`), fed by recorded files |
| How does warp specialization show? | A lane for each role: its warps, its registers, the share of its time it waits at a barrier, and how fast it runs alone; the slower role is the tight one | No. Not built; the records hold only where a grid waits (`sync_sites`) |
| What did the change do to the machine code? | The instructions of both versions by source line | No. `lens/system.py` records them; no thread asks for it |
| Does it hold at every size? | The curve over sizes, beside the copy | No. `lens/sweep.py` measures it from the screen's button, not from a thread |
| What was tried, and why? | Each version with its reason and verdict, and what was left out | Yes |

## Beyond a profiler in an ADE

A profiler watches one run. An ADE edits code in a conversation. Put together,
an agent runs the profiler and pastes numbers. Four things go past that:

- **Experiments, not profiles.** Every reading is a comparison with a control
  that was run beside it: the code before, the kernel that only moves the data,
  the kernel with a stage left out, the same kernel with one parameter changed.
  A counter is evidence under an answer, never the display. Leaving a part out
  says what it costs; a profile can only say where time was seen.
- **The search follows the tight resource.** When registers hold a kernel, the
  next version sheds registers; when it is at the speed of light, the thread
  says so and stops. The agent reads the same readings as the person, as text
  from the channel.
- **Tied to the code graph.** A reading points to lines, and an edited function
  to every kernel it is compiled into (`Kernels.tsx` in a thread;
  `lens/impact.py` attributes compiled instructions to source functions).
- **A ledger of what was tried.** Each version keeps its reason and its
  verdict, so a refuted idea is not tried again, and the way down a kernel can
  be read afterwards.

## The lens as its own layer (asked 2026-12-31, not decided)

Shown the questions above, the user asked whether all of it has to be built in
the app, or whether to build an agent-friendly lens (a profiler) that agents
reach through a vision model or MCP, with the app as its prototype: "我们ADE作为
原型，然后整体开一个agent friendly lens (profiler)?"

Recommended in reply, and waiting for their word:

- **One engine, one record, three faces.** What measures and what is kept
  belong to the lens (`tune` today). An agent reaches it by a command and by
  MCP tools with the same few verbs; a person reads the same record as panels
  in a thread. The app holds no measuring logic of its own. The screen this
  note removes was built the other way round, panels first and files under
  them, and had no producer.
- **Not a profiler.** Nsight, Instruments and perf collect counters and stay
  ahead on every new chip. The lens runs experiments and keeps their verdicts;
  a vendor's profiler and the compiler are sensors under an answer.
- **No vision model in the path of a reading.** The lens has the numbers. A
  picture of them read back by a model loses digits and where they came from.
  Pictures are for the person.
- **Few verbs carry the questions.** `start` gives the limits (data alone
  today; compute alone to add) and the lines. `try` gives the paired verdict
  and the sizes. `probe`, taught to leave out or run alone a named part, gives
  the flow of a graph by stage and what a role of warps is worth. Registers and
  shared memory come from the compiler's own report, and how many blocks fit
  is arithmetic on the chip's limits: neither needs a profiler run.
- **Pulled by one real kernel.** One kernel the team tunes on its H100, one
  whole day of work through the lens, and only what that day needed gets
  built. The four questions are the test: can the thread answer them from its
  own record?

Against it: a lens outside the app keeps "the agent cannot write a number" only
if its own process holds the record; the CUDA parts cannot be checked without
an NVIDIA machine; and timing a role of warps alone changes the kernel, so that
reading will take several tries.

**Changed the same day.** The recommendation above assumed that no measuring
service exists outside this repository. The team runs one for kernels on
NVIDIA machines, so for CUDA it no longer stands: CodeNib is not to grow a
second engine beside it. Recommended instead, and also waiting for their word:

- CodeNib keeps the person's window, the repository side (the code graph,
  review, the kept version as a branch) and the chips of the person's own
  machine, which `tune` measures.
- Readings for a kernel on an NVIDIA machine come from that service. `tune`
  and the service fill one record, and the window is built on the record, not
  on either engine.
- The rule "only what a thread of the app measured" would then read "only what
  a measuring service holds the evidence for, shown under the search that
  produced it". A reading still never appears on its own.

## Stages

The server GPU's half of stages 3 and 4 is no longer CodeNib's to measure: a
measuring service does it, and a thread shows what that service holds
([measuring-service.md](measuring-service.md)). CodeNib measures what the
machine it runs on can.

1. **Done in this cut.** The first page lists no measurement files, ⌘K has no
   entry for them, and the screen's view is gone: its bookmark opens the
   project. `window-check.sh` proves it on a project whose checkout holds such
   files. The screen's parts (`DataPathView`, `SweepView`, `KernelLab`,
   `CudaWorkspace`, `ade/`) are mounted nowhere until a thread feeds them.
2. **The size sweep through the channel.** `tune` takes `sweep`, runs
   `lens/sweep.py` for the version in the worktree, keeps the curve with the
   task, and the thread draws it as it is measured. This is the first panel a
   Mac can show from a session.
3. **The tight resource, the flow and the machine code on an NVIDIA machine**,
   asked through the same channel by a thread that runs there.
4. **Roles of warps**, on a kernel that has them.

This cut alone takes the size sweep out of the window. It was merged before
stage 2 at the user's word (above). Until stage 2, a sweep is run from a
terminal with `python -m codenib.lens.sweep`, and the window does not draw its
file.

## Open

- "Only from a thread" now reads: a reading is shown in a thread, under the
  name of who measured it, and it gets there when that thread's agent says
  which search it works in. Whether a search that no thread started, a swarm
  run from a terminal, may be opened in the window is not decided.
- Whether the parts that no thread can feed are deleted: the import of a
  measurement file, `told()` and its routes, and the recorded runs under
  `desktop/examples/`.
- The public pages said the screen was in the app, and were changed with the
  cut. The README's first caption and codenib.ai's call the board what it is:
  recorded runs of one example, drawn on codenib.ai. The README and
  codenib.ai give the rule a thread counts a gain by (`tune/judge.py`), and
  name the board's own rule only beside the board. `desktop/README.md` has no
  section on the screen, and the changelog's unreleased entry on it is gone:
  the screen was in no release. Do not write on a public page that the board
  is in the app.
- codenib.ai and the README still lead with that board, under the name System
  ADE. Whether their first figure is filmed again from a thread, and whether
  the name stays for the board, is not decided.
- #1321, merged on 2026-12-31, added to the removed screen (a bar for every
  size, *even* and *unclear*, colours in the changed code) and to the thread's
  chart. The first is in the parts that are mounted nowhere; only the second
  fits this note.
- `kernel-measurement.md` asks whether `tune` and `lens` share one measuring
  path. Stage 2 answers it for the sweep: `lens` measures, `tune`'s channel
  asks and keeps.
