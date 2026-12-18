# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Same-object field evidence supplements the original paired comparison."""

import json

import pytest

from codenib.cli import run
from codenib.guard.verify import render_verification, verify


@pytest.fixture
def boxes(git_repo, monkeypatch):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = (
        "from size import Sized\n"
        "class Box(Sized):\n"
        "    def __init__(self):\n"
        "        self.limit = 0\n"
        "    def use(self):\n"
        "        if self.allowed():\n"
        "            return [][0]\n"
        "    def crash(self):\n"
        "        try:\n"
        "            return [][0]\n"
        "        finally:\n"
        "            self.allowed()\n"
    )
    git_repo.commit(
        {
            "size.py": "class Sized:\n    def allowed(self):\n        return self.limit > 0\n",
            "box.py": source,
            "test_box.py": (
                "from box import Box\n"
                "def test_read():\n"
                "    Box().use()\n"
                "def test_other_receiver():\n"
                "    a, b = Box(), Box()\n"
                "    if a.allowed():\n"
                "        b.limit = 1\n"
                "        b.use()\n"
                "def test_different_instance():\n"
                "    a, b = Box(), Box()\n"
                "    if a.allowed():\n"
                "        b.crash()\n"
                "def test_no_receiver():\n"
                "    b=Box()\n"
                "    if b.limit:\n"
                "        raise ValueError('private message')\n"
            ),
        }
    )
    root = git_repo.root
    (root / "box.py").write_text(source.replace("limit = 0", "limit = 1"))
    return root


def test_connect_write_and_read_to_the_failing_object(boxes, capfd):
    ordinary = verify(boxes, "HEAD", ["-q", "test_box.py"], check_regressions=True)
    assert "field_trace" not in ordinary
    capfd.readouterr()
    code = run(
        [
            "guard",
            "verify",
            "--repo",
            str(boxes),
            "--check-regressions",
            "--trace-fields",
            "--json",
            "--",
            "-q",
            "test_box.py",
        ]
    )
    captured = capfd.readouterr()
    assert code == 1, captured.err
    result = json.loads(captured.out)
    for key in ("comparison", "counts", "failed_tests", "pytest_exit_code"):
        assert result[key] == ordinary[key]
    assert result["comparison"]["status"] == "inconclusive"
    trace = result["field_trace"]
    assert trace["extra_runs"] == 1 and trace["status"] == "observed"
    assert trace["links"] == {
        "test_box.py::test_read": [
            {
                "field": "limit",
                "write": ["box.py", 4],
                "read": ["size.py", 3],
                "error": ["box.py", 7],
            }
        ]
    }
    assert "private message" not in json.dumps(trace)
    assert "size.py:3" in render_verification(result)


@pytest.mark.parametrize("option", ["isolate", "diagnose"])
def test_follow_executed_write_on_failing_instance_when_hits_tie(
    git_repo, monkeypatch, option
):
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    source = (
        "class Box:\n"
        "    def reserve(self):\n"
        "        self.limit = 0\n"
        "    def active(self):\n"
        "        self.limit = 0\n"
        "    def use(self):\n"
        "        if self.limit:\n"
        "            return [][0]\n"
    )
    git_repo.commit(
        {
            "box.py": source,
            "test_box.py": (
                "from box import Box\n"
                "def test_two():\n"
                "    a,b=Box(),Box()\n"
                "    a.reserve()\n"
                "    b.active()\n"
                "    assert a.limit >= 0\n"
                "    b.use()\n"
            ),
        }
    )
    root = git_repo.root
    (root / "box.py").write_text(source.replace("limit = 0", "limit = 1"))
    args = ["-q", "test_box.py"]
    opts = {option: 1, "check_regressions": True}
    key = {"isolate": "isolation", "diagnose": "diagnosis"}[option]
    usual = verify(root, "HEAD", args, **opts)
    current = verify(root, "HEAD", args, trace_fields=True, **opts)
    assert usual[key]["status"] == "no_match"
    assert current["comparison"] == usual["comparison"]
    assert current[key]["status"] == ("matched" if option == "diagnose" else "isolated")
    assert current["field_trace"]["links"]["test_box.py::test_two"][0]["write"] == [
        "box.py",
        5,
    ]
    (trial,) = current[key]["trials"]
    assert trial["runs"][0] == trial["runs"][1]
    if option == "isolate":
        assert trial["field_tests"] == ["test_box.py::test_two"]
        assert trial["base_start"] == 5
    else:
        assert trial["files"]["box.py"][0]["base_start"] == 5


def test_only_use_same_failure_in_clean_repeat(boxes, monkeypatch):
    from codenib.guard import verify as verification

    probe = verification._run_probe

    def changed(*args, **kwargs):
        status, data = probe(*args, **kwargs)
        if kwargs.get("side") == "fields":
            assert data["run"]["fields"]["test_box.py::test_read"]["links"]
            data["run"]["call_errors"]["test_box.py::test_read"] = "ValueError"
        return status, data

    monkeypatch.setattr(verification, "_run_probe", changed)
    r = verify(
        boxes,
        "HEAD",
        ["-q", "test_box.py::test_read"],
        check_regressions=True,
        trace_fields=True,
    )
    assert r["field_trace"]["status"] == "unstable"
    assert not r["field_trace"]["links"]
    assert r["comparison"]["call_errors"]["test_box.py::test_read"] == "IndexError"


def test_no_extra_run_for_pass_or_no_changed_writes(boxes):
    with pytest.raises(ValueError, match="--trace-fields"):
        verify(boxes, "HEAD", ["-q"], trace_fields=True)
    source = boxes / "box.py"
    source.write_text(source.read_text().replace("limit = 1", "limit = int(0)"))
    r = verify(
        boxes, "HEAD", ["-q", "test_box.py"], check_regressions=True, trace_fields=True
    )
    assert r["field_trace"]["status"] == "no_comparable_failure"
    assert not r["field_trace"]["extra_runs"]
    assert not r["field_trace"]["links"]
    source.write_text(
        source.read_text().replace("self.limit = int(0)", "raise ValueError()")
    )
    r = verify(
        boxes, "HEAD", ["-q", "test_box.py"], check_regressions=True, trace_fields=True
    )
    assert r["field_trace"] == {"status": "no_targets", "extra_runs": 0, "links": {}}


def test_active_debugger_is_preserved(monkeypatch):
    import sys

    from codenib.guard._field_probe import FieldTrace

    trace = FieldTrace({"error": ["box.py", 5], "writes": [["box.py", 2, "limit"]]})
    monkeypatch.setattr(sys, "gettrace", lambda: object())
    monkeypatch.setattr(sys, "settrace", lambda arg: pytest.fail("replaced debugger"))
    with trace.watch():
        pass
    assert trace.result(None) == {"skipped": "tracing_unavailable"}


def test_skip_receivers_without_weak_references(boxes):
    source = boxes / "box.py"
    source.write_text(
        source.read_text().replace(
            "class Box(Sized):",
            "class Box:\n    __slots__ = ('limit',)\n    allowed = Sized.allowed",
        )
    )
    result = verify(
        boxes,
        "HEAD",
        ["-q", "test_box.py::test_read"],
        check_regressions=True,
        trace_fields=True,
    )
    trace = result["field_trace"]
    assert trace["status"] == "incomplete"
    assert trace["skipped"] == {"test_box.py::test_read": "no_weak_reference"}
    assert not trace["links"]


def test_quarantine_trace_if_python_changes_in_repeat(boxes, monkeypatch):
    from codenib.guard import verify as verification

    probe = verification._run_probe

    def mutate(repo, root, *args, **kwargs):
        response = probe(repo, root, *args, **kwargs)
        if kwargs.get("side") == "fields":
            (root / "box.py").write_text("changed = True\n")
        return response

    monkeypatch.setattr(verification, "_run_probe", mutate)
    before = (boxes / "box.py").read_bytes()
    r = verify(
        boxes,
        "HEAD",
        ["-q", "test_box.py::test_read"],
        check_regressions=True,
        trace_fields=True,
    )
    assert r["field_trace"]["status"] == "changed_inputs"
    assert not r["field_trace"]["links"]
    assert (boxes / "box.py").read_bytes() == before
