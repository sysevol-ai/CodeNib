---
name: impact
description: List the tests that the current, uncommitted change can reach, with the call path to each, before finishing a change in a Python repository. Use when asked which tests to run, what a change might break, or to check a change before committing.
---

Find the tests a change can reach, run them, and report what you ran.

1. Run `codenib guard check` in the repository root. It compares the working
   tree with `HEAD`; pass `--base <revision>` for another starting point. It
   prints each reachable test with the call path from the test to the changed
   code, and the tests the change itself rewrote come first.
2. In a trusted Python checkout with pytest and coverage.py, run
   `codenib guard verify --recommended --json -- -q` with the same base.
   Preserve the project's test markers and execution limits. Use
   `--python PATH` for its interpreter. If the command is unavailable or the
   project uses a different runner, run the suggested tests with that runner.
   For a rewritten test, also check the original assertion at the base revision.
3. Report the test outcome and any changed statements left unobserved. Where
   useful, select a focused test for a missing path and verify it again.
   Distinguish execution during a test from import-only activity. Discard a
   stale result. Static reach and execution alone cannot prove correctness.

This check is a preview and supports Python only. If `codenib` is missing,
tell the user to run CodeNib's `setup` skill
(`/codenib:setup` in Claude Code).
