# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A current test that distinguishes two implementations needs two real calls."""

import json
import os
import sys
from types import SimpleNamespace

import pytest

from codenib.cli import run
from codenib.guard import verify as verification
from codenib.guard.compare import prepare_pair, python_digest
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import render_verification, verify


@pytest.fixture
def shop(git_repo, write_files, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit(
        {
            "shop.py": "def price(n): return n\n",
            "test_shop.py": "def test_old(): assert False\n",
            "conftest.py": "raise RuntimeError('do not restore old fixtures')\n",
        }
    )
    write_files(
        git_repo.root,
        {
            "shop.py": "def price(n): return max(n, 0)\n",
            "test_shop.py": (
                "from shop import price\n" "def test_positive(): assert price(2) == 2\n"
            ),
            "conftest.py": "import pytest\n@pytest.fixture\ndef amount(): return -2\n",
        },
    )
    return git_repo.root


def test_compare_uses_identical_live_tests_and_a_real_assertion(shop, capfd):
    (shop / "test_new.py").write_text(
        "from pathlib import Path\nfrom shop import price\n"
        "def test_negative(amount):\n"
        "    Path('scratch.txt').write_text('private')\n"
        "    assert price(amount) == 0\n"
    )
    args = [
        "guard",
        "verify",
        "--repo",
        str(shop),
        "--compare-base",
        "--json",
        "--",
        "-q",
    ]
    assert run([*args, "test_shop.py"]) == 1
    no = json.loads(capfd.readouterr().out)["comparison"]
    assert no["status"] == "both_passed" and not no["witnesses"]
    assert run([*args, "test_new.py", "test_shop.py"]) == 0
    result = json.loads(capfd.readouterr().out)
    comparison = result["comparison"]
    assert comparison["status"] == "distinguished"
    assert comparison["witnesses"] == {"test_new.py::test_negative": ["shop.py"]}
    assert comparison["assertion_lines"] == {"test_new.py::test_negative": 5}
    assert comparison["base_pytest_exit_code"] == 1
    assert result["pytest_exit_code"] == 0 and result["tests_run"] == 2
    assert not (shop / "scratch.txt").exists()
    assert not (shop / ".pytest_cache").exists()
    assert (shop / "shop.py").read_text() == "def price(n): return max(n, 0)\n"


def test_non_python_preview_limits_and_escapes_paths():
    names = ["config\nlocal"] + [f"data{i}" for i in range(5)]
    output = render_verification(
        {
            "base_commit": "123456789abc",
            "status": "pytest_failed",
            "fixed_non_python": {"version": "base", "paths": names},
        }
    )
    assert "config\\nlocal" in output and "config\nlocal" not in output
    assert "data3" in output and "data4" not in output
    assert "fixed_non_python.paths" in output


@pytest.mark.parametrize("side", ["base", "current"])
def test_paired_result_identifies_non_python_edits_held_fixed(
    git_repo, monkeypatch, side
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    root = git_repo.root
    before = git_repo.commit(
        {
            "api.py": "def abi(): return 3\n",
            "core/abi.h": "#define ABI 3\n",
            "old.cfg": "remove\n",
            ".gitignore": "*.private\n",
            "test_version.py": (
                "from pathlib import Path\nfrom api import abi\n"
                "def test_compatible():\n"
                "    assert abi() == int(Path('core/abi.h').read_text().split()[-1])\n"
            ),
        }
    )
    (root / "api.py").write_text("def abi(): return 4\n")
    (root / "core/abi.h").write_text("#define ABI 4\n")
    git_repo.git("add", "core/abi.h")
    (root / "old.cfg").unlink()
    (root / "new data.cfg").write_text("untracked\n")
    (root / "key.private").write_text("ignored\n")
    result = verify(
        root,
        before,
        ["-q", "test_version.py"],
        check_regressions=side == "base",
        compare_base=side == "current",
    )
    expected = "new_failure" if side == "base" else "distinguished"
    assert result["comparison"]["status"] == expected
    assert result["fixed_non_python"] == {
        "version": side,
        "paths": ["core/abi.h", "new data.cfg", "old.cfg"],
    }
    output = render_verification(result)
    assert "core/abi.h" in output and "key.private" not in output
    assert f"held at {side}" in output
    assert "complete change" in output


@pytest.mark.parametrize(
    "source,test,reason",
    [
        ("from shop import added\n", "assert added()", "collection_errors"),
        ("import shop\n", "assert shop.added()", "call_errors"),
        ("from shop import price\n", "assert price(-1) == 0", "fixture_errors"),
    ],
)
def test_errors_are_not_assertion_evidence(shop, source, test, reason):
    (shop / "shop.py").write_text(
        "def price(n): return max(n, 0)\ndef added(): return True\n"
    )
    (shop / "test_shop.py").write_text(source + "def test_price(): " + test + "\n")
    if reason == "fixture_errors":
        (shop / "conftest.py").write_text(
            "import pytest, shop\n@pytest.fixture(autouse=True)\n"
            "def check(): assert shop.price(-1) == 0\n"
        )
    result = verify(shop, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    comparison = result["comparison"]
    assert comparison["status"] == "inconclusive"
    assert comparison[reason] and not comparison["witnesses"]


def test_an_assertion_without_execution_in_both_versions_is_not_a_witness(shop):
    (shop / "test_shop.py").write_text(
        "from pathlib import Path\n"
        "def test_only_source(): assert 'max' in Path('shop.py').read_text()\n"
    )
    result = verify(shop, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    comparison = result["comparison"]
    assert comparison["status"] == "inconclusive"
    assert comparison["unmatched_assertions"] == ["test_shop.py::test_only_source"]
    assert not comparison["witnesses"]


def test_teardown_cannot_supply_evidence_for_an_earlier_failed_assertion(shop):
    (shop / "conftest.py").write_text(
        "import pytest, shop\n@pytest.fixture(autouse=True)\n"
        "def cleanup():\n    yield\n    shop.price(1)\n"
    )
    (shop / "test_shop.py").write_text(
        "from pathlib import Path\n"
        "def test_text(): assert 'max' in Path('shop.py').read_text()\n"
    )
    result = verify(shop, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    # Existing coverage still includes teardown, but a call-level comparison
    # cannot cite the execution that occurred after the assertion.
    assert result["files"]["shop.py"]["tests_by_line"]["1"] == [
        "test_shop.py::test_text"
    ]
    assert result["comparison"]["status"] == "inconclusive"
    assert not result["comparison"]["witnesses"]


def test_selection_changes_and_skips_cannot_produce_a_positive_result(shop):
    (shop / "test_shop.py").write_text(
        "import pytest, shop\n"
        "def test_outcome(): assert shop.price(-2) == 0\n"
        "def test_extra():\n"
        "    if shop.price(-1) < 0: pytest.skip('different environment')\n"
    )
    result = verify(shop, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    assert result["comparison"]["selection_mismatch"]
    assert result["comparison"]["status"] == "inconclusive"
    assert "executed IDs differed" in render_verification(result)


@pytest.mark.parametrize("version", ["<", "=="])
def test_drift_in_private_source_is_stale_and_cannot_change_the_checkout(shop, version):
    (shop / "test_shop.py").write_text(
        "import shop\nfrom pathlib import Path\n"
        "def test_price():\n"
        f"    if shop.price(-1) {version} 0: Path('shop.py').write_text('corrupt')\n"
        "    assert shop.price(-1) == 0\n"
    )
    initial = (shop / "shop.py").read_bytes()
    result = verify(shop, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    assert result["status"] == "stale"
    assert "comparison" not in result and "files" not in result
    assert (shop / "shop.py").read_bytes() == initial


def test_edit_during_copy_prevents_both_runs(shop, monkeypatch):
    def prepare_and_edit(*args):
        prepare_pair(*args)
        (shop / "shop.py").write_text("def price(n): return 7\n")

    monkeypatch.setattr(verification, "prepare_pair", prepare_and_edit)
    result = verify(shop, "HEAD", ["test_shop.py"], compare_base=True)
    assert result["status"] == "stale" and result["pytest_exit_code"] is None
    assert "comparison" not in result


def test_copies_reject_links_in_current_base_and_generated_inputs(git_repo, tmp_path):
    root = git_repo.root
    base = git_repo.commit({"shop.py": "cost = 1\n"})
    link = root / "alias.py"
    try:
        link.symlink_to("shop.py")
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this system: {exc}")
    with pytest.raises(SnapshotError, match="regular files"):
        python_digest(root)
    with pytest.raises(SnapshotError, match="linked input"):
        prepare_pair(root, base, tmp_path / "current", tmp_path / "previous")
    old = git_repo.commit({})
    link.unlink()
    with pytest.raises(SnapshotError, match="linked Python input"):
        prepare_pair(root, old, tmp_path / "a", tmp_path / "b")


@pytest.mark.skipif(os.name == "nt", reason="Unix executable bit")
def test_deleted_executable_only_exists_in_the_base_copy(git_repo, tmp_path):
    root = git_repo.root
    git_repo.commit({"tool.py": "print(42)\n"})
    git_repo.git("update-index", "--chmod=+x", "tool.py")
    git_repo.git("commit", "-q", "-m", "make tool executable")
    (root / "tool.py").unlink()
    now, old = tmp_path / "now", tmp_path / "old"
    prepare_pair(root, "HEAD", now, old)
    assert not (now / "tool.py").exists()
    assert (old / "tool.py").read_text() == "print(42)\n"
    assert os.access(old / "tool.py", os.X_OK)


def test_recommended_targets_and_pythonpath_use_each_copy(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit({"src/shop.py": "def price(n): return n\n"})
    root = git_repo.root
    (root / "src" / "shop.py").write_text("def price(n): return max(n, 0)\n")
    (root / "test_shop.py").write_text(
        "import shop\n" "def test_price(): assert shop.price(-1) == 0\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(root / "src"))
    monkeypatch.setattr(
        "codenib.guard.report.run_guard",
        lambda *a: SimpleNamespace(
            diff_sha256="ok", pytest_targets=lambda: ["test_shop.py::test_price"]
        ),
    )
    monkeypatch.setattr("codenib.guard.report.working_tree_digest", lambda *a: "ok")
    python = (
        sys.executable if os.name == "nt" else os.path.relpath(sys.executable, root)
    )
    result = verify(
        root, "HEAD", ["-q"], compare_base=True, recommended=True, python=python
    )
    assert result["comparison"]["status"] == "distinguished"
    assert "test_shop.py::test_price" in render_verification(result)


def test_current_failure_stops_before_base_and_keeps_pytest_exit(shop, capfd):
    (shop / "test_shop.py").write_text(
        "import shop\ndef test_bad(): assert shop.price(-1) == 1\n"
    )
    code = run(
        [
            "guard",
            "verify",
            "--repo",
            str(shop),
            "--json",
            "--compare-base",
            "--",
            "-q",
            "test_shop.py",
        ]
    )
    result = json.loads(capfd.readouterr().out)
    assert code == result["pytest_exit_code"] == 1
    assert result["status"] == "pytest_failed" and "comparison" not in result


def test_unrelated_product_assertion_is_an_error_not_a_test_assertion(
    git_repo, monkeypatch
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    git_repo.commit({"shop.py": "def price(n):\n    assert n > 0\n    return n\n"})
    root = git_repo.root
    (root / "shop.py").write_text("def price(n): return max(n, 0)\n")
    (root / "test_shop.py").write_text(
        "import shop\ndef test_bad(): assert shop.price(-1) == 0\n"
    )
    result = verify(root, "HEAD", ["-q", "test_shop.py"], compare_base=True)
    assert result["comparison"]["status"] == "inconclusive"
    assert result["comparison"]["call_errors"] == {
        "test_shop.py::test_bad": "AssertionError"
    }


def test_original_runner_keeps_base_inputs_and_isolates_side_effects(
    git_repo, monkeypatch, capfd
):
    root = git_repo.root
    base = git_repo.commit(
        {
            "shop.py": "value = 1\n",
            "old.py": "old = True\n",
            "tests/helper.py": "base fixture\n",
            "conftest.py": "base config\n",
            "pytest.ini": "[pytest]\n",
            "tests/test_old.py": (
                "import os, sys, shop\nfrom pathlib import Path\n"
                "assert Path(shop.__file__).resolve().parent == Path.cwd()\n"
                "assert os.environ['PWD'] == str(Path.cwd())\n"
                "assert sys.argv[1:] == ['one; two']\n"
                "assert not Path('.git').exists() and not Path('scratch').exists()\n"
                "assert Path('pytest.ini').read_text() == '[pytest]\\n'\n"
                "assert Path('conftest.py').read_text() == 'base config\\n'\n"
                "assert Path('tests/helper.py').read_text() == 'base fixture\\n'\n"
                "assert not Path('test_new.py').exists()\n"
                "assert Path('old.py').exists() == (shop.value == 1)\n"
                "assert Path('new.py').exists() == (shop.value == 2)\n"
                "Path('scratch').touch()\nprint('shop value', shop.value)\n"
                "sys.exit(7 if shop.value == 2 else 0)\n"
            ),
        }
    )
    git_repo.commit({"shop.py": "value = 2\n", "conftest.py": "changed\n"})
    (root / "tests/test_old.py").unlink()
    (root / "tests/helper.py").write_text("changed\n")
    (root / "old.py").unlink()
    (root / "pytest.ini").write_text("changed\n")
    (root / "test_new.py").touch()
    (root / "new.py").touch()
    monkeypatch.setenv("PYTHONPATH", str(root))
    code = run(
        [
            "guard",
            "original-tests",
            "--repo",
            str(root),
            "--base",
            base,
            "--",
            sys.executable,
            "tests/test_old.py",
            "one; two",
        ]
    )
    out, err = capfd.readouterr()
    assert code == 7, out + err
    assert "shop value 1" in out and "shop value 2" in out
    assert not (root / "tests/test_old.py").exists()
    assert not (root / "scratch").exists()


def test_original_runner_stops_on_failed_control(shop, capfd):
    args = ["guard", "original-tests", "--repo", str(shop)]
    assert run(args) == 2
    assert "after --" in capfd.readouterr().err
    assert run([*args, "--", sys.executable, "-c", "raise SystemExit(5)"]) == 2
    out, err = capfd.readouterr()
    assert "Base command exited 5" in err
    assert "on current" not in out


def test_original_runner_rejects_mutated_private_source(shop, capfd):
    args = [
        "guard",
        "original-tests",
        "--repo",
        str(shop),
        "--",
        sys.executable,
        "-c",
        "open('shop.py', 'w').close()",
    ]
    assert run(args) == 2
    out, err = capfd.readouterr()
    assert "inputs changed" in err and "on current" not in out
    assert (shop / "shop.py").read_text() == "def price(n): return max(n, 0)\n"


def test_original_runner_rejects_missing_archived_tests(git_repo, capfd):
    git_repo.commit(
        {
            ".gitattributes": "tests/** export-ignore\n",
            "tests/test_hidden.py": "def test_hidden(): pass\n",
        }
    )
    assert (
        run(
            [
                "guard",
                "original-tests",
                "--repo",
                str(git_repo.root),
                "--",
                sys.executable,
                "-c",
                "print('running')",
            ]
        )
        == 2
    )
    out, err = capfd.readouterr()
    assert "running" not in out
    assert "does not reproduce 'tests/test_hidden.py'" in err


def test_check_regressions_pairs_old_expectations_and_keeps_failure(
    git_repo, capfd, monkeypatch
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    base = git_repo.commit(
        {
            "shop.py": "def price(n): return n\n",
            "test_price.py": "from shop import price\n"
            "def test_round(): assert price(3) == 3\n"
            "def test_old_failure(): assert price(3) == 9\n",
        }
    )
    root = git_repo.root
    (root / "shop.py").write_text("def price(n): return n + 1\n")
    (root / "conftest.py").write_text("raise AssertionError('changed fixture')\n")
    args = [
        "guard",
        "verify",
        "--repo",
        str(root),
        "--base",
        base,
        "--check-regressions",
        "--json",
        "--",
        "-q",
        "test_price.py",
    ]
    assert run(args) == 1
    result = json.loads(capfd.readouterr().out)
    assert result["status"] == "pytest_failed"
    assert result["test_inputs"] == "base"
    diff = result["comparison"]
    assert diff["status"] == "new_failure"
    assert diff["witnesses"] == {"test_price.py::test_round": ["shop.py"]}
    assert diff["assertion_lines"]["test_price.py::test_round"] == 2
    assert diff["failed_on_both"] == ["test_price.py::test_old_failure"]
    assert "passed on base" in render_verification(result)
    (root / "shop.py").write_text("def price(n): return n + 0\n")
    assert run([*args[:-1], "test_price.py::test_round"]) == 0
    assert json.loads(capfd.readouterr().out)["comparison"]["status"] == "both_passed"
    (root / "shop.py").write_text("def price(n): return 9\n")
    assert run([*args[:-1], "test_price.py::test_old_failure"]) == 2
    improved = json.loads(capfd.readouterr().out)
    assert improved["comparison"]["status"] == "inconclusive"
    assert "Failed only on base" in render_verification(improved)


@pytest.mark.parametrize("fault", ["setup", "skipped", "not_executed", "error"])
def test_regression_check_needs_a_real_passing_control(git_repo, monkeypatch, fault):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    body = {
        "setup": "def setup_function(): assert shop.price() == 1\n"
        "def test_price(): assert shop.price() == 1\n",
        "skipped": "def test_price():\n"
        "    if shop.price() == 1: pytest.skip('only on base')\n    assert False\n",
        "not_executed": "def test_price(): assert shop.old() == 1\n",
        "error": "def test_price():\n"
        "    if shop.price() == 2: raise ValueError('error')\n",
    }[fault]
    git_repo.commit(
        {
            "shop.py": "def price(): return 1\n\ndef old(): return 1\n",
            "test_price.py": "import pytest, shop\n" + body,
        }
    )
    (git_repo.root / "shop.py").write_text(
        "def price(): return 2\n\ndef old(): return 1\n"
    )
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_price.py"], check_regressions=True
    )
    if fault == "setup":
        assert result["status"] == "pytest_failed" and "comparison" not in result
        return
    diff = result["comparison"]
    assert diff["status"] == "inconclusive" and not diff["witnesses"]
    if fault == "skipped":
        assert diff["selection_mismatch"]
    elif fault == "not_executed":
        assert diff["paired_with_execution"] == 0
    else:
        assert diff["call_errors"] == {"test_price.py::test_price": "ValueError"}


def test_do_not_mix_base_and_current_test_inputs(shop):
    with pytest.raises(ValueError, match="Choose current tests or base tests"):
        verify(
            shop, "HEAD", ["test_shop.py"], compare_base=True, check_regressions=True
        )


def test_regression_error_requires_a_changed_frame_in_the_test_call(
    git_repo, monkeypatch
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    helper = "def allowed(request):\n    return request.user.active\n\n"
    git_repo.commit(
        {
            "admin.py": helper + "def get_form(request):\n    return 1\n",
            "test_form.py": "from admin import get_form\n"
            "def test_form(): assert get_form(None) == 1\n",
        }
    )
    (git_repo.root / "admin.py").write_text(
        helper + "def get_form(request):\n    return 1 if allowed(request) else 0\n"
    )
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_form.py"], check_regressions=True
    )
    comparison = result["comparison"]
    assert result["pytest_exit_code"] == 1
    assert comparison["status"] == "new_error"
    assert comparison["new_errors"] == {
        "test_form.py::test_form": {
            "type": "AttributeError",
            "changed_lines": {"admin.py": [5]},
        }
    }
    assert not comparison["witnesses"]
    assert "AttributeError" in render_verification(result)
    assert "admin.py:5" in render_verification(result)
