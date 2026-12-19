#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""
Code chunking module with both file-level and repository-level functionality.
This file maintains backward compatibility with the old API and adds repository processing.
"""

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Set

# Import from the new modular code chunking system
from .code_chunking import CodeChunk, create_chunker
from .languages import (
    chunker_languages,
    extensions_for_language,
    normalize_chunker_language,
)
from .log_utils import get_logger
from .paths import user_state_dir
from .repository_filters import (
    DEFAULT_IGNORED_DIRS,
    git_ignored_paths,
    path_is_within,
    repository_path_is_visible,
)
from .repository_source_selection import (
    RepositorySourceSelection,
    repository_relative_source_path,
)
from .source_fingerprint import RepositorySourceBinding, RepositorySourceFileRecord
from .utils import is_test_file

logger = get_logger(__name__)


@dataclass
class RepoChunkingConfig:
    """Configuration for repository chunking."""

    languages: List[str] = field(default_factory=list)
    # File type configurations
    python_extensions: Optional[Set[str]] = None
    cpp_extensions: Optional[Set[str]] = None
    csharp_extensions: Optional[Set[str]] = None
    rust_extensions: Optional[Set[str]] = None
    go_extensions: Optional[Set[str]] = None
    java_extensions: Optional[Set[str]] = None
    ruby_extensions: Optional[Set[str]] = None
    php_extensions: Optional[Set[str]] = None
    kotlin_extensions: Optional[Set[str]] = None
    swift_extensions: Optional[Set[str]] = None
    scala_extensions: Optional[Set[str]] = None
    lua_extensions: Optional[Set[str]] = None
    javascript_extensions: Optional[Set[str]] = None
    typescript_extensions: Optional[Set[str]] = None

    # Directory filtering
    ignore_dirs: Set[str] = None
    include_dirs: Set[str] = None  # If specified, only these dirs will be processed
    source_selection: RepositorySourceSelection = field(
        default_factory=RepositorySourceSelection
    )

    # File filtering
    ignore_patterns: Set[str] = None
    max_file_size_mb: float = 10.0  # Skip files larger than this
    filter_tests: bool = True  # Skip test files by default
    skip_minified: bool = True  # Skip minified/bundled files
    minified_line_threshold: int = 10000  # Max chars per line before a file is minified

    def __post_init__(self):
        """Initialize default values."""
        if type(self.source_selection) is not RepositorySourceSelection:
            raise TypeError("source_selection must be a RepositorySourceSelection")
        # Retain a detached snapshot.  RepositorySourceSelection is frozen, but
        # callers can still bypass dataclass guards with object.__setattr__.
        self.source_selection = RepositorySourceSelection(
            self.source_selection.exclude_subtrees
        )

        if not self.languages:
            self.languages = []

        if self.python_extensions is None:
            self.python_extensions = extensions_for_language("python", "chunker")

        if self.cpp_extensions is None:
            self.cpp_extensions = extensions_for_language("cpp", "chunker")

        if self.csharp_extensions is None:
            self.csharp_extensions = extensions_for_language("csharp", "chunker")

        if self.rust_extensions is None:
            self.rust_extensions = extensions_for_language("rust", "chunker")

        if self.go_extensions is None:
            self.go_extensions = extensions_for_language("go", "chunker")

        if self.java_extensions is None:
            self.java_extensions = extensions_for_language("java", "chunker")

        if self.ruby_extensions is None:
            self.ruby_extensions = extensions_for_language("ruby", "chunker")

        if self.php_extensions is None:
            self.php_extensions = extensions_for_language("php", "chunker")

        if self.kotlin_extensions is None:
            self.kotlin_extensions = extensions_for_language("kotlin", "chunker")

        if self.swift_extensions is None:
            self.swift_extensions = extensions_for_language("swift", "chunker")

        if self.scala_extensions is None:
            self.scala_extensions = extensions_for_language("scala", "chunker")

        if self.lua_extensions is None:
            self.lua_extensions = extensions_for_language("lua", "chunker")

        if self.javascript_extensions is None:
            self.javascript_extensions = extensions_for_language(
                "javascript", "chunker"
            )

        if self.typescript_extensions is None:
            self.typescript_extensions = extensions_for_language(
                "typescript", "chunker"
            )

        if self.ignore_dirs is None:
            self.ignore_dirs = set(DEFAULT_IGNORED_DIRS)

        if self.ignore_patterns is None:
            self.ignore_patterns = {
                ".*",
                "*.pyc",
                "*.pyo",
                "*.pyd",
                "*.so",
                "*.dll",
                "*.exe",
                "*.o",
                "*.obj",
                "*~",
                "*.bak",
                "*.tmp",
                "*.min.js",
                "*.min.css",
                "*.min.mjs",
                "*.bundle.js",
                "*.bundle.mjs",
            }


# For backward compatibility, expose the old class name
class CodeChunker:
    """
    Unified code chunker that supports both file-level and repository-level processing.
    Maintains backward compatibility with the old API while adding repository functionality.
    """

    def __init__(
        self,
        language: str = "python",
        repo_config: Optional[RepoChunkingConfig] = None,
        max_lines_per_chunk: Optional[int] = None,
        chunk_depth: int = 2,
        include_header_epilogue: bool = False,
        l2_level_exclusive: bool = True,
        skeleton_mode: bool = False,
        include_l2_in_file_skeleton: bool = True,
    ):
        """
        Initialize the code chunker for a specific language.

        Args:
            language: Programming language to parse ('python', 'cpp', 'java', etc.)
            repo_config: Configuration for repository-level chunking. Uses defaults if
                None.
            max_lines_per_chunk: Maximum number of lines per emitted chunk.
                Default: None (no splitting)
            chunk_depth: Depth of AST traversal (1=top-level only, 2=include methods)
            include_header_epilogue: Whether to include file headers and epilogues.
                Default: False
            l2_level_exclusive: When chunk_depth is 2, whether to omit L1 container
                nodes (classes/structs/impls) and emit only L2 members. Default: True.
            skeleton_mode: Emit signature-only skeletons instead of full bodies when True.
            include_l2_in_file_skeleton: When chunk_depth is 0, include member
                signatures in file-level skeletons. Default: True.
        """
        self.language = normalize_chunker_language(language) or language
        self.max_lines_per_chunk = max_lines_per_chunk
        self.chunk_depth = chunk_depth
        self.include_header_epilogue = include_header_epilogue
        self.l2_level_exclusive = l2_level_exclusive
        self.skeleton_mode = skeleton_mode
        self.include_l2_in_file_skeleton = include_l2_in_file_skeleton
        self._chunker = create_chunker(
            language,
            max_lines_per_chunk=self.max_lines_per_chunk,
            chunk_depth=self.chunk_depth,
            include_header_epilogue=self.include_header_epilogue,
            l2_level_exclusive=self.l2_level_exclusive,
            skeleton_mode=self.skeleton_mode,
            include_l2_in_file_skeleton=self.include_l2_in_file_skeleton,
        )
        if repo_config is None:
            repo_config = RepoChunkingConfig()
        if not repo_config.languages:
            repo_config.languages = [self.language]
        self.repo_config = repo_config
        self._chunkers = {self.language: self._chunker}  # Cache chunkers by language
        self.nodes = (
            []
        )  # List of node IDs in code graph format (dir/file.py:A.b(), dir/file.py:A)

    def chunk_file(
        self,
        file_path: str,
        relative_path: Optional[str] = None,
        skeleton_mode: Optional[bool] = None,
    ):
        """
        Chunk a code file into function/class level pieces.

        Args:
            file_path: Path to the code file to chunk
            relative_path: Relative path for node_id generation. If None, uses file_path.
            skeleton_mode: Override instance-level skeleton setting. When True, chunk content
                contains signatures only.

        Returns:
            List of CodeChunk objects
        """
        chunks = self._chunker.chunk_file(
            file_path, relative_path=relative_path, skeleton_mode=skeleton_mode
        )
        # Collect unique node IDs from chunks
        self._update_nodes_from_chunks(chunks)
        return chunks

    def save_chunks_to_json(self, chunks, output_path: str):
        """Save chunks to a JSON file."""
        return self._chunker.save_chunks_to_json(chunks, output_path)

    def print_chunk_summary(self, chunks):
        """Print a summary of the generated chunks."""
        return self._chunker.print_chunk_summary(chunks)

    # Repository-level methods
    def chunk_repository(
        self,
        repo_path: str,
        *,
        strict: bool = False,
        regular_files_only: bool = False,
    ) -> List[CodeChunk]:
        """
        Chunk all relevant files in a repository.

        Args:
            repo_path: Path to the repository root.
                Languages come from RepoChunkingConfig; when empty they are inferred
                from file extensions present in the repo.
            strict: Raise when any discovered source file cannot be chunked instead
                of returning a partial repository result.
            regular_files_only: Discover only lexical regular files, as required
                by native vector producer documents. Symlink aliases are excluded
                before content reads; final producer validation remains required.

        Returns:
            List of CodeChunk objects from all processed files

        Raises:
            ValueError: If repo_path doesn't exist or languages are unsupported
        """
        repo_path = Path(repo_path).resolve()
        if not repo_path.exists():
            raise ValueError(f"Repository path does not exist: {repo_path}")

        if not repo_path.is_dir():
            raise ValueError(f"Repository path is not a directory: {repo_path}")

        source_selection = self._source_selection_snapshot()
        languages = self.repo_config.languages or self._detect_repo_language(
            repo_path,
            source_selection=source_selection,
            regular_files_only=regular_files_only,
        )

        logger.info(f"Chunking repository: {repo_path}")
        logger.info(f"Target languages: {', '.join(languages)}")

        # Discover files
        files_to_process = self._discover_files(
            repo_path,
            languages,
            source_selection=source_selection,
            regular_files_only=regular_files_only,
        )
        logger.info(f"Found {len(files_to_process)} files to process")

        # Process files
        all_chunks = []
        processed_count = 0

        for file_path, language in files_to_process:
            try:
                chunks = self._chunk_file_with_language(file_path, language, repo_path)
                all_chunks.extend(chunks)
                processed_count += 1

            except Exception as e:
                if strict:
                    relative = file_path.relative_to(repo_path).as_posix()
                    raise RuntimeError(
                        f"Failed to chunk repository source {relative}: {e}"
                    ) from e
                logger.warning(f"Failed to process {file_path}: {e}")
                continue

        self._require_selected_chunks(
            all_chunks,
            source_selection,
            repository_root=repo_path,
        )

        logger.info(
            f"Successfully processed {processed_count}/{len(files_to_process)} files"
        )
        logger.info(f"Generated {len(all_chunks)} total chunks")

        # Collect unique node IDs from all chunks
        self._update_nodes_from_chunks(all_chunks)
        logger.info(f"Collected {len(self.nodes)} unique nodes")

        return all_chunks

    def chunk_changed_files(
        self, repo_path: str, keep: Collection[str]
    ) -> tuple[List[CodeChunk], List[str]]:
        """Chunk every repository file that is not in *keep*.

        Returns the chunks and the paths of all source files, those of *keep*
        included, in the order :meth:`chunk_repository` would read them. A
        file that cannot be chunked is an error, as in its strict mode.
        """

        root = Path(repo_path).resolve(strict=True)
        source_selection = self._source_selection_snapshot()
        languages = self.repo_config.languages or self._detect_repo_language(
            root, source_selection=source_selection
        )
        chunks: List[CodeChunk] = []
        paths: List[str] = []
        for file_path, language in self._discover_files(
            root, languages, source_selection=source_selection
        ):
            relative = file_path.relative_to(root).as_posix()
            paths.append(relative)
            if relative in keep:
                continue
            try:
                chunks.extend(self._chunk_file_with_language(file_path, language, root))
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to chunk repository source {relative}: {exc}"
                ) from exc
        self._require_selected_chunks(chunks, source_selection, repository_root=root)
        self._update_nodes_from_chunks(chunks)
        return chunks, paths

    def chunk_repository_source(
        self,
        repository_source: RepositorySourceBinding,
        *,
        check_cancelled: Callable[[], None] | None = None,
    ) -> List[CodeChunk]:
        """Chunk one retained repository generation without path-based reads.

        The binding supplies the complete authenticated file inventory and all
        source bytes.  Discovery, filtering, decoding, and parsing therefore
        operate on that fixed generation even when the repository is also
        visible through a mutable public pathname.
        """

        if type(repository_source) is not RepositorySourceBinding:
            raise TypeError(
                "authenticated repository chunking requires an exact source binding"
            )
        if check_cancelled is not None and not callable(check_cancelled):
            raise TypeError("authenticated repository cancellation must be callable")

        if check_cancelled is not None:
            check_cancelled()
        source_identity = repository_source.authenticated_identity_snapshot(
            check_cancelled=check_cancelled,
        )
        if check_cancelled is not None:
            check_cancelled()
        source_selection = self._source_selection_snapshot()
        if source_identity.source_selection != source_selection:
            raise RuntimeError(
                "authenticated repository selection differs from chunker policy"
            )
        records = tuple(source_identity.file_records)
        languages = self.repo_config.languages or self._detect_source_languages(
            records,
            source_selection=source_selection,
            check_cancelled=check_cancelled,
        )
        extension_to_language = self._extension_language_map(languages)
        selected: List[tuple[RepositorySourceFileRecord, str]] = []
        for record in records:
            if check_cancelled is not None:
                check_cancelled()
            if self._source_record_is_selected(
                record,
                extension_to_language=extension_to_language,
                repository_root=source_identity.root,
                source_selection=source_selection,
            ):
                selected.append(
                    (record, extension_to_language[Path(record.path).suffix])
                )

        logger.info("Chunking authenticated repository: %s", source_identity.root)
        logger.info("Target languages: %s", ", ".join(languages))
        logger.info("Found %d authenticated files to process", len(selected))

        chunks: List[CodeChunk] = []
        with repository_source.read_session(check_cancelled=check_cancelled):
            for record, language in selected:
                if check_cancelled is not None:
                    check_cancelled()
                payload = repository_source.read_bytes(
                    record.path,
                    max_bytes=max(1, record.size),
                )
                if len(payload) != record.size:
                    raise RuntimeError(
                        "authenticated repository source returned the wrong byte count"
                    )
                source_text = (
                    payload.decode("utf-8", errors="replace")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                )
                if self.repo_config.skip_minified and self._is_minified_source(
                    source_text,
                    path=record.path,
                    check_cancelled=check_cancelled,
                ):
                    continue
                try:
                    chunks.extend(
                        self._chunk_source_with_language(
                            source_text,
                            record.path,
                            language,
                        )
                    )
                except Exception as exc:
                    raise RuntimeError(
                        "Failed to chunk authenticated repository source "
                        f"{record.path}: {exc}"
                    ) from exc
                if check_cancelled is not None:
                    check_cancelled()

        if check_cancelled is not None:
            check_cancelled()
        self._require_selected_chunks(
            chunks,
            source_selection,
            repository_root=source_identity.root,
            check_cancelled=check_cancelled,
        )
        self._update_nodes_from_chunks(
            chunks,
            check_cancelled=check_cancelled,
        )
        logger.info("Generated %d authenticated source chunks", len(chunks))
        return chunks

    def get_repository_stats(self, repo_path: str) -> Dict[str, Any]:
        """
        Get statistics about the repository without processing files.

        Args:
            repo_path: Path to the repository root.
                Languages come from RepoChunkingConfig; when empty they are inferred.

        Returns:
            Dictionary containing repository statistics
        """
        repo_path = Path(repo_path).resolve()
        if not repo_path.exists():
            raise ValueError(f"Repository path does not exist: {repo_path}")

        source_selection = self._source_selection_snapshot()
        languages = self.repo_config.languages or self._detect_repo_language(
            repo_path,
            source_selection=source_selection,
        )
        files_to_process = self._discover_files(
            repo_path,
            languages,
            source_selection=source_selection,
        )

        stats = {
            "repo_path": str(repo_path),
            "total_files": len(files_to_process),
            "languages": list(languages),
            "files_by_language": {},
            "total_size_mb": 0.0,
        }

        # Group by language and calculate sizes
        for file_path, language in files_to_process:
            if language not in stats["files_by_language"]:
                stats["files_by_language"][language] = []

            file_size = file_path.stat().st_size / (1024 * 1024)  # MB
            stats["files_by_language"][language].append(
                {
                    "path": str(file_path.relative_to(repo_path)),
                    "size_mb": round(file_size, 3),
                }
            )
            stats["total_size_mb"] += file_size

        stats["total_size_mb"] = round(stats["total_size_mb"], 3)

        # Add counts by language
        for language in stats["files_by_language"]:
            count = len(stats["files_by_language"][language])
            logger.debug(f"  {language}: {count} files")

        return stats

    def print_repository_summary(self, chunks: List[CodeChunk]):
        """Print a summary of all chunks from the repository."""
        if not chunks:
            logger.info("No chunks generated")
            return

        logger.info(f"\n=== Repository Chunk Summary ===")
        logger.info(f"Total chunks: {len(chunks)}")

        # Group by file
        chunks_by_file = {}
        chunk_types = {}

        for chunk in chunks:
            if chunk.file not in chunks_by_file:
                chunks_by_file[chunk.file] = []
            chunks_by_file[chunk.file].append(chunk)

            # Count chunk types
            chunk_types[chunk.chunk_type] = chunk_types.get(chunk.chunk_type, 0) + 1

        logger.info(f"Files processed: {len(chunks_by_file)}")
        logger.info("Chunk types:")
        for chunk_type, count in sorted(chunk_types.items()):
            logger.info(f"  {chunk_type}: {count}")

        logger.info(f"\nChunks per file:")
        for file_path, file_chunks in chunks_by_file.items():
            rel_path = Path(file_path).name  # Just show filename for brevity
            logger.info(f"  {rel_path}: {len(file_chunks)} chunks")

    def _extension_language_map(self, languages: List[str]) -> Dict[str, str]:
        """Map configured extensions to normalized chunker languages."""

        extension_to_language: Dict[str, str] = {}
        for language in languages:
            normalized = normalize_chunker_language(language)
            if normalized is None:
                logger.warning("Language %r not supported yet", language)
                continue
            for extension in self._extensions_for_chunker_language(normalized):
                extension_to_language[extension] = normalized
        return extension_to_language

    def _source_record_is_selected(
        self,
        record: RepositorySourceFileRecord,
        *,
        extension_to_language: Dict[str, str],
        repository_root: Path,
        source_selection: RepositorySourceSelection,
    ) -> bool:
        """Apply repository discovery policy to one authenticated file record."""

        if type(record) is not RepositorySourceFileRecord:
            raise TypeError("authenticated repository file record is invalid")
        relative = Path(record.path)
        if (
            relative.is_absolute()
            or not record.path
            or relative.as_posix() != record.path
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise RuntimeError("authenticated repository file path is not canonical")
        if not source_selection.allows(record.path) or not repository_path_is_visible(
            relative
        ):
            raise RuntimeError(
                "authenticated repository binding exposed an excluded source path"
            )
        if any(
            not self._should_include_directory(Path(part))
            for part in relative.parts[:-1]
        ):
            return False
        if not self._should_process_file_path(
            repository_root / relative,
            extension_to_language,
        ):
            return False
        file_size_mb = record.size / (1024 * 1024)
        return file_size_mb <= self.repo_config.max_file_size_mb

    def _discover_files(
        self,
        repo_path: Path,
        languages: List[str],
        *,
        source_selection: Optional[RepositorySourceSelection] = None,
        regular_files_only: bool = False,
    ) -> List[tuple]:
        """
        Discover all relevant code files in the repository.

        Args:
            repo_path: Path to repository root
            languages: List of languages to look for

        Returns:
            List of (file_path, language) tuples
        """
        files_to_process = []
        selected = (
            self._source_selection_snapshot()
            if source_selection is None
            else source_selection
        )
        if type(selected) is not RepositorySourceSelection:
            raise TypeError("source_selection must be a RepositorySourceSelection")

        extension_to_language = self._extension_language_map(languages)
        ignored = frozenset(git_ignored_paths(repo_path))

        # Walk through repository
        for root, dirs, files in os.walk(repo_path):
            root_path = Path(root)

            # Filter directories
            dirs[:] = [
                directory
                for directory in dirs
                if selected.allows(
                    (root_path / directory).relative_to(repo_path).as_posix()
                )
                and repository_path_is_visible(
                    (root_path / directory).relative_to(repo_path)
                )
                and not path_is_within(
                    (root_path / directory).relative_to(repo_path).as_posix(),
                    ignored,
                )
                and self._should_include_directory(root_path / directory)
            ]

            # Process files in current directory
            for file_name in files:
                file_path = root_path / file_name

                relative_path = file_path.relative_to(repo_path)
                if (
                    selected.allows(relative_path.as_posix())
                    and repository_path_is_visible(relative_path)
                    and not path_is_within(relative_path.as_posix(), ignored)
                    and (
                        not regular_files_only
                        or self._is_lexical_regular_file(file_path)
                    )
                    and self._should_process_file(file_path, extension_to_language)
                ):
                    language = extension_to_language[file_path.suffix]
                    files_to_process.append((file_path, language))

        return sorted(
            files_to_process,
            key=lambda item: item[0].relative_to(repo_path).as_posix(),
        )

    @staticmethod
    def _is_lexical_regular_file(file_path: Path) -> bool:
        """Early discovery filter, not a replacement for producer attestation."""
        try:
            regular = stat.S_ISREG(file_path.lstat().st_mode)
            if regular and file_path.resolve(strict=True) == file_path.absolute():
                return True
        except (OSError, RuntimeError):
            pass
        logger.debug("Skipping noncanonical/nonregular source: %s", file_path)
        return False

    def _should_include_directory(self, dir_path: Path) -> bool:
        """Check if a directory should be included in processing."""
        dir_name = dir_path.name

        # Skip ignored directories
        if dir_name in self.repo_config.ignore_dirs:
            return False

        # If include_dirs is specified, only include those
        if self.repo_config.include_dirs:
            return dir_name in self.repo_config.include_dirs

        return True

    def _should_process_file(
        self, file_path: Path, extension_to_language: Dict[str, str]
    ) -> bool:
        """Check if a file should be processed."""
        if not self._should_process_file_path(file_path, extension_to_language):
            return False

        # Check file size
        try:
            file_size_mb = file_path.stat().st_size / (1024 * 1024)
            if file_size_mb > self.repo_config.max_file_size_mb:
                logger.debug(f"Skipping large file ({file_size_mb:.1f}MB): {file_path}")
                return False
        except OSError:
            return False

        # Check for minified/bundled files
        if self.repo_config.skip_minified:
            if self._is_minified_file(file_path):
                return False

        return True

    def _should_process_file_path(
        self, file_path: Path, extension_to_language: Dict[str, str]
    ) -> bool:
        """Apply source filters that do not require file contents or metadata."""
        if file_path.suffix not in extension_to_language:
            return False

        # Check ignore patterns (basic pattern matching)
        file_name = file_path.name
        for pattern in self.repo_config.ignore_patterns:
            if pattern.startswith("*") and file_name.endswith(pattern[1:]):
                return False
            elif pattern.endswith("*") and file_name.startswith(pattern[:-1]):
                return False
            elif pattern == file_name:
                return False

        # Check if test files should be filtered
        if self.repo_config.filter_tests:
            if is_test_file(str(file_path)):
                return False

        return True

    def _is_minified_file(self, file_path: Path) -> bool:
        """Detect minified/bundled files by checking for extremely long lines.

        Minified JS/CSS bundles pack thousands of statements onto a single
        line, producing chunks that each contain the entire file content.
        These have no semantic search value and cause massive slowdowns
        during embedding (e.g. babel's Makefile.js: 131KB in 3 lines →
        ~480 duplicate chunks each hitting the 8192-token cap).
        """
        try:
            with open(file_path, "r", errors="replace") as f:
                return self._has_minified_line(f, path=str(file_path))
        except OSError as exc:
            logger.debug(
                "Unable to inspect file for minification, treating as not minified: %s (%s)",
                file_path,
                exc,
            )
        return False

    def _is_minified_source(
        self,
        source: str,
        *,
        path: str,
        check_cancelled: Callable[[], None] | None = None,
    ) -> bool:
        """Apply the shared long-line policy to already-read source text."""

        return self._has_minified_line(
            source.splitlines(keepends=True),
            path=path,
            check_cancelled=check_cancelled,
        )

    def _has_minified_line(
        self,
        lines: Iterable[str],
        *,
        path: str,
        check_cancelled: Callable[[], None] | None = None,
    ) -> bool:
        """Return whether a streamed or retained source has an oversized line."""

        threshold = self.repo_config.minified_line_threshold
        for line in lines:
            if check_cancelled is not None:
                check_cancelled()
            if len(line) > threshold:
                logger.debug(
                    "Skipping minified file (line > %d chars): %s",
                    threshold,
                    path,
                )
                return True
        return False

    def _chunk_file_with_language(
        self, file_path: Path, language: str, repo_path: Optional[Path] = None
    ) -> List[CodeChunk]:
        """
        Chunk a single file using the appropriate language chunker.

        Args:
            file_path: Path to the file to chunk
            language: Programming language of the file
            repo_path: Repository root path (for relative path calculation)

        Returns:
            List of CodeChunk objects
        """
        # Get or create chunker for this language
        if language not in self._chunkers:
            self._chunkers[language] = create_chunker(
                language,
                max_lines_per_chunk=self.max_lines_per_chunk,
                chunk_depth=self.chunk_depth,
                include_header_epilogue=self.include_header_epilogue,
                l2_level_exclusive=self.l2_level_exclusive,
                skeleton_mode=self.skeleton_mode,
                include_l2_in_file_skeleton=self.include_l2_in_file_skeleton,
            )

        chunker = self._chunkers[language]

        # Calculate relative path if repo_path is provided
        if repo_path:
            relative_path = file_path.relative_to(repo_path).as_posix()
            # Pass relative path to chunker for proper node_id generation
            return chunker.chunk_file(
                str(file_path),
                relative_path=relative_path,
                skeleton_mode=self.skeleton_mode,
            )
        else:
            return chunker.chunk_file(str(file_path), skeleton_mode=self.skeleton_mode)

    def _chunk_source_with_language(
        self,
        source: str,
        relative_path: str,
        language: str,
    ) -> List[CodeChunk]:
        """Chunk authenticated text through the configured language parser."""

        if language not in self._chunkers:
            self._chunkers[language] = create_chunker(
                language,
                max_lines_per_chunk=self.max_lines_per_chunk,
                chunk_depth=self.chunk_depth,
                include_header_epilogue=self.include_header_epilogue,
                l2_level_exclusive=self.l2_level_exclusive,
                skeleton_mode=self.skeleton_mode,
                include_l2_in_file_skeleton=self.include_l2_in_file_skeleton,
            )
        return self._chunkers[language].chunk_source(
            source,
            file_path=relative_path,
            relative_path=relative_path,
            skeleton_mode=self.skeleton_mode,
        )

    def _extensions_for_chunker_language(self, language: str) -> Set[str]:
        """Return configured repository extensions for a chunker language."""

        normalized = normalize_chunker_language(language)
        if normalized is None:
            return set()
        attr_name = f"{normalized}_extensions"
        extensions = getattr(self.repo_config, attr_name, None)
        return set(extensions or ())

    def chunk_swebench_instance(
        self,
        instance: Dict[str, Any],
        cache_dir: Optional[str] = None,
        languages: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Chunk a SWE-bench instance repository.

        Args:
            instance: SWE-bench instance dictionary containing repo, base_commit,
                instance_id, etc.
            cache_dir: Directory to cache repositories. Defaults to ~/.codenib
            languages: List of languages to process. If None, uses repository's
                primary language

        Returns:
            Dictionary containing instance info, repo path, and chunks
        """
        from .dataset.swebench import SwebenchDataset

        if cache_dir is None:
            cache_dir = str(user_state_dir())

        dataset_obj = SwebenchDataset(root=cache_dir, repo_root=cache_dir)
        dataset_obj.process_instance(instance)
        repo_path = dataset_obj.get_repo_path(instance)

        # Auto-detect primary language if not specified
        if languages is None:
            languages = self._detect_repo_language(Path(repo_path))

        logger.info(f"Processing SWE-bench instance: {instance['instance_id']}")
        logger.info(f"Repository: {instance['repo']}")
        logger.info(f"Base commit: {instance['base_commit']}")
        logger.info(f"Repository path: {repo_path}")

        # Chunk the repository
        previous_languages = list(self.repo_config.languages)
        self.repo_config.languages = languages
        try:
            chunks = self.chunk_repository(repo_path)
        finally:
            self.repo_config.languages = previous_languages

        # Return comprehensive information
        result = {
            "instance_id": instance["instance_id"],
            "repo": instance["repo"],
            "base_commit": instance["base_commit"],
            "problem_statement": instance.get("problem_statement", ""),
            "repo_path": repo_path,
            "chunks": chunks,
            "languages": languages,
            "total_chunks": len(chunks),
            "chunk_summary": self._get_chunk_summary_dict(chunks),
            "nodes": self.nodes.copy(),  # Include collected nodes
        }

        return result

    def _detect_repo_language(
        self,
        repo_path: Path,
        *,
        source_selection: Optional[RepositorySourceSelection] = None,
        regular_files_only: bool = False,
    ) -> List[str]:
        """
        Auto-detect the primary programming language(s) in a repository.

        Args:
            repo_path: Path to the repository

        Returns:
            List of detected languages
        """
        selected = (
            self._source_selection_snapshot()
            if source_selection is None
            else source_selection
        )
        if type(selected) is not RepositorySourceSelection:
            raise TypeError("source_selection must be a RepositorySourceSelection")

        language_extensions = {
            language: self._extensions_for_chunker_language(language)
            for language in chunker_languages()
        }

        detected_languages = set()

        # Count files by extension
        extension_counts = {}
        ignored = frozenset(git_ignored_paths(repo_path))
        for root, dirs, files in os.walk(repo_path):
            root_path = Path(root)
            dirs[:] = [
                directory
                for directory in dirs
                if selected.allows(
                    (root_path / directory).relative_to(repo_path).as_posix()
                )
                and repository_path_is_visible(
                    (root_path / directory).relative_to(repo_path)
                )
                and not path_is_within(
                    (root_path / directory).relative_to(repo_path).as_posix(),
                    ignored,
                )
                and self._should_include_directory(root_path / directory)
            ]

            for file in files:
                file_path = root_path / file
                relative_path = file_path.relative_to(repo_path)
                if (
                    selected.allows(relative_path.as_posix())
                    and repository_path_is_visible(relative_path)
                    and not path_is_within(relative_path.as_posix(), ignored)
                    and file_path.suffix
                    and (
                        not regular_files_only
                        or self._is_lexical_regular_file(file_path)
                    )
                ):
                    extension_counts[file_path.suffix] = (
                        extension_counts.get(file_path.suffix, 0) + 1
                    )

        # Map extensions to languages
        for language, extensions in language_extensions.items():
            if any(ext in extension_counts for ext in extensions):
                detected_languages.add(language)

        # Default to Python if no languages detected or if Python is present
        if not detected_languages or "python" in detected_languages:
            detected_languages.add("python")

        result = list(detected_languages)
        logger.info(f"Detected languages: {result}")
        return result

    def _detect_source_languages(
        self,
        records: tuple[RepositorySourceFileRecord, ...],
        *,
        source_selection: RepositorySourceSelection,
        check_cancelled: Callable[[], None] | None = None,
    ) -> List[str]:
        """Infer languages from one authenticated repository inventory."""

        extension_counts: Dict[str, int] = {}
        for record in records:
            if check_cancelled is not None:
                check_cancelled()
            if type(record) is not RepositorySourceFileRecord:
                raise TypeError("authenticated repository file record is invalid")
            relative = Path(record.path)
            if (
                not source_selection.allows(record.path)
                or not repository_path_is_visible(relative)
                or any(
                    not self._should_include_directory(Path(part))
                    for part in relative.parts[:-1]
                )
            ):
                continue
            if relative.suffix:
                extension_counts[relative.suffix] = (
                    extension_counts.get(relative.suffix, 0) + 1
                )

        detected = {
            language
            for language in chunker_languages()
            if any(
                extension in extension_counts
                for extension in self._extensions_for_chunker_language(language)
            )
        }
        if not detected or "python" in detected:
            detected.add("python")
        result = sorted(detected)
        logger.info("Detected authenticated source languages: %s", result)
        return result

    def _source_selection_snapshot(self) -> RepositorySourceSelection:
        """Capture the exact source policy used for one repository operation."""

        selected = self.repo_config.source_selection
        if type(selected) is not RepositorySourceSelection:
            raise TypeError("source_selection must be a RepositorySourceSelection")
        return RepositorySourceSelection(selected.exclude_subtrees)

    @staticmethod
    def _require_selected_chunks(
        chunks: List[CodeChunk],
        source_selection: RepositorySourceSelection,
        *,
        repository_root: Path,
        check_cancelled: Callable[[], None] | None = None,
    ) -> None:
        """Reject any chunk whose lexical repository path escaped selection."""

        if not source_selection.exclude_subtrees:
            return
        for chunk in chunks:
            if check_cancelled is not None:
                check_cancelled()
            source_path = getattr(chunk, "file", None)
            try:
                relative_path = repository_relative_source_path(
                    repository_root,
                    source_path,
                )
                allowed = source_selection.allows(relative_path)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(
                    "repository chunk has a non-canonical source path: "
                    f"{source_path!r}"
                ) from exc
            if not allowed:
                raise RuntimeError(
                    "repository source selection leaked excluded chunk: "
                    f"{relative_path}"
                )

    def _get_chunk_summary_dict(self, chunks: List[CodeChunk]) -> Dict[str, Any]:
        """Get a dictionary summary of chunks (for JSON serialization)."""
        if not chunks:
            return {}

        chunk_types = {}
        files_processed = set()

        for chunk in chunks:
            files_processed.add(chunk.file)
            chunk_types[chunk.chunk_type] = chunk_types.get(chunk.chunk_type, 0) + 1

        return {
            "total_chunks": len(chunks),
            "files_processed": len(files_processed),
            "chunk_types": chunk_types,
        }

    def save_swebench_chunks(self, swebench_result: Dict[str, Any], output_path: str):
        """
        Save SWE-bench chunking result to JSON file.

        Args:
            swebench_result: Result from chunk_swebench_instance()
            output_path: Path to save the JSON file
        """
        import json

        # Create a serializable version (excluding chunks content for size)
        save_data = {
            "instance_id": swebench_result["instance_id"],
            "repo": swebench_result["repo"],
            "base_commit": swebench_result["base_commit"],
            "problem_statement": swebench_result["problem_statement"],
            "repo_path": swebench_result["repo_path"],
            "languages": swebench_result["languages"],
            "total_chunks": swebench_result["total_chunks"],
            "chunk_summary": swebench_result["chunk_summary"],
            "chunks_preview": [
                {
                    "file": chunk.file,
                    "chunk_type": chunk.chunk_type,
                    "name": chunk.name,
                    "start_line": chunk.start_line,
                    "end_line": chunk.end_line,
                    "content_length": len(chunk.content),
                }
                for chunk in swebench_result["chunks"][
                    :10
                ]  # Save preview of first 10 chunks
            ],
        }

        try:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(save_data, f, indent=2, ensure_ascii=False)
            logger.info(f"SWE-bench chunking result saved to {output_path}")
        except Exception as e:
            logger.error(f"Error saving SWE-bench result: {e}")

    def _update_nodes_from_chunks(
        self,
        chunks: List[CodeChunk],
        *,
        check_cancelled: Callable[[], None] | None = None,
    ):
        """
        Update the nodes list with unique node IDs from chunks.

        Args:
            chunks: List of CodeChunk objects to extract node IDs from
        """
        # Extract node_ids from chunks, filtering for symbolic nodes (not just file paths)
        new_node_ids = set()
        for chunk in chunks:
            if check_cancelled is not None:
                check_cancelled()
            if chunk.node_id and ":" in chunk.node_id:
                # Only include nodes that have symbols (contain ':')
                # This excludes header/epilogue chunks which just use file paths
                new_node_ids.add(chunk.node_id)

        # Add new unique node IDs to the nodes list
        existing_nodes = set(self.nodes)
        for node_id in new_node_ids:
            if check_cancelled is not None:
                check_cancelled()
            if node_id not in existing_nodes:
                self.nodes.append(node_id)

    def clear_nodes(self):
        """Clear the collected nodes list."""
        self.nodes.clear()
