# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Shared context for agents working in parallel checkouts of one repository.

Each git worktree of a repository can hold a different agent's work. This
package lets every agent see the others: what each checkout has changed since
it left the trunk, resolved to symbols; what each is working on; where two
changes meet; and what reached the trunk since. Everything is computed from
git and kept in the repository's git common directory, with no model and no
server. Agents receive it through lifecycle hooks (``codenib work hook``), an
MCP server (``codenib work mcp``) or the command line (``codenib work status``).
"""

from .board import Board, Checkout, EditHit, Overlap, load_board, pages_reached
from .store import WorkStore

__all__ = [
    "Board",
    "Checkout",
    "EditHit",
    "Overlap",
    "WorkStore",
    "load_board",
    "pages_reached",
]
