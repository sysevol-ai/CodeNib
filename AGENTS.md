# AGENTS.md

CodeNib is a Python 3.11+ code analysis agent with tree-sitter chunking,
semantic graph construction, hybrid retrieval, and MCP-facing search tools.
Use this file as the repo-level contract for Codex and other code agents.

## Layered Objectives

Work in this order unless the user gives a narrower task:

1. Protect `main`: do not merge draft PRs, PRs with unresolved code failures, or
   stacked PRs whose dependency chain is not clear.
2. Make changes reviewable: keep commits focused, preserve existing ownership
   boundaries, and avoid unrelated refactors.
3. Verify the changed surface: run the smallest relevant test first, then widen
   to the job or marker tier that matches the risk.
4. Keep stacked work coherent: merge or rebase dependencies before dependents,
   and re-check diffs after a base branch changes.
5. Codify repeated feedback here or in the nearest directory-specific rules
   file so future agents do not repeat the same mistake.

For broad multi-step work, keep an explicit layered goal active until the
requested surface is implemented, locally verified, documented, and reconciled
with relevant PRs/issues. Do not mark a broad goal complete just because a
single subgoal landed. Prefer local targeted verification and continued
implementation over waiting on slow remote CI; run the remote/slow tier after
the merge queue or feature batch is otherwise coherent.
Update each milestone's outcomes and open gates in the PR that changes them;
an update only on a parallel branch does not keep that PR's roadmap current.

For the current multi-language SCIP cold-start and acceleration program, use
`docs/scip_multilanguage_roadmap.md` as the durable objective record. Update it
whenever a backend is promoted, a C++ acceleration gate changes, or a related
issue/PR is closed.

For the storage boundary and the gated persistence hypotheses, use
`docs/storage_backend_roadmap.md` as the durable objective record. Update it
whenever the Wiki database boundary changes, an experiment gate changes, or a
related issue or PR is reconciled.

For the cognitive-debt reduction program, use
`docs/cognitive_debt_roadmap.md` as the durable objective record. Update it
whenever a package changes lifecycle class, an experimental surface is retired,
an architectural dependency direction changes, or a subtraction iteration is
completed.

For the adoption, OpenRouter, and Wiki preview program, use
`docs/adoption_roadmap.md` as the durable objective record. Keep shipping
CodeGraph capabilities separate from experimental grep/Jev results, and
update the relevant milestone when its acceptance gates or PR status change.
The immediate CodeGraph product priority is the real-workflow net-benefit
gate in A0 of that roadmap, with the pilot contract in
`docs/experiments/codegraph_net_benefit.md`. Keep workflow acceptance,
matched task outcomes, and observed repeat use separate from retrieval scores
and demonstrations. Record a promotion, narrowed scope, or no-go decision;
setting up the study does not complete the program. Preserve source-identity
checks and the Storage Scope Guard while improving working-tree usability.

The public repository entry must produce a navigable Repo Wiki through the
existing Wiki pipeline. A source browser or a short AI explanation does not
satisfy that outcome. Generation progress must reflect actual work; completed
pages and interrupted attempts must survive refresh. Saved visitor Wikis start as
unlisted, link-readable results. An explicit owner publication may add a
completed, source-checked Wiki to Browse; never retroactively list older results
or equate generation consent with catalog publication. Use the shared
architecture reader for prepared and visitor Wikis. Reduce initial chapter
breadth before cutting supported mechanisms, rationale or boundaries from prose;
source-check success alone does not establish reader quality.
Visitor Wiki search must plan chapter coverage, not reuse an issue-localization
prompt or silently exclude tests needed by a validation chapter. Keep the same
reader rubric available on prepared and newly generated visitor pages. Compare
the same source/outline/evidence when evaluating prose; a longer explanation or
a green citation check does not establish parity with indexed examples.
Readers told us the Wiki helps but that it is too fine-grained, sounds
machine-written and is hard to picture, so how a page reads is a publication
gate alongside its citations. Keep `quality.readability_report` blocking, and
change a limit only with measurements of published pages, recorded in
`docs/wiki_story_pipeline.md`. A page that fails must keep a path to passing, so
a new limit needs a renderer rule or a rewrite that can satisfy it; a withheld
page is worse for a reader than an imperfect one. Rank pages and choose figures
from the recorded call graph, not from a model, and keep detail pages reachable
rather than removing them.
A ready chapter must not silently hide a rejected architecture or unavailable
code index: display explicit visual coverage. Hosted graph views must come from
the pinned compiler/source artifacts, never model-authored arrows. Keep source
previews self-contained so opening a saved graph cannot trigger provider calls.
Public first-visit examples must also be self-contained: retain the source
commit, indexed relationship anchors and exact excerpts. Label a selected call
path as such; do not present it as a complete architecture or runtime trace.
Keep the marketing and Wiki example in one shared asset, and keep source-only
previews separate from claims about arbitrary-repository graph coverage.
Switching first-visit nodes or calls must keep the surrounding layout and page
scroll position stable. Preserve syntax coloring and source-line alignment;
scroll long excerpts only inside the source pane.

## Storage Scope Guard

- The only product database boundary is the Wiki-only
  `codenib.storage.WikiStore` facade; its supported implementation is
  `SQLiteWikiStore`, owned by the Wiki domain. Keep pluggability to constructor
  injection plus the Wiki conformance harness. Do not add a backend registry,
  capability matrix, or dynamic discovery system.
- Keep `RepoManifest`, BM25, FAISS, igraph, and portable context payloads as
  manifest-bound file artifacts. Do not move their refs, snapshots, jobs,
  leases, or lifecycle into a generic database or object-store abstraction.
- At the v0.2.3 boundary, `codenib.storage` became a single-file Wiki-only
  facade and the retained-storage CLI commands were removed. Do not turn that
  module back into a package or reintroduce a generic catalog, CAS, schema
  state, storage protocol, backend registry, or product route.
- The v0.2.3 release was the complete migration window for legacy
  `agentwiki_*.json` caches. Do not restore JSON discovery, read-through,
  adoption, writes, file locking, provenance markers, or audit accounting;
  Wiki persistence requires an injected `WikiStore`.
- Keep built-in Wiki generation waiting bounded without stealing an owner's
  lock or starting duplicate work. Maintenance audits and dry runs must not
  mutate the source database or broaden the public storage facade.
- The source-checkout-only H1 hybrid-index experiment was deleted on
  2026-10-29: its 2026-10-04 deadline passed without a current non-test
  consumer or a promotion decision. Its evidence stays in
  `docs/experiments/hybrid_index_h1.md`; do not restore its implementation,
  developer script, or tests. Default-off or source-only status is not
  permission to keep an unevaluated experiment.
- H2-H7 are demand-gated hypotheses, not implementation authorization. Do not
  add FAISS/igraph persistence, jobs, leases, hot switching, per-file CAS,
  xref de-materialization, GC, overlays, PostgreSQL, object storage, shared ANN,
  distributed coordination, or backend discovery before the preceding gate
  and a current product need are recorded in the roadmap. Tests, roadmap
  entries, and planned adapters do not count as consumers.
- Put any future persistence protocol at a real domain I/O boundary. Name the
  current production call site, use one domain protocol and one implementation
  first, and remove the old path in the same program. Sharing SQLite does not
  justify recreating a generic catalog or object-store protocol.
- For a non-trivial cross-thread/process lock, retained owner, or multi-phase
  lifecycle, state the invariant and linearization point in the PR or adjacent
  docstring. Also state lock order when multiple locks exist and recovery
  ownership when state outlives the call; add one deterministic test of the
  invariant or reproduced race. Otherwise reuse an existing transaction,
  lease, pin, or recovery path, or simplify the design.
- Prefer one domain conformance harness driven by a store fixture/factory, one
  implementation suite, and one product-vertical regression. Fault tests must
  target observable boundaries or a named prior bug, not arbitrary Python-line
  interruption.
- Replace a milestone's prior status with its current outcomes, open gates, and
  PR/ADR links; do not append implementation chronology. Put implementation
  traces in code, tests, ADRs, or the changelog.

## Dev Commands

```bash
make dev          # pip install -e ".[dev,test]"
make test         # run the local unit tier; never makes billed API calls
make record-impact IMPACT_SUITE=test/guard # record one trusted base suite
make plan-impact  # preview test selection and recorded costs without running pytest
make test-impact  # current changed tests and recorded callers, unit markers
make test-all     # run every marker tier, including external/slow tests
make test-slow    # run credential- and model-dependent slow tests explicitly
make bootstrap-ubuntu # install Ubuntu system deps, Python dev deps, and all local toolchains
make bootstrap    # install Python dev deps and local toolchains without sudo/apt
make multilang-tools # install active SCIP/LSP plus cold-start SCIP/LSP smoke tools
make toolchain-doctor # verify locally installed toolchain commands resolve on PATH
make scip         # install active SCIP toolchain under CODENIB_SCIP_TOOLS_DIR
make zoekt-tool   # install Zoekt binaries under CODENIB_SCIP_TOOLS_DIR
make web-deps     # install the Wiki frontend's dependencies (Vite + React)
make scip-cold-start-system-deps-ubuntu # install Ubuntu base deps for cold-start tools
make scip-cold-start-tools # install Java/C#/JVM/Ruby/PHP SCIP smoke toolchains
make lsp-smoke-tools # install Java/C#/Ruby/PHP/Kotlin LSP smoke tools
make ruby-project-bundle PROJECT_ROOT=/path/to/ruby/repo # prepare Ruby overlay Gemfile/bundle
make php-project-scip-tool PROJECT_ROOT=/path/to/php/repo # optionally prewarm project-local scip-php
make core-build   # build the C++ core/ pybind acceleration module
make ask-quality  # run the deterministic Ask retrieval gate for this checkout
make scip-cold-start-smoke # run generated SCIP cold-start smoke
make scip-project-smoke # run SCIP smoke on PROJECT_ROOT/PROJECT_LANGUAGE
make lsp-smoke    # run generated Java/C#/Ruby/PHP/Kotlin LSP graph smoke
make lsp-project-smoke # run LSP smoke on PROJECT_ROOT/PROJECT_LANGUAGE
make graph-route-alignment # compare graph routes for PROJECT_ROOT/PROJECT_LANGUAGE
make multilang-registry-check # check registry and capability matrix consistency
make install      # pip install -e .
```

For Ruby toolchain installs, prefer the Makefile targets over ad hoc `gem`
commands. If the default system gem lacks Ruby headers, pass
`RUBY_GEM=/path/to/gem` to the same target instead of installing tools outside
`CODENIB_SCIP_TOOLS_DIR`.

Pre-commit uses black with line length 88, isort, flake8+bugbear, and
clang-format for C/C++. Use the formatter versions pinned by
`.pre-commit-config.yaml` through their hooks; an unrelated environment's
Black or isort can produce changes that fail the release all-files check.

## Git, Commit, And PR Rules

- Do not add AI attribution footers or generated-by text to commits, PR bodies,
  or review comments.
- Use Conventional Commits: `type(scope): summary`, with `type` in `feat`,
  `fix`, `docs`, `refactor`, `perf`, `test`, `chore`, or `ci`.
- Keep commit subjects imperative and at most 72 characters. Use the body for
  why the change was made and how it was verified.
- When passing multiline commit, squash-merge, PR, or review bodies through a
  CLI, supply real newline bytes rather than literal `\n` escapes. After a
  squash or rebase merge, inspect the resulting commit message before treating
  reconciliation as complete.
- PR bodies must follow `.github/PULL_REQUEST_TEMPLATE.md` with the existing
  headings in order: `Summary`, `Changes`, `Type of Change`, `Testing`,
  `Checklist`.
- When an issue must remain open, state that directly without placing GitHub
  closing keywords next to its reference, even in a negated sentence. Verify
  the related issue state after merging; a source-discovery repair must not
  close a separate ownership problem.
- This repository allows squash and rebase merges, not merge commits. For
  stacked PRs, do not blindly squash each PR into `main`; first confirm the
  dependency chain and restack dependents so their diffs stay clean.
- Before merging, confirm the PR is not draft, is mergeable, has no failing
  required checks, and has all dependent changes merged or explicitly accounted
  for. Treat cancelled checks as incomplete, not green, and a PR with no checks
  at all as untested: a macOS job cancelled for want of a runner, or a PR whose
  CI never started, ran nothing.
- Squash-merge with an explicit subject and body (`gh pr merge <n> --squash
  --subject … --body …`). GitHub's default message joins the branch's commit
  bodies and keeps their `Co-authored-by` trailers. When a later PR says it
  contains or replaces an earlier one, merge only what the earlier one still
  adds, and say so in the message.
- A PR runs only the unit tier. The integration and serial tiers run after the
  merge, on main, and a red `unit` there hides them (it runs with `-x`, and
  every later job needs it). Look at main's Full CI after merging.
  Inspect unresolved review threads as well as check statuses. Resolve valid
  findings; verify provider-protocol findings against current official schemas
  and record the evidence before resolving a false positive.
- Pin every external GitHub Action in workflows and composite actions to a
  full 40-character commit SHA, with the exact release tag retained in a
  trailing comment. Local actions under `./` do not need a commit pin.

## Documentation Writing

Public pages (`README.md` and the published `docs/` site) are read by people
deciding whether CodeNib fits their problem and how to use it. Write for that
reader. A page is not a record of how the work was done.

- Lead with the point. Open each page and section with what it is for and
  what the reader should take away, in one or two plain sentences. Then
  explain the concept, then how to use it, and only then the reference detail:
  flags, paths, field names, and edge cases.
- Explain concepts before code names. Define each term in plain words where it
  first appears, and then use it consistently. A reader should be able to follow
  the explanation without knowing class names, module paths, run IDs, or
  experiment-arm labels.
- Write product documentation, not an experiment report. A page says what
  something is, when to use it, how to run it, and what it achieved, in that
  order. State a result in a sentence or a small table with its scope, then
  stop. Run provenance (dates, commits, seeds, digests, token and time
  figures), protocol mechanics (preflight gates, denominators, fallbacks), and
  lists of caveats go in a collapsed `??? note` block at the end of the
  section, on the harness reference page, or in the excluded
  `docs/experiments/` log, never in the main text.
- Keep only what the reader needs. Cut internal history, and cut caveats that
  do not change what the reader would do. Move implementation detail to the
  reference or harness page where it belongs. Do not paste lab-notebook prose
  into user-facing pages.
- Keep pages current. Replace an outdated statement in place; do not append
  "update" notes or a chronology. Experiment logs belong in the excluded
  `docs/experiments/` tree or in the PR.
- Scope every claim briefly. A result names the benchmark, the method and the
  setup difference that matters, and the sample size, in the same sentence,
  and it links to the evidence. Do not present a research-script result as
  product behavior.
- Use short paragraphs with one idea each. Use a table to compare items with the
  same fields, and prose to explain why. Avoid chains of footnotes and stacked
  qualifiers.
- Before committing, reread each changed page from the top as a newcomer would.
  After the first screen, the reader should know what the page is for and what
  to do next.

## Figures and Images

A figure on a public page (`README.md`, the docs site, `codenib.ai`) exists to
make one point faster than a sentence can. These rules keep the figures of a
page reading as one set. `test/test_readme_figures.py` checks the mechanical
ones for the README.

- One figure, one point. Write the point as a sentence first. If a figure
  needs two sentences, draw two figures or cut one. Do not combine a
  mechanism, a result and a caveat in one image.
- Draw what was measured. The strongest figure is a result with real values:
  a few thick bars, one line, or one dot per result with its interval, the
  number that matters written large beside its mark. Do not draw a chart-shaped sketch whose lengths are made up; it
  looks like data and is not.
- Explain a mechanism with a worked example. Take one small concrete case
  with real values (one pull request, three records, the two lines kept) and
  draw what happens to it, with a caption that says what to notice. Abstract
  boxes and arrows with no values in them explain nothing.
- Large marks, few of them. Bars are at least 24 pixels thick and a dot that
  stands for a result is at least 14 across, with room around them. Rows of thin bars, small squares or dots read as a
  spreadsheet. If the figure looks like a table, make it a table.
- At most one figure per section. A screenshot, a recording and a diagram of
  the same feature compete; pick the one that carries the point and fold the
  rest into `<details>` or link to them.
- Titles and conclusions are page text, not pixels. A figure holds the marks,
  the labels needed to read them, and the one number it exists to show. The
  heading above it and the sentence below it say what was measured and on
  what.
- Label directly. Name each mark beside it. A legend is for three or more
  series; axes and gridlines are for charts read against a scale.
- Draw at the size it is shown. The README column is 830 pixels wide, so a
  README figure is 830 wide and no text in it is smaller than 13 pixels. A
  full-window screenshot shrunk to that width is unreadable; crop to the part
  that makes the point, or draw it.
- Two colours. A neutral grey for the baseline or the context, and one accent
  for CodeNib or the thing in focus. In the README both come from GitHub's own
  text colours for the theme (`THEMES` in `scripts/render_readme_figures.py`),
  solid, never a pale tint. A third colour needs a meaning the figure states.
- One visual language. Figures are drawn by the scripts in `scripts/`
  (`render_readme_figures.py` for the README), in Geist, with flat marks,
  hairlines, and no box inside a box. Do not add a figure made by hand in
  another tool or exported from a plotting library's defaults.
- Follow the reader's theme. A README figure has no background of its own and
  ships as `NAME-light.svg` and `NAME-dark.svg` in a `<picture>` element. The
  product captures are the only images that keep their own dark surface.
- Keep captures current. When the Wiki's map or Overview changes, take the
  README's captures again with `node web/scripts/capture-readme.mjs`; when the
  app window on codenib.ai changes, film it again with
  `node web/scripts/capture-readme-app.mjs`. Do not retouch them. A moving capture ships with a still one for readers who turn
  motion off.
- No raw output as illustration. Logs, long command output and generated
  files belong behind a link to the page that explains them, not in the
  README or on the homepage.
- Write the `alt` text as the point of the figure, in full sentences, so the
  page still makes sense without the image.

## Testing Guidance

- A fix comes with a test that fails on main and passes with the fix. A PR's
  Testing section names the failures that also fail on main, and what was not
  run: a real agent rather than the stub, WebKit, a Mac. Known environment
  failures are listed in `test/CLAUDE.md`.
- For repeated edits on a trusted Python checkout, `make record-impact`,
  `make plan-impact` and `make test-impact` use one private recording per
  worktree. Set `IMPACT_BASE` consistently (default `HEAD`). The plan only
  estimates whether selection is worth trying. Keep the
  normal focused and wider verification tiers. This single current run cannot
  establish a regression. See `docs/guard.md` for selection and cost limits.
  For import-time defaults or missing line matches, try `IMPACT_SCOPE=file`
  on both plan and test with the same recording. Check unmatched files,
  missing calls and collection errors before interpreting the result.
  For repeated checks that only need outcomes, `make test-impact IMPACT_TRACE=0`
  keeps the execution checks and skips line tracing. Use the default mode
  before drawing conclusions about changed line coverage.
- When isolating a Python regression, include passing tests for behavior
  the change must preserve. For example, check both glob filtering and
  recursive exclusions. Review `failed_only_in_trial` and run wider tests
  before treating a partial revert as a repair.
  When several edits restore different tests, check their combination
  before attributing all results to one patch. With Guard, add
  `--combine` to hunk isolation and inspect `isolation.combination`.
  An edit that looks optional in one trial may matter in the union.
  For a suspected Python import dependency, check the importer alone,
  the provider alone and both with other edits fixed. A missing module
  during collection cannot prove the two edits are needed together.
  Guard offers this check separately with `--check-regressions --isolate-imports`.
  To follow remaining failures on trusted tests, use `--diagnose N` separately.
  Count only the selected cumulative trial. A change in the failed assertion
  is still a failure. Preserve the original verdict and run wider tests,
  including current feature tests that a whole-file revert could break.
  Use `guard check-diagnosis --report <file> --changed-tests -- -q <tests>`
  for a selected trial and edited pytest files. Pass the original targets
  and marker filters again. Check the current feature tests actually ran.
  When the candidate breaks a passing test, add `--refine 2` to that
  check if up to four additional pytest runs fit the budget. The original
  verdict still applies. Inspect the one-based `refinement.selected`.
  For an exact diff, add `--write-patch <new-file>` outside the checkout.
  Check `patch.status` and `patch.stage` since a passing refinement keeps
  exit 1. Review the diff and verify any actual fix separately.
- When both implementation and existing pytest expectations change, inspect
  `python -m codenib guard original-tests --base HEAD --plan`. For trusted
  revisions, its `verify_rewritten_command` replays the old expectations on
  both implementations. Preserve the unit markers, check missing calls,
  and distinguish intended behavior changes from regressions.

- Dependency and optional-extra changes in `pyproject.toml` must update
  `uv.lock` in the same change. Run `uv lock --check`; the documentation CI
  installs with `uv sync --locked --only-group docs`.
- Public documentation changes require both `mkdocs build --strict` and
  `python scripts/check_public_docs.py`. Public pages must not link to excluded
  documents, including through GitHub URLs.
  When excluding a new internal document, add it to both `REQUIRED_EXCLUSIONS`
  and `FORBIDDEN_PUBLIC_PREFIXES` in `scripts/check_public_docs.py`.
  A change to the `mkdocs.yml` navigation also requires
  `pytest test/scripts/test_check_public_docs.py`, which pins the tab order.
  A change to benchmark or method docs, or to `codenib/eval/benchmarks/`,
  requires `python scripts/support_matrix.py --check`. Edit
  `scripts/support_matrix.yaml` and regenerate the tables with `--write`;
  do not hand-edit the generated blocks.
- Unit tier: `pytest -m "not slow and not integration and not integration_serial and not integration_serial_consumer" -x --tb=short`
- Integration tier: `pytest -m integration --tb=short`
- Serial integration tier: `pytest -m integration_serial -v --tb=short`
- Generic LSP graph smoke:
  `make lsp-smoke`
- SCIP cold-start smoke:
  `make scip-cold-start-smoke`
- Route-level backend alignment:
  `make graph-route-alignment PROJECT_LANGUAGE=java PROJECT_ROOT=/path/to/repo`
- Slow tier needs LLM credentials and GPU resources; inspect whether a red slow
  job is an infra/config failure before treating it as a code regression.
- New tests default to unit scope. Add heavier markers only when the test really
  needs external repos, SCIP indexing, LLM calls, GPU embeddings, or serial
  mutation.
- Native benchmark readiness must show that the empty control collects and
  executes the intended tests, as well as failing where the reference passes.
  A reference-only production dependency can otherwise conceal a collection
  failure. Record collection errors and model/native test-patch conflicts
  separately from behavioral failures; retain all original selected outcomes.
  Change grading methodology only in a separate, explicit protocol, and keep
  reference material and grading feedback outside model inputs.
- A committed Docker image can retain bind destinations in `Config.Volumes`.
  Bind the active workspace once and mask only other inherited destinations;
  masking the active bind again causes a duplicate-mount failure. Record each
  returned container identity before startup or inspection, verify its owner
  label before removal, and clean up only that invocation's identities.

## Critical Code Conventions

- `CodeChunk.start_line` and `CodeChunk.end_line` are 0-based tree-sitter line
  numbers.
- `CodeLocation.start_line` and `CodeLocation.end_line` are 1-based output
  locations. The conversion happens downstream in `dataset/gt_locate.py`.
- `.c` files use the `cpp` chunker; there is no separate C chunker.
- Graph node and edge types are centralized in `codenib/types.py`. Use the
  constants and helpers there instead of hard-coded string literals.
- Describe `dependency_subgraph` as bounded incoming/outgoing static references
  in public copy and tool reference pages. Legacy `callers`/`callees` labels do
  not make every edge an invocation: fields, types and function values also
  produce references. Keep documentation tables aligned with MCP semantics;
  source inspection must support call-path and runtime claims.
- Persisted graph schema changes require updating `_SCHEMA_VERSION` in
  `codenib/graph/code_graph.py` and checking C++ decoder parity under `core/`.
- New languages should flow through the language registry instead of adding
  isolated dispatch maps.
- Git run on a person's checkout must not depend on their git settings. Build
  its command with `_git_argv` in `codenib/annotations/runner.py` (colour,
  `core.quotePath`, `diff.noprefix` and `diff.mnemonicPrefix` off; no external
  diff or textconv), and pass `-z` for lists of names. A look that runs in the
  background sets `GIT_OPTIONAL_LOCKS=0` and must not refresh the index: a
  `git diff` that locked a submodule's index lost agents' edits in 91 of 910
  turns (#1285). `diff.noprefix` once changed what the time machine read
  (#1271).
- Opening a project only reads it. CodeNib's own Python starts with `-P`
  (`codenib/_module_command.py`), so a project's `random.py` or `json.py`
  cannot stand in for the standard library (#1271). Git is never started in
  the home folder or above it (#1277).
- An index update rewrites the BM25 files in place first and saves the manifest
  last, seconds or minutes later, and holds `compiler_cache_lock` throughout. A
  reader whose manifest does not match the files must ask under that lock
  whether a later index explains it (`_index_was_replaced` in
  `codenib/web/repo_registry.py`) before it reports damage. Refreshing alone
  does not tell: until the update ends it reads the earlier manifest again.
  Never skip the fingerprint check to get past the mismatch.
- ContextBench source-overlap diagnostics must use the pinned official
  `Gold.line_spans_init()` normalization (available as `gold_line_spans` in
  evaluator reports), not raw annotation path strings. Container-prefixed
  `/workspace/<repo>/` or `/testbed/` annotations otherwise silently lose credit
  in auxiliary counts even when official scores are correct. Preserve frozen
  results and label any retrospective diagnostic correction explicitly.
  If canonical annotations do not resolve in the pinned source, retain official
  paths and denominators and report evaluation-only `gold_source_issues`;
  do not silently remap paths or discard unavailable annotation lines.
- Solver source credit requires a version-bound execution receipt and an exact
  observation in a confirmed model input. Requested shell ranges, assistant
  summaries, elided output and undelivered submission diffs are not read evidence.
  Keep arbitrary shell output and modified-file coordinates explicitly
  unattributed until their original-source mapping is verified; partial coverage
  must not be presented as a complete ContextBench score.
  Multi-file search observations must bind each complete visible match to its
  file and captured version; a shared line number/text is not file identity.
  Report scan/output caps and skipped files rather than implying full coverage.
- ContextBench grep audits must validate the captured original reply and its
  actual model delivery against source-version receipts. Re-executing ripgrep
  is not a byte-for-byte oracle: traversal order and capped hit subsets may
  change on an unchanged checkout. Preserve recorded inputs and scores when a
  diagnostic rerun differs; do not replace observations with the rerun.
- Preserve prospective benchmark tasks by reading raw dataset READMEs and
  metadata-only columns instead of HTML dataset viewers, which may automatically
  render gold contexts and reference patches. Record any exposed preview task
  IDs and exclude them from future unseen validation. Keep completed cohorts and
  their timing intact rather than retroactively changing their outcomes.
- Before freezing a paid model experiment, verify the selected model's current
  thinking, tool-choice and output-limit constraints in official documentation.
  Requested CLI flags do not prove effective behavior. Distinguish main assistant
  models, auxiliary models in terminal usage, SDK turns and HTTP request counts.
  For source-only delivery checks, define accepted capped-response outcomes
  prospectively; do not change an earlier protocol's terminal-status or source
  credit rules after seeing its failures.
- Prove a separately installed tool's imported modules from outside the
  analyzed checkout. `python -c` otherwise imports checkout source through its
  working directory, which does not establish the runtime serving the tool.
  Check the imported paths and complete selected module hashes before timing.

## Directory-Specific Rules

Codex does not automatically load `.claude/CLAUDE.md`, but those files remain
the authoritative local notes for several subtrees. Read the matching file
before editing the listed area:

| Path | Required extra context |
| --- | --- |
| `codenib/code_chunking/` | `codenib/code_chunking/CLAUDE.md` |
| `codenib/graph/` | `codenib/graph/CLAUDE.md` |
| `codenib/dataset/` | `codenib/dataset/CLAUDE.md` |
| `test/` | `test/CLAUDE.md` |
| `desktop/` | `desktop/CLAUDE.md` and `desktop/DESIGN.md` |

The project-wide Claude notes in `.claude/CLAUDE.md` are useful background, but
do not rely on Codex discovering them automatically.
