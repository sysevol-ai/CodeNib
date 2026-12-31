# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A request that meets an index update between its files and its manifest.

An update rewrites the BM25 files in place and saves the manifest last. A
bundle that had not loaded its views yet then found files its manifest does
not describe, and the Wiki answered 500 until the update was over.
"""

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from codenib.compiler.artifact_fingerprints import bm25_artifact_file_fingerprints
from codenib.compiler.cache_lock import compiler_cache_lock
from codenib.compiler.manifest import IndexEntry, RepoManifest
from codenib.repository_source_selection import RepositorySourceSelection
from codenib.source_fingerprint import RepositoryChangedError, fingerprint_repository
from codenib.web import app as web_app
from codenib.web.config import RepoEntry, load_config, save_registry
from codenib.web.repo_registry import RepoRegistry

_WIKI = "/api/repos/proj/wiki"


class _Project:
    """A small repository, its index on disk, and the registry serving it."""

    def __init__(self, root):
        self.repo = root / "proj"
        self.repo.mkdir()
        self.index = root / "indexes"
        self.manifest_path = self.index / "repo_manifest.json"
        self.add("one")
        self.write_bm25()
        self.save_manifest()
        save_registry(
            str(root / "data" / "qa_registry.json"),
            [
                RepoEntry(
                    instance_id="proj",
                    repo="owner/proj",
                    base_commit="",
                    language="python",
                    repo_dir=str(self.repo),
                    manifest_path=str(self.manifest_path),
                )
            ],
        )

    def add(self, name):
        (self.repo / f"{name}.py").write_text(
            f"def {name}():\n    return 1\n", encoding="utf-8"
        )

    def write_bm25(self):
        """The first half of an update: the files, replaced in place."""

        (self.index / "bm25").mkdir(parents=True, exist_ok=True)
        documents = [
            {
                "page_content": path.read_text(encoding="utf-8"),
                "metadata": {
                    "file": path.name,
                    "name": path.stem,
                    "type": "function",
                    "start_line": 0,
                    "end_line": 1,
                },
            }
            for path in sorted(self.repo.glob("*.py"))
        ]
        (self.index / "bm25" / "documents.json").write_text(
            json.dumps(documents), encoding="utf-8"
        )
        (self.index / "bm25" / "bm25_metadata.json").write_text(
            '{"max_k": 10}', encoding="utf-8"
        )

    def save_manifest(self):
        """The second half: the manifest that describes those files."""

        selection = RepositorySourceSelection()
        source = fingerprint_repository(self.repo, selection=selection)
        entry = IndexEntry(
            index_type="bm25",
            path=str(self.index / "bm25"),
            built_at="2026-12-31T00:00:00Z",
            built_at_epoch=0.0,
            status="fresh",
            config={
                "artifact_file_fingerprints": bm25_artifact_file_fingerprints(
                    self.index / "bm25"
                )
            },
            source_fingerprint=source.value,
            source_selection_digest=selection.digest,
        )
        RepoManifest(
            repo_path=str(self.repo),
            source_fingerprint=source.value,
            source_selection=selection,
            languages=["python"],
            file_count=source.file_count,
            indexes={"bm25": entry},
        ).save(self.manifest_path)


@pytest.fixture
def project(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "data_dir": str(tmp_path / "data"),
                "mode": "sparse",
                "wiki_agent": False,
                # A Claude Code model leaves Ask off: no chat runtime to build.
                "model": "claude-code/default",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CODENIB_DEMO_CONFIG", str(config))
    built = _Project(tmp_path)
    registry = RepoRegistry(load_config())
    registry.load_all()
    built.registry = registry
    for name, value in (
        ("registry", registry),
        ("wiki_builders", {}),
        ("narrator", None),
    ):
        monkeypatch.setattr(web_app.app.state, name, value, raising=False)
    monkeypatch.setattr(web_app, "_REBIND_INTERVAL_SECONDS", 0.0)
    web_app._rebound_at.clear()
    try:
        yield built
    finally:
        registry.close()
        web_app._rebound_at.clear()


def _client():
    return TestClient(web_app.app, raise_server_exceptions=False)


def test_a_pinned_bundle_reports_the_index_that_took_its_place(project):
    with project.registry.pin("proj") as pinned:
        project.add("two")
        project.write_bm25()
        project.save_manifest()

        with pytest.raises(RepositoryChangedError, match="'proj' was replaced"):
            pinned.ensure_views()
        assert pinned.bm25 is None

        project.registry.refresh("proj")
        with project.registry.pin("proj") as fresh:
            assert fresh is not pinned
            files = {doc.metadata["file"] for doc in fresh.bm25.documents}
            assert files == {"one.py", "two.py"}


def test_the_wiki_asks_for_a_retry_until_an_index_update_is_published(project):
    client = _client()
    project.add("two")
    with compiler_cache_lock(project.index):
        project.write_bm25()
        # The manifest is still the earlier one, so a re-read cannot help yet.
        during = [client.get(_WIKI) for _ in range(2)]
        project.save_manifest()
    after = client.get(_WIKI)
    served = client.get(_WIKI)

    for answer in (*during, after):
        assert answer.status_code == 503
        assert answer.headers["retry-after"] == "2"
        assert "Try again" in answer.json()["detail"]
    assert served.status_code == 200
    assert served.json()["pages"]


def test_files_that_no_manifest_describes_still_fail(project):
    # As an update leaves them that was killed before it saved its manifest.
    project.add("two")
    project.write_bm25()
    client = _client()

    assert [client.get(_WIKI).status_code for _ in range(2)] == [500, 500]
    with project.registry.pin("proj") as pinned:
        with pytest.raises(ValueError, match="does not match its manifest"):
            pinned.ensure_views()


def test_damaged_files_still_fail_after_a_refresh(project):
    # The source is unchanged, so a refresh gets as far as the files.
    (project.index / "bm25" / "documents.json").write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="does not match its manifest"):
        project.registry.refresh("proj")
    assert _client().get(_WIKI).status_code == 500


def test_ask_reads_a_replaced_index_again(project):
    # Its path names no repository; the error does.
    project.add("two")
    project.write_bm25()
    project.save_manifest()

    answer = _client().post(
        "/api/chat",
        json={"repo_id": "proj", "messages": [{"role": "user", "content": "two?"}]},
    )

    assert answer.status_code == 503
    with project.registry.pin("proj") as fresh:
        assert len(fresh.bm25.documents) == 2
