# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Change several Python files without editing the user's checkout."""

import json

import pytest

from codenib.cli import run
from codenib.guard.reduce import reduce_patch
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_keep_coupled_changes_and_a_new_dependency(git_repo, capfd):
    root = git_repo.root
    git_repo.commit(
        {
            "search.py": "import data.index as idx\ndef lookup(): return idx.first(False)\n",
            "data/__init__.py": "",
            "data/index.py": "def first(eligible): return None\n",
            "display.py": "def title(): return 'old'\n",
            "test_lookup.py": "def test_old(): pass\n",
        }
    )
    (root / "search.py").write_text(
        "import data.index as idx\ndef lookup(): return idx.first(True)\n"
    )
    (root / "data/index.py").write_text(
        "from .helper import get\ndef first(eligible): return get() if eligible else None\n"
    )
    (root / "data/helper.py").write_text("def get(): return 'result'\n")
    (root / "display.py").write_text("def title(): return 'new'\n")
    (root / "test_lookup.py").write_text(
        "from search import lookup\ndef test_result(): assert lookup() == 'result'\n"
    )
    git_repo.git("add", "display.py")
    index = git_repo.git("write-tree")
    status = git_repo.git("status", "--porcelain")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--compare-base",
                "--reduce-files",
                "8",
                "--json",
                "--",
                "-q",
                "test_lookup.py",
            ]
        )
        == 0
    )
    result = json.loads(capfd.readouterr().out)
    assert result["comparison"]["status"] == "distinguished"
    report = result["reduction"]
    assert report["status"] == "reduced"
    assert report["kept"] == ["data/helper.py", "data/index.py", "search.py"]
    assert report["removed"] == ["display.py"]
    assert report["tests"] == ["test_lookup.py::test_result"]
    assert report["without_siblings"] == {"data": "matches_base"}
    assert report["without_file"] == {
        "data/helper.py": "invalid_run",
        "data/index.py": "matches_base",
        "search.py": "matches_base",
    }
    assert any(
        row["kept"] == ["search.py"] and row["status"] == "matches_base"
        for row in report["trials"]
    )
    assert report["extra_runs"] == 2 + sum(len(t["runs"]) for t in report["trials"])
    assert report["extra_runs"] <= 2 + 2 * report["limit"]
    assert len(report["controls"]) == 2
    assert not report["budget_exhausted"]
    for row in report["trials"]:
        if row["status"].startswith("matches"):
            assert len(row["runs"]) == 2 and row["runs"][0] == row["runs"][1]
    assert "data/helper.py" in render_verification(result)
    assert "directly in data — matches_base" in render_verification(result)
    assert git_repo.git("write-tree") == index
    assert git_repo.git("status", "--porcelain") == status
    assert (root / "data/helper.py").read_text() == "def get(): return 'result'\n"


def test_reduction_keeps_base_tests_and_a_pure_deletion(git_repo, tmp_path, capfd):
    git_repo.commit(
        {
            "price.py": "def cost(n):\n    if n<0: return 0\n    return n\n",
            "name.py": "def label(): return 1\n",
            "test_more.py": "from price import cost\ndef test_ok(): assert cost(2)==2\n",
            "test_price.py": (
                "from price import cost\ndef test_negative(): assert cost(-1)==0\n"
            ),
        }
    )
    root = git_repo.root
    (root / "price.py").write_text("def cost(n):\n    return n\n")
    (root / "name.py").unlink()
    (root / "test_price.py").write_text("def test_negative(): assert True\n")
    x = verify(
        root, "HEAD", ["-q", "test_price.py"], check_regressions=True, reduce_files=1
    )
    assert x["status"] == "pytest_failed" and x["comparison"]["status"] == "new_failure"
    r = x["reduction"]
    assert r["kept"] == ["price.py"] and r["removed"] == ["name.py"]
    assert r["without_file"] == {"price.py": "matches_base"}
    assert r["extra_runs"] == 4 and not r["budget_exhausted"]
    assert not (root / "name.py").exists()
    report = tmp_path / "failure.json"
    report.write_text(json.dumps(x))
    # A match on a known failure reproduces the regression. Never exit green.
    capfd.readouterr()
    assert (
        run(
            [
                "guard",
                "check-reduction",
                "--repo",
                str(root),
                "--report",
                str(report),
                "--json",
                "--",
                "-q",
                "test_price.py",
                "test_more.py",
            ]
        )
        == 1
    )
    wider = json.loads(capfd.readouterr().out)
    assert wider["test_inputs"] == "base" and wider["status"] == "matched"
    assert wider["focus_failures"] == ["test_price.py::test_negative"]


@pytest.mark.parametrize(
    "args",
    [
        {"reduce_files": 1},
        {"compare_base": True, "isolate": 1, "reduce_files": 1},
        {"check_regressions": True, "reduce_files": 0},
    ],
)
def test_file_search_needs_its_own_explicit_budget_and_pair(git_repo, args):
    with pytest.raises(ValueError, match="--reduce-files"):
        verify(git_repo.root, "HEAD", [], **args)


def _search(limit, outcome):
    files = frozenset(["a.py", "b.py", "c.py"])
    traced = {"file_tests": {name: ["test"] for name in files}, "hunk_tests": {}}

    def replay(subset, receipts):
        receipts.append({"python_sha256": "fixed"})
        return outcome(subset, len(receipts)), traced

    return reduce_patch(
        {"trials": [], "limit": limit},
        files,
        {"test"},
        traced,
        traced,
        "current",
        "base",
        replay,
    )


def test_recheck_a_rejected_removal_after_cutting_a_different_file():
    # Dropping a alone fails. Dropping b and then a works.
    result = _search(4, lambda subset, _: "base" if "b.py" in subset else "current")
    assert [row["kept"] for row in result["trials"]] == [
        ["b.py", "c.py"],
        ["a.py", "c.py"],
        ["c.py"],
    ]
    assert result["kept"] == ["c.py"]
    assert not result["budget_exhausted"]


def test_budget_never_promotes_an_earlier_reversal_to_final_evidence():
    result = _search(2, lambda subset, _: "base" if "b.py" in subset else "current")
    assert result["kept"] == ["a.py", "c.py"]
    assert result["budget_exhausted"]
    assert result["without_file"] == {"a.py": "untried", "c.py": "untried"}


@pytest.mark.parametrize(
    "outcomes, status",
    [
        (["current", "base"], "unstable_variant"),
        (["other"], "different_outcome"),
        ([None], "invalid_run"),
    ],
)
def test_unconfirmed_trial_cannot_shrink_the_patch(outcomes, status):
    result = _search(1, lambda _, i: outcomes[i - 1])
    assert result["status"] == "not_reduced"
    assert result["without_file"]["a.py"] == status
    assert len(result["trials"][0]["runs"]) == len(outcomes)
