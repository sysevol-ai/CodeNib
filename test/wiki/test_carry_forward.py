# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""A new commit keeps the Wiki pages whose source files did not change."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from codenib.web.static_export import _normalize_page
from codenib.web.worktree import WorktreeFollower
from codenib.wiki import carry_forward as module
from codenib.wiki.agent_wiki import AgentWiki
from codenib.wiki.carry_forward import (
    carry_forward,
    changed_files,
    page_files,
    page_symbols,
    parse_symbols,
    save_snapshot,
)
from codenib.wiki.evidence import EvidenceItem
from codenib.wiki.sqlite_store import SQLiteWikiStore

OUTLINE = {
    "pages": [
        {"id": "overview", "title": "Overview", "children": []},
        {
            "id": "core",
            "title": "Core",
            "children": [{"id": "auth", "title": "Auth", "children": []}],
        },
    ]
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    for name in ("a.py", "b.py", "c.py"):
        (root / "src" / name).write_text(f"# {name}\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")
    (root / "src" / "a.py").write_text("# a.py changed\n")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qam", "two")
    return root, first, _git(root, "rev-parse", "HEAD")


def _wiki(store, root: Path, commit: str) -> AgentWiki:
    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            instance_id="demo",
            repo="owner/demo",
            base_commit=commit,
            commit_short=commit[:8],
            repo_dir=str(root),
            language="python",
        ),
        manifest=SimpleNamespace(
            source_fingerprint=f"fp-{commit}",
            indexes={},
            commit=commit,
            source_selection=None,
        ),
        code_graph=lambda: None,
        hierarchical_graph=lambda: None,
    )
    return AgentWiki(bundle, "fixture-model", store=store)


def _page(page_id: str, *files: str) -> dict:
    return {
        "id": page_id,
        "title": page_id.title(),
        "markdown": f"# {page_id.title()}\n\nWhat {page_id} does.",
        "citations": [{"file": file, "start_line": 1, "end_line": 1} for file in files],
        "generation": {"mode": "generated", "model": "fixture-model"},
        "quality": {"valid": True},
    }


def _publish(wiki: AgentWiki, pages: dict) -> None:
    wiki._write_cache("outline", OUTLINE)
    tree = OUTLINE["pages"]
    for page_id, page in pages.items():
        meta = wiki._find(page_id, tree)
        if page_id == "overview":
            meta = wiki._overview_page_meta(meta, tree[1:])
        wiki._write_cache(wiki._page_cache_suffix(meta), page)


def test_unchanged_pages_move_to_the_new_commit(repo, tmp_path):
    root, first, second = repo
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page("overview", "src/b.py"),
        "core": _page("core", "src/b.py", "src/a.py"),
        "auth": _page("auth", "src/c.py"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    assert save_snapshot(old, snapshot, first) == 3

    new = _wiki(store, root, second)
    assert new.cached_outline() is None
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused and result.previous_commit == first
    assert sorted(result.reused) == ["auth", "overview"]
    assert result.rewritten == ["core"]
    assert new.cached_outline() == OUTLINE
    assert new.cached_page("overview")["markdown"] == pages["overview"]["markdown"]
    assert new.cached_page("auth")["citations"] == pages["auth"]["citations"]
    # The page whose file changed is left for the model to write again.
    assert new.cached_page("core") is None
    # The earlier commit's entries are untouched.
    assert old.cached_page("core") is not None


def test_a_rerun_on_the_same_commit_does_not_replace_its_outline(repo, tmp_path):
    root, first, _second = repo
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    wiki = _wiki(store, root, first)
    _publish(wiki, {"overview": _page("overview", "src/b.py")})
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(wiki, snapshot, first)

    result = carry_forward(wiki, snapshot, root, first)

    assert not result.outline_reused
    assert result.reason == "this commit already has an outline"


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda data: data.update(version=0), "the earlier Wiki has another format"),
        (
            lambda data: data["prompt_versions"].update(page="0"),
            "the Wiki prompts changed",
        ),
        (lambda data: data.update(commit="f" * 40), "Git cannot compare"),
        (lambda data: data.pop("outline"), "the earlier Wiki is incomplete"),
    ],
)
def test_without_a_usable_snapshot_every_page_is_written(repo, tmp_path, edit, reason):
    root, first, second = repo
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    _publish(old, {"overview": _page("overview", "src/b.py")})
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)
    data = json.loads(snapshot.read_text())
    edit(data)
    snapshot.write_text(json.dumps(data))

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert not result.outline_reused and result.reason.startswith(reason)
    assert new.cached_outline() is None


def test_a_missing_snapshot_writes_every_page(repo, tmp_path):
    root, _first, second = repo
    new = _wiki(SQLiteWikiStore(tmp_path / "wiki.sqlite3"), root, second)

    result = carry_forward(new, tmp_path / "absent.json", root, second)

    assert result.reason == "no earlier Wiki"


def test_a_page_that_names_no_file_is_rewritten(repo, tmp_path):
    root, first, second = repo
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    _publish(old, {"overview": _page("overview")})
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    result = carry_forward(_wiki(store, root, second), snapshot, root, second)

    assert result.rewritten == ["overview", "core", "auth"]


def test_page_files_reads_nested_evidence_and_keeps_dot_directories():
    page = {
        "citations": [{"file": "./src/a.py"}],
        "evidence": {
            "relations": [{"anchor_file": ".github/workflows/ci.yml"}],
            "items": [{"source_file": "/abs/path.py"}, {"file": "../escape.py"}],
        },
        "media_slots": [{"artifact_path": "docs/arch.png"}],
    }

    assert page_files(page) == {
        "src/a.py",
        ".github/workflows/ci.yml",
        "docs/arch.png",
    }


def test_changed_files_names_every_difference(repo):
    root, first, second = repo

    assert changed_files(root, first, second) == {"src/a.py"}
    assert changed_files(root, second, second) == set()
    assert changed_files(root, "", second) is None
    assert changed_files(root, "0" * 40, second) is None


def test_snapshot_records_the_prompt_versions(repo, tmp_path):
    root, first, _second = repo
    wiki = _wiki(SQLiteWikiStore(tmp_path / "wiki.sqlite3"), root, first)
    _publish(wiki, {"overview": _page("overview", "src/b.py")})
    snapshot = tmp_path / "nested" / "carry-forward.json"

    save_snapshot(wiki, snapshot, first)

    data = json.loads(snapshot.read_text())
    assert data["prompt_versions"] == module._prompt_versions()
    assert set(data["pages"]) == {"overview"}
    assert not list(snapshot.parent.glob(".*tmp*"))


def test_changed_files_keeps_non_ascii_names_unquoted(repo):
    root, _, second = repo
    (root / "src" / "café.py").write_text("# new\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "three")
    third = _git(root, "rev-parse", "HEAD")

    assert changed_files(root, second, third) == {"src/café.py"}


def _page_sym(
    page_id: str, file: str, symbol: Optional[str] = None, line: int = 1
) -> dict:
    citation: dict[str, Any] = {"file": file, "start_line": line, "end_line": line}
    if symbol is not None:
        citation["symbol"] = symbol
    return {
        "id": page_id,
        "title": page_id.title(),
        "markdown": f"# {page_id.title()}\n\nWhat {page_id} does.",
        "citations": [citation],
        "generation": {"mode": "generated", "model": "fixture-model"},
        "quality": {"valid": True},
    }


def test_symbol_carry_forward_case_a_isolated_function_change(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text(
        "def func_a():\n    return 'original a'\n\n\ndef func_b():\n    return 'original b'\n"
    )
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page_sym("overview", "src/b.py"),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/service.py", symbol="func_b"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    assert save_snapshot(old, snapshot, first) == 3

    # In second commit, modify ONLY func_a in src/service.py
    (root / "src" / "service.py").write_text(
        "def func_a():\n    return 'modified a'\n\n\ndef func_b():\n    return 'original b'\n"
    )
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qam", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused and result.previous_commit == first
    # auth cites func_b (unaffected) and overview cites src/b.py -> both carried forward
    assert sorted(result.reused) == ["auth", "overview"]
    # core cites func_a (modified) -> rewritten
    assert result.rewritten == ["core"]
    assert new.cached_page("auth")["markdown"] == pages["auth"]["markdown"]
    assert new.cached_page("overview")["markdown"] == pages["overview"]["markdown"]
    assert new.cached_page("core") is None


@pytest.mark.parametrize(
    "module_change",
    [
        "docstring",
        "import",
        "constant",
    ],
)
def test_symbol_carry_forward_case_b_module_level_changes_invalidate_all(tmp_path, module_change):
    root = tmp_path / f"repo_{module_change}"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    base_code = (
        '"""Module docstring."""\n'
        "import math\n\n"
        "CONFIG_VAL = 10\n\n\n"
        "def func_a():\n"
        "    return 'a'\n\n\n"
        "def func_b():\n"
        "    return 'b'\n"
    )
    (root / "src" / "service.py").write_text(base_code)
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / f"wiki_{module_change}.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page_sym("overview", "src/b.py"),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/service.py", symbol="func_b"),
    }
    _publish(old, pages)
    snapshot = tmp_path / f"snap_{module_change}.json"
    save_snapshot(old, snapshot, first)

    if module_change == "docstring":
        new_code = base_code.replace('"""Module docstring."""', '"""Updated docstring."""')
    elif module_change == "import":
        new_code = base_code.replace("import math\n", "import math\nimport os\n")
    else:  # constant
        new_code = base_code.replace("CONFIG_VAL = 10", "CONFIG_VAL = 99")

    (root / "src" / "service.py").write_text(new_code)
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qam", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused
    # All pages citing service.py (even func_b which wasn't touched directly) must be invalidated
    assert sorted(result.rewritten) == ["auth", "core"]
    assert result.reused == ["overview"]
    assert new.cached_page("auth") is None
    assert new.cached_page("core") is None
    assert new.cached_page("overview") is not None


def test_symbol_carry_forward_case_c_deleted_function(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text(
        "def func_a():\n    return 'a'\n\n\ndef func_b():\n    return 'b'\n"
    )
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page_sym("overview", "src/b.py"),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/service.py", symbol="func_b"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    # In commit two, delete func_b completely
    (root / "src" / "service.py").write_text(
        "def func_a():\n    return 'a'\n"
    )
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qam", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused
    # func_a untouched -> core carried forward; b.py untouched -> overview carried forward
    assert sorted(result.reused) == ["core", "overview"]
    # func_b deleted -> auth rewritten cleanly without exception
    assert result.rewritten == ["auth"]
    assert new.cached_page("auth") is None
    assert new.cached_page("core") is not None


def test_symbol_carry_forward_case_c_deleted_file(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text("def func_a():\n    return 'a'\n")
    (root / "src" / "deleted.py").write_text("# to be deleted\n")
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page_sym("overview", "src/b.py"),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/deleted.py"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    # In commit two, delete src/deleted.py using git rm
    _git(root, "rm", "src/deleted.py")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused
    assert sorted(result.reused) == ["core", "overview"]
    assert result.rewritten == ["auth"]
    assert new.cached_page("auth") is None


def test_symbol_carry_forward_case_c_renamed_file(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text("def func_a():\n    return 'a'\n")
    (root / "src" / "old.py").write_text("# old file\n")
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        "overview": _page_sym("overview", "src/b.py"),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/old.py"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    # In commit two, git mv src/old.py -> src/new.py
    _git(root, "mv", "src/old.py", "src/new.py")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused
    assert sorted(result.reused) == ["core", "overview"]
    assert result.rewritten == ["auth"]
    assert new.cached_page("auth") is None


def test_symbol_carry_forward_case_c_renamed_and_nonexistent_functions(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text(
        "def func_a():\n    return 'a'\n\n\ndef func_b():\n    return 'b'\n"
    )
    (root / "src" / "b.py").write_text("# b.py\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qm", "one")
    first = _git(root, "rev-parse", "HEAD")

    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    pages = {
        # Line 5 stays put, so only the missing name rewrites the overview.
        "overview": _page_sym(
            "overview", "src/service.py", symbol="ghost_func", line=5
        ),
        "core": _page_sym("core", "src/service.py", symbol="func_a"),
        "auth": _page_sym("auth", "src/service.py", symbol="func_b", line=5),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    # Rename func_a to func_a_new in service.py
    (root / "src" / "service.py").write_text(
        "def func_a_new():\n    return 'a'\n\n\ndef func_b():\n    return 'b'\n"
    )
    _git(root, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--no-verify", "-qam", "two")
    second = _git(root, "rev-parse", "HEAD")

    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert result.outline_reused
    # func_b is untouched -> auth reused
    assert result.reused == ["auth"]
    # core cites old name func_a (now missing/renamed), overview cites nonexistent ghost_func -> rewritten cleanly
    assert sorted(result.rewritten) == ["core", "overview"]
    assert new.cached_page("auth") is not None
    assert new.cached_page("core") is None
    assert new.cached_page("overview") is None


def test_page_symbols_various_citation_formats():
    page = {
        "citations": [
            {"file": "./src/module.py", "symbol": "foo()"},
            {"file": "src/module.py", "anchor": "::BarClass.method"},
            {"symbol": "src/other.py:stand_alone_fn"},
        ],
        "symbols": {"src/third.py": ["sym1", "sym2"]},
        "anchors": [{"file": "src/fourth.py", "name": "named_anchor"}],
    }
    syms = page_symbols(page)
    assert syms["src/module.py"] == {"foo", "BarClass.method"}
    assert syms["src/other.py"] == {"stand_alone_fn"}
    assert syms["src/third.py"] == {"sym1", "sym2"}
    assert syms["src/fourth.py"] == {"named_anchor"}


def test_parse_symbols_extracts_classes_functions_and_methods():
    source = (
        "@decorator\n"
        "def top_func():\n"
        "    pass\n\n"
        "class MyClass:\n"
        "    def method(self):\n"
        "        pass\n\n"
        "    async def async_method(self):\n"
        "        pass\n"
    )
    spans = parse_symbols(source)
    assert spans is not None
    names = {s.name for s in spans}
    qualnames = {s.qualname for s in spans}
    assert "top_func" in names
    assert "MyClass" in names
    assert "method" in names
    assert "async_method" in names
    assert "MyClass.method" in qualnames
    assert "MyClass.async_method" in qualnames
    top = next(s for s in spans if s.name == "top_func")
    assert top.start_line == 1  # includes @decorator
    assert top.end_line == 3


def test_uncommitted_changes_name_the_pages_to_write_again(repo, tmp_path):
    """Same commit, edited working tree: the caller names the changed files."""

    root, _first, second = repo
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, second)
    pages = {
        "overview": _page("overview", "src/b.py"),
        "core": _page("core", "src/a.py"),
        "auth": _page("auth", "src/c.py"),
    }
    _publish(old, pages)
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, "")

    new = _wiki(store, root, second)
    new._bundle.manifest.source_fingerprint = "fp-edited-worktree"
    assert new.cached_outline() is None
    result = carry_forward(new, snapshot, root, "", changed={"src/b.py"})

    assert result.outline_reused
    assert sorted(result.reused) == ["auth", "core"]
    assert result.rewritten == ["overview"]
    assert new.cached_page("overview") is None


_SERVICE = "def func_a():\n    return 'a'\n\n\ndef func_b():\n    return 'b'\n"
_SERVICE_EDITED = (
    "def func_a():\n    return 'edited'\n\n\ndef func_b():\n    return 'b'\n"
)


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    identity = ("-c", "user.name=t", "-c", "user.email=t@x")
    _git(root, *identity, "commit", "--no-verify", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


def _service_repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(root))
    (root / "src" / "service.py").write_text(_SERVICE)
    (root / "src" / "b.py").write_text("# b.py\n")
    return root, _commit(root, "one")


def _page_citing(page_id: str, symbol: str, start: int, end: int) -> dict:
    """A page citing one function the way AgentWiki records its citations."""

    node_name = f"src/service.py:{symbol}()"
    item = EvidenceItem(
        "E1", "src/service.py", start, end, node_name, "function", "source"
    )
    page = _page(page_id)
    page["citations"] = AgentWiki._citation_payload([item])
    return page


def _service_pages() -> dict:
    return {
        "overview": _page("overview", "src/b.py"),
        "core": _page_citing("core", "func_a", 1, 2),
        "auth": _page_citing("auth", "func_b", 5, 6),
    }


@pytest.mark.parametrize(
    ("source", "commit"),
    [
        (_SERVICE_EDITED, False),
        ("def func_b():\n    return 'b'\n", False),
        ("def func_a(:\n", False),
        (_SERVICE_EDITED, True),
    ],
    ids=["edit", "delete", "syntax-error", "commit"],
)
def test_local_wiki_rewrites_pages_that_cite_a_changed_file(
    tmp_path, monkeypatch, source, commit
):
    """Drive the web app's working-tree follower, which names no commit."""

    from codenib.web import app as webapp

    root, first = _service_repo(tmp_path)
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    served = [_wiki(store, root, first)]
    _publish(served[0], _service_pages())

    def refresh(_repo_id):
        fresh = _wiki(store, root, first)
        fresh._bundle.manifest.source_fingerprint = "fp-edited-worktree"
        served[0] = fresh

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=str(root)))
    registry = SimpleNamespace(
        list_infos=lambda: [SimpleNamespace(id="demo")],
        get=lambda _repo_id: bundle,
        refresh=refresh,
    )
    config = SimpleNamespace(
        reindex_argv=[sys.executable, "-c", "pass"],
        data_dir=str(tmp_path),
        wiki_agent=True,
    )
    monkeypatch.delenv(webapp.wiki_annotations.HOSTED_ENV, raising=False)
    monkeypatch.setattr(webapp, "_wiki", lambda _repo_id: served[0])
    monkeypatch.setattr(webapp.wiki_annotations, "set_worktree", lambda _f: None)
    monkeypatch.setattr(WorktreeFollower, "start", lambda self: self)  # polled here
    follower = webapp._start_worktree_follower(config, registry)

    (root / "src" / "service.py").write_text(source)
    if commit:
        _commit(root, "two")
    follower.step()  # waits for the tree to hold still
    assert follower.step(), follower.status()

    kept = [p for p in ("overview", "core", "auth") if served[0].cached_page(p)]
    assert kept == ["overview"]


def _published_excerpts(wiki: AgentWiki, page_id: str) -> list:
    page = _normalize_page(wiki, wiki.cached_page(page_id), verify_citations=True)
    return [citation["content"] for citation in page["citations"]]


@pytest.mark.parametrize(
    ("source", "reused"),
    [
        ("def helper():\n    return 0\n\n\n" + _SERVICE, ["overview"]),
        ("\n\n\n" + _SERVICE, ["overview"]),
        # Only blank lines go, so no symbol changes and func_b alone moves.
        (
            "def func_a():\n    return 'a'\ndef func_b():\n    return 'b'\n",
            ["core", "overview"],
        ),
        (_SERVICE + "\n\ndef helper():\n    return 0\n", ["auth", "core", "overview"]),
        (_SERVICE_EDITED, ["auth", "overview"]),
    ],
    ids=[
        "function-added-above",
        "blank-lines-added-above",
        "file-shortened",
        "function-appended-below",
        "other-function-edited",
    ],
)
def test_a_new_commit_keeps_pages_whose_cited_lines_stay_put(tmp_path, source, reused):
    root, first = _service_repo(tmp_path)
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    _publish(old, _service_pages())
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)
    before = {name: _published_excerpts(old, name) for name in _service_pages()}

    (root / "src" / "service.py").write_text(source)
    second = _commit(root, "two")
    new = _wiki(store, root, second)
    result = carry_forward(new, snapshot, root, second)

    assert sorted(result.reused) == reused
    # The export accepts every carried page and publishes the same excerpts.
    for name in result.reused:
        assert _published_excerpts(new, name) == before[name]


def test_a_diff_without_readable_hunks_proves_nothing_unchanged(tmp_path):
    root, first = _service_repo(tmp_path)
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    _publish(old, _service_pages())
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)
    # Git succeeds, but colour codes hide every file header and hunk.
    _git(root, "config", "color.diff", "always")

    (root / "src" / "service.py").write_text(_SERVICE_EDITED)
    second = _commit(root, "two")
    result = carry_forward(_wiki(store, root, second), snapshot, root, second)

    assert result.reused == ["overview"]


def test_a_form_feed_does_not_shift_the_cited_lines(tmp_path):
    """``str.splitlines`` breaks on a form feed; Git and the reader do not."""

    root, _ = _service_repo(tmp_path)
    service = root / "src" / "service.py"
    service.write_text("\f\ndef func_a():\n    value = 1\n\n    return value\n")
    first = _commit(root, "two")
    store = SQLiteWikiStore(tmp_path / "wiki.sqlite3")
    old = _wiki(store, root, first)
    _publish(old, {"core": _page_citing("core", "func_a", 2, 5)})
    snapshot = tmp_path / "carry-forward.json"
    save_snapshot(old, snapshot, first)

    service.write_text("\f\ndef func_a():\n    value = 1\n\n    return -value\n")
    second = _commit(root, "three")
    new = _wiki(store, root, second)
    carry_forward(new, snapshot, root, second)

    assert new.cached_page("core") is None
