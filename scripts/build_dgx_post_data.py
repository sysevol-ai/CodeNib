#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the data the DGX Spark post draws its figures from.

The post at ``landing/blogs/local-code-intelligence-dgx-spark/`` draws its two
figures in the page from ``landing/assets/blogs/local-code-intelligence-dgx-
spark.json``. This script writes that file from the two recorded sources the
post reports:

- ``docs/experiments/demo_model_bakeoff_2026-08.md``, the August 2026
  acceptance smoke over 26 repositories: warm dense queries, Overview pages
  read from disk, cold view loads per repository, and the fixed local
  Qwen3.6 Ask cases;
- ``docs/guides/reference-deployments/dgx-spark.md``, the same-machine
  comparison of Qwen3.6 A3B with MTP against Qwen3.8 with DFlash2: the direct
  decode table, the ratios stated beside it, and the source-linked Ask table.

Every number is read from a table or a sentence of those files, as written::

    python scripts/build_dgx_post_data.py
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOYMENT = ROOT / "docs/guides/reference-deployments/dgx-spark.md"
SMOKE = ROOT / "docs/experiments/demo_model_bakeoff_2026-08.md"
OUT = ROOT / "landing/assets/blogs/local-code-intelligence-dgx-spark.json"
NUMBER = r"(\d+(?:\.\d+)?)"


def _prose(text: str) -> str:
    """The text with each run of whitespace as one space, for sentence search."""
    return " ".join(text.split())


def _table(text: str, heading: str) -> list[dict[str, str]]:
    """The first Markdown table under ``heading``, one dict per row."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    rows = []
    for line in lines[start + 1 :]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif rows:
            break
    header, _, *body = rows
    return [dict(zip(header, row, strict=True)) for row in body]


def _find(pattern: str, text: str) -> list[float]:
    match = re.search(pattern, text)
    if match is None:
        raise ValueError(f"not found in the source: {pattern}")
    return [float(group) for group in match.groups()]


def _value(cell: str, unit: str) -> float:
    """``68.39 tok/s`` or ``0.51s`` -> the number before the unit."""
    (value,) = _find(rf"^{NUMBER} ?{re.escape(unit)}$", cell)
    return value


def _span(cell: str) -> dict[str, float]:
    """``27.89-33.99 s; p50 28.38 s`` -> its low, high and median."""
    low, high, p50 = _find(rf"^{NUMBER}-{NUMBER} ?s; p50 {NUMBER} ?s$", cell)
    return {"lo": low, "hi": high, "p50": p50}


def _waits(smoke: str) -> dict:
    prose = _prose(smoke)
    dense_lo, dense_hi = _find(rf"Dense queries took {NUMBER}-{NUMBER}ms", prose)
    first_lo, first_hi, warm = _find(
        rf"served cached Overview pages in {NUMBER}-{NUMBER}ms cold and about "
        rf"{NUMBER}ms warm",
        prose,
    )
    loads = [
        {"repo": row["Repository"], "s": _value(row["Cold view load"], "s")}
        for row in _table(smoke, "## Index and page latency")
    ]
    (ask,) = [
        row
        for row in _table(smoke, "## Ask benchmark")
        if row["Candidate"] == "Qwen3.6 FP8, warm repository views"
    ]
    cases = re.search(
        rf"per-case warm Qwen3.6 times were {NUMBER}s \(Requests\), {NUMBER}s "
        rf"\(Gin\), and {NUMBER}s \(Vue\)",
        prose,
    )
    return {
        "page": {"warm_ms": warm, "first_lo_ms": first_lo, "first_hi_ms": first_hi},
        "dense": {"lo_ms": dense_lo, "hi_ms": dense_hi},
        "repositories": int(_find(r"rebuilding all (\d+) repositories", prose)[0]),
        "view_load": loads,
        "ask": {
            **_span(ask["Wall time"]),
            "cases": dict(
                zip(("Requests", "Gin", "Vue"), map(float, cases.groups()), strict=True)
            ),
        },
    }


def _decode(deployment: str) -> dict:
    prose = _prose(deployment)
    rows = [
        {
            "prompt": row["Prompt"],
            "a3b_tok_s": _value(row["Qwen3.6 A3B + MTP"], "tok/s"),
            "dflash2_tok_s": _value(row["Qwen3.8 + DFlash2"], "tok/s"),
            "a3b_total_s": _value(row["A3B total"], "s"),
            "dflash2_total_s": _value(row["DFlash2 total"], "s"),
        }
        for row in _table(deployment, "### Direct Decode")
    ]
    (ordinary,) = _find(rf"same Qwen3.8 target at about {NUMBER} tok/s", prose)
    speedup = _find(rf"accelerated these prompts by {NUMBER}-{NUMBER}x", prose)
    decode = _find(rf"still {NUMBER}-{NUMBER}x faster in decode", prose)
    latency = _find(rf"and {NUMBER}-{NUMBER}x lower in end-to-end latency", prose)
    tokens = int(_find(r"and (\d+) output tokens", prose)[0])
    return {
        "prompts": rows,
        "output_tokens": tokens,
        "ordinary_qwen38_tok_s": ordinary,
        "stated": {
            "dflash2_over_ordinary": speedup,
            "a3b_decode_over_dflash2": decode,
            "a3b_latency_under_dflash2": latency,
        },
    }


def _ask(deployment: str) -> list[dict]:
    return [
        {
            "candidate": row["Candidate"],
            "completed": row["Completed"],
            "wall": _span(row["Wall time"]),
            "expected_files": row["Expected files"],
            "named_terms": row["Named terms"],
            "citations": row["Citation ranges"],
        }
        for row in _table(deployment, "### Source-Linked Ask")
    ]


def build(deployment: Path = DEPLOYMENT, smoke: Path = SMOKE) -> dict:
    deployment_text = deployment.read_text(encoding="utf-8")
    smoke_text = smoke.read_text(encoding="utf-8")
    return {
        "about": (
            "The figures of landing/blogs/local-code-intelligence-dgx-spark/, "
            "read from docs/experiments/demo_model_bakeoff_2026-08.md and "
            "docs/guides/reference-deployments/dgx-spark.md; written by "
            "scripts/build_dgx_post_data.py and checked by "
            "test/test_dgx_post_data.py."
        ),
        "waits": _waits(smoke_text),
        "decode": _decode(deployment_text),
        "ask": _ask(deployment_text),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--deployment", type=Path, default=DEPLOYMENT)
    parser.add_argument("--smoke", type=Path, default=SMOKE)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    data = build(args.deployment, args.smoke)
    args.out.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
