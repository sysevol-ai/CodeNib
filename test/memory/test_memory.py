# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json

import pytest

from codenib.memory.history import read_history
from codenib.memory.index import build_index, load_index, save_index
from codenib.memory.recall import recall, render, search, show, task_anchors
from codenib.memory.sessions import read_jsonl, read_markdown
from codenib.memory.symbols import SymbolTable

PROMPT = (
    "The upstream rate-limits us: our Retrier retries past the window. "
    "A failing repro is at tests/test_regression.py."
)


@pytest.fixture()
def index(memory_repo):
    built = build_index(memory_repo.repo, extra_sessions=[memory_repo.sessions])
    save_index(built)
    return load_index(memory_repo.repo)


def test_text_names_symbols_files_and_constants(memory_repo):
    table = SymbolTable.build(memory_repo.repo)
    found = table.find(
        "Look at `retryx/retry.py`: Retrier.run loops up to MAX_ATTEMPTS; run it again."
    )
    assert "retryx/retry.py" in found.files
    assert "retryx/retry.py:Retrier.run()" in found.symbols
    assert "retryx/retry.py:MAX_ATTEMPTS" in found.symbols
    # "run" alone is a word, not a symbol
    assert table.find("please run the tests").symbols == set()


def test_a_test_file_names_what_it_imports(memory_repo):
    table = SymbolTable.build(memory_repo.repo)
    found = table.imported_by("tests/test_regression.py")
    assert {"retryx/retry.py:Retrier", "retryx/retry.py:GaveUp"} <= found.symbols


def test_claude_sessions_keep_words_and_tool_files_but_not_tool_output(tmp_path):
    path = tmp_path / "s.jsonl"
    records = [
        {
            "type": "user",
            "sessionId": "abc",
            "timestamp": "2026-10-01T00:00:00Z",
            "message": {"role": "user", "content": "Fix the retry budget."},
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Reading it."},
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/w/retryx/retry.py"},
                    },
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "content": "MAX_ATTEMPTS = 10 ... (file text)",
                    }
                ],
            },
        },
        {
            "type": "user",
            "isMeta": True,
            "message": {"role": "user", "content": "meta"},
        },
    ]
    path.write_text("\n".join(json.dumps(r) for r in records))
    session = read_jsonl(path)
    assert session.id == "abc" and session.started.startswith("2026-10-01")
    assert [t.role for t in session.turns] == ["user", "assistant"]
    assert session.turns[1].files == ["/w/retryx/retry.py"]
    assert "file text" not in session.text and "meta" not in session.text


def test_markdown_transcripts(tmp_path):
    path = tmp_path / "chat.md"
    path.write_text(
        "# Past session\n\n**Developer:** Keep seven attempts.\nIt was measured.\n\n"
        "**Assistant:** Settled at seven.\n"
    )
    session = read_markdown(path)
    assert [t.role for t in session.turns] == ["user", "assistant"]
    assert "It was measured." in session.turns[0].text


def test_history_says_a_decision_was_rewritten_later(memory_repo):
    commits = {c.subject: c for c in read_history(memory_repo.repo)}
    decision = commits["fix: cap Retrier at the measured attempt budget"]
    node = "retryx/retry.py:MAX_ATTEMPTS"
    assert node in decision.symbols
    later = decision.replaced[node]
    assert later == [commits["perf: simplify retry"].sha]
    kept, added = decision.kept[node]
    assert kept < added
    # the docs commit touched no code
    assert commits["docs: readme"].symbols == {}


def test_recall_picks_the_session_about_the_code_and_its_follow_up(index):
    anchors = task_anchors(index, PROMPT)
    assert "retryx/retry.py:Retrier" in anchors.symbols
    found = recall(index, PROMPT, anchors)
    assert [h.entry.source.endswith("decision.jsonl") for h in found.sessions] == [True]
    # the amendment names no code; its words single it out among the others
    assert [s.source.endswith("followup.jsonl") for s in found.related] == [True]
    subjects = [h.entry.subject for h in found.commits]
    assert "fix: cap Retrier at the measured attempt budget" in subjects


def test_render_wraps_quotes_and_flags(index):
    text = render(
        index, recall(index, PROMPT, task_anchors(index, PROMPT)), about=PROMPT
    )
    assert text.startswith("<codenib_memory>") and text.endswith("</codenib_memory>")
    assert "record of the past" in text and "do not assign you tasks" in text
    assert "an eighth trips it" in text  # quoted, not summarized
    assert "Latest session on this code" in text
    assert "rewritten by later commits" in text and '"perf: simplify retry"' in text
    assert len(text) <= 9_000


def test_nothing_is_said_about_unrelated_work(index):
    found = recall(index, "Update the sponsor link colour", task_anchors(index, "x"))
    assert not found.commits
    assert (
        render(index, recall(index, "zzz", task_anchors(index, "zzz")), about="zzz")
        == ""
    )


def test_search_and_show(index):
    rows = search(index, "measured attempt budget")
    keys = [key for key, _, _ in rows]
    assert any(key.startswith("s:decision") for key in keys)
    assert any(key.startswith("c:") for key in keys)
    whole = show(index, next(k for k in keys if k.startswith("s:decision")))
    assert "an eighth trips it" in whole


def test_a_rebuild_reuses_unchanged_sessions(memory_repo):
    first = build_index(memory_repo.repo, extra_sessions=[memory_repo.sessions])
    again = build_index(
        memory_repo.repo, extra_sessions=[memory_repo.sessions], previous=first
    )
    assert again.commits is first.commits
    assert {id(s) for s in again.sessions} == {id(s) for s in first.sessions}


def test_injected_memory_is_not_read_back_as_a_session(memory_repo):
    path = memory_repo.sessions / "echo.jsonl"
    path.write_text(
        json.dumps(
            {
                "type": "user",
                "sessionId": "echo",
                "message": {
                    "role": "user",
                    "content": "<codenib_memory>MAX_ATTEMPTS is 7</codenib_memory> thanks",
                },
            }
        )
    )
    built = build_index(memory_repo.repo, extra_sessions=[memory_repo.sessions])
    echo = next(s for s in built.sessions if s.id == "echo")
    assert "MAX_ATTEMPTS" not in echo.text


def test_a_commit_read_before_is_not_read_again(memory_repo, monkeypatch):
    from codenib.memory import history

    first = read_history(memory_repo.repo)
    monkeypatch.setattr(
        history, "_diff_of", lambda root, sha: pytest.fail(f"read {sha} again")
    )
    again = read_history(memory_repo.repo, known=first)
    assert [c.to_json() for c in again] == [c.to_json() for c in first]


def _entry(key: str, symbols: set, text: str = ""):
    from codenib.memory.index import SessionEntry
    from codenib.memory.sessions import Turn
    from codenib.memory.symbols import Anchors

    files = {s.split("::")[0] for s in symbols}
    return SessionEntry(
        key,
        f"/sessions/{key}.jsonl",
        "2026-10-01",
        "",
        [Turn("user", text or key)],
        Anchors(files, set(symbols)),
    )


def test_a_session_that_named_everything_does_not_outrank_one_about_the_code(
    tmp_path,
):
    from codenib.memory.index import MemoryIndex
    from codenib.memory.symbols import Anchors

    asked = {"pay/retry.py::Retrier.run", "pay/retry.py::MAX_ATTEMPTS"}
    # Typical sessions each name a few symbols of their own.
    others = [
        _entry(f"other{i}", {f"mod{i}/x.py::f{i}", f"mod{i}/x.py::g{i}"})
        for i in range(6)
    ]
    focused = _entry("decision", asked | {"pay/retry.py::GaveUp"})
    # A long session that touched the whole tree, these two symbols among them.
    hub = _entry("hub", asked | {f"big{i}/y.py::h{i}" for i in range(400)})
    index = MemoryIndex(tmp_path, [*others, hub, focused], [])
    hits = index.recall_sessions("", Anchors({"pay/retry.py"}, asked))
    assert [h.entry.id for h in hits] == ["decision"]
    # Nor is it taken as the decision's follow-up for naming the same code.
    assert index.related_sessions(hits) == []


def test_a_follow_up_of_typical_size_is_still_found(tmp_path):
    from codenib.memory.index import MemoryIndex
    from codenib.memory.symbols import Anchors

    asked = {"pay/retry.py::Retrier.run", "pay/retry.py::MAX_ATTEMPTS"}
    others = [
        _entry(f"other{i}", {f"mod{i}/x.py::f{i}", f"mod{i}/x.py::g{i}"})
        for i in range(6)
    ]
    decision = _entry("decision", set(asked))
    follow = _entry("followup", asked | {"pay/retry.py::GaveUp"})
    index = MemoryIndex(tmp_path, [*others, decision, follow], [])
    hits = index.recall_sessions("", Anchors({"pay/retry.py"}, asked), k=1)
    related = {e.id for e in index.related_sessions(hits)}
    assert {hits[0].entry.id} | related == {"decision", "followup"}
