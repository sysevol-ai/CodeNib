# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Serving a project's web page, and taking a picture of one."""

import json
import socket
import sys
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
    for _ in range(100):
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
