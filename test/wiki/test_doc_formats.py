# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""reStructuredText and MDX read as Markdown, line for line."""

from __future__ import annotations

from codenib.wiki.doc_formats import (
    mdx_to_markdown,
    rst_to_markdown,
    to_markdown,
    wiki_links_to_markdown,
)

RST = """\
=======
Widget
=======

Use :func:`widget.core.serve` or :class:`~widget.core.Router`, see
:doc:`the guide <guide>` and `Python <https://python.org>`_.
``inline`` code.

Usage
-----

.. code-block:: python
   :linenos:

   from widget import serve
   serve()

Example::

    widget run

.. note:: Keep it short.
   And simple.

.. toctree::
   :maxdepth: 2

   guide

.. autoclass:: widget.core.Router
   :members:

#. first
"""


def test_rst_becomes_markdown_on_the_same_lines() -> None:
    lines = rst_to_markdown(RST).split("\n")

    assert len(lines) == len(RST.split("\n"))
    assert lines[1] == "# Widget"
    assert lines[4] == ("Use `widget.core.serve` or `widget.core.Router`, see")
    assert lines[5] == "[the guide](guide) and [Python](https://python.org)."
    assert lines[6] == "`inline` code."
    assert lines[8] == "## Usage"
    assert lines[11] == "```python"
    assert lines[14:16] == ["from widget import serve", "serve()"]
    assert lines[16] == "```"
    assert lines[17] == "Example:"
    assert lines[18] == "```"
    assert lines[19] == "widget run"
    assert lines[20] == "```"
    assert lines[21:23] == ["> **Note** Keep it short.", "> And simple."]
    assert lines[24:29] == ["", "", "", "", ""]
    assert lines[29] == "`widget.core.Router`"
    assert lines[32] == "1. first"


MDX = """\
import { Tabs } from '@site/tabs'
export const meta = {
  title: 'x',
}

# Install

<Tabs items={['pip', 'uv']}>
Run `pip install widget`. {/* hidden */}
</Tabs>
<Callout
  type="info"
>
{props.value}

```jsx
<Tabs />
```
"""


def test_mdx_loses_imports_and_jsx_but_keeps_text_and_code() -> None:
    lines = mdx_to_markdown(MDX).split("\n")

    assert len(lines) == len(MDX.split("\n"))
    assert lines[:4] == ["", "", "", ""]
    assert lines[5] == "# Install"
    assert lines[7] == ""
    assert lines[8] == "Run `pip install widget`. "
    assert lines[9:13] == ["", "", "", ""]
    assert lines[13] == ""
    assert lines[16] == "<Tabs />"


def test_format_follows_the_extension_and_wiki_links_become_links() -> None:
    assert to_markdown("Title\n=====\n", "docs/x.rst") == "# Title\n\n"
    assert to_markdown("# Same\n", "docs/x.md") == "# Same\n"
    assert wiki_links_to_markdown(
        "See [[Getting Started]] and [[the API|API Ref]]."
    ) == ("See [Getting Started](Getting-Started) and [the API](API-Ref).")


def test_front_matter_is_a_code_block_on_the_same_lines_not_a_heading() -> None:
    text = "---\nname: The Lab\ncolors:\n  # ink\n  ink: '#12171b'\n---\n\n# Design\n"

    lines = to_markdown(text, "DESIGN.md").split("\n")

    assert lines[0] == "````yaml front-matter" and lines[5] == "````"
    assert lines[1:5] == text.split("\n")[1:5] and lines[7] == "# Design"
    # Two rules around a paragraph are not front matter.
    assert to_markdown("---\nJust words\n---\n", "a.md") == "---\nJust words\n---\n"
