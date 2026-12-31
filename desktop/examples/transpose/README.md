# System ADE on an H100

Would a persistent kernel still help if the existing pipeline used CUDA
Graphs? In this FP32 example at 512 × 512, one persistent launch beat
three eager CuPy launches by 1.38× and 1.11× in two runs. Replaying each
schedule as a graph reversed the result. The persistent schedule delivered
0.83× the throughput of the three-launch graph in both runs.

Open this directory as a Git project and choose **System ADE · Data path**
in CodeNib. Choose an experiment, then a kernel, baseline or timing mode
when available. Hover for provenance. Click a size bar, drag, or use
Left, Right, Home and End. **Runs** opens repeat measurements, min–max
ranges, the experiment download and a draft action. **Source** and
**SASS** open the recorded code evidence. **Kernel pairs** opens the
workload estimator and comparison runner.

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

## Read the system plots

The desktop reader adapts `codenib.pipeline/1` and `codenib.kernel-pair/1`
to `codenib.system-experiment/1`. Each exported experiment describes
a single sweep, comparison chain, device and one or more targets. All
arrays share a sweep index. Timings contain the median, minimum and
maximum in microseconds. An interrupted sweep keeps its measured prefix.
Import the original measurement to retain individual samples.

New runner files store `variants` on the pipeline or on each kernel.
Launch grids, stage work, logical bytes and live footprints follow the
launch plan. The legacy reader reconstructs these fields from the same
runner definitions. The model assumes two FP32 matrices for pairs.
The split pipeline touches six matrices and transfers nine matrix
equivalents. The remaining schedules touch five and transfer seven.

| View | How to read it |
| --- | --- |
| Speedup | Divide the baseline median by the candidate median. A decisive change requires disjoint sample ranges and more than 3% separation. Identical SASS indicates an A/A check. The bracket compares the candidate footprint to rated L2 capacity. |
| GPU | Each box represents a launch. Dashed separators mark barriers. Compare stage work with grid size to count idle and repeated blocks. The meter shows busy blocks relative to available slots, capped at one wave. |
| Capacity | Bound blocks per SM by threads, warps, blocks, registers rounded up to 256 per warp, and shared memory including a 1024-byte reserve per block. These are H100 estimates. Placement needs a separate trace. |
| Gap | Follow the selected chain and subtract unrounded medians. A step can change several resources together. A single comparison shows min–max ranges and the copy reference when available. |
| Profiler | Use only the named ncu size. DRAM bytes sum reads and writes. Kernel ranges use the nearest edges for relative changes. The pipeline counters do not resolve individual cooperative phases. |
| Bandwidth | Divide logical bytes by median time. Caching can put effective bandwidth above the [rated H100 PCIe roof](https://i.dell.com/sites/csdocuments/App-Merchandizing_Documents/en/us/h100-gpu.pdf). A working set that fits does not establish a cache hit rate. |
| Source and SASS | The [compiler evidence](measurements/h100-system.json) joins by program digest, chip and architecture. Source counts include all instructions from all launches. Pair records carry source links and binary digests. |

The optional roofline uses static useful operations per element and
logical traffic. It omits reduction overhead. Hardware cache-level
points require a separate collection.

## Capture independent observations

The checkout-only script targets the trusted example. Each pass updates
`measurements/h100-system.json` atomically after validating the
`codenib.system/1` schema. Keep the same source, architecture and compiler.
Run the following commands separately when the device is idle. A busy or
unreadable device stops a capture. The script bounds each profiler child.
The source-counter pass needs the Nsight Compute Python extras on PYTHONPATH.

```bash
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
python scripts/measure_system_ade.py compile
python scripts/measure_system_ade.py stamps --sizes 512 4096
python scripts/measure_system_ade.py timeline --sizes 512 4096
python scripts/measure_system_ade.py probes
python scripts/measure_system_ade.py traffic --sizes 512 4096
python scripts/measure_system_ade.py stalls --sizes 4096
```

`compile` uses only nvcc and nvdisasm. The [observation kernel](pipeline/instrument.cu)
records SM ID, six global timer boundaries and three clock deltas per
block. The Gantt gaps include instrumentation and waiting. None of these
timestamps enters event timing. The copy and independent FMA loops
provide empirical ceilings. Nsight Systems runs with CUDA graph node
tracing. SourceCounters and WarpStateStats collect PC samples. Unmapped
samples remain separate. Missing passes leave their fields empty.

## Verify the board without a GPU

From the checkout, set `CUDA_VISIBLE_DEVICES=""` and `PYTHONPATH="$PWD"`.
Build with `npm run build` in `desktop/app`. Run
`python desktop/app/tools/design-check.py`,
`desktop/app/tools/window-check.sh /tmp/windows python -m codenib` and
`node desktop/app/tools/ade-check.mjs runs/ade-shots/local`.
Set `PLAYWRIGHT_FROM` to a package.json with Playwright installed if needed.
`ADE_ONLY=1` selects the Data path scenarios of the window check.
The browser report saves the offline board, viewport and full-page
screenshots, comparison views and audit JSON. Synthetic UI states are
labeled. Performance samples cover offline load through font readiness
and two frames, then selection through layout.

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
The pipeline publishes a verified prefix after each size. The reader
rejects skipped sizes, mismatched sample counts and out-of-tolerance
errors. Earlier saved runs only checked eager output. They carry no
separate Graph attestation. New runs poison destinations before checking
each captured graph against the FP64 reference and record the worst
error across schedules in `trials[].graph_error`.

**Serial workload estimate** sums per-size median durations times the
selected call counts and adds the fixed time once. Its range substitutes
observed extremes. It assumes serialized work and excludes interaction
effects. Verify with the surrounding application before reporting a
system-level speedup.

The CUDA prototype addresses [issue #1287](https://github.com/sysevol-ai/CodeNib/issues/1287).
The Mac button and wrapper, wider kernel signatures, cross-device
replication and an agent study on held-out tasks remain open.
