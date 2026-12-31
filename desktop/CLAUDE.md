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
checks did not run, so run them yourself.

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

The window check takes its steps once for every engine and colour scheme,
against the same services. A stand-in whose state moves as it is used has to
begin anew for each thread: `stub-measuring.py` holds one search for each
thread that follows it. With one search for all of them, it has ended before
the second engine looks.

A new check goes into `.github/workflows/desktop.yml` in the same change, or
nothing runs it: `inbox-check` crashed unnoticed from #1271 on.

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
