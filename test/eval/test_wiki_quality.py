from codenib.eval.wiki_quality import (
    is_record,
    is_source,
    is_test,
    score_page,
    score_wiki,
)

SOURCE = {
    "pkg/fetch.py": "import os\n\n\ndef fetch(url):\n    data = get(url)\n    return data\n",
}


def read(path):
    return SOURCE.get(path)


def page(markdown, items):
    return {
        "id": "p",
        "title": "P",
        "markdown": markdown,
        "evidence": {"items": items},
        "generation": {"mode": "generated", "metrics": {"total_ms": 1000}},
    }


ITEM = {
    "id": "E1",
    "file": "pkg/fetch.py",
    "start_line": 4,
    "end_line": 6,
    "symbol": "pkg/fetch.py:fetch()",
    "kind": "function",
}


def test_a_code_block_that_is_not_the_files_code_is_counted():
    md = (
        "# P\n\nFetching reads one URL and returns its body to the caller. "
        "[E1](#evidence-E1)\n\n"
        "```python at=4,6 cite=E1\ndef fetch(url):\n    data = get(url)\n    retry(3)\n```\n"
    )
    s = score_page(page(md, [ITEM]), read)
    assert s.fences == 1
    assert s.fence_lines == 3
    assert s.fence_lines_unmatched == 1


def test_evidence_past_the_file_or_without_its_symbol_is_counted():
    items = [
        {**ITEM, "id": "E1"},
        {**ITEM, "id": "E2", "start_line": 40, "end_line": 50},
        {
            **ITEM,
            "id": "E3",
            "start_line": 1,
            "end_line": 2,
            "symbol": "pkg/fetch.py:parse()",
        },
        {**ITEM, "id": "E4", "symbol": "pkg/fetch.py", "kind": "module"},
    ]
    s = score_page(
        page(
            "# P\n\nFetching reads one URL for the caller. [E1](#evidence-E1)\n", items
        ),
        read,
    )
    assert s.evidence == 4
    assert s.evidence_broken == 1
    assert s.evidence_symbol_missing == 1


def test_citations_closing_a_paragraph_cover_it_and_repeats_are_found():
    md = (
        "# P\n\nThe fetcher reads one remote URL and returns the body to its caller. "
        "The fetcher reads one remote URL and returns the body to the caller. "
        "[E1](#evidence-E1)\n\n"
        "A paragraph with no citation at all says something here.\n"
    )
    s = score_page(page(md, [ITEM]), read)
    assert s.paragraphs == 2
    assert s.uncited_paragraphs == 1
    assert s.repeated_sentences == 1


def test_paths_are_sorted_into_code_tests_and_records():
    assert (
        is_test("tests/test_x.py")
        and is_test("pkg/a_test.go")
        and is_test("web/a.spec.ts")
    )
    assert is_record("docs/archive/plan.md") and is_record("notes/2026-03-01-study.md")
    assert is_source("pkg/fetch.py") and not is_source("tests/test_fetch.py")
    assert not is_source("README.md")


def test_the_score_rises_when_problems_go():
    good = page(
        "# P\n\nFetching reads one URL and returns its body. [E1](#evidence-E1)\n",
        [ITEM],
    )
    bad = page(
        "# P\n\nFetching reads one URL. [E1](#evidence-E1)\n\n"
        "```python cite=E1\ninvented()\nmore_invented()\n```\n",
        [{**ITEM, "file": "tests/test_fetch.py"}],
    )
    files = [{"path": "pkg/fetch.py", "cited_by": [{"page": "p"}]}]
    assert (
        score_wiki("r", [good], files, read).score
        > score_wiki("r", [bad], files, read).score
    )


def test_a_wiki_with_nothing_written_scores_zero():
    files = [{"path": "pkg/a.py", "cited_by": []}]
    pages = [{"id": "overview", "title": "Overview", "markdown": ""}]

    result = score_wiki("owner/repo", pages, files, lambda _path: None)

    assert result.written == 0
    assert result.score == 0.0
    assert set(result.parts.values()) == {0.0}
