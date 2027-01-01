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

- `npm run build` in `desktop/app` (`tsc -b`, then the Vite build)
- `python3 desktop/app/tools/design-check.py`
- `node --experimental-strip-types desktop/app/tools/<name>-check.mts` for
  each of `comments`, `reads`, `inbox`, `markdown` and `trials`. A `.mts` check
  imports `.ts` files with their extension and must not import the store.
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
the parts that were not met, under `not met:`. Read those first: the picture
is a download away, and from a cloud session out of reach.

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
- `cargo test --locked` does not build without GTK (`gdk-3.0`). Say that it
  was not run.

## macOS

- `/var` is `/private/var`: compare resolved paths (#1205, #1283).
- `cp -n` exits 1 when it skips a file that is there (#1280).
- A login shell's profile puts the system folders first in `PATH` (#1292).
- An ad hoc signed app that loads its own libraries needs
  `disable-library-validation` (#1208).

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
