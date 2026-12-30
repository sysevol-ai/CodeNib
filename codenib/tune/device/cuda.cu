/* SPDX-FileCopyrightText: 2026 CodeNib Contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * A CUDA kernel, run on the first GPU this process can see. */
#include "device.h"

#include <cuda.h>
#include <cuda_runtime.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern "C" void cn_call(void **buffers, const long *sizes);

enum { MOST = 32 };
static void *data[MOST];
static size_t length[MOST];
static long size[MOST];
static int count;
static char said[256];
static cudaEvent_t from, to;

static int bad(cudaError_t e, const char *what) {
  if (e != cudaSuccess) snprintf(said, sizeof said, "%s: %s", what, cudaGetErrorString(e));
  return e != cudaSuccess;
}
static int bad(CUresult e, const char *what) {
  const char *why = "";
  if (e != CUDA_SUCCESS) cuGetErrorString(e, &why), snprintf(said, sizeof said, "%s: %s", what, why);
  return e != CUDA_SUCCESS;
}
extern "C" const char *cn_error(void) { return said; }
extern "C" int cn_can_near(void) { return 1; }
extern "C" int cn_sample(int) { return -1; }
extern "C" int cn_samples(void **, int, int) { return 0; }
extern "C" const char *cn_chip(void) {
  static cudaDeviceProp p;
  return cudaGetDeviceProperties(&p, 0) == cudaSuccess ? p.name : "";
}

/* One piece of the GPU's memory, 2 MB as a rule, seen again and again over
 * the whole length: it stays in the last cache however much is read. */
static int near_pages(void **out, size_t bytes) {
  CUmemAllocationProp p;
  memset(&p, 0, sizeof p);
  p.type = CU_MEM_ALLOCATION_TYPE_PINNED;
  p.location.type = CU_MEM_LOCATION_TYPE_DEVICE;
  size_t piece = 0;
  if (bad(cuMemGetAllocationGranularity(&piece, &p, CU_MEM_ALLOC_GRANULARITY_MINIMUM), "memory")) return -1;
  size_t whole = (bytes + piece - 1) / piece * piece;
  CUdeviceptr at;
  CUmemGenericAllocationHandle one;
  if (bad(cuMemAddressReserve(&at, whole, 0, 0, 0), "addresses") || bad(cuMemCreate(&one, piece, &p, 0), "memory")) return -1;
  for (size_t k = 0; k < whole; k += piece)
    if (bad(cuMemMap(at + k, piece, 0, one, 0), "mapping")) return -1;
  CUmemAccessDesc a;
  memset(&a, 0, sizeof a);
  a.location = p.location;
  a.flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE;
  if (bad(cuMemSetAccess(at, whole, &a, 1), "access")) return -1;
  *out = (void *)at;
  return 0;
}

extern "C" int cn_open(int n, const size_t *bytes, const unsigned char *near, const long *sizes) {
  if (n > MOST) return snprintf(said, sizeof said, "more than %d buffers", MOST), -1;
  memcpy(size, sizes, sizeof size);
  if (bad(cudaSetDevice(0), "GPU") || bad(cudaEventCreate(&from), "clock") || bad(cudaEventCreate(&to), "clock")) return -1;
  for (count = 0; count < n; count++) {
    length[count] = bytes[count];
    if (near[count]) {
      if (near_pages(&data[count], bytes[count])) return -1;
    } else if (bad(cudaMalloc(&data[count], bytes[count]), "memory for a buffer")) {
      return -1;
    }
    if (bad(cudaMemset(data[count], 0, bytes[count]), "memory for a buffer")) return -1;
  }
  return bad(cudaDeviceSynchronize(), "GPU") ? -1 : 0;
}
extern "C" int cn_put(int i, const void *p) { return bad(cudaMemcpy(data[i], p, length[i], cudaMemcpyHostToDevice), "copy") ? -1 : 0; }
extern "C" int cn_get(int i, void *p) { return bad(cudaMemcpy(p, data[i], length[i], cudaMemcpyDeviceToHost), "copy") ? -1 : 0; }
extern "C" int cn_fill(int i, int byte) { return bad(cudaMemset(data[i], byte, length[i]), "fill") ? -1 : 0; }

static double between(void) {
  float ms = -1;
  if (bad(cudaDeviceSynchronize(), "the kernel failed") || bad(cudaEventElapsedTime(&ms, from, to), "clock")) return -1;
  return ms;
}
extern "C" double cn_run(void) {
  if (bad(cudaDeviceSynchronize(), "GPU") || bad(cudaEventRecord(from), "clock")) return -1;
  cn_call(data, size);
  if (bad(cudaGetLastError(), "the kernel did not start") || bad(cudaEventRecord(to), "clock")) return -1;
  return between();
}

/* 16 bytes to a thread, one after another over the whole buffer. */
__global__ void cn_move(uint4 *p, size_t n, int way, int *found) {
  size_t all = (size_t)gridDim.x * blockDim.x;
  uint4 last = make_uint4(0, 0, 0, 0);
  for (size_t i = (size_t)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += all) {
    if (way & 1) {
      uint4 v = p[i];
      last.x ^= v.x, last.y ^= v.y, last.z ^= v.z, last.w ^= v.w;
    }
    if (way & 2) p[i] = make_uint4(1, 2, 3, (unsigned)i);
  }
  /* Never true, but only the reads could tell. */
  if (last.x == 0x9e3779b9 && last.y == 0x7f4a7c15 && last.z == 0xf39cc060 && last.w == 0x5cedc834) *found = 1;
}
extern "C" double cn_touch(const unsigned char *way) {
  static int *found;
  if (!found && bad(cudaMalloc(&found, sizeof(int)), "memory")) return -1;
  if (bad(cudaDeviceSynchronize(), "GPU") || bad(cudaEventRecord(from), "clock")) return -1;
  for (int b = 0; b < count; b++) {
    size_t n = length[b] / 16;
    unsigned blocks = n / 256 + 1 < 16384 ? (unsigned)(n / 256 + 1) : 16384;
    if (way[b] && n) cn_move<<<blocks, 256>>>((uint4 *)data[b], n, way[b], found);
  }
  if (bad(cudaGetLastError(), "GPU") || bad(cudaEventRecord(to), "clock")) return -1;
  return between();
}
