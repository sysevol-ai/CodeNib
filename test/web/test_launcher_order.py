"""The local Wiki's launcher: what starts when, so the window opens sooner."""

from __future__ import annotations

from pathlib import Path

import pytest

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
