#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the data the CodeGraph architecture post draws its figures from.

The post at ``landing/blogs/agent-ready-codegraph/`` draws its charts in the
page from ``landing/assets/blogs/agent-ready-codegraph.json``. This script
writes that file from the result tables the measurements were recorded in:

- the clangd v3 workload gate on fmt 11.2.0, from ``docs/core_cpp.md`` and
  ``docs/scip_multilanguage_roadmap.md`` (both carry the table, and they must
  agree);
- the FactBatchBuffer promotion gate, the SCIP FactQueryIndex gate and the
  retired FactBatch reuse profile, from ``docs/scip_multilanguage_roadmap.md``.

No raw gate reports are kept in the repository, so these tables are the
record::

    python scripts/build_codegraph_post_data.py
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "docs/core_cpp.md"
ROADMAP = ROOT / "docs/scip_multilanguage_roadmap.md"
OUT = ROOT / "landing/assets/blogs/agent-ready-codegraph.json"


def _after(text: str, anchor: str) -> str:
    """The text from ``anchor`` on; a missing anchor is an error."""
    at = text.find(anchor)
    if at < 0:
        raise ValueError(f"anchor not found: {anchor!r}")
    return text[at:]


def _prose(text: str) -> str:
    """Markdown prose with its line breaks folded into spaces."""
    return " ".join(text.split())


def _match(pattern: str, text: str) -> re.Match[str]:
    match = re.search(pattern, _prose(text))
    if not match:
        raise ValueError(f"pattern not found: {pattern!r}")
    return match


def _table(text: str) -> list[dict[str, str]]:
    """The first Markdown table in ``text``, one dict per row."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("|"))
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    header, body = rows[0], rows[2:]
    return [dict(zip(header, row, strict=True)) for row in body]


def _seconds(cell: str) -> float:
    """``2.9039s`` -> 2.9039."""
    return float(re.fullmatch(r"(\d+\.\d+)s", cell).group(1))


def _percent(cell: str) -> float:
    """``+25.3%``, ``-4.3%`` or ``93.3%`` -> a signed float."""
    return float(re.fullmatch(r"([+-]?\d+\.\d+)%", cell).group(1))


def _count(cell: str) -> int:
    """``4,820,850`` -> 4820850."""
    return int(cell.replace(",", ""))


WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3}


def _number(word: str) -> int:
    """``three`` or ``3`` -> 3."""
    return int(word) if word.isdigit() else WORDS[word]


def _subject(cell: str) -> tuple[str, str]:
    """``CodeNib Python, 41.6 MB`` -> (``CodeNib Python``, ``41.6 MB``)."""
    name, size = cell.rsplit(", ", 1)
    return name, size


def _workloads(table: list[dict[str, str]]) -> list[dict]:
    return [
        {
            "name": row["Workload"],
            "legacy_s": _seconds(row["Legacy"]),
            "native_s": _seconds(row["Native"]),
            "improvement_pct": _percent(row["Improvement"]),
            "native_graphs": int(row["Native graphs"]),
        }
        for row in table
    ]


def clangd_gate(core: str, roadmap: str) -> dict:
    """The v3 clangd workload gate that promoted the native path."""
    anchor = "clangd_mixed_workload_gate_v3"
    section = _after(roadmap, f"The versioned `{anchor}` promotion run")
    run = _match(
        r"promotion run on (\d{4}-\d\d-\d\d) used the clean manifest-pinned "
        r"(fmt [\d.]+) revision `([0-9a-f]{40})`, (\d+) shards / ([\d,]+) bytes, "
        r"(\d+) deterministic query entries, (\w+) query-only route, and (\w+) "
        r"isolated rounds after (\w+) warmup",
        section,
    )
    table = _table(section)
    workloads = _workloads(table)
    for row, workload in zip(table, workloads, strict=True):
        workload["result"] = row["Result"]

    core_section = _after(core, "The 2026-08-11 promotion run")
    core_run = _match(
        r"(fmt [\d.]+) revision `([0-9a-f]{40})`, (\d+) shards / ([\d,]+) bytes",
        core_section,
    )
    if core_run.groups() != run.group(2, 3, 4, 5):
        raise ValueError("core_cpp.md and the roadmap name different gate runs")
    core_workloads = _workloads(_table(core_section))
    drawn = [{k: v for k, v in w.items() if k != "result"} for w in workloads]
    if core_workloads != drawn:
        raise ValueError("core_cpp.md and the roadmap disagree on the gate table")
    gate = _match(
        r"The v3 gate requires at least (\d+)% acceleration for symbol-only, "
        r"position-first, and route-first workloads, no more than (\d+)% "
        r"regression for mixed workloads",
        core,
    )
    return {
        "gate": anchor,
        "date": run.group(1),
        "subject": run.group(2),
        "revision": run.group(3),
        "shards": int(run.group(4)),
        "bytes": _count(run.group(5)),
        "query_entries": int(run.group(6)),
        "query_only_routes": _number(run.group(7)),
        "measured_rounds": _number(run.group(8)),
        "warmups": _number(run.group(9)),
        "min_acceleration_pct": int(gate.group(1)),
        "max_mixed_regression_pct": int(gate.group(2)),
        "workloads": workloads,
    }


def fact_batch_buffer(roadmap: str) -> dict:
    """The FactBatchBuffer runtime promotion gate: the negative result."""
    section = _after(roadmap, "FactBatchBuffer runtime promotion status")
    run = _match(
        r"The (\d{4}-\d\d-\d\d) local gate alternated arm order, required graph "
        r"and semantic parity, and compared median end-to-end time against a "
        r"(\d+)% threshold",
        section,
    )
    rows = []
    for row in _table(section):
        name, size = _subject(row["SCIP subject"])
        rows.append(
            {
                "subject": name,
                "size": size,
                "consumer": row["Consumer"],
                "legacy_s": _seconds(row["Legacy"]),
                "buffer_s": _seconds(row["FactBatchBuffer"]),
                "improvement_pct": _percent(row["Improvement"]),
                "result": row["Result"],
            }
        )
    return {"date": run.group(1), "threshold_pct": int(run.group(2)), "rows": rows}


def scip_fact_query(roadmap: str) -> dict:
    """The low-level SCIP FactQueryIndex query-ready gate."""
    section = _after(roadmap, "FactQueryIndex v1 promotion status")
    run = _match(
        r"The (\d{4}-\d\d-\d\d) query-ready gate starts from a saved "
        r"`index.decoded`, .*? workload of (\d+) definition/reference symbol pairs",
        section,
    )
    rows = []
    for row in _table(section):
        name, size = _subject(row["SCIP subject"])
        rows.append(
            {
                "subject": name,
                "size": size,
                "parity_seeds": _count(row["Parity seeds"]),
                "codegraph_s": _seconds(row["CodeGraph"]),
                "fact_query_s": _seconds(row["FactQueryIndex"]),
                "index_build_s": _seconds(row["Index build"]),
                "improvement_pct": _percent(row["Improvement"]),
                "result": row["Result"],
            }
        )
    gate = _match(r"until it clears the same (\d+)% gate", section)
    return {
        "date": run.group(1),
        "symbol_pairs": int(run.group(2)),
        "threshold_pct": int(gate.group(1)),
        "rows": rows,
    }


def fact_batch_reuse(roadmap: str) -> dict:
    """The retired durable FactBatch generation gate on the same fmt shards."""
    section = _after(roadmap, "Retired native clangd durable FactBatch publication")
    run = _match(
        r"The (\d{4}-\d\d-\d\d) `fmt` gate used the clean pinned ([\d.]+) revision "
        r"`([0-9a-f]{40})` and (\d+) `.idx` shards. It published (\d+) file units "
        r"containing ([\d,]+) definitions, ([\d,]+) occurrences, ([\d,]+) edges",
        section,
    )
    reuse = _match(
        r"An unchanged publication reused (\d+)/(\d+) units, republished (\w+) "
        r"units, matched the clean semantic digest, and materialized (\w+) graphs. "
        r"Median end-to-end time improved from (\d+\.\d+)s for the clean "
        r"generation to (\d+\.\d+)s for unchanged reuse \((\d+\.\d+)%\)",
        section,
    )
    return {
        "date": run.group(1),
        "subject": f"fmt {run.group(2)}",
        "revision": run.group(3),
        "shards": _count(run.group(4)),
        "units": _count(run.group(5)),
        "definitions": _count(run.group(6)),
        "occurrences": _count(run.group(7)),
        "edges": _count(run.group(8)),
        "reused": int(reuse.group(1)),
        "of": int(reuse.group(2)),
        "republished": _number(reuse.group(3)),
        "graphs": _number(reuse.group(4)),
        "clean_s": float(reuse.group(5)),
        "reuse_s": float(reuse.group(6)),
        "improvement_pct": float(reuse.group(7)),
    }


def build(core: Path = CORE, roadmap: Path = ROADMAP) -> dict:
    core_text = core.read_text(encoding="utf-8")
    roadmap_text = roadmap.read_text(encoding="utf-8")
    return {
        "about": (
            "The figures of landing/blogs/agent-ready-codegraph/, from the result "
            "tables in docs/core_cpp.md and docs/scip_multilanguage_roadmap.md; "
            "written by scripts/build_codegraph_post_data.py and checked by "
            "test/test_codegraph_post_data.py."
        ),
        "clangd_gate": clangd_gate(core_text, roadmap_text),
        "fact_batch_buffer": fact_batch_buffer(roadmap_text),
        "scip_fact_query": scip_fact_query(roadmap_text),
        "fact_batch_reuse": fact_batch_reuse(roadmap_text),
    }


def render(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--core", type=Path, default=CORE)
    parser.add_argument("--roadmap", type=Path, default=ROADMAP)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    args.out.write_text(render(build(args.core, args.roadmap)), encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
