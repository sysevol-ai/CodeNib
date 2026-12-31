# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""
Index builder protocol, registry, and concrete implementations.

The compiler can invoke builders to create or update indexes
when ``ResourcePlan`` indicates they are missing or stale.

Concrete builders wrap existing index infrastructure:
  - ``BM25IndexBuilder``   → ``BM25CodeIndexer``
  - ``VectorIndexBuilder`` → ``build_hierarchical_vector_store``
  - ``SymbolGraphBuilder`` → ``LSIndexer`` graph registry
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    runtime_checkable,
)

from ..index.embedding.model_policy import (
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    resolve_embedding_load_policy,
)
from ..index.embedding.text_policy import REMOTE_EMBEDDING_DOCUMENT_MAX_CHARS
from ..provider_routes import (
    InferenceRoute,
    normalize_endpoint,
    normalize_provider,
    resolve_inference_route,
    validate_embedding_runtime_options,
)
from ..repository_filters import (
    REPOSITORY_FILTER_POLICY_VERSION,
    default_exclude_patterns,
    git_ignored_paths,
    repository_path_is_visible,
)
from ..repository_source_selection import (
    DEFAULT_REPOSITORY_SOURCE_SELECTION,
    RepositorySourceSelection,
    repository_relative_source_path,
)
from ..source_fingerprint import (
    RepositorySourceBinding,
    RepositorySourceIdentitySnapshot,
)
from .resources import IndexState, IndexStatus
from .verification import NullVerifier, UpdateVerifier, VerificationResult

if TYPE_CHECKING:
    from ..code_chunker import CodeChunker
    from ..index.contextual import FileContextualizer

logger = logging.getLogger(__name__)

# The vectors of a generation as plain arrays, for the next one to take over.
_KEPT_VECTOR_FILES = ("embeddings_cache.json", "embeddings_cache.npz")


class _AtomicIncrementalRebuildRequired(RuntimeError):
    """Signal that vector deltas must use the complete-generation builder."""


def _snapshot_source_selection(
    source_selection: RepositorySourceSelection,
) -> RepositorySourceSelection:
    """Return a detached, exact-type snapshot for one build operation."""

    if type(source_selection) is not RepositorySourceSelection:
        raise TypeError("source_selection must be a RepositorySourceSelection")
    return RepositorySourceSelection(source_selection.exclude_subtrees)


def _source_selection_for_build(
    configured: RepositorySourceSelection,
    requested: object = None,
) -> RepositorySourceSelection:
    """Snapshot one builder selection and reject a mismatched runtime request."""

    selected = _snapshot_source_selection(configured)
    if requested is None:
        return selected
    runtime = _snapshot_source_selection(requested)
    if runtime != selected:
        raise RuntimeError(
            "builder source selection does not match the requested selection"
        )
    return selected


def _selection_exclude_hints(
    patterns: List[str],
    source_selection: RepositorySourceSelection,
    repo_path: Optional[str] = None,
) -> List[str]:
    """Add backend hints for exact excluded subtrees and Git-ignored paths.

    The source fingerprint leaves out what Git ignores under *repo_path*;
    passing the same paths here keeps the graph's file set equal to it.
    """

    hints = list(patterns)
    ignored = git_ignored_paths(repo_path) if repo_path is not None else ()
    for subtree in (*source_selection.exclude_subtrees, *ignored):
        # Hints are not the correctness boundary. Avoid handing glob
        # metacharacters to backends that would broaden an exact literal path.
        if any(character in subtree for character in "*?["):
            continue
        for pattern in (subtree, f"{subtree}/**"):
            if pattern not in hints:
                hints.append(pattern)
    return hints


_PYTHON_SOURCE_SUFFIXES = (".py", ".pyi")
# Files other than their own sources that the other languages' builds read:
# project, package and compile configuration. A change to one rebuilds a
# merged graph in full, since only its Python part can be patched.
_BUILD_FILES = {
    "typescript": frozenset(
        {
            "package.json",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "pnpm-workspace.yaml",
        }
    ),
    "rust": frozenset(
        {"Cargo.toml", "Cargo.lock", "rust-toolchain", "rust-toolchain.toml"}
    ),
    "go": frozenset({"go.mod", "go.sum", "go.work", "go.work.sum"}),
    "cpp": frozenset(
        {"compile_commands.json", "compile_flags.txt", ".clangd", "CMakeLists.txt"}
    ),
}


def _combined_graph_refusal(
    languages: Sequence[str],
    changed: Iterable[str],
    metadata: Mapping[str, Any],
) -> Optional[str]:
    """Why the Python part of a merged graph cannot be patched alone, if so.

    Every other language's part is kept as built, so no change may reach
    those builds: neither their sources nor their configuration. A language
    whose build failed has no part; the caller builds it again instead.
    """

    from ..languages import extensions_for_language

    reports = metadata.get("index_generation_reports")
    python = reports.get("python") if isinstance(reports, Mapping) else None
    if (
        not isinstance(python, Mapping)
        or python.get("backend") != "pyrefly"
        or python.get("complete") is not True
    ):
        return "the merged graph's Python part was not built by pyrefly"
    available = set(metadata.get("compiler_available_languages") or ())
    failed = set(metadata.get("failed_languages") or ())
    if (
        "python" not in available
        or available & failed
        or available | failed != set(languages)
    ):
        return "the merged graph does not account for every language"
    others = {str(language) for language in available} - {"python"}
    if others & {"typescript", "javascript", "ts", "js"}:
        # One indexer reads both, JavaScript within a TypeScript project too.
        others |= {"typescript", "javascript"}
    suffixes = {
        suffix.lower()
        for language in others
        for kind in ("graph", "chunker", "gt")
        for suffix in extensions_for_language(language, kind)
    }
    if "javascript" in others:
        suffixes.add(".cjs")
    build_files = {
        name for language in others for name in _BUILD_FILES.get(language, ())
    }
    scripts = "typescript" in others
    for path in changed:
        if path.endswith(_PYTHON_SOURCE_SUFFIXES):
            continue
        name = PurePosixPath(path).name
        if (
            name in build_files
            or (
                scripts
                and name.startswith(("tsconfig", "jsconfig"))
                and name.endswith(".json")
            )
            or PurePosixPath(name).suffix.lower() in suffixes
            or (scripts and name.lower().endswith(".d.ts"))
        ):
            return f"{path} belongs to another language's build"
    return None


def _constrain_and_save_selected_graph(
    graph: Any,
    output_dir: str,
    source_selection: RepositorySourceSelection,
) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Apply the central graph gate, then publish graph and occurrence views."""

    from .artifact_fingerprints import regular_file_fingerprint
    from .artifact_quality import constrain_graph_to_source_selection

    occurrence_path = os.path.join(output_dir, "lsp_index.pkl")
    report = constrain_graph_to_source_selection(graph, source_selection)
    if report["excluded_paths_after"] or report["invalid_paths_after"]:
        raise RuntimeError(
            "source-selection graph gate could not prove a clean artifact"
        )

    graph.save_graph(os.path.join(output_dir, "graph.pkl"))
    occurrence_index = getattr(graph, "lsp_occurrence_index", None)
    lsp_occurrence_artifact = None
    if occurrence_index is not None:
        occurrence_index.save(occurrence_path)
        lsp_occurrence_artifact = {
            "relative_path": "lsp_index.pkl",
            **regular_file_fingerprint(occurrence_path),
        }
    elif os.path.lexists(occurrence_path):
        # A full rebuild must never adopt an occurrence sidecar left by an
        # earlier generation.  Backends that produced occurrences attach the
        # exact current object to ``graph``; absence therefore means this
        # generation has no publishable occurrence view.
        os.unlink(occurrence_path)
    return (
        {
            "source_selection_digest": report["source_selection_digest"],
            "nodes_before": report["nodes_before"],
            "nodes_after": report["nodes_after"],
            "edges_before": report["edges_before"],
            "edges_after": report["edges_after"],
            "removed_excluded_path_count": len(report["removed_excluded_paths"]),
            "excluded_path_count_after": len(report["excluded_paths_after"]),
            "invalid_path_count_before": len(report["invalid_paths_before"]),
            "invalid_path_count_after": len(report["invalid_paths_after"]),
        },
        lsp_occurrence_artifact,
    )


def _require_selected_paths(
    source_selection: RepositorySourceSelection,
    paths: Any,
    *,
    repository_root: str,
    subject: str,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Reject non-canonical or excluded repository-relative result paths."""

    for source_path in paths:
        if check_cancelled is not None:
            check_cancelled()
        try:
            relative_path = repository_relative_source_path(
                repository_root,
                source_path,
            )
            allowed = repository_path_is_visible(
                relative_path,
                selection=source_selection,
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"{subject} has a non-canonical repository path: {source_path!r}"
            ) from exc
        if not allowed:
            raise RuntimeError(
                f"{subject} leaked excluded repository path: {relative_path}"
            )


def _require_selected_vector_documents(
    vector_store: Any,
    source_selection: RepositorySourceSelection,
    *,
    repository_root: str,
) -> None:
    """Validate every materialized vector document against source selection."""

    for level in ("l0", "l2"):
        documents = getattr(vector_store, f"{level}_documents", ()) or ()
        _require_selected_documents(
            source_selection,
            documents,
            repository_root=repository_root,
            subject=f"vector {level} documents",
        )


def _require_selected_documents(
    source_selection: RepositorySourceSelection,
    documents: Any,
    *,
    repository_root: str,
    subject: str,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Validate the repository file metadata on materialized documents."""

    paths = []
    for document in documents:
        if check_cancelled is not None:
            check_cancelled()
        metadata = getattr(document, "metadata", None)
        paths.append(metadata.get("file") if isinstance(metadata, dict) else None)
    _require_selected_paths(
        source_selection,
        paths,
        repository_root=repository_root,
        subject=subject,
        check_cancelled=check_cancelled,
    )


def _git_output(repo_path: str, *args: str) -> str:
    """Run git in *repo_path* and return stripped stdout ("" on any failure)."""
    try:
        result = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:  # noqa: BLE001 - git absent or hung: treat as unknown
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


@runtime_checkable
class IndexBuilder(Protocol):
    """Protocol for index build tools the compiler can invoke."""

    def build(self, scope: str, **kwargs: Any) -> IndexStatus: ...

    def incremental_update(self, scope: str, **kwargs: Any) -> IndexStatus: ...


class IndexBuilderRegistry:
    """Maps index_type names to their builder implementations."""

    def __init__(self) -> None:
        self._builders: Dict[str, IndexBuilder] = {}

    def register(self, index_type: str, builder: IndexBuilder) -> None:
        self._builders[index_type] = builder

    def get(self, index_type: str) -> Optional[IndexBuilder]:
        return self._builders.get(index_type)

    def has(self, index_type: str) -> bool:
        return index_type in self._builders


# ---------------------------------------------------------------------------
# Concrete builders
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PreparedBm25Build:
    """Canonical in-memory BM25 documents ready for bound persistence."""

    scope: str
    repository_root: str
    indexer: Any = field(repr=False, compare=False)
    artifact_identity: Dict[str, Any]
    chunk_count: int
    source_file_count: int
    build_metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BM25IndexBuilder:
    """Build a BM25 sparse index by wrapping ``BM25CodeIndexer``."""

    languages: List[str] = field(default_factory=lambda: ["python"])
    max_k: int = 128
    max_lines_per_chunk: int = 300
    additional_ignore_dirs: List[str] = field(default_factory=list)
    source_selection: RepositorySourceSelection = field(
        default_factory=RepositorySourceSelection
    )
    contextualizer: FileContextualizer | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.source_selection = _snapshot_source_selection(self.source_selection)
        if self.contextualizer is not None:
            from ..index.contextual import FileContextualizer

            if type(self.contextualizer) is not FileContextualizer:
                raise TypeError("BM25 contextualizer must be a FileContextualizer")

    def artifact_identity(self) -> Dict[str, Any]:
        source_selection = _snapshot_source_selection(self.source_selection)
        return self._artifact_identity_for_selection(source_selection)

    def _artifact_identity_for_selection(
        self,
        source_selection: RepositorySourceSelection,
    ) -> Dict[str, Any]:
        identity = {
            # v10 indexes selected test files too, so old test-filtered views
            # rebuild even when the source bytes have not changed.
            "builder_schema": 10 if self.contextualizer is None else 11,
            # Explicit None also prevents an ordinary builder from reusing a
            # contextual generation through the compiler's subset comparison.
            "contextualization": (
                self.contextualizer.artifact_identity()
                if self.contextualizer is not None
                else None
            ),
            "languages": list(self.languages),
            "max_k": self.max_k,
            "max_lines_per_chunk": self.max_lines_per_chunk,
            "chunking_failure_policy": "fail",
            "include_header_epilogue": True,
            "filter_tests": False,
            "repository_filter_policy": REPOSITORY_FILTER_POLICY_VERSION,
            "source_selection_digest": source_selection.digest,
        }
        if self.additional_ignore_dirs:
            identity["additional_ignore_dirs"] = sorted(
                set(self.additional_ignore_dirs)
            )
        return identity

    def _chunker(self, source_selection: RepositorySourceSelection) -> CodeChunker:
        from ..code_chunker import CodeChunker, RepoChunkingConfig

        repo_config = RepoChunkingConfig(
            languages=self.languages,
            source_selection=source_selection,
            filter_tests=False,
        )
        repo_config.ignore_dirs.update(self.additional_ignore_dirs)
        return CodeChunker(
            language=self.languages[0] if self.languages else "python",
            repo_config=repo_config,
            max_lines_per_chunk=self.max_lines_per_chunk,
            include_header_epilogue=True,
        )

    def build(self, scope: str, **kwargs: Any) -> IndexStatus:
        repo_path: str = kwargs["repo_path"]
        output_dir: str = kwargs["output_dir"]
        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        artifact_identity = self._artifact_identity_for_selection(source_selection)

        if self.contextualizer is not None:
            from ..source_fingerprint import capture_repository_source

            repository_root = Path(repo_path).resolve(strict=True)
            output = Path(output_dir).resolve(strict=False)
            if output == repository_root or output in repository_root.parents:
                raise ValueError("BM25 contextual output cannot contain the repository")
            with capture_repository_source(
                repo_path,
                exclude_roots=(output_dir,),
                selection=source_selection,
            ) as source:
                identity = source.authenticated_identity_snapshot()
                prepared = self._prepare_authenticated_repository_source(
                    scope,
                    repository_source=source,
                    repository_root=str(identity.root),
                    source_selection=source_selection,
                    check_cancelled=None,
                )
                if (
                    self._artifact_identity_for_selection(source_selection)
                    != artifact_identity
                ):
                    raise RuntimeError("BM25 contextual build configuration changed")
            return self._persist_prepared_chunks(
                prepared,
                output_dir=output_dir,
                require_missing_output=False,
                check_cancelled=None,
            )

        chunks = self._chunker(source_selection).chunk_repository(
            repo_path=repo_path, strict=True
        )
        _require_selected_paths(
            source_selection,
            (getattr(chunk, "file", None) for chunk in chunks),
            repository_root=repo_path,
            subject="BM25 chunks",
        )

        return self._build_chunks(
            scope,
            repo_path=repo_path,
            output_dir=output_dir,
            source_selection=source_selection,
            artifact_identity=artifact_identity,
            chunks=chunks,
            prepare_only=False,
            require_missing_output=False,
            check_cancelled=None,
        )

    def build_from_repository_source(
        self,
        scope: str,
        *,
        repository_source: RepositorySourceBinding,
        output_dir: str,
        source_selection: RepositorySourceSelection | None = None,
        check_cancelled: Callable[[], None] | None = None,
    ) -> IndexStatus:
        """Build one private BM25 generation from retained source authority.

        Unlike :meth:`build`, this path never discovers or opens repository
        files by pathname and refuses to reuse an existing output directory.
        It is intended for prepare-only durable job attempts whose caller owns
        the unique generation root and final cleanup.
        """

        if type(repository_source) is not RepositorySourceBinding:
            raise TypeError("BM25 source build requires an exact source binding")
        if type(output_dir) is not str or not output_dir:
            raise TypeError("BM25 source build output must be non-empty exact text")
        if check_cancelled is not None and not callable(check_cancelled):
            raise TypeError("BM25 source build cancellation must be callable")
        selected, identity = self._source_build_identity(
            repository_source,
            source_selection=source_selection,
            check_cancelled=check_cancelled,
        )
        output = Path(os.path.abspath(os.path.expanduser(output_dir)))
        repository_root = identity.root
        resolved_output = output.resolve(strict=False)
        resolved_repository_root = repository_root.resolve(strict=True)
        if (
            output == repository_root
            or output in repository_root.parents
            or resolved_output == resolved_repository_root
            or resolved_output in resolved_repository_root.parents
        ):
            raise ValueError("BM25 source build output cannot contain the repository")
        if (
            repository_root in output.parents
            or resolved_repository_root in resolved_output.parents
        ):
            raise ValueError("BM25 source build output cannot be inside the repository")
        if os.path.lexists(output):
            raise FileExistsError(
                "BM25 source build requires a missing private generation"
            )
        prepared = self._prepare_authenticated_repository_source(
            scope,
            repository_source=repository_source,
            repository_root=str(repository_root),
            source_selection=selected,
            check_cancelled=check_cancelled,
        )
        return self._persist_prepared_chunks(
            prepared,
            output_dir=str(output),
            require_missing_output=True,
            check_cancelled=check_cancelled,
        )

    def prepare_from_repository_source(
        self,
        scope: str,
        *,
        repository_source: RepositorySourceBinding,
        source_selection: RepositorySourceSelection | None = None,
        check_cancelled: Callable[[], None] | None = None,
    ) -> PreparedBm25Build:
        """Prepare canonical BM25 documents without filesystem mutation."""

        if type(repository_source) is not RepositorySourceBinding:
            raise TypeError("BM25 source build requires an exact source binding")
        if check_cancelled is not None and not callable(check_cancelled):
            raise TypeError("BM25 source build cancellation must be callable")
        selected, identity = self._source_build_identity(
            repository_source,
            source_selection=source_selection,
            check_cancelled=check_cancelled,
        )
        return self._prepare_authenticated_repository_source(
            scope,
            repository_source=repository_source,
            repository_root=str(identity.root),
            source_selection=selected,
            check_cancelled=check_cancelled,
        )

    def _source_build_identity(
        self,
        repository_source: RepositorySourceBinding,
        *,
        source_selection: RepositorySourceSelection | None,
        check_cancelled: Callable[[], None] | None,
    ) -> tuple[RepositorySourceSelection, RepositorySourceIdentitySnapshot]:
        selected = _source_selection_for_build(
            self.source_selection,
            source_selection,
        )
        if check_cancelled is not None:
            check_cancelled()
        identity = repository_source.authenticated_identity_snapshot(
            check_cancelled=check_cancelled,
        )
        if check_cancelled is not None:
            check_cancelled()
        if identity.source_selection != selected:
            raise RuntimeError(
                "BM25 source binding selection differs from builder policy"
            )
        return selected, identity

    def _prepare_authenticated_repository_source(
        self,
        scope: str,
        *,
        repository_source: RepositorySourceBinding,
        repository_root: str,
        source_selection: RepositorySourceSelection,
        check_cancelled: Callable[[], None] | None,
    ) -> PreparedBm25Build:
        artifact_identity = self._artifact_identity_for_selection(source_selection)
        chunks = self._chunker(source_selection).chunk_repository_source(
            repository_source,
            check_cancelled=check_cancelled,
        )
        _require_selected_paths(
            source_selection,
            (getattr(chunk, "file", None) for chunk in chunks),
            repository_root=repository_root,
            subject="BM25 chunks",
            check_cancelled=check_cancelled,
        )
        if check_cancelled is not None:
            check_cancelled()
        prepared = self._prepare_chunks(
            scope,
            repo_path=repository_root,
            source_selection=source_selection,
            artifact_identity=artifact_identity,
            chunks=chunks,
            check_cancelled=check_cancelled,
        )
        if self.contextualizer is None:
            return prepared
        identity = prepared.artifact_identity["contextualization"]
        contextualized = self.contextualizer.contextualize(
            chunks,
            repository_source,
            check_cancelled=check_cancelled,
        )
        if self.contextualizer.artifact_identity() != identity:
            raise RuntimeError("contextualizer identity changed during preparation")
        if self._artifact_identity_for_selection(source_selection) != artifact_identity:
            raise RuntimeError("BM25 contextual build configuration changed")
        for document in prepared.indexer.documents:
            if check_cancelled is not None:
                check_cancelled()
            metadata = document.metadata
            context = contextualized.chunks.get(
                (metadata["node_id"], metadata["start_line"], metadata["end_line"])
            )
            if context is not None:
                metadata["contextualization"] = {
                    **context.receipt,
                    "index_prefix": prepared.indexer._apply_stemming(context.prefix),
                }
        return replace(
            prepared,
            build_metadata={"contextualization_usage": contextualized.usage},
        )

    def _build_chunks(
        self,
        scope: str,
        *,
        repo_path: str,
        output_dir: str,
        source_selection: RepositorySourceSelection,
        artifact_identity: Dict[str, Any],
        chunks: List[Any],
        prepare_only: bool,
        require_missing_output: bool,
        check_cancelled: Callable[[], None] | None,
    ) -> IndexStatus:
        """Persist and attest one already-captured BM25 chunk generation."""

        prepared = self._prepare_chunks(
            scope,
            repo_path=repo_path,
            source_selection=source_selection,
            artifact_identity=artifact_identity,
            chunks=chunks,
            prepare_only=prepare_only,
            check_cancelled=check_cancelled,
        )
        return self._persist_prepared_chunks(
            prepared,
            output_dir=output_dir,
            require_missing_output=require_missing_output,
            check_cancelled=check_cancelled,
        )

    def _prepare_chunks(
        self,
        scope: str,
        *,
        repo_path: str,
        source_selection: RepositorySourceSelection,
        artifact_identity: Dict[str, Any],
        chunks: List[Any],
        check_cancelled: Callable[[], None] | None,
        prepare_only: bool = True,
    ) -> PreparedBm25Build:
        """Construct canonical BM25 documents entirely in memory."""

        from ..index.sparse_idx.bm25_index import BM25CodeIndexer

        indexer = (
            BM25CodeIndexer(
                chunks=chunks,
                max_k=self.max_k,
                project_root=repo_path,
                prepare_only=True,
                check_cancelled=check_cancelled,
            )
            if prepare_only
            else BM25CodeIndexer(
                chunks=chunks,
                max_k=self.max_k,
                project_root=repo_path,
            )
        )
        _require_selected_documents(
            source_selection,
            getattr(indexer, "documents", ()),
            repository_root=repo_path,
            subject="BM25 documents",
            check_cancelled=check_cancelled,
        )
        if check_cancelled is not None:
            check_cancelled()
        source_files: set[str] = set()
        for chunk in chunks:
            if check_cancelled is not None:
                check_cancelled()
            source_path = getattr(chunk, "file", "")
            if source_path:
                source_files.add(source_path)
        return PreparedBm25Build(
            scope=scope,
            repository_root=repo_path,
            indexer=indexer,
            artifact_identity=artifact_identity,
            # Rows, as an update counts them; repeated spans give one row.
            chunk_count=len(indexer.documents),
            source_file_count=len(source_files),
        )

    def _persist_prepared_chunks(
        self,
        prepared: PreparedBm25Build,
        *,
        output_dir: str,
        require_missing_output: bool,
        check_cancelled: Callable[[], None] | None,
    ) -> IndexStatus:
        """Persist and attest one prepared BM25 document generation."""

        indexer = prepared.indexer
        if require_missing_output:
            os.mkdir(output_dir, mode=0o700)
        else:
            os.makedirs(output_dir, exist_ok=True)
        if check_cancelled is None:
            indexer.save_index(output_dir)
        else:
            indexer.save_index(
                output_dir,
                check_cancelled=check_cancelled,
            )
        from .artifact_fingerprints import bm25_artifact_file_fingerprints

        artifact_files = (
            bm25_artifact_file_fingerprints(output_dir)
            if check_cancelled is None
            else bm25_artifact_file_fingerprints(
                output_dir,
                check_cancelled=check_cancelled,
            )
        )
        if check_cancelled is not None:
            check_cancelled()

        return IndexStatus(
            index_type="bm25",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=prepared.scope,
            path=output_dir,
            metadata={
                **prepared.artifact_identity,
                **prepared.build_metadata,
                "artifact_file_fingerprints": artifact_files,
                "chunk_count": prepared.chunk_count,
                "source_file_count": prepared.source_file_count,
                # Retain the legacy field for existing manifest consumers.
                "file_count": prepared.chunk_count,
            },
        )

    def patch_changed_files(
        self,
        scope: str,
        *,
        repo_path: str,
        output_dir: str,
        changed_files: Dict[str, Any],
        previous_entry: Any,
        source_selection: Optional[RepositorySourceSelection] = None,
    ) -> Optional[IndexStatus]:
        """Replace the rows of the changed files. ``None`` means rebuild all.

        Every row belongs to one file and depends on that file alone, so the
        rows of all other files are taken over from the previous generation,
        read through its receipts. The documents written here are those a full
        build would write. Statistics of the whole corpus, such as how many
        rows contain a word, are not stored; a reader derives them from the
        documents.
        """

        from ..index.sparse_idx.bm25_index import BM25_TOKENIZER, Document
        from .artifact_fingerprints import read_bm25_manifest_artifact

        if self.contextualizer is not None:
            return None
        selected = _source_selection_for_build(self.source_selection, source_selection)
        changed = {
            path
            for kind in ("modified", "added", "deleted")
            for path in changed_files.get(kind, ())
        }
        try:
            documents, metadata = read_bm25_manifest_artifact(previous_entry)
            if (
                metadata.get("project_root") != str(repo_path)
                or metadata.get("tokenizer") != BM25_TOKENIZER
            ):
                raise ValueError("the previous rows were written in another way")
            rows = [
                Document(page_content=row["page_content"], metadata=row["metadata"])
                for row in documents
                if row["metadata"]["file"] not in changed
            ]
            chunks, file_order = self._chunker(selected).chunk_changed_files(
                repo_path, {row.metadata["file"] for row in rows}
            )
            present = set(file_order)
            rows = [row for row in rows if row.metadata["file"] in present]
            prepared = self._prepare_chunks(
                scope,
                repo_path=repo_path,
                source_selection=selected,
                artifact_identity=self._artifact_identity_for_selection(selected),
                chunks=chunks,
                check_cancelled=None,
            )
            new_rows = len(prepared.indexer.documents)
            prepared.indexer.keep_rows(rows, file_order)
            _require_selected_documents(
                selected,
                prepared.indexer.documents,
                repository_root=repo_path,
                subject="BM25 documents",
            )
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            logger.info("bm25: full rebuild (%s)", exc)
            return None
        logger.info("bm25: kept %d rows, wrote %d new ones", len(rows), new_rows)
        files = {row.metadata["file"] for row in prepared.indexer.documents}
        return self._persist_prepared_chunks(
            replace(
                prepared,
                chunk_count=len(prepared.indexer.documents),
                source_file_count=len(files),
                build_metadata={"update_mode": "incremental"},
            ),
            output_dir=output_dir,
            require_missing_output=False,
            check_cancelled=None,
        )

    def incremental_update(self, scope: str, **kwargs: Any) -> IndexStatus:
        return self.build(scope, **kwargs)


@dataclass
class VectorIndexBuilder:
    """Build a hierarchical embedding index (L0/L2)."""

    languages: List[str] = field(default_factory=lambda: ["python"])
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    embedding_provider: str = "huggingface"
    embedding_dimension: int = DEFAULT_EMBEDDING_DIMENSION
    embedding_kwargs: Dict[str, Any] = field(default_factory=dict)
    embedding_endpoint: Optional[str] = None
    embedding_credential_env: Optional[str] = None
    embedding_runtime_kwargs: Dict[str, Any] = field(
        default_factory=dict,
        repr=False,
        compare=False,
    )
    build_levels: List[str] = field(default_factory=lambda: ["l0", "l2"])
    max_lines_per_chunk: int = 300
    index_metric: str = "ip"
    embedding_document_max_chars: int = REMOTE_EMBEDDING_DOCUMENT_MAX_CHARS
    additional_ignore_dirs: List[str] = field(default_factory=list)
    source_selection: RepositorySourceSelection = field(
        default_factory=RepositorySourceSelection
    )

    def __post_init__(self) -> None:
        self.source_selection = _snapshot_source_selection(self.source_selection)

    def artifact_identity(self) -> Dict[str, Any]:
        """Return the embedding contract required to reopen this artifact."""

        source_selection = _snapshot_source_selection(self.source_selection)
        return self._artifact_identity_for_selection(source_selection)

    def _artifact_identity_for_selection(
        self,
        source_selection: RepositorySourceSelection,
    ) -> Dict[str, Any]:
        route = self._embedding_route()
        identity = {
            # v8 commits ordered canonical JSON documents beside each native
            # index.  Strict cache ingress can therefore authenticate and
            # publish a portable generation without deserializing pickle or
            # asking FAISS to parse attacker-controlled bytes.
            "builder_schema": 8,
            "embedding_model": route.model,
            "embedding_provider": route.provider,
            "embedding_dimension": self.embedding_dimension,
            "dimension": self.embedding_dimension,
            "embedding_endpoint": route.endpoint,
            "embedding_kwargs": route.compatibility_options,
            "embedding_route": route.public_identity(),
            "embedding_fingerprint": route.compatibility_fingerprint,
            "index_metric": self.index_metric,
            "languages": list(self.languages),
            "levels": list(self.build_levels),
            "max_lines_per_chunk": self.max_lines_per_chunk,
            "chunking_failure_policy": "fail",
            "repository_filter_policy": REPOSITORY_FILTER_POLICY_VERSION,
            "source_selection_digest": source_selection.digest,
        }
        if route.provider == "openai":
            identity["embedding_document_max_chars"] = self.embedding_document_max_chars
        if self.additional_ignore_dirs:
            identity["additional_ignore_dirs"] = sorted(
                set(self.additional_ignore_dirs)
            )
        return identity

    def _embedding_route(self) -> InferenceRoute:
        return resolve_inference_route(
            operation="embeddings",
            provider=self.embedding_provider,
            model=self.embedding_model,
            endpoint=self.embedding_endpoint,
            dimension=self.embedding_dimension,
            credential_env=self.embedding_credential_env,
            compatibility_options=self.embedding_kwargs,
        )

    def _embedding_call_kwargs(self) -> Dict[str, Any]:
        route = self._embedding_route()
        if route.provider == "huggingface":
            kwargs = dict(self.embedding_kwargs)
            inherited_runtime: Dict[str, Any] = {}
        else:
            kwargs = route.embedding_backend_kwargs()
            inherited_runtime = {
                key: value
                for key, value in self.embedding_kwargs.items()
                if key not in route.compatibility_options
            }
        inherited_runtime.update(self.embedding_runtime_kwargs)
        runtime_kwargs = validate_embedding_runtime_options(
            inherited_runtime,
            provider=route.provider,
        )
        for key, value in runtime_kwargs.items():
            if key in {"encode_kwargs", "model_kwargs"}:
                nested = dict(kwargs.get(key) or {})
                nested.update(value)
                kwargs[key] = nested
            else:
                kwargs[key] = value
        if route.provider == "openai":
            kwargs["max_input_chars"] = self.embedding_document_max_chars
        runtime_endpoint = normalize_endpoint(kwargs.get("base_url"))
        if runtime_endpoint is not None and runtime_endpoint != route.endpoint:
            raise ValueError(
                "embedding runtime base_url does not match the artifact endpoint"
            )
        if route.endpoint:
            kwargs["base_url"] = route.endpoint
        if not kwargs.get("api_key"):
            credential = route.credential()
            if credential:
                kwargs["api_key"] = credential
        return kwargs

    def _validate_vector_dimension(self, vector_store: Any) -> None:
        actual = getattr(vector_store, "dimension", None)
        if (
            isinstance(actual, int)
            and not isinstance(actual, bool)
            and actual != self.embedding_dimension
        ):
            raise ValueError(
                "embedding provider returned dimension "
                f"{actual}, expected {self.embedding_dimension}"
            )

    def _persistence_config_fingerprint(self, output_dir: str) -> Dict[str, Any]:
        from ..index.embedding.artifact_integrity import vector_config_artifact_record

        model_suffix = self._embedding_route().model.replace("/", "__")
        return vector_config_artifact_record(output_dir, model_suffix)

    def build(self, scope: str, **kwargs: Any) -> IndexStatus:
        from pathlib import Path, PurePosixPath

        from .._atomic_directory import (
            PublicationDirectoryReader,
            reopen_authenticated_directory,
        )
        from .._captured_directory import OwnedDirectoryStage
        from ..index.embedding.artifact_integrity import (
            begin_vector_view_update,
            finish_vector_view_update,
        )
        from ..index.embedding.builders import _PrivateBuildDirectory

        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        output_path = Path(kwargs["output_dir"])
        publication_stage = OwnedDirectoryStage.prepare(
            output_path,
            allow_empty_destination=True,
        )

        def copy_generation(reader: PublicationDirectoryReader) -> None:
            for record in reader.file_records():
                relative = PurePosixPath(record.path)
                with reader.iter_authenticated_chunks(
                    relative,
                    max_bytes=record.size,
                ) as chunks:
                    publication_stage.write_file(
                        relative,
                        chunks,
                        mode=record.mode,
                        max_bytes=record.size,
                    )

        try:
            with _PrivateBuildDirectory(
                prefix=f".{output_path.name}.generation-build-",
                parent=output_path.parent,
            ) as build_root:
                build_path = build_root.path
                writer_path = build_root.writer_path
                with build_root.path_operation("vector update marker begin"):
                    begin_vector_view_update(writer_path)
                build_kwargs = dict(kwargs)
                build_kwargs["source_selection"] = source_selection
                build_kwargs["output_dir"] = str(writer_path)
                build_kwargs["_published_output_dir"] = str(output_path)
                build_kwargs["_build_root_guard"] = build_root
                status = self._build_once(scope, **build_kwargs)
                with build_root.path_operation("vector update marker finish"):
                    finish_vector_view_update(writer_path)

                model_suffix = self._embedding_route().model.replace("/", "__")
                generation_ownership = build_root.capture_ownership(
                    required_root_file=f"config_{model_suffix}.json",
                )
                from ..index.embedding.vector_store import (
                    _validate_schema_8_native_generation_reader,
                )

                document_count = status.metadata.get("document_count")
                if not isinstance(document_count, dict):
                    raise RuntimeError(
                        "vector builder returned invalid document counts"
                    )
                expected_counts = {
                    level: document_count.get(level, 0) for level in ("l0", "l2")
                }

                def validate_and_copy_generation(
                    reader: PublicationDirectoryReader,
                ) -> None:
                    _validate_schema_8_native_generation_reader(
                        reader,
                        model_suffix=model_suffix,
                        artifact_identity=self.artifact_identity(),
                        expected_dimension=self.embedding_dimension,
                        expected_metric=self.index_metric,
                        expected_index_type="flat",
                        expected_counts=expected_counts,
                    )
                    copy_generation(reader)

                reopen_authenticated_directory(
                    build_path,
                    generation_ownership,
                    validate_and_copy_generation,
                )

            publication_stage.publish()
        except BaseException:  # noqa: B036 - preserve publication interruptions
            try:
                publication_stage.discard()
            except BaseException:  # noqa: B036 - retain the generation failure
                logger.exception("Could not isolate failed vector generation stage")
            raise
        return status

    def _build_once(self, scope: str, **kwargs: Any) -> IndexStatus:
        repo_path: str = kwargs["repo_path"]
        output_dir: str = kwargs["output_dir"]
        published_output_dir: str = kwargs.get("_published_output_dir", output_dir)
        build_root_guard = kwargs.get("_build_root_guard")
        known_vectors = kwargs.get("_known_vectors")

        from pathlib import Path

        from ..index.embedding.builders import (
            _PrivateBuildDirectory,
            build_hierarchical_vector_store,
        )
        from ..index.incremental import (
            EmbeddingsCache,
            IncrementalChunkStore,
            IncrementalState,
        )

        if not isinstance(build_root_guard, _PrivateBuildDirectory):
            raise RuntimeError("full vector build requires its private root owner")
        build_root_guard.require_writer_path(Path(output_dir))
        build_root_guard.verify("full vector build entry")
        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        artifact_identity = self._artifact_identity_for_selection(source_selection)
        with build_root_guard.path_operation("hierarchical vector build"):
            vs = build_hierarchical_vector_store(
                repo_path=repo_path,
                index_path=output_dir,
                plan_name=None,
                languages=self.languages,
                max_lines_per_chunk=self.max_lines_per_chunk,
                build_levels=self.build_levels,
                embedding_model=artifact_identity["embedding_model"],
                embedding_provider=artifact_identity["embedding_provider"],
                embedding_dimension=self.embedding_dimension,
                embedding_kwargs=self._embedding_call_kwargs(),
                index_metric=self.index_metric,
                artifact_metadata=artifact_identity,
                # ``build`` is the compiler's full-materialization path.
                # Reusing an artifact merely because its model config exists
                # would stamp stale vectors with the current source identity.
                force_rebuild=True,
                strict_chunking=True,
                additional_ignore_dirs=self.additional_ignore_dirs,
                source_selection=source_selection,
                # ``build`` owns the complete private generation tree.  Its
                # outer OwnedDirectoryStage is the publication boundary.
                _atomic_publish=False,
                _build_root_guard=build_root_guard,
                **({} if known_vectors is None else {"known_vectors": known_vectors}),
            )
        _require_selected_vector_documents(
            vs,
            source_selection,
            repository_root=repo_path,
        )
        self._validate_vector_dimension(vs)

        doc_count = {}
        if hasattr(vs, "l0_documents") and vs.l0_documents:
            doc_count["l0"] = len(vs.l0_documents)
        if hasattr(vs, "l2_documents") and vs.l2_documents:
            doc_count["l2"] = len(vs.l2_documents)

        # Seed the incremental state so future incremental_update() calls work.
        # We need the current HEAD commit and the L2 chunks that were just built.
        try:
            import subprocess

            result_git = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                check=True,
            )
            head_commit = result_git.stdout.strip()
        except Exception:
            head_commit = ""

        # Rebuild IncrementalChunkStore from documents that were just embedded
        from ..code_chunking.base import CodeChunk

        def _docs_to_chunks(docs):
            chunks = []
            for doc in docs:
                if not hasattr(doc, "page_content"):
                    continue
                chunks.append(
                    CodeChunk(
                        content=doc.page_content,
                        start_line=doc.metadata.get("start_line", 0),
                        end_line=doc.metadata.get("end_line", 0),
                        chunk_type=doc.metadata.get("chunk_type", "unknown"),
                        name=doc.metadata.get("name", ""),
                        file=doc.metadata.get("file", ""),
                        node_id=doc.metadata.get("node_id", ""),
                    )
                )
            return chunks

        chunk_store = IncrementalChunkStore()
        emb_cache = EmbeddingsCache()

        if vs.l2_documents:
            l2_chunks = _docs_to_chunks(vs.l2_documents)
            chunk_store = IncrementalChunkStore.from_chunks(
                l2_chunks, head_commit, level="l2"
            )
            # Seed L2 embeddings cache
            hash_to_vec = vs.get_embeddings_by_content_hash(level="l2")
            for content_hash, vec in hash_to_vec.items():
                emb_cache.put(content_hash, vec)

        if vs.l0_documents:
            l0_chunks = _docs_to_chunks(vs.l0_documents)
            chunk_store.add_chunks(l0_chunks, head_commit, level="l0")
            # Seed L0 embeddings cache
            hash_to_vec = vs.get_embeddings_by_content_hash(level="l0")
            for content_hash, vec in hash_to_vec.items():
                emb_cache.put(content_hash, vec)

        with build_root_guard.path_operation("incremental chunk seed save"):
            chunk_store.save(Path(output_dir) / "chunk_store.pkl")
        logger.info(
            "Seeded embeddings cache with %d vectors from initial build.",
            emb_cache.size(),
        )
        with build_root_guard.path_operation("embedding cache seed save"):
            emb_cache.save(Path(output_dir) / "embeddings_cache.pkl")

        # Persist incremental state so callers don't need to track last_commit
        inc_state = IncrementalState(
            last_commit=head_commit,
            chunk_store_path="chunk_store.pkl",
            embeddings_cache_path="embeddings_cache.pkl",
            index_path=str(Path(published_output_dir).expanduser().resolve()),
            build_levels=list(self.build_levels),
        )
        with build_root_guard.path_operation("incremental state seed save"):
            inc_state.save(Path(output_dir))
        from ..index.embedding.artifact_integrity import (
            validate_vector_generation_artifacts,
        )

        model_suffix = self._embedding_route().model.replace("/", "__")
        with build_root_guard.path_operation("schema-8 vector generation validation"):
            persisted_config = validate_vector_generation_artifacts(
                output_dir,
                model_suffix,
            )
        if persisted_config.get("artifact") != artifact_identity:
            raise ValueError(
                "schema-8 vector generation artifact identity differs from builder"
            )
        configured_levels = set(self.build_levels)
        for level in ("l0", "l2"):
            expected_count = len(getattr(vs, f"{level}_documents"))
            if persisted_config.get(f"{level}_documents") != expected_count:
                raise ValueError(
                    f"schema-8 vector generation {level} count differs from builder"
                )
            if expected_count > 0 and level not in configured_levels:
                raise ValueError(
                    f"schema-8 vector generation emitted unconfigured level {level}"
                )
        with build_root_guard.path_operation("persistence fingerprint read"):
            persistence_config = self._persistence_config_fingerprint(output_dir)
        with build_root_guard.path_operation("kept vector fingerprint read"):
            kept_vectors = self._kept_vector_fingerprints(output_dir)

        return IndexStatus(
            index_type="vector",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=scope,
            path=published_output_dir,
            metadata={
                **artifact_identity,
                "persistence_config_fingerprint": persistence_config,
                "kept_vector_fingerprints": kept_vectors,
                "document_count": doc_count,
                "last_commit": head_commit,
                **(
                    {}
                    if known_vectors is None
                    else {
                        "update_mode": "incremental",
                        "embedded_texts": dict(vs.embedded_texts),
                    }
                ),
            },
        )

    @staticmethod
    def _kept_vector_fingerprints(root: str | Path) -> Dict[str, Dict[str, Any]]:
        from .artifact_fingerprints import regular_file_fingerprint

        return {
            name: regular_file_fingerprint(Path(root) / name)
            for name in _KEPT_VECTOR_FILES
        }

    def patch_changed_files(
        self,
        scope: str,
        *,
        repo_path: str,
        output_dir: str,
        changed_files: Dict[str, Any],
        previous_entry: Any,
        source_selection: Optional[RepositorySourceSelection] = None,
    ) -> Optional[IndexStatus]:
        """Build one complete generation, embedding only text that is new.

        A vector depends on the text and the model alone. The compiler calls
        this only when the previous generation came from the same model and
        settings, so a text that stands in both generations keeps its vector.
        The vectors are read from plain arrays whose receipts stand in the
        manifest; no native index is parsed. ``None`` means rebuild all.
        """

        from ..index.incremental import EmbeddingsCache
        from .artifact_fingerprints import read_fingerprinted_file

        del changed_files  # Text decides, so a moved function is reused too.
        try:
            expected = previous_entry.config["kept_vector_fingerprints"]
            # The bytes that are checked are the bytes that are decoded.
            index, matrix = (
                io.BytesIO(
                    read_fingerprinted_file(
                        Path(previous_entry.path) / name, expected[name]
                    )
                )
                for name in _KEPT_VECTOR_FILES
            )
            vectors = EmbeddingsCache.decode(
                index, matrix, source=str(previous_entry.path)
            ).as_mapping()
            if self.embedding_dimension is not None and any(
                vector.shape != (self.embedding_dimension,)
                for vector in vectors.values()
            ):
                raise ValueError("kept vectors have another dimension")
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            logger.info("vector: full rebuild (%s)", exc)
            return None
        return self.build(
            scope,
            repo_path=repo_path,
            output_dir=output_dir,
            source_selection=source_selection,
            _known_vectors=vectors,
        )

    def incremental_update(self, scope: str, **kwargs: Any) -> IndexStatus:
        """Update the vector view, rebuilding on recoverable path failures."""

        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        kwargs = dict(kwargs)
        kwargs["source_selection"] = source_selection

        from ..native_index_authorization import (
            MissingNativeIndexAuthorizationError,
            NativeIndexAuthorizationError,
        )

        try:
            return self._incremental_update_once(scope, **kwargs)
        except MissingNativeIndexAuthorizationError as exc:
            return self._rebuild_after_incremental_failure(scope, kwargs, exc)
        except NativeIndexAuthorizationError:
            # An explicit capability is caller-supplied authority.  Never turn
            # a malformed, foreign-process, or mismatched token into a source
            # rebuild that appears to have accepted it.
            raise
        except Exception as exc:  # noqa: BLE001 - failed deltas must not publish
            return self._rebuild_after_incremental_failure(scope, kwargs, exc)

    def _rebuild_after_incremental_failure(
        self,
        scope: str,
        kwargs: Dict[str, Any],
        exc: Exception,
    ) -> IndexStatus:
        logger.warning("vector: incremental update failed (%s); rebuilding", exc)
        build_kwargs = {
            key: value
            for key, value in kwargs.items()
            if key not in {"last_commit", "previous_artifact_config"}
        }
        status = self.build(scope, **build_kwargs)
        status.metadata["update_mode"] = "full_rebuild"
        status.metadata["incremental_fallback_reason"] = type(exc).__name__
        return status

    def _incremental_update_once(self, scope: str, **kwargs: Any) -> IndexStatus:
        """Validate one delta request and route it to an atomic full rebuild.

        Required kwargs
        ---------------
        repo_path : str
            Absolute path to the repository root.
        output_dir : str
            Directory where the vector index (and incremental state) live.
        last_commit : str
            The git SHA recorded when the index was last fully built.
            Pass an empty string to force a full rebuild.

        Path-based vector persistence cannot safely update the live generation
        in place.  After exact authorization and state validation, this method
        therefore raises a private recoverable signal.  The public wrapper
        rebuilds one complete private generation and switches it atomically.
        """
        from ..native_index_authorization import (
            require_native_index_authorization_preflight,
        )

        native_index_authorization = kwargs.get("native_index_authorization")
        # Reject before constructing an embedding backend. The public wrapper
        # rebuilds only for a missing token and propagates explicit bad tokens.
        require_native_index_authorization_preflight(
            native_index_authorization,
            view_type="vector",
        )

        from pathlib import Path

        from ..index.incremental import IncrementalState

        output_dir: str = kwargs["output_dir"]
        last_commit: str = kwargs.get("last_commit", "")

        from ..index.embedding.artifact_integrity import (
            require_authorized_vector_view,
            require_complete_vector_view,
        )

        require_complete_vector_view(output_dir)
        artifact_identity = self.artifact_identity()
        previous_artifact = kwargs.get("previous_artifact_config")
        if previous_artifact is not None and not isinstance(previous_artifact, dict):
            raise ValueError("previous vector artifact config must be a mapping")
        load_identity = (
            dict(previous_artifact)
            if previous_artifact is not None
            else artifact_identity
        )
        require_authorized_vector_view(
            output_dir,
            native_index_authorization,
            load_identity,
        )

        inc_state = IncrementalState.load(Path(output_dir))
        if inc_state is None:
            raise ValueError("incremental state is missing")
        if not last_commit:
            last_commit = inc_state.last_commit
        if not last_commit or inc_state.last_commit != last_commit:
            raise ValueError(
                "incremental state commit does not match the manifest start commit"
            )
        if inc_state.build_levels != list(self.build_levels):
            raise ValueError("incremental state levels do not match the vector view")
        if inc_state.chunk_store_path != "chunk_store.pkl":
            raise ValueError("incremental state has a non-canonical chunk store path")
        if inc_state.embeddings_cache_path != "embeddings_cache.pkl":
            raise ValueError(
                "incremental state has a non-canonical embeddings cache path"
            )
        expected_index_path = Path(output_dir).expanduser().resolve()
        if (
            not inc_state.index_path
            or Path(inc_state.index_path).expanduser().resolve() != expected_index_path
        ):
            raise ValueError("incremental state points to a different vector view")

        chunk_store_path = Path(output_dir) / "chunk_store.pkl"
        embeddings_cache_path = Path(output_dir) / "embeddings_cache.pkl"

        # Schema-v6 compiler state always uses the canonical JSON/NPZ forms.
        # Legacy pickle-only state is rebuilt through the builder-schema gate.
        chunk_store_json = chunk_store_path.with_suffix(".json")
        emb_cache_json = embeddings_cache_path.with_suffix(".json")
        emb_cache_npz = embeddings_cache_path.with_suffix(".npz")

        has_chunk_store = chunk_store_json.is_file()
        has_emb_cache = emb_cache_json.is_file() and emb_cache_npz.is_file()

        if not has_chunk_store or not has_emb_cache:
            raise ValueError("incremental chunk or embedding state is missing")
        raise _AtomicIncrementalRebuildRequired(
            "in-place vector delta publication is disabled; rebuild one "
            "complete generation"
        )


_ZOEKT_SHARD_TREE_RECEIPT_SCHEMA = "codenib.zoekt-shard-tree.v1"
_ZOEKT_MAX_SOURCE_ENTRIES = 500_000
_ZOEKT_MAX_SOURCE_METADATA_BYTES = 128 * 1024 * 1024
_ZOEKT_MAX_SOURCE_PATH_BYTES = 4_096
_ZOEKT_MAX_SOURCE_PATH_COMPONENTS = 256
_ZOEKT_BLOB_COPY_BYTES = 1024 * 1024
_ZOEKT_PROTECTED_FLAGS = frozenset({"branches", "index", "prefix", "submodules"})


@dataclass(frozen=True, slots=True)
class _ZoektGitTreeEntry:
    mode: str
    object_id: str
    path: str


def _zoekt_hash_field(digest: Any, value: bytes) -> None:
    digest.update(len(value).to_bytes(8, "big"))
    digest.update(value)


def _zoekt_git_env() -> dict[str, str]:
    environment = dict(os.environ)
    environment["GIT_NO_REPLACE_OBJECTS"] = "1"
    return environment


def _zoekt_extra_args(extra_args: object) -> list[str]:
    if type(extra_args) is not list:
        raise TypeError("Zoekt extra_args must be a list of single-token flags")
    selected: list[str] = []
    for argument in extra_args:
        if (
            type(argument) is not str
            or not argument.startswith("-")
            or argument in {"-", "--"}
            or "=" not in argument
            or "\x00" in argument
            or any(character.isspace() for character in argument)
        ):
            raise ValueError(
                "Zoekt extra_args must use single-token flags with = values"
            )
        flag = argument.lstrip("-").partition("=")[0]
        if not flag or flag in _ZOEKT_PROTECTED_FLAGS:
            raise ValueError("Zoekt extra_args cannot override a protected flag")
        selected.append(argument)
    return selected


def _zoekt_source_commit(repo_path: str, requested: object) -> str:
    if requested is None:
        revision = "HEAD^{commit}"
        expected = None
    elif (
        type(requested) is str
        and len(requested) == 40
        and all(character in "0123456789abcdef" for character in requested)
    ):
        revision = f"{requested}^{{commit}}"
        expected = requested
    else:
        raise RuntimeError(
            "Zoekt could not bind an immutable Git source commit; "
            "no Zoekt output was created"
        )

    resolved = subprocess.run(
        ["git", "-C", repo_path, "rev-parse", "--verify", revision],
        check=False,
        capture_output=True,
        env=_zoekt_git_env(),
    )
    try:
        source_commit = resolved.stdout.strip().decode("ascii", errors="strict")
    except UnicodeDecodeError as exc:
        raise RuntimeError(
            "Zoekt could not bind an immutable Git source commit; "
            "no Zoekt output was created"
        ) from exc
    if (
        resolved.returncode != 0
        or len(source_commit) != 40
        or any(character not in "0123456789abcdef" for character in source_commit)
        or (expected is not None and source_commit != expected)
    ):
        raise RuntimeError(
            "Zoekt could not bind an immutable Git source commit; "
            "no Zoekt output was created"
        )
    return source_commit


def _zoekt_commit_tree(
    repo_path: str,
    source_commit: str,
    source_selection: RepositorySourceSelection,
) -> tuple[list[_ZoektGitTreeEntry], str]:
    result = subprocess.run(
        [
            "git",
            "-C",
            repo_path,
            "ls-tree",
            "-rz",
            "--full-tree",
            source_commit,
        ],
        check=False,
        capture_output=True,
        env=_zoekt_git_env(),
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Zoekt could not prove the selected tracked-file surface; "
            "no Zoekt output was created"
        )

    entries: list[_ZoektGitTreeEntry] = []
    paths: set[str] = set()
    excluded_paths: list[str] = []
    metadata_bytes = 0
    tree_digest = hashlib.sha256()
    tree_digest.update(b"codenib.zoekt-commit-tree.v2\0")
    raw_entry_count = 0
    for raw_entry in result.stdout.split(b"\0"):
        if not raw_entry:
            continue
        raw_entry_count += 1
        if raw_entry_count > _ZOEKT_MAX_SOURCE_ENTRIES:
            raise RuntimeError("Zoekt commit tree exceeds its entry limit")
        raw_header, separator, raw_path = raw_entry.partition(b"\t")
        fields = raw_header.split(b" ")
        if not separator or not raw_path or len(fields) != 3:
            raise RuntimeError("Zoekt commit tree has a malformed entry")
        try:
            mode, object_type, object_id = (
                field.decode("ascii", errors="strict") for field in fields
            )
        except UnicodeDecodeError as exc:
            raise RuntimeError("Zoekt commit tree has a malformed entry") from exc
        if len(object_id) != 40 or any(
            character not in "0123456789abcdef" for character in object_id
        ):
            raise RuntimeError("Zoekt commit tree has a malformed object id")
        try:
            relative = repository_relative_source_path(
                repo_path,
                os.fsdecode(raw_path),
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "Zoekt tracked-file surface contains a non-canonical path"
            ) from exc
        encoded_path = os.fsencode(relative)
        if (
            len(encoded_path) > _ZOEKT_MAX_SOURCE_PATH_BYTES
            or len(relative.split("/")) > _ZOEKT_MAX_SOURCE_PATH_COMPONENTS
        ):
            raise RuntimeError("Zoekt commit tree path exceeds its supported limits")
        metadata_bytes += len(encoded_path) + 96
        if metadata_bytes > _ZOEKT_MAX_SOURCE_METADATA_BYTES:
            raise RuntimeError("Zoekt commit tree exceeds its metadata limit")
        if relative in paths:
            raise RuntimeError("Zoekt commit tree contains a duplicate path")
        paths.add(relative)

        visible = repository_path_is_visible(
            relative,
            selection=source_selection,
        )
        if not visible:
            excluded_paths.append(relative)
        elif mode == "160000" and object_type == "commit":
            raise RuntimeError(
                "Zoekt cannot publish a visible gitlink/submodule: " + relative
            )
        elif (mode, object_type) not in {
            ("100644", "blob"),
            ("100755", "blob"),
            ("120000", "blob"),
        }:
            raise RuntimeError(
                "Zoekt commit tree contains an unsupported visible entry: " + relative
            )

        for value in (mode.encode("ascii"), object_id.encode("ascii"), encoded_path):
            _zoekt_hash_field(tree_digest, value)
        if visible:
            entries.append(
                _ZoektGitTreeEntry(
                    mode=mode,
                    object_id=object_id,
                    path=relative,
                )
            )

    if excluded_paths:
        raise RuntimeError(
            "Zoekt cannot prove the repository source selection because "
            "tracked files are excluded: " + ", ".join(excluded_paths[:5])
        )
    return entries, tree_digest.hexdigest()


def _zoekt_index_surface(
    repo_path: str,
    entries: list[_ZoektGitTreeEntry],
    source_selection: RepositorySourceSelection,
) -> None:
    result = subprocess.run(
        ["git", "-C", repo_path, "ls-files", "--stage", "-z"],
        check=False,
        capture_output=True,
        env=_zoekt_git_env(),
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Zoekt could not prove the selected Git index surface; "
            "no Zoekt output was created"
        )
    expected = {entry.path: (entry.mode, entry.object_id) for entry in entries}
    observed: dict[str, tuple[str, str]] = {}
    for raw_entry in result.stdout.split(b"\0"):
        if not raw_entry:
            continue
        raw_header, separator, raw_path = raw_entry.partition(b"\t")
        fields = raw_header.split(b" ")
        if not separator or not raw_path or len(fields) != 3:
            raise RuntimeError("Zoekt Git index has a malformed entry")
        try:
            mode, object_id, stage = (
                field.decode("ascii", errors="strict") for field in fields
            )
            relative = repository_relative_source_path(
                repo_path,
                os.fsdecode(raw_path),
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Zoekt Git index has a malformed entry") from exc
        if not repository_path_is_visible(relative, selection=source_selection):
            continue
        if stage != "0" or relative in observed:
            raise RuntimeError(
                "Zoekt cannot publish because the selected Git index is unmerged"
            )
        observed[relative] = (mode, object_id)
    if observed != expected:
        raise RuntimeError(
            "Zoekt cannot publish because the selected Git index differs "
            "from the immutable commit"
        )


def _zoekt_selected_untracked(
    repo_path: str,
    source_selection: RepositorySourceSelection,
) -> list[str]:
    result = subprocess.run(
        ["git", "-C", repo_path, "ls-files", "--others", "-z"],
        check=False,
        capture_output=True,
        env=_zoekt_git_env(),
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Zoekt could not prove the selected untracked-file surface; "
            "no Zoekt output was created"
        )
    selected: list[str] = []
    for raw_path in result.stdout.split(b"\0"):
        if not raw_path:
            continue
        try:
            relative = repository_relative_source_path(
                repo_path,
                os.fsdecode(raw_path),
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "Zoekt untracked-file surface contains a non-canonical path"
            ) from exc
        if repository_path_is_visible(relative, selection=source_selection):
            selected.append(relative)
    return selected


def _zoekt_read_exact(stream: Any, byte_count: int) -> bytes:
    chunks: list[bytes] = []
    remaining = byte_count
    while remaining:
        chunk = stream.read(remaining)
        if not isinstance(chunk, bytes) or not chunk:
            raise RuntimeError("Zoekt could not read an immutable Git blob")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _zoekt_read_fd_exact(descriptor: int, byte_count: int) -> bytes:
    chunks: list[bytes] = []
    remaining = byte_count
    while remaining:
        chunk = os.read(descriptor, remaining)
        if not chunk:
            raise RuntimeError("Zoekt selected worktree file was truncated")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _zoekt_file_identity(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
        metadata.st_nlink,
    )


def _zoekt_open_parent(repo_path: str, relative: str) -> tuple[int, str]:
    if (
        not hasattr(os, "O_DIRECTORY")
        or not hasattr(os, "O_NOFOLLOW")
        or os.open not in os.supports_dir_fd
        or os.stat not in os.supports_dir_fd
        or os.stat not in os.supports_follow_symlinks
        or os.readlink not in os.supports_dir_fd
    ):
        raise RuntimeError(
            "Zoekt cannot prove lexical worktree containment on this host"
        )
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = -1
    try:
        descriptor = os.open(
            os.path.abspath(os.path.expanduser(repo_path)),
            flags,
        )
        parts = relative.split("/")
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=descriptor)
            opened = os.fstat(child)
            if not stat.S_ISDIR(opened.st_mode):
                os.close(child)
                raise RuntimeError(
                    "Zoekt selected worktree path has a non-directory ancestor: "
                    + relative
                )
            os.close(descriptor)
            descriptor = child
        return descriptor, parts[-1]
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        raise


def _zoekt_verify_regular_blob(
    git_stream: Any,
    blob_size: int,
    parent: int,
    name: str,
    entry: _ZoektGitTreeEntry,
    metadata: os.stat_result,
) -> None:
    expected_executable = entry.mode == "100755"
    if not stat.S_ISREG(metadata.st_mode) or bool(metadata.st_mode & 0o111) != (
        expected_executable
    ):
        raise RuntimeError(
            "Zoekt selected worktree mode differs from the immutable commit: "
            + entry.path
        )
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(name, flags, dir_fd=parent)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            metadata.st_dev,
            metadata.st_ino,
        ):
            raise RuntimeError(
                "Zoekt selected worktree file differs from the immutable commit: "
                + entry.path
            )
        if opened.st_size != blob_size:
            raise RuntimeError(
                "Zoekt selected worktree bytes differ from the immutable commit: "
                + entry.path
            )
        remaining = blob_size
        while remaining:
            chunk_size = min(remaining, _ZOEKT_BLOB_COPY_BYTES)
            expected = _zoekt_read_exact(git_stream, chunk_size)
            actual = _zoekt_read_fd_exact(descriptor, chunk_size)
            if actual != expected:
                raise RuntimeError(
                    "Zoekt selected worktree bytes differ from the immutable "
                    "commit: " + entry.path
                )
            remaining -= chunk_size
        if os.read(descriptor, 1):
            raise RuntimeError(
                "Zoekt selected worktree file grew while it was verified: " + entry.path
            )
        after = os.fstat(descriptor)
        path_after = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if _zoekt_file_identity(after) != _zoekt_file_identity(opened) or (
            path_after.st_dev,
            path_after.st_ino,
        ) != (opened.st_dev, opened.st_ino):
            raise RuntimeError(
                "Zoekt selected worktree file changed while it was verified: "
                + entry.path
            )
    finally:
        os.close(descriptor)


def _zoekt_verify_worktree_blobs(
    repo_path: str,
    entries: list[_ZoektGitTreeEntry],
) -> None:
    if not entries:
        return
    try:
        process = subprocess.Popen(
            ["git", "-C", repo_path, "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            env=_zoekt_git_env(),
        )
    except OSError as exc:
        raise RuntimeError(
            "Zoekt could not open the immutable Git blob surface"
        ) from exc
    succeeded = False
    try:
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("Zoekt could not open the immutable Git blob surface")
        for entry in entries:
            process.stdin.write(entry.object_id.encode("ascii") + b"\n")
            process.stdin.flush()
            header = process.stdout.readline()
            fields = header.rstrip(b"\n").split(b" ")
            if len(fields) != 3:
                raise RuntimeError("Zoekt received a malformed Git blob header")
            try:
                blob_id = fields[0].decode("ascii", errors="strict")
                object_type = fields[1].decode("ascii", errors="strict")
                blob_size = int(fields[2].decode("ascii", errors="strict"))
            except ValueError as exc:
                raise RuntimeError(
                    "Zoekt received a malformed Git blob header"
                ) from exc
            if blob_id != entry.object_id or object_type != "blob" or blob_size < 0:
                raise RuntimeError("Zoekt received the wrong immutable Git blob")

            try:
                parent, name = _zoekt_open_parent(repo_path, entry.path)
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(
                    "Zoekt selected worktree path is missing or not lexical: "
                    + entry.path
                ) from exc
            try:
                try:
                    metadata = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except OSError as exc:
                    raise RuntimeError(
                        "Zoekt selected worktree path is missing: " + entry.path
                    ) from exc
                if entry.mode == "120000":
                    if not stat.S_ISLNK(metadata.st_mode):
                        raise RuntimeError(
                            "Zoekt selected worktree link differs from the "
                            "immutable commit: " + entry.path
                        )
                    target = os.fsencode(os.readlink(name, dir_fd=parent))
                    expected = _zoekt_read_exact(process.stdout, blob_size)
                    after = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    if target != expected or _zoekt_file_identity(
                        after
                    ) != _zoekt_file_identity(metadata):
                        raise RuntimeError(
                            "Zoekt selected worktree link differs from the "
                            "immutable commit: " + entry.path
                        )
                else:
                    _zoekt_verify_regular_blob(
                        process.stdout,
                        blob_size,
                        parent,
                        name,
                        entry,
                        metadata,
                    )
            finally:
                os.close(parent)
            if _zoekt_read_exact(process.stdout, 1) != b"\n":
                raise RuntimeError("Zoekt received a malformed Git blob payload")
        process.stdin.close()
        returncode = process.wait()
        if returncode != 0:
            raise RuntimeError("Zoekt could not read the immutable Git blob surface")
        succeeded = True
    except OSError as exc:
        raise RuntimeError(
            "Zoekt could not verify the immutable Git blob surface"
        ) from exc
    finally:
        if not succeeded:
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            if process.poll() is None:
                process.terminate()
            process.wait()


def _zoekt_shard_tree_receipt(
    output_dir: str,
) -> tuple[dict[str, Any], int, Any]:
    from pathlib import Path

    from .._atomic_directory import (
        capture_directory_ownership,
        directory_ownership_file_records,
        directory_ownership_inventory,
        require_publishable_directory_ownership,
    )

    def require_flat_regular_file(
        relative: str,
        kind: str,
        _mode: int,
        _size: int,
    ) -> None:
        if kind != "file" or "/" in relative:
            raise RuntimeError(
                "Zoekt shard output must be a flat tree of regular files"
            )

    ownership = capture_directory_ownership(
        Path(output_dir),
        allow_empty_root=True,
        entry_policy=require_flat_regular_file,
    )
    require_publishable_directory_ownership(ownership, label="Zoekt shard tree")
    inventory = directory_ownership_inventory(ownership)
    records = directory_ownership_file_records(ownership)
    if len(inventory) != len(records):
        raise RuntimeError("Zoekt shard output contains a non-file entry")
    files = [
        {
            "path": record.path,
            "size": record.size,
            "sha256": record.sha256,
        }
        for record in records
    ]
    shard_count = sum(record.path.endswith(".zoekt") for record in records)
    if shard_count == 0:
        raise RuntimeError("zoekt-git-index produced no .zoekt shards")
    canonical = json.dumps(
        {
            "schema": _ZOEKT_SHARD_TREE_RECEIPT_SCHEMA,
            "files": files,
        },
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    receipt = {
        "schema": _ZOEKT_SHARD_TREE_RECEIPT_SCHEMA,
        "digest": f"sha256:{hashlib.sha256(canonical).hexdigest()}",
        "file_count": len(files),
        "total_bytes": sum(record.size for record in records),
        "files": files,
    }
    return receipt, shard_count, ownership


@dataclass
class ZoektIndexBuilder:
    """Build a Zoekt trigram index by shelling out to ``zoekt-git-index``.

    Zoekt is a Go-based code search engine (https://github.com/sourcegraph/zoekt)
    that indexes source files using a positional trigram index.  We treat it
    as an external tool: ``zoekt-git-index`` writes shard files into
    ``output_dir`` from the repository's tracked files, and the MCP server
    later spawns ``zoekt-webserver`` against that directory to answer
    queries.

    The builder is a *soft* dependency.  If the binary is missing, ``build()``
    raises :class:`RuntimeError` with installation guidance; the
    :class:`IndexCompiler` records the failure in the manifest, and other
    indexes continue building.
    """

    binary: str = "zoekt-git-index"
    extra_args: List[str] = field(default_factory=list)
    source_selection: RepositorySourceSelection = field(
        default_factory=RepositorySourceSelection
    )

    def __post_init__(self) -> None:
        self.source_selection = _snapshot_source_selection(self.source_selection)

    def artifact_identity(self) -> Dict[str, Any]:
        selection = _snapshot_source_selection(self.source_selection)
        return {
            "builder_schema": 3,
            "source_contract": "immutable-git-commit-tree-v2",
            "worktree_contract": "selected-files-match-source-commit-v2",
            "shard_tree_receipt_schema": _ZOEKT_SHARD_TREE_RECEIPT_SCHEMA,
            "submodules": False,
            "source_selection_digest": selection.digest,
        }

    def build(self, scope: str, **kwargs: Any) -> IndexStatus:
        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        if source_selection.exclude_subtrees:
            raise RuntimeError(
                "Zoekt does not support custom repository source selection; "
                "no Zoekt output was created"
            )
        repo_path: str = kwargs["repo_path"]
        output_dir: str = kwargs["output_dir"]
        extra_args = _zoekt_extra_args(self.extra_args)
        source_commit = _zoekt_source_commit(
            repo_path,
            kwargs.get("source_commit"),
        )
        tracked_entries, tracked_digest = _zoekt_commit_tree(
            repo_path,
            source_commit,
            source_selection,
        )
        _zoekt_index_surface(repo_path, tracked_entries, source_selection)
        selected_untracked = _zoekt_selected_untracked(repo_path, source_selection)
        if selected_untracked:
            raise RuntimeError(
                "Zoekt cannot publish because selected untracked files are absent "
                "from its immutable commit: " + ", ".join(selected_untracked[:5])
            )
        _zoekt_verify_worktree_blobs(repo_path, tracked_entries)

        binary_path = shutil.which(self.binary) or (
            self.binary if os.path.isfile(self.binary) else None
        )
        if binary_path is None:
            raise RuntimeError(
                f"Zoekt binary not found: {self.binary!r}. "
                "Run 'make zoekt-tool' and use 'make active-scip-env' for PATH, "
                "or use the official Docker image. "
                "Skipping zoekt index build."
            )

        from pathlib import Path, PurePosixPath

        from .._atomic_directory import (
            PublicationDirectoryReader,
            reopen_authenticated_directory,
        )
        from .._captured_directory import OwnedDirectoryStage
        from ..index.embedding.builders import _PrivateBuildDirectory

        output_path = Path(output_dir).expanduser().absolute()
        publication_stage = OwnedDirectoryStage.prepare(
            output_path,
            allow_empty_destination=True,
        )

        def copy_generation(reader: PublicationDirectoryReader) -> None:
            for record in reader.file_records():
                relative = PurePosixPath(record.path)
                with reader.iter_authenticated_chunks(
                    relative,
                    max_bytes=record.size,
                ) as chunks:
                    publication_stage.write_file(
                        relative,
                        chunks,
                        mode=record.mode,
                        max_bytes=record.size,
                    )

        try:
            with _PrivateBuildDirectory(
                prefix=f".{output_path.name}.generation-build-",
                parent=output_path.parent,
            ) as build_root:
                writer_path = build_root.writer_path
                try:
                    writer_descriptor = int(writer_path.name)
                except ValueError as exc:
                    raise RuntimeError(
                        "Zoekt private writer path has no inherited descriptor"
                    ) from exc
                cmd = [
                    binary_path,
                    "-index",
                    str(writer_path),
                    *extra_args,
                    "-submodules=false",
                    f"-branches={source_commit}",
                    "-prefix=",
                    repo_path,
                ]
                logger.info("Building Zoekt index: %s", " ".join(cmd))
                try:
                    with build_root.path_operation("Zoekt shard generation"):
                        subprocess.run(
                            cmd,
                            check=True,
                            capture_output=True,
                            text=True,
                            env=_zoekt_git_env(),
                            pass_fds=(writer_descriptor,),
                        )
                except subprocess.CalledProcessError as exc:
                    raise RuntimeError(
                        f"zoekt-git-index failed (rc={exc.returncode}): "
                        f"{(exc.stderr or '').strip()}"
                    ) from exc

                (
                    shard_tree_receipt,
                    shard_count,
                    generation_ownership,
                ) = _zoekt_shard_tree_receipt(str(build_root.path))
                reopen_authenticated_directory(
                    build_root.path,
                    generation_ownership,
                    copy_generation,
                )
            publication_stage.publish()
        except BaseException:  # noqa: B036 - preserve publication interruptions
            try:
                publication_stage.discard()
            except BaseException:  # noqa: B036 - retain the generation failure
                logger.exception("Could not isolate failed Zoekt generation stage")
            raise

        return IndexStatus(
            index_type="zoekt",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=scope,
            path=output_dir,
            metadata={
                **self.artifact_identity(),
                "shard_count": shard_count,
                "shard_tree_receipt": shard_tree_receipt,
                "binary": binary_path,
                "tracked_source_count": len(tracked_entries),
                "tracked_source_sha256": tracked_digest,
                "source_commit": source_commit,
            },
        )

    def incremental_update(self, scope: str, **kwargs: Any) -> IndexStatus:
        return self.build(scope, **kwargs)


@dataclass
class SymbolGraphBuilder:
    """Build a registry-backed symbol graph.

    Supports LSP-assisted incremental repair between commits. Every failure
    path -- missing base graph, moved/dirty worktree, absent language server,
    patch error, or an update that verification will not admit -- falls back to
    a full rebuild, so the artifact is always correct and only the cost varies.
    """

    language: str = "python"
    languages: Optional[List[str]] = None
    graph_route: str = "active"
    exclude_patterns: List[str] = field(default_factory=default_exclude_patterns)
    source_selection: RepositorySourceSelection = field(
        default_factory=RepositorySourceSelection
    )
    allow_partial_languages: bool = False
    allow_partial_index: bool = False
    source_coverage_fallback: bool = False
    # Product onboarding may prohibit package-manager/build-system preparation
    # inside the target checkout. Existing index callers retain the historical
    # behavior unless they opt out explicitly.
    allow_project_preparation: bool = True
    # C and C++ have no graph without a build. This allows theirs, which runs
    # in a copy, while the other languages are only read.
    allow_native_build: bool = False
    # Admission control for incremental updates. The default proves nothing and
    # says so, which combined with require_verification=True means the builder
    # behaves exactly like a full rebuild until a real verifier is configured.
    verifier: Optional[UpdateVerifier] = None
    # When True, an update that is not positively verified is discarded and the
    # graph is rebuilt. Callers that knowingly accept unverified incremental
    # results (e.g. a local demo) set this False; the manifest still records
    # that the result was never checked.
    require_verification: bool = True

    def artifact_identity(self) -> Dict[str, Any]:
        source_selection = _snapshot_source_selection(self.source_selection)
        return self._artifact_identity_for_selection(source_selection)

    def _artifact_identity_for_selection(
        self,
        source_selection: RepositorySourceSelection,
    ) -> Dict[str, Any]:
        graph_languages = self.languages or [self.language]
        identity = {
            "builder_schema": 10,
            "languages": list(graph_languages),
            "graph_route": self.graph_route,
            "exclude_patterns": sorted(self.exclude_patterns),
            "allow_partial_languages": self.allow_partial_languages,
            "allow_partial_index": self.allow_partial_index,
            "source_coverage_fallback": self.source_coverage_fallback,
            "allow_project_preparation": self.allow_project_preparation,
            "target_dir": None,
            "repository_filter_policy": REPOSITORY_FILTER_POLICY_VERSION,
            "source_selection_digest": source_selection.digest,
        }
        if self.allow_native_build:
            identity["allow_native_build"] = True
        from ..languages import get_language_spec

        if any(
            (spec := get_language_spec(language)) is not None and spec.key == "python"
            for language in graph_languages
        ):
            from ..scip_interface.pyrefly_provider import select_python_graph_provider

            # A graph built by another provider or release is not reused.
            identity["python_graph_provider"] = select_python_graph_provider().identity
        return identity

    def __post_init__(self) -> None:
        self.source_selection = _snapshot_source_selection(self.source_selection)
        if self.allow_partial_index and not self.source_coverage_fallback:
            raise ValueError(
                "allow_partial_index requires source_coverage_fallback so a "
                "partial compiler artifact cannot be published as complete"
            )

    def _graph_build_options(
        self, repo_path: str, languages: Sequence[str], exclude_patterns: Any
    ) -> Dict[str, Any]:
        """What a full build asks the language router for."""

        options: Dict[str, Any] = {
            "languages": list(languages),
            "project_name": os.path.basename(os.path.abspath(repo_path)),
            "skip_level": None,
            "exclude_patterns": exclude_patterns,
            "graph_route": self.graph_route,
            "capture_artifact_receipts": True,
        }
        if not self.allow_project_preparation:
            options["allow_project_preparation"] = False
            if self.allow_native_build:
                options["allow_native_build"] = True
        if self.allow_partial_index:
            options["allow_partial_index"] = True
        return options

    def _still_failing(
        self, repo_path: str, languages: Sequence[str], exclude_patterns: Any
    ) -> Optional[tuple[Dict[str, str], Dict[str, Any]]]:
        """Build each language a merged graph left out, as a full build would.

        Returns their failures and generation reports, or ``None`` when one
        of them now builds and the graph has to be built in full to take it.
        """

        from ..ls_router import build_graph_for_languages_with_report

        failures: Dict[str, str] = {}
        reports: Dict[str, Any] = {}
        for language in languages:
            with tempfile.TemporaryDirectory(prefix="codenib-retry-") as scratch:
                options = self._graph_build_options(
                    repo_path, [language], exclude_patterns
                )
                try:
                    result = build_graph_for_languages_with_report(
                        repo_path, scratch, allow_partial=True, **options
                    )
                except Exception as exc:  # noqa: BLE001 - a failure is the answer
                    failures[language] = str(exc)
                    continue
            if result.graph is not None:
                logger.info("symbol_graph: full rebuild (%s now builds)", language)
                return None
            failures.update(result.failed_languages or {language: "no graph"})
            reports.update(result.index_generation_reports or {})
        return failures, reports

    def build(self, scope: str, **kwargs: Any) -> IndexStatus:
        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        artifact_identity = self._artifact_identity_for_selection(source_selection)
        repo_path: str = kwargs["repo_path"]
        output_dir: str = kwargs["output_dir"]

        from ..ls_router import build_graph_for_languages_with_report
        from ..scip_interface.query_surface import query_surface_sha256
        from .artifact_fingerprints import (
            graph_output_artifact_fingerprint,
            regular_file_fingerprint,
            scip_decoded_artifact_fingerprints,
        )

        os.makedirs(output_dir, exist_ok=True)
        graph_languages = self.languages or [self.language]
        effective_exclude_patterns = _selection_exclude_hints(
            self.exclude_patterns,
            source_selection,
            repo_path,
        )
        build_kwargs = self._graph_build_options(
            repo_path, graph_languages, effective_exclude_patterns
        )
        result = build_graph_for_languages_with_report(
            repo_path,
            output_dir,
            allow_partial=self.allow_partial_languages,
            **build_kwargs,
        )
        python_report = result.index_generation_reports.get("python", {})
        actual_provider = python_report.get("backend")
        if actual_provider in {"pyrefly", "scip-python"}:
            from ..scip_interface.pyrefly_provider import (
                PYREFLY_PROVIDER,
                PythonGraphProvider,
                pyrefly_identity,
            )

            # Selection is a build request; an automatic pyrefly failure may
            # have produced a scip-python graph. Publish the successful route,
            # so it cannot satisfy a later pyrefly cache identity check.
            version = python_report.get("provider_version")
            if version and actual_provider == PYREFLY_PROVIDER:
                published = pyrefly_identity(version)
            elif version:
                published = f"{actual_provider} {version}"
            else:
                published = PythonGraphProvider(actual_provider).identity
            artifact_identity["python_graph_provider"] = published
        graph_output_receipt = result.graph_output_receipt

        graph = result.graph
        compiler_graph_available = graph is not None and hasattr(graph, "graph")
        compiler_node_count = len(graph.graph.vs) if compiler_graph_available else 0
        compiler_edge_count = len(graph.graph.es) if compiler_graph_available else 0
        if not compiler_graph_available and not self.source_coverage_fallback:
            detail = "; ".join(
                f"{language}: {error}"
                for language, error in result.failed_languages.items()
            )
            suffix = f" ({detail})" if detail else ""
            raise RuntimeError(f"symbol graph builder returned no graph{suffix}")
        if not compiler_graph_available:
            from ..graph.code_graph import CodeGraph
            from ..types import ROOT_NODE

            graph = CodeGraph(repo_path)
            graph.add_root_node(ROOT_NODE)
        elif graph_output_receipt is not None:
            writer_artifact = graph_output_artifact_fingerprint(
                output_dir,
                receipt=graph_output_receipt,
            )
            writer_query_surface = writer_artifact.pop("query_surface_sha256")
            if writer_query_surface != query_surface_sha256(graph):
                raise ValueError(
                    "symbol graph query surface changed after its writer returned"
                )

        compiler_partial_languages = sorted(
            language
            for language, report in result.index_generation_reports.items()
            if report.get("partial") is True
        )
        compiler_index_complete = (
            False
            if not compiler_graph_available
            else (
                all(
                    result.index_generation_reports.get(language, {}).get("complete")
                    is True
                    for language in result.available_languages
                )
                if result.available_languages
                and all(
                    language in result.index_generation_reports
                    for language in result.available_languages
                )
                else None
            )
        )
        fallback_report = None
        if self.source_coverage_fallback:
            from ..git_snapshot import GitSourceSurface
            from ..graph.source_coverage import supplement_graph_source_coverage
            from ..languages import extensions_for_language
            from .artifact_quality import graph_file_paths

            surface = GitSourceSurface.load(repo_path)
            extensions = {
                extension
                for language in graph_languages
                for extension in extensions_for_language(language, "graph")
            }
            coverage_report = supplement_graph_source_coverage(
                graph,
                repo_root=repo_path,
                surface=surface,
                extensions=extensions,
                represented_paths=graph_file_paths(graph),
                exclude_patterns=effective_exclude_patterns,
                source_selection=source_selection,
            )
            if coverage_report.get("coverage_after") != 1.0:
                raise RuntimeError(
                    "source coverage fallback did not cover the requested "
                    "repository surface"
                )
            fallback_report = {
                "compiler_graph_available": compiler_graph_available,
                "compiler_index_complete": compiler_index_complete,
                "compiler_partial_languages": compiler_partial_languages,
                "compiler_nodes": compiler_node_count,
                "compiler_edges": compiler_edge_count,
                **coverage_report,
            }
        (
            source_selection_report,
            lsp_occurrence_artifact,
        ) = _constrain_and_save_selected_graph(
            graph,
            output_dir,
            source_selection,
        )
        graph_output_path = os.path.join(output_dir, "graph.pkl")
        graph_output_receipt = {
            "path": os.path.realpath(graph_output_path),
            **regular_file_fingerprint(graph_output_path),
            "query_surface_sha256": query_surface_sha256(graph),
        }

        node_count = len(graph.graph.vs)
        edge_count = len(graph.graph.es)
        if node_count == 0:
            raise RuntimeError("symbol graph builder returned an empty graph")
        available_languages = (
            list(graph_languages)
            if fallback_report is not None
            else result.available_languages
        )
        scip_decoded_artifacts = scip_decoded_artifact_fingerprints(
            output_dir,
            receipts=result.decoded_input_receipts,
            languages=list(result.available_languages),
            # JS/TS aliases share one router backend and a single-language
            # artifact layout, even when both source languages were requested.
            multi_language_layout=len(result.requested_languages) != 1,
        )
        graph_artifact_receipt = graph_output_artifact_fingerprint(
            output_dir,
            receipt=graph_output_receipt,
        )
        writer_query_surface = graph_artifact_receipt.pop("query_surface_sha256")
        observed_query_surface = query_surface_sha256(graph)
        if writer_query_surface != observed_query_surface:
            raise ValueError(
                "symbol graph query surface changed after its writer returned"
            )
        graph_artifact = graph_artifact_receipt

        from ..graph.health import graph_health

        # The figures describe the graph and never decide the build: a graph
        # they cannot be read from is published without them.
        try:
            health = graph_health(graph.graph)
        except (AttributeError, KeyError, TypeError, ValueError):
            health = None
        for warning in (health or {}).get("warnings", ()):
            logger.warning("Symbol graph: %s", warning)

        return IndexStatus(
            index_type="symbol_graph",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=scope,
            path=output_dir,
            metadata={
                **artifact_identity,
                "node_count": node_count,
                "edge_count": edge_count,
                "language": available_languages[0],
                "available_languages": available_languages,
                "compiler_available_languages": result.available_languages,
                "index_generation_reports": result.index_generation_reports,
                "scip_decoded_artifacts": scip_decoded_artifacts,
                "graph_artifact": graph_artifact,
                "lsp_occurrence_artifact": lsp_occurrence_artifact,
                "query_surface_sha256": observed_query_surface,
                **({"graph_health": health} if health is not None else {}),
                "update_mode": "full_rebuild",
                "partial_index": bool(compiler_partial_languages),
                "failed_languages": result.failed_languages,
                "partial": result.partial,
                **(
                    {"source_coverage_report": fallback_report}
                    if fallback_report is not None
                    else {}
                ),
                "source_selection_report": source_selection_report,
            },
        )

    def incremental_update(self, scope: str, **kwargs: Any) -> IndexStatus:
        """Repair the existing graph from ``last_commit`` to the repo's HEAD.

        Required kwargs
        ---------------
        repo_path : str
            Repository root. Must be checked out at the target commit; the
            patcher reads file bodies from disk.
        output_dir : str
            Directory holding ``graph.pkl``.
        last_commit : str
            Commit the existing graph was built from. Empty forces a rebuild.

        Falls back to :meth:`build` whenever the incremental path is
        unavailable or its result is not admitted.
        """
        source_selection = _source_selection_for_build(
            self.source_selection,
            kwargs.get("source_selection"),
        )
        previous_artifact = kwargs.get("previous_artifact_config")
        if previous_artifact is not None and not isinstance(previous_artifact, dict):
            raise ValueError("previous graph artifact config must be a mapping")
        selection_changed = (
            previous_artifact is None and bool(source_selection.exclude_subtrees)
        ) or (
            previous_artifact is not None
            and previous_artifact.get("source_selection_digest")
            != source_selection.digest
        )

        repo_path: str = kwargs["repo_path"]
        output_dir: str = kwargs["output_dir"]
        last_commit: str = kwargs.get("last_commit", "") or ""

        reason = (
            "source selection changed since the previous graph generation"
            if selection_changed
            else self._incremental_blocker(repo_path, output_dir, last_commit)
        )
        if reason:
            logger.info("symbol_graph: full rebuild (%s)", reason)
            return self.build(
                scope, **{k: v for k, v in kwargs.items() if k != "last_commit"}
            )

        try:
            status = self._patch_graph(
                scope,
                repo_path,
                output_dir,
                last_commit,
                source_selection=source_selection,
            )
        except Exception as exc:  # noqa: BLE001 - any patch failure means rebuild
            logger.warning("symbol_graph: patch failed (%s); rebuilding", exc)
            return self.build(
                scope, **{k: v for k, v in kwargs.items() if k != "last_commit"}
            )

        if status is None:
            return self.build(
                scope, **{k: v for k, v in kwargs.items() if k != "last_commit"}
            )
        return status

    def patch_changed_files(
        self,
        scope: str,
        *,
        repo_path: str,
        output_dir: str,
        changed_files: Dict[str, Any],
        previous_entry: Any,
        source_selection: Optional[RepositorySourceSelection] = None,
    ) -> Optional[IndexStatus]:
        """Rebuild the changed files with the graph's builder. None = rebuild all.

        ``changed_files`` comes from comparing authenticated source
        inventories, not from Git. ``previous_entry`` is the manifest entry of
        the generation being patched: the graph and its positions are read
        through that entry's receipts, so facts kept from them are facts a
        reader of that generation would have accepted. The generation written
        here carries the same receipts as a full build, so every reader that
        accepts a built graph accepts this one.

        Only a Python graph built by pyrefly, which left a symbol table beside
        it, can be patched this way; anything else returns ``None``. In a graph
        that also covers other languages, only its Python part is rebuilt, and
        only when no change can reach another language's build.
        """

        from ..graph.health import graph_health
        from ..graph.incremental.builder_patch import (
            BuilderPatchUnavailable,
            rebuild_changed_files,
        )
        from ..ls_router import _normalize_language_sequence, merged_project_name
        from ..scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME
        from ..scip_interface.pyrefly_provider import (
            PROJECT_CONFIGURATION_FILES,
            PYREFLY_PROVIDER,
            select_python_graph_provider,
        )
        from ..scip_interface.query_surface import query_surface_sha256
        from ..types import NODE_TYPE_FILE
        from .artifact_fingerprints import (
            graph_output_artifact_fingerprint,
            regular_file_fingerprint,
        )
        from .graph_artifact import load_authenticated_graph_generation

        selected = _source_selection_for_build(self.source_selection, source_selection)
        graph_languages = self.languages or [self.language]
        try:
            built = _normalize_language_sequence(
                [str(language) for language in graph_languages],
                graph_route=self.graph_route,
            )
        except ValueError:
            built = []
        # A build of several languages keeps each one's artifacts in
        # graphs/<language>/, names the project after each, and publishes their
        # merged graph with their joined positions
        # (see build_graph_for_languages_with_report).
        combined = len(built) > 1
        python_dir = (
            os.path.join(output_dir, "graphs", "python") if combined else output_dir
        )
        graph_path = os.path.join(output_dir, "graph.pkl")
        symbol_table = os.path.join(python_dir, SYMBOL_TABLE_NAME)
        changed = [
            path
            for kind in ("modified", "added", "deleted")
            for path in changed_files.get(kind, ())
        ] + [path for pair in changed_files.get("renamed", ()) for path in pair]
        config = getattr(previous_entry, "config", None)
        config = config if isinstance(config, dict) else {}
        metadata = getattr(previous_entry, "metadata", None)
        metadata = metadata if isinstance(metadata, dict) else {}
        provider = select_python_graph_provider()
        reason = None
        if self.source_coverage_fallback:
            reason = "source coverage fallback requires a full build"
        elif "python" not in built:
            reason = "only a Python graph can be patched by its builder"
        elif provider.name != PYREFLY_PROVIDER or not provider.ready:
            reason = "the graph builder is not pyrefly"
        elif not os.path.isfile(graph_path) or not os.path.isfile(symbol_table):
            reason = "no graph with a symbol table to patch"
        elif PROJECT_CONFIGURATION_FILES.intersection(changed):
            # These decide which files a build checks and the version every
            # symbol carries; no file's own rebuild shows what they changed.
            reason = "the project's configuration changed"
        elif combined:
            reason = _combined_graph_refusal(built, changed, metadata)
        elif metadata.get("partial") or metadata.get("failed_languages"):
            reason = "the Python graph is partial"
        if reason:
            logger.info("symbol_graph: full rebuild (%s)", reason)
            return None
        failed_languages: Dict[str, str] = {}
        failed_reports: Dict[str, Any] = {}
        if combined and metadata.get("failed_languages"):
            # A fresh build would try them again; if one builds now, so must
            # this update, in full.
            retried = self._still_failing(
                repo_path,
                sorted(metadata["failed_languages"]),
                _selection_exclude_hints(self.exclude_patterns, selected),
            )
            if retried is None:
                return None
            failed_languages, failed_reports = retried

        start = time.monotonic()
        project = os.path.basename(os.path.abspath(repo_path))
        kept_decoded: Dict[str, Any] = {}
        try:
            if config.get("lsp_occurrence_artifact") is None:
                # A full build publishes positions; a patch must keep them.
                raise ValueError("the previous generation recorded no positions")
            if combined:
                # The other languages' decoded inputs are kept as they are, so
                # they must still be the files their build consumed.
                for language, record in dict(
                    config.get("scip_decoded_artifacts") or {}
                ).items():
                    if language == "python":
                        continue
                    relative = record["relative_path"]
                    observed = regular_file_fingerprint(
                        os.path.join(output_dir, relative)
                    )
                    if observed != {"size": record["size"], "sha256": record["sha256"]}:
                        raise ValueError(f"the decoded {language} index changed")
                    kept_decoded[language] = dict(record)
            graph = load_authenticated_graph_generation(
                output_dir,
                config.get("graph_artifact"),
                lsp_occurrence_receipt=config.get("lsp_occurrence_artifact"),
            )
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            logger.info("symbol_graph: full rebuild (%s)", exc)
            return None
        if combined:
            # A changed file another language indexed is that language's.
            files = {
                vertex["name"]
                for vertex in graph.graph.vs
                if vertex["type"] == NODE_TYPE_FILE
            }
            foreign = sorted(
                path
                for path in changed
                if path in files and not path.endswith(_PYTHON_SOURCE_SUFFIXES)
            )
            if foreign:
                logger.info("symbol_graph: full rebuild (%s is not Python)", foreign[0])
                return None
        try:
            stats = rebuild_changed_files(
                graph,
                repo_path,
                changed_files,
                symbol_table=symbol_table,
                exclude_patterns=_selection_exclude_hints(
                    self.exclude_patterns, selected, repo_path
                ),
                project_name=(
                    merged_project_name(project, "python") if combined else project
                ),
            )
        except BuilderPatchUnavailable as exc:
            logger.info("symbol_graph: full rebuild (%s)", exc)
            return None
        except Exception as exc:  # noqa: BLE001 - a full build can still succeed
            # Nothing was written but the symbol table, which a build rewrites.
            logger.warning("symbol_graph: full rebuild (patch failed: %r)", exc)
            return None
        if stats.get("dependents_skipped"):
            # Files that refer into the change were too many to rebuild; the
            # graph may now differ from a fresh build, so build one.
            logger.info("symbol_graph: full rebuild (too many dependent files)")
            return None
        if not stats["files_rebuilt"]:
            # The source changed but the builder checked nothing, so nothing
            # brought the kept symbols to the version this commit gives them.
            logger.info("symbol_graph: full rebuild (no changed file to check)")
            return None

        (
            source_selection_report,
            lsp_occurrence_artifact,
        ) = _constrain_and_save_selected_graph(graph, output_dir, selected)
        # The decoded index on disk describes the previous whole-project run,
        # and so does a merged build's own Python graph.
        for stale in ("index.decoded", "index.scip") + (
            ("graph.pkl", "lsp_index.pkl") if combined else ()
        ):
            try:
                os.unlink(os.path.join(python_dir, stale))
            except OSError:
                pass
        receipt = {
            "path": os.path.realpath(graph_path),
            **regular_file_fingerprint(graph_path),
            "query_surface_sha256": query_surface_sha256(graph),
        }
        graph_artifact = graph_output_artifact_fingerprint(output_dir, receipt=receipt)
        query_surface = graph_artifact.pop("query_surface_sha256")
        try:
            health = graph_health(graph.graph)
        except (AttributeError, KeyError, TypeError, ValueError):
            health = None
        for warning in (health or {}).get("warnings", ()):
            logger.warning("Symbol graph: %s", warning)
        return IndexStatus(
            index_type="symbol_graph",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=scope,
            path=output_dir,
            metadata={
                **self._artifact_identity_for_selection(selected),
                "node_count": len(graph.graph.vs),
                "edge_count": len(graph.graph.es),
                **(
                    {
                        key: metadata[key]
                        for key in (
                            "language",
                            "available_languages",
                            "compiler_available_languages",
                        )
                    }
                    if combined
                    else {
                        "language": "python",
                        "available_languages": ["python"],
                        "compiler_available_languages": ["python"],
                    }
                ),
                "index_generation_reports": {
                    **(
                        {
                            language: report
                            for language, report in dict(
                                metadata["index_generation_reports"]
                            ).items()
                            if language not in metadata.get("failed_languages", {})
                        }
                        if combined
                        else {}
                    ),
                    **failed_reports,
                    "python": {
                        "backend": PYREFLY_PROVIDER,
                        "status": "complete",
                        "complete": True,
                        "partial": False,
                    },
                },
                "scip_decoded_artifacts": kept_decoded,
                "graph_artifact": graph_artifact,
                "lsp_occurrence_artifact": lsp_occurrence_artifact,
                "query_surface_sha256": query_surface,
                **({"graph_health": health} if health is not None else {}),
                "update_mode": "incremental",
                "patch": "builder",
                "patch_stats": stats,
                "patch_seconds": round(time.monotonic() - start, 3),
                "partial_index": False,
                "failed_languages": failed_languages,
                "partial": bool(failed_languages),
                "source_selection_report": source_selection_report,
                # Equal to a fresh build on every commit measured, but that
                # is a measurement: this generation was not compared. It is
                # admitted because CODENIB_GRAPH_INCREMENTAL is not off.
                "verified": False,
                "verification_checked": False,
                "verification_reason": "builder patch admitted by measurement",
            },
        )

    # -- incremental helpers ------------------------------------------------

    def _incremental_blocker(
        self, repo_path: str, output_dir: str, last_commit: str
    ) -> Optional[str]:
        """Return why the incremental path cannot run, or None if it can."""
        if self.source_coverage_fallback:
            return "source coverage fallback requires a provenance-complete rebuild"
        if not last_commit:
            return "no previously indexed commit"
        if not os.path.isfile(os.path.join(output_dir, "graph.pkl")):
            return "no existing graph.pkl to patch"
        head = _git_output(repo_path, "rev-parse", "HEAD")
        if not head:
            return "repository HEAD could not be resolved"
        if head == last_commit:
            return "already at the indexed commit"
        # The patcher reads bodies from the working tree, so a *modified tracked*
        # file would be silently indexed as though it were part of the target
        # commit. Rebuilding is correct and simpler than reasoning about that.
        #
        # Untracked files are deliberately ignored: the index output directory
        # normally lives inside the repo (.codenib_cache/), so counting
        # untracked paths here would report every repo as dirty and disable the
        # incremental path entirely. Untracked files also never appear in the
        # commit-to-commit diff the patcher works from.
        if _git_output(repo_path, "status", "--porcelain", "--untracked-files=no"):
            return "working tree has uncommitted changes to tracked files"
        return None

    def _patch_graph(
        self,
        scope: str,
        repo_path: str,
        output_dir: str,
        last_commit: str,
        *,
        source_selection: Optional[RepositorySourceSelection] = None,
    ) -> Optional[IndexStatus]:
        """Run the LSP patcher over every configured language. None = rebuild."""
        from ..graph.code_graph import CodeGraph
        from ..graph.incremental.graph_patcher import LANGUAGE_EXTENSIONS, GraphPatcher
        from ..graph.incremental.patcher_base import IncrementalPatchRebuildRequired

        graph_path = os.path.join(output_dir, "graph.pkl")
        graph = CodeGraph.load_graph(graph_path)
        occurrence_path = os.path.join(output_dir, "lsp_index.pkl")
        has_prior_occurrence_index = False
        if os.path.isfile(occurrence_path):
            from ..scip_interface.lsp_occurrence_index import SCIPOccurrenceIndex

            # Incremental patching explicitly starts from the prior complete
            # generation.  Keep that handoff local to this path rather than
            # letting the full-build publication helper discover ambient
            # sidecars in its destination directory.
            graph.lsp_occurrence_index = SCIPOccurrenceIndex.load(occurrence_path)
            has_prior_occurrence_index = True
        selected = _source_selection_for_build(
            self.source_selection,
            source_selection,
        )
        graph_languages = self.languages or [self.language]
        head = _git_output(repo_path, "rev-parse", "HEAD")

        started: List[Any] = []
        changed_total = 0
        per_language: Dict[str, Any] = {}
        start = time.monotonic()
        try:
            for lang in graph_languages:
                exts = LANGUAGE_EXTENSIONS.get(lang)
                if not exts:
                    continue
                changed = GraphPatcher.detect_changed_files(
                    repo_path, last_commit, head, extensions=exts
                )
                count = sum(len(paths) for paths in changed.values())
                if not count:
                    continue
                if has_prior_occurrence_index:
                    # GraphPatcher updates graph nodes and edges but has no
                    # occurrence-sidecar delta contract.  Admitting the graph
                    # while republishing the previous occurrence rows would
                    # create a mixed generation, so source changes require a
                    # full rebuild whenever that sidecar exists.
                    logger.info(
                        "symbol_graph: full rebuild requested for %s "
                        "(occurrence index has no incremental update contract)",
                        lang,
                    )
                    return None

                patcher = GraphPatcher(
                    project_root=repo_path, code_graph=graph, language=lang
                )
                # ``patch_files`` owns startup so language-specific contract
                # checks can request a rebuild before an LSP is launched or
                # graph state is mutated.
                started.append(patcher)
                try:
                    per_language[lang] = patcher.patch_files(
                        changed, earlier_commit=last_commit, later_commit=head
                    )
                except IncrementalPatchRebuildRequired as exc:
                    logger.info(
                        "symbol_graph: full rebuild requested for %s (%s)", lang, exc
                    )
                    return None
                changed_total += count
        finally:
            for patcher in started:
                try:
                    patcher.stop_lsp()
                except Exception as exc:  # noqa: BLE001 - shutdown is best-effort
                    logger.warning("symbol_graph: stop_lsp: %s", exc)

        if changed_total == 0:
            logger.info("symbol_graph: no source changes for configured languages")
            result = VerificationResult(
                verified=True,
                checked=True,
                reason="no changed source files for configured languages",
                details={"method": "empty-relevant-diff"},
            )
        else:
            verifier = self.verifier or NullVerifier()
            result = verifier.verify(
                index_type="symbol_graph",
                patched=graph,
                fresh=None,
                context={
                    "repo_path": repo_path,
                    "earlier_commit": last_commit,
                    "later_commit": head,
                    "languages": list(graph_languages),
                },
            )
        if self.require_verification and not result.verified:
            logger.info(
                "symbol_graph: update not admitted (%s); rebuilding", result.reason
            )
            return None

        (
            source_selection_report,
            lsp_occurrence_artifact,
        ) = _constrain_and_save_selected_graph(
            graph,
            output_dir,
            selected,
        )
        elapsed = time.monotonic() - start
        node_count = len(graph.graph.vs)
        return IndexStatus(
            index_type="symbol_graph",
            state=IndexState.FRESH,
            last_built=time.time(),
            age_seconds=0.0,
            scope=scope,
            path=output_dir,
            metadata={
                **self._artifact_identity_for_selection(selected),
                "node_count": node_count,
                "language": graph_languages[0],
                "update_mode": "incremental",
                "changed_files": changed_total,
                "patch_seconds": round(elapsed, 3),
                "earlier_commit": last_commit,
                "later_commit": head,
                "patch_stats": per_language,
                "source_selection_report": source_selection_report,
                "lsp_occurrence_artifact": lsp_occurrence_artifact,
                **result.to_metadata(),
            },
        )


# ---------------------------------------------------------------------------
# Convenience registration
# ---------------------------------------------------------------------------


def register_default_builders(
    registry: IndexBuilderRegistry,
    *,
    languages: Optional[List[str]] = None,
    graph_route: str = "active",
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    embedding_provider: str = "huggingface",
    embedding_endpoint: Optional[str] = None,
    embedding_credential_env: Optional[str] = None,
    embedding_revision: Optional[str] = None,
    embedding_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
    trust_remote_code: Optional[bool] = None,
    embedding_batch_size: Optional[int] = None,
    embedding_max_seq_length: Optional[int] = None,
    exclude_patterns: Optional[List[str]] = None,
    additional_chunk_ignore_dirs: Optional[List[str]] = None,
    source_selection: RepositorySourceSelection = DEFAULT_REPOSITORY_SOURCE_SELECTION,
    allow_partial_graph_languages: bool = False,
    allow_partial_graph_index: bool = False,
    graph_source_coverage_fallback: bool = False,
    allow_graph_project_preparation: bool = True,
    allow_native_graph_build: bool = False,
) -> None:
    """Register all standard index builders with sensible defaults."""
    from ..languages import normalize_graph_language

    selected = _snapshot_source_selection(source_selection)
    langs = languages or ["python"]
    # Swift and Lua are searched but have no symbol graph: one such file must
    # not cost the others theirs. With nothing else, its build says why.
    graph_langs = [
        language for language in langs if normalize_graph_language(language)
    ] or list(langs)
    chunk_ignore_dirs = sorted(set(additional_chunk_ignore_dirs or ()))
    registry.register(
        "bm25",
        BM25IndexBuilder(
            languages=langs,
            additional_ignore_dirs=chunk_ignore_dirs,
            source_selection=selected,
        ),
    )

    embedding_provider = normalize_provider(embedding_provider)
    embedding_kwargs: Dict[str, Any] = {}
    embedding_runtime_kwargs: Dict[str, Any] = {}
    if embedding_provider == "huggingface":
        load_policy = resolve_embedding_load_policy(
            embedding_model,
            revision=embedding_revision,
            trust_remote_code=trust_remote_code,
        )
        if load_policy.trust_remote_code:
            embedding_kwargs = {"model_kwargs": {"trust_remote_code": True}}
        if embedding_batch_size is not None:
            embedding_runtime_kwargs["default_batch_size"] = embedding_batch_size
        if embedding_max_seq_length is not None:
            embedding_kwargs["max_seq_length"] = embedding_max_seq_length
        if load_policy.revision is not None:
            embedding_kwargs["revision"] = load_policy.revision
    elif any(
        value is not None
        for value in (
            embedding_revision,
            trust_remote_code,
            embedding_batch_size,
            embedding_max_seq_length,
        )
    ):
        raise ValueError(
            "Hugging Face load options cannot be used with a remote embedding provider"
        )

    registry.register(
        "vector",
        VectorIndexBuilder(
            languages=langs,
            embedding_model=embedding_model,
            embedding_provider=embedding_provider,
            embedding_dimension=embedding_dimension,
            embedding_kwargs=embedding_kwargs,
            embedding_endpoint=embedding_endpoint,
            embedding_credential_env=embedding_credential_env,
            embedding_runtime_kwargs=embedding_runtime_kwargs,
            additional_ignore_dirs=chunk_ignore_dirs,
            source_selection=selected,
        ),
    )
    registry.register(
        "symbol_graph",
        SymbolGraphBuilder(
            language=graph_langs[0],
            languages=graph_langs,
            graph_route=graph_route,
            allow_partial_languages=allow_partial_graph_languages,
            allow_partial_index=allow_partial_graph_index,
            source_coverage_fallback=graph_source_coverage_fallback,
            allow_project_preparation=allow_graph_project_preparation,
            allow_native_build=allow_native_graph_build,
            exclude_patterns=(
                list(exclude_patterns)
                if exclude_patterns is not None
                else default_exclude_patterns()
            ),
            source_selection=selected,
        ),
    )
    # Zoekt is registered unconditionally; build() raises a clear error at
    # invocation time if the binary is unavailable so the IndexCompiler can
    # mark the entry as failed without aborting other index builds.
    registry.register("zoekt", ZoektIndexBuilder(source_selection=selected))
