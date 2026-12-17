# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Use an asserted call to break ties only for the original replay."""

import json

import pytest

from codenib.guard.verify import render_verification, verify


@pytest.fixture
def project(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = "def other():\n    return 1\n\n" "def fees():\n    return {'private': 3}\n"
    git_repo.commit(
        {
            "billing.py": source,
            "test_bill.py": (
                "from billing import other, fees\n"
                "def test_direct():\n"
                "    assert other() > 0\n"
                "    assert fees() == {'private': 3}\n"
                "def test_bound():\n"
                "    assert other() > 0\n"
                "    result = fees()\n"
                "    assert result['private'] > 0\n"
                "    assert result['private'] == 3\n"
            ),
        }
    )
    (git_repo.root / "billing.py").write_text(
        source.replace("return 1", "return 2").replace(": 3", ": 4")
    )
    return git_repo.root


@pytest.mark.parametrize("mode", ["isolation", "diagnosis"])
def test_prioritize_return_in_existing_controls(project, mode):
    options = (
        {"diagnose": 1}
        if mode == "diagnosis"
        else {"check_regressions": True, "isolate": 1}
    )
    result = verify(project, "HEAD", ["-q", "test_bill.py"], **options)
    assert result["comparison"]["status"] == "new_failure"
    report = result[mode]
    assert report["status"] == ("matched" if mode == "diagnosis" else "isolated")
    assert report["extra_runs"] == 4
    links = report["return_links"]
    assert "private" not in json.dumps(links)
    assert "billing.py:5" in render_verification(result)
    for name, line, call in [("direct", 4, 4), ("bound", 9, 7)]:
        assert links[f"test_bill.py::test_{name}"] == {
            "test_line": line,
            "call_line": call,
            "path": "billing.py",
            "base_return": 5,
            "current_return": 5,
        }
    (trial,) = report["trials"]
    if mode == "diagnosis":
        assert trial["files"]["billing.py"][0]["base_start"] == 5
    else:
        assert trial["base_start"] == 5
        assert trial["return_tests"] == sorted(links)


@pytest.mark.parametrize(
    "body",
    [
        "assert price() + fee() == 3",
        "assert price() == fee()",
        "assert price(fee()) == 3",
        "assert prices[0]() == 3",
        "assert price() == 3; assert other() == 4",
        "assert price() == 3 == fee()",
        "v = price()\n    v = 3\n    assert v == 3",
        "v = price()\n    update(v)\n    assert v[0] == 3",
        "if ready:\n        assert price() == 3",
    ],
)
def test_ignore_ambiguous_producers(body):
    import ast

    from codenib.guard.return_sites import _sites

    assert not list(_sites(ast.parse(f"def test_price():\n    {body}\n")))


def test_shared_attribute_keeps_the_earlier_write_first(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = (
        "class Bill:\n"
        "    def add(self, value):\n"
        "        self.cost = value\n"
        "    def total(self):\n"
        "        return self.cost\n"
    )
    git_repo.commit(
        {
            "bill.py": source,
            "test_bill.py": (
                "from bill import Bill\n"
                "def test_total():\n"
                "    b = Bill()\n"
                "    b.add(3)\n"
                "    assert b.total() == 3\n"
            ),
        }
    )
    (git_repo.root / "bill.py").write_text(
        source.replace(" = value", " = value * 2").replace(
            "return self.cost", "return abs(self.cost)"
        )
    )
    result = verify(
        git_repo.root, "HEAD", ["-q", "test_bill.py"], check_regressions=True, isolate=1
    )
    report = result["isolation"]
    assert report["status"] == "isolated"
    assert "return_links" not in report
    assert report["trials"][0]["base_start"] == 3


def test_skip_existing_profiler_and_repeated_calls(monkeypatch):
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    from codenib.guard._pytest_probe import _Comparison, _watch_result

    item = SimpleNamespace(path=Path(__file__), nodeid="test")
    paths = {"example.py": __file__}

    def fee():
        return 3

    comparison = _Comparison()
    site = {"name": "fee", "call_line": 0}

    with _watch_result(item, site, paths, comparison):
        site["call_line"] = sys._getframe().f_lineno + 2
        for _ in range(2):
            fee()
    assert comparison.return_sites == {}
    with _watch_result(item, site, paths, comparison):
        site["call_line"] = sys._getframe().f_lineno + 1
        fee()
    assert comparison.return_sites.pop("test") == (
        "example.py",
        fee.__code__.co_firstlineno + 1,
    )
    profiler = object()
    monkeypatch.setattr(sys, "getprofile", lambda: profiler)
    monkeypatch.setattr(
        sys, "setprofile", lambda _: pytest.fail("installed a profiler")
    )
    with _watch_result(item, site, paths, comparison):
        fee()
    assert comparison.return_sites == {}


def test_require_same_edited_return_on_both_versions(tmp_path):
    from codenib.guard.impact import DiffHunk
    from codenib.guard.isolate import _Trial
    from codenib.guard.return_sites import link_returns, plan_result_calls

    (tmp_path / "test_x.py").write_text("def test_x():\n    assert [3] == x.total()\n")
    (tmp_path / "x.py").write_text(
        "def total():\n    if ready:\n        return [3]\n    return [4]\n"
    )
    hunks = [DiffHunk(i, 1, i, 1) for i in (3, 4)]
    trials = [_Trial("x.py", (h,), {"a"}, {"a"}, hunks) for h in hunks]
    expected = {"selection": [("a", "test_x.py")], "assertions": {"a": 2}}
    assert not plan_result_calls(tmp_path, expected, trials[:1])
    plan = plan_result_calls(tmp_path, expected, trials)
    assert plan["a"]["name"] == "total"
    now = {"a": ("x.py", 3)}
    for old in ({}, {"a": ("y.py", 3)}, {"a": ("x.py", 2)}, {"a": ("x.py", 4)}):
        assert not link_returns(plan, trials, tmp_path, tmp_path, now, old)
    assert all(not t.return_tests for t in trials)
