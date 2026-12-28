# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The repository's README and docs/ files as Wiki pages."""

from __future__ import annotations

import subprocess
from pathlib import Path

from codenib.wiki.repo_docs import (
    MAX_RECORDS,
    RepoDoc,
    clean_markdown,
    doc_id,
    doc_page,
    find_conventions,
    find_docs,
    is_doc_id,
)


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "README.md").write_text(
        '<p align="center"><img src="logo.png"></p>\n\n'
        "# Widget\n\nRead the [guide](docs/guide.md) and [API](docs/api/).\n"
        "![diagram](docs/img/flow.png)\n"
    )
    docs = tmp_path / "docs"
    (docs / "api").mkdir(parents=True)
    (docs / "index.md").write_text("Welcome.\n")
    (docs / "guide.md").write_text(
        "# The Guide\n\n!!! note\n    Keep it short.\n\nBack to [home](index.md),\n"
        "see [code](../widget/core.py) or [the web](https://example.com).\n"
    )
    (docs / "api" / "index.md").write_text("# API\n")
    (docs / "zeta.md").write_text("# Zeta\n")
    (docs / ".hidden").mkdir()
    (docs / ".hidden" / "x.md").write_text("# Hidden\n")
    (tmp_path / "mkdocs.yml").write_text(
        "site_name: W\nnav:\n  - Home: index.md\n  - guide.md\n"
        "markdown_extensions:\n  - pymdownx.emoji:\n"
        "      emoji_index: !!python/name:material.extensions.emoji.twemoji\n"
    )
    return tmp_path


def test_readme_first_then_mkdocs_nav_then_paths(tmp_path: Path) -> None:
    docs = find_docs(_repo(tmp_path))
    assert [(d.id, d.title, d.path) for d in docs] == [
        ("doc--readme", "Widget", "README.md"),
        ("doc--docs-index", "Home", "docs/index.md"),
        ("doc--docs-guide", "The Guide", "docs/guide.md"),
        ("doc--docs-api-index", "API", "docs/api/index.md"),
        ("doc--docs-zeta", "Zeta", "docs/zeta.md"),
    ]
    assert all(is_doc_id(d.id) for d in docs) and not is_doc_id("overview")


def _git(root: Path, *args: str) -> None:
    who = ("-c", "user.name=a", "-c", "user.email=a@b.invalid")
    command = ["git", "-C", str(root), *who, *args]
    subprocess.run(command, check=True, capture_output=True)


def _files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _project(root: Path) -> Path:
    files = {
        "README.md": "# Widget\n",
        ".gitignore": "/worktrees/\n/tools/\n",
        "docs/guide.md": "# Guide\n",
        "baselines/README.md": "# Baselines\n",
        "baselines/run.py": "x = 1\n",
        "baselines/AGENTS.md": "Keep it short.\n",
    }
    root.mkdir()
    _files(root, files)
    return root


def test_only_the_repositorys_own_documents_are_listed(tmp_path: Path) -> None:
    root = _project(tmp_path / "w")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "x")
    # Copies of the project inside it: a worktree Git ignores and one it does not.
    _git(root, "worktree", "add", "-q", "-b", "a", "worktrees/a")
    _git(root, "worktree", "add", "-q", "-b", "b", "other")
    _files(root / "worktrees/a", {"baselines/README.md": "# Baselines, changed\n"})
    _files(root / "other", {"baselines/README.md": "# Baselines, too\n"})
    # A tool installed there, and a clone kept among the documents.
    _files(root, {"tools/npm/README.md": "# npm\n", "tools/npm/package.json": "{}"})
    _git(root, "clone", "-q", ".", "docs/clone")
    # New documents count before they are committed.
    _files(root, {"extra/README.md": "# Extra\n", "extra/a.py": ""})

    listed = [doc.path for doc in find_docs(root)]
    assert listed == [
        "README.md",
        "docs/guide.md",
        "baselines/README.md",
        "extra/README.md",
    ]
    assert [c["path"] for c in find_conventions(root)] == ["baselines/AGENTS.md"]


def test_without_git_another_checkout_is_still_left_out(tmp_path: Path) -> None:
    root = _project(tmp_path / "w")
    copy = _project(root / "copy")
    _files(copy, {".git": "gitdir: elsewhere\n", "a.py": ""})
    listed = [doc.path for doc in find_docs(root)]
    assert listed == ["README.md", "docs/guide.md", "baselines/README.md"]


def test_a_document_kept_twice_is_listed_once(tmp_path: Path) -> None:
    root = _project(tmp_path / "w")
    same = (root / "baselines/README.md").read_text()
    _files(root, {"runs/one/README.md": same, "runs/one/a.py": ""})
    _files(root, {"runs/two/README.md": "# Baselines\n\nOf run two.\n"})
    _files(root, {"runs/two/a.py": ""})
    assert [(d.title, d.path) for d in find_docs(root)][2:] == [
        ("Baselines", "baselines/README.md"),
        ("Baselines", "runs/two/README.md"),
    ]


def test_pages_drop_html_keep_pictures_and_link_documents(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    readme = doc_page(root, "doc--readme")
    assert readme["markdown"].startswith("# Widget")
    assert "![](?img=logo.png)" in readme["markdown"]
    assert "<img" not in readme["markdown"] and "<p" not in readme["markdown"]
    assert "![diagram](?img=docs/img/flow.png)" in readme["markdown"]
    assert "[guide](?p=doc--docs-guide)" in readme["markdown"]
    assert "[API](?p=doc--docs-api-index)" in readme["markdown"]
    assert readme["generation"] == {
        "mode": "document",
        "model": None,
        "repaired": False,
        "path": "README.md",
        "source": "repository",
    }
    assert readme["citations"][0]["file"] == "README.md"

    guide = doc_page(root, "doc--docs-guide")["markdown"]
    assert "> **Note**\n> Keep it short." in guide
    assert "[home](?p=doc--docs-index)" in guide
    assert "see code or [the web](https://example.com)" in guide

    index = doc_page(root, "doc--docs-index")["markdown"]
    assert index.startswith("# Home\n\nWelcome.")
    assert doc_page(root, "doc--missing") is None


def test_no_docs_no_pages(tmp_path: Path) -> None:
    assert find_docs(tmp_path) == []


def test_code_fences_are_left_alone() -> None:
    text = "```html\n<b>[x](y.md)</b>\n```\n<b>bold</b>"
    assert (
        clean_markdown(text, "README.md", {}) == "```html\n<b>[x](y.md)</b>\n```\nbold"
    )


def _write(root: Path, files: dict) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_guides_package_readmes_and_other_formats_follow_the_docs(
    tmp_path: Path,
) -> None:
    root = _write(
        tmp_path,
        {
            "README.md": "# Widget\n",
            "CONTRIBUTING.md": "# Contributing\n",
            "ARCHITECTURE.md": "# Architecture\n",
            ".github/DESIGN.md": "# Design\n",
            "docs/index.md": "# Home\n",
            "docs/api.rst": "API\n===\n",
            "docs/tour.mdx": "import X from 'x'\n\n# Tour\n",
            "docs/AGENTS.md": "# Agents\n",
            "widget/__init__.py": "",
            "widget/README.md": "Widget internals.\n",
            "widget/core/engine.py": "x = 1\n",
            "widget/core/README.md": "# Engine\n",
            "tests/README.md": "# How the tests run\n",
            "notes/README.md": "# Not a package\n",
            "node_modules/pkg/README.md": "# Vendored\n",
        },
    )

    docs = find_docs(root)

    assert [(d.id, d.title, d.path) for d in docs] == [
        ("doc--readme", "Widget", "README.md"),
        ("doc--architecture", "Architecture", "ARCHITECTURE.md"),
        ("doc--github-design", "Design", ".github/DESIGN.md"),
        ("doc--contributing", "Contributing", "CONTRIBUTING.md"),
        ("doc--docs-index", "Home", "docs/index.md"),
        ("doc--docs-api", "API", "docs/api.rst"),
        ("doc--docs-tour", "Tour", "docs/tour.mdx"),
        ("doc--widget-readme", "widget README", "widget/README.md"),
        ("doc--widget-core-readme", "Engine", "widget/core/README.md"),
    ]
    api = doc_page(root, "doc--docs-api")
    assert api["markdown"].startswith("# API")
    assert "import X" not in doc_page(root, "doc--docs-tour")["markdown"]


def test_agent_instructions_are_conventions_not_pages(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "AGENTS.md": "# Rules\n",
            ".claude/CLAUDE.md": "# Claude rules\n",
            "widget/graph/CLAUDE.md": "# Graph rules\n",
            "docs/guide.md": "# Guide\n",
        },
    )

    assert [d.path for d in find_docs(root)] == ["docs/guide.md"]
    found = find_conventions(root)
    assert [(c["path"], c["scope"]) for c in found] == [
        ("AGENTS.md", ""),
        (".claude/CLAUDE.md", ""),
        ("widget/graph/CLAUDE.md", "widget/graph"),
    ]
    assert found[2]["markdown"] == "# Graph rules\n" and not found[2]["truncated"]


def test_folder_links_open_the_index_and_bare_names_a_document() -> None:
    docs = {
        path: RepoDoc(id=doc_id(path), title=path, path=path)
        for path in ("docs/api.md", "docs/api/index.md", "docs/guide.rst")
    }
    text = "[folder](api/) [bare](guide) [page](api)"

    assert clean_markdown(text, "docs/index.md", docs) == (
        "[folder](?p=doc--docs-api-index) [bare](?p=doc--docs-guide) "
        "[page](?p=doc--docs-api)"
    )


def test_archives_are_skipped_and_dated_records_come_last(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Tool\n")
    docs = tmp_path / "docs"
    (docs / "experiments" / "archive" / "gpt56").mkdir(parents=True)
    (docs / "experiments" / "archive" / "gpt56" / "README.md").write_text("# Old\n")
    (docs / "experiments" / "archive" / "gpt56" / "pool.md").write_text("# Pool\n")
    for day in range(10, 22):
        (docs / "experiments" / f"run_202609{day}.md").write_text(f"# Run {day}\n")
    (docs / "zz_architecture.md").write_text("# Architecture\n")

    paths = [doc.path for doc in find_docs(tmp_path)]

    assert not any("/archive/" in path for path in paths)
    # Real docs first, whatever their names; then at most a few dated records.
    assert paths[:2] == ["README.md", "docs/zz_architecture.md"]
    records = [path for path in paths if "run_2026" in path]
    assert len(records) == MAX_RECORDS
    assert paths[2:] == records


def test_pictures_keep_dark_version_size_and_drop_the_rest() -> None:
    text = (
        '<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="art/dark.svg">\n'
        '  <img alt="The [banner]" src="art/light.svg" width="480">\n</picture>\n'
        '<a href="https://x.dev"><img alt="Badge" src="../badge.svg" height="28"></a>\n'
        '<img src="https://example.com/remote.png" alt="Remote">\n'
        "![script](run.sh) ![outside](../../x.png) ![data](data:image/png;base64,AAAA)\n"
        "![second](img/b.PNG)\n"
    )
    out = clean_markdown(text, "docs/guide.md", {})
    assert "![The banner](?img=docs/art/light.svg&dark=docs/art/dark.svg&w=480)" in out
    assert "![Badge](?img=badge.svg&h=28)" in out
    assert "![Remote](https://example.com/remote.png)" in out
    # Not pictures, outside the repository, or inline data: dropped.
    assert "run.sh" not in out and "x.png" not in out and "data:" not in out
    # The dark version belongs to its own <img> only.
    assert "![second](?img=docs/img/b.PNG)" in out


def test_html_comments_go_but_code_keeps_them() -> None:
    text = (
        "<!--\nSPDX-License-Identifier: Apache-2.0\n\n```\n-->\n"
        "<!-- mcp-name: x -->\n"
        "Intro <!-- hidden --> text, and `<!-- shown -->` in code.\n"
        "```html\n<!-- kept -->\n```"
    )
    assert clean_markdown(text, "README.md", {}) == (
        "Intro  text, and `<!-- shown -->` in code.\n```html\n<!-- kept -->\n```"
    )


def test_an_html_header_reads_as_markdown_not_code() -> None:
    text = (
        '<div align="center">\n'
        "  <picture>\n"
        '    <img src="https://x.dev/logo.svg" alt="Tool" width="440">\n'
        "  </picture>\n"
        "  <h1>Understand code.</h1>\n"
        '  <h2 align="center"><img src="https://x.dev/wordmark.svg" alt="Mark"></h2>\n'
        "  <p>\n"
        "    Read a Wiki,<br>\n"
        "    then <code>ask</code>.\n"
        "  </p>\n"
        "</div>\n"
        "\n"
        "    indented code stays code\n"
    )
    assert clean_markdown(text, "README.md", {}).split("\n") == [
        "![Tool](https://x.dev/logo.svg)",
        "",
        "# Understand code.",
        "![Mark](https://x.dev/wordmark.svg)",
        "",
        "Read a Wiki,",
        "then ask.",
        "",
        "    indented code stays code",
    ]


def test_a_pre_block_keeps_its_indentation() -> None:
    text = "Usage:\n\n<pre>\n    tool run\n        --fast\n</pre>\n\nAfter."
    assert clean_markdown(text, "README.md", {}) == (
        "Usage:\n\n    tool run\n        --fast\n\nAfter."
    )


def test_front_matter_is_no_heading_and_the_title_is_said_once(tmp_path) -> None:
    keys = "\n".join(f"  colour-{i}: red" for i in range(90))
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "look.md").write_text(
        f"---\ncolors:\n{keys}\n---\n\n# The Look\n\n## Overview\n\nWords.\n"
    )

    doc = next(d for d in find_docs(tmp_path) if d.path == "docs/look.md")
    markdown = doc_page(tmp_path, doc.id)["markdown"]

    assert doc.title == "The Look"
    assert markdown.startswith("# The Look\n\n````yaml front-matter\ncolors:")
    assert markdown.count("# The Look") == 1 and "## Overview" in markdown
