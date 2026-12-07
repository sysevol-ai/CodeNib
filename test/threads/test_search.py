# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The catalog of every thread, and search over it by words and meaning."""

import asyncio
import json

import numpy as np
import pytest

from codenib.cli import run
from codenib.threads.catalog import Catalog, CatalogEntry, entry_from_item
from codenib.threads.log_store import ThreadStore
from codenib.threads.search import ThreadSearch, render_hits, tokens

REPO = "acme/widget"
USER = {"login": "ann", "type": "User"}


def _item(number, title, updated, *, body="", state="closed", pull=None, **extra):
    item = {"number": number, "title": title, "body": body, "state": state,
            "user": USER, "created_at": f"2026-01-{number:02d}T00:00:00Z",
            "updated_at": updated, "closed_at": "", "labels": [], **extra}  # fmt: skip
    if pull is not None:
        item["pull_request"] = pull
    return item


LISTING = [
    _item(7, "Crash on empty config", "2026-01-07T00:00:00Z",
          body="It crashes in `parse_config`.<!-- template -->",
          labels=[{"name": "bug"}], state_reason="completed"),
    _item(9, "Handle empty config", "2026-01-09T00:00:00Z", body="Fixes #7",
          pull={"merged_at": "2026-01-10T00:00:00Z"}),
    _item(12, "Parser panics when the settings file is blank",
          "2026-01-12T00:00:00Z", state="open"),
    _item(13, "Document the release process", "2026-01-13T00:00:00Z"),
]  # fmt: skip


class ConceptEmbedder:
    """Puts texts that share a concept, in any words, on the same axis."""

    name = "test/concepts"
    concepts = (("crash", "panic"), ("config", "settings"), ("release", "document"))

    def __init__(self):
        self.embedded = 0

    def _vector(self, text):
        low = text.lower()
        vector = np.array(
            [float(any(w in low for w in words)) for words in self.concepts] + [0.1]
        )
        return vector / np.linalg.norm(vector)

    def documents(self, texts):
        self.embedded += len(texts)
        return np.stack([self._vector(t) for t in texts])

    def query(self, text, prompt):
        assert prompt.startswith("Instruct: ")
        return self._vector(text)


def _catalog(tmp_path):
    catalog = Catalog(ThreadStore(REPO, tmp_path))
    catalog.add([entry_from_item(item) for item in LISTING])
    return catalog


def test_a_listing_item_becomes_a_catalog_record():
    issue, pull = entry_from_item(LISTING[0]), entry_from_item(LISTING[1])
    assert issue.body == "It crashes in `parse_config`." and issue.labels == ["bug"]
    assert not issue.is_pr and issue.closes == [] and issue.state == "closed"
    assert pull.is_pr and pull.state == "merged" and pull.closes == [7]
    assert CatalogEntry.from_json({**issue.to_json(), "added_later": 1}) == issue
    assert "parse_config" in tokens("see parse_config") and "parse" in tokens(
        "ParseConfig"
    )


def test_catalog_sync_lists_every_thread_then_only_changes(github, tmp_path):
    from codenib.threads.catalog import sync_catalog
    from codenib.threads.github_source import connect

    github.listing = [dict(item) for item in LISTING]
    store = ThreadStore(REPO, tmp_path)
    assert sync_catalog(connect(), store) == 4
    catalog = Catalog(store)
    assert catalog.cursor() == "2026-01-13T00:00:00Z"
    assert [pull.number for pull in catalog.fixed_by(7)] == [9]

    github.listing[2] = {**github.listing[2], "title": "Parser panics on a blank file",
                         "updated_at": "2026-02-01T00:00:00Z"}  # fmt: skip
    # The thread updated at the cursor's own second is listed again, not rewritten.
    assert sync_catalog(connect(), store) == 1
    assert github.listed_since == [None, "2026-01-13T00:00:00Z"]
    assert catalog.entries()[12].title == "Parser panics on a blank file"
    assert len(catalog.path.read_text().splitlines()) == 5


def test_meaning_finds_a_report_in_other_words_and_names_its_fix(tmp_path):
    catalog = _catalog(tmp_path)
    by_words = ThreadSearch(catalog).search(like=12)
    assert 7 not in [hit.entry.number for hit in by_words]

    hits = ThreadSearch(catalog, ConceptEmbedder()).search(like=12)
    first = hits[0]
    assert first.entry.number == 7 and first.meaning_rank == 1
    assert first.words_rank is None and [p.number for p in first.fixed_by] == [9]
    assert 12 not in [hit.entry.number for hit in hits]  # never itself

    words = ThreadSearch(catalog).search("empty config", kind="all")
    assert [hit.entry.number for hit in words][:2] in ([7, 9], [9, 7])


def test_filters_keep_kind_state_and_time(tmp_path):
    search = ThreadSearch(_catalog(tmp_path), ConceptEmbedder())
    assert {h.entry.number for h in search.search("config", kind="pr")} == {9}
    assert {h.entry.number for h in search.search("config", state="open")} == {12}
    closed = {h.entry.number for h in search.search("config panics", state="closed")}
    assert 12 not in closed and 7 in closed
    early = search.search("config", before="2026-01-08T00:00:00Z", kind="all")
    assert {h.entry.number for h in early} == {7}
    with pytest.raises(KeyError):
        search.search(like=99)
    with pytest.raises(ValueError):
        search.search("   ")


def test_vectors_are_kept_and_only_changes_embedded_again(tmp_path):
    catalog = _catalog(tmp_path)
    embedder = ConceptEmbedder()
    ThreadSearch(catalog, embedder).search("crash")
    assert embedder.embedded == 4
    ThreadSearch(catalog, embedder).search("crash")
    assert embedder.embedded == 4  # read back from disk
    changed = entry_from_item({**LISTING[3], "title": "Document the crash triage"})
    catalog.add([changed])
    hits = ThreadSearch(catalog, embedder).search("crash", kind="all")
    assert embedder.embedded == 5 and 13 in {h.entry.number for h in hits}


def test_render_names_state_fix_and_files(tmp_path):
    catalog = _catalog(tmp_path)
    catalog.save_pull_files(9, ["src/config.py", "tests/test_config.py"])
    hits = ThreadSearch(catalog, ConceptEmbedder()).search(like=12, limit=2)
    text = render_hits(catalog, hits, heading="Threads like #12")
    assert "- #7 (issue, closed, 2026-01-07) Crash on empty config" in text
    assert "  fixed by #9, merged 2026-01-10: src/config.py, tests/test_config.py" in (
        text
    )
    assert text.endswith("Matched by wording and meaning, not judged: read a "
                         "thread before relying on it.")  # fmt: skip
    assert render_hits(catalog, [], heading="H").endswith("No matching threads.")


def test_cli_syncs_the_catalog_then_searches(github, tmp_path, capsys):
    github.listing = [dict(item) for item in LISTING]
    store = tmp_path / "store"

    def call(*args):
        capsys.readouterr()
        status = run(["threads", *args, "--repo", REPO, "--store", str(store)])
        out = capsys.readouterr()
        assert status == 0, out.err
        return out.out, out.err

    out, err = call("search", "empty", "config", "--words-only")
    assert "catalog: 4 threads added or changed" in err
    assert out.startswith("Threads matching 'empty config' in acme/widget")
    assert "  fixed by #9, merged 2026-01-10: src/config.py" in out

    payload = json.loads(call("search", "--like", "7", "--words-only", "--json",
                              "--offline", "--kind", "all")[0])  # fmt: skip
    assert payload[0]["number"] == 9 and payload[0]["kind"] == "pr"

    out, _ = call("search", "--like", "12", "--words-only", "--offline")
    assert out.startswith("Threads like #12 in acme/widget: Parser panics")
    assert "matching by words only" not in call("search", "x", "--words-only")[1]


def test_cli_explains_search_mistakes(tmp_path, capsys):
    store = str(tmp_path / "store")
    base = ["threads", "search", "--repo", REPO, "--store", store, "--offline"]
    assert run([*base, "words", "--like", "3"]) == 2
    assert "not both" in capsys.readouterr().err
    assert run([*base, "anything"]) == 2
    assert "threads sync --catalog" in capsys.readouterr().err
    _catalog(tmp_path / "store")
    assert run([*base, "--like", "99", "--words-only"]) == 2
    assert "#99 is not in the catalog" in capsys.readouterr().err


def test_mcp_thread_search_uses_the_catalog(tmp_path):
    from codenib.threads.mcp_server import build_server

    catalog = _catalog(tmp_path)
    catalog.save_pull_files(9, ["src/config.py"])
    server = build_server(REPO, tmp_path, None, words_only=True)

    async def scenario():
        result = await server.call_tool("thread_search", {"query": "empty config"})
        text = "".join(part.text for part in result.content)
        assert text.startswith("Threads matching 'empty config' in acme/widget")
        assert "fixed by #9, merged 2026-01-10: src/config.py" in text

    asyncio.run(scenario())
