# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from codenib.work.changes import WHOLE_REGION, base_regions, regions_meet

DIFF = """\
diff --git a/f.py b/f.py
--- a/f.py
+++ b/f.py
@@ -12 +12 @@
-x
+y
@@ -20,0 +21,2 @@
+a
+b
diff --git a/n.py b/n.py
new file mode 100644
--- /dev/null
+++ b/n.py
@@ -0,0 +1 @@
+z
"""


def _change(line):
    return [[2 * line - 1, 2 * line + 1]]


def _insert_after(line):
    return [[2 * line + 1, 2 * line + 1]]


def test_base_regions_mark_changed_lines_insertions_and_new_files():
    assert base_regions(DIFF) == {
        "f.py": [[23, 25], [41, 41]],
        "n.py": [list(WHOLE_REGION)],
    }


def test_regions_meet_where_git_merge_would_conflict():
    # Overlapping or adjacent changes conflict in a three-way merge.
    assert regions_meet(_change(12), _change(12)) == 12
    assert regions_meet(_change(13), _change(12)) == 13
    assert regions_meet(_insert_after(12), _change(13)) == 13
    assert regions_meet(_insert_after(12), _insert_after(12)) == 13
    # One unchanged line between them is enough for a clean merge.
    assert regions_meet(_change(12), _change(14)) is None
    assert regions_meet(_insert_after(12), _change(14)) is None
    assert regions_meet(_insert_after(12), _insert_after(13)) is None
