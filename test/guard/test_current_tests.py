# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Use the previous passing suite to exercise this checkout in one pytest run."""

import io
import json
import os
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from codenib.cli import run
from codenib.guard import compare
from codenib.guard import verify as verification
from codenib.guard.compare import committed_python_digest, prepare_base, python_digest
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import record, render_verification, verify


@pytest.fixture
def recorded(git_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit(
        {
            "cart.py": "def total(n):\n    return n + 1\n",
            "test_price.py": "from cart import total\ndef test_price(): assert total(1) == 2\n",
            "test_tax.py": "from cart import total\ndef test_tax(): assert total(0) == 1\n",
            "test_other.py": "def test_unrelated(): pass\n",
        }
    )
    path = tmp_path / "base.json"
    path.write_text(json.dumps(record(git_repo.root, "HEAD", ["-q", "."])))
    return path


def _run(repo, path, capfd, *args):
    code = run(
        [
            "guard",
            "verify",
            "--repo",
            str(repo),
            "--observations",
            str(path),
            "--current-tests",
            "--json",
            "--",
            "-q",
            *args,
        ]
    )
    return code, json.loads(capfd.readouterr().out)


def test_calls_only_runs_the_plan_and_never_reports_coverage(git_repo, recorded, capfd):
    root = git_repo.root
    (root / "cart.py").write_text("def total(n): return n + 1\n")
    (root / "test_new.py").write_text(
        "def test_new():\n"
        "    import coverage\n"
        "    assert coverage.Coverage.current() is None\n"
    )
    args = [
        "guard",
        "verify",
        "--repo",
        str(root),
        "--observations",
        str(recorded),
        "--current-tests",
        "--calls-only",
        "--all-callers",
        "--json",
    ]
    assert run([*args, "--", "-q"]) == 0
    result = json.loads(capfd.readouterr().out)
    assert result["status"] == "tests_only" and result["calls_only"]
    assert result["files"] == {} and "counts" not in result
    assert result["tests_run"] == 3
    assert result["current_tests"]["passed"] == [
        "test_new.py::test_new",
        "test_price.py::test_price",
        "test_tax.py::test_tax",
    ]
    assert "coverage disabled" in render_verification(result)
    assert run([*args, "--", "-q", "-k", "not tax"]) == 2
    partial = json.loads(capfd.readouterr().out)
    assert partial["status"] == "incomplete"
    assert partial["current_tests"]["not_run"] == ["test_tax.py::test_tax"]
    assert run([*args, "--fail-uncovered", "--", "-q"]) == 2
    capfd.readouterr()
    (root / "cart.py").write_text("def total(n): return n * 2\n")
    assert run([*args, "--", "-q"]) == 1
    failed = json.loads(capfd.readouterr().out)
    assert failed["failed_tests"] == ["test_tax.py::test_tax"]
    assert failed["status"] == "pytest_failed" and "counts" not in failed


def test_calls_only_requires_current_tests(git_repo):
    with pytest.raises(ValueError, match="--calls-only requires --current-tests"):
        verify(git_repo.root, "HEAD", ["-q"], calls_only=True, compare_base=True)


def test_calls_only_keeps_collection_and_fixture_failures_separate(git_repo, recorded):
    root = git_repo.root
    path = root / "test_price.py"

    def check(key):
        result = verify(
            root,
            "HEAD",
            ["-q"],
            observations=recorded,
            current_tests=True,
            calls_only=True,
        )
        assert result["status"] == "pytest_failed"
        assert result["current_tests"][key]
        assert not result["current_tests"]["passed"] and not result["files"]
        assert "counts" not in result and result["tests_run"] == 0

    path.write_text("raise RuntimeError('during import')\n")
    check("collection_errors")
    path.write_text("def test_price(missing_fixture): pass\n")
    check("fixture_errors")


def test_calls_only_discards_outcomes_after_a_source_edit(git_repo, recorded):
    root = git_repo.root
    (root / "test_price.py").write_text(
        "from pathlib import Path\ndef test_price():\n"
        "    Path('cart.py').write_text('changed = True')\n"
    )
    result = verify(
        root,
        "HEAD",
        ["-q"],
        observations=recorded,
        current_tests=True,
        calls_only=True,
    )
    assert result["status"] == "stale"
    assert "current_tests" not in result and "files" not in result


def test_current_uses_edited_and_new_files_plus_untouched_calls(
    git_repo, recorded, capfd
):
    root = git_repo.root
    (root / "cart.py").write_text("def total(n):\n    return n * 2\n")
    (root / "test_price.py").write_text(
        "from cart import total\ndef test_new_price(): assert total(2) == 4\n"
    )
    (root / "test_discount.py").write_text(
        "from cart import total\ndef test_discount(): assert total(3) == 6\n"
    )
    code, result = _run(root, recorded, capfd)
    assert code == 1 and result["status"] == "pytest_failed"
    assert result["tests_run"] == 3 and result["failed_tests"] == [
        "test_tax.py::test_tax"
    ]
    assert result["pytest_args"] == [
        "-q",
        "test_discount.py",
        "test_price.py",
        "test_tax.py::test_tax",
    ]
    assert "comparison" not in result
    assert result["current_tests"]["passed"] == [
        "test_discount.py::test_discount",
        "test_price.py::test_new_price",
    ]
    assert result["files"]["cart.py"]["tests_by_line"]["2"] == [
        "test_discount.py::test_discount",
        "test_price.py::test_new_price",
        "test_tax.py::test_tax",
    ]
    assert "2 changed test files" in render_verification(result)


def test_current_refuses_green_when_a_matched_test_did_not_run(
    git_repo, recorded, capfd
):
    root = git_repo.root
    (root / "cart.py").write_text("def total(n):\n    return 1 + n\n")
    code, result = _run(root, recorded, capfd, "-k", "price")
    assert code == 2 and result["status"] == "incomplete"
    assert result["current_tests"]["not_run"] == ["test_tax.py::test_tax"]
    assert "test_tax.py::test_tax" in render_verification(result)


def test_current_test_only_change_runs_without_claiming_statement_coverage(
    git_repo, recorded, capfd
):
    git_repo.git("mv", "test_price.py", "test_new_name.py")
    code, result = _run(git_repo.root, recorded, capfd)
    assert code == 0 and result["status"] == "tests_only"
    assert result["tests_run"] == 1 and not result["files"]
    assert result["current_tests"]["files"] == ["test_new_name.py"]
    assert "No current implementation lines" in render_verification(result)


def test_current_checks_the_recorded_source_digest(git_repo, recorded):
    data = json.loads(recorded.read_text())
    data["base_python_sha256"] = "wrong"
    recorded.write_text(json.dumps(data))
    (git_repo.root / "test_new.py").write_text("def test_new(): assert False\n")
    with pytest.raises(SnapshotError, match="base Python"):
        verify(git_repo.root, "HEAD", ["-q"], observations=recorded, current_tests=True)


def test_edit_during_selection_discards_the_plan_before_running_pytest(
    git_repo, recorded, monkeypatch
):
    source = git_repo.root / "cart.py"
    source.write_text("def total(n): return n\n")

    def check_then_edit(repo, commit):
        digest = committed_python_digest(repo, commit)
        source.write_text("def total(n): return n + 2\n")
        return digest

    monkeypatch.setattr(verification, "committed_python_digest", check_then_edit)
    result = verify(
        git_repo.root, "HEAD", ["-q"], observations=recorded, current_tests=True
    )
    assert result["status"] == "stale" and result["pytest_exit_code"] is None
    assert "current_tests" not in result and "files" not in result


@pytest.mark.skipif(os.name == "nt", reason="colon is not a Windows filename character")
def test_current_rejects_a_test_path_that_looks_like_a_selector(git_repo, recorded):
    (git_repo.root / "test_bad::name.py").write_text("def test_bad(): pass\n")
    with pytest.raises(SnapshotError, match="Cannot select changed"):
        verify(git_repo.root, "HEAD", ["-q"], observations=recorded, current_tests=True)


@pytest.mark.parametrize(
    ("reply", "exit_code", "message"),
    [
        (b"wrong blob 1\nx\n", 0, "Cannot read"),
        (b"{oid} blob 2\nx", 0, "Incomplete"),
        (b"{oid} blob 1\nx\n", 1, "could not verify"),
    ],
)
def test_git_digest_requires_complete_replies_from_the_requested_blob(
    git_repo, monkeypatch, reply, exit_code, message
):
    commit = git_repo.commit({"one.py": "x"})
    oid = git_repo.git("rev-parse", "HEAD:one.py").strip().encode()
    proc = SimpleNamespace(
        stdin=io.BytesIO(),
        stdout=io.BytesIO(reply.replace(b"{oid}", oid)),
        returncode=exit_code,
    )
    monkeypatch.setattr(
        compare,
        "subprocess",
        SimpleNamespace(
            PIPE=subprocess.PIPE,
            DEVNULL=subprocess.DEVNULL,
            Popen=lambda *a, **kw: nullcontext(proc),
        ),
    )
    with pytest.raises(SnapshotError, match=message):
        committed_python_digest(git_repo.root, commit)
    assert proc.stdin.getvalue() == oid + b"\n"


def test_git_digest_uses_the_same_raw_bytes_and_path_order_as_record(
    git_repo, tmp_path
):
    commit = git_repo.commit(
        {
            "foo.py": "value = 'β'\n",
            "foo/x.py": "value = 'α'\n",
            "foo/with spaces.py": "value = 'α'\n",
            "étude.py": "# no final newline",
            "ignored.md": "other input",
        }
    )
    root = tmp_path / "base"
    prepare_base(git_repo.root, commit, root)
    (git_repo.root / "foo.py").write_text("value = 'other'\n")
    assert committed_python_digest(git_repo.root, commit) == python_digest(root)


def test_current_all_matches_including_parameters_after_the_twentieth(
    git_repo, tmp_path, monkeypatch
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit(
        {
            "cart.py": "def total(n): return n\n",
            "test_cart.py": "import pytest, cart\n@pytest.mark.parametrize('n',range(24))\n"
            "def test_total(n): assert cart.total(n)==n\n",
        }
    )
    path = tmp_path / "base.json"
    path.write_text(json.dumps(record(git_repo.root, "HEAD", ["-q", "."])))
    (git_repo.root / "cart.py").write_text("def total(n): return n+(n==9)\n")
    result = verify(
        git_repo.root, "HEAD", ["-q"], observations=path, current_tests=True
    )
    assert result["tests_run"] == 24 and result["failed_tests"] == [
        "test_cart.py::test_total[9]"
    ]
    assert result["observations"]["targets"][-1] == "test_cart.py::test_total[9]"


def test_empty_current_selection_never_runs_the_entire_suite(git_repo, recorded):
    with pytest.raises(SnapshotError, match="No changed pytest files"):
        verify(git_repo.root, "HEAD", ["-q"], observations=recorded, current_tests=True)
    with pytest.raises(ValueError, match="--current-tests"):
        verify(git_repo.root, "HEAD", ["-q"], current_tests=True)


@pytest.mark.skipif(
    os.name == "nt" or not shutil.which("make"), reason="POSIX make targets"
)
def test_make_reuses_the_last_passing_unit_recording(git_repo, monkeypatch):
    checkout = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", str(checkout))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv(
        "PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"]
    )
    git_repo.commit(
        {
            "cart.py": "def total(n): return n\n",
            "test_cart.py": "import pytest, cart\ndef test_total(): assert cart.total(1)==1\n"
            "@pytest.mark.slow\ndef test_heavy(): assert False\n",
        }
    )

    def make(*args):
        return subprocess.run(
            ["make", "-f", str(checkout / "Makefile"), "IMPACT_BASE=HEAD", *args],
            cwd=git_repo.root,
            text=True,
            capture_output=True,
        )

    assert make("test-impact").returncode != 0
    first = make("record-impact", "IMPACT_SUITE=test_cart.py")
    assert first.returncode == 0, first.stderr
    output = (
        git_repo.root
        / git_repo.git("rev-parse", "--git-path", "codenib-guard-tests.json").strip()
    )
    saved = output.read_bytes()
    assert json.loads(saved)["tests"] == ["test_cart.py::test_total"]
    assert not output.stat().st_mode & 0o077
    assert make("record-impact", "IMPACT_SUITE=absent.py").returncode != 0
    assert output.read_bytes() == saved and not git_repo.git("status", "--porcelain")
    (git_repo.root / "cart.py").write_text("def total(n): return n+1\n")
    plan = make("plan-impact")
    assert plan.returncode == 0 and "no tests run" in plan.stdout, plan.stderr
    assert "suite directly" in plan.stdout
    failure = make("test-impact")
    assert failure.returncode != 0 and "pytest_failed" in failure.stdout, failure.stderr
    (git_repo.root / "cart.py").write_text("def total(n): return n+0\n")
    success = make("test-impact")
    assert success.returncode == 0 and "1 passed" in success.stdout, success.stderr
    assert make("plan-impact", "IMPACT_SCOPE=invalid").returncode != 0
    (git_repo.root / "cart.py").write_text("def total(n): return n\nRATE = 1\n")
    wide = make("plan-impact", "IMPACT_SCOPE=file")
    assert wide.returncode == 0 and "File selection" in wide.stdout
    verified = make("test-impact", "IMPACT_SCOPE=file")
    assert verified.returncode == 0 and "File selection" in verified.stdout
    assert "1 passed" in verified.stdout and output.read_bytes() == saved
