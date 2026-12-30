<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Find the kernels a change is built into

A function in a shared header is often compiled into several GPU kernels. A
change that speeds up one of them can slow down another, and a profiler shows
only the kernel you ran. `codenib kernels` lists all of them, so you know what
to measure before you keep the change.

With `--memory` it also says which memory each line of the changed functions
goes to, and which lines read the same element from far memory again.

It reads the source in your checkout. It needs no compiler, no GPU and no
index, and it calls no model.

## Try it

Ask about a function before you change it. This is FlashAttention:

```console
$ codenib kernels scale_apply_exp2
scale_apply_exp2 runs in 3 kernels, 72 builds

  flash_bwd_dq_dk_dv_loop_seqk_parallel_kernel  (24 builds)
    csrc/flash_attn/src/flash_bwd_launch_template.h:42
    calls compute_dq_dk_dv_seqk_parallel > compute_dq_dk_dv_1colblock > scale_apply_exp2
  ...
  flash_bwd_dq_dk_dv_loop_kernel  (not started)
    csrc/flash_attn/src/flash_bwd_launch_template.h:34
    calls compute_dq_dk_dv > compute_dq_dk_dv_1colblock > scale_apply_exp2
```

The function serves the forward pass and the backward pass, so timing only the
forward pass would leave a kernel unmeasured.

| Command | What it asks about |
| --- | --- |
| `codenib kernels` | the edits you have not committed |
| `codenib kernels NAME` | a function, by name |
| `codenib kernels path/to/file.h:120` | the function around a line |
| `codenib kernels --since origin/main` | everything your branch changed |

Add `--memory` to any of them for the memory of each line. `--json` prints the
same answer for a script or an agent, and `--repo` names another checkout.

The command came after release 0.2.6. Until the next release, run it from the
source with [uv](https://docs.astral.sh/uv/). The variable leaves out the web
pages, which the command does not need:

```bash
export CODENIB_BUILD_WITHOUT_FRONTEND=1
uvx --from git+https://github.com/sysevol-ai/CodeNib codenib kernels NAME
```

## See which memory each line goes to

A GPU has memory that is large and far, which every thread shares, and memory
that is small and near. Reading the same element from far memory twice is work
you may be able to save: keep it in a register or in near memory instead. This
is llama.cpp's softmax for Metal, after an edit that writes each result once
instead of reading it back:

```console
$ codenib kernels --memory
...
kernel_soft_max  ggml/src/ggml-metal/kernels/softmax.metal:4
   42  reads   device       psrc2[i02]
   45  reads   device       psrc0[i00]
   45  reads   device       pmask[i00]
   52  writes  threadgroup  buf[tiisg]
   ...
  103  reads   device       psrc0[i00]  line 45 read it before, new
  103  reads   device       pmask[i00]  line 45 read it before, new
  103  writes  device       pdst[i00]

kernel_soft_max no longer reads pdst[i00] back from device memory
```

The edit took one read out and brought two in. **new** marks a repeated read
that was not there before the change.

| | Near | For constants | Far |
| --- | --- | --- | --- |
| CUDA | `shared` | `constant` | `global` |
| Metal | `threadgroup` | `constant` | `device` |

A Metal texture is in `device` memory too, whether the code reads one pixel or
samples between several.

Local variables are left out: the compiler keeps most of them in registers. So
are the settings a kernel is started with, such as `args.n`. Where a function is
called with one memory here and another there, the line says both, as in
`shared or global`.

These words are the ones your source uses. They do not say how long an access
takes, whether a cache already has the data, or which line is the slow one. Only
a run on the chip can tell. A compiler may also join two reads that the source
writes separately, so treat a repeated read as a place to look at, not as a
cost.

## How to read the list

- **A build** is one source file that compiles the kernel. In Metal it is one
  named function, the kind made with `template [[host_name("...")]]`.
- **not started** marks a CUDA kernel that no code in the project launches.
  Metal kernels are asked for by a name that is often put together while the
  program runs, so this is never said of them.
- **at least** means there may be more kernels than the ones listed. The search
  met a limit in a very large project, or could not follow every use, as with a
  function named `op` or with a functor.

## What it can miss

It reads CUDA (`.cu`, `.cuh`) and Metal (`.metal`), with the C++ headers they
include. It follows calls by name, through macros and templates. A function
reached through a table of function pointers, a functor given to a kernel as it
is started, or a kernel put together by a build script can be missing. The list
says what to measure; it does not measure.

With `--memory`, nothing is guessed. What it could not follow is named, below
the lines of each function:

- **Not followed to the end** lists the lines that go to memory, or may, in a
  way it could not follow. Typical ones are a pointer kept in a structure in
  memory, a table that a macro declares, Metal's tensor objects, textures kept
  in an array, and CUDA's textures.
- **Not followed from** names the kernels that run the function in a way it
  could not follow, or that were too large to read in the time it allows.
- **No kernel was seen to run it** means nothing says which memory its pointers
  go to.

*No line of it was seen to go to memory* is said only of a function that was
read to its end, from every kernel in the list.

A function kept in a variable is followed where the project's own code chooses
it, as in `auto load = get_load<type>();`. The memory of each function it may be
is told, and the line that calls it says only what all of them do. A function
given to a template as an argument, as in `mul<load_q4>`, is not gone into, and
the list says so. The line that calls it says only what is read through a
`const` pointer.

A repeated read is named only when the source shows that both lines mean the
same element, so there can be more of them than it lists. Two reads side by
side in one loop are not named: a compiler makes one of them.

## In the Mac app

The end of a conversation that changed kernel code shows the kernels, and what
they read from far memory more than once. Click a line to open it; the list
stays beside the code. **Memory not fully followed** names the changed functions
that were not read to the end, and why.

In the review, an arrow beside each line shows which memory it reads from or
writes to, and **first at** names the line that had the same element before. A
dotted line without an arrow marks a line that was not followed.

### Measure the change on a Mac

The source says which lines go to memory. Whether a change to them matters,
only a run on the chip can tell. **Measure** at the end of a conversation runs
the changed Metal kernel on the Mac's GPU beside the kernel as it was before,
and says how much of the time the change saves.

It takes about a minute and a half. Each version runs by itself, with a rest
before it, because a heavy kernel can leave the GPU slow for a second.

Reading an element once instead of twice is not always faster. Keeping many
values until they are needed again can cost more than reading them again, so
measure before you keep such a change.

- **The answers come first.** Both versions get the same picture. If the
  results differ by more than rounding, the window says so and gives no time.
- **Two sizes are shown:** the one where a pixel was cheapest before the
  change, and the largest one. Data that no longer fits near the GPU comes from
  further away, so a change can help at one size and not at the other.
- **Same** means that the runs lie on both sides of the time before: there is
  no difference that they can tell.
- **Plain copy** marks the time of a kernel that only copies each pixel. A
  kernel close to it spends its time on moving the picture, and less arithmetic
  will not make it faster.

When the agent changes the code again, measure again: the versions stand beside
each other, and a click opens the code of each.

An agent can measure by itself while it works. CodeNib tells it how when the
project has a kernel that can be measured, and each version it measures is
added to the list as it goes. They stay there when it keeps none of them, so
you can see what was tried and what it cost.

For now this works for a kernel that reads one picture, writes another and
takes nothing else. A kernel with buffers or settings needs inputs that only
its own project knows, and **Measure** is not shown for it. It needs Apple's
command line tools (`xcode-select --install`).
