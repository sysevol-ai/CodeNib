# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Rank the memory corpus with plain retrievers, offline (no agent runs).

For each task, the same corpus the ``codenib`` arm gets and the agent's first
prompt as the query: BM25 and dense retrieval (Qwen3-Embedding-0.6B) over whole
sessions, reporting how many decision chats and decoys each top-k would push;
and for history tasks, whether the decision commit is in the top k of the
benchmark's own commit ranker and of BM25 over commits. Compare with
``replay.py`` for CodeNib.

Usage: python -m scripts.sdebench.retrieval_baselines tasks.txt --out baselines.jsonl
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from codenib.memory.index import tokens
from codenib.memory.sessions import load_sessions
from scripts.sdebench.common import build, first_prompt, task_ids, tasks, write_corpus
from scripts.sdebench.ragpush import Embedder, rank_commits, read_commits


def rank(entry: dict, embedder: Embedder) -> dict:
    import numpy as np
    from rank_bm25 import BM25Okapi

    task = entry["task"]
    prompt = first_prompt(task)
    row = {"task_id": task["task_id"], "source": task["source"]}
    with tempfile.TemporaryDirectory(prefix="sde_base_") as tmp:
        decided = set(write_corpus(task, Path(tmp) / "sessions"))
        row["decision_sessions"] = len(decided)
        if decided:
            sessions = load_sessions([Path(tmp) / "sessions"])
            texts = [s.text for s in sessions]
            is_decision = [s.id in decided for s in sessions]
            bm25 = BM25Okapi([tokens(t) for t in texts]).get_scores(tokens(prompt))
            dense = np.array(embedder.docs(texts)) @ embedder.query(prompt)
            for name, scores in (("bm25", bm25), ("dense", dense)):
                order = list(np.argsort(-np.asarray(scores)))
                for k in (1, 2, 3):
                    row[f"{name}@{k}_decision"] = sum(is_decision[i] for i in order[:k])
                    row[f"{name}@{k}_decoys"] = sum(
                        not is_decision[i] for i in order[:k]
                    )
        if task.get("decision_subject"):
            build(task, entry["path"], Path(tmp) / "repo")
            commits = read_commits(Path(tmp) / "repo")
            subject = task["decision_subject"]
            corpus = [
                tokens(c["subject"] + " " + c["body"] + " " + c["diff"])
                for c in commits
            ]
            order = list(np.argsort(-BM25Okapi(corpus).get_scores(tokens(prompt))))
            for k in (2, 4):
                ranked = rank_commits(commits, prompt, k)
                row[f"benchmark_ranker@{k}"] = subject in [c["subject"] for c in ranked]
                row[f"bm25_commits@{k}"] = subject in [
                    commits[i]["subject"] for i in order[:k]
                ]
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tasks", help="file listing task ids")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    known = tasks()
    embedder = Embedder()
    rows = []
    for tid in task_ids(args.tasks):
        rows.append(rank(known[tid], embedder))
        print(json.dumps(rows[-1]), flush=True)
    Path(args.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
