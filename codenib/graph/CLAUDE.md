# graph/ — rules

`CodeGraph` (`code_graph.py`) is an [igraph](https://igraph.org)-backed semantic
graph: directories/files/symbols as vertices, containment + reference as edges.
`roi_subgraph.py` extracts a region-of-interest subgraph; `traverse_graph.py`
and `dependency.py` walk it; `graph/incremental/` patches the graph in place
from LSP edits.

## Conventions

- **Node / edge types are centralized in [`codenib/types.py`](../types.py).**
  Vertices: `directory`, `file`, `symbol`, `class`, `function`, `method`,
  `field`. Edges: `contain`, `reference`, and, from some decoders, `import` and
  `type-use`; a dependency walk takes all three (`DEPENDENCY_EDGE_TYPES`). Use
  the `NODE_TYPE_*` / `EDGE_TYPE_*` constants and `is_symbol_node()` — never
  hard-code the string literals.
- **Persisted-graph schema is versioned.** `_SCHEMA_VERSION` in `code_graph.py`
  guards the pickle: `load_graph()` raises if an on-disk `schema_version`
  mismatches, so stale caches fail loudly instead of drifting. **Bump
  `_SCHEMA_VERSION` whenever you change vertex/edge attributes or the top-level
  pickle keys**, and expect cached `graph.pkl` files to be regenerated.
- **C++ decoder parity.** `core/` is a C++ backend (libigraph) mirroring
  `CodeGraph` / `SCIPGraphDecoder`. If you change graph construction or the
  serialized layout, keep the C++ decoder in sync — divergence is a silent
  correctness bug, not a build error.

## Static path checks

- Admit actual compiler completion, not permission flags that merely allow a
  partial build. Keep the source and artifact authentication gates intact.
- A line-only reference anchor cannot distinguish several same-named reads on
  that line. Preserve unresolved candidates rather than sharing one call's proof.
- Diff relevance covers every possible unguarded upstream caller, including
  name-matched callers outside the selected indexed witness.

## Incremental patching (`graph/incremental/`)

- One patcher per language (`patcher_python.py`, `patcher_go.py`,
  `patcher_cpp.py`, `patcher_rust.py`, `patcher_ts.py`), all on
  `patcher_base.py`, driven by `lsp_client.py` + `change_mgr.py`.
- A new language needs a `patcher_<lang>.py` that subclasses the base; don't
  fork the dispatch logic in `graph_patcher.py`.
- **A patch must state the facts of a fresh build.** The language server is a
  different analyser from the one that built the graph, so keep every built
  fact an edit did not touch and look up only edited lines. Move definitions
  and anchors with `change_mgr.get_line_edits` (exact offsets), never with a
  symbol's start-line delta or the hunk tuples of `get_changed_line_ranges`,
  whose one-line marker for a pure insertion reads as a replacement. Check a
  change with `FactProjectionVerifier` against a fresh build on real commits.
- **Python can be patched by its builder** (`builder_patch.py`): pyrefly
  checks the changed files alone and their references resolve through the
  symbol table the full build wrote (`pyrefly-symbols.json.gz`). Anything the
  converter needs to resolve a reference into another file must be in that
  table; a field missing from it shows up as edges missing from the patch.
  The compiler calls it by default (`CODENIB_GRAPH_INCREMENTAL=off` turns it
  off; `graph_incremental_mode()` reads the setting) for a pyrefly Python
  graph, and for the Python part of a merged multi-language graph when no
  change reaches another language's build (`_combined_graph_refusal`); a
  language whose build failed is built again first (`_still_failing`), as a
  fresh build would, and a success means a full rebuild. It
  takes the changed files from the source inventory (never from Git), and
  must publish the graph and its position index as one generation with full
  receipts. A merged graph has a position index too (since #1273), and its
  rebuilt part must use the project name the full build gave it
  (`<repo>-<language>`), or every symbol it records is a new one. The
  integration tests in `test/compiler/test_builder_patch_compile.py` compare a
  patched graph with a fresh build; they run only after merge, so run them
  (`-m integration`) before changing the patch. The default stands on measurements: before
  changing the patch, rerun `scripts/profiling/check_patch_exactness.py
  --patch builder` on a chain of real commits and check that both the graph
  and the position index come out equal (a commit the compiler rebuilds for,
  marked `compiler_rebuilds`, does not count). A converter change that alters
  what a full build records must bump `PYREFLY_CONFIG_REVISION`, so graphs
  built before it are rebuilt rather than patched into a mix of both.
