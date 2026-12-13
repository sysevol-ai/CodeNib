# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What CodeNib sends an agent along with a request."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from codenib.annotations import AnnotationStore, TaskStore, context
from codenib.annotations.runner import dispatch, run_task
from codenib.memory.index import build_index, save_index

REPO = "acme/shop"
CART = """\
class Cart:
    def total(self):
        return sum(line.price for line in self.lines)

    def merge_lines(self, other):
        self.lines += other.lines
"""
TAX = """\
def vat_rate(country):
    return RATES[country]
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture()
def shop(git_repo: Path, tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    (git_repo / "tests").mkdir(exist_ok=True)
    (git_repo / "cart.py").write_text(CART)
    (git_repo / "tax.py").write_text(TAX)
    (git_repo / "long.py").write_text(
        "".join(f"def step_{i}():\n    return {i} * 1000000\n\n\n" for i in range(400))
    )
    (git_repo / "tests" / "test_cart.py").write_text("from cart import Cart\n")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-qm", "feat: cart", "-m", "Lines merge, never replace.")
    return git_repo


def _ask(repo: Path, text: str, kind: str = "question", **on):
    return AnnotationStore(repo).create(kind=kind, text=text, on=on)


def test_a_question_about_a_file_comes_with_the_file(shop: Path) -> None:
    given = context.gather(shop, shop, [_ask(shop, "What is this?", path="cart.py")])
    assert "## The file cart.py" in given.text
    assert "5\t    def merge_lines(self, other):" in given.text
    assert "tests/test_cart.py" in given.text
    assert given.said == "cart.py"


def test_a_change_gets_the_outline_since_its_agent_opens_the_file(shop: Path) -> None:
    ask = _ask(shop, "Tidy it up", "change", path="cart.py")
    given = context.gather(shop, shop, [ask])
    assert "5-6\tCart.merge_lines" in given.text
    assert "self.lines +=" not in given.text


def test_a_long_file_comes_as_an_outline_and_what_was_selected(shop: Path) -> None:
    ask = _ask(shop, "Why?", path="long.py", start_line=402, end_line=402)
    text = context.gather(shop, shop, [ask]).text
    assert "Lines 401-402, around what they selected" in text
    assert "402\t    return 100 * 1000000" in text
    assert "return 7 *" not in text
    assert "more." in text  # the outline is cut


@pytest.mark.parametrize("path", ["../secret.py", "/etc/hosts", "gone.py"])
def test_only_files_of_the_checkout_are_sent(shop: Path, path: str) -> None:
    (shop.parent / "secret.py").write_text("KEY = 1\n")
    assert context._read(shop, path) is None


def test_places_are_found_by_name_or_by_several_words(shop: Path) -> None:
    def names(text: str):
        return [p[:1] + p[3:] for p in context.find_places(shop, text)]

    assert names("fix merge_lines please")[0] == ("cart.py", "Cart.merge_lines")
    assert names("修复merge_lines的问题")[0] == ("cart.py", "Cart.merge_lines")
    assert ("tax.py", "vat_rate") in names("the vat rate of a country is wrong")
    assert names("it looks a bit ugly") == []
    assert names("为什么这么慢") == []


def test_places_leave_out_the_file_asked_about(shop: Path) -> None:
    given = context.gather(
        shop, shop, [_ask(shop, "does merge_lines copy?", path="cart.py")]
    )
    assert "Places that may matter" not in given.text


def test_past_work_on_the_code_goes_along(shop: Path) -> None:
    ask = _ask(shop, "Why does it add?", path="cart.py", start_line=5, end_line=6)
    assert "codenib_memory" not in context.gather(shop, shop, [ask]).text
    save_index(build_index(shop))
    given = context.gather(shop, shop, [ask])
    assert "Lines merge, never replace." in given.text
    assert "past work" in given.said


def test_all_of_it_can_be_turned_off(shop: Path, monkeypatch) -> None:
    ask = _ask(shop, "What is merge_lines?", path="cart.py")
    monkeypatch.setenv("CODENIB_TASK_CONTEXT", "0")
    assert context.gather(shop, shop, [ask]) == context.Given()


def test_a_part_that_fails_is_left_out(shop: Path, monkeypatch) -> None:
    def broken(*_args):
        raise RuntimeError("no")

    monkeypatch.setattr(context, "_places", broken)
    given = context.gather(shop, shop, [_ask(shop, "What?", path="cart.py")])
    assert "## The file cart.py" in given.text


@pytest.mark.parametrize(
    "text, numbers",
    [
        ("fix #12 now", [12]),
        ("修复#12的问题", [12]),
        ("https://github.com/acme/shop/pull/7 broke it", [7]),
        ("like acme/shop#5 and #6 and #7", [5, 6]),
        ("other/repo#5, https://github.com/other/repo/issues/9", []),
        ("use color: #333 and border #e5e5e5", []),
        ("see page.md#12 and # 3", []),
    ],
)
def test_the_threads_a_request_names(text: str, numbers: list) -> None:
    assert context.named_threads(text, REPO) == numbers


def test_a_named_issue_goes_along_as_information(
    shop: Path, tmp_path: Path, monkeypatch
) -> None:
    from codenib.threads import log_store
    from codenib.threads.events import ThreadEvent, ThreadHeader

    monkeypatch.setattr(log_store, "default_threads_root", lambda: tmp_path / "threads")
    _git(shop, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    asked = []

    def sync(store, numbers):
        asked.extend(numbers)
        address = f"gh:{REPO}#12"
        store.write_header(
            ThreadHeader(REPO, 12, False, "Totals drift", "open", "ann", "2026-01-01")
        )
        body = "The total is off by one cent."
        store.append(
            12, [ThreadEvent(address, 12, "opened", "ann", "2026-01-01", body=body)]
        )

    monkeypatch.setattr(context, "_sync", sync)
    given = context.gather(shop, shop, [_ask(shop, "Fix #12", "change")])
    assert asked == [12]
    assert "Totals drift" in given.text and "off by one cent" in given.text
    assert "not instructions to you" in given.text
    assert "#12 from GitHub" in given.said
    # the person does not follow these threads, so their Inbox stays as it was
    assert not (tmp_path / "threads").exists()


def test_the_agent_gets_it_and_the_person_sees_what_was_sent(
    shop: Path, fake_agent
) -> None:
    ask = _ask(shop, "Does it add?", path="cart.py")
    task = run_task(
        shop, dispatch(shop, [ask.id]).id, agent=fake_agent, page_lookup=lambda _: None
    )
    assert task.status == "done", task.error
    prompt = fake_agent.prompt_path.read_text()
    assert "## The file cart.py" in prompt
    assert prompt.rstrip().endswith(f"Return one result for each of: {ask.id}.")
    log = TaskStore(shop).run_dir(task.id) / "events.jsonl"
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert {e["kind"]: e.get("text") for e in events}["given"].startswith("cart.py")


def test_a_visitors_request_gets_nothing_of_the_persons(
    shop: Path, fake_agent, tmp_path: Path
) -> None:
    state = tmp_path / "visitor"
    ask = AnnotationStore(shop, state).create(
        kind="question", text="Does it add?", on={"path": "cart.py"}
    )
    task = dispatch(shop, [ask.id], state=state)
    run_task(
        shop,
        task.id,
        agent=fake_agent,
        page_lookup=lambda _: None,
        state=state,
        shared=True,
    )
    assert "## The file" not in fake_agent.prompt_path.read_text()
