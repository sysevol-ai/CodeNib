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
    said = "names discount, which this change took away"
    assert [(d["path"], d["broken"]) for d in found] == [
        ("README.md", [{"text": "discount", "line": 3, "reason": said}])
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


SEARCH = """def search(query, limit=10, *, exact=False):
    return query


class Shop:
    def __init__(self, path, cache=True):
        self.path = path

    def find(self, sku, depth=1):
        return sku
"""
#: The same code with ``limit``, ``cache`` and ``depth`` renamed or removed.
NEW_SEARCH = (
    SEARCH.replace("limit=10", "top=10")
    .replace("path, cache=True", "path")
    .replace("sku, depth=1", "sku")
)
GUIDE = """# Search

```python
from shop.search import Shop, search

search("tea", limit=3)
shop = Shop("x", cache=False)
shop.find(
    "a",
    depth=2,
)
```

Call `search("tea", exact=True, limit=1)`.
"""


def _changed(tmp_path: Path, files: dict, edits: dict) -> list:
    """What is found after ``edits`` (path to new text, None to delete)."""

    before = _repo(tmp_path / "before", files)
    after = tmp_path / "after"
    shutil.copytree(before, after)
    for path, text in edits.items():
        if text is None:
            (after / path).unlink()
        else:
            (after / path).parent.mkdir(parents=True, exist_ok=True)
            (after / path).write_text(text)
    hunks = [{"path": path, "lines": []} for path in edits]
    return [
        (doc["path"], b["line"], b["text"], b["reason"])
        for doc in left_behind(before, after, hunks)
        for b in doc["broken"]
    ]


def _passes(arg: str, name: str) -> str:
    return f"passes {arg}= to {name}(), which no longer takes it"


def test_a_call_with_an_argument_that_is_gone_is_reported(tmp_path):
    found = _changed(
        tmp_path,
        {"shop/search.py": SEARCH, "docs/guide.md": GUIDE},
        {"shop/search.py": NEW_SEARCH},
    )

    assert sorted(found, key=lambda f: f[1]) == [
        ("docs/guide.md", 6, "limit=", _passes("limit", "search")),
        ("docs/guide.md", 7, "cache=", _passes("cache", "Shop")),
        ("docs/guide.md", 10, "depth=", _passes("depth", "find")),
    ]


def test_arguments_are_read_in_console_examples_and_rst(tmp_path):
    console = "```pycon\n>>> import shop\n>>> shop.search.search(1, limit=2)\n```\n"
    rst = "Use\n\n.. code-block:: python\n\n   search(1, limit=2)\n"
    found = _changed(
        tmp_path,
        {"shop/search.py": SEARCH, "README.md": console, "docs/use.rst": rst},
        {"shop/search.py": NEW_SEARCH},
    )

    assert sorted((path, line) for path, line, _, _ in found) == [
        ("README.md", 3),
        ("docs/use.rst", 5),
    ]


@pytest.mark.parametrize(
    "new",
    [
        SEARCH.replace("query, limit=10", "query, limit=20"),  # still there
        SEARCH.replace("limit=10, *, exact=False", "**options"),
        SEARCH.replace("limit=10", "top=10") + "\n\ndef search():\n    pass\n",
        "import functools\n\n@wrapped\n" + SEARCH.replace("limit=10", "top=10"),
        SEARCH.replace("limit=10", "top=10") + "\nfrom requests import search\n",
    ],
    ids=["kept", "kwargs", "same name", "decorated", "also another library's"],
)
def test_an_argument_that_may_still_be_taken_is_not_reported(tmp_path, new):
    doc = "`search(1, limit=2)`\n"
    assert not _changed(
        tmp_path, {"shop/search.py": SEARCH, "README.md": doc}, {"shop/search.py": new}
    )


@pytest.mark.parametrize(
    "doc",
    [
        "`es.search(q, limit=2)`",  # a method of who knows what
        "`client.find('a', depth=2)`",
        "`requests.Shop.find(s, 'a', depth=2)`",
        "```python\nfrom elsewhere import search\nsearch(1, limit=2)\n```",
        "```python\ndef search(q, limit=1):\n    pass\n\nsearch(1, limit=2)\n```",
        "```js\nsearch(q, limit=2)\n```",
        "`search(q, **{'limit': 2})`",
        "```python\ndef run(search):\n    search(1, limit=2)\n```",
    ],
)
def test_a_call_that_may_be_of_something_else_is_not_reported(tmp_path, doc):
    assert not _changed(
        tmp_path,
        {"shop/search.py": SEARCH, "README.md": doc + "\n"},
        {"shop/search.py": NEW_SEARCH},
    )


CLI = """import argparse

import click

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int)
parser.add_argument("--color", action=argparse.BooleanOptionalAction)
parser.add_argument("--host")


@click.command()
@click.option("--shout/--whisper")
def main(shout):
    pass
"""
NEW_CLI = 'import argparse\n\nargparse.ArgumentParser().add_argument("--host")\n'
USAGE = """# Run

```bash
$ python tools/serve.py --port 80 --host here  # start
uv run shop --shout \\
    --no-color
pip install shop --port 1
```

| Option | |
| --- | --- |
| `--whisper` | quietly |
"""
PYPROJECT = '[project.scripts]\nshop = "tools.serve:main"\n'


def _shows(option: str) -> str:
    return f"shows {option}, which is no longer an option"


def test_an_option_no_program_defines_any_more_is_reported(tmp_path):
    found = _changed(
        tmp_path,
        {"tools/serve.py": CLI, "README.md": USAGE, "pyproject.toml": PYPROJECT},
        {"tools/serve.py": NEW_CLI},
    )

    assert sorted(found, key=lambda f: (f[1], f[2])) == [
        ("README.md", line, option, _shows(option))
        for line, option in [
            (4, "--port"),
            (5, "--shout"),
            (6, "--no-color"),
            (12, "--whisper"),
        ]
    ]


@pytest.mark.parametrize(
    "other",
    [
        {"tools/other.py": 'p.add_argument("-p", "--port")\n'},
        {"tools/other.py": 'FLAGS = ["--port"]\n'},
        {"tools/other.py": 'p.add_argument("--port-number")\n'},  # abbreviated
        {"tools/other.py": 'p.add_argument(f"--{name}")\n'},
        {"tools/other.py": 'p.add_argument("--po" + rest)\n'},
        {"run.sh": 'case "$1" in --port) shift ;; esac\n'},
        {"tools/other.py": "import typer\n\ndef main(port: int = 1):\n    pass\n"},
    ],
)
def test_an_option_still_defined_somewhere_is_not_reported(tmp_path, other):
    doc = "```sh\npython tools/serve.py --port 80\n```\n"
    assert not _changed(
        tmp_path,
        {"tools/serve.py": CLI, "README.md": doc},
        {"tools/serve.py": NEW_CLI, **other},
    )


@pytest.mark.parametrize(
    "doc",
    [
        "```sh\npip install x --port 1\n```",
        "```sh\npython other/serve.py --port 1\n```",
        "Pass `--port` to it.",  # the document never says to what
        "```sh\npython tools/serve.py\nssh --port 2\n```\n`--port`",
        "```sh\npython tools/serve.py --port-file p\n```",
        "The --port flag of `tools/serve.py`.",  # not shown as code
    ],
)
def test_an_option_that_may_be_another_programs_is_not_reported(tmp_path, doc):
    assert not _changed(
        tmp_path,
        {"tools/serve.py": CLI, "README.md": doc + "\n"},
        {"tools/serve.py": NEW_CLI},
    )


def test_a_deleted_program_s_options_are_reported_but_not_in_a_changelog(tmp_path):
    doc = "```sh\npython tools/serve.py --port 1\n```\n"
    found = _changed(
        tmp_path,
        {"tools/serve.py": CLI, "README.md": doc, "CHANGELOG.md": doc},
        {"tools/serve.py": None},
    )

    assert {(path, text) for path, _, text, _ in found} == {("README.md", "--port")}


def test_documents_past_the_first_sixty_are_read_too(tmp_path):
    files = {f"docs/page{n:02}.md": "Nothing here.\n" for n in range(70)}
    files["docs/zz.md"] = "`search(1, limit=2)`\n"

    found = _changed(
        tmp_path,
        {"shop/search.py": SEARCH, **files},
        {"shop/search.py": NEW_SEARCH},
    )

    assert [(path, text) for path, _, text, _ in found] == [("docs/zz.md", "limit=")]
