# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A request about a whole page gives the agent the whole page."""

from __future__ import annotations

from pathlib import Path

from codenib.annotations import AnnotationStore
from codenib.annotations.prompt import build_prompt, cited_code

PAGE = {
    "id": "math",
    "title": "Math",
    "markdown": (
        "# Math\n\nIntro [E1](#evidence-E1).\n\n## Add\n\nAdds [E2](#evidence-E2).\n\n"
        "## Why\n\nThe guide says so [D1](#evidence-D1).\n"
    ),
    "citations": [
        {"file": "calc.py", "start_line": 1, "end_line": 2, "node_name": "add"},
        {"file": "calc.py", "start_line": 4, "end_line": 5, "node_name": "sub"},
        {"file": "docs/guide.md", "start_line": 3, "end_line": 9, "type": "document"},
    ],
    "evidence": {"items": [{"id": "E1"}, {"id": "E2"}, {"id": "D1"}]},
}


def test_a_whole_page_request_carries_every_section_and_citation(
    tmp_path: Path,
) -> None:
    store = AnnotationStore(tmp_path)
    scoped = store.create(
        kind="change", text="Make it a doc.", on={"page": "math", "scope": "page"}
    )
    plain = store.create(kind="change", text="Fix this.", on={"page": "math"})

    whole = build_prompt([scoped], store, lambda page_id: PAGE)
    first = build_prompt([plain], store, lambda page_id: PAGE)

    assert "The page reads:" in whole and "> ## Why" in whole
    assert "- docs/guide.md:3-9" in whole and "- calc.py:4-5 (sub)" in whole
    assert "The page reads:" not in first and "> ## Why" not in first


def test_document_markers_resolve_by_evidence_id() -> None:
    found = cited_code(PAGE, "See [D1](#evidence-D1) and [E2](#evidence-E2).")

    assert [c["file"] for c in found] == ["docs/guide.md", "calc.py"]
