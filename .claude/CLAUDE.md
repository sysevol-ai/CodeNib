# CLAUDE.md

CodeNib is a code analysis agent with graph-enhanced search. It parses
multi-language codebases with tree-sitter, builds semantic graphs (igraph),
and provides hybrid retrieval (BM25 + FAISS/Milvus embeddings + regex/trigram +
LLM re-ranking) via litellm. Retrieval is exposed both as composable agent
skills and over the Model Context Protocol (MCP); the Wiki, the change guard,
GitHub thread context and the Mac app are built on the same index. Python 3.11+.

The rules every agent follows here, Claude Code or another, are in
`AGENTS.md`; Claude Code does not read that file on its own, so it is imported:

@../AGENTS.md

> **Layered rules.** This is the project-wide file (always loaded). Several
> subtrees carry their own `CLAUDE.md` with deeper, domain-specific rules that
> load on demand when you touch files in that directory. See
> [Per-directory rules](#per-directory-rules) below.

## Package structure

```
codenib/
  code_chunking/   # Tree-sitter chunkers: Python, Go, Rust, C++, JS/TS  (CLAUDE.md)
  graph/           # CodeGraph (igraph), ROI subgraph, range queries; graph/incremental/ patchers  (CLAUDE.md)
  dataset/         # SWE-bench loading, ground-truth extraction, query synthesis  (CLAUDE.md)
  index/           # BM25 sparse, FAISS/embedding, regex, trigram (Zoekt); index/incremental/ git-diff updates
  compiler/        # Two-phase index compilation: IndexCompiler -> RepoManifest
  scip_interface/  # Language-specific SCIP indexing and decoding (pyrefly, rust-analyzer, scip-typescript)
  ls_index/        # Language-server indexers and decoders (clangd, generic LSP)
  facts/           # Provider-neutral, per-file semantic fact contracts
  ops/             # Retrieval operators: retrieve, expand, filter, rerank, transform
  agent/           # Agent utilities: keyword extraction, re-ranking, resource guards, skills + runner
  mcp/             # MCP server over stdio
  model/ llm/      # Retrieval pipelines and planners; litellm chat interface
  wiki/            # Index-derived Wiki generation
  web/             # The Wiki's FastAPI backend, also the desktop app's service
  annotations/     # Questions, change requests and notes on pages, and the agent tasks that answer them
  threads/         # Thread context and tickets for GitHub issues and pull requests (preview)
  guard/           # Change-time guard: the tests a change reaches
  memory/          # Past agent sessions and commits, anchored to the code they discuss
  work/            # Shared context for agents in parallel checkouts of one repository
  tune/            # Making one kernel faster: why it is slow, what was tried, which to keep
  lens/            # Kernel experiments: size sweeps, System ADE, paired Nsight reports
  control/         # Driving a running CodeNib from outside: `codenib app` and its MCP tools
  artifacts/ clients/ integrations/ sandbox/ serving/  # context artifacts, agent adapters, isolation, serving
  eval/            # Evaluation harnesses: agent runners, retrieval metrics, artifact bundles
core/              # C++ decoder backend (libigraph) mirroring CodeGraph/SCIPGraphDecoder
desktop/           # The Mac app (Tauri + React)  (CLAUDE.md, DESIGN.md)
web/               # The Wiki frontend (Vite + React)  (AGENTS.md)
landing/           # codenib.ai  (AGENTS.md)
test/              # Mirrors package structure; uses pytest markers  (CLAUDE.md)
scripts/           # CLI entry points: dataset collection, embedding, evaluation
third_party/       # Git submodules
```

## Dev commands

The full list is in `AGENTS.md` § Dev Commands. The ones that differ from what
their names suggest:

```bash
make dev          # pip install -e ".[dev,test]"; without the grep extra, so ripgrep tests skip
make test         # the unit markers only, serially, stopping at the first failure (-x)
make scip         # the active SCIP toolchain, including Go, Java and .NET indexers
```

Pre-commit hooks: black (line-length 88), isort, flake8+bugbear, clang-format
for C/C++, and the local `codenib-namespace` hook (`scripts/check_namespace.py`)
guarding the CodeNib naming migration. No CI job runs them: run
`pre-commit run --files <changed files>` before pushing.

## Critical conventions

These bite across the whole codebase — full details live in the per-directory
rules, but keep these in mind everywhere:

- **Line numbering**: `CodeChunk.start_line`/`end_line` are **0-based**
  (tree-sitter); `CodeLocation.start_line`/`end_line` are **1-based**
  (output/HuggingFace). `_chunk_to_code_block()` in `dataset/gt_locate.py` does
  the +1 conversion. See [`codenib/dataset/CLAUDE.md`](../codenib/dataset/CLAUDE.md)
  and [`codenib/code_chunking/CLAUDE.md`](../codenib/code_chunking/CLAUDE.md).
- **`.c` files** use the `cpp` chunker (not a separate C chunker).

## Frontend / web demo

The Wiki is a FastAPI backend (`codenib/web/`, `codenib/wiki/`) and a Vite +
React frontend (`web/`). `make web-start` runs the backend on :8000 and the
frontend on :3000; a bare `npm run dev` in `web/` binds Vite's default port.
To run, screenshot (Playwright) and self-critique the UI, see
[`.claude/guides/frontend-loop.md`](guides/frontend-loop.md). The desktop app
has its own checks: [`desktop/CLAUDE.md`](../desktop/CLAUDE.md).

## Documentation writing

Public docs (`README.md`, the published `docs/` site) are product
documentation for people, not a work log or an experiment report. Lead with
the point and the concept, explain terms in plain words before naming code,
put reference detail last, and keep run provenance and protocol mechanics out
of the main text. Before editing any
public page, read the full rules in
[`AGENTS.md` § Documentation Writing](../AGENTS.md#documentation-writing) and
the docs checks listed under its Testing Guidance.

## Git & PR conventions

Rules for any AI/code agent (Claude Code, etc.) committing or opening PRs here.

- **No agent attribution.** Do **not** add `Co-Authored-By: Claude ...`,
  `🤖 Generated with Claude Code`, session links, or any "made by an AI"
  footer to commit messages, PR bodies, or review comments.
  `attribution: { commit: "", pr: "" }` in `.claude/settings.json` covers only
  the commits Claude Code writes itself. GitHub's default squash message joins
  the branch's commit bodies and keeps their trailers, so squash-merge with an
  explicit message: `gh pr merge <n> --squash --subject "…" --body "…"`.
- **Commit messages**: Conventional Commits — `type(scope): summary`, where
  `type` is `feat`/`fix`/`docs`/`refactor`/`perf`/`test`/`chore`/`ci`.
  Imperative mood, ≤72-char subject; body explains *why* + how it was verified.
- **PRs must follow `.github/PULL_REQUEST_TEMPLATE.md` verbatim** — keep every
  section heading (`Summary`, `Changes`, `Type of Change`, `Testing`,
  `Checklist`) in order. Fill the bullets, tick the relevant `- [x]` boxes;
  do not substitute ad-hoc sections. Add extra context *below* the template,
  never in place of it.
- **A decision goes in a design note, not only in a PR body.** When a change
  removes or replaces a way of doing something, say so in the nearest
  `.claude/design/` note or `CLAUDE.md`, so the next PR does not bring it back.

## CI

Pull-request and trusted full CI are deliberately separate (full reference:
[`docs/ci_cd.md`](../docs/ci_cd.md)):

- **Pull requests:** `.github/workflows/ci.yml` runs one unit gate on an
  ephemeral GitHub-hosted runner. Draft PRs defer this job until they become
  ready for review, unless they carry `full-ci`. A skipped draft run is not the
  required ready-for-review result, and a cancelled run is incomplete. A PR
  with no checks at all was not tested: it is not "no failing checks".
- **Trusted runs:** `.github/workflows/ci-full.yml` runs after default-branch
  pushes, on the daily schedule, or by manual dispatch. Two hosted jobs,
  `preflight` and `vendored-core-build`, start a chain on the persistent
  self-hosted runner: `unit`, `integration`, `integration-serial`, `scip-core`,
  `graph-consumer`, and `slow`.

What this means before and after a merge:

- **A PR's CI is the unit tier only.** The integration and serial tiers run
  only after merge, on main. For a change to graph, compiler, index, chunking,
  dataset or ls_index code, run `pytest -m "integration and not slow"` (and
  `-m integration_serial` for the serial allowlist) before merging.
- **A red `unit` on main hides everything after it.** `unit` runs with `-x`
  and every later job needs it, so their state is unknown, and fixing unit can
  expose failures that were already there. In December 2026 main's Full CI
  was red for two weeks this way, and an integration regression went unnoticed
  behind a flaky unit test. After merging, look at main's Full CI.

On default-branch pushes, the serial chain runs only when the diff touches its
allowlist (chunking, dataset, graph, index, ls_index, core, and related
scripts/tests; see [`docs/ci_cd.md`](../docs/ci_cd.md)). Scheduled and manual
`full` runs force the serial chain. The credential/model-dependent `slow` tier
runs only for scheduled or manual `full` runs; PR labels do not dispatch the
trusted workflow.

Skip mechanisms:
- both workflows use `paths-ignore` for `**.md`, `docs/**`, `LICENSE`, and
  `.gitignore`;
- PR unit: `[skip tests]` in the PR title or the `skip-tests` label;
- trusted default-branch push: `[skip tests]` in the head commit message;
- trusted manual dispatch: `skip_tests: true`.

Full pytest marker reference: [`test/CLAUDE.md`](../test/CLAUDE.md).

## Per-directory rules

Domain rules live next to the code they govern and load on demand:

| Path | Covers |
|------|--------|
| [`codenib/code_chunking/CLAUDE.md`](../codenib/code_chunking/CLAUDE.md) | Chunk depth (L0/L1/L2), per-language chunk types, line-number origin |
| [`codenib/graph/CLAUDE.md`](../codenib/graph/CLAUDE.md) | CodeGraph (igraph), node/edge types, pickle schema versioning, C++ decoder parity |
| [`codenib/dataset/CLAUDE.md`](../codenib/dataset/CLAUDE.md) | SWE-bench loading, ground-truth extraction, line conversion, test repos |
| [`test/CLAUDE.md`](../test/CLAUDE.md) | pytest marker tiers, fixture caches, tests under CI's parallelism, package-shadow gotcha |
| [`desktop/CLAUDE.md`](../desktop/CLAUDE.md) | The desktop app: checks before pushing, macOS gotchas; design rules in [`desktop/DESIGN.md`](../desktop/DESIGN.md) |
| [`web/AGENTS.md`](../web/AGENTS.md) | The Wiki frontend (loaded through `web/CLAUDE.md`) |
| [`landing/AGENTS.md`](../landing/AGENTS.md) | codenib.ai (loaded through `landing/CLAUDE.md`) |

When you edit code under one of these subtrees, follow its `CLAUDE.md` in
addition to this file. If a rule changes, update the file nearest the code,
in the same change that taught it.
