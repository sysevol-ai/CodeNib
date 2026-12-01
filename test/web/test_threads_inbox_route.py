# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The threads inbox of a local Wiki: a read-only peek, discard and send."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.threads import outbox as outbox_module
from codenib.threads.agent import AgentHome
from codenib.threads.events import ThreadEvent, ThreadHeader, event_address
from codenib.threads.log_store import ThreadStore
from codenib.threads.tickets import Ticket, TicketBook
from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"
REPO = "acme/widget"


def _event(number: int, ident: int, at: str, body: str = "") -> ThreadEvent:
    address = event_address(REPO, number, "comment", ident)
    return ThreadEvent(address, number, "comment", "ann", at, False, body, {})


def _thread(store: ThreadStore, number: int, *, is_pr: bool, at: str) -> None:
    header = ThreadHeader(REPO, number, is_pr, f"thread {number}", "open", "ann", at)
    store.write_header(header)
    store.append(number, [_event(number, number * 10, at, "opened")])


def _snapshot(folder: Path) -> dict:
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ThreadStore:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    store = ThreadStore(REPO)
    _thread(store, 7, is_pr=False, at="2026-01-01T00:00:00Z")
    _thread(store, 9, is_pr=True, at="2026-01-02T00:00:00Z")
    store.append(7, [_event(7, 71, "2026-01-05T00:00:00Z", "Any news?")])
    book = TicketBook(store)
    # Ticket 7 has read only the opening post; ticket 9 has read everything.
    book.put(Ticket(number=7, threads=[7], positions={"7": 1}))
    book.put(Ticket(number=9, threads=[9], positions={"9": 1}))
    outbox = AgentHome(book).outbox
    gone = outbox.file(9, "reply", "Old.", now="2026-01-03T00:00:00Z")
    gone.status = "discarded"
    outbox.put(gone)
    outbox.file(
        7, "reply", "Fixed in #9.", reason="a fix exists", now="2026-01-06T00:00:00Z"
    )
    outbox.file(9, "question", "Merge it?", now="2026-01-07T00:00:00Z")
    return store


@pytest.fixture
def client(store: ThreadStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    names = {"widget": REPO, "local": "my-widget"}
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (checkout, names.get(repo_id, "acme/other")),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    client = TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )
    client.checkout = checkout  # type: ignore[attr-defined]
    return client


def test_the_inbox_lists_tickets_and_waiting_drafts_without_reading_them(
    client: TestClient, store: ThreadStore
) -> None:
    before = _snapshot(store.dir)

    inbox = client.get("/api/repos/widget/threads/inbox")

    assert inbox.status_code == 200, inbox.text
    body = inbox.json()
    assert body["available"] is True and body["repo"] == REPO
    assert body["tickets"] == [
        {
            "id": 7,
            "title": "thread 7",
            "thread": 7,
            "url": "https://github.com/acme/widget/issues/7",
            "unread": 1,
            "updated": "2026-01-05T00:00:00Z",
            "state": "open",
            "kind": "issue",
        },
        {
            "id": 9,
            "title": "thread 9",
            "thread": 9,
            "url": "https://github.com/acme/widget/pull/9",
            "unread": 0,
            "updated": "2026-01-02T00:00:00Z",
            "state": "open",
            "kind": "pull_request",
        },
    ]
    drafts = body["drafts"]
    assert [(d["ticket"], d["kind"], d["text"]) for d in drafts] == [
        (9, "question", "Merge it?"),
        (7, "reply", "Fixed in #9."),
    ]
    assert drafts[1]["url"] == "https://github.com/acme/widget/issues/7"
    assert drafts[1]["created"] == "2026-01-06T00:00:00Z"
    assert drafts[1]["reason"] == "a fix exists"
    # A peek: no cursor moved, no lease taken, nothing written.
    assert _snapshot(store.dir) == before


def test_a_repository_without_threads_is_not_available(client: TestClient) -> None:
    inbox = client.get("/api/repos/other/threads/inbox").json()
    assert inbox == {"available": False, "tickets": [], "drafts": []}


def test_the_store_is_found_from_the_github_origin(client: TestClient) -> None:
    subprocess.run(["git", "-C", str(client.checkout), "init", "-q"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(client.checkout),
            "remote",
            "add",
            "origin",
            "https://github.com/acme/widget.git",
        ],
        check=True,
    )
    assert client.get("/api/repos/local/threads/inbox").json()["available"] is True


def test_a_draft_can_be_discarded_once(client: TestClient, store: ThreadStore) -> None:
    (reply,) = [
        d
        for d in client.get("/api/repos/widget/threads/inbox").json()["drafts"]
        if d["kind"] == "reply"
    ]

    dropped = client.post(f"/api/repos/widget/threads/drafts/{reply['id']}/discard")

    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["status"] == "discarded"
    again = client.post(f"/api/repos/widget/threads/drafts/{reply['id']}/discard")
    assert again.status_code == 409
    assert (
        client.post("/api/repos/widget/threads/drafts/nope/discard").status_code == 404
    )
    assert (
        client.post("/api/repos/widget/threads/drafts/..%2Fx/discard").status_code
        == 404
    )
    drafts = client.get("/api/repos/widget/threads/inbox").json()["drafts"]
    assert [d["kind"] for d in drafts] == ["question"]


def test_a_reply_draft_is_sent_with_the_persons_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    posted = []

    def post_comment(repo, number, body, *, token, api_url):
        posted.append((repo, number, body, token, api_url))
        return {"id": 5, "html_url": "https://github.com/acme/widget/issues/7#c5"}

    monkeypatch.setattr(outbox_module, "post_comment", post_comment)
    monkeypatch.setattr(
        "codenib.threads.github_source.resolve_token", lambda: "person-token"
    )
    drafts = client.get("/api/repos/widget/threads/inbox").json()["drafts"]
    reply = next(d for d in drafts if d["kind"] == "reply")
    question = next(d for d in drafts if d["kind"] == "question")

    sent = client.post(f"/api/repos/widget/threads/drafts/{reply['id']}/send")

    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"
    assert sent.json()["comment_url"].endswith("#c5")
    ((repo, number, body, token, api_url),) = posted
    assert (repo, number, token) == (REPO, 7, "person-token")
    assert body.startswith("Fixed in #9.") and outbox_module.AGENT_MARK in body
    assert api_url == "https://api.github.com"
    refused = client.post(f"/api/repos/widget/threads/drafts/{question['id']}/send")
    assert refused.status_code == 409 and len(posted) == 1


def test_sending_needs_a_token(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("codenib.threads.github_source.resolve_token", lambda: None)
    drafts = client.get("/api/repos/widget/threads/inbox").json()["drafts"]
    reply = next(d for d in drafts if d["kind"] == "reply")

    refused = client.post(f"/api/repos/widget/threads/drafts/{reply['id']}/send")

    assert refused.status_code == 409 and "GH_TOKEN" in refused.json()["detail"]


def test_the_inbox_needs_the_local_session(store: ThreadStore, monkeypatch) -> None:
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    wrong = TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": "nope"},
    )
    assert wrong.get("/api/repos/widget/threads/inbox").status_code == 403
    monkeypatch.delenv(routes.TOKEN_ENV)
    none = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    assert none.get("/api/repos/widget/threads/inbox").status_code == 404
