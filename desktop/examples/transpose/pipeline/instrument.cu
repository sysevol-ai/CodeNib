// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Compile separately. This launch can never enter the timing sweep.
#include "normalize.cu"

__device__ __forceinline__ void stamp(unsigned long long *log, int index) {
  if (threadIdx.x == 0) {
    unsigned long long ns;
    asm volatile("mov.u64 %0, %%globaltimer;" : "=l"(ns));
    log[index] = ns;
    log[index + 6] = clock64();
  }
}

extern "C" __global__ void observe(const float *x, const float *skip, float *a,
                                   float *b, float *out, int n,
                                   unsigned long long *log) {
  __shared__ float scratch[32 * 33];
  auto grid = cooperative_groups::this_grid();
  log += 13 * blockIdx.x;
  if (threadIdx.x == 0) {
    unsigned sm;
    asm volatile("mov.u32 %0, %%smid;" : "=r"(sm));
    log[0] = sm;
  }
  stamp(log, 1);
  normalize<true>(x, skip, a, n, scratch);
  stamp(log, 2);
  grid.sync();
  stamp(log, 3);
  turn(a, b, n, scratch);
  stamp(log, 4);
  grid.sync();
  stamp(log, 5);
  normalize<false>(b, nullptr, out, n, scratch);
  stamp(log, 6);
}

// A working set larger than L2, one that fits L2 and one private to each CTA.
// Volatile global accesses keep repeated copies visible in SASS.
extern "C" __global__ void copy_probe(const volatile float *src,
                                      volatile float *dst, int repeats) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  for (int j = 0; j < repeats; ++j)
    dst[i] = src[i];
}

extern "C" __global__ void fma_probe(const float *src, float *dst) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  float v[8];
#pragma unroll
  for (int j = 0; j < 8; ++j)
    v[j] = src[8 * i + j];
  for (int r = 0; r < 1024; ++r) {
#pragma unroll
    for (int j = 0; j < 8; ++j)
      v[j] = fmaf(v[j], 0.99991f, 0.001f);
  }
#pragma unroll
  for (int j = 0; j < 8; ++j)
    dst[8 * i + j] = v[j];
}
