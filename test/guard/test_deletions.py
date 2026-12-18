# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Check pure deletions with fresh execution on both sides of a patch."""

import json

import pytest

from codenib.cli import run
from codenib.guard import verify as verification
from codenib.guard.compare import python_diff
from codenib.guard.impact import added_lines, base_rewritten_lines
from codenib.guard.report import working_tree_diff
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import record, render_verification, verify

BASE = "def price(n):\n    if n < 0:\n        return 0\n    return n\n"
CURRENT = "def price(n):\n    return n\n"
TEST = "test_shop.py::test_price"
ORIGINAL = "import shop\ndef test_price(): assert shop.price(-1) == 0\n"


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_recorded_test_actually_runs_on_a_pure_deletion(git_repo, tmp_path, capfd):
    root = git_repo.root
    git_repo.commit({"shop.py": BASE, "test_shop.py": ORIGINAL})
    path = tmp_path / "calls.json"
    path.write_text(json.dumps(record(root, "HEAD", ["-q", "test_shop.py"])))
    (root / "shop.py").write_text(CURRENT)
    args = [
        "guard",
        "verify",
        "--repo",
        str(root),
        "--check-regressions",
        "--observations",
        str(path),
        "--json",
        "--",
        "-q",
    ]
    assert run(args) == 1
    result = json.loads(capfd.readouterr().out)
    assert result["files"] == {} and not any(result["counts"].values())
    assert result["deletions"]["shop.py"]["tests_by_line"] == {"2": [TEST], "3": [TEST]}
    assert result["tests_run"] == 1
    comparison = result["comparison"]
    assert comparison["status"] == "new_failure"
    assert comparison["base_pytest_exit_code"] == 0
    assert comparison["witnesses"] == {TEST: ["shop.py"]}
    assert comparison["deletion_hits"] == {TEST: {"shop.py": [2, 3]}}
    assert "Deleted statements executed on base" in render_verification(result)


def test_current_assertion_distinguishes_a_fix_by_removal(git_repo, capfd):
    root = git_repo.root
    git_repo.commit({"shop.py": BASE, "test_shop.py": ORIGINAL})
    (root / "shop.py").write_text(CURRENT)
    (root / "test_shop.py").write_text(ORIGINAL.replace("== 0", "== -1"))
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--compare-base",
                "--json",
                "--",
                TEST,
            ]
        )
        == 0
    )
    result = json.loads(capfd.readouterr().out)
    assert result["status"] == "measured"
    assert result["comparison"]["status"] == "distinguished"
    assert result["comparison"]["assertion_lines"] == {TEST: 2}
    assert result["comparison"]["deletion_hits"] == {TEST: {"shop.py": [2, 3]}}


def test_unobserved_deleted_statements_apply_to_fail_uncovered(git_repo, capfd):
    root = git_repo.root
    git_repo.commit(
        {
            "shop.py": BASE,
            "test_shop.py": "import shop\ndef test_price(): assert shop.price(1) == 1\n",
        }
    )
    (root / "shop.py").write_text(CURRENT)
    args = ["guard", "verify", "--repo", str(root), "--check-regressions", "--json"]
    assert run([*args, "--", TEST]) == 0
    capfd.readouterr()
    assert run([*args, "--fail-uncovered", "--", TEST]) == 1
    result = json.loads(capfd.readouterr().out)
    assert result["comparison"]["status"] == "both_passed"
    assert result["deletions"]["shop.py"]["missing"] == [3]
    assert result["counts"]["missing"] == 0
    assert "unobserved deleted lines on base 3" in render_verification(result)


def test_two_hunks_do_not_mix_base_and_current_coordinates(git_repo):
    root = git_repo.root
    # A local Git preference must not turn separated changes into one
    # replacement hunk spanning untouched statements.
    git_repo.git("config", "diff.interHunkContext", "6")
    git_repo.commit(
        {
            "shop.py": BASE + "\ndef tax(): return 1\n",
            "test_shop.py": ORIGINAL + "def test_tax(): assert shop.tax() == 1\n",
        }
    )
    (root / "shop.py").write_text(CURRENT + "\ndef tax(): return 2\n")
    result = verify(root, "HEAD", ["-q", "test_shop.py"], check_regressions=True)
    other = "test_shop.py::test_tax"
    assert result["files"]["shop.py"]["tests_by_line"] == {"4": [other]}
    assert result["deletions"]["shop.py"]["tests_by_line"] == {"2": [TEST], "3": [TEST]}
    comparison = result["comparison"]
    assert comparison["witnesses"] == {TEST: ["shop.py"], other: ["shop.py"]}
    assert comparison["deletion_hits"] == {TEST: {"shop.py": [2, 3]}}
    assert comparison["paired_with_execution"] == 2


def test_graph_and_replay_ignore_git_display_context(git_repo, monkeypatch):
    git_repo.commit({"shop.py": BASE})
    (git_repo.root / "shop.py").write_text(CURRENT)
    monkeypatch.setenv("GIT_DIFF_OPTS", "-u5")
    diff, _ = working_tree_diff(git_repo.root, "HEAD")
    assert diff == python_diff(git_repo.root, "HEAD")
    assert not added_lines(diff)
    assert base_rewritten_lines(diff, deletions_only=True) == {"shop.py": {2, 3}}


@pytest.mark.parametrize("fixture_on", ["base", "current"])
def test_fixture_or_file_inspection_cannot_supply_a_call(git_repo, fixture_on):
    root = git_repo.root
    condition = "old" if fixture_on == "current" else "not old"
    git_repo.commit(
        {
            "shop.py": BASE,
            "test_shop.py": (
                "import shop\nfrom pathlib import Path\n"
                "old = 'return 0' in Path('shop.py').read_text()\n"
                "def setup_function(): shop.price(-1)\n"
                "def test_price():\n"
                f"    if {condition}: shop.price(-1)\n"
                "    assert old\n"
            ),
        }
    )
    (root / "shop.py").write_text(CURRENT)
    result = verify(root, "HEAD", ["-q", TEST], check_regressions=True)
    assert result["pytest_exit_code"] == 1
    comparison = result["comparison"]
    assert comparison["status"] == "inconclusive"
    assert not comparison["witnesses"] and not comparison["deletion_hits"]
    assert comparison["unmatched_assertions"] == [TEST]
    if fixture_on == "base":
        assert result["deletions"]["shop.py"]["outside_tests"] == [2, 3]


def test_deleted_file_has_base_coverage_but_no_current_execution(git_repo):
    root = git_repo.root
    git_repo.commit(
        {
            "shop.py": BASE,
            "test_shop.py": (
                "from pathlib import Path\n"
                "def test_price():\n"
                "    assert Path('shop.py').exists()\n"
                "    import shop\n"
                "    assert shop.price(-1) == 0\n"
            ),
        }
    )
    (root / "shop.py").unlink()
    result = verify(root, "HEAD", ["-q", TEST], check_regressions=True)
    assert result["pytest_exit_code"] == 1
    assert result["deletions"]["shop.py"]["tests_by_line"]["3"] == [TEST]
    assert result["comparison"]["status"] == "inconclusive"
    assert result["comparison"]["paired_with_execution"] == 0
    assert not result["comparison"]["witnesses"]


def test_removed_continuation_does_not_claim_the_retained_statement(git_repo):
    root = git_repo.root
    git_repo.commit(
        {
            "shop.py": "def price(n):\n    return (\n        n\n        + 1\n    )\n",
            "test_shop.py": ORIGINAL,
        }
    )
    (root / "shop.py").write_text("def price(n):\n    return (\n        n\n    )\n")
    result = verify(root, "HEAD", ["-q", TEST], check_regressions=True)
    assert result["pytest_exit_code"] == 1
    assert not result["deletions"]["shop.py"]["tests_by_line"]
    assert result["comparison"]["status"] == "inconclusive"


def test_only_deleting_a_test_cannot_start_a_replay(git_repo):
    git_repo.commit({"shop.py": BASE, "test_shop.py": ORIGINAL})
    (git_repo.root / "test_shop.py").unlink()
    result = verify(git_repo.root, "HEAD", ["-q", TEST], check_regressions=True)
    assert (
        result["status"] == "no_changed_source" and result["pytest_exit_code"] is None
    )


@pytest.mark.parametrize(
    "deleted,status",
    [("# comment\n", "no_changed_statements"), ("def broken(:\n", "incomplete")],
)
def test_deleted_source_must_have_readable_statements(git_repo, deleted, status):
    git_repo.commit({"unused.py": deleted, "test_shop.py": "def test_price(): pass\n"})
    (git_repo.root / "unused.py").unlink()
    result = verify(git_repo.root, "HEAD", ["-q", TEST], check_regressions=True)
    assert result["status"] == status
    assert result["comparison"]["status"] == "inconclusive"
    if status == "incomplete":
        assert "unused.py on base" in render_verification(result)


def test_incomplete_base_measurement_cannot_clear_deletions(
    git_repo, tmp_path, monkeypatch
):
    git_repo.commit({"shop.py": BASE, "test_shop.py": ORIGINAL})
    (git_repo.root / "shop.py").write_text(CURRENT)
    # The current side has no lines to measure. Echoing that empty result
    # on the base side would silently lose the removed statements.
    (tmp_path / "_pytest_probe.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "spec = json.loads(Path(sys.argv[1]).read_text())\n"
        "if spec['side'] == 'base': assert spec['files'] == {'shop.py': [2, 3]}\n"
        "Path(sys.argv[2]).write_text(json.dumps({'tests_run': 1, 'files': {}}))\n"
    )
    monkeypatch.setattr(verification, "__file__", str(tmp_path / "verify.py"))
    with pytest.raises(SnapshotError, match="base coverage report is incomplete"):
        verify(git_repo.root, "HEAD", ["-q", TEST], check_regressions=True)


@pytest.mark.parametrize("version", ["base", "current"])
def test_exception_site_in_a_retained_line_is_only_a_hint(git_repo, version):
    # The historical static export check removed one item from a set.
    # Neither the set item nor the retained raise is a changed statement start.
    source = (
        "def check():\n"
        "    assets = {\n"
        "        'index.html',\n"
        "        'theme.js',\n"
        "    }\n"
        f"    if 'theme.js' {'in' if version == 'base' else 'not in'} assets:\n"
        "        raise ValueError('private details')\n"
    )
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": "import shop\ndef test_price(): shop.check()\n",
        }
    )
    (git_repo.root / "shop.py").write_text(source.replace("        'theme.js',\n", ""))
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", TEST],
        check_regressions=version == "current",
        compare_base=version == "base",
    )
    assert result["pytest_exit_code"] == int(version == "current")
    comparison = result["comparison"]
    assert comparison["status"] == "inconclusive"
    assert not comparison["new_errors"] and not comparison["witnesses"]
    line = 7 if version == "base" else 6
    assert comparison["error_locations"] == {
        TEST: {"version": version, "path": "shop.py", "line": line}
    }
    assert f"{version} traceback at shop.py:{line}" in render_verification(result)
    assert "private details" not in json.dumps(result)
