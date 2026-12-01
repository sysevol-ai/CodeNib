# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A project's GitHub Wiki as documents, fetched from a local bare repository."""

from __future__ import annotations

import subprocess
from pathlib import Path

from codenib.wiki.github_wiki import GithubWikiSource, sync_wiki, wiki_docs, wiki_remote
from codenib.wiki.repo_docs import doc_page


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "maintenance.auto=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _wiki_remote(tmp_path: Path) -> tuple[Path, Path]:
    """A bare wiki repository, and the working copy that fills it."""

    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q")
    (work / "Home.md").write_text(
        "Welcome. See [[Usage Guide]] and `widget/core.py`.\n"
    )
    (work / "Usage-Guide.md").write_text("# Usage\n\nRun it.\n")
    (work / "Zeta.md").write_text("# Zeta\n")
    (work / "_Sidebar.md").write_text("* [[Usage Guide]]\n* [[Home]]\n")
    _git(work, "add", ".")
    _git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "wiki")
    bare = tmp_path / "widget.wiki.git"
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    return work, bare


def test_remote_url_comes_from_the_repository_slug() -> None:
    assert wiki_remote("acme/widget") == "https://github.com/acme/widget.wiki.git"
    assert wiki_remote("acme/widget.git") == "https://github.com/acme/widget.wiki.git"
    assert wiki_remote("not a slug") is None and wiki_remote("") is None


def test_a_fetched_wiki_becomes_documents_with_its_commit(tmp_path: Path) -> None:
    work, bare = _wiki_remote(tmp_path)
    clone = tmp_path / "state" / "github_wiki" / "widget"

    commit = sync_wiki(clone, str(bare))

    assert commit == _git(work, "rev-parse", "HEAD")
    docs = wiki_docs(clone)
    assert [(d.id, d.title, d.path) for d in docs] == [
        ("doc--wiki--home", "Home", "Home.md"),
        ("doc--wiki--usage-guide", "Usage", "Usage-Guide.md"),
        ("doc--wiki--zeta", "Zeta", "Zeta.md"),
    ]
    assert {d.source for d in docs} == {"github_wiki"}
    assert docs[0].to_json()["commit"] == commit

    page = doc_page(tmp_path / "repo", "doc--wiki--home", docs)
    assert "[Usage Guide](?p=doc--wiki--usage-guide)" in page["markdown"]
    assert page["generation"]["source"] == "github_wiki"
    assert page["generation"]["commit"] == commit

    (work / "Zeta.md").write_text("# Zeta again\n")
    _git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "edit")
    _git(work, "push", "-q", str(bare), "HEAD")
    assert sync_wiki(clone, str(bare)) == _git(work, "rev-parse", "HEAD")


def test_a_missing_wiki_is_skipped_quietly(tmp_path: Path) -> None:
    clone = tmp_path / "clone"

    assert sync_wiki(clone, str(tmp_path / "nowhere.wiki.git")) is None
    assert not clone.exists() and wiki_docs(clone) == []


def test_the_source_fetches_in_the_background_at_most_once_an_hour(
    tmp_path: Path,
) -> None:
    _work, bare = _wiki_remote(tmp_path)
    source = GithubWikiSource(clone=tmp_path / "clone", url=str(bare), fetch=True)

    source.refresh(wait=True)
    assert [d.path for d in source.docs()][:1] == ["Home.md"]
    first = source._thread
    source.refresh()
    assert source._thread is first

    local = GithubWikiSource(clone=tmp_path / "clone")
    local.refresh()
    assert local._thread is None and len(local.docs()) == 3
