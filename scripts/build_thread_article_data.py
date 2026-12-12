#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the data the thread context article draws its figures from.

The article at ``landing/blogs/thread-context-for-coding-agents/`` draws every
figure in the page from ``landing/assets/blogs/thread-context-8024.json``. This
script writes that file from one recorded takeover of caddyserver/caddy#8024:

- the run, turn by turn, from ``landing/assets/demos/thread-caddy-8024.json``;
- ``THREAD_CONTEXT.md``, the document the agent was handed, split into its
  parts with their token counts;
- the thread store ``codenib threads`` kept for #8024 and the three threads it
  links to: each post people wrote, how much of it the document kept, and
  every stored event;
- the two failed job logs, folded by the same rules the document uses;
- ``reverseproxy.go`` at the recorded commit, for the line the lint log names.

None of these inputs except the run record are in the repository, so the JSON
is the record the article is checked against::

    python scripts/build_thread_article_data.py \\
        --context THREAD_CONTEXT.md --store THREADS/caddyserver/caddy \\
        --log lint=job_127120839152.txt --log test=job_127120838129.txt \\
        --checkout caddy
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from codenib.threads import extract
from codenib.threads.serve import count_tokens

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "landing/assets/demos/thread-caddy-8024.json"
OUT = ROOT / "landing/assets/blogs/thread-context-8024.json"
PEOPLE = {"opened", "comment", "review", "review_comment"}
THREADS = (
    ("8024", "this pull request"),
    ("8023", "the issue it closes"),
    ("8285", "a mentioned pull request"),
    ("8443", "a mentioned pull request"),
)
LOGS = {"lint": ("127120839152", "lint (linux)"),
        "test": ("127120838129", "test (windows, 1.27)")}  # fmt: skip
ANCHOR = "modules/caddyhttp/reverseproxy/reverseproxy.go"
ANCHOR_LINE = 658
PART_NAMES = {"Ask": "The ask", "Linked thread content": "Linked threads' posts"}


def _address(raw: str) -> str:
    """``gh:caddyserver/caddy#8024/comment/1`` -> ``#8024/comment/1``."""
    return "#" + raw.split("#", 1)[1] if raw.startswith("gh:") else raw


def _run(record: dict) -> dict:
    def arm(key: str) -> dict:
        turns = [
            {
                "sent": t["sent"],
                "again": t["again"],
                "calls": [
                    {"tool": c["tool"], "input": c["input"][:400],
                     "denied": bool(c.get("denied"))}  # fmt: skip
                    for c in t.get("calls", [])
                ],
            }
            for t in record[key]["turns"]
        ]
        return {"sent": record[key]["sent"], "again": record[key]["again"],
                "turns": turns}  # fmt: skip

    return {"gh": arm("gh"), "ctx": arm("codenib_threads")}


def _parts(context: str) -> list[dict]:
    """The document's parts in order, with their text and token counts."""
    parts, name, lines = [], "Title, status and coverage", []
    for line in context.split("\n"):
        heading = line[3:].strip() if line.startswith("## ") else ""
        if heading and heading != "Assistance Disclosure":
            parts.append((name, lines))
            name, lines = heading, [line]
        elif line.startswith("Omitted for budget:"):
            parts.append((name, lines))
            name, lines = "Omissions and scope", [line]
        elif line.startswith("Cursor:"):
            parts.append((name, lines))
            name, lines = "Cursor", [line]
        else:
            lines.append(line)
    parts.append((name, lines))
    return [
        {
            "name": PART_NAMES.get(name, name),
            "tokens": count_tokens("\n".join(lines)),
            "text": "\n".join(lines).strip("\n"),
        }
        for name, lines in parts
        if "".join(lines).strip()
    ]


def _records(store: Path, number: str) -> list[dict]:
    text = (store / f"{number}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _is_people(record: dict) -> bool:
    return record["kind"] in PEOPLE and str(record["is_bot"]) != "True"


def _threads(store: Path, context: str) -> list[dict]:
    """Each post people wrote, and how much of it the document kept."""
    threads = []
    for number, role in THREADS:
        posts = []
        for record in _records(store, number):
            if not _is_people(record):
                continue
            body = extract.clean_body(record["body"])
            if not body.strip():
                continue
            address = _address(record["address"])
            tokens = count_tokens(body)
            if f"[{address}]" not in context:
                status, kept = "omitted", 0
            else:
                segment = context.split(f"[{address}]", 1)[1].split("\n[#", 1)[0]
                if re.search(r"\[\.\.\. \d+ chars omitted \.\.\.\]", segment):
                    status = "short"
                    kept = count_tokens(segment.split("\n", 1)[1].split("[... ", 1)[0])
                else:
                    status, kept = "full", tokens
            posts.append(
                {
                    "addr": address,
                    "kind": record["kind"],
                    "actor": record["actor"],
                    "at": record["at"][:10],
                    "tokens": tokens,
                    "kept": kept,
                    "status": status,
                    "first": body.strip().splitlines()[0][:110],
                }
            )
        threads.append({"n": number, "role": role, "posts": posts})
    return threads


def _fold(log: str, context: int = 2) -> str:
    """One letter a line: s shown, c counted as a repeat, . left out.

    The same rules as ``extract.failing_lines``: keep two lines either side of
    a failing line, show a line twice, then count it.
    """
    lines = [
        extract._ANSI_RE.sub("", extract._LOG_TIMESTAMP_RE.sub("", line))
        for line in log.splitlines()
    ]
    keep: set[int] = set()
    for index, line in enumerate(lines):
        if extract._FAIL_RE.search(line):
            keep.update(range(max(0, index - context), index + context + 1))
    status, seen = ["."] * len(lines), {}
    for index in sorted(i for i in keep if i < len(lines)):
        line = lines[index][:300]
        if not line.strip():
            continue
        template = extract._template(line)
        seen[template] = seen.get(template, 0) + 1
        status[index] = "s" if seen[template] <= 2 else "c"
    return "".join(status)


def _logs(paths: dict[str, Path]) -> list[dict]:
    logs = []
    for key in ("lint", "test"):
        job, name = LOGS[key]
        raw = paths[key].read_text(encoding="utf-8-sig")
        status, excerpt = _fold(raw), extract.failing_lines(raw)
        logs.append(
            {
                "job": job,
                "name": name,
                "lines": len(status),
                "status": status,
                "shown": status.count("s"),
                "counted": status.count("c"),
                "excerpt": excerpt,
                "raw_tokens": count_tokens(raw),
                "excerpt_tokens": count_tokens(excerpt),
            }
        )
    return logs


def _anchor(checkout: Path, commit: str) -> dict:
    """The functions of reverseproxy.go, for the line the lint log names."""
    source = subprocess.run(
        ["git", "-C", str(checkout), "show", f"{commit}:{ANCHOR}"],
        check=True, capture_output=True, text=True,
    ).stdout.splitlines()  # fmt: skip
    funcs, index = [], 0
    while index < len(source):
        match = re.match(r"^func (?:\((\w+) \*?(\w+)\) )?(\w+)\(", source[index])
        if match:
            end = index + 1
            while end < len(source) and source[end] != "}":
                end += 1
            owner = match.group(2) + "." if match.group(2) else ""
            funcs.append([index + 1, end + 1, f"{owner}{match.group(3)}()"])
            index = end
        index += 1
    return {"file": ANCHOR, "lines": len(source), "funcs": funcs,
            "line": ANCHOR_LINE}  # fmt: skip


def _locations(context: str) -> list[dict]:
    block = context.split("## Code locations\n", 1)[1].split("\n\n", 1)[0]
    pattern = r"- (\S+?)(?::(\d+)-(\d+) `([^`]+)`)? \((\w+); (.+)\)$"
    found = []
    for line in block.splitlines():
        match = re.match(pattern, line)
        if match:
            found.append(
                {
                    "path": match.group(1),
                    "start": int(match.group(2) or 0),
                    "end": int(match.group(3) or 0),
                    "symbol": match.group(4) or "",
                    "kind": match.group(5),
                }
            )
    return found


def _events(store: Path) -> list[dict]:
    """Every stored event, in the order a cursor counts them.

    ``codenib threads`` orders events by time and then by address (``_since``
    in ``codenib/threads/serve.py``), so events stored with the same time keep
    one order. Every address here starts with the same repository, so the
    short address orders them the same way.
    """
    events = [
        {"t": number, "k": record["kind"], "at": record["at"],
         "p": _is_people(record), "a": _address(record["address"])}  # fmt: skip
        for number, _ in THREADS
        for record in _records(store, number)
    ]
    return sorted(events, key=lambda event: (event["at"], event["a"]))


def build(context: Path, store: Path, logs: dict[str, Path], checkout: Path) -> dict:
    record = json.loads(RUN.read_text(encoding="utf-8"))
    text = context.read_text(encoding="utf-8")
    return {
        "about": (
            "The figures of landing/blogs/thread-context-for-coding-agents/, "
            "from one recorded takeover of caddyserver/caddy#8024; written by "
            "scripts/build_thread_article_data.py and checked by "
            "test/test_thread_article_data.py."
        ),
        "pull_request": record["pull_request"],
        "head": record["head"],
        "recorded": record["recorded"],
        "run": _run(record),
        "context_tokens": count_tokens(text),
        "coverage_line": text.splitlines()[2],
        "cursor": text.split("Cursor: ", 1)[1].split(".", 1)[0],
        "doc": _parts(text),
        "threads": _threads(store, text),
        "logs": _logs(logs),
        "anchor": _anchor(checkout, record["head"]),
        "locations": _locations(text),
        "events": _events(store),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--log", action="append", required=True,
                        help="lint=PATH or test=PATH")  # fmt: skip
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    logs = {k: Path(v) for k, v in (item.split("=", 1) for item in args.log)}
    data = build(args.context, args.store, logs, args.checkout)
    args.out.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
