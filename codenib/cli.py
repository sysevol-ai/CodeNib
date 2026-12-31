# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""User-facing CodeNib command line interface."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from ._api import API_LEVEL
from ._module_command import module_command
from ._version import package_version
from .parser_errors import ParserUnavailableError
from .provider_routes import (
    InferenceRoute,
    normalize_provider,
    resolve_embedding_artifact_route,
    resolve_inference_route,
)
from .repository_source_selection import (
    DEFAULT_REPOSITORY_SOURCE_SELECTION,
    RepositorySourceSelection,
)
from .web.ports import argparse_tcp_port_or_any, validate_local_wiki_ports

_PRESET_VIEWS = {
    "fast": ("bm25",),
    "semantic": ("bm25", "vector"),
    "graph": ("bm25", "symbol_graph"),
    "full": ("bm25", "vector", "symbol_graph", "zoekt"),
}
_PRESET_CHOICES = ("auto", *_PRESET_VIEWS)
_DEFAULT_PAGES_MODEL = "openrouter/deepseek/deepseek-v4.1-flash"
_DEFAULT_PAGES_SECRET = "OPENROUTER_API_KEY"
_REMOTE_EMBEDDING_DEFAULTS = {
    "openai": ("text-embedding-3-small", 1536),
}


class CLIError(RuntimeError):
    """A user-actionable command error."""


@dataclass(frozen=True, slots=True)
class _ResolvedModelBackend:
    model: str
    api_base: str | None
    api_key: str | None = field(default=None, repr=False)
    auth_source: str | None = None


@dataclass(frozen=True, slots=True)
class _ResolvedVisualFactsBackend:
    """Credential-bearing VLM route used only while building Wiki evidence."""

    model: str
    api_base: str
    api_key: str = field(repr=False)
    provider: str
    timeout: float
    max_artifacts: int


@dataclass(frozen=True, slots=True)
class _ResolvedRepositorySourceSelection:
    """One canonical source-selection decision for a CLI transaction."""

    selection: RepositorySourceSelection
    action: str
    manifest_present: bool


def _optional_int(value: object, *, source: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise CLIError(f"{source} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise CLIError(f"{source} must be a positive integer") from exc
    if parsed <= 0:
        raise CLIError(f"{source} must be a positive integer")
    return parsed


def _embedding_route_for_args(args: argparse.Namespace) -> InferenceRoute:
    """Resolve the secret-free embedding identity selected by CLI and env."""

    from .index.embedding.model_policy import (
        DEFAULT_EMBEDDING_DIMENSION,
        DEFAULT_EMBEDDING_MODEL,
    )

    raw_provider = (
        getattr(args, "embedding_provider", None)
        or os.environ.get("CODENIB_EMBEDDING_PROVIDER")
        or "huggingface"
    )
    try:
        provider = normalize_provider(raw_provider)
    except ValueError as exc:
        raise CLIError(str(exc)) from exc

    explicit_model = getattr(args, "embedding_model", None) or os.environ.get(
        "CODENIB_EMBEDDING_MODEL"
    )
    dimension = _optional_int(
        getattr(args, "embedding_dimension", None)
        or os.environ.get("CODENIB_EMBEDDING_DIMENSION"),
        source="embedding dimension",
    )
    if provider in _REMOTE_EMBEDDING_DEFAULTS:
        default_model, default_dimension = _REMOTE_EMBEDDING_DEFAULTS[provider]
        model = explicit_model or default_model
        if dimension is None:
            if explicit_model and explicit_model != default_model:
                raise CLIError(
                    "--embedding-dimension is required for a non-default remote model"
                )
            dimension = default_dimension
    else:
        model = explicit_model or DEFAULT_EMBEDDING_MODEL
        dimension = dimension or DEFAULT_EMBEDDING_DIMENSION

    endpoint = (
        getattr(args, "embedding_endpoint", None)
        or os.environ.get("CODENIB_EMBEDDING_ENDPOINT")
        or os.environ.get("CODENIB_EMBEDDING_BASE_URL")
    )
    credential_env = getattr(args, "embedding_api_key_env", None) or os.environ.get(
        "CODENIB_EMBEDDING_API_KEY_ENV"
    )
    try:
        return resolve_inference_route(
            operation="embeddings",
            provider=provider,
            model=model,
            endpoint=endpoint,
            dimension=dimension,
            credential_env=credential_env,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc


def _embedding_identity_is_configured(args: argparse.Namespace) -> bool:
    return any(
        (
            getattr(args, "embedding_provider", None),
            getattr(args, "embedding_model", None),
            getattr(args, "embedding_dimension", None),
            getattr(args, "embedding_endpoint", None),
            os.environ.get("CODENIB_EMBEDDING_PROVIDER"),
            os.environ.get("CODENIB_EMBEDDING_MODEL"),
            os.environ.get("CODENIB_EMBEDDING_DIMENSION"),
            os.environ.get("CODENIB_EMBEDDING_ENDPOINT"),
            os.environ.get("CODENIB_EMBEDDING_BASE_URL"),
        )
    )


def _model_backend_for_args(
    args: argparse.Namespace,
    *,
    options: dict[str, object] | None = None,
) -> _ResolvedModelBackend | None:
    """Resolve a chat route while retaining legacy raw LiteLLM model strings."""

    model = (
        getattr(args, "model", None)
        or os.environ.get("CODENIB_DEMO_WIKI_MODEL")
        or os.environ.get("CODENIB_DEMO_MODEL")
    )
    if not model:
        return None
    provider = getattr(args, "model_provider", None) or os.environ.get(
        "CODENIB_DEMO_MODEL_PROVIDER"
    )
    api_base = (
        getattr(args, "api_base", None)
        or os.environ.get("CODENIB_DEMO_WIKI_API_BASE")
        or os.environ.get("CODENIB_DEMO_API_BASE")
    )
    key_env = getattr(args, "api_key_env", None)
    direct_key_source = None
    direct_key = None
    if key_env:
        direct_key_source = key_env
        direct_key = os.environ.get(key_env)
    elif os.environ.get("CODENIB_DEMO_WIKI_API_KEY"):
        direct_key_source = "CODENIB_DEMO_WIKI_API_KEY"
        direct_key = os.environ[direct_key_source]
    elif os.environ.get("CODENIB_DEMO_API_KEY"):
        direct_key_source = "CODENIB_DEMO_API_KEY"
        direct_key = os.environ[direct_key_source]

    if key_env and not direct_key:
        raise CLIError(f"{key_env} is unset or empty")
    if not provider:
        return _ResolvedModelBackend(
            model=model,
            api_base=api_base,
            api_key=direct_key,
            auth_source=direct_key_source,
        )

    try:
        route = resolve_inference_route(
            operation="chat",
            provider=provider,
            model=model,
            endpoint=api_base,
            credential_env=key_env,
            compatibility_options=options,
        )
        api_key = direct_key if direct_key is not None else route.credential()
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    return _ResolvedModelBackend(
        model=route.client_model,
        api_base=route.endpoint,
        api_key=api_key,
        auth_source=direct_key_source or route.credential_env,
    )


def _visual_facts_backend_for_args(
    args: argparse.Namespace,
) -> _ResolvedVisualFactsBackend | None:
    """Resolve an explicit VLM route for repository-owned visual evidence.

    This is deliberately independent from the chat model used by ``--generate``:
    a Wiki may generate prose without inspecting images, and a visual-evidence
    run must never silently fall back to filename-derived placeholder facts.
    """

    model = str(getattr(args, "visual_facts_model", None) or "").strip()
    api_base = str(getattr(args, "visual_facts_api_base", None) or "").strip()
    key_env = str(getattr(args, "visual_facts_api_key_env", None) or "").strip()
    provider = str(
        getattr(args, "visual_facts_provider", None) or "openai-compatible"
    ).strip()
    timeout = getattr(args, "visual_facts_timeout", 120.0)
    max_artifacts = getattr(args, "visual_facts_max_artifacts", 16)
    configured = any((model, api_base, key_env))
    if not configured:
        return None
    if not model:
        raise CLIError("--visual-facts-model is required for VLM visual evidence")
    if not api_base:
        raise CLIError("--visual-facts-api-base is required for VLM visual evidence")
    if not key_env:
        raise CLIError("--visual-facts-api-key-env is required for VLM visual evidence")
    api_key = os.environ.get(key_env)
    if not api_key:
        raise CLIError(f"{key_env} is unset or empty")
    try:
        timeout_value = float(timeout)
    except (TypeError, ValueError) as exc:
        raise CLIError("--visual-facts-timeout must be a positive number") from exc
    if timeout_value <= 0:
        raise CLIError("--visual-facts-timeout must be a positive number")
    try:
        max_artifacts_value = int(max_artifacts)
    except (TypeError, ValueError) as exc:
        raise CLIError(
            "--visual-facts-max-artifacts must be a positive integer"
        ) from exc
    if max_artifacts_value <= 0:
        raise CLIError("--visual-facts-max-artifacts must be a positive integer")
    return _ResolvedVisualFactsBackend(
        model=model,
        api_base=api_base,
        api_key=api_key,
        provider=provider,
        timeout=timeout_value,
        max_artifacts=max_artifacts_value,
    )


def _publish_wiki_visual_evidence(
    repo_path: Path,
    manifest_path: Path,
    *,
    source_selection: RepositorySourceSelection,
    backend: _ResolvedVisualFactsBackend,
) -> tuple[Path, int]:
    """Build and atomically publish VLM facts for the current Wiki commit."""

    from .compiler.manifest import RepoManifest
    from .wiki.media_pipeline import build_multimodal_repository_knowledge
    from .wiki.media_storage import save_multimodal_knowledge_bundle
    from .wiki.media_vlm import OpenAICompatibleVisualFactExtractor

    manifest = RepoManifest.load(manifest_path)
    try:
        extractor = OpenAICompatibleVisualFactExtractor(
            model=backend.model,
            api_base=backend.api_base,
            api_key=backend.api_key,
            timeout=backend.timeout,
            provider=backend.provider,
            repo_path=repo_path,
        )
    except ValueError as exc:
        raise CLIError(f"invalid Wiki visual evidence configuration: {exc}") from exc
    try:
        bundle = build_multimodal_repository_knowledge(
            repo_path,
            commit=manifest.commit,
            exclude_roots=(".git", ".codenib"),
            selection=source_selection,
            extractor=extractor,
            max_artifacts=backend.max_artifacts,
            progress=lambda index, total, path: print(
                f"Inspecting visual {index}/{total}: {path}", flush=True
            ),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(
            f"failed to build Wiki visual evidence: {exc}. "
            "No new evidence was published. To open the Wiki without generating "
            "diagrams, rerun this command without all --visual-facts-* options."
        ) from exc
    destination = repo_path / ".codenib" / "multimodal-knowledge.json"
    try:
        save_multimodal_knowledge_bundle(bundle, destination)
    except (OSError, ValueError) as exc:
        raise CLIError(f"failed to publish Wiki visual evidence: {exc}") from exc
    facts = bundle.get("visual_facts_manifest", {}).get("facts", [])
    return destination, len(facts) if isinstance(facts, list) else 0


def _split_values(values: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    for value in values or ():
        result.extend(part.strip() for part in value.split(",") if part.strip())
    return result


def _detect_languages_for_surface(
    repo_path: str | os.PathLike[str],
    *,
    surface: str,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
) -> list[str]:
    """Detect registered source languages for one capability surface."""
    from .repository_filters import detect_repository_languages

    return detect_repository_languages(
        repo_path, surface=surface, source_selection=source_selection
    )


def detect_languages(
    repo_path: str | os.PathLike[str],
    *,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
) -> list[str]:
    """Detect chunkable source languages, ordered by source-file count."""

    return _detect_languages_for_surface(
        repo_path,
        surface="chunker",
        source_selection=source_selection,
    )


def normalize_languages(values: Iterable[str]) -> list[str]:
    """Normalize user language aliases while preserving their order."""
    from .languages import get_language_spec

    normalized: list[str] = []
    for value in _split_values(values):
        spec = get_language_spec(value)
        if spec is None or spec.chunker_language is None:
            raise CLIError(f"unsupported language: {value}")
        language = spec.chunker_language
        if language not in normalized:
            normalized.append(language)
    return normalized


def resolve_repo_path(value: str) -> Path:
    from .source_fingerprint import lexical_repository_path

    path = lexical_repository_path(value)
    try:
        metadata = path.lstat()
    except OSError:
        metadata = None
    if (
        metadata is None
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise CLIError(f"repository directory does not exist: {path}")
    return path


def resolve_manifest_path(value: str) -> Path:
    """Resolve either a repository directory or a manifest path."""
    from .compiler.manifest import MANIFEST_FILENAME
    from .paths import legacy_repo_index_dir, repo_index_dir

    path = Path(os.path.abspath(os.fspath(Path(value).expanduser())))
    try:
        metadata = path.lstat()
    except OSError:
        metadata = None
    if metadata is not None and stat.S_ISLNK(metadata.st_mode):
        raise CLIError(f"manifest path must not be a symbolic link: {path}")
    if metadata is not None and stat.S_ISDIR(metadata.st_mode):
        candidates = (
            repo_index_dir(path) / MANIFEST_FILENAME,
            legacy_repo_index_dir(path) / MANIFEST_FILENAME,
        )
        path = next(
            (
                candidate
                for candidate in candidates
                if _is_regular_file_nofollow(candidate)
            ),
            candidates[0],
        )
    if not _is_regular_file_nofollow(path):
        raise CLIError(
            f"manifest not found: {path}\n"
            "Run `codenib index <repo>` before starting this command."
        )
    return path


def _is_regular_file_nofollow(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(metadata.st_mode)


def _resolve_repository_source_selection(
    repo_path: Path,
    args: argparse.Namespace,
) -> _ResolvedRepositorySourceSelection:
    """Resolve one explicit or persisted exact-subtree selection.

    An explicit CLI policy replaces the complete custom exclusion set.  With
    no policy flags, a current manifest is the sole persisted authority.  A
    legacy v1.1 manifest deliberately migrates to the current empty v4 policy
    instead of pretending that its policy-3 identity was already equivalent.
    """

    from .compiler.manifest import MANIFEST_FILENAME, RepoManifest
    from .paths import repo_index_dir

    exclude_dirs = getattr(args, "exclude_dir", None)
    clear = bool(getattr(args, "clear_exclude_dirs", False))
    if exclude_dirs is not None and clear:
        raise CLIError("--exclude-dir and --clear-exclude-dirs are mutually exclusive")
    if clear:
        return _ResolvedRepositorySourceSelection(
            selection=RepositorySourceSelection(),
            action="clear",
            manifest_present=False,
        )
    if exclude_dirs is not None:
        try:
            selection = RepositorySourceSelection(exclude_dirs)
        except (TypeError, ValueError) as exc:
            raise CLIError(f"invalid --exclude-dir: {exc}") from exc
        return _ResolvedRepositorySourceSelection(
            selection=selection,
            action="replace",
            manifest_present=False,
        )

    manifest_path = repo_index_dir(repo_path) / MANIFEST_FILENAME
    if not _is_regular_file_nofollow(manifest_path):
        return _ResolvedRepositorySourceSelection(
            selection=RepositorySourceSelection(),
            action="default",
            manifest_present=False,
        )
    try:
        manifest = RepoManifest.load(manifest_path)
    except (OSError, TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
        raise CLIError(
            "the existing manifest source selection cannot be read; pass "
            "--exclude-dir to replace it or --clear-exclude-dirs to clear it"
        ) from exc
    if manifest.source_selection is None:
        return _ResolvedRepositorySourceSelection(
            selection=RepositorySourceSelection(),
            action="migrate",
            manifest_present=True,
        )
    return _ResolvedRepositorySourceSelection(
        selection=RepositorySourceSelection(
            manifest.source_selection.exclude_subtrees,
        ),
        action="reuse",
        manifest_present=True,
    )


def _source_selection_display(selection: RepositorySourceSelection) -> str:
    return ", ".join(selection.exclude_subtrees) or "none"


def _selected_languages(
    repo_path: Path,
    explicit: Iterable[str],
    *,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
    allow_none: bool = False,
) -> list[str]:
    languages = normalize_languages(explicit)
    if languages:
        return languages
    languages = detect_languages(repo_path, source_selection=source_selection)
    if not languages and not allow_none:
        raise CLIError(
            "no supported source language was detected; pass --language explicitly"
        )
    return languages


def _selected_codegraph_languages(
    repo_path: Path,
    explicit: Iterable[str],
    *,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
) -> list[str]:
    """Select only languages with a registered symbol-graph backend."""

    from .languages import graph_indexer_path, normalize_graph_language

    requested = _split_values(explicit)
    if requested:
        selected: list[str] = []
        for value in requested:
            language = normalize_graph_language(value)
            if language is None or graph_indexer_path(language) is None:
                raise CLIError(f"language has no symbol-graph provider: {value}")
            if language not in selected:
                selected.append(language)
        return selected

    languages = [
        language
        for language in _detect_languages_for_surface(
            repo_path,
            surface="graph",
            source_selection=source_selection,
        )
        if graph_indexer_path(language) is not None
    ]
    if not languages:
        raise CLIError(
            "no graph-capable source language was detected; pass --language "
            "for a registered symbol-graph provider"
        )
    return languages


def _selected_views(preset: str, explicit: Iterable[str]) -> list[str]:
    views = _split_values(explicit)
    if not views:
        return list(_PRESET_VIEWS[preset])
    unknown = sorted(set(views) - set(_PRESET_VIEWS["full"]))
    if unknown:
        raise CLIError(f"unsupported view: {', '.join(unknown)}")
    return list(dict.fromkeys(views))


def _auto_graph_available(languages: Iterable[str]) -> bool:
    """True when the graph extra is installed and a language has a backend."""

    from .languages import graph_indexer_path

    if not _check_module("igraph"):
        return False
    return any(graph_indexer_path(language) is not None for language in languages)


def _selected_views_for_args(args: argparse.Namespace) -> list[str]:
    explicit = _split_values(args.view)
    if explicit or args.preset != "auto":
        return _selected_views(args.preset, explicit)

    route = _embedding_route_for_args(args)
    embedding_module = (
        "sentence_transformers" if route.provider == "huggingface" else "openai"
    )
    resolved = (
        "semantic"
        if _embedding_identity_is_configured(args)
        or (_check_module("faiss") and _check_module(embedding_module))
        else "fast"
    )
    reason = (
        "explicit embedding route"
        if _embedding_identity_is_configured(args)
        else (
            "dense dependencies available"
            if resolved == "semantic"
            else "no-model fallback"
        )
    )
    print(f"Auto preset: {resolved} ({reason})")
    return list(_PRESET_VIEWS[resolved])


def _prepare_index_compiler(
    repo_path: Path,
    *,
    languages: Sequence[str],
    views: Sequence[str],
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
    embedding_provider: str = "huggingface",
    embedding_model: str | None = None,
    embedding_dimension: int | None = None,
    embedding_endpoint: str | None = None,
    embedding_credential_env: str | None = None,
    allow_graph_project_preparation: bool = True,
    allow_native_graph_build: bool = False,
    allow_partial_graph_languages: bool = True,
    language_selection: str | None = None,
) -> tuple[object, Path]:
    """Construct the shared compiler configuration and canonical cache path."""
    from .toolchains import activate_managed_toolchain

    activate_managed_toolchain()
    from .compiler.index_builders import IndexBuilderRegistry, register_default_builders
    from .compiler.index_compiler import IndexCompiler, IndexCompilerConfig
    from .index.embedding.model_policy import (
        DEFAULT_EMBEDDING_DIMENSION,
        DEFAULT_EMBEDDING_MODEL,
    )
    from .paths import repo_index_dir

    registry = IndexBuilderRegistry()
    register_default_builders(
        registry,
        languages=list(languages),
        embedding_provider=embedding_provider,
        embedding_model=embedding_model or DEFAULT_EMBEDDING_MODEL,
        embedding_dimension=(
            DEFAULT_EMBEDDING_DIMENSION
            if embedding_dimension is None
            else embedding_dimension
        ),
        embedding_endpoint=embedding_endpoint,
        embedding_credential_env=embedding_credential_env,
        allow_partial_graph_languages=allow_partial_graph_languages,
        allow_graph_project_preparation=allow_graph_project_preparation,
        allow_native_graph_build=allow_native_graph_build,
        source_selection=source_selection,
    )
    compiler = IndexCompiler(
        registry,
        IndexCompilerConfig(
            index_types=list(views),
            languages=list(languages),
            language_selection=language_selection,
            source_selection=source_selection,
        ),
    )
    cache_dir = repo_index_dir(repo_path)
    return compiler, cache_dir


def index_repository(
    repo_path: Path,
    *,
    languages: Sequence[str],
    views: Sequence[str],
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
    rebuild: bool = False,
    embedding_provider: str = "huggingface",
    embedding_model: str | None = None,
    embedding_dimension: int | None = None,
    embedding_endpoint: str | None = None,
    embedding_credential_env: str | None = None,
    allow_graph_project_preparation: bool = True,
    allow_native_graph_build: bool = False,
    allow_partial_graph_languages: bool = True,
    language_selection: str | None = None,
):
    """Build or update the requested repository views."""
    from .compiler.manifest import MANIFEST_FILENAME

    compiler, cache_dir = _prepare_index_compiler(
        repo_path,
        languages=languages,
        views=views,
        source_selection=source_selection,
        embedding_provider=embedding_provider,
        embedding_model=embedding_model,
        embedding_dimension=embedding_dimension,
        embedding_endpoint=embedding_endpoint,
        embedding_credential_env=embedding_credential_env,
        allow_graph_project_preparation=allow_graph_project_preparation,
        allow_native_graph_build=allow_native_graph_build,
        allow_partial_graph_languages=allow_partial_graph_languages,
        language_selection=language_selection,
    )
    manifest_path = cache_dir / MANIFEST_FILENAME
    if manifest_path.is_file() and not rebuild:
        manifest = compiler.update_repo(
            str(repo_path),
            index_types=list(views),
            cache_dir=str(cache_dir),
        )
    else:
        manifest = compiler.compile_repo(
            str(repo_path),
            index_types=list(views),
            cache_dir=str(cache_dir),
        )

    failed = [view for view in views if not manifest.index_is_current(view)]
    return manifest, failed


def _print_index_summary(manifest, views: Sequence[str]) -> None:
    from .compiler.manifest import MANIFEST_FILENAME
    from .paths import repo_index_dir

    manifest_path = repo_index_dir(manifest.repo_path) / MANIFEST_FILENAME
    print(f"Repository: {manifest.repo_path}")
    print(f"Languages:  {', '.join(manifest.languages)}")
    source_selection = getattr(manifest, "source_selection", None)
    if source_selection is not None:
        print("Excluded:   " + _source_selection_display(source_selection))
    print(f"Manifest:   {manifest_path}")
    print("Views:")
    for view in views:
        entry = manifest.indexes.get(view)
        if entry is None:
            print(f"  {view:<14} missing")
            continue
        duration = entry.metadata.get("build_duration_seconds")
        suffix = f" ({duration:.2f}s)" if isinstance(duration, (int, float)) else ""
        if entry.metadata.get("partial"):
            available = ", ".join(entry.metadata.get("available_languages") or ())
            unavailable = ", ".join(
                (entry.metadata.get("failed_languages") or {}).keys()
            )
            suffix += (
                f" [partial: {available or 'none'}; "
                f"unavailable: {unavailable or 'none'}]"
            )
        print(f"  {view:<14} {entry.status}{suffix}")


def _run_index(
    args: argparse.Namespace,
    *,
    selected_views: Sequence[str] | None = None,
) -> int:
    repo_path = resolve_repo_path(args.repo)
    resolved_selection = _resolve_repository_source_selection(repo_path, args)
    views = (
        list(selected_views)
        if selected_views is not None
        else _selected_views_for_args(args)
    )
    # A keyword index over no code is valid: the Wiki of a repository that
    # has only its design docs so far reindexes this way.
    languages = _selected_languages(
        repo_path,
        args.language,
        source_selection=resolved_selection.selection,
        allow_none=views == ["bm25"],
    )
    embedding_route = None
    if "vector" in views:
        embedding_route = _embedding_route_for_args(args)
        _check_view_dependencies(views, embedding_provider=embedding_route.provider)
        try:
            embedding_route.credential()
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
    else:
        _check_view_dependencies(views)
    index_kwargs = {
        "languages": languages,
        "views": views,
        "source_selection": resolved_selection.selection,
        "rebuild": args.rebuild,
    }
    if getattr(args, "read_only", False):
        index_kwargs.update(_READ_ONLY)
    if embedding_route is not None:
        index_kwargs.update(
            embedding_provider=embedding_route.provider,
            embedding_model=embedding_route.model,
            embedding_dimension=embedding_route.dimension,
            embedding_endpoint=embedding_route.endpoint,
            embedding_credential_env=embedding_route.credential_env,
        )
    manifest, failed = index_repository(repo_path, **index_kwargs)
    _print_index_summary(manifest, views)
    if failed:
        print(
            f"Failed views: {', '.join(failed)}",
            file=sys.stderr,
        )
        return 1
    return 0


def _mcp_context_mode(args: argparse.Namespace) -> str:
    """Select one MCP startup mode before module or filesystem access."""

    runtime_probe = bool(getattr(args, "runtime_probe", False))
    explicit_path = getattr(args, "path", None) is not None
    artifact = getattr(args, "artifact", None)
    repo = getattr(args, "repo", None)
    repository = getattr(args, "repository", None)
    any_context = (
        explicit_path
        or artifact is not None
        or repo is not None
        or repository is not None
    )
    if runtime_probe:
        if any_context:
            raise CLIError("--runtime-probe cannot be combined with MCP context input")
        return (
            "grep-probe"
            if getattr(args, "retrieval_route", "indexed") == "grep-jev"
            else "probe"
        )
    if getattr(args, "retrieval_route", "indexed") == "grep-jev":
        if artifact is not None or repository is not None:
            raise CLIError("grep-jev requires a repository, without an artifact")
        if explicit_path and repo is not None:
            raise CLIError("choose a repository path or --repo, not both")
        return "grep-jev"
    if artifact is not None:
        if explicit_path:
            raise CLIError("choose either a manifest or --artifact, not both")
        return "artifact"
    if repo is not None:
        raise CLIError("--repo requires --artifact")
    if repository is not None:
        raise CLIError("--repository requires --artifact")
    return "manifest"


def _run_mcp(args: argparse.Namespace) -> int:
    mode = _mcp_context_mode(args)
    if getattr(args, "defer_graph", False) and mode != "manifest":
        raise CLIError("--defer-graph requires a local indexed repository")
    runtime_probe = mode in {"probe", "grep-probe"}
    if mode == "probe":
        _require_modules(
            ("mcp", "igraph", "google.protobuf"),
            extra="graph,mcp",
            feature="the CodeGraph MCP server",
        )
    elif mode == "grep-probe":
        _require_modules(
            ("requests", "mcp"), extra="grep,mcp", feature="grep → Jev MCP"
        )
        from .agent.runtime.grep_jev import resolve_ripgrep

        if resolve_ripgrep() is None:
            raise CLIError("Install codenib[grep,mcp] or ripgrep to use grep → Jev")
        from .mcp.grep_jev import explore_repository  # noqa: F401 - import smoke
    else:
        _require_modules(("mcp",), extra="mcp", feature="the MCP server")
    from .mcp.server import main as mcp_main

    if runtime_probe:
        route = "grep-jev" if mode == "grep-probe" else "codegraph"
        print(f"codenib {route} mcp runtime ready")
        return 0

    if mode == "grep-jev":
        _require_modules(("requests",), extra="grep,mcp", feature="grep → Jev MCP")
        command = [
            "--retrieval-route",
            "grep-jev",
            "--repo",
            str(resolve_repo_path(args.repo or args.path or ".")),
            "--planner-model",
            args.planner_model,
            "--max-cost-usd",
            str(args.max_cost_usd),
            "--request-timeout",
            str(args.request_timeout),
            "--log-level",
            args.log_level,
        ]
        if args.include_tests:
            command.append("--include-tests")
        mcp_main(command)
        return 0

    if mode == "artifact":
        command = [
            "--artifact",
            str(Path(os.path.abspath(os.fspath(Path(args.artifact).expanduser())))),
        ]
        if args.repo is not None:
            command.extend(("--repo", str(resolve_repo_path(args.repo))))
        command.extend(
            (
                "--log-level",
                args.log_level,
                "--tool-surface",
                args.tool_surface,
                "--explore-output",
                getattr(args, "explore_output", "text"),
            )
        )
        if args.repository:
            command.extend(("--repository", args.repository))
        mcp_main(command)
    else:
        manifest_path = resolve_manifest_path(args.path or ".")
        mcp_main(
            [
                str(manifest_path),
                "--log-level",
                args.log_level,
                "--tool-surface",
                args.tool_surface,
                "--explore-output",
                getattr(args, "explore_output", "text"),
                *(("--defer-graph",) if getattr(args, "defer_graph", False) else ()),
            ]
        )
    return 0


def _run_explore(args: argparse.Namespace) -> int:
    _require_modules(("requests", "mcp"), extra="grep,mcp", feature="grep → Jev search")
    from .agent.runtime.grep_jev import GrepJevConfig
    from .mcp.grep_jev import explore_repository

    try:
        result = explore_repository(
            resolve_repo_path(args.repo),
            GrepJevConfig(
                planner_model=args.planner_model,
                max_cost_usd=args.max_cost_usd,
                timeout=args.request_timeout,
                include_tests=args.include_tests,
            ),
            args.query,
            top_k=args.top_k,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        raise CLIError(str(exc)) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(d.get("code") == "retrieval_failed" for d in result["diagnostics"]))


def _run_locate(args: argparse.Namespace) -> int:
    from .mcp.local_context import open_local_context
    from .mcp.tools.locate import locate_with_prompt

    manifest_path = resolve_manifest_path(args.repo)
    issue = _read_issue(args)
    try:
        with open_local_context(manifest_path, views=("bm25", "vector")) as context:
            with context.indexed_query():
                result = locate_with_prompt(context, issue)
            errors = dict(context.errors)
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(
            f"{exc}. Run `codenib index {args.repo}` and try again."
        ) from exc
    for view in result["missing_views"]:
        detail = errors.get({"dense": "vector"}.get(view, view))
        print(
            f"No {view} view, so agreement cannot be checked"
            + (f": {detail}" if detail else "."),
            file=sys.stderr,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _read_issue(args: argparse.Namespace) -> str:
    if (args.issue is None) == (args.issue_file is None):
        raise CLIError("give the issue either as text or with --issue-file")
    if args.issue is not None:
        text = args.issue
    elif args.issue_file == "-":
        text = sys.stdin.read()
    else:
        try:
            text = Path(args.issue_file).expanduser().read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise CLIError(f"cannot read the issue: {exc}") from exc
    if not text.strip():
        raise CLIError("the issue is empty")
    return text


def _run_auth(args: argparse.Namespace) -> int:
    from . import openrouter_auth as auth

    try:
        if args.auth_command == "login":
            import getpass

            _require_modules(
                ("requests",), extra="auth", feature="OpenRouter authorization"
            )
            if (args.headless or args.import_key) and not sys.stdin.isatty():
                raise CLIError(
                    "Authorization-code/key entry requires a terminal; "
                    "use OPENROUTER_API_KEY for automation"
                )
            print(
                "Planning and scoring are billed to your OpenRouter account. "
                "Queries, directory names and selected source snippets go "
                "to its model providers."
            )
            if args.store == "file":
                print(
                    "File storage is unencrypted (directory 0700, file 0600), "
                    "outside your repository."
                )
            if args.import_key:
                auth.prepare_store(args.store)
                key = auth.validate_key(getpass.getpass("OpenRouter limited API key: "))
                info = auth.key_info(key)
                auth.save_key(key, store=args.store)
                result = {
                    "connected": True,
                    "store": args.store,
                    **info,
                    "settings_url": auth.settings_url(key),
                }
            else:
                result = auth.login(
                    store=args.store,
                    headless=args.headless,
                    timeout=args.timeout,
                    read_code=getpass.getpass,
                )
            if os.environ.get("OPENROUTER_API_KEY") is not None:
                result["environment_override"] = (
                    "OPENROUTER_API_KEY takes precedence; unset it to use the saved login"
                )
            if result.get("limit") is None:
                result["billing_limit_note"] = (
                    "No provider credit limit is set; configure one at settings_url"
                )
        elif args.auth_command == "status":
            key, source = auth.credential()
            result = {
                "connected": key is not None,
                "source": source,
                "provider_verified": False,
            }
            if key is not None and args.remote:
                _require_modules(
                    ("requests",), extra="auth", feature="OpenRouter key status"
                )
                result.update(auth.key_info(key))
                result["provider_verified"] = True
                result["settings_url"] = auth.settings_url(key)
        else:
            stores = ("file", "keyring") if args.store == "all" else (args.store,)
            errors = []
            unavailable = []
            for store in stores:
                try:
                    auth.forget_key(store=store)
                except auth.KeyringUnavailableError as exc:
                    if args.store == "all":
                        unavailable.append(store)
                    else:
                        errors.append(str(exc))
                except (auth.OpenRouterAuthError, OSError) as exc:
                    errors.append(str(exc))
            result = {
                "local_removal_complete": not errors,
                "provider_revoked": False,
                "revocation_url": "https://openrouter.ai/settings/keys",
                "environment_key_present": "OPENROUTER_API_KEY" in os.environ,
                "unavailable_stores": unavailable,
                "removal_scope": (
                    "available local stores; unavailable stores were not inspected"
                ),
            }
            if errors:
                result["errors"] = errors
            print(json.dumps(result, indent=2))
            return int(bool(errors))
    except (auth.OpenRouterAuthError, ValueError, OSError) as exc:
        raise CLIError(str(exc)) from exc
    print(json.dumps(result, indent=2))
    return 0


def _add_grep_jev_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--planner-model", default="anthropic/claude-sonnet-4.6")
    parser.add_argument(
        "--max-cost-usd",
        type=float,
        default=0.10,
        help="stop subsequent requests at reported cost; in-flight cost can cross this limit",
    )
    parser.add_argument("--request-timeout", type=float, default=90.0)
    parser.add_argument("--include-tests", action="store_true")


def _run_export(args: argparse.Namespace) -> int:
    from .web.static_export import export_cached_wiki, export_static_wiki

    if args.format == "okf":
        if not args.wiki_config or not args.wiki_repo or not args.output:
            raise CLIError(
                "OKF export requires --wiki-config, --wiki-repo and --output"
            )
        if (
            args.frontend_dir
            or args.base_path != "/"
            or args.trial_api_base
            or args.site_url
        ):
            raise CLIError(
                "OKF export does not accept frontend, base-path, site-url or "
                "browser-trial options"
            )
    elif args.agent_dir:
        raise CLIError("--agent-dir requires --format okf")
    if args.agent_dir:
        agent_dir, output = (
            Path(args.agent_dir).expanduser().resolve(),
            Path(args.output).expanduser().resolve(),
        )
        if not agent_dir.is_dir() or agent_dir == output or output in agent_dir.parents:
            raise CLIError("agent directory must exist outside the OKF bundle")

    export_options = (
        {"trial_api_base": args.trial_api_base} if args.trial_api_base else {}
    )
    if args.site_url:
        export_options["site_url"] = args.site_url
    try:
        if args.wiki_config or args.wiki_repo:
            if not args.wiki_config or not args.wiki_repo or not args.output:
                raise CLIError(
                    "cached export requires --wiki-config, --wiki-repo and --output"
                )
            if args.repo is not None:
                raise CLIError("choose a repository path or --wiki-config, not both")
            result = export_cached_wiki(
                args.wiki_config,
                args.wiki_repo,
                Path(args.output),
                frontend_dir=args.frontend_dir,
                base_path=args.base_path,
                export_format=args.format,
                **export_options,
            )
        else:
            if args.trial_api_base:
                raise CLIError(
                    "--trial-api-base requires --wiki-config and --wiki-repo; "
                    "index-derived exports do not carry a public repository identity"
                )
            repo_path = resolve_repo_path(args.repo or ".")
            manifest_path = resolve_manifest_path(str(repo_path))
            output_dir = (
                Path(os.path.abspath(os.fspath(Path(args.output).expanduser())))
                if args.output
                else manifest_path.parent / "static-wiki"
            )
            result = export_static_wiki(
                repo_path,
                manifest_path,
                output_dir,
                frontend_dir=args.frontend_dir,
                base_path=args.base_path,
                **export_options,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc

    print(f"{'OKF' if args.format == 'okf' else 'Static'} Wiki: {result.output_dir}")
    print(f"Repository:  {result.repo_id}")
    print(f"Pages:       {result.page_count}")
    print(f"Manifest:    {result.manifest_path}")
    if args.agent_dir:
        from .wiki.agent_pointer import write_agent_pointers

        try:
            changed = write_agent_pointers(result.output_dir, Path(args.agent_dir))
        except (OSError, ValueError) as exc:
            raise CLIError(
                f"OKF bundle saved; agent pointer update failed: {exc}"
            ) from exc
        print(f"Agent pointers: {len(changed)} file(s) updated")
    return 0


def _default_distribution_dir(manifest_path: Path, name: str, commit: str) -> Path:
    identity = (commit or "working-tree")[:12]
    return manifest_path.parent.parent / "exports" / f"{name}-{identity}"


def _publication_environment(credential_env: str | None = None) -> dict[str, str]:
    environment = dict(os.environ)
    selected = credential_env or environment.get("CODENIB_EMBEDDING_API_KEY_ENV")
    if selected and environment.get(selected):
        environment["CODENIB_PUBLICATION_CREDENTIAL_SECRET"] = environment[selected]
    return environment


def _require_clean_artifact_checkout(
    repo_path: Path,
    *,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
) -> None:
    """Require portable artifacts to describe the checked-out Git commit."""

    from .source_fingerprint import repository_source_is_dirty

    if repository_source_is_dirty(repo_path, selection=source_selection):
        raise CLIError(
            "portable context artifacts require a clean Git checkout at HEAD. "
            "Commit or stash source-visible changes, or use `codenib wiki` or "
            "`codenib export` to inspect the current working tree."
        )


def _paths_overlap(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents


def _canonical_publication_path(value: str | Path) -> Path:
    """Resolve existing output ancestors before validation and publication."""

    lexical = Path(os.path.abspath(os.fspath(Path(value).expanduser())))
    try:
        return lexical.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise CLIError(
            f"publication output path could not be resolved safely: {lexical}"
        ) from exc


def _validate_publish_outputs(
    repo_path: Path,
    *,
    site_output: Path | None,
    context_output: Path | None,
) -> None:
    """Reject destructive publication paths before any index work starts."""

    site_identity = (
        _canonical_publication_path(site_output) if site_output is not None else None
    )
    context_identity = (
        _canonical_publication_path(context_output)
        if context_output is not None
        else None
    )
    if (
        site_identity is not None
        and context_identity is not None
        and _paths_overlap(site_identity, context_identity)
    ):
        raise CLIError("Wiki and context artifact outputs must not overlap")

    from .paths import repo_index_dir

    protected = (
        (_canonical_publication_path(repo_path), "repository"),
        (
            _canonical_publication_path(repo_index_dir(repo_path)),
            "index state",
        ),
    )
    for output, output_name in (
        (site_identity, "Wiki"),
        (context_identity, "context artifact"),
    ):
        if output is None:
            continue
        for source, source_name in protected:
            if _paths_overlap(output, source):
                raise CLIError(
                    f"{output_name} output must not overlap the {source_name}: "
                    f"{output}"
                )


def _run_artifact_pack(args: argparse.Namespace) -> int:
    repo_path = resolve_repo_path(args.repo)
    _artifact_checkout_commit(repo_path, None)
    manifest_path = resolve_manifest_path(str(repo_path))
    from .artifacts import stage_context_artifact
    from .compiler.manifest import RepoManifest

    manifest = RepoManifest.load(manifest_path)
    _require_clean_artifact_checkout(
        repo_path,
        source_selection=(
            manifest.source_selection or DEFAULT_REPOSITORY_SOURCE_SELECTION
        ),
    )
    output_dir = (
        Path(os.path.abspath(os.fspath(Path(args.output).expanduser())))
        if args.output
        else _default_distribution_dir(
            manifest_path,
            "context",
            manifest.commit,
        )
    )
    selected_views = _split_values(args.view) or None
    try:
        result = stage_context_artifact(
            repo_path,
            manifest_path,
            output_dir,
            repository=args.repository or os.environ.get("GITHUB_REPOSITORY"),
            views=selected_views,
            environ=_publication_environment(),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc

    print(f"Context artifact: {result.output_dir}")
    print(f"Repository:       {result.repository}")
    print(f"Commit:           {result.commit or 'working tree'}")
    print(f"Views:            {', '.join(result.views)}")
    print(f"Manifest:         {result.metadata_path}")
    return 0


def _artifact_checkout_commit(repo_path: Path, explicit: str | None) -> str:
    from .compiler.checkout_identity import checkout_commit

    commit = (explicit or checkout_commit(repo_path) or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise CLIError(
            "artifact operations require a clean Git checkout with a full "
            "resolved HEAD"
        )
    return commit


def _run_artifact_verify(args: argparse.Namespace) -> int:
    from .artifacts import bind_context_artifact, verify_context_artifact

    try:
        if args.repo:
            with bind_context_artifact(
                args.path,
                resolve_repo_path(args.repo),
                expected_repository=args.repository,
                expected_commit=args.commit,
            ) as binding:
                artifact = binding.artifact
                checkout = binding.repo_path
                summary = (
                    artifact.root,
                    artifact.repository,
                    artifact.commit,
                    tuple(artifact.views),
                    artifact.file_count,
                    artifact.byte_count,
                    checkout,
                )
        else:
            artifact = verify_context_artifact(
                args.path,
                expected_repository=args.repository,
                expected_commit=args.commit,
            )
            summary = (
                artifact.root,
                artifact.repository,
                artifact.commit,
                tuple(artifact.views),
                artifact.file_count,
                artifact.byte_count,
                None,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc

    root, repository, commit, views, file_count, byte_count, checkout = summary
    print(f"Context artifact: {root}")
    print(f"Repository:       {repository}")
    print(f"Commit:           {commit}")
    print(f"Views:            {', '.join(views)}")
    print(f"Files:            {file_count}")
    print(f"Bytes:            {byte_count}")
    print(f"Checkout:         {checkout or 'not checked'}")
    return 0


def _run_artifact_fetch(args: argparse.Namespace) -> int:
    from .artifacts import bind_context_artifact, fetch_github_context_artifact

    repo_path = resolve_repo_path(args.repo)
    commit = _artifact_checkout_commit(repo_path, args.commit)
    try:
        result = fetch_github_context_artifact(
            args.repository,
            commit,
            output_dir=args.output,
            artifact_name=args.artifact_name,
            token_env=args.token_env,
            api_url=args.github_api_url,
            force=args.force,
        )
        with bind_context_artifact(
            result.artifact.root,
            repo_path,
            expected_repository=args.repository,
            expected_commit=commit,
        ) as binding:
            artifact_summary = (
                binding.artifact.root,
                binding.artifact.repository,
                binding.artifact.commit,
                tuple(binding.artifact.views),
            )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc

    state = "downloaded" if result.downloaded else "cached"
    artifact_root, repository, artifact_commit, views = artifact_summary
    print(f"Context artifact: {artifact_root}")
    print(f"Repository:       {repository}")
    print(f"Commit:           {artifact_commit}")
    print(f"Views:            {', '.join(views)}")
    print(f"State:            {state}")
    if result.record is not None:
        print(f"GitHub artifact:  {result.record.artifact_id}")
    return 0


def _compact_json_line(payload: dict[str, object]) -> str:
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )


def _run_artifact_mcp_config(args: argparse.Namespace) -> int:
    from .artifacts import render_artifact_mcp_config

    try:
        config = render_artifact_mcp_config(
            args.path,
            resolve_repo_path(args.repo),
            host=args.host,
            server_name=args.name,
            command=args.command,
            expected_repository=args.repository,
            claude_scope=args.claude_scope,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc
    print(config, end="")
    return 0


def _run_pages_init(args: argparse.Namespace) -> int:
    from .web.pages_setup import (
        WORKFLOW_PATH,
        badge_markdown,
        default_branch,
        github_repository,
        pages_url,
        workflow_text,
    )

    repo_path = resolve_repo_path(args.repo)
    ref = args.ref or f"v{package_version()}"
    try:
        text = workflow_text(
            ref=ref,
            branch=args.branch or default_branch(repo_path),
            model=args.model,
            secret=args.secret,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    destination = repo_path / WORKFLOW_PATH
    if destination.exists() and not args.force:
        raise CLIError(f"{WORKFLOW_PATH} already exists; pass --force to replace it")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8")
    repository = github_repository(repo_path)
    site = args.site_url or (pages_url(repository) if repository else None)
    print(f"Wrote {WORKFLOW_PATH} (CodeNib {ref}).")
    print("Next:")
    print("  1. Commit and push the workflow.")
    print("  2. In Settings > Pages, choose GitHub Actions as the source.")
    print(
        f"  3. Add your OpenRouter key as the Actions secret {args.secret} "
        "(Settings > Secrets and variables > Actions). Set a spending limit "
        "on the key; each push rewrites only the pages whose files changed."
    )
    print("  4. Add the badge to your README:")
    if site:
        print(f"     {badge_markdown(site)}")
    else:
        print("     codenib pages badge --site-url https://<your Pages address>/")
    if not args.ref:
        print(
            f"Pinned to the tag {ref}. For a reviewed, immutable pin, pass "
            "--ref <full commit SHA>."
        )
    return 0


def _run_pages_badge(args: argparse.Namespace) -> int:
    from .web.pages_setup import badge_markdown, github_repository, pages_url

    site = args.site_url
    if not site:
        repository = github_repository(resolve_repo_path(args.repo))
        if repository is None:
            raise CLIError(
                "this checkout has no GitHub origin; pass --site-url with the "
                "published Wiki's address"
            )
        site = pages_url(repository)
    print(badge_markdown(site))
    return 0


def _pages_model_options(model: str, options: dict[str, object]) -> dict[str, object]:
    """Send an OpenRouter model the reasoning setting the hosted Wiki sends it.

    Pages are planned through structured output within a bounded token budget.
    A listed model that accepts it runs with reasoning off, as the hosted Wiki
    runs it; left on, the plan can be spent thinking and arrive empty. An
    explicit ``extra_body.reasoning`` option wins.
    """

    from .llm.options import merge_model_options
    from .wiki.visitor_models import wiki_model

    if not model.startswith("openrouter/"):
        return options
    listed = wiki_model(model.removeprefix("openrouter/"))
    extra_body = options.get("extra_body")
    if listed is None or not listed.reasoning:
        return options
    if isinstance(extra_body, dict) and "reasoning" in extra_body:
        return options
    return merge_model_options(
        {"extra_body": {"reasoning": {"enabled": False}}}, options
    )


def _run_pages_build(args: argparse.Namespace) -> int:
    """Write the model-written Wiki for an indexed checkout and export it."""

    from .compiler.manifest import RepoManifest
    from .web.local import prepare_local_wiki
    from .web.static_export import export_cached_wiki
    from .wiki.carry_forward import SNAPSHOT_NAME, carry_forward, save_snapshot

    _require_modules(("litellm",), extra="agent", feature="model-written Wiki pages")
    repo_path = resolve_repo_path(args.repo)
    manifest_path = resolve_manifest_path(str(repo_path))
    model_options = _pages_model_options(args.model, _model_options_for_args(args))
    model_backend = _model_backend_for_args(args, options=model_options)
    if model_backend is None:
        raise CLIError("--model is required to write Wiki pages")
    commit = RepoManifest.load(str(manifest_path)).commit or ""
    try:
        local = prepare_local_wiki(
            repo_path,
            manifest_path,
            frontend_port=0,
            agent_wiki=True,
            repository_slug=args.repository,
            model=model_backend.model,
            api_base=model_backend.api_base,
            api_key_env=model_backend.auth_source,
            model_options=model_options,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    parts = _local_agent_wiki(local)
    builder = parts[2]
    snapshot = local.data_dir / SNAPSHOT_NAME
    if args.full:
        print("Wiki: rewriting every page (--full).")
    else:
        carried = carry_forward(builder, snapshot, repo_path, commit)
        if carried.outline_reused:
            print(
                f"Wiki: kept {len(carried.reused)} unchanged page(s) from "
                f"{carried.previous_commit[:12]}; rewriting "
                f"{len(carried.rewritten)}."
            )
        else:
            print(f"Wiki: writing every page ({carried.reason}).")
    carried_rewritten = (
        len(carried.rewritten)
        if (not args.full and carried and carried.outline_reused)
        else None
    )
    carried_total = (
        (len(carried.reused) + len(carried.rewritten))
        if (not args.full and carried and carried.outline_reused)
        else None
    )
    report = _audit_local_wiki(
        local,
        parts,
        progress=_pages_progress_printer(model_backend.model, workers=args.workers),
        workers=args.workers,
        rewritten_pages=carried_rewritten,
        total_pages=carried_total,
    )
    _print_wiki_audit(report, verdict=False)
    if getattr(args, "usage_json", None) and "usage" in report:
        usage_path = Path(args.usage_json)
        usage_path.parent.mkdir(parents=True, exist_ok=True)
        usage_path.write_text(
            json.dumps(report["usage"], indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    details = [item for item in report.get("details") or [] if isinstance(item, dict)]
    ready = {str(item.get("id")) for item in details if item.get("ready")}
    expected = int(report.get("expected_pages") or 0)
    # Like the hosted Wiki, publish the pages that passed; the rest are
    # written again on the next commit. The Overview must be among them.
    enough = bool(expected) and len(ready) >= args.min_ready * expected
    if not (report.get("passed") or ("overview" in ready and enough)):
        print(
            f"The Wiki did not pass its checks ({len(ready)}/{expected} pages "
            f"ready), so it was not published; {args.site_output} was left as "
            "it was."
        )
        return 3
    saved = save_snapshot(builder, snapshot, commit)
    try:
        result = export_cached_wiki(
            local.config_path,
            local.repo_id,
            Path(args.site_output),
            frontend_dir=args.frontend_dir,
            base_path=args.base_path,
            site_url=args.site_url,
            only_pages=None if report.get("passed") else ready,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc
    print(f"Static Wiki: {result.output_dir}")
    print(f"Published:   {result.page_count} of {expected} pages")
    print(f"Saved:       {saved} page(s), reused while their code is unchanged")
    left_out = sorted(str(item.get("id")) for item in details if not item.get("ready"))
    if left_out:
        print(f"Left out:    {', '.join(left_out)} (written again on the next commit)")
    return 0


def _run_publish(args: argparse.Namespace) -> int:
    repo_path = resolve_repo_path(args.repo)
    site_output = (
        _canonical_publication_path(args.site_output) if args.site_output else None
    )
    context_output = (
        _canonical_publication_path(args.context_output)
        if args.context_output
        else None
    )
    _validate_publish_outputs(
        repo_path,
        site_output=site_output,
        context_output=context_output,
    )
    resolved_selection = _resolve_repository_source_selection(repo_path, args)
    _require_clean_artifact_checkout(
        repo_path,
        source_selection=resolved_selection.selection,
    )

    selected_views = _selected_views_for_args(args)
    unsupported = sorted(set(selected_views) - {"bm25", "vector"})
    if unsupported:
        raise CLIError(
            "portable publication currently supports bm25 and vector views; "
            f"unsupported: {', '.join(unsupported)}"
        )
    index_result = _run_index(args, selected_views=selected_views)
    if index_result:
        return index_result

    manifest_path = resolve_manifest_path(str(repo_path))
    from .artifacts import stage_context_artifact
    from .compiler.manifest import RepoManifest
    from .web.static_export import export_static_wiki

    manifest = RepoManifest.load(manifest_path)
    site_output = site_output or _canonical_publication_path(
        _default_distribution_dir(manifest_path, "wiki", manifest.commit)
    )
    context_output = context_output or _canonical_publication_path(
        _default_distribution_dir(manifest_path, "context", manifest.commit)
    )
    _validate_publish_outputs(
        repo_path,
        site_output=site_output,
        context_output=context_output,
    )
    publication_environment = _publication_environment(args.embedding_api_key_env)
    repository = args.repository or os.environ.get("GITHUB_REPOSITORY")
    try:
        site = export_static_wiki(
            repo_path,
            manifest_path,
            site_output,
            frontend_dir=args.frontend_dir,
            base_path=args.base_path,
            environ=publication_environment,
            site_url=args.site_url,
            repository=repository,
        )
        context = stage_context_artifact(
            repo_path,
            manifest_path,
            context_output,
            repository=repository,
            views=selected_views,
            environ=publication_environment,
            validate_checkout=False,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise CLIError(str(exc)) from exc

    print(f"Published Wiki:    {site.output_dir}")
    print(f"Context artifact:  {context.output_dir}")
    print(f"Repository:        {context.repository}")
    print(f"Commit:            {context.commit or 'working tree'}")
    print(f"Views:             {', '.join(context.views)}")
    return 0


def _model_options_for_args(
    args: argparse.Namespace,
    *,
    include_wiki_environment: bool = False,
) -> dict[str, object]:
    """Resolve provider options from environment and repeatable CLI flags."""

    from .llm.options import (
        merge_model_options,
        parse_model_option_assignments,
        parse_model_options_json,
    )

    try:
        environment = parse_model_options_json(
            os.environ.get("CODENIB_DEMO_MODEL_OPTIONS"),
            source="CODENIB_DEMO_MODEL_OPTIONS",
        )
        wiki_environment = {}
        if include_wiki_environment:
            wiki_environment = parse_model_options_json(
                os.environ.get("CODENIB_DEMO_WIKI_MODEL_OPTIONS"),
                source="CODENIB_DEMO_WIKI_MODEL_OPTIONS",
            )
        command_line = parse_model_option_assignments(
            getattr(args, "model_option", None)
        )
        return merge_model_options(environment, wiki_environment, command_line)
    except ValueError as exc:
        raise CLIError(str(exc)) from exc


def _local_agent_wiki(local):
    """Load the prepared local runtime; return its bundle, model and builder."""

    from .llm.litellm_chat import LiteLLMChat
    from .llm.usage import UsageTracker
    from .web.config import load_config
    from .web.native_authority import authorize_local_manifest_vector
    from .web.repo_registry import RepoRegistry
    from .wiki.agent_wiki import AgentWiki
    from .wiki.sqlite_store import SQLiteWikiStore

    config = load_config(str(local.config_path))
    if local.runtime_env.get("CODENIB_DEMO_MODEL"):
        config.model = local.runtime_env["CODENIB_DEMO_MODEL"]
    if local.runtime_env.get("CODENIB_DEMO_API_BASE"):
        config.model_api_base = local.runtime_env["CODENIB_DEMO_API_BASE"]
    if local.runtime_env.get("CODENIB_DEMO_API_KEY"):
        config.model_api_key = local.runtime_env["CODENIB_DEMO_API_KEY"]
    if local.runtime_env.get("CODENIB_EMBEDDING_API_KEY"):
        config.embedding_api_key = local.runtime_env["CODENIB_EMBEDDING_API_KEY"]

    registry = RepoRegistry(
        config,
        native_index_authorization_resolver=authorize_local_manifest_vector,
    )
    registry.load_all()
    bundle = registry.get(local.repo_id)
    if bundle is None:
        raise CLIError(
            f"prepared repository {local.repo_id!r} was not loaded for auditing"
        )
    model = config.wiki_generation_model
    tracker = UsageTracker()
    client = LiteLLMChat(
        model=model,
        temperature=0.2,
        max_tokens=4096,
        api_base=config.wiki_generation_api_base,
        api_key=config.wiki_generation_api_key,
        extra_kwargs=config.wiki_generation_options,
        usage_tracker=tracker,
    )
    builder = AgentWiki(
        bundle,
        model,
        store=SQLiteWikiStore(local.data_dir / "wiki_cache" / "wiki.sqlite3"),
        llm=client,
        api_base=config.wiki_generation_api_base,
        api_key=config.wiki_generation_api_key,
        # The audit judges what readers get, so it runs the served reader review.
        story_review=True,
        claim_check=True,
    )
    return bundle, model, builder


def _audit_local_wiki(
    local,
    builder_parts=None,
    progress=None,
    workers: int = 1,
    *,
    rewritten_pages: int | None = None,
    total_pages: int | None = None,
) -> dict[str, object]:
    """Audit the prepared local Wiki, generating every page it still lacks."""

    from .wiki.quality import audit_wiki

    bundle, model, builder = builder_parts or _local_agent_wiki(local)
    report = audit_wiki(builder, progress=progress, workers=workers)
    result: dict[str, object] = {
        "repository": bundle.entry.repo,
        "commit": bundle.entry.base_commit,
        "model": model,
        **report,
    }
    llm = getattr(builder, "_llm", None)
    tracker = getattr(llm, "usage_tracker", None)
    if tracker is not None:
        details = [
            item for item in report.get("details") or [] if isinstance(item, dict)
        ]
        left_out = [str(item["id"]) for item in details if not item.get("ready")]
        result["usage"] = tracker.summary(
            wall_clock_seconds=report.get("wall_clock_seconds"),
            total_pages=(
                total_pages
                if total_pages is not None
                else int(report.get("expected_pages") or 0)
            ),
            rewritten_pages=(
                rewritten_pages
                if rewritten_pages is not None
                else int(report.get("generated_pages") or 0)
            ),
            left_out_pages=left_out,
        )
    return result


_DEFAULT_PAGES_WORKERS = 4


def _pages_workers(value: str) -> int:
    try:
        workers = int(value)
    except ValueError:
        workers = 0
    if not 1 <= workers <= 8:
        raise argparse.ArgumentTypeError("--workers must be a whole number from 1 to 8")
    return workers


def _short_duration(seconds: float) -> str:
    whole = max(0, round(seconds))
    if whole < 60:
        return f"{whole} s"
    minutes, rest = divmod(whole, 60)
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def _pages_progress_printer(model: str, workers: int = 1):
    """Print one flushed line per Wiki page, with an estimate of the time left.

    The estimate is the mean time a page has taken times the pages left,
    shared among the workers. Elapsed time over pages done would overstate it
    while the first pages written concurrently are still in flight.
    """

    written = {"pages": 0, "seconds": 0.0}

    def show(event: dict[str, object]) -> None:
        total = int(event.get("total") or 0)
        if event.get("event") == "outline":
            print(
                f"Outline:     {total} pages, planned in "
                f"{_short_duration(float(event.get('seconds') or 0))}; "
                f"writing them with {model}.",
                flush=True,
            )
            return
        done = int(event.get("done") or 0)
        seconds = float(event.get("seconds") or 0)
        written["pages"] += 1
        written["seconds"] += seconds
        status = "ready" if event.get("ready") else "left out"
        line = (
            f"  [{done:>{len(str(total))}}/{total}] {status:<8} "
            f"{_short_duration(seconds):>9}  "
            f"{event.get('title') or event.get('id')}"
        )
        failures = [str(item) for item in event.get("failures") or []]
        if not event.get("ready") and failures:
            line += f" ({', '.join(failures)})"
        if done < total:
            mean = written["seconds"] / written["pages"]
            left = mean * (total - done) / max(1, min(workers, total - done))
            if left >= 60:
                left = round(left / 60) * 60
            line += f"; about {_short_duration(left)} left"
        print(line, flush=True)

    return show


def _print_wiki_audit(
    report: dict[str, object], *, as_json: bool = False, verdict: bool = True
) -> None:
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return

    expected = int(report.get("expected_pages") or 0)
    print(f"Wiki quality audit: {report.get('repository') or 'repository'}")
    print(f"  Ready:      {int(report.get('ready_pages') or 0)}/{expected}")
    print(f"  Generated:  {int(report.get('generated_pages') or 0)}/{expected}")
    print(f"  Grounded:   {int(report.get('grounding_valid') or 0)}/{expected}")
    print(f"  Structured: {int(report.get('structural_valid') or 0)}/{expected}")
    print(f"  Narrative:  {int(report.get('narrative_valid') or 0)}/{expected}")
    print(f"  Fallbacks:  {int(report.get('fallbacks') or 0)}")
    for detail in report.get("details") or []:
        if not isinstance(detail, dict) or detail.get("ready"):
            continue
        failures = ", ".join(str(item) for item in detail.get("failures") or [])
        error = str(detail.get("error") or "").strip()
        suffix = f": {error}" if error else ""
        print(f"  FAIL {detail.get('id')}: {failures}{suffix}")
    if verdict:
        print("Result: PASS" if report.get("passed") else "Result: FAIL")
    usage = report.get("usage")
    if isinstance(usage, dict) and usage:
        from .llm.usage import format_usage_summary

        print(format_usage_summary(usage))


def _manifest_embedding_route(
    manifest_path: Path,
    *,
    credential_env: str | None,
) -> InferenceRoute | None:
    from .compiler.manifest import RepoManifest

    manifest = RepoManifest.load(manifest_path)
    entry = manifest.indexes.get("vector")
    if entry is None or not manifest.index_is_current("vector"):
        return None
    try:
        return resolve_embedding_artifact_route(
            entry.config,
            credential_env=credential_env,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc


def _built_views(repo_path: Path) -> Mapping[str, Any]:
    """The views this repository's index already holds."""

    from .compiler.manifest import RepoManifest

    try:
        manifest = RepoManifest.load(resolve_manifest_path(str(repo_path)))
    except Exception:  # noqa: BLE001 - no index yet, or an unreadable one
        return {}
    return getattr(manifest, "indexes", None) or {}


def _graph_is_built(repo_path: Path) -> bool:
    """Whether this repository's index already holds a symbol graph. One that
    could not be built the last time is noted there too, and is none."""

    noted = _built_views(repo_path).get("symbol_graph")
    return noted is not None and getattr(noted, "status", "") != "failed"


#: Opening a project only reads it: nothing is installed into it, and none of
#: its build scripts run. C and C++ have no graph without a build, which runs
#: in a copy.
_READ_ONLY = {
    "allow_graph_project_preparation": False,
    "allow_native_graph_build": True,
}


def _reindex_argv(
    repo_path: Path,
    views: Sequence[str],
    languages: Sequence[str],
    args: argparse.Namespace,
) -> list[str]:
    """The `codenib index` run that brings the Wiki's views up to date."""

    argv = module_command("codenib", "index", str(repo_path), "--read-only")
    for view in views:
        argv += ["--view", view]
    for language in languages:
        argv += ["--language", language]
    for flag, name in (
        ("--embedding-provider", "embedding_provider"),
        ("--embedding-model", "embedding_model"),
        ("--embedding-dimension", "embedding_dimension"),
        ("--embedding-endpoint", "embedding_endpoint"),
        ("--embedding-api-key-env", "embedding_api_key_env"),
    ):
        value = getattr(args, name, None)
        if value:
            argv += [flag, str(value)]
    return argv


def _prepare_state_folder(repo_path: Path) -> None:
    """Create the repository's ``.codenib/`` before anything reads its source.

    The served Wiki binds the repository root, directory times included, and
    refuses every source read once the root changes. Notes, tasks and
    walkthroughs live in ``.codenib/``, which the working-tree follower
    ignores; creating it later, on the first note, changed the root's time
    and left Impact, Walkthrough and citations failing until a restart.
    Writes inside an existing ``.codenib/`` do not touch the root.
    """

    try:
        (repo_path / ".codenib").mkdir(exist_ok=True)
    except OSError:
        # A read-only checkout serves the Wiki; it just cannot take notes.
        pass


def _open_wiki(args: argparse.Namespace) -> int:
    """``codenib wiki``, its API loading while the index is checked."""

    from .web.launcher import start_standby, stop_standby

    args.standby = None if args.audit or args.audit_json else start_standby()
    try:
        return _run_wiki(args)
    finally:
        stop_standby(args.standby)


def _run_wiki(args: argparse.Namespace) -> int:
    try:
        args.port, args.api_port = validate_local_wiki_ports(
            frontend_port=args.port,
            api_port=args.api_port,
            allow_any=True,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc

    repo_path = resolve_repo_path(args.repo)
    _prepare_state_folder(repo_path)
    resolved_selection = _resolve_repository_source_selection(repo_path, args)
    if args.no_index and resolved_selection.action in {"replace", "clear"}:
        raise CLIError(
            "--exclude-dir and --clear-exclude-dirs require indexing; "
            "remove --no-index"
        )
    # A repository with no code yet (only its README and design docs) still
    # gets a Wiki: its docs are the pages, and code can follow them.
    languages = _selected_languages(
        repo_path,
        args.language,
        source_selection=resolved_selection.selection,
        allow_none=True,
    )
    if args.no_index and args.preset == "auto" and not _split_values(args.view):
        views = list(_PRESET_VIEWS["fast"])
        print("Auto preset: reuse manifest capabilities")
    else:
        views = _selected_views_for_args(args)
    if not languages:
        # Nothing to build a symbol graph or embeddings from; keyword search
        # over the docs is all an index can hold.
        views = ["bm25"]
        print(
            "No source code found yet: the Wiki opens on the repository's "
            "docs. Code you add later is indexed when the Wiki restarts."
        )
    # Views the auto preset chose on its own are extras: if one cannot be
    # built here, the Wiki still opens without it. The Wiki's Map and Impact
    # read the symbol graph, so it is built by default when the graph extra
    # is installed and a detected language has a graph backend.
    optional_views: set[str] = set()
    if not args.no_index and args.preset == "auto" and not _split_values(args.view):
        if not _embedding_identity_is_configured(args):
            optional_views.update(view for view in views if view != "bm25")
        if "symbol_graph" not in views and _auto_graph_available(languages):
            views.append("symbol_graph")
            optional_views.add("symbol_graph")
            print("Auto preset: adding the symbol graph (graph extra available)")
    # The desktop app opens a project on whatever can be built. C, C++ and GPU
    # code without a compile_commands.json has no graph, and is still a project
    # to read, to change and to measure in.
    opens_anyway = os.environ.get("CODENIB_WIKI_OPEN_FIRST", "") == "1"
    if opens_anyway and not _split_values(args.view):
        optional_views.update(view for view in views if view != "bm25")
    # A first open waits only for keyword search over the docs and code. The
    # symbol graph (minutes of language-server indexing on a big repository)
    # is built in the background once the Wiki is up; Map and Impact appear
    # when it lands, without a restart.
    deferred_views: list[str] = []
    if (
        not args.no_index
        and args.preset in ("auto", "graph")
        and not _split_values(args.view)
        and "symbol_graph" in views
        and not _graph_is_built(repo_path)
    ):
        deferred_views = ["symbol_graph"]
    # The desktop app does not wait for keyword search either: a project just
    # added opens on its files and docs, and search joins them in a moment.
    search_later = (
        bool(deferred_views)
        and "bm25" in views
        and opens_anyway
        and not args.agent_wiki
        and not args.audit
        and not args.audit_json
        and "bm25" not in _built_views(repo_path)
    )
    if search_later:
        deferred_views = ["bm25", *deferred_views]
    audit = bool(args.audit or args.audit_json)
    model_options = _model_options_for_args(args)
    visual_facts_backend = _visual_facts_backend_for_args(args)
    from .llm.claude_code import DEFAULT_MODEL as CLAUDE_CODE_MODEL
    from .llm.claude_code import available as claude_code_available
    from .llm.claude_code import is_claude_code_model
    from .llm.codex_cli import DEFAULT_MODEL as CODEX_MODEL
    from .llm.codex_cli import available as codex_available
    from .llm.codex_cli import is_codex_model

    writer = getattr(args, "writer", None)
    if writer:
        if args.model or args.model_provider:
            raise CLIError("--writer chooses the model; drop --model/--model-provider")
        args.agent_wiki = True
        if writer == "codex":
            if not codex_available():
                raise CLIError(
                    "--writer codex needs Codex: install it with "
                    "`npm install -g @openai/codex` and sign in with `codex login`"
                )
            args.model = CODEX_MODEL
        else:
            if not claude_code_available():
                raise CLIError(
                    "--writer claude-code needs Claude Code: install it and sign "
                    "in with `claude auth login`"
                )
            args.model = CLAUDE_CODE_MODEL

    named_model = (
        args.model
        or os.environ.get("CODENIB_DEMO_WIKI_MODEL")
        or os.environ.get("CODENIB_DEMO_MODEL")
    )
    if args.agent_wiki and not named_model and not args.model_provider:
        # No model and no key: write the pages with the person's own Claude Code.
        if not claude_code_available():
            raise CLIError(
                "--generate needs a writing model: install Claude Code and sign "
                "in, and its pages are written on your Claude Code plan; or "
                "pass --model with --api-key-env"
            )
        args.model = CLAUDE_CODE_MODEL
    codex_pages = is_codex_model(args.model or named_model)
    # Pages written by a coding agent on this machine, on its own sign-in.
    claude_pages = is_claude_code_model(args.model or named_model) or codex_pages
    if claude_pages and (args.model_provider or args.api_base or args.api_key_env):
        raise CLIError(
            "a claude-code/ or codex/ model runs on the local agent; it takes no "
            "--model-provider, --api-base or --api-key-env"
        )
    if not claude_pages and (
        args.agent_wiki
        or audit
        or args.model
        or args.model_provider
        or args.api_base
        or args.api_key_env
        or args.model_option
    ):
        _require_modules(
            ("litellm",),
            extra="agent",
            feature="model-backed Wiki features",
        )
    model_backend = _model_backend_for_args(args, options=model_options)
    if args.model_provider and model_backend is None:
        raise CLIError("--model is required when --model-provider is selected")
    if claude_pages and model_backend is not None:
        model_backend = _ResolvedModelBackend(
            model=model_backend.model, api_base=None, api_key=None, auth_source=None
        )

    if args.no_index:
        manifest_path = resolve_manifest_path(str(repo_path))
    else:
        build_embedding_route = None
        if "vector" in views:
            build_embedding_route = _embedding_route_for_args(args)
            _check_view_dependencies(
                views,
                embedding_provider=build_embedding_route.provider,
            )
            try:
                build_embedding_route.credential()
            except ValueError as exc:
                raise CLIError(str(exc)) from exc
        else:
            _check_view_dependencies(views)

        index_kwargs = {
            "languages": languages,
            "views": [view for view in views if view not in deferred_views],
            "source_selection": resolved_selection.selection,
            "rebuild": args.rebuild,
            **_READ_ONLY,
        }
        if build_embedding_route is not None:
            index_kwargs.update(
                embedding_provider=build_embedding_route.provider,
                embedding_model=build_embedding_route.model,
                embedding_dimension=build_embedding_route.dimension,
                embedding_endpoint=build_embedding_route.endpoint,
                embedding_credential_env=build_embedding_route.credential_env,
            )
        manifest, failed = index_repository(repo_path, **index_kwargs)
        _print_index_summary(manifest, index_kwargs["views"])
        if search_later:
            print(
                "Search and the symbol graph are built in the background; "
                "the Wiki opens now."
            )
        elif deferred_views:
            print(
                "The symbol graph (Map and Impact) is built in the background; "
                "the Wiki opens now and shows them when it is ready."
            )
        skipped = [view for view in failed if view in optional_views]
        if skipped:
            # Open the Wiki without the extras rather than not at all.
            failed = [view for view in failed if view not in optional_views]
            views = [view for view in views if view not in skipped]
            labels = {
                "symbol_graph": "the symbol graph (Map and Impact)",
                "vector": "semantic search",
            }
            print(
                "The Wiki opens without "
                + " and ".join(labels.get(view, view) for view in skipped)
                + ": it could not be built here. Run `codenib doctor` for details."
            )
        if failed:
            raise CLIError(
                "the Wiki was not started because requested views failed: "
                + ", ".join(failed)
            )
        manifest_path = resolve_manifest_path(str(repo_path))

    credential_env = args.embedding_api_key_env or os.environ.get(
        "CODENIB_EMBEDDING_API_KEY_ENV"
    )
    embedding_route = _manifest_embedding_route(
        manifest_path,
        credential_env=credential_env,
    )
    if embedding_route is not None:
        if _embedding_identity_is_configured(args):
            requested_route = _embedding_route_for_args(args)
            if (
                requested_route.compatibility_fingerprint
                != embedding_route.compatibility_fingerprint
            ):
                raise CLIError(
                    "selected embedding route does not match the current vector "
                    "artifact; rebuild the vector view or remove the route override"
                )
        _check_view_dependencies(
            ["vector"],
            embedding_provider=embedding_route.provider,
        )
        try:
            embedding_route.credential()
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
    elif "vector" in views and not args.no_index:
        raise CLIError("the requested vector view is missing from the manifest")

    if args.no_index:
        dependency_views = [view for view in views if view != "vector"]
        if dependency_views:
            _check_view_dependencies(dependency_views)
        if "vector" in views and embedding_route is None:
            raise CLIError(
                "--no-index requested a vector view, but the manifest has no "
                "current vector artifact"
            )

    if visual_facts_backend is not None:
        destination, fact_count = _publish_wiki_visual_evidence(
            repo_path,
            manifest_path,
            source_selection=resolved_selection.selection,
            backend=visual_facts_backend,
        )
        print(
            "Published Wiki visual evidence: "
            f"{fact_count} artifact(s) -> {destination}"
        )

    if codex_pages and (args.agent_wiki or audit):
        print(
            f"Pages are written by your Codex ({args.model or named_model}) "
            "on this machine, on your Codex sign-in; no API key is used."
        )
    elif claude_pages and (args.agent_wiki or audit):
        print(
            f"Pages are written by your Claude Code ({args.model or named_model}) "
            "on this machine, on your Claude Code plan; no API key is used."
        )
    elif not args.agent_wiki and not audit and claude_code_available():
        print(
            "Pages are built from the code index. Add --generate to have your "
            "Claude Code write them, on your Claude Code plan."
        )

    from .web.launcher import launch_local_wiki
    from .web.local import prepare_local_wiki

    try:
        local = prepare_local_wiki(
            repo_path,
            manifest_path,
            frontend_port=args.port,
            agent_wiki=args.agent_wiki or audit,
            model=model_backend.model if model_backend else None,
            api_base=model_backend.api_base if model_backend else None,
            api_key_env=model_backend.auth_source if model_backend else None,
            model_options=model_options,
            embedding_api_key_env=(
                embedding_route.credential_env if embedding_route else None
            ),
            # Claude Code writes pages on the person's plan; have them ready
            # before they are opened instead of making each first visit wait.
            # CODENIB_WIKI_PREWARM=0 leaves pages to be written when opened.
            prewarm=bool(args.agent_wiki and claude_pages and not audit)
            and os.environ.get("CODENIB_WIKI_PREWARM", "1").strip().lower()
            not in {"0", "false", "no", "off"},
            # Follow the working tree: re-run this indexing when files change.
            reindex_argv=_reindex_argv(repo_path, views, languages, args),
            reindex_now=bool(deferred_views) and not audit,
            # Search first: the graph can take minutes more.
            reindex_first_argv=(
                _reindex_argv(
                    repo_path,
                    [view for view in views if view != "symbol_graph"],
                    languages,
                    args,
                )
                if search_later
                else ()
            ),
            # If the graph cannot be built here, keep following without it.
            reindex_fallback_argv=(
                _reindex_argv(
                    repo_path,
                    [view for view in views if view != "symbol_graph"],
                    languages,
                    args,
                )
                if deferred_views
                else ()
            ),
            # The index was just brought up to date, and the service started
            # below checks the source against it before it answers.
            check_source=audit or args.no_index,
        )
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    if audit:
        report = _audit_local_wiki(local)
        _print_wiki_audit(report, as_json=args.audit_json)
        if getattr(args, "usage_json", None) and "usage" in report:
            usage_path = Path(args.usage_json)
            usage_path.parent.mkdir(parents=True, exist_ok=True)
            usage_path.write_text(
                json.dumps(report["usage"], indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        return 0 if report.get("passed") else 1
    try:
        return launch_local_wiki(
            local,
            frontend_dir=args.frontend_dir,
            api_host=args.api_host,
            api_port=args.api_port,
            frontend_host=args.host,
            frontend_port=args.port,
            install_frontend=not args.no_install_frontend,
            open_browser=not args.no_open,
            standby=getattr(args, "standby", None),
        )
    except (OSError, RuntimeError) as exc:
        raise CLIError(str(exc)) from exc


def _check_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _require_modules(
    modules: Sequence[str],
    *,
    extra: str,
    feature: str,
) -> None:
    missing = [module for module in modules if not _check_module(module)]
    if not missing:
        return
    raise CLIError(
        f"{feature} requires the `{extra}` optional dependencies "
        f"(missing: {', '.join(missing)}). "
        f"Install them with `pip install 'codenib[{extra}]'`."
    )


def _check_view_dependencies(
    views: Sequence[str],
    *,
    embedding_provider: str = "huggingface",
) -> None:
    if "vector" in views:
        provider = normalize_provider(embedding_provider)
        embedding_module = (
            "sentence_transformers" if provider == "huggingface" else "openai"
        )
        extra = "semantic" if provider == "huggingface" else "semantic-remote"
        _require_modules(
            ("faiss", embedding_module),
            extra=extra,
            feature="the vector view",
        )
    if "symbol_graph" in views:
        _require_modules(
            ("igraph",),
            extra="graph",
            feature="the symbol graph view",
        )


def _doctor_model_config(
    args: argparse.Namespace,
) -> tuple[str, bool, str] | None:
    options = _model_options_for_args(
        args,
        include_wiki_environment=(
            not getattr(args, "model", None)
            and bool(os.environ.get("CODENIB_DEMO_WIKI_MODEL"))
        ),
    )
    try:
        backend = _model_backend_for_args(args, options=options)
    except CLIError as exc:
        model = getattr(args, "model", None) or "model"
        return ("Model configuration", False, f"{model}; {exc}")
    if backend is None:
        return None
    if not _check_module("litellm"):
        return (
            "Model configuration",
            False,
            f"{backend.model}; LiteLLM is missing",
        )
    try:
        from .llm.diagnostics import diagnose_model_backend

        report = diagnose_model_backend(
            model=backend.model,
            api_base=backend.api_base,
            api_key=backend.api_key,
            auth_source=backend.auth_source,
            options=options,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic must report, not crash
        return ("Model configuration", False, f"{backend.model}; {exc}")
    return ("Model configuration", report.configured, report.detail())


def _doctor_rows(
    args: argparse.Namespace | None = None,
) -> dict[str, list[tuple[str, bool, str]]]:
    from .web.launcher import (
        find_frontend_dir,
        is_prebuilt_frontend,
        node_runtime_status,
    )

    py_ok = sys.version_info >= (3, 11)
    frontend = find_frontend_dir()
    node_ok, node_detail = node_runtime_status()
    frontend_prebuilt = frontend is not None and is_prebuilt_frontend(frontend)
    runtime_detail = (
        "not required (prebuilt frontend)" if frontend_prebuilt else node_detail
    )
    try:
        embedding_route = _embedding_route_for_args(args or argparse.Namespace())
        try:
            embedding_route.credential()
            route_ok = True
            route_issue = ""
        except ValueError as exc:
            route_ok = False
            route_issue = str(exc)
        embedding_module = (
            "sentence_transformers"
            if embedding_route.provider == "huggingface"
            else "openai"
        )
        embedding_label = (
            "sentence-transformers"
            if embedding_route.provider == "huggingface"
            else "OpenAI SDK"
        )
        route_parts = [
            f"{embedding_route.provider}:{embedding_route.model}",
            f"dimension={embedding_route.dimension}",
        ]
        if embedding_route.endpoint:
            route_parts.append(f"endpoint={embedding_route.endpoint}")
        if embedding_route.credential_env:
            route_parts.append(f"auth={embedding_route.credential_env}")
        if route_issue:
            route_parts.append(route_issue)
        embedding_checks = [
            ("Embedding route", route_ok, "; ".join(route_parts)),
            (
                embedding_label,
                _check_module(embedding_module),
                "installed" if _check_module(embedding_module) else "missing",
            ),
            (
                "FAISS",
                _check_module("faiss"),
                "installed" if _check_module("faiss") else "missing",
            ),
        ]
    except CLIError as exc:
        embedding_checks = [
            ("Embedding route", False, str(exc)),
            (
                "FAISS",
                _check_module("faiss"),
                "installed" if _check_module("faiss") else "missing",
            ),
        ]
    rows = {
        "core": [
            ("Python >= 3.11", py_ok, sys.version.split()[0]),
            ("git", shutil.which("git") is not None, shutil.which("git") or "missing"),
            (
                "tree-sitter",
                _check_module("tree_sitter"),
                "installed" if _check_module("tree_sitter") else "missing",
            ),
            (
                "language pack",
                _check_module("tree_sitter_language_pack"),
                (
                    "installed"
                    if _check_module("tree_sitter_language_pack")
                    else "missing"
                ),
            ),
            (
                "BM25",
                _check_module("rank_bm25"),
                "installed" if _check_module("rank_bm25") else "missing",
            ),
        ],
        "wiki": [
            (
                "FastAPI",
                _check_module("fastapi"),
                "installed" if _check_module("fastapi") else "missing",
            ),
            (
                "Uvicorn",
                _check_module("uvicorn"),
                "installed" if _check_module("uvicorn") else "missing",
            ),
            (
                "Node.js",
                frontend_prebuilt or node_ok,
                runtime_detail,
            ),
            (
                "npm",
                frontend_prebuilt or shutil.which("npm") is not None,
                (
                    "not required (prebuilt frontend)"
                    if frontend_prebuilt
                    else shutil.which("npm") or "missing"
                ),
            ),
            (
                "Wiki frontend",
                frontend is not None,
                str(frontend) if frontend is not None else "missing",
            ),
        ],
        "semantic": embedding_checks,
        "graph": [
            (
                "igraph",
                _check_module("igraph"),
                "installed" if _check_module("igraph") else "missing",
            ),
            (
                "protobuf",
                _check_module("google.protobuf"),
                "installed" if _check_module("google.protobuf") else "missing",
            ),
        ],
        "agent": [
            (
                "LiteLLM",
                _check_module("litellm"),
                "installed" if _check_module("litellm") else "missing",
            ),
        ],
        "mcp": [
            (
                "MCP SDK",
                _check_module("mcp"),
                "installed" if _check_module("mcp") else "missing",
            ),
        ],
    }
    if args is not None:
        if not getattr(args, "repo", None):
            rows["graph"].append(
                (
                    "Repository toolchain",
                    True,
                    "pass a repository path for language-specific checks",
                )
            )
        model_check = _doctor_model_config(args)
        if model_check is not None:
            rows["agent"].append(model_check)
    return rows


def _model_probe_error(exc: BaseException, *, api_key: str | None) -> str:
    detail = " ".join(str(exc).split())
    detail = re.sub(r"\x1b\[[0-9;]*m", "", detail)
    if api_key:
        detail = detail.replace(api_key, "***")
    return detail[:240] or type(exc).__name__


def _probe_doctor_model(
    args: argparse.Namespace,
) -> list[tuple[str, bool, str]]:
    options = _model_options_for_args(
        args,
        include_wiki_environment=(
            not getattr(args, "model", None)
            and bool(os.environ.get("CODENIB_DEMO_WIKI_MODEL"))
        ),
    )
    try:
        backend = _model_backend_for_args(args, options=options)
    except CLIError as exc:
        detail = str(exc)
        return [
            ("Model text probe", False, detail),
            ("Model tool probe", False, "skipped: model route is invalid"),
            ("Model structured probe", False, "skipped: model route is invalid"),
        ]
    if backend is None:
        return [
            ("Model text probe", False, "set --model or CODENIB_DEMO_MODEL"),
            ("Model tool probe", False, "skipped: model is not configured"),
            ("Model structured probe", False, "skipped: model is not configured"),
        ]
    try:
        from pydantic import BaseModel

        from .llm.litellm_chat import LiteLLMChat, RetryConfig, human_message

        probe_options = dict(options)
        probe_options.setdefault("timeout", 20)
        llm = LiteLLMChat(
            model=backend.model,
            temperature=0.0,
            max_tokens=32,
            api_base=backend.api_base,
            api_key=backend.api_key,
            extra_kwargs=probe_options,
            retry=RetryConfig(max_retries=0),
        )
        response = llm.complete(
            [{"role": "user", "content": "Reply with OK."}],
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic result
        detail = _model_probe_error(exc, api_key=backend.api_key)
        return [
            ("Model text probe", False, detail),
            ("Model tool probe", False, "skipped: text completion failed"),
            ("Model structured probe", False, "skipped: text completion failed"),
        ]

    checks = [
        (
            "Model text probe",
            bool(response),
            "response received" if response else "empty response",
        )
    ]
    tool = {
        "type": "function",
        "function": {
            "name": "report_backend_ready",
            "description": "Report that function calling is available.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["ok"],
                    }
                },
                "required": ["status"],
                "additionalProperties": False,
            },
        },
    }
    try:
        tool_response = llm._call_raw(
            [
                {
                    "role": "user",
                    "content": "Call report_backend_ready with status ok.",
                }
            ],
            tools=[tool],
            tool_choice={
                "type": "function",
                "function": {"name": "report_backend_ready"},
            },
        )
        tool_calls = getattr(tool_response.choices[0].message, "tool_calls", None)
        function = getattr(tool_calls[0], "function", None) if tool_calls else None
        function_name = (
            function.get("name")
            if isinstance(function, dict)
            else getattr(function, "name", "")
        )
        tool_ok = bool(tool_calls and function_name == "report_backend_ready")
        checks.append(
            (
                "Model tool probe",
                tool_ok,
                "function call received" if tool_ok else "no function call returned",
            )
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic result
        checks.append(
            (
                "Model tool probe",
                False,
                _model_probe_error(exc, api_key=backend.api_key),
            )
        )

    class ProbeResponse(BaseModel):
        status: str

    try:
        structured = llm.with_structured_output(ProbeResponse).invoke(
            [human_message("Return status ok.")]
        )
        structured_ok = structured.status.strip().lower() == "ok"
        checks.append(
            (
                "Model structured probe",
                structured_ok,
                (
                    "schema response received"
                    if structured_ok
                    else f"unexpected status={structured.status!r}"
                ),
            )
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic result
        checks.append(
            (
                "Model structured probe",
                False,
                _model_probe_error(exc, api_key=backend.api_key),
            )
        )
    return checks


def _probe_doctor_embedding(
    args: argparse.Namespace,
) -> tuple[str, bool, str]:
    api_key = None
    store = None
    try:
        route = _embedding_route_for_args(args)
        _check_view_dependencies(["vector"], embedding_provider=route.provider)
        backend_kwargs = route.embedding_backend_kwargs()
        client_kwargs = route.client_kwargs()
        api_key = client_kwargs.get("api_key")
        if api_key is None and route.provider != "huggingface":
            api_key = os.environ.get("CODENIB_EMBEDDING_API_KEY")
            if api_key:
                client_kwargs["api_key"] = api_key
        backend_kwargs.update(client_kwargs)

        from .index.embedding.vector_store import CodeVectorStore

        store = CodeVectorStore(
            embedding_model=route.model,
            embedding_provider=route.provider,
            dimension=route.dimension,
            **backend_kwargs,
        )
        actual = store.dimension
        if actual != route.dimension:
            return (
                "Embedding probe",
                False,
                f"expected dimension {route.dimension}, received {actual}",
            )
        return (
            "Embedding probe",
            True,
            f"vector received; dimension={actual}",
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic result
        return (
            "Embedding probe",
            False,
            _model_probe_error(exc, api_key=api_key),
        )
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001 - best-effort diagnostic cleanup
                pass


def _run_doctor(args: argparse.Namespace) -> int:
    required = set(args.require or ["core"])
    rows = _doctor_rows(args)
    graph_report = None
    if args.repo:
        from .graph.setup import diagnose_graph_setup

        repo_path = resolve_repo_path(args.repo)
        resolved_selection = _resolve_repository_source_selection(repo_path, args)
        languages = _selected_languages(
            repo_path,
            args.language,
            source_selection=resolved_selection.selection,
        )
        graph_report = diagnose_graph_setup(repo_path, languages)
    if args.probe_model:
        rows["agent"].extend(_probe_doctor_model(args))
    if args.probe_embedding:
        rows["semantic"].append(_probe_doctor_embedding(args))
    failed_required = False
    print(f"CodeNib {package_version()}")
    for group, checks in rows.items():
        marker = "required" if group in required else "optional"
        print(f"\n{group} ({marker})")
        for label, ok, detail in checks:
            status = "OK" if ok else "MISSING"
            print(f"  [{status:<7}] {label}: {detail}")
            if group in required and not ok:
                failed_required = True
        if group == "graph" and graph_report is not None:
            for setup in graph_report.languages:
                if setup.state == "ready":
                    status = "OK"
                elif setup.state == "missing":
                    status = "MISSING"
                else:
                    status = "N/A"
                backend = setup.backend or "no provider"
                command = " ".join(setup.command) if setup.command else "none"
                detail = f"{backend}; command={command}"
                if setup.resolved_command:
                    detail += f"; resolved={setup.resolved_command}"
                if setup.missing:
                    detail += f"; missing={', '.join(setup.missing)}"
                if setup.note:
                    detail += f"; {setup.note}"
                print(
                    f"  [{status:<7}] {setup.display_name} ({setup.language}): "
                    f"{detail}"
                )
            if graph_report.install_hints:
                print("\n  Setup:")
                for hint in graph_report.install_hints:
                    print(f"    - {hint}")
            if group in required and not graph_report.ready:
                failed_required = True
    return 1 if failed_required else 0


def _toolchain_scopes(value: str) -> tuple[str, ...]:
    return ("graph", "lsp") if value == "all" else (value,)


def _toolchain_plan_for_args(args: argparse.Namespace):
    from .toolchains import plan_repository_toolchain

    repo_path = resolve_repo_path(args.repo)
    resolved_selection = _resolve_repository_source_selection(repo_path, args)
    languages = _selected_languages(
        repo_path,
        args.language,
        source_selection=resolved_selection.selection,
    )
    return plan_repository_toolchain(
        repo_path,
        languages,
        scopes=_toolchain_scopes(args.scope),
    )


def _print_toolchain_plan(plan) -> None:
    print(f"Repository: {plan.repository}")
    print(f"Languages:  {', '.join(plan.languages)}")
    print(f"Managed:    {plan.root}")
    print("Providers:")
    if not plan.requirements:
        print("  none")
    for requirement in plan.requirements:
        status = "OK" if requirement.ready else "MISSING"
        resolved = requirement.resolved or requirement.detail or "not found"
        print(
            f"  [{status:<7}] {requirement.display_name:<12} "
            f"{requirement.scope:<5} {requirement.executable}: {resolved}"
        )
    if plan.notes:
        print("Notes:")
        for note in plan.notes:
            print(f"  - {note}")


def _run_toolchain_status(args: argparse.Namespace) -> int:
    plan = _toolchain_plan_for_args(args)
    _print_toolchain_plan(plan)
    return 0 if plan.ready else 1


def _run_toolchain_install(args: argparse.Namespace) -> int:
    from .toolchains import install_requirements

    plan = _toolchain_plan_for_args(args)
    try:
        commands, manual = install_requirements(
            plan.missing,
            root=plan.root,
            dry_run=args.dry_run,
        )
    except RuntimeError as exc:
        raise CLIError(str(exc)) from exc

    heading = "Planned commands" if args.dry_run else "Executed commands"
    print(f"{heading}:")
    if commands:
        for command in commands:
            print(f"  {shlex.join(command)}")
    else:
        print("  none")
    if manual:
        print("Manual prerequisites:")
        for item in manual:
            print(f"  - {item}")
    if args.dry_run:
        return 0

    refreshed = _toolchain_plan_for_args(args)
    print()
    _print_toolchain_plan(refreshed)
    return 0 if refreshed.ready else 1


def _codegraph_error(exc: BaseException) -> CLIError:
    return CLIError(str(exc))


def _codegraph_spec_for_args(repo_path: Path, args: argparse.Namespace):
    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        load_codegraph_receipt,
        make_server_spec,
        resolve_codenib_command,
    )

    try:
        receipt = load_codegraph_receipt(repo_path)
        explicit = getattr(args, "server_command", None)
        requested_surface = getattr(args, "tool_surface", None)
        requested_defer = getattr(args, "defer_graph", None)
        retained_surface = receipt.server.args[-1] if receipt is not None else "full"
        retained_defer = receipt is not None and "--defer-graph" in receipt.server.args
        if receipt is not None and requested_defer not in (None, retained_defer):
            raise CodeGraphOnboardingError(
                "--defer-graph differs from the managed MCP registration; run "
                "`codenib codegraph uninstall` before changing it"
            )
        if receipt is not None and requested_surface not in (None, retained_surface):
            raise CodeGraphOnboardingError(
                "--tool-surface differs from the managed MCP registration; run "
                "`codenib codegraph uninstall` before changing it"
            )
        if receipt is not None and explicit is None:
            return receipt.server, receipt
        command, prefix = resolve_codenib_command(explicit)
        server = make_server_spec(
            repo_path,
            command=command,
            command_prefix=prefix,
            tool_surface=requested_surface or retained_surface,
            defer_graph=retained_defer if requested_defer is None else requested_defer,
        )
        if receipt is not None and receipt.server != server:
            raise CodeGraphOnboardingError(
                "--command differs from the managed MCP registration; run "
                "`codenib codegraph uninstall` before changing it"
            )
        return server, receipt
    except (CodeGraphOnboardingError, OSError) as exc:
        raise _codegraph_error(exc) from exc


def _codegraph_clients_for_init(args: argparse.Namespace) -> tuple[str, ...]:
    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        resolve_requested_clients,
    )

    try:
        return resolve_requested_clients(args.agent)
    except (CodeGraphOnboardingError, OSError) as exc:
        raise _codegraph_error(exc) from exc


def _codegraph_languages_for_init(
    repo_path: Path,
    args: argparse.Namespace,
    receipt,
    *,
    source_selection: RepositorySourceSelection = (DEFAULT_REPOSITORY_SOURCE_SELECTION),
) -> tuple[str, ...]:
    del receipt
    # An omitted --language always means auto-detect the current checkout. This
    # keeps repeated onboarding in sync when a repository adds another language.
    return tuple(
        _selected_codegraph_languages(
            repo_path,
            args.language,
            source_selection=source_selection,
        )
    )


def _codegraph_preflight_clients(
    repo_path: Path,
    clients: Sequence[str],
    server,
    receipt,
) -> dict[str, object]:
    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        inspect_client_registration,
    )

    observed = {}
    try:
        for client in clients:
            inspection = inspect_client_registration(client, server, repo_path)
            observed[client] = inspection
            managed = receipt is not None and receipt.client(client) is not None
            if inspection.exists and not managed:
                raise CodeGraphOnboardingError(
                    f"{client} already has an unmanaged MCP server named "
                    f"{server.name}; remove or rename it before continuing"
                )
            if inspection.exists and not inspection.matches:
                raise CodeGraphOnboardingError(
                    f"{client} MCP server {server.name} differs from the CodeNib "
                    "receipt; inspect it before using --force with uninstall"
                )
        return observed
    except (CodeGraphOnboardingError, OSError) as exc:
        raise _codegraph_error(exc) from exc


def _codegraph_toolchain_plan(repo_path: Path, languages: Sequence[str]):
    from .toolchains import plan_repository_toolchain

    return plan_repository_toolchain(
        repo_path,
        languages,
        scopes=("graph",),
        allow_project_preparation=False,
    )


def _codegraph_plan_detail(plan) -> str:
    details = [f"{item.display_name}: {item.executable}" for item in plan.missing]
    details.extend(note for note in plan.notes if note.startswith("MISSING:"))
    return "; ".join(details) or "unknown graph prerequisite"


def _codegraph_checkout_snapshot(repo_path: Path) -> bytes:
    from .codegraph_preparation import CodeGraphPreparationError, checkout_snapshot

    try:
        return checkout_snapshot(repo_path)
    except CodeGraphPreparationError as exc:
        raise CLIError(str(exc)) from exc


@contextmanager
def _codegraph_checkout_guard(repo_path: Path) -> Iterator[Callable[[str], None]]:
    from .codegraph_preparation import CodeGraphPreparationError, checkout_guard

    try:
        with checkout_guard(repo_path) as check_checkout:

            def check(stage: str) -> None:
                try:
                    check_checkout(stage)
                except CodeGraphPreparationError as exc:
                    raise CLIError(str(exc)) from exc

            yield check
    except CodeGraphPreparationError as exc:
        raise CLIError(str(exc)) from exc


def _run_codegraph_init(args: argparse.Namespace) -> int:
    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        configure_client_registrations,
        inspect_server_command,
    )
    from .toolchains import install_requirements

    repo_path = resolve_repo_path(args.repo)
    resolved_selection = _resolve_repository_source_selection(repo_path, args)
    server, receipt = _codegraph_spec_for_args(repo_path, args)
    try:
        server_inspection = inspect_server_command(server, repo_path)
    except CodeGraphOnboardingError as exc:
        raise _codegraph_error(exc) from exc
    if not server_inspection.ready:
        raise CLIError(
            "CodeGraph MCP command is not this CodeNib runtime: "
            + server_inspection.detail
        )
    languages = _codegraph_languages_for_init(
        repo_path,
        args,
        receipt,
        source_selection=resolved_selection.selection,
    )
    clients = _codegraph_clients_for_init(args)
    observed = _codegraph_preflight_clients(
        repo_path,
        clients,
        server,
        receipt,
    )
    defer_graph = "--defer-graph" in server.args
    views = ("bm25",) if defer_graph else ("bm25", "symbol_graph")
    with _codegraph_checkout_guard(repo_path) as check_checkout:
        plan = None if defer_graph else _codegraph_toolchain_plan(repo_path, languages)

        if args.dry_run:
            try:
                commands, manual = install_requirements(
                    plan.missing if plan is not None else (),
                    root=plan.root if plan is not None else None,
                    dry_run=True,
                )
            except RuntimeError as exc:
                raise CLIError(str(exc)) from exc
            print(f"Repository: {repo_path}")
            print(f"Languages:  {', '.join(languages)}")
            print(
                "Source selection: "
                f"{resolved_selection.action} "
                f"({_source_selection_display(resolved_selection.selection)})"
            )
            print("Planned CodeGraph actions:")
            for command in commands:
                print(f"  toolchain: {shlex.join(command)}")
            for item in manual:
                print(f"  prerequisite: {item}")
            project_blockers = [
                note.removeprefix("MISSING: ")
                for note in (plan.notes if plan is not None else ())
                if note.startswith("MISSING:")
            ]
            for blocker in project_blockers:
                print(f"  prerequisite: {blocker}")
            print("  index: " + ", ".join(views))
            if defer_graph:
                print("  graph: prepare providers and index on the first graph query")
            for client in clients:
                action = "reuse" if observed[client].matches else "add"
                print(f"  {client}: {action} {server.name}")
            ready_after_install = not manual and not project_blockers
            print(
                "Readiness:  "
                + (
                    "ready after planned tool install"
                    if ready_after_install
                    else "blocked"
                )
            )
            check_checkout("planning")
            print("Dry run complete; no tools, indexes, receipts, or clients changed.")
            return 0 if ready_after_install else 1

        _require_modules(
            ("igraph", "google.protobuf", "mcp"),
            extra="graph,mcp",
            feature="CodeGraph agent onboarding",
        )
        if plan is not None and plan.missing:
            try:
                commands, manual = install_requirements(plan.missing, root=plan.root)
            except RuntimeError as exc:
                raise CLIError(str(exc)) from exc
            if commands:
                print("Installed graph tools:")
                for command in commands:
                    print(f"  {shlex.join(command)}")
            if manual:
                raise CLIError(
                    "CodeGraph needs manual prerequisites: " + "; ".join(manual)
                )
            plan = _codegraph_toolchain_plan(repo_path, languages)
        if plan is not None and not plan.ready:
            raise CLIError(
                "CodeGraph toolchain is not ready: " + _codegraph_plan_detail(plan)
            )
        check_checkout("toolchain setup")

        _check_view_dependencies(views)
        try:
            manifest, failed = index_repository(
                repo_path,
                languages=languages,
                views=views,
                source_selection=resolved_selection.selection,
                rebuild=args.rebuild,
                allow_graph_project_preparation=False,
                allow_partial_graph_languages=False,
                language_selection="explicit" if args.language else "auto",
            )
        except (OSError, RuntimeError, ValueError) as exc:
            check_checkout("indexing")
            raise CLIError(str(exc)) from exc
        check_checkout("indexing")
        _print_index_summary(manifest, views)
        if failed:
            raise CLIError("CodeGraph indexing failed for: " + ", ".join(failed))

        try:
            configure_client_registrations(repo_path, clients, server, receipt)
        except (CodeGraphOnboardingError, OSError) as exc:
            check_checkout("agent registration")
            raise _codegraph_error(exc) from exc
        check_checkout("agent registration")

        if defer_graph:
            print("\nCodeGraph retrieval is ready; graph preparation is on demand.")
        else:
            print("\nCodeGraph is ready for coding agents.")
        print(f"MCP server: {server.name}")
        print(f"Clients:    {', '.join(clients)}")
        print(f"Tools:      {server.args[-1]}")
        print("Excluded:   " + _source_selection_display(resolved_selection.selection))
        print(f"Status:     codenib codegraph status {shlex.quote(str(repo_path))}")
        if server.args[-1] == "explore":
            print("Try asking your agent to use explore_context before editing.")
        else:
            print(
                "Try asking your agent to use explore_context before editing and "
                "dependency_subgraph for impact analysis."
            )
        return 0


def _run_grep_init(args: argparse.Namespace) -> int:
    from . import codegraph_onboarding as onboarding
    from . import openrouter_auth as auth

    repo = resolve_repo_path(args.repo).resolve()
    route = "grep-jev"
    try:
        receipt = onboarding.load_codegraph_receipt(repo, retrieval_route=route)
        if receipt is not None and args.server_command is None:
            server = receipt.server
        else:
            command, prefix = onboarding.resolve_codenib_command(args.server_command)
            server = onboarding.make_server_spec(
                repo, command=command, command_prefix=prefix, retrieval_route=route
            )
        if receipt is not None and receipt.server != server:
            raise CLIError(
                "MCP command changed; run `codenib uninstall` before replacing it"
            )
        inspection = onboarding.inspect_server_command(server, repo)
        if not inspection.ready:
            raise CLIError("grep/Jev MCP runtime is unavailable: " + inspection.detail)
        clients = onboarding.resolve_requested_clients(args.agent)
        observed = _codegraph_preflight_clients(repo, clients, server, receipt)
        if args.dry_run:
            print(f"Repository: {repo}")
            print(f"MCP server: {server.name}")
            for client in clients:
                action = "reuse" if observed[client].matches else "register"
                print(f"{client}: would {action} grep → Jev")
            print("Dry run complete; authorization and registration were not started.")
            return 0

        print(
            "grep → Jev uses your OpenRouter account. Queries, directory names "
            "and selected source snippets go to its model providers."
        )
        key, source = auth.credential()
        if key is None:
            if not sys.stdin.isatty():
                raise CLIError(
                    "Run `codenib auth login` in a terminal, or set "
                    "OPENROUTER_API_KEY before initialization"
                )
            _run_auth(
                argparse.Namespace(
                    auth_command="login",
                    store=args.store,
                    headless=args.headless,
                    import_key=False,
                    timeout=300.0,
                )
            )
            key, source = auth.credential()
            if key is None:
                raise CLIError("OpenRouter authorization did not save a credential")
        else:
            info = auth.key_info(key)
            if info.get("limit") is None:
                print("Set an OpenRouter credit limit at " + auth.settings_url(key))
        # Consent may take minutes. Reconciliation reloads ownership under the
        # shared registration lock before touching native client configuration.
        onboarding.configure_client_registrations(repo, clients, server, receipt)
    except (
        onboarding.CodeGraphOnboardingError,
        auth.OpenRouterAuthError,
        OSError,
    ) as exc:
        raise CLIError(str(exc)) from exc
    print(f"\ngrep → Jev is connected: {', '.join(clients)}")
    print(f"MCP server: {server.name}")
    print(f"OpenRouter: {source} credential verified")
    if source == "environment":
        print(
            "Launch your agent from this environment, or run `codenib auth login` "
            "to save a credential for other launches."
        )
    print("Restart an already-running agent to load its new MCP registration.")
    print("Ask it to use explore_context to find source for your repository question.")
    print("Model calls start with queries; each reads the current checkout.")
    print(f"Status: codenib status {shlex.quote(str(repo))}")
    return 0


def _run_grep_status(args: argparse.Namespace) -> int:
    from . import codegraph_onboarding as onboarding
    from . import openrouter_auth as auth

    repo = resolve_repo_path(args.repo).resolve()
    report: dict[str, object] = {
        "repository": str(repo),
        "retrieval_route": "grep-jev",
        "ready": False,
        "provider_verified": False,
        "credential_source": "none",
        "clients": [],
    }
    try:
        key, source = auth.credential()
        report["credential_present"] = key is not None
        report["credential_source"] = source
        receipt = onboarding.load_codegraph_receipt(repo, retrieval_route="grep-jev")
        if receipt is not None:
            report["server"] = {
                "name": receipt.server.name,
                "command": receipt.server.command,
                "args": list(receipt.server.args),
            }
            runtime = onboarding.inspect_server_command(receipt.server, repo)
            report["runtime_ready"] = runtime.ready
            report["runtime_detail"] = runtime.detail
            clients = []
            for managed in receipt.clients:
                entry = {"name": managed.name, "state": managed.state, "matches": False}
                try:
                    observed = onboarding.inspect_client_registration(
                        managed.name, receipt.server, repo
                    )
                    entry.update(matches=observed.matches, detail=observed.detail)
                except (onboarding.CodeGraphOnboardingError, OSError) as exc:
                    entry.update(detail=str(exc), error=str(exc))
                clients.append(entry)
            report["clients"] = clients
            report["ready"] = bool(
                runtime.ready
                and key is not None
                and clients
                and all(c["matches"] and c["state"] == "configured" for c in clients)
            )
    except (
        onboarding.CodeGraphOnboardingError,
        auth.OpenRouterAuthError,
        OSError,
    ) as exc:
        report["error"] = str(exc)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"grep → Jev: {'READY' if report['ready'] else 'NOT READY'}")
        print(f"Repository: {repo}")
        print(f"Credential: {report['credential_source']} (provider not contacted)")
        for client in report["clients"]:
            print(f"{client['name']}: {client['detail']}")
        if report.get("error"):
            print(report["error"])
        if not report["ready"]:
            print("Run `codenib init` to connect this repository.")
    return 0 if report["ready"] else 1


def _codegraph_index_report(repo_path: Path) -> dict[str, object]:
    from .compiler.artifact_fingerprints import bm25_artifact_files_match
    from .compiler.checkout_identity import validate_checkout_identity
    from .compiler.graph_artifact import authenticated_graph_artifact_matches
    from .compiler.manifest import MANIFEST_FILENAME, RepoManifest
    from .paths import repo_index_dir

    manifest_path = repo_index_dir(repo_path) / MANIFEST_FILENAME
    report: dict[str, object] = {
        "manifest": str(manifest_path),
        "manifest_present": False,
        "manifest_version": None,
        "bm25": False,
        "bm25_manifest_current": False,
        "bm25_artifact_matches": False,
        "symbol_graph": False,
        "symbol_graph_manifest_current": False,
        "symbol_graph_artifact_matches": False,
        "symbol_graph_complete": False,
        "source_matches": False,
        "source_selection": {
            "recorded": False,
            "exclude_subtrees": [],
            "digest": None,
        },
        "languages": [],
        "detail": "manifest not found",
    }
    try:
        manifest = RepoManifest.load(manifest_path)
        report["manifest_present"] = True
        report["manifest_version"] = manifest.version
        report["languages"] = list(manifest.languages)
        if manifest.source_selection is not None:
            report["source_selection"] = {
                "recorded": True,
                "exclude_subtrees": list(manifest.source_selection.exclude_subtrees),
                "digest": manifest.source_selection_digest,
            }
        bm25_entry = manifest.indexes.get("bm25")
        graph_entry = manifest.indexes.get("symbol_graph")
        report["bm25_manifest_current"] = manifest.index_is_current("bm25")
        report["symbol_graph_manifest_current"] = manifest.index_is_current(
            "symbol_graph"
        )
        if report["bm25_manifest_current"] and bm25_entry is not None:
            report["bm25_artifact_matches"] = bm25_artifact_files_match(
                bm25_entry.path,
                expected_fingerprints=bm25_entry.config.get(
                    "artifact_file_fingerprints"
                ),
            )
        if report["symbol_graph_manifest_current"] and graph_entry is not None:
            report["symbol_graph_artifact_matches"] = (
                authenticated_graph_artifact_matches(graph_entry)
            )
        report["bm25"] = bool(
            report["bm25_manifest_current"] and report["bm25_artifact_matches"]
        )
        report["symbol_graph"] = bool(
            report["symbol_graph_manifest_current"]
            and report["symbol_graph_artifact_matches"]
        )
        report["symbol_graph_complete"] = bool(
            report["symbol_graph"]
            and graph_entry is not None
            and graph_entry.config.get("allow_partial_languages") is False
            and graph_entry.config.get("allow_partial_index") is False
        )
        validate_checkout_identity(
            repo_path,
            manifest,
            artifact_root=manifest_path.parent,
        )
        report["source_matches"] = True
        blockers: list[str] = []
        if manifest.source_selection is None:
            blockers.append(
                "manifest has no repository source-selection contract; "
                "run codegraph init to migrate it"
            )
        if not report["bm25_manifest_current"]:
            blockers.append("bm25 manifest entry is missing, failed, or stale")
        elif not report["bm25_artifact_matches"]:
            blockers.append(
                "bm25 artifact is missing or does not match its fingerprint"
            )
        if not report["symbol_graph_manifest_current"]:
            blockers.append("symbol_graph manifest entry is missing, failed, or stale")
        elif not report["symbol_graph_artifact_matches"]:
            blockers.append(
                "symbol_graph artifact is missing or does not match its fingerprint"
            )
        elif not report["symbol_graph_complete"]:
            blockers.append("symbol_graph was built with partial-language admission")
        report["detail"] = "; ".join(blockers) or "current"
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        report["detail"] = " ".join(str(exc).split())[:400]
    report["ready"] = bool(
        report["bm25"]
        and report["symbol_graph_complete"]
        and report["source_matches"]
        and report["source_selection"]["recorded"]
    )
    return report


def _codegraph_toolchain_report(
    repo_path: Path,
    languages: Sequence[str] | None = None,
) -> dict[str, object]:
    try:
        selected = tuple(languages or _selected_codegraph_languages(repo_path, ()))
        plan = _codegraph_toolchain_plan(repo_path, selected)
        return {
            "ready": plan.ready,
            "languages": list(selected),
            "missing": [item.executable for item in plan.missing],
            "notes": list(plan.notes),
        }
    except (CLIError, OSError, RuntimeError, ValueError) as exc:
        return {
            "ready": False,
            "languages": [],
            "missing": [],
            "notes": [" ".join(str(exc).split())[:400]],
        }


def _codegraph_status_report(repo_path: Path) -> dict[str, object]:
    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        codegraph_receipt_path,
        inspect_client_registration,
        inspect_server_command,
        load_codegraph_receipt,
    )

    index = _codegraph_index_report(repo_path)
    toolchain = _codegraph_toolchain_report(
        repo_path,
        index.get("languages") or None,
    )
    try:
        receipt = load_codegraph_receipt(repo_path)
    except CodeGraphOnboardingError as exc:
        return {
            "repository": str(repo_path),
            "ready": False,
            "index": index,
            "toolchain": toolchain,
            "server": None,
            "server_command": {
                "ready": False,
                "detail": "integration receipt is invalid",
            },
            "clients": [],
            "receipt_error": str(exc),
        }
    clients: list[dict[str, object]] = []
    server_command = {"ready": False, "detail": "receipt not found"}
    if receipt is not None:
        try:
            inspection = inspect_server_command(receipt.server, repo_path)
            server_command = {
                "ready": inspection.ready,
                "detail": inspection.detail,
            }
        except CodeGraphOnboardingError as exc:
            server_command = {"ready": False, "detail": str(exc)}
        for managed in receipt.clients:
            try:
                inspection = inspect_client_registration(
                    managed.name,
                    receipt.server,
                    repo_path,
                )
                clients.append(
                    {
                        "name": managed.name,
                        "scope": managed.scope,
                        "receipt_state": managed.state,
                        "installed": inspection.installed,
                        "configured": inspection.exists,
                        "matches": inspection.matches,
                        "detail": inspection.detail,
                    }
                )
            except CodeGraphOnboardingError as exc:
                clients.append(
                    {
                        "name": managed.name,
                        "scope": managed.scope,
                        "receipt_state": managed.state,
                        "installed": True,
                        "configured": False,
                        "matches": False,
                        "detail": str(exc),
                    }
                )
    clients_ready = bool(clients) and all(
        item["receipt_state"] == "configured" and item["matches"] for item in clients
    )
    server = (
        {
            "name": receipt.server.name,
            "command": receipt.server.command,
            "args": list(receipt.server.args),
        }
        if receipt is not None
        else None
    )
    ready = bool(
        index["ready"]
        and toolchain["ready"]
        and server_command["ready"]
        and clients_ready
    )
    retrieval_ready = bool(
        index.get("bm25")
        and index.get("source_matches")
        and index.get("source_selection", {}).get("recorded")
        and server_command["ready"]
        and clients_ready
    )
    return {
        "repository": str(repo_path),
        "ready": ready,
        "retrieval_ready": retrieval_ready,
        "graph_preparation": (
            "on-demand"
            if receipt is not None and "--defer-graph" in receipt.server.args
            else "prebuilt"
        ),
        "index": index,
        "toolchain": toolchain,
        "server_command": server_command,
        "server": server,
        "clients": clients,
        "receipt": (
            str(codegraph_receipt_path(repo_path)) if receipt is not None else None
        ),
    }


def _run_codegraph_status(args: argparse.Namespace) -> int:
    repo_path = resolve_repo_path(args.repo)
    report = _codegraph_status_report(repo_path)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ready"] else 1

    print(f"CodeGraph:  {'READY' if report['ready'] else 'NOT READY'}")
    print(f"Repository: {report['repository']}")
    if report.get("graph_preparation") == "on-demand":
        print(
            "Retrieval:  "
            + ("READY" if report["retrieval_ready"] else "NOT READY")
            + "; graph preparation is on demand"
        )
    index = report["index"]
    print(
        "Index:      "
        + (
            "bm25 + symbol_graph are current"
            if index["ready"]
            else str(index["detail"])
        )
    )
    source_selection = index.get(
        "source_selection",
        {"recorded": False, "exclude_subtrees": [], "digest": None},
    )
    if source_selection["recorded"]:
        print(
            "Excluded:   " + (", ".join(source_selection["exclude_subtrees"]) or "none")
        )
    elif index.get("manifest_present"):
        print("Excluded:   unrecorded legacy policy")
    else:
        print("Excluded:   unrecorded (manifest missing)")
    toolchain = report["toolchain"]
    toolchain_detail = "ready"
    if not toolchain["ready"]:
        parts = [*toolchain["missing"], *toolchain["notes"]]
        toolchain_detail = "; ".join(parts) or "not ready"
    print("Toolchain:  " + toolchain_detail)
    server_command = report["server_command"]
    print(
        "MCP command: "
        + ("ready" if server_command["ready"] else str(server_command["detail"]))
    )
    if not report["clients"]:
        print("Clients:    no managed Codex or Claude Code registration")
    for client in report["clients"]:
        marker = "OK" if client["matches"] else "MISSING"
        print(
            f"  [{marker:<7}] {client['name']}: {client['detail']} "
            f"({client['scope']})"
        )
    return 0 if report["ready"] else 1


def _selected_uninstall_clients(
    values: Sequence[str] | None,
    receipt,
) -> tuple[str, ...]:
    from .codegraph_onboarding import CODEGRAPH_CLIENTS

    requested = tuple(values or ("all",))
    unknown = sorted(set(requested) - {"all", *CODEGRAPH_CLIENTS})
    if unknown:
        raise CLIError(f"unsupported agent client: {', '.join(unknown)}")
    if "all" in requested and len(requested) != 1:
        raise CLIError("--agent all cannot be combined with another client")
    if requested == ("all",):
        return tuple(item.name for item in receipt.clients)
    return tuple(name for name in CODEGRAPH_CLIENTS if name in requested)


def _run_codegraph_uninstall(args: argparse.Namespace) -> int:
    from contextlib import nullcontext

    from .codegraph_onboarding import (
        CodeGraphOnboardingError,
        inspect_client_registration,
        load_codegraph_receipt,
        registration_lock,
        remove_client_registration,
        remove_codegraph_receipt,
        write_codegraph_receipt,
    )

    repo_path = resolve_repo_path(args.repo).resolve()
    route = getattr(args, "retrieval_route", "indexed")
    label = "CodeGraph" if route == "indexed" else "grep/Jev"
    try:
        with (
            nullcontext()
            if args.dry_run
            else registration_lock(repo_path, retrieval_route=route)
        ):
            receipt = load_codegraph_receipt(
                repo_path, **({"retrieval_route": route} if route != "indexed" else {})
            )
            if receipt is None:
                print(f"No CodeNib-managed {label} agent registration was found.")
                return 0
            selected = _selected_uninstall_clients(args.agent, receipt)
            for client in selected:
                managed = receipt.client(client)
                if managed is None:
                    print(f"{client}: not managed for this repository")
                    continue
                inspection = inspect_client_registration(
                    client,
                    receipt.server,
                    repo_path,
                )
                if not inspection.installed:
                    raise CodeGraphOnboardingError(
                        f"cannot safely remove {client}: client command not found"
                    )
                if inspection.exists and not inspection.matches and not args.force:
                    raise CodeGraphOnboardingError(
                        f"refusing to remove drifted {client} registration "
                        f"{receipt.server.name}; inspect it or repeat with --force"
                    )
                if args.dry_run:
                    action = "remove" if inspection.exists else "reconcile missing"
                    print(f"{client}: would {action} {receipt.server.name}")
                    continue
                if inspection.exists:
                    remove_client_registration(
                        client,
                        receipt.server,
                        repo_path,
                    )
                    after = inspect_client_registration(
                        client,
                        receipt.server,
                        repo_path,
                    )
                    if after.exists:
                        raise CodeGraphOnboardingError(
                            f"{client} still reports MCP server {receipt.server.name}"
                        )
                receipt = receipt.without_client(client)
                if receipt.clients:
                    write_codegraph_receipt(receipt)
                else:
                    remove_codegraph_receipt(receipt)
                print(f"{client}: removed {receipt.server.name}")
            if args.dry_run:
                print("Dry run complete; no client configuration or receipt changed.")
            elif route == "grep-jev":
                print(
                    "Selected registrations removed; source and OpenRouter credentials "
                    "were preserved."
                )
            elif receipt.clients:
                print("CodeGraph indexes were preserved for the remaining clients.")
            else:
                print("Agent registrations removed; CodeGraph indexes were preserved.")
            return 0
    except (CodeGraphOnboardingError, OSError) as exc:
        raise _codegraph_error(exc) from exc


def _load_checkable_symbol_graph(repo_path: Path):
    """Load the symbol graph only when it is current and no language failed.

    A check over a stale or partial graph could pass paths it cannot see.
    """

    from .compiler.graph_artifact import load_authenticated_graph_artifact
    from .compiler.manifest import MANIFEST_FILENAME, RepoManifest
    from .paths import repo_index_dir

    index = _codegraph_index_report(repo_path)
    rebuild = f"run `codenib index {shlex.quote(str(repo_path))} --preset graph`"
    if not (index["symbol_graph"] and index["source_matches"]):
        raise CLIError(
            f"the symbol graph does not match this checkout ({index['detail']}); "
            f"{rebuild}"
        )
    manifest = RepoManifest.load(repo_index_dir(repo_path) / MANIFEST_FILENAME)
    entry = manifest.indexes["symbol_graph"]
    failed = entry.config.get("failed_languages") or {}
    reports = entry.config.get("index_generation_reports") or {}
    incomplete = any(
        report.get("partial") is True or report.get("complete") is False
        for report in reports.values()
        if isinstance(report, dict)
    )
    if (
        entry.config.get("partial") is not False
        or entry.config.get("partial_index")
        or failed
        or incomplete
    ):
        detail = ", ".join(sorted(failed)) or "partial graph"
        raise CLIError(f"the symbol graph is incomplete ({detail}); {rebuild}")
    try:
        graph = load_authenticated_graph_artifact(entry)
    except (OSError, ValueError, RuntimeError) as exc:
        raise CLIError(f"cannot load the symbol graph: {exc}") from exc
    return graph, list(entry.config.get("languages") or [])


def _changed_lines_since(repo_path: Path, base: str) -> dict[str, set[int]]:
    import subprocess

    from .graph.path_checks import parse_changed_lines

    def git(*arguments: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(repo_path), *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            detail = " ".join(completed.stderr.split())[:400]
            raise CLIError(f"git {arguments[0]} failed: {detail}")
        return completed.stdout

    commit = git("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}")
    merge_base = git("merge-base", commit.strip(), "HEAD").strip()
    # Against the working tree, so an agent's uncommitted edit counts as changed.
    diff = git(
        "diff",
        "--unified=0",
        "--no-color",
        "--no-ext-diff",
        "--find-renames",
        merge_base,
        "--",
    )
    changed = parse_changed_lines(diff)
    for path in git("ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if path:
            try:
                count = len((repo_path / path).read_bytes().splitlines())
            except OSError:
                continue
            changed[path] = set(range(1, max(count, 1) + 1))
    return changed


def _run_codegraph_check(args: argparse.Namespace) -> int:
    from .graph.path_checks import PathRuleError, check_paths, load_rules

    repo_path = resolve_repo_path(args.repo)
    rules_path = (
        Path(args.rules) if args.rules else repo_path / ".codenib" / "checks.yaml"
    )
    try:
        rules = load_rules(rules_path)
        graph, languages = _load_checkable_symbol_graph(repo_path)
        changed = _changed_lines_since(repo_path, args.base) if args.base else None
        report = check_paths(graph, rules, repo_path, changed)
    except PathRuleError as exc:
        raise CLIError(str(exc)) from exc
    data = report.to_dict()
    data.update(
        repository=str(repo_path),
        rules_file=str(rules_path),
        base=args.base,
        graph_languages=languages,
    )
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        _print_path_check(data)
    return 0 if report.passed else 1


def _print_path_check(data: dict) -> None:
    def short(name: str) -> str:
        return name.rsplit(":", 1)[-1]

    status = "PASS" if data["passed"] else f"FAIL ({data['violations']} violations)"
    scope = f" since {data['base']}" if data["base"] else ""
    print(f"Path rules{scope}: {status}")
    for rule in data["rules"]:
        print(f"{'PASS' if rule['passed'] else 'FAIL'} {rule['id']}: {rule['message']}")
        for item in rule["violations"]:
            where = f"{item['file']}:{item['line']}" if item["file"] else "?"
            note = "" if item["resolved"] else "  [unresolved call, matched by name]"
            print(f"  {where}  {short(item['caller'])} calls {short(item['to'])}{note}")
            hops = [short(item["path"][0]["name"])]
            for hop in item["path"][1:]:
                arrow = "->" if hop["resolved"] else "~>"
                hops.append(f"{arrow} {short(hop['name'])}")
            print("      " + " ".join(hops))
        if rule["unchanged_violations"]:
            print(f"  ({rule['unchanged_violations']} unchanged violations not shown)")
    coverage = data["coverage"]
    print(
        f"Coverage: graph of {', '.join(data['graph_languages']) or 'no languages'}; "
        f"{coverage.get('python_files_scanned', 0)} Python files checked for "
        "unresolved calls; "
        f"{coverage.get('files_without_fallback', 0)} other files use resolved "
        "references only."
    )


def _add_embedding_route_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--embedding-provider",
        help="embedding backend: huggingface or openai",
    )
    parser.add_argument(
        "--embedding-model",
        help="embedding model id exposed by the selected backend",
    )
    parser.add_argument(
        "--embedding-dimension",
        type=int,
        help="vector width produced by the embedding model",
    )
    parser.add_argument(
        "--embedding-endpoint",
        "--embedding-base-url",
        dest="embedding_endpoint",
        help="API base for a BYO OpenAI-compatible embedding service",
    )
    parser.add_argument(
        "--embedding-api-key-env",
        help="environment variable containing the embedding API key",
    )


def _add_source_selection_arguments(
    parser: argparse.ArgumentParser,
    *,
    persisted: bool = True,
) -> None:
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--exclude-dir",
        action="append",
        default=None,
        metavar="PATH",
        help=(
            (
                "replace persisted custom exclusions with this exact "
                if persisted
                else "exclude this exact "
            )
            + "repository-relative subtree; repeat for multiple paths"
        ),
    )
    selection.add_argument(
        "--clear-exclude-dirs",
        action="store_true",
        help=(
            "clear persisted custom subtree exclusions"
            if persisted
            else "use no custom subtree exclusions"
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codenib",
        description="Build and serve repository context for coding agents.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {package_version()}",
    )
    parser.add_argument(
        "--api-level",
        action="version",
        version=str(API_LEVEL),
        help="print the API level the desktop app checks on a host, and exit",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    index_parser = subparsers.add_parser(
        "index",
        help="build or update repository indexes",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    index_parser.add_argument("repo", nargs="?", default=".")
    index_parser.add_argument("--preset", choices=_PRESET_CHOICES, default="auto")
    index_parser.add_argument(
        "--language",
        action="append",
        default=[],
        help="source language; repeat or use a comma-separated list",
    )
    index_parser.add_argument(
        "--view",
        action="append",
        default=[],
        help="view override; repeat or use a comma-separated list",
    )
    index_parser.add_argument(
        "--rebuild",
        action="store_true",
        help="force a clean rebuild even when an existing view is current",
    )
    index_parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "build the symbol graph without installing the project's packages "
            "or running its build scripts; C and C++ are built in a copy"
        ),
    )
    _add_source_selection_arguments(index_parser)
    _add_embedding_route_arguments(index_parser)
    index_parser.set_defaults(handler=_run_index)

    wiki_parser = subparsers.add_parser(
        "wiki",
        help="index a repository and open its local Wiki",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    wiki_parser.add_argument("repo", nargs="?", default=".")
    wiki_parser.add_argument("--preset", choices=_PRESET_CHOICES, default="auto")
    wiki_parser.add_argument("--language", action="append", default=[])
    wiki_parser.add_argument("--view", action="append", default=[])
    wiki_parser.add_argument(
        "--rebuild",
        action="store_true",
        help="force a clean rebuild even when an existing view is current",
    )
    _add_source_selection_arguments(wiki_parser)
    _add_embedding_route_arguments(wiki_parser)
    wiki_parser.add_argument(
        "--no-index",
        action="store_true",
        help="reuse an existing manifest without updating it",
    )
    wiki_parser.add_argument(
        "--generate",
        "--agent-wiki",
        dest="agent_wiki",
        action="store_true",
        help="generate conceptual, source-grounded pages with the configured LLM",
    )
    wiki_parser.add_argument(
        "--writer",
        choices=("claude-code", "codex"),
        help=(
            "write the pages with this local coding agent, on its own sign-in "
            "and no API key; implies --generate"
        ),
    )
    wiki_parser.add_argument(
        "--model",
        help="LiteLLM model string used for Wiki generation and Ask",
    )
    wiki_parser.add_argument(
        "--model-provider",
        help="canonicalize the model through openai or another LiteLLM provider",
    )
    wiki_parser.add_argument(
        "--api-base",
        help="optional OpenAI-compatible API base for the configured model",
    )
    wiki_parser.add_argument(
        "--api-key-env",
        help="name of the environment variable containing the model API key",
    )
    wiki_parser.add_argument(
        "--model-option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help=(
            "provider-specific LiteLLM option; repeat as needed and use dotted "
            "keys for nested values"
        ),
    )
    wiki_parser.add_argument(
        "--visual-facts-model",
        help=(
            "VLM model for extracting facts from repository-owned images; "
            "enables visual evidence publication"
        ),
    )
    wiki_parser.add_argument(
        "--visual-facts-api-base",
        help="OpenAI-compatible chat-completions base URL for the visual-facts VLM",
    )
    wiki_parser.add_argument(
        "--visual-facts-api-key-env",
        help="environment variable containing the visual-facts VLM API key",
    )
    wiki_parser.add_argument(
        "--visual-facts-provider",
        default="openai-compatible",
        help="provenance label saved with extracted visual facts",
    )
    wiki_parser.add_argument(
        "--visual-facts-timeout",
        type=float,
        default=120.0,
        help="per-artifact VLM request timeout in seconds",
    )
    wiki_parser.add_argument(
        "--visual-facts-max-artifacts",
        type=int,
        default=16,
        help=(
            "maximum repository-owned visual artifacts to inspect in one Wiki "
            "run; lower this to bound hosted VLM usage"
        ),
    )
    wiki_parser.add_argument("--host", default="127.0.0.1")
    wiki_parser.add_argument(
        "--port",
        type=argparse_tcp_port_or_any,
        default=3000,
        help="port for the Wiki in the browser; 0 picks a free one",
    )
    wiki_parser.add_argument("--api-host", default="127.0.0.1")
    wiki_parser.add_argument(
        "--api-port",
        type=argparse_tcp_port_or_any,
        default=8000,
        help=(
            "port for the Wiki's API; 0 picks a free one and prints it as "
            "'CodeNib API is ready: <address>'"
        ),
    )
    wiki_parser.add_argument(
        "--frontend-dir",
        help="path to a prebuilt CodeNib frontend or web source checkout",
    )
    wiki_parser.add_argument("--no-open", action="store_true")
    wiki_parser.add_argument(
        "--no-install-frontend",
        action="store_true",
        help="do not install missing dependencies for a source frontend",
    )
    wiki_parser.add_argument(
        "--audit",
        action="store_true",
        help=(
            "generate every page, run deterministic publication-quality gates, "
            "and exit without starting the frontend"
        ),
    )
    wiki_parser.add_argument(
        "--audit-json",
        action="store_true",
        help="run the Wiki audit and print its complete JSON report",
    )
    wiki_parser.add_argument(
        "--usage-json",
        help="path to write the usage summary JSON",
    )
    wiki_parser.set_defaults(handler=_open_wiki)

    export_parser = subparsers.add_parser(
        "export",
        help="export a repository Wiki for static hosting or as OKF Markdown",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    export_parser.add_argument("repo", nargs="?", help="repository path; defaults to .")
    export_parser.add_argument(
        "--format",
        choices=("static", "okf"),
        default="static",
        help="output format; okf requires precomputed cached Wiki pages",
    )
    export_parser.add_argument(
        "--agent-dir",
        help=(
            "with --format okf, write a managed AGENTS.md pointer and update "
            "an existing CLAUDE.md in this directory"
        ),
    )
    export_parser.add_argument(
        "--wiki-config",
        help="export precomputed story pages from this Wiki config without model calls",
    )
    export_parser.add_argument(
        "--wiki-repo",
        help="repository id in the configured Wiki registry; requires --wiki-config",
    )
    export_parser.add_argument(
        "--output",
        help="output directory; defaults beside the repository manifest",
    )
    export_parser.add_argument(
        "--base-path",
        default="/",
        help="URL path where the static site will be mounted",
    )
    export_parser.add_argument(
        "--site-url",
        help=(
            "public URL of the export root, such as https://owner.github.io/repo; "
            "adds canonical links and sitemap.xml to the per-page documents"
        ),
    )
    export_parser.add_argument(
        "--trial-api-base",
        help=(
            "opt a cached Wiki export into browser-owned OpenRouter queries "
            "using this public source-service origin"
        ),
    )
    export_parser.add_argument(
        "--frontend-dir",
        help="path to a prebuilt CodeNib frontend or web source checkout",
    )
    export_parser.set_defaults(handler=_run_export)

    artifact_parser = subparsers.add_parser(
        "artifact",
        help="package portable repository-context artifacts",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    artifact_subparsers = artifact_parser.add_subparsers(
        dest="artifact_command",
        required=True,
    )
    artifact_pack_parser = artifact_subparsers.add_parser(
        "pack",
        help="stage current manifest views as a portable context artifact",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    artifact_pack_parser.add_argument("repo", nargs="?", default=".")
    artifact_pack_parser.add_argument("--output")
    artifact_pack_parser.add_argument(
        "--repository",
        help="stable owner/repository identity; defaults to origin or directory name",
    )
    artifact_pack_parser.add_argument(
        "--view",
        action="append",
        default=[],
        help="current view to include; repeat or use a comma-separated list",
    )
    artifact_pack_parser.set_defaults(handler=_run_artifact_pack)

    artifact_verify_parser = artifact_subparsers.add_parser(
        "verify",
        help="verify artifact integrity and optionally bind an exact checkout",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    artifact_verify_parser.add_argument("path")
    artifact_verify_parser.add_argument(
        "--repo",
        help="exact checkout used to verify commit and source identity",
    )
    artifact_verify_parser.add_argument(
        "--repository",
        help="expected owner/repository identity",
    )
    artifact_verify_parser.add_argument(
        "--commit",
        help="expected full Git commit",
    )
    artifact_verify_parser.set_defaults(handler=_run_artifact_verify)

    artifact_fetch_parser = artifact_subparsers.add_parser(
        "fetch",
        help="download and verify a commit-matched GitHub Actions artifact",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    artifact_fetch_parser.add_argument("repository", help="GitHub owner/repository")
    artifact_fetch_parser.add_argument(
        "--repo",
        default=".",
        help="exact local checkout to bind",
    )
    artifact_fetch_parser.add_argument("--commit", help="full commit; defaults to HEAD")
    artifact_fetch_parser.add_argument("--output")
    artifact_fetch_parser.add_argument("--artifact-name")
    artifact_fetch_parser.add_argument(
        "--token-env",
        default="GH_TOKEN",
        help="environment variable containing a GitHub token with Actions read",
    )
    artifact_fetch_parser.add_argument(
        "--github-api-url",
        default=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
    )
    artifact_fetch_parser.add_argument("--force", action="store_true")
    artifact_fetch_parser.set_defaults(handler=_run_artifact_fetch)

    artifact_config_parser = artifact_subparsers.add_parser(
        "mcp-config",
        help="render a Codex, Claude, or generic MCP configuration",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    artifact_config_parser.add_argument("path")
    artifact_config_parser.add_argument("--repo", default=".")
    artifact_config_parser.add_argument(
        "--host",
        choices=("claude", "codex", "json"),
        required=True,
    )
    artifact_config_parser.add_argument("--name", default="codenib")
    artifact_config_parser.add_argument("--command", default="codenib")
    artifact_config_parser.add_argument("--repository")
    artifact_config_parser.add_argument(
        "--claude-scope",
        choices=("local", "project", "user"),
        default="project",
    )
    artifact_config_parser.set_defaults(handler=_run_artifact_mcp_config)

    publish_parser = subparsers.add_parser(
        "publish",
        help="incrementally build and publish a static Wiki plus context artifact",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    publish_parser.add_argument("repo", nargs="?", default=".")
    publish_parser.add_argument(
        "--preset",
        choices=("auto", "fast", "semantic"),
        default="auto",
    )
    publish_parser.add_argument("--language", action="append", default=[])
    publish_parser.add_argument("--view", action="append", default=[])
    publish_parser.add_argument(
        "--rebuild",
        action="store_true",
        help="force a clean rebuild even when an existing view is current",
    )
    _add_source_selection_arguments(publish_parser)
    _add_embedding_route_arguments(publish_parser)
    publish_parser.add_argument("--site-output")
    publish_parser.add_argument("--context-output")
    publish_parser.add_argument(
        "--repository",
        help="stable owner/repository identity; defaults to origin or directory name",
    )
    publish_parser.add_argument(
        "--base-path",
        default="/",
        help="URL path where the static site will be mounted",
    )
    publish_parser.add_argument(
        "--frontend-dir",
        help="path to a prebuilt CodeNib frontend or web source checkout",
    )
    publish_parser.add_argument(
        "--site-url",
        help=(
            "public URL of the site root, such as https://owner.github.io/repo; "
            "adds canonical links and sitemap.xml"
        ),
    )
    publish_parser.set_defaults(handler=_run_publish)

    pages_parser = subparsers.add_parser(
        "pages",
        help="publish a repository's Wiki on GitHub Pages",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    pages_commands = pages_parser.add_subparsers(dest="pages_command", required=True)
    pages_init = pages_commands.add_parser(
        "init",
        help="write a GitHub Actions workflow that publishes this Wiki",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    pages_init.add_argument("repo", nargs="?", default=".")
    pages_init.add_argument("--model", default=_DEFAULT_PAGES_MODEL)
    pages_init.add_argument(
        "--secret",
        default=_DEFAULT_PAGES_SECRET,
        help="Actions secret holding the model key",
    )
    pages_init.add_argument(
        "--ref",
        help="CodeNib tag or commit the workflow pins; defaults to this version",
    )
    pages_init.add_argument("--branch", help="branch whose pushes publish")
    pages_init.add_argument("--site-url", help="published address, for the badge")
    pages_init.add_argument("--force", action="store_true")
    pages_init.set_defaults(handler=_run_pages_init)

    pages_badge = pages_commands.add_parser(
        "badge", help="print a README badge that links to the published Wiki"
    )
    pages_badge.add_argument("repo", nargs="?", default=".")
    pages_badge.add_argument("--site-url", help="published address of the Wiki")
    pages_badge.set_defaults(handler=_run_pages_badge)

    pages_build = pages_commands.add_parser(
        "build",
        help=(
            "write model-written pages for an indexed checkout, keeping pages "
            "whose files did not change, and export them for static hosting"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    pages_build.add_argument("repo", nargs="?", default=".")
    pages_build.add_argument("--site-output", required=True)
    pages_build.add_argument("--base-path", default="/")
    pages_build.add_argument("--site-url")
    pages_build.add_argument("--frontend-dir")
    pages_build.add_argument(
        "--repository", help="owner/name shown in the Wiki and its links"
    )
    pages_build.add_argument("--full", action="store_true", help="rewrite every page")
    pages_build.add_argument(
        "--workers",
        type=_pages_workers,
        default=_DEFAULT_PAGES_WORKERS,
        help=(
            "pages written at the same time (1-8, default "
            f"{_DEFAULT_PAGES_WORKERS}); each one is a separate model request"
        ),
    )
    pages_build.add_argument(
        "--min-ready",
        type=float,
        default=0.8,
        help=(
            "publish when the Overview and at least this share of pages pass "
            "their checks; the others are left out"
        ),
    )
    pages_build.add_argument("--model", required=True)
    pages_build.add_argument("--model-provider")
    pages_build.add_argument("--api-base")
    pages_build.add_argument("--api-key-env")
    pages_build.add_argument(
        "--model-option", action="append", default=[], metavar="KEY=VALUE"
    )
    pages_build.add_argument(
        "--usage-json",
        help="path to write the usage summary JSON",
    )
    pages_build.set_defaults(handler=_run_pages_build)

    auth_parser = subparsers.add_parser(
        "auth", help="connect your OpenRouter account locally"
    )
    auth_commands = auth_parser.add_subparsers(dest="auth_command", required=True)
    login_parser = auth_commands.add_parser(
        "login", help="authorize with OpenRouter using PKCE"
    )
    login_parser.add_argument("--store", choices=("keyring", "file"), default="keyring")
    login_mode = login_parser.add_mutually_exclusive_group()
    login_mode.add_argument(
        "--headless",
        action="store_true",
        help="paste a single-use authorization code for SSH/containers",
    )
    login_mode.add_argument(
        "--import-key",
        action="store_true",
        help="enter a limited API key through a hidden terminal prompt",
    )
    login_parser.add_argument("--timeout", type=float, default=300.0)
    login_parser.set_defaults(handler=_run_auth)
    auth_status = auth_commands.add_parser(
        "status", help="inspect the active local credential source"
    )
    auth_status.add_argument(
        "--remote",
        action="store_true",
        help="check key validity and credit limits on OpenRouter",
    )
    auth_status.set_defaults(handler=_run_auth)
    logout_parser = auth_commands.add_parser(
        "logout", help="forget local credentials; provider revocation is separate"
    )
    logout_parser.add_argument(
        "--store", choices=("all", "keyring", "file"), default="all"
    )
    logout_parser.set_defaults(handler=_run_auth)

    locate_parser = subparsers.add_parser(
        "locate",
        help="name the files an issue is about and say whether to search",
        description=(
            "Rank source files for an issue with the keyword index, the embedding "
            "index, and the commit history. If all three agree on a first file, the "
            "printed prompt asks a model to answer from the list in one call; "
            "otherwise it asks for a search and gives the list as a hint."
        ),
    )
    locate_parser.add_argument("repo", help="indexed repository or its manifest")
    locate_parser.add_argument("issue", nargs="?", help="text of the issue")
    locate_parser.add_argument(
        "--issue-file", help="file with the text of the issue, or - for stdin"
    )
    locate_parser.set_defaults(handler=_run_locate)

    explore_parser = subparsers.add_parser(
        "explore",
        help="find source with model-planned grep and Jev using your OpenRouter account",
    )
    explore_parser.add_argument("repo")
    explore_parser.add_argument("query")
    explore_parser.add_argument("--top-k", type=int, default=5)
    _add_grep_jev_arguments(explore_parser)
    explore_parser.set_defaults(handler=_run_explore)

    mcp_parser = subparsers.add_parser(
        "mcp",
        help="serve an indexed repository over MCP stdio",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    mcp_parser.add_argument(
        "path",
        nargs="?",
        default=None,
        help="repository directory or repo_manifest.json",
    )
    mcp_parser.add_argument(
        "--artifact",
        help="verified portable context artifact directory",
    )
    mcp_parser.add_argument(
        "--repo",
        help="optional exact checkout bound to --artifact",
    )
    mcp_parser.add_argument(
        "--repository",
        help="expected owner/repository identity for --artifact",
    )
    mcp_parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
    )
    mcp_parser.add_argument(
        "--tool-surface",
        choices=("full", "explore"),
        default="full",
        help="MCP tool surface to expose",
    )
    mcp_parser.add_argument(
        "--defer-graph",
        action="store_true",
        help="prepare a local graph on its first graph query",
    )
    mcp_parser.add_argument(
        "--explore-output",
        choices=("text", "json"),
        default="text",
        help=(
            "explore_context result form: readable text for agents, or "
            "structured JSON for programmatic clients"
        ),
    )
    mcp_parser.add_argument(
        "--runtime-probe",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    mcp_parser.set_defaults(handler=_run_mcp)
    mcp_parser.add_argument(
        "--retrieval-route",
        choices=("indexed", "grep-jev"),
        default="indexed",
        help="grep-jev searches a repository without indexes using OpenRouter",
    )
    _add_grep_jev_arguments(mcp_parser)

    init_parser = subparsers.add_parser(
        "init", help="connect source-only grep/Jev retrieval to your coding agent"
    )
    init_parser.add_argument("repo", nargs="?", default=".")
    init_parser.add_argument(
        "--agent",
        action="append",
        choices=("auto", "codex", "claude"),
        help="client to configure; omit to detect installed clients, repeat for both",
    )
    init_parser.add_argument(
        "--command", dest="server_command", help="durable CodeNib executable for MCP"
    )
    init_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="inspect setup without authorizing or registering",
    )
    init_parser.add_argument(
        "--headless",
        action="store_true",
        help="use a pasted OpenRouter authorization code when login is needed",
    )
    init_parser.add_argument(
        "--store",
        choices=("keyring", "file"),
        default="keyring",
        help="credential store when login is needed; file is explicitly unencrypted",
    )
    init_parser.set_defaults(handler=_run_grep_init)

    status_parser = subparsers.add_parser(
        "status", help="inspect this checkout's managed grep/Jev connection"
    )
    status_parser.add_argument("repo", nargs="?", default=".")
    status_parser.add_argument("--json", action="store_true")
    status_parser.set_defaults(handler=_run_grep_status)

    uninstall_parser = subparsers.add_parser(
        "uninstall", help="remove this checkout's managed grep/Jev agent registrations"
    )
    uninstall_parser.add_argument("repo", nargs="?", default=".")
    uninstall_parser.add_argument(
        "--agent", action="append", choices=("all", "codex", "claude")
    )
    uninstall_parser.add_argument(
        "--force",
        action="store_true",
        help="remove an owned registration even when its configuration has drifted",
    )
    uninstall_parser.add_argument("--dry-run", action="store_true")
    uninstall_parser.set_defaults(
        handler=_run_codegraph_uninstall, retrieval_route="grep-jev"
    )

    codegraph_parser = subparsers.add_parser(
        "codegraph",
        help="prepare CodeGraph and connect it to coding agents",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    codegraph_subparsers = codegraph_parser.add_subparsers(
        dest="codegraph_command",
        required=True,
    )
    codegraph_init_parser = codegraph_subparsers.add_parser(
        "init",
        help="install graph tools, index a repository, and configure MCP clients",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    codegraph_init_parser.add_argument("repo", nargs="?", default=".")
    codegraph_init_parser.add_argument(
        "--language",
        action="append",
        default=[],
        help="source language override; repeat or use a comma-separated list",
    )
    codegraph_init_parser.add_argument(
        "--agent",
        action="append",
        choices=("auto", "codex", "claude"),
        help=(
            "agent client to configure; repeat for both, or omit to auto-detect "
            "installed clients"
        ),
    )
    codegraph_init_parser.add_argument(
        "--command",
        dest="server_command",
        help="CodeNib executable recorded in the MCP client configuration",
    )
    codegraph_init_parser.add_argument(
        "--rebuild",
        action="store_true",
        help="force a clean rebuild of the graph views",
    )
    codegraph_init_parser.add_argument(
        "--tool-surface",
        choices=("full", "explore"),
        default=None,
        help=(
            "expose all navigation tools or only explore_context; "
            "new registrations default to full and existing registrations retain "
            "their selected tools"
        ),
    )
    codegraph_init_parser.add_argument(
        "--defer-graph",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="build BM25 now; prepare providers and the graph on its first graph query",
    )
    _add_source_selection_arguments(codegraph_init_parser)
    codegraph_init_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show toolchain, index, and client actions without changing state",
    )
    codegraph_init_parser.set_defaults(handler=_run_codegraph_init)

    codegraph_status_parser = codegraph_subparsers.add_parser(
        "status",
        help="verify the graph index, source identity, toolchain, and clients",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    codegraph_status_parser.add_argument("repo", nargs="?", default=".")
    codegraph_status_parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine-readable status report",
    )
    codegraph_status_parser.set_defaults(handler=_run_codegraph_status)

    codegraph_uninstall_parser = codegraph_subparsers.add_parser(
        "uninstall",
        help="remove only CodeNib-managed agent registrations",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    codegraph_uninstall_parser.add_argument("repo", nargs="?", default=".")
    codegraph_uninstall_parser.add_argument(
        "--agent",
        action="append",
        choices=("all", "codex", "claude"),
        help="managed client to remove; repeat as needed (default: all)",
    )
    codegraph_uninstall_parser.add_argument(
        "--force",
        action="store_true",
        help="remove a managed server even when its native config has drifted",
    )
    codegraph_uninstall_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show removals without changing client configuration or receipts",
    )
    codegraph_uninstall_parser.set_defaults(handler=_run_codegraph_uninstall)

    codegraph_check_parser = codegraph_subparsers.add_parser(
        "check",
        help="check call-path rules against the symbol graph; exit 1 on violations",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    codegraph_check_parser.add_argument("repo", nargs="?", default=".")
    codegraph_check_parser.add_argument(
        "--rules",
        help="YAML rules file (default: .codenib/checks.yaml in the repository)",
    )
    codegraph_check_parser.add_argument(
        "--base",
        help="report only violations that the changes since this revision touch",
    )
    codegraph_check_parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine-readable report",
    )
    codegraph_check_parser.set_defaults(handler=_run_codegraph_check)

    from .guard.cli import add_guard_parser

    add_guard_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    from .control.cli import add_app_parser

    add_app_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    from .threads.cli import add_threads_parser

    add_threads_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    from .work.cli import add_work_parser

    add_work_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    from .memory.cli import add_memory_parser

    add_memory_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    from .annotations.kernels_cli import add_kernels_parser

    add_kernels_parser(subparsers)

    from .wiki.doc_cli import add_docs_parser

    add_docs_parser(subparsers, argparse.ArgumentDefaultsHelpFormatter)

    toolchain_parser = subparsers.add_parser(
        "toolchain",
        help="inspect or install repository language providers",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    toolchain_subparsers = toolchain_parser.add_subparsers(
        dest="toolchain_command",
        required=True,
    )
    for command, handler in (
        ("status", _run_toolchain_status),
        ("install", _run_toolchain_install),
    ):
        command_parser = toolchain_subparsers.add_parser(
            command,
            formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        )
        command_parser.add_argument("repo", nargs="?", default=".")
        command_parser.add_argument(
            "--language",
            action="append",
            default=[],
            help="source language override; repeat or use a comma-separated list",
        )
        command_parser.add_argument(
            "--scope",
            choices=("graph", "lsp", "all"),
            default="graph",
            help="provider surface to inspect or install",
        )
        if command == "install":
            command_parser.add_argument(
                "--dry-run",
                action="store_true",
                help="print pinned package-manager commands without running them",
            )
        command_parser.set_defaults(handler=handler)

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="check local runtime capabilities",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    doctor_parser.add_argument(
        "repo",
        nargs="?",
        help="repository used for language-specific graph checks",
    )
    doctor_parser.add_argument(
        "--language",
        action="append",
        default=[],
        help="source language override; repeat or use a comma-separated list",
    )
    doctor_parser.add_argument(
        "--require",
        action="append",
        choices=("core", "wiki", "semantic", "graph", "agent", "mcp"),
        help="capability group that must pass; repeat as needed",
    )
    doctor_parser.add_argument(
        "--model",
        help="LiteLLM model string to validate",
    )
    doctor_parser.add_argument(
        "--model-provider",
        help="canonicalize the model through openai or another LiteLLM provider",
    )
    doctor_parser.add_argument(
        "--api-base",
        help="optional OpenAI-compatible API base to validate",
    )
    doctor_parser.add_argument(
        "--api-key-env",
        help="name of the environment variable containing the model API key",
    )
    doctor_parser.add_argument(
        "--model-option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help=(
            "provider-specific LiteLLM option to validate or probe; repeat as " "needed"
        ),
    )
    doctor_parser.add_argument(
        "--probe-model",
        action="store_true",
        help=(
            "send minimal text, tool-calling, and structured-output requests "
            "after validating configuration"
        ),
    )
    _add_embedding_route_arguments(doctor_parser)
    doctor_parser.add_argument(
        "--probe-embedding",
        action="store_true",
        help="send one embedding request and verify the returned vector width",
    )
    doctor_parser.set_defaults(handler=_run_doctor)

    return parser


def run(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        from .toolchains import activate_managed_toolchain

        activate_managed_toolchain()
        return int(args.handler(args) or 0)
    except CLIError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ParserUnavailableError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130


def main() -> int:
    return run()


__all__ = [
    "build_parser",
    "detect_languages",
    "index_repository",
    "main",
    "normalize_languages",
    "package_version",
    "resolve_manifest_path",
    "run",
]
