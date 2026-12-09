"""Pages an agent writes by reading the repository itself."""

from types import SimpleNamespace

from codenib.wiki.agent_wiki import AgentWiki
from codenib.wiki.explore_writer import page_prompt, resolve_citations
from codenib.wiki.sqlite_store import SQLiteWikiStore

LINES = {"pkg/run.py": 30, "README.md": 5}


# A page that passes the readability check: a plain opening, enough prose.
_GOOD = (
    "# Jobs\n\nThe runner starts each job in order [pkg/run.py:2-4]. "
    "Each job gets a worker of its own, and the runner waits for it to finish "
    "before it records how the job ended. A job that fails is tried once more, "
    "and only a second failure reaches the person who asked for it. The log "
    "keeps every attempt, so a slow job can be traced back to its cause.\n"
)


def test_citations_become_evidence_links_and_bad_ones_are_dropped():
    text = (
        "Preamble the agent should not have written.\n\n"
        "# Jobs\n\n"
        "`start()` waits for the job [pkg/run.py:3-9]. It retries twice "
        "[pkg/run.py:3-9] [`pkg/run.py`:12]. The cache lives elsewhere "
        "[pkg/cache.py:1-4]. Its tail runs past the end [pkg/run.py:28-80]. "
        "Out of range [pkg/run.py:31-40].\n"
    )
    page = resolve_citations(text, LINES.get)

    assert page.markdown.startswith("# Jobs\n"), "preamble removed"
    assert [(c.id, c.file, c.start_line, c.end_line) for c in page.citations] == [
        ("E1", "pkg/run.py", 3, 9),
        ("E2", "pkg/run.py", 12, 12),
        ("E3", "pkg/run.py", 28, 30),  # cut to the file's end
    ]
    assert "waits for the job [E1](#evidence-E1)." in page.markdown
    assert "[E1](#evidence-E1) [E2](#evidence-E2)" in page.markdown
    assert page.dropped == ["[pkg/cache.py:1-4]", "[pkg/run.py:31-40]"]
    assert "lives elsewhere." in page.markdown, "no space left before the stop"


def test_the_brief_names_the_folder_its_files_and_the_citation_form():
    meta = {
        "id": "pkg",
        "title": "Jobs",
        "folder": "pkg",
        "summary": "Starts jobs.",
        "only_files": ["pkg/run.py", "pkg/cache.py"],
    }
    brief = page_prompt(meta, "owner/repo")
    assert '"Jobs", about `pkg/` (Starts jobs)' in brief
    assert "Its files: pkg/run.py, pkg/cache.py." in brief
    assert "[path:start-end]" in brief and "## When it fails" in brief
    overview = page_prompt({"id": "overview", "title": "Overview"}, "owner/repo")
    assert "## Main parts" in overview and "Its files" not in overview


def _wiki(tmp_path, runner):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "run.py").write_text(
        "".join(f"line {n}\n" for n in range(1, 31))
    )
    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            repo="owner/repo",
            repo_dir=str(tmp_path),
            instance_id="owner__repo-1",
            commit_short="abc123",
            language="python",
        ),
        vector_store=None,
        bm25=None,
        manifest=SimpleNamespace(languages=["python"], indexes={}),
        code_graph=lambda: None,
    )
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    return AgentWiki(
        bundle, "claude-code/sonnet", store=store, explore=True, explore_runner=runner
    )


def test_an_explored_page_carries_its_cited_lines_as_evidence(tmp_path, monkeypatch):
    seen = []

    def runner(prompt, repo_dir):
        seen.append((prompt, repo_dir))
        return {"text": _GOOD}

    wiki = _wiki(tmp_path, runner)
    monkeypatch.setattr(
        wiki._wb,
        "source",
        lambda f, s, e: {"content": f"{f}:{s}-{e}", "start_line": s},
    )
    page = wiki._explore_page({"id": "pkg", "title": "Jobs", "folder": "pkg"})

    assert seen and seen[0][1] == str(tmp_path), "the agent runs in the repository"
    assert page["generation"]["mode"] == "generated"
    assert page["generation"]["renderer"] == "explore"
    item = page["evidence"]["items"][0]
    assert (item["id"], item["file"], item["start_line"], item["end_line"]) == (
        "E1",
        "pkg/run.py",
        2,
        4,
    )
    assert "[E1](#evidence-E1)" in page["markdown"]


def test_a_page_whose_agent_failed_is_degraded_and_retried(tmp_path):
    def runner(_prompt, _repo_dir):
        raise RuntimeError("Claude Code did not answer within 900 s")

    wiki = _wiki(tmp_path, runner)
    page = wiki._explore_page({"id": "pkg", "title": "Jobs", "folder": "pkg"})
    assert page["generation"]["mode"] == "degraded"
    assert AgentWiki._cached_page_is_degraded(page)


def test_explored_pages_are_kept_apart_from_planned_ones(tmp_path):
    explored = _wiki(tmp_path, lambda *_: {"text": ""})
    planned = AgentWiki(explored._bundle, "claude-code/sonnet", store=explored._store)
    assert explored._cache_identity("page_x") != planned._cache_identity("page_x")
    # Both read the same folder outline.
    assert explored._cache_identity("outline-folders") == planned._cache_identity(
        "outline-folders"
    )


def test_tidying_a_dropped_citation_leaves_code_alone():
    text = (
        "# Jobs\n\n"
        "Call `Session()` first [pkg/missing.py:1]. See ( [pkg/missing.py:2] ).\n\n"
        "```python\ns = Session()\nitems = data[1 :]\nrun( )\n```\n\n"
        "Source excerpt from `pkg/run.py`. [pkg/run.py:1-3]\n"
    )
    page = resolve_citations(text, LINES.get)
    assert "Call `Session()` first." in page.markdown
    assert "See." in page.markdown
    assert "s = Session()\nitems = data[1 :]\nrun( )\n" in page.markdown
    assert "\x00" not in page.markdown


_LONG = " ".join(["the runner then hands each queued job to a worker"] * 6)


def test_an_explored_page_that_reads_badly_is_rewritten_once(tmp_path, monkeypatch):
    prompts = []

    def runner(prompt, _repo_dir):
        prompts.append(prompt)
        if len(prompts) == 1:
            return {
                "text": f"# Jobs\n\nThe runner starts jobs, and {_LONG} [pkg/run.py:2-4].\n"
            }
        return {"text": _GOOD}

    wiki = _wiki(tmp_path, runner)
    monkeypatch.setattr(
        wiki._wb, "source", lambda f, s, e: {"content": "x", "start_line": s}
    )
    page = wiki._explore_page({"id": "pkg", "title": "Jobs", "folder": "pkg"})

    assert len(prompts) == 2 and "45 words" in prompts[1], "told what failed"
    assert page["generation"]["mode"] == "generated"
    assert page["generation"]["metrics"]["model_calls"] == 2
    assert page["quality"]["readability_failures"] == []


def test_a_page_that_still_reads_badly_is_published_but_not_generated(
    tmp_path, monkeypatch
):
    def runner(_prompt, _repo_dir):
        return {
            "text": f"# Jobs\n\nThe runner starts jobs, and {_LONG} [pkg/run.py:2-4].\n"
        }

    wiki = _wiki(tmp_path, runner)
    monkeypatch.setattr(
        wiki._wb, "source", lambda f, s, e: {"content": "x", "start_line": s}
    )
    page = wiki._explore_page({"id": "pkg", "title": "Jobs", "folder": "pkg"})

    assert page["generation"]["mode"] == "degraded"
    assert page["generation"]["reason"] == "quality_guard"
    assert "sentence_too_long" in page["quality"]["readability_failures"]
    assert "hands each queued job" in page["markdown"], "never withheld"
