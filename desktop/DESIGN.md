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

What a check can tell by itself is marked ✓. `desktop/app/tools/design-check.py`
reads it from the source: run it before you commit. What only shows in the
window is measured at every step of `tools/window-check.sh`, whatever the step
is for.

## Never

- **No light behind things.** ✓ No gradient, glow, blur or tint as a
  background, and no band of light that moves over the page.
- **No coloured bar down the left side of a block.** ✓ Say it with words, an
  icon or an indent. The one line that may stand there is a quotation's, and
  it has no colour of its own.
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
  | `--warn` amber | the person should look at this, or has to do something first |
  | `--changed` violet | words whose code has moved on since they were written |
  | `--select` | words that are selected, in code, a page and a field alike; they keep their own colour |
  | `--docs` teal, `--github` lilac | the sign of a card on the board that is no thread: an edit to the docs, a post on GitHub |
  | `--area-1` to `--area-5` | an area of the code map, and nothing else |
  | everything else | ink on dark, in three strengths |

- **Three surfaces** ✓: the page, with its bars and the panes beside it,
  lies on `--sheet`. The sidebar lies one step above it, on `--sidebar`, and
  code in wells one small step below, on `--desk`, as a display does in the
  face of an instrument. Each step is held: the sidebar's between 1.03 and
  1.06, below what floats, and a well's between 1.03 and 1.046, because
  beside a well that is nearly black the page looks grey. What floats lies on
  `--raised`, and what is chosen on `--plate`, with its words in the ink: a
  row, a tab, one side of a switch. The colour of a hairline is no fill for
  it ✓; it is set for an edge, and muted words on it were under 4.5:1. Nor is
  the nib's blue: it says that there is something to send. In a box that
  floats, a step above its own surface cannot be seen, so there the plate is
  on the one row that ↩ takes, which the pointer moves as the arrows do, and
  what is chosen carries a check or a line around it.
- **What can be pressed answers the pointer** ✓, and everywhere in one way. A
  key, a row or a tab takes `--hover`; one that stands on that step already,
  as what can be changed at a thread's foot does, takes `--plate`, and the
  filled key its own lighter step. Words that are a key take the ink, and
  never the nib's blue. A key that cannot be pressed gives off no light: the
  plate, and muted words.
- **The keyboard has one ring** ✓: 1.5 px of ink on the part's own edge, drawn
  inside it, so that no list, bar or scrolling pane cuts it. Words and filled
  keys have it 1.5 px outside. A field that is typed in has a fine line of the
  nib's blue instead, and a row of a menu or the palette its plate. It shows
  only to who uses the keyboard: a key that got the focus back after a menu was
  used with the pointer has none. Give a part no ring of its own.
- **Words can be read** ✓: text is 4.5:1 or more against what it lies on, a
  mark or an icon 3:1, and each of the three hairlines keeps its strength. Code
  is read on an added and on a removed line too, so every colour of the syntax
  holds on their tints. `FLOORS` in `design-check.py` holds the pairs of colours
  it knows, and the window check reads every word and icon as it is drawn, the
  labels of a chart and of a diagram and what a field says too.
- **Nothing that holds words is faded as a whole** ✓. What was left out, cannot be
  reached or is switched off steps back by giving up its colours for the muted
  ink, and a switched-off field's hint for the faint one. At half its opacity a
  part takes its words under the floor, and with them why it is there.
- **Type has roles** ✓: 13 px for the interface; 14 for the conversation, code
  and a sub-head; 16 for a document's text and the head of a section; 22 for
  the title of a page; 28 for a document's title and a large reading. Nothing
  between and nothing under 13. Weights are 400, 500 and 600. A conversation
  has its one size on its own page, beside a page and in the Inbox: at 13 there,
  an answer was smaller than the steps around it.
- **Code is in the mono font** ✓, and so is a path or a place in code that
  stands by itself: `shop/pricing.py:11`, `~/CodeNib`. The name of a file in a
  tree, a tab or a title is a name, and stays in the page's type. So does a
  path in the middle of a sentence, unless it was written as code.
- **What was measured is in mono**, with figures of one width, wherever it
  stands: a percentage, a ratio, a duration, a count of lines, a tick on a
  scale. A sentence that has a number in it stays in the page's type. The
  two display readouts of the board of kernel measurements keep the light
  face they were drawn in.
- **One left edge** ✓. Every line of a page begins 48 px in from the column it
  stands in, on every page, also in the pane beside one. The 24 px before it
  are for marks: a prompt, a bullet, an arrow. A mark has a box of 16 px there,
  from 24 to 40, and an icon of 14 px stands in the middle of it, with 1 px on
  each side. In the sidebar that box begins at 16 and the words at 40. Only
  these keep an edge of their own: the editor and a list of code, whose line
  numbers come first; the page before a project is open, which is centred; a
  bar, whose first icon stands at 16; what floats over the page; and the board
  of kernel measurements, which `ade-check.mjs` draws and the window does not.
  A box that holds one thing hangs past the edge, so that what is in it stands
  on the edge; a card with a head of its own begins on the edge.
  A list under a box keeps the box's two lines: its marks under the ›, its
  heading and words under what is written. A new part starts 28 px below the
  last one, and its heading stands close to its own list. What stands under a
  board that reaches from edge to edge keeps the page's edge. Nothing shifts
  when a pane opens or an edge is dragged.
- **Heights have roles.** A bar or a head is 36 px (`--bar`), and so is the
  head of a picker, where its search stands. A row of a list is 28 px in the
  sidebar, a menu, the palette, a picker, a dialog and on the start page; a
  row of a tree is 24. A row of two lines is 56 on a page and 44 in a floating
  box, and its mark, its age and its keys stand by the first line, the ages of
  a list in one column. The second line says what the row waits for, then
  where it is. What a row holds ends where the row does ✓. A line
  under the bars that says where the page stands, such as which checkout it
  shows, is a row of 28 and no third bar. A field a person types into or
  chooses in is 28 px, with a box's corners; one that draws no box, as where a
  picker or a find bar is searched, is the line of the head it stands in. A
  key is 24 px high whichever size its part was given: at the foot of a
  dialog, in a toast, on the find line and on a board that draws its own.
- **Find is a line of the page.** ⌘F opens one line of 36 px under the page's
  bar and its tabs, as wide as the page: what is looked for, which of how
  many, the one before, the one after, and away. It stands in the page's
  flow and lies over nothing, so what is beside the page keeps its place. In
  a file it is the editor's first line, and the same line. What is wanted
  now and then comes when it is asked for and is not always there: replacing
  is a second line under the first (⌥⌘F, or the file's menu).
- **What floats keeps 8 px from the window's edge** ✓, with its rows 4 px in
  from its own. It opens toward the side that has room, and it is whole ✓: the
  pane it was opened in does not cut it. A dialog taller than the window
  scrolls under its head, so that the key to close it stays ✓, and a list one
  picks from inside a dialog is a part of it, not a box over it. A toast
  stands over the bar at the window's foot ✓, and says nothing that the page
  already says. What closes is gone at once, and the focus goes back to the
  key that opened it, unless what the person chose there has taken it: a field
  that a menu opened keeps what is typed.
- **A thing reads the same wherever it is read.** A command is one part whoever
  ran it, a thread's steps are the same on its own page, in the panel and in
  the Inbox, and a document the same in the main checkout and in a worktree:
  its title, then what it says about itself, then its text. Words quoted from
  a session show what stands between backticks as code.
- **A quotation is one drawing**: a hairline of 2 px on the edge and 12 px to
  the words, in a document, an answer and a proposal. GitHub's alerts
  (`> [!NOTE]`) are quotations with their name in bold over the words, and no
  colour: a colour is a state of the work.
- **A heading stands nearer to what it heads** than to what came before: 40 px
  over and 14 under the head of a section, 22 over a sub-head.
- **A table gives room by what it holds.** A cell with a sentence keeps 10 em,
  the head of a column with three words or more 5 em, and a word or a number
  takes what it needs. The heads stand at the bottom of their row. Figures end
  on one line, in a table that a command printed as well.
- **A diagram is drawn as the window is**: in its face, in the tokens' colours,
  with no label under 13 px. What only a colour tells apart, such as the parts of
  a pie, takes the colours of the syntax, which say nothing about a state. One
  that cannot be drawn is shown as the code it was written in. What stands in a
  document of the project is its author's, and none of it is left out.
- **One row of tools.** What stands in a bar, an icon or a word, is a key
  with 5 px around what is drawn in it and 4 px to the next, so what is seen
  is 14 px apart. The last one ends where the text of the column under it
  ends. Give a tool no margin of its own: use `IconButton`, or a `Button` in
  the bar's slot.
- **Corners have a scale** ✓: 6 px for a box, 4 for a key and for a row inside
  a floating box, 1 to 3 for a mark, a tag or a fill. Hairlines are 1 px.
- **Icons** are 16 px where one leads a row of a list, 14 on a key or among
  words, and 12 for a chevron or ✕ that belongs to a word ✓, with one stroke
  width. An icon before a name goes when the name does ✓. An icon alone on a
  key is 24 px square, or 20 inside a row, and quiet until the pointer is on
  it. The browser draws none of them: a choice the system opens and a part
  that folds carry the app's chevron (`--chevron`), not the browser's arrow or
  triangle ✓. A chevron points right at what is closed and down into what is
  open ✓.
- **One main action to a page**, in the title bar, filled with ink. A key is
  lit in the nib blue only while it is armed: there is something to send, to
  review or to merge. An action repeated in every row is an outline key. The
  rest are small icons with their name and key on hover.
- **A narrow bar folds, it does not cut.** What is left at its default shows
  its icon alone; what the person must read stays whole. Of the parts of a row
  one gives way whole before the next begins to: what the sidebar tells as
  well, then the folders of a path, then a name. A state of a word or two and
  what failed are never cut. A name is cut at its end and keeps a few of its
  letters; with less room than that it goes whole ✓. A mark of a row stands at
  the row's end, where a long name does not reach it. The tab of the open file
  stays in sight ✓. Words that do not fit end in an ellipsis or a fade, never
  inside a letter ✓, and a short word is not broken over two lines ✓. The
  words in an empty field are the longest that fit it ✓, and a box that is
  written in is as tall as what was written ✓.
- **Each thing has its own place** ✓. Nothing is drawn over something else, and
  nothing stands out of sight at the side of its box or under the pane beside it.
  A page does not go on sideways: code, a table, a picture, a diagram and a row
  of tabs may, each in a box of its own. A dot stands between two things on one
  line, and begins none.
- **A box that goes on says so** ✓. The bar of a box that scrolls shows only
  under the pointer, so a list of eight rows that holds twelve looks whole. Such
  a box fades where it goes on (`goesOn` in `hooks/use-box.ts`), or has a ground
  of its own whose edge cuts it, as what a command printed has. A key that offers
  the rest (*Show all*, *Read the whole answer*) stands only where something is
  cut ✓ (`useCut`): told by the number of letters, it stood under words that were
  all there.
- **A name tells one thing.** Of two projects of one name, each says beside it
  what tells it from the other ✓: the machine, unless that is this Mac, or the
  folder it is in.
- **What was looked for is in sight.** The row that Enter runs stands first in
  the palette. A line that was found begins a few words before the hit, so that
  the hit is not behind the "…".
- **What one reads and where one writes stay put** ✓. A file that opens or closes
  beside a conversation, a window that changes its size and words that come late
  leave the lines one reads where they were, and the box one writes in whole in
  sight. The app scrolls by itself to the end of a conversation only for a person
  who stands there, and elsewhere only to what they asked for.
- **A page beside a conversation is one column.** It has some 650 px there.
  Its notes come after its words instead of beside them, and a passage written
  anew stands under the one it replaces.
- **Plain words.** Say what happened and what can be done. Say *project*, not
  *repository*. Put setup, logs and indexing out of sight. A page that did not
  open says so in one way (`NotOpened`): which one, why, and a key to try
  again. The log of something that stopped has a sentence over it that says
  so, and opens at its end, where the reason is. An age and a day are told by
  `lib/when.ts`, a day with its year only when it is more than 300 days away.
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
   only pages were measured. Open what this project never shows as well: a
   plan that waits, a server that stopped, a machine without CodeNib, a check
   that failed. `tools/window-parts.py` opens such parts with answers in the
   service's place, and a new one gets a step there. Some fifty parts had
   never been opened, and a dozen of them had faults that were not of the look.
2. Compare it with the same screen in Delta. Learn the reason for what is
   better there; do not copy the look of it.
3. Take away one thing.
4. Run `python3 tools/design-check.py` and `tools/window-check.sh` in
   `desktop/app`.
5. Score a round on the look itself against the sheet in
   [`desktop-look.md`](../.claude/design/desktop-look.md), and send the
   scores with screenshots.
