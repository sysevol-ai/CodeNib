# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Repository memory: past agent sessions and commits, anchored to the code they discuss.

Built from files and git with no model, kept in ``.git/codenib/memory/``, and
handed to agents by the ``codenib work`` hooks when a task names that code or
a tool opens it. See ``docs/memory.md``.
"""

#: How many recent commits an index reads by default.
DEFAULT_COMMITS = 200
