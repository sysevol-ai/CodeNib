# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Check whether dropping files loses a second behavior."""

import json

import pytest

from codenib.cli import run
from codenib.guard.check_reduction import (
    _also_imported,
    _compare,
    _missing_imports,
    _repeat,
    check_reduction,
    render_check,
)
from codenib.guard.compare import python_digest
from codenib.guard.snapshot import SnapshotError
from codenib.guard.verify import record, verify


@pytest.fixture(autouse=True)
def local_pytest(monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


@pytest.fixture
def reduced(git_repo, tmp_path):
    root = git_repo.root
    git_repo.commit(
        {
            "search.py": "def search(): return []\n",
            "rank.py": "def best(): return 'old'\n",
            "banner.py": "title = 'old'\n",
            "test_search.py": "def test_original(): pass\n",
            "test_rank.py": (
                "from search import search\nfrom rank import best\n"
                "def test_rank(): assert not search() or best() == 'new'\n"
            ),
        }
    )
    calls = tmp_path / "calls.json"
    calls.write_text(json.dumps(record(root, "HEAD", ["-q", "."])))
    (root / "search.py").write_text("def search(): return ['src']\n")
    (root / "rank.py").write_text("def best(): return 'new'\n")
    (root / "banner.py").write_text("title = 'new'\n")
    (root / "test_search.py").write_text(
        "from search import search\n"
        "def test_result(): assert search() == ['src']\n"
        "def test_still_a_list(): assert isinstance(search(), list)\n"
    )
    (root / "test_new.py").write_text("def test_new(): assert 1\n")
    git_repo.git("add", "rank.py")

    data = verify(
        root,
        "HEAD",
        ["-q", "test_search.py::test_result"],
        compare_base=True,
        reduce_files=1,
    )
    assert data["reduction"]["kept"] == ["search.py"]
    # The follow-up must use only fresh arguments, even when the report
    # contains obsolete paths or a response file.
    data["pytest_args"] = ["@missing"]
    report = tmp_path / "focus.json"
    report.write_text(json.dumps(data))
    return report


def _check(git_repo, report, capfd, options, *targets):
    code = run(
        [
            "guard",
            "check-reduction",
            "--repo",
            str(git_repo.root),
            "--report",
            str(report),
            "--json",
            *options,
            "--",
            "-q",
            *targets,
        ]
    )
    return code, json.loads(capfd.readouterr().out)


def test_recover_lost_behavior_from_calls_and_preserve_original_verdict(
    git_repo, reduced, capfd, tmp_path
):
    before = (
        git_repo.git("status", "--porcelain"),
        git_repo.git("write-tree"),
        reduced.read_bytes(),
    )
    code, result = _check(
        git_repo, reduced, capfd, ["--observations", str(tmp_path / "calls.json")]
    )
    assert code == 1
    assert result["status"] == "regression"
    assert result["kept"] == ["search.py"]
    assert result["lost"] == {"test_rank.py::test_rank": ["assertion", 3]}
    assert result["candidates"] == {"rank.py": ["test_rank.py::test_rank"]}
    assert result["recheck"]["kept"] == ["rank.py", "search.py"]
    assert result["recheck"]["status"] == "matched"
    assert result["tests_run"] == 4 and len(result["runs"]) == 6
    assert result["related_test_files"] == ["test_rank.py", "test_search.py"]
    assert result["related_tests"] == [
        "test_rank.py::test_rank",
        "test_search.py::test_result",
        "test_search.py::test_still_a_list",
    ]
    assert result["focus_sources"] == {"search.py": ["test_search.py::test_result"]}
    assert "rank.py" in render_check(result) and "regression" in render_check(result)
    assert before == (
        git_repo.git("status", "--porcelain"),
        git_repo.git("write-tree"),
        reduced.read_bytes(),
    )


def test_strictly_wider_matching_selection(git_repo, reduced, capfd):
    code, result = _check(git_repo, reduced, capfd, ["--changed-tests"])
    assert code == 0 and result["status"] == "matched"
    assert result["tests_run"] == 3 and len(result["runs"]) == 4
    assert result["added_tests"] == [
        "test_new.py::test_new",
        "test_search.py::test_still_a_list",
    ]
    assert "test_rank.py::test_rank" not in result["pytest_args"]


def test_missing_module_reports_collection_failure_and_related_calls(
    git_repo, tmp_path, capfd
):
    root = git_repo.root
    git_repo.commit({"search.py": "def first(): return None\n"})
    (root / "search.py").write_text("def first(): return 'src'\n")
    (root / "export.py").write_text("enabled = True\n")
    (root / "test_search.py").write_text(
        "from search import first\n"
        "def test_result(): assert first() == 'src'\n"
        "def test_type(): assert isinstance(first(), str)\n"
    )
    (root / "test_export.py").write_text(
        "from export import enabled\ndef test_export(): assert enabled\n"
    )
    data = verify(
        root,
        "HEAD",
        ["-q", "test_search.py::test_result"],
        compare_base=True,
        reduce_files=1,
    )
    report = tmp_path / "focus.json"
    report.write_text(json.dumps(data))
    code, result = _check(git_repo, report, capfd, ["--changed-tests"])
    assert code == 2 and result["status"] == "incomparable"
    assert "lost" not in result and result["tests_run"] == 3
    assert result["runs"][-1]["collection_errors"] == ["test_export.py"]
    assert result["related_tests"] == [
        "test_search.py::test_result",
        "test_search.py::test_type",
    ]
    text = render_check(result)
    assert "subset collection errors — test_export.py" in text
    assert "2 tests share changed code" in text
    assert "related_tests" in text and "test_search.py" in text


def test_retry_imports_then_find_behavior_without_erasing_collection_failure(
    git_repo, tmp_path, capfd
):
    root = git_repo.root
    git_repo.commit({"search.py": "value = 0\n", "rank.py": "def best(): return 0\n"})
    (root / "search.py").write_text("value = 1\n")
    (root / "rank.py").write_text("def best(): return 1\n")
    (root / "export.py").write_text("enabled = True\n")
    (root / "formatting.py").write_text("version = 1\n")
    (root / "unused.py").write_text("extra = 1\n")
    (root / "test_search.py").write_text(
        "def test_result():\n    import search\n    assert search.value == 1\n"
    )
    (root / "test_export.py").write_text(
        "from export import enabled\nimport formatting\nfrom rank import best\n"
        "def test_export(): assert enabled and formatting.version == best()\n"
    )
    data = verify(
        root, "HEAD", ["-q", "test_search.py"], compare_base=True, reduce_files=1
    )
    assert data["reduction"]["kept"] == ["search.py"]
    report = tmp_path / "focus.json"
    report.write_text(json.dumps(data))
    code, result = _check(
        git_repo, report, capfd, ["--changed-tests", "--retry-imports"]
    )
    assert code == 2 and result["status"] == "incomparable"
    assert "lost" not in result
    assert [row["stage"] for row in result["runs"]] == [
        stage for stage in ("full", "subset", "imports", "expanded") for _ in range(2)
    ]
    assert result["runs"][2]["collection_errors"] == ["test_export.py"]
    retry = result["import_recheck"]
    assert retry["kept"] == ["export.py", "formatting.py", "search.py"]
    assert retry["imports"]["test_export.py"]["also_imported"] == {
        "formatting": "formatting.py"
    }
    assert retry["status"] == "regression"
    assert retry["lost"] == {"test_export.py::test_export": ["assertion", 4]}
    assert retry["recheck"] == {
        "kept": ["export.py", "formatting.py", "rank.py", "search.py"],
        "status": "matched",
    }
    text = render_check(result)
    assert "subset collection errors" in text and "export.py" in text
    assert "regression" in text and "matched" in text


@pytest.mark.parametrize(
    "change",
    [
        {"missing": {"test_x.py": "external"}},
        {"missing": {"test_x.py": "old"}},
        {"collection_errors": ["test_x.py", "test_y.py"]},
        {"collection_errors": ["test_x.py", "test_x.py"]},
        {"calls": ["test_y.py::test_y"]},
        {"fixture_errors": ["test_y.py::test_y"]},
    ],
)
def test_only_complete_local_import_evidence_allows_retry(change):
    run = {
        "calls": [],
        "fixture_errors": [],
        "collection_errors": ["test_x.py"],
        "missing": {"test_x.py": "x"},
    }
    full = {"modules": {"x": "src/x.py", "old": "old.py"}}
    allowed = {"src/x.py"}
    assert _missing_imports(2, run, full, allowed) == {
        "test_x.py": {"module": "x", "file": "src/x.py"}
    }
    assert not _missing_imports(1, run, full, allowed)
    assert not _missing_imports(2, run | change, full, allowed)


def test_sibling_candidates_need_a_direct_import_and_a_verified_origin(tmp_path):
    (tmp_path / "test_api.py").write_text(
        "from pkg.a import A\nimport pkg.b as b, unobserved\n"
        "from pkg.c import C\nfrom .relative import D\n"
        "if flag:\n    import optional\n"
        "def test_api():\n    import lazy\n"
    )
    sources = {
        name: name.replace(".", "/") + ".py"
        for name in ["pkg.a", "pkg.b", "pkg.c", "relative", "optional", "lazy"]
    }
    full = {
        "modules": sources,
        "selection": [("test_api.py::test_api", "test_api.py")],
    }
    allowed = set(sources.values()) | {"unobserved.py"}
    imports = {"test_api.py": {"module": "pkg.a", "file": "pkg/a.py"}}
    _also_imported(tmp_path, full, imports, allowed)
    assert imports["test_api.py"]["also_imported"] == {
        "pkg.b": "pkg/b.py",
        "pkg.c": "pkg/c.py",
    }


def test_restoring_all_files_would_only_retest_the_control():
    focus = "test_a.py::test_a"
    extra = "test_b.py::test_b"
    full = {focus: ("pass",), extra: ("pass",)}
    calls = {
        "calls": list(full),
        "passed": list(full),
        "selection": [(t, t.split("::")[0]) for t in full],
        "file_tests": {},
    }

    def replay(stage, **kwargs):
        if stage == "full":
            return "stable", full, calls
        assert stage == "subset"
        return "missing_imports", None, {"test_b.py": {"file": "b.py"}}

    result = {"kept": ["a.py"]}
    assert (
        _compare(result, replay, {focus: ["pass"]}, {"a.py", "b.py"}, [], [])
        == "incomparable"
    )
    assert "import_recheck" not in result


def test_different_missing_modules_across_runs_do_not_authorize_retry(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    module_files = {"a": "a.py", "b": "b.py"}

    def replay(root, index):
        return 2, {
            "run": {
                "selection": [],
                "calls": [],
                "file_tests": {},
                "fixture_errors": [],
                "collection_errors": ["test_x.py"],
                "missing": {"test_x.py": ("a", "b")[index]},
            }
        }

    result = {"runs": [], "subset_sha256": python_digest(base)}
    state, _, _ = _repeat(
        result,
        tmp_path / "repo",
        base,
        base,
        replay,
        "subset",
        kept=frozenset(),
        expected={"modules": module_files},
        import_paths=set(module_files.values()),
    )
    assert state == "unstable"
    assert len(result["runs"]) == 2


def test_related_ids_keep_individual_parameters_and_omit_unrelated_file_mates():
    from codenib.guard.check_reduction import _related_tests

    focus = "test_shop.py::test_result"
    direct = "test_cli.py::test_output[price]"
    unrelated = "test_cli.py::test_output[title]"
    calls = {
        "selection": [
            (focus, "test_shop.py"),
            (direct, "test_cli.py"),
            (unrelated, "test_cli.py"),
            ("@opts.py::test_hidden", "@opts.py"),
        ],
        "file_tests": {
            "price.py": [direct, focus, "@opts.py::test_hidden"],
            "banner.py": [direct, unrelated],
        },
    }
    sources, files, tests = _related_tests(calls, {focus: ["pass"]})
    assert sources == {"price.py": [focus]}
    assert files == ["test_cli.py", "test_shop.py"]
    assert tests == [direct, focus]


def test_stale_tests_and_untrusted_paths_stop_before_pytest(
    git_repo, reduced, monkeypatch
):
    import codenib.guard.check_reduction as check

    def forbidden(*args, **kwargs):
        pytest.fail("a stale or malformed report must not run pytest")

    monkeypatch.setattr(check, "_run_probe", forbidden)
    data = json.loads(reduced.read_text())
    bad = reduced.with_name("invalid.json")
    data["reduction"]["kept"] = ["../outside.py"]
    data["reduction"]["trials"][0]["kept"] = ["../outside.py"]
    bad.write_text(json.dumps(data))
    with pytest.raises(SnapshotError, match="confirmed reduction"):
        check_reduction(git_repo.root, bad, ["-q", "."])
    (git_repo.root / "test_new.py").write_text("def test_new(): assert 0\n")
    with pytest.raises(SnapshotError, match="changes differ"):
        check_reduction(git_repo.root, reduced, ["-q", "."])


@pytest.mark.parametrize(
    "issue, expected",
    [
        ("filtered", "changed_focus"),
        ("only_focus", "no_additional_tests"),
        ("broken_reference", "reference_failed"),
        ("no_recorded_call", "incomplete"),
    ],
)
def test_incomplete_evidence_cannot_produce_a_match(issue, expected):
    focus = "test_search.py::test_result"
    added = "test_rank.py::test_rank"
    failures = {added: ("assertion", 5)} if issue == "broken_reference" else {}
    outcomes = {focus: ("pass",), added: ("pass",), **failures}
    if issue == "filtered":
        del outcomes[focus]
    if issue == "only_focus":
        del outcomes[added]
    calls = {
        "calls": list(outcomes),
        "passed": list(outcomes.keys() - failures.keys()),
        "selection": [(node, node.split("::")[0]) for node in outcomes],
        "file_tests": {},
    }

    def replay(stage, **kwargs):
        return "stable", outcomes, calls

    requested = ["test_other.py::test_extra"] if issue == "no_recorded_call" else []
    result = {"kept": ["search.py"]}
    assert _compare(result, replay, {focus: ["pass"]}, set(), [], requested) == expected


@pytest.mark.parametrize("issue", ["collection", "fixture", "skipped", "unstable"])
def test_invalid_or_conflicting_runs_cannot_identify_lost_behavior(tmp_path, issue):
    current = tmp_path / "current"
    current.mkdir()
    node = "test_x.py::test_x"

    def replay(root, index):
        assert not (root / "cache").exists()
        (root / "cache").write_text("local")
        called = [] if issue == "skipped" else [node]
        return 0, {
            "run": {
                "selection": [[node, "test_x.py"]],
                "calls": called,
                "passed": called,
                "failed": [],
                "file_tests": {"x.py": [node] if index else []},
                "fixture_errors": [node] if issue == "fixture" else [],
                "collection_errors": ["test_other.py"] if issue == "collection" else [],
            }
        }

    result = {"runs": []}
    state, outcomes, _ = _repeat(
        result, tmp_path / "repo", current, current, replay, "full"
    )
    assert state == ("unstable" if issue == "unstable" else "incomparable")
    assert outcomes is None
    assert not (tmp_path / "repo").exists()
