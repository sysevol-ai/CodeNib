# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for how a guard report treats tests that the change itself edited."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from codenib.cli import run
from codenib.guard import hooks, snapshot
from codenib.guard.impact import ChangedSymbol, Hop, Impact
from codenib.guard.impact import TestAtRisk as AtRisk
from codenib.guard.report import (
    CHANGED_TEST_FILES,
    GuardReport,
    _changed_test_files,
    render_for_agent,
    render_text,
    working_tree_diff,
)

EDITED = "tests/test_shop.py::test_value"
OTHER = "tests/test_other.py::test_total"


def test_changed_tests_use_current_paths_and_put_new_files_first(git_repo, write_files):
    base = git_repo.commit(
        {
            "src/x.py": "x = 1",
            "tests/test_a.py": "def test_a(): pass",
            "tests/test_old.py": "def test_old(): pass",
            "tests/test_deleted.py": "def test_deleted(): pass",
        }
    )
    git_repo.git("mv", "tests/test_old.py", "tests/test_renamed.py")
    git_repo.git("rm", "tests/test_deleted.py")
    write_files(
        git_repo.root,
        {
            "tests/test_a.py": "def test_a(): pass\ndef test_extra(): pass",
            "tests/test_new.py": "raise AssertionError('never import a PR')",
            "tests/conftest.py": "# fixtures",
            "tests/helper.py": "# helpers",
        },
    )
    git_repo.git("add", "tests/test_new.py")
    _, untracked = working_tree_diff(git_repo.root, base)
    assert _changed_test_files(git_repo.root, base, untracked) == []
    write_files(git_repo.root, {"src/x.py": "x = 2", "tests/shop_test.py": "# extra"})
    _, untracked = working_tree_diff(git_repo.root, base)
    assert _changed_test_files(git_repo.root, base, untracked) == [
        "tests/shop_test.py",
        "tests/test_new.py",
        "tests/test_renamed.py",
        "tests/test_a.py",
    ]


def test_supplement_does_not_displace_reachable_or_rewritten_tests():
    report = _report(edited=True)
    report.impact.changed.append(ChangedSymbol("shop.py:f", "shop.py", 1, "function"))
    original = report.original_tests_command()
    digest = report.findings_sha256
    report.changed_test_files = [
        f"tests/test_{i}.py" for i in range(CHANGED_TEST_FILES + 2)
    ]
    command = report.changed_tests_command()
    assert report.findings_sha256 != digest
    assert shlex.split(command)[3:] == report.changed_test_files[:CHANGED_TEST_FILES]
    for text in (render_text(report), render_for_agent(report)):
        assert command in text and "omits 2" in text
        assert original in text and f"python -m pytest {OTHER}" in text
    assert report.to_dict()["changed_test_files"] == report.changed_test_files
    assert report.to_dict()["changed_tests_command"] == command
    assert report.to_dict()["test_commands"] == [f"python -m pytest {OTHER}"]


def test_changed_test_paths_are_inert_arguments(git_repo, write_files):
    base = git_repo.commit({"x.py": "x = 1"})
    names = ["--a_test.py", "@b_test.py", "test_a b.py", "test_x;exit.py"]
    write_files(git_repo.root, {"x.py": "x = 2", **dict.fromkeys(names, "# test")})
    _, untracked = working_tree_diff(git_repo.root, base)
    report = _report(edited=False)
    report.changed_test_files = _changed_test_files(git_repo.root, base, untracked)
    assert shlex.split(report.changed_tests_command())[3:] == [
        "./--a_test.py",
        "./@b_test.py",
        "test_a b.py",
        "test_x;exit.py",
    ]


def test_verify_targets_keep_one_selection_per_python_test():
    report = _report(edited=True)
    report.impact.tests.extend(
        AtRisk(name, name, 1, ())
        for name in [
            "router_test.go::TestRouter",
            "tests/test_new.py::test_cost",
            OTHER,
        ]
    )
    report.changed_test_files = ["tests/test_new.py", "@shop_test.py"]
    assert report.pytest_targets() == ["tests/test_new.py", "./@shop_test.py", OTHER]
    assert report.changed_test_files == ["tests/test_new.py", "@shop_test.py"]


def test_regression_targets_skip_touched_files_before_applying_limit():
    report = _report(edited=True)
    report.impact.tests = [
        AtRisk(f"test_moved.py::test_{i}", "old", 1, ()) for i in range(21)
    ] + [
        AtRisk("unrelated.py::test_other", "zero", 0, ()),
        AtRisk("tests/new_test.go::TestFlag", "go", 1, ()),
        AtRisk("@test_keep.py::test_ok", "keep", 3, ()),
        AtRisk("@test_keep.py::test_ok", "duplicate", 3, ()),
    ]
    assert report.untouched_pytest_targets({"test_moved.py"}) == [
        "./@test_keep.py::test_ok"
    ]


def test_only_files_in_the_first_command_displace_duplicate_selections():
    report = _report(edited=False)
    report.impact.changed.append(ChangedSymbol("shop.py:f", "shop.py", 1, "function"))
    report.changed_test_files = [
        "tests/test_shop.py",
        *[f"tests/test_{i}.py" for i in range(CHANGED_TEST_FILES - 1)],
        "tests/test_other.py",
    ]
    assert report.test_commands(limit=1, remaining_only=True) == [
        f"python -m pytest {OTHER}"
    ]
    for text in (render_text(report), render_for_agent(report)):
        assert report.changed_tests_command() in text
        assert f"python -m pytest {OTHER}" in text
        assert f"python -m pytest {EDITED}" not in text
    assert report.to_dict()["test_commands"] == [f"python -m pytest {EDITED} {OTHER}"]


def _report(edited, base="b" * 40):
    tests = [
        AtRisk(EDITED, "tests/test_shop.py:test_value", 0, ()),
        AtRisk(
            OTHER,
            "tests/test_other.py:test_total",
            1,
            (Hop("tests/test_other.py:test_total", "tests/test_other.py", 1, 2),),
        ),
    ]
    impact = Impact(tests=tests, edited_tests=[EDITED] if edited else [])
    return GuardReport("repo", "HEAD", base, impact)


def test_agent_message_separates_edited_tests():
    report = _report(edited=True)
    text = render_for_agent(report)
    assert "1 of them existed at commit bbbbbbbbbbbb and were edited" in text
    assert f"- {EDITED}" in text
    assert "The other 1 test, each with the call path" in text
    assert report.original_tests_command() in text
    # The plain command runs only the tests the change did not edit.
    assert report.pytest_command() == f"python -m pytest {OTHER}"


def test_original_tests_command_quotes_paths_and_avoids_pytest_options():
    report = _report(edited=True)
    report.impact.edited_tests = [
        "@opts.py::test_foo",
        "-m.py::test_x",
        "a; echo 'x'.py::test_y",
        "test.js::test_z",
    ]
    argv = shlex.split(report.original_tests_command())
    assert argv[3:8] == ["guard", "original-tests", "--base", report.base_commit, "--"]
    assert argv[8:] == [
        "python",
        "-m",
        "pytest",
        "./@opts.py::test_foo",
        "./-m.py::test_x",
        "./a; echo 'x'.py::test_y",
    ]


def test_plan_original_tests_without_an_index_or_test_imports(
    git_repo, capsys, monkeypatch
):
    monkeypatch.setattr(
        "codenib.guard.report.cached_snapshot",
        lambda *_: pytest.fail("unexpected graph access"),
    )
    path = "tests/test prices.py"
    code = (
        "raise RuntimeError('never import a test for planning')\n"
        "class PriceTests:\n"
        "    @factor(1)\n"
        "    async def test_factor(self): pass\n"
        "    def test_removed(self): pass\n"
        "def test_same(): pass\n"
    )
    base = git_repo.commit({path: code, "shop.py": "def test_helper(): pass\n"})
    (git_repo.root / path).write_text(
        code.replace("@factor(1)", "@factor(2)").replace(
            "    def test_removed(self): pass\n", ""
        )
        + "def test_new(): pass\n"
    )
    (git_repo.root / "shop.py").unlink()
    args = ["guard", "original-tests", "--repo", str(git_repo.root), "--plan"]
    assert run(args) == 0
    plan = json.loads(capsys.readouterr().out)
    ids = [f"{path}::PriceTests::test_factor", f"{path}::PriceTests::test_removed"]
    assert plan["base_commit"] == base
    assert plan["edited_tests_at_risk"] == ids
    assert shlex.split(plan["original_tests_command"])[-2:] == ["./" + id for id in ids]
    assert run([*args, "--", sys.executable, "-c", "print('ran')"]) == 2
    assert not capsys.readouterr().out


def test_original_plan_ignores_added_tests_and_reports_omissions(git_repo, capsys):
    tests = "".join(f"def test_{i}(): pass\n" for i in range(24))
    git_repo.commit({"test_a.py": tests})
    path = git_repo.root / "test_a.py"
    args = ["guard", "original-tests", "--repo", str(git_repo.root), "--plan"]
    path.write_text(tests + "def test_extra(): pass\n")
    assert run(args) == 0
    empty = json.loads(capsys.readouterr().out)
    assert empty["edited_tests_at_risk"] == [] and not empty["original_tests_command"]
    path.unlink()
    assert run(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["edited_tests_at_risk"]) == 24
    assert plan["omitted_from_command"] == 4


def test_plan_ignores_diff_markers_in_source_and_rejects_bad_base(git_repo, capsys):
    path = "tests/test_base.py"
    code = 'data = """\n-- a/tests/other.py\n"""\n\ndef test_ok(): assert True\n'
    git_repo.commit({path: code})
    (git_repo.root / path).write_text(
        code.replace("-- a/", "++ b/").replace("True", "False")
    )
    args = ["guard", "original-tests", "--repo", str(git_repo.root), "--plan"]
    assert run(args) == 0
    assert json.loads(capsys.readouterr().out)["edited_tests_at_risk"] == [
        f"{path}::test_ok"
    ]
    git_repo.commit({path: "def test_bad(\n"})
    (git_repo.root / path).unlink()
    assert run(args) == 2
    assert "Cannot parse base test" in capsys.readouterr().err


def test_agent_message_is_unchanged_without_edited_tests():
    text = render_for_agent(_report(edited=False))
    assert "2 tests reach the changed code within 3 calls. Each line shows" in text
    assert "edited" not in text
    assert _report(edited=False).original_tests_command() == ""


def test_findings_digest_counts_edited_tests():
    assert _report(edited=True).findings_sha256 != _report(False).findings_sha256


def test_original_tests_command_runs_without_touching_staged_edits(git_repo, bash):
    base = git_repo.commit(
        {
            "shop.py": "VALUE = 1\n",
            "tests/test_shop.py": "from shop import VALUE\n\n\n"
            "def test_value():\n    assert VALUE == 1\n",
        },
        "init",
    )
    edited_test = (
        "from shop import VALUE\n\n\ndef test_value():\n    assert VALUE == 2\n"
    )
    (git_repo.root / "shop.py").write_text("VALUE = 2\n")
    (git_repo.root / "tests/test_shop.py").write_text(edited_test + "# staged only\n")
    git_repo.git("add", "tests/test_shop.py")
    (git_repo.root / "tests/test_shop.py").write_text(edited_test)
    index = git_repo.git("write-tree")
    status = git_repo.git("status", "--porcelain")
    command = _report(edited=True, base=base).original_tests_command()

    env = {
        **os.environ,
        "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
        "PYTHONPATH": str(Path(__file__).resolve().parents[2])
        + os.pathsep
        + os.environ.get("PYTHONPATH", ""),
    }
    done = subprocess.run(
        [bash, "-c", command],
        cwd=git_repo.root,
        env=env,
        capture_output=True,
        text=True,
    )
    # The original assertion fails against the changed code...
    assert "1 failed" in done.stdout, done.stdout + done.stderr
    assert (done.returncode, git_repo.git("write-tree") == index) == (1, True)
    assert git_repo.git("status", "--porcelain") == status
    assert "1 passed" in done.stdout
    assert (git_repo.root / "tests/test_shop.py").read_text() == edited_test
    assert (git_repo.root / "shop.py").read_text() == "VALUE = 2\n"


class _LocaleDecodingSubprocess:
    """Stand in for ``subprocess`` on a host whose locale codepage is cp1252."""

    def __getattr__(self, name):
        return getattr(subprocess, name)

    @staticmethod
    def run(command, **options):
        if not options.get("text") or options.get("encoding"):
            return subprocess.run(command, **options)
        completed = subprocess.run(command, **{**options, "text": False})
        for stream in ("stdout", "stderr"):
            setattr(completed, stream, getattr(completed, stream).decode("cp1252"))
        return completed


def test_working_tree_diff_decodes_git_output_as_utf8(git_repo, monkeypatch):
    base = git_repo.commit({"a.py": "x = 1\n"})
    (git_repo.root / "a.py").write_text("x = 1\n# \u00c1 \u00e9\n", encoding="utf-8")
    monkeypatch.setattr(snapshot, "subprocess", _LocaleDecodingSubprocess())

    diff, _ = working_tree_diff(git_repo.root, base)

    assert "+# \u00c1 \u00e9" in diff


@pytest.mark.skipif(
    sys.platform != "win32", reason="only Windows decodes with a locale codepage"
)
def test_repo_root_decodes_git_output_as_utf8(tmp_path):
    root = tmp_path / "r\u00e9po"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)

    assert hooks._repo_root(str(root)).name == "r\u00e9po"
