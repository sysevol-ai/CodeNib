<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Quickstart

This guide first connects a source-linked CodeGraph to Codex or Claude Code,
then covers the browser Wiki and advanced retrieval paths. The CodeGraph path
uses BM25 plus static symbol relationships and needs no model or API key.

## Install

- Python 3.11 or newer
- Git

Install the exact release with its graph and MCP dependencies from PyPI:

```bash
python -m pip install "codenib[graph,mcp]==0.2.6"
codenib --version
```

The version command must report `codenib 0.2.6`. Exact version pins keep the
environment reproducible.

## Connect A CodeGraph To Your Agent

From any directory, point the initializer at the repository:

```bash
codenib codegraph init /path/to/repository
```

CodeNib performs five bounded steps:

1. Detects supported source languages.
2. Installs only package-managed graph providers required by those languages;
   system and project prerequisites remain explicit.
3. Builds or updates reusable `bm25` and `symbol_graph` views below
   `~/.codenib/repositories`.
4. Detects installed Codex and Claude Code clients and registers a uniquely
   named stdio MCP server through each client's native CLI.
5. Writes a private CodeNib management receipt outside the checkout so repeat
   initialization is idempotent and uninstall can fail closed on drift.

The command does not create `.mcp.json`, `AGENTS.md`, `CLAUDE.md`, or index
files in the repository. Codex owns its user-level registration; Claude Code
owns a local-scope registration associated with that repository.

The repository must be a clean Git working tree. The initializer does not run
project package managers or build systems; it checks the worktree again after
indexing and registration. Existing language prerequisites such as
`node_modules`, a Ruby bundle, or `compile_commands.json` remain under project
owner control.

Preview every planned action without a download or write:

```bash
codenib codegraph init /path/to/repository --dry-run
```

For generated or vendored trees, pass exact root-relative exclusions. They are
recorded with the source identity and reused by later runs:

```bash
codenib codegraph init /path/to/repository --exclude-dir ios/Pods
```

Repeat the flag to replace the full custom set, or use
`--clear-exclude-dirs`. CodeNib deliberately does not infer this policy from
`.gitignore`; see [Select the repository source surface](codegraph.md#select-the-repository-source-surface).
Each value is an exact repository-relative subtree written with `/`, not a
glob. A non-empty custom set currently cannot be combined with the `zoekt`
view or `--preset full`; CodeNib fails closed instead of broadening it. Zoekt
also refuses a default-policy build when the fixed commit contains a tracked
path that the authenticated source policy excludes.

Verify the full path, including source freshness and native client
configuration:

```bash
codenib codegraph status /path/to/repository
codenib codegraph status /path/to/repository --json
```

For a first connection check, ask the agent to use `explore_context` on a
question from your repository. Follow relevant static references with
`dependency_subgraph`, then inspect the source before describing calls or
change impact. Known files and exact strings can still be read or searched
with the agent's native tools.
See [Agent-ready CodeGraph](codegraph.md) for exact tool examples and safe
uninstall behavior.

## Launch A Repository Wiki

Install the semantic extra when the browser Wiki should use local dense
retrieval in addition to BM25:

```bash
python -m pip install "codenib[semantic]==0.2.6"
```

```bash
codenib wiki /path/to/repository
```

CodeNib performs four steps:

1. Detects supported source languages.
2. Selects BM25+dense views when semantic dependencies are installed, or
   reports a no-model BM25 fallback, then builds or updates those views under
   `~/.codenib/repositories/<repo>-<id>/indexes`.
3. Registers the repository with a local FastAPI service.
4. Serves the packaged production frontend and opens
   [http://localhost:3000](http://localhost:3000).

The release wheel contains the compiled frontend, so this path does not need
Node.js, npm, or a source checkout. CodeNib-owned indexes and manifests stay
outside the target repository; set `CODENIB_HOME` to relocate that state. The
lexical and semantic views leave the checkout unchanged. Some language-aware
graph backends must invoke the repository's build or package manager and may
prepare project-local dependencies such as `node_modules`; run those profiles
from a clean checkout when that distinction matters. Press `Ctrl-C` once to
stop both services.

The repository's own documents appear as pages too, under **Repository
docs**: the README, the files under `docs/` in the order `mkdocs.yml` lists
them, guides at the root such as `ARCHITECTURE.md` and `CONTRIBUTING.md`, and
the READMEs of source packages, in Markdown, MDX or reStructuredText. Each
section links to the code it names, and references to files that are gone are
reported; see [Repository docs in the Wiki](web_demo.md#repository-docs-in-the-wiki).
Without a model the other pages are built from the code index:
lists of files and definitions. To have the pages written, add `--generate`. With Claude Code
installed and signed in, it writes them on your Claude Code plan and needs no
API key; the Overview comes first and the other pages follow in the background,
at roughly $0.10 to $0.20 a page:

```bash
codenib wiki . --generate
```

To write them with another model, add `--model` and `--api-key-env`.

The Wiki follows your working tree. When files change (an applied change, or
an edit in your editor) it updates its index within a few seconds, and the
pages whose code changed are written again the next time they are opened;
the others are kept.

Use different ports or keep the browser closed when needed:

```bash
codenib wiki . --port 3100 --api-port 8100 --no-open
```

## Ask Your Agent From The Wiki

A local Wiki is also where you work with your coding agent. Select words on a
page to ask about them, request a change, or leave a note. Questions and
change requests go to your own Claude Code, and its answers come back next to
the words you selected.

Open the Wiki from the address `codenib wiki` prints. It carries a session key
(`?session=…`) that annotating needs, so no other page in your browser can
start your agent.

1. Select words on a page, or lines of code in the source panel a citation
   opens, and pick **Ask**, **Change** or **Note** (or press 1, 2 or 3). Write
   what you want. Enter saves a draft; ⌘Enter saves it and sends it. Lines of
   code with an open annotation are marked in the source panel's gutter.
2. Open **Notes** in the header to see the page's annotations, and send the
   drafts you select to Claude Code as one task.
3. A question comes back as an answer under it, with its code references
   linked to the source. Reply to ask a follow-up.
4. A change request runs in a git worktree of its own, a folder you can open
   while it waits: `~/CodeNib/worktrees/<owner>/<repo>/<task>`. It starts from
   your files as they are, uncommitted edits and ignored files such as `.env`
   included, and your working tree stays as it was. Review the diff in Notes hunk by hunk: apply or
   discard each one (or press `a` or `x` on it), or the rest at once. Other
   pages that cite the changed lines get a short note about the change.
5. A note is a standing fact, such as "this path must stay lock-free". It is
   never sent on its own: every later task on the same page includes it, and
   the agent is told not to contradict it.
6. **Add to page** puts an answer into the page itself, under its question,
   at the end of the section it was asked about.
7. **Edit page** opens the page's Markdown. Your edit is saved as
   `.codenib/wiki/<page>.md`, and regenerating the Wiki never overwrites it;
   the page tells you when the generated text has changed since, and
   **Show the generated page** drops your edit. Editing a repository document,
   such as the README, saves the file itself.

### Finish a change

A change stays in its folder, on the branch `codenib/task-<id>`, until you
finish it. While the agent works, the task lists what it reads, edits and
runs, with the Wiki pages that cite each file. When it is done, the change
waits for you, and you can:

- **Apply** it into your working tree, hunk by hunk. Once every hunk is
  decided, the folder is removed.
- **Merge** it. Everything in the folder, your own edits included, is
  committed on the task's branch, which is merged into the branch your
  checkout is on. Edits you have not committed stay as they are; if one is
  in the way, or the merge conflicts, nothing is changed and you are told why. The folder and the
  merged branch are then removed.
- **Open a pull request.** The branch is pushed to `origin` and `gh pr
  create` opens the pull request; without `gh` you get GitHub's page for
  opening one. The folder stays, so later changes can update it.
- **Discard** it. The folder is removed, and the branch too unless you keep
  it.
- **Leave it.** The folder stays until you remove it, and the branch stays
  after that unless you remove it too.

Until then you can send the agent more messages about the change. It goes on
with the same session in the same folder, and the change comes back for
review. A question gets no folder: it is answered read-only from your
checkout.

The Wiki in the browser applies and discards hunks. The other ways to finish,
the follow-up messages and the list of what the agent did are there for the
CodeNib app and other clients of the Wiki's local API; see
[Local tasks over HTTP](web_demo.md#local-tasks-over-http). The hosted Wiki
keeps none of this: there a change is taken away as a patch.

Annotations follow what they sit on. When code moves, its annotations move
with it; when it is edited, they follow the closest match and say the code
changed; when it is deleted, they keep their last place and say the code is
gone. Words on a page that a refresh rewrote are shown on the closest
passage.

The agent gets file tools only: it reads and searches the code, and edits it
for a change. It has no shell or network tools. Claude Code (or Codex) must be
installed and signed in; CodeNib never asks for an API key. A change keeps the
agent's session so that follow-up messages can continue it; a question saves
no session.

Annotations and tasks are plain files in the repository. Commit them to share
them with your team, or add `.codenib/` to `.gitignore` to keep them local.

| Path | Holds |
| --- | --- |
| `.codenib/notes/<id>.md` | One annotation, comment on a change, or answer, in the same format as [change guard](guard.md) notes |
| `.codenib/tasks/<id>.json` | One task: its annotations, status, changed files, token use, and for a change its worktree folder, branch, base commit and agent session; for one of several versions, also its agent's last reply |
| `.codenib/wiki/<page>.md` | A page you edited, or one an answer was added to |

Prompts, the agent's output and the log of what it did stay outside the
repository, under `~/.codenib/repositories/`. A change's worktree is under
`~/CodeNib/worktrees/`; set `CODENIB_TASK_WORKTREES` to put worktrees
elsewhere. Set `CODENIB_TASK_MODEL` to pick the Claude model for tasks, and
`CODENIB_TASK_MAX_BUDGET_USD` to cap what one task may spend.

## Reuse An Existing Index

The default command compares the repository with its existing manifest and
updates changed views. To reuse an already-built manifest without performing
that index update:

```bash
codenib wiki /path/to/repository --no-index
```

`--no-index` requires an existing `repo_manifest.json`. It skips rebuilding or
updating views, but still validates that the current checkout matches the
manifest's recorded source identity and commit; CodeNib refuses to launch on a
mismatch.

Force a clean rebuild with:

```bash
codenib wiki /path/to/repository --rebuild
```

## Export A Static Wiki

An existing manifest can be frozen into a serverless directory for GitHub
Pages or another static host:

```bash
codenib index /path/to/repository
codenib export /path/to/repository --output /tmp/repository-wiki
```

For agent-readable Markdown from an existing generated Wiki, see
[OKF bundle export](github_pages.md#export-an-okf-bundle). This export format is
currently available from a source checkout ahead of the next release.

The export records the repository commit, source fingerprint, view
capabilities, source-location convention, generation mode, and content hashes
in `codenib-static.json`. It also embeds source slices used by page citations,
so reading a page does not require the local FastAPI process. CodeNib rejects
an export when the checkout no longer matches the manifest.

For a GitHub project Pages site, set its mount path to the repository name:

```bash
codenib export . \
  --output /tmp/my-project \
  --base-path /my-project
```

The output must be outside the target checkout. CodeNib can replace a prior
CodeNib export, but it refuses to delete an unrelated non-empty directory.

Static mode publishes only capabilities with a serverless implementation:
Wiki navigation, embedded citations, and precomputed page dependency views.
Interactive Ask, on-demand edge labels, and arbitrary dependency queries need
an authenticated CodeNib runtime and are not exposed by the export. No API key,
GitHub token, endpoint credential, or build-machine absolute path is serialized.

To build the index and both distribution surfaces in one command:

```bash
codenib publish . \
  --preset fast \
  --site-output /tmp/repository-wiki \
  --context-output /tmp/repository-context \
  --base-path /repository
```

The context directory is commit-addressed query-serving state with an
artifact-relative manifest and file hashes. It excludes mutable maintenance
caches. Portable publication currently supports `fast` and `semantic`; use the
local or MCP runtime for graph and Zoekt views. See
[Publish With GitHub Pages](github_pages.md) for the Action, local embedding
model, and BYO endpoint configurations.

## Select Repository Views

| Preset | Required package | Views |
|---|---|---|
| `fast` | `codenib` | BM25 |
| `semantic` | `codenib[semantic]` | BM25 and dense vectors |
| `graph` | `codenib[graph]` | BM25 and symbol graph |
| `full` | `codenib[full]` | BM25, dense vectors, symbol graph, and Zoekt |

Building the Zoekt view and serving it are separate boundaries. Since 0.2.2,
authenticated MCP `search_zoekt` serving requires Linux `/proc`; macOS and
Windows fail closed instead of handing the process a mutable shard path.

The recommended installation already selects `semantic` through the default
`auto` preset. Select it explicitly in automation when the artifact contract
must not depend on the installed environment:

```bash
codenib wiki /path/to/repository --preset semantic
```

The semantic preset downloads CodeRankEmbed on first use. CodeNib pins the
built-in model to an immutable revision and enables remote model code only for
that revision; caller-supplied models or revisions are not trusted implicitly.
Custom Hub code requires both an explicit `trust_remote_code=True` and a full
40-character commit SHA. Local model directories may opt in without a Hub
revision.
To keep embeddings out of the local process, use a BYO OpenAI-compatible
embedding service:

```bash
python -m pip install "codenib[semantic-remote]==0.2.6"
export EMBEDDING_API_KEY=...
codenib doctor --require semantic \
  --embedding-provider openai \
  --embedding-endpoint https://inference.example.com/v1 \
  --embedding-api-key-env EMBEDDING_API_KEY \
  --probe-embedding
codenib wiki . --preset semantic \
  --embedding-provider openai \
  --embedding-endpoint https://inference.example.com/v1 \
  --embedding-api-key-env EMBEDDING_API_KEY
```

The remote default is `text-embedding-3-small` with dimension 1536. Select
another model with `--embedding-model` and declare its vector width with
`--embedding-dimension`; omit `--embedding-api-key-env` only when the endpoint
is intentionally unauthenticated.
Provider, model, endpoint, dimension, and vector-shaping options become part of
the vector artifact identity. Credentials, retries, timeouts, and batching stay
process-local, and CodeNib refuses to reopen an artifact through a different
provider or endpoint.

## Credentials And Tokens

The default local CodeRankEmbed route, BM25 fallback, static export, and Wiki
shell need no credential. GitHub Pages also uses GitHub's short-lived workflow
token for deployment; users do not provide a personal token for the default
workflow.

Use environment variables for the capabilities that do need authentication:

| Capability | Credential | How CodeNib receives it |
|---|---|---|
| BYO OpenAI-compatible embeddings | Provider API key | Name the variable with `--embedding-api-key-env` |
| Generated Wiki pages and Ask | LiteLLM provider key | Use the provider's normal variable or `--api-key-env` |
| Download a GitHub Actions context artifact | Fine-grained token with **Actions: read** | Export it as `GH_TOKEN` |

For example:

```bash
# Remote embeddings. The key value never appears in the command line.
export CODENIB_EMBEDDING_API_KEY=...
codenib wiki . --preset semantic \
  --embedding-provider openai \
  --embedding-endpoint https://embeddings.example.com/v1 \
  --embedding-api-key-env CODENIB_EMBEDDING_API_KEY

# Agent-authored pages through an OpenAI-compatible chat endpoint.
export OPENAI_API_KEY=...
codenib wiki . --generate \
  --model openai/gpt-4o-mini \
  --api-key-env OPENAI_API_KEY

# Reuse the token already managed by GitHub CLI for artifact download.
export GH_TOKEN="$(gh auth token)"
```

For GitHub Actions, create `CODENIB_EMBEDDING_API_KEY` under **Settings >
Secrets and variables > Actions**, then map it to the reusable workflow's
`embedding_api_key` secret. CodeNib records provider identity and the name of
the credential variable, never its value. Secrets are excluded from manifests,
context artifacts, generated MCP configuration, and static Pages output.

## Language Toolchains

The `graph` extra supplies the Python graph and protobuf runtimes. SCIP,
clangd, and live LSP providers are language-specific executables, so CodeNib
plans them from the detected repository rather than installing every language:

```bash
python -m pip install "codenib[graph]==0.2.6"
codenib toolchain status /path/to/repository --scope graph
codenib toolchain install /path/to/repository --scope graph
codenib doctor /path/to/repository --require graph
```

Package-managed providers are pinned under `~/.codenib/toolchains` and are
automatically visible to CodeNib processes; no shell `PATH` export is needed.
The installer never invokes `sudo` and never silently edits the target
checkout. It reports system dependencies such as clangd or a JDK, and
project-local requirements such as `compile_commands.json` or `scip-php`, for
the user to satisfy explicitly.

Static graph construction and live incremental navigation are separate
surfaces. Install live language servers only when that path is needed:

```bash
codenib toolchain install /path/to/repository --scope lsp
codenib toolchain status /path/to/repository --scope all
```

The full preset also needs `zoekt-git-index` and `zoekt-webserver` on `PATH`.
`codenib doctor --require graph` checks language-specific graph providers, not
Zoekt. Follow [SCIP Indexing](scip_index.md), check the
[Language Capabilities](language_capabilities.md) matrix, and verify the Zoekt
commands separately:

```bash
command -v zoekt-git-index
command -v zoekt-webserver
```

Override individual views or language detection:

```bash
codenib index . --view bm25 --view vector
codenib index . --language python --language typescript
```

Both options may also use comma-separated values.

## Enable Agent-Authored Pages

Static Wiki pages are the default. To generate conceptual page narratives
through a LiteLLM-supported provider:

```bash
python -m pip install "codenib[agent,semantic]==0.2.6"
export OPENAI_API_KEY=...
codenib doctor --require agent \
  --model openai/gpt-4o-mini --api-key-env OPENAI_API_KEY --probe-model
codenib wiki . --generate --model openai/gpt-4o-mini
```

For an OpenAI-compatible local or hosted endpoint:

```bash
export LOCAL_LLM_KEY=...
codenib wiki . --generate \
  --model openai/local-model \
  --api-base http://127.0.0.1:8080/v1 \
  --api-key-env LOCAL_LLM_KEY
```

CodeNib passes BYO credentials only to the running client. They are never
written to `repo_manifest.json`, vector configuration, Wiki caches, or a static
Pages export.

Provider-native LiteLLM routes use their normal model prefix and credentials:

```bash
export ANTHROPIC_API_KEY=...
codenib wiki . --generate --model anthropic/claude-sonnet-4-5
```

Vertex AI additionally requires CodeNib's `vertex` extra:

```bash
python -m pip install "codenib[agent,semantic,vertex]==0.2.6"
gcloud auth application-default login
codenib wiki . --generate \
  --model vertex_ai/gemini-2.5-flash \
  --model-option vertex_project=my-project \
  --model-option vertex_location=us-central1
```

Choose the route that matches the server actually receiving the request:

| Backend | `--model` shape | Endpoint and authentication |
| --- | --- | --- |
| OpenAI | `openai/<model>` | `OPENAI_API_KEY` |
| Anthropic | `anthropic/<model>` | `ANTHROPIC_API_KEY` |
| OpenAI-compatible gateway or vLLM | `openai/<served-model>` | `--api-base .../v1`; add `--api-key-env` only when the gateway requires it |
| Ollama | `ollama/<model>` | `--api-base http://localhost:11434` |
| Azure OpenAI | `azure/<deployment>` | API base and key, plus `--model-option api_version=...` |
| Vertex AI | `vertex_ai/<model>` | `vertex_project`, `vertex_location`, and Google Application Default Credentials |

The provider prefix is required even when `--api-base` points to a custom
gateway. For example, use `openai/qwen3`, not bare `qwen3`, for an
OpenAI-compatible Qwen endpoint.

Repeat `--model-option KEY=VALUE` for provider-specific LiteLLM parameters.
Values are JSON-decoded and dotted keys create nested payloads. This flag is
available on `codenib wiki` and `codenib doctor`; configure the standalone
`codenib-web` service through YAML or `CODENIB_DEMO_*` environment variables.

```bash
codenib wiki . --generate \
  --model openai/qwen3 \
  --api-base http://127.0.0.1:8080/v1 \
  --model-option extra_body.chat_template_kwargs.enable_thinking=false
```

CodeNib manages `model`, credentials, token budgets, messages, and tools;
those fields cannot be overridden through `--model-option`. Keep secrets in
provider environment variables or `--api-key-env`, not option values. Run the
same model arguments through `codenib doctor --probe-model` before generating
pages. The static doctor validates provider routing, endpoint shape, explicit
options, and known environment requirements. The probe then sends three tiny
requests to verify plain completion, tool calling for Ask, and structured output
for generated Wiki pages.

Provider and model configuration is documented in
[Web UI](web_demo.md) and the
[LiteLLM provider documentation](https://docs.litellm.ai/docs/providers).
Search, source links, and deterministic pages remain available without this
extra. Ask is model-backed: if its configured provider cannot authenticate or
cannot be reached, the question request fails while the rest of the Wiki
continues to work.

## Serve The Index Over MCP

```bash
python -m pip install "codenib[mcp,semantic]==0.2.6"
codenib index /path/to/repository
codenib mcp /path/to/repository
```

`codenib mcp` accepts either a repository directory or the generated
`repo_manifest.json`. It uses stdio transport, so configure it as a local
process in an MCP-capable client. See [MCP Server](mcp.md) for an example.

## Troubleshooting

Run the capability report first:

```bash
codenib doctor
codenib doctor . --require semantic --require graph
```

Common fixes:

- Install the named extra when a command reports a missing optional module.
- Use `--rebuild` after intentionally changing index profiles or builders.
- Check that frontend port 3000 and API port 8000 are free, or select
  alternatives. Run a local OpenAI-compatible model on a separate port such as
  8080.
- Pass `--language` when a repository contains no detectable supported source
  extension.
