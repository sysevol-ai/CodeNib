# test/ — rules

Mirrors the `codenib/` package layout. Loads on top of the project-wide
[`.claude/CLAUDE.md`](../.claude/CLAUDE.md).

## Marker tiers

| Marker | Scope | Duration |
|--------|-------|----------|
| _(none)_ | Unit — pure logic, mocks only | ~1 min |
| `integration` | External repos, **read-only / parallel-safe**: chunkers, fixture-based SCIP | ~2 min |
| `integration_serial` | **Mutates shared repos** (SCIP indexing, `process_instance`, `git checkout`/`apply`) — must run sequentially | ~25 min |
| `integration_serial_consumer` | Consumes the `graph.pkl` written by `integration_serial` (runs in a separate downstream job) | ~5 min |
| `slow` | LLM API calls, GPU embeddings | ~15 min |

```bash
make test                                         # unit only; safe local default
pytest -m "not slow and not integration and not integration_serial and not integration_serial_consumer" -x  # unit only
pytest -m "integration and not slow"           # parallel-safe integration
pytest -m integration_serial                   # serial (repo-mutating)
pytest -m integration_serial_consumer          # graph.pkl consumers
make test-slow                                  # slow only; may make billed calls
```

A new test defaults to the unit tier — only add a marker if it actually needs
the heavier deps, and pick the right tier: anything that *mutates* a shared
repo must be `integration_serial`, never plain `integration` — the
`integration` job runs parallel under pytest-xdist and a mutating test breaks
it. The CI jobs key off exactly these markers (`unit`, `integration`,
`integration-serial`, `graph-consumer`, `slow`; `scip-core` runs the C++
executables and SCIP/Fact/clangd Python gates through `make core-test`) — see
[`docs/ci_cd.md`](../docs/ci_cd.md) for the job chain.

## Tests under CI's parallelism

Both unit gates run `pytest -n auto --timeout=180` with the `grep` extra
installed: on the self-hosted runner that is 64 tests at once. `make test`
runs serially, with no timeout and without `grep`. A test that passes there,
and on a quiet hosted runner, can still fail on main's Full CI. Run a new or
changed unit test alone and with `-n auto` before pushing.

- **Never read a state that a background thread sets as if the request had
  set it.** A task reads "queued" until its own thread marks it running, which
  under load can come after the next request. Gate the canned agent instead
  (`CODENIB_TASK_GATE` in `test/web/test_task_routes.py`), or wait for the
  state with a deadline.
- **A file that is there is not work that is done.** The review controller
  writes `status.json` when a review begins. A test that took it for the end
  stopped the controller while its git commands still ran, and failed twice on
  main within a day. Wait for the work itself, or for what the file says.
- **Give every wait one generous limit** (60 s in the route tests), not a
  short one per step: a run that takes a few seconds alone took half a minute
  under load (#1304). The wait for an agent to end after a stop is one too. Let
  the canned agent go on for longer than that wait, so that a stop that does
  nothing still fails the test, and do not time the stop as well.
- **No unit test may ask a model through the real `claude` or `codex`.** Both
  may be on the path and signed in, so a test that does spends the person's plan
  and passes all the same. Give the runner a stand-in, and to look for a leak, put
  a script named `claude` first on `PATH` that writes down each call.
- **Timestamps are kept to the second.** Do not prove an order by comparing
  two of them unless the runs are seconds apart.
- **What the app reads on its first request, a stand-in must give it.** The
  Wiki reads its allowed origins then, so stand-in settings without them fail
  whenever the test is the first in its worker to call the app (#1304).

## Known environment failures

These fail for reasons outside the change; say so in the PR rather than
diagnosing them again.

- `test/annotations/test_task_context.py::test_a_named_issue_goes_along_as_information`
  needs a network download, refused in sandboxes (#1272, #1274, #1298, #1301).
- `test/annotations/test_task_sessions.py::test_event_helpers` failed on main
  as well as on #1244 and #1253–#1260.
- Locally, a umask of `002` fails `test/test_captured_directory.py`, which
  records file modes; CI runs with `022`.

## Fixtures & caches

- Repo fixtures cache clones under `${CODENIB_TEMP_DIR}/gt-test/`.
- HuggingFace dataset cache lives at `~/.codenib/`.
- Git fixtures that copy or swap `.git` must disable automatic maintenance
  before committing, so transient maintenance files cannot race the snapshot.
- When executing captured Python source with `-I`, also pass `-B` and verify
  `sys.flags.dont_write_bytecode`. Isolated mode ignores `PYTHON*` environment
  settings; an environment-only bytecode setting can add files and invalidate
  the source receipt. Retain failed source-preservation attempts separately.
- SCIP identity captures use filename-driven parametrization with a fixed
  single-file shape. Put independently shaped multi-file captures in their own
  fixture directory so existing globs do not collect them as compatible cases.
- CodeNib's managed loggers do not propagate to the root logger. Attach
  `caplog.handler` to the actual logger and use `caplog.set_level` for the
  expected severity when asserting its records. Console setup can change
  capture-handler thresholds; attaching the handler alone still depends on
  another test's logging setup.

## Gotchas

- An optional dependency absent from `sys.modules` may still be installed.
  Use the declared test dependencies or `pytest.importorskip`, rather than
  inserting a global mock during collection. Check neighboring real-object
  tests in the same invocation when changing import setup.
- Metadata-inventory regressions must change file size or entry identity rather
  than assume separate writes receive distinct timestamps. Source-read content
  authentication has its own byte-hash checks; keep those assertions separate.
- BM25 eligibility or candidate-limit changes must also run
  `pytest test/index/sparse_idx/test_bm25_index.py`; this real SCIP-backed
  graph test is serial and excluded from the unit tier. Filtering before a
  candidate limit may refill the result set. Check test-file exclusion,
  eligible result capacity and preserved implementation order instead of
  assuming that filtering must reduce the number of returned results.
- Module-local `subprocess` test doubles must preserve the constants and
  exceptions the exercised path reads, including `PIPE` and `TimeoutExpired`.
  Reproduce against unchanged code before counting fixture failures as product
  regressions.
- Keep regression watchdogs independent of runner timeouts. Unit CI uses
  `pytest-timeout`, so its `SIGALRM` may already be armed.
- For a module-local no-I/O check, replace that module's `os` binding with a
  guarded proxy. Do not replace process-wide `os.open`, `os.read`, or
  `os.stat`: pytest-xdist control threads and reporting still need them, and
  can exit the worker instead of producing a test failure.
- The unit gate and the app's bundle install with pip, so they take the newest
  version a dependency's range allows, not the one `uv.lock` pins: on
  2026-12-31 that was `mcp` 2.4.1 beside a pinned 2.3.0. Run code written
  against such a package on the newest and on the oldest version of its range
  before pushing (`pip install --target <dir> 'mcp==2.0.0'`, then
  `PYTHONPATH=<dir>`).
- **Package shadowing**: a `test/<name>/__init__.py` whose `<name>` matches a
  top-level package (e.g. `scripts/`) shadows that real package under pytest's
  rootdir import mode. Two independently-green PRs can break once merged — when a
  test dir mirrors a top-level package name, revalidate the *merged* tree, not
  just per-PR CI.
- The `slow` job needs LLM API keys + a GPU; a red `slow` run is usually
  pre-existing infra flake, not a regression in your change — don't block merges
  on it without checking it failed for the same reason before your PR.
