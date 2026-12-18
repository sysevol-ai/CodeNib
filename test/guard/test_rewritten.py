# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run original pytest expectations even when the patch rewrites their files."""

import json
import os
import shlex

import pytest

from codenib.cli import run
from codenib.guard.report import original_test_plan
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import render_verification, verify


@pytest.fixture(autouse=True)
def plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def command(root):
    return [
        "guard",
        "verify",
        "--repo",
        str(root),
        "--check-regressions",
        "--rewritten",
        "--json",
        "--",
        "-q",
    ]


def test_replay_catches_an_old_expectation_after_the_new_test_passes(
    git_repo, capfd, monkeypatch
):
    root = git_repo.root
    path = "test price_test.py"
    git_repo.commit(
        {
            "price.py": "def price(n): return max(n, 0)\n",
            path: (
                "import pytest\nfrom price import price\n"
                "class TestPrice:\n"
                "    @pytest.mark.parametrize('n', [-1, 1])\n"
                "    def test_bound(self, n): assert price(n) == max(n, 0)\n"
                "def test_unrelated(): assert False\n"
            ),
        }
    )
    (root / "price.py").write_text("def price(n): return n\n")
    (root / path).write_text((root / path).read_text().replace("== max(n, 0)", "== n"))
    monkeypatch.setattr(
        "codenib.guard.report.run_guard", lambda *a: pytest.fail("graph")
    )
    target = path + "::TestPrice::test_bound"
    assert verify(root, "HEAD", ["-q", target])["status"] == "measured"
    capfd.readouterr()
    assert run(command(root)) == 1
    data = json.loads(capfd.readouterr().out)
    assert data["rewritten_tests"] == [target]
    assert data["pytest_args"] == ["-q", target]
    assert data["tests_run"] == 2
    pair = data["comparison"]
    assert pair["status"] == "new_failure" and pair["not_run"] == []
    assert pair["witnesses"] == {target + "[-1]": ["price.py"]}
    assert pair["assertion_lines"] == {target + "[-1]": 5}
    assert "intended" in render_verification(data)
    assert "== n" in (root / path).read_text()


def test_partial_parameter_skip_is_visible_even_when_another_call_passes(
    git_repo, capfd
):
    root = git_repo.root
    git_repo.commit(
        {
            "price.py": "def price(): return 2\n",
            "test_price.py": (
                "import pytest\nfrom price import price\n"
                "@pytest.mark.parametrize('n',[1,2])\n"
                "def test_price(n):\n"
                "    if n == 2: pytest.skip()\n"
                "    assert price() == 2\n"
            ),
        }
    )
    (root / "price.py").write_text("def price(): return 1 + 1\n")
    (root / "test_price.py").unlink()
    assert run(command(root)) == 2
    data = json.loads(capfd.readouterr().out)
    assert data["comparison"]["not_run"] == ["test_price.py::test_price[2]"]
    assert data["comparison"]["status"] == "inconclusive"
    assert not (root / "test_price.py").exists()


def test_rewritten_tests_do_not_silently_stop_at_twenty(git_repo, capfd):
    root = git_repo.root
    git_repo.commit(
        {
            "price.py": "def price(): return 2\n",
            "test_price.py": "from price import price\n"
            + "".join(
                f"def test_{i:02d}(): assert price() {'== 2' if i==20 else '> 0'}\n"
                for i in range(21)
            ),
        }
    )
    (root / "price.py").write_text("def price(): return 3\n")
    (root / "test_price.py").unlink()
    plan = original_test_plan(root, "HEAD")
    assert plan["omitted_from_command"] == 1
    argv = shlex.split(plan["verify_rewritten_command"])
    assert argv[:5] == ["python", "-m", "codenib", "guard", "verify"]
    assert argv[5:7] == ["--base", plan["base_commit"]]
    assert run([*argv[3:5], "--repo", str(root), *argv[5:]]) == 1
    result = json.loads(capfd.readouterr().out)
    assert result["rewritten_tests"] == plan["edited_tests_at_risk"]
    assert result["tests_run"] == 21
    assert result["comparison"]["witnesses"] == {"test_price.py::test_20": ["price.py"]}


def test_base_test_path_is_never_a_pytest_response_file(git_repo, capfd):
    root = git_repo.root
    git_repo.commit(
        {
            "price.py": "def price(): return 2\n",
            "@cart_test.py": "from price import price\ndef test_ok(): assert price() > 0\n",
        }
    )
    (root / "@cart_test.py").unlink()
    (root / "price.py").write_text("def price(): return 3\n")
    assert run(command(root)) == 0
    result = json.loads(capfd.readouterr().out)
    assert result["pytest_args"] == ["-q", "./@cart_test.py::test_ok"]
    assert result["comparison"]["status"] == "both_passed"
    assert result["comparison"]["not_run"] == []


@pytest.mark.skipif(os.name == "nt", reason="colon is not a Windows filename character")
def test_ambiguous_original_path_stops_before_replay(git_repo):
    git_repo.commit({"test_pr:ice.py": "def test_cost(): pass\n"})
    (git_repo.root / "test_pr:ice.py").unlink()
    with pytest.raises(SnapshotError, match="Ambiguous pytest path"):
        original_test_plan(git_repo.root, "HEAD")


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"check_regressions": True, "recommended": True},
        {"check_regressions": True, "observations": "missing"},
    ],
)
def test_rewritten_requires_an_exclusive_base_test_check(git_repo, args):
    with pytest.raises(ValueError, match="--rewritten"):
        verify(git_repo.root, "HEAD", [], rewritten=True, **args)


def test_only_new_tests_never_fall_back_to_running_the_suite(git_repo):
    root = git_repo.root
    git_repo.commit(
        {
            "price.py": "def price(): return 1\n",
            "test_price.py": "def test_old(): pass\n",
        }
    )
    (root / "test_price.py").write_text("def test_old(): pass\ndef test_new(): pass\n")
    (root / "price.py").write_text("def price(): return 3\n")
    assert original_test_plan(root, "HEAD")["verify_rewritten_command"] == ""
    with pytest.raises(SnapshotError, match="No rewritten"):
        verify(root, "HEAD", ["-q"], rewritten=True, check_regressions=True)
