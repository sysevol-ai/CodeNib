# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Recheck selected changes with today's tests, without trusting saved commands."""

import json

import pytest

from codenib.cli import run
from codenib.guard.check_diagnosis import check_diagnosis, render_diagnosis_check
from codenib.guard.compare import python_digest
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import verify


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def _shop(repo, *, mixed=False, extra="", rewrite=None):
    repo.commit(
        {
            "cost.py": (
                "def rate(): return 1\n\n"
                "def total(): return rate()+1\n\n"
                "def name(): return 'old'\n"
            ),
            "unchanged.py": "def active(): return True\n",
            "keep.py": "def currency(): return 'USD'\n",
            "test_old.py": "from cost import total\ndef test_total(): assert total()==2\n",
        }
    )
    root = repo.root
    # A private checkout can strip group/other access compared to git archive.
    (root / "unchanged.py").chmod(0o600)
    (root / "cost.py").write_text(
        "def rate(): return 2\n\n"
        + (
            "def total(): return rate()+2\n\n"
            if mixed
            else "def total(): return rate()+1\n\n"
        )
        + "def name(): return 'new'\n"
    )
    repo.git("add", "cost.py")
    (root / "keep.py").write_text("def currency(): return 'EUR'\n")
    (root / "test_feature.py").write_text(
        "from cost import name\nfrom keep import currency\n"
        "def test_new(): assert name()=='new'\n"
        "def test_currency(): assert currency()=='EUR'\n"
    )
    if extra:
        (root / "test_extra.py").write_text(extra)
    if rewrite:
        (root / "test_old.py").write_text(rewrite)
    report = verify(root, "HEAD", ["-q", "test_old.py"], diagnose=1)
    assert report["diagnosis"]["status"] == "matched"
    # A report should never be able to inject pytest flags.
    report["pytest_args"] = ["--no-such-option"]
    path = root.parent / "diagnosis.json"
    path.write_text(json.dumps(report))
    return path


@pytest.mark.parametrize("mixed", [False, True])
def test_cli_catches_feature_loss_despite_passing_original_test(git_repo, capfd, mixed):
    report = _shop(git_repo, mixed=mixed)
    before = git_repo.git("diff", "HEAD"), git_repo.git("write-tree")
    capfd.readouterr()
    code = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(git_repo.root),
            "--report",
            str(report),
            "--changed-tests",
            "--json",
            "--",
            "-q",
            "test_old.py",
        ]
    )
    output = capfd.readouterr()
    assert output.out, output.err
    r = json.loads(output.out)
    assert code == (0 if mixed else 1)
    assert r["status"] == ("passed" if mixed else "regression")
    assert r["recovered"] == ["test_old.py::test_total"]
    assert r["lost"] == ([] if mixed else ["test_feature.py::test_new"])
    assert r["tests_run"] == 3 and r["edited"] == ["test_feature.py"]
    assert r["pytest_args"] == ["-q", "test_old.py", "test_feature.py"]
    a, b, c, d = r["runs"]
    assert a == b and c == d
    assert a["python_sha256"] != c["python_sha256"]
    assert r["candidate_sha256"] == c["python_sha256"]
    assert before == (git_repo.git("diff", "HEAD"), git_repo.git("write-tree"))


def test_digest_uses_pinned_tests_including_deleted_files_and_conftest(tmp_path):
    pinned, current = tmp_path / "previous", tmp_path / "current"
    for folder in (pinned, current):
        folder.mkdir()
        (folder / "prod.py").write_text("n=4\n")
    (pinned / "test_removed.py").write_text("def test_old(): pass\n")
    (pinned / "conftest.py").write_text("flag=True\n")
    (current / "test_new.py").write_text("def test_new(): pass\n")
    (current / "conftest.py").write_text("flag=False\n")
    assert python_digest(current) != python_digest(pinned)
    assert python_digest(current, tests_from=pinned) == python_digest(pinned)
    (current / "prod.py").write_text("n=5\n")
    assert python_digest(current, tests_from=pinned) != python_digest(pinned)


def test_bad_evidence_and_stale_test_never_launch_pytest(git_repo, monkeypatch):
    path = _shop(git_repo, mixed=True)
    original = path.read_bytes()

    def blocked(*args, **kwargs):
        pytest.fail("an invalid or stale candidate reached pytest")

    monkeypatch.setattr("codenib.guard.check_diagnosis._run_probe", blocked)
    for case in (
        "base",
        "empty",
        "forged",
        "index",
        "control",
        "duplicate",
        "traversal",
        "other",
        "digest",
        "hunk",
        "stale",
    ):
        r = json.loads(original)
        q = r["diagnosis"]
        trial = q["trials"][0]
        if case == "base":
            r["base_commit"] = "HEAD"
        elif case == "empty":
            trial["files"]["cost.py"] = []
        elif case == "forged":
            q["controls"][0]["python_sha256"] = "f" * 64
            r["comparison"]["current_python_sha256"] = "f" * 64
        elif case == "index":
            q["selected"] = False
        elif case == "control":
            q["controls"][0]["python_sha256"] = "x"
        elif case == "duplicate":
            trial["runs"].pop()
        elif case == "traversal":
            trial["files"]["../outside.py"] = None
        elif case == "other":
            trial["files"]["test_old.py"] = None
        elif case == "digest":
            for receipt in trial["runs"]:
                receipt["python_sha256"] = "0" * 64
        elif case == "hunk":
            trial["files"]["cost.py"][0]["base_start"] += 1
        else:
            (git_repo.root / "test_feature.py").write_text("def test_false(): pass\n")
        path.write_text(json.dumps(r))
        with pytest.raises(SnapshotError):
            check_diagnosis(
                git_repo.root, path, ["-q", "test_old.py"], changed_tests=True
            )
    assert not (path.parent / "outside.py").exists()


def test_requires_focus_and_wider_coverage(git_repo):
    p = _shop(git_repo)
    with pytest.raises(SnapshotError, match="Select the original focus"):
        check_diagnosis(git_repo.root, p, [])
    for args, edit, status in [
        (["-q", "test_old.py"], False, "no_additional_tests"),
        (["-q", "-k", "test_total", "test_old.py"], True, "incomplete"),
        (["-q", "-k", "test_new", "test_old.py"], True, "incomplete"),
    ]:
        r = check_diagnosis(git_repo.root, p, args, changed_tests=edit)
        assert r["status"] == status and len(r["runs"]) == 2
    assert r["missing_focus"] == ["test_old.py::test_total"]


def test_changed_expectation_not_credited(git_repo):
    p = _shop(
        git_repo,
        rewrite="from cost import total\ndef test_total(): assert total()==3\n",
    )
    r = check_diagnosis(git_repo.root, p, ["-q"], changed_tests=True)
    assert r["status"] == "changed_focus" and len(r["runs"]) == 2


def test_moved_failure_line_explains_inconclusive_check(git_repo):
    p = _shop(
        git_repo,
        rewrite="from cost import total\n\ndef test_total(): assert total()==2\n",
    )
    r = check_diagnosis(git_repo.root, p, ["-q"], changed_tests=True)
    assert r["status"] == "changed_focus" and len(r["runs"]) == 2
    assert r["failure_lines"] == {
        "test_old.py::test_total": {"diagnosis": 2, "current": 3}
    }
    assert "failed at line 3 (diagnosis line 2)" in render_diagnosis_check(r)


def test_failure_in_collection_is_not_a_regression(git_repo):
    p = _shop(
        git_repo,
        extra=(
            "from cost import name\n"
            "if name()=='old': raise ImportError('feature removed')\n"
            "def test_added(): pass\n"
        ),
    )
    r = check_diagnosis(git_repo.root, p, ["-q", "test_old.py"], changed_tests=True)
    assert r["status"] == "incomparable" and "lost" not in r
    assert r["runs"][-1]["collection_errors"] == ["test_extra.py"]
    assert "test_extra.py" in render_diagnosis_check(r)


def test_candidate_needs_two_identical_executions(git_repo, tmp_path):
    marker = tmp_path / "candidate-called"
    p = _shop(
        git_repo,
        extra=(
            "from cost import name\nfrom pathlib import Path\n"
            "def test_flap():\n"
            f"    flag=Path({str(marker)!r})\n"
            "    if name()=='old':\n"
            "        assert not flag.exists()\n"
            "        flag.touch()\n"
        ),
    )
    r = check_diagnosis(git_repo.root, p, ["-q", "test_old.py"], changed_tests=True)
    assert r["status"] == "unstable" and "lost" not in r
    assert r["runs"][2] != r["runs"][3]


def test_current_selection_exposing_existing_failure_is_not_feature_loss(git_repo):
    p = _shop(git_repo, mixed=True, extra="def test_preexisting(): assert False\n")
    r = check_diagnosis(git_repo.root, p, ["-q", "test_old.py"], changed_tests=True)
    assert r["status"] == "failed" and r["lost"] == []
    assert r["remaining"] == ["test_extra.py::test_preexisting"]
    assert "remaining" in render_diagnosis_check(r)


def test_current_test_cannot_bypass_file_after_restore(git_repo):
    # Same assertion on current code, but an early return on the restored code.
    # The branch depends on an import-time value that isn't a test call.
    p = _shop(
        git_repo,
        mixed=True,
        rewrite=(
            "from cost import total, rate; early = rate() == 1\n"
            "def test_total(): assert early or total()==2\n"
        ),
    )
    r = check_diagnosis(git_repo.root, p, ["-q"], changed_tests=True)
    assert r["status"] == "missing_execution"
    assert r["missing_execution"] == ["test_old.py::test_total"]
    assert r["runs"][-1]["exit_code"] == 0


def test_reconstruct_deleted_provider_without_reverting_new_files(git_repo):
    git_repo.commit(
        {
            "shop.py": "def total():\n    from tax import rate\n    return rate()+2\n",
            "tax.py": "def rate(): return 3\n",
            "test_shop.py": "from shop import total\ndef test_total(): assert total()==5\n",
        }
    )
    root = git_repo.root
    (root / "shop.py").write_text("def total(): return 7\n")
    (root / "tax.py").unlink()
    git_repo.git("add", "tax.py", "shop.py")
    (root / "currency.py").write_text("def name(): return 'EUR'\n")
    (root / "test_currency.py").write_text(
        "from currency import name\ndef test_currency(): assert name()=='EUR'\n"
    )
    r = verify(root, "HEAD", ["-q", "test_shop.py"], diagnose=1)
    assert r["diagnosis"]["status"] == "matched"
    report = root.parent / "diagnosis.json"
    report.write_text(json.dumps(r))
    dest = root.parent / "restore.patch"
    result = check_diagnosis(
        root, report, ["-q", "test_shop.py"], changed_tests=True, write_patch=dest
    )
    assert result["status"] == "passed"
    assert result["files"] == {"shop.py": None, "tax.py": None}
    assert result["added_tests"] == ["test_currency.py::test_currency"]
    assert not (root / "tax.py").exists()
    git_repo.git("apply", str(dest))
    assert python_digest(root) == result["candidate_sha256"]
    assert (root / "tax.py").is_file()
    assert (root / "currency.py").is_file()


def test_reject_checkout_mutation_during_current_runs(git_repo):
    path = git_repo.root / "keep.py"
    p = _shop(
        git_repo,
        extra=(
            "from pathlib import Path\n"
            "def test_external_edit():\n"
            f"    Path({str(path)!r}).write_text('currency = None\\n')\n"
        ),
    )
    with pytest.raises(SnapshotError, match="inputs changed"):
        check_diagnosis(git_repo.root, p, ["-q", "test_old.py"], changed_tests=True)


def test_inconsistent_current_control_stops_before_candidate(git_repo, tmp_path):
    marker = tmp_path / "control-called"
    p = _shop(
        git_repo,
        extra=(
            "from pathlib import Path\n"
            "def test_flap():\n"
            f"    flag=Path({str(marker)!r})\n"
            "    assert not flag.exists()\n"
            "    flag.touch()\n"
        ),
    )
    r = check_diagnosis(git_repo.root, p, ["-q", "test_old.py"], changed_tests=True)
    assert r["status"] == "unstable"
    assert [x["stage"] for x in r["runs"]] == ["current", "current"]
    assert "lost" not in r


def test_cli_rejects_unpinned_report_before_running_tests(git_repo, capfd):
    path = git_repo.root.parent / "untrusted.json"
    path.write_text(json.dumps({"base_commit": "HEAD"}))
    status = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(git_repo.root),
            "--report",
            str(path),
            "--json",
            "--",
            "-q",
            "test_old.py",
        ]
    )
    capture = capfd.readouterr()
    assert status == 2 and not capture.out
    assert "pinned base commit" in capture.err


def test_refine_rechecks_a_strict_subset_with_all_tests(git_repo, capfd):
    p = _shop(git_repo)
    before = git_repo.git("diff", "HEAD"), git_repo.git("write-tree"), p.read_bytes()
    capfd.readouterr()
    code = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(git_repo.root),
            "--report",
            str(p),
            "--changed-tests",
            "--refine",
            "1",
            "--json",
            "--",
            "-q",
            "test_old.py",
        ]
    )
    out = capfd.readouterr()
    assert code == 1, out.err
    r = json.loads(out.out)
    assert r["status"] == "regression" and len(r["runs"]) == 4
    assert r["files"] == {"cost.py": None}
    assert r["lost"] == ["test_feature.py::test_new"]
    search = r["refinement"]
    assert search["status"] == "passed"
    assert search["selected"] == 1 and search["extra_runs"] == 2
    (row,) = search["trials"]
    assert row["files"] == {
        "cost.py": [dict(base_start=1, base_count=1, current_start=1, current_count=1)]
    }
    assert row["lost"] == row["remaining"] == row["missing_execution"] == []
    assert row["recovered"] == ["test_old.py::test_total"]
    a, b = row["runs"]
    assert a == b and a["exit_code"] == 0
    assert a["outcomes"].keys() == r["runs"][0]["outcomes"].keys()
    assert row["python_sha256"] == a["python_sha256"]
    assert row["python_sha256"] not in (r["candidate_sha256"], r["current_sha256"])
    assert "cost.py" in render_diagnosis_check(r)
    assert before == (
        git_repo.git("diff", "HEAD"),
        git_repo.git("write-tree"),
        p.read_bytes(),
    )


def test_no_search_after_success_and_limit_must_be_positive(git_repo):
    p = _shop(git_repo, mixed=True)
    for bad in (0, -1, True, "1"):
        with pytest.raises(SnapshotError, match="positive"):
            check_diagnosis(git_repo.root, p, ["-q"], refine=bad)
    r = check_diagnosis(
        git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=2
    )
    assert r["status"] == "passed" and len(r["runs"]) == 4
    search = r["refinement"]
    assert search["status"] == "not_run" and search["selected"] is None
    assert search["extra_runs"] == 0 and not search["trials"]


def test_refine_cannot_drop_a_different_failure_or_exceed_budget(git_repo):
    p = _shop(git_repo, extra="def test_preexisting(): assert False\n")
    r = check_diagnosis(
        git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=1
    )
    search = r["refinement"]
    assert r["status"] == "regression"
    assert search["budget_reached"] and search["extra_runs"] == 2
    assert search["selected"] is None and search["status"] == "no_match"
    (row,) = search["trials"]
    assert row["status"] == "failed" and row["remaining"] == [
        "test_extra.py::test_preexisting"
    ]
    assert not row["lost"]
    assert "Trial limit reached" in render_diagnosis_check(r)


def test_refinement_cannot_bypass_a_previously_executing_feature_test(git_repo):
    p = _shop(
        git_repo,
        extra=(
            "from cost import rate, name\n"
            "skip = rate()==1 and name()=='new'\n"
            "def test_feature(): assert skip or name()=='new'\n"
        ),
    )
    r = check_diagnosis(
        git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=1
    )
    search = r["refinement"]
    assert search["selected"] is None
    (row,) = search["trials"]
    assert all(x["exit_code"] == 0 for x in row["runs"])
    assert row["status"] == "missing_execution"
    assert row["missing_execution"] == ["test_extra.py::test_feature"]


def test_stop_on_unstable_subset(git_repo, tmp_path):
    marker = tmp_path / "seen-subset"
    p = _shop(
        git_repo,
        extra=(
            "from pathlib import Path\n"
            "from cost import rate, name\n"
            "def test_instability():\n"
            "    if rate()==1 and name()=='new':\n"
            f"        marker=Path({str(marker)!r})\n"
            "        assert not marker.exists()\n"
            "        marker.touch()\n"
        ),
    )
    r = check_diagnosis(
        git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=3
    )
    search = r["refinement"]
    assert search["selected"] is None and search["status"] == "unstable"
    (row,) = search["trials"]
    assert [x["exit_code"] for x in row["runs"]] == [0, 1]


def test_collection_error_on_subset_keeps_the_original_verdict(git_repo):
    p = _shop(
        git_repo,
        extra=(
            "from cost import rate, name\n"
            "if rate()==1 and name()=='new': raise ImportError('invalid subset')\n"
            "def test_ok(): pass\n"
        ),
    )
    r = check_diagnosis(
        git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=1
    )
    assert r["status"] == "regression" and len(r["runs"]) == 4
    search = r["refinement"]
    assert search["selected"] is None and search["extra_runs"] == 1
    (row,) = search["trials"]
    assert row["status"] == "incomparable" and "lost" not in row
    assert row["runs"][0]["collection_errors"] == ["test_extra.py"]


def test_inseparable_edit_does_not_make_a_candidate(git_repo):
    git_repo.commit(
        {
            "pair.py": "def fields(): return 1, 'old'\n",
            "other.py": "def other(): return False\n",
            "test_before.py": (
                "from pair import fields\n" "def test_rate(): assert fields()[0]==1\n"
            ),
        }
    )
    root = git_repo.root
    (root / "pair.py").write_text("def fields(): return 2, 'new'\n")
    (root / "other.py").write_text("def other(): return True\n")
    (root / "test_after.py").write_text(
        "from pair import fields\ndef test_name(): assert fields()[1]=='new'\n"
    )
    report = verify(root, "HEAD", ["-q", "test_before.py"], diagnose=1)
    assert report["diagnosis"]["selected"] == 1
    p = root.parent / "report.json"
    p.write_text(json.dumps(report))
    dest = root.parent / "no-match.patch"
    r = check_diagnosis(
        root,
        p,
        ["-q", "test_before.py"],
        changed_tests=True,
        refine=2,
        write_patch=dest,
    )
    assert r["patch"] == {"status": "no_passing_candidate"}
    assert not dest.exists()
    assert "No patch written" in render_diagnosis_check(r)
    assert r["status"] == "regression"
    s = r["refinement"]
    assert s["status"] == "no_match" and s["trials"] == [] and s["extra_runs"] == 0
    assert not s["budget_reached"] and s["selected"] is None


def test_preserve_feature_parameter_even_when_only_the_body_executes(git_repo):
    git_repo.commit(
        {
            "price.py": (
                "def rate(): return 1\n\n"
                "def amount(\n    fee=0,\n):\n"
                "    total = 3 + fee\n    return total\n"
            ),
            "keep.py": "currency='USD'\n",
            "test_rate.py": "from price import rate\ndef test_rate(): assert rate()==1\n",
        }
    )
    root = git_repo.root
    (root / "keep.py").write_text("currency='EUR'\n")
    (root / "price.py").write_text(
        "def rate(): return 2\n\n"
        "def amount(\n    fee=0,\n    discount=0,\n):\n"
        "    total = 3 + fee\n    return total - discount\n"
    )
    (root / "test_discount.py").write_text(
        "from price import amount\n"
        "def test_discount(): assert amount(discount=1)==2\n"
    )
    report = verify(root, "HEAD", ["-q", "test_rate.py"], diagnose=1)
    p = root.parent / "report.json"
    p.write_text(json.dumps(report))
    r = check_diagnosis(root, p, ["-q", "test_rate.py"], changed_tests=True, refine=1)
    assert r["status"] == "regression" and r["files"] == {"price.py": None}
    assert r["lost"] == ["test_discount.py::test_discount"]
    s = r["refinement"]
    assert s["status"] == "passed" and s["selected"] == 1
    (row,) = s["trials"]
    assert row["reason"] == "protect_dependencies"
    (only,) = row["files"]["price.py"]
    assert only["current_start"] == only["base_start"] == 1


def test_changed_base_cannot_supply_an_unverified_refinement(git_repo):
    # Model a test that writes outside its private working directory. Even
    # when both copies pass their own input checks, the seed may have moved.
    p = _shop(
        git_repo,
        extra=(
            "from pathlib import Path\n"
            "def test_clobber():\n"
            "    seed = Path.cwd().parent / 'base' / 'cost.py'\n"
            "    if seed.is_file():\n"
            "        seed.write_text('def rate(): return 4\\n')\n"
        ),
    )
    before = git_repo.git("diff", "HEAD")
    with pytest.raises(SnapshotError, match="Base inputs changed"):
        check_diagnosis(
            git_repo.root, p, ["-q", "test_old.py"], changed_tests=True, refine=1
        )
    assert git_repo.git("diff", "HEAD") == before


def test_add_feature_test_after_diagnosis(git_repo, capfd):
    report = _shop(git_repo)
    root = git_repo.root
    (root / "test_later.py").write_text(
        "from cost import name\ndef test_name(): assert name() == 'new'\n"
    )
    node = "test_later.py::test_name"
    with pytest.raises(SnapshotError, match="differ"):
        check_diagnosis(root, report, ["-q", "test_old.py", node])
    capfd.readouterr()
    code = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(root),
            "--report",
            str(report),
            "--add-test",
            node,
            "--json",
            "--",
            "-q",
            "test_old.py",
        ]
    )
    out = capfd.readouterr()
    assert code == 1, out.err
    result = json.loads(out.out)
    assert result["status"] == "regression"
    assert result["add_tests"] == result["lost"] == [node]
    assert result["edited"] == ["test_later.py"]
    assert result["recovered"] == ["test_old.py::test_total"]
    assert node in render_diagnosis_check(result)


def test_post_diagnosis_test_in_existing_module_must_run(git_repo):
    root = git_repo.root
    git_repo.commit({"test_catalog.py": "from cost import name\n"})
    path = _shop(git_repo, mixed=True)
    original = json.loads(path.read_bytes())
    (root / "test_catalog.py").write_text(
        "from cost import name\ndef test_current(): assert name() == 'new'\n"
        "def test_optional(): assert name()\n"
    )
    extra = ("test_catalog.py::test_current", "test_catalog.py::test_optional")
    args = ["-q", "test_old.py"]
    partial = check_diagnosis(
        root, path, args + ["-k", "not optional"], add_tests=extra
    )
    assert partial["status"] == "incomplete"
    assert partial["not_run"] == [extra[1]]
    result = check_diagnosis(root, path, args, add_tests=extra)
    assert result["status"] == "passed"
    assert result["diagnosis_snapshot_sha256"] == original["snapshot_sha256"]
    assert result["snapshot_sha256"] != original["snapshot_sha256"]
    assert result["added_tests"] == list(extra)
    assert len(result["runs"]) == 4


def test_later_tests_cannot_hide_stale_evidence(git_repo, monkeypatch):
    root = git_repo.root
    path = _shop(git_repo)

    def blocked(*args, **kwargs):
        pytest.fail("A stale report reached pytest")

    monkeypatch.setattr("codenib.guard.check_diagnosis._run_probe", blocked)
    node = "test_extra.py::test_added"
    (root / "test_extra.py").write_text("def test_added(): pass\n")

    def refused(*nodes, changed=False):
        with pytest.raises(SnapshotError):
            check_diagnosis(
                root, path, ["test_old.py"], add_tests=nodes, changed_tests=changed
            )

    refused(node, changed=True)
    refused(node, node)
    refused("test_extra.py")
    refused("../test_extra.py::test_added")
    refused("--help.py::test_added")
    refused("cost.py::test_added")
    refused("test_feature.py::test_currency", node)
    (root / "test_old.py").write_text("def test_total(): pass\n")
    refused("test_old.py::test_total", node)
    git_repo.git("restore", "test_old.py")
    (root / "cost.py").write_text("def total(): return 99\n")
    refused(node)
    git_repo.git("restore", "cost.py")
    (root / "test_feature.py").write_text("def test_currency(): pass\n")
    refused(node)


@pytest.mark.parametrize("mixed", [False, True])
def test_add_neighbor_before_original_failure(git_repo, capfd, mixed):
    path = _shop(git_repo, mixed=mixed)
    root = git_repo.root
    source = root / "test_old.py"
    original = source.read_text()
    node = "test_old.py::test_name"
    focus = "test_old.py::test_total"
    source.write_text(
        original.replace(
            "def test_total",
            "def test_name():\n    from cost import name\n"
            "    assert name() == 'new'\n\ndef test_total",
        )
    )
    before = source.read_bytes(), path.read_bytes()
    capfd.readouterr()
    code = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(root),
            "--report",
            str(path),
            "--add-test",
            node,
            "--json",
            "--",
            "-q",
            "test_old.py" if mixed else focus,
        ]
    )
    out = capfd.readouterr()
    assert code == (0 if mixed else 1), out.err
    result = json.loads(out.out)
    assert result["status"] == ("passed" if mixed else "regression")
    assert result["lost"] == ([] if mixed else [node])
    assert result["recovered"] == [focus]
    assert result["aligned_failures"] == {focus: {"diagnosis": 2, "current": 6}}
    assert len(result["runs"]) == 4
    assert all(r["added_hits"][node] == [3, 4] for r in result["runs"])
    assert "line 2" in render_diagnosis_check(result)
    assert (source.read_bytes(), path.read_bytes()) == before


@pytest.fixture
def neighboring_cases(git_repo):
    git_repo.commit(
        {
            "cost.py": (
                "def rate(): return 1\n\n"
                "def total(): return rate()+1\n\n"
                "def name(): return 'old'\n"
            ),
            "test_shop.py": (
                "import pytest\n"
                "from cost import name, total\n"
                "@pytest.mark.parametrize('case', ['check', 'early'])\n"
                "def test_feature(case):\n"
                "    if case == 'early' or total() == 2:\n"
                "        return\n"
                "    assert name()\n\n"
                "def test_total():\n"
                "    if total() != 2:\n"
                "        raise RuntimeError()\n"
            ),
        }
    )
    root = git_repo.root
    source = root / "cost.py"
    source.write_text(
        source.read_text().replace("return 1", "return 2").replace("'old'", "'new'")
    )
    focus = "test_shop.py::test_total"
    r = verify(root, "HEAD", ["-q", focus], diagnose=1)
    assert r["diagnosis"]["status"] == "matched"
    path = root.parent / "diagnosis.json"
    path.write_text(json.dumps(r))
    tests = root / "test_shop.py"
    tests.write_text(
        tests.read_text().replace(
            "    assert name()\n", "    assert name()\n    assert name() == 'new'\n"
        )
    )
    return root, path, tests, focus


def test_case_must_execute_its_own_inserted_statement(neighboring_cases):
    root, path, _, focus = neighboring_cases
    test = "test_shop.py::test_feature"
    early = test + "[early]"
    normal = test + "[check]"
    partial = check_diagnosis(
        root, path, ["-q", focus, "-k", "not early"], add_tests=(early, normal)
    )
    assert partial["status"] == "incomplete"
    assert partial["not_run"] == [early]
    r = check_diagnosis(root, path, ["-q", focus], add_tests=(early, normal))
    assert r["status"] == "missing_additions"
    assert r["missing_additions"] == [early]
    assert len(r["runs"]) == 2
    assert r["runs"][0]["added_hits"] == {normal: [8], early: []}
    r = check_diagnosis(root, path, ["-q", focus], add_tests=(normal,))
    assert r["aligned_failures"] == {focus: {"diagnosis": 11, "current": 12}}
    assert r["status"] == "missing_additions"
    assert r["missing_additions"] == [normal]
    assert len(r["runs"]) == 4
    assert r["runs"][-1]["outcomes"][normal] == ("pass",)
    assert r["runs"][-1]["added_hits"] == {normal: []}


def test_shared_file_alignment_requires_unchanged_focus_and_context(
    neighboring_cases, monkeypatch
):
    root, path, source, focus = neighboring_cases
    node = "test_shop.py::test_feature[check]"

    def stopped(*args, **kwargs):
        pytest.fail("Unverified changes reached pytest")

    monkeypatch.setattr("codenib.guard.check_diagnosis._run_probe", stopped)
    current = source.read_text()
    for changed, target in [
        (current, focus),
        (current.replace("total() != 2", "total() != 3"), node),
        (current.replace("    if total()", "    assert name()\n    if total()"), node),
        ("import os\n" + current, node),
        (current + "\ndef test_feature(case): pass\n", node),
        (current.replace("    assert name()\n", "    assert name() or True\n"), node),
        (
            current.replace("def test_feature", "@pytest.mark.skip\ndef test_feature"),
            node,
        ),
        (current + "\ndef test_new(x=total()): pass\n", "test_shop.py::test_new"),
        (current + "\ndef test_new(", node),
    ]:
        source.write_text(changed)
        with pytest.raises(SnapshotError):
            check_diagnosis(root, path, ["-q", focus], add_tests=(target,))


@pytest.mark.parametrize("nested", [True, False])
def test_added_setup_cannot_hide_bypassed_assertion(git_repo, nested):
    path = _shop(git_repo)
    source = git_repo.root / "test_old.py"
    body = (
        "    if name() != 'old':\n        assert name() == 'new'\n"
        if nested
        else "    if name() == 'old':\n        return\n    assert name() == 'new'\n"
    )
    source.write_text(
        source.read_text()
        + "\ndef test_discount():\n    from cost import name\n"
        + body
    )
    test = "test_old.py::test_discount"
    r = check_diagnosis(
        git_repo.root, path, ["-q", "test_old.py::test_total"], add_tests=(test,)
    )
    assert r["status"] == "missing_additions"
    assert r["missing_additions"] == [test]
    assert r["runs"][0]["added_hits"][test] == [5, 6, 7 if nested else 8]
    assert r["runs"][-1]["added_hits"][test] == ([5, 6] if nested else [5, 6, 7])
    assert r["runs"][-1]["outcomes"][test] == ("pass",)


def test_shifted_execution_in_added_case_is_unstable(git_repo, tmp_path):
    path = _shop(git_repo, mixed=True)
    source = git_repo.root / "test_old.py"
    marker = tmp_path / "called"
    source.write_text(
        source.read_text() + "\ndef test_discount():\n"
        "    from pathlib import Path\n"
        f"    flag = Path({str(marker)!r})\n"
        "    if not flag.exists():\n"
        "        flag.touch()\n"
        "    assert flag.exists()\n"
    )
    test = "test_old.py::test_discount"
    r = check_diagnosis(
        git_repo.root, path, ["-q", "test_old.py::test_total"], add_tests=(test,)
    )
    assert r["status"] == "unstable"
    a, b = r["runs"]
    assert a["outcomes"] == b["outcomes"]
    assert a["added_hits"][test] != b["added_hits"][test]


def test_incomplete_added_case_preserves_fixture_error(git_repo):
    path = _shop(git_repo)
    source = git_repo.root / "test_old.py"
    source.write_text(
        source.read_text() + "\ndef test_discount(missing_fixture):\n"
        "    assert missing_fixture\n"
    )
    test = "test_old.py::test_discount"
    r = check_diagnosis(
        git_repo.root, path, ["-q", "test_old.py::test_total"], add_tests=(test,)
    )
    assert r["status"] == "incomparable"
    (row,) = r["runs"]
    assert test in row["fixture_errors"]
    assert row["added_hits"] == {test: []}


@pytest.mark.parametrize("refined", [False, True])
def test_write_patch_delivers_only_the_passing_copy(git_repo, capfd, refined):
    import hashlib

    report = _shop(git_repo, mixed=not refined)
    root = git_repo.root
    destination = root.parent / "review.patch"
    before = (
        git_repo.git("diff", "HEAD"),
        git_repo.git("write-tree"),
        report.read_bytes(),
    )
    capfd.readouterr()
    code = run(
        [
            "guard",
            "check-diagnosis",
            "--repo",
            str(root),
            "--report",
            str(report),
            "--changed-tests",
            "--refine",
            "2",
            "--write-patch",
            str(destination),
            "--json",
            "--",
            "-q",
            "test_old.py",
        ]
    )
    capture = capfd.readouterr()
    assert capture.out, capture.err
    result = json.loads(capture.out)
    assert code == int(refined)
    assert result["status"] == ("regression" if refined else "passed")
    assert before == (
        git_repo.git("diff", "HEAD"),
        git_repo.git("write-tree"),
        report.read_bytes(),
    )
    receipt = result["patch"]
    assert receipt["status"] == "written"
    assert receipt["stage"] == ("refined" if refined else "candidate")
    assert receipt["files"] == ["cost.py"]
    assert receipt["sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert str(destination) in render_diagnosis_check(result)
    if refined:
        runs = result["refinement"]["trials"][0]["runs"]
        assert receipt["python_sha256"] != result["candidate_sha256"]
        assert receipt["refinement"] == 1
    else:
        runs = result["runs"][2:]
    assert len(runs) == 2 and runs[0] == runs[1]
    assert receipt["python_sha256"] == runs[0]["python_sha256"]
    assert python_digest(root) == result["current_sha256"]
    git_repo.git("apply", "--check", str(destination))
    git_repo.git("apply", str(destination))
    assert python_digest(root) == receipt["python_sha256"]
    assert "'new'" in (root / "cost.py").read_text()
    assert git_repo.git("write-tree") == before[1]


def test_write_patch_rejects_stale_or_local_output_before_testing(
    git_repo, monkeypatch
):
    path = _shop(git_repo)
    root = git_repo.root
    before = path.read_bytes()

    def blocked(*args, **kwargs):
        pytest.fail("Unsafe output was not rejected before the test run")

    monkeypatch.setattr("codenib.guard.check_diagnosis._run_probe", blocked)
    for dest in [path, root / "fix.patch", root / ".git" / "fix.patch"]:
        with pytest.raises(SnapshotError, match="new file outside"):
            check_diagnosis(
                root, path, ["-q", "test_old.py"], changed_tests=True, write_patch=dest
            )
    assert before == path.read_bytes()


def test_write_patch_replays_output_and_refuses_wrong_bytes(git_repo, monkeypatch):
    from codenib.guard import patch

    report = _shop(git_repo, mixed=True)
    root = git_repo.root
    dest = root.parent / "wrong.patch"
    before = python_digest(root)
    original = patch._git

    def corrupt(directory, *args, **kwargs):
        raw = original(directory, *args, **kwargs)
        if args[0] == "diff":
            assert b"+def rate(): return 1" in raw
            return raw.replace(b"+def rate(): return 1", b"+def rate(): return 9")
        return raw

    monkeypatch.setattr(patch, "_git", corrupt)
    with pytest.raises(SnapshotError, match="differs from the tested"):
        check_diagnosis(
            root, report, ["-q", "test_old.py"], changed_tests=True, write_patch=dest
        )
    assert not dest.exists()
    assert python_digest(root) == before


def test_patch_publication_does_not_replace_a_concurrent_writer(tmp_path):
    from codenib.guard.patch import destination, publish

    output = destination(tmp_path / "repo", tmp_path / "candidate.patch")
    output.write_bytes(b"another writer")
    with pytest.raises(FileExistsError):
        publish(output, b"correction", ["cost.py"], "candidate", "digest", None)
    assert output.read_bytes() == b"another writer"
    assert list(tmp_path.iterdir()) == [output]


def test_patch_handles_unusual_names_deletion_and_crlf(tmp_path, monkeypatch):
    from codenib.guard.patch import build_patch

    current, winner = tmp_path / "before", tmp_path / "after"
    current.mkdir()
    winner.mkdir()
    name = "名 字.py"
    (current / name).write_bytes(b"x = 1\r\n")
    (winner / name).write_bytes(b"x = 2")
    (current / "extra.py").write_bytes(b"x = True\n")
    (winner / "restored.py").write_bytes(b"x = False\n")
    (current / "test_same.py").write_text("def test_same(): pass\n")
    (winner / "test_same.py").write_text("def test_same(): pass\n")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "absent"))
    monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=0")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "invalid-command")
    files = [name, "extra.py", "restored.py"]
    initial = python_digest(current)
    expected = python_digest(winner)
    data = build_patch(current, winner, files, expected)
    assert python_digest(current) == initial
    assert python_digest(winner) == expected
    assert b"test_same.py" not in data
    with pytest.raises(SnapshotError, match="regular Python implementation"):
        build_patch(current, winner, ["test_same.py"], expected)


def test_write_patch_rechecks_python_after_export(git_repo, monkeypatch):
    from codenib.guard import check_diagnosis as checker

    path = _shop(git_repo, mixed=True)
    root = git_repo.root
    target = root.parent / "fix.patch"
    initial = checker.build_patch

    def concurrent_edit(*args):
        data = initial(*args)
        (root / "cost.py").write_text("pending_edit = True\n")
        return data

    monkeypatch.setattr(checker, "build_patch", concurrent_edit)
    with pytest.raises(SnapshotError, match="moved during patch export"):
        check_diagnosis(
            root, path, ["-q", "test_old.py"], changed_tests=True, write_patch=target
        )
    assert not target.exists()
    assert (root / "cost.py").read_text() == "pending_edit = True\n"


def test_write_patch_requires_unchanged_base_after_refinement(git_repo):
    # A passing refined copy can still change a different seed outside its cwd.
    report = _shop(
        git_repo,
        extra=(
            "from pathlib import Path\n"
            "from cost import rate, name\n"
            "def test_original_behavior():\n"
            "    if rate() == 1 and name() == 'new':\n"
            "        seed = Path.cwd().parent / 'base' / 'cost.py'\n"
            "        seed.write_text('changed_after_selection = True\\n')\n"
        ),
    )
    target = git_repo.root.parent / "refinement.patch"
    with pytest.raises(SnapshotError, match="Base inputs changed before patch export"):
        check_diagnosis(
            git_repo.root,
            report,
            ["-q", "test_old.py"],
            changed_tests=True,
            refine=2,
            write_patch=target,
        )
    assert not target.exists()


def test_write_patch_refuses_replaced_output_parent(git_repo, monkeypatch):
    import os

    from codenib.guard import check_diagnosis as checker

    if os.name == "nt":
        pytest.skip("requires an unprivileged directory symlink")
    root = git_repo.root
    path = _shop(git_repo, mixed=True)
    target = root.parent / "review" / "fix.patch"
    target.parent.mkdir()
    other = root.parent / "different"
    other.mkdir()
    original = checker.build_patch

    def replace_parent(*args):
        data = original(*args)
        target.parent.rmdir()
        target.parent.symlink_to(other, target_is_directory=True)
        return data

    monkeypatch.setattr(checker, "build_patch", replace_parent)
    with pytest.raises(SnapshotError, match="Patch directory changed"):
        check_diagnosis(
            root, path, ["-q", "test_old.py"], changed_tests=True, write_patch=target
        )
    assert list(other.iterdir()) == []


def test_patch_handles_wrong_candidate_or_empty_diff(tmp_path):
    from codenib.guard.patch import build_patch

    before = tmp_path / "current"
    after = tmp_path / "winner"
    for location in (before, after):
        location.mkdir()
        (location / "module.py").write_text("answer = 1\n")
    files = ["module.py"]
    with pytest.raises(SnapshotError, match="candidate changed"):
        build_patch(before, after, files, "not-the-passing-digest")
    with pytest.raises(SnapshotError, match="Cannot verify the candidate patch"):
        build_patch(before, after, files, python_digest(after))
