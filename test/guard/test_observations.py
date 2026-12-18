# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Exercise the full record -> select -> paired replay path in tiny Git repos."""

import json
from types import SimpleNamespace

import pytest

from codenib.cli import run
from codenib.guard.import_uses import imported_reads
from codenib.guard.observations import SCHEMA, rank_observed, select_observed
from codenib.guard.report import working_tree_digest
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import plan_current, record, render_verification, verify


@pytest.fixture(autouse=True)
def _plain_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def test_import_candidates_use_base_scope_and_ignore_unrecorded_sources(git_repo):
    base = git_repo.commit(
        {
            "src/shop/__init__.py": "",
            "src/shop/config.py": "LIMIT = (\n    10\n)\nIGNORED = 2\n",
            "src/shop/api.py": (
                "from shop.config import LIMIT as cutoff, IGNORED\n"
                "def price(): return cutoff\n"
                "def other(): return IGNORED\n"
            ),
            "src/shop/other.py": "from ..elsewhere import LIMIT\ndef price(): return LIMIT\n",
            "src/shop/unused.py": "from .config import LIMIT\ndef price(): return LIMIT\n",
            "src/shop/invalid.py": "from shop.config import LIMIT\nif bad syntax\n",
            "test_shop.py": "from shop.config import LIMIT\ndef test_x(): assert LIMIT\n",
        }
    )
    root = git_repo.root
    (root / "src/shop/config.py").unlink()
    (root / "src/shop/api.py").write_text("raise AssertionError()\n")
    observed = {
        "src/shop/api.py",
        "src/shop/other.py",
        "src/shop/invalid.py",
        "test_shop.py",
        "../outside.py",
    }
    assert list(imported_reads(root, base, {"src/shop/config.py": {2}}, observed)) == [
        ("src/shop/config.py", "LIMIT", "src/shop/api.py", 2)
    ]


def test_changed_constant_reaches_a_recorded_use_in_another_module(git_repo, tmp_path):
    git_repo.commit(
        {
            "app/__init__.py": "",
            "app/config.py": "LIMIT: int = 10\nOTHER = 2\n",
            "app/search.py": (
                "def results():\n"
                "    from .config import LIMIT as cap\n"
                "    return cap\n"
                "def unrelated():\n"
                "    cap = 7\n"
                "    return cap\n"
            ),
            "app/other.py": "from app.config import OTHER\ndef extra(): return OTHER\n",
            "test_search.py": (
                "from app.search import results, unrelated\nfrom app.other import extra\n"
                "def test_limit(): assert results()==10\n"
                "def test_unrelated(): assert unrelated()==7\n"
                "def test_other(): assert extra()==2\n"
            ),
        }
    )
    root = git_repo.root
    data = record(root, "HEAD", ["-q", "."])
    path = tmp_path / "calls.json"
    path.write_text(json.dumps(data))
    (root / "app/config.py").write_text("LIMIT: int = 3\nOTHER = 2\n")
    assert not plan_current(root, "HEAD", path)["targets"]
    plan = plan_current(root, "HEAD", path, all_callers=True)
    target = "test_search.py::test_limit"
    assert plan["targets"] == [target]
    obs = plan["observations"]
    assert not obs["base_hits"] and not obs["file_callers"]
    assert obs["unmatched_source"] == ["app/config.py"]
    assert obs["import_uses"] == [
        {
            "path": "app/config.py",
            "name": "LIMIT",
            "consumer": "app/search.py",
            "line": 3,
            "tests": [target],
        }
    ]
    result = verify(
        root, "HEAD", ["-q"], observations=path, current_tests=True, all_callers=True
    )
    assert result["failed_tests"] == [target]
    assert result["observations"] == obs
    assert "import" in render_verification(result)
    # A changed test is selected by its current path, never by the old ID.
    (root / "test_search.py").write_text("def test_new(): pass\n")
    updated = plan_current(root, "HEAD", path, all_callers=True)
    assert updated["targets"] == ["test_search.py"]
    assert not updated["observations"]["import_uses"]


def test_recorded_read_of_a_derived_set_adds_only_one_assignment_step(
    git_repo, tmp_path
):
    git_repo.commit(
        {
            "kinds.py": "FUNCTION = 'fn'\n",
            "edges.py": (
                "from kinds import FUNCTION as kind\n"
                "ALLOWED: frozenset = frozenset({kind, 'class'})\n"
                "COPY = tuple(ALLOWED)\n"
                "OTHER = frozenset({'class'})\n"
                "def reconnect(k): return k in ALLOWED\n"
                "def later(k): return k in COPY\n"
                "def other(k): return k in OTHER\n"
            ),
            "test_edges.py": (
                "from edges import reconnect, later, other\n"
                "def test_incoming(): assert reconnect('fn')\n"
                "def test_later(): assert later('class')\n"
                "def test_class(): assert other('class')\n"
            ),
        }
    )
    root = git_repo.root
    path = tmp_path / "calls.json"
    path.write_text(json.dumps(record(root, "HEAD", ["-q", "."])))
    (root / "kinds.py").write_text("FUNCTION = 'func'\n")
    plan = plan_current(root, "HEAD", path, all_callers=True)
    target = "test_edges.py::test_incoming"
    assert plan["targets"] == [target]
    assert plan["observations"]["import_uses"] == [
        {
            "path": "kinds.py",
            "name": "FUNCTION",
            "consumer": "edges.py",
            "via": "ALLOWED",
            "line": 5,
            "tests": [target],
        },
    ]
    result = verify(
        root, "HEAD", ["-q"], observations=path, current_tests=True, all_callers=True
    )
    assert result["failed_tests"] == [target]
    assert "ALLOWED" in render_verification(result)


def test_record_and_replay_select_a_dynamic_call_on_base(
    git_repo, write_files, tmp_path, capfd
):
    root = git_repo.root
    commit = git_repo.commit(
        {
            "app/__init__.py": "",
            "app/tax.py": "def charge(x):\n    return x + 1\ndef setup():\n    return 8\n",
            "tests/test_tax.py": (
                "import pytest\nfrom app import tax\n"
                "assert tax.setup() == 8\n"
                "@pytest.fixture(autouse=True)\n"
                "def setup():\n    tax.setup()\n    yield\n    tax.setup()\n"
                "@pytest.mark.parametrize('x', [2, 3])\n"
                "def test_charge(x):\n    assert getattr(tax, 'charge')(x) == x + 1\n"
                "def test_skip():\n    tax.charge(1)\n    pytest.skip()\n"
                "@pytest.mark.xfail\n"
                "def test_expected():\n    assert tax.charge(1) == 7\n"
                "def test_unrelated(): pass\n"
            ),
        }
    )
    write_files(
        root,
        {
            "app/tax.py": (
                "def charge(x):\n    return x + (x == 2)\n"
                "def setup():\n    return 8\n"
            )
        },
    )
    command = ["--repo", str(root), "--base", commit]
    assert run(["guard", "record", *command, "--", "-q", "tests"]) == 0
    report = capfd.readouterr().out
    data = json.loads(report)
    assert data["base_commit"] == commit
    assert data["files"] == {"app/tax.py": {"2": [0, 1]}}
    tests = [f"tests/test_tax.py::test_charge[{i}]" for i in (2, 3)]
    assert data["tests"] == [*tests, "tests/test_tax.py::test_unrelated"]
    path = tmp_path / "recording.json"
    path.write_text(report)
    assert (
        run(
            [
                "guard",
                "verify",
                *command,
                "--check-regressions",
                "--observations",
                str(path),
                "--json",
                "--",
                "-q",
            ]
        )
        == 1
    )
    result = json.loads(capfd.readouterr().out)
    assert result["pytest_args"] == ["-q", *tests]
    assert result["observations"]["base_hits"] == [
        {"path": "app/tax.py", "line": 2, "tests": tests}
    ]
    assert result["comparison"]["witnesses"] == {tests[1]: ["app/tax.py"]}
    assert "Selected 2 of 2" in render_verification(result)
    assert not (root / ".coverage").exists()


def test_insertion_after_early_return_finds_the_other_branch(git_repo, tmp_path):
    root = git_repo.root
    source = "def cost(n):\n    if n < 0:\n        return 0\n    return n\n"
    git_repo.commit(
        {
            "shop.py": source,
            "test_price.py": (
                "from shop import cost\n"
                "def test_negative(): assert cost(-1) == 0\n"
                "def test_positive(): assert cost(3) == 3\n"
            ),
        }
    )
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record(root, "HEAD", ["-q", "."])))
    (root / "shop.py").write_text(
        source.replace("    return n", "    n += 1\n    return n")
    )
    result = verify(root, "HEAD", ["-q"], observations=path, check_regressions=True)
    positive = "test_price.py::test_positive"
    assert result["comparison"]["witnesses"] == {positive: ["shop.py"]}
    assert result["observations"]["insertion_anchors"] == {"shop.py": [3, 4]}


def test_both_passing_runs_cannot_hide_a_filtered_recorded_target(
    git_repo, tmp_path, capfd
):
    root = git_repo.root
    git_repo.commit(
        {
            "price.py": "def price(): return 2\n",
            "test_price.py": (
                "from price import price\n"
                "def test_kept(): assert price() == 2\n"
                "def test_missed(): assert price() == 2\n"
            ),
        }
    )
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record(root, "HEAD", ["-q", "."])))
    (root / "price.py").write_text("def price(): return 1 + 1\n")
    capfd.readouterr()
    status = run(
        [
            "guard",
            "verify",
            "--repo",
            str(root),
            "--check-regressions",
            "--observations",
            str(path),
            "--json",
            "--",
            "-q",
            "-k",
            "kept",
        ]
    )
    result = json.loads(capfd.readouterr().out)
    assert status == 2, result["comparison"]["status"]
    assert result["comparison"]["status"] == "inconclusive"
    assert result["comparison"]["not_run"] == ["test_price.py::test_missed"]
    assert "test_missed" in render_verification(result)


def test_rare_lines_receive_more_weight_and_ties_are_deterministic():
    hits = {("a", 1): {"d", "b", "a"}, ("a", 2): {"c"}, ("b", 1): {"a", "b"}}
    assert rank_observed(hits) == ["c", "a", "b", "d"]


@pytest.fixture
def observed(git_repo, write_files, tmp_path):
    commit = git_repo.commit(
        {
            "app.py": "def cost():\n    x = 2\n    return x\n",
            "test_a.py": "from app import cost\ndef test_a(): assert cost() == 2\n",
            "test_b.py": "from app import cost\ndef test_b(): assert cost() == 2\n",
        }
    )
    write_files(
        git_repo.root, {"app.py": "def cost():\n    x = 2\n    x += 0\n    return x\n"}
    )
    data = {
        "base_commit": commit,
        "schema": SCHEMA,
        "base_python_sha256": "wrong",
        "files": {"app.py": {"2": [0, 1]}},
        "tests": ["test_a.py::test_a", "test_b.py::test_b"],
    }
    path = tmp_path / "recording.json"
    path.write_text(json.dumps(data))
    return path, data


def test_renames_are_excluded_and_insertion_is_labeled(git_repo, observed):
    path, data = observed
    git_repo.git("mv", "test_a.py", "test_new.py")
    selection = select_observed(git_repo.root, data["base_commit"], path, 20)
    assert selection["targets"] == ["test_b.py::test_b"]
    assert selection["insertion_anchors"] == {"app.py": [2]}
    git_repo.git("mv", "test_b.py", "test_other.py")
    with pytest.raises(SnapshotError, match="no pytest targets"):
        verify(git_repo.root, "HEAD", ["-q"], observations=path, check_regressions=True)


def test_graph_fills_remaining_slots_without_repeating_tests(
    git_repo, observed, monkeypatch
):
    root = git_repo.root
    path, data = observed
    a, b = data["tests"]
    data = record(root, "HEAD", ["-q", a])
    path.write_text(json.dumps(data))
    plan = SimpleNamespace(
        diff_sha256=working_tree_digest(root, data["base_commit"]),
        untouched_pytest_targets=lambda _: [b, a, "test_c.py::test_c"],
    )
    monkeypatch.setattr("codenib.guard.report.run_guard", lambda *args: plan)
    monkeypatch.setattr("codenib.guard.report.COMMAND_TESTS", 2)
    result = verify(
        root,
        "HEAD",
        ["-q"],
        observations=path,
        check_regressions=True,
        recommended=True,
    )
    assert result["pytest_args"] == ["-q", a, b]
    assert result["comparison"]["status"] == "both_passed"
    assert "nearby base lines" in render_verification(result)
    monkeypatch.setattr("codenib.guard.report.COMMAND_TESTS", 1)
    monkeypatch.setattr(
        "codenib.guard.report.run_guard", lambda *args: pytest.fail("graph")
    )
    result = verify(
        root,
        "HEAD",
        ["-q"],
        observations=path,
        check_regressions=True,
        recommended=True,
    )
    assert result["pytest_args"] == ["-q", a]


def test_recordings_must_match_inputs_before_pytest(git_repo, observed):
    path, data = observed
    with pytest.raises(ValueError, match="requires --check-regressions"):
        verify(git_repo.root, "HEAD", [], observations=path)
    with pytest.raises(SnapshotError, match="does not match base Python"):
        verify(git_repo.root, "HEAD", [], observations=path, check_regressions=True)
    git_repo.commit({"README": "new base"})
    with pytest.raises(SnapshotError, match="different base"):
        verify(git_repo.root, "HEAD", [], observations=path, check_regressions=True)


@pytest.mark.parametrize(
    "node",
    [
        "@args.py::x",
        "--config=x.py::x",
        "/x.py::x",
        "../x.py::x",
        "D:/x.py::x",
        "test.py",
        "test.py::x\n--help",
        "x\\..\\a.py::x",
    ],
)
def test_recording_cannot_inject_pytest_options_or_paths(git_repo, observed, node):
    path, data = observed
    data["tests"][0] = node
    path.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match="Invalid test recording"):
        verify(git_repo.root, "HEAD", [], observations=path, check_regressions=True)


@pytest.mark.parametrize(
    "files,reason",
    [
        ({"app.py": {"2": [-1]}}, "Invalid test index"),
        ({"app.py": [1]}, "Invalid line table"),
        ({}, "no pytest targets"),
    ],
)
def test_bad_or_unrelated_recording_stops_before_pytest(
    git_repo, observed, files, reason
):
    path, data = observed
    data["files"] = files
    path.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match=reason):
        verify(git_repo.root, "HEAD", [], observations=path, check_regressions=True)


def test_report_from_verify_cannot_be_used_as_a_recording(git_repo, observed):
    path, data = observed
    path.write_text(json.dumps({"base_commit": data["base_commit"], "files": {}}))
    with pytest.raises(SnapshotError, match="JSON report from guard record"):
        verify(git_repo.root, "HEAD", [], observations=path, check_regressions=True)


def test_record_discards_a_passing_run_that_rewrites_source(git_repo, capfd):
    source = "def charge(): return 0\n"
    git_repo.commit(
        {
            "app.py": source,
            "test_cost.py": (
                "from pathlib import Path\nfrom app import charge\n"
                "def test_cost():\n"
                "    assert charge() == 0\n"
                "    Path('app.py').write_text('def charge(): return 1')\n"
            ),
        }
    )
    assert (
        run(
            [
                "guard",
                "record",
                "--repo",
                str(git_repo.root),
                "--",
                "-q",
                "test_cost.py",
            ]
        )
        == 2
    )
    output = capfd.readouterr()
    assert not output.out
    assert "inputs changed during recording" in output.err
    assert (git_repo.root / "app.py").read_text() == source


def test_record_does_not_emit_a_pytest_response_file_selector(git_repo):
    git_repo.commit(
        {
            "app.py": "def charge(): return 0\n",
            "@opts.py": "from app import charge\ndef test_cost(): assert charge() == 0\n",
        }
    )
    with pytest.raises(SnapshotError, match="unsafe pytest selector"):
        record(git_repo.root, "HEAD", ["-q", "./@opts.py"])


def test_unusable_base_never_publishes_a_recording(git_repo):
    git_repo.commit(
        {"test_a.py": "def test_a(): pass\ndef test_fail(): assert False\n"}
    )
    with pytest.raises(SnapshotError, match="Select a base suite"):
        record(git_repo.root, "HEAD", [])
    with pytest.raises(SnapshotError, match="No passing test calls"):
        record(git_repo.root, "HEAD", ["-q", "test_a.py::test_a"])
    with pytest.raises(SnapshotError, match="Base pytest exited 1"):
        record(git_repo.root, "HEAD", ["-q", "test_a.py"])


def _record_prices(git_repo, tmp_path, cases):
    # Only the small order used the edited fallback on base. The other
    # parameter depends on an assignment that ran before the test call.
    root = git_repo.root
    src = "LIMIT = 10\ndef cost(n):\n    if n >= LIMIT:\n        return n - 2\n    return n\n"
    commit = git_repo.commit(
        {
            "shop.py": src,
            "test_shop.py": (
                "import pytest\nfrom shop import cost\n"
                f"@pytest.mark.parametrize('n, expected', {cases!r})\n"
                "def test_charge(n, expected): assert cost(n) == expected\n"
                "def test_free(): assert cost(0) == 0\n"
            ),
        }
    )
    function = "test_shop.py::test_charge"
    path = tmp_path / "record.json"
    data = record(root, commit, ["-q", function])
    path.write_text(json.dumps(data))
    (root / "shop.py").write_text(
        src.replace("= 10", "= 25").replace("return n\n", "return max(0,n)\n")
    )
    return root, commit, function, path, data


def test_graph_completes_parameters_that_missed_the_recorded_lines(
    git_repo, tmp_path, monkeypatch
):
    root, commit, function, path, data = _record_prices(
        git_repo, tmp_path, [(1, 1), (20, 18)]
    )
    small, large = function + "[1-1]", function + "[20-18]"
    assert data["tests"] == [small, large]
    extra = "test_shop.py::test_free"
    plan = SimpleNamespace(
        diff_sha256=working_tree_digest(root, commit),
        untouched_pytest_targets=lambda _: [function, extra],
    )
    monkeypatch.setattr("codenib.guard.report.run_guard", lambda *_: plan)

    def check(*args):
        return verify(
            root,
            commit,
            ["-q", *args],
            observations=path,
            check_regressions=True,
            recommended=True,
        )

    result = check()
    assert result["comparison"]["status"] == "new_failure"
    assert result["failed_tests"] == [large]
    assert result["pytest_args"] == ["-q", small, extra, large]
    assert result["tests_run"] == result["comparison"]["base_tests_run"] == 3
    evidence = result["observations"]
    assert evidence["targets"] == [small]
    assert evidence["base_hits"] == [{"path": "shop.py", "line": 5, "tests": [small]}]
    assert evidence["graph_targets"] == [extra]
    assert evidence["graph_parameters"] == [large]
    assert evidence["omitted_parameters"] == 0
    assert "additional parameters 1" in render_verification(result)
    filtered = check("-k", "not 20")
    assert filtered["comparison"]["status"] == "inconclusive"
    assert filtered["comparison"]["not_run"] == [large]

    # Keep all distinct recommendations even if a family has more cases.
    monkeypatch.setattr("codenib.guard.report.COMMAND_TESTS", 2)
    limited = check()
    assert limited["pytest_args"] == ["-q", small, extra]
    assert limited["observations"]["graph_parameters"] == []
    assert limited["observations"]["omitted_parameters"] == 1
    assert "1 omitted" in render_verification(limited)


def test_next_tests_reaches_deferred_graph_cases(
    git_repo, tmp_path, monkeypatch, capfd
):
    root, commit, function, path, data = _record_prices(
        git_repo, tmp_path, [(1, 1), (2, 2), (20, 18)]
    )
    extra = "test_shop.py::test_free"
    monkeypatch.setattr("codenib.guard.report.COMMAND_TESTS", 1)
    monkeypatch.setattr(
        "codenib.guard.report.run_guard", lambda *_: pytest.fail("early graph")
    )
    options = dict(recommended=True, observations=path, check_regressions=True)
    first = verify(root, commit, ["-q"], **options)
    assert first["comparison"]["status"] == "both_passed"
    assert first.get("next_tests"), "A full batch hid the remaining recorded test"
    assert first["observations"]["batch"] == {
        "number": 1,
        "remaining": 1,
        "graph_pending": True,
    }
    assert f"--next-tests {first['next_tests']}" in render_verification(first)
    second = verify(root, commit, ["-q"], next_tests=first["next_tests"], **options)
    assert second["observations"]["batch"]["remaining"] == 0
    assert second["observations"]["batch"]["graph_pending"]
    assert [r["pytest_args"][1] for r in (first, second)] == data["tests"][:2]
    assert second["observations"]["base_hits"][0]["tests"] == data["tests"][1:2]

    plan = SimpleNamespace(
        diff_sha256=working_tree_digest(root, commit),
        untouched_pytest_targets=lambda _: [function, extra],
    )
    monkeypatch.setattr("codenib.guard.report.run_guard", lambda *_: plan)
    third = verify(root, commit, ["-q"], next_tests=second["next_tests"], **options)
    assert third["pytest_args"] == ["-q", extra]
    assert third["observations"]["batch"] == {
        "number": 3,
        "remaining": 1,
        "graph_pending": False,
    }
    assert third["observations"]["omitted_parameters"] == 1
    assert third["observations"]["base_hits"] == []
    capfd.readouterr()
    assert (
        run(
            [
                "guard",
                "verify",
                "--repo",
                str(root),
                "--base",
                commit,
                "--json",
                "--recommended",
                "--observations",
                str(path),
                "--check-regressions",
                "--next-tests",
                third["next_tests"],
                "--",
                "-q",
            ]
        )
        == 1
    )
    last = json.loads(capfd.readouterr().out)
    assert last["pytest_args"] == ["-q", data["tests"][2]]
    assert last["comparison"]["status"] == "new_failure"
    assert last["observations"]["graph_parameters"] == data["tests"][2:]
    assert last["observations"]["omitted_parameters"] == 0
    assert "next_tests" not in last
    plan.untouched_pytest_targets = lambda _: [function]
    with pytest.raises(SnapshotError, match="--next-tests"):
        verify(root, commit, ["-q"], next_tests=third["next_tests"], **options)
    plan.untouched_pytest_targets = lambda _: []
    empty = verify(root, commit, ["-q"], next_tests=second["next_tests"], **options)
    assert empty["status"] == "no_more_targets"
    assert empty["pytest_exit_code"] is None and "next_tests" not in empty
    assert "No tests ran" in render_verification(empty)


def test_next_tests_binds_inputs_before_pytest(git_repo, observed, monkeypatch):
    root = git_repo.root
    path, _ = observed
    data = record(root, "HEAD", ["-q"])
    path.write_text(json.dumps(data))
    monkeypatch.setattr("codenib.guard.report.COMMAND_TESTS", 1)
    options = dict(observations=path, check_regressions=True)
    first = verify(root, "HEAD", ["-q"], **options)
    token = first["next_tests"]
    last = verify(root, "HEAD", ["-q"], next_tests=token, **options)
    assert last["pytest_args"] == ["-q", data["tests"][1]]
    assert last["comparison"]["status"] == "both_passed"
    assert "next_tests" not in last
    filtered = verify(root, "HEAD", ["-k", "test_b"], **options)
    assert filtered["tests_run"] == 0 and "comparison" not in filtered
    assert filtered["observations"]["batch"]["remaining"] == 1
    assert "next_tests" not in filtered

    monkeypatch.setattr(
        "codenib.guard.verify._run_probe", lambda *_a, **_kw: pytest.fail("pytest")
    )
    with pytest.raises(ValueError, match="--next-tests"):
        verify(
            root, "HEAD", [], next_tests=token, observations=path, current_tests=True
        )
    with pytest.raises(ValueError, match="--next-tests"):
        verify(
            root, "HEAD", [], next_tests=token, recommended=True, check_regressions=True
        )

    def reject(value=token, args=("-q",), **kwargs):
        with pytest.raises(SnapshotError, match="--next-tests"):
            verify(root, "HEAD", list(args), next_tests=value, **options, **kwargs)

    for invalid in (
        "",
        "-1",
        "0." + "a" * 64,
        "2." + "a" * 64,
        "9" * 5000,
        token + "\n",
    ):
        reject(invalid)
    reject(args=("-q", "-k", "test_b"))
    reject(python="other-python")
    reject(recommended=True)
    path.write_text(json.dumps(data) + "\n")
    reject()
    path.write_text(json.dumps(data))
    (root / "app.py").write_text("def cost(): return 3\n")
    reject()
