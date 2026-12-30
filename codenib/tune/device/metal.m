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
int cn_can_near(void) { return 0; }
int cn_sample(int on) { return (void)on, -1; }
int cn_samples(void **f, int m, int d) { return (void)f, (void)m, (void)d, 0; }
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
    for (int i = 0; i < n; i++)
      if (near[i]) return fail(@"not on this chip", nil);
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
      data[count] = [gpu newBufferWithLength:bytes[count] options:MTLResourceStorageModeShared];
      if (!data[count]) return fail(@"no memory for a buffer", nil);
    }
    seen = [gpu newBufferWithLength:4 options:MTLResourceStorageModeShared];
    warm = [gpu newBufferWithLength:64 << 20 options:MTLResourceStorageModePrivate];
    return 0;
  }
}
int cn_put(int i, const void *from) { return memcpy(data[i].contents, from, length[i]), 0; }
int cn_get(int i, void *to) { return memcpy(to, data[i].contents, length[i]), 0; }
int cn_fill(int i, int byte) { return memset(data[i].contents, byte, length[i]), 0; }

static void move(id<MTLComputeCommandEncoder> e, id<MTLComputePipelineState> p, id<MTLBuffer> b) {
  [e setComputePipelineState:p];
  [e setBuffer:b offset:0 atIndex:0];
  [e setBuffer:seen offset:0 atIndex:1];
  [e dispatchThreads:MTLSizeMake(b.length / 16 ?: 1, 1, 1)
      threadsPerThreadgroup:MTLSizeMake(p.maxTotalThreadsPerThreadgroup, 1, 1)];
}
/* The GPU slows its clock as soon as it rests: something runs right before
 * whatever is timed. */
static void wake(void) {
  id<MTLCommandBuffer> c = [queue commandBuffer];
  id<MTLComputeCommandEncoder> e = [c computeCommandEncoder];
  for (int k = 0; k < 4; k++) move(e, reads, warm);
  [e endEncoding];
  [c commit];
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
