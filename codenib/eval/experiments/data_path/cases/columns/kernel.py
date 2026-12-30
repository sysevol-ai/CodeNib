# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Scale each column of a table to its own largest value, in three stages."""

NAME = "column scale"
LIMIT = 1e-12
ROWS, COLS = 220, 60


def given():
    return [[((r * 13 + c * 29) % 101) + 1.0 for c in range(COLS)] for r in range(ROWS)]


def checked(table):
    # Every row as long as the first, every cell a number.
    for row in table:
        if len(row) != COLS:
            raise ValueError("ragged table")
        for cell in row:
            if not isinstance(cell, float):
                raise TypeError("not a number")
    return table


def scaled(table):
    out = []
    for row in table:
        new = []
        for c in range(COLS):
            column = [other[c] for other in table]
            new.append(row[c] / max(column))
        out.append(new)
    return out


def rounded(table):
    return [[round(cell, 9) for cell in row] for row in table]


STAGES = [("checked", checked), ("scaled", scaled), ("rounded", rounded)]


def reference(table):
    tops = [max(row[c] for row in table) for c in range(COLS)]
    return [[round(row[c] / tops[c], 9) for c in range(COLS)] for row in table]


def distance(got, wanted):
    try:
        return max(
            abs(a - b)
            for g, w in zip(got, wanted, strict=True)
            for a, b in zip(g, w, strict=True)
        )
    except (TypeError, ValueError):
        return float("inf")
