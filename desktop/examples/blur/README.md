# Blur: an example for the Data path screen

A 3x3 blur written twice, for an Apple GPU (`kernels/blur.metal`) and for an
NVIDIA GPU (`kernels/blur.cu`), with measurements of both in `measurements/`.

**The numbers are examples written by hand.** Nobody ran these kernels on
those chips. They are here to show the file format and what the screen does
with it, not to say anything about either chip.

Open this folder as a project in CodeNib, then choose **Data path** from the
command palette (⌘K). The format is described in
[the app's README](../../README.md#data-path).
