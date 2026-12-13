<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# SCIP And Graph Indexing

CodeNib builds a common `CodeGraph` from language-specific indexing backends.
Most supported graph languages use [SCIP](https://github.com/sourcegraph/scip);
C and C++ use clangd indexes. Backend selection comes from CodeNib's central
language registry, so callers should select a language rather than invoke an
indexer implementation directly.

The [Language Capabilities](language_capabilities.md) page is generated from
that registry and is the source of truth for the currently enabled backends.
An enabled backend still requires its external executable to be installed on
the machine running CodeNib.

## Build A Graph Index

Install the graph dependencies, check the target repository, and then select
the graph preset:

```bash
python -m pip install "codenib[graph]==0.2.6"
codenib toolchain install /path/to/repository --scope graph
codenib doctor /path/to/repository --require graph
codenib index /path/to/repository --preset graph
```

`codenib toolchain` detects the repository languages, installs pinned
package-managed providers under `~/.codenib/toolchains`, and reports system or
project-local prerequisites it cannot safely install. `codenib doctor` then
checks the complete build route. Use `--language` when detection is ambiguous:

```bash
codenib doctor /path/to/repository \
  --language python --language typescript --require graph

codenib index /path/to/repository \
  --language python --language typescript --preset graph
```

The CLI stores manifests and reusable indexes below
`$CODENIB_HOME/repositories` (by default `~/.codenib/repositories`), not in the
target checkout. Some language indexers still need to resolve project
dependencies and may create normal toolchain files such as `node_modules` or a
project-local bundle. JavaScript/TypeScript installs never create or rewrite a
lockfile, and a project without a `tsconfig.json` or `jsconfig.json` is indexed
through a config kept with the index. rust-analyzer's cargo resolves into a
`Cargo.lock` in CodeNib's repository state, copied from the project's own when it
has one, so a library without a committed lockfile does not gain one. One exception remains: in a workspace
without a root config, scip-typescript writes a `tsconfig.json` into each
member package that has none. If a JavaScript/TypeScript dependency install fails,
CodeNib records the failure in the repository's state directory under
`$CODENIB_HOME/repositories` and skips the install for 24 hours while
`package.json`, the lockfile, the install command and the Node and
package-manager versions stay the same. Set `CODENIB_RETRY_FAILED_INSTALL=1` to
retry sooner.

## Language Provider Map

Cold-start graph construction and live LSP navigation are separate provider
surfaces. A static graph can serve LSP-shaped definition and reference requests
without launching the live server after construction.

| Language | Graph construction | Optional live LSP |
|---|---|---|
| Python | `pyrefly`, with `scip-python` fallback | `basedpyright-langserver` |
| JavaScript / TypeScript | `scip-typescript` | `typescript-language-server` |
| Go | `scip-go` | `gopls` |
| Rust | `rust-analyzer scip` | `rust-analyzer` |
| C / C++ | clangd index | `clangd` |
| Java | `scip-java` | Eclipse JDT LS |
| Kotlin | `scip-java` | Kotlin language server |
| Scala | `scip-java` | not registered |
| C# | `scip-dotnet` | `csharp-ls` |
| Ruby | `scip-ruby`, with Ruby LSP fallback | `ruby-lsp` |
| PHP | project-local `scip-php`, with Intelephense fallback | `intelephense` |

CodeNib builds Python graphs with [pyrefly](https://pyrefly.org), a type
checker that the `graph` extra installs at a pinned release. CodeNib converts
pyrefly's report into the same SCIP index that `scip-python` writes, so graphs
and queries look the same. On five open-source repositories a build took
about half as long. Without the pinned pyrefly, CodeNib falls back to
`scip-python`. That route also needs `basedpyright-langserver` to recover
definition identities, and `codenib toolchain install --scope graph` installs
both.

Set `CODENIB_PYTHON_GRAPH_PROVIDER=scip-python` to keep using `scip-python`, or
`CODENIB_PYTHON_GRAPH_PROVIDER=pyrefly` to fail rather than fall back. A graph
built by the other provider is rebuilt on the next index run.

CodeNib divides a large repository between several pyrefly processes, as many
as the machine's processors and memory allow. The graph is the same either way.
Set `CODENIB_PYREFLY_PROCESSES` to choose the number; `1` never divides.

??? note "Where pyrefly and scip-python graphs differ"
    On five open-source Python repositories, both providers found nearly the
    same definitions (96.6–99.8% overlap by file and line) and pyrefly kept
    94–99% of scip-python's reference sites. pyrefly 1.4 reports no reference
    where code assigns an attribute through an object other than `self`, and
    CodeNib derives keyword-argument references from pyrefly's call facts.

Source builds keep separate locations for same-named nested functions,
repeated class declarations and their members. A shared name can have several
static definition locations, including conditional definitions and property
accessors. These are possible source targets, not an execution trace. Source
syntax supplies definitions; reference locations come from compiler output.
The build consults the Python LSP when a compiler ID spans different scopes.
If the LSP finds no definition for a reference, the reference keeps every
static location of that ID, and the build report lists it under
`unanswered_definition_queries`. Saved queries use the resulting index. A
target outside those locations or a failed LSP query keeps the graph
unavailable; independently built BM25 search remains usable.

Go graphs include `_test.go` files. A repository with nested `go.mod` files is
indexed one module at a time; the modules are merged into one graph, with each
package named by its directory and references resolved across modules. A
repository needs a root `go.mod`; a workspace with only a root `go.work` is not
indexed.

The root module is indexed under the active `go.work` when that workspace uses
the root, and without it otherwise. A nested module the root run already
covered is not indexed again. Each remaining nested module keeps the workspace
if it is a member and runs on its own `go.mod` if not; one that fails to index
is skipped with a warning. Local `replace` directives, including those in
`go.work`, map their paths to the module directories they point at. A module
path declared in several directories keeps each copy under its own directory,
and references to it from other modules stay unresolved. Directories the `go`
command ignores (`vendor`, `testdata`, and names starting with `.` or `_`) are
not searched for modules.

Incremental patches query `gopls` in the edited file's own module, so patching
a nested-module file can drop references that cross module boundaries; a full
rebuild restores them.

The manager handles pinned npm, Go, Rustup, .NET tool, and RubyGem providers
when their host runtime is present. OS packages such as clangd, JDKs, and build
tools remain explicit. Preview the exact operations without writing anything:

```bash
codenib toolchain install . --scope all --dry-run
```

Rust graph construction uses the managed Rustup toolchain by default. For a
repository-specific upstream analyzer crash, an operator may temporarily set
`CODENIB_RUST_ANALYZER=/absolute/path/to/rust-analyzer`; both static SCIP
construction and live Rust LSP then use that exact executable. Keep the
override explicit and validate the resulting graph before publication rather
than silently changing the project-wide pin.

## Install Local Toolchains From Source

For a CodeNib source checkout, the Makefile retains broad maintainer and CI
bootstrap targets. End users should prefer `codenib toolchain`; source
developers can install every smoke-test provider below
`$CODENIB_SCIP_TOOLS_DIR`:

```bash
# Ubuntu system packages, Python development dependencies, and all toolchains
make bootstrap-ubuntu

# Same repository-managed tools without sudo/apt
make bootstrap

# Verify every managed command
make toolchain-doctor
```

`make bootstrap` prints the environment variables and `PATH` entry for the
managed tool directory. Use the narrower `make scip` target when only the
primary SCIP/clangd tool set is needed.

Neither Python provider modifies the checkout. pyrefly reads a private
configuration that lists the repository's Python files and applies the path
exclusions and the project's own Pyright scope. For the `scip-python` fallback,
CodeNib installs the official pinned `@sourcegraph/scip-python` package. When a
repository has no Pyright configuration of its own, CodeNib indexes a private
copy of its Python files with a `pyrightconfig.json` that applies the same
exclusions. No custom `scip-python` fork or repository submodule is required.

Language-specific project preparation is exposed through Makefile targets
where needed:

```bash
make ruby-project-bundle PROJECT_ROOT=/path/to/ruby/repo
make php-project-scip-tool PROJECT_ROOT=/path/to/php/repo
```

For C/C++, provide a `compile_commands.json` when possible. CMake can generate
one directly:

```bash
cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
```

For Make/Autotools projects, `bear -- make` can capture the compilation
database.

Without one, `codenib index` generates it without writing to your checkout.
CMake configures into CodeNib's state directory, never `<repo>/build`.
Make and Autotools builds run in a copy of the checkout kept in that state
directory, without `.git`, so the build cannot change your repository. Later
runs reuse the generated database. Two things differ from building in place:

- Symbols defined only in files the build generates, such as headers made by
  `configure`, are not part of the graph, because those files live in the copy.
- Uninitialized submodules are not fetched. Run `git submodule update --init`
  first if their code should be indexed.

## Python API

`LSIndexer` is the low-level API behind graph construction. Always pass the
language explicitly when using it outside the CLI:

```python
from codenib.ls_router import LSIndexer

indexer = LSIndexer(
    project_root="/path/to/repository",
    language="python",
    output_dir="/path/to/cache",
    exclude_patterns=["tests/*", "build/*"],
)

graph = indexer.run_pipeline(skip_level="graph")
if graph is None:
    raise RuntimeError("graph indexing failed")
```

The persisted graph is a binary CodeNib graph, conventionally named
`graph.pkl`; the filename extension does not change its format. A SCIP-backed
cache may also contain:

```text
index.scip       raw SCIP protobuf
index.decoded    decoded protobuf text
graph.pkl        serialized CodeGraph
lsp_index.pkl    occurrence index used by LSP-shaped queries
```

Cache reuse is controlled by `skip_level`:

| Value | Reuse when present | Work that still runs |
| --- | --- | --- |
| `None` | nothing | index, decode, and graph construction |
| `"raw"` | `index.scip` | decode and graph construction |
| `"decode"` | `index.decoded` | graph construction |
| `"graph"` | `graph.pkl` | load the persisted graph |

When a run decodes `index.scip` itself, the occurrence index and the Python,
Go, Rust and TypeScript graph decoders read the parsed index instead of
scanning `index.decoded` again, and build the same result. `index.decoded` is
still written, for the C++ decoder, fact queries and later `"decode"` reuse.

`clear_cache()` uses the same stage names as preservation boundaries:

```python
indexer.clear_cache("decode")  # keep raw + decoded; remove graph artifacts
indexer.clear_cache("raw")     # keep raw; remove decoded + graph artifacts
indexer.clear_cache("all")     # remove all pipeline artifacts
```

`clear_cache("graph")` keeps all stages and therefore removes nothing.

## Decode An Existing Index

Use `LSGraphDecoder` only when an index was generated separately:

```python
from codenib.ls_router import LSGraphDecoder

decoder = LSGraphDecoder(
    "index.decoded",
    project_root="/path/to/repository",
    language="rust",
)
graph = decoder.decode()
graph.build_range_indexes()
```

C/C++ consumes a clangd index directory rather than a decoded SCIP file:

```python
decoder = LSGraphDecoder(
    ".cache/clangd/index",
    project_root="/path/to/repository",
    language="cpp",
)
```

## Troubleshooting

Start with the repository-aware doctor:

```bash
codenib doctor /path/to/repository --require graph
```

If a Node-based SCIP indexer runs out of memory, raise its heap limit for that
process:

```bash
export NODE_OPTIONS="--max-old-space-size=16384"
```

For a clean comparison after changing tools or graph construction logic, pass
`--rebuild` to `codenib index` instead of reusing an older manifest.
