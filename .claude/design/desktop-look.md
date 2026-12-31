# The look of the Mac app

What the app's look is and why, how a round of work on it is scored, and what
the last round scored. The rules themselves are in
[`desktop/DESIGN.md`](../../desktop/DESIGN.md); read this before changing the
app's colours, sizes or layout, so that a decision recorded here is not undone
by accident.

## The look

**A precise instrument**: near-black surfaces, hairlines where others draw
boxes, large mono figures wherever something was measured, dense rows, short
motion. It was chosen on 2026-12-30 over a look with glow, a native Mac look
and an editor's minimalism. Each round on the look is scored against the sheet
below and sent with screenshots; the round stands when the person who asked
for it confirms it.

The board of kernel measurements and the data path under it are not a screen
of the window since 2026-12-31 (#1330): a reading is shown in the thread that
measured it. The round below was done while they were, so its decisions and
its sheet name them. Their parts keep the rules, `ade-check.mjs` draws the
board, and the window steps that measured that screen went with it.

## What we took from others

The round of 2026-12-31 began by reading how three other tools set their
windows, to learn the reason behind what each does well. Lody and t3code were
read from their source (commits `fafbcf7` and `167209ec`). Delta was read from
the windows drawn on delta.dev; the app itself was not opened again.

| From | What it does well | What we took |
|---|---|---|
| Lody | Colour is rationed: the accent is for focus, links and what runs, and the main button is filled with the text colour. Sizes are roles, not numbers. A row's end shows one thing, and nothing jumps on hover. | Keys are neutral, and the one main action is filled with ink. Every height has a role (bar, row, tree row). A reading and a row's keys share one slot. |
| t3code | One canvas in few tones, colour that always means something, and figures of one width everywhere. Heavy content opens beside the conversation, not in it. | Figures of one width for everything measured. Five signals with a stated meaning, and nothing coloured for decoration. |
| Delta | Hairlines instead of boxes, two heights for the whole window, flat prose with only the evidence boxed, and controls kept out of the reading column. | One bar height and one row height. The conversation is a page; only code is boxed. |

What we left where it was: Lody's soft corners and 11 px captions, t3code's
pure black, blur and 10 px text, and Delta's faint structure, where line
numbers stand at 2.7:1 and a pane's hairline at 1.18:1. t3code's one canvas
for the sidebar and the page was tried and taken back (decision 1).

**What is ours.** None of the three shows a reading: how long a step took, how
full a memory is, how much faster a version runs. That is the instrument. Ours
too are the code set into the window's face as a display is, a small step
darker than what is around it, the nib blue kept for what is at work, and the
views in `DESIGN.md` § What is ours.

## Decisions

Each of these replaced something. Do not bring the old way back without
changing this list.

1. **Three surfaces: the sidebar a step above the page, code a step
   below.** Until this round the greys followed Delta's own window
   (delta-comparison.md, item 82): the sidebar and the title bar were a step
   lighter than the page, and the other bars lay on the page's surface. The
   page, every bar of the main column and the panes beside it now lie on one
   surface (`--sheet`). The sidebar still lies a step above it (`--sidebar`,
   1.052:1), as Delta's does. Code stands in wells a small step below the
   page (`--desk`, 1.042:1), as a display does in the face of an instrument;
   what floats lies on `--raised` and what is chosen on `--plate`. Ink is
   brighter, 15.7:1 on the page where it was 14.6:1, and the three hairlines
   are stronger.

   The round tried two other sidebars, and the person who asked for it
   refused both at first sight. On the code's surface, near black
   (`#080a0c`): "为什么左边变黑了很多，这个设计有点对比度问题？" (why is the left so
   much blacker; the design has a contrast problem). Then on the page's own
   surface, with a hairline between them: "现在还是左边有很多黑" (there is still a
   lot of black on the left). Under its list the sidebar is empty, the
   largest quiet field of the window, and as dark as the page it reads as a
   hole down the left. So the sidebar is never as dark as the page, and no
   well is deeper than the largest step main had between two regions
   (1.046:1). `design-check.py` holds both.
2. **Contrast has floors**, and `design-check.py` holds them (`FLOORS`): words
   4.5:1 or more against what they lie on, a mark 3:1, hairlines 1.2, 1.4 and
   2.0. Line numbers were 2.56:1 and are 3.71:1, in one colour wherever code is
   shown.
3. **Keys are neutral.** The main action of a page is filled with ink on the
   page's colour; it was a blue fill. A key is lit in the nib blue only while it
   is armed: there is something to send, to review or to merge. An action
   repeated in every row is an outline key.
4. **Five signals.** Blue, green, red and amber as in `DESIGN.md`, and violet
   (`--changed`) for words whose code has moved on since they were written. The
   area colours (`--area-1` to `--area-5`) colour areas of the code map and
   nothing else; they had been borrowed for states in twelve places.
5. **One edge.** The words of a page begin 48 px in from the main column, on
   the start page, a thread, the review, the inbox, a document and the data
   path, at 1320×860 and at 1000×650. The 24 px before them are for marks: a
   prompt, a bullet, an arrow. A box that holds one thing (a diff in the
   conversation, the plate of a row) hangs past the edge so that what is in it
   stands on the edge; a card with a head of its own (a file in the review)
   begins on the edge. A kernel's sheet stands on it too, at the end of a
   thread and in the review: its head, the numbers of its rows and what it
   found begin there, with the mark of each row in the 24 px before. In a
   thread it had begun 24 px before the words above it. Three pages keep an
   edge of their own: the board of kernel measurements
   the insets it was drawn with, the editor its gutter, and the page
   before any project is open its centred column. What stands under the board
   on the same page keeps the page's edge; it ran from one edge of the window
   to the other.
6. **Heights have roles.** A bar or a head is 36 px (`--bar`); they were 34, 36
   and 52. A row of a list is 28 px in the sidebar, a menu, the palette, a
   picker, a dialog, on the start page and in a kernel's sheet; a row of a
   tree 24. A row of two lines is 56 on a page and 44 in a floating box. A
   field a person types into or chooses in is 28, with a box's corners; one
   of several lines has the same line, well and indent, and no grip.
7. **Type has roles**: 13 px for the interface, 14 for the conversation, code
   and a sub-head, 16 for a document's text and the head of a section, 22 for
   the title of a page, 28 for a document's title and a large reading. 15 px is
   gone. A page has one title look (22 px in 500) and a list one label look
   (13 px in 500, muted, in sentence case). The board's answer and its
   chosen ratio are larger and follow the window's width.
8. **A reading is in mono**, with figures of one width, wherever it stands: a
   percentage on the data path, a ratio or a count of megabytes on the board,
   the milliseconds of a kernel's version and what it saves, the seconds
   beside a command, a tick on a scale. The space between a figure
   and its unit is drawn at a word's width. A unit set smaller inside a
   reading takes that share of its own size: the length is inherited as the
   reading worked it out, and *of 8* read *of8* under a figure of 28 px. A
   sentence that has a number in it stays in the page's type. The board's two display readouts, the chosen
   ratio and the time of each lane, keep Plex Sans Light as a pair, as #1289
   drew them.
9. **Corners have a scale**: 6 px for a box, 4 for a key and for a row in a
   floating box, 1 to 3 for a mark, a tag or a fill; a dot is round and a
   track is a pill. 5, 8, 10 and 12 px are gone.
10. **One look for a part.** A word key is 24 px high with corners of 4 px,
    whichever size its part was given and wherever it stands: at the foot of a
    dialog, in a toast, on the find line. An
    icon alone on a key is 24 px square, or 20 inside a row, quiet until the
    pointer is on it, whether `IconButton` or `Button` made it (they were 26
    and 24). A switch between two views is the `seg` control, also where it is
    built from tabs or drawn by the board, whose own switch was 32 px high and
    whose keys were 28.
11. **Icons**: 16 px where one leads a row of a list, 14 on a key or among
    words, 12 for a chevron or ✕ that belongs to a word. One stroke of 1.2 px.
12. **One beat.** A part takes 120 ms to move and never more than 150 ms;
    there were ten slower ones, up to 600 ms. Only work that is going on turns.
13. **A plate marks the row that is chosen or under the pointer.** It is as
    wide as the sidebar there, has corners of 6 px and hangs 8 px past the
    edge on a page, and has corners of 4 px in a floating box. What is chosen
    takes `--plate` and never the colour of a hairline: that colour is set
    for an edge. Four chosen parts were filled with it, and when the edges
    were made stronger the folder beside a chosen file's name fell to 4.21:1.
    Nor does it take the nib's blue, which says that there is something to
    send: who gets a fork, the agent a question on a page goes to and the
    tag the inbox is filtered by were lit in it. In a floating box the plate
    is on the row the pointer or the keys are on, and what is chosen there
    carries a check or a line around it. A step above the box's own surface
    was 1.07:1 and could not be seen, and the row the keys were on in the
    list of commands was darker than its box.
14. **A narrow thread bar folds, it does not cut.** Under 900 px of bar, a
    setting left at its default (the model, the effort, the worktree, *This
    Mac*) shows its icon alone. What failed is never cut. On this bar what
    can be changed stands on a ground and what only tells has none (#1316).
    The ground is the pointer's step, so under the pointer it takes the
    plate; it took a hairline's colour. The agent's logo is its name's and
    always shows.
15. **One row of tools, on the 4 px grid.** #1307 set the tools of a bar 14 px
    apart with keys of 26 px and 2 px between them. The rhythm is kept and the
    key stays 24 px: 5 px around what is drawn in it and 4 px to the next. The
    last one ends where the text of the column under it ends. The start page's
    list follows #1307 too, with rows of 28 px.
16. **The roles hold on what a page opens.** Decisions 5 to 13 were set and
    measured on eleven pages. Every step of the window check was then read
    the way a page is: the height of each row, key, field and head, the size
    and the face of each word, and what it lies on. What the pages do not
    show was at other sizes. A key at the foot of a dialog was 36 px high;
    fields had six heights, from 25.5 to 36 px; the head of a picker was 40,
    42, 46 or 48; a row of two lines in a menu 44 or 48; the labels of the
    editor's find panel were 10.4 px and a toast's key 12; a choice the
    system opens and a part that folds carried the browser's own arrow and
    triangle; the last size under a chart was cut at the drawing's edge,
    and the first mark of its legend stood 16 px further from its name than
    the others. They follow the roles now, and the window check's audit
    holds the ones it can tell on every step.
17. **Find is one line of the page.** ⌘F opens a line of 36 px under the
    page's bar and its tabs, as wide as the page: a magnifier, the words,
    which of how many, the one before, the one after, away. The person asked
    for both halves of it. Of the editor's find, with a picture of a find bar
    of one line: "搜索栏能不能做的简单一点". It was CodeMirror's panel: two
    rows with a field to find and one to replace, five keys and three boxes
    to tick, whatever was wanted. Of the page's find: "你这个查找别飞出去啊".
    It was a box at the top right that lay over a file's tools and over the
    head of the files beside the page. Both are the same line now, in the
    page's flow, so nothing is covered and what is beside the page keeps its
    place. The first match shows as the words are typed, and the one find is
    on is marked in full with dark words, in a file as on a page. A word
    still being composed, as pinyin on its way to a Chinese word, is looked
    for when it is ended and not letter by letter, and the Enter that ends
    it is not a step. A file of more than 256 KB is looked through once the
    typing pauses: a pass over a megabyte takes some 40 ms. A look that
    waits goes on waiting whatever asks in between: the line may not move
    the selection while the editor takes a change in, and an editor that is
    asked to takes the line away until the file is opened again.
    Replacing stays, and comes when it is asked for (⌥⌘F, or *Replace…* in
    the file's menu, for a file that can be written): a second line under
    the first. Taken away with the panel: its *All* key, which selected
    every match, and looking for a pattern, a whole word or an exact case.
    Find looks for the words as they are typed, in any case, as on a page.
    Do not bring the floating box or the panel's rows back; a thing wanted
    now and then is a line that comes when asked.

## The sheet

100 points. A line has its full points when every screen passes it at
1320×860 and 1000×650, and none when the rule itself is missing. In between it
loses points for the screens or parts that fail, and the scores name them.
"Measured" means read from the running window by script, not judged by eye.

A line holds only what it names. As first written, C1 asked that each region
keep one surface on every page, and it gave the near-black sidebar of
decision 1 its full six points; the person saw the fault at first sight. The
line was then reworded from a reading of that one sentence, that no region
should have a tone of its own, and the sidebar put on the page's surface:
full points again, and refused again. When a screen that scores full looks
wrong to the person, the line is wrong: reword it in the same change and
score both sides again. A rule read out of one sentence is a guess until the
person has seen the picture it leads to. Send the screenshots before the long
checks and before the rule is written down, with the nearest other choice
beside them.

| | Line | Points | Full when |
|---|---|---|---|
| C1 | Surfaces | 6 | The page, its bars and its panes lie on one surface, the sidebar a step above it, code a small step below and what floats above, the same on every page (measured) |
| C2 | Ink | 5 | No word under 4.5:1 against what it lies on (measured, every text node of 11 pages) |
| C3 | Hairlines | 4 | Three strengths, each at its floor or above |
| C4 | Signals | 6 | A colour is used only for its meaning, and a key is lit only while armed |
| C5 | Code and diffs | 4 | Line numbers 3:1 or more and one colour everywhere; added and removed lines 4.5:1 or more on their rows |
| L1 | Frame | 6 | Every bar and head one height (measured) |
| L2 | Edges | 6 | One text edge on every page but the three of decision 5 (measured) |
| L3 | First page, new thread | 6 | The line that is written on, its keys and what is under it stand on the edge and on one line |
| L4 | Rhythm | 6 | Rows have the heights of decision 6 and no other (measured) |
| L5 | Sizes and states | 6 | Nothing is cut, overlaps or touches the window's edge at either size, with long names, with nothing to show, and while an agent works |
| T1 | Scale | 5 | Only the sizes of decision 7 (measured) |
| T2 | Readings | 5 | Every measured value in mono with figures of one width, but for the board's two display readouts (measured) |
| T3 | Labels and values | 5 | A label is quieter than what it names, and one line of a row is the strong one |
| K1 | One look per part | 5 | Keys, icon keys, switches, rows of a menu: one size and corner each (measured) |
| K2 | States | 5 | Rest, hover, chosen, keyboard focus and off can be told apart on every part |
| K3 | Icons | 5 | The sizes of decision 11 and one stroke (measured) |
| X1 | The instrument | 6 | Each screen shows what was measured as a reading, and the window reads as one tool |
| X2 | Motion | 3 | One beat, nothing slower than 150 ms, nothing turns but work |
| X3 | Checks | 6 | `design-check.py` passes (2), `window-check.sh` passes in Chromium (2) and in WebKit (2) |

## Scores

Scored by the agent that did the round, from the measurements named. Main is
the app at `9b5b0383` (#1307), measured the same way on the same eleven pages.
C4, T3, K2 and X1 are judged by eye, and are the person's to confirm. One of
the eleven was the data path with its board, which left the window after the
round was measured (#1330): what the table says of it was read on that screen,
and holds for its parts wherever they are drawn.

| | Main | 2026-12-31 | What it rests on |
|---|---|---|---|
| C1 Surfaces | 5 | 6 | Main: the title bar on the sidebar's surface, the other bars on the page's. Now: the page, every bar of the main column and the panes on `--sheet`, the sidebar and its foot on `--sidebar` (1.052:1 above), code on `--desk` (1.042:1 below), on all 11 pages |
| C2 Ink | 5 | 5 | No word under 4.5:1 on either (978 text nodes now; the 36 below it are line numbers at 3.71:1, the `›` between crumbs at 3.66:1 and two marks that show on hover) |
| C3 Hairlines | 2 | 4 | 1.18, 1.31, 1.73 on main's page, and less on its sidebar; 1.27, 1.49, 2.12 on the page now and 1.20, 1.42, 2.02 on the sidebar |
| C4 Signals | 3 | 6 | Main: a blue main key, and area colours for states in twelve places. Now: none |
| C5 Code and diffs | 2 | 4 | Line numbers 2.56:1 on main and 3.90 on the data path; 3.71:1 everywhere now. Added lines 7.6 then 8.9, removed 5.9 then 6.5 |
| L1 Frame | 3 | 6 | Main: bars of 36, 34 and 52 px. Now: 36 for all six kinds |
| L2 Edges | 2 | 6 | Main: text begins at 48, 72, 32, 100 and 38 px by page, at 0 under the board, and a kernel's sheet 24 px before its thread's words. Now: 48 on six pages, under the board and in a kernel's sheet |
| L3 First page, new thread | 4 | 6 | Main: the send key in the bar at the window's foot. Now: it ends the line that is written on, and both keys are centred on that line |
| L4 Rhythm | 3 | 6 | Main: palette rows 32 and 36, start rows 32, the rows of a kernel's sheet 30, inbox rows 58. Now: 28, 28, 28 and 56 |
| L5 Sizes and states | 3 | 6 | Main: at 1000 px the thread bar cut what had failed, the data path cut *Unified memory*, and under the board a key and the code were cut at the window's edge. Now: no word touches or passes the edge of the main column at any scroll position of the pages measured, at both sizes |
| T1 Scale | 3 | 5 | Main: 15 px in ten places and two title looks. Now: 13, 14, 16, 22, 28 and one title look |
| T2 Readings | 3 | 5 | Main: the data path's figures, the ages of threads, the milliseconds of a kernel's versions and the board's megabytes and ticks in the sans face |
| T3 Labels and values | 3 | 5 | Main: one label in capitals, and two strong lines in a row of the inbox |
| K1 One look per part | 3 | 5 | Main: icon keys of 26 and 24 px, a switch of 32 px and keys of 28 on the board, corners of 5, 8, 10 and 12 px, tabs beside `seg` |
| K2 States | 5 | 5 | #1307 gave the key that opens a thread's menu its look back |
| K3 Icons | 3 | 5 | Main: two strokes of 2 px and an icon of 13 px. Now: 16, 14 and 12 by role, one stroke |
| X1 The instrument | 4 | 6 | Readings in one face on every page, one frame, and the board pressing with the app's own keys |
| X2 Motion | 2 | 3 | Ten movements slower than 150 ms on main |
| X3 Checks | 6 | 6 | `design-check.py` passes, and so does every step of `window-check.sh` in Chromium and in WebKit: in WebKit's Linux port where the round was done, and on a Mac in the Desktop run of the round's pull request |
| **Total** | **64** | **100** | |

What the scores do not cover: the app was not opened on a Mac in this round,
no real agent was run (the checks use the stub agent), and `cargo test` cannot
build in the container the round was done in.

## How it is held

- `design-check.py` refuses a colour pair under its floor, on the page and
  on the sidebar, a size of type or a corner off the scale, and a movement
  slower than 150 ms. Main's own styles fail it in 43 places: ten sizes of
  type, 19 corners, ten slow movements and four colour pairs. It also holds
  the three surfaces (`STEPS`): a sidebar that is not a step above the page,
  and a well that is too deep or too shallow to see. And it refuses a colour
  of the syntax under 4.5:1 on the tint of an added or a removed line, where
  main's comments are at 3.96 and 4.24, and a chosen part filled with a
  hairline's colour, of which main has two.
- `window-check.sh` measures, in the running window, that the bar, the page
  and the pane beside it lie on one surface and the sidebar on a lighter
  one, the text edge of five pages and of a kernel's sheet, the height of
  every bar, the height of the
  rows of a menu and of the palette, the size and corners of the keys, and
  the row of tools in a bar. Main's look fails each of them.
- The window check's audit runs on every step, whatever the step is for. It
  refuses a key that is not 24 px high, a field with a box that is not 28,
  the head of a picker that is not 36, a reading that stands alone in a face
  that is not mono, text under 13 px also in a toast and in a label, the
  browser's own arrow or triangle, a label of a chart that is cut at the
  edge of its drawing, and words that a larger reading's spacing has run
  together. So a new dialog or menu is measured by the step that opens it,
  without a line written for it.
- The find line has steps of its own: in a file (`1c8-find` to `1c9l-away`)
  that it is one line under the tabs and as wide as the code, with one
  field and three keys, that it counts and steps, and that replacing is a
  second line that replaces one and all; on a page (`3-0-find`) that it
  stands under the tabs and ends where the files beside the page begin.
  Main's box and main's panel fail them. `1c9i2-end` to `1c9i6-as-it-was`
  hold that a look which waits on a long file comes after a change that
  leaves the file short, and not inside it.

## What follows when the look is confirmed

The window drawn on codenib.ai (`landing/assets/home/window.css`) copies the
app's colours by hand, and the README's capture of the app is filmed from it.
Both still show the look before this round. Bring them up to date, and film
the capture again, once the look stands.
