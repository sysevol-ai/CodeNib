# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Append evidence to a ranked adjacency without displacing its previous results."""
from collections import defaultdict

from .projection import Adjacency


def rare_calls(rows, prior):
    """A method with many implementations may still have very few call sites."""
    sources = defaultdict(set)
    for f in rows.facts.values():
        for site in f.sites:
            if site.caller in rows.ids and site.receiver not in (
                "",
                "self",
                "cls",
                "super()",
            ):
                sources[site.leaf].add(site.caller)
    groups = []
    for name, callers in sources.items():
        if len(callers) > 3:
            continue
        targets = [k for k in rows.leaves.get(name, ()) if "." in rows.defs[k].name]
        if 4 <= len(targets) <= 64:
            groups.append((len(callers) * len(targets), name, targets))
    for _, name, targets in sorted(groups):
        for src in sorted(sources[name]):
            for dst in targets:
                if src != dst and (src, dst) not in prior:
                    yield src, dst


def append_spare(base, candidates, limit=None):
    """Share unchanged tuples and append each eligible pair in both directions.

    The two directions can have different degrees. Admit a pair if at least
    one endpoint has spare capacity at five in the original projection.
    The other endpoint still receives it, always after its existing results.
    """
    rows = base.rows
    added = {}
    for a, b in candidates:
        if limit is not None and len(added) >= limit:
            break
        outgoing = base.postings.get((rows.ids[a], "callees"), ())
        incoming = base.postings.get((rows.ids[b], "callers"), ())
        if (len(outgoing) >= 5 and len(incoming) >= 5) or rows.ids[b] in outgoing:
            continue
        added[a, b] = -len(added)
    result = Adjacency(rows, added)
    changes = result.postings
    result.postings = base.postings.copy()
    for slot, ids in changes.items():
        result.postings[slot] = base.postings.get(slot, ()) + ids
    return result


def verify_prefix(base, extended):
    """The full prefix invariant implies identical old results for any budget."""
    for slot, ids in base.postings.items():
        if extended.postings.get(slot, ())[: len(ids)] != ids:
            raise ValueError(f"displaced original predictions at {slot}")
    return len(base.postings)
