# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""FastAPI service for the DeepWiki-style demo.

Endpoints:
- ``GET  /api/health``  — liveness + loaded repo count.
- ``GET  /api/repos``   — list indexed repos.
- ``POST /api/chat``    — ask a question about a repo, get answer + citations.

Run with::

    codenib-web                         # uses demo_repos.yaml
    uvicorn codenib.web.app:app       # for autoreload during dev
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
import re
import threading
import weakref
from collections.abc import Mapping
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import asdict
from functools import partial
from html import escape
from pathlib import Path, PurePosixPath
from time import monotonic, perf_counter
from time import time as wall_time
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.types import ASGIApp

from ..annotations import previews
from ..annotations.edits import apply_edit
from ..log_utils import get_logger
from ..repository_filters import repository_path_is_visible
from ..repository_source_selection import RepositorySourceSelection
from ..source_fingerprint import RepositoryChangedError
from ..wiki import WikiBuilder
from ..wiki.doc_grounding import (
    DocGrounder,
    doc_health,
    doc_link_citations,
    is_design_doc,
    read_repository_file,
    repository_file_exists,
    walk_files,
)
from ..wiki.flowchart import drop_flow_duplicate_interactions, qualify_flow_caption
from ..wiki.media_context import visual_document_contexts
from ..wiki.media_evidence import build_media_evidence_pack
from ..wiki.media_generation import (
    image_generator_from_config,
    materialize_media_slots,
    read_generated_media_asset,
    redact_media_evidence_packs,
)
from ..wiki.media_storage import load_multimodal_knowledge_bundle
from ..wiki.narrator import Narrator
from ..wiki.repo_docs import doc_page, find_docs, is_doc_id, mkdocs_site
from ..wiki.repository_visuals import attach_repository_visual, discover_overview_visual
from ..wiki.sqlite_store import SQLiteWikiStore
from ..wiki.store import WikiGenerationBusyError
from ..wiki.story import derive_story_from_markdown
from ..wiki.visual_ir import page_visual_contract_report
from . import annotations as wiki_annotations
from . import behaviours, board, control, datapath, doc_updates
from . import overlay as wiki_overlay
from . import (
    pull_draft,
    replay,
    repo_memory,
    threads_inbox,
    walk_narration,
    wiki_revise,
)
from .card_summary import card_summary
from .config import load_config
from .experience import router as experience_router
from .index_status import build_repo_index_status
from .journey_areas import (
    journey_area_ids,
    place_architecture_areas,
    place_journey_areas,
    sync_journey_title,
    trim_path_tail,
)
from .overview_lead import replace_unfit_lead
from .ports import argparse_tcp_port
from .prerender import (
    attr,
    outline_pages,
    page_body,
    page_description,
    page_route,
    robots,
    sitemap,
    standalone_document,
)
from .repo_registry import RepoRegistry
from .repository_files import (
    bound_source_slice,
    git_tree_paths,
    safe_repo_relative_path,
)
from .request_limits import RequestBodyLimitMiddleware
from .schemas import (
    ChatRequest,
    ChatResponse,
    EdgeLabelRequest,
    EdgeLabelResponse,
    RepoIndexStatus,
    RepoInfo,
    agent_result_to_response,
)
from .share import SITE_DESCRIPTION, SITE_TITLE, _repo_for, public_origin
from .share import router as share_router
from .source_definition import attach_definition
from .symbol_search import symbol_index
from .visitor_wikis import router as visitor_wiki_router
from .walkthroughs import load_walkthroughs, walkthrough_path
from .worktree import WorktreeFollower


def authorize_local_manifest_vector(*args: object, **kwargs: object) -> object:
    """``native_authority``'s check, imported when a vector view is first
    authorized: it pulls in the artifact archive code (about a quarter of a
    second), which a Wiki serving BM25 and the graph never needs."""

    from .native_authority import authorize_local_manifest_vector as authorize

    return authorize(*args, **kwargs)


_WIKI_MEDIA_TYPES = {
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}
_VISUAL_EVIDENCE_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}
_MAX_VISUAL_EVIDENCE_MEDIA_BYTES = 32 * 1024 * 1024

logger = get_logger(__name__)

# A request pins its RepoBundle before acquiring this lock. The lock then
# linearizes the process-local Wiki store/builder cache before SQLite takes its
# cross-process initialization lock. Store operations never re-enter this lock,
# and a failed construction publishes no cache entry, so the next request owns
# recovery.
_WIKI_BUILD_LOCK = threading.Lock()


def _manifest_source_selection(bundle) -> RepositorySourceSelection:
    """Return the current persisted selection, defaulting legacy manifests."""

    selection = getattr(getattr(bundle, "manifest", None), "source_selection", None)
    return (
        selection
        if type(selection) is RepositorySourceSelection
        else RepositorySourceSelection()
    )


def _historical_source_slice(
    bundle,
    source_fn,
    commit: str,
    file: str,
    start: int | None,
    end: int | None,
):
    """Gate a Git-backed historical read with the active manifest policy."""

    if not repository_path_is_visible(
        file,
        selection=_manifest_source_selection(bundle),
    ):
        return None
    return source_fn(commit, file, start, end)


def _wiki_llm(config, *, model=None, max_tokens=4096):
    from ..llm.claude_code import chat_for

    return chat_for(
        model or config.wiki_generation_model,
        temperature=0.2,
        max_tokens=max_tokens,
        api_base=getattr(config, "wiki_generation_api_base", None),
        api_key=getattr(config, "wiki_generation_api_key", None),
        extra_kwargs=getattr(config, "wiki_generation_options", {}),
    )


def _wiki_narrator(config):
    wiki_cache = os.path.join(os.path.abspath(config.data_dir), "wiki_cache")
    return Narrator(
        model=config.wiki_generation_model,
        cache_dir=wiki_cache if config.wiki_agent else None,
        enabled=None if config.wiki_agent else False,
        api_base=getattr(config, "wiki_generation_api_base", None),
        api_key=getattr(config, "wiki_generation_api_key", None),
        model_options=getattr(config, "wiki_generation_options", {}),
    )


def _start_worktree_follower(config, registry):
    """For a local Wiki, keep the served repository on its working tree."""

    argv = list(getattr(config, "reindex_argv", None) or [])
    if wiki_annotations.hosted_enabled():
        argv = []  # a hosted checkout is shared and never re-indexed in place
    infos = registry.list_infos() if argv else []
    if len(infos) != 1:
        return None
    repo_id = infos[0].id
    bundle = registry.get(repo_id)
    repo_dir = getattr(getattr(bundle, "entry", None), "repo_dir", None)
    if not repo_dir:
        return None
    data_dir = Path(os.path.abspath(config.data_dir))
    snapshot = data_dir / "carry-forward-worktree.json"

    def save_pages() -> None:
        # Keep the written pages, to carry the unaffected ones forward.
        if not getattr(config, "wiki_agent", False):
            return
        from ..wiki.carry_forward import save_snapshot

        try:
            save_snapshot(_wiki(repo_id), snapshot, "")
        except (ValueError, OSError) as exc:
            logger.info("No written pages to carry forward: %s", exc)
            snapshot.unlink(missing_ok=True)

    def publish(changed) -> None:
        registry.refresh(repo_id)
        if getattr(config, "wiki_agent", False) and snapshot.is_file():
            from ..wiki.carry_forward import carry_forward

            carried = carry_forward(
                _wiki(repo_id), snapshot, Path(repo_dir), "", changed=set(changed)
            )
            logger.info(
                "Kept %d written page(s); %d will be written again",
                len(carried.reused),
                len(carried.rewritten),
            )

    follower = WorktreeFollower(
        Path(repo_dir),
        argv,
        on_updated=publish,
        before_update=save_pages,
        log_path=data_dir / "reindex.log",
        # The first open skipped the slow views: build them now.
        stale=bool(getattr(config, "reindex_now", False)),
        first_argv=list(getattr(config, "reindex_first_argv", None) or []),
        fallback_argv=list(getattr(config, "reindex_fallback_argv", None) or []),
    )
    wiki_annotations.set_worktree(follower)
    logger.info("Following the working tree of %s", repo_dir)
    return follower.start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    # The production service is the local administrator boundary: it verifies
    # source fingerprint v2 and the exact captured vector tree through the
    # injected native-index resolver. RepoRegistry separately retains the
    # manifest-selected repository source authority used by every current-tree
    # Web and Wiki read.
    registry = RepoRegistry(
        config,
        native_index_authorization_resolver=authorize_local_manifest_vector,
        # The Web demo may serve BM25 when a legacy/missing vector view cannot
        # be authorized. The vector bytes are never opened on this path; strict
        # authorization and integrity failures still fail closed once a v2
        # source-bound capability is present.
        allow_missing_native_index_authorization=True,
    )
    try:
        logger.info("Loading QA repos from %s ...", config.registry_path)
        registry.load_all()
        app.state.registry = registry
        app.state.wiki_builders = {}
        # Wiki persistence is a regenerable, optional product surface. Open it
        # on the first Wiki request so a damaged cache cannot block search and
        # source APIs during application startup.
        app.state.wiki_store = None
        app.state.edge_labelers = {}
        app.state.commit_windows = {}
        app.state.wiki_media_pages = {}
        app.state.overview_visuals = {}
        app.state.doc_groundings = {}
        # Shared LLM narrator for DeepWiki-style prose; cached on disk, fails soft
        # to templated text when no model/creds are available.
        app.state.narrator = _wiki_narrator(config)
        logger.info(
            "Wiki narrator: model=%s enabled=%s cache=%s",
            app.state.narrator.model,
            app.state.narrator.enabled,
            app.state.narrator.cache_dir,
        )
        logger.info("Ready: %d repo(s) available", len(registry.list_infos()))
        app.state.worktree = _start_worktree_follower(config, registry)
        yield
    finally:
        previews.stop_all()
        follower = getattr(app.state, "worktree", None)
        if follower is not None:
            follower.stop()
        visitor_wikis = getattr(app.state, "visitor_wikis", None)
        if visitor_wikis is not None:
            visitor_wikis.close()
        try:
            registry.close()
        finally:
            for name in _GENERATION_CACHES:
                cache = getattr(app.state, name, None)
                if isinstance(cache, dict):
                    cache.clear()


app = FastAPI(title="CodeNib Code QA", lifespan=lifespan)

_rebound_at: dict[str, float] = {}
_REBIND_INTERVAL_SECONDS = 10.0


@app.exception_handler(RepositoryChangedError)
async def _rebind_changed_repository(request: Request, exc: RepositoryChangedError):
    """Re-read a repository whose source binding no longer matches it.

    A binding refuses every later read once it sees the repository differ
    from what it pinned, so one stale binding used to fail Impact,
    Walkthrough and citations until a restart. Publish a fresh generation
    (at most every few seconds per repository) and ask the caller to retry.
    While an index update is still running there is no fresh generation yet:
    the re-read fails, and the caller retries until the update is published.
    """

    match = re.match(r"^/api/repos/([^/]+)/", request.url.path)
    repo_id = match.group(1) if match else getattr(exc, "repo_id", "")
    if repo_id:
        now = monotonic()
        if now - _rebound_at.get(repo_id, 0.0) >= _REBIND_INTERVAL_SECONDS:
            _rebound_at[repo_id] = now
            registry = getattr(app.state, "registry", None)
            if registry is not None:
                try:
                    await asyncio.to_thread(registry.refresh, repo_id)
                    logger.info("Re-read %s after its source changed: %s", repo_id, exc)
                except Exception as refresh_error:  # noqa: BLE001 - still answer
                    logger.warning("Could not re-read %s: %s", repo_id, refresh_error)
    return JSONResponse(
        status_code=503,
        content={"detail": "The repository changed; CodeNib re-read it. Try again."},
        headers={"Retry-After": "2"},
    )


app.include_router(visitor_wiki_router)
app.include_router(experience_router)
app.include_router(share_router)
# Before the tasks' own routes, one of which takes any last word as a decision.
app.include_router(behaviours.router)
app.include_router(pull_draft.router)
app.include_router(wiki_annotations.router)
app.include_router(board.router)
app.include_router(control.router)
app.include_router(wiki_overlay.router)
app.include_router(threads_inbox.router)
app.include_router(repo_memory.router)
app.include_router(replay.router)
app.include_router(datapath.router)
app.include_router(walk_narration.router)
app.include_router(wiki_revise.router)
app.include_router(doc_updates.router)

app.add_middleware(RequestBodyLimitMiddleware, limit_for=wiki_annotations.request_limit)


class _ConfiguredCORS(CORSMiddleware):
    """Lets the configured pages call the API.

    The settings are read when the app starts to serve, not when this module
    loads: a standby process loads it before it is told them
    (``web/standby.py``).
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(
            app,
            allow_origins=load_config().cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )


app.add_middleware(_ConfiguredCORS)


@app.middleware("http")
async def add_request_timing(request: Request, call_next):
    """Expose backend time and log slow API paths without query contents."""

    started_at = perf_counter()
    try:
        response = await call_next(request)
    finally:
        _prune_retired_generation_caches()
    duration_ms = (perf_counter() - started_at) * 1000
    response.headers.append("Server-Timing", f"codenib;dur={duration_ms:.1f}")
    if request.url.path.startswith("/api/") and duration_ms >= 2_000:
        logger.info(
            "Slow API request: %s %s %.1f ms",
            request.method,
            request.url.path,
            duration_ms,
        )
    return response


@app.exception_handler(WikiGenerationBusyError)
async def wiki_generation_busy(
    _request: Request,
    _exc: WikiGenerationBusyError,
) -> JSONResponse:
    """Let concurrent browsers retry the existing owner's generation."""

    return JSONResponse(
        status_code=503,
        headers={"Retry-After": "2", "Cache-Control": "no-store"},
        content={"detail": "This Wiki page is still being prepared. Retrying shortly."},
    )


@app.exception_handler(RequestValidationError)
async def request_validation_error(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return useful validation details without echoing untrusted payloads."""
    errors = []
    for raw_error in exc.errors():
        error = {key: value for key, value in raw_error.items() if key != "input"}
        context = error.get("ctx")
        if isinstance(context, dict):
            error["ctx"] = {key: str(value) for key, value in context.items()}
        errors.append(error)
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder({"detail": errors}),
    )


def _registry() -> RepoRegistry:
    registry = getattr(app.state, "registry", None)
    if registry is None:
        raise HTTPException(status_code=503, detail="Server still starting up")
    return registry


def _bundle(repo_id: str):
    bundle = _registry().get(repo_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Unknown repo: {repo_id!r}")
    return bundle


@contextmanager
def _pinned_bundle(repo_id: str):
    """Keep one repository generation alive for a complete Web operation."""

    registry = getattr(app.state, "registry", None)
    pin = getattr(registry, "pin", None)
    if not callable(pin):
        # Preserve the small injected registry contract used by offline tools;
        # the production RepoRegistry always supplies generation pinning.
        yield _bundle(repo_id)
        return
    with pin(repo_id) as bundle:
        if bundle is None:
            raise HTTPException(status_code=404, detail=f"Unknown repo: {repo_id!r}")
        yield bundle


_THREAD_CALL_SUCCEEDED = object()
_THREAD_CALL_FAILED = object()


def _capture_thread_outcome(function, args, kwargs):
    """Keep control-flow exceptions out of asyncio Future transport."""

    try:
        return (_THREAD_CALL_SUCCEEDED, function(*args, **kwargs))
    except BaseException as failure:  # noqa: B036 - preserve exact identity
        return (_THREAD_CALL_FAILED, failure)


async def _run_pinned_thread(function, /, *args, **kwargs):
    """Keep the surrounding bundle lease until an offloaded call settles."""

    worker = asyncio.create_task(
        asyncio.to_thread(_capture_thread_outcome, function, args, kwargs)
    )
    try:
        outcome = await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Cancelling an asyncio.to_thread() awaiter cannot stop a thread that is
        # already using the pinned generation.  Consume repeated cancellation
        # requests until that worker settles, then let the original cancellation
        # leave the surrounding pin context.  Any worker failure is secondary to
        # the already-observed request cancellation and is consumed here so it
        # cannot become an un-retrieved task exception.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except BaseException:  # noqa: B036 - cancellation stays primary
                break
        if worker.done() and not worker.cancelled():
            try:
                worker.result()
            except BaseException:  # noqa: B036 - consume secondary worker failure
                pass
        raise
    state, value = outcome
    if state is _THREAD_CALL_FAILED:
        if issubclass(type(value), (StopIteration, StopAsyncIteration)):
            # Iteration sentinels cannot cross an async function boundary:
            # PEP 479 would otherwise rewrite them implicitly. Make that
            # unavoidable mapping explicit and retain the exact worker error.
            raise RuntimeError("thread worker raised an iteration sentinel") from value
        raise value
    return value


def _generation_cached(cache: dict, key: str, repo_id: str, bundle, factory):
    """Reuse a helper only while it is bound to the active bundle generation."""

    for cached_key, cached_value in tuple(cache.items()):
        if not (
            isinstance(cached_value, tuple)
            and len(cached_value) == 3
            and cached_value[0] == repo_id
            and cached_value[1] is not bundle
        ):
            continue
        cache.pop(cached_key, None)
    cached = cache.get(key)
    if (
        isinstance(cached, tuple)
        and len(cached) == 3
        and cached[0] == repo_id
        and cached[1] is bundle
    ):
        return cached[2]
    value = factory()
    cache[key] = (repo_id, bundle, value)
    return value


# Per-generation caches on app.state. Each value is (repo_id, bundle, helper)
# and is dropped as soon as the registry publishes a newer bundle.
_GENERATION_CACHES = (
    "wiki_builders",
    "edge_labelers",
    "commit_windows",
    "wiki_media_pages",
    "overview_visuals",
    "doc_groundings",
)
_SINGLE_FLIGHT_GUARD = threading.Lock()
_SINGLE_FLIGHT_LOCKS: dict[str, threading.Lock] = {}


def _single_flight_lock(key: str) -> threading.Lock:
    with _SINGLE_FLIGHT_GUARD:
        return _SINGLE_FLIGHT_LOCKS.setdefault(key, threading.Lock())


def _generation_memo(name: str, key: str, repo_id: str, bundle, fingerprint, compute):
    """Compute a value once per bundle generation and input fingerprint.

    Browsers that open the same cold page together wait for the first one
    instead of repeating its work. A failure is not stored, so the next
    request tries again. Without the app.state cache (offline tools, tests
    that skip the lifespan) every call computes.
    """

    cache = getattr(app.state, name, None)
    if not isinstance(cache, dict):
        return compute()

    def stored():
        cached = cache.get(key)
        if (
            isinstance(cached, tuple)
            and len(cached) == 3
            and cached[0] == repo_id
            and cached[1] is bundle
            and cached[2][0] == fingerprint
        ):
            return True, cached[2][1]
        return False, None

    found, value = stored()
    if found:
        return value
    with _single_flight_lock(f"{name}\0{key}"):
        found, value = stored()
        if found:
            return value
        value = compute()
        cache[key] = (repo_id, bundle, (fingerprint, value))
        return value


def _prune_retired_generation_caches(registry=None) -> None:
    """Drop helpers whose bundle is no longer the published generation."""

    if registry is None:
        registry = getattr(app.state, "registry", None)
    get_bundle = getattr(registry, "get", None)
    if not callable(get_bundle):
        return
    for name in _GENERATION_CACHES:
        cache = getattr(app.state, name, None)
        if not isinstance(cache, dict):
            continue
        for key, cached in tuple(cache.items()):
            if not (isinstance(cached, tuple) and len(cached) == 3):
                continue
            repo_id, bundle, _helper = cached
            try:
                current = get_bundle(repo_id)
            except BaseException:  # noqa: B036 - cache pruning is best effort
                continue
            if current is not bundle:
                cache.pop(key, None)


def _wiki(repo_id: str, bundle=None):
    """Lazily build and cache one Wiki helper per pinned bundle generation."""
    if bundle is None:
        bundle = _bundle(repo_id)
    cache = app.state.wiki_builders

    def build():
        config = load_config()
        if getattr(config, "wiki_agent", True):
            from ..wiki.agent_wiki import AgentWiki

            wiki_cache = os.path.join(os.path.abspath(config.data_dir), "wiki_cache")
            store = getattr(app.state, "wiki_store", None)
            if store is None:
                store = SQLiteWikiStore(Path(wiki_cache) / "wiki.sqlite3")
                app.state.wiki_store = store
            docs_on = bool(getattr(config, "repo_docs", False))
            return AgentWiki(
                bundle,
                config.wiki_generation_model,
                store=store,
                llm=_wiki_llm(config),
                api_base=config.wiki_generation_api_base,
                api_key=config.wiki_generation_api_key,
                story_review=os.environ.get("CODENIB_WIKI_STORY_REVIEW", "1").strip()
                not in {"0", "false", "no", "off"},
                claim_check=os.environ.get("CODENIB_WIKI_CLAIM_CHECK", "1").strip()
                not in {"0", "false", "no", "off"},
                folder_pages=os.environ.get("CODENIB_WIKI_FOLDER_PAGES", "1").strip()
                not in {"0", "false", "no", "off"},
                doc_outline=docs_on
                and bool(getattr(config, "wiki_doc_outline", False)),
                doc_evidence=docs_on
                and bool(getattr(config, "wiki_doc_evidence", False)),
                repo_docs=partial(_grounded_docs, repo_id, bundle),
                # ``explore``: an agent reads the repository and writes each
                # page itself (codenib/wiki/explore_writer.py).
                explore=os.environ.get("CODENIB_WIKI_WRITER", "").strip().lower()
                == "explore",
            )
        return WikiBuilder(bundle, narrator=getattr(app.state, "narrator", None))

    with _WIKI_BUILD_LOCK:
        return _generation_cached(cache, repo_id, repo_id, bundle, build)


def _wiki_media_dir(config, repo_id: str, page_id: str) -> Path:
    root = Path(os.path.abspath(config.data_dir)) / "wiki_media"
    repo_key = hashlib.sha256(repo_id.encode("utf-8")).hexdigest()
    page_key = hashlib.sha256(page_id.encode("utf-8")).hexdigest()
    return root / repo_key / page_key


def _wiki_visual_evidence_path(bundle) -> Path | None:
    """Return the repository-owned visual-evidence bundle location.

    The bundle is a derived artifact, so it stays beside the checkout rather
    than in the Web cache. This gives the build command and Wiki runtime one
    explicit hand-off point.
    """

    repo_dir = str(getattr(getattr(bundle, "entry", None), "repo_dir", "") or "")
    if not repo_dir:
        return None
    try:
        root = Path(repo_dir).expanduser().resolve(strict=True)
    except OSError:
        return None
    if not root.is_dir():
        return None
    return root / ".codenib" / "multimodal-knowledge.json"


def _optional_artifacts(repo_id: str, bundle) -> dict[str, bool]:
    """Whether a repository's optional artifacts exist at all.

    Walkthroughs, visual evidence and the code-activity overlay are built
    separately, and each route answers 404 without one. Saying up front that
    a file is absent lets the Wiki skip the request, which a browser would
    otherwise report as an error. A present file is still validated by its
    own route.
    """

    from ..threads.log_store import ThreadStore
    from ..threads.wiki_overlay import OVERLAY_FILE

    found = {"walkthroughs": False, "visual_evidence": False, "code_activity": False}
    try:
        path = walkthrough_path(load_config().data_dir, repo_id)
        found["walkthroughs"] = bool(path and path.is_file())
    except OSError:
        pass
    try:
        evidence = _wiki_visual_evidence_path(bundle)
        found["visual_evidence"] = bool(evidence and evidence.is_file())
    except OSError:
        pass
    repo = getattr(getattr(bundle, "entry", None), "repo", None)
    if repo:
        try:
            found["code_activity"] = (ThreadStore(repo).dir / OVERLAY_FILE).is_file()
        except (OSError, ValueError):
            pass
    return found


def _load_wiki_visual_evidence(bundle) -> dict | None:
    """Load one validated, repository-owned visual-evidence bundle."""

    path = _wiki_visual_evidence_path(bundle)
    if path is None or not os.path.lexists(path):
        return None
    try:
        return load_multimodal_knowledge_bundle(path)
    except (OSError, ValueError) as exc:
        logger.warning(
            "Invalid Wiki visual evidence bundle at %s: %s",
            path,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="The repository visual-evidence bundle is invalid",
        ) from exc


def _same_commit(left: object, right: object) -> bool:
    """Accept equal full commits or an unambiguous full/short commit pair."""

    first = str(left or "").strip().lower()
    second = str(right or "").strip().lower()
    if not first or not second or min(len(first), len(second)) < 7:
        return False
    return first == second or first.startswith(second) or second.startswith(first)


def _summarize_wiki_visual_evidence(persisted: Mapping, bundle) -> dict:
    """Return a reader-safe projection and withhold stale source bindings."""

    media = persisted["media_manifest"]
    facts = persisted["visual_facts_manifest"]
    grounding = persisted["grounding_manifest"]
    source_commit = str(media["commit"])
    indexed_commit = str(
        getattr(getattr(bundle, "entry", None), "base_commit", "") or ""
    )
    selection_digest = getattr(
        getattr(bundle, "manifest", None), "source_selection_digest", None
    )
    same_selection = bool(selection_digest) and (
        media.get("source_selection_digest") == selection_digest
    )
    state = (
        "ready"
        if _same_commit(source_commit, indexed_commit) and same_selection
        else "stale"
    )
    visible_facts = facts["facts"][:64] if state == "ready" else []
    visible_paths = {str(fact["artifact_path"]) for fact in visible_facts}
    binding_counts: dict[str, int] = {}
    bindings = []
    for binding in sorted(grounding["bindings"], key=lambda item: -item["score"]):
        path = str(binding["artifact_path"])
        if path not in visible_paths or binding_counts.get(path, 0) >= 3:
            continue
        binding_counts[path] = binding_counts.get(path, 0) + 1
        bindings.append(
            {
                "artifact_path": path,
                "entity_name": binding["entity_name"],
                "source_path": binding["source_path"],
                "symbol": binding["symbol"],
                "line": binding["line"],
                "score": binding["score"],
                "evidence": binding["evidence"],
            }
        )
    return {
        "state": state,
        "source_commit": source_commit,
        "indexed_commit": indexed_commit,
        "artifact_count": media["artifact_count"],
        "fact_count": facts["fact_count"],
        "binding_count": grounding["binding_count"],
        "facts": [
            {
                "artifact_path": fact["artifact_path"],
                "artifact_sha256": fact.get("artifact_sha256"),
                "extractor": fact["extractor"],
                "entities": [
                    {
                        "name": entity["name"],
                        "type": entity["type"],
                        "confidence": entity["confidence"],
                    }
                    for entity in fact["entities"][:12]
                ],
                "relations": [
                    {
                        "source": relation["source"],
                        "target": relation["target"],
                        "relation": relation["relation"],
                    }
                    for relation in fact["relations"][:8]
                ],
                "claims": [
                    {"text": claim["text"], "confidence": claim["confidence"]}
                    for claim in fact["claims"][:4]
                ],
            }
            for fact in visible_facts
        ],
        "bindings": bindings,
    }


def _wiki_media_source_snippet(source_reader, citation: Mapping) -> str | None:
    source = bound_source_slice(
        source_reader,
        str(citation.get("file") or ""),
        citation.get("start_line"),
        citation.get("end_line"),
    )
    if not isinstance(source, Mapping):
        return None
    return str(source.get("content") or "") or None


def _wiki_media_evidence_builder(bundle, page: Mapping):
    evidence = page.get("evidence")
    relations = evidence.get("relations") or () if isinstance(evidence, Mapping) else ()
    source_reader = getattr(bundle, "source_reader", None)
    source_loader = (
        partial(_wiki_media_source_snippet, source_reader)
        if source_reader is not None
        else None
    )
    return partial(
        build_media_evidence_pack,
        page_id=str(page.get("id") or ""),
        page_title=str(page.get("title") or ""),
        page_markdown=str(page.get("markdown") or ""),
        citations=page.get("citations") or (),
        relations=relations,
        source_reader=source_loader,
    )


def _wiki_media_fingerprint(page: Mapping, generator, config, output_dir) -> str:
    """Name everything a materialized page depends on besides the bundle."""

    digest = hashlib.sha256()
    for part in (
        type(generator).__qualname__,
        str(getattr(config, "wiki_media_model", "") or ""),
        str(getattr(config, "wiki_media_api_base", "") or ""),
        json.dumps(
            getattr(config, "wiki_media_options", None) or {},
            sort_keys=True,
            default=str,
        ),
        str(output_dir),
        json.dumps(page, sort_keys=True, default=str),
    ):
        digest.update(part.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\0")
    return digest.hexdigest()


def _materialize_wiki_media(
    repo_id: str,
    page_id: str,
    page: dict,
    bundle=None,
) -> dict:
    """Attach generated media assets when a wiki media provider is configured.

    The result is kept for the bundle generation: the evidence behind it is
    read from that generation's pinned source, so the same page input always
    yields the same assets. Without this every Overview view re-read its
    evidence and re-checked the whole repository tree (12 s for micropython).
    """

    public_page = redact_media_evidence_packs(page)
    config = load_config()
    generator = image_generator_from_config(config)
    if generator is None:
        return public_page
    output_dir = _wiki_media_dir(config, repo_id, page_id)

    def materialize() -> dict:
        source_reader = getattr(bundle, "source_reader", None)
        read_session = getattr(source_reader, "read_session", None)
        asset_base = (
            f"api/repos/{quote(repo_id, safe='')}/wiki-media/"
            f"{quote(page_id, safe='')}"
        )
        return materialize_media_slots(
            page,
            generator=generator,
            output_dir=output_dir,
            asset_base_path=asset_base,
            evidence_builder=_wiki_media_evidence_builder(bundle, page),
            evidence_session=read_session if callable(read_session) else None,
        )

    try:
        if bundle is None:
            bundle = _bundle(repo_id)
        materialized = _generation_memo(
            "wiki_media_pages",
            f"{repo_id}\0{page_id}",
            repo_id,
            bundle,
            _wiki_media_fingerprint(page, generator, config, output_dir),
            materialize,
        )
    except MemoryError:
        raise
    except Exception as exc:  # noqa: BLE001 - media is optional, wiki still loads
        logger.warning(
            "Wiki media generation failed for %s/%s: %s",
            repo_id,
            page_id,
            exc,
            exc_info=True,
        )
        return public_page
    # Callers build on the page; the stored copy must stay as it was made.
    return copy.deepcopy(materialized)


# A README image larger than this is read again for each request instead of
# being held in memory for the generation.
_MAX_CACHED_VISUAL_BYTES = 4 * 1024 * 1024


def _overview_visual(repo_id: str, bundle):
    """Return the README visual for the Overview, found once per generation."""

    entry = getattr(bundle, "entry", None)
    repo_dir = getattr(entry, "repo_dir", None)
    if not repo_dir:
        return None
    source_reader = getattr(bundle, "source_reader", None)
    read_session = getattr(source_reader, "read_session", None)

    def discover():
        # The README and each candidate image share one tree check per side.
        with read_session() if callable(read_session) else nullcontext():
            return discover_overview_visual(
                repo_dir,
                repository=getattr(entry, "repo", None),
                source_reader=source_reader,
            )

    visual = _generation_memo(
        "overview_visuals", repo_id, repo_id, bundle, str(repo_dir), discover
    )
    if visual is not None and len(visual.payload) > _MAX_CACHED_VISUAL_BYTES:
        cache = getattr(app.state, "overview_visuals", None)
        if isinstance(cache, dict):
            cache.pop(repo_id, None)
    return visual


def _attach_overview_repository_visual(
    repo_id: str,
    page_id: str,
    page: dict,
    bundle,
) -> dict:
    """Attach the strongest repository-provided Overview visual, if present."""

    if page_id != "overview":
        return page
    try:
        visual = _overview_visual(repo_id, bundle)
        if visual is None:
            return page
        uri = (
            f"api/repos/{quote(repo_id, safe='')}/wiki-source-assets/"
            f"{quote(visual.path, safe='/')}"
        )
        return attach_repository_visual(page, visual, uri=uri)
    except MemoryError:
        raise
    except Exception as exc:  # noqa: BLE001 - an optional visual fails soft
        logger.warning(
            "Repository visual discovery failed for %s/%s: %s",
            repo_id,
            page_id,
            exc,
            exc_info=True,
        )
        return page


def _safe_media_filename(value: str) -> str:
    if (
        not value
        or len(value.encode("utf-8")) > 256
        or not value.isascii()
        or any(not (character.isalnum() or character in "._-") for character in value)
    ):
        raise HTTPException(status_code=404, detail="media asset not found")
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise HTTPException(status_code=404, detail="media asset not found")
    if len(path.parts) != 1:
        raise HTTPException(status_code=404, detail="media asset not found")
    filename = path.name
    if Path(filename).suffix.lower() not in _WIKI_MEDIA_TYPES:
        raise HTTPException(status_code=404, detail="media asset not found")
    return filename


def _edge_labeler(repo_id: str, commit: str | None = None, bundle=None):
    """Build a labeler whose source reader matches the requested graph commit."""
    cache = app.state.edge_labelers
    if bundle is None:
        bundle = _bundle(repo_id)
    base_commit = str(bundle.entry.base_commit or "")
    source_fn = None
    source_commit = base_commit
    if commit:
        window = _commit_window(repo_id, bundle)
        entry = window.resolve(commit) if window.available else None
        if entry is not None:
            source_commit = str(entry.get("sha") or "")
            source_fn = partial(
                _historical_source_slice,
                bundle,
                window.source_for,
                source_commit,
            )
        elif commit.strip().lower() not in {
            base_commit.lower(),
            base_commit[:8].lower(),
        }:
            raise ValueError(f"unknown commit for repository: {commit}")
    if source_fn is None:
        source_reader = getattr(bundle, "source_reader", None)
        source_fn = (
            partial(bound_source_slice, source_reader)
            if source_reader is not None
            else lambda *_args, **_kwargs: None
        )

    cache_key = f"{repo_id}@{source_commit}"

    def build():
        from .edge_label import EdgeLabeler

        config = load_config()
        wiki_cache = os.path.join(os.path.abspath(config.data_dir), "wiki_cache")
        namespace = f"{repo_id}@{source_commit}"
        model = config.edge_label_model or config.wiki_generation_model
        return EdgeLabeler(
            source_fn=source_fn,
            model=model,
            cache_dir=wiki_cache,
            cache_namespace=namespace,
            llm=_wiki_llm(config, model=model, max_tokens=1024),
            api_base=config.wiki_generation_api_base,
            api_key=config.wiki_generation_api_key,
        )

    return _generation_cached(cache, cache_key, repo_id, bundle, build)


def _commit_window(repo_id: str, bundle=None):
    """Lazily build + cache this repo's per-commit graph window."""
    if bundle is None:
        bundle = _bundle(repo_id)
    cache = app.state.commit_windows

    def build():
        from .commit_window import CommitWindow

        return CommitWindow(bundle.entry.repo_dir)

    return _generation_cached(cache, repo_id, repo_id, bundle, build)


def _window_stats_for_bundle(repo_id: str, bundle):
    """Commit-window cost figures bound to one already-pinned generation."""

    from .schemas import WindowStats

    window = _commit_window(repo_id, bundle)
    if not window.available:
        return None
    stats = window.summary().get("stats")
    return WindowStats(**stats) if stats else None


def _window_stats_for(repo_id: str):
    """Commit-window cost figures for *repo_id*, or None when it has no window."""

    with _pinned_bundle(repo_id) as bundle:
        return _window_stats_for_bundle(repo_id, bundle)


# Wiki annotations (local only) -------------------------------------------
#
# The annotation routes live in ``annotations.py``; they reach the checkout and
# the cached pages through these three functions. Each takes its own pin, so a
# task that runs for minutes never holds a bundle generation.


def _repo_docs_enabled() -> bool:
    return bool(getattr(load_config(), "repo_docs", False))


def _repository_file_list(bundle) -> frozenset[str]:
    """Every file of the checkout: the indexed commit's tree and the index's own."""

    repo_dir = str(bundle.entry.repo_dir)
    commit = str(getattr(bundle.entry, "base_commit", "") or "")
    paths = git_tree_paths(repo_dir, commit) if commit else None
    if paths is None:
        paths = frozenset(walk_files(repo_dir))
    reader = getattr(bundle, "source_reader", None)
    indexed = getattr(reader, "file_paths", None) or frozenset()
    return frozenset(paths) | frozenset(indexed)


def _doc_grounder(repo_id: str, bundle, *, load_symbols: bool = True) -> DocGrounder:
    """One grounder per bundle generation; it caches each document by content.

    A document's links resolve against this generation's file list and symbol
    index, so a new generation (an edit the working-tree follower indexed)
    grounds documents afresh while an unchanged generation reuses its work.
    Without *load_symbols* the symbol graph is used only if something already
    loaded it, so the page tree never waits for a first graph load; names
    then stay unlinked until it is loaded.
    """

    graph = None
    try:
        if load_symbols:
            graph = bundle.code_graph()
        else:
            loaded = getattr(bundle, "loaded_code_graph", None)
            graph = loaded() if callable(loaded) else None
    except Exception:  # noqa: BLE001 - files and paths still resolve
        graph = None

    def build() -> DocGrounder:
        repo_dir = str(bundle.entry.repo_dir)
        symbols = None
        try:
            if graph is not None:
                symbols = symbol_index(repo_id, graph)
        except Exception:  # noqa: BLE001 - files and paths still resolve
            symbols = None
        try:
            from .entrypoints import discover_entry_points

            programs = {
                str(entry.label): entry.path
                for entry in discover_entry_points(repo_dir)
                if entry.kind in {"binary", "script"}
            }
        except Exception:  # noqa: BLE001 - commands stay unresolved
            programs = {}
        nav, generated = mkdocs_site(repo_dir)
        return DocGrounder(
            _repository_file_list(bundle),
            symbols=symbols,
            read_file=read_repository_file(repo_dir),
            file_exists=repository_file_exists(repo_dir),
            programs=programs,
            nav_paths=nav,
            generated_docs=generated,
            repo_dir=repo_dir,
        )

    fingerprint = "symbols" if graph is not None else "files"
    return _generation_memo(
        "doc_groundings", repo_id, repo_id, bundle, fingerprint, build
    )


def _ground_doc(
    repo_id: str, bundle, doc, text: str, *, load_symbols: bool = True
) -> dict:
    return _doc_grounder(repo_id, bundle, load_symbols=load_symbols).ground(
        doc.path,
        text,
        doc_id=doc.id,
        source=getattr(doc, "source", "repository"),
    )


def _doc_text(bundle, doc) -> str | None:
    root = Path(str(getattr(doc, "root", "") or bundle.entry.repo_dir))
    try:
        return (root / doc.path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


_github_wikis: dict[str, object] = {}
_github_wikis_lock = threading.Lock()


def _github_wiki(repo_id: str, bundle):
    """The repository's GitHub Wiki source, when one is configured; else None.

    ``github_wiki_path`` names a local clone to read as it is. Otherwise
    ``github_wiki: true`` fetches ``<owner>/<repo>.wiki.git`` into the
    service's data directory in the background.
    """

    from ..wiki.github_wiki import GithubWikiSource, wiki_remote

    config = load_config()
    local = str(getattr(config, "github_wiki_path", "") or "").strip()
    enabled = bool(getattr(config, "github_wiki", False))
    if not local and not enabled:
        return None
    with _github_wikis_lock:
        found = _github_wikis.get(repo_id)
        if found is None:
            if local:
                found = GithubWikiSource(clone=Path(local).expanduser())
            else:
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_", repo_id)[:120] or "repo"
                found = GithubWikiSource(
                    clone=Path(os.path.abspath(config.data_dir)) / "github_wiki" / safe,
                    url=wiki_remote(str(getattr(bundle.entry, "repo", "") or "")),
                    fetch=True,
                )
            _github_wikis[repo_id] = found
    return found


def _doc_list(repo_id: str, bundle) -> list:
    """The repository's documents, then its GitHub Wiki's pages if configured."""

    docs = find_docs(Path(bundle.entry.repo_dir))
    try:
        source = _github_wiki(repo_id, bundle)
        if source is not None:
            docs = [*docs, *source.docs()]
    except Exception as exc:  # noqa: BLE001 - an optional source never hides docs
        logger.debug("GitHub Wiki pages unavailable: %s", exc)
    return docs


def _grounded_docs(repo_id: str, bundle) -> list[tuple]:
    """Every document as ``(ref, text, grounding)``, for the Wiki writer."""

    found = []
    for doc in _doc_list(repo_id, bundle):
        text = _doc_text(bundle, doc)
        if text is not None:
            found.append((doc.to_json(), text, _ground_doc(repo_id, bundle, doc, text)))
    return found


def _grounded_doc_page(repo_id: str, bundle, page_id: str) -> dict | None:
    return doc_page(
        Path(bundle.entry.repo_dir),
        page_id,
        _doc_list(repo_id, bundle),
        grounding=partial(_ground_doc, repo_id, bundle),
    )


def _docs_health(repo_id: str, bundle) -> dict:
    """Every document's links to code and its certain breakage."""

    docs = _doc_list(repo_id, bundle)
    reports = []
    for doc in docs:
        text = _doc_text(bundle, doc)
        if text is None:
            continue
        grounded = _ground_doc(repo_id, bundle, doc, text)
        health = doc_health(grounded)
        reports.append(
            {
                **doc.to_json(),
                "hash": health["hash"],
                "links": health["links"],
                "broken": health["broken"],
                "design": health["design"],
                "planned": health["planned"],
                "sections": health["sections"],
            }
        )
    return {
        "available": True,
        "docs": reports,
        "broken": sum(len(report["broken"]) for report in reports),
        "planned": sum(len(report["planned"]) for report in reports),
    }


def _coverage_pages(repo_id: str, bundle) -> list[dict]:
    """Generated pages with what they cite: written pages by their citations,
    pages not written yet by the files their outline entry names."""

    pages = [
        page for page in _annotation_pages(repo_id) if not is_doc_id(str(page["id"]))
    ]
    builder = _wiki(repo_id, bundle)
    cached_outline = getattr(builder, "cached_outline", None)
    outline = cached_outline() if callable(cached_outline) else None
    planned: dict[str, list[str]] = {}

    def walk(nodes) -> None:
        for node in nodes or ():
            files = [f for f in node.get("files") or () if isinstance(f, str)]
            planned[str(node.get("id"))] = files
            walk(node.get("children"))

    walk((outline or {}).get("pages"))
    known = set()
    for page in pages:
        known.add(str(page["id"]))
        if not page.get("citations") and planned.get(str(page["id"])):
            page["citations"] = [{"file": f} for f in planned[str(page["id"])]]
    for page_id, files in planned.items():
        if page_id not in known and files:
            pages.append(
                {
                    "id": page_id,
                    "title": page_id,
                    "citations": [{"file": f} for f in files],
                }
            )
    return pages


_DOC_PLACEMENT_TTL_S = 30.0
_doc_placement_cache: dict[str, tuple[float, object, str, dict]] = {}


def _doc_placement(repo_id: str, bundle, docs: list, tree: list) -> dict:
    """Where each document sits among the generated pages (see doc_coverage).

    Kept for a few seconds per generation and tree: pages are written in the
    background, and a newly written page may place a document.
    """

    from .doc_coverage import doc_coverage

    shape = json.dumps(tree, sort_keys=True, default=str)
    loaded = getattr(bundle, "loaded_code_graph", None)
    # Names link once the symbol graph is in; place documents again then.
    symbols = "symbols" if callable(loaded) and loaded() is not None else "files"
    key = hashlib.sha256(
        "\0".join([shape, symbols, *(doc.id for doc in docs)]).encode()
    ).hexdigest()
    now = monotonic()
    cached = _doc_placement_cache.get(repo_id)
    if (
        cached is not None
        and cached[1] is bundle
        and cached[2] == key
        and now - cached[0] < _DOC_PLACEMENT_TTL_S
    ):
        return cached[3]
    groundings = {}
    for doc in docs:
        text = _doc_text(bundle, doc)
        if text is not None:
            groundings[doc.id] = _ground_doc(
                repo_id, bundle, doc, text, load_symbols=False
            )
    placement = doc_coverage(
        [doc.to_json() for doc in docs],
        groundings,
        _coverage_pages(repo_id, bundle),
        tree,
    )
    _doc_placement_cache[repo_id] = (now, bundle, key, placement)
    return placement


def _annotation_repo(repo_id: str) -> tuple:
    with _pinned_bundle(repo_id) as bundle:
        entry = bundle.entry
        return Path(entry.repo_dir), entry.repo


def _annotation_page(repo_id: str, page_id: str) -> dict | None:
    with _pinned_bundle(repo_id) as bundle:
        if is_doc_id(page_id) and _repo_docs_enabled():
            return doc_page(
                Path(bundle.entry.repo_dir), page_id, _doc_list(repo_id, bundle)
            )
        builder = _wiki(repo_id, bundle)
        cached = getattr(builder, "cached_page", None)
        return cached(page_id) if callable(cached) else builder.page(page_id)


def _annotation_pages(repo_id: str) -> list[dict]:
    with _pinned_bundle(repo_id) as bundle:
        builder = _wiki(repo_id, bundle)
        tree_of = getattr(builder, "cached_page_tree", None)
        tree = (tree_of() if callable(tree_of) else builder.page_tree()) or []
        cached = getattr(builder, "cached_page", None)
        found: list[dict] = []
        stack = list(tree)
        while stack:
            ref = stack.pop(0)
            stack.extend(ref.get("children") or [])
            page = cached(ref["id"]) if callable(cached) else builder.page(ref["id"])
            if not page:
                continue
            cited = [
                {
                    "file": str(c["file"]),
                    "start_line": c.get("start_line"),
                    "end_line": c.get("end_line"),
                    "type": c.get("type"),
                }
                for c in page.get("citations") or []
                if c.get("file")
            ]
            found.append(
                {"id": ref["id"], "title": ref.get("title"), "citations": cited}
            )
        if _repo_docs_enabled():
            # A document cites itself whole, so a change to it reaches its page;
            # a design also reaches the change that builds what it plans.
            for doc in find_docs(Path(bundle.entry.repo_dir)):
                found.append(
                    {
                        "id": doc.id,
                        "title": doc.title,
                        "citations": [
                            {"file": doc.path, "start_line": 1, "end_line": 10**9}
                        ],
                        "plans": _doc_plans(repo_id, bundle, doc),
                    }
                )
        _share_pages_with_checkouts(Path(bundle.entry.repo_dir), found)
        return found


def _doc_plans(repo_id: str, bundle, doc) -> list[str]:
    """The files a design document names that the repository lacks."""

    if not is_design_doc(doc.path):
        return []
    text = _doc_text(bundle, doc)
    if text is None:
        return []
    planned = doc_health(_ground_doc(repo_id, bundle, doc, text))["planned"]
    return sorted({item["file"] for item in planned if item.get("file")})


def _share_pages_with_checkouts(repo_dir: Path, pages: list[dict]) -> None:
    """Let agents in other worktrees map their changes to this Wiki's pages.

    ``codenib work`` reads the citations from the repository's git common
    directory, so its hooks never have to start the Wiki to name a page.
    """

    if wiki_annotations.hosted_enabled() or not pages:
        return
    try:
        from ..work.git import common_dir, git
        from ..work.store import WorkStore

        common = common_dir(repo_dir)
        if common is None:
            return
        head = (git(repo_dir, "rev-parse", "HEAD") or "").strip()
        WorkStore(common).save_pages(pages, commit=head, repo=str(repo_dir))
    except Exception:  # noqa: BLE001 - sharing is a convenience, never a failure
        logger.debug("could not share Wiki pages with checkouts", exc_info=True)


def _annotation_doc_links(repo_id: str) -> list[dict]:
    """Each repository doc with the code its sections link to."""

    if not _repo_docs_enabled():
        return []
    with _pinned_bundle(repo_id) as bundle:
        return [
            {
                "id": ref["id"],
                "title": ref.get("title"),
                "citations": doc_link_citations(grounding),
            }
            for ref, _text, grounding in _grounded_docs(repo_id, bundle)
        ]


def _annotation_graph(repo_id: str) -> object:
    """The symbol graph, loaded if it must be, or None when there is none."""

    return _bundle(repo_id).code_graph()


wiki_annotations.configure(
    wiki_annotations.RepoAccess(
        repo=_annotation_repo,
        page=_annotation_page,
        pages=_annotation_pages,
        doc_links=_annotation_doc_links,
        state_root=lambda: Path(os.path.abspath(load_config().data_dir)),
        graph=_annotation_graph,
    )
)


@app.get("/api/health")
async def health() -> dict:
    registry = getattr(app.state, "registry", None)
    return {
        "status": "ok",
        "repos": len(registry.list_infos()) if registry else 0,
    }


@app.get("/api/repos", response_model=list[RepoInfo])
async def list_repos() -> list[RepoInfo]:
    registry = _registry()
    edge_on = bool(getattr(load_config(), "edge_labels", False))

    async def decorate(info: RepoInfo, bundle=None) -> RepoInfo:
        # Surface the global edge-label toggle per repo so the UI can gate the
        # feature, then derive window figures from that same generation.
        info.capabilities = {
            **info.capabilities,
            "edge_labels": edge_on,
            "annotations": wiki_annotations.enabled()
            or wiki_annotations.hosted_enabled(),
            "annotations_hosted": wiki_annotations.hosted_enabled(),
        }
        # The card's one-line summary comes from the cached Overview, then the
        # manifest or README; reading it never starts page generation.
        try:
            if bundle is None:
                target = _bundle(info.id)
                wiki = await asyncio.to_thread(_wiki, info.id, target)
            else:
                target = bundle
                wiki = await _run_pinned_thread(_wiki, info.id, bundle)
            lead_of = getattr(wiki, "cached_summary", None)
            lead = await asyncio.to_thread(lead_of) if callable(lead_of) else None
            summary_of = getattr(target, "card_summary", None)
            if callable(summary_of):
                info.summary = await _run_pinned_thread(
                    summary_of, lead, info.description
                )
            else:
                info.summary = await _run_pinned_thread(
                    card_summary, target, lead, info.description
                )
        except Exception:  # noqa: BLE001 - a summary must not break the list
            info.summary = getattr(info, "summary", "")
        try:
            artifacts = await asyncio.to_thread(
                _optional_artifacts,
                info.id,
                bundle if bundle is not None else _bundle(info.id),
            )
            info.capabilities = {**info.capabilities, **artifacts}
        except Exception:  # noqa: BLE001 - unknown means the Wiki still asks
            pass
        try:
            if bundle is None:
                info.incremental = await asyncio.to_thread(
                    _window_stats_for,
                    info.id,
                )
            else:
                info.incremental = await _run_pinned_thread(
                    _window_stats_for_bundle,
                    info.id,
                    bundle,
                )
        except HTTPException:
            info.incremental = None
        return info

    pin_all = getattr(registry, "pin_all", None)
    if callable(pin_all):
        with pin_all() as bundles:
            return [await decorate(bundle.info(), bundle) for bundle in bundles]

    # Preserve the intentionally small injected registry contract used by
    # offline tools and route tests. Production always takes the coherent path.
    return [await decorate(info) for info in registry.list_infos()]


# Query aliases carry configured IDs containing "/" without a greedy path
# converter that would shadow nested routes such as Wiki pages. Keep the
# segment routes for existing callers.
@app.get(
    "/api/index-status",
    response_model=RepoIndexStatus,
)
@app.get(
    "/api/repos/{repo_id}/index-status",
    response_model=RepoIndexStatus,
)
async def index_status(repo_id: str) -> RepoIndexStatus:
    """Return a detached status snapshot for one pinned bundle generation."""

    with _pinned_bundle(repo_id) as bundle:
        kwargs = {}
        head_resolver = getattr(app.state, "index_head_resolver", None)
        if callable(head_resolver):
            kwargs["current_head_resolver"] = head_resolver
        return await _run_pinned_thread(
            build_repo_index_status,
            bundle,
            **kwargs,
        )


@app.get("/api/repos/{repo_id}/visual-evidence")
async def wiki_visual_evidence(repo_id: str) -> dict:
    """Serve validated visual facts for the current repository snapshot only."""

    with _pinned_bundle(repo_id) as bundle:
        persisted = await _run_pinned_thread(_load_wiki_visual_evidence, bundle)
        if persisted is None:
            raise HTTPException(
                status_code=404,
                detail="No repository visual-evidence bundle is available",
            )
        summary = _summarize_wiki_visual_evidence(persisted, bundle)
        if summary["facts"]:
            contexts = await _run_pinned_thread(
                visual_document_contexts, persisted, summary["facts"], bundle
            )
            for fact in summary["facts"]:
                fact["context"] = contexts.get(fact["artifact_path"])
        return summary


@app.get("/api/repos/{repo_id}/visual-evidence/media")
async def wiki_visual_evidence_media(
    repo_id: str,
    file: str,
    commit: str,
    sha256: str | None = None,
) -> Response:
    """Serve one current visual-evidence artifact from the pinned source."""

    with _pinned_bundle(repo_id) as bundle:
        persisted = await _run_pinned_thread(_load_wiki_visual_evidence, bundle)
        if persisted is None:
            raise HTTPException(
                status_code=404,
                detail="No repository visual-evidence bundle is available",
            )
        summary = _summarize_wiki_visual_evidence(persisted, bundle)
        if summary["state"] != "ready" or not _same_commit(
            commit, summary["indexed_commit"]
        ):
            raise HTTPException(
                status_code=409,
                detail="The repository visual-evidence bundle is stale",
            )
        visible_paths = {fact["artifact_path"] for fact in summary["facts"]}
        if file not in visible_paths:
            raise HTTPException(status_code=404, detail="Visual artifact not found")
        media_type = _VISUAL_EVIDENCE_MEDIA_TYPES.get(
            PurePosixPath(file).suffix.lower()
        )
        source_reader = getattr(bundle, "source_reader", None)
        if media_type is None or source_reader is None:
            raise HTTPException(status_code=404, detail="Visual artifact not found")
        relative = source_reader.captured_relative_path(file)
        if relative != file:
            raise HTTPException(status_code=404, detail="Visual artifact not found")
        try:
            payload = await _run_pinned_thread(
                source_reader.read_prefix,
                relative,
                max_bytes=_MAX_VISUAL_EVIDENCE_MEDIA_BYTES + 1,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=404,
                detail="Visual artifact not found",
            ) from exc
        if len(payload) > _MAX_VISUAL_EVIDENCE_MEDIA_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Visual artifact exceeds the byte limit",
            )
        fact = next(
            item
            for item in persisted["visual_facts_manifest"]["facts"]
            if item["artifact_path"] == file
        )
        expected_hash = fact.get("artifact_sha256")
        if hashlib.sha256(payload).hexdigest() != expected_hash or (
            sha256 is not None and sha256 != expected_hash
        ):
            raise HTTPException(
                status_code=409,
                detail="Visual artifact changed; regenerate visual evidence",
            )
        headers = {
            # A checkout may be reindexed without a new Git commit. The URL
            # alone cannot identify immutable bytes across those generations.
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if media_type == "image/svg+xml":
            headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return Response(
            content=payload,
            media_type=media_type,
            headers=headers,
        )


@app.get("/api/repos/{repo_id}/wiki")
async def wiki_tree(repo_id: str, cached_only: bool = False) -> dict:
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        if cached_only:
            cached_page_tree = getattr(builder, "cached_page_tree", None)
            pages = (
                await _run_pinned_thread(cached_page_tree)
                if callable(cached_page_tree)
                else None
            )
            pages = pages or []
        else:
            pages = await _run_pinned_thread(builder.page_tree)
        tree = {"repo": bundle.entry.repo, "pages": pages}
        if _repo_docs_enabled():
            docs = await _run_pinned_thread(_doc_list, repo_id, bundle)
            tree["docs"] = [doc.to_json() for doc in docs]
            # Placing reads every document against the code, which takes a large
            # repository tens of seconds: "cached only" is what shows at once.
            if cached_only:
                return tree
            try:
                placement = await _run_pinned_thread(
                    _doc_placement, repo_id, bundle, docs, pages
                )
            except Exception as exc:  # noqa: BLE001 - the tree shows without it
                logger.debug("document placement unavailable: %s", exc)
                placement = None
            if placement is not None:
                from .doc_coverage import annotate_tree

                for entry in tree["docs"]:
                    entry.update(placement["docs"].get(entry["id"]) or {})
                tree["pages"] = annotate_tree(pages, placement["pages"])
                tree["coverage"] = placement["coverage"]
        return tree


@app.get("/api/repos/{repo_id}/docs/conventions")
async def docs_conventions(repo_id: str) -> dict:
    """The repository's instructions for coding agents (AGENTS.md, CLAUDE.md).

    They are not Wiki pages; an agent prompt includes them. Each carries the
    directory it governs as ``scope`` ("" for the whole repository).
    """

    from ..wiki.repo_docs import find_conventions

    if not _repo_docs_enabled():
        raise HTTPException(status_code=404, detail="Repository docs are off")
    with _pinned_bundle(repo_id) as bundle:
        found = await _run_pinned_thread(find_conventions, Path(bundle.entry.repo_dir))
    return {"conventions": found}


@app.get("/api/repos/{repo_id}/docs/health")
async def docs_health(repo_id: str) -> dict:
    """Which code each repository document links to, and what certainly broke.

    Only hard breakage is listed: a path, a module member or a relative link
    that names nothing in the repository. Each entry carries an ``anchor`` a
    change annotation can sit on. A local Wiki only, like the documents.
    """

    if not _repo_docs_enabled():
        raise HTTPException(status_code=404, detail="Repository docs are off")
    with _pinned_bundle(repo_id) as bundle:
        return await _run_pinned_thread(_docs_health, repo_id, bundle)


def _require_local_session(request: Request) -> None:
    """Only the person at a local Wiki, with its session key, may continue."""

    if wiki_annotations.hosted_enabled() or not wiki_annotations.enabled():
        raise HTTPException(status_code=403, detail="Only a local Wiki can do this")
    wiki_annotations._authorize(request)


def _written_pages(builder) -> dict:
    """Which pages a writing agent has finished, read from the cache only.

    A page that is not written yet is written when it is first opened, which
    can take minutes with a local coding agent; the window uses this to say so
    and to show progress. Nothing here generates or refreshes a page.
    """

    cached_page_tree = getattr(builder, "cached_page_tree", None)
    cached_page = getattr(builder, "cached_page", None)
    if not callable(cached_page_tree) or not callable(cached_page):
        return {"writing": False, "pages": [], "written": []}

    def flatten(pages):
        for page in pages or []:
            yield page["id"]
            yield from flatten(page.get("children"))

    ids = list(flatten(cached_page_tree() or []))
    written = []
    for page_id in ids:
        try:
            if cached_page(page_id) is not None:
                written.append(page_id)
        except Exception:  # noqa: BLE001 - an unreadable entry is unwritten
            continue
    return {"writing": True, "pages": ids, "written": written}


_PAGE_WRITER = None


def _page_writer():
    global _PAGE_WRITER
    if _PAGE_WRITER is None:
        from .page_writer import PageWriter

        _PAGE_WRITER = PageWriter()
    return _PAGE_WRITER


def _wiki_state_dir(bundle) -> "Path | None":
    """The repository's own state directory, for its Wiki settings."""

    repo_dir = getattr(getattr(bundle, "entry", None), "repo_dir", None)
    if not repo_dir:
        return None
    from ..paths import repo_state_dir

    return repo_state_dir(repo_dir)


def _start_page_writer(repo_id: str) -> bool:
    """Write every unwritten page of the repository in the background."""

    from .page_writer import page_order

    def pages() -> list:
        with _pinned_bundle(repo_id) as bundle:
            builder = _wiki(repo_id, bundle)
            tree_of = getattr(builder, "cached_page_tree", None)
            tree = (tree_of() if callable(tree_of) else None) or builder.page_tree()
            return page_order(tree)

    def written(page_id: str) -> bool:
        with _pinned_bundle(repo_id) as bundle:
            builder = _wiki(repo_id, bundle)
            cached = getattr(builder, "cached_page", None)
            return callable(cached) and cached(page_id) is not None

    def write(page_id: str) -> None:
        with _pinned_bundle(repo_id) as bundle:
            _wiki(repo_id, bundle).page(page_id)

    return _page_writer().start(repo_id, pages, written, write)


def _agent_writes_pages(builder) -> bool:
    """Whether a coding agent writes this Wiki's pages, so they can be asked for."""

    return callable(getattr(builder, "cached_page", None)) and callable(
        getattr(builder, "earlier_page", None)
    )


@app.get("/api/repos/{repo_id}/wiki-progress")
async def wiki_progress(repo_id: str) -> dict:
    """Which pages are written, and whether all of them are being written.

    Pages are written when the person asks for one; with ``write_all`` on, a
    writer works through the rest in the background (``page_writer``).
    """

    from .page_writer import write_all_enabled

    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        progress = await _run_pinned_thread(_written_pages, builder)
        state = _wiki_state_dir(bundle)
    write_all = bool(state is not None and write_all_enabled(state))
    if write_all and _agent_writes_pages(builder):
        # Resume after a restart; a running writer is left alone.
        _start_page_writer(repo_id)
    return {
        **progress,
        "write_all": write_all,
        "writing": bool(progress.get("writing"))
        and (write_all or _page_writer().running(repo_id)),
        "can_write": _agent_writes_pages(builder),
    }


@app.post("/api/repos/{repo_id}/wiki/write-all")
async def wiki_write_all(repo_id: str, body: dict, request: Request) -> dict:
    """Turn on or off writing every page in the background.

    It spends the person's own agent, so only a local Wiki's session may ask.
    """

    from .page_writer import save_write_all

    _require_local_session(request)
    on = bool((body or {}).get("on"))
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        state = _wiki_state_dir(bundle)
    if state is None or not _agent_writes_pages(builder):
        raise HTTPException(
            status_code=409, detail="No coding agent writes this Wiki's pages"
        )
    save_write_all(state, on)
    if on:
        _start_page_writer(repo_id)
    else:
        _page_writer().stop(repo_id)
    return {"write_all": on}


@app.get("/api/repos/{repo_id}/wiki/{page_id}")
async def wiki_page(
    repo_id: str,
    page_id: str,
    request: Request = None,  # type: ignore[assignment] - FastAPI passes it
    materialize_media: bool = True,
    retry: bool = False,
    stale_ok: bool = False,
    cached_only: bool = False,
) -> dict:
    """A Wiki page, written on first request. ``cached_only`` only reads:
    a page not written yet is a 404, and nothing is written (for measuring
    a Wiki without spending the person's agent or changing it)."""

    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        earlier = None
        if (
            stale_ok
            and not cached_only
            and not retry
            and not is_doc_id(page_id)
            and callable(getattr(builder, "earlier_page", None))
            and await _run_pinned_thread(builder.cached_page, page_id) is None
        ):
            # Not written for this prompt yet: the last version now, while the
            # writer gets to it, instead of minutes of "Opening the page".
            earlier = await _run_pinned_thread(builder.earlier_page, page_id)
            if earlier is None and callable(getattr(builder, "draft_page", None)):
                # Nothing written yet at all: the page's files and code, read
                # off the index in seconds, until the writer's page lands.
                earlier = await _run_pinned_thread(builder.draft_page, page_id)
        if cached_only and not is_doc_id(page_id):
            cached = getattr(builder, "cached_page", None)
            page = (
                await _run_pinned_thread(cached, page_id) if callable(cached) else None
            )
            if page is None:
                raise HTTPException(
                    status_code=404, detail="This page is not written yet"
                )
        elif earlier is not None:
            page = earlier
        elif is_doc_id(page_id) and _repo_docs_enabled():
            page = await _run_pinned_thread(
                _grounded_doc_page, repo_id, bundle, page_id
            )
        elif retry and callable(getattr(builder, "cached_page", None)):
            # Write a page whose writer failed again now, instead of after its
            # cooldown. It spends the person's own agent, so only a local
            # Wiki's session may ask.
            if request is None:
                raise HTTPException(
                    status_code=403, detail="Only a local Wiki can do this"
                )
            _require_local_session(request)
            page = await _run_pinned_thread(
                partial(builder.page, page_id, retry_degraded_now=True)
            )
        else:
            page = await _run_pinned_thread(builder.page, page_id)
        if page is None:
            raise HTTPException(
                status_code=404,
                detail=f"Unknown wiki page: {page_id!r}",
            )
        entry = getattr(bundle, "entry", None)
        if page_id == "overview" and getattr(entry, "repo_dir", None):
            page = await _run_pinned_thread(
                _attach_overview_repository_visual,
                repo_id,
                page_id,
                page,
                bundle,
            )
        if "media_slots" not in page:
            page = {**page, "media_slots": []}
        if page.get("markdown"):
            # A row repeating an arrow the section flow already draws reads
            # twice; the flow caption must not claim calls the index lacks.
            page = {
                **page,
                "markdown": qualify_flow_caption(
                    drop_flow_duplicate_interactions(str(page["markdown"])),
                    (page.get("evidence") or {}).get("relations") or [],
                ),
            }
        placing = None
        if page_id == "overview" and page.get("markdown"):
            # Each main-path step names the area its code lives in, as the map
            # assigns files to areas, so the path reads in the map's colours
            # from end to end.
            places = await _run_pinned_thread(_symbol_pages, repo_id)
            areas = await _run_pinned_thread(_outline_areas, repo_id, bundle)
            placing = (places, areas)
            # An opening on where to ask questions gives way to the project's
            # own one-line purpose, as its card says it.
            purpose = await _run_pinned_thread(_card_line, bundle)
            page = {
                **page,
                "markdown": sync_journey_title(
                    trim_path_tail(replace_unfit_lead(str(page["markdown"]), purpose))
                ),
            }
            page = {
                **page,
                "markdown": place_journey_areas(
                    str(page["markdown"]), page.get("citations") or [], places, areas
                ),
            }
        if "story" not in page:
            page = {
                **page,
                "story": derive_story_from_markdown(str(page.get("markdown") or "")),
            }
        if materialize_media and page.get("media_slots"):
            page = await _run_pinned_thread(
                _materialize_wiki_media,
                repo_id,
                page_id,
                page,
                bundle,
            )
        if _repo_docs_enabled() and entry is not None:
            # A person's edit of this page replaces the generated text.
            edited = apply_edit(Path(entry.repo_dir), page_id, page)
            if edited is not page:
                page = {
                    **edited,
                    "story": derive_story_from_markdown(str(edited["markdown"])),
                }
        if "visual_quality" not in page:
            page = {**page, "visual_quality": page_visual_contract_report(page)}
        if "generation" not in page:
            page = {
                **page,
                "generation": {
                    "mode": "offline",
                    "model": None,
                    "repaired": False,
                },
                "grounding": {
                    "valid": True,
                    "citation_coverage": 1.0,
                    "cited_evidence": len(page.get("citations") or []),
                    "evidence_count": len(page.get("citations") or []),
                    "relation_count": 0,
                },
            }
        if placing is not None and page.get("media_slots"):
            # The architecture's roles fall in the map's colours too.
            page = {
                **page,
                "media_slots": place_architecture_areas(
                    page["media_slots"], page.get("citations") or [], *placing
                ),
            }
        return redact_media_evidence_packs(page)


# Search crawlers -----------------------------------------------------------
#
# The ingress sends known search-engine crawlers (never people) to
# /api/crawl-page with the route they asked for, and /robots.txt and
# /sitemap.xml to the two routes below. Each answer is the readable text of a
# page that is already cached: a crawl never starts generation or a model call.

_CRAWL_PAGES_PER_REPO = 500
_CRAWL_HEADERS = {"Cache-Control": "public, max-age=600"}


def _cached_reader(builder):
    """Cache-only page and outline readers; a deterministic builder is cheap."""

    tree = getattr(builder, "cached_page_tree", None)
    page = getattr(builder, "cached_page", None)
    if callable(tree) and callable(page):
        return tree, page
    return builder.page_tree, builder.page


def _crawl_target(path: str, p: str, registry) -> tuple[str, str] | None:
    """The (repo id, page id) a crawled route names, or None for no page."""

    parts = [part for part in path.strip("/").split("/") if part]
    if len(parts) == 3 and parts[1] == "page":
        found = _repo_for(parts[0], registry)
        return (found[0], parts[2]) if found else None
    # /<id>, or an /<owner>/<repo> alias; never a sub-route such as /<id>/ask.
    if len(parts) == 1 or (
        len(parts) == 2 and "__" not in parts[0] and parts[1] != "ask"
    ):
        found = _repo_for(path, registry)
        if found is not None:
            return found[0], p or "overview"
    return None


def _crawl_repo_pages(repo_id: str) -> tuple[str, list[tuple[str, str, str]]]:
    """A repository's name and its cached (id, title, markdown) pages."""

    with _pinned_bundle(repo_id) as bundle:
        builder = _wiki(repo_id, bundle)
        read_tree, read_page = _cached_reader(builder)
        pages = []
        for page_id, title in outline_pages(read_tree() or [])[:_CRAWL_PAGES_PER_REPO]:
            page = read_page(page_id)
            if isinstance(page, dict) and str(page.get("markdown") or "").strip():
                pages.append(
                    (page_id, str(page.get("title") or title), str(page["markdown"]))
                )
        return getattr(bundle.entry, "repo", "") or repo_id, pages


def _crawl_home(registry) -> str:
    origin = public_origin()
    items = []
    for info in registry.list_infos() if registry else []:
        name = getattr(info, "repo", "") or info.id
        summary = getattr(info, "summary", "") or getattr(info, "description", "")
        href = f"/{page_route(info.id, 'overview')}"
        items.append(
            f"<li><a href={attr(href)}>{escape(name)}</a>"
            + (f" — {escape(summary)}" if summary else "")
            + "</li>"
        )
    body = (
        '<main class="prerendered-wiki">\n'
        f"<h1>{escape(SITE_TITLE)}</h1>\n<p>{escape(SITE_DESCRIPTION)}</p>\n"
        f"<ul>{''.join(items)}</ul>\n</main>"
    )
    return standalone_document(
        title=SITE_TITLE,
        description=SITE_DESCRIPTION,
        canonical=f"{origin}/",
        body=body,
    )


@app.get("/api/crawl-page")
async def crawl_page(path: str = "/", p: str = "") -> Response:
    path = "/" + unquote(path).lstrip("/")[:512]
    registry = getattr(app.state, "registry", None)
    if path.strip("/") in {"", "wikis", "browse"}:
        return Response(
            _crawl_home(registry), media_type="text/html", headers=_CRAWL_HEADERS
        )
    if p and not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", p):
        p = ""
    target = _crawl_target(path, p, registry)
    if target is None:
        raise HTTPException(status_code=404, detail="No readable page here.")
    repo_id, page_id = target
    repository, pages = await asyncio.to_thread(_crawl_repo_pages, repo_id)
    current = next((page for page in pages if page[0] == page_id), None)
    if current is None:
        # Not generated yet: nothing to read, so nothing to index.
        raise HTTPException(status_code=404, detail="This page is not ready.")
    _id, title, markdown = current
    origin = public_origin()
    label = f"{repository} Wiki"

    def href(other: str) -> str | None:
        if any(other == known for known, _title, _markdown in pages):
            return f"/{page_route(repo_id, other)}"
        return None

    body = page_body(
        repository=repository,
        title=title,
        markdown=markdown,
        pages=[(known, name) for known, name, _markdown in pages],
        page_href=href,
        current=page_id,
        source=f"Generated by CodeNib from {repository}",
    )
    document = standalone_document(
        title=label if page_id == "overview" else f"{title} · {label}",
        description=page_description(markdown, f"{title} in the {label}."),
        canonical=f"{origin}/{page_route(repo_id, page_id)}",
        body=body,
        site_name=label,
    )
    return Response(document, media_type="text/html", headers=_CRAWL_HEADERS)


@app.get("/api/robots.txt")
def crawl_robots() -> Response:
    return Response(
        robots(f"{public_origin()}/sitemap.xml"),
        media_type="text/plain",
        headers=_CRAWL_HEADERS,
    )


@app.get("/api/sitemap.xml")
async def crawl_sitemap() -> Response:
    registry = getattr(app.state, "registry", None)
    origin = public_origin()
    urls = [f"{origin}/"]
    for info in registry.list_infos() if registry else []:
        try:
            _repository, pages = await asyncio.to_thread(_crawl_repo_pages, info.id)
        except HTTPException:
            continue  # Unloaded meanwhile.
        urls.extend(
            f"{origin}/{page_route(info.id, page_id)}"
            for page_id, _title, _markdown in pages
        )
    return Response(
        sitemap(urls),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/repos/{repo_id}/wiki-media/{page_id}/{filename:path}")
async def wiki_media_asset(repo_id: str, page_id: str, filename: str):
    with _pinned_bundle(repo_id):
        safe_filename = _safe_media_filename(filename)
        payload = read_generated_media_asset(
            _wiki_media_dir(load_config(), repo_id, page_id), safe_filename
        )
        if payload is None:
            raise HTTPException(status_code=404, detail="media asset not found")
        suffix = Path(safe_filename).suffix.lower()
        headers = {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if suffix == ".svg":
            # An SVG document carries its own presentation in style
            # attributes; scripts, fetches and frames stay blocked.
            headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'; sandbox"
            )
        return Response(
            content=payload,
            media_type=_WIKI_MEDIA_TYPES[suffix],
            headers=headers,
        )


@app.get("/api/repos/{repo_id}/wiki-source-assets/{filename:path}")
async def wiki_repository_visual_asset(repo_id: str, filename: str):
    """Serve only the repository image selected for the Overview lead."""

    with _pinned_bundle(repo_id) as bundle:
        entry = getattr(bundle, "entry", None)
        repo_dir = getattr(entry, "repo_dir", None)
        if not repo_dir:
            raise HTTPException(status_code=404, detail="repository visual not found")
        safe_path = safe_repo_relative_path(repo_dir, filename)
        if safe_path is None:
            raise HTTPException(status_code=404, detail="repository visual not found")
        try:
            visual = await _run_pinned_thread(_overview_visual, repo_id, bundle)
        except MemoryError:
            raise
        except Exception as exc:  # noqa: BLE001 - expose no repository details
            logger.warning(
                "Repository visual read failed for %s: %s",
                repo_id,
                exc,
                exc_info=True,
            )
            visual = None
        if visual is None or visual.path != safe_path:
            raise HTTPException(status_code=404, detail="repository visual not found")
        return Response(
            content=visual.payload,
            media_type=visual.mime_type,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


@app.get("/api/repos/{repo_id}/wiki/{page_id}/graph")
async def wiki_page_graph(repo_id: str, page_id: str) -> dict:
    """Induced dependency subgraph over a wiki page's cited symbols.

    Lets a wiki page render as a *view over the graph* (subsystem symbols + how
    they connect), using the same ``{nodes, edges}`` payload as ``/codemap``.
    """
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        page_citations = getattr(builder, "page_citations", None)
        if callable(page_citations):
            citations = await _run_pinned_thread(page_citations, page_id)
            if citations is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown wiki page: {page_id!r}",
                )
        else:
            # The deterministic WikiBuilder does not make a model call, so its
            # existing page contract remains a safe compatibility fallback.
            page = await _run_pinned_thread(builder.page, page_id)
            if page is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown wiki page: {page_id!r}",
                )
            citations = page.get("citations", []) if isinstance(page, dict) else []
        graph = await _run_pinned_thread(bundle.code_graph)
        if graph is None:
            return {
                "available": False,
                "nodes": [],
                "edges": [],
                "mermaid": "",
                "note": bundle.graph_unavailable_note(),
            }
        from .codemap import build_page_subgraph

        hierarchy_graph = await _run_pinned_thread(bundle.hierarchical_graph)
        return await _run_pinned_thread(
            build_page_subgraph,
            graph,
            citations,
            repo_dir=bundle.entry.repo_dir,
            hierarchy_graph=hierarchy_graph,
            source_reader=bundle.source_reader,
        )


# Area maps by loaded graph, then by outline. A bundle loads its graph once,
# so a new index generation brings a new graph and drops its old entries.
_AREA_MAPS: "weakref.WeakKeyDictionary[object, dict[str, dict]]" = (
    weakref.WeakKeyDictionary()
)
_AREA_MAPS_LOCK = threading.Lock()


def _area_map(graph, areas: list[dict], **kwargs) -> dict:
    """Project the outline's areas onto the graph once per graph and outline.

    The home page asks for every catalog card's map on each visit, and the
    projection walks the whole graph. Neither input changes within a
    generation, so later visits read the stored map.
    """

    from .codemap import build_area_map

    key = json.dumps(areas, sort_keys=True)
    try:
        with _AREA_MAPS_LOCK:
            stored = _AREA_MAPS.get(graph, {}).get(key)
    except TypeError:  # a graph that cannot be weakly referenced is not kept
        return build_area_map(graph, areas, **kwargs)
    if stored is not None:
        return stored
    result = build_area_map(graph, areas, **kwargs)
    with _AREA_MAPS_LOCK:
        _AREA_MAPS.setdefault(graph, {})[key] = result
    return result


@app.get("/api/repos/{repo_id}/wiki-map")
async def wiki_area_map(repo_id: str) -> dict:
    """How the wiki's top-level areas call each other in the indexed graph.

    Assign indexed symbols to the files in the cached outline. The map must
    work before prose exists, without retrieving evidence for every page.
    """
    with _pinned_bundle(repo_id) as bundle:
        entry = getattr(bundle, "entry", None)
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        cached_outline = getattr(builder, "cached_outline", None)
        outline = (
            await _run_pinned_thread(cached_outline)
            if callable(cached_outline)
            else None
        )
        if not outline:
            return {
                "available": False,
                "areas": [],
                "links": [],
                "reason": "outline_pending",
            }
        graph = await _run_pinned_thread(bundle.code_graph)
        if graph is None:
            return {
                "available": False,
                "areas": [],
                "links": [],
                "reason": "graph_unavailable",
            }

        def collect() -> list[dict]:
            def files(page):
                yield from page.get("files") or []
                for child in page.get("children") or []:
                    yield from files(child)

            areas = []
            for top in outline["pages"]:
                if top.get("id") == "overview":
                    continue
                areas.append(
                    {
                        "id": top["id"],
                        "title": top.get("title") or top["id"],
                        "files": list(dict.fromkeys(files(top))),
                    }
                )
            return areas

        areas = await _run_pinned_thread(collect)

        # No prose or evidence generation is necessary for this projection.
        result = await _run_pinned_thread(
            _area_map,
            graph,
            areas,
            repo_dir=getattr(entry, "repo_dir", None),
            source_reader=getattr(bundle, "source_reader", None),
        )
        # The areas the Overview's main path enters take the map's hues
        # first, so no step of the path lands in a grey area.
        first = await _run_pinned_thread(
            _overview_path_areas, repo_id, builder, outline, areas
        )
        if first and isinstance(result, dict):
            result = {**result, "colour_first": first}
        return result


# Architecture maps being drawn: (repo id, page or "") -> {"started": epoch,
# "error": str}. The Overview's drawing is the repository's ("").
_ARCHITECTURE_JOBS: dict[tuple, dict] = {}
_ARCHITECTURE_LOCK = threading.Lock()


def _architecture_key(repo_id: str, page: str | None) -> tuple:
    page = str(page or "").strip()
    return (repo_id, "" if page in ("", "overview") else page)


@app.get("/api/repos/{repo_id}/architecture")
async def architecture_map(repo_id: str, page: str | None = None) -> dict:
    """The checked architecture map of the repository or one page, or how
    drawing it goes.

    ``page`` (other than the Overview) asks for that page's own drawing: the
    parts inside its folder. ``status`` is ``ready`` (with ``map``),
    ``drawing`` (with ``started``), ``failed`` (with ``error``) or ``none``.
    """

    key = _architecture_key(repo_id, page)
    # A drawing under way (a first one, or "Draw it again") is reported
    # before an earlier map, so the person sees it running.
    with _ARCHITECTURE_LOCK:
        job = dict(_ARCHITECTURE_JOBS.get(key) or {})
    if job and not job.get("error"):
        return {"status": "drawing", "started": job["started"]}
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        cached = getattr(builder, "cached_architecture", None)
        found = None
        if callable(cached):
            found = await _run_pinned_thread(
                (lambda: cached(page=key[1])) if key[1] else cached
            )
    if found:
        # A failed redraw keeps the earlier map and says what went wrong.
        if job.get("error"):
            return {"status": "ready", "map": found, "error": job["error"]}
        return {"status": "ready", "map": found}
    if job.get("error"):
        return {"status": "failed", "error": job["error"]}
    # Drawing needs the Wiki's own agent (Claude Code or Codex) installed.
    can_read = getattr(builder, "can_read_repo", None)
    available = callable(getattr(builder, "write_architecture", None)) and (
        not callable(can_read) or bool(can_read())
    )
    if available and _local_wiki():
        # The Architecture is the repository's first view, and a page's is
        # asked for by opening it: draw it unasked, once, on the person's
        # agent. A failed drawing waits for "Try again".
        return _start_architecture(key, _architecture_writer(builder, key[1]))
    return {"status": "none", "available": available}


def _architecture_writer(builder, page: str):
    write = builder.write_architecture
    return (lambda: write(page=page)) if page else write


def _local_wiki() -> bool:
    """A Wiki the person runs for themself, whose agent it may use."""

    return wiki_annotations.enabled() and not wiki_annotations.hosted_enabled()


def _start_architecture(key: tuple, write) -> dict:
    """Draw the map in the background; one drawing per page at a time."""

    with _ARCHITECTURE_LOCK:
        job = _ARCHITECTURE_JOBS.get(key)
        if job and not job.get("error"):
            return {"status": "drawing", "started": job["started"]}
        started = wall_time()
        _ARCHITECTURE_JOBS[key] = {"started": started}

    def draw() -> None:
        try:
            write()
            with _ARCHITECTURE_LOCK:
                _ARCHITECTURE_JOBS.pop(key, None)
        except Exception as exc:  # noqa: BLE001 - shown to the person
            logger.warning("Architecture map for %s failed: %s", key, exc)
            with _ARCHITECTURE_LOCK:
                _ARCHITECTURE_JOBS[key] = {"started": started, "error": str(exc)}

    threading.Thread(target=draw, name="codenib-architecture", daemon=True).start()
    return {"status": "drawing", "started": started}


@app.post("/api/repos/{repo_id}/architecture")
async def draw_architecture_map(
    repo_id: str, request: Request, page: str | None = None
) -> dict:
    """Have the person's agent read the repository and draw its map.

    It runs in the background on their own plan, so only a local Wiki's
    session may start it; one drawing per repository at a time.
    """

    _require_local_session(request)
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
    if not callable(getattr(builder, "write_architecture", None)):
        raise HTTPException(status_code=409, detail="This Wiki cannot draw a map")
    can_read = getattr(builder, "can_read_repo", None)
    if callable(can_read) and not can_read():
        raise HTTPException(
            status_code=409,
            detail="The Wiki's agent is not installed on this machine",
        )
    key = _architecture_key(repo_id, page)
    return _start_architecture(key, _architecture_writer(builder, key[1]))


def _card_line(bundle) -> str:
    """The repository's one-line purpose, as its card shows it."""
    try:
        return bundle.card_summary(None, bundle._description()) or ""
    except Exception:  # noqa: BLE001 - the lead is then only dropped
        return ""


def _overview_path_areas(
    repo_id: str, builder, outline: dict, areas: list[dict]
) -> list[str]:
    """The top-level areas the cached Overview's main path enters, in order."""
    cached_page = getattr(builder, "cached_page", None)
    try:
        page = cached_page("overview") if callable(cached_page) else None
    except Exception:  # noqa: BLE001 - the map keeps its outline order
        return []
    if not page or not page.get("markdown"):
        return []
    top_of: dict[str, str] = {}

    def walk(node: dict, top: str) -> None:
        top_of[str(node.get("id"))] = top
        for child in node.get("children") or []:
            walk(child, top)

    for top in outline.get("pages") or []:
        if top.get("id") != "overview":
            walk(top, str(top.get("id")))

    # Each area's page titles, as the Overview's own placement reads them,
    # so a part placed by a page's name enters the same area here.
    def titles(node: dict):
        yield str(node.get("title") or "")
        for child in node.get("children") or []:
            yield from titles(child)

    tops = {str(top.get("id")): top for top in outline.get("pages") or []}
    areas = [
        {**area, "titles": [t for t in titles(tops.get(str(area.get("id")), {})) if t]}
        for area in areas
    ]
    try:
        places = _symbol_pages(repo_id)
    except Exception:  # noqa: BLE001 - outline files alone still place steps
        places = {}
    placed = place_journey_areas(
        str(page["markdown"]), page.get("citations") or [], places, areas
    )
    first = journey_area_ids(placed, top_of)
    if first:
        return first
    # No traced path: the architecture's roles, in the order work passes.
    for slot in place_architecture_areas(
        page.get("media_slots") or [], page.get("citations") or [], places, areas
    ):
        data = (slot.get("render_contract") or {}).get("data") or {}
        nodes = {node.get("id"): node for node in data.get("nodes") or []}
        for node_id in data.get("primary_path") or []:
            top = top_of.get(((nodes.get(node_id) or {}).get("area") or {}).get("id"))
            if top and top not in first:
                first.append(top)
    return first


_MAX_THREADS_OVERLAY_BYTES = 8 * 1024 * 1024


def _read_threads_overlay(repo: str) -> dict | None:
    from ..threads.log_store import ThreadStore
    from ..threads.wiki_overlay import OVERLAY_FILE, OVERLAY_VERSION

    try:
        path = ThreadStore(repo).dir / OVERLAY_FILE
        if not path.is_file() or path.stat().st_size > _MAX_THREADS_OVERLAY_BYTES:
            return None
        overlay = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(overlay, dict) or overlay.get("version") != OVERLAY_VERSION:
        return None
    if overlay.get("repo") != repo or not isinstance(overlay.get("pages"), dict):
        return None
    return overlay


@app.get("/api/repos/{repo_id}/threads")
async def threads_overlay(repo_id: str) -> dict:
    """Issues, pull requests and changes on the code each Wiki page cites.

    Served from the overlay ``codenib threads overlay`` writes into the thread
    store. A repository without one answers 404 and its pages show no panel.
    """
    with _pinned_bundle(repo_id) as bundle:
        repo = getattr(getattr(bundle, "entry", None), "repo", None)
        overlay = (
            await _run_pinned_thread(_read_threads_overlay, repo) if repo else None
        )
    if overlay is None:
        raise HTTPException(status_code=404, detail="No thread overlay for this repo")
    return overlay


@app.get("/api/repos/{repo_id}/search-text")
async def search_checkout_text(
    repo_id: str, request: Request, q: str = "", limit: int = 50, at: str = ""
) -> dict:
    """Lines of the checkout's files that hold *q*, for the search palette."""

    from .code_search import CodeSearchError, search_text

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)
    try:
        return await asyncio.to_thread(
            search_text,
            str(place.folder or place.repo),
            q[:200],
            limit,
            place.commit,
        )
    except CodeSearchError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/related-code")
async def search_related_code(
    repo_id: str, request: Request, q: str = "", limit: int = 6, at: str = ""
) -> dict:
    """Definitions a phrase is most likely about, from the ranked code index
    the Wiki keeps, each on the line it has now in the place being read."""

    from .code_search import related_code

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)
    with _pinned_bundle(repo_id) as bundle:
        hits = await _run_pinned_thread(
            related_code, getattr(bundle, "bm25", None), q[:400], limit
        )
    return {"hits": await asyncio.to_thread(_symbols_at, place, hits)}


@app.get("/api/repos/{repo_id}/symbols")
async def search_symbols(
    repo_id: str,
    q: str = "",
    limit: int = 20,
    at: str = "",
    request: Request = None,  # type: ignore[assignment]
) -> dict:
    """Functions, methods and classes whose name matches *q*.

    For the Wiki's jump palette: each result is a definition the index
    recorded, with its file and 1-based first line, so it opens in the source
    view. A repository without a graph answers ``available: false``. The
    index is of the Wiki's checkout: with ``at``, each definition is placed
    on the line that names it there, or left out with its file.
    """
    place = None
    if at:
        _require_local_session(request)
        place = await asyncio.to_thread(_place, repo_id, at)
    with _pinned_bundle(repo_id) as bundle:
        graph = await _run_pinned_thread(bundle.code_graph)
        if graph is None:
            return {"available": False, "symbols": []}
        index = await _run_pinned_thread(symbol_index, repo_id, graph)
        found = await _run_pinned_thread(index.search, q[:200], limit)
        if found:
            places = await _run_pinned_thread(_symbol_pages, repo_id)
            for item in found:
                item["page"] = places.get(item["file"])
    if place is not None and not place.is_source:
        found = await asyncio.to_thread(_symbols_at, place, found)
    return {"available": True, "symbols": found}


def _nav_view(repo_id: str, bundle, place):
    """The position index as the place shown has it, and whether a closer one
    is being made; ``(None, False)`` while there is no index."""

    from . import code_nav

    base = code_nav.base_of(bundle, str(place.repo))
    return (None, False) if base is None else code_nav.view(repo_id, base, place)


@app.get("/api/repos/{repo_id}/nav/names")
async def navigable_names(
    repo_id: str, path: str, request: Request, at: str = ""
) -> dict:
    """Every name in a file whose definition is known, by its position.

    Each is ``[line, start, end, is_definition, kind]``: the line from one,
    columns as a browser counts them. ``indexed`` is false for a file the position
    index does not cover; a name in it is looked up as it is clicked.
    """

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)

    def read(bundle):
        view, working = _nav_view(repo_id, bundle, place)
        if view is None:
            return {"indexed": False, "working": False, "exact": False, "names": []}
        return {
            "indexed": view.snapshot.covers(path) or (working and path.endswith(".py")),
            "working": working,
            "exact": view.exact(path),
            "names": view.spans(path),
        }

    with _pinned_bundle(repo_id) as bundle:
        return await _run_pinned_thread(read, bundle)


@app.get("/api/repos/{repo_id}/nav/at")
async def name_at(
    repo_id: str,
    path: str,
    line: int,
    request: Request,
    column: int = 0,
    word: str = "",
    at: str = "",
) -> dict:
    """What the name at a position is: where it is defined, and every use.

    ``precision`` is ``exact`` when the position index answered, ``name``
    when only the word was matched against files of the same language.
    """

    from . import code_nav

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)

    def read(bundle):
        view, _ = _nav_view(repo_id, bundle, place)
        found = view.lookup(path, line, column) if view is not None else None
        if found is None and word:
            found = code_nav.by_name(place, path, word[:200])
        return {"found": found}

    with _pinned_bundle(repo_id) as bundle:
        return await _run_pinned_thread(read, bundle)


@app.get("/api/repos/{repo_id}/origin")
async def origin_of_lines(
    repo_id: str, path: str, start: int, end: int, request: Request, at: str = ""
) -> dict:
    """What was asked for when lines ``start`` to ``end`` of a file were
    written, what uses the definition they are in, and which documents
    describe it (see ``code_origin``)."""

    from . import code_nav, code_origin
    from .file_outline import file_outline
    from .line_edit import LineEditError
    from .place_files import read_text
    from .repo_memory import file_blame

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)

    def read(file: str) -> str:
        return str(read_text(place, file)["content"])

    def tell(bundle) -> dict:
        lines = read(path).split("\n")
        first = min(max(1, start), len(lines))
        last = min(max(first, end), len(lines))
        items = file_outline(path, "\n".join(lines)) or []
        symbol = code_origin.symbol_of(items, first, last)
        folder = Path(place.folder or place.repo)
        blame = file_blame(folder, path, place.commit)
        answer = {
            "symbol": asdict(symbol) if symbol else None,
            "origins": code_origin.origins(place, path, lines, first, last, blame),
            "uses": None,
            "sessions": [],
            "reading": False,
        }
        alone = True
        if symbol:
            leaf = symbol.leaf
            text = lines[symbol.line - 1]
            spot = re.search(rf"(?<![\w$]){re.escape(leaf)}(?![\w$])", text)
            column = len(text[: spot.start()].encode("utf-16-le")) // 2 if spot else 0
            view, _ = _nav_view(repo_id, bundle, place)
            by_name = code_nav.by_name(place, path, leaf)
            found = view.lookup(path, symbol.line, column) if view and spot else None
            alone = by_name is None or len(by_name["definitions"]) < 2
            answer["uses"] = code_origin.uses(found or by_name, path, symbol)
            if found and alone and not answer["uses"]["total"]:
                # An index sees no use made by a macro or by a text, as a
                # command registered in one: do not say there is none.
                named = code_origin.uses(by_name, path, symbol)
                answer["uses"] = named if named["total"] else answer["uses"]
            answer["uses"]["column"] = column
            answer["sessions"], answer["reading"] = code_origin.sessions(
                Path(place.repo), path, symbol.name
            )
        span = (symbol.line, symbol.end_line) if symbol else (first, last)
        answer["docs"] = code_origin.documents(
            place, path, symbol, alone, code_origin.newest(blame, *span), read
        )
        return answer

    try:
        with _pinned_bundle(repo_id) as bundle:
            return await _run_pinned_thread(tell, bundle)
    except (LineEditError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _symbols_at(place, found: list[dict]) -> list[dict]:
    from .place_files import line_of

    there = []
    for item in found:
        # A file as a whole has no line of its own to look for.
        name = "\0" if item.get("kind") == "file" else str(item["name"])
        line = line_of(place, item["file"], name, int(item["line"] or 1))
        if line is not None:
            there.append({**item, "line": line})
    return there


def _outline_areas(repo_id: str, bundle) -> list[dict]:
    """The outline's top-level areas with the files each holds, as the map has them."""
    try:
        builder = _wiki(repo_id, bundle)
        cached_outline = getattr(builder, "cached_outline", None)
        outline = cached_outline() if callable(cached_outline) else None
    except Exception:  # noqa: BLE001 - steps keep their written areas
        return []
    if not outline:
        return []

    def files(page):
        yield from page.get("files") or []
        for child in page.get("children") or []:
            yield from files(child)

    def titles(page):
        yield str(page.get("title") or "")
        for child in page.get("children") or []:
            yield from titles(child)

    return [
        {
            "id": top["id"],
            "title": top.get("title") or top["id"],
            "files": list(files(top)),
            # Every page title in the area, so a part named after one of
            # its pages finds the area.
            "titles": [title for title in titles(top) if title],
        }
        for top in outline.get("pages") or []
        if top.get("id") != "overview"
    ]


_SYMBOL_PAGES_TTL_S = 300.0
_symbol_pages_cache: dict[str, tuple[float, dict]] = {}


def _symbol_pages(repo_id: str) -> dict:
    """The first Wiki page, in outline order, that cites each file.

    Outline order puts the top-level areas first, so a definition is shown in
    the area the map draws it in. Kept for a few minutes: pages change only
    when they are regenerated.
    """
    now = monotonic()
    cached = _symbol_pages_cache.get(repo_id)
    if cached and now - cached[0] < _SYMBOL_PAGES_TTL_S:
        return cached[1]
    places: dict[str, dict] = {}
    try:
        pages = _annotation_pages(repo_id)
    except Exception:  # noqa: BLE001 - definitions still list without pages
        pages = []
    for page in pages:
        if page.get("id") == "overview":
            continue
        for cite in page.get("citations") or []:
            file = str(cite.get("file") or "")
            if file and file not in places:
                places[file] = {"id": page.get("id"), "title": page.get("title")}
    _symbol_pages_cache[repo_id] = (now, places)
    return places


@app.get("/api/repos/{repo_id}/walkthroughs")
async def walkthroughs(repo_id: str) -> dict:
    """Code walkthroughs built for this repository's indexed commit.

    Built offline by ``scripts/walkthrough``. A repository without them, or
    with walkthroughs built from another commit, answers 404 and its Wiki
    lists none: their line numbers would point at the wrong code.
    """
    with _pinned_bundle(repo_id) as bundle:
        commit = getattr(getattr(bundle, "entry", None), "base_commit", None)
        data = await _run_pinned_thread(
            load_walkthroughs, load_config().data_dir, repo_id
        )
    if data is None:
        raise HTTPException(status_code=404, detail="No walkthroughs for this repo")
    if not _same_commit(data["repo"]["commit"], commit):
        raise HTTPException(
            status_code=404,
            detail="The walkthroughs were built from another commit",
        )
    return data


@app.get("/api/repos/{repo_id}/wiki/{page_id}/boundary")
async def wiki_page_boundary(repo_id: str, page_id: str) -> dict:
    """Callers into a page's cited symbols and the calls it makes outward.

    Read straight off the indexed graph, so the same commit always yields the
    same card; every row carries its exact call sites.
    """
    with _pinned_bundle(repo_id) as bundle:
        builder = await _run_pinned_thread(_wiki, repo_id, bundle)
        page_citations = getattr(builder, "page_citations", None)
        if callable(page_citations):
            citations = await _run_pinned_thread(page_citations, page_id)
        else:
            page = await _run_pinned_thread(builder.page, page_id)
            citations = page.get("citations", []) if isinstance(page, dict) else None
        if citations is None:
            raise HTTPException(
                status_code=404, detail=f"Unknown wiki page: {page_id!r}"
            )
        graph = await _run_pinned_thread(bundle.code_graph)
        if graph is None:
            return {
                "available": False,
                "focus": [],
                "inbound": [],
                "outbound": [],
                "truncated": False,
                "note": bundle.graph_unavailable_note(),
            }
        from .codemap import build_page_boundary

        return await _run_pinned_thread(
            build_page_boundary,
            graph,
            citations,
            repo_dir=bundle.entry.repo_dir,
            source_reader=getattr(bundle, "source_reader", None),
        )


def _files_with_pages(repo_id: str, bundle, cited_by: bool = True) -> dict:
    """The repository's files, each with the Wiki pages that cite it.

    The other half of the Wiki's mapping to code: a page cites lines of a
    file, and a file lists the pages (and line ranges) that talk about it.
    Without ``cited_by`` no page is read, and the names come at once.
    """

    repo_dir = str(bundle.entry.repo_dir)
    commit = str(getattr(bundle.entry, "base_commit", "") or "")
    paths = git_tree_paths(repo_dir, commit) if commit else None
    if paths is None:
        root = Path(repo_dir)
        paths = frozenset(
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file()
        )
    visible = sorted(p for p in paths if repository_path_is_visible(p))[:20000]
    cited: dict[str, list] = {}
    try:
        pages = _annotation_pages(repo_id) if cited_by else []
    except Exception:  # noqa: BLE001 - files still list without pages
        pages = []
    for page in pages:
        ranges: dict[str, list] = {}
        for cite in page.get("citations") or []:
            file = str(cite.get("file") or "")
            if not file:
                continue
            start = int(cite.get("start_line") or 0)
            end = int(cite.get("end_line") or start)
            ranges.setdefault(file, []).append([start, end])
        for file, spans in ranges.items():
            cited.setdefault(file, []).append(
                {"page": page.get("id"), "title": page.get("title"), "lines": spans}
            )
    return {
        "files": [{"path": p, "cited_by": cited.get(p, [])} for p in visible],
    }


@app.get("/api/repos/{repo_id}/files")
async def list_repository_files(
    repo_id: str,
    at: str = "",
    cited_by: bool = True,
    request: Request = None,  # type: ignore[assignment]
) -> dict:
    """The repository's files; with ``at``, those of another worktree or of a
    branch (see ``annotations.places``), which no Wiki page cites.

    ``cited_by=false`` leaves the citing pages out: finding them reads every
    page, which a reader of the names alone need not wait for."""

    if at:
        from ..annotations.places import PlaceError, files

        _require_local_session(request)
        place = await asyncio.to_thread(_place, repo_id, at)
        try:
            paths = await asyncio.to_thread(files, place)
        except PlaceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        visible = [p for p in paths if repository_path_is_visible(p)][:20000]
        return {"files": [{"path": p, "cited_by": []} for p in visible]}
    with _pinned_bundle(repo_id) as bundle:
        return await _run_pinned_thread(_files_with_pages, repo_id, bundle, cited_by)


@app.get("/api/repos/{repo_id}/branches")
async def list_branches(repo_id: str, request: Request) -> dict:
    """The repository's branches, to look at one without checking it out."""

    from ..annotations.places import PlaceError, branches

    _require_local_session(request)
    try:
        found = await asyncio.to_thread(branches, _checkout_dir(repo_id))
    except PlaceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"branches": found}


def _checkout_dir(repo_id: str) -> str:
    with _pinned_bundle(repo_id) as bundle:
        repo_dir = str(getattr(bundle.entry, "repo_dir", "") or "")
    if not repo_dir:
        raise HTTPException(status_code=409, detail="This Wiki has no checkout")
    return repo_dir


def _place(repo_id: str, at: str = ""):
    """The worktree or branch a request reads; "" is the Wiki's checkout."""

    from ..annotations.places import PlaceError, resolve

    try:
        return resolve(_checkout_dir(repo_id), at)
    except PlaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/files/raw")
async def read_whole_file(
    repo_id: str, path: str, request: Request, at: str = ""
) -> dict:
    """A file as it is on disk now, to edit whole in the file view."""

    from .line_edit import LineEditError
    from .place_files import read_text

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)
    try:
        return await asyncio.to_thread(read_text, place, path)
    except (LineEditError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/files/image")
async def read_image_file(
    repo_id: str, path: str, request: Request, at: str = ""
) -> dict:
    """A picture of the checkout (base64), for a page or a Markdown file."""

    from .line_edit import LineEditError
    from .place_files import read_picture

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)
    try:
        return await asyncio.to_thread(read_picture, place, path)
    except (LineEditError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class PreviewIn(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    port: int | None = Field(default=None, ge=1, le=65535)


def _preview_folder(repo_id: str, at: str) -> tuple[Path, Path]:
    place = _place(repo_id, at)
    if place.folder is None:
        raise HTTPException(
            status_code=409, detail="This branch has no folder to serve a page from"
        )
    return Path(_checkout_dir(repo_id)), Path(place.folder)


@app.get("/api/repos/{repo_id}/preview")
async def read_preview(repo_id: str, request: Request, at: str = "") -> dict:
    """The server of a checkout's web page, and what could serve it."""

    _require_local_session(request)
    where = await asyncio.to_thread(_preview_folder, repo_id, at)
    return await asyncio.to_thread(previews.status, *where)


@app.post("/api/repos/{repo_id}/preview")
async def start_preview(
    repo_id: str, body: PreviewIn, request: Request, at: str = ""
) -> dict:
    """Serve the page with a command the person chose."""

    _require_local_session(request)
    where = await asyncio.to_thread(_preview_folder, repo_id, at)
    try:
        return await asyncio.to_thread(previews.start, *where, body.command, body.port)
    except (previews.PreviewError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/repos/{repo_id}/preview")
async def stop_preview(repo_id: str, request: Request, at: str = "") -> dict:
    _require_local_session(request)
    where = await asyncio.to_thread(_preview_folder, repo_id, at)
    await asyncio.to_thread(previews.stop, where[1])
    return await asyncio.to_thread(previews.status, *where)


@app.get("/api/repos/{repo_id}/uncommitted")
async def uncommitted_changes(
    repo_id: str,
    request: Request,
    hunks: bool = False,
    against: str = "head",
    at: str = "",
) -> dict:
    """What the person changed in the checkout and has not committed: the
    files (for marks in the tree), and with ``hunks`` their diff. With
    ``against=branch``, everything the branch changes since it left the
    default branch."""

    from .uncommitted import UncommittedError, branch_changes, changes, status

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)
    if place.folder is None:
        # A branch read from git holds only what was committed.
        return {"branch": place.branch, "files": []}
    repo_dir = str(place.folder)
    read = branch_changes if against == "branch" else changes if hunks else status
    try:
        return await asyncio.to_thread(read, repo_dir)
    except UncommittedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/commands")
async def commands(repo_id: str, request: Request) -> dict:
    """The repository's own slash commands (``.claude/commands``), offered
    when a task starts with ``/``."""

    from .repo_commands import repo_commands

    _require_local_session(request)
    repo_dir = _checkout_dir(repo_id)
    return {"commands": await asyncio.to_thread(repo_commands, repo_dir)}


@app.get("/api/repos/{repo_id}/uncommitted/docs")
async def uncommitted_docs(
    repo_id: str, request: Request, against: str = "head"
) -> dict:
    """The repository's docs that the person's uncommitted edits (or,
    ``against=branch``, the branch's) made wrong, each with ``broken`` saying
    where and why, then those whose sections link to the changed lines."""

    from ..annotations.runner import changed_ranges
    from ..wiki.left_behind import left_behind
    from .uncommitted import UncommittedError, before_edits, changed_patch

    _require_local_session(request)
    repo_dir = _checkout_dir(repo_id)

    def wrong_docs() -> list:
        try:
            with before_edits(repo_dir, against) as (before, hunks):
                if before is None:
                    return []
                return left_behind(
                    before.folder, Path(repo_dir), hunks, before.complete
                )
        except (UncommittedError, OSError):
            logger.exception("could not check the docs of %s", repo_id)
            return []

    def find() -> list:
        ranges = changed_ranges(changed_patch(repo_dir, against))
        reached = wiki_annotations._pages_citing(repo_id)(ranges) if ranges else []
        docs = {page["id"]: page for page in reached if page.get("doc")}
        wrong = {
            doc["id"]: {
                "files": [],
                "sections": [],
                **docs.pop(doc["id"], {}),
                **doc,
                "doc": True,
            }
            for doc in wrong_docs()
        }
        return [*wrong.values(), *docs.values()]

    return {"docs": await asyncio.to_thread(find)}


@app.get("/api/repos/{repo_id}/files/markdown")
async def read_markdown_file(
    repo_id: str, path: str, request: Request, at: str = ""
) -> dict:
    """Any Markdown file of the checkout, cleaned as a document page is: its
    links to other documents open them, its pictures read from the checkout."""

    from ..wiki.repo_docs import clean_markdown
    from .line_edit import LineEditError
    from .place_files import read_text

    _require_local_session(request)
    place = await asyncio.to_thread(_place, repo_id, at)

    def build() -> dict:
        text = str(read_text(place, path)["content"])
        docs = {doc.path: doc for doc in find_docs(place.folder or place.repo)}
        return {"path": path, "markdown": clean_markdown(text, path, docs)}

    try:
        return await asyncio.to_thread(build)
    except (LineEditError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/repos/{repo_id}/files/outline")
async def outline_file(repo_id: str, body: dict, request: Request) -> dict:
    """The types and functions of a file, in order: ``{path, at}``, and the
    ``text`` of one being edited, read instead of the file on disk.

    Parsed as it is asked for, so no index need be ready. A file in a language
    without an outline answers ``available: false``.
    """

    from .file_outline import file_outline
    from .line_edit import LineEditError
    from .place_files import read_text

    _require_local_session(request)
    body = body or {}
    path = str(body.get("path") or "")
    place = await asyncio.to_thread(_place, repo_id, str(body.get("at") or ""))

    def build() -> dict:
        text = body.get("text")
        if not isinstance(text, str):
            text = str(read_text(place, path)["content"])
        items = file_outline(path, text)
        return {
            "available": items is not None,
            "items": [item.as_dict() for item in items or []],
        }

    try:
        return await asyncio.to_thread(build)
    except (LineEditError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/repos/{repo_id}/files/write")
async def write_whole_file(repo_id: str, body: dict, request: Request) -> dict:
    """Save a file edited whole: ``{path, expect, text}``, *expect* being the
    file as it was opened; a file changed on disk since is left alone (409)."""

    from .line_edit import LineEditConflict, LineEditError, write_file
    from .place_files import writable

    _require_local_session(request)
    body = body or {}
    place = await asyncio.to_thread(_place, repo_id, str(body.get("at") or ""))
    try:
        return await asyncio.to_thread(
            write_file,
            writable(place),
            str(body.get("path") or ""),
            str(body.get("expect") or ""),
            str(body.get("text") or ""),
        )
    except LineEditConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (LineEditError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/source")
async def source(
    repo_id: str,
    file: str,
    start: int | None = None,
    end: int | None = None,
    commit: str | None = None,
    definition: bool = True,
    at: str = "",
    request: Request = None,  # type: ignore[assignment]
) -> dict:
    """Read source from the commit that produced the active graph payload.

    A slice that starts inside a function also carries that function's
    signature as ``definition``, so a cropped window never loses it. With
    ``at``, the file is another worktree's or a branch's instead (see
    ``annotations.places``), which only a local Wiki's session may read.
    """
    if at:
        from .place_files import source_slice

        _require_local_session(request)
        place = await asyncio.to_thread(_place, repo_id, at)
        found = await asyncio.to_thread(source_slice, place, file, start, end)
        if found is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file!r}")
        return found
    with _pinned_bundle(repo_id) as bundle:
        result = None
        current = False
        source_reader = None
        if commit:
            window = _commit_window(repo_id, bundle)
            entry = window.resolve(commit) if window.available else None
            if entry is not None:
                result = await _run_pinned_thread(
                    _historical_source_slice,
                    bundle,
                    window.source_for,
                    commit,
                    file,
                    start,
                    end,
                )
            else:
                base = str(bundle.entry.base_commit or "")
                requested = commit.strip().lower()
                if requested not in {base.lower(), base[:8].lower()}:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Unknown commit for this repo: {commit!r}",
                    )
                source_reader = getattr(bundle, "source_reader", None)
                if source_reader is not None:
                    current = True
                    result = await _run_pinned_thread(
                        bound_source_slice,
                        source_reader,
                        file,
                        start,
                        end,
                    )
        else:
            source_reader = getattr(bundle, "source_reader", None)
            if source_reader is not None:
                current = True
                result = await _run_pinned_thread(
                    bound_source_slice,
                    source_reader,
                    file,
                    start,
                    end,
                )
        if result is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file!r}")
        if current and definition:
            result = await _run_pinned_thread(
                _with_definition, bundle, source_reader, result
            )
        return result


def _with_definition(bundle, source_reader, result: dict) -> dict:
    """Attach the enclosing definition's signature; never fail the slice."""
    try:
        graph = bundle.code_graph()
    except Exception:  # noqa: BLE001 - a slice without a graph stays plain
        return result

    def read_lines(first: int, last: int):
        piece = bound_source_slice(source_reader, result["file"], first, last)
        return piece["content"].splitlines() if piece else None

    return attach_definition(result, graph, read_lines)


@app.get("/api/repos/{repo_id}/commits")
async def commits(repo_id: str) -> dict:
    """Commits selectable in the graph view, newest first.

    Backed by ``scripts/build_commit_window.py``. Repos without a prebuilt
    window return ``available=False`` and the UI keeps its single-commit label.
    """
    with _pinned_bundle(repo_id) as bundle:
        window = _commit_window(repo_id, bundle)
        return await _run_pinned_thread(window.summary)


@app.get("/api/repos/{repo_id}/codemap")
async def codemap(
    repo_id: str,
    symbol: str | None = None,
    direction: str = "both",
    depth: int = 2,
    max_nodes: int = 40,
    commit: str | None = None,
) -> dict:
    """Dependency subgraph ("codemap") around *symbol* (or a central default).

    Returns ``{available, root, nodes, edges, mermaid, ...}``; the ``mermaid``
    field renders directly in the frontend's existing diagram component.
    """
    with _pinned_bundle(repo_id) as bundle:
        # Prefer a commit-window snapshot when one exists: an explicit ``commit``
        # selects that point in history, and an absent one still defaults to the
        # window's newest commit so the graph matches the selector's default.
        window = _commit_window(repo_id, bundle)
        graph = None
        selected_commit = None
        loaded_from_window = False
        fell_back = False
        if window.available:
            entry = window.resolve(commit)
            if entry is None and commit:
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown commit for this repo: {commit!r}",
                )
            graph = await _run_pinned_thread(window.graph_for, commit)
            if entry is not None and graph is not None:
                selected_commit = entry.get("sha")
                loaded_from_window = True
        if graph is None:
            # The snapshot was absent or unloadable (e.g. a graph.pkl written under
            # an older schema_version). Serving the repo's default graph is fine;
            # reporting it as the requested commit is not -- the client would render
            # one commit's graph under another commit's label.
            graph = await _run_pinned_thread(bundle.code_graph)
            selected_commit = bundle.entry.base_commit
            fell_back = window.available
        if graph is None:
            return {
                "available": False,
                "nodes": [],
                "edges": [],
                "hierarchy": {
                    "root": "hier::root",
                    "nodes": [],
                    "open_files": [],
                },
                "mermaid": "",
                "note": bundle.graph_unavailable_note(),
                "setup": bundle.graph_setup().to_dict(),
            }
        from .codemap import build_codemap

        hierarchy_graph = (
            None
            if loaded_from_window
            else await _run_pinned_thread(bundle.hierarchical_graph)
        )
        result = await _run_pinned_thread(
            build_codemap,
            graph,
            symbol,
            direction,
            depth,
            max_nodes,
            repo_dir=bundle.entry.repo_dir,
            repo_commit=selected_commit if loaded_from_window else None,
            hierarchy_graph=hierarchy_graph,
            source_reader=(
                None if loaded_from_window else getattr(bundle, "source_reader", None)
            ),
            source_selection=(
                _manifest_source_selection(bundle) if loaded_from_window else None
            ),
        )
        # Let the client confirm which snapshot it is looking at. ``fell_back``
        # marks the case where a window exists but its snapshot could not be served,
        # so the UI can say so instead of implying the selection took effect.
        if isinstance(result, dict):
            result["commit"] = selected_commit
            if fell_back:
                result["fell_back"] = True
        return result


@app.get("/api/repos/{repo_id}/modulemap")
async def modulemap(
    repo_id: str,
    focus: str | None = None,
    granularity: str = "auto",
    depth: int = 2,
    max_nodes: int = 60,
    include_tests: bool = False,
    commit: str | None = None,
) -> dict:
    """Module ("which file depends on which") view, projected from the symbol graph.

    The symbol codemap cannot answer this — a re-export barrel has no outgoing
    symbol references — so this aggregates reference edges through each symbol's
    file. Same ``{nodes, edges, hierarchy, mermaid}`` shape as ``/codemap``.
    """
    with _pinned_bundle(repo_id) as bundle:
        window = _commit_window(repo_id, bundle)
        graph = None
        selected_commit = None
        loaded_from_window = False
        fell_back = False
        if window.available:
            entry = window.resolve(commit)
            if entry is None and commit:
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown commit for this repo: {commit!r}",
                )
            graph = await _run_pinned_thread(window.graph_for, commit)
            if entry is not None and graph is not None:
                selected_commit = entry.get("sha")
                loaded_from_window = True
        if graph is None:
            graph = await _run_pinned_thread(bundle.code_graph)
            selected_commit = bundle.entry.base_commit
            fell_back = window.available
        if graph is None:
            return {
                "available": False,
                "granularity": (
                    granularity if granularity in ("file", "directory") else "file"
                ),
                "nodes": [],
                "edges": [],
                "hierarchy": {
                    "root": "hier::root",
                    "nodes": [],
                    "open_files": [],
                },
                "mermaid": "",
                "note": bundle.graph_unavailable_note(),
                "setup": bundle.graph_setup().to_dict(),
            }
        from .modulemap import build_modulemap

        result = await _run_pinned_thread(
            build_modulemap,
            graph,
            focus,
            granularity,
            depth,
            max_nodes,
            repo_dir=bundle.entry.repo_dir,
            include_tests=include_tests,
            repo_commit=selected_commit if loaded_from_window else None,
            source_reader=(
                None if loaded_from_window else getattr(bundle, "source_reader", None)
            ),
            source_selection=(
                _manifest_source_selection(bundle) if loaded_from_window else None
            ),
        )
        if isinstance(result, dict):
            result["commit"] = selected_commit
            if fell_back:
                result["fell_back"] = True
        return result


@app.post("/api/repos/{repo_id}/edge-label", response_model=EdgeLabelResponse)
async def edge_label(repo_id: str, req: EdgeLabelRequest) -> EdgeLabelResponse:
    """Short LLM phrase describing how the source symbol uses the target.

    On-demand + cached; gated by ``edge_labels`` config. Returns ``label=""``
    (with ``disabled``/empty) whenever the feature is off or nothing could be
    generated — the UI falls back to its ref-count display.
    """
    if not bool(getattr(load_config(), "edge_labels", False)):
        return EdgeLabelResponse(label="", disabled=True)
    with _pinned_bundle(repo_id) as bundle:
        try:
            labeler = _edge_labeler(repo_id, req.commit, bundle)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        anchors = [a.model_dump() for a in req.anchors]
        label, cached = await _run_pinned_thread(
            labeler.label,
            req.source.file,
            req.source.line,
            req.source.end_line,
            req.source.label,
            req.target.file,
            req.target.line,
            req.target.end_line,
            req.target.label,
            anchors,
        )
        return EdgeLabelResponse(label=label, cached=cached)


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    if not req.messages or req.messages[-1].role != "user":
        raise HTTPException(
            status_code=400, detail="last message must be from the user"
        )
    query = req.messages[-1].content.strip()
    if not query:
        raise HTTPException(status_code=400, detail="query must not be empty")

    with _pinned_bundle(req.repo_id) as bundle:
        await _run_pinned_thread(bundle.ensure_runtime)
        if bundle.runner is None:
            raise HTTPException(status_code=503, detail="repo runtime is unavailable")

        # Earlier messages give the agent context so it can resolve follow-ups
        # like "what calls it?".
        chat_history = [
            {"role": message.role, "content": message.content}
            for message in req.messages[:-1]
        ]

        try:
            result = await _run_pinned_thread(
                bundle.runner.run,
                query,
                chat_history=chat_history,
            )
        except Exception as exc:  # noqa: BLE001 - clean 500 without query content
            logger.error(
                "agent run failed for %r: %s",
                req.repo_id,
                exc,
                exc_info=True,
            )
            raise HTTPException(status_code=500, detail="agent run failed") from exc

        source_reader = getattr(bundle, "source_reader", None)
        if source_reader is None:
            raise HTTPException(
                status_code=503,
                detail="authenticated repository source is unavailable",
            )
        return await _run_pinned_thread(
            agent_result_to_response,
            result,
            repo_path=getattr(bundle.entry, "repo_dir", ""),
            source_reader=source_reader,
        )


def _parse_args(
    argv: list[str] | None = None,
    *,
    prog: str = "codenib-web",
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Start the CodeNib FastAPI service.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("CODENIB_DEMO_HOST", "127.0.0.1"),
        help="interface to bind",
    )
    parser.add_argument(
        "--port",
        type=argparse_tcp_port,
        default=os.environ.get("CODENIB_DEMO_PORT", "8000"),
        help="TCP port to bind",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="reload the server when source files change",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Run the ``codenib-web`` console entry point."""
    import uvicorn

    from .standby import serve

    args = _parse_args(argv)
    if args.reload:
        uvicorn.run("codenib.web.app:app", host=args.host, port=args.port, reload=True)
    else:
        serve(app, args.host, args.port)


if __name__ == "__main__":
    main()
