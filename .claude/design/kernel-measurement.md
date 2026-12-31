# How the app measures a kernel

> **Status, 2026-12-31:** two packages measure kernels on main. Whether they
> should share one measuring path is open; ask before removing either. Where
> readings are shown, and that they come only from a thread, is in
> [kernel-instrument.md](kernel-instrument.md).

## What is on main

- **`codenib/tune`** makes one kernel faster: how it is launched, built and
  run, what each version measured (`judge`), where its time goes by line
  (`tune/lens.py`), and which version to keep. The review's **Measure** and a
  thread's kernel versions use it. It takes C, C++, CUDA and Metal. A version is
  judged at one size, the real one; a faster one is also timed at up to three
  others, only to say where it is slower. That is no sweep: it draws no curve
  and claims no gain there.
- **`codenib/lens`** runs experiments on the hardware: a kernel swept over
  sizes on the Mac's GPU (`sweep.py`, `metal_sweep.swift`, the desktop's
  `SweepView`), CUDA experiments and Nsight report pairs for the System ADE
  (`cuda.py`, `nsight.py`, `pair.py`, `system.py`), shown on the data path
  page.

`tune/lens.py` and the `codenib/lens` package share a word and mean different
things: the first reads one measurement by line, the second varies one
condition across runs.

## How it got here

- 2026-12-29: the user chose an experiment lens first, sweeping a kernel over
  sizes on the Mac, because a kernel's code does not show where the hardware
  holds it up.
- #1298 added the size sweep and measuring by the agent on top of it. #1299
  built `codenib/tune`, which reached main inside #1301.
- #1301 kept one way to measure, `tune`'s: it removed `codenib/lens` and the
  agent's measuring (`annotations/agent_measuring.py`, `measuring.py`,
  `measure_kernel.py`). That decision was written only in its PR body.
- #1289 merged an hour later at the user's request. It was stacked on the
  branch that held the sweep API (`claude/funny-ptolemy-11hky1` at
  `55309231`), which therefore landed with it, and it brought `codenib/lens`
  back with the System ADE. The agent's measuring stayed removed.
- 2026-12-30: asked to settle it, the user left the call open; the size
  sweep stays, as their 2026-12-29 direction asks, and that branch's later
  sweep commits follow it onto main.

## Open

- Whether **Measure** in `tune` and the size sweep should run through one
  measuring path (#1301's concern), and whether `tune/lens.py` should be
  renamed so that "lens" means one thing.
