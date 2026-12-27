# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""CodeNib's own processes never import what the opened project holds."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from codenib._module_command import module_command

ENV = {k: v for k, v in os.environ.items() if k != "PYTHONSAFEPATH"}

needs_safe_path = pytest.mark.skipif(
    sys.version_info < (3, 11), reason="python -P came with 3.11"
)


@needs_safe_path
@pytest.mark.parametrize("name", ["argparse", "json", "codenib"])
def test_a_projects_own_files_do_not_stand_in(tmp_path: Path, name: str) -> None:
    (tmp_path / f"{name}.py").write_text("raise SystemExit('the project ran')\n")

    done = subprocess.run(
        module_command("codenib", "--version"),
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert (done.returncode, done.stderr) == (0, "")
    assert "codenib" in done.stdout.lower()


@needs_safe_path
def test_the_api_server_is_not_told_to_look_in_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.web import launcher
    from codenib.web.local import LocalWiki

    (tmp_path / "index.html").write_text("<!doctype html>")
    started: list[list[str]] = []

    class Ended:
        returncode = 0

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(
        launcher.subprocess, "Popen", lambda argv, **_: started.append(argv) or Ended()
    )
    monkeypatch.setattr(launcher, "_wait_for_http", lambda *_a, **_k: None)
    monkeypatch.setattr(launcher, "_stop", lambda _process: None)
    monkeypatch.setattr(launcher, "_stop_on_sigterm", lambda: None)
    monkeypatch.setattr(launcher, "_repository_slug", lambda _path: "calc")
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    launcher.launch_local_wiki(
        LocalWiki(
            repo_path=tmp_path,
            manifest_path=tmp_path / "manifest.json",
            data_dir=tmp_path,
            config_path=tmp_path / "config.yaml",
            repo_id="calc",
        ),
        frontend_dir=tmp_path,
        api_host="127.0.0.1",
        api_port=53297,
        frontend_host="127.0.0.1",
        frontend_port=53296,
        install_frontend=False,
        open_browser=False,
    )

    api, frontend = started
    assert api[1] == frontend[1] == "-P"
    # uvicorn puts this folder first; its default is the current one.
    home = Path(api[api.index("--app-dir") + 1])
    assert (home / "codenib" / "web" / "app.py").is_file()
