/* SPDX-FileCopyrightText: 2026 CodeNib Contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * A kernel that is a C or C++ function, run on the processor. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "device.h"

#include <errno.h>
#include <execinfo.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/sysctl.h>
#include <sys/ucontext.h>
#endif

extern void cn_call(void **buffers, const long *sizes);

enum { MOST = 32, DEPTH = 24, KEEP = 1 << 14 };
static void *data[MOST];
static size_t length[MOST];
static long size[MOST];
static int count;
static char said[256];

static int fail(const char *what) {
  snprintf(said, sizeof said, "%s: %s", what, strerror(errno));
  return -1;
}
const char *cn_error(void) { return said; }
int cn_can_near(void) { return 1; }
const char *cn_places(void) { return ""; }

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

/* One page of memory, seen again and again over the whole length. */
static void *near_pages(size_t bytes, size_t page) {
  char name[64];
  snprintf(name, sizeof name, "/codenib-%d", (int)getpid());
  int f = shm_open(name, O_RDWR | O_CREAT | O_EXCL, 0600);
  if (f < 0) return NULL;
  shm_unlink(name);
  char *all = NULL;
  if (!ftruncate(f, (off_t)page)) {
    all = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    for (size_t at = 0; all != MAP_FAILED && at < bytes; at += page)
      if (mmap(all + at, page, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED, f, 0) == MAP_FAILED) {
        int why = errno;
        munmap(all, bytes);
        errno = why;
        all = MAP_FAILED;
      }
  }
  close(f);
  return all == MAP_FAILED ? NULL : all;
}

int cn_open(int n, const size_t *bytes, const unsigned char *near, const long *sizes) {
  size_t own = (size_t)sysconf(_SC_PAGESIZE);
  if (n > MOST) return errno = E2BIG, fail("buffers");
  memcpy(size, sizes, sizeof size);
  for (count = 0; count < n; count++) {
    /* no more pieces than a process may have on Linux, 65530 in all */
    size_t page = own;
    while (bytes[count] / page > 8000) page *= 2;
    size_t whole = (bytes[count] + page) / page * page;
    length[count] = bytes[count];
    data[count] = near[count] ? near_pages(whole, page)
                              : mmap(NULL, whole, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (!data[count] || data[count] == MAP_FAILED) return fail("memory for a buffer");
    memset(data[count], 0, whole);
  }
  return 0;
}
int cn_put(int i, const void *from) { return memcpy(data[i], from, length[i]), 0; }
int cn_get(int i, void *to) { return memcpy(to, data[i], length[i]), 0; }
int cn_fill(int i, int byte) { return memset(data[i], byte, length[i]), 0; }

/* ---------- where it is while it runs ---------- */
static void *frames[KEEP][DEPTH];
static volatile sig_atomic_t taken, inside;

static void look(int signal, siginfo_t *of, void *was) {
  (void)signal, (void)of, (void)was;
  if (!inside || taken >= KEEP) return;
  int why = errno, n = backtrace(frames[taken], DEPTH);
#ifdef __APPLE__
  /* The third frame is where it stood. A Mac leaves that one out, and goes on
   * with where the last call returns to. */
  if (n > 2) {
    void **at = frames[taken];
    if (n < DEPTH) n++;
    memmove(at + 3, at + 2, (size_t)(n - 3) * sizeof *at);
#ifdef __arm64__
    at[2] = (void *)(uintptr_t)__darwin_arm_thread_state64_get_pc(((ucontext_t *)was)->uc_mcontext->__ss);
#else
    at[2] = (void *)((ucontext_t *)was)->uc_mcontext->__ss.__rip;
#endif
  }
#endif
  for (; n < DEPTH; n++) frames[taken][n] = NULL;
  taken++;
  errno = why;
}
int cn_sample(int on) {
  void *first[4];
  backtrace(first, 4); /* loads what it needs, outside the handler */
  struct sigaction a;
  memset(&a, 0, sizeof a);
  a.sa_sigaction = look;
  a.sa_flags = SA_RESTART | SA_SIGINFO;
  if (on && sigaction(SIGALRM, &a, NULL)) return fail("sampling");
  struct itimerval t = {{0, on ? 997 : 0}, {0, on ? 997 : 0}};
  if (on) taken = 0;
  return setitimer(ITIMER_REAL, &t, NULL) ? fail("sampling") : 0;
}
int cn_samples(void **to, int most, int depth) {
  int n = taken < most ? taken : most;
  for (int i = 0; i < n; i++)
    for (int k = 0; k < depth; k++) to[i * depth + k] = k < DEPTH ? frames[i][k] : NULL;
  return n;
}

double cn_run(void) {
  inside = 1;
  double from = now();
  cn_call(data, size);
  double took = now() - from;
  inside = 0;
  return took;
}

static volatile uint64_t sink;
double cn_touch(const unsigned char *way) {
  double from = now();
  for (int b = 0; b < count; b++) {
    uint64_t *p = data[b], sum = 0;
    long n = (long)(length[b] / 8);
    if (way[b] == 1) {
#ifdef _OPENMP
#pragma omp parallel for reduction(+ : sum)
#endif
      for (long i = 0; i < n; i++) sum += p[i];
      sink += sum;
    } else if (way[b] == 2) {
#ifdef _OPENMP
#pragma omp parallel for
#endif
      for (long i = 0; i < n; i++) p[i] = 1;
    } else if (way[b] == 3) {
#ifdef _OPENMP
#pragma omp parallel for
#endif
      for (long i = 0; i < n; i++) p[i] += 1;
    }
  }
  return now() - from;
}

const char *cn_chip(void) {
  static char name[128] = "";
#ifdef __APPLE__
  size_t n = sizeof name;
  sysctlbyname("machdep.cpu.brand_string", name, &n, NULL, 0);
#else
  char line[512];
  FILE *f = fopen("/proc/cpuinfo", "r");
  while (f && fgets(line, sizeof line, f))
    if (!strncmp(line, "model name", 10)) {
      char *at = strchr(line, ':');
      snprintf(name, sizeof name, "%.120s", at ? at + 2 : "");
      name[strcspn(name, "\n")] = 0;
      break;
    }
  if (f) fclose(f);
#endif
  return name;
}
