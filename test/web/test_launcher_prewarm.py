# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Writing a Wiki's pages in the background, Overview first."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from codenib.web.launcher import _page_order, prewarm_pages


def test_overview_first_then_top_level_then_children() -> None:
    tree = [
        {"id": "client", "children": [{"id": "send"}, {"id": "stream"}]},
        {"id": "overview", "children": []},
        {"id": "auth"},
    ]
    assert _page_order(tree) == ["overview", "client", "auth", "send", "stream"]
    # A folder outline nests deeper: every level is written, in turn.
    deep = [{"id": "cli", "children": [{"id": "parser", "children": [{"id": "json"}]}]}]
    assert _page_order(deep) == ["cli", "parser", "json"]
    assert _page_order([]) == []


def test_prewarm_requests_every_page_and_counts_failures() -> None:
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            seen.append(self.path)
            if self.path == "/api/repos/demo/wiki":
                body = json.dumps(
                    {
                        "pages": [
                            {"id": "overview"},
                            {"id": "a", "children": [{"id": "b"}]},
                        ]
                    }
                ).encode()
                self.send_response(200)
            elif self.path.startswith("/api/repos/demo/wiki/b"):
                body, _ = b"{}", self.send_response(500)
            else:
                body = b"{}"
                self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        written, total = prewarm_pages(
            f"http://127.0.0.1:{server.server_address[1]}", "demo", workers=3
        )
    finally:
        server.shutdown()
    assert (written, total) == (2, 3)
    assert seen[0] == "/api/repos/demo/wiki"
    # Every page is asked for at once (the Overview submitted first) ...
    assert sorted(seen[1:4]) == [
        "/api/repos/demo/wiki/a?materialize_media=false",
        "/api/repos/demo/wiki/b?materialize_media=false",
        "/api/repos/demo/wiki/overview?materialize_media=false",
    ]
    # ... and the failed page once more after the rest, then left.
    assert seen[4:] == ["/api/repos/demo/wiki/b?materialize_media=false"]


def test_a_page_refused_while_another_was_written_is_written_on_the_second_pass():
    refused = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            if self.path == "/api/repos/demo/wiki":
                body = json.dumps({"pages": [{"id": "overview"}, {"id": "a"}]})
                body = body.encode()
                self.send_response(200)
            elif self.path.startswith("/api/repos/demo/wiki/a") and not refused:
                # The generation lock was held past its wait: 503 Busy.
                refused.append(self.path)
                body, _ = b"{}", self.send_response(503)
            else:
                body = b"{}"
                self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = prewarm_pages(
            f"http://127.0.0.1:{server.server_address[1]}", "demo", workers=2
        )
    finally:
        server.shutdown()
    assert refused and result == (2, 2)


def test_prewarm_writes_eight_pages_at_once_by_default(monkeypatch) -> None:
    from codenib.web.launcher import prewarm_workers

    monkeypatch.delenv("CODENIB_PREWARM_WORKERS", raising=False)
    assert prewarm_workers() == 8
    monkeypatch.setenv("CODENIB_PREWARM_WORKERS", "6")
    assert prewarm_workers() == 6
    monkeypatch.setenv("CODENIB_PREWARM_WORKERS", "99")
    assert prewarm_workers() == 8
    monkeypatch.setenv("CODENIB_PREWARM_WORKERS", "x")
    assert prewarm_workers() == 8
