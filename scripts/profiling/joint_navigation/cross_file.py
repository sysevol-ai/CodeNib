# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Candidate evidence specific to the second navigation study."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict

from codenib.types import EDGE_TYPE_REFERENCE

from .callbacks import direct_name, within
from .projection import Receivers, bind
from .receiver import attribute

CHANNELS = ("protocol", "registry", "reflect")


def table_anchors(graph, rows):
    """Keep module-level callable references discarded by the function-only view."""
    bound = bind(graph, rows)
    by_line = defaultdict(set)
    for edge in graph.es:
        if edge.target in bound and edge["type"] == EDGE_TYPE_REFERENCE:
            by_line[edge["anchor_file"], edge["anchor_line"]].add(bound[edge.target])
    return by_line


def operations(nodes, name):
    """Read and write are separate slots even for a shared container."""
    for node in nodes:
        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Attribute)
                and direct_name(node.func.value) == name
            ):
                yield node.func.attr
            elif (
                direct_name(node.func) == "len"
                and len(node.args) == 1
                and direct_name(node.args[0]) == name
            ):
                yield "__len__"
        elif isinstance(node, ast.Subscript) and direct_name(node.value) == name:
            if isinstance(node.ctx, ast.Store):
                yield "__setitem__"
            elif isinstance(node.ctx, ast.Load):
                yield "__getitem__"
        elif isinstance(node, ast.For) and direct_name(node.iter) == name:
            yield "__iter__"


def family_edges(rows, families):
    """Require two named operations and one unambiguous implementing class."""
    for members in families.values():
        if len(members) < 2:
            continue
        names = {n for ops in members.values() for n in ops if not n.startswith("__")}
        if len(names) < 2:
            continue
        owners = set.intersection(
            *[
                {
                    k.rsplit(".", 1)[0]
                    for k in rows.leaves.get(name, ())
                    if "." in rows.defs[k].name
                }
                for name in names
            ]
        )
        if len(owners) != 1:
            continue
        owner = owners.pop()
        for caller, methods in members.items():
            for name in methods:
                key = f"{owner}.{name}()"
                if name.startswith("__") and key in rows.ids and caller != key:
                    yield caller, key


def registrations(path, body, anchors):
    """Bind each literal table column through the compiler's location evidence."""
    columns = defaultdict(set)
    for node in body:
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        else:
            continue
        if not isinstance(target, ast.Name) or not isinstance(
            node.value, (ast.List, ast.Tuple)
        ):
            continue
        for record in node.value.elts:
            if not isinstance(record, (ast.List, ast.Tuple)):
                continue
            for pos, item in enumerate(record.elts):
                if not isinstance(item, (ast.Name, ast.Attribute)):
                    continue
                leaf = item.attr if isinstance(item, ast.Attribute) else item.id
                keys = {
                    k
                    for k in anchors.get((path, item.end_lineno - 1), ())
                    if k.split(":")[-1] == f"{leaf}()"
                }
                if len(keys) == 1:
                    columns[target.id, pos].update(keys)
    return columns


def registry_sites(nodes, columns, assigned, used, caller):
    """Require a loop over a table, a field registration and a later invocation."""
    writes = Counter(
        n.id
        for n in nodes
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))
    )
    reads = {}
    for n in nodes:
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.value, ast.Call)
        ):
            if isinstance(n.value.func, ast.Attribute) and isinstance(
                n.targets[0], ast.Name
            ):
                if writes[n.targets[0].id] == 1:
                    reads[n.targets[0].id] = (attribute(n.value.func.value), n.lineno)
    for loop in nodes:
        if not isinstance(loop, ast.For):
            continue
        calls = [n for n in within(loop.body) if isinstance(n, ast.Call)]
        if isinstance(loop.target, (ast.Tuple, ast.List)) and isinstance(
            loop.iter, ast.Name
        ):
            for pos, var in enumerate(loop.target.elts):
                targets = columns.get((loop.iter.id, pos))
                if not targets or not isinstance(var, ast.Name):
                    continue
                for call in calls:
                    if isinstance(call.func, ast.Attribute) and any(
                        direct_name(a) == var.id for a in call.args
                    ):
                        field = attribute(call.func.value)
                        if field:
                            assigned[field].update(targets)
        elif isinstance(loop.target, ast.Name) and any(
            direct_name(c.func) == loop.target.id for c in calls
        ):
            field, line = reads.get(direct_name(loop.iter), (None, 0))
            if line >= loop.lineno:
                continue
            if isinstance(loop.iter, ast.Call) and isinstance(
                loop.iter.func, ast.Attribute
            ):
                field = attribute(loop.iter.func.value)
            if field:
                used[field].add(caller)


def template(node):
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
    ):
        value = node.left.value
        if (
            isinstance(node.op, ast.Mod)
            and value.endswith("%s")
            and value.count("%") == 1
        ):
            return value[:-2]
        if isinstance(node.op, ast.Add):
            return value
    if (
        isinstance(node, ast.JoinedStr)
        and len(node.values) == 2
        and isinstance(node.values[0], ast.Constant)
        and isinstance(node.values[1], ast.FormattedValue)
    ):
        return node.values[0].value
    return ""


def dynamic_prefixes(nodes):
    """Only accept a getattr result used as a callable in the enclosing function."""
    calls = [n for n in nodes if isinstance(n, ast.Call)]
    if not any(direct_name(c.func) == "getattr" for c in calls):
        return
    last_call = {
        direct_name(c.func): c.lineno for c in sorted(calls, key=lambda c: c.lineno)
    }
    last_write = {
        n.id: n.lineno
        for n in sorted(nodes, key=lambda n: getattr(n, "lineno", 0))
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))
    }
    values = [c.func for c in calls]
    values.extend(
        n.value
        for n in nodes
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and last_write[n.targets[0].id] == n.targets[0].lineno
        and last_call.get(n.targets[0].id, -1) > n.lineno
    )
    for value in values:
        if (
            isinstance(value, ast.Call)
            and direct_name(value.func) == "getattr"
            and len(value.args) >= 2
            and direct_name(value.args[0]) == "self"
        ):
            prefix = template(value.args[1])
            if len(prefix) >= 3 and prefix.endswith("_"):
                yield prefix


def static_channels(rows, anchors):
    """All three channels produce directed identity pairs, without runtime data."""
    families = defaultdict(dict)
    result = {k: set() for k in CHANNELS}
    children = defaultdict(set)
    for child, bases in Receivers(rows).bases.items():
        for base in bases:
            children[base].add(child)
    methods = defaultdict(dict)
    for key, decl in rows.defs.items():
        if "." in decl.name:
            cls, method = decl.name.split(".")
            methods[decl.path, cls][method] = key
    for path, raw in rows.files.items():
        body = ast.parse(raw, filename=path).body
        columns = registrations(path, body, anchors)
        for cls in body:
            if not isinstance(cls, ast.ClassDef):
                continue
            assigned = defaultdict(set)
            used = defaultdict(set)
            owner = (path, cls.name)
            for fn in cls.body:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                caller = methods[owner].get(fn.name)
                if not caller:
                    continue
                nodes = list(within(fn.body))
                stem, sep, _ = fn.name.lstrip("_").partition("_")
                if sep and stem:
                    stored = {
                        n.id
                        for n in nodes
                        if isinstance(n, ast.Name)
                        and isinstance(n.ctx, (ast.Store, ast.Del))
                    }
                    for i, arg in enumerate(fn.args.posonlyargs + fn.args.args):
                        if (
                            arg.arg in stored
                            or arg.arg in ("self", "cls")
                            or arg.annotation
                        ):
                            continue
                        ops = set(operations(nodes, arg.arg))
                        if ops:
                            families[owner, stem, i, arg.arg][caller] = ops
                if columns:
                    registry_sites(nodes, columns, assigned, used, caller)
                for prefix in dynamic_prefixes(nodes):
                    targets = {
                        key
                        for c in {owner, *children[owner]}
                        for name, key in methods[c].items()
                        if name.startswith(prefix) and key != caller
                    }
                    if len(targets) <= 32:
                        result["reflect"].update((caller, k) for k in targets)
            for field, sources in used.items():
                members = assigned[field]
                if len(members) <= 32:
                    result["registry"].update(
                        (a, b) for a in sources for b in members if a != b
                    )
    result["protocol"].update(family_edges(rows, families))
    return result


def extend(prior, channels):
    scores = prior.copy()
    for pairs in channels.values():
        for pair in pairs:
            scores[pair] = max(2.5, scores.get(pair, 0))
    return scores


def with_profile(rows, prior, profile, *, promote_all=False):
    """Reject the whole observation if any endpoint is stale or malformed."""
    if not isinstance(profile, dict) or profile.get("digest") != rows.receipt:
        return prior
    pairs = profile.get("pairs")
    if not isinstance(pairs, list) or any(
        not isinstance(p, (list, tuple))
        or len(p) != 2
        or p[0] == p[1]
        or any(not isinstance(k, str) or k not in rows.ids for k in p)
        for p in pairs
    ):
        return prior
    scores = prior.copy()
    for a, b in pairs:
        pair = a, b
        scores[pair] = 5 if promote_all or pair in prior else 2.75
    return scores
