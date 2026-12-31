"""The local Wiki's launcher: what starts when, so the window opens sooner."""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.request
from pathlib import Path

import pytest

from codenib._module_command import module_command
from codenib.web import launcher
from codenib.web.local import LocalWiki


class _Process:
    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.returncode = 0

    def poll(self) -> int:
        return 0  # exits at once, so the launcher returns


def test_the_frontend_starts_while_the_api_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<!doctype html>")
    steps: list[str] = []

    def popen(argv: list[str], **_kwargs: object) -> _Process:
        steps.append("start api" if "uvicorn" in argv else "start frontend")
        return _Process(argv)

    def wait(url: str, _process: object, **_kwargs: object) -> None:
        steps.append("wait api" if url.endswith("/api/health") else "wait frontend")

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher, "_wait_for_http", wait)
    monkeypatch.setattr(launcher, "_stop", lambda _process: None)
    monkeypatch.setattr(launcher, "_stop_on_sigterm", lambda: None)
    monkeypatch.setattr(launcher, "_repository_slug", lambda _path: "calc")
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    local = LocalWiki(
        repo_path=tmp_path,
        manifest_path=tmp_path / "manifest.json",
        data_dir=tmp_path,
        config_path=tmp_path / "config.yaml",
        repo_id="calc",
    )

    launcher.launch_local_wiki(
        local,
        frontend_dir=frontend,
        api_host="127.0.0.1",
        api_port=53297,
        frontend_host="127.0.0.1",
        frontend_port=53296,
        install_frontend=False,
        open_browser=False,
    )

    assert steps == ["start api", "start frontend", "wait api", "wait frontend"]
    assert launcher.POLL_SECONDS <= 0.1


def _standby(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str):
    """``start_standby`` with a stand-in for the module it runs."""

    package = tmp_path / "stand_in.py"
    package.write_text(body)
    real = launcher.subprocess.Popen

    def popen(argv: list[str], **kwargs: object):
        assert argv == module_command("codenib.web.standby")
        return real([argv[0], str(package)], **kwargs)

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    return launcher.start_standby()


def test_a_standby_is_told_what_to_serve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told = tmp_path / "told.json"
    body = f"import sys\nopen({str(told)!r}, 'w').write(sys.stdin.readline())\n"
    process = _standby(tmp_path, monkeypatch, body)

    assert launcher._serve_with(process, "127.0.0.1", 4321, {"A": "b"})
    process.wait(timeout=60)

    given = json.loads(told.read_text())
    assert given == {"host": "127.0.0.1", "port": 4321, "env": {"A": "b"}}


def test_a_standby_that_died_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _standby(tmp_path, monkeypatch, "raise SystemExit(1)\n")
    process.wait(timeout=60)

    assert not launcher._serve_with(process, "127.0.0.1", 4321, {})
    assert not launcher._serve_with(None, "127.0.0.1", 4321, {})
    launcher.stop_standby(process)


def test_a_standby_with_nothing_to_serve_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _standby(tmp_path, monkeypatch, "import sys\nsys.stdin.readline()\n")

    launcher.stop_standby(process)

    assert process.poll() is not None


def test_a_standby_serves_the_page_it_is_told_of(tmp_path: Path) -> None:
    """The real one: it loads the API before it is told the settings, and must
    still answer the page on the port they name."""

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    page = "http://127.0.0.1:4310"
    config = tmp_path / "config.yaml"
    config.write_text(
        json.dumps({"data_dir": str(tmp_path / "data"), "cors_origins": [page]})
    )
    process = launcher.start_standby()
    try:
        env = {**os.environ, "CODENIB_DEMO_CONFIG": str(config)}
        assert launcher._serve_with(process, "127.0.0.1", port, env)
        ask = urllib.request.Request(
            f"http://127.0.0.1:{port}/openapi.json", headers={"Origin": page}
        )
        deadline = time.monotonic() + 60
        while True:
            try:
                with urllib.request.urlopen(ask, timeout=5) as answer:
                    allowed = answer.headers.get("access-control-allow-origin")
                break
            except OSError:
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
        assert allowed == page
    finally:
        launcher._stop(process)
