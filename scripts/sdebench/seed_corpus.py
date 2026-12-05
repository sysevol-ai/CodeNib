# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The harness's ``SDE_CODENIB_SEED`` hook: write a task's memory corpus.

Usage: python seed_corpus.py <task.json> <out_dir> --manifest <decision ids file>
The decoys are read from ``gen/decoy_conversations.json`` next to the tasks.
"""

import argparse
import json
from pathlib import Path

from codenib.eval.benchmarks.sdebench.corpus import write_corpus


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("task")
    ap.add_argument("out")
    ap.add_argument("--manifest")
    args = ap.parse_args()
    task_json = Path(args.task).resolve()
    task = json.loads(task_json.read_text())
    decoys_path = task_json.parents[3] / "gen" / "decoy_conversations.json"
    decided = write_corpus(task, json.loads(decoys_path.read_text()), args.out)
    if args.manifest:
        payload = {"task_id": task["task_id"], "decision_sessions": decided}
        Path(args.manifest).write_text(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
