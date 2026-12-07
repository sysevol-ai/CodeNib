# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Local messages between tickets: send, hold until done, notices of changes."""

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from codenib.cli import run
from codenib.threads.events import ThreadEvent, ThreadHeader, event_address
from codenib.threads.log_store import ThreadStore
from codenib.threads.mailbox import (
    Mailbox,
    close_mail,
    mark_done,
    notify_changes,
    send_message,
)
from codenib.threads.tickets import (
    StaleDelivery,
    TicketBook,
    TicketBusy,
    ack_inbox,
    claim_inbox,
    open_ticket,
    pending,
    read_inbox,
)

REPO = "acme/widget"
T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def _event(number, kind, ident, at, body=""):
    address = event_address(REPO, number, kind, ident)
    return ThreadEvent(address, number, kind, "ann", at, False, body, {})


def _thread(store, number, body, at="2026-01-01T00:00:00Z"):
    header = ThreadHeader(REPO, number, False, f"thread {number}", "open", "ann", at)
    store.write_header(header)
    store.append(number, [_event(number, "opened", number, at, body)])


@pytest.fixture()
def book(tmp_path):
    store = ThreadStore(REPO, tmp_path / "store")
    for number in (1, 2, 3):
        _thread(store, number, f"Work item {number}")
    book = TicketBook(store)
    for number in (1, 2, 3):
        open_ticket(book, number)
    return book


def test_a_message_is_delivered_by_the_inbox_once(book):
    sent = send_message(book, 2, "Please review the parser change.", sender=1)
    assert sent.status == "delivered" and sent.address.startswith("local:2/msg/")
    assert pending(book, book.get(2)) == 1
    assert pending(book, book.get(1)) == 0  # the sender's inbox gains nothing

    packet = read_inbox(book, book.get(2))
    assert packet.text.startswith("# Local messages for ticket #2")
    assert f"[{sent.address}]" in packet.text
    assert "Please review the parser change." in packet.text
    assert "codenib threads send --to 1 --from 2" in packet.text
    assert read_inbox(book, book.get(2)) is None

    # Local mail and thread news arrive together, local mail first.
    book.store.append(2, [_event(2, "comment", 20, "2026-02-01T00:00:00Z", "Ping")])
    send_message(book, 2, "Rebased on main.", sender=3)
    both = read_inbox(book, book.get(2)).text
    assert both.index("Rebased on main.") < both.index("# Thread update")
    assert "Ping" in both and "Please review" not in both
    assert read_inbox(book, book.get(2)) is None


def test_sending_never_reaches_a_missing_ticket(book):
    with pytest.raises(KeyError):
        send_message(book, 99, "hello")
    with pytest.raises(KeyError):
        send_message(book, 2, "hello", when_done=99)
    with pytest.raises(ValueError):
        send_message(book, 2, "   ")


def test_an_unacked_local_message_is_claimed_again_after_its_lease(book):
    sent = send_message(book, 2, "Run the integration tests.", sender=1)
    first = claim_inbox(book, 2, worker="a", lease_seconds=60, now=lambda: T0)
    assert "Run the integration tests." in first.packet.text
    with pytest.raises(TicketBusy):
        claim_inbox(book, 2, worker="b", now=lambda: T0 + timedelta(seconds=30))

    # Worker a crashed: once its lease ends, b gets the same message.
    later = T0 + timedelta(seconds=61)
    second = claim_inbox(book, 2, worker="b", lease_seconds=60, now=lambda: later)
    assert second.id != first.id and f"[{sent.address}]" in second.packet.text
    with pytest.raises(StaleDelivery):
        ack_inbox(book, 2, first.id)
    ack_inbox(book, 2, second.id)
    assert claim_inbox(book, 2, worker="b", now=lambda: later) is None
    assert pending(book, book.get(2)) == 0


def test_a_message_arriving_during_a_claim_waits_for_the_next(book):
    send_message(book, 2, "first", sender=1)
    delivery = claim_inbox(book, 2, worker="a")
    send_message(book, 2, "second", sender=1)
    ack_inbox(book, 2, delivery.id)
    news = read_inbox(book, book.get(2)).text
    assert "second" in news and "first" not in news


def test_a_when_done_message_waits_until_the_sender_is_done(book):
    sent = send_message(book, 2, "Review my branch.", sender=1, when_done=1)
    assert sent.status == "held" and sent.when_done == 1
    assert read_inbox(book, book.get(2)) is None
    assert pending(book, book.get(2)) == 0
    assert claim_inbox(book, 2, worker="a") is None

    # Other mail still flows past the held message.
    send_message(book, 2, "Unrelated note.", sender=3)
    assert "Review my branch." not in read_inbox(book, book.get(2)).text

    delivered = mark_done(book, 1)
    assert [e.thread for e in delivered] == [2]
    news = read_inbox(book, book.get(2)).text
    assert "Review my branch." in news and "held until #1 was done" in news
    assert Mailbox(book.store).waiting() == []

    # Once done, a new hand-off goes straight through ...
    assert send_message(book, 2, "Also this.", when_done=1).status == "delivered"
    # ... until the ticket is opened again for new work.
    open_ticket(book, 1)
    assert send_message(book, 2, "Next round.", when_done=1).status == "held"


def test_closing_counts_as_done_and_retires_the_mailbox(book):
    send_message(book, 2, "Pick up the docs.", sender=3, when_done=3)
    send_message(book, 3, "Never read.", sender=1, when_done=1)
    book.remove(3)
    delivered = close_mail(book, 3)
    assert [e.thread for e in delivered] == [2]
    assert "Pick up the docs." in read_inbox(book, book.get(2)).text

    # What waited for a closed ticket is dropped, not delivered later.
    assert mark_done(book, 1) == []
    assert [e["status"] for e in Mailbox(book.store).held()] == [
        "delivered",
        "dropped",
    ]
    # A ticket opened again under that number starts with an empty mailbox.
    send_message(book, 2, "for 2", sender=1)
    book.remove(2)
    close_mail(book, 2)
    open_ticket(book, 2)
    assert read_inbox(book, book.get(2)) is None


# ------------------------------------------------------------------- CLI ---


@pytest.fixture()
def cli(tmp_path, capsys):
    store = tmp_path / "store"

    def call(*args, code=0):
        capsys.readouterr()
        status = run(["threads", *args, "--repo", REPO, "--store", str(store)])
        out = capsys.readouterr()
        assert status == code, out.err
        return out.out, out.err

    call.store = store
    return call


def test_send_done_and_claim_from_the_command_line(cli):
    store = ThreadStore(REPO, cli.store)
    for number in (1, 2):
        _thread(store, number, f"Work item {number}")
        cli("open", str(number), "--offline", "--no-anchors", "--output", "/dev/null")

    out, _ = cli("send", "--to", "2", "--from", "1", "Start", "the", "review.")
    address = out.split()[1]
    assert address.startswith("local:2/msg/")
    out, _ = cli("send", "--to", "2", "--from", "1", "--when-done", "1", "Merge it.")
    assert "until ticket #1 is done" in out
    assert "#2 [open, 1 unread" in cli("board")[0]

    out, err = cli("inbox", "2", "--claim", "--worker", "a", "--no-anchors")
    assert "Start the review." in out and "Merge it." not in out
    delivery = err.split()[2]
    assert "is claimed by a" in cli("inbox", "2", "--claim", "--worker", "b", code=3)[1]
    raw, _ = cli("events", address)
    assert raw.startswith(f"[{address}]") and "Start the review." in raw
    cli("ack", "2", delivery)

    _, err = cli("done", "1")
    assert "to ticket #2, which waited for #1" in err
    assert "Merge it." in cli("inbox", "2", "--no-anchors")[0]
    assert cli("inbox", "2", "--no-anchors")[1].startswith("Nothing new")
    assert "no ticket for #9" in cli("send", "--to", "9", "hi", code=2)[1]


# ---------------------------------------------------------- code changes ---

CONFIG = (
    "def parse_config(path):\n"
    "    return open(path).read()\n"
    "\n\n"
    "def load_defaults():\n"
    "    return {}\n"
)
REPORT = "def render_report(rows):\n    return '\\n'.join(rows)\n"


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture()
def worktree(tmp_path):
    """A repository whose branch ``work`` changes ``parse_config`` only."""

    repo = tmp_path / "checkout"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "config.py").write_text(CONFIG)
    (repo / "src" / "report.py").write_text(REPORT)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "work")
    (repo / "src" / "config.py").write_text(
        CONFIG.replace("open(path).read()", "open(path).read() or '{}'")
    )
    _git(repo, "commit", "-qam", "handle empty config")
    return repo


def test_notify_changes_reaches_only_tickets_on_the_changed_symbols(cli, worktree):
    store = ThreadStore(REPO, cli.store)
    bodies = {
        1: "Crash in `parse_config`, see src/config.py:1",
        2: "Done already: `parse_config` at src/config.py:2",
        3: "Make config loading tolerate empty files",
        4: "`render_report` is slow, see src/report.py:1",
        5: "Defaults are wrong in `load_defaults`, src/config.py:5",
        6: "Why does `parse_config` read the whole file?",
    }
    for number, body in bodies.items():
        _thread(store, number, body)
        cli("open", str(number), "--offline", "--checkout", str(worktree),
            "--output", "/dev/null")  # fmt: skip
    book = TicketBook(store)
    assert book.get(5).anchors and book.get(4).anchors  # they follow code too
    cli("done", "2")

    out, _ = cli("notify-changes", "3", "--checkout", str(worktree),
                 "--rev", "main..work")  # fmt: skip
    assert "told ticket #1: `parse_config()`" in out
    assert "told ticket #6: `parse_config()`" in out
    assert "#4" not in out and "#5" not in out and "#2" not in out

    news = read_inbox(book, book.get(1)).text
    assert "code change from ticket #3" in news
    assert "- `parse_config()` in src/config.py" in news
    assert f"git -C {worktree} diff" in news
    for number in (2, 4, 5):
        assert read_inbox(book, book.get(number)) is None

    # Without --rev the range is what HEAD added since it left main; telling
    # twice about the same commits writes nothing new.
    again = json.loads(cli("notify-changes", "3", "--checkout", str(worktree),
                           "--json")[0])  # fmt: skip
    assert again["notified"] == {} and sorted(again["already_notified"]) == [1, 6]
    assert any(s.endswith("parse_config()") for s in again["symbols"])
    assert pending(book, book.get(6)) == 1


def test_notify_changes_reads_the_tickets_own_worktree(tmp_path, worktree):
    store = ThreadStore(REPO, tmp_path / "store")
    _thread(store, 1, "Crash in `parse_config`, see src/config.py:1")
    _thread(store, 3, "Make config loading tolerate empty files")
    book = TicketBook(store)
    open_ticket(book, 1, checkout=worktree)
    open_ticket(book, 3, directory=str(worktree))
    notice = notify_changes(book, 3, worktree, "main")
    assert list(notice.notified) == [1]
    with pytest.raises(ValueError):
        notify_changes(book, 3, worktree, "no-such-branch..work")


# ------------------------------------------------------------------- MCP ---


def test_mcp_tools_send_hold_and_release(book):
    import asyncio

    from codenib.threads.mcp_server import build_server

    server = build_server(REPO, book.store.dir.parents[1], None)

    def call(name, arguments):
        result = asyncio.run(server.call_tool(name, arguments))
        return "".join(part.text for part in result.content)

    sent = call("ticket_send", {"to": 2, "sender": 1, "text": "Take the tests."})
    assert sent.startswith("Sent local:2/msg/")
    held = call(
        "ticket_send", {"to": 2, "sender": 1, "when_done": 1, "text": "Now review."}
    )
    assert "until ticket #1 calls ticket_done" in held
    news = call("ticket_inbox", {"number": 2})
    assert "Take the tests." in news and "Now review." not in news

    assert "Delivered local:2/msg/" in call("ticket_done", {"number": 1})
    address = next(e.address for e in Mailbox(book.store).events_from(2, 1))
    assert "Now review." in call("thread_events", {"ids": [address]})
    claimed = call("ticket_claim", {"number": 2, "worker": "w"})
    assert "Now review." in claimed and "Take the tests." not in claimed


# ------------------------------------------------- races, budget, agent ---


def test_a_ticket_finishing_while_a_hand_off_is_sent_cannot_strand_it(book):
    """The sender sees ticket 1 at work; it reports done before the hold."""

    real_get = book.get
    finished = []

    def get(number):
        if number == 1 and not finished:
            finished.append(True)
            ticket = real_get(number)
            mark_done(book, 1)  # another worker, in between
            return ticket
        return real_get(number)

    book.get = get
    sent = send_message(book, 2, "Review my branch.", sender=1, when_done=1)
    book.get = real_get
    assert finished and sent.status == "delivered"
    assert Mailbox(book.store).waiting() == []
    assert "Review my branch." in read_inbox(book, book.get(2)).text


def test_local_mail_fits_the_inbox_budget_and_the_rest_waits(book):
    for index in range(12):
        send_message(book, 2, f"Note {index}: " + "detail " * 60, sender=1)
    first = read_inbox(book, book.get(2), budget=400)
    assert first.tokens <= 400
    assert "Note 0:" in first.text and "Note 11:" not in first.text
    assert "more wait for the next inbox read" in first.text
    delivered = first.text.count("[local:2/msg/")
    assert pending(book, book.get(2)) == 12 - delivered

    # Each later read carries on where the last stopped; nothing is skipped.
    seen = delivered
    while (packet := read_inbox(book, book.get(2), budget=400)) is not None:
        seen += packet.text.count("[local:2/msg/")
    assert seen == 12

    # One message larger than the budget is shortened, never left blocking.
    sent = send_message(book, 2, "huge " * 3000, sender=1)
    packet = read_inbox(book, book.get(2), budget=300)
    assert packet.tokens <= 400
    assert f"read it all with `codenib threads events {sent.address}`" in packet.text
    assert read_inbox(book, book.get(2)) is None


def test_mail_and_thread_news_share_the_budget(book):
    send_message(book, 2, "word " * 2000, sender=1)
    book.store.append(2, [_event(2, "comment", 21, "2026-02-01T00:00:00Z", "Ping")])
    packet = read_inbox(book, book.get(2), budget=600)
    assert "Ping" in packet.text and "cut for budget" in packet.text
    assert packet.text.index("# Local messages") < packet.text.index("Ping")


def _agent_home(tmp_path):
    from codenib.threads.agent import AgentHome

    store = ThreadStore(REPO, tmp_path / "agent-store")
    for number in (7, 8):
        _thread(store, number, f"Work item {number}")
    book = TicketBook(store)
    for number in (7, 8):
        open_ticket(book, number)
    return AgentHome(book)


def test_the_agents_first_briefing_keeps_claimed_local_mail(tmp_path):
    from codenib.threads.agent import RunResult, check_decision, run_pass

    home = _agent_home(tmp_path)
    send_message(home.book, 7, "Triage this before the release.", sender=8)
    prompts = []

    def agent(system, prompt, cwd, read_dirs=()):
        prompts.append(prompt)
        decision = {"action": "nothing", "body": "", "notes": "", "reason": "ok",
                    "follow_up_hours": 0, "follow_up_note": ""}  # fmt: skip
        return RunResult(check_decision(decision), "", 1.0)

    agent.timeout = 60
    run_pass(home, agent, checkout=tmp_path, now=lambda: T0)
    first = next(p for p in prompts if "Work item 7" in p)
    assert "you have not read this thread before" in first
    assert "Triage this before the release." in first
    assert pending(home.book, home.book.get(7)) == 0


def test_the_agent_closing_a_finished_ticket_closes_its_mail(tmp_path):
    from codenib.threads.agent import _close_finished

    home = _agent_home(tmp_path)
    book = home.book
    send_message(book, 8, "Start once #7 is merged.", sender=7, when_done=7)
    send_message(book, 7, "Never read.", sender=8, when_done=8)
    book.store.append(7, [_event(7, "closed", 70, "2026-02-01T00:00:00Z")])
    read_inbox(book, book.get(7))
    home.update_state(7, opened_by_agent=True, briefed=True)

    assert _close_finished(home, lambda: T0) == [7]
    assert "Start once #7 is merged." in read_inbox(book, book.get(8)).text
    assert [e["status"] for e in Mailbox(book.store).held()] == [
        "delivered",
        "dropped",
    ]
