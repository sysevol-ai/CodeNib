# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Write the memory text of the ``ragpush`` research arm: a plain retrieval push.

The first push one would build, over the same corpus the ``codenib`` arm gets:
sessions split into chunks of consecutive turns (at most 1,500 characters),
embedded with Qwen3-Embedding-0.6B; the 6 chunks nearest the agent's first
prompt, grouped by session, oldest first (about the 9,000 characters CodeNib
may push). Commits: the benchmark's own ranker (``rank_commits``, its
``inject`` arm) picks 2 of the last 200, shown as its ``inject_context`` does,
without hashes, which the harness changes when it rebuilds the repo.
Needs ``sentence-transformers`` and a GPU.

Usage: python -m scripts.sdebench.ragpush tasks.txt  # -> <workdir>/memfiles/
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from codenib.memory.sessions import load_sessions
from scripts.sdebench.common import (
    build,
    first_prompt,
    task_ids,
    tasks,
    workdir,
    write_corpus,
)

CHUNK = 1500
TOP_CHUNKS = 6
TOP_COMMITS = 2
MODEL = "Qwen/Qwen3-Embedding-0.6B"
INSTRUCTION = (
    "Instruct: Given a bug report, retrieve the past developer conversation "
    "that records the decision the fix must follow\nQuery: "
)
_STOP = {
    "the",
    "and",
    "for",
    "that",
    "this",
    "with",
    "what",
    "why",
    "how",
    "value",
    "should",
    "change",
    "changed",
    "does",
    "when",
    "over",
    "its",
    "into",
    "use",
    "used",
    "using",
    "make",
    "made",
    "not",
    "but",
}


class Embedder:
    def __init__(self, model: str = MODEL):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model, device="cuda")
        self.model.max_seq_length = 4096
        self.cache: dict[str, object] = {}

    def docs(self, texts: list[str]):
        keys = [hashlib.sha1(t.encode()).hexdigest() for t in texts]
        todo = [(k, t) for k, t in zip(keys, texts, strict=True) if k not in self.cache]
        if todo:
            vectors = self.model.encode(
                [t for _, t in todo], batch_size=8, normalize_embeddings=True
            )
            self.cache.update(zip((k for k, _ in todo), vectors, strict=True))
        return [self.cache[k] for k in keys]

    def query(self, text: str):
        return self.model.encode([INSTRUCTION + text], normalize_embeddings=True)[0]


def rank_commits(commits: list[dict], query: str, k: int) -> list[dict]:
    """The benchmark harness's ``rank_commits`` scoring, with its weights."""

    terms = [t for t in re.findall(r"[a-z0-9_]{3,}", query.lower()) if t not in _STOP]
    scored = []
    for commit in commits:
        subject, files = commit["subject"].lower(), " ".join(commit["files"]).lower()
        body, diff = commit["body"].lower(), commit["diff"].lower()
        score = sum(
            5 * (t in subject) + 4 * (t in files) + 2 * (t in body) + (t in diff)
            for t in terms
        )
        scored.append((score, commit))
    scored.sort(key=lambda pair: -pair[0])
    return [c for score, c in scored[:k] if score > 0]


def read_commits(repo: Path, n: int = 200) -> list[dict]:
    log = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "log",
            f"-{n}",
            "--format=%x00%H%x01%s%x01%b%x01",
            "--name-only",
        ],
        capture_output=True,
        text=True,
    ).stdout
    commits = []
    for record in log.split("\x00")[1:]:
        sha, subject, body, files = (record.split("\x01") + ["", "", "", ""])[:4]
        diff = subprocess.run(
            ["git", "-C", str(repo), "show", "--format=", "--unified=0", sha],
            capture_output=True,
            text=True,
        ).stdout[:20000]
        commits.append(
            {
                "sha": sha,
                "subject": subject,
                "body": body.strip(),
                "files": [f for f in files.splitlines() if f.strip()],
                "diff": diff,
            }
        )
    return commits


def chunks_of(session) -> list[str]:
    out, current = [], ""
    for turn in session.turns:
        line = (
            "Developer: " if turn.role == "user" else "Assistant: "
        ) + turn.text.strip()
        while len(line) > CHUNK:
            if current:
                out.append(current)
                current = ""
            out.append(line[:CHUNK])
            line = line[CHUNK:]
        if current and len(current) + len(line) + 1 > CHUNK:
            out.append(current)
            current = ""
        current = (current + "\n" + line).strip()
    if current:
        out.append(current)
    return out


def changed_lines(diff: str, limit: int = 1500) -> str:
    keep = [
        line
        for line in diff.splitlines()
        if line.startswith("diff --git")
        or (line.startswith(("+", "-")) and not line.startswith(("+++", "---")))
    ]
    return "\n".join(keep)[:limit]


def memory_text(entry: dict, embedder: Embedder) -> tuple[str, dict]:
    import numpy as np

    task = entry["task"]
    prompt = first_prompt(task)
    with tempfile.TemporaryDirectory(prefix="sde_rag_") as tmp:
        decided = set(write_corpus(task, Path(tmp) / "sessions"))
        sessions = load_sessions([Path(tmp) / "sessions"])
        pieces = [
            (i, j, text)
            for i, s in enumerate(sessions)
            for j, text in enumerate(chunks_of(s))
        ]
        scores = np.array(embedder.docs([p[2] for p in pieces])) @ embedder.query(
            prompt
        )
        top = [pieces[i] for i in np.argsort(-scores)[:TOP_CHUNKS]]
        top.sort(key=lambda p: (sessions[p[0]].started, p[1]))
        lines, last = [], None
        for i, _, text in top:
            if i != last:
                lines.append(f"Past session, {sessions[i].started[:10]}:")
                last = i
            lines.append(text)
        parts = ["\n".join(lines)] if lines else []
        build(task, entry["path"], Path(tmp) / "repo")
        commits = rank_commits(read_commits(Path(tmp) / "repo"), prompt, TOP_COMMITS)
    if commits:
        shown = [
            f"commit \"{c['subject']}\"\n{c['body']}\nfiles: {', '.join(c['files'])}\n"  # noqa: B907
            f"{changed_lines(c['diff'])}".replace("\n\n\n", "\n\n")
            for c in commits
        ]
        parts.append(
            "Recent changes to this repository that may be relevant:\n\n"
            + "\n\n----\n\n".join(shown)
        )
    pushed = {sessions[i].id for i, _, _ in top}
    stats = {
        "task_id": task["task_id"],
        "decision_sessions": len(decided),
        "decision_sessions_pushed": len(decided & pushed),
        "other_sessions_pushed": len(pushed - decided),
    }
    if task.get("decision_subject"):
        stats["decision_commit_pushed"] = task["decision_subject"] in [
            c["subject"] for c in commits
        ]
    return "\n\n".join(parts), stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tasks", help="file listing task ids")
    args = ap.parse_args()
    known = tasks()
    out = workdir() / "memfiles"
    out.mkdir(parents=True, exist_ok=True)
    embedder = Embedder()
    stats = []
    for tid in task_ids(args.tasks):
        text, row = memory_text(known[tid], embedder)
        (out / f"{tid}.txt").write_text(text)
        stats.append(row)
        print(json.dumps(row), flush=True)
    (out / "_manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
