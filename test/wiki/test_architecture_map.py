"""The architecture map: drawn by an agent, kept only where the code agrees."""

from types import SimpleNamespace

from codenib.wiki.agent_wiki import AgentWiki
from codenib.wiki.architecture_map import brief, check, verify_links
from codenib.wiki.sqlite_store import SQLiteWikiStore

FILES = ["pkg/cli/main.py", "pkg/cli/args.py", "pkg/core/send.py", "pkg/store/db.py"]
SYMBOLS = {
    "main": {"name": "main", "file": "pkg/cli/main.py", "line": 3},
    "send": {"name": "send", "file": "pkg/core/send.py", "line": 10},
}


def _check(spec):
    return check(
        spec,
        is_file=lambda p: p in FILES,
        files_under=lambda d: [f for f in FILES if f.startswith(d + "/")],
        find_symbol=lambda name, _files: SYMBOLS.get(name),
    )


SPEC = {
    "summary": "  A CLI that sends   jobs. ",
    "components": [
        {
            "id": "CLI",
            "name": "Command line",
            "role": "entry",
            "layer": 0,
            "paths": ["pkg/cli", "pkg/nowhere"],
            "does": "Parses arguments.",
            "key_symbols": ["main", "ghost"],
        },
        {
            "id": "core",
            "name": "Sender",
            "role": "core",
            "layer": 1,
            "paths": ["./pkg/core/send.py"],
            "does": "Sends jobs.",
            "key_symbols": ["send"],
        },
        {
            "id": "store",
            "name": "Storage",
            "role": "storage",
            "layer": 9,
            "paths": ["pkg/store/"],
            "does": "Keeps jobs.",
        },
        {
            "id": "phantom",
            "name": "Phantom",
            "role": "core",
            "layer": 1,
            "paths": ["pkg/phantom"],
            "does": "Does not exist.",
        },
        {
            "id": "pypi",
            "name": "PyPI",
            "role": "external",
            "layer": 3,
            "paths": [],
            "does": "Hosts packages.",
        },
    ],
    "links": [
        {"from": "cli", "to": "core", "label": "hands parsed jobs to"},
        {"from": "core", "to": "store", "label": "saves results in"},
        {"from": "core", "to": "phantom", "label": "talks to"},
        {"from": "cli", "to": "core", "label": "duplicate"},
    ],
    "flows": [
        {"name": "Send", "steps": ["cli", "core", "store", "phantom"]},
        {"name": "Lone", "steps": ["cli"]},
    ],
}


def test_only_what_the_repository_confirms_is_kept():
    m = _check(SPEC)
    assert m["summary"] == "A CLI that sends jobs."
    assert [c["id"] for c in m["components"]] == ["cli", "core", "store", "pypi"]
    cli = m["components"][0]
    assert cli["paths"] == ["pkg/cli"] and cli["files"] == FILES[:2]
    assert [s["name"] for s in cli["symbols"]] == ["main"]
    assert m["components"][2]["layer"] == 4, "layers are clamped"
    assert [(link["source"], link["target"]) for link in m["links"]] == [
        ("cli", "core"),
        ("core", "store"),
    ]
    assert m["flows"] == [{"name": "Send", "steps": ["cli", "core", "store"]}]
    assert "Phantom: nothing in the repository" in m["dropped"]
    assert "Command line: no definition 'ghost'" in m["dropped"]


def test_links_are_marked_by_what_the_index_recorded():
    m = _check(SPEC)
    recorded = [
        {
            "source": "cli",
            "target": "core",
            "calls": 3,
            "example": {
                "source": "main",
                "target": "send",
                "anchor": {"file": "pkg/cli/main.py", "line": 7},
            },
        },
        {"source": "store", "target": "cli", "calls": 1, "example": {}},
    ]
    verify_links(m, recorded)
    by = {(link["source"], link["target"]): link for link in m["links"]}
    assert by[("cli", "core")]["evidence"] == "verified"
    assert by[("cli", "core")]["example"] == {
        "from": "main",
        "to": "send",
        "file": "pkg/cli/main.py",
        "line": 7,
    }
    assert by[("core", "store")]["evidence"] == "inferred"
    assert by[("store", "cli")]["evidence"] == "recorded", "a call the agent missed"


def test_the_brief_lists_folders_and_recorded_calls():
    text = brief(
        "owner/repo",
        [
            {"path": "pkg/cli", "files": 2, "summary": "Parses arguments."},
            {
                "path": "pkg/core",
                "files": 1,
                "summary": "What the code in pkg/core/ does.",
            },
        ],
        [{"source": "pkg/cli", "target": "pkg/core", "calls": 3}],
    )
    assert "- pkg/cli/ (2 files): Parses arguments." in text
    assert "- pkg/core/ (1 files)\n" in text, "a stand-in summary is left out"
    assert "- pkg/cli/ -> pkg/core/: 3" in text


def test_a_wiki_draws_checks_and_keeps_its_map(tmp_path):
    for f in FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x = 1\n")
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
        source_reader=SimpleNamespace(file_paths=FILES),
        code_graph=lambda: None,
    )
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    wiki = AgentWiki(bundle, "claude-code/sonnet", store=store, folder_pages=True)
    wiki._outline = {
        "pages": [
            {"id": "overview", "title": "Overview", "children": []},
            {
                "id": "pkg-cli",
                "title": "CLI",
                "folder": "pkg/cli",
                "only_files": FILES[:2],
                "children": [],
            },
        ]
    }
    briefs = []

    def runner(prompt, repo_dir):
        briefs.append((prompt, repo_dir))
        return {"structured": SPEC}

    assert wiki.cached_architecture() is None
    drawn = wiki.write_architecture(runner=runner)

    assert briefs[0][1] == str(tmp_path) and "pkg/cli/ (2 files)" in briefs[0][0]
    cli = drawn["components"][0]
    assert cli["page"] == "pkg-cli" and cli["files"] == 2
    # No graph here: nothing can be verified, so every link is inferred.
    assert {link["evidence"] for link in drawn["links"]} == {"inferred"}
    assert wiki.cached_architecture()["components"][0]["id"] == "cli"


def test_a_page_draws_the_parts_inside_its_own_folder(tmp_path):
    for f in FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x = 1\ny = 2\n")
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
        source_reader=SimpleNamespace(file_paths=FILES),
        code_graph=lambda: None,
    )
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    wiki = AgentWiki(bundle, "claude-code/sonnet", store=store, folder_pages=True)
    wiki._outline = {
        "pages": [
            {"id": "overview", "title": "Overview", "children": []},
            {
                "id": "pkg-cli",
                "title": "Command Line",
                "folder": "pkg/cli",
                "only_files": FILES[:2],
                "children": [],
            },
        ]
    }
    briefs = []
    spec = {
        "summary": "Parses arguments, then runs.",
        "components": [
            {
                "id": "parse",
                "name": "Argument parsing",
                "role": "entry",
                "layer": 0,
                "paths": ["pkg/cli/args.py"],
                "does": "Reads the options.",
            },
            {
                "id": "run",
                "name": "Runner",
                "role": "core",
                "layer": 1,
                "paths": ["pkg/cli/main.py", "pkg/core/send.py"],
                "does": "Runs the command.",
            },
        ],
        "links": [{"from": "parse", "to": "run", "label": "hands options to"}],
        "flows": [],
    }

    def runner(prompt, repo_dir):
        briefs.append(prompt)
        return {"structured": spec}

    drawn = wiki.write_architecture(runner=runner, page="pkg-cli")

    assert "Draw the architecture of `pkg/cli` (Command Line)" in briefs[0]
    assert "- pkg/cli/main.py (2 lines)" in briefs[0]
    assert drawn["scope"] == {
        "page": "pkg-cli",
        "title": "Command Line",
        "path": "pkg/cli",
    }
    # A path outside the page's folder is not the page's.
    run = drawn["components"][1]
    assert run["paths"] == ["pkg/cli/main.py"]
    assert any("pkg/core/send.py" in d for d in drawn["dropped"])
    # The page's drawing is its own; the repository has none yet.
    assert wiki.cached_architecture(page="pkg-cli")["scope"]["page"] == "pkg-cli"
    assert wiki.cached_architecture() is None
    assert wiki.cached_architecture(page="overview") is None


def test_a_codex_wiki_draws_its_map_with_codex(tmp_path, monkeypatch):
    from codenib.llm import claude_code, codex_cli

    for f in FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x = 1\n")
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
        source_reader=SimpleNamespace(file_paths=FILES),
        code_graph=lambda: None,
    )
    wiki = AgentWiki(bundle, "codex/gpt-5", store=SQLiteWikiStore(tmp_path / "w.db"))
    wiki._outline = {"pages": [{"id": "overview", "title": "Overview"}]}
    calls = []

    def fake_codex(prompt, *, cwd, sandbox, model, json_schema, timeout, **_):
        calls.append((str(cwd), sandbox, model, bool(json_schema)))
        return {"text": "", "structured": SPEC, "usage": {}, "error": ""}

    def no_claude(*a, **k):
        raise AssertionError("a Codex Wiki must not call Claude Code")

    monkeypatch.setattr(codex_cli, "exec_codex", fake_codex)
    monkeypatch.setattr(claude_code, "run", no_claude)
    monkeypatch.setattr(codex_cli, "available", lambda: False)

    drawn = wiki.write_architecture()

    assert calls == [(str(tmp_path), "read-only", "gpt-5", True)]
    assert drawn["components"][0]["id"] == "cli"
    # Without Codex installed, the Wiki says it cannot draw.
    assert wiki.can_read_repo() is False
