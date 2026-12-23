# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for non-blocking web runtime behavior."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import routing
from fastapi.testclient import TestClient

import codenib.web.app as web_app
import codenib.wiki.media_generation as media_generation
from codenib.repository_source_selection import RepositorySourceSelection
from codenib.source_fingerprint import capture_repository_source
from codenib.web.schemas import ChatRequest, ChatResponse


def test_request_timing_header_and_slow_log_exclude_query(monkeypatch, caplog):
    ticks = iter((10.0, 12.5))
    monkeypatch.setattr(web_app, "perf_counter", lambda: next(ticks))
    # Managed loggers do not propagate to pytest's root capture handler.
    # Attach it explicitly so this check also works without prior test setup.
    monkeypatch.setattr(
        web_app.logger, "handlers", [*web_app.logger.handlers, caplog.handler]
    )

    with caplog.at_level(logging.INFO, logger=web_app.logger.name):
        response = TestClient(web_app.app).get("/api/health?secret=query")

    assert response.headers["server-timing"] == "codenib;dur=2500.0"
    app_messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == web_app.logger.name
    ]
    assert "Slow API request: GET /api/health 2500.0 ms" in app_messages
    assert all("secret=query" not in message for message in app_messages)


@pytest.mark.parametrize("suffix", ["wiki", "wiki/overview", "wiki-map"])
def test_busy_wiki_generation_returns_retryable_response(monkeypatch, suffix):
    from codenib.wiki.store import WikiGenerationBusyError

    def busy(*_args, **_kwargs):
        raise WikiGenerationBusyError("Wiki generation lock wait timed out")

    monkeypatch.setattr(web_app, "_bundle", lambda _id: SimpleNamespace())
    monkeypatch.setattr(web_app, "_wiki", busy)
    response = TestClient(web_app.app).get(f"/api/repos/repo/{suffix}")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.headers["cache-control"] == "no-store"
    assert "still being prepared" in response.json()["detail"]


def test_web_app_has_no_retained_storage_control_plane() -> None:
    # New FastAPI versions retain included router nodes. Walk the public route
    # contexts so this guard still inspects all endpoints, including hidden ones.
    walk_routes = getattr(routing, "iter_route_contexts", iter)
    paths = {route.path for route in walk_routes(web_app.app.routes)}

    assert "/api/visitor-wikis/{attempt}" in paths
    assert not any("index-jobs" in path for path in paths)
    assert not hasattr(web_app, "_configured_local_index_runtime")


def test_area_map_works_before_pages_or_evidence_are_generated(monkeypatch):
    import codenib.web.codemap as codemap

    state = {"outline": None}

    class Builder:
        def cached_outline(self):
            return state["outline"]

        def page_citations(self, _page_id, *, cached_only=False):
            pytest.fail("system map must not depend on page citations")

        def page_tree(self):
            pytest.fail("optional map must not generate a cold outline")

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir="/repo", base_commit="same-commit"),
        code_graph=lambda: object(),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())

    def build(_graph, areas, **_kw):
        assert areas == [
            {"id": "runtime", "title": "runtime", "files": ["runtime.py", "child.py"]}
        ]
        return {"available": True}

    monkeypatch.setattr(codemap, "build_area_map", build)
    assert asyncio.run(web_app.wiki_area_map("repo"))["reason"] == "outline_pending"
    state["outline"] = {
        "pages": [
            {"id": "overview", "files": ["README.md"]},
            {
                "id": "runtime",
                "files": ["runtime.py"],
                "children": [{"id": "child", "files": ["child.py", "runtime.py"]}],
            },
        ]
    }
    assert asyncio.run(web_app.wiki_area_map("repo"))["available"] is True
    bundle.code_graph = lambda: None
    assert asyncio.run(web_app.wiki_area_map("repo"))["reason"] == "graph_unavailable"


def test_wiki_area_map_is_built_once_per_graph_and_outline(monkeypatch):
    from codenib.web import codemap

    class Graph:
        pass

    outline = {"pages": [{"id": "runtime", "files": ["runtime.py"]}]}

    class Builder:
        def cached_outline(self):
            return outline

    graphs = [Graph()]
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir="/repo"), code_graph=lambda: graphs[0]
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    builds = []

    def build(graph, areas, **_kw):
        builds.append((graph, [area["files"] for area in areas]))
        return {"available": True, "build": len(builds)}

    monkeypatch.setattr(codemap, "build_area_map", build)

    first = asyncio.run(web_app.wiki_area_map("repo"))
    assert asyncio.run(web_app.wiki_area_map("repo")) == first
    assert len(builds) == 1

    # A changed outline and a new generation's graph are each built afresh.
    outline["pages"][0]["files"] = ["runtime.py", "loop.py"]
    assert asyncio.run(web_app.wiki_area_map("repo"))["build"] == 2
    graphs[0] = Graph()
    assert asyncio.run(web_app.wiki_area_map("repo"))["build"] == 3
    assert [files for _graph, files in builds] == [
        [["runtime.py"]],
        [["runtime.py", "loop.py"]],
        [["runtime.py", "loop.py"]],
    ]


def test_visual_evidence_summary_hides_stale_facts_and_keeps_ready_bindings():
    persisted = {
        "media_manifest": {
            "commit": "a" * 40,
            "artifact_count": 1,
            "source_selection_digest": "sha256:" + "c" * 64,
        },
        "visual_facts_manifest": {
            "fact_count": 1,
            "facts": [
                {
                    "artifact_path": "docs/architecture.svg",
                    "extractor": "gemini",
                    "entities": [
                        {"name": "WikiService", "type": "component", "confidence": 0.9}
                    ],
                    "relations": [],
                    "claims": [
                        {"text": "The Wiki has one service.", "confidence": 0.9}
                    ],
                }
            ],
        },
        "grounding_manifest": {
            "binding_count": 2,
            "bindings": [
                {
                    "artifact_path": "docs/architecture.svg",
                    "entity_name": "WikiService",
                    "source_path": "src/wiki.py",
                    "symbol": "WikiService",
                    "line": 7,
                    "score": 0.9,
                    "evidence": "exact symbol match",
                },
                {
                    "artifact_path": "docs/architecture.svg",
                    "entity_name": "WikiService",
                    "source_path": "src/maybe.py",
                    "symbol": "Service",
                    "line": 3,
                    "score": 0.4,
                    "evidence": "partial symbol match",
                },
            ],
        },
    }
    current = SimpleNamespace(
        entry=SimpleNamespace(base_commit="a" * 40),
        manifest=SimpleNamespace(source_selection_digest="sha256:" + "c" * 64),
    )

    ready = web_app._summarize_wiki_visual_evidence(persisted, current)

    assert ready["state"] == "ready"
    assert ready["facts"][0]["entities"][0]["name"] == "WikiService"
    assert len(ready["bindings"]) == 2
    current.manifest.source_selection_digest = "sha256:" + "d" * 64
    changed_selection = web_app._summarize_wiki_visual_evidence(persisted, current)
    assert changed_selection["state"] == "stale"
    assert changed_selection["facts"] == [] and changed_selection["bindings"] == []

    stale = web_app._summarize_wiki_visual_evidence(
        persisted,
        SimpleNamespace(
            entry=SimpleNamespace(base_commit="b" * 40),
            manifest=SimpleNamespace(source_selection_digest="sha256:" + "c" * 64),
        ),
    )

    assert stale["state"] == "stale"
    assert stale["facts"] == []
    assert stale["bindings"] == []


def test_visual_evidence_endpoint_reads_a_pinned_repository_generation(monkeypatch):
    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="a" * 40),
        manifest=SimpleNamespace(source_selection_digest="sha256:" + "c" * 64),
    )
    persisted = {
        "media_manifest": {
            "commit": "a" * 40,
            "artifact_count": 0,
            "source_selection_digest": "sha256:" + "c" * 64,
        },
        "visual_facts_manifest": {"fact_count": 0, "facts": []},
        "grounding_manifest": {"binding_count": 0, "bindings": []},
    }

    @contextmanager
    def pinned(_repo_id):
        yield bundle

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(web_app, "_pinned_bundle", pinned)
    monkeypatch.setattr(web_app, "_run_pinned_thread", run_inline)
    monkeypatch.setattr(
        web_app, "_load_wiki_visual_evidence", lambda _bundle: persisted
    )

    response = asyncio.run(web_app.wiki_visual_evidence("repository"))

    assert response["state"] == "ready"
    assert response["source_commit"] == "a" * 40


@pytest.mark.parametrize(
    ("artifact_path", "media_type"),
    [
        ("docs/architecture.png", "image/png"),
        ("docs/architecture.svg", "image/svg+xml"),
    ],
)
def test_visual_evidence_media_serves_only_current_manifest_artifacts(
    monkeypatch, artifact_path, media_type
):
    class SourceReader:
        def captured_relative_path(self, path):
            return path

        def read_prefix(self, relative, *, max_bytes):
            assert relative == artifact_path
            assert max_bytes == 32 * 1024 * 1024 + 1
            return b"current-image"

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="a" * 40),
        manifest=SimpleNamespace(source_selection_digest="sha256:" + "c" * 64),
        source_reader=SourceReader(),
    )
    persisted = {
        "media_manifest": {
            "commit": "a" * 40,
            "artifact_count": 1,
            "source_selection_digest": "sha256:" + "c" * 64,
        },
        "visual_facts_manifest": {
            "fact_count": 1,
            "facts": [
                {
                    "artifact_path": artifact_path,
                    "artifact_sha256": hashlib.sha256(b"current-image").hexdigest(),
                    "extractor": "gemini",
                    "entities": [],
                    "relations": [],
                    "claims": [],
                }
            ],
        },
        "grounding_manifest": {"binding_count": 0, "bindings": []},
    }

    @contextmanager
    def pinned(_repo_id):
        yield bundle

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(web_app, "_pinned_bundle", pinned)
    monkeypatch.setattr(web_app, "_run_pinned_thread", run_inline)
    monkeypatch.setattr(
        web_app, "_load_wiki_visual_evidence", lambda _bundle: persisted
    )

    response = asyncio.run(
        web_app.wiki_visual_evidence_media(
            "repository",
            file=artifact_path,
            commit="a" * 40,
        )
    )

    assert response.body == b"current-image"
    assert response.media_type == media_type
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    if media_type == "image/svg+xml":
        assert (
            response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        )

    with pytest.raises(web_app.HTTPException) as stale:
        asyncio.run(
            web_app.wiki_visual_evidence_media(
                "repository",
                file=artifact_path,
                commit="b" * 40,
            )
        )
    assert stale.value.status_code == 409

    with pytest.raises(web_app.HTTPException) as unknown:
        asyncio.run(
            web_app.wiki_visual_evidence_media(
                "repository",
                file="docs/not-in-manifest.png",
                commit="a" * 40,
            )
        )
    assert unknown.value.status_code == 404

    with pytest.raises(web_app.HTTPException) as old_page:
        asyncio.run(
            web_app.wiki_visual_evidence_media(
                "repository",
                file=artifact_path,
                commit="a" * 40,
                sha256="b" * 64,
            )
        )
    assert old_page.value.status_code == 409

    # A fresh reader may capture new bytes at the same commit after reindexing.
    # The old fact pack must not be paired with that new image.
    monkeypatch.setattr(
        bundle.source_reader, "read_prefix", lambda *args, **kwargs: b"new-image"
    )
    with pytest.raises(web_app.HTTPException) as changed:
        asyncio.run(
            web_app.wiki_visual_evidence_media(
                "repository",
                file=artifact_path,
                commit="a" * 40,
            )
        )
    assert changed.value.status_code == 409
    assert "regenerate" in changed.value.detail


def test_lifespan_injects_local_native_authority_resolver(monkeypatch):
    captured = {}
    config = SimpleNamespace(
        registry_path="/tmp/qa_registry.json",
        data_dir="/tmp/data",
        wiki_generation_model="model",
        wiki_agent=False,
        wiki_generation_api_base=None,
        wiki_generation_api_key=None,
        wiki_generation_options={},
    )
    resolver = object()

    class Registry:
        def __init__(self, supplied_config, **kwargs):
            captured["config"] = supplied_config
            captured.update(kwargs)

        def load_all(self):
            captured["loaded"] = True

        def list_infos(self):
            return []

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "RepoRegistry", Registry)
    monkeypatch.setattr(web_app, "authorize_local_manifest_vector", resolver)
    monkeypatch.setattr(
        web_app,
        "_wiki_narrator",
        lambda _config: SimpleNamespace(model="model", enabled=False, cache_dir=None),
    )
    application = SimpleNamespace(state=SimpleNamespace())

    async def run_lifespan():
        async with web_app.lifespan(application):
            assert application.state.registry is not None
            assert "pages" not in captured

    monkeypatch.setattr(
        web_app.previews, "stop_all", lambda: captured.update(pages="ended")
    )
    asyncio.run(run_lifespan())

    assert captured == {
        "config": config,
        "pages": "ended",
        "native_index_authorization_resolver": resolver,
        "allow_missing_native_index_authorization": True,
        "loaded": True,
        "closed": True,
    }


def test_lifespan_closes_registry_when_startup_is_cancelled(monkeypatch):
    captured = {}
    config = SimpleNamespace(registry_path="/tmp/qa_registry.json")

    class Registry:
        def __init__(self, _config, **_kwargs):
            pass

        def load_all(self):
            raise asyncio.CancelledError()

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "RepoRegistry", Registry)
    application = SimpleNamespace(state=SimpleNamespace())

    async def run_lifespan():
        async with web_app.lifespan(application):
            raise AssertionError("cancelled startup must not yield")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_lifespan())

    assert captured == {"closed": True}


def test_lifespan_defers_optional_wiki_store_initialization(monkeypatch):
    events = []
    config = SimpleNamespace(
        registry_path="/tmp/qa_registry.json",
        data_dir="/tmp/data",
        wiki_agent=True,
        wiki_generation_model="model",
    )

    class Registry:
        def __init__(self, _config, **_kwargs):
            pass

        def load_all(self):
            events.append("registry-load")

        def list_infos(self):
            return []

        def close(self):
            events.append("registry-close")

    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "RepoRegistry", Registry)
    monkeypatch.setattr(
        web_app,
        "SQLiteWikiStore",
        lambda *_args, **_kwargs: pytest.fail("Wiki store opened during startup"),
    )
    monkeypatch.setattr(
        web_app,
        "_wiki_narrator",
        lambda _config: SimpleNamespace(model="model", enabled=True, cache_dir=None),
    )
    application = SimpleNamespace(state=SimpleNamespace())

    async def run_lifespan():
        async with web_app.lifespan(application):
            events.append("serve")
            assert application.state.wiki_store is None

    asyncio.run(run_lifespan())

    assert events == ["registry-load", "serve", "registry-close"]


def test_oversized_chat_request_is_rejected_before_runtime_lookup(monkeypatch):
    def unexpected_registry_lookup():
        raise AssertionError("invalid chat payload reached the repository runtime")

    monkeypatch.setattr(web_app, "_registry", unexpected_registry_lookup)

    response = TestClient(web_app.app).post(
        "/api/chat",
        json={
            "repo_id": "missing",
            "messages": [{"role": "user", "content": "bounded"} for _ in range(129)],
        },
    )

    assert response.status_code == 422


def test_chat_maps_citations_off_loop_from_the_served_checkout(monkeypatch):
    calls = []
    runner_result = object()
    source_reader = object()

    class Runner:
        def run(self, query, *, chat_history):
            assert query == "Where is runtime?"
            assert chat_history == []
            return runner_result

    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            repo_dir="/served/checkout",
            base_commit="a" * 40,
        ),
        runner=Runner(),
        ensure_runtime=lambda: None,
        source_reader=source_reader,
    )

    class Registry:
        def get(self, repo_id):
            return bundle if repo_id == "repo" else None

    def fake_mapping(result, *, repo_path, source_reader: object):
        assert result is runner_result
        assert repo_path == "/served/checkout"
        assert source_reader is bundle.source_reader
        return ChatResponse(answer="answer")

    async def fake_to_thread(func, *args, **kwargs):
        observed = args[0] if func is web_app._capture_thread_outcome else func
        calls.append(observed)
        return func(*args, **kwargs)

    monkeypatch.setattr(web_app, "_registry", Registry)
    monkeypatch.setattr(web_app, "agent_result_to_response", fake_mapping)
    monkeypatch.setattr(web_app.asyncio, "to_thread", fake_to_thread)

    response = asyncio.run(
        web_app.chat(
            ChatRequest(
                repo_id="repo",
                messages=[{"role": "user", "content": "Where is runtime?"}],
            )
        )
    )

    assert response.answer == "answer"
    assert calls == [bundle.ensure_runtime, bundle.runner.run, fake_mapping]


def test_chat_pins_one_bundle_generation_through_response_mapping(monkeypatch):
    events = []
    result = object()

    class Runner:
        def run(self, _query, *, chat_history):
            assert chat_history == []
            assert events == ["pin-enter", "runtime"]
            events.append("run")
            return result

    def ensure_runtime():
        assert events == ["pin-enter"]
        events.append("runtime")

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir="/served/checkout"),
        runner=Runner(),
        ensure_runtime=ensure_runtime,
        source_reader=object(),
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            assert repo_id == "repo"
            events.append("pin-enter")
            try:
                yield bundle
            finally:
                events.append("pin-exit")

    def map_response(observed, **_kwargs):
        assert observed is result
        assert events == ["pin-enter", "runtime", "run"]
        events.append("map")
        return ChatResponse(answer="answer")

    async def inline(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(web_app, "agent_result_to_response", map_response)
    monkeypatch.setattr(web_app.asyncio, "to_thread", inline)

    response = asyncio.run(
        web_app.chat(
            ChatRequest(
                repo_id="repo",
                messages=[{"role": "user", "content": "Where is runtime?"}],
            )
        )
    )

    assert response.answer == "answer"
    assert events == ["pin-enter", "runtime", "run", "map", "pin-exit"]


def test_pinned_bundle_preserves_get_only_registry_fallback(monkeypatch):
    bundle = object()
    calls = []

    class Registry:
        def get(self, repo_id):
            calls.append(repo_id)
            return bundle if repo_id == "repo" else None

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)

    with web_app._pinned_bundle("repo") as observed:
        assert observed is bundle

    with pytest.raises(web_app.HTTPException) as error:
        with web_app._pinned_bundle("missing"):
            raise AssertionError("missing bundle context yielded")

    assert error.value.status_code == 404
    assert calls == ["repo", "missing"]


def test_pinned_bundle_releases_on_exact_base_exception(monkeypatch):
    stop = SystemExit("request stopped")
    events = []

    class Registry:
        @contextmanager
        def pin(self, _repo_id):
            events.append("pin-enter")
            try:
                yield object()
            finally:
                events.append("pin-exit")

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)

    with pytest.raises(SystemExit) as observed:
        with web_app._pinned_bundle("repo"):
            raise stop

    assert observed.value is stop
    assert events == ["pin-enter", "pin-exit"]


def test_chat_cancellation_keeps_bundle_pinned_until_worker_settles(monkeypatch):
    events = []
    worker_started = threading.Event()
    release_worker = threading.Event()

    class Runner:
        def run(self, _query, *, chat_history):
            assert chat_history == []
            events.append("worker-enter")
            worker_started.set()
            assert release_worker.wait(timeout=5)
            events.append("worker-exit")
            return object()

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir="/served/checkout"),
        runner=Runner(),
        ensure_runtime=lambda: None,
        source_reader=object(),
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            assert repo_id == "repo"
            events.append("pin-enter")
            try:
                yield bundle
            finally:
                events.append("pin-exit")

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)

    async def cancel_while_worker_is_blocked():
        request = asyncio.create_task(
            web_app.chat(
                ChatRequest(
                    repo_id="repo",
                    messages=[{"role": "user", "content": "Where is runtime?"}],
                )
            )
        )
        started = await asyncio.to_thread(worker_started.wait, 5)
        assert started
        request.cancel()
        for _ in range(3):
            await asyncio.sleep(0)
        assert not request.done()
        assert events == ["pin-enter", "worker-enter"]
        release_worker.set()
        with pytest.raises(asyncio.CancelledError):
            await request

    asyncio.run(cancel_while_worker_is_blocked())

    assert events == ["pin-enter", "worker-enter", "worker-exit", "pin-exit"]


def test_pinned_thread_preserves_cancelled_error_identity():
    failure = asyncio.CancelledError("thread cancelled")

    def fail():
        raise failure

    async def observe():
        try:
            await web_app._run_pinned_thread(fail)
        except BaseException as observed:  # noqa: B036 - assert exact carrier
            return observed
        raise AssertionError("thread failure did not propagate")

    assert asyncio.run(observe()) is failure


def test_pinned_thread_does_not_read_hostile_exception_class():
    touched = []

    class HostileFailure(BaseException):
        @property
        def __class__(self):
            touched.append("class")
            raise SystemExit("spoofed worker failure")

    failure = HostileFailure()

    def fail():
        raise failure

    async def observe():
        try:
            await web_app._run_pinned_thread(fail)
        except BaseException as observed:  # noqa: B036 - assert exact carrier
            return observed
        raise AssertionError("thread failure did not propagate")

    assert asyncio.run(observe()) is failure
    assert touched == []


def test_pinned_thread_maps_stop_iteration_without_losing_exact_cause():
    failure = StopIteration("thread stop")

    def fail():
        raise failure

    async def observe():
        with pytest.raises(RuntimeError) as observed:
            await web_app._run_pinned_thread(fail)
        return observed.value

    observed = asyncio.run(observe())

    assert str(observed) == "thread worker raised an iteration sentinel"
    assert observed.__cause__ is failure


def test_pinned_thread_outer_cancellation_precedes_worker_failure():
    worker_started = threading.Event()
    release_worker = threading.Event()
    worker_finished = threading.Event()

    def fail_after_release():
        worker_started.set()
        assert release_worker.wait(5)
        worker_finished.set()
        raise StopIteration("secondary worker stop")

    async def cancel_worker():
        request = asyncio.create_task(web_app._run_pinned_thread(fail_after_release))
        assert await asyncio.to_thread(worker_started.wait, 5)
        request.cancel()
        await asyncio.sleep(0)
        assert not request.done()
        release_worker.set()
        with pytest.raises(asyncio.CancelledError):
            await request

    asyncio.run(cancel_worker())

    assert worker_finished.is_set()


def test_wiki_cache_rebuilds_when_bundle_generation_changes(monkeypatch):
    created = []
    config = SimpleNamespace(wiki_agent=False)

    def build(bundle, narrator=None):
        builder = SimpleNamespace(bundle=bundle, narrator=narrator)
        created.append(builder)
        return builder

    old = object()
    new = object()
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "WikiBuilder", build)
    monkeypatch.setattr(web_app.app.state, "wiki_builders", {}, raising=False)
    monkeypatch.setattr(web_app.app.state, "narrator", object(), raising=False)

    first = web_app._wiki("repo", old)
    repeated = web_app._wiki("repo", old)
    refreshed = web_app._wiki("repo", new)

    assert repeated is first
    assert refreshed is not first
    assert [builder.bundle for builder in created] == [old, new]
    assert web_app.app.state.wiki_builders["repo"] == ("repo", new, refreshed)


def test_wiki_cache_serializes_concurrent_lazy_construction(tmp_path, monkeypatch):
    import codenib.wiki.agent_wiki as agent_wiki

    first_entered = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    second_entered = threading.Event()
    call_guard = threading.Lock()
    store = object()
    bundle = object()
    call_count = 0
    config = SimpleNamespace(
        data_dir=str(tmp_path),
        wiki_agent=True,
        wiki_generation_model="wiki-model",
        wiki_generation_api_base=None,
        wiki_generation_api_key=None,
    )

    def open_store(_path):
        nonlocal call_count
        with call_guard:
            call_count += 1
            ordinal = call_count
        if ordinal == 1:
            first_entered.set()
            assert release_first.wait(timeout=5)
        else:
            second_entered.set()
        return store

    def open_second():
        second_started.set()
        return web_app._wiki("repo", bundle)

    monkeypatch.setattr(web_app, "_WIKI_BUILD_LOCK", threading.Lock())
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "_wiki_llm", lambda _config: object())
    monkeypatch.setattr(web_app, "SQLiteWikiStore", open_store)
    monkeypatch.setattr(agent_wiki, "AgentWiki", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(web_app.app.state, "wiki_builders", {}, raising=False)
    monkeypatch.setattr(web_app.app.state, "wiki_store", None, raising=False)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_result = executor.submit(web_app._wiki, "repo", bundle)
        try:
            assert first_entered.wait(timeout=5)
            second_result = executor.submit(open_second)
            assert second_started.wait(timeout=5)
            assert not second_entered.wait(timeout=0.2)
        finally:
            release_first.set()
        first = first_result.result(timeout=5)
        second = second_result.result(timeout=5)

    assert call_count == 1
    assert second is first
    assert web_app.app.state.wiki_store is store


def test_generation_cache_drops_helpers_bound_to_retired_bundle():
    old = SimpleNamespace(entry=SimpleNamespace(instance_id="repo"))
    new = SimpleNamespace(entry=SimpleNamespace(instance_id="repo"))
    cache = {
        "repo@old": ("repo", old, object()),
        "other@commit": (
            "other",
            SimpleNamespace(entry=SimpleNamespace(instance_id="other")),
            object(),
        ),
    }

    current = web_app._generation_cached(
        cache,
        "repo@new",
        "repo",
        new,
        object,
    )

    assert cache["repo@new"] == ("repo", new, current)
    assert "repo@old" not in cache
    assert "other@commit" in cache


def test_generation_cache_does_not_read_hostile_bundle_repo_id():
    touched = []

    class HostileId(str):
        def __eq__(self, other):
            touched.append(other)
            return str.__eq__(self, other)

    old = SimpleNamespace(entry=SimpleNamespace(instance_id="repo"))
    new = SimpleNamespace(entry=SimpleNamespace(instance_id=HostileId("repo")))
    cache = {"repo@old": ("repo", old, object())}

    current = web_app._generation_cached(
        cache,
        "repo@new",
        "repo",
        new,
        object,
    )

    assert touched == []
    assert cache == {"repo@new": ("repo", new, current)}


def test_retired_generation_caches_are_pruned_after_removal(monkeypatch):
    removed = SimpleNamespace(entry=SimpleNamespace(instance_id="removed"))
    current = SimpleNamespace(entry=SimpleNamespace(instance_id="current"))
    current_helper = object()
    cache = {
        "removed@commit": ("removed", removed, object()),
        "current@commit": ("current", current, current_helper),
    }
    registry = SimpleNamespace(
        get=lambda repo_id: current if repo_id == "current" else None
    )
    monkeypatch.setattr(web_app.app.state, "edge_labelers", cache, raising=False)
    monkeypatch.setattr(web_app.app.state, "wiki_builders", {}, raising=False)
    monkeypatch.setattr(web_app.app.state, "commit_windows", {}, raising=False)

    web_app._prune_retired_generation_caches(registry)

    assert cache == {"current@commit": ("current", current, current_helper)}


def test_list_repos_keeps_info_and_window_stats_on_one_generation(monkeypatch):
    events = []
    info = SimpleNamespace(
        id="repo",
        base_commit="old",
        capabilities={},
        incremental=None,
    )
    old = SimpleNamespace(
        entry=SimpleNamespace(instance_id="repo", base_commit="old"),
        info=lambda: info,
    )
    new = SimpleNamespace(entry=SimpleNamespace(instance_id="repo", base_commit="new"))

    class Registry:
        @contextmanager
        def pin_all(self):
            events.append("pin-enter")
            try:
                yield (old,)
            finally:
                events.append("pin-exit")

        def get(self, _repo_id):
            return new

        def list_infos(self):
            raise AssertionError("production listing must use the pinned snapshot")

    def window_stats(repo_id, bundle):
        assert repo_id == "repo"
        events.append(f"stats-{bundle.entry.base_commit}")
        return bundle.entry.base_commit

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(
        web_app, "load_config", lambda: SimpleNamespace(edge_labels=False)
    )
    monkeypatch.setattr(web_app, "_window_stats_for_bundle", window_stats)

    observed = asyncio.run(web_app.list_repos())

    assert observed[0].base_commit == "old"
    assert observed[0].incremental == "old"
    assert events == ["pin-enter", "stats-old", "pin-exit"]


def test_repo_cards_are_warm_after_startup_and_follow_wiki_updates(
    monkeypatch, tmp_path
):
    from codenib.compiler.manifest import RepoManifest
    from codenib.web.config import RepoEntry
    from codenib.web.repo_registry import RepoBundle

    reads = []

    class Reader:
        def captured_relative_path(self, path):
            return path if path == "package.json" else None

        def read_prefix(self, path, *, max_bytes):
            reads.append(path)
            return b'{"description": "A library for making HTTP requests."}'

    bundle = RepoBundle(
        RepoEntry(
            instance_id="owner__repo",
            repo="owner/repo",
            base_commit="abc123",
            language="python",
            repo_dir=str(tmp_path),
            manifest_path=str(tmp_path / "manifest.json"),
        ),
        RepoManifest(repo_path=str(tmp_path)),
        source_reader=Reader(),
    )
    # The startup metadata listing prepares the fallback without an LLM or
    # opening the optional Wiki store.
    assert bundle.info().summary == "A library for making HTTP requests."
    assert reads == ["package.json"]
    leads = iter([None, "Client dispatches requests through an HTTP adapter."])

    class Registry:
        @contextmanager
        def pin_all(self):
            yield (bundle,)

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(
        web_app, "load_config", lambda: SimpleNamespace(edge_labels=False)
    )
    monkeypatch.setattr(
        web_app,
        "_wiki",
        lambda *_args: SimpleNamespace(cached_summary=lambda: next(leads)),
    )
    monkeypatch.setattr(web_app, "_window_stats_for_bundle", lambda *_args: None)
    first = asyncio.run(web_app.list_repos())
    second = asyncio.run(web_app.list_repos())
    assert first[0].summary == "A library for making HTTP requests."
    assert second[0].summary == "Client dispatches requests through an HTTP adapter."
    assert reads == ["package.json"]


def test_chat_fails_closed_without_authenticated_source_reader(monkeypatch):
    class Runner:
        def run(self, _query, *, chat_history):
            assert chat_history == []
            return object()

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir="/served/checkout"),
        runner=Runner(),
        ensure_runtime=lambda: None,
        source_reader=None,
    )
    monkeypatch.setattr(
        web_app,
        "_registry",
        lambda: SimpleNamespace(get=lambda _repo_id: bundle),
    )
    monkeypatch.setattr(
        web_app,
        "agent_result_to_response",
        lambda *_args, **_kwargs: pytest.fail(
            "missing reader must not hydrate citations"
        ),
    )

    with pytest.raises(web_app.HTTPException) as error:
        asyncio.run(
            web_app.chat(
                ChatRequest(
                    repo_id="repo",
                    messages=[{"role": "user", "content": "Where is runtime?"}],
                )
            )
        )

    assert error.value.status_code == 503


def test_wiki_generation_runs_off_event_loop(monkeypatch):
    calls = []

    class Builder:
        def page_tree(self):
            return [{"id": "overview"}]

        def page(self, page_id):
            return {"id": page_id}

        def page_citations(self, _page_id):
            return []

    async def fake_to_thread(func, *args, **kwargs):
        if func is web_app._capture_thread_outcome:
            observed = args[0]
            observed_args = args[1]
        else:
            observed = func
            observed_args = args
        calls.append((observed.__name__, observed_args))
        return func(*args, **kwargs)

    builder = Builder()

    def code_graph():
        return None

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="org/repo"),
        code_graph=code_graph,
        graph_unavailable_note=lambda: "graph unavailable",
    )

    def build_wiki(_repo_id, _bundle=None):
        return builder

    monkeypatch.setattr(web_app, "_wiki", build_wiki)
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(web_app.asyncio, "to_thread", fake_to_thread)

    tree = asyncio.run(web_app.wiki_tree("repo"))
    page = asyncio.run(web_app.wiki_page("repo", "overview"))
    graph = asyncio.run(web_app.wiki_page_graph("repo", "overview"))

    assert tree == {"repo": "org/repo", "pages": [{"id": "overview"}]}
    assert page == {
        "id": "overview",
        "media_slots": [],
        "story": {
            "version": 1,
            "origin": "derived",
            "beats": [],
            "evidence_budget": {
                "available_source_evidence": 0,
                "allocated_source_evidence": 0,
                "allocated_relations": 0,
                "beat_coverage": 0.0,
                "max_beat_reuse": 0.0,
                "unallocated_source_evidence": [],
                "sections": [],
            },
        },
        "generation": {
            "mode": "offline",
            "model": None,
            "repaired": False,
        },
        "grounding": {
            "valid": True,
            "citation_coverage": 1.0,
            "cited_evidence": 0,
            "evidence_count": 0,
            "relation_count": 0,
        },
        "visual_quality": {
            "valid": True,
            "required": True,
            "publication_ready": False,
            "errors": ["Overview has no materialized repository-owned or typed visual"],
            "typed_slots": 0,
            "valid_typed_slots": 0,
            "materialized_typed_slots": 0,
            "visible_assets": 0,
            "repository_assets": 0,
            "grounded_visuals": 0,
            "adapters": [],
            "contracts": [],
        },
    }
    assert graph == {
        "available": False,
        "nodes": [],
        "edges": [],
        "mermaid": "",
        "note": "graph unavailable",
    }
    assert calls == [
        ("build_wiki", ("repo", bundle)),
        ("page_tree", ()),
        ("build_wiki", ("repo", bundle)),
        ("page", ("overview",)),
        ("build_wiki", ("repo", bundle)),
        ("page_citations", ("overview",)),
        ("code_graph", ()),
    ]


def test_cached_wiki_tree_does_not_generate_a_missing_outline(monkeypatch):
    calls = []

    class Builder:
        def cached_page_tree(self):
            calls.append("cached_page_tree")
            return None

        def page_tree(self):
            raise AssertionError("cached-only Wiki lookup must not generate")

    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(entry=SimpleNamespace(repo="org/repo")),
    )

    tree = asyncio.run(web_app.wiki_tree("repo", cached_only=True))

    assert tree == {"repo": "org/repo", "pages": []}
    assert calls == ["cached_page_tree"]


def test_a_cached_only_tree_lists_documents_without_placing_them(monkeypatch):
    doc = SimpleNamespace(to_json=lambda: {"id": "doc--readme", "title": "README"})
    monkeypatch.setattr(
        web_app,
        "_wiki",
        lambda _repo_id, _bundle=None: SimpleNamespace(cached_page_tree=lambda: None),
    )
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(entry=SimpleNamespace(repo="org/repo")),
    )
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: True)
    monkeypatch.setattr(web_app, "_doc_list", lambda _repo_id, _bundle: [doc])

    def never(*_args):
        raise AssertionError("placing documents is not something to wait for")

    monkeypatch.setattr(web_app, "_doc_placement", never)

    tree = asyncio.run(web_app.wiki_tree("repo", cached_only=True))

    assert tree["docs"] == [{"id": "doc--readme", "title": "README"}]
    assert "coverage" not in tree


def test_wiki_page_drops_interaction_rows_the_flow_already_draws(monkeypatch):
    markdown = (
        "## Flow\n\n```mermaid\nflowchart LR\n"
        '  n0["a()"]\n  n1["b()"]\n  n0 -->|calls| n1\n```\n\n'
        "## Detail\n\nText.\n\n**Interactions**\n"
        "- `a()` → `b()`: calls [R1](#evidence-R1)\n"
    )

    class Builder:
        def page(self, page_id):
            return {"id": page_id, "markdown": markdown}

    async def fake_to_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(entry=SimpleNamespace(repo="org/repo")),
    )
    monkeypatch.setattr(web_app.asyncio, "to_thread", fake_to_thread)

    page = asyncio.run(web_app.wiki_page("repo", "detail"))

    assert "**Interactions**" not in page["markdown"]
    assert "  n0 -->|calls| n1" in page["markdown"]


def test_wiki_page_materializes_local_svg_media(tmp_path, monkeypatch):
    class Builder:
        def page(self, page_id):
            return {
                "id": page_id,
                "title": "Overview",
                "markdown": "# Overview",
                "citations": [{"file": "src/runtime.py"}],
                "diagram": "",
                "media_slots": [
                    {
                        "id": "overview-structure-diagram",
                        "kind": "diagram",
                        "placement": "section",
                        "title": "Overview concept illustration",
                        "purpose": "Show the source-grounded flow.",
                        "source_citations": ["src/runtime.py"],
                        "prompt": "Draw the runtime.",
                        "render_contract": {
                            "schema_version": 1,
                            "adapter": "architecture",
                            "provenance": "deterministic-index",
                            "evidence": ["src/runtime.py"],
                            "data": {
                                "nodes": [
                                    {
                                        "id": "api",
                                        "label": "Runtime API",
                                        "evidence": ["src/runtime.py"],
                                    },
                                    {
                                        "id": "worker",
                                        "label": "Worker",
                                        "evidence": ["src/runtime.py"],
                                    },
                                ],
                                "edges": [
                                    {
                                        "source": "api",
                                        "target": "worker",
                                        "evidence": [],
                                    }
                                ],
                            },
                        },
                        "human_prior": {"editable": True, "notes": []},
                    }
                ],
            }

    config = SimpleNamespace(
        data_dir=str(tmp_path),
        wiki_media_generation_enabled=True,
        wiki_media_model="local/svg",
        wiki_media_api_base=None,
        wiki_media_api_key=None,
        wiki_media_options={},
    )
    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(entry=SimpleNamespace(repo="org/repo")),
    )

    page = asyncio.run(web_app.wiki_page("demo", "overview"))

    asset = page["media_slots"][0]["asset"]
    assert asset["uri"].endswith(
        "/api/repos/demo/wiki-media/overview/overview-structure-diagram.svg"
    ) or asset["uri"].endswith(
        "api/repos/demo/wiki-media/overview/overview-structure-diagram.svg"
    )
    assert asset["metadata"]["evidence_pack_sha256"]
    asset_response = asyncio.run(
        web_app.wiki_media_asset(
            "demo",
            "overview",
            "overview-structure-diagram.svg",
        )
    )
    assert asset_response.body.startswith(b"<svg")
    assert b"Runtime API" in asset_response.body
    assert asset_response.media_type == "image/svg+xml"
    assert asset_response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in asset_response.headers["content-security-policy"]
    assert page["visual_quality"]["valid"] is True
    assert page["visual_quality"]["materialized_typed_slots"] == 1


def test_wiki_overview_serves_only_its_selected_repository_visual(
    tmp_path, monkeypatch
):
    image = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (1200).to_bytes(4, "big")
        + (700).to_bytes(4, "big")
        + b"overview"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "architecture.png").write_bytes(image)
    (tmp_path / "docs" / "unselected.png").write_bytes(image)
    (tmp_path / "README.md").write_text(
        "![Runtime architecture](docs/architecture.png)\n",
        encoding="utf-8",
    )

    class Builder:
        def page(self, page_id):
            return {
                "id": page_id,
                "title": "Overview",
                "markdown": "# Overview\n\nA source-linked introduction.",
                "citations": [],
                "diagram": "",
                "media_slots": [],
            }

    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            repo="owner/demo",
            repo_dir=str(tmp_path),
        )
    )
    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_materialize_wiki_media",
        lambda _repo_id, _page_id, page, _bundle=None: page,
    )

    page = asyncio.run(web_app.wiki_page("demo", "overview"))

    lead = page["media_slots"][0]
    assert lead["placement"] == "lead"
    assert lead["asset"]["provider"] == "repository"
    assert lead["asset"]["uri"].endswith("/wiki-source-assets/docs/architecture.png")

    response = asyncio.run(
        web_app.wiki_repository_visual_asset(
            "demo",
            "docs/architecture.png",
        )
    )
    assert response.body == image
    assert response.media_type == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"

    with pytest.raises(web_app.HTTPException) as unselected:
        asyncio.run(
            web_app.wiki_repository_visual_asset(
                "demo",
                "docs/unselected.png",
            )
        )
    assert unselected.value.status_code == 404


def test_wiki_page_materializes_gemini_media_through_runtime(tmp_path, monkeypatch):
    requests = []
    jpeg = b"\xff\xd8\xfftest-image"

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def read(self, size=-1):
            payload = json.dumps(
                {
                    "status": "completed",
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "image",
                                    "mime_type": "image/jpeg",
                                    "data": base64.b64encode(jpeg).decode("ascii"),
                                }
                            ],
                        }
                    ],
                }
            ).encode("utf-8")
            return payload if size < 0 else payload[:size]

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response()

    class Builder:
        def page(self, page_id):
            return {
                "id": page_id,
                "title": "Overview",
                "markdown": "# Overview",
                "citations": [],
                "diagram": "",
                "media_slots": [
                    {
                        "id": "overview-architecture",
                        "kind": "diagram",
                        "title": "Overview architecture",
                        "purpose": "Explain the source-grounded request path.",
                        "source_citations": ["codenib/web/app.py"],
                        "prompt": "Draw the Wiki runtime architecture.",
                    }
                ],
            }

    config = SimpleNamespace(
        data_dir=str(tmp_path),
        wiki_media_generation_enabled=True,
        wiki_media_model="gemini-3.1-flash-image",
        wiki_media_api_base=None,
        wiki_media_api_key="secret",
        wiki_media_options={"provider": "gemini"},
    )
    monkeypatch.setattr(media_generation.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(
            entry=SimpleNamespace(repo="org/repo"), source_reader=None
        ),
    )

    page = asyncio.run(web_app.wiki_page("demo", "overview"))

    asset = page["media_slots"][0]["asset"]
    assert asset["provider"] == "google-gemini"
    assert asset["uri"].endswith(
        "/api/repos/demo/wiki-media/overview/overview-architecture.jpg"
    ) or asset["uri"].endswith(
        "api/repos/demo/wiki-media/overview/overview-architecture.jpg"
    )
    request, timeout = requests[0]
    body = json.loads(request.data.decode("utf-8"))
    assert body["store"] is False
    assert "codenib/web/app.py" in body["input"][0]["text"]
    assert timeout == 120.0

    asset_response = asyncio.run(
        web_app.wiki_media_asset("demo", "overview", "overview-architecture.jpg")
    )
    assert asset_response.body == jpeg
    assert asset_response.media_type == "image/jpeg"
    assert asset_response.headers["x-content-type-options"] == "nosniff"


def test_wiki_media_materialization_builds_page_evidence(tmp_path, monkeypatch):
    captured = {}

    class SourceReader:
        def captured_relative_path(self, path):
            return path if path == "src/runtime.py" else None

        def read_line_range(self, relative, *, start_line, end_line, max_bytes):
            captured["source_read"] = (
                relative,
                start_line,
                end_line,
                max_bytes,
            )
            return b"def run(): return 'grounded'\n"

    class Generator:
        def generate(self, slot, **_kwargs):
            captured["generation_slot"] = slot
            return {"slot_id": slot["id"], "provider": "capture"}

    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app, "image_generator_from_config", lambda _config: Generator()
    )
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(source_reader=SourceReader()),
    )
    page = {
        "id": "overview",
        "title": "Overview",
        "markdown": "# Overview\n\nRuntime flow.",
        "citations": [
            {
                "file": "src/runtime.py",
                "start_line": 7,
                "end_line": 9,
                "node_name": "run",
                "content": None,
            }
        ],
        "evidence": {
            "relations": [{"source": "run", "target": "render", "relation": "calls"}]
        },
        "media_slots": [
            {
                "id": "overview-image",
                "kind": "image",
                "prompt": "Draw the runtime.",
                "source_citations": ["src/runtime.py"],
            }
        ],
    }

    materialized = web_app._materialize_wiki_media("demo", "overview", page)

    evidence_pack = captured["generation_slot"]["evidence_pack"]
    assert evidence_pack["page"]["summary"] == "Runtime flow."
    assert evidence_pack["sources"] == [
        {
            "file": "src/runtime.py",
            "symbol": "run",
            "start_line": 7,
            "end_line": 9,
            "snippet": "def run(): return 'grounded'",
        }
    ]
    assert evidence_pack["relations"] == [
        {"source": "run", "target": "render", "relation": "calls"}
    ]
    assert captured["source_read"][:3] == ("src/runtime.py", 7, 9)
    assert "evidence_pack" not in materialized["media_slots"][0]


def test_wiki_page_can_skip_media_materialization_for_preload(monkeypatch):
    slot = {
        "id": "overview-concept-illustration",
        "kind": "image",
        "prompt": "Draw the runtime.",
        "evidence_pack": {"snippet": "server-only preload evidence"},
    }

    class Builder:
        def page(self, page_id):
            return {
                "id": page_id,
                "title": "Overview",
                "markdown": "# Overview",
                "citations": [],
                "diagram": "",
                "media_slots": [slot],
            }

    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(
        web_app,
        "_bundle",
        lambda _repo_id: SimpleNamespace(entry=SimpleNamespace(repo="org/repo")),
    )
    monkeypatch.setattr(
        web_app,
        "_materialize_wiki_media",
        lambda *_args: pytest.fail("read-only preload must not generate media"),
    )

    page = asyncio.run(web_app.wiki_page("demo", "overview", materialize_media=False))

    assert page["media_slots"] == [
        {
            "id": "overview-concept-illustration",
            "kind": "image",
            "prompt": "Draw the runtime.",
        }
    ]
    assert "asset" not in page["media_slots"][0]
    assert "server-only preload evidence" not in str(page)
    assert slot["evidence_pack"]["snippet"] == "server-only preload evidence"


def test_wiki_media_storage_keys_cannot_traverse_data_root(tmp_path):
    config = SimpleNamespace(data_dir=str(tmp_path))
    root = tmp_path / "wiki_media"

    target = web_app._wiki_media_dir(config, "..", "../secret")

    assert target.is_relative_to(root)
    assert target != root
    assert ".." not in target.parts

    with pytest.raises(web_app.HTTPException):
        web_app._safe_media_filename("asset\x00.svg")


def test_wiki_media_asset_rejects_links_and_oversized_files(tmp_path, monkeypatch):
    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: object())
    media_dir = web_app._wiki_media_dir(config, "demo", "overview")
    media_dir.mkdir(parents=True)
    secret = tmp_path / "secret.svg"
    secret.write_text("<svg>secret</svg>", encoding="utf-8")
    linked = media_dir / "linked.svg"
    try:
        linked.symlink_to(secret)
    except (NotImplementedError, OSError):
        pytest.skip("symbolic links are unavailable")

    with pytest.raises(web_app.HTTPException) as linked_error:
        asyncio.run(web_app.wiki_media_asset("demo", "overview", "linked.svg"))
    assert linked_error.value.status_code == 404

    monkeypatch.setattr(media_generation, "_MAX_IMAGE_BYTES", 4)
    (media_dir / "large.png").write_bytes(b"12345")
    with pytest.raises(web_app.HTTPException) as large_error:
        asyncio.run(web_app.wiki_media_asset("demo", "overview", "large.png"))
    assert large_error.value.status_code == 404


def test_wiki_media_materialization_does_not_swallow_memory_error(
    tmp_path, monkeypatch
):
    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app, "image_generator_from_config", lambda _config: object()
    )
    monkeypatch.setattr(
        web_app, "_bundle", lambda _repo_id: SimpleNamespace(source_reader=None)
    )

    def fail_materialization(*_args, **_kwargs):
        raise MemoryError("out of memory")

    monkeypatch.setattr(web_app, "materialize_media_slots", fail_materialization)

    with pytest.raises(MemoryError, match="out of memory"):
        web_app._materialize_wiki_media(
            "demo", "overview", {"media_slots": [{"id": "asset"}]}
        )


def test_wiki_media_redacts_evidence_when_generation_is_disabled(tmp_path, monkeypatch):
    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "image_generator_from_config", lambda _config: None)
    page = {
        "media_slots": [
            {"id": "asset", "evidence_pack": {"snippet": "server-only secret"}}
        ]
    }

    public_page = web_app._materialize_wiki_media("demo", "overview", page)

    assert "evidence_pack" not in public_page["media_slots"][0]
    assert page["media_slots"][0]["evidence_pack"]["snippet"] == "server-only secret"


def test_wiki_media_redacts_evidence_after_generation_failure(tmp_path, monkeypatch):
    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app, "image_generator_from_config", lambda _config: object()
    )
    monkeypatch.setattr(
        web_app, "_bundle", lambda _repo_id: SimpleNamespace(source_reader=None)
    )
    monkeypatch.setattr(
        web_app,
        "materialize_media_slots",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("failed")),
    )
    page = {
        "media_slots": [
            {"id": "asset", "evidence_pack": {"snippet": "server-only secret"}}
        ]
    }

    public_page = web_app._materialize_wiki_media("demo", "overview", page)

    assert "evidence_pack" not in public_page["media_slots"][0]
    assert "server-only secret" not in str(public_page)


def _media_memo_setup(tmp_path, monkeypatch):
    """Count real materializations behind a page memo with app.state caches."""

    calls = []
    config = SimpleNamespace(data_dir=str(tmp_path))
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(
        web_app, "image_generator_from_config", lambda _config: object()
    )
    monkeypatch.setattr(web_app.app.state, "wiki_media_pages", {}, raising=False)

    def materialize(page, **kwargs):
        calls.append(kwargs)
        slots = [
            {**slot, "asset": {"uri": f"asset-{len(calls)}.svg"}}
            for slot in page["media_slots"]
        ]
        return {**page, "media_slots": slots}

    monkeypatch.setattr(web_app, "materialize_media_slots", materialize)
    return calls


def _media_page(text="Runtime flow."):
    return {
        "id": "overview",
        "markdown": text,
        "media_slots": [{"id": "overview-image", "kind": "image"}],
    }


def test_wiki_media_is_materialized_once_per_generation(tmp_path, monkeypatch):
    calls = _media_memo_setup(tmp_path, monkeypatch)

    class Reader:
        def read_session(self):
            raise AssertionError("materialize_media_slots opens the session")

    bundle = SimpleNamespace(source_reader=Reader())

    first = web_app._materialize_wiki_media("demo", "overview", _media_page(), bundle)
    first["media_slots"][0]["asset"]["uri"] = "changed by a caller"
    again = web_app._materialize_wiki_media("demo", "overview", _media_page(), bundle)

    assert len(calls) == 1
    # The evidence reads share the source reader's session.
    assert calls[0]["evidence_session"] == bundle.source_reader.read_session
    assert again["media_slots"][0]["asset"]["uri"] == "asset-1.svg"

    # New page text or a new bundle generation materializes again.
    edited = web_app._materialize_wiki_media(
        "demo", "overview", _media_page("Edited flow."), bundle
    )
    assert edited["media_slots"][0]["asset"]["uri"] == "asset-2.svg"
    newer = SimpleNamespace(source_reader=None)
    rebuilt = web_app._materialize_wiki_media(
        "demo", "overview", _media_page("Edited flow."), newer
    )
    assert rebuilt["media_slots"][0]["asset"]["uri"] == "asset-3.svg"
    assert calls[2]["evidence_session"] is None
    assert len(web_app.app.state.wiki_media_pages) == 1


def test_wiki_media_failure_is_not_kept(tmp_path, monkeypatch):
    calls = _media_memo_setup(tmp_path, monkeypatch)
    materialize = web_app.materialize_media_slots
    failures = [ValueError("generator unavailable")]

    def flaky(page, **kwargs):
        if failures:
            raise failures.pop()
        return materialize(page, **kwargs)

    monkeypatch.setattr(web_app, "materialize_media_slots", flaky)
    bundle = SimpleNamespace(source_reader=None)

    failed = web_app._materialize_wiki_media("demo", "overview", _media_page(), bundle)
    retried = web_app._materialize_wiki_media("demo", "overview", _media_page(), bundle)

    assert "asset" not in failed["media_slots"][0]
    assert retried["media_slots"][0]["asset"]["uri"] == "asset-1.svg"
    assert len(calls) == 1


def test_wiki_media_cold_views_materialize_once(tmp_path, monkeypatch):
    calls = _media_memo_setup(tmp_path, monkeypatch)
    materialize = web_app.materialize_media_slots
    entered = threading.Event()
    release = threading.Event()

    def slow(page, **kwargs):
        entered.set()
        assert release.wait(5)
        return materialize(page, **kwargs)

    monkeypatch.setattr(web_app, "materialize_media_slots", slow)
    bundle = SimpleNamespace(source_reader=None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        views = [
            pool.submit(
                web_app._materialize_wiki_media,
                "demo",
                "overview",
                _media_page(),
                bundle,
            )
            for _ in range(4)
        ]
        assert entered.wait(5)
        release.set()
        pages = [view.result(timeout=5) for view in views]

    assert len(calls) == 1
    assert {page["media_slots"][0]["asset"]["uri"] for page in pages} == {"asset-1.svg"}


def test_overview_visual_is_found_once_per_generation(tmp_path, monkeypatch):
    found = []
    sessions = []

    class Reader:
        def read_session(self):
            sessions.append("open")
            return contextmanager(lambda: (yield self))()

    def discover(repo_dir, *, repository, source_reader):
        found.append((repo_dir, repository, source_reader))
        assert sessions, "discovery must read inside one source session"
        return SimpleNamespace(path="docs/map.png", payload=b"x" * size[0])

    size = [16]
    monkeypatch.setattr(web_app, "discover_overview_visual", discover)
    monkeypatch.setattr(web_app.app.state, "overview_visuals", {}, raising=False)
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="owner/demo", repo_dir=str(tmp_path)),
        source_reader=Reader(),
    )

    first = web_app._overview_visual("demo", bundle)
    again = web_app._overview_visual("demo", bundle)

    assert again is first
    assert len(found) == 1 and len(sessions) == 1
    assert found[0] == (str(tmp_path), "owner/demo", bundle.source_reader)

    # A large image is read again each time rather than held in memory.
    size[0] = web_app._MAX_CACHED_VISUAL_BYTES + 1
    newer = SimpleNamespace(entry=bundle.entry, source_reader=Reader())
    web_app._overview_visual("demo", newer)
    web_app._overview_visual("demo", newer)
    assert len(found) == 3


def test_wiki_page_graph_reports_why_the_graph_is_unavailable(monkeypatch):
    class Builder:
        def page_citations(self, page_id):
            return []

        def page(self, page_id):
            raise AssertionError("page graph must not generate prose")

    bundle = SimpleNamespace(
        code_graph=lambda: None,
        graph_unavailable_note=lambda: (
            "Dependency graph uses schema 4, but this server requires schema 5."
        ),
    )
    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)

    result = asyncio.run(web_app.wiki_page_graph("repo", "overview"))

    assert result == {
        "available": False,
        "nodes": [],
        "edges": [],
        "mermaid": "",
        "note": "Dependency graph uses schema 4, but this server requires schema 5.",
    }


def test_template_wiki_disables_narrator(tmp_path):
    config = SimpleNamespace(
        data_dir=str(tmp_path),
        wiki_generation_model="gpt-4o",
        wiki_agent=False,
    )

    narrator = web_app._wiki_narrator(config)

    assert narrator.enabled is False
    assert narrator.cache_dir is None


def test_wiki_llm_receives_provider_configuration(monkeypatch):
    captured = {}

    def fake_chat(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(
        "codenib.llm.litellm_chat.LiteLLMChat",
        fake_chat,
    )
    config = SimpleNamespace(
        wiki_generation_model="openai/local-model",
        wiki_generation_api_base="http://localhost:4000/v1",
        wiki_generation_api_key="secret",
        wiki_generation_options={
            "api_version": "2025-01-01",
            "extra_body": {"reasoning": {"enabled": False}},
        },
    )

    web_app._wiki_llm(config, max_tokens=123)

    assert captured == {
        "model": "openai/local-model",
        "temperature": 0.2,
        "max_tokens": 123,
        "api_base": "http://localhost:4000/v1",
        "api_key": "secret",
        "extra_kwargs": {
            "api_version": "2025-01-01",
            "extra_body": {"reasoning": {"enabled": False}},
        },
    }


def test_agent_wiki_receives_the_shared_wiki_store(tmp_path, monkeypatch):
    import codenib.wiki.agent_wiki as agent_wiki

    store = object()
    bundle = object()
    captured = {}
    config = SimpleNamespace(
        data_dir=str(tmp_path),
        wiki_agent=True,
        wiki_generation_model="wiki-model",
        wiki_generation_api_base=None,
        wiki_generation_api_key=None,
    )

    def build(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(web_app, "_wiki_llm", lambda _config: "llm")
    monkeypatch.setattr(agent_wiki, "AgentWiki", build)
    monkeypatch.setattr(web_app.app.state, "wiki_builders", {}, raising=False)
    monkeypatch.setattr(web_app.app.state, "wiki_store", store, raising=False)

    created = web_app._wiki("repo")

    assert web_app.app.state.wiki_builders["repo"] == ("repo", bundle, created)
    assert captured["args"] == (bundle, "wiki-model")
    assert captured["kwargs"]["store"] is store
    assert "cache_dir" not in captured["kwargs"]
    assert captured["kwargs"]["llm"] == "llm"


def test_unavailable_codemap_returns_repository_setup_report(monkeypatch):
    class Window:
        available = False

    class Setup:
        def to_dict(self):
            return {
                "ready": False,
                "languages": [
                    {
                        "language": "python",
                        "backend": "scip",
                        "missing": ["scip-python"],
                    }
                ],
            }

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="abc123"),
        code_graph=lambda: None,
        graph_unavailable_note=lambda: "Dependency graph is not built.",
        graph_setup=lambda: Setup(),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )

    result = asyncio.run(web_app.codemap("repo"))

    assert result["available"] is False
    assert result["setup"]["languages"][0]["missing"] == ["scip-python"]


def test_unavailable_modulemap_returns_repository_setup_report(monkeypatch):
    class Window:
        available = False

    class Setup:
        def to_dict(self):
            return {"ready": False, "languages": []}

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="abc123"),
        code_graph=lambda: None,
        graph_unavailable_note=lambda: "Dependency graph is not built.",
        graph_setup=lambda: Setup(),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )

    result = asyncio.run(web_app.modulemap("repo"))

    assert result["available"] is False
    assert result["setup"] == {"ready": False, "languages": []}
    assert result["nodes"] == []
    assert result["granularity"] == "file"


def test_modulemap_endpoint_projects_the_graph_and_stamps_the_commit(monkeypatch):
    from codenib.graph.code_graph import CodeGraph

    class Window:
        available = False

    graph = CodeGraph()
    for name, file in (
        ("src/a.py:alpha()", "src/a.py"),
        ("src/b.py:beta()", "src/b.py"),
    ):
        graph._add_vertex(
            name,
            {
                "type": "function",
                "file": file,
                "start_line": 0,
                "end_line": 2,
                "unified_name": name,
            },
        )
    graph._add_edge(
        "src/a.py:alpha()",
        "src/b.py:beta()",
        "reference",
        anchor_file="src/a.py",
        anchor_line=1,
    )

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="abc123", repo_dir=None),
        code_graph=lambda: graph,
        graph_unavailable_note=lambda: "",
        graph_setup=lambda: None,
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )

    result = asyncio.run(web_app.modulemap("repo", granularity="file"))

    assert result["available"] is True
    assert result["commit"] == "abc123"
    assert {node["path"] for node in result["nodes"]} == {"src/a.py", "src/b.py"}
    assert len(result["edges"]) == 1


def test_commit_window_maps_use_only_selected_snapshot_metadata(monkeypatch):
    import codenib.web.codemap as codemap_builder
    import codenib.web.modulemap as modulemap_builder

    selected = "abcdef1234567890"
    graph = object()
    captured = {}

    class Window:
        available = True

        def resolve(self, commit):
            assert commit == selected
            return {"sha": selected}

        def graph_for(self, commit):
            assert commit == selected
            return graph

    def no_current_hierarchy():
        raise AssertionError("historical graph must not use the current hierarchy")

    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            base_commit="1111111111111111", repo_dir="/tmp/repository"
        ),
        manifest=SimpleNamespace(
            source_selection=RepositorySourceSelection(("private",))
        ),
        code_graph=lambda: None,
        hierarchical_graph=no_current_hierarchy,
        source_reader=object(),
    )

    def fake_codemap(*args, **kwargs):
        captured["codemap"] = (args, kwargs)
        return {"available": True, "nodes": [], "edges": []}

    def fake_modulemap(*args, **kwargs):
        captured["modulemap"] = (args, kwargs)
        return {
            "available": True,
            "granularity": "file",
            "nodes": [],
            "edges": [],
        }

    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )
    monkeypatch.setattr(codemap_builder, "build_codemap", fake_codemap)
    monkeypatch.setattr(modulemap_builder, "build_modulemap", fake_modulemap)

    codemap_result = asyncio.run(web_app.codemap("repo", commit=selected))
    modulemap_result = asyncio.run(web_app.modulemap("repo", commit=selected))

    assert codemap_result["commit"] == selected
    assert modulemap_result["commit"] == selected
    assert captured["codemap"][1]["repo_commit"] == selected
    assert captured["codemap"][1]["hierarchy_graph"] is None
    assert captured["codemap"][1]["source_reader"] is None
    assert captured["codemap"][1]["source_selection"] == RepositorySourceSelection(
        ("private",)
    )
    assert captured["modulemap"][1]["repo_commit"] == selected
    assert captured["modulemap"][1]["source_reader"] is None
    assert captured["modulemap"][1]["source_selection"] == (
        RepositorySourceSelection(("private",))
    )


def test_current_codemap_uses_the_authenticated_source_reader(monkeypatch):
    import codenib.web.codemap as codemap_builder

    graph = object()
    reader = object()
    captured = {}

    class Window:
        available = False

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="abc123", repo_dir="/tmp/repository"),
        source_reader=reader,
        code_graph=lambda: graph,
        hierarchical_graph=lambda: None,
    )

    def fake_codemap(*args, **kwargs):
        captured.update(kwargs)
        return {"available": True, "nodes": [], "edges": []}

    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )
    monkeypatch.setattr(codemap_builder, "build_codemap", fake_codemap)

    result = asyncio.run(web_app.codemap("repo"))

    assert result["commit"] == "abc123"
    assert captured["source_reader"] is reader
    assert captured["repo_commit"] is None


def test_source_endpoint_reads_the_requested_window_commit(monkeypatch):
    selected = "abcdef1234567890"
    calls = []

    class Window:
        available = True

        def resolve(self, commit):
            return {"sha": selected} if commit == selected else None

        def source_for(self, commit, file, start, end):
            calls.append((commit, file, start, end))
            return {
                "file": file,
                "start_line": start,
                "end_line": end,
                "content": "historical\n",
            }

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="1" * 40),
        manifest=SimpleNamespace(
            source_selection=RepositorySourceSelection(("private",))
        ),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )
    monkeypatch.setattr(
        web_app,
        "_wiki",
        lambda _repo_id: (_ for _ in ()).throw(
            AssertionError("historical source must not read the checkout")
        ),
    )

    result = asyncio.run(
        web_app.source("repo", "src/runtime.py", 4, 8, commit=selected)
    )

    assert result["content"] == "historical\n"
    assert calls == [(selected, "src/runtime.py", 4, 8)]


def test_source_endpoint_rejects_excluded_historical_source(monkeypatch):
    selected = "abcdef1234567890"

    class Window:
        available = True

        def resolve(self, commit):
            return {"sha": selected} if commit == selected else None

        def source_for(self, *_args):
            raise AssertionError("excluded historical source must not reach Git")

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="1" * 40),
        manifest=SimpleNamespace(
            source_selection=RepositorySourceSelection(("private",))
        ),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )

    with pytest.raises(web_app.HTTPException) as error:
        asyncio.run(
            web_app.source(
                "repo",
                "private/secret.py",
                commit=selected,
            )
        )

    assert error.value.status_code == 404


def test_edge_label_uses_the_graph_payload_commit(monkeypatch):
    from codenib.web.schemas import EdgeEndpoint, EdgeLabelRequest

    selected = "abcdef1234567890"
    calls = []

    class Labeler:
        def label(self, *args):
            return "calls", False

    def labeler(repo_id, commit, _bundle=None):
        calls.append((repo_id, commit))
        return Labeler()

    monkeypatch.setattr(
        web_app, "load_config", lambda: SimpleNamespace(edge_labels=True)
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: object())
    monkeypatch.setattr(web_app, "_edge_labeler", labeler)

    request = EdgeLabelRequest(
        source=EdgeEndpoint(file="src/a.py", line=1),
        target=EdgeEndpoint(file="src/b.py", line=2),
        commit=selected,
    )
    result = asyncio.run(web_app.edge_label("repo", request))

    assert result.label == "calls"
    assert calls == [("repo", selected)]


def test_historical_edge_labeler_gates_source_with_manifest_selection(monkeypatch):
    import codenib.web.edge_label as edge_label_module

    selected = "abcdef1234567890"
    source_calls = []
    captured = {}

    class Window:
        available = True

        def resolve(self, commit):
            return {"sha": selected} if commit == selected else None

        def source_for(self, commit, file, start, end):
            source_calls.append((commit, file, start, end))
            return {"file": file, "content": "historical\n"}

    class Labeler:
        def __init__(self, *, source_fn, **_kwargs):
            captured["source_fn"] = source_fn

    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            base_commit="1" * 40,
            instance_id="owner__repo-1",
        ),
        manifest=SimpleNamespace(
            source_selection=RepositorySourceSelection(("private",))
        ),
    )
    config = SimpleNamespace(
        data_dir="/tmp/data",
        edge_label_model=None,
        wiki_generation_model="fake-model",
        wiki_generation_api_base=None,
        wiki_generation_api_key=None,
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )
    monkeypatch.setattr(web_app, "load_config", lambda: config)
    monkeypatch.setattr(web_app, "_wiki_llm", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(edge_label_module, "EdgeLabeler", Labeler)
    monkeypatch.setattr(web_app.app.state, "edge_labelers", {}, raising=False)

    web_app._edge_labeler("repo", selected)
    source_fn = captured["source_fn"]

    assert source_fn("private/secret.py", 1, 2) is None
    assert source_calls == []
    assert source_fn("src/runtime.py", 3, 4)["content"] == "historical\n"
    assert source_calls == [(selected, "src/runtime.py", 3, 4)]


def test_source_endpoint_reads_the_live_checkout_without_building_the_wiki(
    tmp_path, monkeypatch
):
    source = tmp_path / "runtime.py"
    source.write_text("first\nsecond\nthird\n")

    class Window:
        available = False

    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="1" * 40, repo_dir=str(tmp_path))
    )
    binding = capture_repository_source(tmp_path)
    bundle.source_reader = binding.borrow_reader()
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(
        web_app,
        "_commit_window",
        lambda _repo_id, _bundle=None: Window(),
    )
    monkeypatch.setattr(
        web_app,
        "_wiki",
        lambda _repo_id: (_ for _ in ()).throw(
            AssertionError("source serving must not initialize wiki generation")
        ),
    )

    try:
        result = asyncio.run(web_app.source("repo", "runtime.py", 2, 3))
    finally:
        binding.close()

    assert result == {
        "file": "runtime.py",
        "start_line": 2,
        "end_line": 3,
        "content": "second\nthird\n",
    }


def test_source_endpoint_returns_404_for_excluded_current_source(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "runtime.py").write_text("visible\n")
    (tmp_path / "excluded").mkdir()
    (tmp_path / "excluded" / "secret.py").write_text("secret\n")
    binding = capture_repository_source(
        tmp_path,
        selection=RepositorySourceSelection(("excluded",)),
    )
    bundle = SimpleNamespace(
        entry=SimpleNamespace(base_commit="1" * 40, repo_dir=str(tmp_path)),
        source_reader=binding.borrow_reader(),
    )
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)

    try:
        with pytest.raises(web_app.HTTPException) as error:
            asyncio.run(web_app.source("repo", "excluded/secret.py"))
    finally:
        binding.close()

    assert error.value.status_code == 404


def test_wiki_page_boundary_reports_missing_graph(monkeypatch):
    class Builder:
        def page_citations(self, page_id):
            return [] if page_id == "known" else None

    async def fake_to_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="org/repo", repo_dir="/tmp/repo"),
        code_graph=lambda: None,
        graph_unavailable_note=lambda: "graph not indexed",
    )
    monkeypatch.setattr(web_app, "_wiki", lambda _repo_id, _bundle=None: Builder())
    monkeypatch.setattr(web_app, "_bundle", lambda _repo_id: bundle)
    monkeypatch.setattr(web_app.asyncio, "to_thread", fake_to_thread)

    result = asyncio.run(web_app.wiki_page_boundary("repo", "known"))
    assert result["available"] is False
    assert result["note"] == "graph not indexed"

    try:
        asyncio.run(web_app.wiki_page_boundary("repo", "missing"))
    except web_app.HTTPException as exc:
        assert exc.status_code == 404
    else:  # pragma: no cover - the endpoint must reject unknown pages
        raise AssertionError("unknown page should 404")


def test_written_pages_reads_only_the_cache() -> None:
    from codenib.web.app import _written_pages

    class Builder:
        def __init__(self):
            self.asked = []

        def cached_page_tree(self):
            return [
                {"id": "overview", "children": []},
                {"id": "a", "children": [{"id": "a-1"}, {"id": "a-2"}]},
            ]

        def cached_page(self, page_id):
            self.asked.append(page_id)
            if page_id == "a-2":
                raise ValueError("unreadable")
            return {"id": page_id} if page_id in {"overview", "a-1"} else None

        def page(self, page_id):  # pragma: no cover - must never be called
            raise AssertionError("progress must not generate pages")

    builder = Builder()
    assert _written_pages(builder) == {
        "writing": True,
        "pages": ["overview", "a", "a-1", "a-2"],
        "written": ["overview", "a-1"],
    }
    assert builder.asked == ["overview", "a", "a-1", "a-2"]


def test_written_pages_without_a_writer() -> None:
    from codenib.web.app import _written_pages

    assert _written_pages(object()) == {"writing": False, "pages": [], "written": []}


def test_retrying_a_page_needs_a_local_session(monkeypatch) -> None:
    import pytest
    from fastapi import HTTPException

    from codenib.web import annotations as local
    from codenib.web.app import _require_local_session

    class Req:
        headers = {"host": "127.0.0.1:8000", "X-CodeNib-Session": "k"}

    monkeypatch.delenv(local.TOKEN_ENV, raising=False)
    with pytest.raises(HTTPException) as hosted:
        _require_local_session(Req())
    assert hosted.value.status_code == 403


def test_a_changed_repository_is_reread_and_the_caller_retries(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from codenib.source_fingerprint import RepositoryChangedError
    from codenib.web import app as web_app

    refreshed = []

    class Registry:
        def refresh(self, repo_id):
            refreshed.append(repo_id)

    def stale():
        raise RepositoryChangedError("repository source inventory changed")

    web_app.app.add_api_route("/api/repos/{repo_id}/stale-test", stale)
    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    web_app._rebound_at.clear()
    try:
        client = TestClient(web_app.app, raise_server_exceptions=False)
        first = client.get("/api/repos/req/stale-test")
        second = client.get("/api/repos/req/stale-test")
    finally:
        web_app.app.router.routes = [
            r
            for r in web_app.app.router.routes
            if getattr(r, "path", "") != "/api/repos/{repo_id}/stale-test"
        ]
    assert first.status_code == 503 and first.headers["retry-after"] == "2"
    assert "re-read" in first.json()["detail"]
    # A second failure within the interval does not refresh again.
    assert second.status_code == 503
    assert refreshed == ["req"]


def test_files_list_the_pages_that_cite_them(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from codenib.web import app as web_app

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n")
    (tmp_path / "pkg" / "b.py").write_text("y = 2\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "skip.js").write_text("")
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo_dir=str(tmp_path), base_commit="")
    )
    monkeypatch.setattr(
        web_app,
        "_annotation_pages",
        lambda repo_id: [
            {
                "id": "p1",
                "title": "One",
                "citations": [{"file": "pkg/a.py", "start_line": 1, "end_line": 1}],
            },
            {
                "id": "p2",
                "title": "Two",
                "citations": [{"file": "pkg/a.py", "start_line": 3, "end_line": 9}],
            },
        ],
    )
    files = {
        f["path"]: f["cited_by"]
        for f in web_app._files_with_pages("r", bundle)["files"]
    }
    assert set(files) == {"pkg/a.py", "pkg/b.py"}, "ignored folders stay out"
    assert [c["page"] for c in files["pkg/a.py"]] == ["p1", "p2"]
    assert files["pkg/a.py"][1]["lines"] == [[3, 9]]
    assert files["pkg/b.py"] == []


def test_a_page_not_written_for_this_prompt_shows_its_earlier_version(monkeypatch):
    calls = []

    class Builder:
        def cached_page(self, _page_id):
            return None

        def earlier_page(self, page_id):
            return {
                "id": page_id,
                "title": "Runtime",
                "markdown": "# Runtime\n\nOld.",
                "stale": True,
            }

        def page(self, page_id):
            calls.append(page_id)
            return {"id": page_id, "title": "Runtime", "markdown": "# Runtime\n\nNew."}

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: False)

    earlier = asyncio.run(
        web_app.wiki_page("repo", "runtime", materialize_media=False, stale_ok=True)
    )
    assert earlier["stale"] is True and "Old." in earlier["markdown"]
    # Showing it wrote nothing; asking without stale_ok writes the page.
    assert calls == []
    fresh = asyncio.run(web_app.wiki_page("repo", "runtime", materialize_media=False))
    assert "New." in fresh["markdown"] and calls == ["runtime"]


def test_a_page_never_written_shows_a_draft_from_the_code(monkeypatch):
    class Builder:
        def cached_page(self, _page_id):
            return None

        def earlier_page(self, _page_id):
            return None

        def draft_page(self, page_id):
            return {
                "id": page_id,
                "title": "Runtime",
                "markdown": "# Runtime\n\nFiles.",
                "stale": True,
                "draft": True,
            }

        def page(self, _page_id):
            raise AssertionError("a draft must not wait for the writer")

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: False)

    draft = asyncio.run(
        web_app.wiki_page("repo", "runtime", materialize_media=False, stale_ok=True)
    )
    assert draft["draft"] is True and draft["stale"] is True


def test_the_architecture_route_reports_a_drawn_map_or_its_state(monkeypatch):
    drawn = {}

    class Builder:
        def cached_architecture(self):
            return drawn.get("map")

        def write_architecture(self):
            return {}

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_ARCHITECTURE_JOBS", {})
    # A hosted Wiki never spends an agent unasked.
    monkeypatch.setattr(web_app, "_local_wiki", lambda: False)

    state = asyncio.run(web_app.architecture_map("repo"))
    assert state == {"status": "none", "available": True}
    web_app._ARCHITECTURE_JOBS[("repo", "")] = {"started": 1.0}
    assert asyncio.run(web_app.architecture_map("repo"))["status"] == "drawing"
    web_app._ARCHITECTURE_JOBS[("repo", "")] = {"started": 1.0, "error": "timed out"}
    assert asyncio.run(web_app.architecture_map("repo")) == {
        "status": "failed",
        "error": "timed out",
    }
    drawn["map"] = {"components": []}
    # A failed redraw keeps the earlier map and says why.
    assert asyncio.run(web_app.architecture_map("repo")) == {
        "status": "ready",
        "map": {"components": []},
        "error": "timed out",
    }
    # Drawing again is reported over the earlier map.
    web_app._ARCHITECTURE_JOBS[("repo", "")] = {"started": 2.0}
    assert asyncio.run(web_app.architecture_map("repo")) == {
        "status": "drawing",
        "started": 2.0,
    }
    web_app._ARCHITECTURE_JOBS.pop(("repo", ""))
    assert asyncio.run(web_app.architecture_map("repo"))["status"] == "ready"


def test_a_local_wiki_draws_its_architecture_unasked_once(monkeypatch):
    import threading

    calls = []
    done = threading.Event()

    class Builder:
        def cached_architecture(self):
            return None

        def write_architecture(self):
            calls.append(1)
            done.set()
            raise RuntimeError("Claude Code is signed out")

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_ARCHITECTURE_JOBS", {})
    monkeypatch.setattr(web_app, "_local_wiki", lambda: True)

    assert asyncio.run(web_app.architecture_map("repo"))["status"] == "drawing"
    assert done.wait(5)
    for _ in range(100):
        if web_app._ARCHITECTURE_JOBS[("repo", "")].get("error"):
            break
        threading.Event().wait(0.02)
    # A failed drawing is not started again unasked: it waits for "Try again".
    assert asyncio.run(web_app.architecture_map("repo")) == {
        "status": "failed",
        "error": "Claude Code is signed out",
    }
    assert calls == [1]


def test_a_page_has_its_own_architecture_drawing(monkeypatch):
    import threading

    asked = []
    done = threading.Event()

    class Builder:
        def cached_architecture(self, page=None):
            return {"components": [], "scope": {"page": page}} if page == "a" else None

        def write_architecture(self, runner=None, page=None):
            asked.append(page)
            done.set()
            return {}

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_ARCHITECTURE_JOBS", {})
    monkeypatch.setattr(web_app, "_local_wiki", lambda: True)

    ready = asyncio.run(web_app.architecture_map("repo", page="a"))
    assert ready["status"] == "ready" and ready["map"]["scope"] == {"page": "a"}
    # Opening another page's Architecture draws that page, not the repository.
    assert asyncio.run(web_app.architecture_map("repo", page="b"))["status"] == (
        "drawing"
    )
    assert done.wait(5) and asked == ["b"]
    assert ("repo", "") not in web_app._ARCHITECTURE_JOBS


def test_a_cached_only_read_never_writes_a_page(monkeypatch):
    calls = []
    written = {"runtime": {"id": "runtime", "title": "Runtime", "markdown": "# R\n"}}

    class Builder:
        def cached_page(self, page_id):
            return written.get(page_id)

        def earlier_page(self, page_id):
            return {"id": page_id, "title": "Old", "markdown": "# Old\n"}

        def page(self, page_id):
            calls.append(page_id)
            return {"id": page_id, "title": "New", "markdown": "# New\n"}

    bundle = SimpleNamespace(entry=SimpleNamespace(repo_dir=None))
    monkeypatch.setattr(web_app, "_bundle", lambda _id: bundle)
    monkeypatch.setattr(web_app, "_wiki", lambda *_args: Builder())
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: False)

    page = asyncio.run(
        web_app.wiki_page("repo", "runtime", materialize_media=False, cached_only=True)
    )
    assert page["markdown"] == "# R\n"
    with pytest.raises(web_app.HTTPException) as unwritten:
        asyncio.run(
            web_app.wiki_page(
                "repo", "cli", materialize_media=False, cached_only=True, stale_ok=True
            )
        )
    assert unwritten.value.status_code == 404
    assert calls == [], "measuring a Wiki writes nothing"


def test_files_image_and_markdown_read_from_the_checkout(monkeypatch, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    (tmp_path / "docs" / "a.png").write_bytes(b"\x89PNG")
    (tmp_path / "ROADMAP.md").write_text(
        "| A | B |\n| - | - |\n| 1 | 2 |\n\n![chart](docs/a.png) see [guide](docs/guide.md)\n"
    )
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(tmp_path))
    client = TestClient(web_app.app)

    image = client.get("/api/repos/r/files/image", params={"path": "docs/a.png"})
    assert image.status_code == 200
    assert image.json() == {
        "path": "docs/a.png",
        "type": "image/png",
        "data": "iVBORw==",
    }
    assert (
        client.get(
            "/api/repos/r/files/image", params={"path": "ROADMAP.md"}
        ).status_code
        == 400
    )

    page = client.get("/api/repos/r/files/markdown", params={"path": "ROADMAP.md"})
    assert page.status_code == 200
    markdown = page.json()["markdown"]
    assert "| 1 | 2 |" in markdown
    assert "![chart](?img=docs/a.png)" in markdown
    assert "[guide](?p=doc--docs-guide)" in markdown
