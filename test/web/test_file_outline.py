# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A file's outline lists its types and functions as an editor does."""

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app
import codenib.web.file_outline as outline
from codenib.web.file_outline import file_outline


def _rows(path, text):
    """Each item as ``indent head name``, and nothing else."""

    items = file_outline(path, text)
    assert items is not None
    return ["  " * i.depth + " ".join(filter(None, [i.head, i.name])) for i in items]


def test_python_lists_what_is_nested_with_its_lines():
    text = (
        "import os\n"
        "\n"
        "@dataclass(frozen=True)\n"
        "class Run(Base):\n"
        "    @property\n"
        "    def name(self):\n"
        "        return 1\n"
        "\n"
        "    async def go(self):\n"
        "        def inner():\n"
        "            pass\n"
        "        return inner\n"
        "\n"
        "if os:\n"
        "    def late(): ...\n"
    )
    assert _rows("a.py", text) == [
        "class Run",
        "  def name",
        "  async def go",
        "    def inner",
        "def late",
    ]
    run, name, go, *_ = file_outline("a.py", text)
    # The line of the name, from one; a decorator above it does not count.
    assert (run.line, run.end_line, run.kind) == (4, 12, "type")
    assert (name.line, name.end_line, name.kind) == (6, 7, "function")
    assert (go.line, go.end_line) == (9, 12)


@pytest.mark.parametrize(
    "path, text, rows",
    [
        (
            "a.tsx",
            "export interface Props { a(): void }\n"
            "const LIMIT = 3;\n"
            "export function View({ a }: Props) {\n"
            "  const n = 1;\n"
            "  const pick = () => n;\n"
            "  return <p onClick={() => { const x = 1; }}>{n}</p>;\n"
            "}\n"
            "const Fast = memo(function Fast() { const hidden = 1; });\n"
            "class Box { private async open() {} }\n",
            [
                "interface Props",
                "const LIMIT",
                "function View",
                "  const pick",
                "const Fast",
                "class Box",
                "  private async open",
            ],
        ),
        (
            "a.go",
            "package a\ntype T struct{}\ntype (\n A int\n B int\n)\n"
            "func (t *T) Run() {}\n",
            ["type T", "type A", "type B", "func (t *T) Run"],
        ),
        (
            "a.rs",
            "impl<T> Tr for S<T> {\n #[inline]\n pub async fn f(&self) {}\n}\n"
            "mod other;\nconst N: u8 = 1;\nfn g() { const M: u8 = 2; }\n",
            ["impl Tr for S<T>", "  pub async fn f", "const N", "fn g"],
        ),
        (
            "a.c",
            "typedef struct { int a; } Td;\nstatic int *run(int a) {\n"
            "  Lock guard(a);\n  return 0;\n}\nstruct S s;\nint decl(int);\n",
            ["typedef struct Td", "static int * run", "int decl"],
        ),
        (
            "A.java",
            "@Deprecated public class C {\n @Override public int m() { return 1; }\n}\n",
            ["public class C", "  public int m"],
        ),
        (
            "a.kt",
            "class Foo(val x: Int) {\n fun bar() = 1\n}\ninterface I\n",
            ["class Foo", "  fun bar", "interface I"],
        ),
        ("a.rb", "class C\n def self.y; end\nend\n", ["class C", "  def self. y"]),
        (
            "a.lua",
            "function M.b() end\nM.d = function() end\n",
            ["function M.b", "M.d"],
        ),
    ],
)
def test_other_languages(path, text, rows):
    assert _rows(path, text) == rows


def test_broken_code_still_lists_what_can_be_read():
    assert "def ok" in _rows("a.py", "def ok():\n    pass\n\ndef broken(:\n")


def test_a_language_without_an_outline_and_a_missing_grammar(monkeypatch):
    assert file_outline("notes.txt", "def x(): pass") is None
    assert file_outline("README.md", "# Title") is None

    def missing(name):
        raise RuntimeError(f"{name} not found")

    monkeypatch.setattr(
        outline.BaseCodeChunker, "_get_tree_sitter_language", staticmethod(missing)
    )
    assert file_outline("a.py", "def x(): pass") is None


def test_the_route_reads_the_file_or_the_text_being_edited(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def saved(): pass\n")
    (repo / "a.txt").write_text("words\n")

    class Here:
        folder = repo
        commit = ""

    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_place", lambda repo_id, at="": Here())
    client = TestClient(web_app.app)

    def ask(**body):
        return client.post("/api/repos/r/files/outline", json=body)

    got = ask(path="a.py").json()
    assert got == {
        "available": True,
        "items": [
            {
                "head": "def",
                "name": "saved",
                "kind": "function",
                "depth": 0,
                "line": 1,
                "end_line": 1,
            }
        ],
    }
    typed = ask(path="a.py", text="x = 1\ndef typed(): pass\n").json()["items"]
    assert [(i["name"], i["line"]) for i in typed] == [("typed", 2)]
    assert ask(path="a.py", text="").json() == {"available": True, "items": []}
    assert ask(path="a.txt").json() == {"available": False, "items": []}
    assert ask(path="gone.py").status_code == 400
    assert ask(path="../out.py").status_code == 400
