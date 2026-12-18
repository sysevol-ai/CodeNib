# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Immutable, experiment-local projection over a CodeNib graph and its source."""
from __future__ import annotations

import ast
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from types import MappingProxyType

from codenib.graph.constructor_edges import constructor_edges
from codenib.graph.edge_kinds import CALL, reference_kinds
from codenib.graph.identity import strip_position_markers
from codenib.guard.impact import ImpactGraph
from codenib.types import (
    EDGE_TYPE_REFERENCE,
    NODE_TYPE_FUNCTION,
    NODE_TYPE_METHOD,
    QueriedNode,
)

from .fixtures import declarations, digest
from .receiver import ReceiverFacts, collect

FUNCTIONS = {NODE_TYPE_FUNCTION, NODE_TYPE_METHOD}
QN = r"[A-Za-z_]\w*\.[A-Za-z_]\w*"
SINGLE = re.compile(rf"Where is ({QN}) defined\?")
PAIR = re.compile(rf"Where are ({QN}) and ({QN}) defined\?")


@dataclass(frozen=True, slots=True)
class Site:
    caller: str
    leaf: str
    line: int
    receiver: str


@dataclass(frozen=True, slots=True)
class FileFacts:
    fingerprint: bytes
    declarations: tuple
    sites: tuple[Site, ...]
    properties: frozenset[str]
    bases: tuple
    imports: tuple
    receiver: ReceiverFacts


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + "." + node.attr
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "super"
    ):
        return "super()"
    return "?"


def file_facts(path, data):
    tree = ast.parse(data, filename=path)
    decls = tuple(declarations(path, data))
    by_line = {d.line: d.key for d in decls}
    sites = []
    properties = set()
    bases = []
    imports = []
    for top in tree.body:
        if isinstance(top, ast.ImportFrom) and top.module:
            for item in top.names:
                imports.append(
                    (item.asname or item.name, top.module, item.name, top.level)
                )
        is_class = isinstance(top, ast.ClassDef)
        if is_class:
            bases.append((top.name, tuple(dotted(b) for b in top.bases)))
        for fn in top.body if is_class else [top]:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            key = by_line[fn.lineno - 1]
            if any(
                dotted(dec).split(".")[-1] in {"property", "cached_property"}
                for dec in fn.decorator_list
            ):
                properties.add(key)
            todo = list(fn.body)
            while todo:
                node = todo.pop()
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef),
                ):
                    continue
                todo.extend(ast.iter_child_nodes(node))
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                if isinstance(target, ast.Attribute):
                    sites.append(
                        Site(
                            key,
                            target.attr,
                            target.end_lineno - 1,
                            dotted(target.value),
                        )
                    )
                elif isinstance(target, ast.Name):
                    sites.append(Site(key, target.id, target.lineno - 1, ""))
    return FileFacts(
        hashlib.sha256(data).digest(),
        decls,
        tuple(sites),
        frozenset(properties),
        tuple(bases),
        tuple(imports),
        collect(tree, by_line),
    )


def project_files(files, previous=None):
    """Reuse only content-identical local facts. Rejoin all dependencies afterwards."""
    rows = {}
    for path, raw in files.items():
        old = (previous or {}).get(path)
        rows[path] = (
            old
            if old and old.fingerprint == hashlib.sha256(raw).digest()
            else file_facts(path, raw)
        )
    return rows


def definition_keys(query, k):
    match = (
        SINGLE.fullmatch(query.strip())
        if k == 1
        else PAIR.fullmatch(query.strip()) if k == 2 else None
    )
    return match.groups() if match else ()


def source_text(data, decl):
    return b"\n".join(data.split(b"\n")[decl.first - 1 : decl.end + 1]).decode(
        "utf-8", errors="replace"
    )


class Rows:
    """Stable source identities. Both overload and path ambiguity force fallback."""

    def __init__(self, files, facts):
        self.receipt = digest(files)
        if facts.keys() != files.keys() or any(
            facts[p].fingerprint != hashlib.sha256(raw).digest()
            for p, raw in files.items()
        ):
            raise ValueError("file facts do not match snapshot")
        self.files = MappingProxyType(dict(files))
        self.facts = MappingProxyType(dict(facts))
        defs = [d for f in facts.values() for d in f.declarations]
        keys = Counter(d.key for d in defs)
        names = Counter(d.name for d in defs)
        self.defs = {d.key: d for d in defs if keys[d.key] == 1}
        self.exact = {d.name: d.key for d in defs if names[d.name] == 1}
        self.ids = {key: i for i, key in enumerate(sorted(self.defs))}
        self.keys = tuple(self.ids)
        self.leaves = defaultdict(list)
        for key in self.keys:
            self.leaves[self.defs[key].name.split(".")[-1]].append(key)

    def lookup(self, query, k, receipt):
        """Accept a trusted snapshot receipt only. Caller owns source validation."""
        if receipt != self.receipt:
            return None
        names = definition_keys(query, k)
        if (
            not names
            or len(set(names)) != len(names)
            or not all(n in self.exact for n in names)
        ):
            return None
        result = []
        for n in names:
            key = self.exact[n]
            d = self.defs[key]
            result.append(
                QueriedNode(
                    node_id=key,
                    node_name=n,
                    file=d.path,
                    start_line=d.first - 1,
                    end_line=d.end,
                    content=source_text(self.files[d.path], d),
                    type=NODE_TYPE_METHOD,
                    score=1.0,
                )
            )
        return result


def bind(graph, rows):
    """Require a unique source declaration and a graph definition overlapping it."""
    mapped = {}
    for vertex in graph.vs:
        info = vertex.attributes()
        if info["type"] not in FUNCTIONS or not info.get("has_definition"):
            continue
        ident = strip_position_markers(info.get("unified_name") or info["name"])
        d = rows.defs.get(ident)
        start = info.get("start_line")
        end = info.get("end_line")
        if (
            d
            and d.path == info["file"]
            and start is not None
            and end is not None
            and start <= d.line <= end
        ):
            mapped[vertex.index] = ident
    counts = Counter(mapped.values())
    return {i: k for i, k in mapped.items() if counts[k] == 1}


@dataclass
class NativeFacts:
    direct: dict
    impact: set
    constructors: set
    calls: set


def native_facts(code_graph, root, rows):
    """Use the actual Guardian impact projection as the expanded control."""
    graph = code_graph.graph
    bound = bind(graph, rows)
    view = ImpactGraph(graph, root)
    impact = {
        (bound[i], bound[j])
        for j, callers in view.callers.items()
        for i in callers
        if i in bound and j in bound and i != j
    }
    constructors = {
        (bound[e.caller], bound[e.constructor])
        for e in constructor_edges(graph, root)
        if e.caller in bound and e.constructor in bound and e.caller != e.constructor
    }
    kinds = reference_kinds(graph, root)
    direct = defaultdict(set)
    calls = set()
    for e, kind in zip(graph.es, kinds, strict=True):
        if (
            e["type"] != EDGE_TYPE_REFERENCE
            or e.source not in bound
            or e.target not in bound
            or e.source == e.target
        ):
            continue
        pair = (bound[e.source], bound[e.target])
        if e["anchor_file"] == rows.defs[pair[0]].path:
            direct[pair].add(e["anchor_line"])
            if kind == CALL:
                calls.add(pair)
    return NativeFacts(dict(direct), impact, constructors, calls)


def compose(native):
    """Rank existing code facts without supplying any runtime labels."""
    pairs = native.impact | native.constructors | native.calls
    return {
        p: (
            4
            if p in native.calls
            else 3 if p in native.constructors else 2 if p in native.direct else 1
        )
        for p in pairs
    }


def initial_scores(rows, native):
    """V1. Collapse repeated references, then prioritize evidence of an invocation."""
    scores = compose(native)
    properties = set().union(*(f.properties for f in rows.facts.values()))
    for pair, lines in native.direct.items():
        if pair in scores:
            if pair[1] in properties:
                scores[pair] = max(scores[pair], 3)
            scores[pair] += min(len(lines), 5) * 0.05
    for facts in rows.facts.values():
        for site in facts.sites:
            caller = rows.defs.get(site.caller)
            if not caller:
                continue
            candidates = rows.leaves.get(site.leaf, ())
            if not site.receiver:
                candidates = [
                    k
                    for k in candidates
                    if rows.defs[k].path == caller.path and "." not in rows.defs[k].name
                ]
            else:
                candidates = [k for k in candidates if "." in rows.defs[k].name]
            if len(candidates) > 3:
                continue
            for key in candidates:
                if site.caller == key:
                    continue
                pair = (site.caller, key)
                weight = 1 + 0.5 / len(candidates)
                if site.line in native.direct.get(pair, ()):
                    weight = 4.2
                scores[pair] = max(scores.get(pair, 0), weight)
    return scores


class Adjacency:
    """Store the same candidate pairs in both directions, ranked once."""

    def __init__(self, rows, scores):
        self.rows = rows
        self.postings = {}
        groups = defaultdict(list)
        for (a, b), score in scores.items():
            i, j = rows.ids[a], rows.ids[b]
            groups[i, "callees"].append((-score, j))
            groups[j, "callers"].append((-score, i))
        for slot, values in groups.items():
            self.postings[slot] = tuple(j for _, j in sorted(values))

    def query(self, symbol, direction, k, receipt):
        if receipt != self.rows.receipt or symbol not in self.rows.ids:
            return None
        ids = self.postings.get((self.rows.ids[symbol], direction), ())
        results = []
        for i in ids[:k]:
            key = self.rows.keys[i]
            d = self.rows.defs[key]
            results.append(
                QueriedNode(
                    node_id=key,
                    node_name=key,
                    file=d.path,
                    start_line=d.line,
                    end_line=d.end,
                    score=1.0,
                    type=NODE_TYPE_METHOD if "." in d.name else NODE_TYPE_FUNCTION,
                )
            )
        return results


def module_name(path):
    parts = path[:-3].split("/")
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


class Receivers:
    """Join sites and field assignments via local classes and explicit imports."""

    def __init__(self, rows):
        self.rows = rows
        self.classes = defaultdict(set)
        self.bindings = defaultdict(set)
        self.bases = defaultdict(set)
        self.aliases = defaultdict(set)
        for path, f in rows.facts.items():
            for name, _ in f.bases:
                self.classes[module_name(path), name].add((path, name))
            for alias, module, name, level in f.imports:
                if level:
                    parent = module_name(path).split(".")
                    if not path.endswith("/__init__.py"):
                        parent.pop()
                    if level > len(parent):
                        continue
                    module = ".".join(parent[: len(parent) + 1 - level] + [module])
                self.aliases[path, alias].add((module, name))
        for path, f in rows.facts.items():
            for cls, bases in f.bases:
                for b in bases:
                    base = self.resolve(path, b)
                    if base:
                        self.bases[path, cls].add(base)
            for owner, attr, name, instance in f.receiver.bindings:
                target = self.resolve(path, name)
                if target:
                    self.bindings[(path, owner), attr].add((target, instance))

    def resolve(self, path, name):
        aliases = self.aliases.get((path, name), set())
        local = (module_name(path), name)
        choices = aliases | ({local} if local in self.classes else set())
        if len(choices) != 1:
            return None
        targets = self.classes.get(next(iter(choices)), ())
        return next(iter(targets)) if len(targets) == 1 else None

    def dispatch(self, owner, leaf):
        """At the nearest defining depth, ties remain unresolved."""
        seen = set()
        todo = {owner}
        while todo:
            matches = {f"{p}:{cls}.{leaf}()" for p, cls in todo} & self.rows.defs.keys()
            if matches:
                return next(iter(matches)) if len(matches) == 1 else None
            seen.update(todo)
            todo = {b for c in todo for b in self.bases.get(c, ())} - seen
        return None

    def target(self, caller, attr, method):
        d = self.rows.defs.get(caller)
        if not d or "." not in d.name:
            return None
        owner = (d.path, d.name.split(".")[0])
        if attr:
            bound = self.bindings.get((owner, attr), ())
            if len(bound) != 1:
                return None
            owner, instance = next(iter(bound))
            if method is None:
                method = "__call__" if instance else "__init__"
            elif not instance:
                return None
        return self.dispatch(owner, method)

    def pairs(self):
        for f in self.rows.facts.values():
            for site in f.sites:
                key = None
                if site.receiver in ("self", "cls"):
                    key = self.target(site.caller, None, site.leaf)
                    if key is None:
                        key = self.target(site.caller, site.leaf, None)
                elif site.receiver.startswith(("self.", "cls.")):
                    key = self.target(
                        site.caller, site.receiver.split(".", 1)[1], site.leaf
                    )
                if key and key != site.caller:
                    yield (site.caller, key)
            for caller, attr, method in f.receiver.operations:
                if attr:
                    key = self.target(caller, attr, method)
                    if key and key != caller:
                        yield (caller, key)


def receiver_scores(rows, native, *, dispatch=True):
    """V2 replaces blind name expansion with constrained receiver evidence."""
    scores = compose(native)
    props = set().union(*(f.properties for f in rows.facts.values()))
    for pair in native.direct:
        if pair in scores and pair[1] in props:
            scores[pair] = max(scores[pair], 3)
    if not dispatch:
        return scores
    for pair in Receivers(rows).pairs():
        scores[pair] = max(3, scores.get(pair, 0))
    return scores


def routed_lookup(rows, query, k, receipt, search):
    """Pass the original query and budget through on any unproven lookup."""
    answer = rows.lookup(query, k, receipt)
    return answer if answer is not None else search(query, top_k=k)
