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
    assert first["files"]["shop.py"]["test_gaps"] == [
        {
            "function": "price",
            "condition_line": 2,
            "condition": "n < 0",
            "arm": "if",
            "line": 5,
            "statement": "return 0",
            "example_test": "test_shop.py::test_positive",
            "test_count": 1,
        }
    ]
    assert "shop.py:5" in render_verification(first)
    assert "test_shop.py::test_positive" in render_verification(first)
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
    assert not second["files"]["shop.py"]["test_gaps"]
    assert (git_repo.root / ".coverage").read_text() == "keep my coverage"


def test_gaps_link_a_changed_arm_or_predicate_to_the_reaching_test(
    git_repo, write_files
):
    before = (
        "class Store:\n"
        "    def price(self, n):\n"
        "        if n >= 0:\n"
        "            return n\n"
        "        else:\n"
        "            raise TypeError('negative')\n"
        "    def valid(self, n):\n"
        "        if n > 0:\n"
        "            return True\n"
        "        else:\n"
        "            return False\n"
        "    def unused(self, n):\n"
        "        if n == 0:\n"
        "            return 0\n"
        "        return n\n"
    )
    git_repo.commit({"store.py": before})
    write_files(
        git_repo.root,
        {
            "store.py": before.replace("TypeError", "ValueError")
            .replace("n > 0", "n >= 0")
            .replace("return 0", "return -1"),
            "test_store.py": (
                "from store import Store\n"
                "def test_price(): assert Store().price(4) == 4\n"
                "def test_valid(): assert Store().valid(4)\n"
            ),
        },
    )
    result = verify(git_repo.root, "HEAD", ["-q", "test_store.py"])
    entry = result["files"]["store.py"]
    assert entry["missing"] == [6, 14]
    assert entry["tests_by_line"] == {"8": ["test_store.py::test_valid"]}
    price, valid = entry["test_gaps"]
    assert price["function"] == "Store.price"
    assert price["arm"] == "else"
    assert price["condition_line"] == 3 and price["line"] == 6
    assert price["example_test"] == "test_store.py::test_price"
    assert valid["condition_line"] == 8 and valid["line"] == 11
    assert valid["example_test"] == "test_store.py::test_valid"
    assert entry["branch_tests"] == {"9": ["test_store.py::test_valid"]}
    # A missing suggestion on a rerun is ambiguous. Require positive test
    # evidence for the unchanged outcome without counting it as new code.
    with (git_repo.root / "test_store.py").open("a") as tests:
        tests.write("def test_negative(): assert not Store().valid(-1)\n")
    rerun = verify(git_repo.root, "HEAD", ["-q", "test_store.py"])
    changed = rerun["files"]["store.py"]
    assert changed["test_gaps"] == [price]
    assert changed["branch_tests"]["11"] == ["test_store.py::test_negative"]
    assert rerun["counts"] == result["counts"]


def test_imports_skips_and_unrelated_changes_do_not_seed_gaps(git_repo, write_files):
    before = "def cost(n):\n    if n < 0:\n        return 0\n    return n\n"
    git_repo.commit({"shop.py": before})
    write_files(
        git_repo.root,
        {
            "shop.py": before.replace("return n", "return n + 1")
            + "def discount(n):\n    if n < 0:\n        return 2\n    return 1\n",
            "test_shop.py": (
                "from shop import cost, discount\nimport pytest\n"
                "discount(1)\n"
                "def test_skipped():\n    discount(2)\n    pytest.skip()\n"
                "def test_sale(): assert cost(1) == 2\n"
            ),
        },
    )
    result = verify(git_repo.root, "HEAD", ["-q", "test_shop.py"])
    assert result["status"] == "measured"
    assert not result["files"]["shop.py"]["test_gaps"]


def test_branch_evidence_respects_excluded_statements_and_a_failing_run(
    git_repo, write_files
):
    source = "def f(n):\n    if n > 0:\n        return n  # pragma: no cover\n    else:\n        return 0\n"
    git_repo.commit({"shop.py": source})
    write_files(
        git_repo.root,
        {
            "shop.py": source.replace("n > 0", "n >= 0"),
            "test_shop.py": (
                "from shop import f\n"
                "def test_positive(): assert f(3) == 3\n"
                "def test_wrong(): assert f(3) == 0\n"
            ),
        },
    )
    limited = verify(git_repo.root, "HEAD", ["-q", "test_shop.py::test_positive"])
    assert not limited["files"]["shop.py"]["branch_tests"]
    assert limited["files"]["shop.py"]["test_gaps"][0]["line"] == 5
    failed = verify(git_repo.root, "HEAD", ["-q", "test_shop.py"])
    assert failed["status"] == "pytest_failed"
    assert not failed["files"]["shop.py"]["test_gaps"]
    assert not failed["files"]["shop.py"]["branch_tests"]


def test_only_actionable_branches_reach_the_short_report(git_repo, write_files):
    git_repo.commit({"README.md": "fresh repo"})
    write_files(
        git_repo.root,
        {
            "shop.py": (
                "def price(n):\n"
                "    if n == 12: return 12\n"
                "    if n == 11:  # pragma: no cover\n"
                "        return 11\n"
                + "".join(
                    f"    if n == {n}:\n        return {n}\n" for n in range(1, 7)
                )
                + "    if n < 0:\n"
                "        print('bad input')\n"
                "        raise ValueError('negative')\n"
                "    return n\n"
            ),
            "test_shop.py": (
                "from shop import price\n"
                "def test_price(): assert price(0) == 0\n"
                "def test_more(): assert price(10) == 10\n"
            ),
        },
    )
    result = verify(git_repo.root, "HEAD", ["-q", "test_shop.py"])
    gaps = result["files"]["shop.py"]["test_gaps"]
    assert len(gaps) == 7
    assert all(gap["test_count"] == 2 for gap in gaps)
    assert gaps[-1]["statement"] == "raise ValueError('negative')"
    text = render_verification(result)
    assert text.count("A test reaching this condition") == 5
    assert "raise ValueError" in text and "all 7 suggestions" in text


@pytest.mark.parametrize(
    "new_source,status",
    [("def broken(:", "incomplete"), ("# note", "no_changed_statements")],
)
def test_a_passing_suite_without_readable_statements_is_not_verified(
    git_repo, write_files, capfd, new_source, status
):
    git_repo.commit({"shop.py": "cost = 1\n"})
    write_files(
        git_repo.root,
        {"shop.py": new_source, "test_other.py": "def test_elsewhere(): pass\n"},
    )
    code = run(
        ["guard", "verify", "--repo", str(git_repo.root), "--", "-q", "test_other.py"]
    )
    text = capfd.readouterr().out
    assert code == 2 and status in text
    if status == "incomplete":
        assert "shop.py" in text
    assert "Test ideas" not in text


def test_clean_exit_before_pytest_finishes_cannot_be_verified(git_repo, write_files):
    git_repo.commit({"shop.py": "cost = 1\n"})
    write_files(
        git_repo.root,
        {
            "shop.py": "cost = 2\n",
            "test_exit.py": "import os\ndef test_exit(): os._exit(0)\n",
        },
    )
    with pytest.raises(SnapshotError, match="did not produce a coverage report"):
        verify(git_repo.root, "HEAD", ["-q", "test_exit.py"])


def test_incomplete_file_list_from_a_successful_probe_is_rejected(
    git_repo, tmp_path, monkeypatch
):
    git_repo.commit({"shop.py": "cost = 1\n"})
    git_repo.commit({"shop.py": "cost = 2\n", "stock.py": "available = False\n"})
    # The process boundary matters here. Simulate a child returning cleanly
    # with a valid JSON report for only one of two requested files.
    (tmp_path / "_pytest_probe.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "files = json.loads(Path(sys.argv[1]).read_text())['files']\n"
        "assert set(files) == {'shop.py', 'stock.py'}\n"
        "Path(sys.argv[2]).write_text(json.dumps("
        "{'tests_run': 1, 'files': {'shop.py': {}}}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(verification, "__file__", str(tmp_path / "verify.py"))
    with pytest.raises(SnapshotError, match="coverage report is incomplete"):
        verify(git_repo.root, "HEAD^", ["-q", "test_shop.py"])


def test_verify_rejects_source_linked_outside_the_checkout(git_repo, tmp_path):
    git_repo.commit({"README.md": "fresh repo"})
    outside = tmp_path / "outside.py"
    outside.write_text("value = 1\n")
    try:
        (git_repo.root / "shop.py").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this system: {exc}")
    with pytest.raises(SnapshotError, match="regular Python file inside"):
        verify(git_repo.root, "HEAD", ["-q", "test_never_collected.py"])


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
    assert "Discarded" in render_verification(observed)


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
