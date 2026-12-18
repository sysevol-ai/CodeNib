# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The API level the desktop app checks on a host.

The app and the CodeNib it reaches on an SSH host can come from different
builds that print the same package version. ``codenib --api-level`` prints
this number, and the app offers to update a host whose number is lower than
its own (``CODENIB_API`` in ``desktop/src-tauri/src/checkouts.rs``).

Raise it, and the app's number with it, whenever the app starts to call an
endpoint or read a field that an older server lacks.
"""

from __future__ import annotations

#: 1: the file editor, outline and names (files/raw, files/write,
#: files/outline, nav/names), file history (memory/file), uncommitted
#: changes and doc updates.
API_LEVEL = 1

__all__ = ["API_LEVEL"]
