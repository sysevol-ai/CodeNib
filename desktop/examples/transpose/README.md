# Kernel ADE on an H100

Would a persistent kernel still help if the existing pipeline used CUDA
Graphs? In this FP32 example at 512 × 512, one persistent launch beat
three eager CuPy launches by 1.38× and 1.11× in two runs. Replaying each
schedule as a graph reversed the result. The persistent schedule delivered
0.83× the throughput of the three-launch graph in both runs.

Open this directory as a Git project in CodeNib and choose **Kernel ADE ·
Data path**. The saved comparisons need no GPU. Move across the plot or
use the arrow keys to inspect sizes. Click a schedule to change the control.
Click a run below the schedule to keep that size and control while
switching measurements. The short digest identifies the CUDA source.
Choose **Kernel pairs** to see which entries include an edited function.
**Draft next iteration** carries the selected evidence into an unsent thread.

## Measure a change

Use a trusted project and an idle NVIDIA device. Run from the CodeNib
checkout with the graph dependencies, NumPy, CuPy matching the CUDA toolkit,
and `nvcc` and `nvdisasm` on PATH. The optional `--profile` pass needs
`ncu` and access to performance counters. It runs outside the timed region.

```bash
project=desktop/examples/transpose
python -m codenib.lens.pipeline --root "$project" --profile
python -m codenib.lens.cuda --root "$project" kernels/tiled.cu kernels/padded.cu --profile
python -m codenib.lens.cuda --root "$project" kernels/padded.cu kernels/register.cu
python -m codenib.lens.cuda --root "$project" kernels/padded.cu kernels/swizzled.cu --profile
```

For desktop execution set `CODENIB_CUDA_PROJECT` to the absolute Git root
of **one trusted project** in the environment that starts its CodeNib
service. The example folder must itself be the Git root for the buttons.
The service runs device code from that project. Use **Run pipeline** for
`pipeline/normalize.cu` and **Compare CUDA** for two self-contained matrix files.
When the GPU is on another host, run the commands there and import the JSON
on the desktop. The reader never launches a kernel on open.

## What the megakernel measures

[The pipeline](pipeline/normalize.cu) computes a residual sum, row RMSNorm,
a tiled transpose and another row RMSNorm. The transpose makes the second
normalization depend on values from different blocks. Every schedule writes
the same final matrix. All four must agree with a float64 array expression
within 0.00002 maximum absolute error at every size.

| Schedule | Launches | What changes |
| --- | ---: | --- |
| Separate | 4 | Each operation has its own launch. |
| Fused | 3 | Addition and the first normalization share one launch and avoid materializing the sum. |
| Capped grid | 3 | The same fused kernels run with the persistent grid size. |
| Persistent | 1 | A cooperative grid reuses its blocks across phases with two grid barriers. |

The persistent grid uses the smaller of the row count and the compiled
kernel's CUDA occupancy limit times the SM count. In this run that ceiling
was 114 × 4 blocks of 256 threads. The two global intermediates between
normalization, transpose and normalization remain. A single launch does
not remove them. The grid display represents capacity, not a trace of SM
assignment.

[The H100 PCIe run](measurements/h100-pipeline.json) contains 15 sizes and
12 samples per schedule per submission mode. With Fused as the baseline,
Persistent won at seven sizes under eager submission and lost at six.
With CUDA Graphs it lost at fourteen sizes. The remaining points were
inconclusive. A [second run from the desktop](measurements/h100-pipeline-replay.json)
used the same source and sample count. It won at six sizes under eager
submission and none with CUDA Graphs. The measured maximum absolute error
was 7.93e−7 across both runs.

| 512 × 512, median µs | Eager Fused | Eager Persistent | Graph Fused | Graph Persistent |
| --- | ---: | ---: | ---: | ---: |
| First run | 15.91 | 11.53 | 9.67 | 11.71 |
| Desktop rerun | 12.73 | 11.44 | 9.64 | 11.59 |

The eager baseline moved by 3.18 µs between runs. The persistent time
moved by less than 0.1 µs. Compare the schedules in the submission mode
your application uses. These measurements cover one pipeline on one GPU
and do not predict inference latency for a full model.

CUDA events bracket repeated complete chains on a warmed stream. The
schedule order rotates between samples. Eager includes GPU idle gaps
between Python submissions. Graph mode replays one captured chain per
pass. Neither includes compilation, graph capture, allocation or host
transfers. The 4096² Nsight replay records DRAM bytes, SM throughput and
active warps per launch. Its traffic includes all buffers, and profiler
replay can change cache state. It cannot apportion the persistent launch
between phases or give the time spent in barriers.

## Which edits paid off

Each comparison below used two affected kernels, 17 sizes per kernel, nine
samples per size and a plain copy. The reference changed between rows.

| Source change | H100 PCIe result |
| --- | --- |
| [Pad a shared tile from 32 to 33 floats](measurements/h100-padding.json) | 34 faster points. At 8192², transpose fell from 447.09 to 321.59 µs. |
| [Name the loaded value in a local variable](measurements/h100-register.json) | Same disassembly, 34 inconclusive points. |
| [Replace padding with XOR indexing](measurements/h100-swizzle.json) | 128 fewer shared bytes per block, 14 slower points. Neither kernel showed a clear change at 8192². |

Both files must export the same uniquely named entries of the form
`extern "C" __global__ void entry(const float *src, float *dst, int width, int height)`.
A 32 × 8 block covers a 32 × 32 tile. Write every output and preserve the input.
Use inlined helpers in one file without preprocessor directives.

CodeNib uses C++ chunks and CUDA inline locations in both builds to link
entries to edited functions in an in-memory CodeGraph. Changed instructions
also trigger a run. Unplaced edits widen selection to all entries. These
links describe compiler attribution, not complete runtime calls. Source
digests bind navigation to the captured versions. The unedited `negate`
entry is skipped in the three recorded pairs.

The runner checks finite outputs and exact agreement against the baseline
on a 67 × 41 matrix and at each timed size. This checks equivalence on
those inputs, not independent correctness of the baseline. It alternates
the two variants on the same buffers with warm CUDA graph batches. Effective
GB/s counts one logical read and write per element. A change in cost per
element does not identify a particular cache.

## Decide what to try next

Both views use the ratio of median control time to median candidate time.
The min–max ranges must be disjoint and the larger median must exceed
the smaller by more than 3% to mark a gain or loss. Grey covers both
overlap and smaller effects. This is a conservative decision rule, not
a statistical confidence interval.

For kernel pairs, any output mismatch rejects the change. Any measured
regression blocks an overall gain. The CLI returns 1 for either outcome,
2 for an execution error and 0 for a gain or no clear gain. Inspect the
verdict before promoting an edit. A unique file in `measurements/` is
atomically replaced after each point. Interrupted pairs stay incomplete.
The pipeline writes one report after verification of all four schedules.

**Serial workload estimate** sums per-size median durations times the
selected call counts and adds the fixed time once. Its range substitutes
observed extremes. It assumes serialized work and excludes interaction
effects. Verify with the surrounding application before reporting a
system-level speedup.

The CUDA prototype addresses [issue #1287](https://github.com/sysevol-ai/CodeNib/issues/1287).
The Mac button and wrapper, wider kernel signatures, cross-device
replication and an agent study on held-out tasks remain open.
