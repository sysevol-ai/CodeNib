# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Thread context and tickets for GitHub issues and pull requests (preview)."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

# Public names and the module each lives in. Resolved on first use, so that
# importing the package does not load the parsers.
_EXPORTS = {
    "ThreadEvent": "events",
    "ThreadHeader": "events",
    "ThreadStore": "log_store",
    "GitHubClient": "github_source",
    "fetch_thread": "github_source",
    "sync_thread": "sync",
    "Bundle": "serve",
    "Packet": "serve",
    "build_packet": "serve",
    "load_bundle": "serve",
    "Ticket": "tickets",
    "TicketBook": "tickets",
    "open_ticket": "tickets",
    "read_inbox": "tickets",
    "claim_inbox": "tickets",
    "ack_inbox": "tickets",
    "Delivery": "tickets",
    "TicketBusy": "tickets",
    "StaleDelivery": "tickets",
    "board": "tickets",
    "poll": "poll",
    "fetch_open_pulls": "in_flight",
    "read_index": "in_flight",
    "write_index": "in_flight",
    "Catalog": "catalog",
    "CatalogEntry": "catalog",
    "sync_catalog": "catalog",
    "ThreadSearch": "search",
    "load_embedder": "search",
    "Verdict": "judge",
    "judge_duplicate": "judge",
}

if TYPE_CHECKING:
    from .catalog import Catalog, CatalogEntry, sync_catalog
    from .events import ThreadEvent, ThreadHeader
    from .github_source import GitHubClient, fetch_thread
    from .in_flight import fetch_open_pulls, read_index, write_index
    from .judge import Verdict, judge_duplicate
    from .log_store import ThreadStore
    from .poll import poll
    from .search import ThreadSearch, load_embedder
    from .serve import Bundle, Packet, build_packet, load_bundle
    from .sync import sync_thread
    from .tickets import Ticket, TicketBook, board, open_ticket, read_inbox


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f"{__name__}.{module}"), name)


def __dir__() -> list[str]:
    return sorted([*globals(), *_EXPORTS])


__all__ = [
    "Bundle",
    "Catalog",
    "CatalogEntry",
    "Delivery",
    "GitHubClient",
    "Packet",
    "StaleDelivery",
    "ThreadEvent",
    "ThreadHeader",
    "ThreadSearch",
    "ThreadStore",
    "Ticket",
    "TicketBook",
    "TicketBusy",
    "Verdict",
    "ack_inbox",
    "board",
    "build_packet",
    "claim_inbox",
    "fetch_open_pulls",
    "fetch_thread",
    "judge_duplicate",
    "load_bundle",
    "load_embedder",
    "open_ticket",
    "poll",
    "read_inbox",
    "read_index",
    "sync_catalog",
    "sync_thread",
    "write_index",
]
