<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Change guard

The guard tells a coding agent, and you, which tests a change can break before
the work is called done. It compares your working tree with a commit, finds the
functions you changed, and lists the tests that reach them through calls in
CodeNib's code graph, each with the call path that connects them. It runs on
your machine and calls no model.

Installed as a hook, it runs each time Claude Code or Codex is about to finish.
If the change reaches tests, the agent gets the list and the command that runs
them, and keeps working.

!!! note "Preview"
    The guard is a preview. It is measured on Python, which CodeNib 0.2.6
    guards; Go, Rust, JavaScript and TypeScript come in the next release, with
    the limits listed under [Languages](#languages). It lists
    tests a change can reach; it has not been shown to reduce the regressions
    agents introduce. See [How well it works](#how-well-it-works).

## How it decides what is at risk

- **Changed code.** Each changed line maps to the innermost function or method
  around it. A line outside any function counts as a change to its class, and a
  line outside any class counts as a change to every definition in the file.
- **Tests at risk.** A test is at risk when it reaches changed code in at most
  three calls. Calls include constructors: `Cart(...)` reaches `Cart.__init__`.
  A call through a name that a module republishes, such as
  `date_input = _main.date_input`, reaches the function it names.
  A call of a method through its base class reaches every override of that
  method in a subclass. Code that uses a class reaches the methods its
  operators run, such as `__eq__` for `==` and `__getitem__` for `[]`. A call
  such as `node.as_sql()` on a value of unknown type reaches each method of
  that name, when the project defines at most three. A name that a built-in
  type or a common standard-library object also has, such as `rows.append()`
  or `logger.info()`, is not guessed at, nor is a call on an imported name.
  Naming a command-line handler, `parser.set_defaults(handler=run_index)`, is
  not a call: a test that only builds the parser does not reach the handler.
- **Why.** Each test comes with its path, such as
  `test_checkout_total (tests/test_checkout.py:6) -> checkout (shop/checkout.py:5) -> Cart.__init__`.
  The location after each name is the line where it makes the next call.
- **Edited tests.** A change can update both the implementation and its
  expected result. Guard lists rewritten tests first. For Python, it suggests
  a command to check the original assertions in two temporary copies.
  Adding a new test beside an existing one leaves the existing one unedited.
- **Tests in the current change.** When source changes alongside Python test
  files, the guard suggests a separate pytest command for the current files.
  This includes tests added to existing files and files the base graph has
  never seen. It keeps the graph's full recommendation budget for regressions.
  Use execution coverage to check which paths the tests actually exercised.

The graph is built from the commit you compare against, not from your edited
files, and kept for later runs. The first build of a commit takes from under a
second for a small project to a few minutes for one the size of Django.

## Add it to your agent

Install CodeNib from PyPI, then add the guard in your repository. It needs
Python 3.11 or newer and Git:

```bash
python -m pip install "codenib[graph]"
cd /path/to/repository
codenib guard install --agent claude      # or --agent codex, or --agent all
```

CodeNib 0.2.6 on PyPI guards Python. Go, Rust, JavaScript and TypeScript come
in the next release; until then, install from source, which also needs Node.js
20 or newer:

```bash
git clone https://github.com/sysevol-ai/CodeNib && cd CodeNib
(cd web && npm ci && npm run build)
python -m pip install ".[graph]"
```

The installer adds two hooks and builds the graph of the current commit:

- **Session start** records the commit the session starts from.
- **Stop** runs the guard on the session's changes when the agent is about to
  finish. It reports each distinct change once, never on a turn that a Stop hook
  already continued, and it never fails the agent's turn.

Claude Code reads the hooks from `.claude/settings.local.json`; `--scope project`
writes the shared `.claude/settings.json` instead. Codex reads
`.codex/hooks.json` and runs a new hook only after you trust it in `/hooks`.
Remove the hooks with `codenib guard uninstall`.

## Check a change yourself

```bash
codenib guard check                 # working tree against HEAD
codenib guard check --base main     # everything since main
codenib guard check --json          # every test and path, for scripts
```

`--exit-code` makes the command exit with status 1 when the graph finds a test
at risk. The separate command for changed files does not affect this status.

The guard looks for `test_*.py` and `*_test.py` in the Git diff and among
untracked files that Git does not ignore. It suggests up to 12 files, new
files first. The JSON fields `changed_test_files` and `changed_tests_command`
give the full candidate list and the suggested command. The text, agent and
PR reports skip duplicate file selections across the two commands. JSON keeps
`test_commands` independently usable, so it can overlap with the new command.
The check, Stop hook and PR action do not run pytest.

## Verify a Python change

Use `guard verify` in a trusted checkout to see which changed statements
actually ran. This command **executes repository code**. It needs pytest and
coverage.py in the test environment. Use `--python .venv/bin/python` to run
in a different environment from the CodeNib CLI.

```bash
# Inspect the suggestions before running them.
codenib guard check --base main
codenib guard verify --base main --recommended -- -q

# Or select tests yourself, without building a graph.
codenib guard verify --base main --json -- -q tests/test_cart.py
```

`--recommended` uses the same current Python files and reachable test IDs
as the terminal report. It skips the separate replay of rewritten tests at
the base revision. Keep that check when the change updates old assertions.
With no suggested Python targets it stops before invoking pytest.

Guard starts each pytest probe in a fresh interpreter with bytecode writes
disabled. A run in your checkout uses an empty Python cache. In a private
copy, Guard can reuse bytecode from the installed environment after checking
the copy for caches and links. A cache, a link or an incomplete scan keeps
the empty cache for that run. Guard rechecks hash-based bytecode against
its source. It trusts Python's timestamp and size checks for installed
dependencies. If you edit those dependencies in place, set
`PYTHONPYCACHEPREFIX` to a nonempty value to force a fresh, separate cache
for each probe. The probe uses its own directory in place of that prefix.

By default the report measures added or replaced Python statements,
including untracked source files. Lines are 1-based. A change inside a
multi-line statement points to its first line. With only deletions the
default check stops before pytest. Use `--check-regressions` or
`--compare-base` to measure the deleted statements on the base.

In `--json` mode pytest output goes to stderr. Check `pytest_exit_code` and
`failed_tests` alongside the execution report. A failing test can also
exercise a statement. Each source file has four groups of observations.

- `tests_by_line` maps statement starts to the pytest IDs active during
  execution, including setup and teardown. A hit shows execution. It cannot
  tell whether the test asserted the right result.
- `outside_tests` includes lines seen only during imports, collection or
  other work without a completed test call.
- `missing` lists statements unobserved in this process. `excluded` lists
  lines coverage.py excluded. Test files are listed separately.

### Turn a gap into a test

Suppose a patch changes a file reader's version check. All current tests
load supported versions. The condition ran, but the exception it guards
never did. Guard can show the condition, the unobserved action and one
test that reached the check. Use the existing test's setup with an
unsupported version and assert that the reader rejects it.

The terminal shows up to five ideas, putting raises and returns first.
In JSON, inspect `test_gaps` per file on a successful measurement. Each
idea includes the enclosing scope, the condition and its line, the
`if` or `else` arm, a statement and its line, and an example pytest ID.
The example is a starting point. Reading the surrounding code matters,
especially with earlier `elif` alternatives. Printed expressions are
abbreviated Python source.

After adding a test, repeat the command on the same source. Check for its
ID at the suggested line in `tests_by_line`. If the condition changed but
the action stayed the same, look in `branch_tests` instead. These unchanged
lines do not increase the changed-statement counts. A suggestion can also
disappear because no test reached the condition on the second run.

Suggestions use line observations. The condition must run during a test
and the arm's first statement must be unobserved. Either the condition
or a direct action in that arm must have changed. This misses one-line
branches, implicit alternatives and decisions hidden in expressions.
Guard cannot tell whether a path is feasible or an assertion sufficient.
Suggestions do not affect the exit code.

Guard uses fresh in-memory coverage with default rules and leaves existing
`.coverage` files alone. It checks the Python diff and changed file contents
before and after pytest. A mismatch discards the observations. These checks
cannot detect a file changed and restored during the run. Use a single pytest
process. Worker and subprocess activity is outside this measurement.

By default a successful measurement returns 0. Add `--fail-uncovered` to return 1
if `missing` is nonempty. A failing pytest run keeps its exit code. Missing
inputs, a stale report or a run without a measured test or statement return 2.

### Did this patch break an existing test?

If a pytest assertion fails, compare it against the last known working
commit. Use two trusted revisions. Guard runs project code in private
copies that share your environment and external services.

```bash
# Check one test directly, without building a graph.
codenib guard verify --base main --check-regressions --json -- -q tests/test_cart.py::test_total

# Or let the graph suggest tests outside this patch.
codenib guard verify --base main --check-regressions --recommended -- -q
```

Both runs use the **base tests and configuration**. Only the Python
implementation changes. This mode uses the same archive and overlay rules
as `original-tests` below. It runs the current implementation first,
then the base if pytest reached a test call and produced usable measurements.
With `--recommended`, Guard selects up to 20 reachable Python tests from files
the change left untouched. A renamed file counts as touched. Explicit
targets refer to their paths and test IDs at the base revision.

For automatic regression checks, inspect `comparison.not_run` for targets
that did not run on both versions. A filter can deselect the same test
twice. Guard then reports `inconclusive` even if all remaining tests pass.
For a function selected by name, the check covers parameters pytest kept
after filtering. A recording can also name an individual parameter.

If the base passes and the patch fails, [follow the remaining failures](#which-changes-explain-the-remaining-failures)
with a small trial limit. Include nearby passing tests to protect other behavior.

#### Reuse a passing test run to choose regression tests

For example, a framework may invoke a handler by name. A passing test
that actually reached the handler can be useful even if the graph has
no path to it. Record a trusted, relevant pytest suite once for the base
commit. Reuse the JSON as you try different edits against that commit.

```bash
base=$(git rev-parse main)
observations=$(mktemp)
codenib guard record --base "$base" -- -q tests/ > "$observations" &&
  codenib guard verify --base "$base" --check-regressions \
    --observations "$observations" --json -- -q
```

Recording runs the suite in a private copy of the base archive, including
its usual setup costs. Use a single pytest process, relative targets and
the same interpreter and marker filters for both commands. The JSON contains
repository paths, test IDs (including parameter values) and base line
numbers. Keep it private. Use only trusted recordings. Guard checks the
commit and Python file digest before running selected tests. Record again
if the base, environment or dependencies change.

Guard selects up to 20 test IDs from untouched files. Only successful
pytest call phases with unique IDs count. Collection, pytest fixture setup
and teardown, skipped tests and expected failures do not count. Each
matching base line gives one vote split among the tests that ran it.
Ties use test ID order. For a pure insertion, Guard looks for recorded
calls on the base lines immediately before and after the insertion.
For example, after an early return the following line may be the only
one reached by the affected test. Both neighbors are hints. Inspect
`observations.base_hits` and `observations.insertion_anchors` in the JSON.
These are physical trace lines. New files, unexecuted paths and changes
to a continuation line can have no match.

Add `--recommended` to fill remaining slots with graph suggestions.
Guard consults the graph only if the recording leaves space. It keeps the
line matches first, then adds distinct graph targets. For example, the
graph might point to `test_charge` when only `test_charge[small]` ran an
edited line on the base. If slots remain, Guard also selects other recorded
cases such as `test_charge[large]` by exact ID, in recording order. The
large order might depend on a threshold evaluated at import time.

In the JSON, `observations.targets` and `base_hits` still describe line
matches. When Guard consults the graph, inspect `graph_targets`,
`graph_parameters` and `omitted_parameters` under `observations`. The last
field counts other recorded cases of overlapping functions that did not
fit. It cannot count parameters missing from the recording. The limit of
20 applies to automatic selectors. A new graph target naming an entire
function can run several parameter cases.

An empty automatic selection stops before pytest. To choose tests
yourself, omit both selection flags and pass explicit targets after `--`.
Guard runs the selected tests against both implementations to check the
patch. Check `comparison.not_run` for missing calls.

#### Continue after the first 20 selectors

A passing batch can leave a regression untested. For example, 20 small
orders might fill the first batch before Guard consults the graph about
the large order. After a measured batch passes on both versions, look for
`next_tests` in the JSON. To spend another pair of pytest runs, repeat
the same command with `--next-tests TOKEN` before `--`. Replace the token
on each subsequent run.

```bash
codenib guard verify --base "$base" --check-regressions --recommended \
  --observations "$observations" --json -- -q > batch1.json &&
  token=$(python -c 'import json; print(json.load(open("batch1.json")).get("next_tests", ""))') &&
  test -n "$token" &&
  codenib guard verify --base "$base" --check-regressions --recommended \
    --observations "$observations" --next-tests "$token" --json -- -q
```

`observations.batch.remaining` counts known automatic selectors still
waiting. With `graph_pending`, the graph may add more even when this count
is zero. Guard considers the same top 20 graph suggestions across batches.
If none adds a selector, Guard reports `no_more_targets` and exits with
code 2 before starting pytest. Each report covers one
batch. Any explicit pytest targets run again. Keep the earlier reports
and run a wider suite when needed.

Restart from the first batch after editing Python files, changing the
base, recording, interpreter command, pytest arguments or graph option.
The token checks for changed inputs. It does not track dependencies or
prove that someone ran previous batches.

#### Decide whether selecting tests is worth it

With a passing recording, preview the automatic targets for
`--current-tests` before starting pytest.

```bash
codenib guard plan --base "$base" --observations "$observations" --json
```

The plan checks the base commit, Python digest and working diff. It runs
no tests. Inspect `targets`, `changed_test_files` and
`observations.unmatched_source`. A file without a matching recorded call
may need a test chosen by hand. A successful plan only confirms that the
plan was produced.

The `advice` field compares costs for a repeat run. Guard counts the past
call time of omitted tests in untouched files as a possible saving. It
compares this with the rest of the recorded pytest process, including
startup, collection, fixture setup and teardown. A shared fixture can move
to a different test when the original first test is omitted.

- `selected` suggests trying the targets when the possible saving exceeds
  that remaining time.
- `suite` suggests running the relevant suite directly when savings look
  small or there are no targets.
- `unknown` means an older recording lacks timings. Its targets still work.

Timings in `cost` are nanoseconds. `record_ns` includes preparing the
base checkout and is a separate up-front cost. The heuristic cannot price
new or modified tests, predict exact wall time, or establish coverage.
A private recording may load cached dependencies, so startup in your
working checkout can take longer than the plan suggests.
The plan never changes the tests a verification command will run.

#### Run new and existing tests together while editing

If you have a passing recording and want feedback on your working tree,
run the following command with the same interpreter and marker filters.
It runs pytest **once in the current checkout**. Tests can write files or
use external services. Use a trusted project and recording.

```bash
codenib guard verify --base "$base" --current-tests --observations "$observations" --json -- -q
```

Guard checks the commit and Python digest against Git. It selects every
added or edited `test_*.py` and `*_test.py` file, including untracked files
visible to Git and rename destinations. It then adds every matching
recorded test ID from untouched files, including individual parameters.
There is no 20-test cap in this mode. The recording limits which untouched
tests Guard can find. The changed files can be outside the recorded suite.
The command stops before pytest if it has no targets.

Check `current_tests.passed` and `failed_tests`. An edited file must
contribute at least one actual test call, and each recorded target must
run. If a marker filter removes a target, check `current_tests.not_run`.
A missing call prevents a successful exit. Other tests in a file can
still be skipped.

For a quick check while editing, add `--calls-only` before `--`. Guard
keeps the same targets, checks which tests ran and skips line tracing.
This can reduce the cost of a repeat run. Use the default mode to see
which changed statements the tests exercised.

A passing `tests_only` result means Guard has no line coverage to report.
This happens with `--calls-only` or when there are no current implementation
lines to measure, for example after a pure deletion. With `--calls-only`,
the JSON sets `calls_only` to true and omits `counts`. `--fail-uncovered`
returns 2 for `tests_only`. Use `--check-regressions` separately to check
a failure against the base.

#### Widen selection to callers of changed files

The default selection uses recorded calls at edited lines and nearby
lines for insertions. Consider a module that sets a tax rate when
imported. The test calls a function that uses the rate. It can fail
after a rate change even though its call never ran the assignment.

For this kind of change, preview the cost of adding every recorded test
that executed any line in each edited Python implementation file. Reuse
the same base recording and keep your usual marker filters.

```bash
codenib guard plan --base "$base" --observations "$observations" --all-callers --json
codenib guard verify --base "$base" --current-tests --observations "$observations" --all-callers --json -- -q
```

Edited tests still run by file. The existing ranked line matches come
next, followed by additional untouched test IDs in lexical order. Each
recorded ID is selected once. `observations.file_callers` maps files to
untouched tests, including indirect calls. `observations.additional_tests`
lists the added IDs. Only calls at the original line anchors contribute
to `observations.base_hits`. Setup, collection and teardown never count
as calls.

The file option also looks for direct reads of changed module variables.
Suppose `pricing.py` imports `RATE` from `config.py`. A test might only
execute the line in `pricing.py` that reads `RATE`. Guard checks the base
source for a simple module assignment and a matching
`from config import RATE`, then looks up tests that ran a line reading
that name. `observations.import_uses` shows the candidate name, consumer,
base line and test IDs. This works with existing recordings.

If a module builds a set or a lookup table from an imported value,
the test may read that set long after the import. Guard follows one
top-level assignment in the importing module and records its name in
`via`. It does not follow a second assignment or evaluate expressions.

The lookup covers one import step, including aliases, relative imports
and common repository-root and `src/` layouts. It uses names and line
events. Shadowing or another expression on the same line can add unrelated
tests. Re-exports, module attributes, star imports, dynamic imports and
code without recorded lines can be missed. The extra tests do not erase
gaps in the changed file's own execution record.

Both plans report `observations.unmatched_hunks`. Each entry gives the
one-based start and length of a replaced or deleted range on the base
with no matching call from an untouched test. The range can include
comments or blank lines. A hit elsewhere in the file does not clear it.
Pure insertions have no base lines and use the neighbor hints above.

If `observations.unmatched_source` still lists files, run the relevant
suite. New modules, indirect imports,
and code run by a child process can escape both selections. A passing
run describes only the selected tests. Check `current_tests.not_run`,
`current_tests.collection_errors` and `current_tests.fixture_errors`
before interpreting failures. The file option applies to the current
checkout. Paired checks have their own test limits.

In the CodeNib source checkout the following optional shortcuts use the
same marker exclusions as `make test`.

```bash
make record-impact IMPACT_SUITE=test/guard
# After editing, preview the costs and run the selection if useful.
make plan-impact
make test-impact
# During an edit, check the outcomes without tracing lines.
make test-impact IMPACT_TRACE=0
# To widen both commands, reuse the same recording.
make plan-impact IMPACT_SCOPE=file
make test-impact IMPACT_SCOPE=file
```

All three targets default to `HEAD`. Set `IMPACT_BASE=<commit>` consistently for
another base. Recording defaults to `test`. A successful recording replaces
the previous one at `git rev-parse --git-path codenib-guard-tests.json`
in this worktree's Git directory. A failed run leaves the previous file
in place. Refresh the recording when its suite, base or environment changes.
For small suites, direct pytest can be faster even with a recording.
Run the appropriate wider tier before landing a change.

#### Interpret the paired result

Read `comparison.status` alongside the current pytest result.

When a patch also changes a compiled extension or a configuration file,
check which version the two runs share. For example, new Python code
paired with the old C++ library can fail even when both complete versions
work. Rebuild each version with its matching dependencies to check the
complete change.

The optional `fixed_non_python.paths` field lists Git-visible changes
outside Python when the comparison starts, including untracked files.
Both runs keep these paths at the version named in
`fixed_non_python.version`. This is `base` for `--check-regressions` and
`current` for `--compare-base`. The list describes the scope of the
comparison. It cannot tell which files the test read or which ignored
build products the interpreter loaded.

| Result | Evidence |
| --- | --- |
| `new_failure` | A test passed on the base and failed an assertion in its test file on the current implementation. |
| `new_error` | A test passed on the base and raised an exception on the current implementation, with a changed statement in the traceback. |
| `both_passed` | Both runs passed and at least one test exercised relevant code on both versions. |
| `inconclusive` | The runs lack comparable evidence, or an existing failure prevents a clean comparison. |

Guard checks that the selected and executed test IDs agree. During the test
call, each reported witness executed a changed statement on one side and
code in the same file on the other. A failing fixture, a collection error or a
skipped control cannot supply that evidence. See `comparison.witnesses` for
the implicated files, `assertion_lines` for the base test lines, and
`failed_on_both` for tests that already failed. Inspect `new_errors` for
exception types and the changed lines in their tracebacks. These can be
calls to a helper that raised elsewhere. If both kinds of failure occur,
the status is `new_failure` and both collections are available. An exception
with no changed frame remains in `call_errors`. When the current command
stops before a comparison can run, there is no `comparison` field.

The command preserves a failing current pytest exit code, even for a
pre-existing failure. When the current run passes, a usable `both_passed`
result returns 0 and an inconclusive comparison returns 2.
`--fail-uncovered` still applies. A missing path in a graph can leave a
regression untested. Review the assertion and rerun it alone before
attributing a failure to the patch.

#### Find a changed default in a failing assertion

A test expects `"No results"`. The patch edits both that default and the
formatter. The test calls the formatter, but the module set the default
at import time. Replaying the default alone can preserve the new formatter.

With `--check-regressions`, look for `comparison.asserted_literals`.
Each hint gives the test line, the start of the old string, a possible
read on the base (`base_read`) and the Git hunk to try. The hint omits
the string itself.

Guard looks for exact strings in simple equality and membership assertions,
including `assertEqual`, `assertIn` and `assertContains`. The string must
occur once in the base file, in a module or class assignment, and disappear
from the edited file. Guard skips ambiguous matches.

The same test must call code in that file on both versions. On the passing
base it must reach a line that reads the same name, attribute or dictionary
key. Even then, a different object might use the same key. Replay the edit
and check the new feature before deciding what to keep.

#### Look upstream of an exception

A changed check can let a missing value reach a helper that was never
edited. For example, `lookup` used to return before calling `display`.
Now `display` raises an exception when it reads a field of the missing
value. The traceback can include both the field access and its caller.

With `--check-regressions`, inspect `comparison.early_exits` when present.
For example, a test might call `lookup` first for a missing item and
later for a valid one. Guard matches the failing call to its position
in the test file, including helper calls in that file. On the passing
base it observed a single exit there at a `return` or `raise` line.
It reports the edited condition, the Git hunk and the unchanged
statement in the current traceback with its line on both versions.

This check covers simple guard clauses directly in a function body,
without an `else`. Guard skips a condition whose syntax tree stayed the
same. Guard ignores fixtures and skips a hint when the same site calls
the function repeatedly on base or the current call phase still reaches
the old exit. A matching call site cannot establish a unique cause.

For tests that raised an exception in edited code, Guard can temporarily
use Python's profiling hook during the base test call. This adds tracing
work to that call. Guard leaves an existing profiler alone and skips
the hint. The observer keeps line numbers and paths, omitting argument
values, return values and exception messages.

The original comparison can still be `inconclusive`. To check the lead,
add `--isolate 1` to the same command and inspect the repeated outcomes
in `isolation.trials`. This can start up to four additional pytest runs.

#### Trace a field on the object that failed

Suppose two constructors set `self.limit`. An unchanged method checks
that field and another method raises an exception. Which write ran on
the object that failed?

```bash
codenib guard verify --base main --check-regressions --trace-fields --json -- -q tests/test_box.py::test_read
```

For a test that passed on base, Guard looks for an executed change to a
simple assignment such as `self.limit = 1` in a file reached on both runs.
If an exception and a candidate write qualify, Guard can run the same
selection once more in a fresh copy of the current code. This is **one
extra pytest run** on top of any isolation or diagnosis budget. Use
repeatable tests in a trusted project. Opcode tracing can be expensive.

Read `field_trace.links` by test ID. Each entry gives the field name and
three source locations in the current code. Guard observed the write,
a later read on that object and the exception in a frame with that same
`self`. The trace stores no field values, object IDs or exception messages.
It discards links if the Python inputs, selected tests, outcomes or exception
frames change on the repeat. The original verdict, coverage and exit status
stand. A read alone cannot establish that the value caused the exception.

This check uses CPython's opcode events during the test call in the
current thread. It needs a receiver that supports weak references. A
direct overwrite or deletion that Guard sees cancels the earlier write.
Dynamic access, descriptors, native code, other threads and fixture setup
can hide accesses or intervening writes. An existing trace hook or a
tracing limit can prevent observation. Check `field_trace.status`,
`extra_runs` and any per-test `skipped` reasons. An empty result leaves
the role of the field open.

#### Check a deletion

Suppose a patch removes a guard clause that returned zero for negative
prices. The test still calls the pricing function, but the old return
statement has no line in the current file. Run the existing test on both
versions.

```bash
codenib guard verify --base main --check-regressions --json -- -q tests/test_cart.py::test_negative_price
```

For a diff hunk with no replacement lines, Guard measures the deleted
statement starts in a fresh run on the base. The same test must reach the
same source file on the current implementation during its call phase.
Setup, teardown and earlier recordings cannot establish this link.
The report keeps coordinates separate.

- `files` and `counts` refer to the current implementation.
- `deletions` and `deletion_counts` refer to the base. Here `tests_by_line`
  includes only test calls. `outside_tests` includes fixture-only hits.
- `comparison.deletion_hits` maps paired test IDs to base paths and line
  numbers. A hit can also come from a passing test. Check `witnesses`
  and `assertion_lines` to identify failures.

If the whole file disappeared, an assertion may fail without a current
call in that file. Guard preserves the failure and leaves it unmatched.
Removing only a continuation line within a retained statement also lacks
evidence of a deleted statement start. Exceptions still need a changed
current traceback location to qualify as `new_error`. For example, removing
one item from a set may change a later validation check. Inspect
`comparison.error_locations` for the innermost traceback frame in an
edited implementation file, with its version and 1-based line. That frame
can be unchanged and offers a place to investigate. It cannot establish
causation. When the base run takes place, `--fail-uncovered` also checks
missing deleted statements.

### Did an edited test hide a behavior change?

Suppose a patch changes how prices are rounded and also updates the expected
total in a test. To find the old expectations directly, run the following
command from the repository root. This step uses Git and the Python syntax
tree. It builds no graph and never imports the test modules.

```bash
codenib guard original-tests --base main --plan
```

Review `edited_tests_at_risk` before running code. The plan checks replaced
or deleted lines in Python test functions and direct
class methods, including their decorators. It can miss new assertions added
by insertion alone, generated tests and behavior inherited from fixtures.
Use `guard check` to also find tests outside the patch through calls.

For trusted pytest projects, first run the current tests as usual. Then
use `verify_rewritten_command` from the plan to compare the original tests
against both implementations. The command pins the base commit and selects
all rewritten tests from the diff at execution time. Keep your project's
pytest filters. For example, in a project with a `slow` marker, run

```bash
codenib guard verify --base main --check-regressions --rewritten --json -- -q -m "not slow"
```

Inspect `rewritten_tests`, `comparison.not_run` and the paired results above.
An old assertion can fail because a requirement changed. Review the old
assertion at `comparison.assertion_lines` and the requested behavior before
editing the implementation. No rewritten tests means the command stops
before starting pytest. For a smaller run, omit `--rewritten` and pass
specific base test IDs after `--`.

For a custom runner or a project without coverage.py, the plan also gives
`original_tests_command` with up to 20 IDs and `omitted_from_command` for
the remainder. For example, to replay one test, run

```bash
codenib guard original-tests --base main -- python -m pytest tests/test_cart.py::test_total
```

`original-tests` runs the command after `--` on the base commit first. If that succeeds,
it repeats the command in a fresh copy with the current Python implementation.
Both copies use the base tests, fixtures, `conftest.py`, configuration and
non-Python files. The checkout and staging area stay in place. Guard also
accepts a project's own test runner. Use repository-relative test paths and
an interpreter on PATH or an absolute interpreter path.

If the base command fails or Python inputs change during replay, Guard stops
with exit 2. Otherwise it returns the second command's exit code. Check the
runner output for matching executed tests, skips and collection failures.
An exit code alone cannot establish what ran. If only the original assertion
fails on the new code, check whether the task requires that behavior change.

Use this only for **trusted code and test commands**. The copies share the
environment and external services. They start from a Git archive without
history, ignored dependencies or submodule contents. Guard checks archived
Python files against Git and stops if one is missing, linked or rewritten.
It overlays added, edited and deleted `.py` implementation files, including
non-ignored untracked ones. Test classification uses filename and directory
conventions. Inspect this scope for mixed-language patches and projects with
unusual layouts. Hooks and pull request comments never run this command.

### Does a test catch the old behavior?

For a Python fix, run the same focused regression test against both
implementations. Pick a base commit before the fix.

```bash
codenib guard verify --base main --compare-base --json -- -q tests/test_cart.py::test_negative_price
```

This option **executes code from both versions**. Use it only when you trust
the checkout and the base. It makes two private copies with the current
tests, fixtures, configuration and non-Python files. Only Python implementation
files switch back to the base. Guard treats `conftest.py` and files recognized
as tests as test inputs. It runs the current copy first. A failing current
suite stops the comparison and keeps its pytest exit code.

When `status` is `measured`, check `comparison.status` as well.

| Result | Meaning | Exit |
| --- | --- | --- |
| `distinguished` | At least one test passed here and failed an assertion in the test file on the base. | 0 |
| `both_passed` | Both suites passed and at least one test exercised the implementation in both runs. | 1 |
| `inconclusive` | The comparison lacks matching execution or assertion evidence. | 2 |

The first two results require matching selected and executed test IDs.
During the test call itself, a test must execute a changed statement here
and code in the same file on the base, or execute a deleted statement on
the base and code in that file here. Setup and teardown still count
towards ordinary statement coverage. `comparison.witnesses` maps each
distinguishing test to the files it exercised. Check `assertion_lines` for
the 1-based location in the current test file. Other exceptions, unmatched
assertions, collection and fixture failures are listed separately. Review
those even when another test distinguishes the versions. A difference can
also come from a flaky test or external state. Inspect the assertion before
attributing it to the fix. With `--fail-uncovered`, uncovered changed
statements still turn a successful comparison into exit 1.

Use repository-relative targets. The copies contain regular Git-visible
files, including untracked files that Git does not ignore. They omit Git
metadata, submodule contents and ignored build products. Linked files are
unsupported. The environment and external services are shared. Tests that
need an installed copy, Git history or a subprocess may lack usable
execution evidence. Allow space for both copies and time for two runs.

### Which changes explain the remaining failures?

Suppose a receipt test stops at the wrong total. Restoring the price calculation
might expose a second failure in the printed label. Give Guard a small budget
to follow the next failure while keeping the same tests throughout.

```bash
codenib guard verify --base main --diagnose 2 --json -- -q tests/test_cart.py
```

Use trusted code and repeatable tests. This includes `--check-regressions`.
It uses the base tests and configuration in private copies, with access to
your environment and services. For a positive limit `N`, budget up to
`4 + 2N` pytest runs. The first pair compares the two versions, the next
repeats the controls, and each proposed change can run twice. Keep the
project's marker filters. You can also select tests with `--observations`.
Run other isolation and reduction modes separately.

Guard tries changed files connected by a Python import reached by a failing
test. On the original failure it can next try a default identified by
`comparison.asserted_literals` or a guard clause identified by
`comparison.early_exits`. It then considers files reached by
the outstanding failures. Within a file it can try related edits, the
whole file or a single edit. When single edits tie on the original failure,
`diagnosis.return_links` can show which edit returned the result the test
checked. With `--trace-fields`, a write linked to the failing instance
can break a remaining tie on that original failure.

A different failing assertion (`shifted`) can guide the next trial. It
still counts as a failure. When that test reaches a file after the
assertion changes, Guard can try edits within a function the test reached
on the base. These `function` trials can preserve changes to other
functions in the same file.
A candidate needs repeatable outcomes, continued execution of relevant
files and no loss of a previously passing test. Guard skips the complete
base implementation.

Read `comparison` for the original verdict. A diagnosis leaves a failing
checkout and its failing exit status intact.

- `diagnosis.selected` is a one-based index into `diagnosis.trials`, or
  `null` when no candidate qualifies. Follow `parent` back to the original
  patch at zero. Each trial's `files` describes the entire proposed
  restoration. A `null` value means the whole file, and a list identifies
  the Git hunks. Only the private copy receives these changes.
- `matched` means all selected tests passed twice in the chosen copy.
  For `partial`, compare `restored` with `remaining`. Never add results from
  separate branches. Check `budget_reached` before interpreting `no_match`.
- A result identifies one sufficient change for those tests. To establish
  whether both sides of an import matter, use
  [the separate import check](#does-this-regression-need-both-sides-of-an-import).
  Check the proposed diff for removed features. A whole-file restoration
  can erase a new API while every base test passes. Run the current tests
  for the feature as well as wider regression tests on the actual fix.

### Will a diagnosis keep the new feature?

A candidate can restore a cart total by removing the new discount API.
Use `check-diagnosis` to try that exact candidate with your current
tests before editing the checkout. Include tests for the new behavior.

Save the diagnosis outside the checkout. In this example the original
cart tests exist on the base, and the patch adds a discount test file.

```bash
codenib guard verify --base main --diagnose 2 --json -- -q tests/test_cart.py > ../diagnosis.json
```

The first command retains the failing exit status of the checkout.
Inspect `diagnosis.selected` and continue only if it names a trial.

```bash
codenib guard check-diagnosis --report ../diagnosis.json --changed-tests --json -- -q tests/test_cart.py
```

Pass the original test targets and the project's marker filters again.
The checker never executes arguments from the saved report. With
`--changed-tests`, it adds current edited and new pytest files. Each
of those files must contribute a test call. Alternatively, name the
additional tests explicitly after `--`. Include every original test
and at least one additional test. Filters can still omit individual
cases, so check `added_tests` for the behavior you intend to protect.

If you write a feature test **after** the diagnosis, you can still check
the selected change without repeating the search. Use a pytest file
that was new or first edited after the diagnosis. Keep the original
targets after `--` and name each new check explicitly.

```bash
codenib guard check-diagnosis --report ../diagnosis.json \
  --add-test tests/test_discount.py::test_discount --json -- -q tests/test_cart.py
```

Use `--add-test` once per exact test ID, including the parameter suffix
when applicable. Every requested ID must run. A filtered test leaves the
check incomplete. The original diagnosis must still match when the named
files are set aside. If you changed production code or a file already
edited at diagnosis time, rerun `verify --diagnose`. Use `--changed-tests`
separately for files already edited when you made the diagnosis.

You can also add a test next to the failing test in the same module.
For example, keep `test_total` intact and add a separate `test_discount`.
Use a plain top-level test function or insert complete statements into
another existing top-level test. Keep imports for new checks inside the
function. Changes to the original test, module setup or shared helpers
require a new diagnosis.

```bash
codenib guard check-diagnosis --report ../diagnosis.json \
  --add-test tests/test_cart.py::test_discount --json -- -q tests/test_cart.py::test_total
```

For these same-file additions, Guard checks that removing the inserted
lines reproduces the original bytes and that removing the new statements
restores the original syntax tree. `aligned_failures` shows where an
unchanged test failure moved. Each run records `added_hits` for each
requested test ID in the shared file. A passing case must reach a new
statement during its own call. A passing candidate must also reach every
added statement observed on the working version. `missing_additions`
means a passing test skipped required lines. This check cannot tell
whether the assertions cover everything the feature should do.

Guard rebuilds the selected trial from local Python files and Git hunks,
then checks its source digest against the original report with base tests.
Both implementations run with the current tests and configuration in
fresh copies. Budget up to four pytest runs on trusted code. External
services and environment variables remain shared.

- Exit 0 means `passed`. The current version reproduced the original
  outcomes and the selected copy passed the wider tests twice. Review
  `recovered` and `files` before making the actual change.
- Exit 1 means `regression` or `failed`. Tests in `lost` used to pass.
  Those in `remaining` failed on both versions.
- Exit 2 means the check could not confirm the result. Look for changed
  inputs, missing calls, collection errors, unstable results or missing
  execution of the files that supported the diagnosis.

A test edit can move an assertion or exception to another line, even
after a fresh diagnosis with the base tests. For `changed_focus`, inspect
`failure_lines` when present and compare both locations. If you need to
change shared setup or a test class, a separate acceptance module can
keep the original failure site intact. The checker leaves your working
tree and the original verdict intact.

### Can a smaller change keep both behaviors?

Suppose a diagnosis restores two edits. One fixes a cart total. The
other removes the discount API. Add a trial limit to the same check.

```bash
codenib guard check-diagnosis --report ../diagnosis.json --changed-tests --refine 2 --json -- -q tests/test_cart.py
```

Guard only searches when the original candidate repeatedly breaks at
least one test that passed on the current checkout. It uses the statements
those tests executed to decide which edits to keep. A changed import
or parameter can run outside the test call. Guard also looks for changed
declarations referenced by those statements in the same file. It uses
these links to order trials and can also try individual edits or files.
Each proposal restores a strict subset of the
original edits. A new or deleted file is one indivisible change.

Every proposal runs the same wider selection. A passing proposal must
pass twice on fresh copies. The recovered tests still have to execute a
file that supported their diagnosis. When a newly broken test had called
one of the affected files, it must still call at least one of those files.
If a proposal gives inconsistent results, Guard stops searching.

The original status and exit code stay unchanged. In the cart example,
exit 1 still rejects the two-edit candidate. Check the separate result.

- If `refinement.status` is `passed`, use the one-based
  `refinement.selected` index into `refinement.trials`. Review that
  trial's complete `files` and `python_sha256`. A null file value restores
  the whole file. Otherwise, each range describes a Git hunk to restore
  from the base. A zero count denotes a gap after the given line.
- A null `refinement.selected` means no smaller change was confirmed.
  A budget limit, an indivisible edit, missing calls or unstable results
  can leave the question open. Guard orders proposals heuristically and
  stops at the first confirmed pass. It does not establish minimality.

Budget up to four pytest runs for the original check plus two per
refinement trial. With `--refine 2` the limit is eight runs. No proposal
is applied to the checkout. Review the suggested edits, then rerun the
tests on your actual patch.

### How do I review the passing change?

Add `--write-patch` to `check-diagnosis` to save the implementation
changes that passed your current tests twice. Choose a new file outside
the checkout. The patch is relative to your working files, including
uncommitted edits. It can contain private source code.

```bash
codenib guard check-diagnosis --report ../diagnosis.json --changed-tests \
  --refine 2 --write-patch ../cart-fix.patch --json -- -q tests/test_cart.py
```

Read `patch.status` before using the file. With `written`, check
`patch.stage` to see whether Guard saved the original `candidate` or
a `refined` change. The original verdict and process exit code still
describe the first candidate. **Exit 1 can accompany a verified
refinement.** With `no_passing_candidate`, Guard writes nothing.
An existing output file causes an error before the tests start.

Guard applies the generated patch in another private directory and
checks every Python path and file byte against the passing version's
`patch.python_sha256`. This takes extra disk space for the Python
sources and adds no pytest runs. `patch.sha256` identifies the patch
itself. Your checkout and staging area stay untouched.

Inspect the diff and confirm it still applies from the repository root.

```bash
git apply --stat ../cart-fix.patch
git apply --check ../cart-fix.patch
```

If the checkout has changed, repeat the diagnosis and verification.
After applying a reviewed change, rerun the tests on the checkout.
A patch can apply to code that differs from what Guard tested.

### Which edit changed the result?

When a test reaches several edits in one file, add `--isolate N` to either
paired check. Start with one focused test and a small positive limit.

```bash
codenib guard verify --base main --check-regressions --isolate 2 --json -- -q tests/test_cart.py::test_total
codenib guard verify --base main --compare-base --isolate 2 --json -- -q tests/test_cart.py::test_negative_price
```

Guard looks for a test that passed on one implementation and failed on the
other. It considers tracked Python implementation files at the same path
that the test called on both versions. It tries up to `N` zero-context Git
hunks. With `--check-regressions`, matches to strings in failing assertions
get the first opportunity. Guard then tries edits with the most direct
hits on changed statements. Both counts favor tests whose outcomes flipped
and that earlier attempts have yet to address. Ties favor more total
direct hits, then more tests with matching early exits, then returns
linked to an assertion. With `--trace-fields`, Guard next favors writes
linked to the failing object and lists the matching tests in `field_tests`.
File and line order settle any remaining tie. A continuation line can
correspond to an executed statement without its own expression ever running.

Suppose a test calls `record()` and then checks `assert fees() == 3`.
If edits to both functions tie, Guard can try the return in `fees()`
first. It can also follow a local assignment such as `bill = fees()`
followed by `assert bill["tax"] == 3`. With `--check-regressions`,
look in `isolation.return_links` for the call and return lines.

Guard records only locations during the two repeat runs. Both calls must
return from the same edited hunk. Guard skips this hint when a profiler
is active or another reached edit in the file shares a name or attribute
with the return. The returned result can still reflect a mistake earlier
in the calculation.

Guard repeats both controls, then restores one hunk from the base in a
fresh copy of the current implementation. It holds the test inputs and
all other edits fixed. Budget for up to `2 + 2N` **extra** pytest runs and
three checkout copies in total. Use trusted code and repeatable tests. Each
run still shares the external environment and may have side effects.

Read `isolation.trials` for the path, base and current line ranges, and
test IDs. A zero line count denotes the gap after the given line.
`statement_tests` lists direct hits. When present, `assertion_tests`
lists tests with matching strings and `early_exit_tests` identifies
tests supporting the tie break. A string match alone gives no execution
credit for the assignment. Check `tests` to see which outcomes the replay
actually restored. When a variant cannot run, look for `collection_failed` or `fixture_failed` in its run records.
`reproduced` means two runs restored the base outcome for the listed
tests. A failure must match the assertion line in the test file, or the
exception type and innermost repository frame. Guard checks test selection,
call order and Python inputs. A new failure signature disqualifies that
trial. Unstable controls stop isolation and turn a successful exit into 2.

Check `comparison` separately. Restoring a hunk can reproduce an exception
even when there is no deleted statement to measure. The comparison remains
inconclusive in that case. Review the assertion or exception before editing.
Several changes may interact, and matching a failure location cannot
establish a unique cause. `no_match` only covers the trials attempted.

Include passing tests that protect nearby behavior. For example, dropping
a file filter could make a failing exclusion test pass while breaking a
test for the filter itself. With a trusted base recording, try

```bash
codenib guard verify --base main --check-regressions --observations ../base.json --isolate 2 --json -- -q
```

The usual limit of 20 recorded tests applies. Check `observations.targets`
and `comparison.not_run`. In a `different_failure` trial,
`failed_only_in_trial` lists tests that passed both controls but failed
with the partial edit. Guard rejects that trial after one run. Check the
failure before relying on the edit. Other tests may still be missing.

### Which edits in one file interact?

Restoring just a call can fail if the same patch removed its import.
For a trusted, repeatable test, try related edits together.

```bash
codenib guard verify --base main --check-regressions --isolate-groups 2 --json -- -q tests/test_cart.py
```

Each group contains at least two edits and leaves at least one edit in
the file untouched. A file with fewer than three edits has no eligible
group. Use `--reduce-files` separately from both hunk options.

For a single investigation, pass both hunk options. In CodeNib's own
checkout, after `make record-impact` on a trusted base and a subsequent
edit, you can reuse the recording to select existing regression tests.

```bash
python -m codenib guard verify --base HEAD --check-regressions \
  --observations "$(git rev-parse --git-path codenib-guard-tests.json)" \
  --isolate 2 --isolate-groups 2 --json -- -q --tb=short \
  -m "not slow and not integration and not integration_serial and not integration_serial_consumer"
```

Guard finishes the single-edit budget first. If any single edit restores
an outcome twice, it skips groups, even if other tests still fail.
Otherwise it tries groups against the same controls. Both stages stop
on unstable controls. Every trial still starts in a fresh copy. With
limits `N` and `M`, allow up to `4 + 2N + 2M` pytest runs in total.
The original pytest exit and comparison still apply.

With both hunk options, `isolation.limit` is the sum of both budgets.
`isolation.eligible` counts candidates in the stages reached.
`isolation.fallback.limit` gives the group budget. A missing
`isolation.fallback.eligible` means the group stage was skipped.
A zero means it found no eligible groups. Only grouped trials have
a `hunks` list.

Guard starts with edits in statements reached by the same test on either
version. It follows names in those edits to changed imports, module-level
functions and parameters in the base file. These hints can miss dynamic
bindings or confuse shadowed names. The tests decide whether the proposed
group restores an outcome.

In `isolation.trials`, compare the size of `hunks` with `file_hunks` and
check `supporting_lines` for base declarations used to expand a group.
Only `tests` identifies reproduced outcomes. The result describes one
group at a time. Some members may be unnecessary. Run a wider suite on
the actual change before accepting it, even if every focused test passed.

### Do the reproduced changes still work together?

Suppose one edit restores a price test and another restores a fee test.
The bill test still fails in each trial. Include all three tests and
passing tests for neighboring behavior. Add `--combine` to check the
two edits together in the same investigation.

```bash
codenib guard verify --base main --check-regressions \
  --isolate 2 --isolate-groups 2 --combine --json -- -q tests/test_cart.py
```

Guard takes all `reproduced` trials from this invocation, including
trials in different files. It restores overlapping hunks once in Git
order. The union can restore a whole file if other Python edits remain.
It skips a source state identical to either control or any earlier
trial. Budget up to two extra pytest runs for one combination. Guard
keeps the original exit code and comparison rules, and leaves your
checkout unchanged.

Check `isolation.combination.status` separately from the individual
trial results. `members` uses one-based trial numbers. `files` gives the
combined ranges by path.

| Status | What to check |
| --- | --- |
| `reproduced` | Two matching runs preserved the individual outcomes and execution evidence. `tests` lists verified outcomes. `additional` lists those that no member restored on its own. |
| `lost` | At least one individually restored outcome was lost. Inspect `lost` for test IDs. |
| `different_failure` | A failure differs from both controls. Review `failed_only_in_trial` and any `lost` IDs. |
| `missing_execution` | A previously confirmed test no longer reached its edited file. A passing test can bypass the behavior. |
| `insufficient_trials`, `already_tested`, `not_run` | No combination was run. Check member count, source overlap and control status. |
| `invalid_run`, `unstable_variant`, `unmatched_source` | The source or execution checks failed. Inspect the recorded runs. |

The combination is a diagnostic. A smaller edit can look equivalent
alone and behave differently when combined. Rerun the actual proposed
patch on a wider suite. The default selector may omit affected tests.

### Does this regression need both sides of an import?

A change can remove a helper and change the function that used it. Restoring
the function alone can make a test fail inside the import. Guard can check
each file separately and both together while keeping your other edits.

```bash
codenib guard verify --base main --check-regressions --isolate-imports --json -- -q tests/test_cart.py
```

Include passing tests for nearby behavior. Use this option on trusted Python
changes with repeatable tests. It runs the original tests and can start pytest
up to eight more times after the initial two runs. Use it separately from
hunk isolation, combination and file reduction.

Look at `import_pair.status` and the original regression verdict separately.
For `confirmed`, each test in `import_pair.tests` failed on your changes and
with either file restored alone. It passed twice with both restored and
executed code in both files. The checkout stays unchanged. Review the two
files before making a fix and run wider tests on the actual patch.

Guard tries one direct import between changed files. It checks which local
modules were loaded on the base and prefers the pair reached by the most
newly failing tests there. The source line suggests where to look. The
experiment tests whole files and cannot establish that the import statement
itself caused the failure.

| Result | What to check |
| --- | --- |
| `no_candidates`, `no_contrast` | No eligible pair or no pass/fail change. Dynamic imports and modules removed from memory can escape detection. |
| `no_match` | Inspect each trial's `restored` list. A single file may suffice. |
| `different_outcome` | Check `lost`, `failed_in_pair` and both control outcomes before using the pair. |
| `missing_execution` | A passing test may have bypassed one of the files. |
| `inconclusive`, `incomparable`, `unstable_controls`, `unstable_variant` | Review skipped or missing calls, collection errors and repeatability. |

The three entries in `import_pair.trials` cover the importer, the imported
file and both. A trial can list `missing_module` for a call that raised
`ModuleNotFoundError` at the candidate import. A collection error cannot
establish this interaction. When the two files account for all implementation
changes, `reused_base` points to the two base executions.

### Which files need to change together?

If a focused test distinguishes two versions and the patch spans several
files, try a smaller patch in private copies. For example, a search entry
point and the index it calls may both need to change for a test to pass.

```bash
codenib guard verify --base main --compare-base --reduce-files 6 --json -- -q tests/test_search.py::test_first_result
```

Use `--check-regressions` to keep the original tests instead. Choose either
`--reduce-files N` or `--isolate N`. Budget for at most `2 + 2N` extra pytest
runs and three private copies. The same trust and side-effect limits apply.
Guard leaves your checkout and staging area alone.

Guard repeats both controls. It first tries the changed Python files
reached during test calls whose outcomes flipped between pass and fail.
It then tries dropping edits in the same directory together and individual
files one at a time. New and deleted files count. Every accepted subset
must reproduce the full patch's outcomes twice across all selected tests,
including the failure locations described above. Skipped tests or changes
in collection can leave the search inconclusive.

Inspect `reduction.kept` and `reduction.removed`. For the final set,
`without_file` shows what happened when one file's edits were dropped.
`without_siblings` groups two or more files directly in the same directory
when other files remain. Read `matches_base` as a return to the observed
base outcomes. An import failure during collection is an `invalid_run`.
Check `trials` for the exact sets tested. `untried` means that combination
has no evidence. Check `budget_exhausted` before drawing conclusions.

The search is greedy. Another combination may be smaller, and omitted
edits may matter for other tests. Keep the paired comparison verdict and
run wider checks before splitting a patch. Unstable controls stop the
search and turn a successful exit into 2.

### Does a smaller patch keep other behavior?

Before splitting a change, save the focused report outside the checkout.
Check the proposed files on a wider suite that includes the original
test. For example, a search fix may pass the first-result test while
dropping an edit needed for ranking.

```bash
codenib guard verify --base main --compare-base --reduce-files 6 --json -- -q tests/test_search.py::test_first_result > ../focused.json
codenib guard check-reduction --report ../focused.json --json -- -q tests/test_search.py tests/test_rank.py
```

Keep the usual pytest marker filters on both commands. For a report
with current tests, `--changed-tests` selects edited pytest files.
`--observations FILE` includes those files and the matching untouched
tests from a trusted base recording. An unchanged test can detect a
missing interaction that the new tests miss. For a report produced with
`--check-regressions`, select the base tests explicitly after `--`.

Guard checks the saved Python inputs and file set, then runs the full
patch and the smaller patch twice each in fresh copies. All focused tests
must run again with at least one additional test. A changed selection,
an unstable outcome or a collection error leaves the comparison unresolved.
For a collection error on the smaller patch, inspect `related_tests`.
These pytest IDs include the focused tests and other tests that called
one of the same changed files on the full patch. Guard keeps parameter
IDs distinct. For a separate diagnostic run, select these IDs after
`--` with the same pytest settings. Use `related_test_files` to include
other tests in those modules too. Keep the wider failure visible.

If the smaller patch dropped a new Python module, add `--retry-imports`
to the same wider check before `--`. For example, a test might import a
new constant during collection and fail before any test can call it.
Guard matches each missing module name to the local file loaded during
collection on both full runs. It retries once with those files restored
in private copies, only if both failed runs agree, no test ran, every
error maps to a new omitted implementation file and the result still
omits some edits. Other collection failures stop the check.

The first failed import can hide the next one. For each failed test
module, Guard also checks its top-level absolute imports against the
same full-run records. It includes matching new sources in the same
attempt and lists them under `also_imported`. These extra candidates
may be unnecessary. Guard skips relative and nested imports in this step.

Read `import_recheck` separately. It contains the observed imports,
the new file set and the outcome of testing that set. It can reveal a
second failure in a test that never ran before. The original comparison
remains unresolved and exits 2. A marker filter can leave a requested
file in `not_run` and a matching retry `incomplete`.

If a passing test fails on the smaller patch, `lost` gives its ID and
failure location. Guard identifies omitted files called by those tests.
When adding them back still leaves a smaller patch, Guard runs that
combination twice. Read `recheck` separately. A match only describes the
selected tests and does not change the original verdict.

Allow up to six pytest runs, or eight with `--retry-imports`.
Use trusted code and reports. Tests share
the external environment. Guard does not execute saved pytest arguments
or edit the working tree. Exit 0 means a wider passing match. Exit 1
means the smaller patch lost a passing test or matched a known failing
focus. Other unresolved comparisons exit 2.

## Comment on pull requests

A reviewer reads the diff and cannot see what the diff leaves out. The impact
action adds one comment to a pull request that says, for each definition the
change edits:

- **Callers outside the change.** Code that calls the edited definition and was
  not edited itself, each linked to the line of the call. These are the places
  a changed signature or return value can break.
- **Tests that reach it.** How many tests reach the definition within three
  calls, grouped by test file, with one call path per file and the command that
  runs them. "None found" marks a definition the graph sees no test for.
- **Rewritten tests.** Existing tests whose own lines the change rewrote.
- **Changed Python test files.** A separate command runs these files in the
  current checkout, including new tests absent from the graph.

The comment combines the graph of the commit the pull request branched from
with the files in the diff. It uses no model or API key and updates in place
on every push. A change adding both a new source file and a Python test can
get a test command even when the graph has no path to the new code.

```yaml
name: CodeNib impact
on: pull_request

permissions:
  contents: read
  pull-requests: write

jobs:
  impact:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0
      - uses: sysevol-ai/CodeNib/.github/actions/impact@main
```

The first run on a base commit builds its graph, which takes from seconds to a
few minutes; later runs on the same base reuse it and take seconds. A pull
request from a fork runs with a read-only token, so its report appears in the
job summary instead of a comment.

To see the same comment locally:

```bash
codenib guard check --base main --markdown
```

??? note "Action inputs"
    | Input | Default | Meaning |
    |---|---|---|
    | `repository-path` | `.` | Checkout of the pull request |
    | `base` | the pull request's base | Revision to compare with |
    | `comment` | `true` | `false` writes the job summary only |
    | `token` | the workflow token | Token that writes the comment |
    | `depth` | `3` | Calls between a test and the change |
    | `python-version` | `3.12` | Python that builds the graph |
    | `cache` | `true` | Keep the base commit's graph between runs |

    Edits outside any definition, such as imports and module constants, are
    not traced to callers.

## Notes that stay attached to code

Some knowledge is not in the code: why a function is shaped the way it is, a fix
that was tried and reverted, an invariant other code relies on. A note records
it and names the functions it is about:

```bash
codenib guard note add "Cart copies its items, so callers can reuse their list." \
  --anchor shop/pricing.py:Cart.__init__ --kind invariant
```

Notes are Markdown files in `.codenib/notes/`, so they are reviewed and
versioned with the code. Each note stores a fingerprint of the code it is
anchored to. When a change touches that code, or a function it calls directly, the
guard shows the note. When the anchored code itself changes, the guard marks
the note as possibly out of date until someone checks it:

```bash
codenib guard note list                                    # every note and its state
codenib guard note confirm .codenib/notes/cart-copies-its-items-so-callers.md
```

Kinds are `decision`, `gotcha`, `invariant`, `contract` and `note`.

## Languages

The walk from a change to the code that calls it is the same in every
language. What differs is what counts as a test and how to run it.

| Language | A test is | Suggested command |
|---|---|---|
| Python | a function or method named `test*` in a test file | `python -m pytest <ids>` |
| Go | `Test*`, `Benchmark*`, `Fuzz*` or `Example*` in a `_test.go` file | `go test ./dir -run '^(A\|B)$'`, with `-bench` for benchmarks |
| Rust | a function marked `#[test]` (also `tokio::test`, `rstest`) | `cargo test --workspace -- <names>` |
| JavaScript, TypeScript | a whole test file | none: the project picks its runner |

The graph must be built for the language, which needs its provider installed
(`codenib toolchain install`). A repository with several languages is guarded
for those whose provider is present.

Only Python has been measured on real regressions. On one commit each of a
real project: Go (gin) listed 39 of 454 tests for a changed function; Rust
(byteorder) saw only the 2 tests written as plain functions, because tests
generated by a macro are not definitions in the graph; JavaScript (preact)
listed none, because its graph lacked the calls between modules. Constructor,
alias, base-class, operator and unknown-receiver reach are Python only.

## How well it works

On 68 agent patches that pass SWE-bench Verified's tests but break other tests
in the project's full suite, the guard listed a broken test for 42. On patches
that broke nothing, it listed a median of 13 tests. Selecting every test file
that imports a changed module listed a broken test for 22, at a median of 81
tests. The guard shows the ten tests nearest the change first; a broken test
was among those ten for 18 of the 68. Without operators and calls of unknown
type the guard listed a broken test for 38, at a median of 11. The method and
data are in pull requests
[#976](https://github.com/sysevol-ai/CodeNib/pull/976) and
[#1118](https://github.com/sysevol-ai/CodeNib/pull/1118).

A list is only useful if the agent acts on it. In an A/B run on 24 Django tasks
chosen because earlier agents broke hidden tests on them, Claude Code with the
guard, with no hook and with a hook naming the full test suite each left one
hidden regression, on the same task. That cohort gave the guard almost nothing
to catch, so it shows no difference either way. In that one case the guard
listed all eight broken tests, but the agent had rewritten them to expect its
new behaviour; such edited tests now come first in the list. The setup and
results are in
[pull request #1010](https://github.com/sysevol-ai/CodeNib/pull/1010).

Most misses go through calls that a code graph cannot see: framework code that
calls methods by name or runs registered callbacks, and tests that start the
program in a separate process. Others reach the change, but in more than three
calls. A test the guard does not list can still fail.

??? note "Scope and privacy"
    - Python tests are functions or methods named `test*` in test files. The
      suggested command uses pytest node IDs; other runners can run
      the same tests by name.
    - Files added since the base commit are not in the graph, so code reached
      only from them is not checked.
    - The hook sends nothing over the network. `codenib guard install
      --share-first-run` opts in to one anonymous event, the first time the
      hook reports, with no repository, path or code in it.
    - Graphs are kept under the CodeNib state directory, three commits per
      repository.
