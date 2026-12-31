# Delta 0.31.3 vs CodeNib desktop

Working notes for the desktop app's parity work with Zed's Delta, kept
up to date as each item lands (2026-12-07 to 2026-12-23). The table was made
beside Delta 0.31.3 itself; what "The task at the centre" and "Still to do"
say of Delta comes from its documentation at 0.33.0 (delta.dev/docs, read on
2026-12-22), not from the app.

Delta (Zed Industries) is an agent workspace: every piece of work is a
**thread** (an agent conversation with its own worktree), listed under its
project in the sidebar. Files, diffs and a browser open in panes beside the
thread, and comments typed anywhere (transcript, file, diff) go to the agent.

## Side by side

| Area | Delta | CodeNib today | Gap |
|---|---|---|---|
| Middle of the window | The thread; files, diffs and terminals open beside it | The task; files, diffs and documents open on its right, and it keeps its place | Close |
| Sending while the agent works | Steers: the agent hears it at its next step; ⌥⌘↩ interrupts and sends; ⌘↩ sends to a new fork | Steers Claude Code and Codex: heard at the next step; Claude Code gives a message back until then, Codex does not; ⌥⌘↩ interrupts and sends. ⌘↩ sends to a new fork | Closed |
| Unit of work | Thread per task, own worktree; subthreads, fork, merge into parent, review subthread | Change task per request, own worktree; fork, merge back; forks listed under their parent | Close |
| Several agents | Subagents: the agent delegates, each starts with a fresh conversation, its result goes to the parent by itself | The agent's own: subagents of Claude Code and Codex, and Claude Code's workflows by phase; a line each, which opens all that one did ([notes](agents-of-agents.md)) | Even, and no orchestrator of our own: Crew was dropped on 2026-12-31 |
| Threads that talk | A subagent reports to its parent | Any two threads write to each other, also across machines; a resting one is woken, up to a limit | CodeNib does more |
| What a fork carries | The whole conversation (or up to a message) and the worktrees; merging back takes files only | With Claude Code, the conversation and the parent's code, whole or up to a reply; its edit tools may not write in the parent's worktree. To another kind of agent, or another machine, the code and what was said | Even for Claude Code |
| Where work is listed | Threads under each project in the sidebar; pins, bookmarks, tags, archive, unread dots | Threads under each project, at launch; pin, archive, tags (Inbox filter); forks nested | Close |
| Starting work | ⌘N anywhere, composer with @files, /commands, !terminal, model/effort/mode pickers | ⌘N or a project's plus adds a thread to the sidebar at once, and its words are kept until they are sent; @files, /commands, ! in a change's reply box, model, effort and permission mode pickers | Close |
| Pictures in a message | Shown at full width, as thumbnails or folded, whichever is chosen | Pasted or dropped, sent to Claude Code and Codex as pictures; shown small, a click shows one whole, as with those the agent looked at | Close; one size only |
| What an agent may do | Permission requests answered in the thread; permission profiles, and a sandbox for its commands | Claude Code's modes for each task; in Manual and Accept edits it asks in the reply box's place, with the lines or the command, answered from the keyboard. Codex keeps its own sandbox | Close; no profiles to share between tasks |
| Watching work | Transcript as a document, live tool calls | Task view: each command with its output and each edit with its diff, in place; the words show as they are written | Close |
| Files beside the work | File pane splits next to the thread, tabs, breadcrumb; the thread rewraps as an edge is dragged | The conversation, the file (changes or an editor) and the docs and files stand side by side; every edge drags and the conversation rewraps at each move, its reading place kept | Close |
| Review | Changes panel: uncommitted, last turn, vs default branch, since cursor | Review view: whole change, hunk accept/discard; last turn; your own uncommitted edits, with tree marks; the branch vs the default branch | Close |
| Editor | Full editor, comment mode, typewriter mode | CodeMirror editor, inline blame, typewriter mode, ask or change selected lines | Even |
| Blame | Avatar, author, age, colour bar; attribution to threads | Avatar, author, day, age colour bar; attribution to agent sessions | Close |
| Comments | Type anywhere in transcript/file/diff, ⌘↩ sends, or turn into note | Notes on Wiki words; comment mode in the editor; quote from steps or diff lines | Close |
| Command palette | Files, threads, commands, ask mode | ⌘K: pages, files, functions and classes, words inside files, tasks, commands, task steps; ⌘P files | Close |
| Keyboard | ⌘N, ⌘P, thread/tab next/prev, shortcuts sheet, pane focus | ⌘N, ⌘T tasks, ⇧⌘[ ⇧⌘] and ⌥⌘↑↓ step through them, ⌘L to the box and Esc back, ⌘P, ⌘K, ⌘[ ⌘], ⌃Tab files, ⌘/ sheet | Close |
| Inbox | Popover, Unread/All | Full view, list/board, expandable rows | Close (CodeNib's is richer) |
| Overview | Searchable list of all threads with filters | Inbox: find box, tag filters, list or board | Close |
| Sharing | Cloud: share, invite, org, runners | Peers over ssh | Different model |
| Another agent in a thread | A thread can be switched to another agent, Codex among them | Chosen in the bar below a resting thread: each agent keeps its session, model and permissions, and is told what it missed | Even |
| Threads from outside | `delta thread` creates, forks, sends to, reads, searches, archives and watches threads; agents use it to message each other | `codenib app` and its MCP tools open a project, and start, read, wait for, tell, hand over and stop threads; *Ask CodeNib* does it from one sentence. They cannot merge, allow a permission or agree to a plan | No search, archive or live watch from outside |

## What only CodeNib has (keep)

- The Wiki: pages written from the code, citing exact lines; repository docs.
- Architecture drawings, repository-wide and per page.
- Notes anchored to Wiki words that route to an agent.
- Choice of agent (Claude Code, Codex) on the person's own plan.
- Cross-machine worktrees over ssh.

## Built in this round

1. Tasks under each repository in the sidebar, working and waiting ones
   first; a task opens its steps, changes and worktree.
2. New task from anywhere (⌘N), about the whole repository, @ to name files.
3. ⌘K ranks pages, files, tasks and commands together; ⌘P finds files.
4. Task view: a changed file's diff opens beside the steps.
5. Selecting words in a task's steps quotes them in the next message.
6. ⌘[ ⌘] back and forward, ⌘I Inbox, ⌘\ sidebar, ⌘/ shortcuts sheet.
7. Pages open from memory and are fetched while idle.
8. Launch opens on the Wiki saved last time while CodeNib starts.
9. Task view: All changes / Last turn, like Delta's changes panel.
10. Fork a change: a new task on the parent's branch, linked to it.
11. Menu bar: New Task, a Go menu, Toggle Sidebar, Keyboard Shortcuts.
12. Blame: each author's initials avatar and name beside their lines.
13. ⌘K searches every task's steps (Delta's Overview search).
14. Edit a whole file in place, ⌘S to save, over the same syntax colour.
15. Merge a fork back into the change it came from.
16. ⌘-click a name to go to its definition, from CodeNib's symbol graph.
17. ⌘F find in the file editor, and ⌥⌘F to replace.
18. The file editor is CodeMirror 6: colour while typing, several cursors,
    folding, find as one line at the top; "Ask about lines" from a selection.
19. Each project's threads directly under it in the sidebar, shown at launch
    from the snapshot (dimmed until live); + New task on the project row;
    the Wiki and files folded under "Wiki and files".
20. Inline blame on the cursor's line, "You · not saved" for edits.
21. Pin and archive threads (archive only once ended, with Undo).
22. Markdown files render (tables, pictures, SVG/PNG/WebP via the bridge).
23. Typewriter mode; scrollbars show only while scrolling.
24. Docs first: a repository with its own docs opens on its README and
    hides the pages CodeNib writes (per repository, from its menu).
25. Uncommitted: "N uncommitted" under the project, M/A/D/R in the tree,
    and a read-only diff of your own edits.
26. Forks listed under the thread they came from, as subthreads.
27. Tags on threads (sidebar menu), shown on rows; the Inbox filters by tag.
28. Changes: "This branch vs main" beside Uncommitted, with the branch's commits.
29. Comment mode in the editor: comments on lines, sent as one change or saved as notes.
30. Task panel fits the window; a question's panel shows where, agent, times, actions.
31. Pick the model a task runs on (Opus, Sonnet, Haiku); follow-ups keep it.
32. A file beside the task: Changes or the whole file from the worktree; a question's file with the asked lines marked.
33. Several files open as tabs beside a task.
34. Effort beside the model (Claude Code --effort, Codex reasoning effort).
35. Plan first: a change's first turn only plans; "Carry out the plan" goes ahead.
36. Docs a change reaches (by their links to code), with "Update the docs too".
37. Changes view: docs your own edits may have made stale, by section.
38. Large files: read whole up to 5,000 lines; a fast scroll through 3,094 lines has 2 slow frames, not 9-11; opens in 0.37 s.
39. Start-up: the public Wiki writer and the version load on first use; service ready median 2.79 s -> 2.55 s.
40. Comment on a change's diff lines: click line numbers, they are quoted, one message to the agent.
41. ⌥⌘↓/⌥⌘↑ next/previous task in sidebar order; ⌃Tab/⌃⇧Tab between files beside a task.
42. Inbox find box: every word must match a task's title, place, repo, agent, status or tags.
43. /commands from the repository's .claude/commands in the new-task composer, expanded with $ARGUMENTS.
44. ! in a change's reply box runs a command in its worktree; the output is shown and quoted to the agent.
45. Long files make 100-row blocks only as they come near; jumps and copy unchanged; slow frames ~55 ms not ~120 ms.
46. A repository's service starts once at launch, even when asked twice (a race left the window on "Opening…" with every request refused).
47. A change's tests run in a checkout that is not a Python package (no editable install), and a failed set-up says why.
48. A change's check runs only the tests near what it touched: one edited doc, 25 tests in 2 s instead of a 300 s time-out.
49. The local Wiki's API is ready sooner: median 2.24 s -> 1.76 s on requests (the start no longer loads the annotation routes, every artifacts module, or the artifact runtime).
50. Every command's parser builds without loading the threads server: 0.20 s -> 0.17 s.
51. Files open without the "Reading the file" flash: kept files and hovered ones show in 50-130 ms (250-300 ms before, every time); History is one line above the code, so nothing moves when it arrives.
52. A file's later pages are read only when its first 1,000 lines are full (the service answers one request at a time): a new file opens in ~145 ms, was ~300 ms.
53. Long files keep only the rows near the screen (25-row blocks, exact-height stand-ins), as a native editor draws only what is visible: a 12,788-line file holds 100-200 rows instead of up to 5,200, a light/dark switch takes 12 ms instead of 145 ms, and a fast scroll has no frame over 50 ms.

## Speed: measured, not guessed

WebKit (the engine of the Mac app) on a requests checkout:

| Action | Before | After |
|---|---|---|
| Open a Wiki page | 450–1000 ms | ~100 ms |
| Open a file | ~55 ms | ~55–140 ms |
| Open a file in the app (click to code, live service) | 250–300 ms, every time, with a waiting line | 70–130 ms kept or hovered, ~145 ms new; no waiting line |
| Relaunch to a Wiki page (service starting) | seconds | ~280 ms |
| Service ready (requests, from launch) | 3.4–4.2 s | 2.3–2.5 s |

Opening a page was slow because the Python service rebuilt it on every
visit (370–950 ms of the request); drawing it took ~70 ms. So the gap
was the data path, not the webview. What still separates CodeNib from a
native Rust app:

- Cold start: the service still takes seconds to start; the window now
  shows the saved Wiki meanwhile, but notes, tasks and search wait for it.
- Typing and scrolling a large file: DOM rows (only those near the screen) vs GPU-drawn text.

54. (Replaced by 64) Opening a repository in the sidebar showed its README at once (~0.5 s), not an empty page.
55. The GitHub list in Add a Repository is kept between openings, so the dialog no longer jumps while it loads.
56. Pictures (png, jpg, gif, webp, svg, avif, bmp) show as pictures with their size, not as binary text.
57. ⌘K lists functions, classes and methods from the symbol graph with kind and file:line (0.4-0.6 s); choosing one opens the file at that line.
58. ⌘K searches words inside the checkout's files ("In files"), as an editor's project search: git grep over tracked and untracked files, ignored and binary files left out, five lines a file at most; ~0.3 s after the last key on requests.
59. Looks closer to Zed and Claude Code: corners from 8 px to 4 px, a typed line comment is a flat strip under the line, tools over a file are frameless until pointed at, the open sidebar item is a filled row, and a field being typed in shows a 1 px accent edge instead of an offset ring. The light theme keeps its ink frame and main buttons.
60. The menu bar lists what Delta's lists: View has Zoom In, Zoom Out, Actual Size and Toggle Light/Dark (a chosen look is kept between launches); Edit has Find, Find Next, Find Previous and Use Selection for Find; Go has Previous and Next Task and Pin, Tag and Archive for the task in view.
61. ⌘F finds in the open view (a page, a file, a task, the Inbox), the matches marked with the CSS highlight API and stepped with ⌘G; the code editor keeps its own find. Both are one line of the page, under its bar and its tabs, and lie over nothing.
62. The path bar over a file can be clicked, as Zed's: a folder or the file's name opens the file search on that folder; the repository opens its page.
63. "Open the answer" in the Inbox opens the task; "Add to the page" shows only where there is a page.

## The task at the centre (2026-12-22)

By 2026-12-21 the window had drifted into a file viewer with tasks at its
side: a repository opened on its README, and a task opened in a narrow pane on
the right of whatever file was open. The person's own words were not even in
that pane. Delta puts the conversation where an editor puts the file, so:

64. A repository opens on a box to start a task, with the tasks that work or
    wait under it; the README, a file search and the Inbox are links below.
65. A task fills the middle, from the person's first words on. A file, a diff
    or a document opened from it appears on its right; the conversation stays
    next to the sidebar, at its place, and closing the file gives it the room
    back. A path the agent names opens there at its line.
66. One composer for a new task and for a reply: ↩ sends, ⇧↩ starts a line. A
    message sent while the agent works waits, can be taken back, and is sent
    when the agent is done even if another task is in view by then. ⌥⌘↩ stops
    the agent and sends it at once, the same key as Delta's. When the person
    stops the agent or its turn fails, what waited is theirs again, as in Delta.
67. ⌘T lists every open repository's tasks, ⇧⌘[ and ⇧⌘] step through them. An
    answer that was read leaves *Needs you* by itself, but its row stays where
    it is until the person opens another.
68. Steps show within half a second of the agent taking them, and a task
    opened before shows its steps at once.
69. Service start on a 3,300-file checkout: 6.8 s -> 5.1 s (medians of three
    alternating runs on a slow 4-core container). `codenib wiki` no longer
    reads the whole source between indexing and the service's own check, a
    repository's card reads its files under one inventory check instead of
    four, and counting languages takes 0.04 s instead of 0.3 s. A 128-file
    checkout stays at ~1.5 s.

70. A command stands on its own line in the conversation, coloured, with its
    exit status, and opens to what it printed; an edit shows its diff there
    (at once when it is short). Reads in a row stay one line.
71. A dropped connection says so while it lasts and leaves one quiet line.
    Claude Code retries by itself; when it gives up, CodeNib resumes its
    session after 5, 20 and 60 s. An answer that came with an error mark is
    shown as the answer, and a failed turn offers *Go on from here*.
72. The agent runs in the terminal's environment: the project's `.venv` (the
    main checkout's, for a worktree), never the app's own Python, and the
    proxy set in `.zshrc` or in Claude Code's settings, which its restricted
    mode leaves out.
73. A task just opened, and a repository just added, take what is typed next.

Items 70-73 were checked in Chromium on Linux with a stand-in agent, and the
reconnecting with Claude Code 2.1.355 against a local server that cuts its
replies. They have not been seen in the Mac app or beside Delta yet.

74. A message sent while Claude Code works on a change reaches it at its next
    step (`codenib/annotations/live_input.py`: its stdin stays open, and it
    prints each message back once it has it). The box says *Read at the next
    step*, then the words stand in the conversation where they were heard. One
    that comes as the turn ends is answered in the same run; one not heard
    because the run was stopped or failed goes back to its sender.

Item 74 was checked with Claude Code 2.1.355 against a local stand-in for its
API and in Chromium on Linux, not yet in the Mac app or beside Delta. Codex
runs as a one-shot command that reads its input once, so a message for it
still waits for the turn, as do slash commands and messages to a turn that
only plans.

75. A change starts from the checkout as it is: edits not committed, ignored
    files, installed packages and submodules (`codenib/annotations/workspace.py`),
    and Claude Code runs with the person's settings. Delta gives a new checkout
    what `.agents/prepare` makes and `.agents/linked` names; here nothing has
    to be written first. What the agent does to ignored files is in the review.
76. Words show as they are written, with an even pace; an agent asked to commit
    leaves its commits to be added to the branch.

77. Between messages the agent finds git as it left it, so "commit that"
    commits the turn before (`_resume` in `codenib/annotations/runner.py`).
    Its hooks run in a forked helper (`codenib/work/warm.py`).

Items 75 to 77 were checked with Claude Code 2.1.355 on click, cobra, express,
chalk, attrs, hexyl and date-fns and in Chromium on Linux, not yet in the Mac app or beside Delta.

78. A task is one page: the line to write on follows the last step, typing
    anywhere goes to it, and nothing is fixed below but a status bar.
79. What the agent read and ran between two edits is one line, "Read 4 files,
    ran 2 commands"; edits stay in view. A command says how long it took.
80. A new task is an empty page. The bar below it says where the task will run
    and changes it there: machine and repository, branch, Python, agent and
    model. A task's actions stand in the title bar, as in Delta. The Python chosen is kept for
    the repository (`codenib/annotations/person_env.py`).
81. A part of a change leads to the step that wrote it, as Agent Blame does,
    for a task's own change (`desktop/app/src/lib/wrote.ts`). Lines of merged
    work still lead to their commit, not to the conversation.
82. Greys and line widths followed Delta's own window on macOS, measured in
    pixels, until 2026-12-31. The ink and the hairlines are now the app's
    own, brighter and stronger, and every bar of the main column lies on the
    page's surface. The sidebar is still a step above the page, as Delta's
    is: a darker one and one level with the page were both tried and
    refused. Why is in [`desktop-look.md`](desktop-look.md). The nib, its
    blue and the `›` prompt stay ours.

83. The review shows one card per file, its name kept in sight. A file marked
    *Seen* (its box, or `v`) folds, and opens again if its change is edited.
84. ⌘↩ sends what is in the box to a new fork, which goes on from the
    conversation (`claude --resume … --fork-session`). Tried with Claude Code
    and Haiku: both forks knew a word said only in the first conversation, and
    neither changed the first task's files.
85. A task's cost counts each turn once. Claude Code reports a resumed
    session's cost from its start, and those totals were added up.
86. Each turn's last reply has a fork button: the fork gets the code and the
    conversation as they were there (`--resume-session-at`, and a ref that
    keeps the turn's commit). Tried twice with Claude Code and Haiku: the fork
    had the first turn's code and could tell only what was asked until then.
87. The review takes comments: a line's number opens a box under it, comments
    are kept on their lines (found again by the line's words when code moves)
    and go to the agent in one message.
88. The app starts the last shown repository's service as it opens, not once
    the window has loaded and asked for it. On GitHub's macOS machine the
    window asks 2.7 s after the start; with the API loading ahead (1027c308)
    a small repository was ready 4.4 s after the start, before this change.

89. A finished change no longer waits for tests its agent has just run. When
    the agent's last step on the final files was the project's own test
    command, over the tests near the change, and it passed, the task takes
    that run and says who ran it; in every other case CodeNib runs the tests
    as before. One suite with an uneven threading test had held a finished
    answer back for 2 min 45 s.
90. The right side belongs to the conversation, and is CodeNib's own rather
    than Delta's: what the change touches (uses of the edited functions, docs
    about that code, notes on it) and the repository's tree, marked where the
    agent read, edited or is working. The sidebar holds only tasks.
91. A file opened from a conversation lies over the right side at a width that
    can be dragged. The conversation is not laid out again, and coming back
    finds it where it was read to.
92. The new-task page and the task share one column, type and right side: a
    message stays where it was typed when it is sent (measured, under 1 px).
93. Startup lines are kept back unless a repository fails to open.
94. Notices about a checkout are one line under the title bar, with the rest
    folded or on hover, instead of bordered cards.
95. The agent's answer stands under the comment it answers, in the review. With
    several comments sent at once, each gets its own part of the reply; where
    the reply does not tell them apart, the comment links to the conversation.
96. The diff beside a conversation takes comments on its lines as the review
    does, answered in place.
97. A pane edge moves only the two panes it stands between. With a file open the
    docs and files used to push it, and the conversation gave way too.
98. A project with no Python environment has its tests run all the same: CodeNib
    makes one outside the repository from the test dependencies it declares.
    Tests that could not run say so in one grey line, with Run again.
99. A document's front matter is one line that opens, not a heading; rst source
    is coloured in the editor.

Items 78 to 83 were checked in Chromium on Linux, against one screenshot of an
empty thread in Delta on macOS and Delta's public screenshots and docs. The
same task has not been run in both side by side.

The window check never ran on macOS before 22 December: bash 3.2 stopped at
the script's first lines and the step still passed. Since then it passes in
WebKit on GitHub's macOS machines, and the built app opens there. Two faults
showed only there: the pickers in the bottom bar were as wide as their widest
choice, and "Changed so far" stayed empty for the whole first turn, because the
diff was written when a turn ended. A running task's change is now read from
its worktree, through a copy of the index, and decided on once it is done.

### Panes side by side (2026-12-23)

A file no longer lies over the conversation, and the docs and files no longer
lie over the file. This replaces the overlay described above. Each pane ends
where the next begins; in a small window the sidebar steps aside. Dragging an
edge on a conversation of 10,000 elements, measured in Chromium without a GPU:
one frame in twenty took 150 ms or more before, 50 ms after; an ordinary
conversation holds 60 frames a second. The gain comes from setting the width on
the panes' own frame instead of the document, and from laying out only the
steps near the window until the edge is let go.

A folder that holds only one folder shares its row, and files carry an icon for
what they are.

## Documents and navigation keep up (2026-12-23)

Neither is in Delta; both are what CodeNib knows that a chat does not.

- When a change ends, its documents are checked against it. One that still names
  a function, path or link the change took away says so beside the conversation
  ("still says discount"), and "Update the docs too" hands the agent the file and
  the lines. Only what certainly points at nothing is reported; a document that
  merely links to edited code keeps the quiet "may be stale".
  Tried with real Claude Code: a rename in two Python files left the README and
  one doc wrong; both were named as the task ended and right after one click.
- A name jumps at once after an edit (about 30 ms, by name). The exact answer
  follows in 14 s on CodeNib itself (about 1,000 Python files, 4 cores), down
  from 27 s: the update starts from the graph in memory. Not timed against
  Zed's language servers.
- The full rebuild after an edit runs at a low priority, waits for a longer pause
  where it is slow, and stops with the service instead of running on.

## Still to do

- While the agent works, ⌘↩ forks from its last whole turn, without what it is
  in the middle of. A fork starts after a turn's last reply, not after any step.
- Subagents are listed under their task and open from there (2026-12-27), but
  nothing can be written to one. In Delta a review runs in a subthread of its
  own.
- Files and the web page open as tabs, one at a time; Delta can split that
  area.
- The sidebar groups by project only; Delta also groups by time, state,
  owner or tag, and lists background terminals. There is no terminal in the
  window.
- Dropping a task into the box does not link it; in Delta it does.
- Cold start: the Python service still needs ~1.5 s (small checkout) to ~5 s
  (3,300 files) before notes, tasks and search answer; the window says what it
  waits for meanwhile. What is left is mostly the two full reads of the source,
  one to index and one to serve it.
- Very large files: only the rows near the screen are on the page now; what remains is DOM text against Delta's GPU-drawn text (no slow frames measured in WebKit).
- Sharing stays CodeNib's own model (peers over ssh, the person's own
  agent plans) rather than Delta's cloud.

## A long scroll, a pull, a large review (2026-12-23)

- Colour while scrolling: the editor now reads the whole file's grammar in
  small slices after opening it. In a fast scroll of 9k to 40k line files, 56
  to 82 of 90 frames had no colour before, none after (Chromium on Linux; not
  yet measured in the Mac window).
- A task that pulls: commits the agent brought in are listed apart from its own
  work, choose no tests, and still come along on merge.
- A review of 78 files (12k lines) opened in 4.9 s and now in 0.2 s: a file is
  drawn as it comes near the view.
- A dropped SSH connection opens again by itself on the same local port; the
  service on the host runs on meanwhile.

### Web pages, pictures and the running head (2026-12-23)

- Two files side by side is gone: the person who tried it had no use for it.
- The project's web page opens as a tab beside its thread, served from that
  thread's worktree by a command the person starts. An agent can take a picture
  of a page with the installed browser and look at it; the thread shows it.
- Delta marks each message on a rail at the right, with a card on hover. Here
  the question stays in one line over its answer while that is read, as a book
  repeats its chapter, and opens the list of all with what came of each.
- Not done: pages served on an SSH machine; the web page tab on a real Mac.

### One set of file tools, files in a message, changed files (2026-12-24)

- Search, who wrote each line, comments and the menu sit in the file's own tab
  row, for documents as for code. A document has one more: read it, or its source.
- Who wrote each line has its own mark, a person beside lines, not Delta's
  fingerprint. As in Delta, it is shown at the cursor's line and in the blame
  column only. The line in the margin beside agents' code is gone (2026-12-27):
  a file had it or not by who wrote it, which read as a fault of the editor.
- One paperclip takes pictures and any other file, in the same place on a new
  thread and in a later message; paste and drop work as before.
- The web page is no browser in the title bar: ⌘K or a local address in the
  conversation opens it.
- Delta's public pictures show no list of changed files: diffs stand in the
  conversation, totals in the footer. Ours keeps the list, one row per folder
  however deep, names cut in the middle only when nothing else can give way.

### Opening a project (2026-12-24)

- One line opens a project from this Mac, GitHub or another machine; what is
  chosen opens at once. It is the first page too, not a page with a button.
  Return opens a pasted address before GitHub has answered; a path may start
  with `~/`.
- Nothing about indexes is asked. A first open no longer waits for search: our
  own repository (2,000 files) opened in 47 s and now in 12 s; search follows,
  then the symbol graph, both in the background.

### Why this code (2026-12-24)

- Delta's blame opens the message behind a line. Ours answers the question a
  person has before changing it, in one card on the selected lines (⌘Y): what
  was asked for when they were written, in the person's words; what uses the
  definition; which documents describe it, and which are older than the code.
- What it cannot tell it says: uses found by name are marked so, and with
  several definitions of one name none is listed until the index is built.

### A long conversation (2026-12-24)

- Delta draws its threads natively, so a key costs the same however long the
  thread is. Ours drew every step again at each key. In a conversation of 80
  questions and 890 steps, on the Linux machine the checks run on, a key took
  263 ms in WebKitGTK and takes 19; in Chromium 152 and 8.
- A step that comes while the agent works kept the page busy for 320 ms and now
  for 65; opening that conversation from the sidebar took about 850 ms and now
  400 (Chromium). Not measured on a Mac, nor in Delta itself.
- The end stays in sight when a turn finishes. WebKit, unlike Chromium, does not
  hold the page in place, so the box used to slip out of the Mac window.
- Next: open a long conversation at its end first, and the rest as it is read.

### What a subagent did (2026-12-24)

- Work handed to a subagent is one line in the conversation: its name, what it
  is doing or did, how long it took. It opens over the conversation with the
  request it was given, each step with its output and diff, and its answer; a
  subagent's own subagents open the same way. Esc goes back to the same place
  and does not stop the agent.
- Its steps are kept in the thread's own log, so they are there afterwards.
  Threads run before this have the line but no steps.
- Codex's subagents used to print into the conversation as if the agent itself
  spoke; their steps now stay with them.
- Not done: writing to a subagent; the thread's agent passes words on.
- The checks now fail when a pane was scrolled sideways by the browser. The
  status bar was too wide for its row, and typing pushed the whole page left.

### Long conversations, again (2026-12-26)

- From 150 steps on, only the steps near the window are laid out. In a thread
  of 150 questions and 4,500 steps (Chromium, no GPU), opening took 3.1 s and
  takes 1.1; a change of the window's width 1,013 ms and now about 170. A
  key costs what it did, 20 to 30 ms.
- The heights of the steps out of sight are measured before they come near,
  since WebKit does not hold the page in place when one turns out taller.
- Not measured on a Mac, nor in Delta.
- Left: the first drawing of all steps, about 0.6 s of that opening.

### Updates (2026-12-26)

- The app takes new versions by itself, as Delta does: one line in the sidebar,
  a click to download, a click to restart. It says first how many tasks a
  restart would stop.
- Tried so far on Linux with a stand-in, and by unit tests. The check of the
  signature runs in the signed macOS build; a whole update needs a release.

### A character of our own (2026-12-27)

- **Kept promises, tried and not built.** The idea: draw rules from what the
  person asked for, and warn when a later change breaks one. The bar was set
  before the run: 80% of warnings right, and at least five real breaks. On this
  branch's own 114 commits, 285 rules gave five warnings: one real, one meant,
  three wrong (two judges, blind to each other, agreed on all). It also missed
  a break we knew of. The one real break is fixed.
- **Time machine** (⇧⌘H). Our own 120 commits, 365 files and about 195,000
  lines load in 0.7 s and play at 60 frames a second (Chromium on Linux, not
  measured on a Mac). A test plays every step forward and compares it with git.
- **Review by behaviour.** Tried with Claude Code on four of our own commits:
  10 to 29 s and $0.03 to $0.26 each. It found a limit lowered from 340 to 320
  pixels that the commit did not mention. What was *asked for* is the model's
  judgement; the lines it was not given are counted by us.
- **Design rules** are in `desktop/DESIGN.md`, and `design-check.py` refuses
  gradients, glows, side bars, stray sizes and raw colours. Delta was not
  opened again for this round. The look itself, and the sheet a round on it
  is scored against, are in [`desktop-look.md`](desktop-look.md).
- **The words beside the code** (time machine, second round). The first round
  replayed git alone: long files were left out, and a file a commit had not
  touched showed nothing. Now every changed file is listed, a chosen file shows
  each of its own changes, and sessions stand on the timeline. On this branch,
  162 requests of one session account for 79 of 120 commits, read in 1.3 s; the
  rest came from other sessions and are left without a request.
- **Answers go back by comment, not by line.** Items 87 and 95 matched the reply
  to the comments by file and line number. A removed line has none, so its
  answer landed under the added line beside it. A comment is now a note in
  `.codenib/notes/` with an id; the agent opens each answer with the comment's
  mark (`[c:XXXXXX]`), and the answer is saved as that note's reply. The marks
  do not show in the conversation. A reply without one is not guessed at.
- **TypeScript and Rust exact.** Our own repository (355 TypeScript and
  JavaScript files, 14 Rust) takes 39 s and 15 s in the background on Linux.
  Of 300 sampled names in each, every use missed in TypeScript was a string or
  another thing of the same name; Rust misses the 40-odd commands named only in
  Tauri's `generate_handler!` macro. One config for the whole repository, as
  before, had found 11 of the 156 uses of `useStore`.

### On another machine, and while one waits (2026-12-27)

Prompted by a person trying the app with a project over SSH: files stayed on
"Reading", states came late, and herdr felt faster.

- **Where the time went.** Mostly not the network. The project map checked the
  whole repository before and after each file it looked at, and held the only
  interpreter for over nine minutes on 3,462 files. The file list waited for
  the pages behind each file, and a thread's state for the check of the
  documents. Every request also opened a new connection.
- **Measured** in Chromium over a simulated link (80 ms round trip, 50 Mbit/s)
  with that repository just opened, before and after: the file list more than
  75 s and 1.4 s; a document 7.0 s and 2.4 s; a step reaches the window 0.1 to
  0.6 s after it was logged. The version before never showed one in that run.
  From sending a task to its first step takes 17 s in that worst case, since
  the project is still being read; about 2 s of it is preparing the worktree.
- **While one waits.** The last line names what the agent does, taken from what
  Claude Code streams, with time and tokens. Delta shows thinking as blocks to
  unfold; we show the state, and the text where the agent sends it.
- **Subagents** stand under their thread in the sidebar, nested as they were
  started, as Delta's subthreads do. At most eight are listed besides those at
  work, and only while the thread works, waits for the person or is open.
- Delta has no hosts over SSH to compare with. herdr sends a terminal's output
  as it comes, which stays the lower bound.
- Not measured on a Mac or over a real network, nor with a real agent.

### Lost connections (2026-12-28)

Prompted by a person who saw "Connection lost" many times on a Mac.

- **Two causes.** Overnight the Mac slept, and each short wake cut the agent's
  connection to the model: about 20 lines in four hours, each within a second of
  a wake in the Mac's power log. Awake, a connection dropped now and then and
  the first new try, half a second later, got through. Why those drop is not
  known; the network was fine when looked at.
- **What was wrong here.** Nothing kept the Mac awake. A drop of half a second
  was told like an outage, and the line stayed, spinner and all, until the
  agent's next step, also while it was thinking again.
- **Now.** The Mac stays awake while an agent works on it, as Delta does by
  default (*Keep Computer Awake*). Delta has a switch in its settings and stops
  when its last window closes; we have an environment variable, and stop with
  the agent. A drop the first new try mends is not told; a longer one is, until
  the agent goes on. A sleep is called one.
- **On another machine**, the app asks the host for an answer right after a
  wake and opens a dead connection again, instead of waiting for SSH to notice.
- Not yet seen on a Mac: a night with the new version.

### Choosing the project and the machine (2026-12-28)

Prompted by a person asking how a GitHub project gets onto another machine than
the Mac, and for a chooser like the one Claude Code starts with.

- **Two picks, not one.** The bar under a new thread had one menu with every
  checkout under its machine. It now has the project, listed once, and beside it
  the machine. Claude Code asks the same two things; Delta has no machines.
- **Nothing happens on a pick.** The project goes to the machine on send, and
  what was written follows by itself, so a wrong pick costs nothing.
- **A host uses its own access.** When it has none, this Mac sends its commits
  over SSH. No sign-in travels.
- Not a third pick for a cloud: CodeNib has none, and a host is that.
- **The project from wherever it is.** The bar's list finds what *Open a
  project* finds, and *Start from scratch* makes an empty one. Delta starts a
  thread in a folder that is open already; here the words may come first and the
  folder after them. A folder opens on the pick, since there is nothing to put
  anywhere.
- **A project still to come has its own row.** The unsent thread stands in the
  sidebar under the name it will have, and no page shows the docs and files of
  the project it was begun in.
- **One list for a project (2026-12-29).** Its threads from every machine stand
  under one row, in the order they had: what works or waits first. A person
  looks for what they asked for, not for where it runs, so the machine is a
  quiet word at the end of the row. This Mac goes unsaid, unless the thread came
  back from another machine and stands under one there. Delta lists a project's
  threads under one row too, all from the same computer.
  A row stands three steps in at most: work that goes back and forth more often
  than that stays listed, level with the last step.
- **The other machines come up with the project.** The list would otherwise mix
  what is so with what was so when the app closed. One that does not answer is
  left alone, and its rows stay as last seen.
- **An origin counts for the server it reaches.** `git@github-work:a/b` is
  github.com's `a/b` when that machine's SSH says so. Projects saved before are
  looked at again when the app opens.
- Not tried on a Mac, nor with a real agent on a host.

### How data moves in kernel code (2026-12-29)

Prompted by a person asking what an ADE for systems work has that a plain one
does not. Nothing seen of Delta so far treats kernel code apart from other code;
it was not opened again for this.

- **The memory stands beside the line.** The review draws how far each line
  goes, from `threadgroup` or `shared` to `device` or `global`, and names the
  line that had the same element first. The words are the source's own.
- **Only what the source shows.** No times, no hit rates and no "bottleneck":
  nothing was measured. What could not be followed is said too, by function
  under the conversation and by line in the review, so that no silence reads as
  "no memory here".
- **The list stays when a line of it opens.** It moves with the conversation to
  the left of the file, at the same height, so its rows can be gone through one
  after the other.
- **One width for a file's marks**, so that they stand in line from one hunk to
  the next.
- Not tried on a Mac, nor beside a measured run. A profiler's counters per line
  would go on the same marks.

### A view of our own: the data path (2026-12-29)

Prompted by a look at t3code 0.1.18 beside CodeNib, and by the choice to build a
research prototype around one claim: for kernel work, the window should show
where the chip holds the kernel up, at which lines, version beside version.

- **Delta has nothing here, and neither has t3code.** Both manage agents for
  any software. Neither knows what a kernel, a chip or a measurement is.
- **Now.** (Taken out of the window on 2026-12-31, see the end of this
  note.) A Data path screen reads measurements kept with the code
  (`measurements/*.json`): each chip's path with how full each part was, the
  fullest marked, the lines that load it, and each version against the one it
  came from. A version in a task's worktree stands beside the others before it
  is merged. A thread can be started from a part. The first page of a project
  lists where each chip is held up. CodeNib does not measure; it reads.
- **A number for the claim.** `codenib/eval/experiments/data_path` starts a
  thread through the service's own routes, with and without what the screen
  would write into it, and measures the kernel again in the agent's worktree.
  Three small cases so far. Checked with a stand-in agent only: no model has
  run it, so there is no result yet.
- **Not built.** Reading a profiler's own output (Instruments, Nsight,
  `perf`); a diagram of a real chip instead of a row of parts; anything on a
  GPU server over SSH.

Along with it, from the same look:

- A failed command or failed tests are said in the thread's state line and at
  the head of the review, in red, until a later command passes.
- What uses the changed code is listed once in a thread, and on the review.
- The line field is drawn larger when there are few files and says what its
  strokes are.
- A thread's title bar has Review, Merge and one *More* menu with words, in
  place of five icons.
- The first page lists the threads that wait for the person.
- The bar under the box reads "Default model · Default effort".
- A thread whose first line is long, or the same as another's, is named by the
  agent in a few words (its smallest model; `CODENIB_THREAD_TITLES=0` to stop).
- Crew was made an experiment, off until turned on from the palette: in the one
  test it solved fewer tasks than a single agent. Removed on 2026-12-31.

**Decided for the prototype (2026-12-29):** no further work on signing,
updates, SSH hosts, accounts, more kinds of agent, or matching t3code's
breadth (phone, other code hosts, terminal) until the data path claim has a
number. What exists stays as it is.

### A lens: the size sweep (2026-12-29)

The person's point: the code does not show where the hardware holds a kernel
up, so the app needs lenses. The first one needs nothing from the chip's maker.

- **What it does.** Runs a Metal kernel on the Mac's GPU over picture sizes
  from 64 to 8192 a side, with a plain copy beside it, and reads the GPU's own
  time for each. The screen draws a pixel's cost against the data worked on and
  says where it steps up, how the kernel stands beside the copy on each side,
  and whether a version is faster than its parent beyond the runs' own spread.
- **Measured on an Apple M6** (24 GB, macOS 27.0), the example blur: cheapest
  at 8 MB of data (0.088 ns a pixel); about 2.2 times as dear from 64 MB on.
  Below the step the blur takes 1.7 times as long as a copy; past it, as long
  as a copy. Reading each texel once instead of twice changed nothing at any
  size. None of this can be read from the kernel's code.
- **A trap found on the way.** The first sweep ran small pictures many times in
  one go and large ones once. A single short run was timed at two to three times
  the cost of the same picture run many times, so sizes were not comparable.
  Every size is now timed over as many pixels.
- **Not known.** Why the step is where it is: Apple does not publish the GPU's
  cache sizes, and the sweep was run once, on one Mac. Only kernels of the form
  read-one-picture, write-one-picture are swept. The Python wrapper and the
  button were checked on Linux, where they refuse; the Swift program was run on
  the Mac by hand.
- **Delta and t3code** have nothing that runs a kernel.

### An agent's request in the box's place (2026-12-30)

Prompted by reading how Lody (an open-source app for running agents) sets its
permission requests. Delta answers them in the thread; it was not opened again
for this.

- **It stands where the reply is written.** As a card in the conversation it
  scrolled away, while the box under it went on saying that the agent works. It
  is the last line now, and stays at the page's foot while one reads further up.
- **No answer by accident.** ↩ does nothing until an arrow or Tab has chosen an
  answer, so one meant for a message never says yes. It does not take the keys
  from a box with words in it, a menu or a dialog.
- **Esc says no to the one request** instead of stopping the agent; the square
  beside the answers stops it.
- **One at a time**, with "1 of 2", where each used to have its own card.
- Taken away: the card's border and the box that could not be used meanwhile.
- Not tried on a Mac, nor with a real agent.

### Making a kernel faster (2026-12-30)

The aim: from "why is it slow" to "which version stays" without leaving the
window, and quicker than a terminal with a profiler. Delta has nothing for it.

- **The loop.** The agent writes down once how the kernel is called. CodeNib
  runs it, says how much is computing and how much is waiting for memory, and on
  which lines; then it measures each version against the code before and against
  the best so far. A line can be pointed at, a version kept from the sheet.
- **Against a terminal.** SciPy's `cdist_euclidean` on 1,000 by 1,000 points of
  64 columns, one thread of a shared Intel Xeon, the same words to the same
  agent (Claude Code), one after the other:

  | | The window, twice | The terminal, once |
  | --- | --- | --- |
  | To the end | 5 min 12 s, 4 min 5 s | 13 min 34 s |
  | Time saved in the end | 82%, 79% | 85% |
  | Cost | $1.83, $1.29 | $4.77 |
  | One more idea, afterwards | 39 s, its verdict after 25 s | 44 s |

- **What that shows.** The time won is at the start: in the terminal the agent
  first writes its own benchmark, answer check and profile. Once it has them, one
  more idea takes as long as here. The terminal's version was also a little
  better. What the window adds from then on is that the numbers are not the
  agent's own, and that every version stays on one sheet.
- **A kernel that waits for memory.** A 2048 by 2048 transpose: the sheet said
  81% waiting after 22 s, and an 89% saving stood after 83 s.
- **What was wrong at first.** Two good versions were compared by their savings
  over the old code, which a noisy machine moves by more than they differ. They
  now run side by side.
- **On an H100.** A row softmax, 4,096 by 4,096, measured by the program itself
  and not through the window, twice. *Kept on the chip* reads each row once and
  works on it in the chip's own memory; *stored early* writes the exponentials
  to the output first.

  | | NVIDIA H100, two runs |
  | --- | --- |
  | Before | 0.086, 0.094 ms |
  | Of it, waiting for memory | 32%, 42% |
  | Kept on the chip | 15.3%, 17.4% saved |
  | Stored early | no gain |
  | Moving the data once | 0.081 ms |

  Kept on the chip, the H100's kernel takes 0.079 to 0.081 ms, as long as moving
  its data once, so little is left to win. From the source to why it is slow, by
  line, took 21 and 30 s, and a version's verdict 18 to 32 s. The first run
  shared the GPU with someone's training.
- **What the GPU showed to be wrong.** The kernel waited for memory 32% of its
  time and its lines about 70% of theirs. The lines' figure was the GPU's own
  stall reasons, which count threads that wait while others work. Every line is
  now measured the way the whole is.
- **On an M6, against a terminal.** The same words to the same agent and model
  for the same softmax, twice each, every run in a fresh copy. *Really saved* is
  measured afterwards by one program for all of them, two rounds each.

  | | The window | The terminal |
  | --- | --- | --- |
  | Why it is slow, before any edit | after 19 s, 38 s | not told |
  | First version timed, its answer right | 5 min 22 s, 1 min 15 s | 3 min 37 s, 4 min 3 s |
  | To the end | 7 min 15 s, 4 min 44 s | 5 min 2 s, 9 min 21 s |
  | Of it, lost to dead connections | not known, 2 min 5 s | 1 min 24 s, 3 min 55 s |
  | Cost | $0.58, $0.63 | $0.56, $0.48 |
  | Ideas tried and judged | 4, 3 | 1, 1 |
  | Really saved | 6%, 8% | 7%, 6% |
  | What was said | 6 to 7%, 8% | no gain, 10% |

- **What that shows.** Not a faster way: the times overlap, the cost is the same,
  and so is the kernel in the end. What differs is what one knows. In one of two
  terminal runs the agent's own benchmark could not tell a gain of 7% from noise;
  it said the version was no faster and offered to take it back. The window's
  words were right both times. One small kernel, with little to win (moving the
  data takes 0.8 of 0.95 ms).
- **What was in the way.** Most of a run is the agent thinking and writing, not
  measuring. In the second window run the version that stayed was the first one,
  and the person had to wait three and a half minutes more to keep it. *Keep* is
  there now as soon as a version was measured, and ends the agent's turn. With a
  real agent, on the same softmax and once: the code before was timed after 26 s,
  a version that saves 6% after 98 s, *Keep* was asked for then, and the version
  was the change after 1 min 59 s. Judged again it saves 5.9% and 6.6%.
- **The first run in the window was wrong.** It ended on "31% saved" for a version
  that is 6 to 7% slower.
- **The clock was wrong on a Mac.** To keep the GPU from slowing down,
  something runs right before the kernel. It was not waited for, and a Mac's GPU
  ran both at once: the kernel read 2.0 ms where it takes 0.95 ms. Versions that
  spare memory looked good because they shared it better, and the agent followed.
  A benchmark the agent wrote for itself in a terminal showed the mistake.
- **And too short.** Woken for 2 ms, an M6 computes at two thirds of its speed in
  one process and at all of it in the next, so the same code waited for memory
  0% or 54% of its time. After 8 ms the same code says 48% and 49%.
- **What to take from it.** Taking turns, new data and many repeats do not catch
  a clock that is wrong for both sides. Each kind of chip needs its times held
  against a benchmark written apart from this one before its verdicts are shown
  to anyone. That is done for the M6 now (0.93 to 0.97 ms here, 0.94 to 1.00 ms
  there). On the H100 an earlier, separate program agreed on which version wins,
  with 11.6% saved.
- **Another size, another answer (2026-12-31).** A version was timed at one size
  only. A faster one now takes turns with the code before at up to three of the
  launch's other sizes, and its row says where it is slower. On an M6, with a
  softmax changed so that it takes extra passes over long rows:

  | Numbers a row | Two extra passes | One extra pass |
  | --- | --- | --- |
  | 2,048 | no loss told, twice | no loss told, twice |
  | 4,096, the real size | 6.3% saved | 9.1% saved |
  | 8,192 | no loss told, twice | no loss told, twice |
  | 16,384 | 26% and 27% longer | 7.6% longer in one of two rounds |

  The same code against itself was never called slower, in 12 rounds. A size
  took 4 to 10 s where nothing was found and 19 s where a loss was.
- **One reading is not a finding.** This began with a reading of the separate
  benchmark that put the kept softmax at 15% slower with 8,192 numbers a row. It
  is not: that benchmark times one version and then the other, and at that size
  tells the same code from itself by up to 19%. A benchmark is held against
  identical code before its numbers are believed.
- **Small gains were missed.** Of two rounds on the terminal's version one said
  5.9% faster, 12 of 12 turns; the other gave up after 7 turns, two of them
  lost. A version may now lose three turns of eighteen. In a simulation with
  bursts of noise that finds a gain of 6% in 93 of 100 rounds instead of 74, and
  calls no gain a gain no more often than before (under 1 in 150).
- **A harder kernel, and the terminal won (2026-12-31).** The force on 65,536
  atoms from their neighbour lists, on an M6: 5.6 million reads out of order, and
  16 sines and cosines for each. The same model and sentence, two runs each, one
  at a time. In the window the agent's work was ended with a real click on *Keep*,
  by a rule set before: on the best version, once a later one did not beat it. In
  the terminal the agent went on until it was done. One program judged all four,
  twice, and every answer was right.

  | | In the window | In a terminal |
  | --- | --- | --- |
  | Until a version was in | 3 min 22 s, 3 min 47 s | 4 min 31 s, 12 min 51 s |
  | Lost connections in that | none seen | 4, 6 |
  | Really saved | 4%, 7% | 6%, 18% |

  The window was quicker to a version and further from the best one. Part of that
  is the rule: it stops at the first idea that brings nothing.
- **Why it lost: the sheet pointed the wrong way.** It said 0% waiting for memory,
  and the agent wrote "almost all of it is computing" and tuned the sines. Both
  agents in the terminal timed the kernel without its arithmetic: over 90% of the
  time was left. The one that found 18% read four neighbours at a time. Moving the
  data close by does not make reads out of order cheap, so nothing went away in
  our run and the sheet called that computing. And our `try` refused the
  experiment that tells the two apart, because its answer is wrong. Now `probe`
  times such a kernel beside the code before and puts the code back, the guide
  asks for it before the first idea, and the sheet says "does not wait for
  memory", not "computes all of the time".
- **With `probe` the reason was right and the result was not (2026-12-31).** One
  more run in the window, nothing clicked, to the agent's own end after 5 min
  3 s. It ran the experiment first, said that 89% of the time is reading, and
  tried another way to read, which brought nothing. It kept better arithmetic
  and saved 5%. Then it took the time of the reads alone, 0.76 ms, for the least
  the kernel could take, and stopped. It is not: the terminal's version reads
  four neighbours at a time and takes 0.71 ms, where the plain reads alone took
  0.82 ms beside it. Our words had said what is left "no better arithmetic can
  save" and not that it is no floor. They do now. Not tried again since, so an
  agent in the window has not found the 18%.
- **Not shown.** That the window is the quicker way on a GPU. Nothing here was
  timed against Nsight: on the server at hand another person's work holds the
  only GPU. On a Mac the lines stay unknown.

### Read beside Obelisk (2026-12-30)

Obelisk (tommy0103/obelisk, read at c88518e, not run) is an archive of agent
sessions with a reader on top. Its views are thinly linked (no way from a file
to the sessions that touched it; a recap's evidence is not shown) and it has
no view of the code. Its reader is the careful part.

- **Taken:** a printout is read for its shape. Rows of the same fields are a
  table, one object a list of fields, long text keeps its two ends with the
  middle a click away, and "As printed" is always there. A sweep's few numbers
  stand large above its sentences and count to their new value when the
  version changes.
- **Already here, found on reading our own code:** the line being read stays
  put while the thread grows; a jump from a line of code lands on the step
  that wrote it and marks it.
- **Not taken:** the glow and grain of its backdrop (against `DESIGN.md`), the
  recap cards, the archive of many agents.
- **Taken too:** the start page says what happened in the project's threads
  in the last seven days, in one sentence.
- **Still to take:** saying why threads are put away in the sidebar.

### Apple's own tools, on the person's Mac (2026-12-30)

Looked up on the Mac, read-only: only the Command Line Tools are installed.
There is no Xcode, so no Metal debugger, no Instruments and no `xctrace`, and
no offline `metal` compiler; `powermetrics` (needs an administrator) and
`sample` are there. The size sweep is the one lens that runs on this Mac as it
stands. Reading an Instruments trace would need Xcode installed first.

### The sweep as an instrument (2026-12-30)

- **Drawn as it is measured.** The sweep program says each point as it has it;
  the service keeps the sweep under way and the window asks for it every 300
  ms. The sizes to come are ticks on the axis. No finding is stated before
  the last point.
- **A range picked by a drag.** The readings and a row for each size follow
  the range; a press without a drag lets go of it.
- **Checked** with a stand-in that says a recorded sweep point by point
  (`tools/stub-sweep.py`, through `CODENIB_SWEEP_PROGRAM`), in Chromium. The
  Metal program's own telling of points has not been run on a Mac yet.

### Direction chosen: a precise instrument (2026-12-30)

The person chose, of four looks, "精密仪器": near-black, hairlines, large mono
readings, dense, short motion, nothing against `DESIGN.md`. Each round on the
Data path screen is scored by me against one sheet and sent with a screenshot;
the person has the last word.

| Of 100 | Before | Round 1 |
|---|---|---|
| What was measured comes first (15) | 5 | 13 |
| One thing leads the screen (15) | 8 | 12 |
| Density and alignment (15) | 9 | 11 |
| Reads like an instrument: axes, units, readouts (15) | 9 | 12 |
| Hover, range, live, keys (15) | 10 | 13 |
| Type and colour kept to the rules (10) | 8 | 8 |
| Motion only on change (5) | 4 | 4 |
| Says what is not known (10) | 8 | 9 |
| **Sum** | **61** | **82** |

Round 1: the measured sweep stands above the hand-written path; its readings
are a row above the plot; the plot is taller, with a line at each size, a mark
at each point measured and a crosshair read off both axes; arrows move the
mark and Shift+arrow picks a range.

Round 2 (87: 13, 13, 13, 13, 13, 9, 4, 9): the versions are a table with
their numbers in line (cheapest, what each came from, faster or not below and
past the step, how far the runs lie apart); beside a sweep the path's numbers
are a size smaller and say who reported them. Screenshots for a person are
taken at twice the sharpness (`SCALE=2`).

Round 3 (2026-12-31, 90: 14, 13, 13, 14, 13, 9, 4, 10), on two screens. The
person asked for the best instrument for an agent at work: useful, striking,
of one piece with the rest.

- **In a thread**, the sheet of a kernel's versions has a chart: a column for
  each version, a dot for each timed turn, the best so far as a line that steps
  down, the least the chip could take, and the share waiting for memory below.
  It fills while the agent works. Three readings above it are of the version
  being timed or pointed at.
- **On the System ADE board**, each version has a small bar for every size, a
  size pointed at is marked in all charts, and the changed code has its colours
  (it was the one place that drew code without the app's highlighter).
- **"Inconclusive" said two things.** Of 17 sizes of a kernel compared with
  itself 16 were measured to be the same and one was not settled, and all 17
  read "inconclusive". They are *even* and *unclear* now.
- **What went wrong on the way.** A floor a thousand times below the versions
  flattened the chart, so one more than twelve times below is named at the foot
  and not drawn to scale. The list of versions was kept by its names, and stood
  still while a run was measured; it is kept by the measurements now.
- **Not shown.** The board was looked at with recorded H100 numbers and a run
  played back, never with an agent on a GPU. The thread was driven by a
  stand-in agent; what it tried was compiled and timed for real, on a CPU.

Left: the size sweep names its lines only in a list and loses its reading when
the pointer leaves; the older view of kernel pairs still says "inconclusive";
the page's title and count still speak of the reported path and not of
what was measured; the light scheme was not looked at; nothing was seen in
WebKit or on the Mac, and WebKit is not installed where this was checked.

### No screen of its own for kernel readings (2026-12-31)

The person, shown that the System ADE was a page apart from threads and that it
drew recorded files no thread had measured: it should not be a place of its
own, such recorded readings are not to appear, and the app is to be cut from
that screen now.

- **Gone from the window.** The first page lists no measurement files, ⌘K has
  no entry for them, and the Data path screen with its System ADE board is
  mounted nowhere. Its size sweep went with it, until a thread can run one.
- **What a thread shows instead.** What that thread measured, at the end of its
  conversation. A thread whose agent works in a search of a measuring service
  on another machine shows that search, under the name of who measured it
  ([measuring-service.md](measuring-service.md)).
- **Delta and t3code** have neither. The difference to them is now in the
  thread, where they have a conversation and nothing measured.
- **Still there.** The board's parts and the recorded runs of
  `desktop/examples/transpose`: `ade-check.mjs` draws the board from them, and
  codenib.ai shows it as an example on recorded runs.
- **Not seen.** A real measuring service and a real agent: both were stand-ins
  in the checks.

The reasons and what is open are in
[kernel-instrument.md](kernel-instrument.md).
