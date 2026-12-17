# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Hunk coordinates and independent subsets for current-test rechecks."""

from dataclasses import asdict

from codenib.guard.refine import edits, proposals, trace_lines

# The first insertion stays on the current side. Reverting the deletion
# shifts the final hunk two lines, but not as far as its base line.
DIFF = """diff --git a/mod.py b/mod.py
--- a/mod.py
+++ b/mod.py
@@ -1,0 +2 @@
+new
@@ -4,2 +4,0 @@
-first
-second
@@ -9 +8,2 @@
-before
+after
+also
"""


def test_partial_restoration_uses_the_actual_candidate_lines(tmp_path):
    (tmp_path / "mod.py").write_text("pass\n")
    whole = list(edits(DIFF, {"mod.py": None}))
    assert trace_lines(whole, "current") == {"mod.py": [2, 8, 9]}
    assert trace_lines(whole, "candidate") == {"mod.py": [4, 5, 9]}
    chosen = {"mod.py": [asdict(t.hunk) for t in whole[1:]]}
    parts = list(edits(DIFF, chosen))
    assert trace_lines(parts, "current") == {"mod.py": [8, 9]}
    assert trace_lines(parts, "candidate") == {"mod.py": [5, 6, 10]}
    current = {"hunk_tests": {"mod.py": {"8": ["new"]}}}
    candidate = {"hunk_tests": {"mod.py": {"5": ["old"]}}}
    plans = list(
        proposals(parts, chosen, current, candidate, ["old"], ["new"], tmp_path)
    )
    assert plans[0] == ("protect", {"mod.py": [chosen["mod.py"][0]]})
    assert [files for _, files in plans] == [
        {"mod.py": [chosen["mod.py"][0]]},
        {"mod.py": [chosen["mod.py"][1]]},
    ]


def test_joint_proposals_leave_unsupported_files_whole_or_omit_them(tmp_path):
    (tmp_path / "mod.py").write_text("pass\n")
    chosen = {"mod.py": None, "deleted.py": None, "added.py": None}
    parts = list(edits(DIFF, chosen))
    current = {
        "hunk_tests": {"mod.py": {"8": ["new"]}},
        "file_tests": {"added.py": ["new"]},
    }
    candidate = {
        "hunk_tests": {"mod.py": {"4": ["old"]}},
        "file_tests": {"deleted.py": ["old"]},
    }
    plans = list(
        proposals(parts, chosen, current, candidate, ["old"], ["new"], tmp_path)
    )
    assert plans[0][1] == {
        "mod.py": [
            asdict(t.hunk) for t in parts if t.hunk and t.hunk.current_start != 8
        ],
        "deleted.py": None,
    }
    for _, files in plans:
        assert files and files != chosen
        assert files.get("added.py") is files.get("deleted.py") is None
    assert len({repr(d) for _, d in plans}) == len(plans)
