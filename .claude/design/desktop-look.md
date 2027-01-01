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
   shown. The list of pairs knows only the grounds somebody thought of, so the
   window check also reads each word and each icon as the window draws it, on
   what is really under it: a row on its plate, a figure on a bar, a label in a
   diagram, the hint in an empty field. A key that cannot be pressed was at
   2.3:1. What stepped back was drawn at half its opacity, words and all: a
   change that was left out at 2.05:1, a list while it waits at 2.16. It gives up
   its colours instead and takes the muted ink.
3. **Keys are neutral.** The main action of a page is filled with ink on the
   page's colour; it was a blue fill. A key is lit in the nib blue only while it
   is armed: there is something to send, to review or to merge. An action
   repeated in every row is an outline key.
4. **Five signals.** Blue, green, red and amber as in `DESIGN.md`, and violet
   (`--changed`) for words whose code has moved on since they were written. The
   area colours (`--area-1` to `--area-5`) colour areas of the code map and
   nothing else; they had been borrowed for states in twelve places.
5. **One edge.** Every line of a page begins 48 px in from the column it
   stands in: on the start page, in a thread and at its foot, in the review,
   the Inbox, a document, a file's banner and history, the time machine, a
   subagent's page, and in the pane beside any of them, at 1320×860 and at
   1000×650. The 24 px before it are for marks: a box of 16 px, from 24 to 40,
   with an icon of 14 in its middle. In the sidebar that box begins at 16 and
   the words at 40. A box that holds one thing (a diff in the conversation,
   the plate of a row) hangs past the edge so that what is in it stands on the
   edge; a card with a head of its own (a file in the review) begins on the
   edge. A kernel's sheet stands on it too, at the end of a thread and in the
   review. These keep an edge of their own: the editor and a list of code,
   whose line numbers come first; the page before any project is open, which
   is centred; a bar, whose first icon stands at 16; what floats over the
   page; and the board of kernel measurements, with the insets it was drawn
   with. What stands under the board keeps the page's edge.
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
   sentence that has a number in it stays in the page's type. The board's two
   display readouts, the chosen ratio and the time of each lane, keep Plex
   Sans Light as a pair, as #1289 drew them.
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
    whose keys were 28. The handle of a document's block is such a key, on the
    marks' column. A page that did not open says which one, why, and has a key
    to try again (`NotOpened`); nine pages said it in six ways.
11. **Icons**: 16 px where one leads a row of a list, 14 on a key or among
    words, 12 for a chevron or ✕ that belongs to a word. One stroke of 1.2 px.
    A chevron points right at what is closed and down into what is open. A
    closed command of a thread pointed down, and the one of its checks never
    turned.
12. **One beat.** A part takes 120 ms to move and never more than 150 ms;
    there were ten slower ones, up to 600 ms. Only work that is going on turns.
    What closes does not move: it is gone at once. A menu that faded out held
    the keyboard meanwhile, and *New tag…* opened a field that did not get what
    was typed.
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
18. **The keyboard has one ring, and the pointer one answer.** Where the
    keyboard is, a part carries a line of ink of 1.5 px on its own edge, drawn
    inside it; words and filled keys have it just outside, a field that is
    typed in a fine line of the nib's blue, a menu's row its plate. The look
    as #1328 merged it had 22 rings of a part's own beside that one, and on
    every row of a list the ring was cut at both sides by the list. It is for
    who uses the keyboard (`ringForKeys` in `lib/press.ts`): a key that got
    the focus back after its menu was used with the pointer kept a ring until
    something else was pressed. What the pointer is on takes `--hover`, or
    `--plate` where the part stands on that step already, and words take the
    ink. 14 parts had a ground of their own there, 14 were lit in the nib's
    blue, which is for what is at work, and 11 gave no answer.
19. **A thing reads the same wherever it is read.** A command is one part,
    whether the agent ran it, the person with `!`, or CodeNib as a check. A
    thread's steps are the same on its page, in the panel and in the Inbox,
    where they stood 24 px further in than the words. A thread that is met on
    another page, under a passage or beside a file, is read and answered in
    the app's panel, and not in a box of that page's own. Words quoted from a
    session, in the history, the time machine and a proposal, show what stands
    between backticks as code. An age and a day come from `lib/when.ts`; eight
    files made their own, and a proposal had *ended Yesterday ago*.
20. **What waits for a yes is read as a review.** A change proposed to the
    docs, a passage written anew and edits of the person's own that are not
    committed have the review's head, its cards and its keys in the bar. Each
    had been a page of its own make. In the Inbox every row says on its second
    line what it waits for, and then where it is; a draft for GitHub reads as
    GitHub will show it, with its keys under it. Its keys had stood in two lines
    in the middle of the row, and the age of a ticket outside it.
21. **A document reads the same wherever it is opened**, as a page of the Wiki
    or as a file in a worktree, where its sizes were others: its title, then
    what it says about itself, folded, then its text. A heading stands 40 px
    under what came before and 14 over what it heads; it was 14 over every
    second-level heading. A quotation is one drawing everywhere, a hairline of
    2 px on the edge and 12 px to the words; in an answer it had no sign at
    all. GitHub's alerts are quotations with their name in bold and no colour
    of their own, for a colour is a state of the work; they were shown with
    their brackets. A cell of a table that holds a sentence keeps 10 em, and a
    word or a number takes what it needs.
22. **Code that a checkout changed is told in violet words.** It was a bar down
    the left of the passage and a fill behind it, which `DESIGN.md` refuses
    anywhere else.
23. **What floats keeps 8 px from the window's edge and is whole**, its rows
    4 px from its own. A source opens toward the side that has room: low in the
    window it showed two of its lines. The keys beside selected lines were cut by
    the side of their pane, and the folders to pick from on another machine by
    the dialog they opened in: a list one picks from in a form is a part of the
    form. A dialog taller than the window scrolls under its head; the accounts
    had taken their title and ✕ with them. A toast stood on the keys of the bar
    at the window's foot, and told a thread's end that the page beside it told
    twice already. What floats beside words goes along with them: the keys over
    words picked on a page stayed where the words had been.
24. **What is short of room gives way in order.** Of the parts of a row one
    goes whole before the next begins to, so that one of them is cut at most:
    what another part of the window tells as well, then the folders of a path,
    then a name. A state of a word or two and what failed are never cut. At a
    thread's foot the name of the thread it was forked from stood inside the
    line of the state; with a command that had failed beside it the name was
    not drawn at all, and at 1000 px the state was cut. In a narrow pane the
    title comes first, a crumb that has no room names the place alone, and a
    kernel's version keeps its name while its bar goes. Words that do not fit
    end in an ellipsis or a fade: tabs, crumbs and the words of an empty line
    ended inside a letter. An empty line has words of three lengths and takes the
    longest that fits. Of a name that was cut one letter could be left; it keeps
    some of its letters or goes.
25. **What a machine needs is amber, and what does not answer red.** A machine
    that was reached and has no CodeNib was told in red, like one that is off.
    An install that stops says so in a sentence over its log, which opens at
    its end; the log had stood alone, with only its beginning in sight.
26. **A page beside a conversation is one column.** In the smallest window its
    text had 85 px, between its margin and its notes, and a passage written anew
    stood in two columns of 92. Its notes come after its words there, and the new
    passage under the old one.
27. **A place in the code is code.** A path or a line of a file that stands by
    itself is in the mono font wherever it stands: in a list of results, in a
    menu of machines, beside a definition. It was so in some lists and not in
    others. The name of a file in a tree, a tab or a title is a name.
28. **Selected words have one colour.** They keep their own colour on
    `--select`, in code, on a page and in a field. In a field they took the
    filled key's dark letters on the page's dark selection, 1.18:1.
29. **Each thing has a place of its own, in the smallest window too.** Only
    code, a table, a picture, a diagram and a row of tabs go on sideways, each in
    its own box. At 1000 px a table that a command had printed pushed a whole
    conversation out under the file beside it, and with it the key to read the
    table as it was printed. The foot of a conversation went on under an open
    file, where nobody saw how full the context was. Words broken in their middle
    come from the same place: a box told to break anywhere tells every table in it
    that one letter is room enough.
30. **A box that goes on says so.** A file's history showed eight of its twelve
    commits and looked whole, for the bar of a box that scrolls shows only under
    the pointer. So did the parts of a conversation, the files of a checkout and
    the script of a workflow over *Allow*. Such a box fades where it goes on
    (`goesOn`). One with a ground of its own needs no fade: its edge cuts what is
    in it. A key that offers the rest is there when something is cut (`useCut`).
    It went by the number of letters, and stood under words that were all there.
31. **A diagram is drawn by the window, and a document is its author's.** The
    diagrams had been left out of the look: the greys of an older palette, the
    system's face, and labels of 14 px drawn as small as 9. They have the page's
    face, its colours and its sizes now. What only a colour tells apart takes the
    colours of the syntax. Left alone, Mermaid works those out from the colour of
    its boxes: the parts of a pie and the branches of a history came out black on
    this page, every second row of a table white under white words, and the parts
    of a day in the very colour of the boxes they name. Worse, a
    document of the project lost its diagrams, each with the heading over it and
    the sentence after it. A diagram that was not checked against the code is kept
    out of a page that CodeNib wrote, and that rule had been put on the project's
    own documents as well. Nothing of theirs is left out.
32. **What was looked for is in sight.** In the palette the row that Enter runs
    could stand last, and what the service found a moment later pushed it out of
    the list. It stands first. A line that was found began at its first word, with
    the hit behind the "…"; it begins a few words before the hit.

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

It also holds only where it was measured. #1328 gave the look all 100 points
from eleven pages. Read again at every step that the window check takes, 596
of them, the same build had 551 findings. At 415 steps a line of words began
off the edge, from 16 to 271 px in. 22 parts had a ring of their own, and 14
were lit in the nib's blue under the pointer. Of some fifty parts that no
step had opened, a dozen had faults that were not of the look at all. And the
steps had looked at the smallest window on a few pages only: there some
twenty parts were cut, squeezed or lay over each other. Ink had been called
measured while only a list of colour pairs was. So "measured" below means at
every step of the window check, in both window sizes, and a part that no step
opens has no score: give it a step first.

| | Line | Points | Full when |
|---|---|---|---|
| C1 | Surfaces | 6 | The page, its bars and its panes lie on one surface, the sidebar a step above it, code a small step below and what floats above, the same on every page and as the window opens (measured) |
| C2 | Ink | 5 | No word under 4.5:1 against what it lies on, in a chart and a diagram too (measured). A line's number, the `›` between crumbs, the name of a key that is off and every icon are marks, at 3:1 |
| C3 | Hairlines | 4 | Three strengths, each at its floor or above |
| C4 | Signals | 6 | A colour is used only for its meaning, and a key is lit only while armed |
| C5 | Code and diffs | 4 | Line numbers 3:1 or more and one colour everywhere; added and removed lines 4.5:1 or more on their rows |
| L1 | Frame | 6 | Every bar and head one height (measured) |
| L2 | Edges | 6 | One text edge on every page and in the pane beside it, but for what decision 5 leaves out (measured) |
| L3 | First page, new thread | 6 | The line that is written on, its keys and what is under it stand on the edge and on one line |
| L4 | Rhythm | 6 | Rows have the heights of decision 6 and no other (measured) |
| L5 | Sizes and states | 6 | Nothing is cut, overlaps, stands out of sight or touches the window's edge at either size, with long names, with nothing to show, and while an agent works (measured) |
| T1 | Scale | 5 | Only the sizes of decision 7 (measured) |
| T2 | Readings | 5 | Every measured value in mono with figures of one width, but for the board's two display readouts (measured) |
| T3 | Labels and values | 5 | A label is quieter than what it names, and one line of a row is the strong one |
| K1 | One look per part | 5 | Keys, icon keys, switches, rows of a menu: one size and corner each (measured) |
| K2 | States | 5 | At rest, under the pointer, chosen, where the keyboard is and off can be told apart on every part, each in one way (measured: the pointer and the keyboard) |
| K3 | Icons | 5 | The sizes of decision 11 and one stroke (measured) |
| X1 | The instrument | 6 | Each screen shows what was measured as a reading, and the window reads as one tool |
| X2 | Motion | 3 | One beat, nothing slower than 150 ms, nothing turns but work |
| X3 | Checks | 6 | `design-check.py` passes (2), `window-check.sh` passes in Chromium (2) and in WebKit (2) |

## Scores

Scored by the agent that did the rounds, from the measurements named; the
person has not confirmed them. *#1307* is the app before the look, read on
eleven pages. *#1328* is the look as it was merged, which gave itself 100 from
those same pages; its column is the second reading, at every step, with the
rules and the checks of this note. *Now* is the same reading after the round
that followed (#1334). C4, T3, X1 and a part of K2 are judged by eye.

The first column was not read again. By the second reading it would be lower
than it stands.

| | #1307 | #1328 | Now | What it rests on |
|---|---|---|---|---|
| C1 Surfaces | 5 | 5 | 6 | #1307: the title bar on the sidebar's surface, the other bars on the page's. #1328: the time machine on the code's surface, and a window that opened on another grey. Now: the page, its bars and panes on `--sheet`, the sidebar on `--sidebar` (1.052:1 above), code on `--desk` (1.042:1 below), what floats on `--raised` |
| C2 Ink | 5 | 4 | 5 | #1328: a key that cannot be pressed at 2.3:1, a change that was left out at 2.05, a diagram's pie, branches and rows that could not be told from the page or from their words, the figures over a kernel's columns at 3.90, and code under a match of find from 3.66. Now: none |
| C3 Hairlines | 2 | 4 | 4 | 1.18, 1.31, 1.73 at #1307, and less on its sidebar; 1.27, 1.49, 2.12 on the page now and 1.20, 1.42, 2.02 on the sidebar |
| C4 Signals | 3 | 4 | 6 | #1307: a blue main key, and area colours for states in twelve places. #1328: 14 parts lit blue under the pointer, a bar and a fill beside a passage whose code moved, a machine without CodeNib in red. Now: none |
| C5 Code and diffs | 2 | 4 | 4 | Line numbers 2.56:1 at #1307 and 3.90 on the data path; 3.71:1 in code now and 3.56 on a page. Added lines 7.6 then 8.9, removed 5.9 then 6.5 |
| L1 Frame | 3 | 6 | 6 | #1307: bars of 36, 34 and 52 px. Now: 36 for all six kinds |
| L2 Edges | 2 | 3 | 6 | #1307: text begins at 48, 72, 32, 100 and 38 px by page. #1328: on the edge on the pages that were measured, and off it in a dozen other places: the time machine, a file's banner and history, the folds of the Inbox, a subagent's page, the panel. Now: on the edge at every step |
| L3 First page, new thread | 4 | 5 | 6 | #1307: the send key in the bar at the window's foot. #1328: the words of an empty line cut at 1000 px. Now: the key ends the line that is written on, and the line's words are whole |
| L4 Rhythm | 3 | 4 | 6 | #1307: palette rows 32 and 36, start rows 32, the rows of a kernel's sheet 30, inbox rows 58. #1328: a heading 14 px under what came before it, and the steps of a thread 24 px further in when the Inbox shows them. Now: 28, 28, 28 and 56, and a heading 40 px under |
| L5 Sizes and states | 3 | 3 | 6 | #1307: at 1000 px the thread bar cut what had failed, and words were cut at the window's edge under the board. #1328: a comment's box wider than its pane, a commit's title cut to one letter, a state cut by the name of another thread, a command's output below the window, and a conversation that a printed table pushed out under the file beside it. Now: none |
| T1 Scale | 3 | 4 | 5 | #1307: 15 px in ten places and two title looks. #1328: a weight of 700, a worktree's document at sizes of its own, and a diagram's labels down to 9 px in the system's face. Now: 13, 14, 16, 22, 28 in 400, 500 and 600, and an answer is at 14 beside a page and in the Inbox as well, where it stood at 13 among steps at 14 |
| T2 Readings | 3 | 4 | 5 | #1307: the data path's figures, the ages of threads, the milliseconds of a kernel's versions and the board's megabytes and ticks in the sans face. #1328: an age and a day told in eight ways, one of them a bare `2026-12-31`. Now: one way |
| T3 Labels and values | 3 | 4 | 5 | #1307: one label in capitals, and two strong lines in a row of the Inbox. #1328: a document's title and a long request of the time machine each told twice. Now: once |
| K1 One look per part | 3 | 4 | 5 | #1307: icon keys of 26 and 24 px, a switch of 32 px and keys of 28 on the board, corners of 5, 8, 10 and 12 px, tabs beside `seg`. #1328: a quotation drawn three ways and not at all in an answer, and three kinds of page for what waits for a yes. Now: one of each |
| K2 States | 5 | 3 | 5 | #1328: 22 rings of a part's own, the common one cut on every row of a list, and 11 parts that gave the pointer no answer. Now: one ring, whole on every part that the keyboard reaches, and an answer from every part that can be pressed |
| K3 Icons | 3 | 4 | 5 | #1307: two strokes of 2 px and an icon of 13 px. #1328: chevrons that pointed down at what was closed. Now: 16, 14 and 12 by role, one stroke, and a chevron that tells open from closed |
| X1 The instrument | 4 | 6 | 6 | Readings in one face on every page, one frame |
| X2 Motion | 2 | 3 | 3 | Ten movements slower than 150 ms at #1307 |
| X3 Checks | 6 | 6 | 6 | `design-check.py` passes, and so does every step of `window-check.sh` in Chromium and in WebKit: in WebKit's Linux port where the rounds were done, and on a Mac in the Desktop run of their pull requests |
| **Total** | **64** | **80** | **100** | |

What the scores do not cover: the app was not opened by hand on a Mac, no real
agent was run (the checks use a stand-in), and `cargo test` cannot build in the
container the rounds were done in.

## How it is held

- `design-check.py` refuses a colour pair under its floor, on the page and
  on the sidebar, a size of type or a corner off the scale, and a movement
  slower than 150 ms. The styles of #1307 fail it in 43 places: ten sizes of
  type, 19 corners, ten slow movements and four colour pairs. It also holds
  the three surfaces (`STEPS`): a sidebar that is not a step above the page,
  and a well that is too deep or too shallow to see. And it refuses a colour
  of the syntax under 4.5:1 on the tint of an added or a removed line, or under
  a match of find, where the comments of #1307 are at 3.96 and 4.24 on the first
  two, and a chosen part filled with a hairline's colour, of which it has two.
- It refuses a ring of a part's own, a colour of its own under the pointer, the
  nib's blue there, and a window that opens on another colour than the page's.
  A place that has to differ says why in a comment that begins `design:`. #1328
  fails these in 51 places.
- `window-check.sh` measures, in the running window, that the bar, the page
  and the pane beside it lie on one surface and the sidebar on a lighter
  one, the height of every bar, the height of the rows of a menu and of the
  palette, the size and corners of the keys, and the row of tools in a bar. The
  look of #1307 fails each of them.
- The window check's audit runs on every step, whatever the step is for, so a
  new dialog or menu is measured by the step that opens it, without a line
  written for it. It refuses:
  - a line of a page that begins off the edge: a word, a field, an icon or a
    drawn box; and a row whose words or icons end past its own end;
  - a size or a weight of type and a corner off their scales, a reading that
    stands alone in a face that is not mono, and words that a larger reading's
    spacing has run together;
  - a key that is not 24 px high, a field with a box that is not 28, the head of
    a picker that is not 36, and the browser's own arrow or triangle;
  - a part that can be pressed and gives the pointer no answer, and a chevron
    that points the wrong way;
  - a word under 4.5:1 on what is really under it, and an icon or a mark under
    3:1, in a diagram and in a chart as well;
  - words that end inside a letter or are cut for a fraction of a pixel, a line
    cut through its middle, a short word broken over two lines, a label of a chart
    cut at the edge of its drawing, the words of an empty field that do not fit
    it, and a box that hides what is written in it;
  - one thing drawn over another, words out of sight at the side of their box or
    under the pane beside it, a name cut to less than 24 px or left out whole by an
    ellipsis, and a page that goes on sideways;
  - a box that goes on and does not show it, and a key that offers the rest of
    what is all there;
  - an icon of a size of its own or before a name that is empty, and a line that
    begins with the dot between two things;
  - a box that floats nearer than 8 px to the window's edge or is cut by its
    pane, a toast on the bar at the foot, a dialog whose key to close it is out
    of sight, and the open file's tab out of sight;
  - a path or a line of a file that stands by itself in the page's type.
- Each of the first set's steps is looked at twice, at 1320×860 and then, as it
  stands, at 1000×650. The box one writes in has to come through that whole.
- The projects it opens lie at the end of a path as long as a Mac's.
- A step that says `rings` walks the keyboard through what it opened, and looks
  on each part for a ring that is there and whole.
- `window-parts.py` opens what the stand-in agent cannot make, some 200 steps in
  each of the two window sizes, with answers in the service's place.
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
