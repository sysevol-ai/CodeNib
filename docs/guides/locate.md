<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Locate the files of an issue

`codenib locate` ranks the source files that an issue is about and tells you
whether an agent still has to search for them. Run it before the agent starts.
It runs on your machine and calls no chat model.

```bash
codenib index /path/to/repository --preset semantic
codenib locate /path/to/repository --issue-file issue.md
```

The issue can also be an argument, `codenib locate REPO "text"`, or come from
standard input with `--issue-file -`.

!!! note "Preview"
    The rule was chosen on earlier issues with blocks of at most 100 lines.
    `codenib index` builds blocks of up to 300 lines, so its ranks, and with
    them the decision, can differ from the tested setup. The command finds
    files; it does not judge or write a fix.

## How it decides

Three views of the indexed commit rank the files, each on its own evidence:

| View | Evidence | Needs |
| --- | --- | --- |
| `lexical` | words that the issue shares with the code | the `bm25` view |
| `dense` | code with a similar meaning | the `vector` view |
| `history` | files changed by earlier commits with a similar message | Git history |

The lists are fused by rank, and the `dense` list counts twice. If the first file
of the fused list is among the first three files of every view, the views agree.

- **The views agree.** The list can replace the search. A model reads it, with
  a few lines of each file, and names the files in one call.
- **The views do not agree.** The agent searches as usual and gets the first ten
  files as a hint.

A view that is missing can never agree. Without the `vector` view or without
Git history, `agree` is always false and the list is only a hint.

Tests, documentation, examples, and vendored or generated files are left out of
the ranking.

## What it prints

The result is JSON:

| Field | Meaning |
| --- | --- |
| `agree` | whether all three views support the first file |
| `next_step` | the same decision as a sentence for an agent |
| `missing_views` | views that were not available |
| `commit` | the commit the index was built from |
| `files` | path, best matching lines, symbol, and the rank in every view; the first lines of code as well when the views agree |
| `prompt` | the first message for an agent |

`prompt` is ready to send. If `agree` is true, send it to a model **without
tools**: it holds all candidates and asks for an answer. If `agree` is false,
start your agent with it as usual. In both cases the answer ends with a JSON block
that names at most five files.

```bash
codenib locate . --issue-file issue.md > located.json
jq -r .prompt located.json | your-agent
```

## From an agent over MCP

The MCP server offers the same decision as the tool
[`locate_files`](../mcp.md#tools). It takes the full text of an issue. The command
saves more than the tool, because it decides before the first model call.

## Keeping the index current

`codenib locate` refuses an index whose source has changed. Run `codenib index`
again: it replaces the rows of changed files and embeds only text that it has not
seen. The keyword index is then byte for byte the one a rebuild writes. A kept
embedding can differ from a recomputed one by rounding, because the model computes
texts in batches. Commits are read once and stored next to the index.
