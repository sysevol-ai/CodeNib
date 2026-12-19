<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# CodeNib MCP Server

A [Model Context Protocol](https://modelcontextprotocol.io/) server that exposes
CodeNib's search and static-navigation views over a **pre-built repository
manifest** to coding agents. Transport is stdio; protocol logs go to stderr.

## Installation

```bash
pip install "codenib[mcp]"
```

From a source checkout, `make dev` installs development and test dependencies.
Zoekt search additionally requires its Go binaries on `PATH`:

```bash
make zoekt-tool
eval "$(make --no-print-directory active-scip-env | sed -n 's/^  export /export /p')"
```

## Usage

The MCP server is **query-only**. Build or update the repository views first,
then serve their manifest.

### 1. Build the repository

The default `auto` preset builds BM25+dense when semantic dependencies are
installed and otherwise selects the no-model BM25 path:

```bash
codenib index /path/to/repo
```

Select a richer preset when those tools are needed:

```bash
pip install "codenib[full]"
codenib index /path/to/repo --preset full
```

CodeNib writes the manifest below
`$CODENIB_HOME/repositories/<repo>-<id>/indexes` (default
`~/.codenib/repositories/...`) and prints its exact path. `search_context`
plans over the loaded `bm25`, `vector`, and `symbol_graph` views;
`search_semantic` forces `vector`, while `search_regex` and the LSP-shaped tools
need `symbol_graph`, and `search_zoekt` needs `zoekt`. A failed optional view is
recorded without discarding successful independent views.

### 2. Start the MCP server

```bash
codenib mcp /path/to/repo
```

`codenib mcp` accepts either the repository directory or the exact
`repo_manifest.json` path printed by `codenib index`. For compatibility, the
`codenib-mcp <manifest>` and `python -m codenib.mcp <manifest>` entry points
also remain available. All forms accept
`--log-level {DEBUG,INFO,WARNING,ERROR}` (default `INFO`).

### Tool surfaces

The default `--tool-surface full` keeps the complete MCP tool surface and
preserves existing tool listing and call behavior. To give an agent one bounded
repository-exploration operation, start the server with:

```bash
codenib mcp /path/to/repo --tool-surface explore
```

The `explore` surface lists and accepts only `explore_context`. Calls to tools
hidden by this surface are rejected, rather than merely omitted from tool
discovery.

## Tools

| Tool | Backing index | Result granularity | Use for |
|------|---------------|--------------------|---------|
| `explore_context` | available retrieval, LSP route, `symbol_graph`, verified checkout | grouped source windows | bounded retrieval, navigation, dependencies, and source in one call |
| `search_context` | loaded `bm25`, `vector`, `symbol_graph` | file / symbol | recommended capability-aware ranked retrieval |
| `locate_files` | `bm25`, `vector`, Git history | file | the files an issue is about, and whether a search is still needed |
| `search_semantic` | `vector` | file (l0) / symbol (l2) | natural-language / conceptual queries |
| `search_bm25` | `bm25` | symbol | exact-name / keyword lookups |
| `search_regex` | `symbol_graph` | file / symbol | structural pattern matching |
| `search_zoekt` | `zoekt` | file | fast substring/regex across raw repo contents |
| `dependency_subgraph` | `symbol_graph` | static-reference subgraph | bounded incoming/outgoing references across symbols |
| `lsp_definition` | runtime LSP provider or `symbol_graph` | location | static graph analogue of go-to-definition |
| `lsp_references` | runtime LSP provider or `symbol_graph` | locations | static graph analogue of find-references |
| `lsp_route` | runtime LSP provider or `symbol_graph` | locations | compact route anchors for related symbols |
| `read_source` | content-authenticated source binding | source window | bounded source inspection after retrieval/navigation |
| `get_manifest` | — | — | repo metadata: path, commit, languages, capabilities |

All source locations returned by MCP use 1-based line numbers. Internal indexes
remain 0-based; the MCP adapters perform the conversion once at the boundary.
All search tools reject blank queries and query text longer than 16,000
characters. They accept integer `top_k` values from 1 through 100.

### `explore_context`

Explain how code in the repository fits together. Agents are told to call it
first for questions that span functions or files and to keep Grep for exact
strings. Put the question and any known names, error text or file hints in
`query`; list known function or class names in `symbols`. The response groups
current source windows by file with line ranges and adds static callers and
callees of the main symbols when the graph is available.

In on-demand graph mode, an ordinary cold query starts with source. Request
`symbols` or `include_dependencies=true` when you need indexed relationships.
A Python repository builds its graph in the background from server start;
until it is ready, such a request waits about five seconds, then answers from
source search (with the requested names added to it) and reports a
`graph_preparing` diagnostic, or `graph_unavailable` with the reason after a
failed build. Other languages build the graph on that request. A complete
graph is reused by ordinary queries. Prebuilt mode keeps dependency expansion
enabled by default.

- `query` (str): repository question or code query.
- `symbols` (sequence of str, default empty): optional route and dependency
  seeds; an empty sequence uses the bounded route query fallback.
- `top_k` (int, default 8): maximum admitted source windows.
- `budget` (str, default `"balanced"`): `"fast"`, `"balanced"`, or
  `"thorough"`.
- `direction` (str, default `"both"`): `"impact"` follows incoming static
  references, `"dependencies"` follows outgoing references, and `"both"`
  follows both.
- `include_dependencies` (bool or null, default `null`): use the preparation-mode
  default described above. `true` requests bounded graph neighborhoods;
  `false` omits expansion even when a complete graph is ready.
- `filter_test` (bool, default `false`): exclude test files from retrieval
  branches that support the filter.

The response groups source windows by file and includes the concrete retrieval
and route plan, provider metadata, dependency relationships, source identity,
and a usage summary. Retrieval, routing, dependency expansion, and source reads
degrade independently: an unavailable or failed provider is reported in
`diagnostics` instead of being silently relabeled as another backend. When the
checkout cannot be verified, indexed excerpts or locations are explicitly
marked `verified: false`; they are not presented as live source.

#### Result and connection bounds

`codenib mcp` serves `explore_context` as readable text by default:
`explore_text.render_explore_text` (line-numbered source windows, direct
static references, one-line notes), with no `structuredContent` and no output
schema, because Claude Code presents structured content to the model as JSON
whenever it is present. Text results are measured as
`mcp-text-content-utf8-v1` and projected to 40 KiB. `--explore-output json`
restores the structured result with its JSON text copy, measured over both
forms and projected to 72 KiB per serialized `CallToolResult`; grep/Jev always
uses JSON. CodeNib also enforces a 256 KiB (262,144-byte) hard ceiling on each
serialized result. In-process callers of `explore_context_impl` keep the
256 KiB JSON-measured projection.

Every stdio connection owns an independent in-memory runtime ledger. It retains
at most 160 verified source ranges and is not shared across connections or
process restarts. If an identical verified range would be returned again, the
response can replace its body with a stable `source_call` pointer to the call
that delivered it. Unverified indexed excerpts are never session-deduplicated.
The response summary reports ledger usage, deduplication, and evictions so the
client can account for omitted bodies.

### `search_context`
Plans and executes ranked retrieval without asking the agent to choose an index.

- `query` (str): repository question or code query.
- `top_k` (int, default 10): results returned, from 1 through 100.
- `budget` (str, default `"balanced"`): `"fast"`, `"balanced"`, or
  `"thorough"`.
- `level` (str, default `"l2"`): dense file (`"l0"`) or symbol (`"l2"`)
  granularity.
- `filter_test` (bool, default `False`): excludes test files from BM25 branches.

The response contains the concrete `plan`, repository/commit/source-fingerprint
provenance under `source`, and 1-based source-linked `results`. Reranking is not
hidden in this tool; the current MCP route uses deterministic retrieval fusion
and graph expansion only.

All five search tools retain every admitted ranked metadata row while sharing a
10,000-character source-content budget. Each result receives at most 2,400
characters; lower-ranked results beyond the content budget remain as locations.
A projected result includes `content_projection` with `truncated`,
`original_chars`, `returned_chars`, and the projection strategy. Ranking and
the full source span do not change. Path and symbol metadata also have explicit
field limits; pathological values carry `metadata_projection` rather than
expanding a response without bound.

### `locate_files`
Ranks the source files that an issue is about. The keyword index, the embedding
index, and the commit history rank files separately, and their lists are fused.

- `issue` (str): full text of the issue, at most 24,000 characters.

`agree` is true if all three views have the first file among their first three.
The response then holds 20 files with a few lines of each, to choose from without
searching. Otherwise it holds ten places as a starting point. `missing_views`
names views that were not available; without all three, `agree` stays false.

### `search_semantic`
Vector-embedding similarity search.

- `query` (str): natural-language or code query.
- `top_k` (int, default 10): max results, from 1 through 100.
- `level` (str, default `"l2"`): hierarchy level — `"l0"` (files), `"l2"`
  (functions/methods).
- `score_threshold` (float, default 0.0): minimum similarity; `0` disables the filter.

Returns a list of node dicts (`node_name`, `node_id`, `file`, `type`, `content`,
`score`, `start_line`/`end_line` 1-based). If no vector index is loaded it
returns `{"error": ...}` so callers can recover gracefully.

### `search_bm25`
BM25 keyword retrieval over indexed symbols.

- `query` (str), `top_k` (int, default 20, from 1 through 100),
  `filter_test` (bool, default `False`) —
  when `True`, excludes results from test files.

### `search_regex`
Grep-like regex over CodeGraph nodes.

- `pattern` (str): regex pattern, limited to 4096 characters.
- `top_k` (int, default 20): from 1 through 100.
- `file_glob` (str, default `""`): restrict by file path (e.g. `*.py`),
  limited to 4096 characters.
- `node_type` (str, default `""`): filter by type (`function`, `class`, `method`,
  `file`, …), limited to 4096 characters.
- `case_sensitive` (bool, default `False`).

All regex work, including structural filtering, shares a two-second request
deadline. A request scans at most 100,000 graph nodes and evaluates at most
25,000 content candidates; it stops earlier once `top_k` matches are found.
Timeout and budget errors ask callers to simplify the pattern or narrow the
filters. Plain-string index searches are unaffected by these regex-only guards.

### `search_zoekt`
Trigram search over **raw repository contents** (not the CodeGraph), so results are
file-level (`type="file"`).

- `query` (str): plain substring, regex (`regex:foo`), or atoms like `case:yes` /
  `lang:python`.
- `top_k` (int, default 20): from 1 through 100.
- `file_filter` (str, default `""`): glob/regex appended as `file:<expr>`.

### `dependency_subgraph`

Bounded navigation over indexed static references between symbols. References
can include calls, field access, type use and function values; inspect source
before treating an edge as invocation. External and dynamic calls may be absent.

- `symbol` (str): readable symbol seed; fuzzy resolution is supported.
- `direction` (str, default `"both"`): `"impact"` follows incoming references,
  `"dependencies"` follows outgoing references, and `"both"` follows both.
  Legacy `"callers"` / `"callees"` aliases retain these reference meanings.
- `depth` (int, default 2): traversal depth, from 1 through 8.
- `max_nodes` (int, default 60): root-inclusive node budget (maximum 100).
- `max_edges` (int, default 400): relationship budget (maximum 2,000).

Returns `root`, `direction`, `nodes`, `edges`, `truncated`, and `note`.
Each node's optional `line` is 1-based.
CodeNib 0.2.5 also returns `semantics` describing edge meaning,
reference direction and coverage. Legacy result labels `callers` / `callees`
remain compatible. Version 0.2.4 retains the older response shape; see the
[CodeGraph guide](../../docs/codegraph.md) for the release boundary.

### `lsp_definition` / `lsp_references` / `lsp_route`
Static LSP-shaped navigation through the server's selected runtime provider.
Manifest-bound C/C++ queries use the authenticated persisted graph; they do not
reuse an unauthenticated project-local clangd index. Portable artifacts expose
only their supported portable views and never attach a native provider.

In CodeNib 0.2.5, a verified local Python-only manifest with
`--defer-graph --tool-surface full` can serve an exact positional definition
through locally installed `browser-basedpyright` 1.39.8 software. Prepare it
with `codenib toolchain install /path/to/repository --scope lsp`. The provider
captures every selected file and prepares every selected Python file. Only one
location matching an exact captured function/class declaration is admitted.
It returns a definition candidate, without proving a unique runtime call
target. Python positions use zero-based UTF-8 byte columns; output lines remain
1-based. Version 0.2.4 does not contain this path.

Ambiguous or unsupported definitions, symbol lookups, references and routes
retain the complete-graph route. Missing pinned software or an explicit
`CODENIB_PYTHON_LSP_CMD` selection also retains the existing route. The source
worker closes before graph preparation or source release, and changed source
requires an explicit rebuild. This shortcut is unavailable on Windows,
mixed-language repositories, portable artifacts and the `explore` surface.
Result rows expose provider backend, fallback, capability, and snapshot metadata
when available; `get_manifest.runtime.lsp_provider` exposes the selection before
the first result. These tools return compact locations only; clients should read
source before finalizing.
All three tools require `top_k` from 1 through 100. File paths are limited to
4,096 characters, each symbol field or route entry to 1,024 characters, and a
route query to 16,000 characters. `lsp_route` accepts at most 32 supplied symbol
entries and 16,000 aggregate symbol characters; blank entries still consume the
entry budget before normalization.

- `lsp_definition`: provide either `symbol`, or `file_path` + 1-based `line`
  with optional 0-based `character`; `top_k` defaults to 8.
- `lsp_references`: accepts the same position/symbol inputs;
  `include_declaration` defaults to `true` and `top_k` to 40.
- `lsp_route`: provide `symbols`, with optional `query`, `top_k` (default 12),
  and `include_neighbors` (default `true`) to rank endpoint, bridge/factory,
  provider/value, and type anchors. If no reliable symbol is known, pass
  `symbols=[]` with a non-blank query for a bounded, best-effort graph scan.
  That fallback examines at most 10,000 graph nodes, retains at most 256 query
  matches and 512 expanded candidates, and stops after 100 milliseconds.

### `read_source`
Reads source only while a retained repository authority authenticates the live
bytes against the v2 content fingerprint and per-file records from a direct
manifest or rebound portable artifact.

- `file_path` (str): canonical repository-relative POSIX path; absolute paths,
  traversal, symlinks, and special files are rejected.
- `start_line` (int, default 1): 1-based inclusive first line.
- `end_line` (optional int): 1-based inclusive last line; a request may span at
  most 200 lines.

The response includes at most 16,000 content characters plus the indexed
commit/source fingerprint. `content_projection` reports whether the requested
window was shortened and, when truncation ended on a complete line, the next
`start_line`. Each read session revalidates the retained whole-tree authority
and exact file record. The commit is display provenance only: mutable Git HEAD
is not attested by this content binding. Source drift disables that binding.
For a local manifest server, rebuild with `codenib codegraph init` and retry in
the same connection: the next indexed query or idle manifest-status request
loads the published generation after authenticating current source. A busy
compiler returns a retry message. Connection delivery history and its worker
barrier survive a successful reload. In `--defer-graph` mode, an explicitly
requested graph operation can prepare a complete graph for unchanged indexed
source; for Python, a reload also starts that preparation in the background.
A `--defer-graph` server also handles source changes itself: an indexed query
that finds edited source re-indexes BM25 in the loaded manifest's cache, reloads
and runs once more. A repository initialized without `--language` also detects
new source languages; an explicit language list keeps its selected scope.
Older indexes retain their recorded languages until `codegraph init` records
that choice. A graph build for the old source is waited on for up to 30
seconds first; a refresh that cannot run keeps the original stale-source
rejection. Prebuilt servers still require explicit rebuilding.
Portable artifacts retain their selected snapshot and require explicit
rebinding to change it.

### `get_manifest`
Returns the manifest version; a nested `repo` object containing path, commit,
languages, source fingerprints, and file count; the `indexes` mapping;
`capabilities`; and compilation timestamps.

## Prompt & status

- **Prompt `codenib-guide`** — returns guidance on choosing between the search tools.
- **`server_status()`** — a non-tool helper (used by tests/debugging) that reports the
  repo, commit, languages, and which indexes (vector / bm25 / symbol_graph / zoekt) are
  loaded.

## Architecture

- **`ServerContext`** (`context.py`): loads the manifest and hydrates available indexes.
- **Phase 1 (indexing)**: `IndexCompiler` builds indexes and writes the manifest.
- **Phase 2 (query)**: this server loads the manifest and serves the search tools.
- **Tool implementations** live in `tools/*.py`; the `@mcp.tool` wrappers and CLI
  live in `server.py`.

## Development

```bash
# Unit tests (no MCP dependency required)
pytest test/mcp/test_mcp_server.py -v

# Integration tests (require built indexes)
pytest test/mcp -v -m integration
```
