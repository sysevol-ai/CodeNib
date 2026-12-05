# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Write one sdebench task's memory corpus as Claude Code session files.

The corpus is the one Hindsight's bank gets in the harness: the task's decision
conversation(s) plus the shared pool of decoy developer conversations. Each
becomes a JSON lines file in Claude Code's session format, named by a random id,
so neither the name nor the order of files tells a decision from a decoy.
Timestamps are spread over the 120 days before a fixed date in a seeded order;
the chats of one task keep their own order, so an amendment stays later.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import uuid
from pathlib import Path
from typing import Iterable

END = dt.datetime(2026, 11, 30, 18, 0, tzinfo=dt.timezone.utc)
DEFAULT_SEED = 20261204


def chats_of(task: dict) -> list[list[dict]]:
    """The task's decision conversations: one list of turns per chat."""

    conv = task.get("conversations") or []
    if not conv:
        return []
    return conv if isinstance(conv[0], list) else [conv]


def _write_session(
    rng: random.Random, path: Path, turns: Iterable[dict], start, sid
) -> None:
    lines, t, parent = [], start, None
    for turn in turns:
        role = "assistant" if turn.get("role") == "assistant" else "user"
        rid = str(uuid.UUID(int=rng.getrandbits(128)))
        content = turn.get("text", "")
        if role == "assistant":
            message = {
                "role": "assistant",
                "content": [{"type": "text", "text": content}],
            }
        else:
            message = {"role": "user", "content": content}
        record = {
            "type": role,
            "uuid": rid,
            "parentUuid": parent,
            "sessionId": sid,
            "timestamp": t.isoformat().replace("+00:00", "Z"),
            "cwd": "/work",
            "message": message,
        }
        lines.append(json.dumps(record))
        parent = rid
        t += dt.timedelta(seconds=rng.randint(20, 240))
    path.write_text("\n".join(lines) + "\n")


def write_corpus(
    task: dict, decoys: list[dict], out: Path | str, *, seed: int = DEFAULT_SEED
) -> list[str]:
    """Write the corpus under ``out`` and return the decision sessions' ids.

    The ids are for grading only: keep them out of the agent's reach."""

    rng = random.Random(f"{seed}:{task['task_id']}")
    items = [("decoy", d.get("turns", [])) for d in decoys]
    decision = [("decision", c) for c in chats_of(task)]
    n = len(items) + len(decision)
    slots = sorted(
        END - dt.timedelta(minutes=rng.randint(60, 120 * 24 * 60)) for _ in range(n)
    )
    order = list(range(n))
    rng.shuffle(order)
    decision_slots = sorted(order[: len(decision)])
    decoy_slots = order[len(decision) :]
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    decided = []
    pairs = list(zip(decision, decision_slots, strict=True))
    pairs += zip(items, decoy_slots, strict=True)
    for (kind, turns), slot in pairs:
        sid = str(uuid.UUID(int=rng.getrandbits(128)))
        _write_session(rng, out / f"{sid}.jsonl", turns, slots[slot], sid)
        if kind == "decision":
            decided.append(sid)
    return decided


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("task", help="the task's task.json")
    ap.add_argument("out", help="directory for the session files")
    ap.add_argument("--decoys", required=True, help="gen/decoy_conversations.json")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument(
        "--manifest", help="write the decision session ids here (grading only)"
    )
    args = ap.parse_args(argv)
    task = json.loads(Path(args.task).read_text())
    decoys = json.loads(Path(args.decoys).read_text())
    decided = write_corpus(task, decoys, args.out, seed=args.seed)
    if args.manifest:
        payload = {"task_id": task["task_id"], "decision_sessions": decided}
        Path(args.manifest).write_text(json.dumps(payload))
    print(f"{len(decided)} decision + {len(decoys)} decoy sessions -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
