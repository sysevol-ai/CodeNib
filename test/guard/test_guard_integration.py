# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""End to end: build a commit's graph, edit the tree, and run the guard and its hook."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from codenib.guard import hooks
from codenib.guard.comment import render_comment
from codenib.guard.notes import add_note
from codenib.guard.report import render_for_agent, render_text, run_guard
from codenib.guard.verify import verify

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        shutil.which("pyrefly") is None and shutil.which("scip-python") is None,
        reason="needs a Python graph provider (pyrefly or scip-python)",
    ),
]

FILES = {
    "shop/__init__.py": "",
    "shop/pricing.py": textwrap.dedent(
        """\
        def round_cents(value):
            return round(value, 2)


        class Cart:
            def __init__(self, items=None):
                self.items = list(items or [])

            def total(self):
                return round_cents(sum(price for _, price in self.items))
        """
    ),
    "shop/checkout.py": textwrap.dedent(
        """\
        from shop.pricing import Cart


        def checkout(items):
            return {"total": Cart(items).total()}
        """
    ),
    "tests/test_shop.py": textwrap.dedent(
        """\
        from shop.checkout import checkout
        from shop.pricing import Cart, round_cents


        def test_checkout_total():
            assert checkout([("a", 1), ("b", 2)])["total"] == 3


        def test_items_copied():
            items = [("a", 1)]
            cart = Cart(items)
            items.append(("b", 2))
            assert len(cart.items) == 1


        def test_round():
            assert round_cents(1.234) == 1.23
        """
    ),
}


def test_guard_reports_constructor_change_and_hook_reports_once(
    git_repo, tmp_path, monkeypatch, write_files
):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    git_repo.commit(FILES, "init")
    add_note(
        git_repo.root,
        "Cart copies its items, so callers can reuse their list.",
        ["shop/pricing.py:Cart.__init__"],
        kind="invariant",
    )
    git_repo.git("add", "-A")
    git_repo.git("commit", "-q", "-m", "note")
    write_files(
        git_repo.root,
        {
            "shop/pricing.py": FILES["shop/pricing.py"].replace(
                "list(items or [])", "items or []"
            )
        },
    )

    report = run_guard(git_repo.root)
    ids = [t.test_id for t in report.impact.tests]
    assert ids == [
        "tests/test_shop.py::test_items_copied",
        "tests/test_shop.py::test_checkout_total",
    ]
    assert [h.symbol for h in report.impact.tests[1].path] == [
        "tests/test_shop.py:test_checkout_total",
        "shop/checkout.py:checkout",
        "shop/pricing.py:Cart.__init__",
    ]
    assert [n.kind for n, _ in report.notes_on_change] == ["invariant"]
    assert [n.kind for n, _ in report.stale_notes] == ["invariant"]
    text = render_text(report)
    assert "test_round" not in text and "Run them:" in text

    # The reviewer's comment: the caller the change left alone, by call line.
    comment = render_comment(report, source_url="https://example.test/shop")
    assert "changes **1 definition** in `shop/pricing.py`" in comment
    assert "**1 caller** outside the change calls that code" in comment
    assert (
        f"[`checkout`](https://example.test/shop/blob/{report.base_commit}"
        "/shop/checkout.py#L5)" in comment
    )
    assert "**2 of 3 tests** reach it within 3 calls" in comment
    assert "Recorded notes about this code" in comment

    payload = {"session_id": "s", "cwd": str(git_repo.root), "stop_hook_active": False}
    out, _ = hooks.stop("claude", payload)
    context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "tests/test_shop.py::test_items_copied" in context
    assert hooks.stop("claude", payload)[0] == ""  # the same change is reported once

    write_files(git_repo.root, {"tests/test_new.py": "def test_new(): assert False\n"})
    result = verify(
        git_repo.root, "HEAD", ["-q"], recommended=True, check_regressions=True
    )
    assert result["pytest_args"] == ["-q", *ids]
    assert result["pytest_exit_code"] == 1
    assert result["comparison"]["status"] == "new_failure"
    assert result["comparison"]["witnesses"] == {ids[0]: ["shop/pricing.py"]}


def test_new_source_and_test_get_a_command_without_a_base_edge(
    git_repo, tmp_path, monkeypatch, write_files
):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(hooks, "_report_first_run", lambda: None)
    git_repo.commit(FILES, "init")
    write_files(
        git_repo.root,
        {
            "shop/new.py": "def in_range(line, end): return line < end\n",
            "tests/test_new.py": (
                "from shop.new import in_range\n"
                "def test_end(): assert in_range(1, 1)\n"
            ),
        },
    )
    report = run_guard(git_repo.root)
    assert report.has_findings and not report.impact.tests
    assert not report.impact.source_tests
    assert not report.test_commands()
    command = "python -m pytest tests/test_new.py"
    assert report.changed_tests_command() == command
    assert command in render_comment(report)
    assert "1 new source file" in render_comment(report)
    # Only run the controlled fixture. A collection error also exits nonzero.
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    failed = verify(git_repo.root, "HEAD", ["-q"], recommended=True)
    assert failed["pytest_args"] == ["-q", *shlex.split(command)[3:]]
    assert failed["pytest_exit_code"] == 1 and failed["tests_run"] == 1
    assert failed["failed_tests"] == ["tests/test_new.py::test_end"]
    assert failed["files"]["shop/new.py"]["tests_by_line"] == {
        "1": ["tests/test_new.py::test_end"]
    }
    write_files(
        git_repo.root, {"shop/new.py": "def in_range(line, end): return line <= end\n"}
    )
    fixed = verify(git_repo.root, "HEAD", ["-q"], recommended=True)
    assert fixed["pytest_exit_code"] == 0 and fixed["status"] == "measured"
    assert not fixed["failed_tests"]
    assert failed["snapshot_sha256"] != fixed["snapshot_sha256"]
    payload = {"session_id": "new", "cwd": str(git_repo.root)}
    assert command in hooks.stop("codex", payload)[0]
    assert hooks.stop("codex", payload)[0] == ""


def test_guard_flags_an_edited_test_and_runs_its_original(
    git_repo, tmp_path, monkeypatch, write_files, bash
):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    git_repo.commit(FILES, "init")
    edited_tests = FILES["tests/test_shop.py"].replace("== 1.23", "== 1.2")
    edited_tests += "\n\ndef test_round_half():\n    assert round_cents(0.25) == 0.2\n"
    write_files(
        git_repo.root,
        {
            "shop/pricing.py": FILES["shop/pricing.py"].replace(
                "round(value, 2)", "round(value, 1)"
            ),
            "tests/test_shop.py": edited_tests,
        },
    )

    report = run_guard(git_repo.root)
    # test_round's assertion was rewritten; the test added after it was not an edit.
    assert report.impact.edited_tests == ["tests/test_shop.py::test_round"]
    assert report.impact.tests[0].test_id == "tests/test_shop.py::test_round"
    assert "were edited by this change" in render_for_agent(report)

    env = {
        **os.environ,
        "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
        "PYTHONPATH": str(Path(__file__).resolve().parents[2])
        + os.pathsep
        + os.environ.get("PYTHONPATH", ""),
    }
    done = subprocess.run(
        [bash, "-c", report.original_tests_command()],
        cwd=git_repo.root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert "1 failed" in done.stdout, done.stdout + done.stderr
    assert "1 passed" in done.stdout and done.returncode == 1
    assert (git_repo.root / "tests/test_shop.py").read_text() == edited_tests
