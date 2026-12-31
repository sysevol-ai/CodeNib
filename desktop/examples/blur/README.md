# Blur kernels for a size sweep

This folder contains the Metal kernels and a CUDA source example.
On a Mac, run the Metal size sweep from this directory.

```bash
python -m codenib.lens.sweep kernels/blur.metal --name baseline
python -m codenib.lens.sweep kernels/blur-one-read.metal --name "one read" --from baseline
```

The original Mac measurement files are unavailable in this checkout.
For a folder with captured GPU runs, see the [H100 example](../transpose).
The blur CUDA signature uses float4 pixels and is outside the float
matrix pair runner's contract.
