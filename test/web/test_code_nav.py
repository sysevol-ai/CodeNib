# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Going to a definition, and finding uses, in the code that is shown."""

import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.annotations.places import resolve
from codenib.scip_interface.lsp_occurrence_index import (
    SCIPOccurrence,
    SCIPOccurrenceIndex,
)
from codenib.web import code_nav

PRICING = 'def price_of(sku):\n    """The price of one item."""\n    return sku\n'
CHECKOUT = "from pricing import price_of\n\n\ndef pay(sku):\n    return price_of(sku)\n"
PRICE = "scip-python python shop 1 pricing/price_of()."
PAY = "scip-python python shop 1 checkout/pay()."


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def _at(file, line, start, word, symbol, role=8):
    return SCIPOccurrence(file, line, start, line, start + len(word), symbol, role)


def _index():
    return SCIPOccurrenceIndex(
        [
            _at("pricing.py", 0, 4, "price_of", PRICE, 1),
            _at("pricing.py", 0, 13, "sku", "local 0", 1),
            _at("pricing.py", 2, 11, "sku", "local 0"),
            _at("checkout.py", 0, 20, "price_of", PRICE),
            _at("checkout.py", 3, 4, "pay", PAY, 1),
            _at("checkout.py", 4, 11, "price_of", PRICE),
            # Defined outside the repository: it leads nowhere.
            _at("checkout.py", 4, 20, "sku", "scip-python python other 1 x/y."),
        ]
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "pricing.py").write_text(PRICING)
    (root / "checkout.py").write_text(CHECKOUT)
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "first")
    return root


@pytest.fixture
def snapshot(repo):
    texts = {"pricing.py": PRICING, "checkout.py": CHECKOUT}
    digests = {p: code_nav._sha(t.encode()) for p, t in texts.items()}
    return code_nav.Snapshot(_index(), digests, texts.get)


def test_a_name_leads_to_its_definition_and_uses(repo, snapshot):
    view = code_nav.View(snapshot, resolve(repo))
    assert view.exact("checkout.py")
    found = view.lookup("checkout.py", 5, 13)
    assert (found["name"], found["kind"], found["precision"]) == (
        "price_of",
        "function",
        "exact",
    )
    [defined] = found["definitions"]
    assert (defined["file"], defined["line"]) == ("pricing.py", 1)
    assert defined["code"] == "def price_of(sku):"
    assert defined["doc"] == "The price of one item."
    assert found["references"]["total"] == 3
    here, there = found["references"]["files"]
    assert (here["file"], [u["line"] for u in here["lines"]]) == ("checkout.py", [1, 5])
    assert there["lines"][0]["definition"] is True
    assert view.lookup("checkout.py", 5, 21) is None


def test_only_names_that_lead_somewhere_are_listed(repo, snapshot):
    view = code_nav.View(snapshot, resolve(repo))
    assert view.spans("checkout.py") == [
        [1, 20, 28, 0, "function"],
        [4, 4, 7, 1, "function"],
        [5, 11, 19, 0, "function"],
    ]
    # What each is, for its colour; a function's own names are only "local".
    assert {tuple(row[3:]) for row in view.spans("pricing.py")} == {
        (1, "function"),
        (1, "local"),
        (0, "local"),
    }
    # A local name is its own file's: another file's "local 0" is not it.
    assert view.lookup("pricing.py", 3, 12)["references"]["total"] == 2


def test_lines_that_moved_in_a_worktree_keep_their_answers(repo, snapshot, tmp_path):
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    (tree / "pricing.py").write_text("# one\n# two\n" + PRICING)
    (tree / "checkout.py").write_text(
        CHECKOUT.replace(
            "    return price_of(sku)", "    x = 1\n    return price_of(sku)"
        )
    )
    view = code_nav.View(snapshot, resolve(repo, str(tree)))
    assert not view.exact("pricing.py")
    found = view.lookup("checkout.py", 6, 13)
    assert found["definitions"][0]["line"] == 3
    assert view.lookup("checkout.py", 5, 4) is None
    # The same question in the Wiki's own checkout.
    own = code_nav.View(snapshot, resolve(repo))
    assert own.lookup("checkout.py", 5, 13)["definitions"][0]["line"] == 1


def test_a_branch_is_read_from_git(repo, snapshot):
    _git(repo, "checkout", "-q", "-b", "parked")
    (repo / "pricing.py").write_text("# one\n" + PRICING)
    _git(repo, "commit", "-qam", "Park it")
    _git(repo, "checkout", "-q", "main")
    view = code_nav.View(snapshot, resolve(repo, "branch:parked"))
    found = view.lookup("checkout.py", 5, 13)
    assert found["definitions"][0]["line"] == 2
    assert found["references"]["total"] == 3


def test_text_the_index_cannot_vouch_for_is_not_guessed(repo, snapshot):
    (repo / "checkout.py").write_text("price_of = 3\n")
    unknown = code_nav.Snapshot(snapshot.index, snapshot.digests, lambda path: None)
    view = code_nav.View(unknown, resolve(repo))
    assert view.spans("checkout.py") == []
    assert view.lookup("checkout.py", 1, 2) is None


def test_columns_are_the_browsers(repo):
    line = 'say("价格", price_of)'
    start = len(line[: line.index("price_of")].encode())
    (repo / "note.py").write_text(line + "\n")
    index = SCIPOccurrenceIndex(
        [
            _at("pricing.py", 0, 4, "price_of", PRICE, 1),
            SCIPOccurrence("note.py", 0, start, 0, start + 8, PRICE, 8),
        ]
    )
    digests = {p: code_nav._sha((repo / p).read_bytes()) for p in index._by_file}
    view = code_nav.View(
        code_nav.Snapshot(index, digests, lambda path: None), resolve(repo)
    )
    column = line.index("price_of")
    assert view.spans("note.py") == [[1, column, column + 8, 0, "function"]]
    assert view.lookup("note.py", 1, column)["word"] == "price_of"


def test_a_language_with_no_index_is_matched_by_name(repo):
    (repo / "ui").mkdir()
    (repo / "ui" / "sum.ts").write_text("export function total(xs) {\n}\n")
    (repo / "ui" / "cart.ts").write_text(
        'import { total } from "./sum";\nif (total([1])) {\n}\n'
    )
    (repo / "notes.md").write_text("function total is in ui\n")
    place = resolve(repo)
    found = code_nav.by_name(place, "ui/cart.ts", "total")
    assert found["precision"] == "name"
    assert [(d["file"], d["line"]) for d in found["definitions"]] == [("ui/sum.ts", 1)]
    assert found["references"]["total"] == 3
    assert code_nav.by_name(place, "ui/cart.ts", "return") is None
    assert code_nav.by_name(place, "notes.md", "total") is None
    assert code_nav.by_name(place, "ui/cart.ts", "--help") is None


@pytest.mark.parametrize(
    "line, word",
    [
        ("pub async fn run(x: u8) -> Result<()> {", "run"),
        ("impl Store {}\nstruct Store;", "Store"),
        ("func (s *Server) Serve(l net.Listener) error {", "Serve"),
        ("static int parse_args(int argc, char **argv)", "parse_args"),
        ("  public String name(int n) {", "name"),
        ("  async render(props: Props): Node {", "render"),
        ("export const limit = 3;", "limit"),
        ("#define MAX 3", "MAX"),
        ("LIMIT: int = 3", "LIMIT"),
    ],
)
def test_definitions_by_name(line, word):
    assert any(code_nav._defines(word).search(row) for row in line.split("\n"))


@pytest.mark.parametrize(
    "line, word",
    [
        ("  if total(xs) {", "total"),
        ("  return total(xs);", "total"),
        ("total == 3", "total"),
        ('import { total } from "./sum";', "total"),
        ("  subtotal(xs) {", "total"),
    ],
)
def test_uses_are_not_definitions(line, word):
    assert not code_nav._defines(word).search(line)


def test_symbols_are_named_as_a_person_would():
    assert code_nav.describe(
        "scip-python python r 1 `r.models`/Session#send(_codenib_l9_c8)."
    ) == ("method", "Session.send")
    assert code_nav.describe("scip-python python r 1 `r.models`/Session#") == (
        "class",
        "Session",
    )
    assert code_nav.describe("scip-python python r 1 `r.models`/get().(url)") == (
        "parameter",
        "url",
    )
    assert code_nav.describe("scip-python python r 1 `r.models`/__init__:") == (
        "module",
        "r.models",
    )
    assert code_nav.describe("local 3") == ("variable", "")


# -- an exact index for each worktree -------------------------------------


@pytest.fixture
def base(repo, snapshot):
    code_nav._overlays.clear()
    yield code_nav.Base(
        key=object(),
        snapshot=snapshot,
        folder=repo,
        entry=SimpleNamespace(config={}),
        allows=lambda path: not path.startswith("vendor/"),
    )
    code_nav._overlays.clear()


class _NowThread:
    def __init__(self, target, args, daemon):
        self._run = lambda: target(*args)

    def start(self):
        self._run()


@pytest.fixture
def checks(monkeypatch, snapshot):
    made = []

    def check(base, place, changed):
        made.append((Path(place.folder).name, dict(changed)))
        digests = {**snapshot.digests, **{p: d for p, d in changed.items() if d}}
        return code_nav.Snapshot(_index(), digests, snapshot.text_of)

    monkeypatch.setattr(code_nav, "_check", check)
    monkeypatch.setattr(code_nav, "_can_check", lambda base: True)
    monkeypatch.setattr(code_nav.threading, "Thread", _NowThread)
    monkeypatch.setattr(code_nav, "RECHECK_SECONDS", -1.0)
    return made


def test_each_worktree_is_checked_for_the_files_that_differ(
    repo, base, checks, tmp_path
):
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    (tree / "pricing.py").write_text("# one\n" + PRICING)
    (tree / "new.py").write_text("n = 1\n")
    (tree / "checkout.py").unlink()
    (tree / "vendor").mkdir()
    (tree / "vendor" / "x.py").write_text("x = 1\n")
    here, there = resolve(repo), resolve(repo, str(tree))

    view, working = code_nav.view("r", base, here)
    assert checks == [] and view.snapshot is base.snapshot and not working
    view, _ = code_nav.view("r", base, there)
    [(name, changed)] = checks
    assert name == "tree"
    assert set(changed) == {"pricing.py", "checkout.py", "new.py"}
    assert changed["checkout.py"] is None
    assert view.exact("pricing.py")
    # Switching away and back asks nothing again; an edit does.
    code_nav.view("r", base, here)
    code_nav.view("r", base, there)
    assert len(checks) == 1
    (tree / "new.py").write_text("n = 22\n")
    code_nav.view("r", base, there)
    assert len(checks) == 2
    # Back as indexed: the Wiki's own index again.
    _git(tree, "checkout", "-q", "--", ".")
    (tree / "new.py").unlink()
    view, _ = code_nav.view("r", base, there)
    assert view.snapshot is base.snapshot and len(checks) == 2


def test_a_check_that_fails_is_not_tried_again_until_an_edit(
    repo, base, checks, monkeypatch
):
    tried = []

    def fail(base, place, changed):
        tried.append(changed)
        raise RuntimeError("no")

    monkeypatch.setattr(code_nav, "_check", fail)
    (repo / "pricing.py").write_text("# one\n" + PRICING)
    view, working = code_nav.view("r", base, resolve(repo))
    assert not working and view.lookup("checkout.py", 5, 13)["definitions"]
    code_nav.view("r", base, resolve(repo))
    assert len(tried) == 1
    (repo / "pricing.py").write_text("# one\n# two\n" + PRICING)
    code_nav.view("r", base, resolve(repo))
    assert len(tried) == 2


# -- the routes -----------------------------------------------------------


@pytest.fixture
def client(monkeypatch, repo, base):
    @contextmanager
    def pinned(repo_id):
        yield SimpleNamespace()

    monkeypatch.setattr(web_app, "_pinned_bundle", pinned)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(repo))
    monkeypatch.setattr(code_nav, "base_of", lambda bundle, repo_dir: base)
    monkeypatch.setattr(code_nav, "_can_check", lambda base: False)
    return TestClient(web_app.app)


def test_the_routes_answer_by_position(client, monkeypatch):
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    names = client.get("/api/repos/r/nav/names", params={"path": "checkout.py"}).json()
    assert names["indexed"] and names["exact"] and not names["working"]
    assert [5, 11, 19, 0, "function"] in names["names"]
    asked = {"path": "checkout.py", "line": 5, "column": 13, "word": "price_of"}
    found = client.get("/api/repos/r/nav/at", params=asked).json()["found"]
    assert found["definitions"][0]["file"] == "pricing.py"
    monkeypatch.setattr(code_nav, "base_of", lambda bundle, repo_dir: None)
    names = client.get("/api/repos/r/nav/names", params={"path": "checkout.py"}).json()
    assert names == {"indexed": False, "working": False, "exact": False, "names": []}
    found = client.get("/api/repos/r/nav/at", params=asked).json()["found"]
    assert found["precision"] == "name"


def test_the_routes_are_only_for_the_person_at_the_wiki(client):
    asked = {"path": "checkout.py", "line": 5}
    assert client.get("/api/repos/r/nav/at", params=asked).status_code == 403
    assert client.get("/api/repos/r/nav/names", params=asked).status_code == 403


def test_a_class_is_shown_with_its_fields():
    text = (
        "@dataclass\n"
        "class Entity(Base):\n"
        '    """One thing."""\n'
        "\n"
        "    name: str\n"
        "    line: int | None = None\n"
        "\n"
        "    def where(self):\n"
        "        return self.line\n"
        "\n"
        "class Client:\n"
        "    def __init__(self, url: str, *, retries=3):\n"
        "        self.url = url\n"
        "\n"
        "class Color(Enum):\n"
        "    RED = 1\n"
        "\n"
        "class Broken(\n"
    )
    lines = text.split("\n")
    show = lambda line: code_nav.declared("a.py", lines, line, "class")  # noqa: E731
    assert show(2) == (
        "class Entity(Base):\n    name: str\n    line: int | None = None"
    )
    assert show(11) == (
        "class Client:\n    def __init__(self, url: str, *, retries=3):"
    )
    assert show(15) == "class Color(Enum):\n    RED = 1"
    assert show(18).startswith("class Broken(")
