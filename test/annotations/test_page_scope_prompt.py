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


def _doc(path: str) -> dict:
    return {
        "id": "doc--" + path.replace("/", "-"),
        "title": "Resolver",
        "markdown": "# Resolver\n\nIt lives in `linkrot/resolver.py`.\n",
        "citations": [],
        "generation": {"mode": "document", "path": path},
    }


def test_a_change_on_a_design_records_its_choices_and_tests_itself(
    tmp_path: Path,
) -> None:
    store = AnnotationStore(tmp_path)
    design = _doc("docs/design/resolver.md")
    build = store.create(
        kind="change",
        text="Build `linkrot/resolver.py` as the Resolver section describes.",
        on={"page": design["id"], "section": "Resolver"},
    )
    asked = store.create(kind="question", text="Why?", on={"page": design["id"]})

    prompt = build_prompt([build], store, lambda page_id: design)

    assert "(the design document docs/design/resolver.md)" in prompt
    assert "## Building from a design" in prompt
    assert "docs/design/resolver.md is a design" in prompt
    assert "write each choice into the design document itself" in prompt
    assert "run them until they pass" in prompt
    assert "Write tests for what you build" in prompt
    # A question on a design, and a change on an ordinary doc, are as before.
    assert "Building from a design" not in build_prompt(
        [asked], store, lambda page_id: design
    )
    guide = _doc("docs/guide.md")
    plain = store.create(kind="change", text="Fix it.", on={"page": guide["id"]})
    assert "Building from a design" not in build_prompt(
        [plain], store, lambda page_id: guide
    )


def test_writing_an_answer_into_a_design_carries_the_whole_answer(
    tmp_path: Path,
) -> None:
    store = AnnotationStore(tmp_path)
    design = _doc("docs/design/resolver.md")
    asked = store.create(
        kind="question", text="Slugs: GitHub's rules?", on={"page": design["id"]}
    )
    long_answer = (
        "Use GitHub's rules. " + "Reason. " * 150 + "Delete the open question."
    )
    answer = store.create(
        kind="answer",
        text=long_answer,
        on=asked.on,
        reply_to=asked.id,
        author="agent",
    )
    record = store.create(
        kind="change",
        text="Write what this thread settled into this document. Build nothing yet.",
        on=asked.on,
        reply_to=answer.id,
    )

    prompt = build_prompt([record], store, lambda page_id: design)

    # The decision is at the end of a long answer: it still reaches the agent.
    assert "Delete the open question." in prompt
    assert "change only the design document and build nothing" in prompt


def test_a_new_task_is_about_the_whole_repository(tmp_path: Path) -> None:
    store = AnnotationStore(tmp_path)
    task = store.create(kind="change", text="Add a --version flag.", on={})

    prompt = build_prompt([task], store, lambda page_id: PAGE)

    assert "About the repository as a whole, not one page." in prompt
    assert "Add a --version flag." in prompt
