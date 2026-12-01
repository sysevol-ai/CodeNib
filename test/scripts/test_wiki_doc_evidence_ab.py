# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

import csv
import json

from scripts import wiki_doc_evidence_ab as command


def _page(arm, page_id):
    items = [{"id": "E1", "kind": "class"}]
    markdown = f"# {page_id}\n\n{arm} text [E1]"
    if arm == "docs" and page_id == "routing":
        items.append({"id": "D1", "kind": "document"})
        markdown += " [D1]"
    return {
        "markdown": markdown,
        "evidence": {"items": items},
        "generation": {"mode": "generated"},
        "grounding": {"valid": True, "citation_coverage": 1.0},
        "quality": {"valid": True},
    }


def test_pairs_are_written_blind_with_a_separate_key(tmp_path):
    key = command.compare_pages(["routing", "storage"], _page, tmp_path, seed=7)

    for page_id in ("routing", "storage"):
        texts = {
            letter: (tmp_path / "pages" / page_id / f"{letter}.md").read_text()
            for letter in "AB"
        }
        entry = key["pages"][page_id]
        assert {entry["A"], entry["B"]} == {"code", "docs"}
        assert texts["A"].startswith(f"# {page_id}\n\n{entry['A']} text")
    assert key["pages"]["routing"]["comparable"] is True
    assert key["pages"]["storage"]["comparable"] is False
    assert key["pages"]["routing"]["metrics"]["docs"]["document_citations"] == 1
    assert json.loads((tmp_path / "key" / "key.json").read_text()) == key
    with (tmp_path / "rating.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert [row["page"] for row in rows] == ["routing", "storage"]
    assert "code" not in (tmp_path / "rating.csv").read_text()
