# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay CodeNib's prompt hook offline: no agent, no model, no hidden test.

For each task: build its repo, write its memory corpus, index it with the
installed CodeNib, and recall with the agent's exact first prompt. Reports
whether the decision chats (conversation tasks) or the decision commit (history
tasks) would be told, and how many other sessions would be told with them. A
file the agent opens later can bring more; this replays the prompt only.

Usage: python -m scripts.sdebench.replay tasks.txt [--out replay.jsonl]
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from codenib.memory.index import build_index
from codenib.memory.recall import recall, render, task_anchors
from scripts.sdebench.common import build, first_prompt, task_ids, tasks, write_corpus


def replay(entry: dict) -> dict:
    task = entry["task"]
    with tempfile.TemporaryDirectory(prefix="sde_replay_") as tmp:
        repo = Path(tmp) / "repo"
        build(task, entry["path"], repo)
        decided = set(write_corpus(task, Path(tmp) / "sessions"))
        index = build_index(repo, extra_sessions=[Path(tmp) / "sessions"])
        prompt = first_prompt(task)
        found = recall(index, prompt, task_anchors(index, prompt))
        told = [h.entry for h in found.sessions] + list(found.related)
        row = {
            "task_id": task["task_id"],
            "source": task["source"],
            "chars": len(render(index, found, about=prompt)),
            "decision_sessions": len(decided),
            "decision_told": sum(s.id in decided for s in told),
            "other_sessions_told": sum(s.id not in decided for s in told),
        }
        if task.get("decision_subject"):
            subjects = [h.entry.subject for h in found.commits]
            row["decision_commit_told"] = task["decision_subject"] in subjects
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tasks", help="file listing task ids")
    ap.add_argument("--out")
    args = ap.parse_args()
    known = tasks()
    rows = []
    for tid in task_ids(args.tasks):
        rows.append(replay(known[tid]))
        print(json.dumps(rows[-1]), flush=True)
    if args.out:
        Path(args.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    chats = [r for r in rows if r["decision_sessions"]]
    commits = [r for r in rows if "decision_commit_told" in r]
    all_told = sum(r["decision_told"] == r["decision_sessions"] for r in chats)
    others = sum(r["other_sessions_told"] for r in chats)
    commit_told = sum(r["decision_commit_told"] for r in commits)
    print(
        f"decision chats all told on {all_told}/{len(chats)} tasks, {others} other "
        f"sessions told; decision commit told on {commit_told}/{len(commits)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
