# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Revert one Git hunk at a time, keeping the tests and all other edits fixed."""

import json

import pytest

from codenib.cli import run
from codenib.guard.impact import file_hunks
from codenib.guard.isolate import _variant
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def _shop(git_repo, body):
    old = "def cost():\n    return 1\n\ndef label():\n    return 'old'\n"
    git_repo.commit({"shop.py": old, "test_shop.py": "import shop\n" + body})
    (git_repo.root / "shop.py").write_text(old.replace("1", "2").replace("old", "new"))
    return git_repo.root


def test_two_failures_localize_to_different_edits_in_the_same_file(git_repo, capfd):
    root = _shop(
        git_repo,
        "from pathlib import Path\n"
        "def test_cost():\n"
        "    marker = Path('marker')\n"
        "    assert not marker.exists()\n"
        "    marker.touch()\n"
        "    assert shop.cost() == 2\n"
        "def test_label():\n"
        "    assert shop.cost() > 0\n"
        "    assert shop.label() == 'new'\n",
    )
    git_repo.git("add", "shop.py")
    staged = git_repo.git("diff", "--cached")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--compare-base",
                "--isolate",
                "2",
                "--json",
                "--",
                "-q",
                "test_shop.py",
            ]
        )
        == 0
    )
    result = json.loads(capfd.readouterr().out)
    assert result["comparison"]["status"] == "distinguished"
    report = result["isolation"]
    assert report["status"] == "isolated"
    assert report["extra_runs"] == 6 and report["eligible"] == 2
    assert [c["python_sha256"] for c in report["controls"]] == [
        result["comparison"]["current_python_sha256"],
        result["comparison"]["base_python_sha256"],
    ]
    trials = report["trials"]
    assert [t["current_start"] for t in trials] == [2, 5]
    assert [t["tests"] for t in trials] == [
        ["test_shop.py::test_cost"],
        ["test_shop.py::test_label"],
    ]
    for trial in trials:
        assert trial["status"] == "reproduced"
        first, second = trial["runs"]
        assert first == second
    assert "shop.py @@ -2,1 +2,1 @@" in render_verification(result)
    assert git_repo.git("diff", "--cached") == staged and not git_repo.git("diff")
    assert not (root / "marker").exists()


def test_regression_limit_prefers_reached_hunk_and_preserves_pytest_exit(
    git_repo, capfd
):
    root = _shop(git_repo, "def test_label(): assert shop.label() == 'old'\n")
    (root / "test_shop.py").write_text("def test_label(): pass\n")
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--check-regressions",
                "--isolate",
                "1",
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
    report = result["isolation"]
    assert report["eligible"] == 2 and report["extra_runs"] == 4
    assert "1 of 2 eligible" in render_verification(result)
    (trial,) = report["trials"]
    assert trial["current_start"] == 5 and trial["tests"] == [
        "test_shop.py::test_label"
    ]
    assert all(not r["exit_code"] for r in trial["runs"])


def test_removed_operand_replays_error_without_manufacturing_a_statement(
    git_repo, capfd
):
    source = (
        "def validate():\n"
        "    assets = {\n"
        "        'index',\n"
        "        'obsolete',\n"
        "    }\n"
        "    if 'obsolete' in assets: raise ValueError('private')\n"
    )
    git_repo.commit(
        {"app.py": source, "test_app.py": "import app\ndef test_ok(): app.validate()\n"}
    )
    (git_repo.root / "app.py").write_text(source.replace("        'obsolete',\n", ""))
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(git_repo.root),
                "--compare-base",
                "--isolate",
                "1",
                "--json",
                "--",
                "-q",
                "test_app.py",
            ]
        )
        == 2
    )
    out = capfd.readouterr().out
    assert "private" not in out
    result = json.loads(out)
    assert result["comparison"]["status"] == "inconclusive"
    assert not result["comparison"]["deletion_hits"]
    (trial,) = result["isolation"]["trials"]
    assert trial["base_start"] == 4 and trial["current_count"] == 0
    assert trial["priority"] == "statement"
    assert trial["tests"] == ["test_app.py::test_ok"]
    assert trial["runs"][0]["outcomes"]["test_app.py::test_ok"] == [
        "exception",
        "ValueError",
        "app.py",
        6,
    ]


def test_reverting_an_insertion_preserves_crlf_and_missing_final_lf(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    name = "a b.py"
    (old / name).write_bytes(b"return 0")
    (new / name).write_bytes(b"before\r\nreturn 0\r\nafter")
    diff = (
        "diff --git a/a b.py b/a b.py\n--- a/a b.py\t\n+++ b/a b.py\t\n"
        "@@ -1 +1,3 @@\n"
    )
    before, after, hunks = next(file_hunks(diff))
    assert before == after == name
    assert _variant(old, new, name, hunks[0], hunks) == b"return 0"
    (old / name).write_bytes(b"return 0\r\nafter")
    _, _, hunks = next(file_hunks(diff.replace("-1 +1,3", "-0,0 +1")))
    assert _variant(old, new, name, hunks[0], hunks) == b"return 0\r\nafter"
    (old / name).write_bytes(b"return 1\r\nafter")
    assert _variant(old, new, name, hunks[0], hunks) is None


def test_different_failure_in_a_partial_patch_is_not_a_reproduction(git_repo):
    root = _shop(
        git_repo,
        "def test_cost():\n"
        "    if (shop.cost() == 2) != (shop.label() == 'new'):\n"
        "        raise KeyError('edits depend on each other')\n"
        "    assert shop.cost() == 2\n",
    )
    result = verify(root, "HEAD", ["-q", "test_shop.py"], compare_base=True, isolate=2)
    report = result["isolation"]
    assert report["status"] == "no_match"
    assert all(
        t["status"] == "different_failure" and not t["tests"] for t in report["trials"]
    )


@pytest.mark.parametrize(
    "flag, key", [("--isolate", "isolation"), ("--reduce-files", "reduction")]
)
def test_unstable_control_stops_before_any_edits(
    git_repo, tmp_path, monkeypatch, capfd, flag, key
):
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    root = _shop(
        git_repo,
        "import os\nfrom pathlib import Path\n"
        "def test_cost():\n"
        "    if shop.cost() == 2: Path(os.environ['SEEN']).touch(exist_ok=False)\n"
        "    assert shop.cost() == 2\n",
    )
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--compare-base",
                flag,
                "1",
                "--json",
                "--",
                "-q",
                "test_shop.py",
            ]
        )
        == 2
    )
    result = json.loads(capfd.readouterr().out)
    report = result[key]
    assert report["status"] == "unstable_controls"
    assert not report["trials"] and report["extra_runs"] == 1


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("Path('shop.py').write_text('')", "invalid_run"),
        ("Path(os.environ['SEEN']).touch(exist_ok=False)", "unstable_variant"),
    ],
)
def test_discard_modified_or_unstable_variants(
    git_repo, tmp_path, monkeypatch, action, expected
):
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    root = _shop(
        git_repo,
        "import os\nfrom pathlib import Path\n"
        "def test_cost():\n"
        "    if shop.cost() == 1 and shop.label() == 'new':\n"
        f"        {action}\n"
        "    assert shop.cost() == 2\n",
    )
    source = (root / "shop.py").read_bytes()
    result = verify(root, "HEAD", ["-q", "test_shop.py"], compare_base=True, isolate=1)
    (trial,) = result["isolation"]["trials"]
    assert trial["status"] == expected and not trial["tests"]
    if expected == "invalid_run":
        assert trial["runs"][0]["error"] == "changed_inputs"
    assert source == (root / "shop.py").read_bytes()


def test_matching_passes_do_not_run_extra_suites(git_repo):
    root = _shop(git_repo, "def test_cost(): assert shop.cost() > 0\n")
    result = verify(
        root, "HEAD", ["-q", "test_shop.py"], check_regressions=True, isolate=1
    )
    assert result["isolation"]["status"] == "no_contrast"
    assert result["isolation"]["extra_runs"] == 0


@pytest.mark.parametrize(
    ("test_source", "expected"),
    [
        ("import feature\ndef test_new(): assert feature.enabled()\n", "inconclusive"),
        (
            "def test_new():\n    import feature\n    assert feature.enabled()\n",
            "no_candidates",
        ),
    ],
)
def test_new_module_never_becomes_a_same_path_trial(git_repo, test_source, expected):
    git_repo.commit({"test_feature.py": test_source})
    (git_repo.root / "feature.py").write_text("def enabled(): return True\n")
    git_repo.git("add", "feature.py")
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_feature.py"], compare_base=True, isolate=1
    )
    report = result["isolation"]
    assert report["status"] == expected
    assert report["extra_runs"] == 0 and not report["trials"]


def test_executing_an_edit_is_insufficient_to_blame_it(git_repo):
    root = _shop(
        git_repo,
        "def test_label():\n"
        "    assert shop.cost() > 0\n"
        "    assert shop.label() == 'new'\n",
    )
    result = verify(root, "HEAD", ["-q", "test_shop.py"], compare_base=True, isolate=1)
    report = result["isolation"]
    assert report["status"] == "no_match" and report["eligible"] == 2
    (trial,) = report["trials"]
    assert trial["current_start"] == 2 and trial["priority"] == "statement"
    assert trial["status"] == "no_match" and not trial["tests"]


def test_replays_require_explicit_pair_and_budget(git_repo):
    with pytest.raises(ValueError, match="--isolate"):
        verify(git_repo.root, "HEAD", ["-q"], isolate=1)
    with pytest.raises(ValueError, match="positive limit"):
        verify(git_repo.root, "HEAD", ["-q"], check_regressions=True, isolate=0)


def test_small_budget_spreads_trials_across_distinct_failing_calls(git_repo):
    source = (
        "def fee():\n    return 3\n\n"
        "def cost(n):\n    price = 10\n    total = price * n\n    return total\n"
    )
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": (
                "import shop, pytest\n"
                "def test_fee(): assert shop.fee() == 3\n"
                "@pytest.mark.parametrize('n', [2, 3])\n"
                "def test_cost(n): assert shop.cost(n) == 10 * n\n"
                "def test_ok(): assert shop.fee() > 0\n"
            ),
        }
    )
    (git_repo.root / "shop.py").write_text(
        source.replace("return 3", "return 4")
        .replace("price = 10", "price = 20")
        .replace("return total", "return int(total)")
    )
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_shop.py"], check_regressions=True, isolate=2
    )
    first, second = result["isolation"]["trials"]
    assert [first["current_start"], second["current_start"]] == [5, 2]
    assert first["tests"] == [
        "test_shop.py::test_cost[2]",
        "test_shop.py::test_cost[3]",
    ]
    assert second["tests"] == ["test_shop.py::test_fee"]
    assert first["statement_tests"] == first["tests"]
    assert second["statement_tests"] == second["tests"]
