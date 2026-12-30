/* SPDX-FileCopyrightText: 2026 CodeNib Contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * What runs one kernel on one kind of chip. `cpu.c`, `cuda.cu` and `metal.m`
 * each implement it; `worker.py` drives it and knows no chip.
 *
 * A size is one of the launch's named sizes, in the launch's order. A buffer
 * is one of its arguments that points to data, in the order they are passed.
 */
#ifndef CODENIB_TUNE_DEVICE_H
#define CODENIB_TUNE_DEVICE_H
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif

/* Makes the buffers. One marked `near` has all its pages on one small piece
 * of memory: the kernel runs as ever, and its data is always close by. */
int cn_open(int n, const size_t *bytes, const unsigned char *near, const long *sizes);
int cn_put(int i, const void *from);
int cn_get(int i, void *to);
int cn_fill(int i, int byte);
/* Milliseconds the kernel took, waited for; below 0 when it failed. */
double cn_run(void);
/* Milliseconds that reading every buffer with way 1 or 3 and writing every
 * one with way 2 or 3 takes, once each and nothing else. */
double cn_touch(const unsigned char *way);
const char *cn_chip(void);
const char *cn_error(void);
/* Whether `near` and the samples are there on this chip. */
int cn_can_near(void);
/* While on, cn_run notes where it is, a thousand times a second. */
int cn_sample(int on);
/* Up to `most` frames, `depth` to a sample, 0 where there are fewer. */
int cn_samples(void **frames, int most, int depth);
/* Where a chip names the lines itself: "samples waiting line file\n" for
 * each, `waiting` of them for memory. "" where it gives frames. */
const char *cn_places(void);

#ifdef __cplusplus
}
#endif
#endif
