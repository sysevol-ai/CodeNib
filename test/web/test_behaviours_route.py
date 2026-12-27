# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change told as behaviours: what is looked up and counted, not believed."""

from __future__ import annotations

from pathlib import Path

import pytest

from codenib.web import behaviours
from codenib.web.replay import shape


def hunk(name: str, path: str, header: str, *lines: str) -> dict:
    return {
        "id": name,
        "path": path,
        "header": header,
        "lines": list(lines),
        "added": sum(line[0] == "+" for line in lines),
        "deleted": sum(line[0] == "-" for line in lines),
    }


CODE = hunk("h1", "shop/pay.py", "@@ -1,2 +1,3 @@", " a", "-b", "+B", "+c")
TEST = hunk("h2", "test/test_pay.py", "@@ -0,0 +1 @@", "+assert True")
OTHER = hunk("h3", "shop/tax.py", "@@ -4 +4 @@", "-4", "+5")


def told(**item) -> dict:
    usual = {"now": "It pays.", "before": "", "kind": "new", "try": ""}
    return {**usual, "asked": True, "parts": [1], **item}


def test_parts_are_looked_up_and_what_no_behaviour_names_is_said() -> None:
    answer = {
        "behaviours": [
            told(parts=[1, 2, 2, 9]),
            told(now="Points nowhere.", parts=[12]),
            told(now="  ", parts=[1]),
        ]
    }
    found = behaviours.checked(answer, [CODE, TEST, OTHER], {})

    assert [b["hunks"] for b in found["behaviours"]] == [["h1", "h2"]]
    assert found["behaviours"][0]["tested"] is True
    assert found["behaviours"][0]["lines"] == 4
    assert found["missed"] == ["h3"]


def test_only_what_can_be_noticed_is_marked_as_not_asked_for() -> None:
    answer = {
        "behaviours": [
            told(asked=False, kind="changed"),
            told(asked=False, kind="inside", parts=[3]),
        ]
    }
    found = behaviours.checked(answer, [CODE, TEST, OTHER], {})
    assert [b["asked"] for b in found["behaviours"]] == [False, True]


def test_an_answer_that_names_nothing_is_a_failure() -> None:
    with pytest.raises(ValueError):
        behaviours.checked({"behaviours": []}, [CODE], {})


def test_code_is_read_before_tests_and_what_is_cut_is_counted(monkeypatch) -> None:
    monkeypatch.setattr(behaviours, "MAX_DIFF", 12)
    text, unread = behaviours.question("Take cards", [TEST, CODE])

    assert "Take cards" in text
    # Numbered as the change has them, in the order they matter.
    assert text.index("[part 2] shop/pay.py") < text.index("[part 1] test/")
    assert unread == {"h2": 1}
    assert "+c" in text and "assert True" not in text


def test_the_field_has_the_written_lines_and_whose_they_are(tmp_path: Path) -> None:
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "pay.py").write_text("a\nB\n  cc\nend\n")
    field = behaviours.field(tmp_path, [CODE, OTHER])

    pay, tax = field["files"]
    assert pay["marks"] == [[2, 3, "h1"]]
    assert pay["before"] == shape("a") + shape("end")
    assert field["steps"][0]["changes"][0] == [0, [[1, 0, shape("B") + shape("  cc")]]]
    # A file the change deleted has no lines to draw.
    assert (tax["before"], tax["marks"]) == ("", [])
