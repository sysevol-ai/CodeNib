# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Follow regression failures while preserving the initial selection and verdict."""

import json

import pytest

from codenib.cli import run
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def _receipt(repo):
    repo.commit(
        {
            "cart.py": (
                "def price():\n    from tax import fee\n"
                "    return fee(reduced=True) + 2\n"
            ),
            "tax.py": "def fee(reduced): return 3 if reduced else 5\n",
            "label.py": "def label(): return 'correct'\n",
            "other.py": "# preserve this edit\n",
            "test_order.py": (
                "from cart import price\nfrom label import label\n"
                "def test_receipt():\n    assert price() == 5\n"
                "    assert label() == 'correct'\n"
                "def test_guard(): assert price() > 0\n"
            ),
        }
    )
    root = repo.root
    (root / "cart.py").write_text("def price(): return 7\n")
    (root / "tax.py").unlink()
    repo.git("add", "cart.py", "tax.py")
    (root / "label.py").write_text("def label(): return 'bad'\n")
    (root / "other.py").write_text("# independent change\n")
    return root


def test_diagnosis_follows_later_assertion_and_keeps_original_failure(git_repo, capfd):
    root = _receipt(git_repo)
    index = git_repo.git("write-tree")
    patch = git_repo.git("diff")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--diagnose",
                "2",
                "--json",
                "--",
                "-q",
                "test_order.py",
            ]
        )
        == 1
    )
    original = json.loads(capfd.readouterr().out)
    case = "test_order.py::test_receipt"
    assert original["test_inputs"] == "base"
    assert original["comparison"]["status"] == "new_failure"
    diag = original["diagnosis"]
    assert diag["status"] == "matched" and diag["selected"] == 2
    assert diag["restored"] == [case] and not diag["remaining"]
    first, second = diag["trials"]
    assert first["status"] == "shifted" and not first["restored"]
    assert first["moved"] == [case] and first["kind"] == "import"
    assert first["runs"][0]["outcomes"][case] == ["assertion", 5]
    assert second["parent"] == 1 and second["status"] == "matched"
    assert set(second["files"]) == {"cart.py", "tax.py", "label.py"}
    assert diag["extra_runs"] == 6
    for trial in diag["trials"]:
        a, b = trial["runs"]
        assert a == b and a["outcomes"]["test_order.py::test_guard"] == ["pass"]
    assert git_repo.git("write-tree") == index and git_repo.git("diff") == patch
    assert not (root / "tax.py").exists()
    assert "label.py" in render_verification(original)


def test_changed_assertion_is_not_a_recovery_at_the_budget(git_repo):
    result = verify(_receipt(git_repo), "HEAD", ["-q", "test_order.py"], diagnose=1)
    diag = result["diagnosis"]
    assert diag["status"] == "no_match" and diag["budget_reached"]
    assert diag["trials"][0]["status"] == "shifted"
    assert diag["selected"] is None and not diag["restored"]
    assert diag["remaining"] == result["failed_tests"]


def test_green_result_cannot_drop_execution_of_earlier_file(git_repo):
    git_repo.commit(
        {
            "a.py": "def price(): return 5\n",
            "b.py": "def active(): return True\ndef fee(): return 1\n",
            "c.py": "def fast(): return False\n",
            "test_order.py": (
                "from a import price\nfrom b import fee, active\nfrom c import fast\n"
                "def test_price():\n"
                "    if fast() and active(): return\n"
                "    assert price()==5\n"
                "def test_tax(): assert price()==5\n"
                "def test_fee(): assert fee()==1\n"
            ),
        }
    )
    root = git_repo.root
    (root / "a.py").write_text("def price(): return 9\n")
    (root / "b.py").write_text("def active(): return False\ndef fee(): return 2\n")
    (root / "c.py").write_text("def fast(): return True\n")
    d = verify(root, "HEAD", ["-q", "test_order.py"], diagnose=2)["diagnosis"]
    first, second = d["trials"]
    assert first["status"] == d["status"] == "partial" and d["selected"] == 1
    assert d["remaining"] == ["test_order.py::test_fee"]
    assert second["runs"][0]["exit_code"] == 0
    assert second["status"] == "missing_execution"
    assert second["missing"] == "test_order.py::test_price"


def test_entire_base_never_counts_as_a_finding(git_repo):
    git_repo.commit(
        {
            "a.py": "x=1\n",
            "test_a.py": "def test_a():\n    import a\n    assert a.x==1\n",
        }
    )
    root = git_repo.root
    (root / "a.py").write_text("x=2\n")
    d = verify(root, "HEAD", ["-q", "test_a.py"], diagnose=3)["diagnosis"]
    assert d["status"] == "no_match" and d["selected"] is None
    assert not d["trials"] and d["extra_runs"] == 2


@pytest.mark.parametrize(
    "options",
    [
        {"diagnose": 0},
        {"diagnose": -1},
        {"isolate": 1},
        {"isolate_groups": 1},
        {"isolate_imports": True},
        {"combine": True},
        {"reduce_files": 1},
        {"compare_base": True},
        {"current_tests": True},
    ],
)
def test_diagnosis_rejects_invalid_limits_and_mixed_modes(tmp_path, options):
    with pytest.raises(ValueError, match="diagnose|current tests|current-tests"):
        verify(tmp_path, "HEAD", ["-q"], **{"diagnose": 1, **options})


def test_diagnosis_keeps_an_unrelated_change_in_the_same_file(git_repo):
    git_repo.commit(
        {
            "cost.py": (
                "def rate(): return 1\n\n"
                "def total(): return rate()+1\n\n"
                "def label(): return 'old'\n"
            ),
            "test_cost.py": (
                "from cost import total, label\n"
                "def test_total(): assert total()==2\n"
                "def test_label(): assert label()\n"
            ),
        }
    )
    root = git_repo.root
    (root / "cost.py").write_text(
        "def rate(): return 2\n\n"
        "def total(): return rate()+2\n\n"
        "def label(): return 'new'\n"
    )
    d = verify(root, "HEAD", ["-q", "test_cost.py"], diagnose=1)["diagnosis"]
    assert d["status"] == "matched" and d["selected"] == 1
    trial = d["trials"][0]
    assert trial["kind"] == "group"
    assert [h["base_start"] for h in trial["files"]["cost.py"]] == [1, 3]


def test_reject_joint_regression_and_never_sum_sibling_results(git_repo):
    git_repo.commit(
        {
            "a.py": "def price(): return 1\n",
            "b.py": "def tax(): return 2\n",
            "c.py": "def allowed(price, tax): return True\n",
            "test_cost.py": (
                "from a import price\nfrom b import tax\nfrom c import allowed\n"
                "def test_price(): assert price()==1\n"
                "def test_tax(): assert tax()==2\n"
                "def test_allowed(): assert allowed(price(),tax())\n"
            ),
        }
    )
    root = git_repo.root
    (root / "a.py").write_text("def price(): return 10\n")
    (root / "b.py").write_text("def tax(): return 20\n")
    (root / "c.py").write_text("def allowed(price, tax): return price+tax!=3\n")
    d = verify(root, "HEAD", ["-q", "test_cost.py"], diagnose=4)["diagnosis"]
    first, joint, sibling = d["trials"]
    assert first["status"] == sibling["status"] == d["status"] == "partial"
    assert first["parent"] == sibling["parent"] == 0 and joint["parent"] == 1
    assert joint["status"] == "regressed"
    assert joint["lost"] == ["test_cost.py::test_allowed"]
    assert d["selected"] == 1 and d["remaining"] == sibling["restored"]
    assert d["restored"] == ["test_cost.py::test_price"]


def test_reject_flaky_success_in_isolated_copy(git_repo, tmp_path):
    # Only a partially restored implementation reads this external marker.
    marker = tmp_path / "flag"
    git_repo.commit(
        {
            "a.py": "def total(): return 1\n",
            "b.py": "def active(): return False\n",
            "test_cost.py": (
                "from a import total\nfrom b import active\nfrom pathlib import Path\n"
                "def test_total():\n"
                "    assert total()==1\n"
                "    if active():\n"
                f"        flag=Path({str(marker)!r})\n"
                "        assert not flag.exists()\n"
                "        flag.touch()\n"
            ),
        }
    )
    root = git_repo.root
    (root / "a.py").write_text("def total(): return 2\n")
    (root / "b.py").write_text("def active(): return True\n")
    d = verify(root, "HEAD", ["-q", "test_cost.py"], diagnose=1)["diagnosis"]
    assert d["status"] == "no_match" and not d["restored"]
    first = d["trials"][0]
    assert first["status"] == "unstable_variant"
    assert [r["exit_code"] for r in first["runs"]] == [0, 1]


@pytest.mark.parametrize("entered_before_failure", [False, True])
def test_shifted_assertion_restores_only_the_affected_function(
    git_repo, entered_before_failure
):
    root = _receipt(git_repo)
    (root / "label.py").write_text(
        "def label():\n    text = 'correct'\n    prefix = ''\n    return prefix + text\n"
        "\ndef feature(): return 1\n"
    )
    if entered_before_failure:
        test = root / "test_order.py"
        test.write_text(
            test.read_text().replace(
                "    assert price() == 5",
                "    from label import feature\n"
                "    assert feature() > 0\n    assert price() == 5",
            )
        )
    git_repo.git("add", "label.py", "test_order.py")
    git_repo.git(
        "commit",
        "-qm",
        "test(order): extend receipt labels",
        "--",
        "label.py",
        "test_order.py",
    )
    (root / "label.py").write_text(
        "def label():\n    prefix = ''\n    return prefix + 'bad'\n"
        "\ndef feature(): return 2\n"
    )
    r = verify(root, "HEAD", ["-q", "test_order.py"], diagnose=2)
    d = r["diagnosis"]
    assert d["status"] == "matched" and d["selected"] == 2
    first, second = d["trials"]
    assert first["status"] == "shifted" and second["parent"] == 1
    assert second["kind"] == "function"
    assert [h["base_start"] for h in second["files"]["label.py"]] == [2, 4]
    assert len(second["runs"]) == 2
