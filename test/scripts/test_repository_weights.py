# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

import json
import subprocess
import sys

import pytest

from scripts import repository_weights as weights


@pytest.fixture
def repo(tmp_path):
    weights.git(tmp_path, "init", "-q")
    weights.git(tmp_path, "config", "gc.auto", "0")
    return tmp_path


def commit(repo, message):
    weights.git(repo, "add", ".")
    weights.git(
        repo,
        "-c",
        "user.name=Weights",
        "-c",
        "user.email=weights@example.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        message,
    )
    return weights.git(repo, "rev-parse", "HEAD").decode().strip()


def test_views_share_file_coordinates_and_read_only_pinned_spans(repo):
    (repo / "caller.py").write_text("from worker import resolve\nresolve()\n")
    (repo / "worker.py").write_text("def resolve():\n    return 'old'\n")
    rev = commit(repo, "add caller and worker")
    snapshot, _ = weights.compile_snapshot(repo, rev)
    matrices = {view: weights.matrix(snapshot, view) for view in weights.VIEWS}
    axis = matrices["text"]["file_axis"]
    assert all(matrix["file_axis"] == axis for matrix in matrices.values())
    dep = matrices["dependencies"]
    assert dep["columns"] == matrices["history"]["columns"]
    row = dep["rows"][0]
    assert row["target_symbol"] == matrices["symbols"]["rows"][0]["id"]
    assert dep["row_files"]["indices"] == list(range(len(axis)))
    assert {
        dep["files"][axis[index]]: value
        for index, value in zip(dep["indices"], dep["data"], strict=True)
    } == {"caller.py": -1, "worker.py": 1}
    assert matrices["history"]["rows"][0]["commit"] == rev

    result = weights.query_snapshot(
        snapshot, "", ("caller.py",), exclude_paths=("caller.py",)
    )
    (hit,) = result["ranking"]
    assert hit["path"] == "worker.py"
    assert set(hit["evidence"]) == {"history", "dependencies"}
    (anchor,) = hit["locations"]
    (repo / "worker.py").write_text("def resolve():\n    return 'dirty'\n")
    source = weights.read_row(repo, snapshot, anchor["row_id"])
    assert source["source"] == "def resolve():\n    return 'old'"
    assert source["revision"] == rev
    with pytest.raises(ValueError, match="no source anchor"):
        weights.read_row(repo, snapshot, hit["evidence"]["history"])


def test_incremental_relinks_unchanged_importers_and_preserves_other_rows(repo):
    (repo / "caller.py").write_text("from future import resolve\n")
    (repo / "keep.py").write_text("def untouched():\n    pass\n")
    first, _ = weights.compile_snapshot(repo, commit(repo, "without import target"))
    artifact = repo.parent / "first.json.gz"
    weights.save(artifact, first)

    (repo / "future.py").write_text("def resolve():\n    pass\n")
    second_revision = commit(repo, "add import target")
    updated, delta = weights.compile_snapshot(
        repo, second_revision, weights.load(artifact)
    )
    cold, _ = weights.compile_snapshot(repo, second_revision)
    assert json.dumps(updated, sort_keys=True) == json.dumps(cold, sort_keys=True)
    assert delta["recompiled_files"] == ["future.py"]
    assert delta["relinked_files"] == ["caller.py", "future.py"]
    assert len(delta["views"]["dependencies"]["added"]) == 1
    assert delta["views"]["text"]["retained"] == 2

    (repo / "future.py").unlink()
    third_revision = commit(repo, "remove import target")
    removed, delta = weights.compile_snapshot(repo, third_revision, updated)
    assert delta["removed_files"] == ["future.py"]
    assert delta["relinked_files"] == ["caller.py"]
    assert len(delta["views"]["dependencies"]["removed"]) == 1
    assert removed["views"]["dependencies"] == []
    assert (
        weights.file_id("future.py") in weights.matrix(removed, "history")["file_axis"]
    )
    assert weights.load(artifact)["revision"] == first["revision"]


def test_cli_runs_audit_and_uses_exclusions(repo):
    (repo / "a.py").write_text("def first():\n    pass\n")
    commit(repo, "add source")
    (repo / "b.py").write_text("from a import first\n")
    revision = commit(repo, "add caller")
    command = [sys.executable, "-m", "scripts.repository_weights"]
    audit = subprocess.check_output(
        [*command, "audit", repo, revision, "--commits", "1"]
    )
    assert json.loads(audit)["matches_cold"] == 1
    snapshot, _ = weights.compile_snapshot(repo, revision)
    artifact = repo.parent / "current.json.gz"
    weights.save(artifact, snapshot)
    result = subprocess.check_output(
        [
            *command,
            "query",
            artifact,
            "first",
            "--seed-path",
            "a.py",
            "--exclude-path",
            "a.py",
        ]
    )
    assert {item["path"] for item in json.loads(result)["ranking"]} == {"b.py"}
    with pytest.raises(FileExistsError):
        weights.save(artifact, snapshot)
