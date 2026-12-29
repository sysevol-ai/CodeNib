# Blur: an example for the Data path screen

A 3x3 blur, for an Apple GPU (`kernels/blur.metal`) and for an
NVIDIA GPU (`kernels/blur.cu`), with measurements of both in `measurements/`.

Two kinds of file are in `measurements/`:

- **The two sweeps were measured**, on an Apple M6 on 2026-12-29, with
  **Sweep a kernel**: `blur.metal`, and `blur-one-read.metal`, which reads each
  texel once instead of twice. They take the same time at every size.
- **The path measurements are examples written by hand.** Nobody ran the
  kernels on an M3 Max or an H100. They show the file format and what the
  screen does with it, and say nothing about either chip. They tell of a gain
  from reading once that the measured sweeps do not show.

Open this folder as a project in CodeNib, then choose **Data path** from the
command palette (⌘K). The format is described in
[the app's README](../../README.md#data-path).
