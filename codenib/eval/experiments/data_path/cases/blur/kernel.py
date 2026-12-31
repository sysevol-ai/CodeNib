# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A 3x3 blur of a small grey picture, in three stages."""

NAME = "blur 3x3"
LIMIT = 1e-9
W, H = 96, 64


def given():
    return [[((x * 31 + y * 17) % 97) / 97 for x in range(W)] for y in range(H)]


def texel(picture, x, y):
    x = min(max(x, 0), W - 1)
    y = min(max(y, 0), H - 1)
    # Stored gamma-encoded: every read decodes it.
    return picture[y][x] ** 2.2


def weights(picture):
    # One weight for each of the nine taps, worked out afresh.
    taps = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            near = 2 - abs(dx) - abs(dy)
            taps.append((dx, dy, float(2**near)))
    whole = 0.0
    for _, _, weight in taps:
        whole = whole + weight
    return picture, [(dx, dy, weight / whole) for dx, dy, weight in taps]


def gather(state):
    picture, taps = state
    out = []
    for y in range(H):
        row = []
        for x in range(W):
            total = 0.0
            for dx, dy, weight in taps:
                colour = texel(picture, x + dx, y + dy)
                # The alpha of a grey picture is its own value, read again.
                alpha = texel(picture, x + dx, y + dy) * 0 + 1
                total += colour * alpha * weight
            row.append(total)
        out.append(row)
    return out


def encode(picture):
    return [[value ** (1 / 2.2) for value in row] for row in picture]


STAGES = [("weights", weights), ("gather", gather), ("encode", encode)]


def reference(picture):
    kernel = [1, 2, 1, 2, 4, 2, 1, 2, 1]
    out = []
    for y in range(H):
        row = []
        for x in range(W):
            total, n = 0.0, 0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    xx, yy = min(max(x + dx, 0), W - 1), min(max(y + dy, 0), H - 1)
                    total += picture[yy][xx] ** 2.2 * kernel[n] / 16
                    n += 1
            row.append(total ** (1 / 2.2))
        out.append(row)
    return out


def distance(got, wanted):
    try:
        return max(
            abs(a - b)
            for g, w in zip(got, wanted, strict=True)
            for a, b in zip(g, w, strict=True)
        )
    except (TypeError, ValueError):
        return float("inf")
