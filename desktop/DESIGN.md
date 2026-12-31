<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# How the app looks

Read this before you change anything the person sees in `desktop/app`.

The app is a quiet, precise tool, near to Zed and Delta in feel and with a
character of its own. The person's words, the agent's work and the code are
what stands out. The interface around them does not.

`desktop/app/tools/design-check.py` refuses what it can tell by itself; those
rules are marked ✓. Run it before you commit.

## Never

- **No light behind things.** ✓ No gradient, glow, blur or tint as a
  background, and no band of light that moves over the page.
- **No coloured bar down the left side of a block.** ✓ Say it with words, an
  icon or an indent.
- **No box around what a gap or one hairline can hold apart.** The
  conversation is a page and not a stack of cards.
- **No movement for its own sake.** ✓ Something moves because it changed or
  because the person moved it. Only work that is going on may turn, and it
  carries a comment that says so.
- **No second look for the same thing.** Use the part that exists: `Button`,
  `IconButton`, `seg`, `Kbd`, `StatusMark`, `ContextMenu`, `toast`.

## Always

- **Colour comes from the tokens** ✓ (`src/themes/tokens.css`, written by
  `tools/tokens.py`), and it means something:

  | Colour | Means |
  |---|---|
  | `--nib` blue | the thing at work, chosen or just written |
  | `--ok`, `--add-fg` green | passed, added |
  | `--danger`, `--del-fg` red | failed, removed |
  | `--warn` amber | the person should look at this |
  | everything else | ink on dark, in three strengths |

- **Few sizes of type** ✓: 13 px for the interface, 14 to 16 for reading, 22
  for the title of a page, 28 on the first page. Nothing under 13. Weights
  are 400, 500 and 600. Code and paths are in the mono font.
- **One left edge.** The title, the text and the box of a page begin at the
  same place, and nothing shifts when a pane opens or an edge is dragged.
  A list under a box keeps the box's two lines: its marks under the ›, its
  heading and words under what is written. A new part starts 28 px below the
  last one, and its heading stands close to its own list.
- **One row of tools.** What stands in a bar, an icon or a word, is 26 px
  high with 6 px around it and 2 px to the next, so what is seen is 14 px
  apart. The last one ends where the text of the column under it ends. Give a
  tool no margin of its own: use `IconButton`, or a `Button` in the bar's slot.
- **Corners of 6 px**, hairlines of 1 px, icons of 14 to 16 px with one stroke
  width.
- **One main action to a page**, in the title bar. The rest are small icons
  with their name and key on hover.
- **Plain words.** Say what happened and what can be done. Say *project*, not
  *repository*. Put setup, logs and indexing out of sight.
- **Tell no more than is known.** What a model said, what was matched only by
  name and what was not checked each say so. *Even* is a finding and
  *unclear* is none: a chart never draws the two alike.
- **Every frame counts.** Draw only what is near the window, and leave alone
  what did not change.

## What is ours

These are where the app may be striking. Spend the attention here and keep the
rest plain.

- **The line field** (`src/lib/lineField.ts`): all the code at once, each line
  a stroke, bright when written and cooling with age. The time machine and the
  review by behaviour are drawn with it. The lines themselves are the show;
  there is nothing behind or around them.
- **The way down** (`src/components/app/Descent.tsx`): every version an agent
  tried of a kernel and every turn CodeNib timed, over the least the chip could
  take. It fills while the agent works, so nothing in it moves but what was just
  measured. Its places are there from the start, so that the first versions do
  not jump as others come.
- **The words beside the code**: the time machine lays your sessions with every
  agent on the same line as the commits they led to.
- **Why**: from any line to the words that asked for it.
- **A change told by what the program does**, with what nobody asked for
  marked in amber.
- **The nib blue and the nib**, used sparingly.

## Before it is done

1. Look at it at 1320×860 and 1000×650, with long names, with nothing in it,
   and while an agent works.
2. Compare it with the same screen in Delta. Learn the reason for what is
   better there; do not copy the look of it.
3. Take away one thing.
4. Run `python3 tools/design-check.py` and `tools/window-check.sh` in
   `desktop/app`.
