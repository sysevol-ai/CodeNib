<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->
<!-- mcp-name: ai.codenib/codenib -->

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/codenib_logo_dark.svg">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/codenib_logo.svg" alt="CodeNib" width="440">
  </picture>
  <h1>Understand unfamiliar code with evidence.</h1>
  <p>
    Read a Wiki of how a repository works, follow its call paths on a map,
    and open the source behind every explanation.<br>
    Then let the same index tell your coding agent what its change can break.
  </p>
  <p>
    <a href="https://demo.codenib.ai"><strong>Browse a Wiki</strong></a>
    &nbsp;&middot;&nbsp;
    <a href="#use-it-with-your-coding-agent">Use with your agent</a>
    &nbsp;&middot;&nbsp;
    <a href="#hand-your-agent-the-whole-thread">Thread context</a>
    &nbsp;&middot;&nbsp;
    <a href="https://docs.codenib.ai/">Docs</a>
    &nbsp;&middot;&nbsp;
    <a href="https://docs.codenib.ai/language_capabilities/">Languages</a>
    &nbsp;&middot;&nbsp;
    <a href="https://github.com/sysevol-ai/CodeNib/releases">Releases</a>
  </p>
  <p>
    <a href="https://github.com/sysevol-ai/CodeNib/actions/workflows/ci-full.yml"><img src="https://github.com/sysevol-ai/CodeNib/actions/workflows/ci-full.yml/badge.svg" alt="CI"></a>
    <a href="https://pypi.org/project/codenib/"><img src="https://img.shields.io/pypi/v/codenib.svg?cacheSeconds=300" alt="PyPI version"></a>
    <a href="https://github.com/sysevol-ai/CodeNib/releases/latest"><img src="https://img.shields.io/github/v/release/sysevol-ai/CodeNib" alt="Latest GitHub Release"></a>
    <a href="https://arxiv.org/abs/2607.25431"><img src="https://img.shields.io/badge/arXiv-2607.25431-b31b1b.svg" alt="arXiv paper"></a>
    <a href="https://huggingface.co/papers/2607.25431"><img src="https://img.shields.io/badge/Hugging_Face-%231_Paper_of_the_Day-FFD21E.svg?logo=huggingface&amp;logoColor=black" alt="Hugging Face: #1 Paper of the Day"></a>
    <a href="https://github.com/sysevol-ai/CodeNib/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="Apache 2.0 license"></a>
  </p>
  <p>
    <a href="https://docs.codenib.ai/codegraph/#claude-code-plugin"><img src="https://img.shields.io/badge/Claude_Code-plugin-D97757?logo=claude&amp;logoColor=white" alt="Claude Code plugin"></a>
    <a href="https://docs.codenib.ai/codegraph/#codex-plugin"><img src="https://img.shields.io/badge/Codex-plugin-10A37F" alt="Codex plugin"></a>
    <a href="https://docs.codenib.ai/codegraph/#grok-build-plugin"><img src="https://img.shields.io/badge/Grok_Build-plugin-000000" alt="Grok Build plugin"></a>
    <a href="https://docs.codenib.ai/codegraph/#deepseek-harness-bundle"><img src="https://img.shields.io/badge/DeepSeek_Harness-plugin-4D6BFE?logo=deepseek&amp;logoColor=white" alt="DeepSeek Harness plugin"></a>
    <a href="https://github.com/marketplace/actions/codenib-wiki"><img src="https://img.shields.io/badge/GitHub_Marketplace-Wiki_action-2088FF?logo=githubactions&amp;logoColor=white" alt="CodeNib Wiki action on GitHub Marketplace"></a>
  </p>
</div>

<p align="center">
  <a href="https://demo.codenib.ai/psf__requests">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/wiki-map-requests.png">
      <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/wiki-map-requests.webp" alt="The map of psf/requests: 468 points, one per symbol in its code index, gathered into five areas such as Session Orchestration and Request Lifecycle. A line of light follows one path through them in six steps, from get() to HTTPAdapter.send(), naming the file and line of each." width="830">
    </picture>
  </a>
</p>
<p align="center"><sub>
  <a href="https://demo.codenib.ai/psf__requests">psf/requests</a>, drawn from
  its code index: one point per symbol, following the path from
  <code>get()</code> to <code>HTTPAdapter.send()</code>.
</sub></p>

New in **0.2.7**: a local Wiki is where you work with your coding agent. Select
words on a page to ask about them, request a change or leave a note; your own
Claude Code does the work, and its answers and diffs come back next to the
words you selected. `codenib guard` now covers Go, Rust, JavaScript and
TypeScript, and Wiki pages show the issues and pull requests on the code they
explain.
[Read the release notes](https://docs.codenib.ai/releases/0.2.7/).

## A Wiki you can follow down to the source

CodeNib indexes a repository, groups its code into areas, and writes a Wiki
page for each one. The map and the call paths come from the code index, so you
can check every arrow against the source.

- **Start from the map.** Each point is a symbol in the code index, gathered
  into the area it belongs to, and light runs along the references between
  areas. Click an area to read its page. *Graph* draws the pages as nodes
  instead; click a line there to read an example of the references behind it.
- **Follow one path through the code.** The Overview opens on the main path
  through the repository, one sentence per recorded call. The most important
  detail pages draw their longest recorded call path. No model chooses the
  arrows.
- **Check each claim.** Sentences end with the file and line range they come
  from, and each page lists its callers and calls in the code graph.
- **Ask a follow-up.** *Ask this repository* answers a question with source
  citations, using the model you configure.

<p align="center">
  <a href="https://demo.codenib.ai/gin-gonic__gin">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/wiki-callpath-gin.png" alt="The main path of gin-gonic/gin as its Wiki writes it: six steps from GET() through RouterGroup.GET(), RouterGroup.handle(), Engine.addRoute() and node.addRoute() to node.insertChild(). Each step says what the function does, names its file and line, and takes the colour of the area it is in." width="830">
  </a>
</p>
<p align="center"><sub>
  The <a href="https://demo.codenib.ai/gin-gonic__gin">gin Wiki</a> opens on one
  recorded path, from <code>GET()</code> to <code>node.insertChild()</code>.
</sub></p>

### Open a Wiki

| To | Do this |
| --- | --- |
| Read one now | Open a [ready Wiki](https://demo.codenib.ai/browse) for requests, scikit-learn, sympy, fmt, redis, caddy, gin, hugo and more. No account or API key. |
| Map a public GitHub repository | Paste its URL on [demo.codenib.ai](https://demo.codenib.ai), or replace `github.com` with `demo.codenib.ai` in the URL. A new Wiki uses your OpenRouter account, with a $0.25–$5 spending limit you set before it starts. |
| Map your own checkout | Run the Wiki locally, as below. |
| Work in a Mac app | Download [CodeNib for macOS](https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22) (beta, Apple silicon). Give work to your own Claude Code or Codex, each task in a git worktree of its own, on your Mac or over SSH, and review the changes before they reach your branch. [Guide](https://github.com/sysevol-ai/CodeNib/blob/main/desktop/README.md) |
| Share it | Publish the Wiki, with its source citations, to GitHub Pages: add the [CodeNib Wiki action](https://github.com/marketplace/actions/codenib-wiki) to a workflow. [Pages guide](https://docs.codenib.ai/github_pages/) |

To build a Wiki with the map on your machine:

```bash
python -m pip install "codenib[graph]"
codenib wiki /path/to/your/repo --preset graph
```

This builds a search index and a symbol graph, then opens the Wiki at
`http://localhost:3000`. Pages are written from the index without a model.
Add `--generate --model <provider/model>` for model-written pages.
[Local Wiki guide](https://docs.codenib.ai/quickstart/)

<a id="quickstart"></a>

## Use it with your coding agent

When your agent is about to finish, CodeNib tells it which tests reach the
code it changed, the calls that connect them, and the command that runs them.
It runs on your machine and calls no model.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/change-impact-dark.svg">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/change-impact-light.svg" width="830" alt="The tests that reach a change to should_strip_auth() in Requests: 10 of 338 test functions. Five call it directly, and one of those, test_should_strip_auth_https_upgrade, fails. The other five call it through resolve_redirects() and rebuild_auth(). Running the ten takes 0.7 seconds and finds the failure; the full suite takes 77 seconds.">
  </picture>
</p>

The example is an edit to Requests 2.32.5 that removes a special case from
`should_strip_auth()`. Ten tests reach it, and the one that fails among them is
the only failure in the full suite.

```bash
python -m pip install "codenib[graph]"
cd /path/to/your/repo
codenib guard install --agent claude    # or --agent codex
```

Requires Python 3.11+, Git, and Claude Code or Codex. The guard is a preview,
measured on Python: on 68 agent patches that broke other tests, it listed a
broken test for 42.
[How it works, and how well](https://docs.codenib.ai/guard/)

### Let your agent query the graph

Your agent can also ask the index itself, over MCP: find a definition, follow
its callers, and read the source in your own checkout.

```bash
python -m pip install "codenib[graph,mcp]"
codenib codegraph init /path/to/your/repo
```

Then ask your agent: **“Use CodeNib's `dependency_subgraph` to list everything
that reaches this function, with files and lines.”**
[A recorded session](https://docs.codenib.ai/codegraph/#recorded-agent-session)

This builds local search and a typed symbol graph, then connects installed
agent clients. It accepts uncommitted edits and preserves the checkout.
CodeNib needs no model, API key, or GPU of its own; your agent uses its own
model. Language toolchain and project prerequisites vary.

In Claude Code you can install the plugin instead. It connects every Git
checkout you open and adds `/codenib:explain`, `/codenib:impact`,
`/codenib:thread`, `/codenib:setup` and `/codenib:wiki`:

```bash
claude plugin marketplace add sysevol-ai/CodeNib
claude plugin install codenib@codenib
```

Codex and Grok Build install the same plugin, and DeepSeek Harness installs it
as a bundle:

```bash
codex plugin marketplace add sysevol-ai/CodeNib --sparse .claude-plugin --sparse plugins/codenib
codex plugin add codenib@codenib
grok plugin install "sysevol-ai/CodeNib#plugins/codenib"
dsh plugin --profile web add "git+https://github.com/sysevol-ai/CodeNib.git#main&path:/plugins/dsh"
```

[Codex setup](https://docs.codenib.ai/codegraph/#codex-plugin)
· [Grok Build setup](https://docs.codenib.ai/codegraph/#grok-build-plugin)
· [DeepSeek Harness setup](https://docs.codenib.ai/codegraph/#deepseek-harness-bundle)

[Setup and troubleshooting](https://docs.codenib.ai/codegraph/)
· [Source exclusions](https://docs.codenib.ai/codegraph/#select-the-repository-source-surface)
· [All MCP tools](https://docs.codenib.ai/mcp/)

## Hand your agent the whole thread

`codenib threads` reads a GitHub issue or pull request once and writes one
document for your agent: the ask, the review comments, the failing checks, the
linked threads, and the code they point at. It runs on your machine and calls
no model. It is a preview in 0.2.6.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/thread-tokens-dark.svg">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/thread-tokens-light.svg" width="830" alt="Change in input tokens when the agent is handed the thread context, against reading the thread itself with gh. Codex on 76 pull requests: 21% fewer, with a 95% interval of 27% to 14% fewer. Codex on 47 issues: 25% fewer, 31% to 19%. Claude Code on 76 pull requests: 45% fewer, 57% to 30%.">
  </picture>
</p>

Each dot is the change in input tokens over all the tasks when the agent is
handed the prepared context, against reading the thread itself with `gh`, and
each line is its 95% interval. An agent that reads a thread itself takes
several turns, and every turn sends the conversation so far again; the
prepared document is read once. The agents found the files to change about as
often either way: 0.75 against 0.74 and 0.85 against 0.82 with Codex, 0.80
against 0.83 with Claude Code.

```bash
cd /path/to/your/repo
codenib threads context 812     # write THREAD_CONTEXT.md before the agent starts
codenib threads open 812        # or start a ticket that remembers what it read
codenib threads inbox 812       # later: only what is new
codenib threads board           # all tickets, and other work on the same code
codenib threads agent run --watch pulls   # an agent that stays on the repo and drafts replies
codenib threads page 812        # the pull request as one HTML file to send to a person
```

When several agents work on one repository, each ticket is sent only the
records it has not read, and tickets whose work reaches the same function are
told about each other.

[Thread context guide](https://docs.codenib.ai/threads/)
· [How it decides what to include, with real output](https://codenib.ai/blogs/thread-context-for-coding-agents/)
· In Claude Code and Grok Build, the plugin adds it as `/codenib:thread`.

## How it compares

What an agent can ask each tool. Peer interfaces were checked against upstream
docs on 2026-09-28. This compares capabilities, not benchmark scores.

| Tool | Ask in plain language | Relationships beyond one hop | Relationships resolved by | Runs |
| --- | --- | --- | --- | --- |
| grep / read | No; literal or regex | No | Text match | Local |
| **CodeNib CodeGraph** | Yes; ranked source anchors (`explore_context`) | Incoming/outgoing static references; one `dependency_subgraph` call, depth ≤ 8 | SCIP/LSP indexers (compiler-resolved) | Local |
| [Serena](https://github.com/oraios/serena) | No; symbol name or regex | One level per call (`find_referencing_symbols`) | Live language server or IDE | Local |
| [CodeGraph (colbymchenry)](https://github.com/colbymchenry/codegraph) | Yes; FTS5 full-text (`codegraph_explore`) | Yes; call paths in `codegraph_explore` | Tree-sitter AST extraction | Local; telemetry opt-out |
| [DeepWiki public MCP](https://docs.devin.ai/work-with-devin/deepwiki-mcp) | Yes; generated answers (`ask_question`) | No structured graph tools | Generated Wiki | Hosted |

CodeNib's indexed references can include calls, fields, type uses and function
values. Inspect the source to establish which references invoke a function;
external and dynamic relationships may be missing. For a known string or file,
your agent's native search and reads remain useful. Include indexing and rebuild
costs when assessing graph navigation on your own tasks.

None of these repository tools needs its own model or API key; your agent
uses its own model. [Detailed comparison, sources and boundaries](https://docs.codenib.ai/comparison/).
CodeNib also includes an optional [grep → Jev route](https://docs.codenib.ai/guides/grep-jev/)
using OpenRouter for planning and reranking; selected code goes to remote
models. Authorization previews remain opt-in.

## Languages

CodeNib registers 14 languages, 12 of them with a code graph.

| Support | Languages |
| --- | --- |
| Code graph with an incremental backend (LSP or clangd) | Python, Go, Rust, C/C++, JavaScript, TypeScript |
| Code graph | C#, Java, Ruby, PHP, Kotlin, Scala |
| Search only, no definitions or callers | Swift, Lua |

These are registered capabilities, not the tools on your machine;
`codenib toolchain status` shows those. The product currently reuses or
rebuilds views; file-level delta repair is not enabled. The
[language matrix](https://docs.codenib.ai/language_capabilities/) lists each
backend and its prerequisites.

## Results and reproductions

- **#1 in line recall and Pass@1 on ContextBench's Agent systems leaderboard**:
  77.90% line recall and 388 of 500 tasks resolved (77.60% Pass@1), as of
  October 23, 2026 (UTC). This is our research agent, not the Wiki or the code
  graph: two Claude Haiku 5.5 workers search with glob, grep and reads, then
  Claude Opus 5.5 repairs.
  [How it works](https://codenib.ai/blogs/contextbench-500-tasks/)
  · [Scope and evidence](https://codenib.ai/blogs/contextbench-500-tasks/#scope)
- **71.4% code-block Recall@5 on 100 real issues** with model-planned
  grep → Jev, 12.8 percentage points above the same grep candidates without
  reranking. This is an experimental retrieval route, separate from the
  model-free CodeGraph.
  [Method and limitations](https://docs.codenib.ai/evaluation/grep_jev/)

| Start here | What you can inspect |
| --- | --- |
| [Context methods and support matrix](https://docs.codenib.ai/concepts/methods/) | Every retrieval pipeline, LLM workflow and agent route, sorted by the views it reads and who controls the search |
| [Benchmarks](https://docs.codenib.ai/evaluation/) | Localization, agent-context and resolution layers, evidence levels, and the method × benchmark matrix over CodeNib Base/Synthesis, SWE-bench Lite, Loc-Bench, SWE-Explore, Agent Retrieval Bench and ContextBench |
| [Agent integration matrix](https://docs.codenib.ai/agent_integrations/) | Revision-pinned LocAgent, Agentless, CoSIL, OrcaLoca and RepoNavigator contracts; compatibility does not imply reproduced paper scores |
| [SWE-Explore validation](https://docs.codenib.ai/evaluation/swe_explore/) | 1,020/1,020 real-output metric cells match the pinned official evaluator on a fixed 20-case run |
| [DGX Spark deployment](https://docs.codenib.ai/guides/reference-deployments/dgx-spark/) | Local Wiki, CodeGraph and model serving on GB10; a deployment guide, not a token-saving benchmark |

## Documentation and community

[Documentation](https://docs.codenib.ai/)
· [Architecture](https://docs.codenib.ai/concepts/architecture/)
· [Contributing](https://github.com/sysevol-ai/CodeNib/blob/main/CONTRIBUTING.md)
· [CI and testing](https://docs.codenib.ai/ci_cd/)
· [Changelog](https://github.com/sysevol-ai/CodeNib/blob/main/CHANGELOG.md)
· [Discord](https://discord.com/invite/AtrukE7Jpx)

CodeNib is in beta; public interfaces may change before a stable release.
Historical research artifacts retain their published dataset identifiers.

## Citation

If you use CodeNib in your research, please cite our
[arXiv paper](https://arxiv.org/abs/2607.25431):

```bibtex
@misc{yu2026codenibmultiviewdataserving,
      title={CodeNib: A Multi-View Data System for Serving Repository Context to Coding Agents},
      author={Zhongming Yu and Hengjia Yu and Boqin Yuan and Shuting Zhao and Yizhao Chen and Aryan Dokania and Mihir Jagtap and Jiayu Chang and Yitong Ma and Yash Jayswal and Wentao Ni and Hejia Zhang and Zhaoling Chen and Gangda Deng and Jishen Zhao},
      year={2026},
      eprint={2607.25431},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2607.25431},
}
```

CodeNib is licensed under [Apache 2.0](https://github.com/sysevol-ai/CodeNib/blob/main/LICENSE).
