"""A repository's architecture, drawn once by an agent and checked by CodeNib.

An agent reads the repository with read-only tools (README, entry points, the
folders our outline found) and answers with a small structured map: the
components, what each does, where each lives, how they hand work to each
other, and the main flows. One run per repository, a few minutes.

CodeNib keeps only what it can stand behind. A component must name paths that
exist; its key functions must be definitions the index knows. Every link is
compared with the calls the index recorded between the components' files:
``verified`` when the code calls across that line, ``inferred`` when only the
agent says so (a callback, configuration, a protocol the graph cannot see).
Calls the index recorded that the agent left out are added as ``recorded``.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence

ARCH_VERSION = "1"
MAX_COMPONENTS = 12
_RECORDED_EXTRA = 4

ROLES = ("entry", "interface", "core", "support", "storage", "external")

SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["summary", "components", "links", "flows"],
    "properties": {
        "summary": {"type": "string"},
        "components": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "name", "role", "layer", "paths", "does"],
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "role": {"type": "string", "enum": list(ROLES)},
                    "layer": {"type": "integer", "minimum": 0, "maximum": 4},
                    "paths": {"type": "array", "items": {"type": "string"}},
                    "does": {"type": "string"},
                    "key_symbols": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["from", "to", "label"],
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "label": {"type": "string"},
                },
            },
        },
        "flows": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "steps"],
                "properties": {
                    "name": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}

_BRIEF = """\
{lead}

{found}:
{folders}
{calls}
Answer with the JSON object only:
- summary: two or three sentences: what the repository is for and how it is \
shaped.
- components: {low} to {high} parts, each {{id (short slug), name (2 to 4 \
words), role (entry: where users or callers come in; interface: the public \
API or CLI surface; core: the main work; support: helpers and utilities; \
storage: files, caches, databases; external: a third-party system or \
library), layer (0 for where requests enter, rising inward toward storage \
and external), paths (folders or files from the repository root that hold \
it), does (one sentence: what it does and what it hands on), key_symbols (up \
to four real function or class names, as Class.method or function)}}. Skip \
tests, docs, examples and build scripts unless they are the product.
- links: how work moves between components: {{from, to, label (a verb \
phrase of at most six words, like "sends prepared requests to")}}. Include a \
link only when the code shows it.
- flows: one or two main paths through the system: {{name, steps (component \
ids in the order work passes)}}.
"""


_LEAD = """\
Draw the architecture of the repository in the current directory ({repo}) \
for a developer who is new to it. Read the code with your tools first: the \
README, the entry points, and the folders below. Be quick: open what you need \
to name each part and how parts hand work to each other (about 15 to 25 \
reads), not every file."""

#: One page's architecture: the parts inside its folder, not the repository's.
_SCOPED_LEAD = """\
Draw the architecture of `{path}` ({title}) in the repository in the current \
directory ({repo}) for a developer who is new to it: the parts inside \
`{path}` and how they work together. Read that code with your tools first \
(about 10 to 20 reads). Each part is one job: a subfolder, a file, or a main \
class, named for what it does, not for its file. Every path you give must be \
inside `{path}`; code elsewhere in the repository that this folder relies on \
may appear as one part with role external and no paths."""


def brief(
    repo: str,
    folders: Sequence[Dict[str, Any]],
    calls: Sequence[Dict[str, Any]] = (),
    *,
    scope: Optional[Dict[str, Any]] = None,
) -> str:
    """The agent's task: the outline's folders, and calls the index saw.

    With ``scope`` (``{path, title}``), the drawing is of one page's folder:
    ``folders`` are then its subfolders and files.
    """

    rows = []
    for folder in folders[:30]:
        if folder.get("lines") is not None:  # a file of a scoped drawing
            line = f"- {folder['path']} ({folder['lines']} lines)"
        else:
            line = f"- {folder['path']}/ ({folder.get('files', 0)} files)"
        summary = str(folder.get("summary") or "").strip()
        if summary and not re.match(r"^What (the code in )?\S+ does\.$", summary):
            line += f": {summary}"
        rows.append(line)
    recorded = ""
    if calls:
        recorded = (
            "\nCalls the code index recorded between those folders "
            "(caller -> callee, number of distinct calls):\n"
            + "\n".join(
                f"- {c['source']}/ -> {c['target']}/: {c['calls']}" for c in calls[:15]
            )
            + "\n"
        )
    many = len(folders)
    repo = repo or "this repository"
    if scope:
        lead = _SCOPED_LEAD.format(
            repo=repo, path=scope["path"], title=scope.get("title") or scope["path"]
        )
        found = "Subfolders and files CodeNib found there (largest first)"
        low, high = (2 if many < 3 else 3), min(8, max(3, many + 1))
    else:
        lead = _LEAD.format(repo=repo)
        found = "Folders CodeNib found (largest first)"
        low, high = (4 if many < 6 else 5), min(MAX_COMPONENTS, max(6, many + 2))
    return _BRIEF.format(
        lead=lead,
        found=found,
        folders="\n".join(rows) or "- (no folders found; read the tree yourself)",
        calls=recorded,
        low=low,
        high=high,
    )


def check(
    spec: Dict[str, Any],
    *,
    is_file: Callable[[str], bool],
    files_under: Callable[[str], List[str]],
    find_symbol: Callable[[str, List[str]], Optional[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Keep what the repository confirms; say what was dropped.

    ``is_file(path)`` and ``files_under(folder)`` read the repository;
    ``find_symbol(name, files)`` finds a definition (``{name, file, line}``),
    preferring one in *files*.
    """

    dropped: List[str] = []
    components: List[Dict[str, Any]] = []
    seen_ids: set = set()
    for raw in (spec.get("components") or [])[:MAX_COMPONENTS]:
        cid = _slug(str(raw.get("id") or raw.get("name") or ""))
        name = " ".join(str(raw.get("name") or cid).split())
        if not cid or cid in seen_ids:
            continue
        role = raw.get("role") if raw.get("role") in ROLES else "core"
        paths, files = [], []
        for path in raw.get("paths") or []:
            path = str(path).strip().strip("/").removeprefix("./")
            under = [path] if is_file(path) else files_under(path) if path else []
            if under:
                paths.append(path)
                files.extend(f for f in under if f not in files)
            else:
                dropped.append(f"{name}: no path {path!r}")
        if not paths and role != "external":
            dropped.append(f"{name}: nothing in the repository")
            continue
        symbols = []
        for symbol in (raw.get("key_symbols") or [])[:4]:
            found = find_symbol(str(symbol), files)
            if found:
                symbols.append(found)
            else:
                dropped.append(f"{name}: no definition {symbol!r}")
        seen_ids.add(cid)
        try:
            layer = max(0, min(4, int(raw.get("layer") or 0)))
        except (TypeError, ValueError):
            layer = 0
        components.append(
            {
                "id": cid,
                "name": name,
                "role": role,
                "layer": layer,
                "paths": paths,
                "files": files,
                "does": " ".join(str(raw.get("does") or "").split()),
                "symbols": symbols,
            }
        )
    ids = {c["id"] for c in components}
    links, pairs = [], set()
    for raw in spec.get("links") or []:
        source, target = _slug(str(raw.get("from"))), _slug(str(raw.get("to")))
        if source not in ids or target not in ids or source == target:
            dropped.append(f"link {raw.get('from')} -> {raw.get('to')}")
            continue
        if (source, target) in pairs:
            continue
        pairs.add((source, target))
        label = " ".join(str(raw.get("label") or "").split()[:8])
        links.append({"source": source, "target": target, "label": label})
    flows = []
    for raw in (spec.get("flows") or [])[:2]:
        steps = [s for s in (_slug(str(x)) for x in raw.get("steps") or []) if s in ids]
        if len(steps) >= 2:
            flows.append({"name": str(raw.get("name") or "Main flow"), "steps": steps})
    return {
        "version": ARCH_VERSION,
        "summary": " ".join(str(spec.get("summary") or "").split()),
        "components": components,
        "links": links,
        "flows": flows,
        "dropped": dropped,
    }


def verify_links(checked: Dict[str, Any], recorded: Sequence[Dict[str, Any]]) -> None:
    """Mark each link by what the index recorded between the two components.

    *recorded* is ``build_area_map``'s links over the components' files:
    ``{source, target, calls, example: {source, target, anchor}}``.
    """

    by_pair = {(r["source"], r["target"]): r for r in recorded}
    for link in checked["links"]:
        found = by_pair.get((link["source"], link["target"]))
        if found:
            link.update(evidence="verified", calls=found.get("calls", 0))
            example = found.get("example") or {}
            if example.get("anchor"):
                link["example"] = {
                    "from": example.get("source"),
                    "to": example.get("target"),
                    "file": example["anchor"].get("file"),
                    "line": example["anchor"].get("line"),
                }
        else:
            link.update(evidence="inferred", calls=0)
    described = {(link["source"], link["target"]) for link in checked["links"]}
    extra = [r for r in recorded if (r["source"], r["target"]) not in described]
    extra.sort(key=lambda r: -int(r.get("calls") or 0))
    for r in extra[:_RECORDED_EXTRA]:
        example = (r.get("example") or {}).get("anchor") or {}
        checked["links"].append(
            {
                "source": r["source"],
                "target": r["target"],
                "label": "",
                "evidence": "recorded",
                "calls": r.get("calls", 0),
                **(
                    {
                        "example": {
                            "from": r["example"].get("source"),
                            "to": r["example"].get("target"),
                            "file": example.get("file"),
                            "line": example.get("line"),
                        }
                    }
                    if example
                    else {}
                ),
            }
        )


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
