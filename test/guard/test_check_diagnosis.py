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
    result = check_diagnosis(root, report, ["-q", "test_shop.py"], changed_tests=True)
    assert result["status"] == "passed"
    assert result["files"] == {"shop.py": None, "tax.py": None}
    assert result["added_tests"] == ["test_currency.py::test_currency"]
    assert not (root / "tax.py").exists()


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
