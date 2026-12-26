# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A crew: the split is checked against the code, parts run in worktrees of
their own, and end as one change."""

from __future__ import annotations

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
        self.together = threading.Barrier(2, timeout=10)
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
