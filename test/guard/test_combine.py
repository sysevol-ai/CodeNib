# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Check whether independently reproduced edits still work together."""

import json

import pytest

from codenib.cli import run
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_overlapping_groups_restore_an_additional_test_without_reverting_the_file(
    git_repo, capfd
):
    source = (
        "def unit(): return 1\n\n"
        "def price(): return unit() + 2\n\n"
        "def fee(): return unit() + 3\n\n"
        "def label(): return 'old'\n"
    )
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": (
                "import shop, pytest\n"
                "@pytest.mark.parametrize('n', [1, 2])\n"
                "def test_price(n): assert n * shop.price() == 3 * n\n"
                "@pytest.mark.parametrize('n', [1, 2])\n"
                "def test_fee(n): assert n * shop.fee() == 4 * n\n"
                "def test_bill(): assert shop.price() + shop.fee() == 7\n"
                "def test_label(): assert shop.label() == 'old'\n"
            ),
        }
    )
    path = git_repo.root / "shop.py"
    path.write_text(
        source.replace("1", "10")
        .replace("2", "20")
        .replace("3", "30")
        .replace("old", "new")
    )
    git_repo.git("add", "shop.py")
    staged = git_repo.git("diff", "--cached")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(git_repo.root),
                "--check-regressions",
                "--isolate",
                "1",
                "--isolate-groups",
                "2",
                "--combine",
                "--json",
                "--",
                "-q",
                "test_shop.py",
            ]
        )
        == 1
    )
    result = json.loads(capfd.readouterr().out)
    report = result["isolation"]
    assert report["extra_runs"] == 9
    assert [t["status"] for t in report["trials"]] == [
        "no_match",
        "reproduced",
        "reproduced",
    ]
    joint = report["combination"]
    assert joint["members"] == [2, 3]
    assert joint["status"] == "reproduced"
    assert joint["additional"] == ["test_shop.py::test_bill"]
    assert len(joint["tests"]) == 5
    assert [h["base_start"] for h in joint["files"]["shop.py"]] == [1, 3, 5]
    first, second = joint["runs"]
    assert first == second
    assert first["outcomes"]["test_shop.py::test_label"] == ["assertion", 7]
    assert git_repo.git("diff", "--cached") == staged and not git_repo.git("diff")
    assert "Only together" in render_verification(result)


@pytest.mark.parametrize("outcome", ["reproduced", "lost", "different_failure"])
def test_combination_across_files_checks_lost_and_new_failures(git_repo, outcome):
    files = {
        "prices.py": "def price(): return 1\n",
        "fees.py": "def fee(): return 2\n",
        "policy.py": "def allowed(): return True\n",
        "test_bill.py": (
            "from prices import price\nfrom fees import fee\nfrom policy import allowed\n"
            "def test_price(): assert price() == 1 and allowed()\n"
            "def test_fee(): assert fee() == 2\n"
            "def test_bill(): assert price() + fee() == 3\n"
        ),
    }
    if outcome == "different_failure":
        files["test_bill.py"] += "def test_policy(): assert allowed()\n"
    git_repo.commit(files)
    root = git_repo.root
    (root / "prices.py").write_text("def price(): return 10\n")
    (root / "fees.py").write_text("def fee(): return 20\n")
    if outcome == "reproduced":
        (root / "policy.py").write_text("def allowed(): return 1 == 1\n")
    else:
        (root / "policy.py").write_text(
            "from prices import price\nfrom fees import fee\n"
            "def allowed(): return (price(), fee()) != (1, 2)\n"
        )
    result = verify(
        root,
        "HEAD",
        ["-q", "test_bill.py"],
        check_regressions=True,
        isolate=2,
        combine=True,
    )
    report = result["isolation"]
    assert all(t["status"] == "reproduced" for t in report["trials"])
    joint = report["combination"]
    assert sorted(joint["files"]) == ["fees.py", "prices.py"]
    assert joint["status"] == outcome and report["extra_runs"] == 8
    assert joint["runs"][0] == joint["runs"][1]
    if outcome == "reproduced":
        assert joint["additional"] == ["test_bill.py::test_bill"]
    else:
        assert joint["lost"] == ["test_bill.py::test_price"]
        assert not joint["tests"] and not joint["additional"]
    if outcome == "different_failure":
        assert joint["failed_only_in_trial"] == ["test_bill.py::test_policy"]
        assert "test_bill.py::test_policy" in render_verification(result)


def test_combining_every_edit_cannot_claim_a_base_replay(git_repo):
    git_repo.commit(
        {
            "shop.py": "def price(): return 1\n\ndef fee(): return 2\n",
            "test_shop.py": (
                "import shop\n"
                "def test_price(): assert shop.price() == 1\n"
                "def test_fee(): assert shop.fee() == 2\n"
            ),
        }
    )
    (git_repo.root / "shop.py").write_text(
        "def price(): return 10\n\ndef fee(): return 20\n"
    )
    report = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate=2,
        combine=True,
    )["isolation"]
    assert report["combination"]["status"] == "already_tested"
    assert not report["combination"]["runs"] and report["extra_runs"] == 6


@pytest.mark.parametrize("options", [{}, {"reduce_files": 1}])
def test_combination_requires_hunk_trials(git_repo, options):
    with pytest.raises(ValueError, match="--combine"):
        verify(
            git_repo.root, "HEAD", ["-q"], compare_base=True, combine=True, **options
        )


@pytest.mark.parametrize(
    "action,status",
    [
        ("Path('shop.py').write_text('')", "invalid_run"),
        ("Path(os.environ['MARKER']).touch(exist_ok=False)", "unstable_variant"),
    ],
)
def test_only_joint_source_mutates_or_fails_on_repeat(
    git_repo, tmp_path, monkeypatch, action, status
):
    monkeypatch.setenv("MARKER", str(tmp_path / "outside"))
    source = "def price(): return 1\n\ndef fee(): return 2\n\nversion = 1\n"
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": (
                "import os, shop\nfrom pathlib import Path\n"
                "def test_price(): assert shop.price() == 10\n"
                "def test_fee(): assert shop.fee() == 20\n"
                "def test_control():\n"
                "    if (shop.price(), shop.fee(), shop.version) == (1, 2, 2):\n"
                f"        {action}\n"
            ),
        }
    )
    edited = "def price(): return 10\n\ndef fee(): return 20\n\nversion = 2\n"
    path = git_repo.root / "shop.py"
    path.write_text(edited)
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_shop.py"],
        compare_base=True,
        isolate=2,
        combine=True,
    )
    assert result["comparison"]["status"] == "distinguished"
    joint = result["isolation"]["combination"]
    assert joint["status"] == status and not joint["tests"]
    if status == "invalid_run":
        assert len(joint["runs"]) == 1 and joint["runs"][0]["error"] == "changed_inputs"
    else:
        first, repeat = joint["runs"]
        assert first["outcomes"] != repeat["outcomes"]
    assert path.read_text() == edited


def test_joint_pass_must_still_reach_the_individually_reproduced_file(git_repo):
    git_repo.commit(
        {
            "prices.py": "def price(): return 1\n",
            "fees.py": "def fee(): return 2\n",
            "policy.py": "bypass = False\n",
            "test_bill.py": (
                "from prices import price\nfrom fees import fee\nfrom policy import bypass\n"
                "def test_price(): assert (fee() == 2 and bypass) or price() == 1\n"
                "def test_fee(): assert fee() == 2\n"
            ),
        }
    )
    root = git_repo.root
    (root / "prices.py").write_text("def price(): return 10\n")
    (root / "fees.py").write_text("def fee(): return 20\n")
    (root / "policy.py").write_text("bypass = True\n")
    result = verify(
        root,
        "HEAD",
        ["-q", "test_bill.py"],
        check_regressions=True,
        isolate=2,
        combine=True,
    )
    joint = result["isolation"]["combination"]
    assert joint["status"] == "missing_execution" and not joint["tests"]
    assert all(r["exit_code"] == 0 for r in joint["runs"])
