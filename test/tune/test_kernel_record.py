# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a record from outside has to be before the window draws it."""

import copy
import json

import pytest

from codenib.tune import record

RECORD = {
    "schema": 1,
    "title": "Row softmax",
    "state": "running",
    "total": 2,
    "kernel": {"function": "softmax_rows", "path": "kernels/softmax.cu"},
    "chips": [
        {
            "id": "cuda",
            "name": "H100 PCIe",
            "machine": "gpu-box",
            "how": "Each version beside the reference, in turns, on a GPU of its own",
            "baseline": "the reference",
            "before": 1.84,
            "input": "rows 4,096 · n 8,192",
        }
    ],
    "versions": [
        {
            "id": "p1",
            "title": "One pass over each row",
            "why": "The maximum and the sum were two passes over the same row",
            "by": "agent-2",
            "path": "kernels/softmax.cu",
            "diff": "@@ -1 +1 @@\n-a\n+b\n",
            "on": {
                "cuda": {
                    "state": "timed",
                    "verdict": "faster",
                    "saved": 0.31,
                    "ms": 1.27,
                    "evidence": "job-7f3a",
                    "at": [{"at": "n 1,023", "verdict": "same", "saved": 0.01}],
                }
            },
        },
        {
            "id": "p2",
            "parent": "p1",
            "title": "Shared memory for the row",
            "why": "",
            "path": "kernels/softmax.cu",
            "diff": "",
            "on": {
                "cuda": {
                    "state": "failed",
                    "stage": "build",
                    "note": 'softmax.cu(12): error: identifier "smem" is undefined',
                    "evidence": "job-7f3b",
                }
            },
        },
    ],
    "best": "p1",
}


def changed(path, value):
    """The record with one thing in it replaced."""

    data = copy.deepcopy(RECORD)
    at = data
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return data


def test_a_record_a_service_may_send_is_kept_as_it_is():
    assert record.check(copy.deepcopy(RECORD)) == RECORD


def test_what_it_does_not_name_is_dropped():
    data = changed(["versions", 0, "on", "cuda", "html"], "<script>")
    data["source"] = {"service": "somebody else"}
    data["chips"][0]["colour"] = "red"
    assert record.check(data) == RECORD


@pytest.mark.parametrize(
    "path, value, says",
    [
        (["schema"], 2, "schema 2"),
        (["chips"], [], "names no chip"),
        (["kernel", "path"], "../../etc/passwd", "not a file of the repository"),
        (["versions", 0, "path"], "/etc/passwd", "not a file of the repository"),
        (["versions", 0, "path"], "C:\\kernel.cu", "not a file of the repository"),
        (["versions", 1, "id"], "p1", "Two versions have one name"),
        (["versions", 0, "id"], "0", "named 0"),
        (["versions", 0, "on"], {"metal": {"state": "none"}}, "no chip of this"),
        (["versions", 0, "on", "cuda", "saved"], 1.0, "nothing saves all"),
        (["versions", 0, "on", "cuda", "saved"], None, "does not say what it saves"),
        (["versions", 0, "on", "cuda", "ms"], 0, "is 0 ms"),
        (["versions", 0, "on", "cuda", "state"], "great", "not one of"),
        (["versions", 0, "on", "cuda", "verdict"], "best", "not one of"),
        (["chips", 0, "before"], float("nan"), "is nan"),
        (["chips", 0, "before"], "1.84", "not a number"),
        (["chips", 0, "before"], True, "not a number"),
        (["versions", 0, "diff"], "x" * (record.MOST_DIFF + 1), "characters long"),
        (["versions"], [RECORD["versions"][0]] * 401, "more than 400"),
    ],
)
def test_a_record_is_refused_in_words(path, value, says):
    with pytest.raises(record.RecordError, match=says):
        record.check(changed(path, value))


def test_nothing_is_timed_on_a_chip_whose_baseline_has_no_time():
    # Every time the window shows is a share of the baseline's.
    begun = copy.deepcopy(RECORD)
    del begun["chips"][0]["before"]
    with pytest.raises(record.RecordError, match="says no time for what it was"):
        record.check(begun)
    # A search in its first minutes is a record: nothing has a time yet.
    begun["versions"][0]["on"]["cuda"] = {"state": "measuring"}
    assert "before" not in record.check(begun)["chips"][0]


def test_long_words_are_cut_and_not_refused():
    said = record.check(changed(["versions", 0, "why"], "w" * 5000))
    assert len(said["versions"][0]["why"]) == 2000


def test_a_record_survives_being_sent():
    # What check returns is what the window gets: plain JSON.
    assert json.loads(json.dumps(record.check(copy.deepcopy(RECORD)))) == RECORD


def test_the_searches_of_a_service_are_listed():
    told = {
        "schema": 1,
        "searches": [
            {"id": "s-1", "title": "Row softmax", "state": "running"},
            {"id": "s-2"},
        ],
    }
    assert record.listed(told) == [
        {"id": "s-1", "title": "Row softmax", "state": "running"},
        {"id": "s-2", "title": "s-2", "state": "ended"},
    ]
    with pytest.raises(record.RecordError, match="schema None"):
        record.listed({"searches": []})
    with pytest.raises(record.RecordError, match="not a name"):
        record.listed({"schema": 1, "searches": [{"id": "../x"}]})
