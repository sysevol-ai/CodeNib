# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Count readings into named bins and report the fullest, in three stages."""

NAME = "histogram"
LIMIT = 0
N = 6000
EDGES = [n * 0.5 for n in range(201)]


def given():
    return [((n * 7919) % 10007) / 100.07 for n in range(N)]


def clean(readings):
    # Drop what the sensor cannot have read; sort so that equal runs meet.
    kept = []
    for value in readings:
        if 0 <= value < 100:
            kept.append(value)
    kept.sort()
    return kept


def bins(readings):
    counts = [0] * (len(EDGES) - 1)
    for value in readings:
        # The bin whose lower edge is the last one not above the value.
        below = [edge for edge in EDGES if edge <= value]
        counts[EDGES.index(below[-1])] += 1
    return counts


def fullest(counts):
    ranked = sorted(range(len(counts)), key=lambda n: (-counts[n], n))
    return [(EDGES[n], counts[n]) for n in ranked[:10]]


STAGES = [("clean", clean), ("bins", bins), ("fullest", fullest)]


def reference(readings):
    counts = {}
    for value in readings:
        if 0 <= value < 100:
            counts[int(value * 2)] = counts.get(int(value * 2), 0) + 1
    ranked = sorted(counts, key=lambda n: (-counts[n], n))
    return [(n * 0.5, counts[n]) for n in ranked[:10]]


def distance(got, wanted):
    return 0 if list(got) == list(wanted) else 1
