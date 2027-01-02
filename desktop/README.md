<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# CodeNib for macOS

A Mac app for working on your repositories with your own coding agent, Claude
Code or Codex. One window lists every repository you add, a folder on your Mac
or a GitHub repository it clones for you, with its tasks first: each is one
conversation with an agent, about a question or a change. The repository's
files, README and docs open beside it.

Select words on a page to comment on them, ask the agent about them, have it
propose a better paragraph, or request a change to the code. Notes and answers
sit in the margin beside the words they are about; proposed paragraphs and
code changes wait on the board until you accept or discard them. Each file
lists the pages that cite it, as each page links to the code it cites.

A repository is one entry however many checkouts it has. Its Wiki is built
once, on one checkout (the Wiki source); every other checkout, whether a
worktree, a task's worktree or another clone on this Mac or on a machine you
reach over SSH, is listed under it and shows how it differs from the Wiki.

For each repository the app runs `codenib wiki` in the background, started
when you first open it and stopped when the app quits (on a host it keeps
running; see [Hosts](#hosts)). Everything stays on your own machines: the
services listen on `127.0.0.1`, the window reaches them only through the app
(which holds their session keys), notes and tasks are files under `.codenib/`
in the checkout, and tasks run on your own agent's sign-in.

The app carries its own CodeNib: a relocatable Python with this checkout's
CodeNib installed and the grammars it reads code with, so a Mac needs nothing
else, and opening a repository downloads nothing. Questions and changes still
run on the Claude Code, Codex or Antigravity you have installed and signed in to.

## Install

CodeNib needs an Apple silicon Mac with macOS 12 or later. This command
installs the newest release in Applications, and run again later, updates it:

```bash
curl -fsSL https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/desktop/scripts/install.sh | bash
```

Or download the disk image from the newest
[CodeNib for macOS release](https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22),
open it and drag CodeNib to Applications. Your repositories, notes and settings
are kept through an update.

From 1.0.0-beta.1 on, releases are signed and notarized by Apple, so they open
with a double-click. The app looks for a newer version once a day and says so
in the sidebar; a click installs it and restarts. Version 0.1.0 cannot update
itself: install a newer one over it once.

### Try a build before it is released

Every pull request that touches `desktop/` builds the app. Download
`CodeNib-macos-apple-silicon` from its run's artifacts, and install the disk
image in it from a checkout:

```bash
desktop/scripts/install.sh path/to/CodeNib.dmg
```

Such a build is not notarized, and does not update itself: a click on a newer
version opens the download page. If you open its disk image by hand instead,
macOS stops the app the first time. Close the warning, then open System
Settings, then Privacy & Security, and choose **Open Anyway** for CodeNib. The
button shows for a while after the blocked attempt.

## Choose a project

Every new thread is about one project, named right under its box. Click the
name to choose another; what you have written goes along. The list finds a
project from wherever it is:

- **Recent**: the projects in CodeNib, the ones you worked on last first. Each
  is listed once and says which machines have it.
- **On GitHub**: your own repositories, once you are signed in. For any other,
  paste its address or type `owner/name`.
- **Choose a folder…**, or type its path. **A folder on another machine…** is
  the same over SSH.
- **Start from scratch…**: a new, empty project. Give it a name, or just type
  one that nothing has yet.

A folder opens at once. A GitHub project, or a new one, waits until you send:
it is then cloned or created in `~/CodeNib` on the machine chosen beside it, and
the thread starts by itself. Until then the sidebar lists it with your unsent
thread, and nothing is made anywhere. You can change the folder first.

A new project is a folder with a git repository and nothing else in it.
CodeNib does not put it on GitHub.

**Open a project**, in the sidebar, has the same list for when you have nothing
to say yet, and clones or creates at once. With no project in CodeNib yet, it is
the first page. **Open on**, below the list, names the machine: this Mac, or a
host of your `~/.ssh/config`. Choose it first, and the folders you type or pick
are that machine's, and a new copy is made there. A project that the machine
does not have yet goes there with the first thread you send.

## Checkouts and worktrees

**Docs and files**, on the right of the window (⌥⌘B), lists a repository's
checkouts above its docs and code:

- **Wiki source**: the checkout the Wiki is built on, marked *Wiki*.
- **Worktrees**: every worktree `git worktree list` knows, including ones
  you made in a terminal or another tool.
- **Task worktrees**: a change you asked the agent for runs in a worktree of
  its own, on the branch `codenib/task-<id>`, listed with the task's state.
- **Clones**: other clones of the same repository, here or on a host.

The app knows a repository by its origin address (`git@github.com:a/b.git`
and `https://github.com/a/b` are the same repository), or, without one, by
its first commit. If you gave a server a name of your own in `~/.ssh/config`,
such as `github-work` for a second GitHub account, `git@github-work:a/b` counts
as the same repository too. Adding a folder that is another checkout of a repository
already in CodeNib joins that repository instead of starting a second Wiki.

A project is a whole repository, since an agent works on a copy of all of it.
Choose a folder inside one and the repository opens, with a line that says so.
A project that an earlier version saved on such a folder says it too and offers
to open the repository; its threads and notes stay where they are.

A folder on this Mac that git does not keep opens as well, to read. Agents need
git for their copy, so the box offers **Start git here**: it runs `git init` in
the folder, changes no file and commits nothing. Without a `.gitignore`, the
usual keys and installed packages (`.env`, `node_modules/`, `.venv/` and the
like) are left out, by the repository's own `.git/info/exclude`. A folder that a
repository ignores, or that only your home folder's repository contains, counts
as one without git.

Choose a checkout to read the Wiki as it applies to that checkout. A line under
the title bar says how many files it changed since it branched from the Wiki's
commit and which pages explain that code; paragraphs and sources citing a changed line are
marked, and so are the areas on the Map. A file the Wiki's branch also changed
since then is matched by file, not by line, since its line numbers moved. When
a clone lacks the Wiki's commit, the line offers to fetch it.

**New worktree** (the + beside *Checkouts*) makes one on a new or existing
branch in `~/CodeNib/worktrees/<owner>/<repo>/<branch>`. Right-click a
checkout to open it in Terminal or in [herdr](https://herdr.dev) (when it is
installed there), show it in Finder, remove a worktree (its branch stays), or
build the Wiki there instead. Notes, tasks and page edits live in the Wiki
source's `.codenib/`; building the Wiki on another checkout of the same
machine copies them along, never over that checkout's own.

## Hosts

A repository, or one of its clones, can live on a machine you reach over
SSH. **Accounts**, then **Hosts**, lists the hosts you added. Add another
from the list of hosts in `~/.ssh/config`, which filters as you type, and
CodeNib checks what it has: git, CodeNib, and whether Claude Code, Codex or
Antigravity is installed and signed in there. **Install CodeNib** sends the CodeNib
this app carries to the host and installs it, which takes a few minutes. After
an update of the app, press **Update CodeNib** there to bring the host up to
the same version. If CodeNib runs there by another command, such as a virtual
environment's, enter it instead.

### Choose where a thread runs

Under a new thread's box stands [its project](#choose-a-project) and, beside
it, the machine it runs on. Click the machine to choose another: this Mac, or a
host you use. Each line says in which folder the project is there, *not there
yet*, or *offline*. **Add a machine…** lists the rest of your `~/.ssh/config`.

Choosing a machine that does not have the project changes nothing yet. When you
send, CodeNib puts the project there and then starts the thread, also when you
look at something else meanwhile. You can change the folder first; if the
project is already in the one you name, that copy is used as it is. If CodeNib
is missing on that host, it is installed first.

The thread runs with the agent, model and mode it had when you sent it.
Files you added go along; if one cannot be sent over, the thread does not
start, and sending again tries it again.

The host clones the project itself, with its own access to GitHub or to
wherever the project comes from. If it has none, you can send this Mac's copy
over SSH instead: the committed files with their history, not your uncommitted
edits. A project that is only on GitHub is cloned to this Mac for that first.
Your GitHub sign-in is never sent to a host.

A project is in the sidebar once, whatever machines it is on. Its threads from
all of them stand in one list, those that work or wait for you first; one that
is not on this Mac has its machine's name at the end of its row. When a machine
does not answer, its threads stay in the list as they were last seen. The **…**
menu asks which machine you mean before it restarts or removes anything.

Each machine still keeps its own notes, tasks and agent sign-ins.

### Open a project that is on a host

To open a repository on a host, choose **Open a project**, then **Another
machine**, pick the host, then the checkout's folder: the field starts at your
home folder on the host and lists the folders that complete what you type,
with git checkouts marked; arrow keys and Return pick one. A folder without
git does not open there: run `git init` in it first. The app uses
your own SSH setup in batch mode (keys, agent, `~/.ssh/config`) and never
asks for a password; one shared connection per host serves every command.

A Wiki source on a host runs `codenib wiki --port 0 --api-port 0` there,
detached from the SSH session, so it keeps working, and its tasks keep
running, while this Mac sleeps. The app reads the service's address from its
log (under `~/.codenib/app/` on the host) and forwards a local port to it on a
connection of its own. If that connection drops, the app opens it again by
itself, at once when this Mac wakes from sleep. The host's name says that it is
reconnecting; after half an hour without success the repository says so and
**Try again** reconnects to the running service. Removing the repository, or
**Restart CodeNib for it**, stops the service on the host.

Files, states and an agent's steps all come over that one connection. It is
compressed and kept open, and the host sends each step as it happens. That
needs the same version of CodeNib on the host as in the app: with an older one
the app still works, but asks every half second, and says only that the agent is
working.

## Tasks

A repository opens on a box. Say what should change, or ask, and press Return;
the agent decides which it is. The conversation opens in the middle of the
window: your words, what the agent read, edited and ran, and its answer. The
sidebar lists the repository's tasks, those that work or wait for you first.

While the agent works, the last line says what it is doing: thinking, reading a
file, running a command or writing, and for how long. Work it hands to a
subagent is a line in the conversation, and is listed under the task in the
sidebar while the task works or is open; click either to follow its steps.

An agent on this Mac keeps it from falling asleep by itself until it is done,
also while it waits for your answer; the screen may still go dark. Closing the
lid still puts the Mac to sleep, and the agent goes on when it wakes. Set
`CODENIB_KEEP_AWAKE=0` to let the Mac sleep as usual. When the connection to the
model drops, Claude Code and Codex try again by themselves; the conversation
says so only when that takes more than a moment.

What you open from a conversation appears on its right. A path the agent names
(`shop/pricing.py:17`) opens there at that line, ready to edit in the task's own
worktree, with go to definition and references. For a file the task changed,
**Changes** and **File** switch between its diff and the file. The conversation,
the file and the docs and files stand side by side, and you can drag the edges
between them. Where a small window has no room for all, the sidebar steps aside
until you close one.

To see a project's web page, press ⌘K and choose **The project's web page**, or
click an address such as `localhost:3000` in the conversation. Start the
command that serves it, or type an address such as `localhost:3000`; the page
opens in a tab. It is served from the task's own worktree, so you see the change
before you merge it. When the look of a page matters, the agent can also take a
picture of it, which shows in the conversation. This needs Chrome, Edge, Brave
or Chromium, and a project on this Mac.

To find code without knowing its name, press ⌘K and describe it in two words or
more: **Related code** lists the functions that match best.

Beside a conversation, CodeNib shows what its change touches: the files it
changed, the code elsewhere that uses the functions it edited, the docs about
that code, and your notes on it. In the files below, a mark shows what the
agent has read or changed, and where it is now.

### Make a kernel faster

In a project with C, C++, CUDA or Metal code, ask for a function to be made
faster: *Make `cdist_euclidean` faster; we call it with 1,000 by 1,000 points,
sometimes with 10,000.* The conversation then ends in a sheet that fills as the
agent works, with a chart on top: a column for each version, in the order the
agent tried them, and a line that steps down when one takes the lead.

- **Every turn is a dot.** CodeNib times a version in up to 18 turns against the
  code before, and each turn appears as it is taken. Dots close together mean
  that the time is steady; a red one is a turn that the version lost.
- **The bottom of the chart** is the least the kernel could take. If that is too
  far below to draw, an arrow says how low it is.
- **The lane under it** shows how much of its time each version waits for
  memory, so that you see when the next idea has to be another one.
- **The three readings** above are of the version being timed. Point at a column
  or a row to read another one.

Below the chart, the same in words:

- **Why it is slow.** Before anything is changed, CodeNib runs the kernel and
  shows how much of its time is waiting for memory, the lines that take it, and
  the least it could take: moving its data once, with nothing computed.
- **Experiments.** The agent can time the kernel with something left out, for
  example its arithmetic, to see what the reads take alone. Such a run answers
  wrong and is no version. Pick the version it was made from to see it, with the
  share of the time that is left. That is not the least the kernel could take:
  the reads themselves can often be done in a quicker way.
- **Each version.** The agent tries one idea at a time. A bar on the same scale
  shows what each one takes, with the share it saves. A version whose answer
  is off is marked wrong and not timed.
- **Which one is best.** The best version so far runs beside each new one. A
  saving in green was a real step ahead of it; one in grey was not, however
  much it saves over the code you started from.
- **At other sizes.** What is quick at one size can be slow at another. A faster
  version is also timed at up to three other sizes the kernel is called with.
  Where it takes longer than the code you started from, its row says so in
  amber: *Slower at n 16,384, +26%*.
- **Your turn.** The arrow beside a line puts that line in your message, so
  that you can say what to try there. **Keep** makes a version the change; it
  is measured once more first. You need not wait for the agent: **Keep** is
  there as soon as a version was measured, and ends the agent's turn. **Go
  back** returns to the code before.

CodeNib does the measuring, not the agent. The old and the new code take turns
on data neither has seen, and a gain counts only when it shows in nearly every
turn. What counts as the right answer is fixed before the first version. The
kernel is built and run by CodeNib, outside the agent's sandbox. On a Mac it can
write only to temporary folders; elsewhere it runs with your rights, as the
project's tests do after a change.

If the code is one that nobody has measured, **Measure** below the conversation
does it. On a Mac that also works for the first change to a Metal kernel that
reads one picture and writes another.

To find what waits for memory, CodeNib runs the kernel a second time with all of
its data squeezed into one small piece of memory, so that it is always close
by. The kernel does the same work; the time that goes away was waiting. The rest
is not all computing: a kernel that follows a list of indexes also loses time on
reads that are close by but out of order. The sheet does not tell that apart by
itself; an experiment without the arithmetic does.

The numbers hold for the machine the project is on, and for the sizes named
above the sheet. At the other sizes only a loss is looked for, in at most twelve
turns, so one of a few percent can go unseen; the sheet then says that no loss
could be told from chance. A size that takes less than a tenth of the time is
checked for the right answer and not timed.

| Kernel | Needs | Not shown |
| --- | --- | --- |
| C, C++ | A compiler | |
| CUDA | `nvcc` and an NVIDIA GPU; an idle one is chosen | The lines, where the GPU's owner does not let you sample it |
| Metal | A Mac; macOS 26 or later for the wait for memory | The lines |

In a project with GPU kernels (CUDA or Metal), a finished change also says which
kernels it ends up in. One function in a shared header can be built into
several, and a change that speeds up one may slow down another, so this is the
list to measure before you merge. Each line gives the kernel, how many builds
of it there are, and the place that uses the function; point at it to see the
calls in between. A CUDA kernel that nothing starts is marked. The list comes
from reading the source and needs no compiler, so it can miss a kernel that is
reached in an unusual way, such as through a table of functions.

Below the kernels stands what the edited functions read from far memory more
than once: `device` memory in Metal, `global` memory in CUDA. Each line names
the element, the line that had it first, and whether your change made it so.
Click one to see it in its file; the list stays beside the code, so you can go
on to the next. In the review, an arrow beside each line of kernel code shows
which memory it reads from or writes to; it is dotted where that depends on the
code that calls it. This too comes from the source. It does not say what a read
costs or which one is slow.

Not all code can be followed this way. *Memory not fully followed* names the
edited functions where a line, or all of it, was not, and in the review such a
line has a dotted line without an arrow. A function that is not named there was
read to its end.
[The guide](../docs/guides/kernels.md) says how to read it.

Write again at any time. The agent reads a message sent while it works at its
next step; until then you can take it back from Claude Code, not from Codex or
Antigravity. A slash command and an agent still planning get it when the turn is done, even if
you are reading something else by then. **Send now** (⌥⌘↩) stops the agent to hear it at once. `@` names a file, `/`
runs one of the agent's commands and, in a change, `!` runs a shell command in
its worktree.

In a mode that asks first, such as Manual, the agent's request stands where you
would write, with the lines it wants to change or the command it wants to run.
It stays in sight while you scroll. **Allow**, **Allow all like this** and
**Don't allow** can be clicked, or chosen with ← and → and given with ↩. Esc says
no to that request, and the agent goes on without it; if a file is open beside
the conversation, Esc closes that first. Typing brings the box back under the
request.

To try something without losing what you have, send it to a fork: a new task
that starts from this one's code, while this one stays as it is. ⌘↩ forks from
the end of the conversation; the fork button beside an earlier reply goes back
to that point, code included. With Claude Code the fork also remembers the
conversation up to there. Finish it like any change, or merge it back into the
task it came from.

In the review (⇧⌘R), click a line's number to comment on it, also on a line the
change removed. Comments stay on their lines while you read on, and go to the
agent together. Each answer comes back under the line you asked about. If the
agent stops before it answers one, that comment waits to be sent again.

Comments and answers are saved in the repository, in `.codenib/notes/`. Commit
that folder to have them on another machine or show them to someone else.

| Keys | |
| --- | --- |
| ⌘N | Start a task |
| ⌘T | Go to a task, in any open repository |
| ⇧⌘[ and ⇧⌘] | Previous and next task |
| ⌘L | Write to the agent; Esc goes back to reading |
| ⌘↩ | Send to a new fork |
| ⌥⌘\ | Show or hide the task beside a file |
| ⌥⌘B | Show or hide the docs and files |

⌘/ lists the rest.

## Tasks in their worktrees

A change runs in a worktree of its own, in
`~/CodeNib/worktrees/<owner>/<repo>/<task>` on the machine where the Wiki
runs, and stays there until you finish it. It starts from your files as they
are: edits you have not committed, ignored files such as `.env`, installed
packages and submodules are all there. Claude Code runs with your own settings;
a repository's settings, skills and MCP servers count once you have trusted its
folder in Claude Code. A follow-up continues the same agent
session in the same worktree. On a Mac, Antigravity runs inside a sandbox: it
writes in the worktree, temporary folders and its own data folder only, so it
cannot commit, and a question changes nothing in the project. It can still read
other files and use the network. The conversation is not a terminal; **Open in
Terminal** is there when you want one.

Finish a change from its task or its review:

- **Merge into** the Wiki source's branch: the worktree's changes are
  committed on `codenib/task-<id>` and merged; the worktree is removed. Edits
  you have not committed stay as they are, and what you staged stays staged; if
  one is in the way, or the merge conflicts, nothing changes and the app says
  why.
- **Push and open a pull request**: the branch is pushed and a pull request
  opened with the GitHub CLI when it is installed (else GitHub's compare page
  opens). You read and change its title and description first. If the thread's
  agent wrote none, one is written from the change and the repository's
  template, on your own Claude or Codex plan. The worktree stays.
- **Review the change** to apply it hunk by hunk to the Wiki source's working
  tree, as before.
- **Discard** removes the worktree.

A thread goes on after you merge its change. Write to it again and its
worktree is made again at the same path, from your code as it is now, and the
agent carries on in the same session. What it changes from there is a new
change to review. After a change you applied hunk by hunk or discarded, one
with a pull request, or one asked on a branch that is not checked out, a
message starts a new task on the same thread instead.

A worktree is put away to free its disk space when its task has not been opened
for seven days, and made again when you open it. One with an edit, or an ignored
file that is nowhere else, stays; so does one you lock with `git worktree lock`.
Packages installed only there have to be installed again.

Questions still run read-only in the Wiki source; they need no worktree.

## Several agents on one goal

Claude Code and Codex can start agents of their own, by themselves or when you
ask. CodeNib shows what each of them does; there is nothing to set up.

- **Subagents** look something up or do a part of the work. Each is a line in
  the conversation that opens what it was asked, read, ran and wrote. Codex
  works on up to four at once.
- **A workflow** is a script that Claude Code writes to start many agents in
  phases, such as reviewing every file first and then checking what was found.
  Ask for one with "use a workflow". Its line says which phase it is in, how
  many agents are at work and how many are done; click it for all of them by
  phase, and for the script. In Manual mode you read the script and press
  **Allow** before anything starts. Codex has no workflows.

They all work in the one copy of the code that the thread has, so there is one
change to review at the end. Each agent counts against your plan.

Use several for parts that do not depend on each other. In our test of 103
coding tasks a team of agents solved no more of them than one agent did, and
cost half as much again. So CodeNib never splits a goal by itself; that is for
you and the agent to decide.

Up to three threads work at once; set `CODENIB_TASK_PARALLEL` to change it.

## Ask CodeNib

**Ask CodeNib** in the sidebar is for work that spans projects or agents. Say it
in one sentence: "In shop, have Claude fix the failing tests, then let Codex
review the change." CodeNib starts the threads, follows them, passes on what one
found to the other, and reports. It runs on Claude Code, Codex or Antigravity, as any
thread does, and counts against that plan.

- **Each step is a way in.** The conversation shows every thread it started,
  who works in it and whether it waits for you. Click one to open it.
- **You keep the last word.** CodeNib cannot merge a change, allow a permission
  or agree to a plan. It says which threads wait for you. It leaves a thread
  that asks before it acts with its agent; only you can hand that one over.
- **It changes no code itself.** The work happens in the projects' own threads,
  each in its own worktree.
- **Its threads do not ask first.** They run in Auto, even if you chose Manual or
  Accept edits for the threads you start yourself. A thread that goes on from one
  that asks keeps asking.

### Another agent in the same thread

When a thread rests, choose another agent in the bar below it. It goes on in
the same files and is told what was said that it has not heard. Going back
works the same way: each agent keeps its own session, model and permissions, and
hears only what it missed.

### From a terminal, or from your own agent

`codenib app` does the same from outside the window. A thread is named
`<project>#<id>`:

```bash
alias codenib="/Applications/CodeNib.app/Contents/Resources/python/bin/python3.12 -m codenib"
codenib app open ~/code/shop
codenib app start -p shop "Fix the failing tests"
codenib app wait shop#7r049t
codenib app hand-over shop#7r049t codex "Review this change; edit nothing"
codenib app read shop#7r049t
```

To give the same tools to an agent you run yourself, add them as an MCP server:

```bash
claude mcp add codenib-app -- /Applications/CodeNib.app/Contents/Resources/python/bin/python3.12 -m codenib app mcp
codex mcp add codenib-app -- /Applications/CodeNib.app/Contents/Resources/python/bin/python3.12 -m codenib app mcp
```

It works with the projects open on this Mac; projects on an SSH host are not
listed. Only programs running as you can use it, and at most 40 threads can be
started in an hour in one project.

## Exact names in Python, TypeScript and Rust

Going to a definition, finding uses and *Why* read a symbol graph the app
builds in the background when a project opens. Building it installs nothing
into the project and runs none of its build scripts. C and C++ are the
exception: their graph needs a build, which runs in a copy.

| Language | Needs on your Mac |
|---|---|
| Python | nothing more |
| TypeScript, JavaScript | Node.js; the imports of packages resolve when `node_modules` is there |
| Rust | rust-analyzer (`rustup component add rust-analyzer`) |

Without the tool a language needs, names are matched in the text, and the app
says *matched by name*. In Rust, uses written inside a procedural macro are not
seen.

## The time machine

⇧⌘H, or its icon in the title bar, plays the last 120 commits: every line of
the code is a stroke, bright when it is written. Under the timeline, each of
your Claude Code and Codex sessions on this machine has a line with a dot for
each thing you asked. Beside the picture stand the request a commit came from,
the agent's answer and every file it changed. Choose a file to see each of its
changes and what was asked for then.

A request is tied to a commit by the lines the agent wrote after it. A commit
nothing matches says so and shows its message alone.

## History: why the code is the way it is

A file opened from **Files** lists, under *History*, the past agent sessions
that discussed it and the recent commits that changed it, newest first.
Expand a session to read the exchanges that name the file, each question with
the reply to it, quoted from the transcript; **Read the whole session** shows
the conversation without its tool output. A commit shows its message, the
functions it wrote lines in and, when later commits rewrote some of those
lines, which commits did.

A worktree's banner also lists the agent sessions that ran in it, with the
agent's last words and the changed files each session named: the reason a
branch changed, next to what it changed.

The records come from [repository memory](../docs/memory.md): the agents'
own transcripts of the sessions run in the repository's worktrees (which
agents' it reads is listed there) and the latest 200 commits, read on the
machine the Wiki runs on, with no model. A subagent's transcript is left out:
the lead agent spoke to it, not you. The index is built the first time you
open a file's history and kept in the repository's git directory. Set
`CODENIB_MEMORY=0` to turn it off.

## The board

The board gathers, from every repository and host, what waits for you: new
answers, changes to review, better paragraphs the agent proposed, and, when a
repository runs [`codenib threads`](../docs/threads.md), its GitHub threads.
There, replies the always-on agent drafted can be copied, opened, sent to
GitHub or discarded (nothing reaches GitHub until you send it), questions it
has for you are listed, and issues and pull requests with new posts link to
GitHub.

It opens on every project at once, and each card names its project. Pick a
project beside the search box, or *Open its board* in the project's menu in the
sidebar, to see that one alone. The cards of a project that is not open show as
they were last seen; clicking one opens the project.

It has four columns: To do, In progress, Review and Done. Write down work before
you start it: **+** writes a card for the project you choose, and opens that
project if it was not open. On a project's own board the card is for that project.
**Start** sets its agent to work at once; **Add to To do** keeps it for later.
*List*, beside *Board*, shows the same threads as a list, with the documents
that point at code that moved. There, each task says on which host and branch it
runs, and a change still at work opens on its worktree.

Archive a thread from the corner of its card, or with a right click in the sidebar.
It leaves both, and no longer counts as needing you. If its agent is at work, the
menu says *Stop and archive*: the agent is stopped first, and so is every version of
the card. What it changed so far stays in its worktree. *Archived*, beside the search
box, lists such threads, and **Restore** puts one back as it was, without starting its
agent again. To carry a thread on, open it and send a message; that puts it back too.

Drag a card to *In progress*, or press its play button, and its agent starts.
The thread then moves by itself: to *Review* when it needs you, and to *Done*
once you have settled it. A card can ask a question too: when its agent changes no
file, the card shows a new answer to read, with nothing to merge. Reading it leaves
it in *Review*; **Done**, on the card or at the top of the thread, moves it on.
While CodeNib runs its tests and checks its limits, the card says *Checking*. A thread dragged to *Done* opens its review, where you
merge it or open a pull request; nothing is merged by dragging.

A coloured sign in a card's corner marks what is not a thread: *Doc update*, for
[edits to your docs](../docs/doc-updates.md) that a Claude Code or Codex session
outside the app led to, *Wiki passage*, and *GitHub reply*, *question*, *issue*
or *pull request*. These wait in *Review*; click one to read it. When a thread of
the app leads to edits to the docs, its own card says so and stays in *Review*
until you accept or discard them.

A card can hold a change to two limits:

- **May change only** names files or folders, such as `src/auth, docs/*.md`.
- **Has to pass** is a command CodeNib runs in the thread's worktree instead of
  the project's tests, such as `npm test`.

CodeNib checks both when the agent is done. A change that breaks one goes back
to the agent once; if it still does, the card and the review say which. The
limits are checked after the work: they do not stop the agent from writing
another file in its worktree.

Both can stay empty. Any file may change then, and CodeNib runs the project's own
tests: `pytest`, `go test`, `cargo test`, or the `test` script of `package.json`.
A change with no tests to run says *Not verified* on its card and in its review.

### Several versions of one card

For work that is hard to get right the first time, let a card be done two or three
times and pick the best result. Choose *2 versions* or *3 versions* when you write
the card, and an agent and a model for each. It costs as much as that many threads.

Every version starts from the files as they are when you start the card, in a
worktree of its own, and CodeNib does not tell its agent of the others. Files that
git ignores, such as `.env`, are copied when that version's agent begins. On the board and in
the sidebar they are one card, which says how many are done and then how many
passed.

Click the card to compare them: what the check said, how much each one changed,
how long it took, and whether it changed test files. Versions that broke a limit,
failed the check or did not finish are folded away, with the reason. One that no
test was run on is not counted as failed; it says *Not verified*. Fill in *Has to
pass* to tell good versions from bad ones.

You pick; CodeNib neither ranks nor merges them for you. In a project from GitHub,
**Open pull request** shows a version's title and description, to read and change,
and then pushes it. The arrow beside it merges the version instead, into the branch
the card was started on, and pushes nothing; elsewhere that is the button. Either
way the others are put away: their worktrees go, their branches and conversations
stay, and **Bring back** opens one again. A worktree that holds something its branch
cannot keep, such as an ignored file you wrote, stays. **Take none** puts all of
them away. If none passed, open the thread of one and tell its agent what to change.

When all versions are done, one more agent reads them against each other. It is
given what each one changed without being told who made it, and says what they do
differently, for what input the result differs, what only one of them handles, and
what they have in common. That stands above the versions; it does not say which to
pick, and it can be wrong as well, so it gives the place of what it checked. Only
versions that did not fail are compared, and only if there are two. It costs as much
as one more thread and is done once: when a version goes on after that, the page says
so, and **Compare again** includes it. **Show all** opens a long comparison, or what
one version says, which are cut short so that all versions are seen at once.

*Compare them when all are done* in the card switches that off or chooses the agent
and the model. What a new card starts with is set in **Accounts**, under *Compare
versions*; at first that is an agent that made none of the versions, which has none
of its own to favour.

When the card was a question, each version is an answer, and there is none to pick:
the answers are compared in the same way. **Done** moves the card on, and **Open
conversation** under an answer lets you go on with that one alone.

Each version has to work without asking you, so a card with several needs *Auto* or
*Bypass permissions*.

To have more done, drag the card back to *In progress*. Write what to do next, or
leave it empty to have the task done again, and choose which versions it goes to.
Each goes on in its own conversation, with the changes it already made; for an
answer that knows nothing of the last one, write a new card.

## Repository docs and the Wiki

A repository's own docs are the Wiki's skeleton. The README and the docs under
`docs/` (and `CONTRIBUTING.md`, `ARCHITECTURE.md`, package READMEs, `.rst` and
`.mdx` files) are pages beside the generated ones, each listed under the area
of code it is mostly about. A doc's references to files and names are linked
to the code; one that no longer holds (a file that is gone, a name a module no
longer defines) is listed at the top of the doc with **Fix with** your agent,
which files the fix as a change. A generated page names the docs about its
code, or says none covers its area yet, and **Make it a repository doc**
asks the agent to write it into `docs/`, to review like any change. A
checkout's banner also lists the docs whose linked code it changed.

## Accounts

The app keeps no account of its own and never asks for a password. Accounts,
at the bottom of the sidebar, shows what it found.

- **Claude Code, Codex and Antigravity.** Whether each is installed and signed in. Install
  and Sign in open Terminal on the agent's own command, for you to run. The
  composer for each question or change has a switch between them, and the
  last pick becomes the default. Antigravity answers questions and makes
  changes; Wiki pages and the short explanations beside a change are still
  written by Claude Code or Codex.
- **GitHub.** **Open a project** takes a URL, an SSH address or `owner/repo`,
  finds your repositories by name when you are signed in, and clones into
  `~/CodeNib/<owner>/<repo>`, on this Mac or on a host you pick below the
  list. A public repository needs no sign-in. On this Mac, for a
  private one the app uses, in order: a token you pasted (kept in the macOS
  keychain), the GitHub CLI's sign-in, `GITHUB_TOKEN` or `GH_TOKEN`, and the
  token git already keeps for github.com. The token reaches git only for that
  clone, as a header, and is not written to disk.

**Sign in with GitHub** opens github.com in your browser, where you enter a
short code. If your organization uses single sign-on, you approve it on the
same page. When a repository still needs that approval, the app says so and
links to the page that gives it. A build of your own can use another GitHub
OAuth app with device flow turned on: set `CODENIB_GITHUB_CLIENT_ID` to its
client ID.

### Usage log

Accounts also has a usage log, off until you turn it on. It counts, per day on
your Mac's calendar, how often you opened each kind of view (Home, the board, a
Wiki page, Files, Map, Impact, Walkthrough, a review, and whether the page or
file was another checkout's), sent a note, a question, a change or a
follow-up, accepted or discarded a change, read a past session or commit
whole, and added a repository; and when the window opened or came back after
half an hour away. It is `usage.json` in the app's settings folder
(`~/Library/Application Support/ai.codenib.desktop/`):

```json
{
  "enabled": true,
  "since": "2026-12-08",
  "days": { "2026-12-08": { "app.open": 1, "view.page": 14, "view.files": 3, "task.question": 1 } }
}
```

The app process accepts only the event names in `src-tauri/src/usage.rs`, so
the file cannot hold repository names, paths, code or text, and CodeNib never
sends it anywhere. **Show in Finder** reveals the file, to share it yourself,
for example in a CodeNib study; **Delete the log** removes it and turns it off.

## Develop

On a Mac with Rust, Node.js 22 and Xcode's command-line tools:

```bash
(cd web && npm ci && npm run build)    # the Wiki frontend CodeNib serves
desktop/scripts/bundle-python.sh       # Python and CodeNib into the app
cd desktop
npm ci
npm --prefix app ci    # the window's own frontend
npm run tauri dev      # run the app
npm run build          # build CodeNib.app and the disk image
cargo test --manifest-path src-tauri/Cargo.toml
# git, ssh and a Wiki on a host, against a real SSH server you name (and,
# with CODENIB_TEST_REMOTE_CODENIB=<command>, starting CodeNib there):
CODENIB_TEST_SSH_CONFIG=~/.ssh/config CODENIB_TEST_SSH_HOST=<alias> \
  cargo test --manifest-path src-tauri/Cargo.toml works_over_ssh
# against the real GitHub and the agents on this Mac, with your sign-ins:
cargo test --manifest-path src-tauri/Cargo.toml --test live -- --ignored --nocapture
scripts/smoke-bundle.sh src-tauri/target/release/bundle/macos/CodeNib.app
```

Without the bundled runtime (`tauri dev` before `bundle-python.sh`), the app
uses a `codenib` on your login shell's `PATH` instead.

| Path | Holds |
| --- | --- |
| `app/` | The window: React, Tailwind and shadcn/ui in the Paper and Ink look |
| `src-tauri/src/lib.rs` | Saved repositories, one `codenib wiki` per repository, and the `api` command that forwards the window's requests |
| `src-tauri/src/workbench.rs` | Plain git and ssh: a repository's identity, its worktrees, how a checkout differs from the Wiki's commit, `~/.ssh/config` hosts, and the scripts that run CodeNib on a host. No Tauri, so its tests run anywhere |
| `src-tauri/src/terminal_env.rs` | The search path and proxy your terminal has, which an app opened from the Dock starts without |
| `src-tauri/src/checkouts.rs` | The commands for checkouts, worktrees and hosts, and the Wiki of a repository whose source is on a host |
| `src-tauri/src/github.rs` | Finding a GitHub token, looking up and cloning repositories |
| `src-tauri/src/placing.rs` | Putting a project on a machine: a clone made there, or this Mac's copy sent over SSH |
| `src-tauri/src/accounts.rs` | Whether Claude Code, Codex and Antigravity are installed and signed in, and their install and sign-in commands |
| `src-tauri/tauri.conf.json` | App name, window, content policy and bundle settings |
| `src-tauri/Info.plist` | Lets the app load the Wiki from `127.0.0.1` |
| `scripts/bundle-python.sh` | Fetches a pinned, checksummed Python and installs this CodeNib and its grammars into `src-tauri/resources/python/` |
| `scripts/smoke-bundle.sh` | Runs a built app's CodeNib on a small repository, offline: the Wiki, the symbol graph and a note |
| `scripts/install.sh` | Installs or updates the app from the newest release or a disk image |
| `scripts/check-notarizable.sh` | Checks every binary in a built app against what notarization asks for |
| `src-tauri/entitlements.plist` | The one exception the app needs from the hardened runtime: Apple events, to open Terminal |

`CODENIB_BIN` points the app at another `codenib`. Otherwise it runs its own,
and without one it looks on your login shell's `PATH`, then in `~/.local/bin`,
`/opt/homebrew/bin` and `/usr/local/bin`.

`app/tools/window-check.sh <out-dir> [codenib command]` does all of the following
on a small repository with a changed worktree and checks the workbench's
screens, and one task from its first words to its change, answered by a
stand-in for the agent (`app/tools/stub-agent.py`). It then opens the parts that
no stand-in makes, such as a thread that failed or a sign-in, with answers in
the service's place (`app/tools/window-parts.py`), in a wide window and in the
smallest one. The Desktop workflow runs it in WebKit, the engine of the app's
window, against the app's own CodeNib, and keeps the screenshots.

To check the window without a Mac, run `codenib wiki <repo> --no-open --api-port <port>`,
build the frontend (`npm --prefix app run build`), start
`python app/tools/preview.py 8735` and run `node app/tools/check.mjs <out>
'[{"path":"<repo>","name":"<name>","port":<port>,"session":"<key>"}]'`:
`app/tools/bridge-mock.js` stands in for the app process and forwards `api`
calls to that service, and the check opens each step in Chromium and WebKit.

On Linux, Playwright's WebKit needs libraries that `playwright install` puts
into the system. Where that is not possible, `app/tools/webkit-linux.py <dir>`
takes the WebKit build of the window check's Playwright from its official
image, and the libraries it needs, into `<dir>`, and prints what to export:
`eval "$(python3 app/tools/webkit-linux.py ~/.cache/codenib-webkit)"`, then
`ENGINES=webkit app/tools/window-check.sh <out-dir>`. It is WebKit's Linux
port, not the Mac's.

`node app/tools/ade-check.mjs <out-dir>` checks the System ADE's board, which
codenib.ai shows and the app's window does not, without a service or a GPU. It draws the measurements in `examples/transpose` with the
app's own components and built styles, at three window sizes and in the empty,
measuring and failed states, and fails on text that overlaps, is cut off or is
smaller than 13 pixels, on a colour that is not one of the tokens, and on a
number that is not linked to the measurement it came from. Build the frontend
first. It starts `python`, which must be able to import CodeNib's dependencies;
`PYTHON` names another one, and `PLAYWRIGHT_FROM` a `package.json` whose
`node_modules` has Playwright. The Desktop workflow runs it in Chromium with
the app's own Python and keeps the frames.

## Sign and notarize

A build signed with a Developer ID and notarized by Apple opens with a
double-click: no warning, no Open Anyway. In this repository, every build of
`main` and of a release tag is. Pull requests are signed ad hoc, because they
do not get the secrets.

To set it up in a fork, or again, you need an Apple Developer Program
membership and five secrets. Every build already signs each binary with the
hardened runtime that notarization requires, and
`scripts/check-notarizable.sh` checks the result.

1. Enroll in the [Apple Developer Program](https://developer.apple.com/programs/enroll/).
   An individual membership is enough; the signature then names you.
2. Create a **Developer ID Application** certificate: in Xcode, open
   Settings, then Accounts, then Manage Certificates, and add one. In Keychain
   Access, export it with its private key as a `.p12` file with a password.
3. Create an app-specific password for notarization at
   [account.apple.com](https://account.apple.com), under Sign-In and Security.
4. Note your Team ID, shown under Membership details at
   [developer.apple.com/account](https://developer.apple.com/account).
5. Add these repository secrets (Settings, then Secrets and variables, then
   Actions):

   | Secret | Value |
   | --- | --- |
   | `APPLE_CERTIFICATE` | The `.p12` file as base64: `base64 -i DeveloperID.p12 \| pbcopy` |
   | `APPLE_CERTIFICATE_PASSWORD` | The `.p12` file's password |
   | `APPLE_ID` | Your Apple Account email |
   | `APPLE_PASSWORD` | The app-specific password |
   | `APPLE_TEAM_ID` | Your Team ID |

6. Run the **Desktop app** workflow on `main` (Actions, then Desktop app, then
   Run workflow). It signs the bundled Python and the app with your Developer
   ID, has Apple notarize the app and staples its ticket, builds the disk
   image around it, notarizes and staples that too, and checks both with
   `spctl`.

To sign on your own Mac, pass the identity to both steps:
`CODENIB_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)"
scripts/bundle-python.sh`, then `APPLE_SIGNING_IDENTITY="…" npm run build`, and
check the result with `scripts/check-notarizable.sh --release
src-tauri/target/release/bundle/macos/CodeNib.app`.

## Publish a release

A release puts the disk image on a GitHub release page, where anyone can
download it without a GitHub account.

1. Set the new version in `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`,
   `package.json` and `app/package.json`.
2. Write what the release page should say in `releases/<version>.md`: what is
   new for someone who has the last version, and what they have to do.
3. Merge both to `main`, and wait until **Full CI** and **Desktop app** pass
   there.
4. Try that build on a Mac: install it, and let an agent finish a real task.
5. Tag the merge and push the tag:

   ```bash
   git tag desktop-v1.0.0-beta.1 && git push origin desktop-v1.0.0-beta.1
   ```

The **Desktop app** workflow checks that the tag names that version and that
its notes are there, then builds, signs and notarizes the app. It creates the
release **CodeNib for macOS 1.0.0-beta.1** with your notes,
`CodeNib-1.0.0-beta.1-macos-apple-silicon.dmg` and its checksum.

A version such as `1.0.0-beta.1` is marked as a pre-release: the app offers it
to those who run a beta already, and offers `1.0.0` to everyone. A desktop
release is never marked as the repository's latest release, which stays the
Python package's. Without the Apple secrets the build is signed ad hoc, and
the release is marked as a pre-release that says how to open it.
