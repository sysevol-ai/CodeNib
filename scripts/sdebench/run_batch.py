# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run sdebench tasks for several arms, in parallel, through the patched harness.

Usage: python -m scripts.sdebench.run_batch --tag ho1 --tasks heldout.txt \
           --arms full,codenib [--jobs 6] [--seed 11]

Arms: ``full`` (Claude Code without CodeNib, as the benchmark ships it),
``codenib`` (repository memory; needs ``SDE_CODENIB_BUNDLE``), ``ragpush`` (a
plain retrieval push from ``ragpush.py``'s memory files in
``<workdir>/memfiles/``) and ``oracle`` (the decision chat pasted into the
prompt). Each finished run's ``result.json`` and ``trace.json`` are copied to
``<workdir>/results/<tag>/<arm>/``; a run that ends without a ``result.json``
is retried once, and every attempt is appended to ``ledger.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.sdebench.common import amb, task_ids, tasks, workdir

HISTORY = {"ragpush": "provided", "oracle": "conversations"}


def run_one(tag: str, arm: str, task: dict, attempt: int) -> dict:
    tid = task["task"]["task_id"]
    run_id = tag if attempt == 0 else f"{tag}-retry{attempt}"
    history = HISTORY.get(arm, arm)
    log = workdir() / "logs" / tag / f"{tid}_{arm}_{run_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    model = os.environ.get("SDE_CLAUDE_MODEL", "claude-sonnet-5")
    cmd = [
        sys.executable,
        "sdebench/harness/run.py",
        "--task",
        str(task["path"]),
        "--history",
        history,
        "--agent",
        "claude-code",
        "--model",
        model,
        "--run-id",
        run_id,
    ]
    if arm == "ragpush":
        cmd += ["--external-memory", str(workdir() / "memfiles" / f"{tid}.txt")]
    if arm == "codenib":
        os.environ.setdefault(
            "SDE_CODENIB_SEED", str(Path(__file__).with_name("seed_corpus.py"))
        )
    started = time.time()
    with open(log, "w") as fh:
        proc = subprocess.run(
            cmd, cwd=amb(), stdout=fh, stderr=subprocess.STDOUT, timeout=3 * 3600
        )
    work = Path("/tmp/sdebench/run") / f"{tid}_{history}_{run_id}"
    out = workdir() / "results" / tag / arm
    out.mkdir(parents=True, exist_ok=True)
    row = {
        "task_id": tid,
        "arm": arm,
        "run_id": run_id,
        "rc": proc.returncode,
        "elapsed_s": round(time.time() - started, 1),
    }
    if (work / "result.json").exists():
        shutil.copy(work / "result.json", out / f"{tid}.json")
        if (work / "trace.json").exists():
            shutil.copy(work / "trace.json", out / f"{tid}.trace.json")
        result = json.loads((work / "result.json").read_text())
        row.update(
            solved=result.get("solved"),
            interventions=result.get("interventions"),
            cost=result.get("cost_usd"),
        )
        shutil.rmtree(work, ignore_errors=True)
    else:
        row["error"] = "no result.json"
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--tasks", required=True, help="file listing task ids")
    ap.add_argument("--arms", default="full,codenib")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument(
        "--seed", type=int, default=None, help="shuffle the (task, arm) order"
    )
    args = ap.parse_args()
    known = tasks()
    jobs = [(arm, tid) for tid in task_ids(args.tasks) for arm in args.arms.split(",")]
    if args.seed is not None:
        random.Random(args.seed).shuffle(jobs)
    ledger = workdir() / "results" / args.tag / "ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if ledger.exists():
        for line in ledger.read_text().splitlines():
            row = json.loads(line)
            if "error" not in row:
                done.add((row["arm"], row["task_id"]))

    def work(job):
        arm, tid = job
        if (arm, tid) in done:
            return None
        row = None
        for attempt in range(2):
            row = run_one(args.tag, arm, known[tid], attempt)
            with open(ledger, "a") as fh:
                fh.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
            if "error" not in row:
                break
        return row

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(work, jobs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
