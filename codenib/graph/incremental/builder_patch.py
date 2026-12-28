# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Patch a Python graph by rebuilding its changed files with the graph's builder.

The language-server patcher is exact only where it does not ask the language
server: on edited lines the server and the builder disagree on what a line
defines or refers to. This patch asks the builder instead. pyrefly reports a
file the same whether it is checked alone or with the whole project, so the
changed files are checked alone, their references are resolved through the
symbol table the whole-project build left behind, and their part of the graph
is replaced.

A change can also alter what an unchanged file refers to: a new
``Request.hooks`` takes over the references that went to the ``hooks`` it now
shadows. The files that refer into the changed files are therefore rebuilt as
well: always when they are few, and when the changed files gain or lose a
definition otherwise.

A file also reads what it looked up and did not find. ``from shop.parse import
read`` names ``shop.parse`` even while that module cannot be parsed, and the
reference appears once it can. The symbol table records every import with its
line, found or not. A file whose import of a name from a changed module left no
reference on that line is rebuilt with the change; an import of a whole module
leaves no reference either way and does not count. The files whose imports name
a definition that came or went are rebuilt too, and so are the files that
import such a file's own imports of it.
A linked file (``systemd.py`` linking to ``systemd_service.py``) is checked
under each of its paths, so its links are rebuilt with it, and a link that
comes, goes or points elsewhere rebuilds its file. What stays unseen is a type
that changes in a file many others refer to without any definition coming or
going.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from ...log_utils import get_logger
from ...types import (
    EDGE_TYPE_CONTAIN,
    NODE_TYPE_DIRECTORY,
    NODE_TYPE_FILE,
    node_has_definition,
)
from ..code_graph import CodeGraph

logger = get_logger(__name__)


# Past this many referring files a rebuild of the project is the better tool.
MAX_DEPENDENT_FILES = 200
# Up to this many, the referring files are rebuilt whatever changed. A value
# can change type without any definition coming or going, and an attribute
# read through it in another file then resolves differently; a few files cost
# little to rebuild.
ALWAYS_REBUILT_DEPENDENTS = 20
# What a full build asks pyrefly to check.
_PYTHON_SOURCE_SUFFIXES = (".py", ".pyi")
# Each run past the first answers the lookups of files that the run before it
# changed. A chain longer than this is left to a full build.
MAX_RUNS = 4


class BuilderPatchUnavailable(RuntimeError):
    """The changed files could not be rebuilt; the caller rebuilds the graph."""


def _definitions(graph: CodeGraph, files: set[str]) -> set[str]:
    """Unified names defined in ``files``; position markers do not count."""

    core = graph.graph
    if "unified_name" not in core.vs.attributes():
        return set()
    return {
        vertex["unified_name"]
        for vertex in core.vs
        if vertex["file"] in files
        and vertex["unified_name"]
        and node_has_definition(vertex.attributes())
    }


def _dependents(graph: CodeGraph, files: set[str]) -> set[str]:
    """Files outside ``files`` with a reference into them."""

    core = graph.graph
    found: set[str] = set()
    anchors = core.es["anchor_file"] if "anchor_file" in core.es.attributes() else None
    if anchors is None:
        return found
    targets = core.vs["file"]
    for index, ((_, target), kind) in enumerate(
        zip(core.get_edgelist(), core.es["type"], strict=True)
    ):
        anchor = anchors[index]
        if (
            kind == "reference"
            and targets[target] in files
            and isinstance(anchor, str)
            and anchor not in files
        ):
            found.add(anchor)
    return found


def _emptied_directories(core, removed: Iterable[str]) -> list[int]:
    """Directories that hold nothing once the ``removed`` files are gone.

    A build makes a directory only for the files it indexes, so a directory
    a move or a deletion left empty is not in a fresh graph. Only the removed
    files' own ancestors are looked at, deepest first, so a parent emptied
    by its emptied child goes too.
    """

    names = {name: index for index, name in enumerate(core.vs["name"])}
    ancestors = {
        str(parent)
        for path in removed
        for parent in PurePosixPath(path).parents
        if str(parent) != "."
    }
    empty: set[int] = set()
    for directory in sorted(ancestors, key=lambda path: -path.count("/")):
        index = names.get(directory)
        if index is None or core.vs[index]["type"] != NODE_TYPE_DIRECTORY:
            continue
        if not any(
            core.es[edge]["type"] == EDGE_TYPE_CONTAIN
            and core.es[edge].target not in empty
            for edge in core.incident(index, mode="out")
        ):
            empty.add(index)
    return sorted(empty)


def _merged_occurrences(old, new, files: set[str], *, was: str, now: str):
    """The occurrence index after ``files`` were rebuilt.

    Occurrences in ``files`` are replaced by the rebuilt ones. An occurrence
    elsewhere that names a same-named definition whose position, and so
    symbol, changed is pointed at whatever bears that name now, as the graph
    edge is.

    ``was`` and ``now`` are the symbol prefixes of the previous build and of
    this one, as their symbol tables record them. The changed files cannot
    say what the previous one was: a file that is new had no symbols then.
    """

    from ...scip_interface.lsp_occurrence_index import (
        SCIPOccurrence,
        SCIPOccurrenceIndex,
    )
    from ..identity import strip_position_markers

    rebuilt = (
        [] if new is None else [o for o in new.occurrences if o.file_path in files]
    )
    before = {
        o.symbol for o in old.occurrences if o.file_path in files and o.is_definition
    }
    after = {o.symbol for o in rebuilt if o.is_definition}
    bearers: dict[str, list[str]] = {}
    for symbol in sorted(after):
        bearers.setdefault(strip_position_markers(symbol), []).append(symbol)

    # A symbol starts with the project's name and version, and the version is
    # the commit: occurrences kept from the previous build take the new one.
    def renamed(symbol: str) -> str:
        if was != now and symbol.startswith(was):
            return now + symbol[len(was) :]
        return symbol

    vanished = {renamed(symbol) for symbol in before} - after
    kept = []
    # A site that referred to several same-named definitions refers to each of
    # them once: pointing every vanished one at all bearers, beside any bearer
    # that did not move, must not repeat a reference. Only those bearers are
    # checked; a site can rightly repeat a reference to anything else, such
    # as a file's local symbol.
    redirected = {
        target
        for symbol in vanished
        for target in bearers.get(strip_position_markers(symbol), ())
    }
    pointed: set = set()

    def keep(occurrence) -> None:
        if occurrence.symbol in redirected:
            if occurrence in pointed:
                return
            pointed.add(occurrence)
        kept.append(occurrence)

    def pointing_at(occurrence, symbol: str):
        # ``dataclasses.replace`` spelled out: it runs once per occurrence of
        # the project, because the version in every symbol is the commit.
        return SCIPOccurrence(
            occurrence.file_path,
            occurrence.start_line,
            occurrence.start_character,
            occurrence.end_line,
            occurrence.end_character,
            symbol,
            occurrence.symbol_roles,
        )

    # What each old symbol becomes; most symbols occur many times.
    becomes: dict[str, tuple[str, ...]] = {}
    for occurrence in old.occurrences:
        if occurrence.file_path in files:
            continue
        was_symbol = occurrence.symbol
        targets = becomes.get(was_symbol)
        if targets is None:
            symbol = renamed(was_symbol)
            found = (
                bearers.get(strip_position_markers(symbol))
                if symbol in vanished
                else None
            )
            targets = becomes[was_symbol] = tuple(found) if found else (symbol,)
        for target in targets:
            keep(
                occurrence if target == was_symbol else pointing_at(occurrence, target)
            )
    return SCIPOccurrenceIndex(
        [*kept, *rebuilt], position_encoding=old.position_encoding
    )


def _read_table(path: Path) -> dict:
    """The symbol table at ``path``, or the patch is unavailable."""

    from ...scip_interface.pyrefly_glean import read_symbol_table

    try:
        return read_symbol_table(path)
    except (OSError, EOFError, ValueError) as exc:
        raise BuilderPatchUnavailable(
            f"the graph's symbol table cannot be patched ({exc}); rebuild it once"
        ) from exc


def _bindings(table: dict, files: set[str]) -> dict[str, set]:
    """What each of ``files`` binds: its definitions and its imports."""

    found: dict[str, set] = {file: set() for file in files}
    for row in table["definitions"]:
        if row[2] in found:
            found[row[2]].add(row[1])
    for file, name, target, _ in table["imports"]:
        if file in found:
            found[file].add((name, target))
    return found


def _module_name(path: str) -> str:
    """``shop.parse`` for ``shop/parse.py``, ``shop`` for ``shop/__init__.py``."""

    for suffix in _PYTHON_SOURCE_SUFFIXES:
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    parts = path.split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _graph_names(graph: CodeGraph, files: set[str]) -> dict[str, set[str]]:
    """The qualified names ``graph`` defines in each of ``files``.

    A definition's readable name starts with the path of its module, which for
    a linked file is the link's: ``ansible/modules/systemd.py:main()``.
    """

    found: dict[str, set[str]] = {file: set() for file in files}
    core = graph.graph
    if not core.vcount() or "unified_name" not in core.vs.attributes():
        return found
    for vertex in core.vs:
        attributes = vertex.attributes()
        file = attributes.get("file")
        name = attributes.get("unified_name")
        if file in found and name and node_has_definition(attributes):
            path, _, local = name.partition(":")
            module = _module_name(path)
            found[file].add(module)
            if local:
                found[file].add(f"{module}.{local.removesuffix('()')}")
    return found


def _names_that_changed(
    before: dict, after: dict, files: set[str], old: CodeGraph, new: CodeGraph
) -> set[str]:
    """Names that ``files`` bound before or bind now, but not both ways alike.

    The symbol table and the graph are both asked: a module that cannot be
    parsed may keep a name in the table and lose its definition in the graph.
    A function's own names (``<locals>``) are left out: no other file can
    import them.
    """

    names = set()
    for was, now in (
        (_bindings(before, files), _bindings(after, files)),
        (_graph_names(old, files), _graph_names(new, files)),
    ):
        for file in files:
            names.update(
                entry if isinstance(entry, str) else entry[0]
                for entry in was[file] ^ now[file]
            )
    return {name for name in names if "<locals>" not in name}


def _modules(table: dict, graph: CodeGraph, files: set[str]) -> set[str]:
    """The modules of ``files``: one per path, so two for a linked file."""

    modules = {
        row[1] for row in table["definitions"] if row[0] == "module" and row[2] in files
    }
    core = graph.graph
    if core.vcount() and "unified_name" in core.vs.attributes():
        for file, name in zip(core.vs["file"], core.vs["unified_name"], strict=True):
            if file in files and name:
                modules.add(_module_name(name.partition(":")[0]))
    return modules


def _failed_lookups(graph: CodeGraph, table: dict, modules: set[str]) -> set[str]:
    """Files with an import of a name from one of ``modules`` that found nothing.

    An import that finds its name leaves a reference on its own line; one that
    finds nothing leaves none, and any change to the module may answer it. An
    import of a module itself (``import shop.parse``) leaves no reference
    either way: a module that exists answers it, and one that comes or goes
    changes the names of the table.
    """

    known = {row[1] for row in table["definitions"] if row[0] == "module"}
    asked = {
        (file, line)
        for file, _, target, line in table["imports"]
        if line >= 0
        and target not in known
        and any(prefix in modules for prefix in _prefixes(target))
    }
    if not asked:
        return set()
    core = graph.graph
    attributes = core.es.attributes()
    answered = set()
    if "anchor_file" in attributes and "anchor_line" in attributes:
        files = {file for file, _ in asked}
        for kind, file, line in zip(
            core.es["type"], core.es["anchor_file"], core.es["anchor_line"], strict=True
        ):
            if kind == "reference" and file in files:
                answered.add((file, line))
    return {file for file, line in asked if (file, line) not in answered}


def _prefixes(name: str) -> list[str]:
    """``a`` and ``a.b`` for ``a.b.c``."""

    parts = name.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts))]


def _readers(table: dict, names: set[str], root: Path) -> set[str]:
    """Files whose imports name one of ``names``, also through other imports.

    An import reads a name if it names it (``from shop.parse import read``)
    or a name above it (``from shop.parse.Reader import read``). An import of
    what holds the name (``import shop`` for ``shop.parse.read``) reads it only
    where the file says every part of the path below it, ``parse`` and
    ``read``: there is no other way to look the name up there. The name an
    import binds is read in turn by the files that import it, and they must
    say what that name still lacks.
    """

    from ...scip_interface.pyrefly_glean import _ALIAS_DEPTH

    # Each affected name with the words that a file importing exactly this
    # name must still say to reach what changed: none for the names that
    # changed, and the rest of the path for a name bound to what holds one.
    affected: dict[str, frozenset[str]] = {name: frozenset() for name in names}
    readers: set[str] = set()
    texts: dict[str, set[bytes]] = {}

    def says(file: str, words: frozenset[str]) -> bool:
        if file not in texts:
            try:
                text = (root / file).read_bytes()
            except OSError:
                text = b""
            texts[file] = set(re.findall(rb"[A-Za-z_][A-Za-z0-9_]*", text))
        return all(word.encode() in texts[file] for word in words)

    rows = table["imports"]
    fresh = dict(affected)
    for _ in range(_ALIAS_DEPTH):
        if not fresh:
            break
        # What a holder must be followed by: for ``shop`` and the affected
        # ``shop.parse.read``, the words parse and read.
        held: dict[str, set[frozenset[str]]] = {}
        for name, still in affected.items():
            parts = name.split(".")
            for end in range(1, len(parts)):
                held.setdefault(".".join(parts[:end]), set()).add(
                    still | frozenset(parts[end:])
                )
        bound: dict[str, frozenset[str]] = {}
        for file, name, target, _ in rows:
            if name in affected or name in bound:
                continue
            found = None
            if target in affected:
                found = affected[target]
            else:
                for prefix in _prefixes(target):
                    if prefix in affected:
                        found = affected[prefix]
                        break
            if found is not None:
                # The import names what changed, or a name under it.
                if says(file, found):
                    bound[name] = found
                    readers.add(file)
                continue
            for words in held.get(target, ()):
                if says(file, words):
                    bound[name] = words
                    readers.add(file)
                    break
        fresh = bound
        affected.update(bound)
    return readers


def _changed_links(before: dict, after: dict, changed: Iterable[str]) -> set[str]:
    """The files whose links came, went, point elsewhere or were edited."""

    changed = set(changed)
    files = set()
    for link in set(before) | set(after):
        if link in changed or before.get(link) != after.get(link):
            files.update(
                target for target in (before.get(link), after.get(link)) if target
            )
    return files


def _covered(graph: CodeGraph, paths: Iterable[str]) -> list[str]:
    """The paths the graph's build covered: those with a file vertex."""

    known = set(graph.graph.vs["name"]) if graph.graph.vcount() else set()
    return [path for path in paths if path in known]


def _rebuilt_part(
    graph: CodeGraph,
    root: Path,
    output_dir: Path,
    present: list[str],
    gone: list[str],
    *,
    symbol_table: Path,
    exclude_patterns: Optional[list],
    links: Optional[dict[str, str]] = None,
    project_name: Optional[str] = None,
) -> CodeGraph:
    """What the graph's builder makes of ``present`` alone; changes nothing.

    ``links`` are the checkout's links to Python files; those to one of
    ``present`` are checked with it, as a full build checks them.
    """

    from ...scip_interface.scip_indexer_python import SCIPPythonIndexer

    files = set(present)
    linked = [link for link, target in (links or {}).items() if target in files]
    output_dir.mkdir()
    part = SCIPPythonIndexer(
        project_root=root,
        output_dir=output_dir,
        exclude_patterns=exclude_patterns,
    ).run_pipeline(
        output_file=str(output_dir / "graph.pkl"),
        project_name=project_name,
        skip_level=None,
        report_profile=False,
        only_files=[*present, *linked],
        symbol_table=str(symbol_table),
        replaced_files=[*present, *gone],
    )
    if part is None:
        raise BuilderPatchUnavailable(
            "the graph builder could not check the changed files alone"
        )
    positions = getattr(graph, "lsp_occurrence_index", None)
    rebuilt = getattr(part, "lsp_occurrence_index", None)
    if positions is not None and rebuilt is None:
        raise BuilderPatchUnavailable(
            "the rebuilt files came without the positions the graph serves"
        )
    # A graph of several languages counts columns as its first language does,
    # and left Python's positions out if Python counts otherwise.
    if positions is not None and (
        rebuilt.position_encoding != positions.position_encoding
    ):
        raise BuilderPatchUnavailable(
            "the graph's positions count columns in another unit"
        )
    return part


def rebuild_changed_files(
    graph: CodeGraph,
    project_root: str | Path,
    changed_files: dict,
    *,
    symbol_table: str | Path,
    exclude_patterns: Optional[list] = None,
    follow_dependents: bool = True,
    project_name: Optional[str] = None,
) -> dict:
    """Replace the changed Python files' part of ``graph`` in place.

    ``changed_files`` is what ``change_mgr.detect_changed_files`` returns, and
    the checkout at ``project_root`` holds the target commit. ``symbol_table``
    is the file the graph's build wrote beside it; it is updated so the next
    patch can follow this one. ``project_name`` is what that build called the
    project, by default the checkout's folder name. Returns counts.

    Raises :class:`BuilderPatchUnavailable`, leaving the graph and the symbol
    table untouched, when the builder cannot check the files alone.
    """

    from ...scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME
    from ...scip_interface.pyrefly_provider import python_file_links

    root = Path(project_root)
    symbol_table = Path(symbol_table)
    if not symbol_table.is_file():
        raise BuilderPatchUnavailable(
            "the graph was built without a symbol table; rebuild it once"
        )
    before = _read_table(symbol_table)
    links = python_file_links(root)
    renamed = changed_files.get("renamed", [])
    paths = [
        *changed_files.get("modified", []),
        *changed_files.get("added", []),
        *changed_files.get("deleted", []),
        *(path for pair in renamed for path in pair),
    ]
    # A link is no file of the graph: pyrefly reports what it checks through
    # one under the linked file's path, so the linked file is rebuilt.
    linked = _changed_links(before["links"], links, paths)
    is_link = set(before["links"]) | set(links)
    gone = _covered(
        graph,
        [
            *changed_files.get("deleted", []),
            *(old for old, _ in renamed),
            *(path for path in sorted(linked) if not (root / path).is_file()),
        ],
    )
    # A new file is rebuilt if the builder's own scope takes it: pyrefly
    # applies the project's excludes and reports nothing for a file they drop.
    # It must be Python source, though: pyrefly checks whatever file it is
    # named, and a full build names only these.
    new = [
        path
        for path in [*changed_files.get("added", []), *(new for _, new in renamed)]
        if path.endswith(_PYTHON_SOURCE_SUFFIXES) and path not in is_link
    ]
    present = [
        *_covered(graph, changed_files.get("modified", [])),
        *new,
        *sorted(linked),
    ]
    present = [
        path
        for path in dict.fromkeys(present)
        if path not in is_link and (root / path).is_file()
    ]
    stats = {
        "files_rebuilt": 0,
        "files_deleted": len(gone),
        "vertices_deleted": 0,
        "edges_replaced": 0,
    }
    if not present and not gone:
        return stats
    if not present:
        # Nothing is checked, so nothing says which prefix this commit's
        # symbols take, and the symbol table would keep the removed files.
        raise BuilderPatchUnavailable(
            "the change only removes files; the builder has nothing to check"
        )
    was = before["prefix"]

    changed = set(present) | set(gone)
    dependents = _dependents(graph, changed) if follow_dependents else set()
    referring = [
        path for path in _covered(graph, sorted(dependents)) if (root / path).is_file()
    ]
    few = len(dependents) <= ALWAYS_REBUILT_DEPENDENTS
    stats["files_rebuilt"] = len(present)
    with tempfile.TemporaryDirectory(prefix="codenib-builder-patch-") as scratch:
        runs = 0

        def rebuild(paths: list[str]) -> tuple[CodeGraph, Path, dict]:
            nonlocal runs
            runs += 1
            output = Path(scratch) / f"run-{runs}"
            part = _rebuilt_part(
                graph,
                root,
                output,
                paths,
                gone,
                symbol_table=symbol_table,
                exclude_patterns=exclude_patterns,
                links=links,
                project_name=project_name,
            )
            table = output / SYMBOL_TABLE_NAME
            return part, table, _read_table(table)

        # A few referring files are rebuilt whatever changed, and so are the
        # files whose imports of the changed modules found nothing, so one run
        # of the builder takes them along. Whether many referring files must
        # be, and which files import what the change defines anew, is known
        # only once the changed files are rebuilt.
        taken = referring if few else []
        failed = [
            path
            for path in _covered(
                graph,
                sorted(
                    _failed_lookups(graph, before, _modules(before, graph, changed))
                ),
            )
            if path not in changed
            and path not in set(taken)
            and (root / path).is_file()
        ]
        readers_rebuilt = 0
        if len(taken) + len(failed) > MAX_DEPENDENT_FILES:
            stats["dependents_skipped"] = len(taken) + len(failed)
            logger.warning(
                "%d files read the changed files; they were not rebuilt",
                stats["dependents_skipped"],
            )
        else:
            taken = [*taken, *failed]
            readers_rebuilt = len(failed)
        part, updated, after = rebuild([*present, *taken])
        grown = []
        if not few and _definitions(part, changed) != _definitions(graph, changed):
            if len(dependents) > MAX_DEPENDENT_FILES:
                # Reported, not hidden: the caller decides whether to rebuild.
                stats["dependents_skipped"] = len(dependents)
                logger.warning(
                    "%d files refer into the changed files; they were not rebuilt",
                    len(dependents),
                )
            else:
                grown = [path for path in referring if path not in set(taken)]
        # The files whose own bindings this run changed; their readers next.
        asked = set(changed)
        while "dependents_skipped" not in stats:
            done = set(present) | set(taken) | set(grown)
            readers = [
                path
                for path in _covered(
                    graph,
                    sorted(
                        _readers(
                            after,
                            _names_that_changed(before, after, asked, graph, part),
                            root,
                        )
                    ),
                )
                if path not in done and (root / path).is_file()
            ]
            if not grown and not readers:
                break
            if len(taken) + len(grown) + len(readers) > MAX_DEPENDENT_FILES:
                stats["dependents_skipped"] = len(taken) + len(grown) + len(readers)
                logger.warning(
                    "%d files read the changed files; they were not rebuilt",
                    stats["dependents_skipped"],
                )
                break
            if runs >= MAX_RUNS:
                raise BuilderPatchUnavailable(
                    "imports kept naming what the last run changed; rebuild it once"
                )
            taken = [*taken, *grown, *readers]
            readers_rebuilt += len(readers)
            asked = set(grown) | set(readers)
            grown = []
            part, updated, after = rebuild([*present, *taken])
        if taken:
            stats["dependents_rebuilt"] = len(taken)
        if readers_rebuilt:
            stats["readers_rebuilt"] = readers_rebuilt
        present = [*present, *taken]
        now = after["prefix"]
        shutil.copyfile(updated, symbol_table.with_name(symbol_table.name + ".new"))

    # Everything below mutates the graph; nothing above did.
    files = set(present) | set(gone)
    core = graph.graph
    stale_edges = (
        [index for index, f in enumerate(core.es["anchor_file"]) if f in files]
        if "anchor_file" in core.es.attributes()
        else []
    )
    # What a rebuilt file contains is rebuilt too: the copies of a linked
    # file's definitions share their ranges, and the builder nests them in
    # the order of the file's paths, which a new link changes.
    owners = (
        [
            name if kind == NODE_TYPE_FILE else file
            for name, kind, file in zip(
                core.vs["name"], core.vs["type"], core.vs["file"], strict=True
            )
        ]
        if core.vcount()
        else []
    )
    stale_edges = sorted(
        set(stale_edges)
        | {
            index
            for index, ((source, target), kind) in enumerate(
                zip(core.get_edgelist(), core.es["type"], strict=True)
            )
            if kind == EDGE_TYPE_CONTAIN
            and owners[source] in files
            and owners[target] in files
        }
    )
    stats["edges_replaced"] = len(stale_edges)
    core.delete_edges(stale_edges)

    rebuilt = set(part.graph.vs["name"])
    removed_files = set(gone)
    stale_vertices = {
        vertex.index
        for vertex in core.vs
        if vertex["name"] in removed_files
        or (
            vertex["file"] in files
            and node_has_definition(vertex.attributes())
            and vertex["name"] not in rebuilt
        )
    }
    stats["vertices_deleted"] = len(stale_vertices)
    # Same-named definitions carry their position in their name, so an
    # overload that only moved gets a new name. Files that were not rebuilt
    # still refer to it under the old one; those references follow the
    # unified name to whatever now bears it. The builder refers to every
    # same-named definition from each such site, so each site is given all
    # of them.
    unified = core.vs["unified_name"] if "unified_name" in core.vs.attributes() else []
    followers = set()
    for index in stale_vertices if unified else ():
        if not unified[index]:
            continue
        for edge_id in core.incident(index, mode="in"):
            edge = core.es[edge_id]
            attributes = edge.attributes()
            source = core.vs[edge.source]
            if (
                attributes.get("type") != "reference"
                or attributes.get("anchor_file") in files
                or source["file"] in files
                or source["name"] in files
            ):
                continue
            followers.add(
                (
                    source["name"],
                    attributes.get("anchor_file"),
                    attributes.get("anchor_line"),
                    unified[index],
                )
            )
    core.delete_vertices(sorted(stale_vertices))
    emptied = _emptied_directories(core, removed_files)
    stats["directories_deleted"] = len(emptied)
    core.delete_vertices(emptied)
    # Deleting renumbers vertices.
    graph.name_to_vertex = {name: index for index, name in enumerate(core.vs["name"])}
    graph._invalidate_edge_index()
    positions = getattr(graph, "lsp_occurrence_index", None)
    if positions is not None:
        graph.lsp_occurrence_index = _merged_occurrences(
            positions,
            getattr(part, "lsp_occurrence_index", None),
            files,
            was=was,
            now=now,
        )
    graph.merge_from(part)
    if followers:
        bearers: dict[str, list[str]] = {}
        for vertex in graph.graph.vs:
            attributes = vertex.attributes()
            if attributes.get("file") in files and node_has_definition(attributes):
                bearers.setdefault(attributes.get("unified_name"), []).append(
                    attributes["name"]
                )
        with graph.batch_edges():
            for source, anchor_file, anchor_line, name in sorted(followers, key=repr):
                for target in bearers.get(name, ()):
                    graph._add_edge(
                        source,
                        target,
                        "reference",
                        anchor_file=anchor_file,
                        anchor_line=anchor_line,
                    )
        stats["references_followed"] = len(followers)
        graph.build_range_indexes()
    pending = symbol_table.with_name(symbol_table.name + ".new")
    if pending.is_file():
        pending.replace(symbol_table)
    return stats
