# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Pages are written when asked for; "write all pages" is a switch."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.page_writer import (
    PageWriter,
    page_order,
    save_write_all,
    write_all_enabled,
)

TREE = [
    {"id": "core", "children": [{"id": "core-loop", "children": []}]},
    {"id": "overview", "children": []},
    {"id": "web", "children": []},
]


def _wait(condition, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_pages_are_written_overview_first_then_level_by_level():
    assert page_order(TREE) == ["overview", "core", "web", "core-loop"]


def test_the_setting_survives_a_restart(tmp_path):
    assert write_all_enabled(tmp_path) is False
    save_write_all(tmp_path, True)
    assert write_all_enabled(tmp_path) is True
    save_write_all(tmp_path, False)
    assert write_all_enabled(tmp_path) is False


def test_the_writer_writes_only_unwritten_pages():
    written = {"overview"}
    done = []
    writer = PageWriter()

    def write(page):
        done.append(page)
        written.add(page)

    assert writer.start("r", lambda: page_order(TREE), lambda p: p in written, write)
    assert _wait(lambda: not writer.running("r"))
    assert sorted(done) == ["core", "core-loop", "web"]


def test_stopping_starts_no_new_page():
    gate = threading.Event()
    done = []
    writer = PageWriter()

    def write(page):
        done.append(page)
        gate.wait(5)

    pages = [f"p{i}" for i in range(10)]
    writer.start("r", lambda: pages, lambda p: False, write)
    assert _wait(lambda: len(done) >= 1)
    writer.stop("r")
    gate.set()
    assert _wait(lambda: not writer.running("r"))
    # Only the pages already being written finished.
    assert len(done) <= 3


class _Builder:
    def __init__(self):
        self.written = {"overview"}
        self.asked = []

    def cached_page_tree(self):
        return TREE

    def page_tree(self):
        return TREE

    def cached_page(self, page_id):
        return {"id": page_id} if page_id in self.written else None

    def earlier_page(self, page_id):
        return None

    def page(self, page_id):
        self.asked.append(page_id)
        self.written.add(page_id)
        return {"id": page_id}


def test_write_all_is_off_until_turned_on_and_then_writes(monkeypatch, tmp_path):
    builder = _Builder()
    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=str(tmp_path / "repo")))

    @contextmanager
    def pinned(repo_id):
        yield bundle

    monkeypatch.setattr(web_app, "_pinned_bundle", pinned)
    monkeypatch.setattr(web_app, "_wiki", lambda repo_id, bundle=None: builder)
    monkeypatch.setattr(web_app, "_wiki_state_dir", lambda bundle: tmp_path / "state")
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_PAGE_WRITER", PageWriter())
    client = TestClient(web_app.app)

    progress = client.get("/api/repos/r/wiki-progress").json()
    assert progress["write_all"] is False and progress["writing"] is False
    assert progress["can_write"] is True
    time.sleep(0.2)
    assert builder.asked == []  # nothing is written unasked

    assert client.post("/api/repos/r/wiki/write-all", json={"on": True}).json() == {
        "write_all": True
    }
    assert _wait(lambda: builder.written >= {"overview", "core", "web", "core-loop"})
    progress = client.get("/api/repos/r/wiki-progress").json()
    assert progress["write_all"] is True
    assert sorted(progress["written"]) == ["core", "core-loop", "overview", "web"]

    client.post("/api/repos/r/wiki/write-all", json={"on": False})
    assert client.get("/api/repos/r/wiki-progress").json()["write_all"] is False
