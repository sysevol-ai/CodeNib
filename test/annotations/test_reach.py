# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change says which code it left alone uses what it edited."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codenib.annotations.hunks import all_hunks, parse_patch
from codenib.annotations.reach import changed_lines, reach
from codenib.annotations.uses import Code

PRICING = """def price_of(sku):
    return {"apple": 3}.get(sku, 0)


def discount(total, code):
    if code == "HALF":
        return total / 2
    return total
"""


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    files = {
        "shop/pricing.py": PRICING,
        "shop/checkout.py": "from shop.pricing import discount, price_of\n\n\n"
        "def checkout(items, code=None):\n"
        "    total = sum(price_of(i) for i in items)\n"
        "    return discount(total, code)\n",
        "tests/test_pricing.py": "from shop.pricing import discount\n\n\n"
        'def test_half():\n    assert discount(4, "HALF") == 2\n',
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


def _hunks(root: Path) -> list:
    patch = subprocess.run(
        ["git", "diff"], cwd=root, check=True, capture_output=True, text=True
    ).stdout
    return [
        {"path": h.path, "header": h.header, "lines": h.lines}
        for h in all_hunks(parse_patch(patch))
    ]


def _edit(root: Path, name: str, old: str, new: str) -> None:
    path = root / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_the_places_that_use_an_edited_function(shop):
    _edit(shop, "shop/pricing.py", "total / 2", "round(total / 2, 2)")

    found = reach(shop, _hunks(shop))

    # Its caller first and the test after; price_of() was not edited.
    assert [(p["path"], p["line"], p["in"], p["uses"]) for p in found] == [
        ("shop/checkout.py", 6, "checkout", ["discount"]),
        ("tests/test_pricing.py", 5, "test_half", ["discount"]),
    ]
    assert found[0]["text"] == "return discount(total, code)"


def test_a_caller_changed_too_is_not_listed(shop):
    _edit(shop, "shop/pricing.py", "total / 2", "round(total / 2, 2)")
    _edit(shop, "shop/checkout.py", "return discount(", "return 1 * discount(")

    assert [p["path"] for p in reach(shop, _hunks(shop))] == ["tests/test_pricing.py"]


def test_lines_taken_out_count_where_they_were():
    hunk = {"header": "@@ -5,4 +5,3 @@", "lines": [" a", "-b", " c", " d"]}
    assert changed_lines(hunk) == [6]
    hunk = {"header": "@@ -5,2 +5,3 @@", "lines": [" a", "-b", "+x", "+y"]}
    assert changed_lines(hunk) == [6, 7]


def test_nothing_changed_reaches_nothing(shop):
    assert reach(shop, []) == []


def test_the_graph_is_believed_only_while_it_matches_the_files(shop):
    node = "shop/pricing.py:discount()"
    right = Code(shop, lambda _: [("shop/checkout.py", 6)])
    stale = Code(shop, lambda _: [("shop/checkout.py", 5)])
    none = Code(shop, lambda _: [])

    # A stale one is not asked again: the files' own words are.
    assert right.uses(node) == [("shop/checkout.py", 6)]
    assert ("shop/checkout.py", 5) not in stale.uses(node)
    assert ("shop/checkout.py", 6) in stale.uses(node)
    assert none.uses(node) == []


def test_a_word_of_the_same_spelling_is_not_a_use(shop):
    (shop / "shop" / "banner.tsx").write_text(
        'export function Banner() {\n  return <b>{"a discount today"}</b>;\n}\n'
    )
    (shop / "tests" / "test_other.py").write_text(
        "def test_other():\n    discount, rest = 1, 2\n    assert discount < rest\n"
    )
    subprocess.run(["git", "add", "."], cwd=shop, check=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-qm", "more"], cwd=shop, check=True)
    _edit(shop, "shop/pricing.py", "total / 2", "total / 4")

    paths = [p["path"] for p in reach(shop, _hunks(shop))]

    assert paths == ["shop/checkout.py", "tests/test_pricing.py"]


@pytest.mark.parametrize(
    "name, text",
    [
        ("a.js", 'const { price, discount } = require("./pricing");\n'),
        ("b.js", 'const {\n  price,\n  discount: d,\n} = await import("./pricing");\n'),
        ("c.js", 'const discount = require("./discount");\n'),
        ("d.ts", 'import type { price, discount } from "./pricing";\n'),
        ("e.js", 'const pricing = require("./pricing");\npricing.discount(1);\n'),
        ("f.py", "from shop.pricing import (\n    price,  # (net)\n    discount,\n)\n"),
        ("g.py", "from shop.pricing import price, \\\n    discount\n"),
    ],
)
def test_the_ways_a_file_takes_a_name_from_another(tmp_path, name, text):
    (tmp_path / name).write_text(text)

    assert Code(tmp_path)._brings_in(name, "discount")


@pytest.mark.parametrize(
    "name, text",
    [
        ("a.js", 'const fs = require("fs");\nconst discount = 1;\n'),
        ("b.js", "function f({ discount }) {\n  return discount;\n}\n"),
        ("c.py", "import os\n\n\ndef f(discount):\n    return discount\n"),
    ],
)
def test_a_name_of_its_own_is_not_taken_from_another(tmp_path, name, text):
    (tmp_path / name).write_text(text)

    assert not Code(tmp_path)._brings_in(name, "discount")
