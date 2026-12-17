# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""An import can suggest files to check. Only matched test executions count."""

import json

import pytest

from codenib.cli import run
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def _shop(repo, *, policy=False, eager=False):
    code = (
        "from .cost import amount\ndef total(): return amount()\n"
        if eager
        else "def total():\n    from .cost import amount\n    return amount()\n"
    )
    repo.commit(
        {
            "cart/__init__.py": "",
            "cart/bill.py": code,
            "cart/cost.py": "def amount(): return 5\n",
            "policy.py": "def require(): return 5\n",
            "test_shop.py": (
                "from cart.bill import total\n"
                "from policy import require\n"
                "def test_total(): assert total() == 5\n"
                "def test_neighbour(): assert require() == total()\n"
            ),
        }
    )
    root = repo.root
    (root / "cart/bill.py").write_text("def total(): return 1\n")
    (root / "cart/cost.py").unlink()
    repo.git("add", "cart")
    if policy:
        (root / "policy.py").write_text("def require(): return 1\n")
    return root


@pytest.mark.parametrize("other", [False, True])
def test_missing_runtime_import_requires_both_files(git_repo, capfd, other):
    root = _shop(git_repo)
    if other:
        (root / "policy.py").write_text("def require(): return 2 + 3\n")
    staged = git_repo.git("diff", "--cached")
    dirty = git_repo.git("diff")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--check-regressions",
                "--isolate-imports",
                "--json",
                "--",
                "-q",
                "test_shop.py",
            ]
        )
        == 1
    )
    result = json.loads(capfd.readouterr().out)
    assert result["comparison"]["status"] == "new_failure"
    pair = result["import_pair"]
    assert pair["status"] == "confirmed"
    assert pair["importer"] == "cart/bill.py" and pair["provider"] == "cart/cost.py"
    assert pair["module"] == "cart.cost" and pair["lines"] == [2]
    assert pair["tests"] == ["test_shop.py::test_neighbour", "test_shop.py::test_total"]
    assert pair["extra_runs"] == (8 if other else 6)
    importer, provider, both = pair["trials"]
    assert importer["missing_module"] == pair["tests"]
    assert not provider.get("missing_module")
    assert both.get("reused_base", False) is (not other)
    if other:
        assert both["runs"][0] == both["runs"][1]
        assert all(o == ["pass"] for o in both["runs"][0]["outcomes"].values())
    else:
        assert both["runs"] == []
        assert both["restored"] == pair["tests"]
    assert "cart.cost" in render_verification(result)
    assert git_repo.git("diff", "--cached") == staged and git_repo.git("diff") == dirty
    assert not (root / "cart/cost.py").exists()


def test_collection_failure_does_not_prove_an_interaction(git_repo):
    root = _shop(git_repo, eager=True)
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "incomparable" and not pair["tests"]
    assert pair["trials"][0]["runs"][0]["error"] == "collection_failed"
    assert pair["trials"][-1]["reused_base"]


def test_unrelated_edit_exposes_a_new_failure_in_pair(git_repo):
    root = _shop(git_repo, policy=True)
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "different_outcome" and not pair["tests"]
    assert pair["failed_in_pair"] == ["test_shop.py::test_neighbour"]


def test_caller_alone_can_be_enough(git_repo):
    root = _shop(git_repo)
    (root / "cart/cost.py").write_text("def amount(): return 2 + 3\n")
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "no_match" and not pair["tests"]
    assert len(pair["trials"][0]["restored"]) == 2


@pytest.mark.parametrize(
    "opts",
    [
        {},
        {"compare_base": True},
        {"check_regressions": True, "isolate": 1},
        {"check_regressions": True, "isolate_groups": 1},
        {"check_regressions": True, "reduce_files": 1},
    ],
)
def test_exclusive_strategy(tmp_path, opts):
    with pytest.raises(ValueError, match="--isolate-imports"):
        verify(tmp_path, "HEAD", ["-q"], isolate_imports=True, **opts)


def test_rank_only_observed_changed_imports_with_shared_failing_calls(tmp_path):
    from codenib.guard.import_pair import candidates

    app = tmp_path / "app"
    app.mkdir()
    (app / "a.py").write_text(
        "from . import b\nimport app.c as c\nfrom app.c import val\n"
        "import app.empty\nimport app.outside\nimport app.unknown\n"
    )
    for name in ("b", "c", "empty", "unknown", "outside"):
        (app / (name + ".py")).write_text("val = 1\n")
    base = {
        "modules": {
            f"app.{n}": f"app/{n}.py" for n in ("a", "b", "c", "empty", "outside")
        },
        "file_tests": {
            "app/a.py": ["one", "two", "passing"],
            "app/b.py": ["one", "passing"],
            "app/c.py": ["one", "two"],
            "app/empty.py": ["passing"],
            "app/unknown.py": ["one"],
            "app/outside.py": ["one", "two"],
        },
    }
    changed = set(base["file_tests"]) - {"app/outside.py"}
    pairs = candidates(tmp_path, changed, base, {"one", "two"})
    assert [(p["module"], p["lines"]) for p in pairs] == [
        ("app.c", [2, 3]),
        ("app.b", [1]),
    ]
    assert pairs[0]["shared"] == ["one", "two"]


def test_cannot_infer_dependency_from_two_calls_without_an_import(git_repo):
    git_repo.commit(
        {
            "fees.py": "def fee(): return 1\n",
            "prices.py": "def price(): return 2\n",
            "test_bill.py": (
                "from fees import fee\nfrom prices import price\n"
                "def test_bill(): assert price() + fee() == 3\n"
            ),
        }
    )
    root = git_repo.root
    (root / "fees.py").write_text("def fee(): return 10\n")
    (root / "prices.py").write_text("def price(): return 20\n")
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_bill.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "no_candidates"
    assert pair["extra_runs"] == 0 and not pair["trials"]


def test_missing_call_in_either_control_blocks_pair(git_repo):
    root = _shop(git_repo)
    # Keep a skipped call in the same selection on both revisions.
    (root / "test_more.py").write_text(
        "import pytest\ndef test_skip(): pytest.skip()\n"
    )
    git_repo.git("add", "test_more.py")
    git_repo.git("commit", "-q", "-m", "test", "--", "test_more.py")
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py", "test_more.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "inconclusive" and not pair["trials"]


def test_new_failure_only_on_second_restore_is_unstable(git_repo, tmp_path):
    root = _shop(git_repo)
    # The provider-only variant leaves the current caller in place.
    # Deliberately vary its outcome across the two fresh copies.
    flag = tmp_path / "called"
    (root / "cart/bill.py").write_text(
        "from pathlib import Path\n"
        "def total():\n"
        "    if Path(__file__).with_name('cost.py').exists():\n"
        f"        flag = Path({str(flag)!r})\n"
        "        if flag.exists(): return 5\n"
        "        flag.touch()\n"
        "    return 1\n"
    )
    pair = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate_imports=True,
    )["import_pair"]
    assert pair["status"] == "unstable_variant" and not pair["tests"]
    assert pair["trials"][1]["status"] == "unstable_variant"
