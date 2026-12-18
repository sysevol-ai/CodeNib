# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay single and related edits with the tests and all other edits fixed."""

import json

import pytest

from codenib.cli import run
from codenib.guard.impact import file_hunks
from codenib.guard.isolate import _variant
from codenib.guard.verify import record, render_verification, verify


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
    assert _variant(old, new, name, (hunks[0],), hunks) == b"return 0"
    (old / name).write_bytes(b"return 0\r\nafter")
    _, _, hunks = next(file_hunks(diff.replace("-1 +1,3", "-0,0 +1")))
    assert _variant(old, new, name, (hunks[0],), hunks) == b"return 0\r\nafter"
    (old / name).write_bytes(b"return 1\r\nafter")
    assert _variant(old, new, name, (hunks[0],), hunks) is None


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
    "flags, key",
    [
        (["--isolate", "1"], "isolation"),
        (["--isolate", "1", "--isolate-groups", "1"], "isolation"),
        (["--reduce-files", "1"], "reduction"),
    ],
)
def test_unstable_control_stops_before_any_edits(
    git_repo, tmp_path, monkeypatch, capfd, flags, key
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
                *flags,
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


@pytest.mark.parametrize("group_limit", [None, 1])
def test_matching_passes_do_not_run_extra_suites(git_repo, group_limit):
    root = _shop(git_repo, "def test_cost(): assert shop.cost() > 0\n")
    result = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate=1,
        isolate_groups=group_limit,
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


@pytest.mark.parametrize("group_limit", [None, 1])
def test_executing_an_edit_is_insufficient_to_blame_it(git_repo, group_limit):
    root = _shop(
        git_repo,
        "def test_label():\n"
        "    assert shop.cost() > 0\n"
        "    assert shop.label() == 'new'\n",
    )
    result = verify(
        root,
        "HEAD",
        ["-q", "test_shop.py"],
        compare_base=True,
        isolate=1,
        isolate_groups=group_limit,
    )
    report = result["isolation"]
    assert report["status"] == "no_match" and report["eligible"] == 2
    if group_limit:
        assert report["fallback"] == {"limit": 1, "eligible": 0}
        assert report["extra_runs"] == 3
    (trial,) = report["trials"]
    assert trial["current_start"] == 2 and trial["priority"] == "statement"
    assert trial["status"] == "no_match" and not trial["tests"]


def test_replays_require_explicit_pair_and_budget(git_repo):
    with pytest.raises(ValueError, match="--isolate"):
        verify(git_repo.root, "HEAD", ["-q"], isolate=1)
    with pytest.raises(ValueError, match="positive limit"):
        verify(git_repo.root, "HEAD", ["-q"], check_regressions=True, isolate=0)
    for incompatible in (
        {},
        {"isolate": 1},
        {"check_regressions": True, "reduce_files": 1},
        {"compare_base": True, "reduce_files": 1, "isolate": 1},
    ):
        with pytest.raises(ValueError, match="--isolate-groups"):
            verify(git_repo.root, "HEAD", ["-q"], isolate_groups=1, **incompatible)
    with pytest.raises(ValueError, match="positive limit"):
        verify(git_repo.root, "HEAD", ["-q"], compare_base=True, isolate_groups=0)
    with pytest.raises(ValueError, match="positive limit"):
        verify(
            git_repo.root,
            "HEAD",
            ["-q"],
            compare_base=True,
            isolate=0,
            isolate_groups=1,
        )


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


@pytest.mark.parametrize("singles", [False, True])
def test_group_can_restore_two_changes_while_keeping_another(git_repo, capfd, singles):
    source = (
        "def total(n):\n    price = 10\n    amount = price * n\n    return amount\n\n"
        "def currency():\n    return 'EUR'\n"
    )
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": (
                "import shop, pytest\n"
                "@pytest.mark.parametrize('n', [2, 3])\n"
                "def test_total(n): assert shop.total(n) == 10 * n\n"
                "def test_currency(): assert shop.currency() == 'EUR'\n"
            ),
        }
    )
    edited = source.replace("10", "11").replace("return amount", "return amount + 1")
    edited = edited.replace("EUR", "USD")
    (git_repo.root / "shop.py").write_text(edited)
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(git_repo.root),
                "--check-regressions",
                *(["--isolate", "1"] if singles else []),
                "--isolate-groups",
                "2",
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
    assert report["status"] == "isolated" and len(report["controls"]) == 2
    if singles:
        assert report["mode"] == "single_then_groups" and report["limit"] == 3
        assert report["eligible"] == 4 and report["extra_runs"] == 5
        assert report["fallback"] == {"limit": 2, "eligible": 1}
        single, trial = report["trials"]
        assert single["status"] == "no_match" and single["base_start"] == 2
        assert len(single["runs"]) == 1
    else:
        assert report["mode"] == "groups" and report["eligible"] == 1
        assert report["extra_runs"] == 4
        (trial,) = report["trials"]
    assert [h["base_start"] for h in trial["hunks"]] == [2, 4]
    assert trial["tests"] == [
        "test_shop.py::test_total[2]",
        "test_shop.py::test_total[3]",
    ]
    first, second = trial["runs"]
    assert first == second
    assert first["outcomes"]["test_shop.py::test_currency"] == ["assertion", 4]
    assert (git_repo.root / "shop.py").read_text() == edited
    output = render_verification(result)
    assert "shop.py @@ -2,1 +2,1 @@ @@ -4,1 +4,1 @@" in output
    assert trial["file_hunks"] == 3 and "2 of 3 edits" in output
    assert "together" in output and "just this hunk" not in output
    if singles:
        assert "2 of 4 eligible candidates tried" in output
        assert "shop.py @@ -2,1 +2,1 @@ — no_match" in output


def test_single_reproduction_skips_even_an_eligible_group(git_repo):
    source = "def price():\n    x = 1\n    y = x\n    return y\n\nname = 'old'\n"
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": "import shop\ndef test_price(): assert shop.price() == 1\n",
        }
    )
    edited = source.replace("1", "2").replace("return y", "return int(y)")
    (git_repo.root / "shop.py").write_text(edited.replace("old", "new"))
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate=1,
        isolate_groups=1,
    )
    report = result["isolation"]
    assert report["status"] == "isolated" and report["extra_runs"] == 4
    assert report["fallback"] == {"limit": 1}
    (single,) = report["trials"]
    assert single["tests"] == ["test_shop.py::test_price"]
    assert "just this hunk" in render_verification(result)


def test_group_follows_an_import_that_never_ran_in_a_test_call(git_repo):
    source = (
        "from math import ceil as up\n\n"
        "def shipping(n):\n    return up(n / 2)\n\n"
        "def currency():\n    return 'EUR'\n"
    )
    git_repo.commit(
        {
            "shop.py": source,
            "test_shop.py": "import shop\ndef test_shipping(): assert shop.shipping(3) == 2\n",
        }
    )
    edited = (
        source.split("\n", 1)[1].replace("up(n / 2)", "n // 2").replace("EUR", "USD")
    )
    (git_repo.root / "shop.py").write_text(edited)
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_shop.py"],
        check_regressions=True,
        isolate_groups=1,
    )
    report = result["isolation"]
    assert report["status"] == "isolated"
    (trial,) = report["trials"]
    assert [h["base_start"] for h in trial["hunks"]] == [1, 4]
    assert trial["tests"] == ["test_shop.py::test_shipping"]
    assert trial["supporting_lines"] == [1]


def test_recorded_neighbor_exposes_a_false_fix(git_repo, tmp_path):
    source = (
        "def select(paths):\n"
        "    allowed = [p for p in paths if not p.startswith('.')]\n"
        "    allowed.sort()\n"
        "    return [p for p in allowed if p.endswith('.py')]\n"
    )
    git_repo.commit(
        {
            "files.py": source,
            "test_files.py": (
                "from files import select\n"
                "def test_exclude_hidden(): assert select(['ok.py', '.x.py']) == ['ok.py']\n"
                "def test_filter_suffix(): assert select(['ok.py', 'file.md']) == ['ok.py']\n"
            ),
        }
    )
    root = git_repo.root
    recording = tmp_path / "observations.json"
    recording.write_text(json.dumps(record(root, "HEAD", ["-q", "test_files.py"])))
    (root / "files.py").write_text(
        source.replace("if not p.startswith('.')", "if p.endswith('.py')").replace(
            "return [p for p in allowed if p.endswith('.py')]", "return allowed"
        )
    )
    result = verify(
        root, "HEAD", ["-q"], check_regressions=True, observations=recording, isolate=2
    )
    trial = next(t for t in result["isolation"]["trials"] if t["base_start"] == 2)
    assert trial["status"] == "different_failure" and not trial["tests"]
    assert trial["failed_only_in_trial"] == ["test_files.py::test_filter_suffix"]
    assert "passed both controls" in render_verification(result)


@pytest.mark.parametrize("extra", [False, True])
def test_group_restores_a_parameter_but_never_a_whole_file(git_repo, extra):
    source = (
        "def total(n, factor=2):\n"
        "    n = int(n)\n"
        "    amount = n * factor\n"
        "    assert amount >= 0\n"
        "    return amount + 3\n"
        "\nDEFAULT_CURRENCY = 'EUR'\n"
    )
    git_repo.commit({"shop.py": source})
    current = (
        source.replace(", factor=2", "")
        .replace("n * factor", "n")
        .replace("+ 3", "+ 1")
    )
    if extra:
        current += "\ndef unrelated(): return 42\n"
    (git_repo.root / "shop.py").write_text(current)
    (git_repo.root / "test_shop.py").write_text(
        "import shop\ndef test_total(): assert shop.total(3) == 4\n"
    )
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q", "test_shop.py"],
        compare_base=True,
        isolate_groups=1,
    )
    report = result["isolation"]
    assert result["comparison"]["status"] == "distinguished"
    if not extra:
        assert report["status"] == "no_candidates" and report["extra_runs"] == 0
        return
    assert report["status"] == "isolated"
    (trial,) = report["trials"]
    assert trial["supporting_lines"] == [1]
    assert trial["runs"][0]["outcomes"]["test_shop.py::test_total"] == ("assertion", 2)


def _change_exit(git_repo, replacement):
    guard = "    if item is None:\n        return None\n"
    original = (
        "def lookup(item):\n"
        "    label = 'before'\n"
        "    item = item\n" + guard + "    def display(value):\n"
        "        return value.number\n"
        "    return display(item)\n"
    )
    git_repo.commit(
        {
            "app.py": original,
            "test_app.py": (
                "from app import lookup\n"
                "def test_missing(): assert lookup(None) is None\n"
                "def test_found(): assert lookup(type('Order', (), {'number': 1})) == 1\n"
            ),
        }
    )
    (git_repo.root / "app.py").write_text(
        original.replace(guard, replacement).replace("'before'", "'after'")
    )


@pytest.mark.parametrize(
    "replacement,frame",
    [("    if False:\n        return None\n", 8), ("", 6)],
    ids=["changed", "deleted"],
)
def test_missing_exit_prioritizes_the_callers_edit(git_repo, replacement, frame):
    _change_exit(git_repo, replacement)
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True, isolate=1
    )
    comparison = result["comparison"]
    test = "test_app.py::test_missing"
    assert comparison["status"] == "inconclusive" and not comparison["new_errors"]
    assert comparison["error_locations"][test]["line"] == frame - 1
    report = result["isolation"]
    (trial,) = report["trials"]
    assert trial["base_start"] == 4, "Spent the only trial on the unrelated label"
    assert trial["early_exit_tests"] == trial["tests"] == [test]
    assert report["status"] == "isolated"
    assert report["extra_runs"] == 4 and all(r["exit_code"] == 0 for r in trial["runs"])
    (hint,) = comparison["early_exits"][test]
    assert hint["path"] == "app.py" and hint["kind"] == "return"
    assert hint["base_condition"] == 4 and hint["base_exit"] == 5
    assert hint["base_frame"] == 8 and hint["current_frame"] == frame
    assert hint["hunk"]["base_start"] == 4
    assert "base return at app.py:5" in render_verification(result)
    assert "value.number" not in json.dumps(result)


@pytest.mark.parametrize(
    "calls",
    [
        "for item in [1, None]: lookup(item)",  # Same call site twice.
        "lookup(-1)\n    lookup(None)",  # The edit still reaches the old exit.
    ],
)
def test_invocations_of_one_test_cannot_be_joined_into_a_path(git_repo, calls):
    src = (
        "def lookup(item):\n"
        "    if item is None or item == -1:\n"
        "        return None\n"
        "    return item + 1\n"
    )
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": "from app import lookup\ndef test_missing():\n    "
            + calls
            + "\n",
        }
    )
    (git_repo.root / "app.py").write_text(src.replace("item is None or ", ""))
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True
    )
    c = result["comparison"]
    assert c["status"] == "inconclusive" and c["call_errors"]
    assert not c.get("early_exits")


def test_fixture_and_another_test_cannot_supply_a_base_exit(git_repo):
    src = (
        "def lookup(item):\n"
        "    if item is None:\n"
        "        return None\n"
        "    return item + 1\n"
    )
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": (
                "import pytest\nfrom app import lookup\nfrom settings import broken\n"
                "@pytest.fixture(autouse=True)\ndef setup():\n"
                "    if not broken: lookup(None)\n"
                "def test_ok():\n    if not broken: lookup(None)\n"
                "def test_missing():\n    if broken: lookup(None)\n"
            ),
            "settings.py": "broken = False\n",
        }
    )
    (git_repo.root / "app.py").write_text(src.replace("item is None", "False"))
    (git_repo.root / "settings.py").write_text("broken = True\n")
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True)
    assert r["comparison"]["call_errors"] == {"test_app.py::test_missing": "TypeError"}
    assert not r["comparison"].get("early_exits")


def test_diagnosis_keeps_other_edits_when_a_raise_was_removed(git_repo):
    guard = "    if item is None:\n        raise LookupError('private detail')\n"
    src = (
        "def lookup(item):\n    label = 0\n    item = item\n"
        + guard
        + "    return item + 1\n"
    )
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": (
                "import app, pytest\ndef test_missing():\n"
                "    with pytest.raises(LookupError): app.lookup(None)\n"
                "def test_ok(): assert app.lookup(1)==2\n"
            ),
        }
    )
    edited = "def label(): return 'new'\n\n" + src.replace(guard, "").replace(
        "label = 0", "label = 1"
    )
    (git_repo.root / "app.py").write_text(edited)
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], diagnose=1)
    assert r["diagnosis"]["selected"] == 1
    (trial,) = r["diagnosis"]["trials"]
    assert trial["kind"] == "hunk" and trial["restored"] == [
        "test_app.py::test_missing"
    ]
    (hint,) = r["comparison"]["early_exits"]["test_app.py::test_missing"]
    assert (
        hint["kind"] == "raise"
        and hint["base_exit"] == 5
        and hint["current_frame"] == 6
    )
    assert trial["files"] == {"app.py": [hint["hunk"]]}
    assert r["comparison"]["status"] == "inconclusive" and r["pytest_exit_code"] == 1
    assert "private detail" not in json.dumps(r)
    assert (git_repo.root / "app.py").read_text() == edited


def test_comment_on_unchanged_condition_cannot_explain_a_new_path(git_repo):
    src = (
        "def lookup():\n"
        "    item = None\n"
        "    label = 'item'\n"
        "    if item is None:\n"
        "        return None\n"
        "    return item.number\n"
    )
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": "from app import lookup\ndef test_missing(): lookup()\n",
        }
    )
    (git_repo.root / "app.py").write_text(
        src.replace("item = None", "item = 1").replace(
            "is None:", "is None:  # missing"
        )
    )
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True)
    assert r["comparison"]["call_errors"] == {
        "test_app.py::test_missing": "AttributeError"
    }
    assert not r["comparison"].get("early_exits")


def test_exit_is_bound_to_the_failing_test_site(git_repo):
    src = (
        "def lookup(item):\n"
        "    if item is None:\n"
        "        return None\n"
        "    return item + 1\n"
    )
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": (
                "from app import lookup\ndef helper(value): return lookup(value)\n"
                "def test_missing():\n    helper(None)\n    helper(1)\n"
            ),
        }
    )
    (git_repo.root / "app.py").write_text(src.replace("item is None", "False"))
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True)
    assert r["comparison"]["status"] == "inconclusive"
    (hint,) = (
        r["comparison"].get("early_exits", {}).get("test_app.py::test_missing", [])
    )
    assert hint["test_lines"] == [4, 2] and hint["base_exit"] == 3
    assert "test line 4" in render_verification(r)


_LOOKUP = (
    "def lookup(value):\n"
    "    if value is None:\n"
    "        return None\n"
    "    return value.number\n"
)


def test_exit_from_a_different_test_line_cannot_support_the_error(git_repo):
    git_repo.commit(
        {
            "app.py": _LOOKUP,
            "test_app.py": (
                "from app import lookup\nfrom settings import broken\n"
                "def test_order():\n"
                "    if broken: lookup(None)\n"
                "    lookup(None)\n"
            ),
            "settings.py": "broken = False\n",
        }
    )
    (git_repo.root / "app.py").write_text(_LOOKUP.replace("value is None", "False"))
    (git_repo.root / "settings.py").write_text("broken = True\n")
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True)
    assert r["comparison"]["call_errors"] == {
        "test_app.py::test_order": "AttributeError"
    }
    assert not r["comparison"].get("early_exits")


def test_base_observer_leaves_an_existing_profiler_alone(git_repo):
    src = _LOOKUP
    git_repo.commit(
        {
            "app.py": src,
            "test_app.py": (
                "import pytest, sys\nfrom app import lookup\n"
                "def profile(frame, event, arg): pass\n"
                "@pytest.fixture(autouse=True)\ndef setup():\n"
                "    sys.setprofile(profile)\n"
                "    yield\n"
                "    assert sys.getprofile() is profile\n"
                "    sys.setprofile(None)\n"
                "def test_missing():\n"
                "    assert sys.getprofile() is profile\n"
                "    lookup(None)\n"
            ),
        }
    )
    (git_repo.root / "app.py").write_text(src.replace("value is None", "False"))
    r = verify(git_repo.root, "HEAD", ["-q", "test_app.py"], check_regressions=True)
    assert r["comparison"]["call_errors"] == {
        "test_app.py::test_missing": "AttributeError"
    }
    assert (
        r["comparison"]["base_pytest_exit_code"] == 0
        and not r["comparison"]["fixture_errors"]
    )
    assert not r["comparison"].get("early_exits")
