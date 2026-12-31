# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Serving a project's web page, and taking a picture of one."""

import json
import os
import socket
import sys
import threading
import time
import urllib.request

import pytest

from codenib.annotations import page_shot, previews, prompt


def _free_port():
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text("<h1>Hello</h1>")
    yield folder
    previews.stop_all()


def _answered(folder):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        shown = previews.status(folder, folder)
        if shown["url"] or not shown["running"]:
            break
        time.sleep(0.1)
    return shown


def test_files_are_served_until_it_is_stopped(site):
    previews.start(site, site, previews.FILES)
    url = _answered(site)["url"]
    assert b"Hello" in urllib.request.urlopen(url, timeout=5).read()

    previews.stop(site)
    assert not previews.status(site, site)["running"]
    with pytest.raises(OSError):
        urllib.request.urlopen(url, timeout=2)


def test_a_command_is_followed_to_the_address_it_prints_and_kept(site):
    port = _free_port()
    command = f"{sys.executable} -m http.server {port} --bind 127.0.0.1"
    previews.start(site, site, command)
    # http.server prints it in brackets, as (http://127.0.0.1:port/).
    assert _answered(site)["url"] == f"http://127.0.0.1:{port}/"
    assert previews.commands(site, site)[0]["command"] == command


def test_a_command_that_ends_says_what_it_printed(site):
    previews.start(site, site, "echo no such script; exit 3")
    shown = _answered(site)
    assert not shown["running"] and not shown["url"]
    assert "no such script" in shown["log"]
    with pytest.raises(previews.PreviewError):
        previews.start(site, site, "  ")


def test_what_the_project_names_is_offered(site):
    (site / ".claude").mkdir()
    (site / ".claude" / "launch.json").write_text(
        json.dumps(
            {
                "configurations": [
                    {
                        "name": "book",
                        "runtimeExecutable": "python3",
                        "runtimeArgs": ["build.py", "serve"],
                        "port": 3000,
                    }
                ]
            }
        )
    )
    (site / "package.json").write_text(
        json.dumps({"scripts": {"dev": "vite", "test": "vitest"}})
    )
    (site / "pnpm-lock.yaml").touch()
    assert previews.commands(site, site) == [
        {"name": "book", "command": "python3 build.py serve", "port": 3000},
        {"name": "dev", "command": "pnpm run dev", "port": None},
    ]


CHATTY = """
import http.server, threading, time
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *said): pass
served = http.server.HTTPServer(("127.0.0.1", 0), Quiet)
print("Proxy created: /api -> http://localhost:{other}", flush=True)
print(f"Local: http://localhost:{{served.server_port}}/", flush=True)
threading.Thread(target=served.serve_forever).start()
time.sleep(1.5)
print("built again\\n" * 30000, flush=True)
"""


def test_the_address_is_the_pages_own_and_stays_known(site, tmp_path):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        (tmp_path / "chatty.py").write_text(CHATTY.format(other=port))
        previews.start(site, site, f"{sys.executable} {tmp_path / 'chatty.py'}")
        url = _answered(site)["url"]
        assert url and str(port) not in url
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if "built again" in previews.status(site, site)["log"]:
                break
            time.sleep(0.1)
        assert previews.status(site, site)["url"] == url


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_no_server_is_left_running(site, monkeypatch):
    made = []

    class Kept(previews._Server):
        def __init__(self, *args):
            super().__init__(*args)
            made.append(self.process.pid)

    monkeypatch.setattr(previews, "_Server", Kept)
    # Two windows start one at the same moment.
    begin = [
        threading.Thread(target=previews.start, args=(site, site, f"sleep 6{n}"))
        for n in range(3)
    ]
    for each in begin:
        each.start()
    for each in begin:
        each.join()
    assert len(made) == 3 and sum(map(_alive, made)) == 1
    # Ones that do not listen are ended together, soon enough for the app.
    for n in range(3):
        other = site / str(n)
        other.mkdir()
        previews.start(other, other, "trap '' TERM; sleep 60; sleep 60")
    began = time.monotonic()
    previews.stop_all()
    assert not any(map(_alive, made)) and time.monotonic() - began < 6


def test_a_server_stopped_while_it_is_asked_about_says_nothing(site):
    previews.start(site, site, "echo hello; sleep 60")
    server = previews._servers[previews._key(site)]
    assert "hello" in server.said()
    server.stop()  # by another request, after this one had found it

    shown = previews.status(site, site)

    assert (shown["running"], shown["url"], shown["log"]) == (False, "", "")
    previews.stop(site)


def test_a_port_in_use_is_not_taken_for_the_project(site):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        with pytest.raises(previews.PreviewError, match="in use"):
            previews.start(site, site, "sleep 5", other.getsockname()[1])


def test_the_agent_is_told_only_of_a_browser_that_is_there(monkeypatch):
    monkeypatch.setattr(page_shot, "browser", lambda: None)
    assert prompt.page_tool() == ""
    monkeypatch.setattr(page_shot, "browser", lambda: "/usr/bin/chrome")
    assert "page_shot.py URL OUT.png" in prompt.page_tool()


def test_a_picture_that_cannot_be_drawn_is_an_error(tmp_path, monkeypatch, capsys):
    program = tmp_path / "browser"
    program.write_text("#!/bin/sh\necho it broke >&2\nexit 1\n")
    program.chmod(0o755)
    monkeypatch.setenv("CODENIB_BROWSER", str(program))
    out = tmp_path / "page.png"
    assert page_shot.main(["http://localhost:1/", str(out)]) == 1
    assert "it broke" in capsys.readouterr().err
    assert page_shot.main(["http://localhost:1/", str(out), "wide"]) == 2
