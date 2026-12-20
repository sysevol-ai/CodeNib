# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""ServerContext - loads a RepoManifest and selected index objects from disk.

Holds vector, symbol_graph, BM25, regex, and Zoekt indexes. Each loads
independently; failures land in ``ctx.errors`` and skipped or failed views keep
their corresponding attribute at ``None`` so tools can surface a clear error at
call time rather than blocking server startup.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import sys
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Any, Dict, Iterator, Mapping, Optional

from .._atomic_directory import (
    PublicationDirectoryReader,
    reopen_authenticated_directory,
)
from .._bounded_json import iter_bounded_json_array
from ..compiler.artifact_fingerprints import require_bm25_manifest_artifact
from ..compiler.manifest import RepoManifest
from ..index.embedding.artifact_integrity import require_authorized_vector_view
from ..provider_routes import resolve_embedding_artifact_route
from ..repository_source_selection import DEFAULT_REPOSITORY_SOURCE_SELECTION

if TYPE_CHECKING:
    from ..agent.runtime.grep_jev import GrepJevConfig
    from ..artifacts.runtime import ContextArtifactBinding
    from ..compiler.source_inventory import SourceDelta
    from ..compiler.zoekt_artifact import ZoektShardSnapshot
    from ..graph.code_graph import CodeGraph
    from ..index.embedding.vector_store import CodeVectorStore
    from ..index.history import HistoryIndex
    from ..index.regex_idx import RegexNodeIndex
    from ..index.sparse_idx import BM25CodeIndexer
    from ..index.trigram import ZoektSearcher
    from ..native_index_authorization import NativeIndexAuthorization
    from ..source_fingerprint import RepositorySourceBinding, RepositorySourceReader
    from .explore_session import ExploreSessionRuntime
    from .graph_lag import GraphSourceLag

logger = logging.getLogger(__name__)

_VIEW_LOADERS = (
    ("symbol_graph", "_load_symbol_graph"),
    ("bm25", "_load_bm25"),
    ("regex_index", "_load_regex_index"),
    ("zoekt", "_load_zoekt"),
    ("vector", "_load_vector"),
)
RUNTIME_VIEW_NAMES = frozenset(name for name, _ in _VIEW_LOADERS)
_PORTABLE_ARTIFACT_RUNTIME_VIEWS = frozenset({"bm25", "vector"})
_MAX_ARTIFACT_METADATA_BYTES = 16 * 1024 * 1024
_MAX_ARTIFACT_DOCUMENTS_BYTES = 256 * 1024 * 1024
_VIEW_DEPENDENCIES = {
    "regex_index": frozenset({"symbol_graph"}),
}


class _LazyRegexIndex:
    """The regex index of a loaded symbol graph, built on first use.

    Only ``search_regex`` reads it, and building it took about a third of server
    start-up on a 1,000-file Python graph. The view counts as loaded as soon as
    the graph is; the index is built once, under a lock, by the first search.
    """

    def __init__(self, graph: "CodeGraph") -> None:
        self._graph = graph
        self._index: Optional["RegexNodeIndex"] = None
        self._lock = RLock()

    @property
    def built(self) -> bool:
        return self._index is not None

    def _built_index(self) -> "RegexNodeIndex":
        with self._lock:
            if self._index is None:
                from ..index.regex_idx import RegexNodeIndex

                self._index = RegexNodeIndex(self._graph)
                logger.info("Built RegexNodeIndex (%d nodes)", len(self._index.nodes))
            return self._index

    def __getattr__(self, name: str) -> Any:
        # Reached only for attributes this wrapper lacks: the index's own.
        return getattr(self._built_index(), name)


class IndexedQueryError(RuntimeError):
    """An indexed-query rejection with explicit, client-safe recovery text.

    Keep diagnostic details on the exception for local logging. The MCP
    boundary sends only ``public_message``, even when its SDK masks exceptions.
    """

    def __init__(self, public_message: str, detail: str = "") -> None:
        self.public_message = public_message.rstrip()
        super().__init__(self.public_message + (f" {detail}" if detail else ""))


class StaleSourceError(IndexedQueryError):
    """The checkout no longer matches the source the loaded views indexed."""


def _running_event_loop() -> asyncio.AbstractEventLoop | None:
    """Return the active loop without requiring one during sync setup."""

    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _reject_duplicate_json_object(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate artifact BM25 JSON key: {key}")
        result[key] = value
    return result


def _bounded_json_int(value: str) -> int:
    if len(value) > 1_024:
        raise ValueError("artifact BM25 JSON integer is too large")
    return int(value)


def _bounded_json_float(value: str) -> float:
    if len(value) > 1_024:
        raise ValueError("artifact BM25 JSON number is too large")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("artifact BM25 JSON number is not finite")
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"artifact BM25 JSON constant is not finite: {value}")


def _load_artifact_bm25_metadata(payload: bytes) -> Mapping[str, Any]:
    value = json.loads(
        payload,
        object_pairs_hook=_reject_duplicate_json_object,
        parse_int=_bounded_json_int,
        parse_float=_bounded_json_float,
        parse_constant=_reject_json_constant,
    )
    if not isinstance(value, dict):
        raise ValueError("artifact BM25 metadata must be a JSON object")
    return value


class _DimensionProbeEmbedding:
    """Avoid model/API initialization while validating saved vector files."""

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension

    def embed_query(self, _text: str) -> list[float]:
        return [0.0] * self.dimension

    def embed_documents(self, _texts: list[str]) -> list[list[float]]:
        raise RuntimeError("validation probe cannot embed documents")


def _close_vector(vector: CodeVectorStore) -> None:
    vector.close()


def _close_vector_after_failure(
    vector: CodeVectorStore,
    primary: BaseException,
) -> None:
    """Release an unpublished vector without replacing its load failure."""

    try:
        vector.close()
    except BaseException as cleanup_error:  # noqa: B036 - preserve primary
        try:
            primary.add_note(f"vector cleanup also failed: {cleanup_error!r}")
        except (AttributeError, TypeError):  # pragma: no cover - Python < 3.11
            pass
        actual = (
            cleanup_error
            if isinstance(primary, Exception)
            and not isinstance(cleanup_error, Exception)
            else primary
        )
        try:
            actual.vector_cleanup_owner = vector  # type: ignore[attr-defined]
        except BaseException:  # noqa: B036 - traceback still retains local owner
            pass
        if actual is cleanup_error:
            raise cleanup_error from primary
        raise primary from cleanup_error


def _stop_zoekt(searcher: ZoektSearcher) -> None:
    searcher.stop()


def _stop_zoekt_after_failure(
    context: ServerContext,
    searcher: ZoektSearcher,
    primary: BaseException,
) -> None:
    """Release an unpublished searcher or expose one retryable context owner."""

    # Publish the cleanup owner before stop: an interruption during stop must
    # remain reachable after this loader's local frame disappears.
    context.zoekt = searcher
    try:
        _stop_zoekt(searcher)
    except BaseException as cleanup_error:  # noqa: B036 - preserve priority
        actual = _retain_context_cleanup_failure(
            primary,
            "Zoekt cleanup also failed",
            cleanup_error,
        )
        _attach_context_cleanup_owner(actual, context)
        if actual is cleanup_error:
            raise cleanup_error from primary
        raise primary from cleanup_error
    context.zoekt = None


def _close_zoekt_snapshot_after_failure(
    context: ServerContext,
    primary: BaseException,
) -> None:
    """Release a private shard generation or retain its retryable owner."""

    snapshot = context._zoekt_snapshot
    if snapshot is None:
        return
    try:
        snapshot.close()
    except BaseException as cleanup_error:  # noqa: B036 - preserve priority
        actual = _retain_context_cleanup_failure(
            primary,
            "Zoekt shard snapshot cleanup also failed",
            cleanup_error,
        )
        _attach_context_cleanup_owner(actual, context)
        if actual is cleanup_error:
            raise cleanup_error from primary
        raise primary from cleanup_error
    if snapshot.closed:
        context._zoekt_snapshot = None


def _retain_context_cleanup_failure(
    deferred: BaseException | None,
    label: str,
    failure: BaseException,
) -> BaseException:
    if deferred is None:
        return failure
    if isinstance(deferred, Exception) and not isinstance(failure, Exception):
        _annotate_context_cleanup_failure(failure, label, deferred)
        return failure
    _annotate_context_cleanup_failure(deferred, label, failure)
    return deferred


def _annotate_context_cleanup_failure(
    primary: BaseException,
    label: str,
    secondary: BaseException,
) -> None:
    try:
        primary.add_note(f"{label}: {secondary!r}")
    except (AttributeError, TypeError):  # pragma: no cover - Python < 3.11
        pass


def _attach_context_cleanup_owner(
    failure: BaseException,
    context: ServerContext,
) -> None:
    try:
        failure.context_cleanup_owner = context  # type: ignore[attr-defined]
    except BaseException:  # noqa: B036 - traceback still retains local owner
        pass


def _resolve_views(views: Iterable[str] | None) -> frozenset[str]:
    """Validate a view selection and add runtime dependencies."""

    if views is None:
        return RUNTIME_VIEW_NAMES
    if isinstance(views, (str, bytes)):
        raise TypeError("views must be an iterable of view names, not a string")

    requested = frozenset(views)
    invalid_types = sorted(
        {type(view).__name__ for view in requested if not isinstance(view, str)}
    )
    if invalid_types:
        raise TypeError(
            "view names must be strings; received " + ", ".join(invalid_types)
        )

    unknown = requested - RUNTIME_VIEW_NAMES
    if unknown:
        supported = ", ".join(sorted(RUNTIME_VIEW_NAMES))
        raise ValueError(
            f"unknown runtime views {sorted(unknown)!r}; supported: {supported}"
        )

    selected = set(requested)
    pending = list(requested)
    while pending:
        view = pending.pop()
        for dependency in _VIEW_DEPENDENCIES.get(view, ()):
            if dependency not in selected:
                selected.add(dependency)
                pending.append(dependency)
    return frozenset(selected)


@dataclass
class ServerContext:
    """Runtime context for the MCP server.

    Holds the loaded manifest and runtime-loaded index objects. Missing or
    failed indexes stay ``None``; tools check at call time and return
    descriptive errors.
    """

    manifest: RepoManifest
    symbol_graph: Optional[CodeGraph] = None
    bm25: Optional[BM25CodeIndexer] = None
    regex_index: Optional[RegexNodeIndex | _LazyRegexIndex] = None
    zoekt: Optional[ZoektSearcher] = None
    vector: Optional[CodeVectorStore] = None
    lsp_provider: Optional[Any] = field(default=None, repr=False)
    lsp_provider_selection: Dict[str, Any] = field(default_factory=dict)
    errors: Dict[str, str] = field(default_factory=dict)
    artifact: Optional[Mapping[str, Any]] = None
    source_error: Optional[str] = "source binding has not been verified"
    grep_jev: Optional[GrepJevConfig] = field(default=None, repr=False)
    explore_runtime: Optional[ExploreSessionRuntime] = field(
        default=None, init=False, repr=False
    )
    _explore_loop: asyncio.AbstractEventLoop | None = field(
        default=None, init=False, repr=False
    )
    _lsp_allow_native: bool = field(default=False, init=False, repr=False)
    _lsp_native_disabled_reason: str = field(
        default="local_source_not_verified", init=False, repr=False
    )
    _view_lock: RLock = field(default_factory=RLock, init=False, repr=False)
    _query_lock: RLock = field(default_factory=RLock, init=False, repr=False)
    _native_index_authorization: Optional[NativeIndexAuthorization] = field(
        default=None,
        repr=False,
    )
    _artifact_binding: Optional[ContextArtifactBinding] = field(
        default=None,
        repr=False,
    )
    _source_binding: Optional[RepositorySourceBinding] = field(
        default=None,
        repr=False,
    )
    _zoekt_snapshot: Optional[ZoektShardSnapshot] = field(
        default=None,
        init=False,
        repr=False,
    )
    _local_manifest_path: Path | None = field(default=None, init=False, repr=False)
    _defer_graph: bool = field(default=False, init=False, repr=False)
    # Set when ``symbol_graph`` was built before the latest source edits.
    symbol_graph_lag: Optional[GraphSourceLag] = field(
        default=None, init=False, repr=False
    )
    _allow_lagging_graph: bool = field(default=False, init=False, repr=False)
    _source_definition_provider: Any = field(default=None, init=False, repr=False)
    # Commit rows up to the indexed commit, read when a tool first needs them.
    _history: Optional[HistoryIndex] = field(default=None, init=False, repr=False)

    def _install_zoekt_snapshot(self, snapshot: ZoektShardSnapshot) -> None:
        """Publish snapshot ownership before a cancellation can escape."""

        if self._zoekt_snapshot is not None and self._zoekt_snapshot is not snapshot:
            raise RuntimeError("Zoekt shard snapshot ownership changed")
        self._zoekt_snapshot = snapshot

    @property
    def source_verified(self) -> bool:
        """Return whether live reads retain exact content-byte authority."""

        return self._source_binding is not None and self._source_binding.usable

    @property
    def source_verification_scope(self) -> str | None:
        """M1 authenticates v2 content bytes, never mutable Git HEAD state."""

        return "content-bytes" if self.source_verified else None

    @property
    def commit_verified(self) -> bool:
        """Mutable checkout commit provenance requires an M2 source snapshot."""

        return False

    def _install_repository_source(
        self,
        source: RepositorySourceBinding | None,
    ) -> None:
        """Publish a transferred source in this already-reachable owner."""

        self._source_binding = source

    def read_source_bytes(self, relative: str, *, max_bytes: int) -> bytes:
        """Read one repository file through the retained source authority."""

        if self._source_binding is None:
            raise RuntimeError(
                f"source reads are unavailable: {self.source_error or 'unverified'}"
            )
        try:
            return self._source_binding.read_bytes(relative, max_bytes=max_bytes)
        except Exception as exc:
            self.source_error = str(exc)
            raise

    def borrow_source_reader(self) -> RepositorySourceReader:
        """Borrow the exact source reader retained by this context owner."""

        if self._source_binding is None or not self._source_binding.usable:
            raise RuntimeError(
                f"source reads are unavailable: {self.source_error or 'unverified'}"
            )
        return self._source_binding.borrow_reader()

    def search_grep_jev(self, query: str, **options: Any):
        """Run the explicit remote route only against this context's source."""
        from ..agent.runtime.grep_jev import GrepJevRetriever

        if self.grep_jev is None or self._source_binding is None:
            raise RuntimeError("grep → Jev requires configured, authenticated source")
        return GrepJevRetriever(self.grep_jev).search(
            self._source_binding, query, **options
        )

    def verify_source_status(self) -> bool:
        """Refresh whole-tree source truth before publishing verified status."""

        source = self._source_binding
        if source is None:
            return False
        try:
            source.authenticated_identity_snapshot()
        except Exception as exc:
            self.source_error = source.failure_reason or str(exc)
            return False
        self.source_error = None
        return True

    @contextmanager
    def indexed_query(self) -> Iterator[None]:
        """Deliver local indexed facts only while their source remains current.

        A query owns runtime resources until its final source check accepts
        the result; close waits on the same query lock. Lock order is query,
        then view (when needed), then source verification. Session bookkeeping
        uses only the view lock, so workers must not retain it while calling
        providers: that would block the MCP event loop on session lookup.
        A mid-query edit discards the result. Portable artifacts retain snapshot
        semantics;
        grep/Jev captures current source independently on each request.
        """

        with self._query_lock:
            if (
                self.artifact is not None
                or self._artifact_binding is not None
                or self.grep_jev is not None
            ):
                yield
                return
            source = self._source_binding
            recovery = (
                "Run `codenib codegraph init` for this repository and retry; "
                "this MCP connection reloads rebuilt indexes. "
                if self._local_manifest_path is not None
                else "Run `codenib codegraph init` for this repository and "
                "restart its CodeNib MCP server. "
            )
            if source is None:
                raise StaleSourceError(
                    "Indexed source is unavailable. " + recovery,
                    self.source_error or "source binding is unverified",
                )

            def require_current_source() -> None:
                try:
                    source.verify_snapshot()
                except (OSError, RuntimeError, ValueError) as exc:
                    self.source_error = source.failure_reason or str(exc)
                    failure = StaleSourceError(
                        "Indexed source changed. " + recovery, self.source_error
                    )
                    # Authentication revokes source authority immediately. The
                    # worker owns only an immutable copy; reap it before this
                    # failed query returns, rather than retaining its analysis
                    # memory until a later rebuild or transport disconnect.
                    try:
                        self.close_source_definition_provider()
                    except Exception as cleanup:
                        failure.source_definition_cleanup_error = cleanup
                        _attach_context_cleanup_owner(failure, self)
                    raise failure from exc

            require_current_source()
            try:
                yield
            finally:
                # Verify on failure too, without poisoning unchanged source
                # merely because a provider rejected a query or was cancelled.
                require_current_source()

    @classmethod
    def load(
        cls,
        manifest_path: RepoManifest | str | Path,
        *,
        views: Iterable[str] | None = None,
        artifact: Mapping[str, Any] | None = None,
        artifact_binding: ContextArtifactBinding | None = None,
        artifact_reader: PublicationDirectoryReader | None = None,
        native_index_authorization: NativeIndexAuthorization | None = None,
        source_binding: RepositorySourceBinding | None = None,
        allow_lagging_graph: bool = False,
        _context_owner: Callable[[ServerContext], None] | None = None,
    ) -> ServerContext:
        """Load a manifest and the selected runtime views.

        ``views=None`` preserves the MCP server's load-all behavior. Explicit
        selections avoid importing or starting unrelated view runtimes. Each
        selected view is loaded independently; a failure in one does not block
        the others. Failed views are recorded in ``errors``.

        ``allow_lagging_graph`` lets an interactive local connection serve a
        symbol graph built before the latest source edits, together with the
        list of files it is behind on (``symbol_graph_lag``). Every other
        caller keeps the strict rule: a graph is loaded only for the exact
        indexed source.
        """
        ctx: ServerContext | None = None
        try:
            if (
                artifact_reader is not None
                and type(artifact_reader) is not PublicationDirectoryReader
            ):
                raise TypeError(
                    "authenticated artifact reader must use the exact reader type"
                )
            if artifact_reader is not None and artifact_binding is None:
                raise ValueError(
                    "an authenticated artifact reader requires its verified binding"
                )
            selected = _resolve_views(views)
            artifact_origin = artifact is not None or artifact_binding is not None
            if artifact_origin and native_index_authorization is not None:
                raise ValueError(
                    "portable artifact contexts cannot authorize native vector parsing"
                )
            if artifact_origin:
                disallowed = selected - _PORTABLE_ARTIFACT_RUNTIME_VIEWS
                if views is not None and disallowed:
                    raise ValueError(
                        "portable artifact contexts cannot load native views: "
                        + ", ".join(sorted(disallowed))
                    )
                selected &= _PORTABLE_ARTIFACT_RUNTIME_VIEWS
            if artifact_binding is not None:
                if (
                    not isinstance(manifest_path, RepoManifest)
                    or manifest_path.to_dict() != artifact_binding.manifest.to_dict()
                ):
                    raise ValueError(
                        "artifact runtime manifest must come from its verified binding"
                    )
                manifest = artifact_binding.manifest
            else:
                manifest = (
                    manifest_path
                    if isinstance(manifest_path, RepoManifest)
                    else RepoManifest.load(manifest_path)
                )

            ctx = cls(
                manifest=manifest,
                artifact=dict(artifact) if artifact is not None else None,
                _native_index_authorization=native_index_authorization,
                _artifact_binding=artifact_binding,
                _source_binding=None,
            )
            ctx._allow_lagging_graph = bool(allow_lagging_graph) and not (
                artifact_origin
            )
            if _context_owner is not None:
                if not callable(_context_owner):
                    raise TypeError("context owner must be callable")
                # Publish the context in a stable caller-owned slot before it
                # acquires any runtime resource.  A cancellation after a view
                # loader returns can then be reconciled by that owner instead
                # of dropping an unreturned live context.
                _context_owner(ctx)
            if artifact_binding is not None:
                artifact_binding.install_source_binding(
                    ctx._install_repository_source,
                    expected=source_binding,
                    require_expected=source_binding is not None,
                )
            else:
                ctx._install_repository_source(source_binding)
            owned_source = ctx._source_binding

            if owned_source is not None:
                from ..compiler.manifest_source import require_manifest_source_identity
                from ..source_fingerprint import (
                    is_secure_source_fingerprint_v2,
                    lexical_repository_path,
                )

                source_identity = owned_source.authenticated_identity_snapshot()
                if (
                    not owned_source.usable
                    or not is_secure_source_fingerprint_v2(manifest.source_fingerprint)
                    or source_identity.root
                    != lexical_repository_path(manifest.repo_path)
                ):
                    raise ValueError(
                        "repository source authority does not match the manifest"
                    )
                require_manifest_source_identity(
                    source_identity,
                    manifest,
                    label="repository source authority",
                    mismatch_message=(
                        "repository source authority does not match the manifest"
                    ),
                )

            ctx.source_error = (
                None
                if owned_source is not None
                else "source binding has not been verified"
            )

            if artifact_reader is None:
                ctx.load_views(selected)
            else:
                ctx.load_views(selected, artifact_reader=artifact_reader)
            ctx.configure_lsp_provider(
                allow_native=False,
                native_disabled_reason=(
                    "portable_artifact_uses_persisted_graph"
                    if artifact_origin
                    else "local_source_not_verified"
                ),
            )

            cap_summary = {k: v for k, v in manifest.capabilities.items() if v}
            loaded = [
                view
                for view, _ in _VIEW_LOADERS
                if getattr(ctx, view, None) is not None
            ]
            logger.info(
                "ServerContext ready  repo=%s  commit=%s  requested=%s  loaded=%s  "
                "capabilities=%s  errors=%s",
                manifest.repo_path,
                manifest.commit[:8] if manifest.commit else "N/A",
                sorted(selected),
                loaded or "none",
                cap_summary or "none",
                list(ctx.errors) or "none",
            )
            return ctx
        except BaseException as primary:  # noqa: B036 - preserve primary
            from ..artifacts.runtime import (
                _raise_source_cleanup_failure,
                _source_cleanup_owner_is_pending,
            )

            runtime_cleanup_failure: BaseException | None = None
            if ctx is not None:
                try:
                    ctx.close()
                except BaseException as exc:  # noqa: B036 - retain source priority
                    _attach_context_cleanup_owner(exc, ctx)
                    _attach_context_cleanup_owner(primary, ctx)
                    runtime_cleanup_failure = exc
            cleanup_source = (
                ctx._source_binding
                if ctx is not None and ctx._source_binding is not None
                else (
                    source_binding
                    if artifact_binding is None
                    and _source_cleanup_owner_is_pending(source_binding)
                    else None
                )
            )
            cleanup_failure = runtime_cleanup_failure
            if cleanup_source is not None:
                try:
                    cleanup_source.close()
                except BaseException as exc:  # noqa: B036 - apply shared priority
                    cleanup_failure = _retain_context_cleanup_failure(
                        cleanup_failure,
                        "source cleanup retry also failed",
                        exc,
                    )
            pending_owner = (
                cleanup_source
                if _source_cleanup_owner_is_pending(cleanup_source)
                else None
            )
            _raise_source_cleanup_failure(
                primary,
                cleanup_failure,
                pending_owner,
            )

    @property
    def loaded_views(self) -> frozenset[str]:
        """Return the runtime views currently available in this context."""

        return frozenset(
            view
            for view, _loader_name in _VIEW_LOADERS
            if getattr(self, view, None) is not None
        )

    def load_views(
        self,
        views: Iterable[str],
        *,
        native_index_authorization: NativeIndexAuthorization | None = None,
        artifact_reader: PublicationDirectoryReader | None = None,
    ) -> Dict[str, str]:
        """Load additional manifest views without disturbing loaded resources.

        View dependencies are resolved in the same way as :meth:`load`. The
        operation is idempotent and serialized so query-time planners can
        safely request only the backends selected for a query. The returned
        mapping contains requested views that remain unavailable.
        """

        selected = _resolve_views(views)
        with self._view_lock:
            if (
                artifact_reader is not None
                and type(artifact_reader) is not PublicationDirectoryReader
            ):
                raise TypeError(
                    "authenticated artifact reader must use the exact reader type"
                )
            if artifact_reader is not None and self._artifact_binding is None:
                raise ValueError(
                    "an authenticated artifact reader requires its verified binding"
                )
            artifact_origin = (
                self.artifact is not None or self._artifact_binding is not None
            )
            if artifact_origin:
                disallowed = selected - _PORTABLE_ARTIFACT_RUNTIME_VIEWS
                if disallowed:
                    raise ValueError(
                        "portable artifact contexts cannot load native views: "
                        + ", ".join(sorted(disallowed))
                    )
                if (
                    native_index_authorization is not None
                    or self._native_index_authorization is not None
                ):
                    raise ValueError(
                        "portable artifact contexts cannot authorize native parsing"
                    )
            if native_index_authorization is not None:
                self._native_index_authorization = native_index_authorization
            for view, loader_name in _VIEW_LOADERS:
                if view not in selected or getattr(self, view, None) is not None:
                    continue
                if view == "bm25" and artifact_reader is not None:
                    self._load_bm25(artifact_reader=artifact_reader)
                else:
                    getattr(self, loader_name)()
                if getattr(self, view, None) is not None:
                    self.errors.pop(view, None)
            if "symbol_graph" in selected:
                self.configure_lsp_provider(
                    allow_native=self._lsp_allow_native,
                    native_disabled_reason=self._lsp_native_disabled_reason,
                )
            return {
                view: self.errors.get(view, "view did not load")
                for view in selected
                if getattr(self, view, None) is None
            }

    def close(self, *, _preserve_explore_session: bool = False) -> None:
        """Release runtime resources owned by this context.

        Only the serialized MCP reloader preserves a connection runtime; it
        transfers that ledger/barrier to the replacement after cleanup succeeds.
        Normal close still ends the session and releases every resource.
        """

        with self._query_lock, self._view_lock:
            deferred: BaseException | None = None
            if not _preserve_explore_session:
                try:
                    self.end_explore_session()
                except BaseException as exc:  # noqa: B036 - visit every runtime owner
                    deferred = exc
            try:
                self.close_source_definition_provider()
            except BaseException as exc:  # noqa: B036 - retain source and child
                deferred = _retain_context_cleanup_failure(
                    deferred, "source definition cleanup also failed", exc
                )
            self.lsp_provider = None
            if self.zoekt is not None:
                try:
                    _stop_zoekt(self.zoekt)
                except BaseException as exc:  # noqa: B036 - continue cleanup
                    deferred = _retain_context_cleanup_failure(
                        deferred,
                        "Zoekt cleanup also failed",
                        exc,
                    )
                else:
                    self.zoekt = None
            if self.zoekt is None and self._zoekt_snapshot is not None:
                try:
                    self._zoekt_snapshot.close()
                except BaseException as exc:  # noqa: B036 - continue cleanup
                    deferred = _retain_context_cleanup_failure(
                        deferred,
                        "Zoekt shard snapshot cleanup also failed",
                        exc,
                    )
                if self._zoekt_snapshot.closed:
                    self._zoekt_snapshot = None
            if self.vector is not None:
                try:
                    _close_vector(self.vector)
                except BaseException as exc:  # noqa: B036 - continue cleanup
                    deferred = _retain_context_cleanup_failure(
                        deferred,
                        "vector cleanup also failed",
                        exc,
                    )
                else:
                    self.vector = None
            if (
                self._source_binding is not None
                and self._source_definition_provider is None
            ):
                try:
                    self._source_binding.close()
                except BaseException as exc:  # noqa: B036 - preserve retry owner
                    deferred = _retain_context_cleanup_failure(
                        deferred,
                        "source cleanup also failed",
                        exc,
                    )
                if self._source_binding.closed:
                    self._source_binding = None
                    self.source_error = "source binding is closed"
            if deferred is not None:
                _attach_context_cleanup_owner(deferred, self)
                raise deferred

    def enable_source_definition_provider(self) -> bool:
        """Select a lazy candidate worker only for a verified local Python source.

        The serialized MCP preparer calls this before a positional definition.
        Missing software simply keeps the existing complete-graph route; no
        install or provider network request occurs inside a source lease.
        """
        from ..agent.source_definitions import (
            SourceDefinitionProvider,
            managed_definition_runtime,
        )
        from ..languages import normalize_graph_language

        with self._query_lock:
            if (
                not self._defer_graph
                or not self._lsp_allow_native
                or not self.source_verified
                or self._local_manifest_path is None
                or self.symbol_graph is not None
                or self.artifact is not None
                or self._artifact_binding is not None
                or self.grep_jev is not None
                or not self.manifest.languages
                or any(
                    normalize_graph_language(language) != "python"
                    for language in self.manifest.languages
                )
            ):
                return False
            if self._source_definition_provider is None:
                runtime = managed_definition_runtime()
                if runtime is None:
                    return False
                self._source_definition_provider = SourceDefinitionProvider(
                    self._source_binding, self.manifest.source_fingerprint, runtime
                )
            if self._source_definition_provider.status not in ("available", "ok"):
                return False
            self.lsp_provider = self._source_definition_provider
            self.lsp_provider_selection = self.lsp_provider.selection()
            return True

    def close_source_definition_provider(self) -> None:
        """Reap the owned worker before graph compilation or source release.

        Lock order is the caller's MCP context lock, then this query lock,
        then bounded worker I/O. No source lease is held during shutdown.
        A failed close keeps this field and the source binding for retry.
        """
        with self._query_lock:
            provider = self._source_definition_provider
            if provider is None:
                return
            try:
                provider.close()
            except BaseException as exc:  # noqa: B036 - retain cleanup owner
                provider.status = "cleanup_pending"
                self.lsp_provider_selection = provider.selection()
                _attach_context_cleanup_owner(exc, self)
                if isinstance(exc, Exception):
                    failure = IndexedQueryError(
                        "Source definition cleanup did not finish. Retry this query; "
                        "its worker and source remain owned and graph results "
                        "were not delivered.",
                        str(exc),
                    )
                    _attach_context_cleanup_owner(failure, self)
                    raise failure from exc
                raise
            self._source_definition_provider = None
            if self.lsp_provider is provider:
                self.lsp_provider = None
                self.lsp_provider_selection = {
                    "status": "unavailable",
                    "backend": "unavailable",
                    "fallback_reason": "source_definition_worker_closed",
                    "capabilities": {
                        "definition": False,
                        "references": False,
                        "route": False,
                    },
                }

    def begin_explore_session(self) -> ExploreSessionRuntime:
        """Create fresh state for one stdio connection.

        Stdio normally has one live connection per process. Replacing any
        previous runtime keeps reconnects fail-closed even when an embedding
        application reuses the same :class:`ServerContext`.
        """

        from .explore_session import ExploreSessionRuntime

        with self._view_lock:
            previous = self.explore_runtime
            runtime = ExploreSessionRuntime()
            self.explore_runtime = runtime
            self._explore_loop = _running_event_loop()
            if previous is not None:
                previous.close()
            return runtime

    def ensure_explore_session(
        self, *, _loop: asyncio.AbstractEventLoop | None = None
    ) -> ExploreSessionRuntime:
        """Return the connection runtime, creating one for direct embeddings."""

        from .explore_session import ExploreSessionRuntime

        with self._view_lock:
            loop = _loop if _loop is not None else _running_event_loop()
            if self.explore_runtime is None or (
                loop is not None
                and self._explore_loop is not None
                and loop is not self._explore_loop
            ):
                previous = self.explore_runtime
                self.explore_runtime = ExploreSessionRuntime()
                if previous is not None:
                    previous.close()
            if loop is not None:
                self._explore_loop = loop
            return self.explore_runtime

    def end_explore_session(self, runtime: ExploreSessionRuntime | None = None) -> None:
        """Discard one connection's ledger without clearing a newer runtime."""

        with self._view_lock:
            current = self.explore_runtime
            if current is None or (runtime is not None and current is not runtime):
                return
            current.close()
            self.explore_runtime = None
            self._explore_loop = None

    def configure_lsp_provider(
        self,
        *,
        allow_native: bool,
        native_disabled_reason: str = "native_provider_not_authorized",
    ) -> Dict[str, Any]:
        """Bind a runtime-only provider without mutating persisted artifacts."""

        from ..agent.lsp_provider import select_checkout_lsp_provider

        self._lsp_allow_native = allow_native
        self._lsp_native_disabled_reason = native_disabled_reason
        provider, selection = select_checkout_lsp_provider(
            project_root=self.manifest.repo_path,
            languages=self.manifest.languages,
            symbol_graph=self.symbol_graph,
            source_selection=(
                self.manifest.source_selection or DEFAULT_REPOSITORY_SOURCE_SELECTION
            ),
            allow_native=allow_native,
            native_disabled_reason=native_disabled_reason,
        )
        self.lsp_provider = provider
        self.lsp_provider_selection = selection
        return dict(selection)

    @classmethod
    def validate_views(
        cls,
        manifest: RepoManifest | str | Path,
        *,
        views: Iterable[str],
        native_index_authorization: NativeIndexAuthorization | None = None,
    ) -> Dict[str, str]:
        """Open selected artifacts without initializing a vector query model.

        The returned mapping contains only unavailable views. Vector indexes
        follow the normal FAISS/document load path with a fixed-dimension
        embedding probe. Temporary vector and Zoekt resources are released
        before returning.
        """

        selected = _resolve_views(views)
        resolved_manifest = (
            manifest
            if isinstance(manifest, RepoManifest)
            else RepoManifest.load(manifest)
        )
        ctx = cls(
            manifest=resolved_manifest,
            _native_index_authorization=native_index_authorization,
        )
        available: set[str] = set()
        try:
            for view, loader_name in _VIEW_LOADERS:
                if view not in selected:
                    continue
                loader = getattr(ctx, loader_name)
                if view == "vector":
                    loader(probe=True)
                else:
                    loader()
                if getattr(ctx, view, None) is not None:
                    available.add(view)
            return {
                view: ctx.errors.get(view, "view did not load")
                for view in selected
                if view not in available
            }
        finally:
            active_failure = sys.exc_info()[1]
            try:
                ctx.close()
            except BaseException as cleanup_failure:  # noqa: B036 - keep priority
                if active_failure is None:
                    raise
                preferred = _retain_context_cleanup_failure(
                    active_failure,
                    "view validation cleanup also failed",
                    cleanup_failure,
                )
                _attach_context_cleanup_owner(preferred, ctx)
                if preferred is cleanup_failure:
                    raise cleanup_failure from active_failure

    # ------------------------------------------------------------------
    # Private loaders
    # ------------------------------------------------------------------

    def _load_symbol_graph(self) -> None:
        entry = self.manifest.indexes.get("symbol_graph")
        if not entry:
            return
        delta = None
        if not self.manifest.index_is_current("symbol_graph"):
            delta = self._lagging_graph_delta(entry)
            if delta is None:
                return
        try:
            from ..compiler.graph_artifact import load_authenticated_graph_artifact

            graph = load_authenticated_graph_artifact(entry)
            if delta is not None:
                from .graph_lag import graph_source_lag

                self.symbol_graph_lag = graph_source_lag(
                    graph,
                    base_commit=entry.commit,
                    base_source_fingerprint=entry.source_fingerprint,
                    delta=delta,
                )
                logger.info(
                    "symbol_graph lags the source by %d file(s)",
                    self.symbol_graph_lag.file_count,
                )
            self.symbol_graph = graph
            logger.info("Loaded symbol_graph from %s", entry.path)
        except Exception as exc:
            self.errors["symbol_graph"] = str(exc)
            logger.warning("Failed to load symbol_graph: %s", exc)

    def _lagging_graph_delta(self, entry: Any) -> SourceDelta | None:
        """Name what changed since a stale graph was built, or refuse it.

        Only a complete graph whose build-time source inventory is still
        receipted qualifies, and only against verified current source. Any
        doubt returns ``None`` and the graph stays unloaded, as before.
        """

        source = self._source_binding
        if (
            not self._allow_lagging_graph
            or source is None
            or not source.usable
            or self.manifest.lagging_index_entry("symbol_graph") is not entry
            or entry.config.get("allow_partial_languages") is not False
            or entry.config.get("allow_partial_index") is not False
        ):
            return None
        from ..compiler.source_inventory import (
            SOURCE_INVENTORY_METADATA_KEY,
            load_source_inventory,
            source_delta,
        )

        try:
            indexed = load_source_inventory(
                Path(entry.path).parent,
                entry.metadata.get(SOURCE_INVENTORY_METADATA_KEY),
                source_fingerprint=entry.source_fingerprint,
            )
            current = {
                record.path: record.sha256
                for record in source.authenticated_identity_snapshot().file_records
            }
        except (OSError, RuntimeError, ValueError) as exc:
            logger.info("Stale symbol_graph not served: %s", exc)
            return None
        return source_delta(indexed, current)

    def _load_bm25(
        self,
        *,
        artifact_reader: PublicationDirectoryReader | None = None,
    ) -> None:
        entry = self.manifest.indexes.get("bm25")
        if not entry or not self.manifest.index_is_current("bm25"):
            return
        try:
            from ..index.sparse_idx import BM25CodeIndexer
            from ..index.sparse_idx.bm25_index import SOURCE_MODE_PERSISTED_ONLY

            indexer = BM25CodeIndexer()
            if self._artifact_binding is None:
                if self.artifact is not None:
                    raise ValueError(
                        "portable BM25 loading requires a verified artifact binding"
                    )
                require_bm25_manifest_artifact(entry)
                indexer.load_index(entry.path)
            else:
                artifact = self._artifact_binding.artifact

                def load_portable_bm25(
                    reader: PublicationDirectoryReader,
                ) -> None:
                    metadata = _load_artifact_bm25_metadata(
                        reader.read_bytes(
                            "views/bm25/bm25_metadata.json",
                            max_bytes=_MAX_ARTIFACT_METADATA_BYTES,
                        )
                    )
                    with reader.open_authenticated_file(
                        "views/bm25/documents.json",
                        max_bytes=_MAX_ARTIFACT_DOCUMENTS_BYTES,
                    ) as documents:
                        indexer.load_index_values(
                            iter_bounded_json_array(
                                documents,
                                label="portable artifact BM25 documents",
                            ),
                            metadata,
                            source_mode=SOURCE_MODE_PERSISTED_ONLY,
                        )

                if artifact_reader is not None:
                    observed = artifact_reader._require_expected_ownership_token()
                    if observed != artifact.ownership:
                        raise ValueError(
                            "authenticated artifact reader ownership does not match "
                            "its verified binding"
                        )
                    load_portable_bm25(artifact_reader)
                elif self._artifact_binding._requires_authenticated_reader:
                    raise ValueError(
                        "reader-bound portable BM25 loading requires a fresh "
                        "authenticated publication reader"
                    )
                else:
                    reopen_authenticated_directory(
                        artifact.root,
                        artifact.ownership,  # type: ignore[arg-type]
                        load_portable_bm25,
                    )
            if self._source_binding is not None:
                indexer.bind_repository_source(self._source_binding)
            else:
                indexer.project_root = None
                indexer.source_mode = SOURCE_MODE_PERSISTED_ONLY
            self.bm25 = indexer
            logger.info("Loaded BM25 index from %s", entry.path)
        except Exception as exc:
            self.errors["bm25"] = str(exc)
            logger.warning("Failed to load BM25 index: %s", exc)

    def _load_regex_index(self) -> None:
        """Regex index piggybacks on symbol_graph; no separate manifest entry.

        The index itself is built by the first regex search (``_LazyRegexIndex``).
        """
        if self.symbol_graph is None:
            return
        self.regex_index = _LazyRegexIndex(self.symbol_graph)

    def _load_zoekt(self) -> None:
        """Spawn a ``zoekt-webserver`` against the indexed shard directory.

        The Zoekt binary is a soft dependency. When the binary is missing
        or the webserver fails to come up, the failure is recorded in
        :attr:`errors` and ``self.zoekt`` stays ``None`` so the
        ``search_zoekt`` MCP tool can return a clear error.
        """
        entry = self.manifest.indexes.get("zoekt")
        if not entry or not self.manifest.index_is_current("zoekt"):
            return
        try:
            from ..compiler.zoekt_artifact import capture_authenticated_zoekt_snapshot

            snapshot = capture_authenticated_zoekt_snapshot(
                entry,
                install=self._install_zoekt_snapshot,
            )
        except Exception as exc:
            self.errors["zoekt"] = str(exc)
            logger.warning("Failed to authenticate Zoekt shards: %s", exc)
            return
        except BaseException:
            raise

        try:
            from ..index.trigram import ZoektSearcher, ZoektUnavailableError
        except Exception as exc:
            _close_zoekt_snapshot_after_failure(self, exc)
            self.errors["zoekt"] = str(exc)
            logger.warning("Failed to load Zoekt runtime: %s", exc)
            return

        searcher = None
        try:
            searcher = ZoektSearcher(index_dir=snapshot.search_path)
            searcher.start()
            snapshot.verify()
            port = searcher.port
            logger.info(
                "Started zoekt-webserver  shards=%s  port=%d",
                entry.path,
                port,
            )
            self.zoekt = searcher
        except ZoektUnavailableError as exc:
            if searcher is not None:
                _stop_zoekt_after_failure(self, searcher, exc)
            _close_zoekt_snapshot_after_failure(self, exc)
            self.errors["zoekt"] = str(exc)
            logger.warning("Zoekt unavailable: %s", exc)
        except Exception as exc:
            if searcher is not None:
                _stop_zoekt_after_failure(self, searcher, exc)
            _close_zoekt_snapshot_after_failure(self, exc)
            self.errors["zoekt"] = str(exc)
            logger.warning("Failed to start zoekt-webserver: %s", exc)
        except BaseException as exc:  # noqa: B036 - cleanup then propagate
            if searcher is not None:
                _stop_zoekt_after_failure(self, searcher, exc)
            _close_zoekt_snapshot_after_failure(self, exc)
            raise

    def _load_vector(self, *, probe: bool = False) -> None:
        """Load vector embedding index if available."""
        entry = self.manifest.indexes.get("vector")
        if not entry or not self.manifest.index_is_current("vector"):
            return
        if self.artifact is not None or self._artifact_binding is not None:
            self.errors["vector"] = (
                "portable artifact contexts cannot use external authorization "
                "for native vector parsing"
            )
            logger.warning("Portable vector view remains native-parser inert")
            return
        if self._native_index_authorization is None:
            self.errors["vector"] = (
                "native vector parsing requires external authorization; "
                "portable artifacts remain inert by default"
            )
            logger.warning("Vector view is inert without external authorization")
            return

        vector = None
        try:
            from ..index.embedding.vector_store import CodeVectorStore

            cfg = entry.config
            require_authorized_vector_view(
                entry.path,
                self._native_index_authorization,
                cfg,
            )
            route = resolve_embedding_artifact_route(cfg)
            kwargs = route.embedding_backend_kwargs()
            if probe:
                kwargs["embedding"] = _DimensionProbeEmbedding(route.dimension)
            else:
                kwargs.update(route.client_kwargs())

            vector = CodeVectorStore(
                embedding_model=route.model,
                embedding_provider=route.provider,
                dimension=route.dimension,
                index_metric=cfg.get("index_metric", "ip"),
                store_path=entry.path,
                artifact_metadata=cfg,
                **kwargs,
            )

            # Load FAISS index from disk
            vector.load(
                native_index_authorization=self._native_index_authorization,
            )

            # Validate model consistency
            loaded_model = vector.embedding_model
            if loaded_model != route.model:
                raise RuntimeError(
                    f"Embedding model mismatch: manifest specifies "
                    f"{route.model!r}, but loaded store has {loaded_model!r}. "
                    f"Re-run indexing with the correct model."
                )

            stats = vector.get_stats()
            if stats["total_documents"] <= 0:
                raise RuntimeError("vector index contains no documents")
            self.vector = vector
            logger.info(
                "Loaded vector index from %s (%d docs, model=%s)",
                entry.path,
                stats["total_documents"],
                route.model,
            )
        except BaseException as exc:  # noqa: B036 - release unpublished native state
            if vector is not None:
                _close_vector_after_failure(vector, exc)
            self.vector = None
            if not isinstance(exc, Exception):
                raise
            self.errors["vector"] = str(exc)
            logger.warning("Failed to load vector index: %s", exc)
