# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The owner of source bindings awaiting cleanup.

Kept apart from ``codenib.artifacts.runtime`` (which re-exports it) so the
local Wiki's start can use it without loading the artifact runtime, its
BM25 index and portable views.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ._atomic_directory import _annotate_secondary_error

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from .source_fingerprint import RepositorySourceBinding


class SourceBindingCleanupOwner:
    """Explicit, retryable owner for source bindings awaiting cleanup."""

    def __init__(self) -> None:
        self._sources: list[object] = []

    def retain(self, source: object) -> None:
        close = getattr(source, "close", None)
        if not callable(close):
            raise TypeError("source cleanup resource must provide close()")
        if not any(candidate is source for candidate in self._sources):
            self._sources.append(source)

    @property
    def pending_sources(self) -> tuple[RepositorySourceBinding, ...]:
        pending: list[RepositorySourceBinding] = []
        for source in self._sources:
            nested = getattr(source, "pending_sources", None)
            if nested is None:
                pending.append(source)  # type: ignore[arg-type]
            else:
                pending.extend(nested)
        return tuple(pending)

    @property
    def closed(self) -> bool:
        return not self._sources

    def close(self) -> None:
        """Visit every source and retain only authorities that remain open."""

        first_failure: BaseException | None = None
        pending: list[object] = []
        for source in tuple(self._sources):
            try:
                source.close()  # type: ignore[attr-defined]
            except BaseException as exc:  # noqa: B036 - cleanup all sources
                first_failure = _retain_source_owner_cleanup_failure(
                    first_failure,
                    exc,
                )
            try:
                fully_closed = bool(source.closed)  # type: ignore[attr-defined]
            except BaseException as exc:  # noqa: B036 - retain uncertain owner
                fully_closed = False
                first_failure = _retain_source_owner_cleanup_failure(
                    first_failure,
                    exc,
                )
            if not fully_closed:
                pending.append(source)
        self._sources[:] = pending
        if first_failure is not None:
            raise first_failure


def _retain_source_owner_cleanup_failure(
    deferred: BaseException | None,
    failure: BaseException,
) -> BaseException:
    """Preserve cancellation priority while retaining all cleanup diagnostics."""

    if deferred is None:
        return failure
    if isinstance(deferred, Exception) and not isinstance(failure, Exception):
        _annotate_secondary_error(
            failure,
            "earlier source cleanup also failed",
            deferred,
        )
        return failure
    _annotate_secondary_error(
        deferred,
        "additional source cleanup also failed",
        failure,
    )
    return deferred
