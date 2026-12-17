# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Execution evidence for the current Python diff in a private test checkout."""

import json
from types import SimpleNamespace

import pytest

from codenib.cli import run
from codenib.guard import _pytest_probe
from codenib.guard import verify as verification
from codenib.guard.impact import added_lines
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def _fixture_pytest(monkeypatch):
    """These temporary projects use plain pytest without third-party plugins."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_new_side_lines_ignore_deletions_and_header_like_source():
    assert added_lines(
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
        "@@ -1 +1,0 @@\n-old\n@@ -4 +4 @@\n+++ b/other.py\n"
        "@@ -9,0 +9,2 @@\n+pass\n+pass\n"
        "diff --git a/z.py b/z.py\n--- a/z.py\n+++ /dev/null\n@@ -1 +0,0 @@\n"
    ) == {"x.py": {4, 9, 10}}


def test_recording_a_test_cannot_give_it_credit_for_the_observer(
    git_repo, write_files, monkeypatch
):
    # Reproduce Guard verifying its own checkout, where the probe is also
    # a changed source file. The selected test never imports that module.
    from pathlib import Path

    git_repo.commit({"README.md": "probe checkout"})
    name = "_pytest_probe.py"
    write_files(
        git_repo.root,
        {
            name: Path(_pytest_probe.__file__).read_text(encoding="utf-8"),
            "test_other.py": "def test_other(): pass\n",
        },
    )
    monkeypatch.setattr(verification, "__file__", str(git_repo.root / "verify.py"))
    result = verify(git_repo.root, "HEAD", ["-q", "test_other.py"])
    assert result["tests_run"] == 1 and result["status"] == "measured"
    assert not result["files"][name]["tests_by_line"]
    assert not result["files"][name]["outside_tests"]
    assert result["files"][name]["missing"]


def test_verify_cli_attributes_lines_and_keeps_prior_coverage(
    git_repo, write_files, capfd
):
    git_repo.commit({"shop.py": "def price(n):\n    return n\n"})
    write_files(
        git_repo.root,
        {
            "shop.py": (
                "def price(n):\n"
                "    if (\n"
                "        n < 0\n"
                "    ):\n"
                "        return 0\n"
                "    return n + 1\n"
            ),
            "fresh.py": "def unused():\n    return 9\n",
            "test_shop.py": (
                "from shop import price\n"
                "def test_positive(): assert price(1) == 2\n"
                "def test_negative(): assert price(-1) == 0\n"
            ),
            ".coverage": "keep my coverage",
        },
    )
    args = [
        "guard",
        "verify",
        "--repo",
        str(git_repo.root),
        "--json",
        "--fail-uncovered",
        "--",
        "-q",
    ]
    assert run([*args, "test_shop.py::test_positive"]) == 1
    first = json.loads(capfd.readouterr().out)
    assert first["status"] == "measured" and first["pytest_exit_code"] == 0
    assert first["tests_run"] == 1
    assert first["files"]["fresh.py"]["missing"] == [1, 2]
    assert first["files"]["shop.py"]["missing"] == [5]
    assert "shop.py" in render_verification(first)
    assert first["test_files"] == ["test_shop.py"]
    assert run([*args, "test_shop.py"]) == 1
    second = json.loads(capfd.readouterr().out)
    assert second["snapshot_sha256"] == first["snapshot_sha256"]
    assert second["tests_run"] == 2
    assert second["files"]["shop.py"]["tests_by_line"] == {
        "2": ["test_shop.py::test_negative", "test_shop.py::test_positive"],
        "5": ["test_shop.py::test_negative"],
        "6": ["test_shop.py::test_positive"],
    }
    assert (git_repo.root / ".coverage").read_text() == "keep my coverage"


def test_changed_continuation_and_collection_are_distinct(git_repo, write_files):
    git_repo.commit({"a.py": "def f():\n    return (\n        1\n    )\n"})
    write_files(
        git_repo.root,
        {
            "a.py": "def f():\n    return (\n        2\n    )\n",
            "b.py": "value = 2\n",
            "test_a.py": "from a import f\nimport b\ndef test_f(): assert f() == b.value\n",
        },
    )
    observed = verify(git_repo.root, "HEAD", ["-q", "test_a.py"])
    assert observed["status"] == "measured"
    assert observed["files"]["a.py"]["tests_by_line"] == {"2": ["test_a.py::test_f"]}
    assert observed["files"]["b.py"]["outside_tests"] == [1]
    assert not observed["files"]["b.py"]["tests_by_line"]


@pytest.mark.parametrize("mutate", ["a.py", "test_a.py", "added.py"])
def test_source_or_test_drift_discards_hits(git_repo, write_files, mutate):
    git_repo.commit({"a.py": "x = 1\n"})
    write_files(
        git_repo.root,
        {
            "a.py": "x = 2\n",
            "test_a.py": (
                "from pathlib import Path\n"
                "import a\n"
                "def test_a():\n"
                "    assert a.x == 2\n"
                f"    Path({mutate!r}).write_text('# changed')\n"
            ),
        },
    )
    observed = verify(git_repo.root, "HEAD", ["-q", "test_a.py"])
    assert observed["status"] == "stale"
    assert observed["pytest_exit_code"] == 0
    assert "files" not in observed and "counts" not in observed


@pytest.mark.parametrize(
    "source,options,status,expected",
    [
        ("def test_x(): assert False", [], "pytest_failed", 1),
        ("def test_x(): pass", ["--collect-only"], "no_tests", 2),
        ("# empty", [], "pytest_failed", 5),
        ("def test_x(): pass", [], "measured", 0),
    ],
)
def test_verify_does_not_turn_a_failed_or_empty_run_green(
    git_repo, write_files, capfd, source, options, status, expected
):
    git_repo.commit({"a.py": "x = 1\n"})
    write_files(git_repo.root, {"a.py": "x = 2\n", "test_x.py": source})
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(git_repo.root),
                "--json",
                "--",
                "-q",
                *options,
                "test_x.py",
            ]
        )
        == expected
    )
    assert json.loads(capfd.readouterr().out)["status"] == status


def test_guard_never_runs_unselected_tests_or_claims_deletion_coverage(
    git_repo, write_files
):
    git_repo.commit({"a.py": "x = 1\ny = 2\n"})
    write_files(
        git_repo.root,
        {
            "a.py": "x = 1\n",
            "test_a.py": "raise AssertionError('should not be collected')",
        },
    )
    with pytest.raises(SnapshotError, match="Select pytest"):
        verify(git_repo.root, "HEAD", [])
    result = verify(git_repo.root, "HEAD", ["test_a.py"])
    assert result["status"] == "no_changed_source"
    assert result["pytest_exit_code"] is None


def test_empty_or_outdated_guard_plan_cannot_run_a_default_suite(
    git_repo, write_files, monkeypatch
):
    git_repo.commit({"a.py": "a = 1"})
    write_files(git_repo.root, {"a.py": "a = 2", "test_a.py": "assert False"})
    targets = []
    plan = SimpleNamespace(diff_sha256="outdated", pytest_targets=lambda: targets)
    monkeypatch.setattr("codenib.guard.report.run_guard", lambda *a: plan)
    with pytest.raises(SnapshotError, match="no pytest targets"):
        verify(git_repo.root, "HEAD", ["-q"], recommended=True)
    targets.append("test_a.py")
    with pytest.raises(SnapshotError, match="moved while selecting"):
        verify(git_repo.root, "HEAD", ["-q"], recommended=True)
