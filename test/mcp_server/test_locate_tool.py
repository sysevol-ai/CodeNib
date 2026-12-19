# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib locate`` and the ``locate_files`` tool on a real small index."""

import asyncio
import io
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from codenib import cli
from codenib.index import history
from codenib.mcp import server
from codenib.mcp.local_context import open_local_context
from codenib.mcp.tools.locate import HISTORY_FILENAME, locate_files_impl
from codenib.paths import repo_index_dir

ISSUE = "Explorer row selection does not switch the active editor"
SIDEBAR = """\
def draw(panel):
    return panel


def pick_explorer_row(row):
    selection = row.explorer

    return selection.editor
"""


def _git(root, *arguments):
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
        cwd=root,
        env=environment,
        check=True,
        capture_output=True,
    )


def _commit(root, message, **files):
    for name, text in files.items():
        (root / f"{name}.py").write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _index(root):
    manifest, failed = cli.index_repository(root, languages=["python"], views=["bm25"])
    assert not failed
    return manifest


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _commit(root, "Print the version", version="def show():\n    return 1\n")
    _commit(root, "Open the editor on explorer selection", sidebar=SIDEBAR)
    _index(root)
    return root


@pytest.fixture
def manifest_path(repository):
    return repo_index_dir(repository) / "repo_manifest.json"


class _Dense:
    """An embedding index that puts one file first."""

    def __init__(self, *files):
        self.files = files

    def search(self, query, top_k, *, level):
        return [
            SimpleNamespace(
                file=name, start_line=4, end_line=7, node_name="pick_explorer_row"
            )
            for name in self.files
        ]


def _locate(manifest_path, dense=None):
    with open_local_context(manifest_path, views=("bm25",)) as context:
        context.vector = dense
        try:
            return locate_files_impl(context, ISSUE)
        finally:
            context.vector = None


def test_agreement_returns_lines_to_choose_from(manifest_path):
    result = _locate(manifest_path, _Dense("sidebar.py"))

    assert result["agree"] is True
    assert result["missing_views"] == []
    assert "without searching first" in result["next_step"]
    assert result["files"][0] == {
        "file": "sidebar.py",
        "start_line": 5,
        "end_line": 8,
        "symbol": "pick_explorer_row",
        "ranks": {"lexical": 1, "dense": 1, "history": 1},
        "lines": [
            "def pick_explorer_row(row):",
            "    selection = row.explorer",
            "    return selection.editor",
        ],
    }


def test_disagreement_returns_places_only(manifest_path):
    other = ("a.py", "b.py", "c.py")
    dense = _Dense("version.py", *other, "sidebar.py")
    result = _locate(manifest_path, dense)

    assert result["agree"] is False
    assert "Search as usual" in result["next_step"]
    assert all("lines" not in row for row in result["files"])


def test_the_command_prints_the_list_and_a_prompt(repository, capsys):
    arguments = ["locate", str(repository), ISSUE]
    assert cli.run(arguments) == 0

    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result["agree"] is False
    assert result["missing_views"] == ["dense"]
    assert "No dense view" in output.err
    assert result["files"][0]["file"] == "sidebar.py"
    assert f"<issue>\n{ISSUE}\n</issue>" in result["prompt"]
    assert "1. sidebar.py:" in result["prompt"]


def test_the_command_reads_the_issue_from_a_file_or_stdin(
    repository, tmp_path, capsys, monkeypatch
):
    (tmp_path / "issue.md").write_text(ISSUE)
    monkeypatch.setattr("sys.stdin", io.StringIO(ISSUE))
    results = []
    for source in (str(tmp_path / "issue.md"), "-"):
        cli.run(["locate", str(repository), "--issue-file", source])
        results.append(json.loads(capsys.readouterr().out))

    assert results[0] == results[1]
    assert results[0]["files"][0]["file"] == "sidebar.py"


@pytest.mark.parametrize("extra", ([], [ISSUE, "--issue-file", "-"], [" "]))
def test_the_command_needs_exactly_one_issue(repository, extra, capsys):
    assert cli.run(["locate", str(repository), *extra]) == 2
    assert "issue" in capsys.readouterr().err


def test_changed_source_is_refused_with_the_way_to_update(repository, capsys):
    (repository / "sidebar.py").write_text("def pick():\n    return 2\n")

    assert cli.run(["locate", str(repository), ISSUE]) == 2
    error = capsys.readouterr().err
    assert "has changed since it was indexed" in error
    assert "codenib index" in error


def test_commits_are_read_once_and_then_only_new_ones(
    repository, manifest_path, monkeypatch
):
    read = []
    original = history._read_rows

    def counted(root, commits):
        read.append(len(commits))
        return original(root, commits)

    monkeypatch.setattr(history, "_read_rows", counted)
    _locate(manifest_path)
    assert (manifest_path.parent / HISTORY_FILENAME).is_file()
    _locate(manifest_path)
    _commit(repository, "Print more", version="def show():\n    return 2\n")
    _index(repository)
    _locate(manifest_path)

    assert read == [2, 1]


def test_without_git_there_is_no_history_and_no_agreement(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    root = tmp_path / "plain"
    root.mkdir()
    (root / "sidebar.py").write_text(SIDEBAR)
    _index(root)
    result = _locate(repo_index_dir(root) / "repo_manifest.json", _Dense("sidebar.py"))

    assert result["agree"] is False
    assert result["missing_views"] == ["history"]
    assert result["files"][0]["file"] == "sidebar.py"


def test_the_tool_accepts_the_text_of_one_issue():
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    schema = tools["locate_files"].input_schema["properties"]

    assert set(schema) == {"issue"}
    assert schema["issue"]["minLength"] == 1
    assert schema["issue"]["maxLength"] == 24_000
