# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Another checkout's changes, placed on the Wiki pages that explain them."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.web import annotations as routes
from codenib.web import app as web_app
from codenib.web.overlay import overlay

TOKEN = "overlay-token"

PAGES = [
    {
        "id": "math",
        "title": "Math",
        "citations": [{"file": "calc.py", "start_line": 1, "end_line": 4}],
    },
    {
        "id": "far",
        "title": "Far",
        "citations": [{"file": "calc.py", "start_line": 40, "end_line": 60}],
    },
    {
        "id": "imports",
        "title": "Imports",
        "citations": [
            {"file": "calc.py", "start_line": 1, "end_line": 9, "type": "header"}
        ],
    },
    {
        "id": "cli",
        "title": "Command line",
        "citations": [{"file": "cli.py", "start_line": 10, "end_line": 20}],
    },
]


def _patch(tmp_path: Path) -> str:
    """A real ``git diff -U0`` that changes line 2 of calc.py."""

    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n\n\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\n")
    return subprocess.run(
        [*git, "diff", "-U0", "HEAD"], check=True, capture_output=True, text=True
    ).stdout


def test_changed_lines_reach_only_the_pages_citing_them(tmp_path: Path) -> None:
    found = overlay(PAGES, _patch(tmp_path), ["calc.py"], [])
    assert [p["id"] for p in found["pages"]] == ["math"]
    assert found["pages"][0]["lines"] == {"calc.py": [(2, 2)]}
    assert found["pages"][0]["by_file"] == []
    assert found["files"] == ["calc.py"]
    assert found["unplaced"] == []


def test_moved_and_unlisted_files_match_by_file(tmp_path: Path) -> None:
    found = overlay(
        PAGES, _patch(tmp_path), ["calc.py", "cli.py", "new.py"], ["calc.py"]
    )
    ids = [p["id"] for p in found["pages"]]
    assert set(ids) == {"math", "far", "cli"}
    by_id = {p["id"]: p for p in found["pages"]}
    assert by_id["far"]["by_file"] == ["calc.py"]
    assert by_id["cli"]["by_file"] == ["cli.py"]
    # The header citation never counts; a new file reaches no page.
    assert "imports" not in ids
    assert found["unplaced"] == ["new.py"]


def test_the_route_needs_the_session_and_answers_with_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch = _patch(tmp_path)
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (tmp_path / "repo", "t/calc"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: PAGES,
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    body = {"patch": patch, "files": ["calc.py"], "moved": []}
    anonymous = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    assert anonymous.post("/api/repos/calc/overlay", json=body).status_code in (
        401,
        403,
        404,
    )
    client = TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )
    response = client.post("/api/repos/calc/overlay", json=body)
    assert response.status_code == 200, response.text
    assert [p["id"] for p in response.json()["pages"]] == ["math"]
    assert response.json()["pages"][0]["lines"] == {"calc.py": [[2, 2]]}


def test_docs_are_reached_through_the_code_their_sections_link(
    tmp_path: Path,
) -> None:
    docs = [
        {
            "id": "doc--docs-pricing",
            "title": "Pricing",
            "citations": [
                {
                    "file": "calc.py",
                    "start_line": 2,
                    "end_line": 2,
                    "type": "doc_link",
                    "section": "discounts",
                },
                {
                    "file": "calc.py",
                    "start_line": 30,
                    "end_line": 31,
                    "type": "doc_link",
                    "section": "taxes",
                },
            ],
        }
    ]
    pages = [
        *PAGES,
        {
            "id": "doc--docs-pricing",
            "title": "Pricing",
            "citations": [{"file": "docs/pricing.md", "start_line": 1, "end_line": 99}],
        },
    ]
    found = overlay(pages, _patch(tmp_path), ["calc.py"], [], docs)
    doc = next(p for p in found["pages"] if p["id"] == "doc--docs-pricing")
    assert doc["doc"] is True
    assert doc["sections"] == ["discounts"]
    assert next(p for p in found["pages"] if p["id"] == "math")["doc"] is False


def test_a_change_that_writes_a_planned_file_reaches_its_design(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    design = {
        "id": "doc--docs-design-scanner",
        "title": "Scanner",
        "citations": [
            {"file": "docs/design/scanner.md", "start_line": 1, "end_line": 10**9}
        ],
        "plans": ["linkrot/model.py", "linkrot/scanner.py"],
    }
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (Path("."), "t/linkrot"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [*PAGES, design],
        ),
    )

    found = routes._pages_citing("linkrot")(
        {"linkrot/scanner.py": [(1, 272)], "tests/test_scanner.py": [(1, 185)]}
    )

    assert found == [
        {
            "id": "doc--docs-design-scanner",
            "title": "Scanner",
            "files": ["linkrot/scanner.py"],
            "builds": ["linkrot/scanner.py"],
        }
    ]


def test_a_checkout_that_adds_a_planned_file_reaches_its_design() -> None:
    design = {
        "id": "doc--docs-design-scanner",
        "title": "Scanner",
        "citations": [],
        "plans": ["linkrot/scanner.py"],
    }
    found = overlay([*PAGES, design], "", ["linkrot/scanner.py", "new.py"], [])

    assert [p["id"] for p in found["pages"]] == ["doc--docs-design-scanner"]
    assert found["pages"][0]["builds"] == ["linkrot/scanner.py"]
    assert found["unplaced"] == ["new.py"]


def test_a_change_reaches_the_docs_that_link_to_its_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guide = {
        "id": "doc--docs-guide",
        "title": "Guide",
        "citations": [
            {
                "file": "linkrot/scanner.py",
                "start_line": 40,
                "end_line": 60,
                "type": "doc_link",
                "section": "scanning",
            },
            # The whole module, named: any edit to it would reach the doc.
            {
                "file": "linkrot/scanner.py",
                "start_line": 1,
                "end_line": 300,
                "type": "doc_link",
                "section": "overview",
            },
        ],
    }
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (Path("."), "t/linkrot"),
            page=lambda repo_id, page_id: None,
            # The doc is a page too, citing only itself, as the app lists it.
            pages=lambda repo_id: [
                {
                    "id": "doc--docs-guide",
                    "title": "Guide",
                    "citations": [
                        {"file": "docs/guide.md", "start_line": 1, "end_line": 10**9}
                    ],
                }
            ],
            doc_links=lambda repo_id: [guide],
        ),
    )

    found = routes._pages_citing("linkrot")({"linkrot/scanner.py": [(50, 52)]})
    missed = routes._pages_citing("linkrot")({"linkrot/scanner.py": [(90, 95)]})

    assert found == [
        {
            "id": "doc--docs-guide",
            "title": "Guide",
            "files": ["linkrot/scanner.py"],
            "doc": True,
            "sections": ["scanning"],
        }
    ]
    assert missed == []
