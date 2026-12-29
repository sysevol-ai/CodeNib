<!--
SPDX-FileCopyrightText: 2026 CodeNib Contributors

SPDX-License-Identifier: Apache-2.0
-->

# Find the kernels a change is built into

A function in a shared header is often compiled into several GPU kernels. A
change that speeds up one of them can slow down another, and a profiler shows
only the kernel you ran. `codenib kernels` lists all of them, so you know what
to measure before you keep the change.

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

`--json` prints the same list for a script or an agent, and `--repo` names
another checkout.

The command came after release 0.2.6. Until the next release, run it from the
source with [uv](https://docs.astral.sh/uv/). The variable leaves out the web
pages, which the command does not need:

```bash
export CODENIB_BUILD_WITHOUT_FRONTEND=1
uvx --from git+https://github.com/sysevol-ai/CodeNib codenib kernels NAME
```

## How to read it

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
is started, or a kernel put together by a build script can be missing. The list says what to measure; it does not
measure.

The Mac app shows the same list at the end of a conversation that changed
kernel code.
