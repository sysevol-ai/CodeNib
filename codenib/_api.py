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
#: changes and doc updates. 2: the time machine (replay), what
#: goes between machines. 3: a thread's steps as they are taken and what its
#: agent does (events with ``wait``, ``doing``). 4: ``doing`` tells that the
#: agent tries to reach the model again, and a drop mended at once is no step.
#: 5: comments on the lines of a change, kept with the notes
#: (``kind: comment``) and answered one by one. 6: the GPU kernels a change is
#: compiled into (tasks/{id}/kernels). 7: which memory each line of them goes to
#: (tasks/{id}/data-path). 8: the versions of a kernel measured in a thread, and
#: keeping one (tasks/{id}/versions/{version}/keep). 9: a pull request's words,
#: read and changed before it is pushed (tasks/{id}/pull-request). 10: a sweep
#: that is started and then asked for as it goes (datapaths/sweep), and what
#: each turn of a version took (``pairs``). 11: the board's cards (board/cards),
#: kept with the notes, what a change may touch (``limits``), and a card done in
#: several versions (``takes`` in the notes, board/takes).
#: 12: a message to a thread whose change was merged carries it on
#: (tasks/{id}/messages). An older server refuses it.
#: 13: draft a pull request description for a change that has none
#: (tasks/{id}/pull-request/draft).
#: 14: the versions of a card read against each other
#: (board/takes/{id}/compare), and who does it (``compare`` in board/cards).
API_LEVEL = 14

__all__ = ["API_LEVEL"]
