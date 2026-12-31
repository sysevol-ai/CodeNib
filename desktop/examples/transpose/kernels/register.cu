// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Each block moves a 32 x 32 tile using eight warps.
__device__ __forceinline__ void transpose_tile(const float *src, float *dst,
                                               int width, int height,
                                               float gain) {
  __shared__ float tile[32][33];
  int x = threadIdx.x, y = threadIdx.y;
  int i = blockIdx.x * 32, j = blockIdx.y * 32;
  for (int row = y; row < 32; row += 8) {
    if (i + x < width && j + row < height)
      tile[row][x] = src[(j + row) * width + i + x];
  }
  __syncthreads();
  for (int row = y; row < 32; row += 8) {
    if (i + row < width && j + x < height) {
      float value = tile[x][row];
      dst[(i + row) * height + j + x] = gain * value;
    }
  }
}

extern "C" __global__ void transpose(const float *src, float *dst, int width,
                                     int height) {
  transpose_tile(src, dst, width, height, 1.0f);
}

extern "C" __global__ void transpose_scaled(const float *src, float *dst,
                                            int width, int height) {
  transpose_tile(src, dst, width, height, 0.5f);
}

// Deliberately outside the changed helper's fan-out.
extern "C" __global__ void negate(const float *src, float *dst, int width,
                                  int height) {
  int x = blockIdx.x * 32 + threadIdx.x;
  for (int y = blockIdx.y * 32 + threadIdx.y; y < (blockIdx.y + 1) * 32; y += 8)
    if (x < width && y < height)
      dst[y * width + x] = -src[y * width + x];
}
