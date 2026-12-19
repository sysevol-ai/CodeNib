# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The fused file list and the rule that says when no search is needed."""

from types import SimpleNamespace

import pytest

from codenib.code_chunker import CodeChunk
from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer
from codenib.locate import (
    Span,
    build_prompt,
    fuse_files,
    is_candidate,
    locate,
    views_agree,
)

# The three lists of the issue "Explorer row selection does not switch the
# active editor": no view has the right file first, all have it near the top.
LISTS = {
    "lexical": ["columns.go", "sidebar.go", "filedrop.go"],
    "dense": ["scm.go", "diffview.go", "sidebar.go"],
    "history": ["main.go", "sidebar.go", "git.go"],
}


def test_views_agree_on_a_file_that_none_of_them_ranks_first():
    fused = fuse_files(LISTS)

    assert fused[0] == "sidebar.go"
    assert views_agree(LISTS, fused)


@pytest.mark.parametrize("view", sorted(LISTS))
def test_one_view_that_misses_the_file_is_enough_to_disagree(view):
    lists = {**LISTS, view: ["a.go", "b.go", "c.go", "sidebar.go"]}
    fused = ["sidebar.go"]

    assert not views_agree(lists, fused)
    assert views_agree(lists, fused, depth=4)


@pytest.mark.parametrize("view", sorted(LISTS))
def test_a_missing_view_is_never_agreement(view):
    lists = {name: files for name, files in LISTS.items() if name != view}

    assert not views_agree(lists, ["sidebar.go"])
    assert not views_agree({**lists, view: []}, ["sidebar.go"])


def test_no_files_is_never_agreement():
    assert fuse_files({}) == []
    assert not views_agree({}, [])


def test_the_dense_view_counts_twice_and_equal_scores_follow_the_path():
    assert fuse_files({"lexical": ["b"], "dense": ["a"]}) == ["a", "b"]
    assert fuse_files({"lexical": ["b"], "history": ["a"]}) == ["a", "b"]
    with pytest.raises(ValueError, match="unknown views"):
        fuse_files({"graph": ["a"]})


@pytest.mark.parametrize(
    ("path", "candidate"),
    [
        ("sidebar.go", True),
        ("src/contest.py", True),
        ("src/latest/index.ts", True),
        ("sidebar_test.go", False),
        ("src/a.spec.tsx", False),
        ("tests/helper.rs", False),
        ("src/agent/tests.rs", False),
        ("ios/Tests/run.py", False),
        ("docs/conf.py", False),
        ("web/next.config.mjs", False),
        ("types/api.d.ts", False),
        ("", False),
    ],
)
def test_candidates_are_source_files_a_fix_may_change(path, candidate):
    assert is_candidate(path) is candidate


class _Lexical:
    def rank_files(self, query, *, keep, top_k):
        return {name: (4, 9, "f") for name in LISTS["lexical"]}

    def first_chunks(self):
        names = {name for names in LISTS.values() for name in names}
        rows = {name: (4, 9, "f") for name in names}
        return {**rows, "main.go": (0, 2, "main"), "sidebar_test.go": (0, 1, "")}


class _Dense:
    def search(self, query, top_k, *, level):
        hits = ["sidebar_test.go", "scm.go", "scm.go", "diffview.go", "sidebar.go"]
        return [
            SimpleNamespace(file=name, start_line=at, end_line=at + 2, node_name="g")
            for at, name in enumerate(hits)
        ]


class _History:
    def rank_files(self, query, files, *, top_k):
        self.files = files
        return LISTS["history"]


def test_locate_reports_the_rank_in_every_view_and_one_based_lines():
    history = _History()
    result = locate("issue", lexical=_Lexical(), dense=_Dense(), history=history)

    assert result.agree
    first = result.files[0]
    assert first.file == "sidebar.go"
    assert dict(first.ranks) == {"lexical": 2, "dense": 3, "history": 2}
    assert first.span == Span(5, 7, "g")  # the dense chunk, counted from 1
    only_history = next(row for row in result.files if row.file == "main.go")
    assert only_history.span == Span(1, 3, "main")  # its first chunk
    assert "sidebar_test.go" not in {row.file for row in result.files}
    assert history.files == {name for names in LISTS.values() for name in names}


def test_locate_without_a_dense_view_still_ranks_but_never_agrees():
    result = locate("issue", lexical=_Lexical(), history=_History(), top_k=2)

    assert result.files[0].file == "sidebar.go"
    assert len(result.files) == 2
    assert result.views == ("lexical", "history")
    assert not result.agree


def test_the_keyword_index_ranks_files_by_their_best_chunk():
    def chunk(file, name, line, text):
        return CodeChunk(
            content=text,
            start_line=line,
            end_line=line + 2,
            chunk_type="function",
            name=name,
            file=file,
            node_id=f"{file}:{name}()",
        )

    index = BM25CodeIndexer(
        chunks=[
            chunk("sidebar.go", "draw", 1, "paint the panel"),
            chunk("sidebar.go", "pick", 8, "explorer selection explorer"),
            chunk("sidebar_test.go", "check", 3, "explorer selection explorer"),
            chunk("main.go", "run", 0, "selection of a command among many others"),
            chunk("git.go", "log", 0, "nothing in common"),
        ],
        max_k=1,
    )

    files = index.rank_files("explorer selection", keep=is_candidate)

    assert list(files) == ["sidebar.go", "main.go"]
    assert files["sidebar.go"] == (8, 10, "pick")
    assert index.first_chunks() == {
        "sidebar.go": (1, 3, "draw"),
        "sidebar_test.go": (3, 5, "check"),
        "main.go": (0, 2, "run"),
        "git.go": (0, 2, "log"),
    }


@pytest.mark.parametrize("others", [1, 2])
def test_a_shared_word_counts_whatever_its_score(others):
    # In an index this small a word can weigh nothing, or less than nothing.
    index = BM25CodeIndexer(
        chunks=[
            CodeChunk(
                content=text,
                start_line=0,
                end_line=1,
                chunk_type="function",
                name="f",
                file=file,
                node_id=f"{file}:f()",
            )
            for file, text in [
                ("a.go", "explorer selection"),
                *((f"b{at}.go", "explorer") for at in range(others)),
            ]
        ],
        max_k=1,
    )

    assert list(index.rank_files("selection", keep=is_candidate)) == ["a.go"]
    assert len(index.rank_files("explorer", keep=is_candidate)) == 1 + others
    assert index.rank_files("absent", keep=is_candidate) == {}


def _read(name):
    return "\n".join(f"{name} line {at}" if at % 2 else "" for at in range(1, 40))


def test_when_the_views_agree_the_prompt_asks_for_an_answer_from_the_list():
    location = locate("issue", lexical=_Lexical(), dense=_Dense(), history=_History())
    prompt = build_prompt("Row selection is broken", location, _read)

    assert "<issue>\nRow selection is broken\n</issue>" in prompt
    assert "You cannot open or search the repository" in prompt
    assert (
        "- sidebar.go:5-7 (lexical #2, dense #3, history #2)\n"
        "    | sidebar.go line 5\n"
        "    | sidebar.go line 7\n"
    ) in prompt
    assert prompt.endswith("at most 5 repository-relative paths, most certain first.")


def test_otherwise_the_prompt_asks_for_a_search_and_reads_no_source():
    location = locate("issue", lexical=_Lexical(), history=_History())

    def unread(name):
        raise AssertionError(name)

    prompt = build_prompt("Row selection is broken", location, unread)

    assert "Use it together with your own search" in prompt
    assert "\n1. sidebar.go:5-10 (f)\n" in prompt
    assert "cannot open or search" not in prompt


def test_a_long_issue_is_cut_and_a_long_line_too():
    location = locate("issue", lexical=_Lexical(), dense=_Dense(), history=_History())
    prompt = build_prompt("x" * 30_000, location, lambda name: "y" * 500)

    assert "x" * 24_000 + "\n</issue>" in prompt
    assert "x" * 24_001 not in prompt
    assert "y" * 121 not in prompt
