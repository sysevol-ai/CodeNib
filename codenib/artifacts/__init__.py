# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Portable repository-context artifacts."""

from __future__ import annotations

import importlib
from typing import Any

# Each name loads its own submodule on first use: the local Wiki's start
# needs only ``runtime``, not the archive, GitHub and strict-view code.
_EXPORTS = {
    "CONTEXT_ARTIFACT_MANIFEST": "context",
    "CONTEXT_ARTIFACT_SCHEMA": "context",
    "ContextArtifactBinding": "runtime",
    "ContextArtifactResult": "context",
    "GitHubArtifactFetchResult": "github",
    "GitHubArtifactRecord": "github",
    "MCP_CONFIG_HOSTS": "mcp_config",
    "PORTABLE_CONTEXT_VIEWS": "context",
    "PlannedBm25View": "strict_bm25",
    "PlannedContextArtifact": "strict_context",
    "PlannedContextView": "strict_context",
    "PlannedVectorView": "strict_vector",
    "SourceBindingCleanupOwner": "runtime",
    "SourceTrust": "portable_views",
    "VerifiedContextArtifact": "runtime",
    "bind_context_artifact": "runtime",
    "bind_context_artifact_reader": "runtime",
    "extract_context_artifact_archive": "archive",
    "fetch_github_context_artifact": "github",
    "normalize_owned_query_view": "portable_views",
    "normalize_owned_query_view_strict": "strict_bm25",
    "plan_bm25_view_strict": "strict_bm25",
    "plan_context_artifact_strict": "strict_context",
    "publish_planned_bm25_view_strict": "strict_bm25",
    "publish_planned_context_artifact_strict": "strict_context",
    "query_context_artifact": "runtime",
    "query_context_artifact_reader": "runtime",
    "recapture_bm25_view_strict": "strict_bm25",
    "recapture_vector_view_strict": "strict_vector",
    "render_artifact_mcp_config": "mcp_config",
    "resolve_github_context_artifact": "github",
    "stage_context_artifact": "context",
    "stage_context_artifact_strict": "strict_context",
    "validate_content_bound_portable_query_view_reader": "portable_views",
    "validate_portable_query_view": "portable_views",
    "verify_context_artifact": "runtime",
}

__all__ = [
    "CONTEXT_ARTIFACT_MANIFEST",
    "CONTEXT_ARTIFACT_SCHEMA",
    "PORTABLE_CONTEXT_VIEWS",
    "ContextArtifactResult",
    "ContextArtifactBinding",
    "GitHubArtifactFetchResult",
    "GitHubArtifactRecord",
    "MCP_CONFIG_HOSTS",
    "PlannedBm25View",
    "PlannedContextArtifact",
    "PlannedContextView",
    "PlannedVectorView",
    "SourceTrust",
    "SourceBindingCleanupOwner",
    "VerifiedContextArtifact",
    "bind_context_artifact",
    "bind_context_artifact_reader",
    "extract_context_artifact_archive",
    "fetch_github_context_artifact",
    "normalize_owned_query_view",
    "normalize_owned_query_view_strict",
    "plan_bm25_view_strict",
    "plan_context_artifact_strict",
    "publish_planned_bm25_view_strict",
    "publish_planned_context_artifact_strict",
    "query_context_artifact",
    "query_context_artifact_reader",
    "recapture_bm25_view_strict",
    "recapture_vector_view_strict",
    "validate_portable_query_view",
    "resolve_github_context_artifact",
    "render_artifact_mcp_config",
    "stage_context_artifact",
    "stage_context_artifact_strict",
    "validate_content_bound_portable_query_view_reader",
    "verify_context_artifact",
]


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
