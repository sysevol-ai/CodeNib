// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

#include <cooperative_groups.h>

// Square FP32 tiles, n a multiple of 32 up to 4096, 256 threads per CTA.
__device__ __forceinline__ float warp_sum(float x) {
  for (int delta = 16; delta; delta >>= 1)
    x += __shfl_down_sync(0xffffffff, x, delta);
  return x;
}

template <bool Add>
__device__ __forceinline__ void normalize(const float *x, const float *skip,
                                          float *y, int n, float *scratch) {
  const int tid = threadIdx.x;
  for (int row = blockIdx.x; row < n; row += gridDim.x) {
    float values[16];
    float squares = 0;
#pragma unroll
    for (int i = 0; i < 16; ++i) {
      int col = tid + i * 256;
      int p = row * n + col;
      float v = col < n ? (Add ? x[p] + skip[p] : x[p]) : 0;
      values[i] = v;
      squares = fmaf(v, v, squares);
    }
    squares = warp_sum(squares);
    if (tid % 32 == 0)
      scratch[tid / 32] = squares;
    __syncthreads();
    if (tid < 32) {
      float sum = warp_sum(tid < 8 ? scratch[tid] : 0);
      if (!tid)
        scratch[0] = rsqrtf(sum / n + 1e-5f);
    }
    __syncthreads();
    float scale = scratch[0];
#pragma unroll
    for (int i = 0; i < 16; ++i) {
      int col = tid + i * 256;
      if (col < n)
        y[row * n + col] = values[i] * scale;
    }
    __syncthreads();
  }
}

__device__ __forceinline__ void turn(const float *x, float *y, int n,
                                     float *tile) {
  int lane = threadIdx.x % 32, warp = threadIdx.x / 32;
  int tiles = n / 32;
  for (int t = blockIdx.x; t < tiles * tiles; t += gridDim.x) {
    int col = (t % tiles) * 32;
    int row = (t / tiles) * 32;
    for (int i = warp; i < 32; i += 8)
      tile[33 * i + lane] = x[(row + i) * n + col + lane];
    __syncthreads();
    for (int i = warp; i < 32; i += 8)
      y[(col + i) * n + row + lane] = tile[33 * lane + i];
    __syncthreads();
  }
}

extern "C" __global__ void residual(const float *x, const float *skip, float *y,
                                    int n) {
  int i = blockIdx.x * 256 + threadIdx.x;
  if (i < n * n)
    y[i] = x[i] + skip[i];
}

extern "C" __global__ void rms(const float *x, float *y, int n) {
  __shared__ float scratch[8];
  normalize<false>(x, nullptr, y, n, scratch);
}

extern "C" __global__ void residual_rms(const float *x, const float *skip,
                                        float *y, int n) {
  __shared__ float scratch[8];
  normalize<true>(x, skip, y, n, scratch);
}

extern "C" __global__ void transpose_stage(const float *x, float *y, int n) {
  __shared__ float tile[32 * 33];
  turn(x, y, n, tile);
}

// Every block reaches both global barriers. The host caps the grid by this
// function's occupancy and SM count. Stages reuse storage after the barrier.
extern "C" __global__ void persistent_rms(const float *x, const float *skip,
                                          float *a, float *b, float *out,
                                          int n) {
  __shared__ float scratch[32 * 33];
  auto grid = cooperative_groups::this_grid();
  normalize<true>(x, skip, a, n, scratch);
  grid.sync();
  turn(a, b, n, scratch);
  grid.sync();
  normalize<false>(b, nullptr, out, n, scratch);
}
