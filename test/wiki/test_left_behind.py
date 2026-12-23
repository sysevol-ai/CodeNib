# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a change is reported to have left wrong in the documents."""

import shutil
import subprocess
from pathlib import Path

import pytest

from codenib.wiki.left_behind import left_behind, removed_names

README = """# Shop

`discount()` takes a code. `price_of()` gives a price.
See [the prices](shop/pricing.py) and `shop/pricing.py`.
"""
CODE = "def price_of(sku):\n    return 1\n\n\ndef discount(total):\n    return total\n"


def _repo(root: Path, files: dict) -> Path:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


@pytest.fixture
def shop(tmp_path):
    before = _repo(
        tmp_path / "before",
        {
            "README.md": README,
            "docs/changelog.md": "# Changes\n\nAdded `discount()`.\n",
            "shop/pricing.py": CODE,
        },
    )
    after = tmp_path / "after"
    shutil.copytree(before, after)
    return before, after


def _renamed(old: str, new: str) -> list:
    return [
        {"path": "shop/pricing.py", "lines": [f"-def {old}(a):", f"+def {new}(a):"]}
    ]


def test_a_renamed_function_is_reported_where_a_document_still_names_it(shop):
    before, after = shop
    code = after / "shop/pricing.py"
    code.write_text(CODE.replace("discount", "reduce_total"))

    found = left_behind(before, after, _renamed("discount", "reduce_total"))

    # The changelog says what was, and stays right.
    assert [(d["path"], d["broken"]) for d in found] == [
        ("README.md", [{"text": "discount", "line": 3}])
    ]


def test_a_name_the_code_still_says_is_not_reported(shop):
    before, after = shop
    (after / "shop/pricing.py").write_text(CODE.replace("discount", "reduce_total"))
    (after / "shop/old.py").write_text("discount = None  # kept for callers\n")

    assert left_behind(before, after, _renamed("discount", "reduce_total")) == []


def test_a_moved_file_is_reported_and_what_was_broken_before_is_not(shop):
    before, after = shop
    for root in shop:
        text = README + "\n[gone long ago](shop/never.py)\n"
        (root / "README.md").write_text(text)
    (after / "shop/pricing.py").rename(after / "shop/prices.py")
    subprocess.run(["git", "add", "-A"], cwd=after, check=True)

    found = left_behind(before, after, [])

    said = " ".join(b["text"] for d in found for b in d["broken"])
    assert "shop/pricing.py" in said and "never" not in said


def test_removed_names_reads_definitions_in_several_languages():
    lines = [
        "-export async function loadAll() {",
        "-pub(crate) fn parse_it(x: u8) {}",
        "-func (s *Server) Handle(w W) {",
        "-class Kept:",
        "+class Kept(Base):",
        "-    return total",
        " def context_line():",
    ]
    assert removed_names([{"lines": lines}]) == ["loadAll", "parse_it", "Handle"]
