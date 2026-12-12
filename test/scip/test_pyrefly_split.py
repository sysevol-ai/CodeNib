# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Dividing a large project's pyrefly run between several processes."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from codenib._compilation_process import CompilationCancelled, compilation_cancellation
from codenib.scip_interface import pyrefly_split
from codenib.scip_interface.pyrefly_glean import read_glean_report
from codenib.scip_interface.pyrefly_provider import (
    PYREFLY_EXECUTABLE_ENV,
    PYTHON_GRAPH_PROVIDER_ENV,
    pyrefly_scope,
    select_python_graph_provider,
)
from codenib.scip_interface.scip_indexer_python import (
    _SCIP_PYTHON_INDEX_TIMEOUT_ENV,
    SCIPPythonIndexer,
)
from codenib.scip_interface.scip_pb2 import Index
from codenib.toolchains import PYREFLY_VERSION

FIXTURE = Path(__file__).parent / "fixtures" / "pyrefly_glean_small"

# Stands in for `pyrefly check --report-glean`: reports every file the
# configuration selects and logs which those were. FAKE_PYREFLY makes it fail
# or hang when it is one of several processes ("parts") or always ("always").
_FAKE = """
import hashlib, json, os, subprocess, sys, time
from pathlib import Path
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

arguments = sys.argv[1:]
if arguments == ["--version"]:
    print("pyrefly {version}")
    sys.exit(0)
config = Path(arguments[arguments.index("--config") + 1])
report = Path(arguments[arguments.index("--report-glean") + 1])
options = tomllib.loads(config.read_text())


def selects(pattern, path):
    if "/**/*" in pattern:
        base, suffix = pattern.split("/**/*")
        return path.startswith(base + "/") and path.endswith(suffix)
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return path == pattern


root = options["search-path"][-1]
files = [
    path
    for path in (os.path.join(d, n) for d, _, names in os.walk(root) for n in names)
    if any(selects(pattern, path) for pattern in options["project-includes"])
    and not any(selects(pattern, path) for pattern in options["project-excludes"])
]
alone = config.name == "pyrefly.toml"
with open(os.environ["FAKE_LOG"], "a") as log:
    relative = sorted(os.path.relpath(path, root) for path in files)
    log.write(json.dumps(dict(alone=alone, files=relative)) + "\\n")
mode = os.environ.get("FAKE_PYREFLY", "")
last = not alone and config.name != "0.toml"
if mode == "fail" and last:
    print("out of memory", file=sys.stderr)
    sys.exit(101)
if mode == "hang":
    child = subprocess.Popen(["sleep", "300"])
    with open(os.environ["FAKE_LOG"] + ".pids", "a") as pids:
        pids.write(f"{{os.getpid()}}\\n{{child.pid}}\\n")
    time.sleep(300)
if mode == "silent" and last:
    sys.exit(1)
report.mkdir(parents=True, exist_ok=True)
for path in files:
    name = hashlib.sha256(path.encode()).hexdigest()
    key = dict(file=dict(key=os.path.realpath(path)))
    facts = [dict(predicate="src.FileLines.1", facts=[dict(key=key)])]
    (report / f"{{name}}.json").write_text(json.dumps(facts))
sys.exit(1)
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    for number in range(6):
        (root / "pkg" / f"m{number}.py").write_text("x = 1\n" * (number + 1))
    return root


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Install the fake pyrefly; returns the runs it logged."""

    script = tmp_path / "fake_pyrefly.py"
    script.write_text(_FAKE.format(version=PYREFLY_VERSION))
    executable = tmp_path / "pyrefly"
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n'
    )
    executable.chmod(0o755)
    log = tmp_path / "runs.jsonl"
    monkeypatch.setenv(PYREFLY_EXECUTABLE_ENV, str(executable))
    monkeypatch.setenv(PYTHON_GRAPH_PROVIDER_ENV, "pyrefly")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv(pyrefly_split.PYREFLY_PROCESSES_ENV, "3")

    def runs():
        return [json.loads(line) for line in log.read_text().splitlines()]

    return runs


def _documents(indexer):
    index = Index()
    index.ParseFromString(indexer.index_file.read_bytes())
    return [document.relative_path for document in index.documents]


ALL = [f"pkg/m{number}.py" for number in range(6)]


# ── which files go where ─────────────────────────────────────────────


def test_files_are_divided_evenly_by_size_and_each_goes_to_one_part():
    sources = [("big.py", 90), ("a.py", 30), ("b.py", 30), ("c.py", 20), ("d.py", 0)]

    parts = pyrefly_split.divide(sources, 2)

    assert parts == [["big.py"], ["a.py", "b.py", "c.py", "d.py"]]
    assert pyrefly_split.divide(reversed(sources), 2) == parts
    assert pyrefly_split.divide(sources[:1], 3) == [["big.py"]]
    assert pyrefly_split.divide([], 3) == []


def test_only_files_that_name_themselves_are_listed(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "build").mkdir()
    for name in ("pkg/a.py", "pkg/b.pyi", "pkg/odd[1].py", "pkg/é.py", "build/c.py"):
        (tmp_path / name).write_text("x = 1\n")
    (tmp_path / "pkg" / "notes.txt").write_text("")
    (tmp_path / "pkg" / "linked.py").symlink_to(tmp_path / "pkg" / "a.py")
    (tmp_path / "linked").symlink_to(tmp_path / "pkg", target_is_directory=True)

    found = pyrefly_split.python_sources(
        tmp_path, tmp_path, lambda path: not path.startswith("build/")
    )

    assert found == [("pkg/a.py", 6), ("pkg/b.pyi", 6)]
    inside = pyrefly_split.python_sources(tmp_path, tmp_path / "pkg", lambda _: True)
    assert inside == found


def test_process_count_follows_size_processors_and_memory(monkeypatch):
    size = pyrefly_split.BYTES_PER_PROCESS
    monkeypatch.delenv(pyrefly_split.PYREFLY_PROCESSES_ENV, raising=False)
    monkeypatch.setattr(pyrefly_split, "_processors", lambda: 64)
    monkeypatch.setattr(pyrefly_split, "_memory", lambda: None)
    assert pyrefly_split.process_count(0) == 1
    assert pyrefly_split.process_count(2 * size - 1) == 1
    assert pyrefly_split.process_count(2 * size) == 2
    assert pyrefly_split.process_count(100 * size) == pyrefly_split.MAX_PROCESSES

    monkeypatch.setattr(pyrefly_split, "_processors", lambda: 3)
    assert pyrefly_split.process_count(100 * size) == 3
    monkeypatch.setattr(
        pyrefly_split, "_memory", lambda: 5 * pyrefly_split.MEMORY_PER_PROCESS
    )
    assert pyrefly_split.process_count(100 * size) == 2
    monkeypatch.setattr(pyrefly_split, "_memory", lambda: 1024)
    assert pyrefly_split.process_count(100 * size) == 1


@pytest.mark.parametrize("value, expected", [("4", 4), ("1", 1), ("0", 1), ("x", 1)])
def test_process_count_comes_from_the_environment(monkeypatch, value, expected):
    monkeypatch.setenv(pyrefly_split.PYREFLY_PROCESSES_ENV, value)
    assert pyrefly_split.process_count(0) == expected


# ── running the parts ────────────────────────────────────────────────


def test_the_parts_together_report_every_file_once(project, fake, tmp_path):
    (project / "pkg" / "odd[1].py").write_text("x = 1\n")
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    assert indexer.generate_index() is True

    assert indexer.index_generation_report["pyrefly_processes"] == 3
    runs = fake()
    assert [run["alone"] for run in runs] == [False] * 3
    files = [path for run in runs for path in run["files"]]
    # The name that reads as a pattern is in no list and still reported.
    assert sorted(files) == sorted([*ALL, "pkg/odd[1].py"])
    assert _documents(indexer) == sorted(files)
    # Only the index is kept.
    left = {path.name for path in (tmp_path / "out").iterdir()}
    assert left == {"index.scip", "pyrefly-symbols.json.gz"}


def test_parts_honour_the_exclusions(project, fake, tmp_path):
    (project / "build").mkdir()
    (project / "build" / "gen.py").write_text("x = 1\n" * 50)
    indexer = SCIPPythonIndexer(
        project, output_dir=tmp_path / "out", exclude_patterns=["build/**"]
    )

    assert indexer.generate_index() is True

    assert indexer.index_generation_report["pyrefly_processes"] == 3
    assert sorted(path for run in fake() for path in run["files"]) == ALL


@pytest.mark.parametrize("mode", ["fail", "silent"])
def test_a_failed_part_leaves_the_project_to_one_process(
    project, fake, tmp_path, monkeypatch, mode
):
    monkeypatch.setenv("FAKE_PYREFLY", mode)
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    assert indexer.generate_index() is True

    assert indexer.index_generation_report["pyrefly_processes"] == 1
    assert fake()[-1] == {"alone": True, "files": ALL}
    assert _documents(indexer) == ALL
    left = {path.name for path in (tmp_path / "out").iterdir()}
    assert left == {"index.scip", "pyrefly-symbols.json.gz", "pyrefly.toml"}


def test_one_process_checks_a_small_project(project, fake, tmp_path, monkeypatch):
    monkeypatch.delenv(pyrefly_split.PYREFLY_PROCESSES_ENV)
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    assert indexer.generate_index() is True

    assert indexer.index_generation_report["pyrefly_processes"] == 1
    assert fake() == [{"alone": True, "files": ALL}]
    assert _documents(indexer) == ALL


def test_one_process_checks_a_pyright_scope(project, fake, tmp_path):
    (project / "pyrightconfig.json").write_text('{"include": ["pkg"]}')
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    assert indexer.generate_index() is True
    assert fake() == [{"alone": True, "files": ALL}]


def test_one_process_checks_a_list_of_files(project, fake, tmp_path):
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")
    listed = ALL[:4]

    assert indexer.generate_index(only_files=listed, replaced_files=listed) is True
    assert fake() == [{"alone": True, "files": listed}]


def test_one_process_checks_a_project_whose_path_reads_as_a_pattern(tmp_path, fake):
    root = tmp_path / "repo[1]"
    root.mkdir()
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_text("x = 1\n")
    indexer = SCIPPythonIndexer(root, output_dir=tmp_path / "out")
    assert indexer._pyrefly_parts(pyrefly_scope(root)) == []


def _wait_until_gone(pids, seconds=5.0):
    """The processes of ``pids`` that are still running after ``seconds``."""

    deadline = time.monotonic() + seconds
    while True:
        running = []
        for pid in pids:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            running.append(pid)
        if not running or time.monotonic() > deadline:
            return running
        time.sleep(0.05)


def _pids(log_of_runs):
    path = Path(f"{log_of_runs}.pids")
    return [int(pid) for pid in path.read_text().split()] if path.exists() else []


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_timeout_kills_every_part_and_is_not_retried(
    project, fake, tmp_path, monkeypatch
):
    monkeypatch.setenv("FAKE_PYREFLY", "hang")
    monkeypatch.setenv(_SCIP_PYTHON_INDEX_TIMEOUT_ENV, "4")
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    started = time.monotonic()
    assert indexer.generate_index() is False

    assert time.monotonic() - started < 30
    assert indexer.index_generation_report["status"] == "failed"
    runs = fake()
    assert runs and not any(run["alone"] for run in runs)
    pids = _pids(os.environ["FAKE_LOG"])
    assert pids and _wait_until_gone(pids) == []
    assert not indexer.index_file.exists()
    assert list((tmp_path / "out").iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_cancellation_kills_every_part(project, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_PYREFLY", "hang")
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")
    log = os.environ["FAKE_LOG"]

    with pytest.raises(CompilationCancelled):
        # Three processes and the child of each.
        with compilation_cancellation(lambda: len(_pids(log)) >= 6):
            indexer.generate_index()

    assert len(_pids(log)) >= 6 and _wait_until_gone(_pids(log)) == []


def test_the_retry_gets_only_the_time_that_is_left(
    project, fake, tmp_path, monkeypatch
):
    from codenib.scip_interface import scip_indexer_python

    monkeypatch.setenv(_SCIP_PYTHON_INDEX_TIMEOUT_ENV, "100")
    now, given = [1000.0], []

    def slow_parts(*args, timeout, **kwargs):
        given.append(timeout)
        now[0] += 70
        raise OSError("no more processes")

    def single(command, *, timeout, **kwargs):
        given.append(timeout)
        raise OSError("stop here")

    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(scip_indexer_python, "time", clock)
    monkeypatch.setattr(scip_indexer_python, "run_compilation_processes", slow_parts)
    monkeypatch.setattr(scip_indexer_python, "_run_checked_with_timeout", single)
    indexer = SCIPPythonIndexer(project, output_dir=tmp_path / "out")

    assert indexer.generate_index() is False
    assert given == [100.0, 30.0]


# ── reading a report made outside the project ────────────────────────


@pytest.mark.parametrize("workers", [1, 2])
def test_whole_paths_are_read_relative_to_the_project(tmp_path, workers):
    report = tmp_path / "report"
    shutil.copytree(FIXTURE, report)

    def absolute(value):
        if isinstance(value, list):
            return [absolute(entry) for entry in value]
        if not isinstance(value, dict):
            return value
        return {
            name: (
                {**entry, "key": f"/work/repo/{entry['key']}"}
                if name == "file"
                and isinstance(entry, dict)
                and isinstance(entry.get("key"), str)
                and entry["key"] in files
                else absolute(entry)
            )
            for name, entry in value.items()
        }

    expected = read_glean_report(FIXTURE, workers=1)
    files = expected.files
    for path in report.glob("*.json"):
        path.write_text(json.dumps(absolute(json.loads(path.read_text()))))

    assert read_glean_report(report, workers=1).files == {
        f"/work/repo/{file}" for file in files
    }
    read = read_glean_report(report, workers=workers, root="/work/repo")
    assert read.files == expected.files
    assert [asdict(found) for found in read.definitions] == [
        asdict(found) for found in expected.definitions
    ]
    assert read.xrefs == expected.xrefs
    assert read.calls == expected.calls
    assert read.aliases == expected.aliases
    # A folder that merely starts with the project's name is outside it.
    other = read_glean_report(report, workers=1, root="/work/rep")
    assert all(file.startswith("/") for file in other.files)


def test_canonical_path_follows_links(tmp_path):
    (tmp_path / "Real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "Real", target_is_directory=True)

    resolved = pyrefly_split.canonical_path(tmp_path / "link")

    assert resolved == os.path.realpath(tmp_path / "Real")
    if sys.platform == "darwin" and (tmp_path / "REAL").exists():
        # pyrefly is told one case and reports the folder's own.
        assert pyrefly_split.canonical_path(tmp_path / "REAL") == resolved


# ── with the real pyrefly ────────────────────────────────────────────


def _installed_pyrefly():
    provider = select_python_graph_provider(environ={})
    return provider.executable if provider.name == "pyrefly" else None


@pytest.mark.skipif(
    _installed_pyrefly() is None,
    reason=f"pyrefly {PYREFLY_VERSION} is not installed",
)
def test_parts_build_the_index_of_one_process(tmp_path, monkeypatch):
    monkeypatch.delenv(PYTHON_GRAPH_PROVIDER_ENV, raising=False)
    monkeypatch.delenv(PYREFLY_EXECUTABLE_ENV, raising=False)
    # Under a hidden directory, as CodeNib's own clones are.
    root = tmp_path / ".codenib" / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "lib" / "shop").mkdir(parents=True)
    for name, text in {
        "pkg/__init__.py": "from .core import Base as Public\n",
        "pkg/core.py": "class Base:\n    def __init__(self):\n        self.size = 1\n\n"
        "    def grow(self, *, by=1):\n        self.size += by\n        return self\n",
        "pkg/cli.py": "import json\n\nfrom pkg import Public\nfrom shop.cart import add\n"
        "\n\nclass Tool(Public):\n    pass\n\n\ndef main():\n    tool = Tool()\n"
        "    add(json.dumps(tool.grow(by=2).size))\n",
        "lib/shop/__init__.py": "",
        "lib/shop/cart.py": "def add(item):\n    return [item]\n",
        "odd[1].py": "from pkg.core import Base\n\nBase().grow(by=3)\n",
        "generate-docs.py": "from pkg.cli import main\n\n\ndef build():\n    main()\n\n\n"
        "build()\n",
    }.items():
        (root / name).write_text(text)

    def build(processes):
        monkeypatch.setenv(pyrefly_split.PYREFLY_PROCESSES_ENV, str(processes))
        indexer = SCIPPythonIndexer(root, output_dir=tmp_path / f"out{processes}")
        assert indexer.generate_index(project_name="repo") is True
        assert indexer.index_generation_report["pyrefly_processes"] == processes
        return indexer

    alone, parts = build(1), build(4)

    assert "odd[1].py" in _documents(alone)
    assert parts.index_file.read_bytes() == alone.index_file.read_bytes()
