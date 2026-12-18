# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Plan test selection from a measured baseline without executing the patch."""

import json

import pytest

from codenib.cli import run
from codenib.guard import verify as verification
from codenib.guard.observations import _call_cost
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import plan_current, record, render_plan, verify


@pytest.fixture
def example(git_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    root = git_repo.root
    git_repo.commit(
        {
            "shop.py": "def cost():\n    return 5\ndef name():\n    return 'shop'\n",
            "test_price.py": "import shop\ndef test_cost(): assert shop.cost()==5\n",
            "test_other.py": "import shop\ndef test_name(): assert shop.name()=='shop'\n",
            "test_edit.py": "import shop\ndef test_old(): assert shop.cost()>0\n",
        }
    )
    data = record(root, "HEAD", ["-q", "."])
    assert data["tests"] == [
        "test_edit.py::test_old",
        "test_other.py::test_name",
        "test_price.py::test_cost",
    ]
    timing = data["timing"]
    assert len(timing["call_ns"]) == 3 and all(n > 0 for n in timing["call_ns"])
    assert sum(timing["call_ns"]) <= timing["probe_ns"] <= timing["record_ns"]
    path = tmp_path / "base.json"
    path.write_text(json.dumps(data))
    (root / "shop.py").write_text(
        "def cost():\n    return 2+3\ndef name():\n    return 'shop'\n"
    )
    return path, data


def test_plan_matches_current_run_and_charges_changed_tests_separately(
    git_repo, example, capfd
):
    root = git_repo.root
    path, data = example
    # Inject deterministic costs only after validating the live recording.
    data["timing"] = {"call_ns": [100, 30, 2], "probe_ns": 150, "record_ns": 200}
    path.write_text(json.dumps(data))
    (root / "test_edit.py").write_text(
        "from pathlib import Path\nPath('imported').touch()\n"
        "import shop\ndef test_new(): assert shop.cost()==5\n"
    )
    assert (
        run(
            [
                "guard",
                "plan",
                "--repo",
                str(root),
                "--observations",
                str(path),
                "--json",
            ]
        )
        == 0
    )
    plan = json.loads(capfd.readouterr().out)
    assert not (root / "imported").exists()
    assert plan["targets"] == ["test_edit.py", "test_price.py::test_cost"]
    assert plan["advice"] == "selected"
    assert plan["cost"] == {
        "probe_ns": 150,
        "record_ns": 200,
        "selected_call_ns": 2,
        "touched_call_ns": 100,
        "omitted_call_ns": 30,
        "other_ns": 18,
    }
    assert "changed tests is unknown" in render_plan(plan)
    actual = verify(root, "HEAD", ["-q"], observations=path, current_tests=True)
    assert actual["status"] == "measured" and (root / "imported").exists()
    assert actual["pytest_args"] == ["-q", *plan["targets"]]
    assert actual["snapshot_sha256"] == plan["snapshot_sha256"]


def test_edited_and_deleted_tests_never_earn_a_saving(git_repo, example):
    path, data = example
    data["timing"] = {"call_ns": [100, 100, 2], "probe_ns": 203, "record_ns": 215}
    path.write_text(json.dumps(data))
    git_repo.git("mv", "test_edit.py", "test_rename.py")
    (git_repo.root / "test_other.py").unlink()
    plan = plan_current(git_repo.root, "HEAD", path)
    assert plan["cost"]["touched_call_ns"] == 200
    assert plan["cost"]["omitted_call_ns"] == 0
    assert plan["advice"] == "suite"
    assert "suite directly" in render_plan(plan)


def test_all_callers_finds_an_import_time_default_without_claiming_a_line_hit(
    git_repo, tmp_path, monkeypatch, capfd
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    base = (
        "TAX = 5\n"
        "def total(n, tax=TAX):\n    return n + tax\n"
        "def title():\n    return 'book'\n"
    )
    git_repo.commit(
        {
            "shop.py": base,
            "test_total.py": (
                "from shop import total\n"
                "def test_default(): assert total(1)==6\n"
                "def test_explicit(): assert total(1, 3)==4\n"
                "def test_unrelated(): pass\n"
            ),
            "test_title.py": (
                "from shop import title\n" "def test_title(): assert title()=='book'\n"
            ),
        }
    )
    root = git_repo.root
    path = tmp_path / "base.json"
    path.write_text(json.dumps(record(root, "HEAD", ["-q", "."])))
    (root / "shop.py").write_text(
        base.replace("TAX = 5", "TAX = 6").replace("'book'", "'BOOK'.lower()")
    )
    narrow = verify(root, "HEAD", ["-q"], observations=path, current_tests=True)
    assert narrow["status"] == "measured"
    assert narrow["current_tests"]["passed"] == ["test_title.py::test_title"]
    preview = plan_current(root, "HEAD", path)
    assert preview["observations"]["unmatched_source"] == []
    assert preview["observations"]["unmatched_hunks"] == [
        {"path": "shop.py", "base_start": 1, "base_count": 1}
    ]
    assert "shop.py:1" in render_plan(preview)
    assert "--all-callers" in render_plan(preview)
    capfd.readouterr()
    options = [
        "--repo",
        str(root),
        "--observations",
        str(path),
        "--all-callers",
        "--json",
    ]
    assert run(["guard", "plan", *options]) == 0
    plan = json.loads(capfd.readouterr().out)
    extra = ["test_total.py::test_default", "test_total.py::test_explicit"]
    selection = plan["observations"]
    assert selection["unmatched_hunks"] == preview["observations"]["unmatched_hunks"]
    assert selection["base_hits"] == narrow["observations"]["base_hits"]
    assert selection["additional_tests"] == extra
    assert selection["file_callers"] == {
        "shop.py": ["test_title.py::test_title", *extra]
    }
    assert plan["targets"] == ["test_title.py::test_title", *extra]
    assert run(["guard", "verify", "--current-tests", *options, "--", "-q"]) == 1
    result = json.loads(capfd.readouterr().out)
    assert result["pytest_args"] == ["-q", *plan["targets"]]
    assert result["observations"] == selection
    assert result["failed_tests"] == ["test_total.py::test_default"]
    assert result["current_tests"]["not_run"] == []


def test_equal_omitted_and_runner_costs_favor_the_suite(git_repo, example):
    path, data = example
    data["timing"] = {"call_ns": [3, 10, 7], "probe_ns": 30, "record_ns": 40}
    path.write_text(json.dumps(data))
    plan = plan_current(git_repo.root, "HEAD", path)
    assert plan["cost"]["omitted_call_ns"] == plan["cost"]["other_ns"] == 10
    assert plan["advice"] == "suite"


def test_file_scope_charges_each_id_once_and_reports_unmatched_sources(
    git_repo, example
):
    path, data = example
    root = git_repo.root
    (root / "test_edit.py").write_text("def test_new(): pass\n")
    (root / "new_module.py").write_text("enabled = True\n")
    data["timing"] = {"call_ns": [40, 30, 10], "probe_ns": 90, "record_ns": 120}
    path.write_text(json.dumps(data))
    plan = plan_current(root, "HEAD", path, all_callers=True)
    assert plan["advice"] == "suite"
    assert plan["cost"]["touched_call_ns"] == 40
    assert plan["cost"]["selected_call_ns"] == 40
    assert plan["cost"]["omitted_call_ns"] == 0
    assert plan["targets"] == [
        "test_edit.py",
        "test_price.py::test_cost",
        "test_other.py::test_name",
    ]
    assert plan["observations"]["unmatched_source"] == ["new_module.py"]
    assert plan["observations"]["matched_tests"] == 2
    assert "File selection added 1" in render_plan(plan)
    assert "new_module.py" in render_plan(plan)
    actual = verify(
        root,
        "HEAD",
        ["-q", "-k", "not test_name"],
        observations=path,
        current_tests=True,
        all_callers=True,
    )
    assert actual["status"] == "incomplete"
    assert actual["current_tests"]["not_run"] == ["test_other.py::test_name"]
    assert "new_module.py" in verification.render_verification(actual)


def test_file_scope_rejects_corrupt_callers_even_off_the_diff(git_repo, example):
    path, data = example
    data["files"]["shop.py"]["4"] = [-1]
    path.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match="Invalid test index"):
        plan_current(git_repo.root, "HEAD", path, all_callers=True)
    with pytest.raises(ValueError, match="--current-tests"):
        verify(
            git_repo.root,
            "HEAD",
            ["-q"],
            observations=path,
            all_callers=True,
            check_regressions=True,
        )


def test_all_callers_separates_collection_errors_from_test_failures(git_repo, example):
    path, _ = example
    (git_repo.root / "test_new.py").write_text(
        "from shop import missing_name\ndef test_new(): assert missing_name\n"
    )
    result = verify(
        git_repo.root,
        "HEAD",
        ["-q"],
        observations=path,
        current_tests=True,
        all_callers=True,
    )
    assert result["status"] == "pytest_failed"
    assert result["current_tests"]["collection_errors"] == ["test_new.py"]
    assert result["tests_run"] == 0 and result["failed_tests"] == []
    assert "Collection errors" in verification.render_verification(result)


def test_missing_timings_keep_old_recordings_usable(git_repo, example):
    path, data = example
    del data["timing"]
    path.write_text(json.dumps(data))
    plan = plan_current(git_repo.root, "HEAD", path)
    assert plan["advice"] == "unknown" and plan["cost"] is None
    assert "No timing" in render_plan(plan)
    assert len(plan["targets"]) == 2


def test_new_source_without_matches_does_not_recommend_an_empty_run(git_repo, example):
    path, _ = example
    git_repo.git("restore", "shop.py")
    (git_repo.root / "fresh.py").write_text("def unused(): pass\n")
    plan = plan_current(git_repo.root, "HEAD", path)
    assert plan["targets"] == [] and plan["advice"] == "suite"
    assert plan["observations"]["unmatched_source"] == ["fresh.py"]
    assert "fresh.py" in render_plan(plan)


def test_recording_and_checkout_identity_must_both_hold(git_repo, example, monkeypatch):
    path, data = example
    good = data["base_python_sha256"]
    data["base_python_sha256"] = "wrong"
    path.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match="base Python"):
        plan_current(git_repo.root, "HEAD", path)
    data["base_python_sha256"] = good
    path.write_text(json.dumps(data))

    def moved(repo, commit):
        (repo / "shop.py").write_text("def cost(): return 10\n")
        return good

    monkeypatch.setattr(verification, "committed_python_digest", moved)
    with pytest.raises(SnapshotError, match="changes moved"):
        plan_current(git_repo.root, "HEAD", path)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"call_ns": []},
        {"call_ns": [True]},
        {"call_ns": [-1]},
        {"call_ns": [101]},
        {"probe_ns": 0},
        {"probe_ns": True},
        {"record_ns": 99},
        {"record_ns": 2**64},
    ],
)
def test_invalid_timing_never_generates_advice(bad):
    timing = {"call_ns": [50], "probe_ns": 100, "record_ns": 110}
    if bad:
        timing.update(bad)
    else:
        timing = bad
    with pytest.raises(SnapshotError, match="timing"):
        _call_cost({"tests": ["t.py::test"], "timing": timing}, set(), set())


def test_record_aligns_costs_with_sorted_passing_ids(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit(
        {
            "shop.py": "def cost(): return 5\n",
            "test_cost.py": (
                "import shop, pytest\n"
                "def test_z(): assert shop.cost() == 5\n"
                "def test_skip(): shop.cost(); pytest.skip()\n"
                "@pytest.mark.xfail\n"
                "def test_expected(): assert shop.cost() == 0\n"
                "def test_a(): assert shop.cost() == 5\n"
            ),
            # Use fixed report durations to distinguish calls from fixture
            # phases and test execution order from the sorted recording.
            "conftest.py": (
                "import pytest\n"
                "@pytest.hookimpl(hookwrapper=True)\n"
                "def pytest_runtest_makereport(item, call):\n"
                "    result = yield\n"
                "    times = {'test_z': .001, 'test_a': .002}\n"
                "    duration = times.get(item.name, .003)\n"
                "    report = result.get_result()\n"
                "    report.duration = duration if call.when == 'call' else .004\n"
            ),
        }
    )
    data = record(git_repo.root, "HEAD", ["-q", "."])
    assert data["tests"] == ["test_cost.py::test_a", "test_cost.py::test_z"]
    assert data["timing"]["call_ns"] == [2_000_000, 1_000_000]


def test_plan_cli_labels_insertions_and_rejects_corrupt_times(git_repo, example, capfd):
    path, data = example
    root = git_repo.root
    (root / "shop.py").write_text(
        "def cost():\n    assert True\n    return 5\ndef name():\n    return 'shop'\n"
    )
    cmd = ["guard", "plan", "--repo", str(root), "--observations", str(path)]
    assert run(cmd) == 0
    assert "nearby base lines as hints" in capfd.readouterr().out
    data["timing"]["call_ns"].pop()
    path.write_text(json.dumps(data))
    assert run([*cmd, "--json"]) == 2
    out, err = capfd.readouterr()
    assert not out and "Invalid timing" in err
