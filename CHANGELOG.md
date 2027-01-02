<!--
SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Changelog

All notable user-facing changes are recorded here. CodeNib follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Plan work on a board in the Mac app. It takes the Inbox's place and keeps its
  list as a second tab. Write cards, drag one to *In progress* to start its agent,
  and see each thread move to *Review* and *Done*. Edits to your docs and GitHub
  replies wait in *Review* too, each with a coloured sign. A card whose agent
  changes no file ends as an answer.
  A card can say which files the change may touch and which command has to pass;
  CodeNib checks both and marks a change that breaks them. See
  [The board](desktop/README.md#the-board).
- See every project on one board, or one project on its own, whether or not it is
  open. Archive any thread to take it off the board and the sidebar: one that is at work
  is stopped first. *Archived* lists them, to be restored or carried on.
- Have a card done in two or three versions, each by the agent and model you
  choose, from the same files. Compare them side by side, with those that failed
  the check folded away, and open a pull request with the one you pick, or merge
  it; the others can be brought back. Drag the card back to *In progress* to ask
  more of them, or to have the task done again.
- When all versions of a card are done, one more agent compares them: what they do
  differently, where the result differs, and what only one of them handles. It is
  not told who made which, and the picking stays with you. Choose the agent, or
  switch it off, on the card or in *Accounts*. Answers are compared the same way.
- CodeNib runs the `test` script of `package.json` after a change to a JavaScript
  or TypeScript project, as it runs pytest, `go test` and `cargo test`. A change
  that no test was run on says *Not verified* in its review.
- Threads in the Mac app can run on Google's Antigravity (`agy`), beside Claude
  Code and Codex: pick it under a new thread, or hand a thread over to it. It
  uses your own sign-in, takes messages while it works, and can plan first or
  ask before it acts. On a Mac it runs inside a sandbox that keeps what it
  writes in the thread's worktree.
- `codenib threads page LINK` writes a pull request or an issue as one HTML file
  to send to someone who was not there: where it stands, why, what fails, the
  change with each review comment under its line, and what was said. The file
  needs no account, runs no script and loads nothing.
- *Pull request* on a change in the Mac app first shows the title and the
  description, to read and correct. The branch is pushed once you confirm. For a
  change that has its pull request already, it says which one the push updates.
  When the agent left no description, one is written while the window is open,
  in the repository's own template; what you type meanwhile stays.
- Make a kernel faster in a thread (C, C++, CUDA or Metal). CodeNib measures why
  it is slow, on which lines, and how little it could take; what it still takes
  with a part of it left out, as an experiment of the agent's; then each version
  the agent tries, against the code before and with its answer checked. Point at
  a line to say what to try there, and keep the version you want, also while the
  agent is still at work. A faster version is timed at other sizes too, and says
  where it is slower. A chart fills while the agent works: every turn that is
  timed, the best time so far, the least the kernel could take, and how much of
  the time waits for memory. See
  [Make a kernel faster](desktop/README.md#make-a-kernel-faster).
- CUDA, Metal and OpenCL words such as `__shared__` and `threadgroup` are
  coloured everywhere in the Mac app.
- Threads in the Mac app can be renamed: right-click one in the sidebar, or
  *Go > Rename Task…*. An empty name goes back to the words it began with.
- Claude Code can run a workflow in a thread of the Mac app: a script of its own
  that starts agents in phases. The thread shows the phase, how many agents are
  at work and what each of them does, and in Manual mode you read the script
  before it starts. See
  [Several agents on one goal](desktop/README.md#several-agents-on-one-goal).
- *Ask CodeNib* in the Mac app: say what you want done, in which project and by
  whom, and CodeNib starts the threads in your projects, follows them, hands
  work from Claude Code to Codex or back, and reports. It cannot merge a change,
  allow a permission or agree to a plan.
- `codenib app` does the same from a terminal, and `codenib app mcp` gives it to
  any agent as MCP tools: open a project, start, read, message, hand over and
  stop threads.
- A new thread in the Mac app can run on another machine: under its box is a
  machine to choose beside the project. If the project is not on that SSH host
  yet, sending puts it there first and the thread starts by itself. The host
  clones with its own access, or gets this Mac's copy over SSH when it has none;
  your GitHub sign-in stays on the Mac. *Open a project*, also as the first
  page, names the machine it opens on: a folder, a GitHub project, a new one or
  one you have already can go to a host from there.
- The project of a new thread in the Mac app is chosen under its box, from
  wherever it is: the ones in CodeNib, your GitHub repositories, a pasted
  address, a folder here or on a host. *Start from scratch* makes a new, empty
  one. A GitHub project, or a new one, is put on the chosen machine when you
  send, and what you wrote goes along.
- A project that is on several machines stands in the Mac app's sidebar once,
  with its threads from all of them in one list. A thread that is not on this
  Mac says which machine it is on.
- A resting thread can go on with the other agent, chosen in the bar below it.
  It works in the same files and is told what it has not heard; each agent
  keeps its own session for when it comes back.
- The Mac app plays back how a project came to be (⇧⌘H, or *Time machine* in
  ⌘K, or its icon in the title bar). Every line of the code is a stroke, bright
  when it is written and cooling as other work follows. The Claude Code and Codex
  sessions on this machine stand on the same timeline: each commit shows what
  you asked for, what the agent answered and every file it changed, matched by
  the lines the agent wrote. A file can be followed by itself through each of
  its changes. It covers the last 120 commits.
- *Why*, *Used in* and going to a definition are exact in TypeScript, JavaScript
  and Rust in the Mac app, as they were in Python, also where the code sits in
  folders of the repository: each `tsconfig.json`, `jsconfig.json` and Cargo
  workspace is indexed with its own settings. TypeScript needs Node.js, Rust
  needs rust-analyzer; without them names are matched, and marked so. In Rust,
  uses inside a procedural macro are not seen.
- `codenib index --read-only` builds the symbol graph without installing the
  project's packages or running its build scripts. `codenib wiki` and the Mac
  app now open a project that way. C and C++ have no graph without a build,
  which runs in a copy.
- A change can be reviewed by what the program does now (*What it does* on the
  review page): the thread's agent tells each behaviour, what it was before and
  whether you had asked for it, with the code under each. What no behaviour
  covers is counted and named. It is one more question to the agent and counts
  against your plan.
- Repository memory hands an agent the past sessions and commits about the code
  its task names, when the task arrives and when it opens that code. Sessions
  come from Claude Code's own transcripts for every worktree of the
  repository, matched by the functions, classes, constants and files they
  name, and quoted rather than summarized; a commit whose lines a later commit
  rewrote is shown with the commit that rewrote them. It runs in the plugin's
  hooks with no model, and `codenib memory index`, `recall`, `search` and
  `show` give the same records on the command line. Preview: on 49 sde-bench
  tasks, Claude Code needed 0.07 corrections per task with it and 1.24
  without, at 70% lower agent cost.
- Repository memory reads Codex sessions too: those that ran in one of the
  repository's checkouts, or a folder inside one, from `~/.codex/sessions/`,
  with the context Codex adds to a request left out and the files its tools
  read or patched kept as anchors. Each session also keeps the folder it ran
  in.
- Repository memory no longer reads Claude Code's own project notes
  (`~/.claude/projects/<checkout>/memory/`) as sessions, and gives each
  subagent transcript (Claude Code or Codex) its own record, linked to its
  parent session, instead of a second record under the parent's id. A
  subagent's requests are quoted as the lead agent's, not the developer's.
  Indexes built before are rebuilt once.
- The Mac app shows why code is the way it is: a file's *History* lists the
  past agent sessions that discussed it, with the exchanges that name it
  quoted, and the recent commits that changed it, marking lines later commits
  rewrote; a worktree's banner lists the agent sessions that ran in it, with
  the changed files each named. The records come from repository memory on the
  machine the Wiki runs on, through local-only routes of `codenib wiki`.
- Work a Claude Code or Codex agent hands to a subagent is one line in its
  conversation in the Mac app. It opens on the request the subagent was given,
  each step it took and its answer. A subagent that needs the person's OK is named
  in the request, which can be answered in the conversation or on its page.
- The Mac app tells when a newer version is out, downloads it on a click and
  restarts into it. It takes only a version signed by the same developer and
  notarized by Apple; a copy that is not signed so opens the release page
  instead.
  *Check for Updates…* in the app's menu looks at once.
  Someone who runs a beta is offered the next one, and the finished version when
  it is out.
- *Report a Problem…* in the Mac app's Help menu opens a filled-in form on
  GitHub, and shows first what it holds. It is public once you submit it.
- Code in the Mac app can be read by its names: hovering one shows its
  signature and docstring, ⌘-click goes to its definition, and a list shows
  where it is used, in the editor too. Names are found by position in CodeNib's
  own index rather than by a search for the word. Each worktree and branch is
  answered from its own code: the files that differ are checked again in the
  background. A language with no index is matched by name, and says so.
- The Mac app has an opt-in usage log (Accounts, then Usage log): per-day
  counts of the kinds of views opened and actions taken, limited to a fixed
  list of event names, kept in the app's settings folder and never sent
  anywhere. Show in Finder reveals it for the person to share.
- sde-bench is a registered L3 benchmark: `scripts/sdebench/` adds a CodeNib
  arm to the benchmark's harness, builds the offline bundle its agent container
  mounts, checks task readiness, and runs the batch, and
  `python -m codenib.eval.benchmarks.sdebench.results` compares two arms task
  by task.
- `codenib work` lets agents working in separate worktrees of one repository
  see each other. Each worktree's change is resolved to the functions it
  touches, from git and with no model. An agent is told, through the plugin's
  hooks for Claude Code and Codex, which other worktrees have changes and what
  each is working on when its session starts, and when its edits meet another
  worktree's: the same function, or lines where `git merge` will stop. The
  check runs before edit tools and after shell commands, since agents edit
  with both. It also says when work merged since changed the code being
  edited. Merged work leaves a note on the Wiki pages it reaches. `codenib work status`,
  `check`, `note`, `log` and an MCP server (`codenib work mcp`) give the same
  picture to people and to hosts without hooks. Preview: on 103 DeepSWE tasks
  done by teams of parallel agents, it cut tasks with merge conflicts from 26
  to 17, but did not change how many were solved.
- `codenib threads agent` keeps an agent on a repository. Each pass, run from
  cron or with `--every`, polls the threads it follows, opens tickets for
  changed pull requests or issues (`--watch`), and runs Claude Code only where
  there is news, a follow-up it set for itself is due, or a thread it has not
  read. Claude Code can only read the clone and the pull request's diff; it
  never holds the GitHub token. Its replies and questions go to an outbox
  that a maintainer reads, then sends (`send`), drops (`discard`) or answers
  (`answer`). It keeps a note per thread and a log of every run, and a failed
  run marks nothing read, so the next pass tries again.
- `codenib locate` names the files an issue is about before an agent starts. The
  keyword index, the embedding index, and the commit history each rank the
  files. When all three have the same file near the top, the printed prompt asks
  a model to answer from the list in one call, without a search; otherwise the
  list is a hint for the search. The MCP tool `locate_files` gives the same
  decision. Preview.

- `desktop/scripts/install.sh` installs the Mac app, or updates it, in one
  command.
- A change to GPU code in the Mac app says which kernels it is built into, how
  many builds each has, and which CUDA kernel nothing starts. It reads CUDA and
  Metal, and needs no compiler. An SSH host needs *Update CodeNib* for it.
- `codenib kernels` prints the same list in a terminal, for the edits not yet
  committed, a branch, a function or a line.
- A change to GPU code says which memory each of its lines reads from or writes
  to, and which lines read the same element from far memory again: at the end of
  the conversation, beside the lines in the review, and with
  `codenib kernels --memory`. It comes from the source alone and measures
  nothing. A changed function or line that could not be followed is named as
  such.
- **Measure** in the Mac app measures a change to a kernel that its agent did
  not measure: when the code went on after the last version, or on a Mac when a
  Metal kernel reads one picture and writes another.
- CodeNib indexes `.cu`, `.cuh` and `.metal` files, which it used to skip.

### Changed

- In the Mac app the line at the top of a long thread no longer counts and lists
  your messages while the side pane shows them under *In this thread*.
- Claude Code, Codex and Antigravity show their logos wherever the Mac app names
  the agent to choose: under a new thread, at a thread's foot, when forking, in
  a reply on a Wiki page, and in Accounts.
- At a thread's foot, what you can click has a light ground: the mode, the model,
  the effort, where it runs, and the agent once it can be changed.
- The agent writes the commit message of what it changed, and the
  title and description of the change's pull request, after the project's own
  commits and pull request template. They were the words of your request
  before. A name you gave the thread is still the title. When the agent writes
  nothing, the commit names the files that changed.
- A thread goes on after you merge its change. A message to it makes its
  worktree again, from your code as it is now, and the agent carries on in the
  same session with a new change to review. Before, the Mac app started
  another task for the message, and `codenib app send` refused it. An SSH
  host needs this version too; the app offers to update one that is older.
- The Mac app looks like a precise instrument. The page and its bars lie on
  one dark surface, with the sidebar a shade lighter beside it and code in
  wells a little darker; text is brighter, and the lines between regions and
  the line numbers beside code are easier to see.
  Every bar is one height, every row of a list another, and the words of
  every page begin on one edge. What was measured, such as how long ago a
  thread moved, how long a command took or how long a version of a kernel
  takes, is in mono figures of one width.
- The main button of a page in the Mac app is filled in white, and is blue
  only while there is something to send, review or merge. Violet marks words
  whose code has changed since they were written; the colours of the code
  map no longer stand for anything else.
- The send button of a new thread stands at the end of the line you write on.
- *Find* (⌘F) in the Mac app is one line under the page's bar and its tabs, in
  a file and on a page alike: what you look for, which match of how many you
  are on, previous, next and close. Matches show as you type. It no longer
  floats over the file's tools and the files beside the page, and the editor's
  two rows of fields, buttons and tick boxes are gone. To replace, press ⌥⌘F
  or choose *Replace…* in the file's menu: a second line comes under the
  first. Find looks for the words as you type them, in any case; looking for a
  pattern, a whole word or an exact case is no longer offered.
- Dialogs, menus and pickers in the Mac app follow
  the sizes of the pages: one height for a button, one for a field, and no text
  smaller than the rest. In a menu the row you are on is the lit one, and what
  is chosen carries a check. Comments in code are easier to read on added and
  removed lines.
- A change proposed to the docs, a passage that was rewritten and your own edits
  that are not committed are read in the Mac app as a review is, with the same
  cards and the same buttons in the bar. Each was a page of its own kind.
- A thread about a passage of a page opens in the Mac app's panel, beside the
  page, as every other thread does. It had a box of its own there.
- A row of the Inbox in the Mac app says what it waits for before it says where
  it is, and a drafted reply shows as it will look on GitHub, with its buttons
  under it.
- Diagrams in the Mac app have the type and the colours of the page around them,
  and their labels are no smaller than its smallest text. The parts of a pie, the
  branches of a history and the rows of a table can be told apart; they were
  close to black on the dark page.
- The Mac app says what an agent is doing while you wait: waiting for the
  model, thinking, reading a file, running a command, starting a subagent or
  writing, with the time and tokens spent, as Claude Code does in a terminal.
  Before the first step it says what is being prepared.
- When an agent asks for your OK, in Manual for example, the Mac app puts the
  request in the reply box's place, in sight wherever you scroll. ← and →
  choose an answer, ↩ gives it and Esc says no, which used to stop the agent.
  Several requests come one at a time. What you were writing is kept.
- An agent's subagents are listed under its thread in the Mac app's sidebar
  while the thread works, each with its state, and open from there.
- A Mac no longer falls asleep by itself while an agent works on it, which cut
  the agent's connection each time. The screen may still go dark, and closing
  the lid still puts it to sleep. `CODENIB_KEEP_AWAKE=0` turns this off.
- The Mac app is quicker with a project on another machine. It keeps its
  connections open and compressed, and the machine sends an agent's steps and
  state as they happen instead of being asked every half second. The machine
  needs this version of CodeNib too; with an older one the app asks as before.
- A long conversation in the Mac app opens about three times faster, and
  follows a change of the window's width without a pause: only the steps near
  the window are laid out.
- CodeNib needs Python 3.11 or later. Python 3.10 no longer gets fixes, and
  neither do the packages with known vulnerabilities that support it. The Mac
  app brings its own Python and is not affected.
- A change whose tests fail is sent back to its agent once: CodeNib resumes
  the agent's session with the failing command and the end of its output,
  then runs the tests again, and the review shows what the agent did about
  it. `CODENIB_TASK_FIX_ROUNDS` sets how many rounds (0 turns it off).
- A change shows the agent's to-do list as a checklist that ticks as it
  works, and each subagent it starts as one step. A change may take up to an
  hour (`CODENIB_TASK_TIMEOUT_SECONDS`); a question still stops at 15
  minutes. The agent's own test runs leave no bytecode or pytest cache in
  the change.
- The Wiki, the Wikis it publishes and the documentation site are dark only.
  The theme button is gone, and a light theme chosen before no longer applies.
- The Mac app is dark only; *Toggle Light/Dark* is gone.
- The Mac app's editor colours imported names, classes, modules and constants,
  from CodeNib's index where it knows them. It no longer offers to open a file
  in VS Code or Cursor.
- In the Mac app's path bar a file's path is one line, ending with the class
  and function the cursor is in; the list of its symbols follows the mouse and
  scrolling. Hovering a Python class shows its fields.
- Opening a repository that is already indexed takes less time: about 5.1 s
  instead of 6.8 s for one of 3,300 files on the same machine. `codenib wiki`
  no longer reads the whole source a second time before the service checks it.
- The Mac app is laid out around tasks. A repository opens on a box to start
  one, with the tasks that are working or wait for you under it; a task opens
  its conversation in the middle of the window, from your first words on. Files
  and documents opened from it appear on its right and the conversation stays,
  next to the sidebar; closing them goes back to it. The README, docs and files
  are folded under *Docs and files*.
- A message sent to an agent that is working in the Mac app waits and goes when
  the agent is done, whatever the window shows by then. *Send now* (⌥⌘↩) stops
  the agent to hear it at once. A request stopped before it changed anything
  now goes on in the same task and session instead of starting a new one.
- In the Mac app ⌘T lists the tasks of every open repository, ⇧⌘[ and ⇧⌘] step
  through them, ↩ sends a message and ⇧↩ starts a line. An answer you have read
  stays in *Review* until you press *Done*.
- A stale Python graph is now patched by default: `codenib index` and a
  running Wiki rebuild only the changed files with the graph's own builder
  instead of the whole graph. `CODENIB_GRAPH_INCREMENTAL=off` rebuilds in
  full. In a graph that also covers other languages, such as the one a Wiki
  of a mixed repository builds, only the Python part is rebuilt, when the
  change leaves the other languages' files and configuration alone. A
  language left out because it could not be built is tried again each time,
  and the graph is rebuilt in full once it builds.
- Patching a Python graph takes less time. Files that refer to the changed
  ones are checked in the same run when there are at most 20 of them, and the
  position index of unchanged files is carried over instead of built again.
- Updating the keyword index and the embedding index no longer rebuilds them.
  `codenib index` replaces the rows of changed files and embeds only text that
  it has not seen; the resulting keyword index is byte for byte the one a
  rebuild writes. The previous index is used only if its checksums match, and
  the new one replaces it in one step. Indexes written by earlier versions are
  rebuilt once.

### Fixed

- What a thread taught, and its line in the Inbox, go by the name the thread
  has now, not by its first words. The page shows code words as code and says
  "ended yesterday", not "ended Yesterday ago".
- `codenib app read` shows how many lines a change removes from each file. It
  always said `-0`.
- The Wiki no longer answers "Internal Server Error" while CodeNib updates the
  index of a project whose files changed right after it was opened. It asks the
  window to try again until the new index is there. An index whose files do not
  match its manifest, with no update running, still fails.
- *Ask CodeNib* in the Mac app can start and follow threads with Claude Code and
  Codex: the app came without what its tools run on, so they never connected.
- A Swift or Lua file no longer costs a repository its symbol graph (Map and
  Impact). The graph has neither language, and failed for the others too.
- Agents that Codex starts in a thread are no longer stopped when Codex answers
  before they are done. The thread waits for them, and Codex then takes up what
  they did. Tokens they used are counted too.
- In a narrow Mac app window the bar under a thread folds what is left at its
  default, such as the model or *This Mac*, to an icon. It cut off what had
  failed.
- A long change in the Mac app is drawn before you scroll to it. Each file
  was drawn only once it came into sight, so empty room showed first.
- A thread at work is listed once in the Mac app's sidebar. The service could
  name it twice, and the second row stayed until the window was opened again.
- Words that carry a note are marked each time their page is opened in the Mac
  app. The mark was missing on a page whose notes were already known.
- *New tag…* in the menu of a thread in the Mac app takes what you type at once.
  The keyboard stayed on the sidebar, and the words were lost.
- The box for a comment on a line of a file in the Mac app is as wide as the
  file's pane. It was wider, and the code moved out of sight as you typed.
- When CodeNib cannot be installed on another machine, the Mac app says so and
  shows the end of the log. Only the beginning of the log was in sight.
- The notes that CodeNib keeps in a project are no longer among the documents
  listed for a line of code, nor in what a search in the project's files finds.
- In a small window the Mac app no longer cuts what it opens: the buttons beside
  selected lines, the folders to pick from on another machine, the title and the
  close button of the accounts, the buttons over a conversation, the readings of
  a kernel, and the last lines of what you are writing. A page beside a
  conversation uses the whole width for its text, with its notes after it.
- The box you write in stays in sight in the Mac app when you make the window
  smaller, under a conversation and on a line of a change, and after *Fork from
  here*. It was cut at the foot of the window or gone below it.
- A conversation in the Mac app stays where you read it when the window changes
  its size, and when a file beside it is closed. It went on to its end. And one
  whose agent asks for your OK more than once goes on to follow it as you look
  through what it asks.
- An answer in the Mac app is as large beside a page and in the Inbox as on the
  thread's own page. It was smaller there than the steps around it.
- Words that you select in a field of the Mac app can be read. They were dark on
  a dark ground.
- What you leave out of a change stays readable in the Mac app, and so do the
  list of projects while one of them is opened, a copy on a machine that does not
  answer, and the hint in an empty field. Each was faded.
- The buttons over words that you select on a page in the Mac app stay with the
  words when you scroll or make the window smaller.
- A project's own documents show their diagrams in the Mac app. Each was left
  out, with the heading over it and the sentence after it.
- A list in the Mac app that goes on below what you see fades at its edge: the
  history of a file, the parts of a conversation, the script of a workflow that
  waits for your OK. It looked complete. *Show all* stands only where something
  is hidden.
- In a narrow conversation in the Mac app a table that a command printed no longer
  pushes the conversation under the file beside it, and words in a table are no
  longer broken in their middle. How full the context is stays in sight there.
- In the Mac app's ⌘K the row that ↩ runs stays at the top while results come in,
  and a line that was found begins close to what you looked for.
- Two projects of one name can be told apart in the Mac app's sidebar, by the
  machine or the folder each is in, and a project that you just added stands
  open there.
- The buttons at the top right of the Mac app stand at equal distances, and the
  last one lines up with the column under it. Menus opened with the mouse no
  longer have a white ring.
- In the Mac app the edge that widens the docs and files no longer takes the
  clicks on a button in the bar under it.
- Bold words that end in Chinese, Japanese or Korean punctuation, such as
  `**完成。**接着`, show as bold in the Mac app and the web Wiki. The asterisks
  showed instead.
- Two files the service read at the same moment could leave one of them without
  its functions, so that a change in it did not say what it reaches.
- The Mac app opens a project whose symbol graph cannot be built, such as C++,
  CUDA or Metal code without a `compile_commands.json`. It opened once, and
  stopped with "CodeNib stopped (exit status: 2)" after a merge or the next time.
- CUDA and Metal files have syntax colours in the Mac app's editor, as they had
  in a diff.
- The model menu in the Mac app asks the agent for its models again when the list
  is more than ten minutes old, so a new model shows without opening the app again.
- A long line of code at the end of a conversation in the Mac app no longer
  pushes the conversation wider than its pane.
- In the desktop app, the answer to a comment on a line a change removed no
  longer lands under the added line next to it. Each answer goes back to the
  comment it is for, instead of being matched by file and line number. Comments
  and answers are now saved in `.codenib/notes/`, where they were kept in one
  window before, and a comment the agent did not get to can be sent again.
- What an agent changes in a git submodule no longer goes missing from its
  change. CodeNib looks at threads while they work, and could lock git just as
  one ended; the edits in the submodule were then left out and
  nothing said so. Where git cannot read a submodule at all, the thread now says
  so and its folder stays, with the edits in it.
- A thread that only answered a question in a large project no longer shows
  thousands of deleted lines when it ends. Its temporary folder was read while
  it was being removed, and the desktop app kept that as the last word.
- The Mac app no longer reports a lost connection for a drop that the agent's
  first new try mends, and takes the line back as soon as the agent goes on
  instead of at its next step. It says when the computer was asleep rather than
  that the connection was lost.
- The Mac app looks at its connection to another machine as soon as the Mac
  wakes, and opens a dead one again. It could take 45 seconds to notice before.
- A click in the Mac app counts for the button you pressed, also when the page
  moves in that moment, as a conversation does while its agent writes. It was
  lost before.
- A folder without git no longer holds what you send in the Mac app forever. The
  box says that agents need git and starts it there when you press *Start git
  here*, and what you wrote then goes. No file changes and nothing is committed.
- Choosing a folder inside a repository in the Mac app opens the repository. It
  used to open as a project of its own, while agents worked at the top of the
  repository and new files landed there. A project already saved that way offers
  to open the repository.
- Doc updates no longer has your agent fix one document after another by itself.
  The Inbox of the Mac app folds the documents that point at code that moved into
  one line, and your agent fixes one when you press *Fix*. CodeNib's own Codex
  sessions are no longer listed as yours.
- Files, documents and thread states no longer wait behind the project map in a
  large repository. Drawing it checked the whole repository twice for every
  file, for minutes; it now checks once for all of them.
- The Mac app's file list no longer waits for the pages that explain each file,
  and a thread's state no longer waits for the check of the documents.
- Documents of other worktrees and clones inside a project, and exact copies of
  a document, are no longer listed as the project's own.
- Stopping a thread before its agent is up stops it. It had no effect then, so
  the agent went on to do the whole of it; in a large repository or on another
  machine that is a while. The agent is told of it with your next message.
- The Mac app asks to update CodeNib on hosts that lack the time machine or this
  release's faster steps, and every screen that such a host cannot fill says so
  instead of "Not Found". The time machine's icon shows while a project opens.
- The Mac app's editor no longer draws a line beside the numbers in some files
  only. It marked what agents wrote, and nothing said so; the end of the
  cursor's line and the blame column (⇧⌘B) name who wrote it.
- Two projects of the same name, such as a clone here and one on another machine,
  no longer show each other's text of a file for a moment, or keep it in the
  editor.
- In a repository of several languages, an index update after Python edits
  rebuilds only the files concerned again, and keeps the exact positions.
- A new change no longer copies other worktrees and clones that lie in a folder
  git ignores, and copying the rest does not slow down other requests.
- One project that stops answering, such as one on another machine, no longer
  holds up the rest of the Mac app: a new thread in another project once took
  two minutes to start. A thread you send says at once that it is starting, and
  cannot be sent twice meanwhile.
- A long unsent thread stays on one line in the sidebar.
- `codenib threads show` and `context` counted a check that was cancelled, went
  stale or waits for a person as passing, and skipped ones too. The status now
  names the checks that did not finish and counts those that are running,
  neutral or skipped. Such a check still does not wake an agent.
- The desktop app's time machine opens at rest on the project as it is, and
  plays when asked. A long request or subject is set smaller, and all of it can
  be read. What a subagent reported no longer stands there as your words.
- The desktop app no longer names a Python under every new thread. It finds the
  project's own by itself, and names one only where you chose it: with ⌘K, or
  from tests that could not run for want of a package.
- A message that waited for a busy agent in the desktop app was lost when the
  app quit. It is back in that thread's box the next time.
- **Why** said that nothing uses a function that only a macro names, such as a
  Tauri command. It now looks for the name, and says so.
- `codenib wiki` and the desktop app gave up the symbol graph until they were
  started again when a file changed while it was built. They now build it with
  the next change.
- Opening a project that holds C or C++ installed the packages of its
  TypeScript, and left out projects below its root. Only C and C++ are built.
- A session handed over from an earlier one is titled by your own first words,
  not by the note that opens it.
- Subthreads in the desktop app's sidebar hang from their thread as a tree, in
  the order they were started. They stood level with it, with the line drawn
  through their marks. The finished ones can be folded away.
- The desktop app no longer stays on an empty "This task is no longer here."
  page. A thread that was deleted opens its project's start page instead, and a
  thread started while its project was still opening is no longer dropped from
  the list by an older answer.
- An error in one part of the Mac app no longer empties the whole window: that
  part says so and can be tried again or reported.
- A conversation in the Mac app stays at its end when a turn finishes. The
  results that come under the last answer used to push the box, and what was
  being written in it, out of the window until the person scrolled down.
- Writing in a long conversation in the Mac app keeps up with the keys. Each key
  drew the whole conversation again: with 80 questions in it a key took about a
  quarter of a second, and now a fiftieth. It also opens in half the time.
- Code and links already shown in a conversation are left as they are while the
  agent works. They were built again with each update, which dropped what was
  selected in them.
- Where threads have written to each other so often that the last message waits
  for you, one of the two conversations says so. It could stand in both, and for a
  message from another machine it stood in neither.
- A message sent to a task from a second window, just after the first window had
  set it going, no longer starts a second agent in the same worktree. The message
  was refused, but CodeNib then took the task for one that a restart had cut off,
  and the two agents ran over each other until the task failed.
- A project reached through a linked folder, such as `~/code` that is a link to
  another disk, opens in the Mac app, on this Mac or a host. CodeNib refused to
  index behind the link and stopped, saying that the repository had changed.
  The app now starts it on the folder itself; the `codenib` command still
  refuses such a path.
- A project with files named like Python's own modules, such as `random.py` or
  `json.py`, opens in the Mac app. CodeNib is started in the project, and
  Python took those files for its own: the project's code ran and CodeNib
  stopped. A project that holds a folder named `codenib` ran that instead of
  the app's. `codenib wiki` had the same fault when started in the project.
- The Mac app opens a repository offline or behind a company proxy. It carries
  the tree-sitter grammars CodeNib reads code with; before, each was downloaded
  from GitHub the first time it was needed, and without it the repository's
  Wiki did not start.
- A patched Python graph now equals a fresh build where a change answers a
  lookup that had found nothing, such as an import from a module that could
  not be parsed or did not exist yet, and where the changed file is reached
  through a symbolic link. The symbol table records every import, found or
  not, and the links to Python files, and the patch rebuilds the files that
  read them. The table's format changes, so each Python graph is rebuilt once.
- Stopping a task in the Mac app or the local Wiki also ends the command its
  agent was running, such as a test run, instead of leaving it to finish.
- A file's history in the Mac app lists the commits that changed it however
  old they are; it looked only at the newest 200 commits of the repository.
- With *Plan first* in the Mac app, a message about the plan no longer lets the
  agent start editing by itself. The agent first decides, with read-only
  tools, whether the message tells it to start or asks for a different plan.
  *Carry out the plan* starts at once, and is now in the side panel too.
- The graph of a repository in several languages keeps the positions each
  language's index recorded, so going to a definition is exact there too.
- A README that opens with an HTML header, as many on GitHub do, reads as a
  page in the Wiki: its comments are left out, its title is a heading, and
  its logo and first lines are no longer shown as a code block.
- A Python graph no longer takes a read of a module global, from another
  function or file, for a local variable of the function that reassigns it
  with `global`; in another file that local name pointed at one of that
  file's own variables. Graphs built by pyrefly are rebuilt once.
- A patched Python graph no longer keeps a folder whose files all moved away,
  and its position index no longer repeats a reference to definitions that
  share a name, such as a property's getter and setter, after they move.
- A Python graph keeps the references to inherited members of a class whose
  module imports the same class again inside a function, as SymPy's
  `Point` does. A patch that rebuilds a package's `__init__.py` no longer
  forgets what the package's other modules import. Graphs built by pyrefly
  are rebuilt once.
- The Mac app's folder field for a repository on a host lists the host's
  folders as you type, starting at your home folder there, and marks git
  checkouts; it was a bare text box with an example path. Text fields no
  longer offer macOS AutoFill, correction or capitals.
- A Wiki or repository card for a project whose README is in Chinese or
  Japanese now opens with the README's first paragraph. Words were counted
  by spaces, so those paragraphs looked too short and a later line that
  happened to hold spaced-out numbers was shown instead.
- Wiki pages written in Chinese or Japanese are no longer held back as
  unreadable. The readability check counted words by spaces, so a Chinese
  page read as a few dozen words: its code names looked too dense and a short
  Overview looked empty. It now counts two Chinese or Japanese characters as
  a word, as README summaries do, and ends a sentence at a full-width stop.

### Security

- The Mac app and the Wiki are built with Vite, Tailwind, KaTeX, es-toolkit
  and serde_json versions without known vulnerabilities, and the dependency
  lock uses fixed releases of filelock and Pillow.

### Removed

- The Mac app no longer has a focus mode (⇧⌘\). Each side pane still closes with
  its own button and keys.

## [0.2.7] - 2026-11-25

### Added

- A local Wiki is where you work with your coding agent. Select words on a
  page to ask a question, request a change or leave a note; questions and
  change requests go to your own Claude Code, and its answers come back next
  to the words you selected. A change runs in a separate git worktree and
  reaches your working tree only when you apply its diff from the page, and
  other pages that cite the changed lines get a note about it. Annotations
  and tasks are files under `.codenib/notes/` and `.codenib/tasks/`.
  `codenib wiki` prints the address with a session key that annotating
  needs, and the Claude Code plugin's `/codenib:wiki` hands it over.
- A local Wiki shows the repository's README and the Markdown files under
  `docs/` as pages under **Repository docs**, in `mkdocs.yml` order when
  there is one.
- `codenib wiki --generate` writes a local Wiki's pages with your own Claude
  Code, on your Claude Code plan and with no API key: the Overview first, the
  rest in the background.
- Lines of code in the source panel can be annotated like words on a page,
  and annotated lines are marked in its gutter.
- A change is reviewed hunk by hunk: apply or discard each one (`a`, `x`), or
  the rest at once.
- **Edit page** saves your edit of a page as `.codenib/wiki/<page>.md`, which
  writing the Wiki again never overwrites, and **Add to page** puts an answer
  into the page under its question. Editing a repository document saves the
  file itself.
- Annotations follow what they sit on: they move with code that moves, follow
  the closest match when it is edited and say so, and keep their last place
  when it is deleted.
- The Wiki can be installed as an app from the browser, with its own window,
  icon and an offline page.
- A Wiki served for others can let each visitor annotate it
  (`CODENIB_HOSTED_ANNOTATIONS=1`). Every browser's annotations are kept
  apart, tasks run Claude Code in a container on the visitor's own OpenRouter
  or Anthropic key, a change comes back as a patch to download, and page
  edits stay local-only.
- Codex installs the CodeNib plugin with `codex plugin marketplace add` and
  `codex plugin add codenib@codenib`: the five skills plus the MCP server,
  which indexes and serves the checkout Codex opens.
- Thread tickets can be worked by an agent that runs unattended.
  `codenib threads inbox N --claim` hands over what is new under a lease and
  marks nothing read until `codenib threads ack N <delivery>`, so a run that
  fails gets the same news again once the lease ends. While a claim is open,
  other workers are turned away with exit status 3. The MCP server adds
  `ticket_claim` and `ticket_ack`, and `board` shows who holds each ticket.
- Thread context names each post's author's role in the repository (owner,
  member, collaborator, contributor, first-time contributor, or not a
  contributor), so an agent can tell a maintainer's request from a
  stranger's.
- `codenib guard` covers Go, Rust, JavaScript and TypeScript as well as
  Python, reaches an override from a call made through its base class, and
  `codenib guard check --markdown` prints what a change reaches as a
  pull-request comment for reviewers.
- Wiki pages end with the open issues that point at the code they cite, the
  pull requests that change it and the changes that last touched it, and the
  Wiki map marks where that activity is. `codenib threads overlay` builds
  the join from git and the stored thread logs, without a model or a graph.
- An MCP server started with `--defer-graph` keeps answering from the graph it
  has after a source edit and names the files changed since it was built,
  instead of dropping the graph until a rebuild finishes.
- With `CODENIB_GRAPH_INCREMENTAL=builder`, a stale Python graph is patched by
  rebuilding only the changed files with its own builder instead of being
  rebuilt in full.
- A full graph build reports when the graph is cut off from its source.
- The Wiki shows code walkthroughs where they have been built: one question
  followed through the code, one function per step.
- Optional contextual BM25 indexing, a SeeRepo graph adapter, and native
  runs with official scoring for SWE-QA, SWE-QA-Pro and CORE-Bench.

### Changed

- A local Wiki follows the working tree: it updates its index within a few
  seconds of a file change, and a page whose code changed is written again
  the next time it is opened.
- An Overview with generated figures builds them once for each index and then
  opens at once; it used to rebuild them on every visit, which took over 20
  seconds on a repository the size of Babel.
- Each release is checked on macOS, where `pip` installs the source
  distribution: the install runs the Wiki, saves a note and builds the
  Dependency Map.
- `codenib guard` reaches Python code that no call names: the special methods
  an operator runs (`__eq__` for `==`) from code that uses the class, and the
  methods a call on a value of unknown type may run (`node.as_sql()`), when at
  most three methods share the name and no built-in or common standard-library
  type has a method of that name (`append`, `info`). On 68 agent regressions
  it now lists a broken test for 42, up from 38.
- The Overview's main path starts where the README points, or in the
  project's own code, and stops at the function that does the work instead
  of a small helper.
- A code excerpt marks the lines its note names, and readers can widen it.
- A repository address with no Wiki behind it now says so and offers a way
  on.

### Fixed

- `codenib threads inbox` could mark an event read without delivering it when
  a poll appended it while the update was being built. It is now delivered on
  the next read instead.
- The change guard no longer lists every test that builds a command-line
  parser for a change in any command's handler. `set_defaults(handler=...)`
  names the handler without running it, and is no longer followed as a call.
- On Windows: git output is decoded as UTF-8, the Codex hook command is
  quoted, the guard and guardian hooks and file locks work, batch commands
  and tsconfig globs resolve, and a no-replace rename works.
- Paths with unusual characters are read from git with `-z`, so they are no
  longer C-quoted.
- The language-server client sends its shutdown handshake where
  `os.set_blocking` is missing.
- Calls made inside `index.js` and `index.ts` files are decoded, imports
  resolve from nested roots, and patching a graph keeps what the build found
  and never adds what the builder does not define.
- Guard notes hash anchors in files that start with a byte-order mark and
  reject malformed anchor lists.
- `codenib export` says why it cannot prepare an output directory.
- On a phone, the Wiki header keeps the Notes button whole and uncovered.
- A Wiki served for others never offers **Edit page**, including while its
  notes are still loading.

### Removed

- Agent skills that nothing in CodeNib used any more: `hybrid_search`,
  `llm_rerank`, `crossencoder_rerank`, `code_to_query` and `trace`, and
  `codenib.model.HybridRetrievePipeline`. Ask, the evaluation harnesses and
  the LSP studies keep the nine skills they use. Reranking stays available
  through `RetrieveRerankPipeline`. The agent-compile sweep tooling
  (`scripts/agent_compile/`, the feedback, Pareto and promotion reports), the
  skill-agent examples and `scripts/retrieval_ablation/` are removed too.

## [0.2.6] - 2026-11-14

### Added

- Publish the model-written Wiki to GitHub Pages from GitHub Actions. The
  [CodeNib Wiki action](https://github.com/marketplace/actions/codenib-wiki)
  on GitHub Marketplace builds it on your OpenRouter key and deploys it in one
  step. `codenib pages init` writes a workflow that calls the reusable
  `codenib-pages.yml`, pinned to a release tag or `--ref`. `codenib pages
  build` writes and audits the pages and exports the ones that pass, as the
  hosted Wiki does. It publishes only when the Overview and at least 80% of the
  pages pass (`--min-ready`); otherwise the run fails and the Wiki from the
  last successful run stays published. After the first run, a page whose source
  files are unchanged is kept, so a push pays only for the pages whose code
  changed; `--full` or the workflow's `full-rebuild` input rewrites every page.
- `codenib pages build` writes four pages at a time (`--workers`, 1 to 8) and
  prints a line as each page finishes, with its result and the time left. When
  a language has no graph provider on the runner, the action builds the graph
  for the other languages and names the ones left out.
- Preview: `codenib threads` prepares what a coding agent needs from a GitHub
  issue or pull request in one read, with no model: status, the ask, code
  locations resolved to symbols with their source, failing CI lines, linked
  threads, discussion and review comments, inside a token budget, each part
  citing its event. `show` prints it, `context` writes it to a file before an
  agent starts, and `--since` returns only what followed an earlier context.
- Tickets for working many threads at once: `codenib threads open` starts one
  on an issue or pull request, `inbox` returns what its followed threads
  gained since it last read, `poll` fetches only followed threads that
  changed, and `board` lists tickets with their unread count and the tickets
  and open pull requests on the same symbols.
- `codenib threads mcp` serves thread context and tickets as a separate MCP
  server, and `codenib.threads` exposes the same as a Python API.
- `codenib pages badge` prints a README badge, served by every static export as
  `wiki-badge.svg`, that links to the published Wiki.
- Each page of a published Wiki is its own HTML document, with the page's
  title, description and readable text, so search engines can index it.
  `--site-url` on `codenib export` and `codenib publish`, which the Pages
  workflow passes, adds canonical links, `sitemap.xml` and, when the site is
  served from the host root, `robots.txt`. A hosted Wiki answers search
  crawlers with the same markup for cached pages through `/api/crawl-page`,
  `/api/sitemap.xml` and `/api/robots.txt`; a crawl never starts generation.
- A Claude Code plugin. After
  `claude plugin marketplace add sysevol-ai/CodeNib` and
  `claude plugin install codenib@codenib`, Claude Code starts CodeNib's MCP
  server in the Git checkout it opens and builds the search index first. The
  plugin adds `explain`, `impact`, `setup` and `wiki` skills. Grok Build loads
  the same plugin (`grok plugin install "sysevol-ai/CodeNib#plugins/codenib"`),
  and `plugins/dsh` adds the MCP server to DeepSeek Harness on macOS and
  Linux. The plugins run the installed `codenib` when it is 0.2.5 or newer,
  and otherwise a current one through `uvx`.
- The most important detail pages draw their longest recorded call path, labelled
  as one selected path. No model chooses the arrows.
- Preview, for Python projects: `codenib guard check` compares the working tree
  with a commit and lists the tests that reach the changed definitions within
  three calls, each with its call path and call lines. The graph is built from
  the commit's tracked files and cached per commit. `--json` and `--exit-code`
  serve scripts and CI. Existing tests that the change itself rewrote come
  first, with a command that runs them as they were at the base commit, since
  an edited test that passes says little about the behaviour it protected.
- `codenib guard install` adds SessionStart and Stop hooks for Claude Code and
  Codex. Before the agent finishes, the hook hands back the tests its change
  reaches; it reports each change once, returns before any graph work when the
  turn changed nothing, and never fails the agent's turn.
- Notes anchored to code: `codenib guard note add|list|confirm` keeps Markdown
  notes in `.codenib/notes/`. The guard shows notes on changed code and flags
  notes whose code changed.
- Constructor edges for the guard's Python call graph: `C(...)` reaches C's own
  or inherited `__init__` and `__new__`, including through aliases.
- The packaged Wiki UI includes real guard cases at `/guard`. A deployment can
  open on them with `home: "guard"` in its runtime configuration.

### Changed

- **Breaking:** a Wiki published to GitHub Pages is always written by a model.
  The reusable `codenib-pages.yml` workflow and the publish action no longer
  publish pages derived from the index alone. A workflow that sets
  `wiki: index` stops with a message that says to remove the input and add a
  model key, a run without a key stops before indexing, and
  `codenib pages init` no longer takes `--wiki`. Local `codenib wiki` and
  `codenib export` still build pages from the index without a key.
- The writing model list now offers Claude Opus 5.5 and Claude Haiku 5.5 (in
  place of Haiku 4.5), and newer GPT, Gemini, Grok and Mistral models. Claude
  Sonnet 5.5 no longer sends parameters that model rejects, which kept its runs
  from starting. Recorded prices match OpenRouter's current catalog.
- Generating a Wiki for your own repository now uses the new Wiki's map and
  workspace. The form page draws the repository's folders from its source check.
  While the Wiki is written, chapters appear on the map once planned, the one
  being written turns, and each fills in when it passes its source checks, ready
  to open. The reader lists every step with what the server reported, folds into
  one line once a chapter is open, and stops all motion when progress stalls.
- Generating a Wiki no longer has a 50,000 code-chunk limit. Source is found with
  grep and Jev, not a chunk index, so only the download, size and file-count
  limits apply.
- The codenib.ai homepage no longer repeats one layout. The example fills the
  page with its questions above it, the repository form is a short narrow band,
  and the agent setup is one wide terminal that replays a recorded session line
  by line while drawing its caller graph, with every node linked to its source.
  The ContextBench result moves up from the blog card into its own band: two
  numbers, one sentence and a link. Languages run on a strip of icons that says what CodeNib can do
  with each. Hosted limits fold away under the repository form; the OpenRouter
  cost stays visible.
- The blog now matches the homepage: same dark colors, with every figure
  recolored, so moving between them no longer flips from black to white.
- Map labels now wrap onto two lines instead of cutting off long page names.
- Beside the map, a Wiki's Overview is titled with its repository, such as
  `psf/requests`, and one line gives the index's counts of areas, symbols,
  files and recorded references.
- Catalog cards on `/browse` and the demo home draw each repository in the
  shape of its own Wiki map. The demo home no longer repeats the homepage's
  example and repository chips, so the catalog starts on the first screen.
- codenib.ai, the blog and the demo share one header, logotype and primary
  button.
- On a wide screen a Wiki now opens as a workspace: the page list, a map of the
  Wiki and the reader, side by side. Pages are nodes, and the heavy lines are
  references the code index recorded between areas; click one to read an example
  in the source. The map can be hidden, and narrower windows keep the
  single-column page.
- The Wiki UI opens in the dark theme unless the reader has chosen otherwise.
- Wikis are easier to read. Publication now also checks how a page reads:
  template sections and printed reader questions are gone, a page opens on what
  the code does rather than on an identifier, and limits apply to inline code,
  sentence length and page length. A page that fails gets one rewrite. The model
  reader review now blocks detail pages it rates below its floor. Existing Wiki
  pages regenerate the next time they are opened, or when a prewarm runs.
- The page list opens on the Overview and at most five pages, ranked from the
  recorded call graph. Detail pages wait behind their parent and lower-ranked
  areas behind "More topics"; none are removed, and a parent page lists its
  detail pages first under "Read next".
- The Overview leads with the main path through the code, one sentence per
  recorded call, chosen from the call graph rather than from what a search
  retrieved. The semantic architecture sits behind "How the parts fit together",
  and a page's callers and calls behind a disclosure.
- Wiki pages read as technical documents. Body text sits a step back from the
  headings, the opening claim and the code names, which carry a light fill.
  Sources trail each paragraph in small grey type. The section bridge sentences
  are set in roman instead of italics, and the reader column holds about 75
  characters a line.
- A page ends with one "Read next" list in the map's colours: its detail
  pages, then related pages. It replaces the separate related-page list and
  the "Subsystem map" graph.
- The Dependency Map shows the structure view only. The Graph and Modules views
  are removed: at repository scale both drew tangles. Their relationship list
  shows both names in full.
- Community Wikis use the same page ending as the featured ones. The "Chapter
  CodeGraph" section is gone, and an Overview's architecture reads as a
  numbered path with the other roles listed after it, without layer tags or a
  "View source" link on every role.
- The opt-in first-party funnel collector accepts `install_command_copy`,
  `guard_case_view` and an opt-in, once-per-user `guard_first_run` event.
  A page view may carry an arrival class (`search`, `social`, `github`,
  `other`) that the browser derives from the referrer's host; the referrer
  itself is never sent. On the landing page, a visit from a published Wiki
  carries that Wiki's public repository name.
- A published Wiki serves its Overview at the site root and each page at
  `page/<id>/`. Addresses from earlier exports, `<repo>/` and `?p=<page>`,
  open the same page.
- A published Wiki's "Generated by CodeNib" link opens
  `https://codenib.ai/?ref=wiki&repo=<owner/name>` with `rel="noopener"`
  instead of `noreferrer`, so codenib.ai can count the visits each published
  Wiki sends.
- Visitor Wikis on a hosted server build their code maps with pyrefly, like
  every other Python graph, instead of always using scip-python. scip-python
  is used only when the pinned pyrefly release is missing or
  `CODENIB_PYTHON_GRAPH_PROVIDER=scip-python` pins it. On sympy and matplotlib,
  scip-python's output fails identity recovery and builds no graph.
- Graph builds spend less time outside the language indexers, and the stored
  graph is unchanged. On CodeNib's own source, a Python build reads pyrefly's
  report in 2.8 s instead of 14.0 s and converts it in 12.2 s instead of
  28.7 s. For every SCIP language the occurrence index, and the Python, Go,
  Rust and TypeScript graph decoders, read the parsed index instead of scanning
  `index.decoded` again; protobuf's C encoder now writes that file. `graph.pkl`
  stayed byte-identical on the five repositories measured, and a pyrefly
  build's `lsp_index.pkl` shrinks (78.5 MB to 60.8 MB on CodeNib's source).
- Turning a clangd index into a graph takes less than half as long, 2.6 s
  instead of 6.6 s on redis, with a byte-identical `graph.pkl`.
- The MCP server starts in a median 4.24 s instead of 7.69 s on a 1,000-file
  Python repository. The regex index is built by the first regex search.
- Rust graphs use rust-analyzer from the `nightly-2026-11-05` toolchain, which
  `codenib toolchain install` installs; indexing tokio took 27.8 s instead of
  33.2 s. Library items keep their names. Items in test, bench, example and
  binary targets are named differently, and a definition's range no longer
  starts at its doc comments and attributes. Rebuild a Rust graph with
  `codenib index --rebuild` to pick these up.
- For a Make or Autotools C/C++ project, CodeNib builds the compile database in
  a copy of the checkout kept in its repository state (236 MB for redis);
  CMake builds in the state directory. Uninitialized git submodules are no
  longer fetched: their code stays out of the graph until you run
  `git submodule update --init` yourself.
- A failed JavaScript/TypeScript dependency install is recorded in CodeNib's
  repository state and skipped for 24 hours while `package.json`, the lockfile,
  the command and the Node and package-manager versions stay the same. Before,
  it ran again on every build (about 45 s on preact). Set
  `CODENIB_RETRY_FAILED_INSTALL=1` to retry sooner.
- `dependency_subgraph` keeps its response under 36 KB, so MCP hosts with a
  50,000-character tool-result limit receive it whole. The queried symbol's
  direct callers and callees are kept first, and `response_projection` reports
  the node and edge counts before and after.
- Visitor Wikis on a hosted server build their code maps with pyrefly, like
  every other Python graph, instead of always using scip-python. scip-python
  is used only when the pinned pyrefly release is missing or
  `CODENIB_PYTHON_GRAPH_PROVIDER=scip-python` pins it. On sympy and matplotlib,
  scip-python's output fails identity recovery and builds no graph.
- Wiki pages read as technical documents. Body text sits a step back from the
  headings, the opening claim and the code names, which carry a light fill.
  Sources trail each paragraph in small grey type. The section bridge sentences
  are set in roman instead of italics, and the reader column holds about 75
  characters a line.
- A page ends with one "Read next" list in the map's colours. It replaces the
  "Related pages" list and the "Go deeper" buttons, which repeated the same
  pages, and the "Subsystem map" graph.
- The Dependency Map shows the structure view only. The Graph and Modules views
  are removed: at repository scale both drew tangles. Their relationship list
  shows both names in full.
- Community Wikis use the same page ending as the featured ones. The "Chapter
  CodeGraph" section is gone, and an Overview's architecture reads as a
  numbered path with the other roles listed after it, without layer tags or a
  "View source" link on every role.

### Fixed

- The first `codenib index` of a Make or Autotools C/C++ project no longer
  throws its graph away with `symbol_graph stale` and exit 1. Generating the
  compile database in the checkout added files that changed the source
  fingerprint, and it ran `make clean`, `autoreconf -fi` and
  `git submodule update --init` in the user's repository. CodeNib also stopped
  writing bear's `compile_commands.json` into the checkout and deleting an
  existing `compile_commands.json` or the editor's `.cache/clangd/index`.
- Indexing a JavaScript or TypeScript project no longer writes into the
  checkout. A project without a `tsconfig.json` or `jsconfig.json` gained a
  `tsconfig.json`, an install without a lockfile created `package-lock.json`, a
  fallback install could rewrite a tracked lockfile, and every successful
  install left `.codenib_install_cache` in the project root. The first
  `codenib index` then reported `symbol_graph stale` and exited 1. If the
  installed dependencies shipped a `.d.ts` file, scip-typescript's inferred
  config left JavaScript out and the build failed with "no files got indexed".
  Such a project is now indexed through a config kept with the index, installs
  never write a lockfile, and the install cache lives in CodeNib's repository
  state. In a workspace without a root config, scip-typescript still writes a
  `tsconfig.json` into each member package that has none.
- C/C++ graphs keep the real path of a file whose path contains a space, `+`,
  `#`, `%` or a non-ASCII character. clangd percent-encodes such paths, and
  CodeNib stored `c%2B%2B/helper.cpp` for `c++/helper.cpp`, so those nodes
  matched no source file. The native clangd fact query decodes them the same
  way.
- Incremental graph patches decode percent-escaped file URIs from the language
  server, so edits to files whose paths contain spaces or non-ASCII characters
  are patched.
- On Windows, BM25 artifact verification no longer fails on files with CRLF
  line endings or a changed creation time, the incremental LSP client reads its
  language server's pipes, and the agent's Grep and Glob tools return
  `/`-separated paths with a working ripgrep timeout.
- The Wiki collection under the demo home now continues the dark stage above
  it: the same edges at every width, the same two-line heading, and quieter
  cards whose maps use each area's colour from the full map. On wide screens
  it had kept the old full-width gutter. The server keeps each card's map after
  the first visit, so the cards no longer sit blank while their maps compute.
- On wide screens the demo home now stops at codenib.ai's width, centred, with
  the header on the same edges, instead of stretching across the window. Its
  headings use codenib.ai's two-line form. On both sites a wide example gives
  the call path more room and the source a larger face, so short code no
  longer leaves half the pane empty.
- A refused Wiki submission now says why: the key was not accepted, has no
  credit, is a management key, or OpenRouter could not be reached. A refused
  key no longer uses up the one try per minute, other waits count down on the
  form, and "Check saved attempt" appears only when the server may have
  accepted the run. The server logs each refusal's reason, never the key.
- A hosted server whose `PATH` lacks Node.js now reports that the Python
  indexer cannot run, instead of starting it and recording a bare "index
  failed". Failed indexing logs the indexer's exit status.
- `codenib publish` links a Wiki's sources to the `owner/name` repository it
  was given. Before, the links used the directory name and returned 404.
- In the dark theme, the source preview opened from a Wiki page keeps a dark
  background; it showed light text on a pale block.
- Map labels are whole in Safari, where the outline behind a label cut into
  its letters, and the highlighted code line in the homepage example lines up
  again.
- A published Wiki opens on its repository's Overview instead of CodeNib's
  landing page. Its CodeNib mark opens the Overview, and Browse is hidden.
- The Grok Build and DeepSeek Harness install commands in the guides now run:
  `grok plugin install "sysevol-ai/CodeNib#plugins/codenib"` and
  `dsh plugin --profile web add …`. The earlier ones named an option Grok does
  not have and left out one `dsh` requires.
- The Claude Code, Grok Build and DeepSeek Harness plugins no longer fail to
  start when a CodeNib older than 0.2.5 is on the path. They run a current
  one through `uvx`, or say which upgrade is needed.
- C++ symbol names no longer show clang's template spelling, such as
  `formatter<type-parameter-0-0, typename enable_if<…>::type>`. Parameters read
  `T`, `U`; long argument lists fold to `<…>`. Call rows, call paths and the
  structure view name a symbol by its owner and member.
- Emoji copied from a README no longer appear in Wiki prose.
- The Overview no longer scrolls sideways on a phone when a call path names a
  long symbol.

## [0.2.5] - 2026-11-04

### Added

- `codenib codegraph check` verifies call-path rules from
  `.codenib/checks.yaml`: every path to a symbol must pass a guard, or a
  function that calls a sanitizer. It reports a witness path per violation,
  limits the report to a diff with `--base`, and exits 1 for CI. Unresolved
  Python calls are matched by name so a missing type cannot hide a path.
- Bounded static entry paths in `explore_context`, with source locations,
  explicit ambiguity and omitted-path diagnostics, and readable text output.
- Public-repository visitor Wikis with linked chapters, persistent generation
  progress, resumable saved results, model selection, share cards and explicit
  owner publication to Browse. Saved results begin unlisted.
- Source-bound architecture diagrams, saved code maps, a seekable system-map
  film and a self-contained first-visit repository example.
- OKF v0.2 export of complete cached Wikis, with source excerpts, evidence
  sidecars, version identities and a hashed file inventory. Explicit
  `--agent-dir` maintains Wiki discovery pointers in agent instruction files.
- Optional BM25-first CodeGraph initialization with `--defer-graph`, a composed
  exploration tool surface and on-demand graph preparation. Deferred Python
  full-tool sessions can return bounded source definition candidates.
- ContextBench and Agent Retrieval Bench adapters with reproducible inputs,
  source-delivery receipts and benchmark-native scoring. Their reported results
  remain separate from CodeGraph workflow-benefit claims.

### Changed

- Use pinned Pyrefly 1.4.0 as the default Python graph provider, with explicit
  scip-python selection and fallback, source-scope checks and native parity.
- Prepare deferred Python graphs in the background and answer from source
  retrieval while graph preparation is still running.
- Accept dirty checkouts during CodeGraph setup, reject stale indexed queries
  after edits and reload explicitly rebuilt indexes in the same MCP session.
- Share the architecture reader between prepared and visitor Wikis, show
  unavailable visual coverage and preserve source-pane layout during navigation.
- Add camelCase parts to BM25 tokens and retain validation-test candidates
  without crowding out implementation matches.

### Fixed

- Refresh compatible locked HTTP/crypto dependencies and frontend build/test
  dependencies for the release candidate.
- Refresh deferred retrieval after source edits, retain stale-source detection
  across reloads, and cancel owned graph builds during MCP shutdown.
- Preserve call-chain source lines, delivery budgets and delegation; retain
  uncertainty for bounded or ambiguous same-named method searches.
- Resolve Python names in enclosing function scopes, reject rebound receiver
  fields, and prevent PEP 695 names from inheriting their owner's identity.
- Recover Python module, field and wildcard-reference identities; bind retrieval
  seeds to indexed spans and retain complete requested definitions within source
  delivery limits.
- Cover Go test files and nested modules, preserve LSP replies across reads and
  idle drains, and bound language-server teardown.
- Preserve source authority across ignored cache churn and publish scip-python
  indexes only after the indexer finishes, without analyzing caller site-packages.
- Bound SCIP test-fixture retries and failure cleanup; repair schematic map
  routing and title/tag overlap.

### Removed

- Retired the source-only H1 hybrid-index experiment. Product storage remains
  Wiki-only; manifest-bound indexes and portable artifacts remain file-based.

## [0.2.4] - 2026-09-26

### Added

- Source-only model-planned grep followed by Jev reranking, using one
  user-owned OpenRouter credential from CLI or MCP. The optional `grep` extra
  bundles ripgrep; the route does not require embeddings, a GPU or an index.
- OpenRouter S256 PKCE login and credential management, with supported OS
  keyrings and an explicit private POSIX file fallback. `codenib init`
  registers the source-only route through native Claude Code and Codex CLIs.
- Static export of precomputed story Wikis with source citations, page maps,
  architecture visuals and CodeNib backlinks. Public browsing needs no model
  calls or live Wiki backend.
- Optional browser OpenRouter trials on explicitly enabled static public Wikis.
  The browser owns authorization and model requests; a separate bounded CPU
  service returns source-checked grep candidates without receiving a model key.
  Default static browsing still makes no model calls. Actual provider consent
  and production-host acceptance remain preview deployment gates.
- Jev reranking through OpenRouter's Decisions API, selectable with
  `rerank_strategy="decisions"`. The typed client supports Noul, Choice, and
  Score questions; reranking uses bounded batches and normalized relevance
  scores while preserving first-stage candidates when a request fails.

### Changed

- GitHub Pages previews default to the `fast` preset, avoiding embedding
  downloads. Generated story Wikis remain a separate, explicit generation and
  cached-export path.
- Present source-linked agent setup, a recorded agent session, retrieval
  evidence, language capabilities and sourced tool comparisons prominently
  in the README and homepage.
- Bind the retrieve/rerank pipeline's BM25 source reads to its repository root
  so rerankers receive candidate code when invoked from another directory.
- Bound each built-in Wiki generation-lock acquisition to a 30-second wait. A
  timed-out waiter does not interrupt the owner or start duplicate generation,
  and a later request can reuse the owner's published result.
- Wiki cache audits and prewarm dry runs now copy an existing, quiescent
  `wiki.sqlite3` into a private temporary snapshot and inspect that snapshot in
  immutable read-only mode. They create no lock or SQLite sidecar beside the
  source database, do not initialize or change its schema or lock directory,
  and reject existing transaction sidecars or a source change while the
  snapshot is captured.

### Fixed

- Pass the installed package version explicitly to MCP initialization so
  `serverInfo.version` is populated with MCP Python SDK 2.2.0 (#779, #780).
- Support bounded multiline grep plans and Windows newline handling. Preserve
  Windows source authority when unrelated sibling directories change while
  retaining repository-root and ancestor-identity checks.
- Validate Wiki graph references separately from source paths, persist evidence
  as strict JSON and limit evidence ranges to the returned source lines.

### Removed

- Retired the one-release `agentwiki_*.json` compatibility path tracked by
  #749. AgentWiki no longer discovers, reads, writes, adopts, locks, or audits
  JSON cache files; persistence requires an injected `WikiStore`, while
  store-less callers remain in memory. Existing `wiki.sqlite3` entries and
  legacy files are not deleted. The Wiki cache audit report is now schema v2
  and reports only database entry and payload-byte accounting.

## [0.2.3] - 2026-09-03

### Added

- A Wiki-only `codenib.storage` facade exposing the domain-local `WikiStore`
  harness and SQLite WAL implementation, with versioned schema initialization,
  bounded canonical JSON, integrity checks, atomic publication, and
  cross-process generation guards.

### Changed

- AgentWiki, the web service, cache audit, prewarming, and Wiki benchmarking
  now use `wiki_cache/wiki.sqlite3`. Eligible source-compatible JSON entries
  remain available through read-through compatibility and are not rewritten or
  deleted.
- The supported product database boundary is now
  `codenib.storage.WikiStore`, with `SQLiteWikiStore` as its supported adapter.
  `RepoManifest`, BM25, FAISS, igraph, and portable context payloads remain file
  artifacts. Existing compiler caches use `artifact pack`; portable artifacts
  continue through `artifact verify` and `mcp --artifact`.
- The v0.2.3 release intentionally narrows the former storage API and CLI.
  Users who still need data from a v0.2.2 SQLite catalog must run `artifact
  materialize` with a pinned v0.2.2 environment before upgrading; the resulting
  portable artifact remains supported.

### Removed

- The optional Web `index_storage` configuration and its catalog-backed local
  runtime, retained BM25 activation, reconciliation, durable index-job
  orchestration, `/api/index-jobs` write/read routes, and index-status job or
  update-capability fields. Index status remains available as a read-only
  `RepoManifest` projection.
- The unreleased catalog-selected `codenib mcp` cold-start mode. Portable
  artifacts remain served through `codenib mcp --artifact [--repo]`.
- The unreleased `storage audit` command and `index --publish-retained` path.
  Those two batches removed 1,407 production lines and 1,742 dedicated test
  lines, including the audit execution path, eight index-only options, and
  three compiler exports; ordinary indexing remained unchanged in that batch.
- The post-v0.2.2 retained-storage benchmark gate, its manual Make target, and
  noncanonical readiness receipt. The report-only experiment had no product or
  CI workflow caller and could never report `promotion_eligible=true`; removing
  it deleted a 4,913-line harness, 3,468 test lines, 367 evidence lines, 148
  documentation lines, eight Make variables, and one manual target.
- The unreleased `codenib jobs` execution stack and catalog schema v5 through
  v8. This removed eight production modules (9,615 lines), twelve dedicated
  test modules (22,170 lines), 73 lazy exports, two interruptible CAS methods,
  one command with two execution paths, and four schema migrations; changes
  inside retained files bring the batch total to 21,214 production and 29,352
  test lines removed.
- The generic retained-storage surface formerly published by v0.2.2 through
  `codenib.storage`: its schema-v4 SQLite catalog and local CAS, `artifact
  import-cache`, `artifact materialize`, and the retained compiler bridge. The
  name `codenib.storage` now resolves only to the Wiki database facade. Normal
  index, Wiki, portable-artifact, publish, and MCP paths are unchanged.
- The catalog-backed clangd FactBatch publication/reuse experiment and its
  profiling target. Provider-neutral FactBatch models, resolvers, native buffer
  transport, and the promoted clangd query index remain independent of storage.

## [0.2.2] - 2026-08-21

### Added

- Persistent, exact repository-relative source exclusions through
  `--exclude-dir` and `--clear-exclude-dirs`, with one recorded policy reused
  by CodeGraph, indexing, MCP, Wiki, Web, and public compiler entry points.
- Manifest 1.2 source-selection identities and builder receipts, while retaining
  strict read compatibility for manifest 1.1 artifacts.
- Authenticated optional SCIP occurrence-sidecar receipts bound to the same
  owned symbol-graph generation as `graph.pkl`.

### Changed

- Authenticated indexing now accepts absolute symbolic links only when their
  lexical target remains inside the same pinned repository authority. Expo,
  CocoaPods, and pnpm-style contained link layouts no longer require a broad
  default-ignore rule.
- CodeGraph status reports the effective source selection, and Wiki, publish,
  doctor, and toolchain flows reuse it instead of silently widening the source
  surface.
- Manifest-bound C and C++ queries temporarily use the verified persisted
  symbol graph instead of consuming project-local clangd postings directly.

### Security

- Source paths, graph artifacts, native query routes, and retained manifests
  are checked against the same authenticated source selection before they can
  be published or served. Unproven native routes fail closed to the persisted
  graph.
- Zoekt builds use a fixed commit-tree contract, private generation
  publication, and an authenticated shard-tree receipt; custom exclusions are
  rejected until the backend can prove that narrower surface end to end.
- Authenticated MCP `search_zoekt` serving uses a retained Linux `/proc`
  descriptor snapshot. Other platforms fail closed until they have an
  equivalent immutable runtime handoff.

## [0.2.1] - 2026-08-14

### Added

- A one-command `codenib codegraph init` path that installs repository-aware
  graph providers, builds BM25 and symbol-graph views, and configures installed
  Codex and Claude Code clients through their native MCP CLIs.
- Machine-readable CodeGraph status, idempotent client receipts, safe uninstall,
  and a no-write dry run.
- Installed-wheel black-box coverage for `explore_context`,
  `dependency_subgraph`, both client contracts, repeat initialization, and
  checkout cleanliness.

### Changed

- The primary agent quickstart now leads with the local, model-free CodeGraph;
  the Wiki and semantic routes remain available as independent product paths.

### Security

- Client setup refuses unmanaged name collisions and drifted managed
  registrations. Uninstall removes only receipt-owned entries and preserves
  repository indexes.

## [0.2.0] - 2026-08-05

### Added

- A build-once distribution path that publishes a static Wiki and a verified,
  commit-addressed context artifact for local or MCP reuse.
- Capability-aware `search_context` serving through the official
  `ai.codenib/codenib` MCP package, plus managed package-level SCIP and LSP
  providers selected from repository languages.
- Native repository-exploration adapters and quality-constrained token and
  cost reports for supported agent localization policies.

### Changed

- Hybrid BM25+dense retrieval is the recommended installed default when the
  semantic extra is present; the base package retains an explicit no-model
  BM25 path.
- Repository filtering, graph definition provenance, and TypeScript/TSX import
  edges use updated builder contracts. Incompatible 0.1 views rebuild once;
  compatible 0.2 views remain reusable.

### Security

- Downloaded context artifacts are inventory-checked, source-bound, and reject
  unsafe archive members before any view is loaded.

## [0.2.0a2] - 2026-08-05

### Added

- A capability-aware `search_context` MCP tool and version-matched metadata for
  publishing the local stdio server as `ai.codenib/codenib` in the official MCP
  Registry.
- A repository-aware `codenib toolchain` command that detects graph and LSP
  providers from the language registry, installs pinned package-managed tools
  under `~/.codenib/toolchains`, and reports system or project prerequisites
  without invoking `sudo` or mutating the target checkout.

### Changed

- Local `index` and `wiki` commands now select semantic hybrid retrieval when
  the semantic extra is installed and explicitly report the no-model BM25
  fallback otherwise. The reusable Pages workflow selects semantic retrieval
  by default and caches its pinned local embedding model; `fast` remains an
  explicit no-model route.
- CodeNib processes automatically prefer the managed tool directory, removing
  the shell `PATH` export previously required after source-checkout installs.
- The public quickstart recommends BM25+dense serving and uses a normal,
  version-pinned PyPI command instead of exposing a TestPyPI wheel URL.

## [0.2.0a1] - 2026-08-05

### Added

- A reusable GitHub Pages workflow and composite Action that build a no-model
  static Wiki plus a commit-addressed BM25 context artifact. Semantic builds
  can use a pinned local CodeRankEmbed model or an explicit OpenAI-compatible
  embedding endpoint.
- Portable context artifacts with complete file inventories, source identity,
  capability metadata, and an artifact-backed MCP path that reuses BM25 and
  vector views without rebuilding the repository.
- Secret-free inference route identities for local and remote embeddings,
  compatibility fingerprints, provider-aware diagnostics, and fail-closed
  handling of the retired GitHub Models service.
- A native repository explorer with selective view loading and revision-pinned
  compatibility layers for SWE-Explore, Agentless, CoSIL, LocAgent, and
  OrcaLoca SearchAgent contracts.
- Quality-constrained cost reports that pair localization success with token,
  USD, and amortized build cost rather than reporting cost without a quality
  denominator.
- Graph schema 5 records semantic symbol kinds, explicit definition
  provenance, and anchored TypeScript/TSX import and re-export edges.

### Changed

- Static Wiki exports now preserve mount paths, source citations, generated
  pages, and dependency data while keeping query engines in the local or MCP
  runtime.
- Pull requests build and inspect distributions once; the complete
  cross-version and installed-service release matrix runs on `main`, release
  tags, and explicit TestPyPI dispatches.
- Static navigation and source adapters no longer treat reference-only symbol
  provenance as a definition location. Existing schema 4 graph artifacts need
  a one-time `codenib index <repo> --preset graph --rebuild`.

### Security

- Downloaded context artifacts reject pickle payloads, unsafe archive paths,
  symbolic and special files, unbounded expansion, inventory mismatches, and
  source checkouts that do not match the recorded commit and fingerprint.
- GitHub artifact downloads verify the API digest and never forward the GitHub
  bearer token to redirects. Pages publication scans outputs for configured
  credentials and rejects secret-bearing fork execution paths.

## [0.1.0] - 2026-07-26

### Added

- A unified `codenib` CLI with `index`, `wiki`, `mcp`, and `doctor` commands.
- A two-command local Wiki path with automatic language detection and reusable
  repository manifests.
- Fast, semantic, and full indexing presets with explicit optional
  dependencies.
- A deterministic static Wiki that requires no LLM credentials.
- A source-linked MCP server for retrieval, graph, and static navigation tools.
- Multi-view incremental maintenance and evaluation infrastructure.

### Changed

- Renamed the maintained package, command, state, and protocol namespace to
  CodeNib.
- Reduced the default installation to the BM25 and Wiki runtime; model, graph,
  dataset, MCP, and agent dependencies now use named extras.
- Made public package imports lazy so CLI startup does not initialize model or
  graph runtimes.

### Security

- Prepared secretless PyPI publishing through a dedicated GitHub Actions OIDC
  workflow.

[Unreleased]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.7...HEAD
[0.2.7]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.6...v0.2.7
[0.2.6]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.5...v0.2.6
[0.2.5]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.4...v0.2.5
[0.2.4]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.3...v0.2.4
[0.2.3]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/sysevol-ai/CodeNib/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/sysevol-ai/CodeNib/compare/v0.1.0...v0.2.0
[0.2.0a2]: https://github.com/sysevol-ai/CodeNib/compare/620a82d...78e12ac
[0.2.0a1]: https://github.com/sysevol-ai/CodeNib/tree/620a82d
[0.1.0]: https://github.com/sysevol-ai/CodeNib/releases/tag/v0.1.0
