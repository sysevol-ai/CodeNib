/* SPDX-FileCopyrightText: 2026 CodeNib Contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * A CUDA kernel, run on the first GPU this process can see. */
#include "device.h"

#include <cuda.h>
#include <cuda_runtime.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern "C" void cn_call(void **buffers, const long *sizes);

enum { MOST = 32 };
static void *data[MOST];
static size_t length[MOST];
static long size[MOST];
static int count;
static char said[256];
static cudaEvent_t from, to;
static int unwatched;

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

#ifdef CN_CUPTI
/* The GPU notes, every few thousand cycles, which instruction each of its
 * cores stands on, and why it does not go on. */
#include <cupti.h>
#include <cupti_pcsampling.h>

enum { MOST_CUBINS = 16, MOST_PCS = 16384, MOST_WHYS = 256, NAME = 128 };
static struct { uint64_t crc; size_t size; void *bytes; } cubin[MOST_CUBINS];
static int cubins;
static char why[MOST_WHYS][NAME];
static uint32_t whys[MOST_WHYS];
static size_t reasons;
static CUpti_PCSamplingData found;
static char *places;

static int bad(CUptiResult e, const char *what) {
  const char *words = "";
  if (e != CUPTI_SUCCESS) cuptiGetResultString(e, &words), snprintf(said, sizeof said, "%s: %s", what, words);
  return e != CUPTI_SUCCESS;
}
static void CUPTIAPI on_module(void *, CUpti_CallbackDomain, CUpti_CallbackId id, const CUpti_CallbackData *data) {
  if (id != CUPTI_CBID_RESOURCE_MODULE_LOADED || cubins == MOST_CUBINS) return;
  const CUpti_ResourceData *r = (const CUpti_ResourceData *)data;
  const CUpti_ModuleResourceData *m = (const CUpti_ModuleResourceData *)r->resourceDescriptor;
  void *bytes = malloc(m->cubinSize);
  memcpy(bytes, m->pCubin, m->cubinSize);
  CUpti_GetCubinCrcParams p = {CUpti_GetCubinCrcParamsSize};
  p.cubin = bytes, p.cubinSize = m->cubinSize;
  if (cuptiGetCubinCrc(&p) != CUPTI_SUCCESS) return free(bytes);
  cubin[cubins].crc = p.cubinCrc, cubin[cubins].size = m->cubinSize, cubin[cubins++].bytes = bytes;
}
/* The kernels are noted as they are loaded, so this comes before any runs. */
static int watch(void) {
  CUpti_SubscriberHandle me;
  return bad(cuptiSubscribe(&me, (CUpti_CallbackFunc)on_module, NULL), "sampling") ||
         bad(cuptiEnableCallback(1, me, CUPTI_CB_DOMAIN_RESOURCE, CUPTI_CBID_RESOURCE_MODULE_LOADED), "sampling");
}
static int start_sampling(CUcontext ctx) {
  CUpti_PCSamplingEnableParams on = {CUpti_PCSamplingEnableParamsSize, NULL, ctx};
  if (bad(cuptiPCSamplingEnable(&on), "sampling")) return -1;
  CUpti_PCSamplingGetNumStallReasonsParams many = {CUpti_PCSamplingGetNumStallReasonsParamsSize, NULL, ctx, &reasons};
  if (bad(cuptiPCSamplingGetNumStallReasons(&many), "sampling") || reasons > MOST_WHYS) return -1;
  char *names[MOST_WHYS];
  for (size_t k = 0; k < reasons; k++) names[k] = why[k];
  CUpti_PCSamplingGetStallReasonsParams each = {CUpti_PCSamplingGetStallReasonsParamsSize, NULL, ctx, reasons, whys, names};
  if (bad(cuptiPCSamplingGetStallReasons(&each), "sampling")) return -1;
  memset(&found, 0, sizeof found);
  found.size = sizeof found, found.collectNumPcs = MOST_PCS;
  found.pPcData = (CUpti_PCSamplingPCData *)calloc(MOST_PCS, sizeof *found.pPcData);
  for (size_t k = 0; k < MOST_PCS; k++) {
    found.pPcData[k].size = sizeof *found.pPcData;
    found.pPcData[k].stallReason = (CUpti_PCSamplingStallReason *)calloc(reasons, sizeof(CUpti_PCSamplingStallReason));
  }
  CUpti_PCSamplingConfigurationInfo set[4];
  memset(set, 0, sizeof set);
  set[0].attributeType = CUPTI_PC_SAMPLING_CONFIGURATION_ATTR_TYPE_STALL_REASON;
  set[0].attributeData.stallReasonData.stallReasonCount = reasons;
  set[0].attributeData.stallReasonData.pStallReasonIndex = whys;
  set[1].attributeType = CUPTI_PC_SAMPLING_CONFIGURATION_ATTR_TYPE_SAMPLING_DATA_BUFFER;
  set[1].attributeData.samplingDataBufferData.samplingDataBuffer = &found;
  set[2].attributeType = CUPTI_PC_SAMPLING_CONFIGURATION_ATTR_TYPE_COLLECTION_MODE;
  set[2].attributeData.collectionModeData.collectionMode = CUPTI_PC_SAMPLING_COLLECTION_MODE_CONTINUOUS;
  set[3].attributeType = CUPTI_PC_SAMPLING_CONFIGURATION_ATTR_TYPE_SAMPLING_PERIOD;
  set[3].attributeData.samplingPeriodData.samplingPeriod = 13; /* 2^13 cycles */
  CUpti_PCSamplingConfigurationInfoParams all = {CUpti_PCSamplingConfigurationInfoParamsSize, NULL, ctx, 4, set};
  return bad(cuptiPCSamplingSetConfigurationAttribute(&all), "sampling") ? -1 : 0;
}
/* These wait for the GPU's memory; the others for the arithmetic, for each
 * other, or for what stands on the chip. */
static int for_memory(uint32_t index) {
  static const char *const waits[] = {"long_scoreboard", "lsu_throttle", "tex_throttle", "membar", "imc_miss"};
  for (size_t k = 0; k < reasons; k++)
    if (whys[k] == index)
      for (const char *w : waits)
        if (strstr(why[k], w)) return 1;
  return 0;
}
static int end_sampling(CUcontext ctx) {
  CUpti_PCSamplingDisableParams off = {CUpti_PCSamplingDisableParamsSize, NULL, ctx};
  if (bad(cudaDeviceSynchronize(), "GPU") || bad(cuptiPCSamplingDisable(&off), "sampling")) return -1;
  size_t room = 1;
  FILE *out = open_memstream(&places, &room);
  for (size_t k = 0; k < found.totalNumPcs && k < MOST_PCS; k++) {
    const CUpti_PCSamplingPCData *pc = &found.pPcData[k];
    unsigned long samples = 0, waiting = 0;
    for (size_t j = 0; j < pc->stallReasonCount; j++) {
      const CUpti_PCSamplingStallReason *r = &pc->stallReason[j];
      /* "not_issued" counts a part of the others a second time. */
      const char *name = "";
      for (size_t i = 0; i < reasons; i++)
        if (whys[i] == r->pcSamplingStallReasonIndex) name = why[i];
      if (strstr(name, "not_issued")) continue;
      samples += r->samples;
      if (for_memory(r->pcSamplingStallReasonIndex)) waiting += r->samples;
    }
    for (int c = 0; samples && c < cubins; c++) {
      if (cubin[c].crc != pc->cubinCrc) continue;
      CUpti_GetSassToSourceCorrelationParams p = {CUpti_GetSassToSourceCorrelationParamsSize};
      p.cubin = cubin[c].bytes, p.cubinSize = cubin[c].size;
      p.functionName = pc->functionName, p.pcOffset = pc->pcOffset;
      if (cuptiGetSassToSourceCorrelation(&p) == CUPTI_SUCCESS && p.fileName)
        fprintf(out, "%lu %lu %u %s/%s\n", samples, waiting, p.lineNumber, p.dirName ? p.dirName : "", p.fileName);
      else
        fprintf(out, "%lu %lu 0 ?\n", samples, waiting);
      free(p.fileName), free(p.dirName);
      break;
    }
  }
  return fclose(out);
}
extern "C" int cn_sample(int on) {
  CUcontext ctx;
  if (unwatched) return -1;
  if (bad(cuCtxGetCurrent(&ctx), "GPU")) return -1;
  return on ? start_sampling(ctx) : end_sampling(ctx);
}
extern "C" const char *cn_places(void) { return places ? places : ""; }
#else
static int watch(void) { return 0; }
extern "C" int cn_sample(int) {
  snprintf(said, sizeof said, "this CUDA toolkit has no CUPTI");
  return -1;
}
extern "C" const char *cn_places(void) { return ""; }
#endif

extern "C" int cn_open(int n, const size_t *bytes, const unsigned char *near, const long *sizes) {
  if (n > MOST) return snprintf(said, sizeof said, "more than %d buffers", MOST), -1;
  /* Who may not sample still gets the time: cn_sample says why. */
  if (getenv("CN_SAMPLES")) unwatched = watch();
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
