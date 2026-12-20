# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""CodeNib MCP server - stdio transport.

Exposes vector (semantic), BM25, regex, and Zoekt trigram search over a
pre-built CodeNib index via the Model Context Protocol.

Usage::

    codenib-mcp --manifest /path/to/repo_manifest.json

Or as a module::

    python -m codenib.mcp.server --manifest /path/to/repo_manifest.json
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from threading import Event, RLock
from typing import TYPE_CHECKING, Annotated, Any, Callable, Literal, Optional

from pydantic import Field

from .._version import package_version
from ..compiler.manifest import RepoManifest
from ..locate import MAX_ISSUE_CHARS
from ..log_utils import set_console_log_level
from .context import IndexedQueryError, ServerContext, StaleSourceError
from .explore_bounds import (
    MAX_MCP_EXPLORE_PAYLOAD_BYTES,
    MAX_MCP_EXPLORE_TEXT_BYTES,
    TEXT_RESPONSE_MEASURE,
)
from .explore_session import ExploreSessionLedger, ExploreSessionRuntime
from .graph_lag import GraphSourceLag, annotate_graph_result
from .graph_warmup import FAILED, READY, RUNNING, GraphTarget, GraphWarmup
from .prompts import (
    CODENIB_EXPLORE_GUIDE,
    CODENIB_EXPLORE_INSTRUCTIONS,
    CODENIB_FULL_INSTRUCTIONS,
    CODENIB_GREP_INSTRUCTIONS,
    CODENIB_GUIDE,
)
from .tool_surface import (
    EXPLORE_OUTPUT_JSON,
    EXPLORE_OUTPUT_TEXT,
    EXPLORE_OUTPUTS,
    TOOL_SURFACE_EXPLORE,
    TOOL_SURFACE_FULL,
    TOOL_SURFACES,
    ToolSurfaceMCPServer,
)
from .tools._validation import (
    MAX_DEPENDENCY_EDGES,
    MAX_EXPLORE_WINDOWS,
    MAX_GRAPH_DEPTH,
    MAX_LSP_POSITION,
    MAX_LSP_QUERY_CHARS,
    MAX_LSP_SYMBOL_CHARS,
    MAX_REGEX_FILTER_CHARS,
    MAX_REGEX_PATTERN_CHARS,
    MAX_ROUTE_SYMBOLS,
    MAX_SEARCH_QUERY_CHARS,
    MAX_SOURCE_PATH_CHARS,
    MAX_TOOL_RESULTS,
)
from .tools.dependency import dependency_subgraph_impl
from .tools.explore import explore_context_impl
from .tools.locate import locate_files_impl
from .tools.lsp import lsp_definition_impl, lsp_references_impl, lsp_route_impl
from .tools.search import search_bm25_impl, search_context_impl, search_regex_impl
from .tools.search import search_semantic_impl as _search_semantic_impl
from .tools.search import search_zoekt_impl
from .tools.source import read_source_impl

if TYPE_CHECKING:
    from ..artifacts.runtime import ContextArtifactBinding
    from ..source_fingerprint import RepositorySourceBinding

logger = logging.getLogger(__name__)

# Historical embedders import ``MCPServer`` from this module. Keep that alias
# while specializing the server with opt-in tool visibility.
MCPServer = ToolSurfaceMCPServer

# Local rebuilds replace the context between indexed calls under this lock.
_ctx: Optional[ServerContext] = None
_context_lock = RLock()
# On-demand graph preparation runs here, outside ``_context_lock``.
_graph_warmup = GraphWarmup()
# How long one exploration call waits for a background graph before it
# answers from source alone. Explicit graph tools still wait for the build.
_EXPLORE_GRAPH_WAIT_SECONDS = 5.0
# Whether this server starts a background build at load and after reloads.
_warm_graph = False
# A refresh after edits waits this long for a graph build of the old source.
_REFRESH_WAIT_FOR_GRAPH_SECONDS = 30.0
# A provider that blocks queries while it builds rebuilds its graph only once
# the loaded one is more than this many source files behind.
_LAGGING_GRAPH_MAX_FILES = 50
_GRAPH_RESULT_TOOLS = (
    dependency_subgraph_impl,
    search_regex_impl,
    lsp_definition_impl,
    lsp_references_impl,
    lsp_route_impl,
)
_SearchText = Annotated[str, Field(min_length=1)]
_SearchQuery = Annotated[
    str,
    Field(min_length=1, max_length=MAX_SEARCH_QUERY_CHARS),
]
_IssueText = Annotated[str, Field(min_length=1, max_length=MAX_ISSUE_CHARS)]
_SearchTopK = Annotated[int, Field(ge=1, le=MAX_TOOL_RESULTS)]
_RegexPattern = Annotated[
    str,
    Field(min_length=1, max_length=MAX_REGEX_PATTERN_CHARS),
]
_RegexFilter = Annotated[str, Field(max_length=MAX_REGEX_FILTER_CHARS)]
_SearchLevel = Literal["l0", "l2"]
_FiniteScore = Annotated[float, Field(allow_inf_nan=False)]
_GraphDirection = Literal["impact", "dependencies", "both"]
_GraphDepth = Annotated[int, Field(ge=1, le=MAX_GRAPH_DEPTH)]
_DependencyEdges = Annotated[int, Field(ge=1, le=MAX_DEPENDENCY_EDGES)]
_PositiveLine = Annotated[int, Field(ge=1, le=MAX_LSP_POSITION)]
_Character = Annotated[int, Field(ge=0, le=MAX_LSP_POSITION)]
_LspFilePath = Annotated[str, Field(max_length=MAX_SOURCE_PATH_CHARS)]
_LspSymbol = Annotated[str, Field(max_length=MAX_LSP_SYMBOL_CHARS)]
_LspQuery = Annotated[str, Field(max_length=MAX_LSP_QUERY_CHARS)]
_RouteSymbols = Annotated[
    list[_LspSymbol],
    Field(max_length=MAX_ROUTE_SYMBOLS),
]
_SourcePath = Annotated[str, Field(min_length=1, max_length=MAX_SOURCE_PATH_CHARS)]
_ExploreTopK = Annotated[int, Field(ge=1, le=MAX_EXPLORE_WINDOWS)]
_ExploreBudget = Literal["fast", "balanced", "thorough"]


@asynccontextmanager
async def _mcp_lifespan(
    _server: Any,
) -> AsyncIterator[ExploreSessionRuntime | None]:
    """Own one fresh exploration runtime for each transport connection."""

    global _graph_warmup
    ctx = _ctx
    with _context_lock:
        if _graph_warmup.closed:
            _graph_warmup = GraphWarmup()
            if ctx is not None:
                _warm_loaded_graph(ctx)
    runtime = ctx.begin_explore_session() if ctx is not None else None
    warmup = _graph_warmup
    try:
        yield runtime
    finally:
        primary = sys.exc_info()[1]
        if ctx is not None and runtime is not None:
            ctx.end_explore_session(runtime)
            if _ctx is not None and _ctx is not ctx:
                _ctx.end_explore_session(runtime)
        try:
            await asyncio.to_thread(warmup.close)
            await asyncio.to_thread(_close_source_definition_sessions, ctx, runtime)
        except Exception as cleanup:
            if primary is None:
                raise
            primary.source_definition_cleanup_error = cleanup


def _close_source_definition_sessions(
    original: ServerContext | None, runtime: ExploreSessionRuntime | None
) -> None:
    """Wait for in-flight calls before closing either connection generation."""
    if runtime is None:
        return
    with _context_lock:
        for ctx in (original, _ctx if _ctx is not original else None):
            if isinstance(ctx, ServerContext) and (
                ctx.explore_runtime is None or ctx.explore_runtime is runtime
            ):
                ctx.close_source_definition_provider()


def get_context() -> ServerContext:
    """Return the loaded ServerContext or raise if uninitialized."""
    if _ctx is None:
        raise RuntimeError("ServerContext not initialized. Call init_server() first.")
    return _ctx


def _indexed_tool_call(function: Callable[..., Any], ctx: ServerContext, *args) -> Any:
    """Keep one index generation alive through the final source check.

    Local refresh and indexed calls share ``_context_lock``. A replacement
    becomes visible at ``_ctx = new_context`` only after loading/authentication
    and old-runtime cleanup. A queued call follows that replacement, never the
    closed context it captured earlier. Lock order is context, compiler (while
    loading), then query/view/source; the compiler lock is released before old
    context cleanup. Failed loading retains the existing context and uses the
    startup loader's retryable cleanup ownership.

    In ``--defer-graph`` mode a query against edited source re-indexes
    retrieval for the current checkout, reloads, and runs once more; the
    rebuilt views verify the new source like any other generation.
    """

    with _context_lock:
        try:
            return _indexed_tool_call_once(function, ctx, *args)
        except StaleSourceError as stale:
            # A worker whose cleanup is still pending keeps the source until
            # the caller retries; never rebuild underneath it.
            if not _refreshes_edited_source() or getattr(
                stale, "source_definition_cleanup_error", None
            ):
                raise
            try:
                ctx = _refresh_edited_source()
            except IndexedQueryError:
                raise
            except Exception as failure:
                # Keep the original rejection and its recovery instruction.
                logger.warning("Retrieval refresh after an edit failed: %s", failure)
                raise stale from failure
        return _indexed_tool_call_once(function, ctx, *args)


def _indexed_tool_call_once(
    function: Callable[..., Any], ctx: ServerContext, *args
) -> Any:
    """Run one indexed call against the current published generation."""

    with _context_lock:
        ctx = _refresh_local_context(ctx)
        if function is explore_context_impl and len(args) > 5 and args[5] is None:
            # Resolve after refresh under the same lock as preparation. A cold
            # deferred query uses retrieval; a published complete graph is reused.
            include_dependencies = (
                not isinstance(ctx, ServerContext)
                or not ctx._defer_graph
                or bool(args[1])
                or _has_complete_graph(ctx)
                or _graph_lag(ctx) is not None
            )
            args = (*args[:5], include_dependencies, *args[6:])
        extra: dict[str, Any] = {}
        if function is explore_context_impl:
            ctx, pending = _prepare_explore_graph(ctx, args)
            if pending is not None:
                extra["graph_preparation"] = pending
            lag = _graph_lag(ctx)
            if lag is not None and (bool(args[1]) or args[5]):
                extra["graph_lag"] = lag
        else:
            ctx = _prepare_graph_for_call(function, ctx, args)
        from ..agent.source_definitions import SourceDefinitionUnavailable

        try:
            with ctx.indexed_query():
                result = function(ctx, *args, **extra)
            if getattr(ctx, "_source_definition_provider", None) is not None:
                ctx.lsp_provider_selection = ctx._source_definition_provider.selection()
                if function is lsp_definition_impl:
                    # Answered from live source, not from the older graph.
                    return result
            return _mark_graph_lag(function, ctx, result)
        except SourceDefinitionUnavailable as exc:
            # Only the admitted source worker may request this one graph retry.
            # Final original-source verification above runs before this catch;
            # stale source therefore cannot trigger an implicit rebuild.
            if function is not lsp_definition_impl or not ctx._defer_graph:
                raise
            reason = str(exc)
            ctx.close_source_definition_provider()
            ctx = _prepare_graph_for_call(function, ctx, args, force_graph=True)
            from ..agent.lsp_provider import StaticLSPProvider

            if isinstance(ctx.lsp_provider, StaticLSPProvider):
                ctx.lsp_provider.fallback_reason = "source_definition:" + reason
                ctx.lsp_provider_selection["fallback_reason"] = (
                    ctx.lsp_provider.fallback_reason
                )
            with ctx.indexed_query():
                return _mark_graph_lag(function, ctx, function(ctx, *args))


def _refreshes_edited_source() -> bool:
    current = _ctx
    return (
        isinstance(current, ServerContext)
        and current._defer_graph
        and current._local_manifest_path is not None
        and current.manifest.source_selection is not None
        and current.artifact is None
        and current.grep_jev is None
    )


def _refresh_edited_source() -> ServerContext:
    """Re-index retrieval for edited source and load it in this connection.

    The caller owns ``_context_lock``. A running graph build was started for
    the old source and its checkout guard will reject it, so wait a bounded
    time for it to release the compiler lock rather than racing it.
    """

    from ..codegraph_preparation import refresh_retrieval

    if _graph_warmup.wait(_REFRESH_WAIT_FOR_GRAPH_SECONDS) == RUNNING:
        raise IndexedQueryError(
            "Source changed while the graph was being prepared; retry the query "
            "in a moment."
        )
    current = get_context()
    manifest = current.manifest
    retrieval = manifest.indexes.get("bm25")
    mode = (
        retrieval.metadata.get("language_selection") if retrieval is not None else None
    )
    languages = list(manifest.languages)
    if mode == "auto":
        from ..languages import graph_indexer_path
        from ..repository_filters import detect_repository_languages

        languages = [
            language
            for language in detect_repository_languages(
                Path(manifest.repo_path),
                surface="graph",
                source_selection=manifest.source_selection,
            )
            if graph_indexer_path(language) is not None
        ]
        if not languages:
            raise IndexedQueryError(
                "No graph-capable source remains; run codegraph init"
            )
    refresh_retrieval(
        Path(manifest.repo_path),
        languages=languages,
        source_selection=manifest.source_selection,
        cache_dir=current._local_manifest_path.parent,
        language_selection=mode,
    )
    # Reload even when the manifest is unchanged: the new generation
    # recaptures the source binding that the stale check revoked.
    from filelock import Timeout

    current.ensure_explore_session()
    try:
        _init_server(current._local_manifest_path, _reload=True)
    except Timeout as exc:
        raise IndexedQueryError("Indexes are being rebuilt; retry the query") from exc
    except Exception as exc:
        raise IndexedQueryError(
            "Source changed again while retrieval was refreshed; retry the query.",
            str(exc),
        ) from exc
    reloaded = get_context()
    _warm_loaded_graph(reloaded)
    return reloaded


def _has_complete_graph(ctx: ServerContext) -> bool:
    """Whether a complete graph of the current source is loaded."""

    entry = ctx.manifest.indexes.get("symbol_graph")
    return (
        ctx.symbol_graph is not None
        and getattr(ctx, "symbol_graph_lag", None) is None
        and entry is not None
        and entry.config.get("allow_partial_languages") is False
        and entry.config.get("allow_partial_index") is False
    )


def _graph_lag(ctx: Any) -> GraphSourceLag | None:
    """The loaded graph's distance from the current source, if it has one."""

    lag = getattr(ctx, "symbol_graph_lag", None)
    if isinstance(lag, GraphSourceLag) and ctx.symbol_graph is not None:
        return lag
    return None


def _serves_lagging_graph(ctx: ServerContext) -> bool:
    """Answer from the older graph now, and catch up without blocking.

    A graph that names the files it is behind on is more useful than a wait
    of minutes. Where the provider can build beside live queries, the new
    graph is prepared in the background and replaces this one when it is
    published. Other providers must block queries while they build, so they
    rebuild only once the graph is more than ``_LAGGING_GRAPH_MAX_FILES``
    files behind.
    """

    lag = _graph_lag(ctx)
    if lag is None:
        return False
    if _builds_in_background(ctx):
        if lag.file_count and not _graph_warmup.handles(
            ctx.manifest.source_fingerprint
        ):
            try:
                _start_graph_warmup(ctx)
            except IndexedQueryError as exc:
                logger.warning("Graph preparation not started: %s", exc)
        return True
    return lag.file_count <= _LAGGING_GRAPH_MAX_FILES


def _mark_graph_lag(function: Callable[..., Any], ctx: Any, result: Any) -> Any:
    """Tell the caller which files a graph answer may be out of date for."""

    lag = _graph_lag(ctx)
    if lag is None or function not in _GRAPH_RESULT_TOOLS:
        return result
    return annotate_graph_result(result, lag)


def _builds_in_background(ctx: ServerContext) -> bool:
    """Whether queries can run while this repository's graph is built.

    Python indexing runs in a private mirror and never writes the checkout.
    Other providers may write temporary configuration into it, which
    concurrent source checks would reject, so their builds keep blocking
    the calls that need them.
    """

    return bool(ctx.manifest.languages) and set(ctx.manifest.languages) <= {"python"}


def _graph_target(ctx: ServerContext) -> GraphTarget:
    if ctx._local_manifest_path is None or ctx.manifest.source_selection is None:
        raise IndexedQueryError("On-demand graph preparation requires a local manifest")
    return GraphTarget(
        repository=Path(ctx.manifest.repo_path),
        languages=tuple(ctx.manifest.languages),
        source_selection=ctx.manifest.source_selection,
        source_fingerprint=ctx.manifest.source_fingerprint,
        cache_dir=ctx._local_manifest_path.parent,
    )


def _start_graph_warmup(ctx: ServerContext, *, force: bool = False) -> None:
    """Start the background build for the context's current source.

    The caller owns ``_context_lock``. Do not turn a query against changed
    source into an implicit rebuild. An actor cannot outlive its source
    generation or race a compiler that temporarily installs provider
    configuration, so the source-definition worker closes first and stays
    closed while the build runs. Cleanup failure stops here.
    """

    target = _graph_target(ctx)
    with ctx.indexed_query():
        pass
    ctx.close_source_definition_provider()
    _graph_warmup.start(target, force=force)


def _prepare_explore_graph(
    ctx: ServerContext, args
) -> tuple[ServerContext, dict[str, Any] | None]:
    """Use a ready graph, or answer from source while the graph is prepared.

    An exploration call that asks for relationships starts the background
    build when needed, then waits at most ``_EXPLORE_GRAPH_WAIT_SECONDS``.
    If the graph is not ready by then, the call proceeds on retrieval alone
    and the returned status tells the caller that relationships are pending
    (or why they are unavailable). The build continues after the call.
    """

    if not isinstance(ctx, ServerContext) or not ctx._defer_graph:
        return ctx, None
    if not (bool(args[1]) or args[5]) or _has_complete_graph(ctx):
        return ctx, None
    if _serves_lagging_graph(ctx):
        return ctx, None
    if not _builds_in_background(ctx):
        return _prepare_graph_for_call(explore_context_impl, ctx, args), None
    _start_graph_warmup(ctx)
    if _graph_warmup.wait(_EXPLORE_GRAPH_WAIT_SECONDS) == READY:
        ctx = _refresh_local_context(ctx)
        with ctx.indexed_query():
            pass
        if _has_complete_graph(ctx):
            return ctx, None
        status = _graph_warmup.status()
        status.update(state=FAILED, error="the prepared graph could not be loaded")
        return ctx, status
    return ctx, _graph_warmup.status()


def _prepare_graph_for_call(
    function, ctx: ServerContext, args, *, force_graph: bool = False
) -> ServerContext:
    """Build only for an opted-in graph request, then follow its publication.

    Explicit graph tools wait for the connection's single background build;
    concurrent requests therefore observe one preparation, and other
    processes reuse the compiler cache lock and update checks. The caller
    owns ``_context_lock`` while it waits. The build itself holds only the
    compiler lock, and it publishes through the manifest; this connection
    follows that publication through the normal authenticated reload.
    """
    if not isinstance(ctx, ServerContext) or not ctx._defer_graph:
        return ctx
    needs_graph = function in _GRAPH_RESULT_TOOLS or (
        function is explore_context_impl and (bool(args[1]) or args[5])
    )
    if not needs_graph or _has_complete_graph(ctx):
        return ctx
    if (
        not force_graph
        and function is lsp_definition_impl
        and len(args) == 5
        and bool(args[0])
        and args[1] is not None
        and args[2] is not None
        and not args[3]
        and not _graph_warmup.running()
        and ctx.enable_source_definition_provider()
    ):
        return ctx
    if _serves_lagging_graph(ctx):
        return ctx
    # The call has already followed any published build, so a missing graph
    # here needs a new one, as the synchronous preparation always did.
    _start_graph_warmup(ctx, force=True)
    if _graph_warmup.wait(None) != READY:
        raise IndexedQueryError(
            "On-demand graph preparation failed. Run `codenib codegraph init` "
            "and retry; graph results were not delivered.",
            _graph_warmup.status()["error"] or "graph preparation failed",
        )
    try:
        # A restored temporary provider config changes directory metadata.
        # The preparation guard retains the root and exact source bytes;
        # reload recaptures them rather than querying the old binding.
        ctx = _refresh_local_context(ctx)
        with ctx.indexed_query():
            pass
    except Exception as exc:
        raise IndexedQueryError(
            "On-demand graph preparation failed. Run `codenib codegraph init` "
            "and retry; graph results were not delivered.",
            str(exc),
        ) from exc
    if ctx.symbol_graph is None:
        raise IndexedQueryError(
            "Prepared graph could not be loaded. Run `codenib codegraph init` and retry."
        )
    return ctx


def _refresh_local_context(ctx: ServerContext) -> ServerContext:
    """Follow a published local rebuild without altering snapshot contexts.

    The caller owns ``_context_lock``. Reuse the startup loader and its exact
    source/artifact checks; this loader starts no indexing or model request.
    The surrounding indexed-tool call may prepare a graph on demand after
    verifying that the indexed source is still current.
    """

    if not isinstance(ctx, ServerContext) or ctx._local_manifest_path is None:
        return ctx
    current = get_context()
    if (
        current._local_manifest_path != ctx._local_manifest_path
        or current.manifest.repo_path != ctx.manifest.repo_path
    ):
        raise IndexedQueryError("MCP repository was reconfigured; retry the query")
    if _graph_warmup.running():
        # The background build holds the compiler lock and publishes at the
        # end. Keep serving the loaded views; the next call after it finishes
        # reloads. Each query still verifies its own source.
        return current
    path = current._local_manifest_path
    published = RepoManifest.load(path)
    if published.to_dict() != current.manifest.to_dict():
        from filelock import Timeout

        # Preserve the connection's ledger, call lock and abandoned-worker
        # barrier, including when the first explore call races this reload.
        current.ensure_explore_session()
        try:
            _init_server(path, _reload=True)
        except Timeout as exc:
            raise IndexedQueryError(
                "Indexes are being rebuilt; retry the query"
            ) from exc
        reloaded = get_context()
        _warm_loaded_graph(reloaded)
        return reloaded
    return current


# MCPServer configures the process-wide root logger while it is constructed.
# Keep imports safe for embedding applications; `main()` configures logging
# explicitly after parsing the requested CLI level.
_root_logger = logging.getLogger()
_import_logging_guard: logging.NullHandler | None = None
if not _root_logger.handlers:
    _import_logging_guard = logging.NullHandler()
    _root_logger.addHandler(_import_logging_guard)
try:
    mcp = MCPServer(
        "codenib",
        version=package_version(),
        instructions=CODENIB_FULL_INSTRUCTIONS,
        lifespan=_mcp_lifespan,
    )
finally:
    if _import_logging_guard is not None:
        _root_logger.removeHandler(_import_logging_guard)


def configure_tool_surface(value: str, *, preload_explore: bool = True) -> str:
    """Apply one surface consistently to discovery, calls, and instructions."""

    surface = mcp.set_tool_surface(value, preload_explore=preload_explore)
    mcp._lowlevel_server.instructions = (  # noqa: SLF001 - SDK has no setter
        CODENIB_EXPLORE_INSTRUCTIONS
        if surface == TOOL_SURFACE_EXPLORE
        else CODENIB_FULL_INSTRUCTIONS
    )
    return surface


def _finish_abandoned_explore_worker(
    runtime: ExploreSessionRuntime,
    worker: asyncio.Task[Any],
) -> None:
    """Consume a cancelled caller's worker and release its runtime barrier."""

    if runtime.pending_worker is worker:
        runtime.pending_worker = None
    if not worker.cancelled():
        worker.exception()


async def _wait_for_abandoned_explore_worker(
    runtime: ExploreSessionRuntime,
) -> None:
    """Keep backend access serialized after an earlier caller cancelled."""

    worker = runtime.pending_worker
    if worker is None:
        return
    try:
        # Wait for completion without propagating an abandoned worker's
        # cooperative CancelledError into its replacement caller. Cancelling
        # this wait still cancels the new caller, without cancelling the worker.
        await asyncio.wait({worker})
    finally:
        if worker.done() and runtime.pending_worker is worker:
            runtime.pending_worker = None


# ------------------------------------------------------------------
# Tools
# ------------------------------------------------------------------


@mcp.tool(
    name="explore_context",
    description=(
        "Explain how code in this repository fits together, or trace how a "
        "command, request or other entry point reaches the code behind a "
        "behavior or bug. Returns the definitions relevant to a question as "
        "current source windows grouped by file, with line ranges, plus the "
        "static callers and callees of the main symbols and the call chains from "
        "entry points to them. Use it before Grep and Read for questions that "
        "span functions or files, and again with the suspect function in symbols "
        "when diagnosing a bug; use Grep for an exact string. Put the question "
        "and any known names in query, and list known function or class names "
        "in symbols. "
        "budget is fast, balanced (default) or thorough and sets how much source "
        "comes back."
    ),
)
async def explore_context(
    query: _SearchQuery,
    symbols: _RouteSymbols | None = None,
    top_k: _ExploreTopK = 8,
    budget: _ExploreBudget = "balanced",
    direction: _GraphDirection = "both",
    include_dependencies: bool | None = None,
    filter_test: bool = False,
) -> dict[str, Any]:
    """Compose repository context and commit delivery history atomically."""

    ctx = get_context()
    # Reload cleanup holds the old view lock. Session lookup must wait in a
    # worker so cancellation/status remain responsive on the MCP event loop.
    runtime = await asyncio.to_thread(
        ctx.ensure_explore_session, _loop=asyncio.get_running_loop()
    )
    async with runtime.call_lock:
        await _wait_for_abandoned_explore_worker(runtime)
        cancelled = Event()

        def check_cancelled() -> None:
            if cancelled.is_set():
                raise asyncio.CancelledError()

        if ctx.grep_jev is not None:
            from .grep_jev import explore_repository

            work = asyncio.to_thread(
                explore_repository,
                ctx.manifest.repo_path,
                ctx.grep_jev,
                query,
                top_k=top_k,
                budget=budget,
                filter_test=filter_test,
                check_cancelled=check_cancelled,
            )
        else:
            work = asyncio.to_thread(
                _indexed_tool_call,
                explore_context_impl,
                ctx,
                query,
                symbols or (),
                top_k,
                budget,
                direction,
                include_dependencies,
                filter_test,
            )
        worker = asyncio.create_task(work)
        try:
            response = await asyncio.shield(worker)
        except asyncio.CancelledError:
            # An HTTP request may already be in flight, but cancellation stops
            # every later planning/scoring call and kills a running rg process.
            cancelled.set()
            # ``to_thread`` cannot stop an already-running function. Let it
            # finish read-only and never commit it. Cancellation remains
            # responsive; the next call waits on this worker before touching
            # the same providers.
            runtime.pending_worker = worker
            worker.add_done_callback(
                lambda completed: _finish_abandoned_explore_worker(
                    runtime,
                    completed,
                )
            )
            raise
        if mcp.explore_output == EXPLORE_OUTPUT_TEXT and ctx.grep_jev is None:
            return runtime.ledger.project(
                response,
                max_response_bytes=MAX_MCP_EXPLORE_TEXT_BYTES,
                response_measure=TEXT_RESPONSE_MEASURE,
            )
        return runtime.ledger.project(
            response, max_response_bytes=MAX_MCP_EXPLORE_PAYLOAD_BYTES
        )


@mcp.tool(
    name="search_context",
    description=(
        "Recommended ranked repository-context search. CodeNib selects and "
        "executes a deterministic BM25, dense, hybrid-RRF, or graph-expanded "
        "route from the loaded views and requested budget. Returns the selected "
        "plan, repository provenance, and source-linked results."
    ),
)
async def search_context(
    query: _SearchQuery,
    top_k: _SearchTopK = 10,
    budget: str = "balanced",
    level: _SearchLevel = "l2",
    filter_test: bool = False,
) -> dict[str, Any]:
    """Execute capability-aware ranked retrieval over loaded repository views."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        search_context_impl,
        _ctx,
        query,
        top_k,
        budget,
        level,
        filter_test,
    )


@mcp.tool(
    name="locate_files",
    description=(
        "Name the source files that an issue or bug report is about. Pass its full "
        "text once, before searching. The keyword index, the embedding index, and "
        "the commit history rank files separately, and their lists are combined. "
        "If agree is true, all three have the first file near the top: choose the "
        "files from the list without searching first. Otherwise search as usual "
        "and treat the list as a starting point."
    ),
)
async def locate_files(issue: _IssueText) -> dict[str, Any]:
    """Rank files for one issue and report whether the views agree."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(_indexed_tool_call, locate_files_impl, _ctx, issue)


@mcp.tool(
    name="search_semantic",
    description=(
        "Search codebase semantically using vector embeddings. "
        "Returns functions, classes, and methods ranked by semantic similarity. "
        "Best for natural language queries describing functionality or code snippets."
    ),
)
async def semantic_search(
    query: _SearchQuery,
    top_k: _SearchTopK = 10,
    level: _SearchLevel = "l2",
    score_threshold: _FiniteScore = 0.0,
) -> list[dict[str, Any]] | dict[str, str]:
    """Semantic search over indexed code using vector embeddings.

    Returns a list of code-node dicts; on missing vector index, returns
    ``{"error": ...}`` so callers can recover gracefully.
    """
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        _search_semantic_impl,
        _ctx,
        query,
        top_k,
        level if level else "l2",
        score_threshold if score_threshold > 0 else None,
    )


@mcp.tool(
    name="search_bm25",
    description=(
        "Search for code symbols using BM25 keyword retrieval. "
        "Returns functions, classes, and methods ranked by relevance "
        "with source content. Best for exact-name or keyword lookups. "
        "Prefer this over search_regex when you know the symbol name "
        "or have a natural-language description of what the code does."
    ),
)
async def search_bm25(
    query: _SearchQuery,
    top_k: _SearchTopK = 20,
    filter_test: bool = False,
) -> list[dict[str, Any]]:
    """BM25 keyword search over indexed code symbols."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call, search_bm25_impl, _ctx, query, top_k, filter_test
    )


@mcp.tool(
    name="search_regex",
    description=(
        "Search code graph nodes by regex pattern (grep-like). "
        "Supports file glob filtering and node type filtering. "
        "Returns matching file and symbol nodes with source content. "
        "Best for pattern-based searches across the codebase. "
        "Prefer search_bm25 when you know the exact name; "
        "prefer this when you need structural pattern matching."
    ),
)
async def search_regex(
    pattern: _RegexPattern,
    top_k: _SearchTopK = 20,
    file_glob: _RegexFilter = "",
    node_type: _RegexFilter = "",
    case_sensitive: bool = False,
) -> list[dict[str, Any]]:
    """Regex pattern search over code graph nodes."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        search_regex_impl,
        _ctx,
        pattern,
        top_k,
        file_glob or None,
        node_type or None,
        case_sensitive,
    )


@mcp.tool(
    name="search_zoekt",
    description=(
        "Search raw repository contents using a Zoekt trigram index. "
        "Returns file-level matches with line ranges and snippet content. "
        "Best for fast substring or regex lookups that span the whole "
        "repo (magic strings, comments, identifiers across files). "
        "Prefer search_bm25 for ranked symbol results or search_regex for "
        "file/symbol results bound to the CodeGraph."
    ),
)
async def search_zoekt(
    query: _SearchQuery,
    top_k: _SearchTopK = 20,
    file_filter: str = "",
) -> list[dict[str, Any]]:
    """Trigram-based search over raw repository contents."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        search_zoekt_impl,
        _ctx,
        query,
        top_k,
        file_filter or None,
    )


@mcp.tool(
    name="dependency_subgraph",
    description=(
        "Return a bounded indexed static-reference subgraph as nodes+edges JSON. "
        "direction='impact' follows incoming references; 'dependencies' follows "
        "outgoing references; 'both' follows both, up to depth hops. References "
        "can include calls, fields, type uses and function values; they do not "
        "prove invocation. External and dynamic calls may be missing. Inspect "
        "source call sites before describing runtime behavior. Legacy result "
        "direction labels callers/callees mean incoming/outgoing references; "
        "semantics reports their interpretation and coverage. max_nodes includes "
        "the queried root; max_edges separately bounds relationships. Symbols "
        "are fuzzy-matched; unresolved names return a note."
    ),
)
async def dependency_subgraph(
    symbol: _SearchText,
    direction: _GraphDirection = "both",
    depth: _GraphDepth = 2,
    max_nodes: _SearchTopK = 60,
    max_edges: _DependencyEdges = 400,
) -> dict[str, Any]:
    """Static-reference subgraph, bounded by node, edge and depth budgets."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        dependency_subgraph_impl,
        _ctx,
        symbol,
        direction,
        depth,
        max_nodes,
        max_edges,
    )


@mcp.tool(
    name="lsp_definition",
    description=(
        "Return compact definition locations from CodeNib's runtime LSP "
        "provider or persisted symbol graph fallback. Give file_path, "
        "1-based line and zero-based character for an exact position, "
        "or symbol for a static lookup. Results are locations only; call "
        "read_source before finalizing."
    ),
)
async def lsp_definition(
    file_path: _LspFilePath = "",
    line: _PositiveLine | None = None,
    character: _Character | None = None,
    symbol: _LspSymbol = "",
    top_k: _SearchTopK = 8,
) -> list[dict[str, Any]] | dict[str, str]:
    """Provider-backed definition lookup with persisted-graph fallback."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        lsp_definition_impl,
        _ctx,
        file_path,
        line,
        character,
        symbol,
        top_k,
    )


@mcp.tool(
    name="lsp_references",
    description=(
        "Return compact definition/reference locations from CodeNib's runtime "
        "LSP provider or persisted symbol graph fallback. Give file_path, "
        "1-based line and zero-based character for an exact position, "
        "or symbol for a static lookup. Results are locations only; call "
        "read_source before finalizing."
    ),
)
async def lsp_references(
    file_path: _LspFilePath = "",
    line: _PositiveLine | None = None,
    character: _Character | None = None,
    symbol: _LspSymbol = "",
    include_declaration: bool = True,
    top_k: _SearchTopK = 40,
) -> list[dict[str, Any]] | dict[str, str]:
    """Provider-backed reference lookup with persisted-graph fallback."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        lsp_references_impl,
        _ctx,
        file_path,
        line,
        character,
        symbol,
        include_declaration,
        top_k,
    )


@mcp.tool(
    name="lsp_route",
    description=(
        "Return compact route anchors from CodeNib's runtime LSP provider or "
        "persisted symbol graph fallback for symbol seeds, or use a query "
        "alone when no reliable symbol is known. Use this for a route map "
        "across endpoint, bridge/factory, provider/value, or type anchors. "
        "Results are locations only; call read_source before finalizing."
    ),
)
async def lsp_route(
    symbols: _RouteSymbols,
    query: _LspQuery = "",
    top_k: _SearchTopK = 12,
    include_neighbors: bool = True,
) -> list[dict[str, Any]] | dict[str, str]:
    """Provider-backed route map with persisted-graph fallback."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        lsp_route_impl,
        _ctx,
        symbols,
        query,
        top_k,
        include_neighbors,
    )


@mcp.tool(
    name="read_source",
    description=(
        "Read up to 200 lines authenticated by the retained source-content "
        "binding using a "
        "repository-relative POSIX path and 1-based inclusive line range. "
        "Responses are bounded; commit is display provenance, not attested."
    ),
)
async def read_source(
    file_path: _SourcePath,
    start_line: _PositiveLine = 1,
    end_line: _PositiveLine | None = None,
) -> dict[str, Any]:
    """Return one bounded window from content-authenticated source bytes."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(
        _indexed_tool_call,
        read_source_impl,
        _ctx,
        file_path,
        start_line,
        end_line,
    )


@mcp.tool(
    name="get_manifest",
    description=(
        "Return metadata about the indexed repository: path, commit, "
        "languages, available indexes, and capabilities."
    ),
)
async def get_manifest() -> dict[str, Any]:
    """Return the repo manifest as a dict."""
    if _ctx is None:
        raise RuntimeError("Server not initialized")
    return await asyncio.to_thread(_manifest_response)


def _manifest_response() -> dict[str, Any]:
    # Status must remain responsive while an indexed provider is running.
    # When busy, describe the last published context instead of waiting for
    # its query; a source check still marks any changed content unverified.
    acquired = _context_lock.acquire(blocking=False)
    try:
        ctx = get_context()
        if acquired:
            ctx = _refresh_local_context(ctx)
        return _manifest_response_for(ctx)
    finally:
        if acquired:
            _context_lock.release()


def _manifest_response_for(ctx: ServerContext) -> dict[str, Any]:
    source_verified = ctx.verify_source_status()
    result = ctx.manifest.to_dict()
    explore_runtime = getattr(ctx, "explore_runtime", None)
    explore_session = (
        explore_runtime.ledger.stats()
        if isinstance(explore_runtime, ExploreSessionRuntime)
        else ExploreSessionLedger().stats()
    )
    result["runtime"] = {
        "loaded_views": sorted(ctx.loaded_views),
        "view_errors": dict(sorted(ctx.errors.items())),
        "tool_surface": mcp.tool_surface,
        "graph_preparation": {
            "policy": "on-demand" if ctx._defer_graph else "prebuilt",
            "loaded": ctx.symbol_graph is not None,
            **(
                {"lag": _graph_lag(ctx).summary()}
                if _graph_lag(ctx) is not None
                else {}
            ),
        },
        "explore_session": explore_session,
        "source_read": {
            "verified": source_verified,
            "error": ctx.source_error,
            "verification_scope": ctx.source_verification_scope,
            "commit_verified": False,
            "checkout_state": "not-attested",
        },
        "lsp_provider": dict(ctx.lsp_provider_selection),
    }
    if ctx.artifact is not None:
        result["artifact"] = dict(ctx.artifact)
    return result


# ------------------------------------------------------------------
# Prompt resource
# ------------------------------------------------------------------


@mcp.prompt(
    name="codenib-guide",
    description="Guidance on how to use CodeNib search tools effectively.",
)
async def codenib_guide() -> str:
    if _ctx is not None and _ctx.grep_jev is not None:
        return CODENIB_GREP_INSTRUCTIONS
    if mcp.tool_surface == TOOL_SURFACE_EXPLORE:
        return CODENIB_EXPLORE_GUIDE
    return CODENIB_GUIDE


# ------------------------------------------------------------------
# Status (non-tool helper, used by tests and debugging)
# ------------------------------------------------------------------


def server_status() -> str:
    """Get server status and loaded indexes as readable text."""
    try:
        ctx = get_context()
        lines = [
            f"Repo: {ctx.manifest.repo_path}",
            f"Commit: {(ctx.manifest.commit or '')[:8]}",
            f"Languages: {', '.join(ctx.manifest.languages)}",
            "",
            "Indexes:",
        ]

        if ctx.vector is not None:
            stats = ctx.vector.get_stats()
            lines.append(
                f"  ✓ vector: {ctx.vector.embedding_model} "
                f"({stats['total_documents']} docs)"
            )
        else:
            lines.append("  ✗ vector: not_loaded")

        if ctx.bm25 is not None:
            lines.append("  ✓ bm25: loaded")
        else:
            lines.append("  ✗ bm25: not_loaded")

        if ctx.symbol_graph is not None:
            lines.append("  ✓ symbol_graph: loaded")
        else:
            lines.append("  ✗ symbol_graph: not_loaded")

        lsp_selection = ctx.lsp_provider_selection
        lines.append(
            "  lsp_provider: "
            f"{lsp_selection.get('backend', 'unavailable')} "
            f"({lsp_selection.get('status', 'unavailable')})"
        )

        if ctx.zoekt is not None:
            lines.append(f"  ✓ zoekt: port={ctx.zoekt.port}")
        else:
            lines.append("  ✗ zoekt: not_loaded")

        source_verified = ctx.verify_source_status()
        source_status = (
            "verified(content-bytes; commit=not-attested)"
            if source_verified
            else (ctx.source_error or "unverified")
        )
        lines.append(f"  source_read: {source_status}")

        return "\n".join(lines)
    except Exception as e:
        return f"Error getting status: {e}"


# ------------------------------------------------------------------
# CLI entry point
# ------------------------------------------------------------------

_CLI_NAMES = frozenset({"codenib-mcp"})


def _cli_program_name() -> str:
    invoked_name = Path(sys.argv[0]).name
    if invoked_name in _CLI_NAMES:
        return invoked_name
    return "codenib-mcp"


def _parse_args(
    argv: list[str] | None = None,
    *,
    prog: str | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog or _cli_program_name(),
        description="Start the CodeNib MCP server (stdio transport).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "manifest",
        nargs="?",
        type=str,
        help="Path to repo_manifest.json produced by IndexCompiler.",
    )
    parser.add_argument(
        "--manifest",
        dest="manifest_flag",
        type=str,
        help="Path to repo_manifest.json produced by IndexCompiler.",
    )
    parser.add_argument(
        "--artifact",
        type=str,
        help="Verified portable context artifact directory.",
    )
    parser.add_argument(
        "--repo",
        type=str,
        help="Exact repository checkout bound to --artifact.",
    )
    parser.add_argument(
        "--repository",
        type=str,
        help="Expected owner/repository identity for --artifact.",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level.",
    )
    parser.add_argument(
        "--tool-surface",
        choices=sorted(TOOL_SURFACES),
        default=TOOL_SURFACE_FULL,
        help="MCP tool discovery and call surface.",
    )
    parser.add_argument("--defer-graph", action="store_true")
    parser.add_argument(
        "--explore-output",
        choices=sorted(EXPLORE_OUTPUTS),
        default=EXPLORE_OUTPUT_TEXT,
        help=(
            "explore_context result form: readable text for agents, or "
            "structured JSON for programmatic clients."
        ),
    )
    parser.add_argument(
        "--retrieval-route",
        choices=("indexed", "grep-jev"),
        default="indexed",
        help="grep-jev searches --repo without indexes and uses your OpenRouter account",
    )
    parser.add_argument("--planner-model", default="anthropic/claude-sonnet-4.6")
    parser.add_argument("--max-cost-usd", type=float, default=0.10)
    parser.add_argument("--request-timeout", type=float, default=90.0)
    parser.add_argument("--include-tests", action="store_true")
    return parser.parse_args(argv)


def init_grep_jev_server(repository: str, config) -> None:
    """Configure the existing stdio server for source-only, user-funded search."""
    from ..source_fingerprint import lexical_repository_path

    config.credential()
    root = lexical_repository_path(repository)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("grep → Jev requires a regular repository directory")
    global _ctx
    if _ctx is not None:
        _ctx.close()
    _ctx = ServerContext(manifest=RepoManifest(repo_path=str(root)), grep_jev=config)
    configure_tool_surface(TOOL_SURFACE_EXPLORE, preload_explore=False)
    # Keep plan.retrieval's models and reported cost visible to the agent.
    mcp.set_explore_output(EXPLORE_OUTPUT_JSON)
    mcp._lowlevel_server.instructions = CODENIB_GREP_INSTRUCTIONS


def init_server(
    manifest_path: RepoManifest | str | Path,
    *,
    artifact: dict[str, Any] | None = None,
    artifact_binding: ContextArtifactBinding | None = None,
    source_binding: RepositorySourceBinding | None = None,
    defer_graph: bool = False,
    warm_graph: bool = False,
) -> None:
    """Initialize the global ServerContext from a manifest file.

    Loads the manifest and opens all available indexes in the
    module-level ``_ctx``. Safe to call from tests with a temporary
    manifest path. With ``defer_graph`` and ``warm_graph``, an incomplete
    graph starts preparing in the background as soon as the server loads.

    Raises:
        FileNotFoundError: if ``manifest_path`` does not exist.
    """
    global _graph_warmup, _warm_graph
    with _context_lock:
        if defer_graph and (
            isinstance(manifest_path, RepoManifest)
            or artifact is not None
            or artifact_binding is not None
        ):
            raise ValueError("--defer-graph requires a local manifest file")
        _graph_warmup.close()
        _graph_warmup = GraphWarmup()
        _init_server(
            manifest_path,
            artifact=artifact,
            artifact_binding=artifact_binding,
            source_binding=source_binding,
            _defer_graph=defer_graph,
        )
        # A build belongs to the context it was started for.
        _warm_graph = defer_graph and warm_graph
        ctx = get_context()
        ctx._defer_graph = defer_graph
        _warm_loaded_graph(ctx)


def _warm_loaded_graph(ctx: ServerContext) -> None:
    """Start the background build for a newly loaded incomplete graph."""

    if not _warm_graph or not ctx._defer_graph or _has_complete_graph(ctx):
        return
    if not _builds_in_background(ctx):
        return
    try:
        _start_graph_warmup(ctx)
    except IndexedQueryError as exc:
        # The next query reports the same source failure.
        logger.warning("Graph preparation not started: %s", exc)


def _init_server(
    manifest_path: RepoManifest | str | Path,
    *,
    artifact: dict[str, Any] | None = None,
    artifact_binding: ContextArtifactBinding | None = None,
    source_binding: RepositorySourceBinding | None = None,
    _reload: bool = False,
    _defer_graph: bool = False,
) -> None:
    """Load and publish under the caller's context lock; never build indexes."""

    global _ctx
    resolved_manifest_path: Path | None = None
    if isinstance(manifest_path, RepoManifest):
        manifest = manifest_path
        logger.info(
            "Loading in-memory manifest for %s@%s",
            manifest.repo_path,
            (manifest.commit or "")[:12],
        )
        compiler_lock = nullcontext()
    else:
        resolved = Path(manifest_path).resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Manifest not found: {resolved}")
        logger.info("Loading manifest from %s", resolved)
        resolved_manifest_path = resolved
        # A local manifest is an explicit administrator boundary. Serialize
        # capture and native loading with the same cache lock as IndexCompiler.
        # Artifact bindings intentionally skip this branch and remain inert.
        from filelock import FileLock

        compiler_lock = FileLock(
            str(resolved.parent / ".index-compiler.lock"),
            timeout=0 if _reload else -1,
        )

    from ..artifacts.runtime import (
        SourceBindingCleanupOwner,
        _raise_source_cleanup_failure,
        _source_cleanup_owner_is_pending,
    )

    capture_cleanup_owner: SourceBindingCleanupOwner | None = None
    new_context: ServerContext | None = None

    def close_capture_owner(
        primary: BaseException,
    ) -> tuple[BaseException | None, object | None]:
        """Close the preinstalled owner and identify any retry authority."""

        cleanup_failure: BaseException | None = None
        if capture_cleanup_owner is not None:
            try:
                capture_cleanup_owner.close()
            except BaseException as exc:  # noqa: B036 - caller selects priority
                cleanup_failure = exc
        pending_owner: object | None = None
        if _source_cleanup_owner_is_pending(capture_cleanup_owner):
            pending_owner = capture_cleanup_owner
        nested_owner = getattr(primary, "source_cleanup_owner", None)
        if pending_owner is None and _source_cleanup_owner_is_pending(nested_owner):
            pending_owner = nested_owner
        return cleanup_failure, pending_owner

    try:
        with compiler_lock:
            if resolved_manifest_path is not None:
                manifest = RepoManifest.load(resolved_manifest_path)
            if _reload:
                from ..source_fingerprint import lexical_repository_path

                if _ctx is None or lexical_repository_path(
                    manifest.repo_path
                ) != lexical_repository_path(_ctx.manifest.repo_path):
                    raise RuntimeError("Rebuilt manifest names a different repository")

            from ..compiler.manifest_source import (
                capture_repository_source_for_manifest,
                require_manifest_source_identity,
            )
            from ..source_fingerprint import is_secure_source_fingerprint_v2

            source_error: str | None = "source binding has not been verified"
            retained_source = (
                artifact_binding.source_binding
                if artifact_binding is not None
                else source_binding
            )
            verified = False
            if retained_source is not None and is_secure_source_fingerprint_v2(
                manifest.source_fingerprint
            ):
                retained_identity = retained_source.authenticated_identity_snapshot()
                require_manifest_source_identity(
                    retained_identity,
                    manifest,
                    label="MCP repository",
                    mismatch_message=(
                        "repository source bytes do not match the indexed content"
                    ),
                )
                verified = True
            native_authorization = None
            if verified:
                source_error = None
            elif resolved_manifest_path is not None:
                from ..source_fingerprint import lexical_repository_path

                repo_path = lexical_repository_path(manifest.repo_path)
                if not is_secure_source_fingerprint_v2(manifest.source_fingerprint):
                    source_error = (
                        "manifest has no trust-eligible source fingerprint v2"
                    )
                else:
                    capture_cleanup_owner = SourceBindingCleanupOwner()
                    try:
                        retained_source = capture_repository_source_for_manifest(
                            repo_path,
                            manifest,
                            exclude_roots=(resolved_manifest_path.parent,),
                            _source_owner=capture_cleanup_owner.retain,
                        )
                        retained_identity = (
                            retained_source.authenticated_identity_snapshot()
                        )
                        require_manifest_source_identity(
                            retained_identity,
                            manifest,
                            label="MCP repository",
                            mismatch_message=(
                                "repository source bytes do not match the indexed content"
                            ),
                        )
                    except BaseException as exc:  # noqa: B036 - preserve primary
                        cleanup_failure, pending_owner = close_capture_owner(exc)
                        retained_source = None
                        if (
                            not isinstance(exc, Exception)
                            or cleanup_failure is not None
                            or pending_owner is not None
                        ):
                            _raise_source_cleanup_failure(
                                exc,
                                cleanup_failure,
                                pending_owner,
                            )
                        source_error = str(exc)
                    else:
                        verified = True
                        source_error = None

                if verified and manifest.index_is_current("vector"):
                    from ..index.embedding.artifact_integrity import (
                        capture_authenticated_vector_view,
                    )
                    from ..native_index_authorization import (
                        _mint_trusted_local_admin_authorization,
                    )

                    entry = manifest.indexes["vector"]
                    with capture_authenticated_vector_view(entry.path) as vector_view:
                        native_authorization = _mint_trusted_local_admin_authorization(
                            vector_view.ownership,
                            view_type="vector",
                            semantic_contract=entry.config,
                            evidence=(
                                "local-admin-cli-intent",
                                "source-content-fingerprint-v2-bound",
                                "captured-vector-tree-subject",
                            ),
                        )

            if _reload and not verified:
                # A stale source, not a broken server: a deferred connection
                # refreshes retrieval for the edit and retries the query.
                raise StaleSourceError(
                    "Indexed source changed. Run `codenib codegraph init` and "
                    "retry; this MCP connection reloads rebuilt indexes.",
                    str(source_error),
                )

            new_context = ServerContext.load(
                manifest,
                artifact=artifact,
                artifact_binding=artifact_binding,
                native_index_authorization=native_authorization,
                source_binding=retained_source,
                # Only an on-demand local connection may answer from a graph
                # that is behind the source; it reports the files it lags on.
                allow_lagging_graph=(
                    resolved_manifest_path is not None
                    and artifact is None
                    and artifact_binding is None
                    and (
                        (_reload and _ctx is not None and _ctx._defer_graph)
                        or _defer_graph
                    )
                ),
            )
            new_context.source_error = source_error
            portable_artifact = artifact is not None or artifact_binding is not None
            if not portable_artifact:
                new_context._local_manifest_path = resolved_manifest_path
            new_context.configure_lsp_provider(
                allow_native=new_context.source_verified and not portable_artifact,
                native_disabled_reason=(
                    "portable_artifact_uses_persisted_graph"
                    if portable_artifact
                    else "local_source_not_verified"
                ),
            )

        if _ctx is not None:
            if _reload:
                new_context._defer_graph = _ctx._defer_graph
                _ctx.close(_preserve_explore_session=True)
                new_context.explore_runtime = _ctx.explore_runtime
                new_context._explore_loop = _ctx._explore_loop
            else:
                _ctx.close()
        _ctx = new_context
        if not _ctx.source_verified:
            logger.warning("Source reads disabled: %s", _ctx.source_error)
    except BaseException as primary:  # noqa: B036 - retain capture owner
        # Once the new context is globally reachable it is the stable owner.
        # Before that point, the preinstalled capture owner must close or retain
        # the source across any return-handoff or startup cancellation.
        if not (new_context is not None and _ctx is new_context):
            cleanup_failure: BaseException | None = None
            pending_owner: object | None = None
            context_source = (
                new_context._source_binding if new_context is not None else None
            )
            if new_context is not None:
                try:
                    new_context.close()
                except BaseException as exc:  # noqa: B036 - apply shared priority
                    cleanup_failure = exc
            if _source_cleanup_owner_is_pending(context_source):
                pending_owner = context_source
            if capture_cleanup_owner is not None:
                owner_failure, owner_pending = close_capture_owner(primary)
                if cleanup_failure is None:
                    cleanup_failure = owner_failure
                if pending_owner is None:
                    pending_owner = owner_pending
            if cleanup_failure is not None or pending_owner is not None:
                _raise_source_cleanup_failure(
                    primary,
                    cleanup_failure,
                    pending_owner,
                )
        raise


def main(argv: list[str] | None = None) -> None:
    """Run the ``codenib-mcp`` console entry point."""
    program_name = _cli_program_name()
    args = _parse_args(argv)
    set_console_log_level(args.log_level)
    configure_tool_surface(args.tool_surface)
    mcp.set_explore_output(args.explore_output)
    manifest_path = args.manifest_flag or args.manifest
    if args.artifact and manifest_path:
        logger.error("Choose either a manifest or --artifact, not both")
        sys.exit(1)
    if (
        not args.artifact
        and not manifest_path
        and not (args.retrieval_route == "grep-jev" and args.repo)
    ):
        logger.error(
            "No context provided. Use: %s <manifest> or --artifact <dir> "
            "[--repo <dir>]",
            program_name,
        )
        sys.exit(1)

    try:
        if args.defer_graph and (args.artifact or args.retrieval_route != "indexed"):
            raise ValueError("--defer-graph requires a local indexed repository")
        if args.retrieval_route == "grep-jev":
            from ..agent.runtime.grep_jev import GrepJevConfig

            if args.artifact or args.repository or (args.repo and manifest_path):
                raise ValueError(
                    "grep-jev requires one repository, without an artifact"
                )
            init_grep_jev_server(
                args.repo or manifest_path,
                GrepJevConfig(
                    planner_model=args.planner_model,
                    max_cost_usd=args.max_cost_usd,
                    timeout=args.request_timeout,
                    include_tests=args.include_tests,
                ),
            )
        elif args.artifact:
            if args.repo:
                from ..artifacts import bind_context_artifact

                binding = bind_context_artifact(
                    args.artifact,
                    args.repo,
                    expected_repository=args.repository,
                )
            else:
                from ..artifacts import query_context_artifact

                binding = query_context_artifact(
                    args.artifact,
                    expected_repository=args.repository,
                )
            artifact = binding.artifact
            try:
                init_server(
                    binding.manifest,
                    artifact={
                        "verified": True,
                        "schema": artifact.metadata["schema"],
                        "repository": artifact.repository,
                        "commit": artifact.commit,
                        "views": list(artifact.views),
                    },
                    artifact_binding=binding,
                )
            except BaseException:  # noqa: B036 - preserve startup failure
                try:
                    binding.close()
                except BaseException:  # noqa: B036 - preserve primary failure
                    pass
                raise
            binding.close()
        else:
            init_server(
                manifest_path,
                **(
                    {"defer_graph": True, "warm_graph": True}
                    if args.defer_graph
                    else {}
                ),
            )
        logger.info("Starting MCP server on stdio...")
        mcp.run(transport="stdio")
    except FileNotFoundError as exc:
        logger.error(str(exc))
        sys.exit(1)
    except Exception as exc:
        logger.error("Failed to start server: %s", exc)
        logger.debug("MCP server startup failure", exc_info=True)
        sys.exit(1)
    finally:
        _graph_warmup.close()


if __name__ == "__main__":
    main()
