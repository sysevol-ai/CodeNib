# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from codenib.annotations.model import AnnotationStore
from codenib.work.board import load_board
from codenib.work.store import WorkStore

from .conftest import edit, git

PAGES = [
    {
        "id": "retry",
        "title": "Retry",
        "citations": [{"file": "pkg/session.py", "start_line": 14, "end_line": 15}],
    },
    {
        "id": "send",
        "title": "Sending",
        "citations": [{"file": "pkg/session.py", "start_line": 2, "end_line": 4}],
    },
]


def _work(repo, tree, intent="Clamp retry counts at zero"):
    edit(tree / "pkg" / "session.py", "return times", "return max(0, times)")
    git(tree, "commit", "-qam", "clamp")
    board = load_board(tree)  # sees the committed work
    board.store.update_checkout(tree, intent=intent, intent_source="note")


def test_a_merged_branch_is_recorded_and_annotates_the_pages_it_reaches(repo):
    store = WorkStore(repo.main / ".git")
    store.save_pages(PAGES)
    _work(repo, repo.a)
    git(repo.main, "merge", "-q", "--no-ff", "feat-a", "-m", "merge a")
    git(repo.main, "worktree", "remove", str(repo.a))

    board = load_board(repo.b)
    (record,) = store.merged()
    assert record["label"] == "feat-a"
    assert record["intent"] == "Clamp retry counts at zero"
    assert record["symbols"] == ["pkg/session.py:retry()"]
    assert [p["id"] for p in record["pages"]] == ["retry"]
    assert store.checkout(repo.a) is None

    (note,) = AnnotationStore(repo.main).list()
    assert note.kind == "summary" and note.author == "agent" and note.status == "open"
    assert note.page == "retry"
    assert "Merged `feat-a`" in note.text and "Clamp retry counts" in note.text
    assert note.extra["work"]["branch"] == "feat-a"

    # Seen once, written once.
    load_board(repo.b)
    assert len(store.merged()) == 1
    assert len(AnnotationStore(repo.main).list()) == 1
    assert board.trunk == ["main"]


def test_a_squash_merge_counts_and_the_worktree_starts_fresh(repo):
    store = WorkStore(repo.main / ".git")
    _work(repo, repo.a)
    git(repo.main, "merge", "--squash", "-q", "feat-a")
    git(repo.main, "commit", "-qm", "squash a")

    load_board(repo.a)
    (record,) = store.merged()
    assert record["symbols"] == ["pkg/session.py:retry()"]
    entry = store.checkout(repo.a)
    assert entry["merged_head"] == record["head"]
    assert not entry.get("intent")
    # Without a Wiki's pages nothing is annotated.
    assert AnnotationStore(repo.main).list() == []


def test_a_worktree_removed_without_merging_is_forgotten(repo):
    store = WorkStore(repo.main / ".git")
    _work(repo, repo.a)
    git(repo.main, "worktree", "remove", "--force", str(repo.a))
    load_board(repo.b)
    assert store.merged() == []
    assert store.checkout(repo.a) is None


def test_uncommitted_work_is_never_reported_as_merged(repo):
    store = WorkStore(repo.main / ".git")
    edit(repo.a / "pkg" / "session.py", "return times", "return max(0, times)")
    load_board(repo.a)  # seen only as uncommitted
    edit(
        repo.main / "pkg" / "session.py",
        "return adapter.send(request)",
        "return adapter.send(request) or 1",
    )
    git(repo.main, "commit", "-qam", "trunk moves")
    git(repo.a, "checkout", "-q", "--", ".")
    git(repo.a, "reset", "-q", "--hard", "main")  # reset to the trunk is not a merge
    load_board(repo.a)
    assert store.merged() == []
