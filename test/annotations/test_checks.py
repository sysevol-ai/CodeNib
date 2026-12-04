# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change's tests run on the person's Python, never on CodeNib.app's own."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from codenib.annotations import checks


def _python_at(folder: Path, name: str = "python3") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / name
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    return program


def test_checkout_virtual_environment_comes_first(tmp_path, monkeypatch):
    venv = _python_at(tmp_path / "repo" / ".venv" / "bin", "python")
    monkeypatch.setenv("PATH", str(_python_at(tmp_path / "elsewhere").parent))

    assert checks._python(tmp_path / "repo") == str(venv)


def test_the_apps_own_python_is_skipped(tmp_path, monkeypatch):
    app_bin = tmp_path / "CodeNib.app" / "Contents" / "Resources" / "python" / "bin"
    bundled = _python_at(app_bin, "python3.12")
    _python_at(app_bin)
    own = _python_at(tmp_path / "usr" / "bin")
    monkeypatch.setattr(sys, "executable", str(bundled))
    monkeypatch.setenv("PATH", os.pathsep.join([str(app_bin), str(own.parent)]))

    assert checks._python(tmp_path / "repo") == str(own)


def test_outside_the_app_the_first_python_on_path_is_used(tmp_path, monkeypatch):
    first = _python_at(tmp_path / "a")
    _python_at(tmp_path / "b")
    monkeypatch.setattr(sys, "executable", str(first))
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(first.parent), str(tmp_path / "b")])
    )

    assert checks._python(tmp_path / "repo") == str(first)


def test_missing_pytest_names_the_interpreter():
    summary = checks._summary(
        "pytest", "/usr/bin/python3: No module named pytest\n", 1, "/usr/bin/python3"
    )

    assert summary == "pytest is not installed for this Python (/usr/bin/python3)"
