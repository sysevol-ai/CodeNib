<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Incremental Graph Patching

CodeNib contains a low-level, experimental graph patcher for studying safe
file- and symbol-level updates. Most languages use an LSP server; C/C++ can
refresh clangd `.idx` data in a direct experimental workflow.

> **Production gate:** `IndexCompiler.update_repo()` reuses views whose
> source and builder identities are still current, but atomically rebuilds
> requested views affected by a source or policy change. It does not invoke
> builder delta paths, with one exception that is on by default: a stale
> Python graph is patched by its builder, which rebuilds only the changed
> files and reads what changed from the pinned source, not from Git. See
> [Rebuilding changed files with the builder](#rebuilding-changed-files-with-the-builder-python).

There are two distinct surfaces:

1. **`IndexCompiler.update_repo()`** (recommended) — reuse current views and
   rebuild changed requested views under manifest admission control.
2. **`LSIndexer.graph_patch()` and builder `incremental_update()` methods** —
   low-level experimental APIs. The rest of this page documents that layer;
   the production compiler does not call the language-server patcher.

## Compiler-Driven Updates (Recommended)

`IndexCompiler.update_repo()` advances an existing manifest (written by an
initial `compile_repo()` build, see [MCP server](../mcp.md)) to the repository's
current authenticated source identity:

```python
from codenib.compiler import IndexCompiler
from codenib.compiler.index_builders import (
    IndexBuilderRegistry,
    register_default_builders,
)

registry = IndexBuilderRegistry()
register_default_builders(registry, languages=["python"])

compiler = IndexCompiler(registry)
compiler.compile_repo("/path/to/repo")   # initial full build

# ... new commits land ...
compiler.update_repo("/path/to/repo")    # reuse current or atomically rebuild
```

`update_repo()` compares the manifest's `last_indexed_commit` against `HEAD` and then:

- **Nothing to do** — `HEAD` unchanged and every requested index `fresh`: returns the existing manifest untouched.
- **Retry incomplete builds** — `HEAD` unchanged but some requested index is missing or not `fresh` (a previous run failed partway): re-runs a full `compile_repo()` so the failed indexes are retried instead of staying stale.
- **Full rebuild fallback** — no manifest, an unreadable manifest, or an empty `last_indexed_commit` (no complete baseline was ever established): falls back to `compile_repo()`.
- **Changed source or policy** — each affected requested view publishes one
  complete new generation. BM25, vector, and Zoekt run their full builders; a
  Python symbol graph is patched by its builder where it can be and rebuilt
  otherwise. No view mutates the live generation in place.

### last_indexed_commit Semantics

The manifest claims `HEAD` as `last_indexed_commit` only when **every** requested index built successfully. If any build fails, `last_indexed_commit` is left at the previous commit (empty when no full build ever succeeded), so the next `update_repo()` retries the failed indexes rather than reporting "nothing to update" and leaving them stale forever. Failed entries are still recorded in the manifest with `status="failed"` and the error in their metadata.

### Admission Control for the Symbol Graph

The following contract applies only when callers invoke the experimental
`SymbolGraphBuilder.incremental_update()` API directly. An incremental
symbol-graph result is only *admitted* when the patched artifact can be taken
as equivalent to a fresh rebuild. `SymbolGraphBuilder` delegates that decision
to the `UpdateVerifier` contract (`codenib/compiler/verification.py`):

| Verifier | Behavior |
|----------|----------|
| `NullVerifier` (default) | Proves nothing and says so: `verified=False`, `checked=False`, reason `"no verifier configured"`. |
| `AlwaysAdmitVerifier` | Admits without checking (`verified=True`, `checked=False`). An explicit opt-in for environments that have accepted the risk deliberately. |
| `FactProjectionVerifier` | Compares the facts a patched graph states with those of a fresh build: vertices and anchored edges as multisets, identified by unified name. It needs the fresh graph, so it measures a patch rather than saving a build, and it does not replay requests against the persisted graph. |

With the builder's default `require_verification=True`, an unadmitted patch is discarded and the graph is fully rebuilt — so out of the box the symbol-graph path behaves exactly like a full rebuild until a real verifier is configured. To accept unverified patches, construct `SymbolGraphBuilder` with `AlwaysAdmitVerifier()` (or `require_verification=False`) and register it in place of the default. Either way the outcome (`verified`, `verification_checked`, `verification_reason`) is written into the manifest entry's metadata, so admission is auditable on disk. A patch that touches no source files of the configured languages is admitted directly.

Independently of verification, the builder falls back to a full rebuild
whenever the incremental path cannot run safely: no previously indexed commit,
no existing `graph.pkl`, an unresolvable `HEAD`, uncommitted changes to tracked
files, an occurrence sidecar without a matching delta contract, a missing
language server, or any patch failure.

For TypeScript and TSX, schema 5 also protects the separate file-to-file import
layer. Before starting the language server or mutating the graph, the patcher
compares tree-sitter fingerprints of static imports and source-bearing
re-exports at the indexed and target commits. A changed statement or anchor,
an added or deleted file, or a rename requests a full rebuild; a body-only edit
may remain incremental in the direct experimental API. That API catches an
explicit rebuild request and falls back to a full generation, so it cannot
silently retain stale import edges.

### What a patch keeps and what it looks up again

A patch is exact only where it does not ask the language server. The graph was
built by one analyser and the language server is another, so the patcher keeps
every fact the build produced that an edit did not touch, and looks up only
the edited lines:

- **File scope.** A changed file with no vertex in the graph was outside the
  build's scope, for example a `tests/` directory when the project limits its
  analyser to `src/`. It is not patched in.
- **Lines.** Definitions and reference anchors on untouched lines move by the
  lines added above them, computed from the file's exact edits. This covers
  what `documentSymbol` does not list: overloads that share a name, module
  variables, and references made by a module's top-level code.
- **Changed bodies.** In a function whose body changed, references on
  untouched lines are kept; only the edited lines are looked up again.
- **Only what the builder defines.** A language server lists more than a
  builder indexes. The patcher leaves out a JavaScript or TypeScript callback
  and what is declared inside it, and a Rust module under `#[cfg(test)]`. A
  file the graph holds with no definition at all, such as a JavaScript test
  file, keeps its references and has only its edited lines looked up.
- **Refusal.** When two definitions share a name and the edit touches one that
  is not tracked, the patcher asks for a full rebuild instead of guessing.

What remains inexact is on the edited lines themselves: the two analysers can
disagree on what an edited line defines or refers to.

### Rebuilding changed files with the builder (Python)

For Python there is a second way to patch that removes that disagreement: have
the graph's own builder check the changed files, and replace their part of the
graph. It does not start a language server.

```python
from codenib.graph.incremental.builder_patch import rebuild_changed_files
from codenib.graph.incremental.change_mgr import detect_changed_files

changed = detect_changed_files(repo, base_commit, "HEAD", extensions={".py"})
rebuild_changed_files(graph, repo, changed, symbol_table=index_dir / "pyrefly-symbols.json.gz")
```

- **Why it is exact.** pyrefly reports a file the same whether it is checked
  alone or with the whole project. References from the changed files resolve
  through `pyrefly-symbols.json.gz`, the symbol table a full pyrefly build
  writes beside the graph; without it the rest of the project would look like
  an external library.
- **What else it rebuilds.** The files that refer into the changed files are
  rebuilt too, because their references can now resolve differently. Up to 20
  of them are always checked together with the changed files; more are
  rebuilt only when the changed files gain or lose a definition. Past 200 such files it reports `dependents_skipped`
  and leaves them. A folder whose files all moved away is removed, as a fresh
  build would not have it.
- **What a file reads besides its references.** The symbol table records every
  import with its line, also one that found nothing. A file whose import of a
  name from a changed module left no reference on that line is checked with the
  change, because the change may answer it (an import of a whole module leaves
  no reference either way and does not count); so is a file whose imports name a
  definition that came or went, also through another module's import of it
  (`readers_rebuilt`). The table also records the links to Python files. A
  linked file is checked under each of its paths, as a full build checks it,
  and a link that comes, goes or points elsewhere rebuilds its file.
- **What it cannot see.** A type that changes in a file that more than 20
  files refer to, while no definition comes or goes.
- **When it refuses.** A graph built by another provider, or whose symbol
  table is missing or was written by an older version, raises
  `BuilderPatchUnavailable`; rebuild once. So does a change that only removes
  files: with nothing to check, the builder cannot bring the rest of the graph
  up to the new commit.

The compiler uses it by default. `codenib index`, and the running Wiki,
which re-runs `codenib index` when the working tree changes, patch a stale
Python graph instead of rebuilding it. To rebuild in full every time:

```bash
CODENIB_GRAPH_INCREMENTAL=off codenib index . --preset graph --language python
```

A stale Python graph is patched when all of these hold; otherwise it is
rebuilt in full:

- the previous graph is complete, from the same builder and source selection,
  and recorded which files it was built from;
- the graph and position index on disk are the files that build recorded;
- its Python part was built by pyrefly;
- in a graph that also covers other languages, as a Wiki of a mixed
  repository builds by default, the change leaves the languages that were
  built alone: no file such a language indexed or would index by its
  extension, and none of its configuration files, such as `package.json`,
  `tsconfig.json`, `Cargo.toml`, `go.mod` or `compile_commands.json`. Only
  the Python part is rebuilt; the rest is kept as built;
- a language the graph left out because its build failed, for example
  because its tools are not installed, still fails when it is built again.
  A fresh build would try it, so the patch tries it first; if it builds now,
  the graph is rebuilt in full to take it in;
- the change includes at least one Python file the builder can check, and
  leaves `pyproject.toml` and `pyrightconfig.json` at the project root as
  they were, since those decide which files are checked and the version every
  symbol carries;
- at most 200 files refer into the changed files when definitions were added
  or removed.

What changed is read from the previous build's recorded file contents and the
source the compiler has just fingerprinted, not from Git. The patched
generation updates the graph and the position index together (a graph that
covers several languages has no position index, built or patched) and carries
the same receipts as a full build, so the MCP server and the guard load it like
any other. Its entry records `update_mode: incremental` and `patch: builder`,
and `verified: false`: it is admitted because patches matched fresh builds on
the commits measured below, not because this one was compared.

### How exact and how fast a patch is

A patch is exact when the graph it gives states the same facts as a fresh
build of the same commit: every vertex and every anchored edge. The builder
patch was exact on every commit measured that the compiler patches; the
language-server patcher is close but rarely exact.

| Language | Patch | Commits equal to a fresh build | Lowest edge F1 |
|---|---|---|---|
| Python | builder | 27 of 27 (CodeNib, requests, flask) | 1.0 |
| Python | language server | 9 of 20 | 0.997 |
| Go | language server | 1 of 3 (gin) | 0.981 |
| JavaScript | language server | 1 of 7 (preact) | 0.992 |
| Rust | language server | 0 of 4 (byteorder) | 0.969 |

The builder patch's position index, which answers "what is at this line and
column", matched a fresh build's too.

On a large project the builder patch saves most of a build. On CodeNib (about
1,450 Python files), a commit touching up to nine Python files was patched in
13–40 seconds, the files that refer into them included, where a full build
took 160–270 seconds. A commit touching 58 files took as long as a full build.
CodeNib indexed the way its Wiki indexes it, for all six of its languages of
which only Python could be built, was brought up to two later commits by
`codenib index` in 42 and 28 seconds, where a full build took 174 and 246;
both graphs equaled a fresh build.
On a small project such as requests or flask, a full build takes a few
seconds and a patch takes about as long.

The language-server patcher's largest errors came from creating what the
builder does not define: the callbacks of a JavaScript test file, and Rust
modules compiled only for tests. With those left out, what remains is on the
edited lines and in definitions a macro generates. Only Python has a builder
patch. Until a language-server patch is equal on the commits you care about,
treat its graph as a fast approximation and rebuild before relying on it.

??? note "How these were measured"
    `scripts/profiling/check_patch_exactness.py REPO COMMIT [COMMIT ...]
    --patch builder` builds the graph at the first commit's parent, patches
    it to each commit in turn, builds fresh at each commit, and compares the
    two with `FactProjectionVerifier` and the position index. Builder-patch
    commits: chains of 10 requests, 9 flask and 6 CodeNib commits, each
    patched onto the last (the CodeNib chain opens with a 58-file change),
    plus single commits that retype a package, move or rename files
    (flask's move to `sansio/`, a CodeNib module move) or delete 65 files.
    Eight commits that change `pyproject.toml` are not counted: the compiler
    rebuilds those in full, and two of them did change which files pyright
    checks. Full builds ran pyrefly in five
    processes on an M1 Mac, with other work on the machine, which is why
    their times vary. An earlier measurement found 20 of 20 commits of
    requests, xarray, sphinx and django equal in the graph alone.

## How It Works

Given a base commit (matching the current graph) and a target commit:

1. **Detect files and hunks** — `git diff --name-status` identifies
   modified/added/deleted/renamed files; `git diff -U0` provides inclusive,
   0-based old/new hunk ranges.
2. **Round 1 (prepare vertices)** — all changed files are classified before
   cross-file edges are queried. Added symbols are created, deleted symbols
   are removed, and existing shifted/affected symbols are updated in place.
3. **Round 2 (connect edges)** — affected symbols rediscover outgoing
   references; added symbols discover both incoming and outgoing references.
   Edge writes are batched after all Round 1 vertices exist.
4. **Refresh range indexes** — the `O(V + E)` line-span and call-site indexes
   are rebuilt so `query_range()` immediately sees the post-patch graph.

The two-round design ensures a definition added in one changed file exists
before another changed file tries to connect a reference to it.

### Symbol Classification

For modified files, the patcher compares the existing graph with the new
`documentSymbol` snapshot and classifies each symbol:

| Class | Meaning | Patch action |
|------|---------|--------------|
| `deleted` | Present only in the old snapshot and its old span overlaps a hunk | Remove the vertex |
| `added` | Present only in the new snapshot | Create the vertex and discover incoming/outgoing references |
| `affected` | Stable identity, but its new span overlaps a hunk | Keep the vertex; refresh stale outgoing references |
| `shifted` | Stable identity and body, but its start line moved | Rename/update the vertex and shift its anchored outgoing edges |
| `unchanged` | Stable identity and line | Leave it untouched |
| `invisible` | Present in the baseline graph but absent from `documentSymbol`, outside every hunk | Preserve it; this covers definitions the LSP outline cannot represent |

An `affected` symbol takes one of two paths. If every overlapping hunk
preserves line count, only outgoing edges anchored in the changed ranges are
removed and rediscovered; surviving anchors are shifted uniformly. If a hunk
changes line count, all outgoing references for that symbol are cleared and
its full body is rescanned. Incoming edges remain attached because the vertex
is updated rather than deleted.

When a container overlaps a hunk only because one of its children is affected,
the classifier demotes the container to `shifted`. Its span metadata is still
refreshed, but the child owns the reference rescan and avoids duplicate work.

### Severed-edge contract

A full-file rebuild can temporarily cut references between the rebuilt file
and the rest of the graph. Each cut call site is recorded separately as:

```text
(
  source_name,
  target_name,
  source_unified_name,
  target_unified_name,
  anchor_file,
  anchor_line,
)
```

This is a six-element tuple, not a source/target pair: parallel references
between the same symbols remain distinct when their call-site anchors differ.
Incoming edges are safe to remap to the rebuilt target. Outgoing edges are
remapped only when the source body is still trustworthy; otherwise LSP
discovery replaces them. Recorded anchor lines are preserved or rebased
through a known file shift before the edge is restored.

### LSP Interaction

Each language uses a specific language server, started via stdio by `LSPClient`:

| Language | Server | Install |
|----------|--------|---------|
| Python | `basedpyright-langserver` | `make python-lsp-tool` |
| Rust | `rust-analyzer` | `make rust-tool` |
| TypeScript/JS | `typescript-language-server` | `make typescript-lsp-tool` |
| Go | `gopls` | `make gopls-tool` |
| C/C++ | `clangd` | `make active-system-deps-ubuntu clangd-tool` |

The patcher queries three LSP methods to rebuild the graph:

1. **`textDocument/documentSymbol`** — get the hierarchical symbol tree of a file (used in Round 1 to discover new/changed symbols)
2. **`textDocument/references`** — find all call-sites of a symbol across the project (used in Round 2 to reconnect incoming edges)
3. **`textDocument/semanticTokens`** + **`textDocument/definition`** — scan tokens in changed line ranges, then resolve each cross-file token to its definition (used in Round 2 to reconnect outgoing edges)

`LSPClient` auto-resolves server binaries from PATH / conda / venv / Go,
Cargo, npm-global, .NET global tools, and local user bin directories.

**C/C++ special case**: clangd's background indexer refreshes `.idx` files
for affected translation units. `patcher_cpp.py` removes the old changed-file
subgraphs, reads the refreshed `.idx` data to restore their vertices and
references, then rebuilds the same range indexes as the generic patcher.
Header changes can invalidate multiple translation units, so that path may do
more work than the source-file list alone suggests. The `.idx` refresh is
prepared before graph mutation; if reindexing, decoding, merging, or range-index
construction fails, the patcher restores the original in-memory graph and
raises instead of returning a partially updated graph.

## Prerequisites

- An existing `CodeGraph` (built via `LSIndexer.run_pipeline()`, see [scip_index](../scip_index.md))
- The corresponding language server installed (see table above)
- The project must be a git repository with both the base and target commits reachable
- The checked-out, tracked working tree must represent `target_commit`.
  Symbol and `.idx` snapshots come from files on disk; the compiler path
  enforces a clean tree and uses the resolved current `HEAD` as its target.

## Usage

```python
from codenib.ls_router import LSIndexer
from codenib.graph.code_graph import CodeGraph

# Load a graph built at commit v1.0
graph = CodeGraph.load_graph("/cache/project/graph.pkl")

# Patch it to HEAD
indexer = LSIndexer("/path/to/project", language="rust")
result = indexer.graph_patch(graph, base_commit="v1.0", target_commit="HEAD")

graph.save_graph("/cache/project/graph.pkl")
```

`base_commit` is passed into the patcher as `earlier_commit`, and
`target_commit` as `later_commit`. The same pair drives both changed-file
detection and every modified file's old/new hunk coordinates. Direct
`patch_files()` callers may omit `later_commit`; its effective value is then
`HEAD`. The returned `commit_earlier` and `commit_later` fields record the
effective pair used by the patch.

**Supported languages:** Python, Rust, TypeScript/JS, Go, C/C++.

### Return Value

`graph_patch` returns a stats dict:

```python
{
    "files_modified": 1,
    "vertices_created": 2,
    "vertices_deleted": 0,
    "vertices_shifted": 3,
    "refs_incoming": 5,
    "refs_outgoing": 3,
    "nodes_before": 45,
    "nodes_after": 47,
}
```

## Interactive Demo

See the [Interactive Demo](interactive.md) for a step-by-step walkthrough of
classification, in-place vertex preparation, reference discovery, and the
final range-index refresh.
