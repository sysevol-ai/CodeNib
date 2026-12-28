# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Persisted types for issue and pull request threads.

A thread is stored as an append-only list of :class:`ThreadEvent`. Each event
has a stable address, ``gh:<owner>/<repo>#<number>/<kind>/<id>``, that a served
context cites and that a consumer can pass back to fetch the raw event or to
ask for everything after it.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any

# Kinds whose body was written by a participant.
BODY_KINDS = frozenset({"opened", "comment", "review", "review_comment"})
# The conclusions that wake an agent and whose logs are fetched. To tell a reader
# how a check ended, use ``check_outcome``, which knows the others too.
FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
_RUNNING = frozenset({"queued", "in_progress", "pending", "waiting", "requested", "?"})
_SETTLED = {"success": "passed", "neutral": "neutral", "skipped": "skipped"}


def check_outcome(conclusion: str | None) -> str:
    """How a check ended, from its conclusion, or its status while it has none.

    Only ``success`` is ``passed``. A check that was cancelled, went stale or
    waits for a person ``did not finish``. So does one with a conclusion that is
    not known here, because it must not be taken for a pass.
    """

    if conclusion in FAILED_CONCLUSIONS:
        return "failed"
    if not conclusion or conclusion in _RUNNING:
        return "still running"
    return _SETTLED.get(conclusion, "did not finish")


def event_address(repo: str, number: int, kind: str, ident: Any) -> str:
    return f"gh:{repo}#{number}/{kind}/{ident}"


def body_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()[:16]


@dataclass(frozen=True)
class ThreadEvent:
    """One immutable event on a thread."""

    address: str
    thread: int
    kind: str
    actor: str
    at: str
    is_bot: bool = False
    body: str = ""
    # Small structured facts: label name, review state, commit sha, check
    # conclusion, the thread a cross-reference came from, a review comment's
    # path and diff hunk, a failed job's log.
    meta: dict[str, Any] = field(default_factory=dict)
    # The author's relation to the repository as GitHub reported it when the
    # event was first stored: OWNER, MEMBER, COLLABORATOR, CONTRIBUTOR,
    # FIRST_TIME_CONTRIBUTOR, FIRST_TIMER or NONE. Empty when GitHub gave none.
    # It is not part of the digest: it changes as people contribute, and a
    # change is not an edit of what they wrote.
    association: str = ""

    @property
    def digest(self) -> str:
        return body_digest(self.body + repr(sorted(self.meta.items())))

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ThreadEvent":
        return cls(
            address=data["address"],
            thread=int(data["thread"]),
            kind=data["kind"],
            actor=data.get("actor", "?"),
            at=data.get("at", ""),
            is_bot=bool(data.get("is_bot", False)),
            body=data.get("body", ""),
            meta=dict(data.get("meta") or {}),
            association=str(data.get("association") or ""),
        )


@dataclass
class ThreadHeader:
    """Facts about a thread that code decides, never a model."""

    repo: str
    number: int
    is_pr: bool
    title: str
    state: str  # open | closed | merged
    author: str
    created_at: str
    closed_at: str = ""
    base_sha: str = ""
    head_sha: str = ""
    # Threads this one is tied to, with the reason: closes, closed-by, mentions.
    links: dict[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ThreadHeader":
        return cls(**{**data, "links": dict(data.get("links") or {})})


__all__ = [
    "BODY_KINDS",
    "FAILED_CONCLUSIONS",
    "ThreadEvent",
    "ThreadHeader",
    "body_digest",
    "check_outcome",
    "event_address",
]
