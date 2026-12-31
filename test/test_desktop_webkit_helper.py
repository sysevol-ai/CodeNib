# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The WebKit helper for Linux asks the Playwright that the window check uses.

``desktop/app/tools/webkit-linux.py`` fetches the WebKit build that one
Playwright version expects. ``check.mjs`` then opens the window with the
Playwright that ``PLAYWRIGHT_FROM`` names, or else with the one ``web/``
installs. If the helper asked another Playwright, it would prepare a build
that the check does not look for.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = "desktop/app/tools/webkit-linux.py"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _playwright(package: Path, version: str, revision: str) -> Path:
    """A stand-in for the Playwright installed beside ``package``."""

    modules = package.parent / "node_modules"
    for name in ("playwright", "playwright-core"):
        (modules / name).mkdir(parents=True)
        (modules / name / "package.json").write_text(
            json.dumps({"name": name, "version": version}), encoding="utf-8"
        )
    (modules / "playwright-core" / "browsers.json").write_text(
        json.dumps({"browsers": [{"name": "webkit", "revision": revision}]}),
        encoding="utf-8",
    )
    package.write_text("{}", encoding="utf-8")
    return package


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """The helper inside a checkout of its own, run from a folder outside it."""

    copy = tmp_path / "checkout" / HELPER
    copy.parent.mkdir(parents=True)
    shutil.copy(ROOT / HELPER, copy)
    spec = importlib.util.spec_from_file_location("webkit_linux", copy)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("PLAYWRIGHT_FROM", raising=False)
    # A Playwright installed for the whole machine must not answer instead.
    monkeypatch.delenv("NODE_PATH", raising=False)
    return module


def test_default_is_the_playwright_web_installs(helper, tmp_path):
    _playwright(tmp_path / "checkout/web/package.json", "1.2.3", "2100")

    assert helper.expected() == ("1.2.3", "2100")


def test_named_package_wins(helper, tmp_path, monkeypatch):
    _playwright(tmp_path / "checkout/web/package.json", "1.2.3", "2100")
    other = _playwright(tmp_path / "other/package.json", "4.5.6", "2200")
    monkeypatch.setenv("PLAYWRIGHT_FROM", str(other))

    assert helper.expected() == ("4.5.6", "2200")


def test_no_playwright_says_where_it_looked(helper, tmp_path):
    with pytest.raises(SystemExit) as stopped:
        helper.expected()

    said = str(stopped.value)
    assert str(tmp_path / "checkout/web/package.json") in said
    assert "PLAYWRIGHT_FROM" in said


def test_the_window_check_has_the_same_default():
    check = (ROOT / "desktop/app/tools/check.mjs").read_text(encoding="utf-8")
    default = 'PLAYWRIGHT_FROM || path.join(here, "../../../web/package.json")'

    assert default in check
