# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Grammars load from CodeNib's own copy when an install carries one."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from codenib import grammars

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def pack(monkeypatch):
    """A stand-in for the language pack that records what it is asked."""

    calls: list = []

    class Manager:
        def __init__(self, folder):
            self.folder = Path(folder)

        @classmethod
        def with_cache_dir(cls, _version, folder):
            return cls(folder)

        def lib_path(self, name):
            return str(self.folder / f"libtree_sitter_{name}.so")

        def ensure_languages(self, names):
            for name in names:
                Path(self.lib_path(name)).write_text(name)

    monkeypatch.setattr(
        grammars,
        "language_pack",
        SimpleNamespace(
            DownloadManager=Manager,
            PackConfig=lambda cache_dir: cache_dir,
            configure=lambda folder: calls.append(("configure", folder)),
            get_language=lambda name: calls.append(("language", name)),
            get_parser=lambda name: calls.append(("parser", name)),
        ),
    )
    monkeypatch.setattr(grammars, "_configured", False)
    return calls


def test_carried_grammars_are_used_once_configured(pack, monkeypatch, tmp_path):
    monkeypatch.setattr(grammars, "CARRIED", tmp_path)
    grammars.get_language("python")
    grammars.get_parser("tsx")
    assert pack == [
        ("configure", str(tmp_path)),
        ("language", "python"),
        ("parser", "tsx"),
    ]


def test_an_install_without_grammars_keeps_the_packs_cache(pack, monkeypatch, tmp_path):
    monkeypatch.setattr(grammars, "CARRIED", tmp_path / "absent")
    grammars.get_language("python")
    assert pack == [("language", "python")]


def test_carry_copies_every_grammar_and_nothing_else(pack, tmp_path):
    folder = tmp_path / "carried"
    grammars.carry(folder)
    assert {path.name for path in folder.iterdir()} == {
        f"libtree_sitter_{name}.so" for name in grammars.grammar_languages()
    }


def test_code_loads_grammars_only_through_this_module():
    """A grammar loaded around it is missing from the app until the network is."""

    direct = re.compile(r"tree_sitter_language_pack\b.*\bget_(language|parser)\b")
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "codenib").rglob("*.py")
        if direct.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_the_app_is_built_with_its_grammars():
    script = (ROOT / "desktop/scripts/bundle-python.sh").read_text(encoding="utf-8")
    carried = script.index('"$PY" -P -m codenib.grammars')
    assert carried < script.index("codesign --force"), "grammars must be signed"
    smoke = (ROOT / "desktop/scripts/smoke-bundle.sh").read_text(encoding="utf-8")
    assert "HTTPS_PROXY=http://127.0.0.1:9" in smoke
