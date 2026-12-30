# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A crew: the split is checked against the code, parts run in worktrees of
their own, and end as one change."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

import pytest

from codenib.annotations import crew
from codenib.annotations.agents import STOPPED, AgentRun
from codenib.annotations.crew_plan import Code, arrange, read_parts
from codenib.annotations.model import AnnotationError, AnnotationStore
from codenib.annotations.runner import (
    accept,
    branch_name,
    follow_up,
    own_worktree,
    run_task,
    start_follow_up,
)
from codenib.annotations.tasks import TaskStore

PRICING = """PRICES = {"apple": 3}


def price_of(sku):
    return PRICES.get(sku, 0)


def discount(total, code):
    if code == "HALF":
        return total / 2
    return total
"""
CHECKOUT = """from shop.pricing import discount, price_of


def checkout(items, code=None):
    total = sum(price_of(sku) for sku in items)
    return discount(total, code)
"""
STOCK = """def in_stock(sku):
    return True


def reserve(sku):
    return in_stock(sku)
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    monkeypatch.setattr(crew, "TICK_SECONDS", 0.02)
    monkeypatch.setattr(crew, "WATCH_SECONDS", 0.05)
    repo = tmp_path / "shop"
    (repo / "shop").mkdir(parents=True)
    (repo / "shop/__init__.py").write_text("")
    (repo / "shop/pricing.py").write_text(PRICING)
    (repo / "shop/checkout.py").write_text(CHECKOUT)
    (repo / "shop/stock.py").write_text(STOCK)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    return repo


def _part(title, files=(), symbols=(), after=(), task=""):
    return {
        "title": title,
        "task": task or title,
        "files": list(files),
        "symbols": list(symbols),
        "after": list(after),
    }


def _arranged(repo: Path, *parts, uses=None):
    code = Code(repo, uses)
    return arrange(code, read_parts(code, {"parts": list(parts)}))


# --- The split, checked against the code


def test_a_part_waits_for_the_code_it_uses(shop: Path) -> None:
    found = _arranged(
        shop,
        _part("Checkout", ["shop/checkout.py"], ["shop/checkout.py:checkout"]),
        _part("Codes", ["shop/pricing.py"], ["shop/pricing.py:discount"]),
        _part("Stock", ["shop/stock.py"], ["shop/stock.py:reserve()"]),
    )

    assert not found.solo
    assert [(p.title, p.wave, p.after) for p in found.parts] == [
        ("Codes", 0, []),
        ("Stock", 0, []),
        ("Checkout", 1, ["p2"]),
    ]
    (link,) = found.links
    assert (link["from"], link["to"], link["kind"]) == ("p2", "p1", "uses")
    assert "`checkout` uses `discount` (shop/checkout.py:6)" == link["why"]
    # The import on line 1 names it too, and is no use of it.
    assert [u["line"] for u in found.parts[0].places[0]["uses"]] == [6]


def test_parts_that_change_one_symbol_become_one(shop: Path) -> None:
    found = _arranged(
        shop,
        _part("Add TEN", ["shop/pricing.py"], ["discount"]),
        _part("Add TWENTY", ["shop/pricing.py"], ["shop/pricing.py:discount"]),
        _part("Stock", ["shop/stock.py"], ["in_stock"]),
    )

    assert [p.title for p in found.parts] == ["Add TEN + Add TWENTY", "Stock"]
    assert "Add TWENTY" in found.parts[0].text
    assert found.notes == ["Joined “Add TEN” and “Add TWENTY”: both change `discount`"]


def test_one_file_is_shared_only_when_the_symbols_are_named(shop: Path) -> None:
    named = _arranged(
        shop,
        _part("Prices", ["shop/pricing.py"], ["price_of"]),
        _part("Codes", ["shop/pricing.py"], ["discount"]),
    )
    vague = _arranged(
        shop,
        _part("Prices", ["shop/pricing.py"], ["price_of"]),
        _part("Codes", ["shop/pricing.py"]),
        _part("Stock", ["shop/stock.py"]),
    )

    assert [x["kind"] for x in named.links] == ["beside"]
    assert [p.wave for p in named.parts] == [0, 0]
    assert [x["kind"] for x in vague.links] == ["file"]
    assert [(p.title, p.wave) for p in vague.parts] == [
        ("Prices", 0),
        ("Stock", 0),
        ("Codes", 1),
    ]


def test_nothing_to_do_side_by_side_goes_to_one_agent(shop: Path) -> None:
    chain = _arranged(
        shop,
        _part("Codes", ["shop/pricing.py"], ["discount"]),
        _part("Checkout", ["shop/checkout.py"], ["checkout"]),
    )
    circle = _arranged(
        shop,
        _part("A", ["a.py"], after=[2]),
        _part("B", ["b.py"], after=[1]),
    )

    assert chain.solo and "waits for the one before" in chain.why
    assert circle.solo and "each needs what the other changes" in circle.why


def test_the_graph_is_believed_only_while_it_matches_the_files(shop: Path) -> None:
    node = "shop/pricing.py:discount()"
    right = Code(shop, lambda _: [("shop/checkout.py", 6)])
    stale = Code(shop, lambda _: [("shop/checkout.py", 5)])
    none = Code(shop, lambda _: [])

    assert right.uses(node) == [("shop/checkout.py", 6)]
    assert stale.uses(node) == [("shop/checkout.py", 6)]
    assert none.uses(node) == []


def test_paths_outside_the_repository_are_dropped(shop: Path) -> None:
    code = Code(shop)
    (part,) = read_parts(
        code,
        {
            "parts": [
                _part("A", ["../x.py", "/etc/passwd", "./shop/stock.py", "new.py"])
            ]
        },
    )

    assert (part.files, part.creates) == (["shop/stock.py"], ["new.py"])


# --- Running


class Fake:
    """An agent that does what its prompt's part says, one edit each."""

    name = label = "fake"

    def __init__(self, plan, edits, after=None):
        self.plan, self.edits, self.after = plan, edits, after or {}
        self.prompts = []
        self.together = threading.Barrier(2, timeout=60)
        self.lock = threading.Lock()

    def run(
        self,
        prompt,
        *,
        cwd,
        system,
        schema,
        edit,
        log_dir,
        session=None,
        on_event=None,
    ):
        import re

        with self.lock:
            self.prompts.append(prompt)
        if schema is crew.PLAN_SCHEMA:
            assert not edit
            return AgentRun(text="", structured=self.plan, usage={"turns": 1})
        key = next((k for k in self.edits if f"Do: {k}" in prompt), "")
        if "They conflict with yours" in prompt:
            key = "settle"
        if key in self.edits:
            self.edits[key](self, Path(cwd))
        ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
        results = [{"annotation": i, "answer": f"Did {key}."} for i in ids]
        return AgentRun(
            text=f"Did {key}.",
            structured={"results": results},
            usage={"turns": 1},
            session="s",
        )


def _swap(path, old, new):
    def edit(_agent, root: Path):
        file = root / path
        text = file.read_text()
        assert old in text, text
        file.write_text(text.replace(old, new))

    return edit


def _planned(repo: Path, agent: Fake):
    goal = AnnotationStore(repo).create(kind="request", text="Codes and stock", on={})
    lead = crew.create(repo, goal.id)
    return crew.plan(repo, lead.id, agent)


def _run(repo: Path, lead_id: str, agent: Fake):
    tasks = TaskStore(repo)

    def spawn(work):
        threading.Thread(target=work, daemon=True).start()

    def message(task_id, text):
        start_follow_up(repo, task_id, text)
        spawn(lambda: follow_up(repo, task_id, text, agent=agent))

    return (
        crew.run(
            repo,
            lead_id,
            crew.Hands(
                launch=lambda i: spawn(
                    lambda: run_task(repo, i, agent=agent, page_lookup=lambda _: None)
                ),
                message=message,
                agent=lambda _: agent,
            ),
        ),
        tasks,
    )


THREE = {
    "summary": "Codes, then checkout, and stock.",
    "parts": [
        _part("Codes", ["shop/pricing.py"], ["discount"], task="Do: codes"),
        _part("Checkout", ["shop/checkout.py"], ["checkout"], task="Do: checkout"),
        _part("Stock", ["shop/stock.py"], ["reserve"], task="Do: stock"),
    ],
}


def _three(**edits):
    def codes(agent, root):
        agent.together.wait()  # only passes while Stock runs too
        _swap("shop/pricing.py", '"HALF"', '"FIFTY"')(agent, root)

    def stock(agent, root):
        agent.together.wait()
        _swap("shop/stock.py", "return in_stock", "return not in_stock")(agent, root)

    def checkout(agent, root):
        assert "FIFTY" in (root / "shop/pricing.py").read_text()  # codes are in
        _swap("shop/checkout.py", "code=None", 'code="FIFTY"')(agent, root)

    return Fake(THREE, {"codes": codes, "stock": stock, "checkout": checkout, **edits})


def test_a_crew_ends_as_one_change(shop: Path) -> None:
    agent = _three()
    lead = _planned(shop, agent)
    assert (lead.stage, lead.status) == ("ready", "done"), lead.error
    assert own_worktree(shop, lead) is None

    crew.start(shop, lead.id)
    done, tasks = _run(shop, lead.id, agent)

    assert (done.status, done.stage, done.error) == ("needs_review", "", "")
    assert [f["path"] for f in done.diff["files"]] == [
        "shop/checkout.py",
        "shop/pricing.py",
        "shop/stock.py",
    ]
    record = crew.report(shop, lead.id)
    assert {p["title"]: p["state"] for p in record["parts"]} == {
        "Codes": "in",
        "Checkout": "in",
        "Stock": "in",
    }
    assert record["measured"]["usage"]["turns"] == 4  # the plan and three parts
    # Nothing of the parts is left behind but their records.
    assert _git(shop, "branch", "--list", "codenib/*").split() == [
        "+",
        branch_name(lead.id),
    ]
    assert "Did stock." in AnnotationStore(shop).get(done.results[0]).text
    merged = accept(shop, lead.id, mode="merge")
    assert merged.status == "done"
    assert "FIFTY" in (shop / "shop/pricing.py").read_text()


def test_each_agent_is_told_its_part_and_who_works_beside_it(shop: Path) -> None:
    agent = _three()
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    _run(shop, lead.id, agent)

    codes = next(p for p in agent.prompts if "Do: codes" in p)
    later = next(p for p in agent.prompts if "Do: checkout" in p)
    assert "- `discount` at shop/pricing.py:8-11; used at" in codes
    assert "shop/checkout.py:6 (checkout)" in codes
    assert "Other agents change these" in codes and "`reserve`" in codes
    assert "Already done and in your worktree" in later
    assert "builds on an earlier change" not in later


def test_parts_left_out_do_not_run(shop: Path) -> None:
    agent = _three()
    agent.together = threading.Barrier(1)
    lead = _planned(shop, agent)
    codes = next(
        p for p in crew.CrewStore(shop).get(lead.id).parts if p["title"] == "Codes"
    )
    agent.edits["checkout"] = _swap("shop/checkout.py", "code=None", 'code="X"')

    crew.start(shop, lead.id, drop=[codes["id"]])
    done, _ = _run(shop, lead.id, agent)

    assert [f["path"] for f in done.diff["files"]] == [
        "shop/checkout.py",
        "shop/stock.py",
    ]
    with pytest.raises(AnnotationError, match="not waiting"):
        crew.start(shop, lead.id)


def _add(path, text):
    def edit(_agent, root: Path):
        with (root / path).open("a") as file:
            file.write(text)

    return edit


def _with_env(shop: Path, text: str) -> None:
    (shop / ".gitignore").write_text(".env\n")
    _git(shop, "add", ".gitignore")
    _git(shop, "commit", "-qm", "ignore")
    (shop / ".env").write_text(text)


def test_what_parts_do_to_ignored_files_is_in_the_change(shop: Path) -> None:
    _with_env(shop, "A=1\nB=1\nC=1\nD=1\nE=1\n")
    agent = _three()
    codes, stock, checkout = (agent.edits[k] for k in ("codes", "stock", "checkout"))

    def codes_too(agent, root):
        codes(agent, root)
        _swap(".env", "A=1", "A=2")(agent, root)

    def stock_too(agent, root):
        stock(agent, root)
        _swap(".env", "E=1", "E=2")(agent, root)

    def checkout_only_there(agent, root):
        assert "A=2" in (root / ".env").read_text()  # made by the part before it
        _swap(".env", "A=2", "A=3")(agent, root)

    agent.edits.update(codes=codes_too, stock=stock_too, checkout=checkout_only_there)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    assert (done.status, done.error) == ("needs_review", "")
    whole = "A=3\nB=1\nC=1\nD=1\nE=2\n"
    assert (own_worktree(shop, done) / ".env").read_text() == whole
    assert [f["path"] for f in done.diff["files"]] == [
        "shop/pricing.py",
        "shop/stock.py",
        ".env",
    ]
    changed = {
        p["title"]: [f["path"] for f in p["changed"]]
        for p in crew.report(shop, lead.id)["parts"]
    }
    assert changed == {
        "Codes": ["shop/pricing.py", ".env"],
        "Stock": ["shop/stock.py", ".env"],
        "Checkout": [".env"],
    }
    assert accept(shop, lead.id, mode="merge").status == "done"
    assert (shop / ".env").read_text() == whole
    assert ".env" not in _git(shop, "log", "--all", "--name-only", "--format=")


def test_a_part_can_undo_what_it_was_given(shop: Path) -> None:
    _with_env(shop, "A=1\n")
    (shop / ".gitignore").write_text(".env*\n")
    _git(shop, "commit", "-qam", "ignore more")
    agent = _three()
    codes, checkout = agent.edits["codes"], agent.edits["checkout"]

    def codes_too(agent, root):
        codes(agent, root)
        _swap(".env", "A=1", "A=2")(agent, root)
        (root / ".env.new").write_text("N=1\n")

    def undo(agent, root):
        checkout(agent, root)
        (root / ".env").write_text("A=1\n")
        (root / ".env.new").unlink()

    agent.edits.update(codes=codes_too, checkout=undo)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    root = own_worktree(shop, done)
    assert (root / ".env").read_text() == "A=1\n"
    assert not (root / ".env.new").exists()
    assert [f["path"] for f in done.diff["files"]] == [
        "shop/checkout.py",
        "shop/pricing.py",
        "shop/stock.py",
    ]


def _with_submodule(shop: Path) -> None:
    sub = shop.parent / "sub"
    sub.mkdir()
    (sub / "s").write_text("1\n2\n3\n4\n5\n")
    _git(sub, "init", "-q", "-b", "main")
    _git(sub, "add", ".")
    _git(sub, "commit", "-qm", "sub")
    _git(shop, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "lib")
    _git(shop, "commit", "-qm", "a submodule")


def _index_lock(inside: Path) -> Path:
    """The file that git makes while it, or one that was killed, has the index."""

    name = _git(inside, "rev-parse", "--git-path", "index.lock").strip()
    return inside / name


def _three_in_a_submodule(then=lambda root: None):
    agent = _three()
    codes, stock = agent.edits["codes"], agent.edits["stock"]

    def also(first, old, new):
        def edit(agent, root):
            first(agent, root)
            _swap("lib/s", old, new)(agent, root)
            then(root)

        return edit

    agent.edits.update(
        codes=also(codes, "1\n", "one\n"),
        stock=also(stock, "5\n", "five\n"),
        checkout=also(lambda agent, root: None, "one\n", "uno\n"),
    )
    return agent


@pytest.mark.parametrize("locked", [False, True])
def test_edits_in_a_submodule_come_together(shop: Path, locked: bool) -> None:
    """Also where another git has the submodule's index as the agent ends."""

    def then(root: Path) -> None:
        if locked:
            _index_lock(root / "lib").touch()

    _with_submodule(shop)
    agent = _three_in_a_submodule(then)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    assert (done.status, done.error) == ("needs_review", "")
    accept(shop, lead.id, mode="merge")
    assert (shop / "lib/s").read_text() == "uno\n2\n3\n4\nfive\n"


def _with_a_repository_inside(root: Path) -> None:
    (root / "lib/new").mkdir()
    _git(root / "lib/new", "init", "-q")  # git takes none without a commit


def _with_a_broken_index(root: Path) -> None:
    _index_lock(root / "lib").with_name("index").write_text("not an index")


@pytest.mark.parametrize(
    "then, says",
    [
        (
            _with_a_repository_inside,
            "What changed in the submodule lib could not be read",
        ),
        (_with_a_broken_index, "failed in submodule lib"),
    ],
)
def test_a_submodule_that_cannot_be_read_is_said_and_kept(
    shop: Path, then, says: str
) -> None:
    _with_submodule(shop)
    agent = _three_in_a_submodule()

    def codes(agent, root: Path) -> None:
        agent.together.wait()
        _swap("lib/s", "1\n", "one\n")(agent, root)
        then(root)

    agent.edits["codes"] = codes
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, tasks = _run(shop, lead.id, agent)

    parts = {p["title"]: p for p in crew.report(shop, lead.id)["parts"]}
    assert parts["Codes"]["state"] == "failed" and says in parts["Codes"]["note"]
    assert parts["Stock"]["state"] == "in" and "“Codes”" in done.error
    kept = own_worktree(shop, tasks.get(parts["Codes"]["task"]))
    assert (kept / "lib/s").read_text() == "one\n2\n3\n4\n5\n"


def test_a_look_at_the_parts_leaves_git_to_the_agents(shop: Path) -> None:
    """Git notes what a look found in the index, and locks it meanwhile. An
    agent's own git, or the end of its turn, would fail in that moment."""

    from codenib.work.changes import compute

    _with_submodule(shop)
    base = _git(shop, "rev-parse", "HEAD").strip()
    places = [shop, shop / "lib"]
    for place, name in zip(places, ("shop/stock.py", "s")):
        os.utime(place / name, (1, 1))  # the same as before, but git has to look
    before = [_index_lock(p).with_name("index").read_bytes() for p in places]
    compute(shop, base)

    assert [_index_lock(p).with_name("index").read_bytes() for p in places] == before


def test_a_part_whose_ignored_file_does_not_fit_is_kept(shop: Path) -> None:
    _with_env(shop, "A=1\n")
    agent = _three()
    codes, stock = agent.edits["codes"], agent.edits["stock"]

    def also(first, value):
        def edit(agent, root):
            first(agent, root)
            _swap(".env", "A=1", value)(agent, root)

        return edit

    agent.edits.update(codes=also(codes, "A=2"), stock=also(stock, "A=3"))
    agent.edits["checkout"] = _add("shop/checkout.py", "# done\n")
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, tasks = _run(shop, lead.id, agent)

    parts = crew.report(shop, lead.id)["parts"]
    (late,) = [p for p in parts if p["state"] == "failed"]
    assert late["note"] == "It conflicts in .env"
    kept = own_worktree(shop, tasks.get(late["task"]))
    assert (kept / ".env").read_text() in ("A=2\n", "A=3\n")
    # Nothing of it is in: not the files that do fit, either.
    lead_tree = own_worktree(shop, done)
    assert (lead_tree / ".env").read_text() != (kept / ".env").read_text()
    path = "shop/pricing.py" if late["title"] == "Codes" else "shop/stock.py"
    assert (lead_tree / path).read_text() == (shop / path).read_text()


CLASH = {
    "summary": "Two in one file.",
    "parts": [
        _part("Prices", ["shop/pricing.py"], ["price_of"], task="Do: prices"),
        _part("Codes", ["shop/pricing.py"], ["discount"], task="Do: codes"),
    ],
}


def _clash(settle):
    def both(name):
        def edit(agent, root):
            agent.together.wait()
            _swap("shop/pricing.py", '"apple": 3', f'"apple": {name}')(agent, root)

        return edit

    return Fake(CLASH, {"prices": both(4), "codes": both(5), "settle": settle})


def test_a_conflict_goes_back_to_the_agent_that_caused_it(shop: Path) -> None:
    def settle(_agent, root):
        assert "<<<<<<<" in (root / "shop/pricing.py").read_text()
        (root / "shop/pricing.py").write_text(PRICING.replace("3", "9"))

    agent = _clash(settle)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, tasks = _run(shop, lead.id, agent)

    assert (done.status, done.error) == ("needs_review", "")
    text = (own_worktree(shop, done) / "shop/pricing.py").read_text()
    assert '"apple": 9' in text and "<<<<<<<" not in text
    assert sum("They conflict with yours" in p for p in agent.prompts) == 1


def test_a_conflict_left_in_the_files_never_gets_in(shop: Path) -> None:
    agent = _clash(lambda _agent, _root: None)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    assert done.status == "needs_review" and "1 of 2 parts" in done.error
    text = (own_worktree(shop, done) / "shop/pricing.py").read_text()
    assert "<<<<<<<" not in text
    failed = [p for p in crew.report(shop, lead.id)["parts"] if p["state"] == "failed"]
    assert "left conflicts in shop/pricing.py" in failed[0]["note"]


def test_a_failed_part_blocks_only_what_builds_on_it_and_can_run_again(
    shop: Path,
) -> None:
    def broken(agent, _root):
        agent.together.wait()
        raise RuntimeError("no network")

    agent = _three(codes=broken)
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    states = {p["title"]: p["state"] for p in crew.report(shop, lead.id)["parts"]}
    assert states == {"Codes": "failed", "Checkout": "blocked", "Stock": "in"}
    assert done.status == "needs_review" and "2 of 3 parts" in done.error

    agent.edits["codes"] = _swap("shop/pricing.py", '"HALF"', '"FIFTY"')
    crew.retry(shop, lead.id)
    again, _ = _run(shop, lead.id, agent)

    assert (again.status, again.error) == ("needs_review", "")
    assert len(again.diff["files"]) == 3
    with pytest.raises(AnnotationError, match="every part is in"):
        crew.retry(shop, lead.id)


def test_two_agents_on_the_same_lines_are_noticed_while_they_work(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = threading.Event()
    told = []

    def steer(repo, task_id, ident, text, state=None):
        told.append((task_id, text))
        seen.set()
        return "sent"

    monkeypatch.setattr("codenib.annotations.runner.steer_task", steer)
    agent = _clash(_swap("shop/pricing.py", "=======", ""))

    def both(name):
        def edit(_agent, root):
            _swap("shop/pricing.py", '"apple": 3', f'"apple": {name}')(_agent, root)
            assert seen.wait(10)

        return edit

    agent.edits.update(prices=both(4), codes=both(5))
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    _run(shop, lead.id, agent)

    (alert,) = crew.CrewStore(shop).get(lead.id).alerts
    assert (alert["path"], alert["line"]) == ("shop/pricing.py", 1)
    assert len(told) == 1 and "shop/pricing.py around line 1" in told[0][1]


def test_a_part_whose_worktree_goes_changes_no_lines(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files a failed part's worktree loses as it is removed are not lines
    that part is changing: nobody is told to keep off them."""

    from codenib.annotations import runner
    from codenib.work import changes

    tasks, base, parts = TaskStore(shop), _git(shop, "rev-parse", "HEAD").strip(), []
    for name in ("works", "fails"):
        task = tasks.create([], "change")
        worktree = runner.task_worktree(shop, task.id)
        runner._make_workspace(shop, worktree, base, task.id, False)
        tasks.update(task.id, status="running", base=base, worktree=str(worktree))
        part = {"id": name, "title": name, "state": "running", "task": task.id}
        parts.append({**part, "files": [], "creates": []})
    works, fails = (runner.task_worktree(shop, p["task"]) for p in parts)
    _swap("shop/pricing.py", '"apple": 3', '"apple": 4')(None, works)
    compute, told = changes.compute, []

    def as_it_goes(root: Path, since: str):
        if root == fails:
            tasks.update(parts[1]["task"], worktree="")
            (fails / "shop/pricing.py").unlink()
        return compute(root, since)

    monkeypatch.setattr(changes, "compute", as_it_goes)
    monkeypatch.setattr(runner, "steer_task", lambda *a, **k: told.append(a) or "sent")
    both = crew.Crew(id=tasks.create([], "change").id, goal="", parts=parts)
    crew.CrewStore(shop).save(both)
    crew._watch(shop, both)

    assert told == []


def test_one_agent_instead_keeps_what_the_planning_found(shop: Path) -> None:
    agent = _three()
    lead = _planned(shop, agent)
    alone = crew.go_solo(shop, lead.id)
    assert (alone.crew, alone.stage, alone.status) == ("", "", "queued")

    agent.edits = {}
    run_task(shop, lead.id, agent=agent, page_lookup=lambda _: None)

    assert "## Where the work is" in agent.prompts[-1]
    assert "`discount` at shop/pricing.py:8-11" in agent.prompts[-1]


def test_stopping_keeps_what_is_in(shop: Path, monkeypatch) -> None:
    agent = _three()
    lead = _planned(shop, agent)
    crew.start(shop, lead.id)
    crew.stop(shop, lead.id)
    done, _ = _run(shop, lead.id, agent)

    assert (done.status, done.error) == ("failed", STOPPED)
    assert {p["state"] for p in crew.report(shop, lead.id)["parts"]} == {"stopped"}


def test_worktrees_made_at_the_same_time_do_not_undo_each_other(shop: Path) -> None:
    from codenib.annotations.model import new_id
    from codenib.annotations.runner import _make_workspace, task_worktree

    base = _git(shop, "rev-parse", "HEAD").strip()
    ids = [new_id() for _ in range(8)]
    failed = []

    def make(ident: str) -> None:
        try:
            _make_workspace(shop, task_worktree(shop, ident), base, ident, False)
        except Exception as exc:  # noqa: BLE001 - reported below
            failed.append(exc)

    threads = [threading.Thread(target=make, args=(i,)) for i in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not failed
    assert all((task_worktree(shop, i) / "shop/stock.py").is_file() for i in ids)
