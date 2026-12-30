/* SPDX-FileCopyrightText: 2026 CodeNib Contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * A Metal kernel, run on the Mac's own GPU. Its text, kernel.metal, stands
 * beside this library. */
#include "device.h"

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* Written for the launch by build.py. */
extern const char *cn_kernel;
extern int cn_arguments;
extern void cn_shape(const long *sizes, unsigned *to);
extern int cn_argument(int i, const long *sizes, void *to);
extern long cn_threadgroup(int i, const long *sizes);

enum { MOST = 32 };
static id<MTLDevice> gpu;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> kernel, reads, writes;
static id<MTLBuffer> data[MOST], warm, seen;
static id<MTLHeap> piece; /* what the near buffers all stand on */
static size_t length[MOST];
static long size[MOST];
static int count;
static char said[1024];

static int fail(NSString *what, NSError *why) {
  NSString *all = why ? [NSString stringWithFormat:@"%@: %@", what, why.localizedDescription] : what;
  snprintf(said, sizeof said, "%s", all.UTF8String);
  return -1;
}
const char *cn_error(void) { return said; }
int cn_can_near(void) {
  if (@available(macOS 26.0, *)) return 1;
  return 0;
}
int cn_sample(int on) { return (void)on, -1; }
int cn_samples(void **f, int m, int d) { return (void)f, (void)m, (void)d, 0; }
const char *cn_places(void) { return ""; }
const char *cn_chip(void) { return gpu.name.UTF8String; }

static id<MTLComputePipelineState> pipeline(NSString *text, NSString *name) {
  NSError *why = nil;
  id<MTLLibrary> all = [gpu newLibraryWithSource:text options:nil error:&why];
  if (!all) return fail(@"it does not compile", why), nil;
  id<MTLFunction> one = [all newFunctionWithName:name];
  if (!one) return fail([NSString stringWithFormat:@"no kernel named %@", name], nil), nil;
  id<MTLComputePipelineState> made = [gpu newComputePipelineStateWithFunction:one error:&why];
  if (!made) fail(@"it cannot run", why);
  return made;
}

/* One 256 KB page of the GPU's memory, seen again and again over the whole
 * length: it stays in the GPU's cache however much is read. */
static id<MTLBuffer> near_pages(size_t bytes) API_AVAILABLE(macos(26.0)) {
  enum { PAGE = 256 << 10 };
  if (!piece) {
    MTLHeapDescriptor *d = [MTLHeapDescriptor new];
    d.type = MTLHeapTypePlacement;
    d.size = PAGE;
    d.storageMode = MTLStorageModePrivate;
    d.maxCompatiblePlacementSparsePageSize = MTLSparsePageSize256;
    if (!(piece = [gpu newHeapWithDescriptor:d])) return nil;
  }
  size_t pages = (bytes + PAGE - 1) / PAGE;
  id<MTLBuffer> all = [gpu newBufferWithLength:pages * PAGE
                                       options:MTLResourceStorageModePrivate
                       placementSparsePageSize:MTLSparsePageSize256];
  id<MTL4CommandQueue> maps = [gpu newMTL4CommandQueue];
  id<MTLSharedEvent> mapped = [gpu newSharedEvent];
  if (!all || !maps || !mapped) return nil;
  NSMutableData *room = [NSMutableData dataWithLength:pages * sizeof(MTL4UpdateSparseBufferMappingOperation)];
  MTL4UpdateSparseBufferMappingOperation *each = room.mutableBytes;
  for (size_t k = 0; k < pages; k++) {
    each[k].mode = MTLSparseTextureMappingModeMap;
    each[k].bufferRange = NSMakeRange(k, 1);
    each[k].heapOffset = 0;
  }
  [maps updateBufferMappings:all heap:piece operations:each count:pages];
  [maps signalEvent:mapped value:1];
  return [mapped waitUntilSignaledValue:1 timeoutMS:10000] ? all : nil;
}

static NSString *const MOVES =
    @"#include <metal_stdlib>\nusing namespace metal;\n"
     "kernel void cn_reads(device const uint4 *p [[buffer(0)]], device atomic_uint *s [[buffer(1)]],"
     " uint i [[thread_position_in_grid]]) {\n"
     "  if (all(p[i] == uint4(0x9e3779b9, 0x7f4a7c15, 0xf39cc060, 0x5cedc834)))"
     " atomic_fetch_add_explicit(s, 1, memory_order_relaxed); }\n"
     "kernel void cn_writes(device uint4 *p [[buffer(0)]], uint i [[thread_position_in_grid]]) {"
     " p[i] = uint4(1, 2, 3, i); }\n";

int cn_open(int n, const size_t *bytes, const unsigned char *near, const long *sizes) {
  @autoreleasepool {
    if (n > MOST) return fail(@"too many buffers", nil);
    memcpy(size, sizes, sizeof size);
    gpu = MTLCreateSystemDefaultDevice();
    if (!gpu) return fail(@"this Mac offers no GPU", nil);
    queue = [gpu newCommandQueue];
    Dl_info at;
    dladdr((void *)cn_open, &at);
    NSString *beside = [@(at.dli_fname) stringByDeletingLastPathComponent];
    NSError *why = nil;
    NSString *text = [NSString stringWithContentsOfFile:[beside stringByAppendingPathComponent:@"kernel.metal"]
                                               encoding:NSUTF8StringEncoding
                                                  error:&why];
    if (!text) return fail(@"kernel.metal", why);
    if (!(kernel = pipeline(text, @(cn_kernel)))) return -1;
    if (!(reads = pipeline(MOVES, @"cn_reads")) || !(writes = pipeline(MOVES, @"cn_writes"))) return -1;
    unsigned shape[6];
    cn_shape(size, shape);
    if ((unsigned long)shape[3] * shape[4] * shape[5] > kernel.maxTotalThreadsPerThreadgroup)
      return fail([NSString stringWithFormat:@"a group may have %lu threads at most",
                                             (unsigned long)kernel.maxTotalThreadsPerThreadgroup], nil);
    for (count = 0; count < n; count++) {
      length[count] = bytes[count];
      if (near[count]) {
        if (@available(macOS 26.0, *)) data[count] = near_pages(bytes[count]);
      } else {
        data[count] = [gpu newBufferWithLength:bytes[count] options:MTLResourceStorageModeShared];
      }
      if (!data[count]) return fail(@"no memory for a buffer", nil);
    }
    seen = [gpu newBufferWithLength:4 options:MTLResourceStorageModeShared];
    warm = [gpu newBufferWithLength:64 << 20 options:MTLResourceStorageModePrivate];
    return 0;
  }
}
/* The near buffers are the GPU's alone: what goes in is copied there. */
static int through(int i, void (^with)(void *)) {
  if (data[i].contents) return with(data[i].contents), 0;
  @autoreleasepool {
    id<MTLBuffer> way = [gpu newBufferWithLength:length[i] options:MTLResourceStorageModeShared];
    if (!way) return fail(@"no memory for a buffer", nil);
    with(way.contents);
    id<MTLCommandBuffer> c = [queue commandBuffer];
    id<MTLBlitCommandEncoder> e = [c blitCommandEncoder];
    /* Every page is the same one: the last to be written stands. */
    size_t page = 256 << 10, last = (length[i] - 1) / page * page;
    for (size_t at = last > page ? last - page : 0; at < length[i]; at += page)
      [e copyFromBuffer:way sourceOffset:at toBuffer:data[i] destinationOffset:at size:MIN(page, length[i] - at)];
    [e endEncoding];
    [c commit];
    [c waitUntilCompleted];
    return c.error ? fail(@"copy", c.error) : 0;
  }
}
int cn_put(int i, const void *from) { return through(i, ^(void *to) { memcpy(to, from, length[i]); }); }
int cn_get(int i, void *to) {
  if (!data[i].contents) return fail(@"nothing to read there", nil);
  return memcpy(to, data[i].contents, length[i]), 0;
}
int cn_fill(int i, int byte) { return through(i, ^(void *to) { memset(to, byte, length[i]); }); }

static void move(id<MTLComputeCommandEncoder> e, id<MTLComputePipelineState> p, id<MTLBuffer> b) {
  [e setComputePipelineState:p];
  [e setBuffer:b offset:0 atIndex:0];
  [e setBuffer:seen offset:0 atIndex:1];
  [e dispatchThreads:MTLSizeMake(b.length / 16 ?: 1, 1, 1)
      threadsPerThreadgroup:MTLSizeMake(p.maxTotalThreadsPerThreadgroup, 1, 1)];
}
/* The GPU slows its clock as soon as it rests: something runs right before
 * whatever is timed. It has to be over by then: a Mac's GPU runs two command
 * buffers at once when neither needs the other, and what is timed would share
 * the memory with this. And it has to be long enough: after 2 ms of it an M6
 * still computes at two thirds of its speed, after 8 ms at all of it. */
static void wake(void) {
  id<MTLCommandBuffer> c = [queue commandBuffer];
  id<MTLComputeCommandEncoder> e = [c computeCommandEncoder];
  for (int k = 0; k < 24; k++) move(e, reads, warm);
  [e endEncoding];
  [c commit];
  [c waitUntilCompleted];
}
static double done(id<MTLCommandBuffer> c) {
  [c commit];
  [c waitUntilCompleted];
  if (c.status != MTLCommandBufferStatusCompleted) return fail(@"the kernel failed", c.error), -1;
  return (c.GPUEndTime - c.GPUStartTime) * 1000;
}

double cn_run(void) {
  @autoreleasepool {
    wake();
    id<MTLCommandBuffer> c = [queue commandBuffer];
    id<MTLComputeCommandEncoder> e = [c computeCommandEncoder];
    [e setComputePipelineState:kernel];
    if (piece) [e useHeap:piece];
    int next = 0;
    for (int i = 0; i < cn_arguments; i++) {
      unsigned char plain[16];
      int n = cn_argument(i, size, plain);
      if (n)
        [e setBytes:plain length:n atIndex:i];
      else
        [e setBuffer:data[next++] offset:0 atIndex:i];
    }
    for (int i = 0; i < 8; i++) {
      long n = cn_threadgroup(i, size);
      if (n) [e setThreadgroupMemoryLength:(n + 15) / 16 * 16 atIndex:i];
    }
    unsigned s[6];
    cn_shape(size, s);
    [e dispatchThreadgroups:MTLSizeMake(s[0], s[1], s[2]) threadsPerThreadgroup:MTLSizeMake(s[3], s[4], s[5])];
    [e endEncoding];
    return done(c);
  }
}
double cn_touch(const unsigned char *way) {
  @autoreleasepool {
    wake();
    id<MTLCommandBuffer> c = [queue commandBuffer];
    id<MTLComputeCommandEncoder> e = [c computeCommandEncoder];
    for (int b = 0; b < count; b++) {
      if (way[b] & 1) move(e, reads, data[b]);
      if (way[b] & 2) move(e, writes, data[b]);
    }
    [e endEncoding];
    return done(c);
  }
}
