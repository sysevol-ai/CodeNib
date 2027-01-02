<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# How the app looks

Read this before you change anything the person sees in `desktop/app`.

The app looks like a precise instrument: near-black surfaces, hairlines where
others draw boxes, what was measured in large mono figures, dense rows and
short movements. The person's words, the agent's work and the code are what
stands out. The interface around them does not.

Why this look, what it learned from Delta, Lody and t3code, and how a round on
it is scored are in
[`.claude/design/desktop-look.md`](../.claude/design/desktop-look.md).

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
  because the person moved it, in 120 ms and never more than 150. Only work
  that is going on may turn, and it carries a comment that says so.
- **No second look for the same thing.** Use the part that exists: `Button`,
  `IconButton`, `seg`, `Kbd`, `StatusMark`, `ContextMenu`, `toast`. A part
  made by hand takes the sizes under *Always*.
- **No colour for its own sake.** A key is not blue because it matters, and an
  area colour of the code map does not mark a state.
- **No black down the left.** ✓ The sidebar is never as dark as the page or
  darker. Under its list it is empty, the largest quiet field of the window,
  and at the page's tone it reads as a hole.

## Always

- **Colour comes from the tokens** ✓ (`src/themes/tokens.css`, written by
  `tools/tokens.py`), and it means something:

  | Colour | Means |
  |---|---|
  | `--nib` blue | the thing at work, chosen or just written; a key that is armed |
  | `--ok`, `--add-fg` green | passed, added |
  | `--danger`, `--del-fg` red | failed, removed |
  | `--warn` amber | the person should look at this |
  | `--changed` violet | words whose code has moved on since they were written |
  | `--docs` teal, `--github` lilac | the sign of a card on the board that is no thread: an edit to the docs, a post on GitHub |
  | `--area-1` to `--area-5` | an area of the code map, and nothing else |
  | everything else | ink on dark, in three strengths |

- **Three surfaces** ✓: the page, with its bars and the panes beside it,
  lies on `--sheet`. The sidebar lies one step above it, on `--sidebar`, and
  code in wells one small step below, on `--desk`, as a display does in the
  face of an instrument. Each step is held: the sidebar's between 1.03 and
  1.06, below what floats, and a well's between 1.03 and 1.046, because
  beside a well that is nearly black the page looks grey. What floats lies on
  `--raised`, what the pointer is on takes `--hover`, and what is chosen
  `--plate`: a row, a tab, one side of a switch. The colour of a hairline is
  no fill for it ✓; it is set for an edge, and muted words on it were under
  4.5:1. Nor is the nib's blue: it says that there is something to send. In
  a box that floats, a step above its own surface cannot be seen, so there
  the plate is on the row the pointer or the keys are on, and what is chosen
  carries a check or a line around it. A key that stands on a ground of its
  own, as what can be changed at a thread's foot does on `--hover`, takes the
  plate under the pointer.
- **Words can be read** ✓: text is 4.5:1 or more against what it lies on, a
  mark 3:1, and each of the three hairlines keeps its strength. Code is read
  on an added and on a removed line too, so every colour of the syntax holds
  on their tints. `FLOORS` in `design-check.py` holds the pairs.
- **Type has roles** ✓: 13 px for the interface; 14 for the conversation, code
  and a sub-head; 16 for a document's text and the head of a section; 22 for
  the title of a page; 28 for a document's title and a large reading. Nothing
  between and nothing under 13. Weights are 400, 500 and 600. Code and paths
  are in the mono font.
- **What was measured is in mono**, with figures of one width, wherever it
  stands: a percentage, a ratio, a duration, a count of lines, a tick on a
  scale. A sentence that has a number in it stays in the page's type. The
  two display readouts of the board of kernel measurements keep the light
  face they were drawn in.
- **One left edge.** The words of a page begin 48 px in from the main column,
  on every page, and the 24 px before them are for marks: a prompt, a bullet,
  an arrow. Only the editor and the page before a project is open keep an
  edge of their own, and the board of kernel measurements, which
  `ade-check.mjs` draws and the window does not. A box that holds one thing hangs
  past the edge, so that what is in it stands on the edge; a card with a head
  of its own begins on the edge.
  A list under a box keeps the box's two lines: its marks under the ›, its
  heading and words under what is written. A new part starts 28 px below the
  last one, and its heading stands close to its own list. What stands under a
  board that reaches from edge to edge keeps the page's edge. Nothing shifts
  when a pane opens or an edge is dragged.
- **Heights have roles.** A bar or a head is 36 px (`--bar`), and so is the
  head of a picker, where its search stands. A row of a list is 28 px in the
  sidebar, a menu, the palette, a picker, a dialog and on the start page; a
  row of a tree is 24. A row of two lines is 56 on a page and 44 in a
  floating box. A line under the bars that says where the page stands, such
  as which checkout it shows, is a row of 28 and no third bar. A field a
  person types into or chooses in is 28 px, with a box's corners; one that
  draws no box, as where a picker or a find bar is searched, is the line of
  the head it stands in. A key is 24 px high whichever size its part was
  given: at the foot of a dialog, in a toast, on the find line and
  on a board that draws its own.
- **Find is a line of the page.** ⌘F opens one line of 36 px under the page's
  bar and its tabs, as wide as the page: what is looked for, which of how
  many, the one before, the one after, and away. It stands in the page's
  flow and lies over nothing, so what is beside the page keeps its place. In
  a file it is the editor's first line, and the same line. What is wanted
  now and then comes when it is asked for and is not always there: replacing
  is a second line under the first (⌥⌘F, or the file's menu).
- **One row of tools.** What stands in a bar, an icon or a word, is a key
  with 5 px around what is drawn in it and 4 px to the next, so what is seen
  is 14 px apart. The last one ends where the text of the column under it
  ends. Give a tool no margin of its own: use `IconButton`, or a `Button` in
  the bar's slot.
- **Corners have a scale** ✓: 6 px for a box, 4 for a key and for a row inside
  a floating box, 1 to 3 for a mark, a tag or a fill. Hairlines are 1 px.
- **Icons** are 16 px where one leads a row of a list, 14 on a key or among
  words, and 12 for a chevron or ✕ that belongs to a word, with one stroke
  width. An icon alone on a key is 24 px square, or 20 inside a row, and
  quiet until the pointer is on it. The browser draws none of them: a choice
  the system opens and a part that folds carry the app's chevron
  (`--chevron`), not the browser's arrow or triangle.
- **One main action to a page**, in the title bar, filled with ink. A key is
  lit in the nib blue only while it is armed: there is something to send, to
  review or to merge. An action repeated in every row is an outline key. The
  rest are small icons with their name and key on hover.
- **A narrow bar folds, it does not cut.** What is left at its default shows
  its icon alone; what the person must read stays whole.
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

- **Readings**: what was measured, in large mono figures where the eye lands:
  how full each part of the chip was, how much faster a version runs, how
  long a step took. A label of a chart ends inside its drawing, which cuts
  what passes its edge. A unit set smaller inside a reading sets its own
  `word-spacing`: the reading's is inherited as a length, and takes the
  spaces out of smaller words.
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
   and while an agent works. Scroll each page to its end: what stood under
   a board of measurements ran to the window's edges for as long as only the
   first screen was looked at. Open what the page opens: its dialogs, menus,
   pickers and the editor's find panel were at other heights for as long as
   only pages were measured.
2. Compare it with the same screen in Delta. Learn the reason for what is
   better there; do not copy the look of it.
3. Take away one thing.
4. Run `python3 tools/design-check.py` and `tools/window-check.sh` in
   `desktop/app`.
5. Score a round on the look itself against the sheet in
   [`desktop-look.md`](../.claude/design/desktop-look.md), and send the
   scores with screenshots.
