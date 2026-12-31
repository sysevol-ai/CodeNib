# Crews: several agents on one goal

> **Status, 2026-12-31: removed.** It was on main from #1271, and behind an
> experiment from #1289. The user chose the agents' own ways of splitting work
> instead ([agents-of-agents.md](agents-of-agents.md)): a team solved no more
> than one agent at half as much cost again, and Claude Code and Codex now
> start agents of their own. What found the uses of a changed function lives on
> in `codenib/annotations/uses.py`, for the kernels a change reaches. The rest
> of this note is as it was written.

Built 2026-12-22, on the desktop branch, in `crew_plan.py` (the split),
`crew.py` (running it), `web/crews.py` (routes) and `CrewView.tsx`.

## What we knew before

- A sealed run on 103 DeepSWE tasks: teams solved 51.5%, teams with CodeNib's
  live conflict notes 53.4% (no detectable difference); one agent solved 61 of
  103 (59%) at two thirds of the cost. Tasks with merge conflicts fell from 26
  to 17.
- Retrieved code put into the opening prompt saved about 17% of the cost at
  equal accuracy; putting the graph there, or checking answers against it, did
  not help.

So a crew is not a way to solve harder tasks. It is worth it when parts are
independent, and the design tries to say no when they are not.

## Where CodeNib's own code knowledge is used

| Problem of a team | What is used | What it does |
|---|---|---|
| Two agents write the same function | Symbol spans | The parts become one before anything runs |
| An agent builds on code that is about to change | Symbol graph, or whole-word search when there is none; a graph line is believed only if the file still says so | The part waits, and the reason names the line |
| Every agent explores the repository again | Spans and uses of the part's own symbols | A short list of file:line in its prompt, no source |
| Two agents meet in the same lines | `codenib work` diff regions | The later one is told while it works |
| A conflict at the end | git merge into the lead | Only the part's own agent, which knows why it wrote it, is asked, once |
| An extra agent to integrate | The test run on the whole | It is asked only if the tests fail |
| Splitting what should stay whole | The checked order | A chain, a circle or a single part is given to one agent |

## First runs with the real Claude Code (Haiku 5.5, one run each)

| Goal | Crew | One agent |
|---|---|---|
| Three small edits | Planner kept it as one part: 30 s, $0.007 | 36 s, $0.009 |
| Four larger pieces | 3 agents side by side, no conflict, 48 tests passed: 74 s, $0.024 | 53 tests passed: 83 s, $0.016 |

One run each on a toy repository says that it works, not that it is better:
the larger goal was 11% sooner for 47% more money. Planning took 20 of the 74
seconds, and the slowest part set the end.

## Against the approved positioning

The positioning of 2026-12-05 says the app must not drift into an agent
orchestrator. The user then asked for one on 2026-12-22. What keeps a crew
within "understand what agents change" is that every wait, warning and conflict
names its place in the code, and that it ends as one change to review.

## Not done

- A run on a real repository, and several runs with both ways to compare.
- Crews on a hosted Wiki or another machine; a person editing the parts.
- Codex as a crew's agent has not been run for real.
