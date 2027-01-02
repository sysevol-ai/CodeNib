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
    A Mac app for systems code with Claude Code or Codex.<br>
    The agent tries ideas; CodeNib runs every version itself<br>
    and counts a gain only when it holds.
  </p>
  <p>
    <a href="https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22"><strong>Download for Mac</strong></a>
    &nbsp;&middot;&nbsp;
    <a href="https://codenib.ai">Website</a>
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
      <img src="https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/assets/readme/system-ade.webp" alt="Recorded runs on an NVIDIA H100 PCIe answer three questions in turn. Does padded.cu beat tiled.cu? Yes, at all 17 sizes, 2.96 times faster at 1536 squared. Does Persistent beat Fused? No, it never wins in Graph mode. Does swizzled.cu beat padded.cu? No, it never wins. A dot per size shows the speedup and a bar how far its runs reach; a dash is even, within 3%, and an open dot unclear." width="830">
    </picture>
  </a>
</p>
<p align="center"><sub>
  The recorded runs of the
  <a href="https://github.com/sysevol-ai/CodeNib/tree/main/desktop/examples/transpose">transpose example</a> on an NVIDIA H100
  PCIe, drawn on codenib.ai. <a href="https://codenib.ai/system-ade/">Open the page</a> to pick a version,
  a size or a counter. In the app, a kernel's readings are in the thread that
  measured them.
</sub></p>

## Make a kernel faster

Ask the agent to make a C, C++, CUDA or Metal function faster. CodeNib, not
the agent, builds and times every version.

- **Why it is slow.** Before anything changes, CodeNib shows how much of the
  kernel's time waits for memory, and the lines that take it.
- **Counted only when it holds.** The code before and each new version take
  turns on data neither has seen. A gain counts when it is 3% or more and shows
  in nearly every turn; a faster version is then timed at other sizes, and
  says where it is slower.
- **You keep the version.** **Keep** makes a version the change; **Go back**
  returns to the code before.

| Kernel | Needs |
| --- | --- |
| C, C++ | A compiler |
| CUDA | `nvcc` and an NVIDIA GPU; from a Mac, on a machine you reach over SSH |
| Metal | This Mac; macOS 26 or later for the time spent waiting for memory |

## Install

An Apple silicon Mac with macOS 12 or later, and Claude Code or Codex signed
in. The app is in beta.

```bash
curl -fsSL https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/desktop/scripts/install.sh | bash
```

Or download the newest
[CodeNib for macOS release](https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22).
[The app's guide](https://github.com/sysevol-ai/CodeNib/blob/main/desktop/README.md)
covers projects, hosts, tasks, kernels and the review.

<a id="quickstart"></a>
<a id="use-it-with-your-coding-agent"></a>
<a id="hand-your-agent-the-whole-thread"></a>

## Also in CodeNib

- **A worktree per task.** Each task runs on a branch of its own; you allow
  each edit and review the change before it reaches your checkout.
- **A Wiki for any repository**, with the file and lines behind every
  sentence. [Browse ready Wikis](https://demo.codenib.ai/browse).
- **Tools for your coding agent**: the tests a change can break, a code graph
  over MCP, and a GitHub thread written up once.
  [Guides](https://docs.codenib.ai/)

```bash
python -m pip install "codenib[graph,mcp]"
```

## Research

The index behind CodeNib is described in
[CodeNib: An Incremental Multi-View Code Index for Efficient Coding Agents](https://arxiv.org/abs/2607.25431).
With Claude Haiku 5.5, the agent pi finds the files to change at 40% lower
model cost and in 29% less time on 633 issues from new repositories, and at
27% lower cost on 412 SWE-bench Pro tasks, with recall within one point of its
own search. Updated incrementally, its three rankings equal a full rebuild on
81 version pairs from 81 repositories.
[Benchmarks](https://docs.codenib.ai/evaluation/)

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

## Community

[Documentation](https://docs.codenib.ai/)
· [Contributing](https://github.com/sysevol-ai/CodeNib/blob/main/CONTRIBUTING.md)
· [Changelog](https://github.com/sysevol-ai/CodeNib/blob/main/CHANGELOG.md)
· [Discord](https://discord.com/invite/AtrukE7Jpx)

CodeNib is in beta and licensed under
[Apache 2.0](https://github.com/sysevol-ai/CodeNib/blob/main/LICENSE).
