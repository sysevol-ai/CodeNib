# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Score a served Wiki: python scripts/wiki_quality.py --api URL --repo ID --dir PATH

Reads the pages a running ``codenib wiki`` has written (cached only, so it
never starts writing), scores them with ``codenib.eval.wiki_quality`` and,
with ``--judge N``, asks a model to read N pages beside the code they cite and
list the claims that code does not support.

The session token is read from CODENIB_LOCAL_SESSION_TOKEN.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from codenib.eval.wiki_quality import score_wiki  # noqa: E402


def _get(api: str, path: str, token: str):
    req = urllib.request.Request(f"{api}{path}", headers={"x-codenib-session": token})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"), strict=False)


def _flatten(pages):
    for p in pages:
        yield p
        yield from _flatten(p.get("children") or [])


_JUDGE = """\
You are checking one page of a developer wiki against the code it cites.

Page:
<page>
{page}
</page>

The cited code:
<code>
{code}
</code>

Answer with JSON only:
{{"unsupported": ["<a claim the code above does not support, quoted briefly>", ...],
  "clarity": <1-10: could a developer new to this repository follow it?>,
  "usefulness": <1-10: does it tell them what they need to work on this code?>,
  "worst": "<the single biggest problem of the page, one sentence>"}}
"""


def judge(page: dict, read, model: str) -> dict:
    from codenib.llm.claude_code import chat_for

    blocks = []
    for item in (page.get("evidence") or {}).get("items") or []:
        text = read(str(item.get("file"))) or ""
        lines = text.splitlines()
        s, e = int(item.get("start_line") or 1), int(item.get("end_line") or 1)
        body = "\n".join(lines[s - 1 : min(e, s + 160)])
        blocks.append(f"[{item.get('id')}] {item.get('file')}:{s}-{e}\n{body}")
    # Relations (R#) come from the code graph; each names the line making the
    # call, so the judge can check an "Interactions" line against it.
    for rel in (page.get("evidence") or {}).get("relations") or []:
        lines = []
        for anchor in rel.get("anchors") or []:
            path, _, number = str(anchor).rpartition(":")
            text = (read(path) or "").splitlines()
            if number.isdigit() and 0 < int(number) <= len(text):
                lines.append(f"  {anchor}: {text[int(number) - 1].strip()}")
        blocks.append(
            f"[{rel.get('id')}] call graph: {rel.get('source')} -> {rel.get('target')}"
            + ("\n" + "\n".join(lines) if lines else "")
        )
    prompt = _JUDGE.format(
        page=page.get("markdown", "")[:14000], code="\n\n".join(blocks)[:90000]
    )
    text = chat_for(model).complete([{"role": "user", "content": prompt}])
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return {"error": text[:300]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True, help="e.g. http://127.0.0.1:59205/api")
    ap.add_argument("--repo", required=True, help="repository id, e.g. specsear")
    ap.add_argument("--dir", required=True, help="the repository's folder")
    ap.add_argument("--judge", type=int, default=0, help="pages to have a model read")
    ap.add_argument("--model", default="claude-code/haiku")
    ap.add_argument("--out", help="write the full report here (JSON)")
    ap.add_argument(
        "--worst", type=int, default=6, help="problem lines to print per page"
    )
    args = ap.parse_args()
    token = os.environ.get("CODENIB_LOCAL_SESSION_TOKEN", "")
    root = Path(args.dir)

    def read(path: str):
        try:
            return (root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    tree = _get(args.api, f"/repos/{args.repo}/wiki?cached_only=true", token)
    files = _get(args.api, f"/repos/{args.repo}/files", token).get("files", [])
    pages = []
    for ref in _flatten(tree.get("pages") or []):
        try:
            pages.append(
                _get(
                    args.api,
                    f"/repos/{args.repo}/wiki/{ref['id']}?cached_only=true",
                    token,
                )
            )
        except (
            Exception
        ) as exc:  # noqa: BLE001 - an unwritten page is reported, not fatal
            pages.append(
                {
                    "id": ref["id"],
                    "title": ref.get("title"),
                    "markdown": "",
                    "error": str(exc),
                }
            )
    result = score_wiki(args.repo, pages, files, read, docs=len(tree.get("docs") or []))
    report = result.as_dict()

    print(
        f"{args.repo}: {result.score}/10  ({result.written}/{result.pages} pages written, "
        f"{result.degraded} degraded, {result.docs} docs, "
        f"{result.source_files_cited}/{result.source_files} source files explained)"
    )
    for k, v in result.parts.items():
        print(f"  {k:<17} {v:.3f}")
    print()
    for p in sorted(result.page_scores, key=lambda p: -len(p.problems)):
        print(
            f"- {p.id} [{p.mode}] {p.words}w {p.sentences}s fences={p.fences}/{p.fence_lines}l "
            f"unmatched={p.fence_lines_unmatched} repeats={p.repeated_sentences} "
            f"cites/s={p.cites_per_sentence} long={p.long_sentences} ev={p.evidence} "
            f"broken={p.evidence_broken} sym-miss={p.evidence_symbol_missing} "
            f"noise={p.evidence_noise} "
            f"{p.total_ms / 1000:.0f}s"
        )
        for line in p.problems[: args.worst]:
            print(f"    {line}")

    if args.judge:
        verdicts = {}
        written = [p for p in pages if p.get("markdown")]
        step = max(1, len(written) // args.judge)
        for page in written[::step][: args.judge]:
            t = time.time()
            verdicts[page["id"]] = v = judge(page, read, args.model)
            print(
                f"\njudge {page['id']} ({time.time() - t:.0f}s): clarity={v.get('clarity')} "
                f"usefulness={v.get('usefulness')} "
                f"unsupported={len(v.get('unsupported') or [])}"
            )
            print(f"  worst: {v.get('worst')}")
            for claim in (v.get("unsupported") or [])[:4]:
                print(f"  ✗ {claim}")
        report["judge"] = verdicts
        if verdicts:
            ok = [v for v in verdicts.values() if "clarity" in v]
            if ok:
                claims = sum(len(v.get("unsupported") or []) for v in ok)
                print(
                    f"\njudge mean: clarity={sum(v['clarity'] for v in ok) / len(ok):.1f} "
                    f"usefulness={sum(v['usefulness'] for v in ok) / len(ok):.1f} "
                    f"unsupported/page={claims / len(ok):.1f}"
                )
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
