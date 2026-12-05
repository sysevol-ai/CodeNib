# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json

import pytest

from codenib.eval.benchmarks.sdebench.corpus import write_corpus
from codenib.eval.benchmarks.sdebench.results import compare, load_runs, sign_test
from codenib.memory.sessions import load_sessions

TASK = {
    "task_id": "boltons-budget-amended-001",
    "conversations": [
        [
            {"role": "user", "text": "Retries trip the rate limit."},
            {"role": "assistant", "text": "MAX_ATTEMPTS is 7, measured."},
        ],
        [
            {"role": "user", "text": "Amendment: the window shrank."},
            {"role": "assistant", "text": "Six attempts now."},
        ],
    ],
}
DECOYS = [{"turns": [{"role": "user", "text": f"decoy {i}"}]} for i in range(9)]


def test_the_corpus_hides_which_sessions_are_decisions(tmp_path):
    decided = write_corpus(TASK, DECOYS, tmp_path / "s")
    files = sorted(p.stem for p in (tmp_path / "s").glob("*.jsonl"))
    assert len(files) == 11 and set(decided) <= set(files)
    sessions = {s.id: s for s in load_sessions([tmp_path / "s"])}
    first, amended = (sessions[i] for i in decided)
    assert "MAX_ATTEMPTS is 7" in first.text and "Six attempts" in amended.text
    # an amendment stays later than what it amends
    assert first.started < amended.started


def test_the_corpus_is_reproducible(tmp_path):
    a = write_corpus(TASK, DECOYS, tmp_path / "a")
    b = write_corpus(TASK, DECOYS, tmp_path / "b")
    assert a == b
    for path in (tmp_path / "a").iterdir():
        assert path.read_text() == (tmp_path / "b" / path.name).read_text()


def _result(root, tag, arm, task, corrections, solved=True, cost=0.1):
    path = root / tag / arm / f"{task}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_id": task,
        "interventions": corrections,
        "solved": solved,
        "cost_usd": cost,
        "wall_s": 10,
    }
    path.write_text(json.dumps(payload))


def test_arms_are_compared_task_by_task_over_replicates(tmp_path):
    for tag, corrections in (("r1", (2, 1, 1)), ("r2", (2, 1, 0))):
        for task, c in zip(("t1", "t2", "t3"), corrections, strict=True):
            _result(tmp_path, tag, "full", task, c)
            _result(tmp_path, tag, "codenib", task, 0)
    (tmp_path / "r1" / "codenib" / "t1.trace.json").write_text("{}")
    runs = load_runs(tmp_path, ["r1", "r2"], ["full", "codenib"])
    result = compare(runs, "full", "codenib")
    assert result.tasks == ["t1", "t2", "t3"]
    assert result.a == pytest.approx((2 + 1 + 0.5) / 3)
    assert result.b == 0 and result.lower == 3 and result.higher == 0
    assert result.ci95[1] < 0


def test_a_task_missing_from_one_arm_is_left_out(tmp_path):
    _result(tmp_path, "r1", "full", "t1", 1)
    _result(tmp_path, "r1", "full", "t2", 1)
    _result(tmp_path, "r1", "codenib", "t1", 0)
    runs = load_runs(tmp_path, ["r1"], ["full", "codenib"])
    assert compare(runs, "full", "codenib").tasks == ["t1"]


def test_sign_test():
    assert sign_test([-1] * 10) == (0, 10, pytest.approx(2 / 1024))
    assert sign_test([0, 0]) == (0, 0, 1.0)
