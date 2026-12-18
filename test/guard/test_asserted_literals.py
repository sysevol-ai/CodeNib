# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Prioritize a changed default without crediting it as an executed statement."""

import json

import pytest

from codenib.guard.asserted_literals import (
    confirmed_assertion_reads,
    plan_assertion_reads,
)
from codenib.guard.check_diagnosis import check_diagnosis
from codenib.guard.verify import render_verification, verify


@pytest.fixture
def messages(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = (
        "def translate(s): return s\n"
        "class Form:\n"
        "    labels = {'bad': translate('Unknown '\n"
        "                                'selection')}\n"
        "\n"
        "    def message(self):\n"
        "        return self.labels['bad']\n"
    )
    git_repo.commit(
        {
            "forms.py": source,
            "test_forms.py": (
                "from forms import Form\n"
                "import unittest\n"
                "def test_default():\n"
                "    assert Form().message() == 'Unknown selection'\n"
                "class TestLegacy(unittest.TestCase):\n"
                "    def test_nested(self):\n"
                "        self.assertEqual(\n"
                "            {'errors': [Form().message()]},\n"
                "            {'errors': ['Unknown selection']})\n"
            ),
        }
    )
    root = git_repo.root
    (root / "forms.py").write_text(
        source.replace("'selection'", "'selection {name}'")
        .replace("self):", "self, name=''):")
        .replace(
            "return self.labels['bad']", "return self.labels['bad'].format(name=name)"
        )
    )
    (root / "test_feature.py").write_text(
        "from forms import Form\n"
        "def test_custom():\n"
        "    form = Form()\n"
        "    form.labels = {'bad': 'Please retry {name}'}\n"
        "    assert form.message('Pat') == 'Please retry Pat'\n"
    )
    return root


def test_isolate_tries_asserted_default_before_executed_formatter(messages):
    r = verify(
        messages, "HEAD", ["-q", "test_forms.py"], check_regressions=True, isolate=1
    )
    (trial,) = r["isolation"]["trials"]
    assert trial["base_start"] == 4
    assert trial["status"] == "reproduced"
    assert trial["priority"] == "assertion"
    assert trial["statement_tests"] == []
    tests = ["test_forms.py::TestLegacy::test_nested", "test_forms.py::test_default"]
    assert trial["assertion_tests"] == trial["tests"] == tests
    hints = r["comparison"]["asserted_literals"]
    assert [hints[t]["test_line"] for t in tests] == [7, 4]
    assert all(hints[t]["base_line"] == 3 for t in tests)
    assert all(hints[t]["base_read"] == 7 for t in tests)
    assert "Unknown selection" not in json.dumps(hints)
    assert "forms.py:3" in render_verification(r)
    assert r["comparison"]["status"] == "new_failure"


def test_diagnosis_keeps_the_new_custom_formatter(messages):
    args = ["-q", "test_forms.py"]
    report = verify(messages, "HEAD", args, diagnose=1)
    diagnosis = report["diagnosis"]
    assert diagnosis["status"] == "matched"
    (trial,) = diagnosis["trials"]
    assert trial["kind"] == "hunk"
    assert trial["files"]["forms.py"][0]["base_start"] == 4
    path = messages.parent / "diagnosis.json"
    path.write_text(json.dumps(report))
    result = check_diagnosis(messages, path, args, changed_tests=True)
    assert result["status"] == "passed"
    assert result["tests_run"] == 3
    assert not result["lost"]


def _hint(tmp_path, before, after, line, *, reached=True, passed=True):
    base, current = tmp_path / "base", tmp_path / "current"
    base.mkdir()
    current.mkdir()
    name = "labels.py"
    ref = "A, B" if before.startswith("A =") else "VALUE"
    consumer = f"\ndef read(): return {ref}\n"
    (base / name).write_text(before + consumer)
    (current / name).write_text(after + consumer)
    (base / "test_a.py").write_text("def test_a():\n    " + line + "\n")
    diff = (
        "diff --git a/labels.py b/labels.py\n"
        "--- a/labels.py\n+++ b/labels.py\n@@ -1 +1 @@\n"
        f"-{before}\n+{after}\n"
    )
    test = "test_a.py::test_a"
    old = {"passed": [test] if passed else [], "file_tests": {name: [test]}}
    now = {
        "selection": [(test, "test_a.py")],
        "failed": [test],
        "calls": [test],
        "file_tests": {name: [test] if reached else []},
        "assertions": {test: 2},
    }
    plan = plan_assertion_reads(diff, base, current, now)
    old["assertion_reads"] = {test: 2}
    return confirmed_assertion_reads(plan, old)


@pytest.mark.parametrize(
    "line",
    [
        "helper('old')",
        "assert f('old') == 1",
        "assert value != 'old'",
        "assert value, 'old'",
        "self.assertEqual(a, b, 'old')",
        "assert options['old'] == 2",
        "assert data == {'old': 1}",
        "assert x == f'old{y}'",
        "assert f() == 'old'; assert g() == 1",
        "assert result == 'older'",
    ],
)
def test_ignore_inputs_keys_messages_fragments_and_ambiguous_lines(tmp_path, line):
    assert not _hint(tmp_path, "VALUE = 'old'", "VALUE = 'new'", line)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("VALUE = 'old'", "VALUE = 'old'  # comment"),
        ("A = 'old'; B = 'old'", "A = 'new'; B = 'new'"),
        ("A = 'old'; B = 'other'", "A = 'new'; B = 'another'"),
        ("VALUE = {'old': 1}", "VALUE = {'new': 1}"),
        ("VALUE = f'old{x}'", "VALUE = f'new{x}'"),
        ("VALUE = 'old'", "VALUE = ("),
        ("def f(): return 'old'", "def f(): return 'new'"),
    ],
)
def test_ignore_ambiguous_unchanged_or_unparsed_defaults(tmp_path, before, after):
    assert not _hint(tmp_path, before, after, "assert data == ['old', 'other']")


@pytest.mark.parametrize("kwargs", [{}, {"passed": False}, {"reached": False}])
def test_requires_passing_control_and_both_file_calls(tmp_path, kwargs):
    hints = _hint(
        tmp_path,
        "VALUE: str = 'old'",
        "VALUE = 'new'",
        "assert 'old' in data",
        **kwargs,
    )
    assert bool(hints) == (not kwargs)


def test_unused_default_cannot_outrank_the_executed_edit(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = (
        "BANNER = 'cart ready'\n"
        "def header(): return BANNER\n"
        "\n"
        "def status(): return 'cart' + ' ready'\n"
    )
    git_repo.commit(
        {
            "store.py": source,
            "test_store.py": (
                "from store import status\n"
                "def test_status(): assert status() == 'cart ready'\n"
            ),
        }
    )
    (git_repo.root / "store.py").write_text(
        source.replace("cart ready", "sale").replace("' ready'", "' empty'")
    )
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_store.py"],
        check_regressions=True,
        isolate=1,
    )
    (trial,) = result["isolation"]["trials"]
    assert trial["base_start"] == 4
    assert trial["status"] == "reproduced"
    assert not result["comparison"].get("asserted_literals")


@pytest.mark.parametrize(
    "assertion", ["self.assertIn('old', data)", "self.assertContains(data, 'old')"]
)
def test_reading_the_key_through_an_inherited_mapping(tmp_path, assertion):
    before = "class Form:\n    defaults = {'key': 'old'}\n"
    source = before + "    def render(self): return self.messages['key']\n"
    current = tmp_path / "current"
    current.mkdir()
    (tmp_path / "form.py").write_text(source)
    (current / "form.py").write_text(source.replace("'old'", "'new'"))
    (tmp_path / "test_a.py").write_text("def test_a(): " + assertion + "\n")
    diff = (
        "diff --git a/form.py b/form.py\n"
        "--- a/form.py\n+++ b/form.py\n@@ -2 +2 @@\n"
        "-    defaults = {'key': 'old'}\n+    defaults = {'key': 'new'}\n"
    )
    test = "test_a.py::test_a"
    run = {
        "selection": [(test, "test_a.py")],
        "calls": [test],
        "failed": [test],
        "assertions": {},
        "call_errors": {test: "AssertionError"},
        "error_frames": {test: [("test_a.py", 1), ("helper.py", 22)]},
        "file_tests": {"form.py": [test]},
    }
    plan = plan_assertion_reads(diff, tmp_path, current, run)
    assert plan[test]["reads"] == (3,)
    assert not confirmed_assertion_reads(
        plan, {"passed": [test], "assertion_reads": {test: 2}}
    )
    assert not confirmed_assertion_reads(
        plan, {"passed": [test], "assertion_reads": {"other": 3}}
    )
    (tmp_path / "test_a.py").unlink()
    assert not plan_assertion_reads(diff, tmp_path, current, run)


def test_an_import_time_default_is_not_a_call_witness(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    source = "TITLE = 'cart ready'\ndef title(): return TITLE\n"
    git_repo.commit(
        {
            "store.py": source,
            "test_store.py": (
                "import store\n"
                "def test_title(): assert store.title() == 'cart ready'\n"
            ),
        }
    )
    (git_repo.root / "store.py").write_text(source.replace("ready", "empty"))
    report = verify(
        git_repo.root, "HEAD", ["-q", "test_store.py"], check_regressions=True
    )
    comparison = report["comparison"]
    assert comparison["status"] == "inconclusive"
    assert not comparison["witnesses"]
    assert (
        comparison["asserted_literals"]["test_store.py::test_title"]["base_read"] == 2
    )
