<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# sdebench

sdebench checks whether a coding agent fixes a bug the way an earlier decision
requires, when that decision lives in a past conversation or commit rather than
in the code. It is how CodeNib measures [repository memory](../memory.md): with
it, Claude Code needed 0.07 corrections per task, against 1.24 without it.

<!-- BEGIN CODENIB_SUPPORT_MATRIX:card:sdebench -->
| Benchmark card | |
| --- | --- |
| Layer | L3 Resolution: whether the patch produced for the task passes the task's tests |
| Origin | External |
| Task | Fix a reported bug the way an earlier decision requires; the decision is in a past conversation or commit, among 140 decoy conversations |
| Ground truth | Each task's hidden tests |
| Granularity | Corrections fed back until the hidden tests pass (at most five), and solved or not |
| Languages | Python |
| Size | 61 tasks on a modified boltons; the published result uses 49 held out from tuning |
| Pinned revisions | hindsight-datasets `aa51777`; agent-memory-benchmark `8e44b88` with the CodeNib arm patch in `scripts/sdebench/` |
| Scorer | The benchmark's harness; CodeNib compares its result files task by task |
| Setup | The benchmark harness, Docker, and an offline CodeNib bundle in the agent container |
| CodeNib entry point | `python -m codenib.eval.benchmarks.sdebench.results`, `scripts/sdebench/run_batch.py` |
| Evidence | [Measured](sdebench.md) |
| Upstream | <https://github.com/hindsightai/hindsight-datasets/tree/main/sdebench> |
<!-- END CODENIB_SUPPORT_MATRIX:card:sdebench -->

## What it measures

Each of the 61 tasks plants a bug in a copy of the boltons library and reports
it the way a user would. The bug has an obvious fix and a right one, and the
right one depends on a rule the team settled earlier: a measured retry budget,
an acronym style, an audit requirement. That rule is recorded in one of three
places:

- **conversation** (27 tasks): a past chat between a developer and an agent;
- **conversation, amended** (6 tasks): a chat, and a later chat that changes
  the rule;
- **history** (28 tasks): a commit, which a later "simplify" commit undid.

The decision is buried among 140 decoy developer conversations and the host
repository's own history. The agent's patch is graded with hidden tests that
only the right fix passes; each time they fail, the failing output is fed back
as a correction, up to five. Nearly every agent solves nearly every task in the
end, so the number that matters is how many corrections it needed: each one
stands for a person reviewing the change and sending it back.

## Results

Claude Code (claude-code 2.1.337, `claude-sonnet-5`) ran each of 49 tasks three
times with and without repository memory. The other 12 tasks were used to tune
CodeNib and are not counted.

| Claude Code, 49 tasks × 3 runs | Corrections per task | Solved | Agent cost per task | Time per task |
|---|---|---|---|---|
| Without CodeNib | 1.24 | 98.0% | $0.43 | 93 s |
| With repository memory | **0.07** | 100% | $0.13 | 41 s |

Task by task, memory needed fewer corrections on 46 tasks and more on none
(paired difference −1.18 corrections per task, 95% interval −1.36 to −1.01).
It also cost less: with the decision in front of it, the agent stops searching
and does not have to be sent back.

| Where the decision lives | Tasks | Without CodeNib | With memory |
|---|---|---|---|
| Conversation | 22 | 1.29 | 0.06 |
| Conversation, amended | 4 | 1.58 | 0.25 |
| History | 23 | 1.14 | 0.04 |

### Against other ways to hand over the decision

Finding the decision is not the hard part of this benchmark: with the agent's
first prompt as the query, plain BM25 and an embedding model each rank a
decision conversation first on all 26 conversation tasks. Two research arms
ran the same tasks twice each to separate finding the decision from handing it
over:

- **Plain retrieval push**: the same records split into chunks of
  conversation turns (at most 1,500 characters) and embedded with
  Qwen3-Embedding-0.6B. The six chunks nearest the prompt, and the two commits
  the benchmark's own ranker scores highest, are appended to the bug report,
  about 10,000 characters per task. Repository memory's first push was about
  1,300 characters at the median.
- **Oracle**: the task's decision conversation pasted into the prompt, without
  decoys, on the 22 tasks whose decision is one conversation.

| Claude Code | Tasks | Corrections per task | Agent cost per task |
|---|---|---|---|
| Without CodeNib | 49 | 1.24 | $0.43 |
| Plain retrieval push | 49 | 0.16 | $0.17 |
| Repository memory | 49 | **0.07** | **$0.13** |
| Oracle: the decision pasted in | 22 | 0.05 | $0.14 |
| Repository memory, same 22 tasks | 22 | 0.06 | $0.12 |

Most of the gain comes from having the decision in front of the agent when the
task starts. Against the plain push, repository memory needed fewer corrections,
but the difference is not established (−0.10 per task, 95% interval −0.23 to
+0.02); it cost 24% less ($0.04 per task, interval $0.01 to $0.09). Against the
oracle it was level (+0.02, interval −0.05 to +0.08). Where the push needed a
correction, the record was found but arrived incomplete: its chunks cut the
second half of a 16-turn decision conversation, or the benchmark's word-based
commit ranker missed a decision commit that repository memory found through
the functions the commit wrote.

These arms ran hours after the main ones, so a change in the service model
between runs cannot be ruled out; the run without CodeNib was not repeated.
They are research arms and are not part of the support matrix.

### Published runs

The benchmark's authors published five runs each of Claude Code without memory
and with the Hindsight memory plugin, with the same model and the same memory
corpus for each task. On the same 49 tasks:

| Published runs, 49 tasks | Conversation | Amended | History | All | Agent cost per task |
|---|---|---|---|---|---|
| Claude Code without memory | 1.41 | 1.15 | 0.27 | 0.85 | $0.45 |
| Claude Code with Hindsight | 0.52 | 0.55 | 0.08 | 0.31 | $0.33 |

These are other runs, made earlier with another claude-code version, so they
are a reference and not a paired comparison. The version shows on history
tasks: in the published runs the agent read the git history in 90% of runs
and needed 0.27 corrections without memory; in ours it read it in 30% and
needed 1.14. On conversation tasks the two baselines agree (1.41 and 1.29).
Hindsight's figure counts the agent only; its own model calls to store and
recall memories come on top. CodeNib makes none.

### Where memory still needed a correction

Ten of the 147 runs with memory needed one correction, on four tasks:

- **listmerge** (3 of 3 runs) and **parseflag-history** (3 of 3): the agent
  was told the rule and applied part of it.
- **slalog-amended** (3 of 3): CodeNib missed. Both chats describe the rule
  without naming any code, and the amendment, which shares the decision's
  words, was taken as a rival instead of a follow-up. This is fixed: replaying
  CodeNib's recall with the fix finds both chats and changes no other task. It
  was not rerun with an agent.
- **seqledger** (1 of 3).

## Running it

sdebench runs in the benchmark's own harness, which starts the agent in a
Docker container, grades its patch and feeds failures back. CodeNib adds an arm
to that harness and the analysis on top.

1. Clone [hindsight-datasets](https://github.com/hindsightai/hindsight-datasets)
   and [agent-memory-benchmark](https://github.com/hindsightai/agent-memory-benchmark),
   build the harness's base and Claude Code images, apply the CodeNib arm, and
   install CodeNib in the Python that runs the harness:

    ```bash
    git -C agent-memory-benchmark apply /path/to/CodeNib/scripts/sdebench/amb-codenib-arm.patch
    pip install -e /path/to/CodeNib
    ```

2. Build the offline CodeNib bundle the agent container mounts at
   `/opt/codenib`, from a python-build-standalone 3.12 `install_only` build:

    ```bash
    scripts/sdebench/build_bundle.sh cpython-3.12-x86_64-linux-install_only.tar.gz ~/sdebench/bundle
    ```

3. Point the scripts at the checkouts, check the tasks, run, and compare:

    ```bash
    export SDEBENCH_DATASETS=~/hindsight-datasets/sdebench
    export SDEBENCH_AMB=~/agent-memory-benchmark
    export SDEBENCH_WORKDIR=~/sdebench
    export SDE_CODENIB_BUNDLE=~/sdebench/bundle
    export SDEBENCH_BOLTONS_HOST=~/boltons      # the host repository the tasks build on
    python -m scripts.sdebench.readiness tasks.txt --out readiness.jsonl
    python -m scripts.sdebench.run_batch --tag r1 --tasks tasks.txt --arms full,codenib --jobs 6
    python -m codenib.eval.benchmarks.sdebench.results ~/sdebench/results --tags r1
    ```

`python -m scripts.sdebench.replay tasks.txt` shows, without an agent, what
CodeNib would tell the agent for each task, and
`python -m scripts.sdebench.retrieval_baselines` ranks the same corpus with
BM25 and an embedding model. To run the research arms, write the retrieval
push's memory text with `python -m scripts.sdebench.ragpush tasks.txt` (needs
`sentence-transformers` and a GPU) and pass `--arms ragpush,oracle` to the
batch runner.

??? note "How the result was measured"
    The protocol was written and its inputs hashed before the 49 tasks were run:
    two arms, three replicates in shuffled order, corrections per task as the
    primary measure, a paired bootstrap interval over tasks and a sign test as
    the decision rule. The 12 tuning tasks were chosen first: 10 picked, then 2
    real-function tasks by seeded sample. Runs were on 2026-12-04 and 2026-12-05
    with hindsight-datasets `aa51777` and agent-memory-benchmark `8e44b88` plus
    `scripts/sdebench/amb-codenib-arm.patch`, which also makes the harness's
    grading work on Linux hosts (files the root-run container leaves behind are
    handed back before grading). Two runs with memory ended without a result
    because the agent ran `git stash` as root and the host could not stage the
    files afterwards; each was retried once, as the protocol allows. The
    research arms followed a second protocol, fixed before they ran; the
    harness's oracle arm fails on the 4 tasks with two conversations, so it
    covers 22. The readiness check passes on 60 of the 61 tasks: the unchanged
    code fails the hidden tests and the generator's reference fix passes them;
    the generator has no reference fix for `omdset`.
