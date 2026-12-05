# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json

from codenib.work import changes as changes_module
from codenib.work.board import load_board, pages_reached
from codenib.work.git import best_base, parse_worktrees, trunk_refs
from codenib.work.store import WorkStore

from .conftest import edit, git


def _by_label(board):
    return {c.label: c for c in board.checkouts}


def test_parse_worktrees_reads_branch_detached_and_prunable():
    text = (
        "worktree /r\nHEAD aaa\nbranch refs/heads/main\n\n"
        "worktree /w1\nHEAD bbb\ndetached\n\n"
        "worktree /w2\nHEAD ccc\nbranch refs/heads/x/y\n"
        "prunable gitdir file points to non-existent location\n"
    )
    trees = parse_worktrees(text)
    assert [(t.path.name, t.branch, t.main, t.prunable) for t in trees] == [
        ("r", "main", True, False),
        ("w1", "", False, False),
        ("w2", "x/y", False, True),
    ]
    assert trees[1].label == "w1"


def test_overlap_is_the_shared_symbol(repo):
    edit(
        repo.a / "pkg" / "session.py",
        "return adapter.send(request)",
        "return adapter.send(request) or None",
    )
    edit(
        repo.b / "pkg" / "session.py",
        "self.get_adapter(request.url)",
        "self.get_adapter(str(request.url))",
    )
    edit(
        repo.b / "pkg" / "session.py",
        "url.startswith(prefix)",
        "url.lower().startswith(prefix)",
    )

    board = load_board(repo.b)
    checkouts = _by_label(board)
    assert board.here is checkouts["feat-b"]
    assert checkouts["feat-a"].changes.symbols == ["pkg/session.py:Session.send()"]
    assert set(checkouts["feat-b"].changes.symbols) == {
        "pkg/session.py:Session.send()",
        "pkg/session.py:Session.get_adapter()",
    }
    assert not checkouts["main"].busy
    (overlap,) = board.overlaps()
    assert overlap.checkout.label == "feat-a"
    assert overlap.symbols == ["pkg/session.py:Session.send()"]
    assert overlap.files == []


def test_tests_docs_and_codenib_notes_never_make_changes_meet(repo):
    for tree in (repo.a, repo.b):
        edit(tree / "tests" / "test_session.py", "pass", "assert True")
    (repo.a / ".codenib" / "notes").mkdir(parents=True)
    (repo.a / ".codenib" / "notes" / "n.md").write_text("note\n")

    board = load_board(repo.a)
    here = board.here
    assert here.changes.files == ["tests/test_session.py"]
    assert board.overlaps() == []


def test_untracked_files_count_with_their_symbols(repo):
    (repo.a / "pkg" / "extra.py").write_text("def helper():\n    return 1\n")
    board = load_board(repo.a)
    assert board.here.changes.untracked == ["pkg/extra.py"]
    assert "pkg/extra.py:helper()" in board.here.changes.symbols


def test_changes_are_reused_until_the_checkout_moves(repo, monkeypatch):
    edit(repo.a / "pkg" / "session.py", "return times", "return times + 1")
    calls = []
    original = changes_module._compute
    monkeypatch.setattr(
        changes_module, "_compute", lambda *a: calls.append(1) or original(*a)
    )
    load_board(repo.a)
    load_board(repo.a)
    assert len(calls) == 1
    edit(repo.a / "pkg" / "session.py", "return times + 1", "return times + 2")
    load_board(repo.a)
    assert len(calls) == 2


def test_base_is_the_newest_trunk_when_local_main_lags(repo, tmp_path):
    # A remote trunk ahead of the local one: a branch made from the remote must
    # not be charged with the commits between the two.
    remote = tmp_path / "remote.git"
    git(repo.main, "init", "-q", "--bare", str(remote))
    git(repo.main, "remote", "add", "origin", str(remote))
    edit(repo.main / "pkg" / "session.py", "return times", "return times or 0")
    git(repo.main, "commit", "-qam", "ahead")
    git(repo.main, "push", "-q", "origin", "main")
    git(repo.main, "fetch", "-q", "origin")
    git(repo.main, "reset", "-q", "--hard", "HEAD~1")
    newer = repo.worktree("from-remote")
    git(newer, "reset", "-q", "--hard", "origin/main")

    assert trunk_refs(repo.main) == ["main", "origin/main"]
    head = git(newer, "rev-parse", "HEAD").strip()
    assert best_base(repo.main, head, ["main", "origin/main"]) == head
    board = load_board(newer)
    assert not board.here.busy


def test_squash_merged_work_is_not_in_progress(repo):
    edit(repo.a / "pkg" / "session.py", "return times", "return max(0, times)")
    git(repo.a, "commit", "-qam", "clamp")
    git(repo.main, "merge", "--squash", "-q", "feat-a")
    git(repo.main, "commit", "-qm", "squash")
    board = load_board(repo.b)
    feat_a = _by_label(board)["feat-a"]
    assert feat_a.merged and not feat_a.busy


def test_board_json_names_wiki_pages_when_a_wiki_shared_them(repo):
    edit(repo.a / "pkg" / "session.py", "return times", "return times + 1")
    WorkStore(repo.main / ".git").save_pages(
        [
            {
                "id": "retry",
                "title": "Retry",
                "citations": [
                    {"file": "pkg/session.py", "start_line": 14, "end_line": 15}
                ],
            },
            {
                "id": "send",
                "title": "Sending",
                "citations": [
                    {"file": "pkg/session.py", "start_line": 2, "end_line": 4}
                ],
            },
            {
                "id": "whole",
                "title": "Whole",
                "citations": [
                    {
                        "file": "pkg/session.py",
                        "start_line": 1,
                        "end_line": 15,
                        "type": "file",
                    }
                ],
            },
        ]
    )
    data = load_board(repo.a).to_json()
    assert data["wiki_pages"] is True
    (feat_a,) = [c for c in data["checkouts"] if c["label"] == "feat-a"]
    assert [p["id"] for p in feat_a["pages"]] == ["retry"]
    json.dumps(data)


def test_pages_reached_skips_whole_file_citations():
    pages = [
        {
            "id": "p",
            "title": "P",
            "citations": [{"file": "a.py", "start_line": 5, "end_line": 9}],
        },
        {
            "id": "h",
            "title": "H",
            "citations": [
                {"file": "a.py", "start_line": 1, "end_line": 99, "type": "header"}
            ],
        },
    ]
    assert [p["id"] for p in pages_reached(pages, {"a.py": [[9, 12]]})] == ["p"]
    assert pages_reached(pages, {"a.py": [[10, 12]]}) == []
