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
  <h1>Make kernels faster. Prove it.</h1>
  <p>
    CodeNib is a Mac app for systems code with Claude Code or Codex.<br>
    The agent tries ideas; CodeNib runs every version itself, shows where the time goes,<br>
    and counts a gain only when it holds. You keep the version you want.
  </p>
  <p>
    <a href="https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22"><strong>Download for Mac</strong></a>
    &nbsp;&middot;&nbsp;
    <a href="https://codenib.ai">Website</a>
    &nbsp;&middot;&nbsp;
    <a href="https://demo.codenib.ai">Browse a Wiki</a>
    &nbsp;&middot;&nbsp;
    <a href="https://docs.codenib.ai/">Docs</a>
    &nbsp;&middot;&nbsp;
    <a href="https://discord.com/invite/AtrukE7Jpx">Discord</a>
  </p>
  <p>
    <a href="https://github.com/sysevol-ai/CodeNib/actions/workflows/ci-full.yml"><img src="https://github.com/sysevol-ai/CodeNib/actions/workflows/ci-full.yml/badge.svg" alt="CI"></a>
    <a href="https://pypi.org/project/codenib/"><img src="https://img.shields.io/pypi/v/codenib.svg?cacheSeconds=300" alt="PyPI version"></a>
    <a href="https://arxiv.org/abs/2607.25431"><img src="https://img.shields.io/badge/arXiv-2607.25431-b31b1b.svg" alt="arXiv paper"></a>
    <a href="https://huggingface.co/papers/2607.25431"><img src="https://img.shields.io/badge/Hugging_Face-%231_Paper_of_the_Day-FFD21E.svg?logo=huggingface&amp;logoColor=black" alt="Hugging Face: #1 Paper of the Day"></a>
    <a href="https://github.com/sysevol-ai/CodeNib/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="Apache 2.0 license"></a>
  </p>
</div>

<p align="center">
  <a href="https://codenib.ai/system-ade/">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/system-ade.png">
      <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/system-ade.webp" alt="CodeNib's System ADE on an NVIDIA H100 PCIe, answering three questions in turn. Does padded.cu beat tiled.cu? Yes, at all 17 sizes, 2.96 times faster at 1536 squared. Does Persistent beat Fused? No, it never wins in Graph mode. Does swizzled.cu beat padded.cu? No, it never wins. A dot per size shows the speedup; open dots are too close to call." width="830">
    </picture>
  </a>
</p>
<p align="center"><sub>
  The System ADE from the app, on the recorded runs of the
  <a href="https://github.com/sysevol-ai/CodeNib/tree/main/desktop/examples/transpose">transpose example</a> on an NVIDIA H100
  PCIe. <a href="https://codenib.ai/system-ade/">Open it</a> to pick a version,
  a size or a counter.
</sub></p>

## Make a kernel faster

In a project with C, C++, CUDA or Metal code, ask for a function to be made
faster. The conversation ends in a sheet that fills as the agent works, and
CodeNib, not the agent, does the measuring.

- **Why it is slow.** Before anything changes, CodeNib runs the kernel and
  shows how much of its time waits for memory, the lines that take it, and the
  least it could take: moving its data once, with nothing computed.
- **Every version on one scale.** The agent tries one idea at a time. A version
  whose answer is off is marked wrong and not timed. A saving in green was a
  real step past the best version so far; one in grey was not.
- **A fair race.** The old and the new code take turns on data neither has
  seen, and a gain counts only when it shows in nearly every turn. What counts
  as the right answer is fixed before the first version.
- **You keep the version.** **Keep** makes a version the change, after one more
  measurement, even while the agent still works. **Go back** returns to the
  code before.
- **What else it touches.** A function in a shared header can be built into
  several kernels. A finished change lists them, and the lines that read the
  same far memory more than once, so you know what to measure before you merge.

| Kernel | Needs |
| --- | --- |
| C, C++ | A compiler |
| CUDA | `nvcc` and an NVIDIA GPU, an idle one chosen; from a Mac, on a machine you reach over SSH |
| Metal | This Mac; macOS 26 or later for the time spent waiting for memory |

### Compare versions across sizes

**System ADE · Data path**, from ⌘K, puts two versions of a kernel, or two
schedules of a pipeline, side by side over a sweep of sizes: a verdict, the
speedup at each size, the part of the chip that held the kernel back, and the
code that changed. A size counts only when every run of one version beats every
run of the other and their medians are more than 3% apart. The
[H100 example](https://github.com/sysevol-ai/CodeNib/tree/main/desktop/examples/transpose) opens without a GPU.
[Find the kernels a change is built into](https://github.com/sysevol-ai/CodeNib/blob/main/docs/guides/kernels.md)

## Every task in its own worktree

Any task works this way, kernels or not. Give it to the agent you already use:
CodeNib runs it on a branch of its own, lets you answer the agent when it asks,
and keeps the change apart from your checkout until you have reviewed it.

<p align="center">
  <a href="https://codenib.ai">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/app-replay.png">
      <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/app-replay.webp" alt="The CodeNib window replaying three recorded runs. The sidebar lists the tasks of one project, shop, and the two subagents of one of them. First, Claude Code works on giving 10% off a line of 10 or more items and shows its change to pricing.py. Next, it asks before it edits README.md, and the edit is allowed. Last, the change waits for review: three files, each part with Discard and Apply." width="830">
    </picture>
  </a>
</p>
<p align="center"><sub>
  Three recorded runs, replayed in the app window on
  <a href="https://codenib.ai">codenib.ai</a>: a task at work, an edit the agent
  asks to make, and a change waiting for review.
</sub></p>

- **One task, one worktree.** Each task is a conversation with Claude Code or
  Codex in a git worktree of its own, so several run at once and your checkout
  stays as it was.
- **Nothing lands without you.** Allow or refuse an edit when the agent asks.
  Review the change part by part, then merge it or open a pull request.
- **Every line keeps its reason.** In a file, press <kbd>⌘Y</kbd> on a line to
  see the request it was written for, where it is used, and the docs that
  describe it. A file's *History* lists the sessions and commits behind it.
- **Your agents, your machines.** Hand a resting thread to the other agent and
  it goes on in the same files. Run a task on your Mac or on a host over SSH,
  where it keeps working while your Mac sleeps.

The app needs an Apple silicon Mac with macOS 12 or later, and Claude Code or
Codex installed and signed in; everything else it needs comes with it. The
app is in beta. To install it, or update it later:

```bash
curl -fsSL https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/desktop/scripts/install.sh | bash
```

Or download the disk image from the newest
[CodeNib for macOS release](https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22).
[The app's guide](https://github.com/sysevol-ai/CodeNib/blob/main/desktop/README.md)
covers projects, hosts, tasks, kernels and the review.

## A Wiki for any repository

CodeNib reads a repository, groups its code into areas, and writes a Wiki page
for each one, with the file and lines behind every sentence. The map and the
call paths come from the code index, so every arrow can be checked against the
source. In the app, the Wiki opens beside the conversation.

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

- **Start from the map.** Each point is a symbol in the code index, gathered
  into the area it belongs to. Click an area to read its page.
- **Follow one path through the code.** The Overview opens on the main path
  through the repository, one sentence per recorded call. No model chooses the
  arrows.
- **Check each claim.** Sentences end with the file and line range they come
  from. *Ask this repository* answers a follow-up with source citations, using
  the model you configure.

<details>
<summary>The main path of gin, as its Wiki writes it</summary>
<p align="center">
  <a href="https://demo.codenib.ai/gin-gonic__gin">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/wiki-callpath-gin.png" alt="The main path of gin-gonic/gin as its Wiki writes it: six steps from GET() through RouterGroup.GET(), RouterGroup.handle(), Engine.addRoute() and node.addRoute() to node.insertChild(). Each step says what the function does, names its file and line, and takes the colour of the area it is in." width="830">
  </a>
</p>
</details>

| To | Do this |
| --- | --- |
| Read one now | Open a [ready Wiki](https://demo.codenib.ai/browse) for requests, scikit-learn, sympy, fmt, redis, caddy, gin, hugo and more. No account or API key. |
| Map a public GitHub repository | Paste its URL on [demo.codenib.ai](https://demo.codenib.ai). A new Wiki uses your OpenRouter account, with a $0.25–$5 spending limit you set before it starts. |
| Map your own checkout | Run it locally, as below, or open the project in the app. |
| Share it | Publish the Wiki, with its source citations, to GitHub Pages with the [CodeNib Wiki action](https://github.com/marketplace/actions/codenib-wiki). [Pages guide](https://docs.codenib.ai/github_pages/) |

```bash
python -m pip install "codenib[graph]"
codenib wiki /path/to/your/repo --preset graph
```

This builds a search index and a symbol graph, then opens the Wiki at
`http://localhost:3000`. Pages are written from the index without a model; add
`--generate --model <provider/model>` for model-written pages.
[Local Wiki guide](https://docs.codenib.ai/quickstart/)

<a id="quickstart"></a>
<a id="use-it-with-your-coding-agent"></a>

## Tools for your coding agent

The same index also works inside the terminal your agent runs in. These tools
run on your machine and call no model; your agent uses its own.

### What a change can break

When your agent is about to finish, CodeNib tells it which tests reach the
code it changed, the calls that connect them, and the command that runs them.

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

Over MCP, your agent can find a definition, follow its callers, and read the
source in your own checkout.

```bash
python -m pip install "codenib[graph,mcp]"
codenib codegraph init /path/to/your/repo
```

Then ask it: **“Use CodeNib's `dependency_subgraph` to list everything that
reaches this function, with files and lines.”** It accepts uncommitted edits
and leaves the checkout as it is.
[A recorded session](https://docs.codenib.ai/codegraph/#recorded-agent-session)

In Claude Code, Codex, Grok Build and DeepSeek Harness you can install the
plugin instead. It connects every Git checkout you open and adds
`/codenib:explain`, `/codenib:impact`, `/codenib:thread`, `/codenib:setup` and
`/codenib:wiki`:

```bash
claude plugin marketplace add sysevol-ai/CodeNib
claude plugin install codenib@codenib

codex plugin marketplace add sysevol-ai/CodeNib --sparse .claude-plugin --sparse plugins/codenib
codex plugin add codenib@codenib

grok plugin install "sysevol-ai/CodeNib#plugins/codenib"
dsh plugin --profile web add "git+https://github.com/sysevol-ai/CodeNib.git#main&path:/plugins/dsh"
```

[Setup and troubleshooting](https://docs.codenib.ai/codegraph/)
· [All MCP tools](https://docs.codenib.ai/mcp/)

<a id="hand-your-agent-the-whole-thread"></a>

### Hand your agent the whole thread

`codenib threads` reads a GitHub issue or pull request once and writes one
document for your agent: the ask, the review comments, the failing checks, the
linked threads, and the code they point at. It is a preview.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/thread-tokens-dark.svg">
    <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/thread-tokens-light.svg" width="830" alt="Change in input tokens when the agent is handed the thread context, against reading the thread itself with gh. Codex on 76 pull requests: 21% fewer, with a 95% interval of 27% to 14% fewer. Codex on 47 issues: 25% fewer, 31% to 19%. Claude Code on 76 pull requests: 45% fewer, 57% to 30%.">
  </picture>
</p>

Each dot is the change in input tokens over all the tasks when the agent is
handed the prepared document instead of reading the thread itself with `gh`,
and each line is its 95% interval. The agents found the files to change about
as often either way.

```bash
cd /path/to/your/repo
codenib threads context 812     # write THREAD_CONTEXT.md before the agent starts
codenib threads open 812        # or start a ticket that remembers what it read
codenib threads inbox 812       # later: only what is new
```

[Thread context guide](https://docs.codenib.ai/threads/)
· [How it decides what to include](https://codenib.ai/blogs/thread-context-for-coding-agents/)

<details>
<summary>How it compares with other code tools for agents</summary>

What an agent can ask each tool, checked against upstream docs on 2026-09-28.
This compares capabilities, not benchmark scores.

| Tool | Ask in plain language | Relationships beyond one hop | Relationships resolved by | Runs |
| --- | --- | --- | --- | --- |
| grep / read | No; literal or regex | No | Text match | Local |
| **CodeNib CodeGraph** | Yes; ranked source anchors (`explore_context`) | Incoming/outgoing static references; one `dependency_subgraph` call, depth ≤ 8 | SCIP/LSP indexers (compiler-resolved) | Local |
| [Serena](https://github.com/oraios/serena) | No; symbol name or regex | One level per call (`find_referencing_symbols`) | Live language server or IDE | Local |
| [CodeGraph (colbymchenry)](https://github.com/colbymchenry/codegraph) | Yes; FTS5 full-text (`codegraph_explore`) | Yes; call paths in `codegraph_explore` | Tree-sitter AST extraction | Local; telemetry opt-out |
| [DeepWiki public MCP](https://docs.devin.ai/work-with-devin/deepwiki-mcp) | Yes; generated answers (`ask_question`) | No structured graph tools | Generated Wiki | Hosted |

CodeNib's indexed references can include calls, fields, type uses and function
values; external and dynamic relationships may be missing. For a known string
or file, your agent's own search remains useful.
[Detailed comparison, sources and boundaries](https://docs.codenib.ai/comparison/)

</details>

<details>
<summary>Languages: 14 registered, 12 with a code graph</summary>

| Support | Languages |
| --- | --- |
| Code graph with an incremental backend (LSP or clangd) | Python, Go, Rust, C/C++, JavaScript, TypeScript |
| Code graph | C#, Java, Ruby, PHP, Kotlin, Scala |
| Search only, no definitions or callers | Swift, Lua |

`codenib toolchain status` shows the tools on your machine. In the product,
views are currently reused or rebuilt; file-level delta repair is not
enabled. The [language matrix](https://docs.codenib.ai/language_capabilities/)
lists each backend and its prerequisites.

</details>

## Research

The index behind CodeNib is described in our paper,
[CodeNib: An Incremental Multi-View Code Index for Efficient Coding Agents](https://arxiv.org/abs/2607.25431).
It ranks files by words, embeddings and commit history, and fuses the three
rankings into one list. Where all three agree on a file, one model call over
the list replaces the agent's own search for files to change; elsewhere the
list is a hint. One rule keeps every view current: recompute each row that read
a changed input, with the builder that made it.

- **Cheaper, faster file search at the same recall.** With Claude Haiku 5.5,
  the agent pi finds the files to change at 40% lower model cost and in 29%
  less time on 633 issues from new repositories, and at 27% lower cost on 412
  SWE-bench Pro tasks, with recall within one point of its own search.
- **Incremental updates equal a rebuild.** Updated by that rule, the three
  rankings equal a full rebuild on 81 version pairs from 81 repositories, and
  the Python symbol graph does on 70 updates in six repositories.

Other results:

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

[Benchmarks](https://docs.codenib.ai/evaluation/)
· [Context methods](https://docs.codenib.ai/concepts/methods/)
· [Agent integrations](https://docs.codenib.ai/agent_integrations/)
· [SWE-Explore validation](https://docs.codenib.ai/evaluation/swe_explore/)

## Citation

If you use CodeNib in your research, please cite our
[arXiv paper](https://arxiv.org/abs/2607.25431):

```bibtex
@misc{yu2026codenibincrementalmultiviewcode,
      title={CodeNib: An Incremental Multi-View Code Index for Efficient Coding Agents},
      author={Zhongming Yu and Hengjia Yu and Boqin Yuan and Shuting Zhao and Yizhao Chen and Aryan Dokania and Mihir Jagtap and Jiayu Chang and Yitong Ma and Yash Jayswal and Wentao Ni and Hejia Zhang and Zhaoling Chen and Gangda Deng and Jishen Zhao},
      year={2026},
      eprint={2607.25431},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2607.25431},
}
```

## Documentation and community

[Documentation](https://docs.codenib.ai/)
· [Architecture](https://docs.codenib.ai/concepts/architecture/)
· [Contributing](https://github.com/sysevol-ai/CodeNib/blob/main/CONTRIBUTING.md)
· [Changelog](https://github.com/sysevol-ai/CodeNib/blob/main/CHANGELOG.md)
· [Discord](https://discord.com/invite/AtrukE7Jpx)

CodeNib is in beta; public interfaces may change before a stable release.
It is licensed under [Apache 2.0](https://github.com/sysevol-ai/CodeNib/blob/main/LICENSE).
