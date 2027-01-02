# desktop/

Read [`DESIGN.md`](DESIGN.md) before you change anything a person sees in the
app, and run `python3 desktop/app/tools/design-check.py` before you commit.
[`README.md`](README.md) says how the app is built and checked. What Delta does
and where the app stands beside it is in
[`.claude/design/delta-comparison.md`](../.claude/design/delta-comparison.md).

## Before pushing

The Desktop workflow runs these on macOS only, for any change under
`desktop/`, `codenib/` or `web/`. Its macOS jobs are often cancelled after
15 minutes with "The job was not acquired by Runner of type hosted": then the
checks did not run, so run them yourself. Then run the cancelled job again,
once: `gh api -X POST repos/{owner}/{repo}/actions/runs/{run_id}/rerun-failed-jobs`,
or the button on the run's page. A cloud session's token was answered 403 for
one run and accepted for another two hours later (#1328). Where it is refused,
say that the job did not run and ask, or wait for the run that the branch's
next change starts.

- `npm run build` in `desktop/app` (`tsc -b`, then the Vite build). `npx tsc
  --noEmit -p .` is not a check there: `tsconfig.json` names no files, so it
  passes whatever the code says.
- `python3 desktop/app/tools/design-check.py`
- `node --experimental-strip-types desktop/app/tools/<name>-check.mts` for
  each of `comments`, `output`, `reads`, `inbox`, `markdown` and `trials`. A
  `.mts` check imports `.ts` files with their extension and must not import the
  store.
- `node desktop/app/tools/ade-check.mjs <out-dir>`, after `npm run build`: the
  System ADE's board from `desktop/examples/transpose`, in Chromium. It starts
  `python`, or the one `PYTHON` names, which must have CodeNib's dependencies;
  `PLAYWRIGHT_FROM` names a `package.json` whose `node_modules` has Playwright.
  Without `<out-dir>` the frames go to `runs/` in the current folder, which
  git does not ignore.
- `cargo test --locked` in `desktop/src-tauri`.
- `desktop/app/tools/window-check.sh` with the stub agent, in WebKit as well as
  Chromium: the app's window is WebKit, and a Chromium-only pass is not the
  app's engine.
  The stub has to be executable (`install -m 755`): the search for `claude`
  skips a file that is not, goes on along `PATH` and starts the real one, on the
  account of whoever runs the check.

## Steps of the window check

`window-check.sh` walks through the window on real services, with a stand-in for
the agent. What that agent never makes is in `window-parts.py`, which answers a
page in the service's place: a note whose thread failed, a commit that was
rewritten, a sign-in. **A part that a person can open has a step in one of the
two.** The look was scored on eleven pages, and the parts that no step had
opened had words 24 px off the edge, a ring cut in half and a box that hid the
code one was commenting on (#1334).

- A step that opens a page sets `local` (the page), `beside` (the agent's panel),
  `kept` (what else the window finds stored), `answers` and `reload`. `hover`,
  `click`, `drag`, `hold`, `rightclick`, `run`, `type`, `press`, `wait` and
  `settle` follow in this order, however the step is written, and `expect` comes
  last. What a page reads as it opens therefore goes into `kept`: `run` is too
  late for it.
- `answers` sets a pattern over `METHOD path` against what is answered. The first
  that matches wins, so the special one stands before the general one. One
  pattern written twice is one pattern: in `{**A, **B}` what B says wins.
  `{"__error": "why"}` is a refusal, and `{"__held": true}` an answer that
  never comes, to look at what shows meanwhile.
- `rings: true` walks the keyboard through what the step opened and looks at the
  ring on each part. It takes seconds: give it to the first step that opens one.
  The walk gives the focus by script, and the WebKit of the Mac job (26.0) then
  draws no ring after a click, whatever is typed in between: a click on a button
  gives the focus to the part around it there. The walk passed here in WebKit 26.6
  and told of 282 missing rings on the Mac. It asks for the ring now
  (`focusVisible`) and reads it with movements off.
- Open a page with `page()` in `window-parts.py`. It sets the panel, the machines
  and how a change is read, which a page otherwise takes from the step before: it
  then looks one way alone and another after the others.
- The rest of the audit runs at every step by itself. Each finding is printed as
  it is found, so a run that gets stuck still says what it saw. A step that gets
  stuck ends its own set, and every set is walked whatever the ones before it
  found: with the first set failing, one run of the Mac job after another said
  nothing of the other four (#1334).
- A new rule of the audit is run on a build that has the fault before it is
  believed: a rule that finds nothing may be one that looks at nothing. The one
  on contrast read what lies under a word with `elementsFromPoint`, which leaves
  out what lets the pointer through, and that is the whole page while a menu is
  open. What the audit writes on the page is named `data-check-…`: one mark of its
  own had a name that the app uses, and took the app's away.
- A world that was walked before is not the world that the check makes. Its
  sidebar is full of threads, and a few steps about the sidebar fail there.
- Each step of the first set is then looked at again in the smallest window
  (`ALSO=1000x650`, `ALSO=` for none), without its expectation, and put back. A
  step that `hover`, `drag` or `hold` opened is left out. What a later step
  compares has to hold through that, as it has to on a slow machine: two steps
  measured where a conversation stood before its last part had come. The box one
  writes in, whole in sight before, has to be in sight there too.
- What scrolls is then put back where it stood, and at its end only if it stood
  there: two pixels above it is not the end.
- How long the stand-in's conversation gets depends on how fast the machine is: a
  follow-up is heard by the turn that runs, or begins a turn of its own. A step
  that needs it to fit the window, or not to, sets a height with a sheet that it
  adds and takes away again (`14t8ih1d-left`).
- The audit waits until what moves has come to rest, 1.5 s at the most. It had
  told of a menu on its way to its new place, and of a chevron half turned.
- The two engines answer two questions of the audit differently. The letters
  behind an ellipsis have no place in WebKit, so the last letter of a line is the
  last that has one. And a part that has the focus already does not take it anew,
  so its ring is asked for after the focus was taken away.
- The check makes its projects at the end of a path as long as a Mac's own
  (`/var/folders/…`). A path is what a dialog, a row and a command show, and the
  dialog for a new worktree was whole under `/tmp` and 25 px too wide on the Mac.
- A `run` that scrolls and then clicks tells the page of the scroll first, with a
  `wheel` and a `scroll` event (`place()`). The browser tells of it a frame later,
  and the file that the click opened stood beside the conversation as it had been
  before the scroll: a step that passed here and failed on the Mac.
- Some steps use up what they find, such as the folder without git of `15m` to
  `15o`. A second walk against the same services fails there, and only there.
- In Chromium's pictures the hairline beside a subagent's page may stop 255 px
  down, or twice that. The browser paints that page as a layer, and without a GPU
  the empty tiles of a layer come out up to 4 px too wide. WebKit's picture of the
  same step has the whole line: look there before you repair one.

In a window step, `.tp-events[data-live=no]` also matches the page of a subagent
or a workflow, which ends before its thread does. To wait for the thread, use
`.tv-events[data-live=no]`; a fixed pause passed here and failed on the Mac
(#1319).

A thread is at rest before its turn begins as well as after it. A step that
needs the turn to be over waits for what the turn leaves, together with the
rest: `.tv-events[data-live=no] >> text=Added SUMMER`. The key to send was
there before a late turn began, the next step read the menu of a thread at
work, which has two rows and not five, and failed on the Mac one run in three
(#1328).

A step holds many rules in one expectation. When it fails, the check names
the parts that were not met, under `not met:`, and of a comparison what stood on
either side. Read those first: the picture is a download away, and from a cloud
session out of reach.

The window check takes its steps once for every engine and colour scheme,
against the same services. A stand-in whose state moves as it is used has to
begin anew for each thread: `stub-measuring.py` holds one search for each
thread that follows it. With one search for all of them, it has ended before
the second engine looks.

A new check goes into `.github/workflows/desktop.yml` in the same change, or
nothing runs it: `inbox-check` crashed unnoticed from #1271 on.

## In a cloud container

Two of the checks above need care on Linux without a Mac:

- WebKit runs there without `playwright install`:
  `eval "$(python3 desktop/app/tools/webkit-linux.py <dir>)"`, then
  `ENGINES=webkit desktop/app/tools/window-check.sh <out-dir>`. It is
  WebKit's Linux port, so say that the Mac's was not run. That port's
  compositor crashes now and then, on an idle machine too, and the check
  stops with `Page crashed` at a different step each time, so far always
  while a dialog or a menu was opening; `dmesg` then shows
  `ThreadedCompositor … segfault … libWPEWebKit`. That is not a failed
  step and not the Mac's engine: run the check again, and say how far each
  run came.
- The helper takes the WebKit of the Playwright that `PLAYWRIGHT_FROM` names, or
  else of the one that `web/` installs. The Mac job uses `web/`'s, and the one a
  container brings is newer: a check passed here in WebKit 26.6 and failed there
  in 26.0. Name the version you ran.
- `cargo test --locked` does not build without GTK (`gdk-3.0`). Say that it
  was not run.

## macOS

- `/var` is `/private/var`: compare resolved paths (#1205, #1283).
- `cp -n` exits 1 when it skips a file that is there (#1280).
- A login shell's profile puts the system folders first in `PATH` (#1292).
- An ad hoc signed app that loads its own libraries needs
  `disable-library-validation` (#1208).

## One row for one thing

Two rows with one key in a list of React's leave a row behind for good: it is
drawn beside every later list until the window is opened again. The service named a
thread at work twice, and the sidebar filled with its ghosts (#1334). Make the
list free of doubles where it is made, and compare records by their id: an agent
writes to a thread's record while the list is put together, so the same thread is
not equal to itself a moment later.

## The place one reads and the box one writes in

- `focus()` brings a box into sight, and WebKit no further than to the nearest
  edge: after *Fork from here* the reply box stood cut at the foot of the window,
  and what then came over it pushed it out. Give the keyboard to the box of a
  conversation with `writeIn` (`src/hooks/use-box.ts`). `useInSight` holds any
  other box in sight as the page gets another size.
- A list that gets smaller or shorter is cut to its end by the browser. Looked at
  then, it stands "at its end", and the app held it there for good: a conversation
  was thrown to its end by a window made smaller and larger again. Put the place
  back before anything asks for the end. Observers of sizes are told in the order
  in which they were made, and before the `scroll` event of the same change.
- What comes late over a box or under the lines one reads moves them. What was
  last read of a change is shown at once when its thread is opened again
  (`lastRead`, `useLookup`), and the newer answer takes its place.
- WebKit scrolls by whole pixels and cuts off the rest: told 100.99, a list
  stands at 100, and put back four times it stands four pixels further up. Put it
  back with `scrollOn` (`src/hooks/use-box.ts`), and from the place the person
  left, not from the one it was last put back to. The Mac told of this twice, and
  the first time it was taken for a fault of the check.
- A conversation that fits the window never scrolls. What is read as it scrolls,
  such as whether the box one writes in is in sight, has to be read as its size
  changes too: a window made smaller took the box away from who was writing.
- Change what is in a box of a conversation and leave the box. The lines that an
  agent asks about were taken out and put in anew for each request, and the key
  that was pressed went off in the same change. WebKit works the sizes out as a
  key goes off: the conversation was shorter by those lines, was cut to that end,
  stood 30 px above its own from then on and followed no more.

## Traps in the sheets

Each of these was a fault that a person could see.

- **A grid without columns is as wide as its widest child.** Give it
  `grid-template-columns: minmax(0, 1fr)`. A table that a command had printed
  pushed a whole conversation out under the file beside it, and a long path the
  fields of a dialog out at its side.
- **A grid's column of no width still takes its gap.** A version's name was cut
  by a fifth of a pixel beside the empty column of a bar that a narrow
  conversation does not draw. Take the column out there, and say where each part
  stands. A part that is given the whole of the columns to its right needs a row
  as well: with an `auto` start it went to a line of its own, and every rule of
  the audit passed.
- **`overflow-wrap: anywhere` is inherited and counts as room**: every table and
  row of parts in the box then takes one letter for width enough, and breaks
  "Before" in two. It is for a path or a name by itself; what may hold a table
  takes `break-word`.
- **An ellipsis replaces a box whole.** An inline box or an icon in the line goes
  altogether once its end is cut, and on the words of a flex or grid box itself
  the property does nothing. Put the words in a `span` of their own with
  `min-width: 0`.
- **A conversation goes on under an open file.** The file lies over its right part,
  and `--under` is how much of it is covered. A container query on a part of the
  conversation measures the covered part too, so the part needs that room taken
  off first.
- **A float narrows the grid beside it along its whole height**, not only beside
  the float.
- `.sb-link` sets `font: inherit` and beats `.mono` on the same part. A reading or
  a path in it needs a `span`.
- In the editor the margin of a widget pushes the caret away on an empty line.
  Padding does not.

## Numbers two PRs both take

`API_LEVEL` in `codenib/_api.py`, the CHANGELOG's latest entry and the end of
`delta-comparison.md` are taken by whichever PR merges first. After rebasing
on main, take the next number again and re-read where your entry goes.

## Names two PRs both take

Two PRs that each pass can break the app once both are merged. After merging
main into a branch, run the window check again.

- Every sheet in `app/src/themes/` is loaded on every page. `.dp` was a column in
  #1282 and a page in #1289, and the page lay in one heap. `design-check.py`
  refuses a class that the sheets of two features style; add a new feature's
  sheet to its `FEATURES`.
- The window check finds a control by its label. When you move or rename one,
  search `window-check.sh` for the old label (#1289 left eight steps behind).
  The words an empty field shows are a label too: *Write here to follow up*
  became *Follow up*, and six waits went on looking for it.
- A check that fails on main is repaired by every branch that meets it. #1307
  and the round on the look both renamed the Versions classes, moved the pane
  edge and repaired the same steps, and were then reconciled by hand. Look at
  the open PRs first, or repair main in a PR of its own.
- A rule that a check holds is met by every part that lands after it was
  written. The round on the look was rebased onto #1312, #1316 and #1321, and
  their new parts failed its rules in a dozen places: a size of type, a
  corner, three slow movements, two hover fills in a hairline's colour, and
  readings in the page's face. Run `design-check.py` and the window check on
  the merged tree, and bring the new parts to the rule in the same change.
- One name can mean two things inside one feature's sheet, which
  `design-check.py` does not see: `.sw-unit` was the name of an axis in one
  branch and a unit beside a reading in #1312, and the axis took the
  reading's size. After a rebase, search the sheets for each class you added.
