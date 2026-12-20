# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Open the local index of one checkout for a single command."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .._source_cleanup import SourceBindingCleanupOwner
from ..compiler.cache_lock import compiler_cache_lock
from ..compiler.manifest import RepoManifest
from ..compiler.manifest_source import (
    capture_repository_source_for_manifest,
    require_manifest_source_identity,
)
from ..index.embedding.artifact_integrity import (
    _mint_trusted_local_vector_authorization,
)
from ..source_fingerprint import lexical_repository_path
from .context import ServerContext


@contextmanager
def open_local_context(
    manifest_path: str | Path, *, views: Iterable[str]
) -> Iterator[ServerContext]:
    """Load *views* of a local index, bound to the source they were built from.

    The same rules hold as for the MCP server: the checkout must still contain
    the indexed source, byte for byte, and only a vector view captured under the
    compiler lock is parsed. ``ValueError`` means that the source has changed.
    """

    path = Path(manifest_path).resolve()
    selected = frozenset(views)
    owner = SourceBindingCleanupOwner()
    context: ServerContext | None = None
    try:
        with compiler_cache_lock(path.parent):
            manifest = RepoManifest.load(str(path))
            source = capture_repository_source_for_manifest(
                lexical_repository_path(manifest.repo_path),
                manifest,
                exclude_roots=(path.parent,),
                _source_owner=owner.retain,
            )
            require_manifest_source_identity(
                source.authenticated_identity_snapshot(),
                manifest,
                label="repository",
                mismatch_message="the source has changed since it was indexed",
            )
            authorization = None
            if "vector" in selected and manifest.index_is_current("vector"):
                entry = manifest.indexes["vector"]
                authorization = _mint_trusted_local_vector_authorization(
                    entry.path,
                    entry.config,
                    evidence=(
                        "local-admin-cli-intent",
                        "source-content-fingerprint-v2-bound",
                        "captured-vector-tree-subject",
                    ),
                )
            context = ServerContext.load(
                manifest,
                views=selected,
                native_index_authorization=authorization,
                source_binding=source,
            )
            context._local_manifest_path = path
        yield context
    finally:
        try:
            if context is not None:
                context.close()
        finally:
            owner.close()


__all__ = ["open_local_context"]
