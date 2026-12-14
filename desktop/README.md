<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# CodeNib for macOS

A Mac app for reading your repositories' Wikis and working on them with your
own coding agent, Claude Code or Codex. One window lists every repository you
add, a folder on your Mac or a GitHub repository it clones for you, with its
README and docs, its Wiki pages, its files and its tasks.

Select words on a page to comment on them, ask the agent about them, have it
propose a better paragraph, or request a change to the code. Notes and answers
sit in the margin beside the words they are about; proposed paragraphs and
code changes wait in the Inbox until you accept or discard them. Each file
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
CodeNib installed, so a Mac needs nothing else. Questions and changes still
run on the Claude Code or Codex you have installed and signed in to.

## Install

Download the disk image from
[CodeNib for macOS 0.1.0](https://github.com/sysevol-ai/CodeNib/releases/tag/desktop-v0.1.0),
open it and drag CodeNib to Applications. It needs an Apple silicon Mac with
macOS 12 or later.

This beta is signed ad hoc, not with a Developer ID, so macOS stops it the
first time. Open it once, close the warning, then open System Settings, then
Privacy & Security, and choose **Open Anyway** for CodeNib. The button shows
for a while after the blocked attempt. Later releases open without this step
once release signing is set up (see [Sign and notarize](#sign-and-notarize)).

Every pull request that touches `desktop/` also builds the app. To try one,
download `CodeNib-macos-apple-silicon` from its run's artifacts.

`xattr -dr com.apple.quarantine /Applications/CodeNib.app` works only when
Terminal has App Management access (System Settings, then Privacy & Security,
then App Management); without it macOS answers "Operation not permitted".
Alternatively, clear the flag on the download before copying the app:
`xattr -d com.apple.quarantine ~/Downloads/CodeNib*.dmg`.

## Checkouts and worktrees

Under each repository the sidebar lists its checkouts:

- **Wiki source**: the checkout the Wiki is built on, marked *Wiki*.
- **Worktrees**: every worktree `git worktree list` knows, including ones
  you made in a terminal or another tool.
- **Task worktrees**: a change you asked the agent for runs in a worktree of
  its own, on the branch `codenib/task-<id>`, listed with the task's state.
- **Clones**: other clones of the same repository, here or on a host.

The app knows a repository by its origin address (`git@github.com:a/b.git`
and `https://github.com/a/b` are the same repository), or, without one, by
its first commit. Adding a folder that is another checkout of a repository
already in CodeNib joins that repository instead of starting a second Wiki.

Choose a checkout to read the Wiki as it applies to that checkout. A banner
says which files it changed since it branched from the Wiki's commit and which
pages explain that code; paragraphs and sources citing a changed line are
marked, and so are the areas on the Map. A file the Wiki's branch also changed
since then is matched by file, not by line, since its line numbers moved. When
a clone lacks the Wiki's commit, the banner offers to fetch it.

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
CodeNib checks what it has: git, CodeNib, and whether Claude Code or
Codex is installed and signed in there. **Install CodeNib** opens Terminal on
the install command for that host. If CodeNib runs there by another command,
such as a virtual environment's, enter it instead.

To add a repository on a host, choose **Add a repository**, then **On a
host**, pick the host, then the checkout's folder: the field starts at your
home folder on the host and lists the folders that complete what you type,
with git checkouts marked; arrow keys and Return pick one. The app uses
your own SSH setup in batch mode (keys, agent, `~/.ssh/config`) and never
asks for a password; one shared connection per host serves every command.

A Wiki source on a host runs `codenib wiki --port 0 --api-port 0` there,
detached from the SSH session, so it keeps working, and its tasks keep
running, while this Mac sleeps. The app reads the service's address from its
log (under `~/.codenib/app/` on the host) and forwards a local port to it on a
connection of its own. If that connection drops, the repository says so and
**Try again** reconnects to the running service. Removing the repository, or
**Restart CodeNib for it**, stops the service on the host.

## Tasks in their worktrees

A change you request on a page runs in a worktree of its own, in
`~/CodeNib/worktrees/<owner>/<repo>/<task>` on the machine where the Wiki
runs, and stays there until you finish it. Choose it under *Checkouts* to see
its pane: what the agent read, edited and ran, each with the Wiki pages that
cite that file, and a box to send it a follow-up, which continues the same
agent session in the same worktree. The pane is not a terminal; **Open in
Terminal** is there when you want one.

Finish a change from its pane or its review:

- **Merge into** the Wiki source's branch: the worktree's changes are
  committed on `codenib/task-<id>` and merged; the worktree is removed. If the
  checkout has uncommitted changes or the merge conflicts, nothing changes and
  the app says why.
- **Push and open a pull request**: the branch is pushed and a pull request
  opened with the GitHub CLI when it is installed (else GitHub's compare page
  opens). The worktree stays.
- **Review the change** to apply it hunk by hunk to the Wiki source's working
  tree, as before.
- **Discard** removes the worktree.

Questions still run read-only in the Wiki source; they need no worktree.

### Orchestrator: one agent leading others

Turn on **Orchestrator** beside the model when you start a task, for a request
with separate parts. Claude Code then decides whether to split it: a small
request it does itself, and parts that stand alone it may hand to other agents,
each in a worktree of its own. It reads what they did, sends work back when it
is wrong, and merges the parts into its own worktree. You review one change: the
lead's. It is off until you turn it on, and then stays on for the next tasks.

It goes with either way to start. With *Edit at once* the lead may hand out work
straight away. With *Plan first* it only reads and writes the plan, which says
what it would hand out; it can start other agents once you tell it to go ahead.

With *Plan first*, and Orchestrator on or off, nothing changes until you say so.
Press **Carry out the plan**, or write it in your own words: the agent reads
your message, still without a way to change anything, and decides whether you
mean *start* or want a different plan. If it is not sure, it asks.

The lead's view lists its tasks with where each stands, and you can open any of
them to follow it. **Stop** stops only the lead: its tasks go on, and a message
to the lead lets it pick them up again. **Stop all** stops its tasks too. A part
the lead could not merge stays in its worktree for you to take or discard.

The lead gives work to Claude Code or Codex, and, when your request says so, to
[opencode](https://opencode.ai) or Google's Antigravity CLI (`agy`): for example
*have opencode write the tests, with alibaba/qwen3.8-flash*. Both need to be
installed and signed in on this machine. opencode needs version 2 or later,
which `opencode upgrade` in version 1 does not reach: remove version 1 and
install again. File edits outside the worktree are refused (Antigravity may also
write to the system's temporary folder), but a command they run can write
wherever you can.

It suits parts that do not depend on each other. A single tightly coupled
change is better left to one agent, and every agent started is paid for. A lead
starts at most 8 tasks (`CODENIB_LEAD_MAX_TASKS`), sends each at most 4
messages (`CODENIB_LEAD_MAX_MESSAGES`), and each of its runs ends after 4 hours
(`CODENIB_LEAD_TIMEOUT_SECONDS`).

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

## The Inbox

The Inbox gathers, from every repository and host, what waits for you: new
answers, changes to review, better paragraphs the agent proposed, and, when a
repository runs [`codenib threads`](../docs/threads.md), its GitHub threads.
There, replies the always-on agent drafted can be copied, opened, sent to
GitHub or discarded (nothing reaches GitHub until you send it), questions it
has for you are listed, and issues and pull requests with new posts link to
GitHub. Each task says on which host and branch it runs; a change still at
work opens on its worktree.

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

- **Claude Code and Codex.** Whether each is installed and signed in. Install
  and Sign in open Terminal on the agent's own command, for you to run. The
  composer for each question or change has a switch between the two, and the
  last pick becomes the default.
- **GitHub.** Open from GitHub takes a URL, an SSH address or `owner/repo`,
  lists your repositories when you are signed in, and clones into
  `~/CodeNib/<owner>/<repo>`. A public repository needs no sign-in. For a
  private one the app uses, in order: a token you pasted (kept in the macOS
  keychain), the GitHub CLI's sign-in, `GITHUB_TOKEN` or `GH_TOKEN`, and the
  token git already keeps for github.com. The token reaches git only for that
  clone, as a header, and is not written to disk.

GitHub's device sign-in, which needs no token pasted, appears only in a build
made with `CODENIB_GITHUB_CLIENT_ID` set to a GitHub OAuth app's client ID.

### Usage log

Accounts also has a usage log, off until you turn it on. It counts, per day on
your Mac's calendar, how often you opened each kind of view (Home, Inbox, a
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
| `src-tauri/src/checkouts.rs` | The commands for checkouts, worktrees and hosts, and the Wiki of a repository whose source is on a host |
| `src-tauri/src/github.rs` | Finding a GitHub token, looking up and cloning repositories |
| `src-tauri/src/accounts.rs` | Whether Claude Code and Codex are installed and signed in, and their install and sign-in commands |
| `src-tauri/tauri.conf.json` | App name, window, content policy and bundle settings |
| `src-tauri/Info.plist` | Lets the app load the Wiki from `127.0.0.1` |
| `scripts/bundle-python.sh` | Fetches a pinned, checksummed Python and installs this CodeNib into `src-tauri/resources/python/` |
| `scripts/smoke-bundle.sh` | Runs a built app's CodeNib on a small repository: the Wiki, the symbol graph and a note |
| `scripts/check-notarizable.sh` | Checks every binary in a built app against what notarization asks for |
| `src-tauri/entitlements.plist` | The one exception the app needs from the hardened runtime: Apple events, to open Terminal |

`CODENIB_BIN` points the app at another `codenib`. Otherwise it runs its own,
and without one it looks on your login shell's `PATH`, then in `~/.local/bin`,
`/opt/homebrew/bin` and `/usr/local/bin`.

`app/tools/window-check.sh <out-dir> [codenib command]` does all of the following
on a small repository with a changed worktree and checks the workbench's
screens; the Desktop workflow runs it in WebKit, the engine of the app's
window, against the app's own CodeNib, and keeps the screenshots.

To check the window without a Mac, run `codenib wiki <repo> --no-open --api-port <port>`,
build the frontend (`npm --prefix app run build`), start
`python app/tools/preview.py 8735` and run `node app/tools/check.mjs <out>
'[{"path":"<repo>","name":"<name>","port":<port>,"session":"<key>"}]'`:
`app/tools/bridge-mock.js` stands in for the app process and forwards `api`
calls to that service, and the check opens each step in Chromium and WebKit,
light and dark.

## Sign and notarize

A build signed with a Developer ID and notarized by Apple opens with a
double-click: no warning, no Open Anyway. Every build already signs each
binary with the hardened runtime that notarization requires, and
`scripts/check-notarizable.sh` checks the result, so turning release signing
on only needs an Apple Developer Program membership and five secrets.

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
   `spctl`. Pull requests keep building ad hoc.

To sign on your own Mac, pass the identity to both steps:
`CODENIB_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)"
scripts/bundle-python.sh`, then `APPLE_SIGNING_IDENTITY="…" npm run build`, and
check the result with `scripts/check-notarizable.sh --release
src-tauri/target/release/bundle/macos/CodeNib.app`.

## Publish a release

A release puts the disk image on a GitHub release page, where anyone can
download it without a GitHub account. Set the new version in
`src-tauri/tauri.conf.json` and `src-tauri/Cargo.toml`, merge that to `main`,
then tag the merge and push the tag:

```bash
git tag desktop-v0.1.0 && git push origin desktop-v0.1.0
```

The **Desktop app** workflow checks that the tag names that version, builds,
signs and notarizes the app (with the secrets above), and creates the release
**CodeNib for macOS 0.1.0** with `CodeNib-0.1.0-macos-apple-silicon.dmg` and
its checksum. A desktop release is never marked as the repository's latest
release, which stays the Python package's. Without the Apple secrets the build
is signed ad hoc, and the release is marked as a pre-release that says how to
open it.
