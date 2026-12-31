# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A thread gets a name of its own only when its first words do not serve."""

from __future__ import annotations

from pathlib import Path

import pytest

from codenib.annotations import titles
from codenib.annotations.model import AnnotationStore
from codenib.annotations.tasks import TaskStore


def thread(repo: Path, text: str) -> str:
    note = AnnotationStore(repo).create(kind="question", text=text, on={})
    return TaskStore(repo).create(kind="question", inputs=[note.id]).id


@pytest.mark.parametrize(
    "line, others, why",
    [
        ("Add SPRING", [], ""),
        ("Add SPRING", ["add spring"], "same"),
        ("x" * (titles.LONG + 1), [], "long"),
        ("/goal every test passes and the totals agree with the till", [], ""),
        ("", [""], ""),
    ],
)
def test_only_a_long_or_repeated_first_line_wants_a_name(line, others, why):
    assert titles.wanted(line, others) == why


@pytest.mark.parametrize(
    "answer, title",
    [
        ({"title": ' "Spring sale code". '}, "Spring sale code"),
        ({"title": ""}, ""),
        ({"title": "word " * 12}, ""),
        ({"title": "x" * 80}, ""),
        ({"name": "Spring"}, ""),
        ("Spring", ""),
    ],
)
def test_an_answer_that_is_not_a_name_is_left_out(answer, title):
    assert titles.cleaned(answer) == title


def test_a_short_first_line_is_never_asked_about(tmp_path: Path):
    task = thread(tmp_path, "Add SPRING for the sale")
    asked = []
    assert titles.name(tmp_path, task, ask=lambda *a: asked.append(a) or {}) == ""
    assert asked == [] and TaskStore(tmp_path).get(task).title == ""


def test_a_long_request_is_named_once(tmp_path: Path):
    words = "Write down where prices and coupons live, for people who join later"
    task = thread(tmp_path, words + "\nand for the ones at the till.")
    asked = []

    def ask(agent: str, prompt: str) -> dict:
        asked.append((agent, prompt))
        return {"title": "Document prices and coupons"}

    assert titles.name(tmp_path, task, ask=ask) == "Document prices and coupons"
    assert TaskStore(tmp_path).get(task).title == "Document prices and coupons"
    assert asked[0][0] == "claude-code" and "at the till" in asked[0][1]
    # Named already: the agent is not asked again.
    assert titles.name(tmp_path, task, ask=ask) == "" and len(asked) == 1


def test_the_same_first_words_are_told_apart_by_the_rest(tmp_path: Path):
    thread(tmp_path, "Please add SUMMER too")
    second = thread(tmp_path, "Please add SUMMER too\nand say so in the README")
    prompts = []

    def ask(agent: str, prompt: str) -> dict:
        prompts.append(prompt)
        return {"title": "SUMMER code and README note"}

    assert titles.name(tmp_path, second, ask=ask) == "SUMMER code and README note"
    assert "Another thread begins with the same words" in prompts[0]


def test_no_usable_answer_leaves_the_first_words(tmp_path: Path):
    line = "Please make the checkout total agree with the till in every currency"
    task = thread(tmp_path, line)
    assert titles.name(tmp_path, task, ask=lambda *a: {"title": line}) == ""
    assert titles.name(tmp_path, task, ask=lambda *a: {}) == ""
    assert TaskStore(tmp_path).get(task).title == ""


def test_the_switch_turns_naming_off(tmp_path: Path, monkeypatch):
    task = thread(tmp_path, "x" * 80)
    called = []
    monkeypatch.setattr(titles, "name", lambda *a, **k: called.append(a))
    monkeypatch.setenv(titles.SWITCH, "0")
    titles.name_later(tmp_path, task)
    assert called == []
