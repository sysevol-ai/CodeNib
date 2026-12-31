# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import gc
import importlib
import inspect
import json
import os
import pickle
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

import codenib.artifacts.portable_views as portable_views_module
from codenib._atomic_directory import (
    PublicationDirectoryReader,
    capture_directory_ownership,
    reopen_authenticated_directory,
)
from codenib._bounded_json import canonical_json_array_chunks
from codenib.artifacts import normalize_owned_query_view, validate_portable_query_view
from codenib.compiler.artifact_fingerprints import bm25_artifact_file_fingerprints
from codenib.index.embedding.artifact_integrity import (
    VECTOR_PERSISTENCE_SCHEMA,
    capture_authenticated_vector_view,
    vector_config_artifact_record,
    vector_level_artifact_records,
)
from codenib.native_index_authorization import _mint_trusted_local_admin_authorization
from codenib.provider_routes import resolve_inference_route
from codenib.source_fingerprint import (
    RepositoryChangedError,
    RepositorySourceBinding,
    RepositorySourceIdentitySnapshot,
    capture_repository_source,
)

_VECTOR_CONFIG = {
    "builder_schema": 2,
    "embedding_model": "test/model",
    "embedding_provider": "huggingface",
    "embedding_dimension": 4,
    "dimension": 4,
    "embedding_kwargs": {},
    "index_metric": "ip",
}
_MODEL_SUFFIX = "test__model"
_REVISION = "a" * 40


def _authorize_vector_runtime(path: Path, semantic_contract: dict[str, object]):
    """Mint the exact process-local capability used by real FAISS load tests."""

    with capture_authenticated_vector_view(path) as view:
        return _mint_trusted_local_admin_authorization(
            view.ownership,
            view_type="vector",
            semantic_contract=semantic_contract,
            evidence=(
                "portable-vector-runtime-contract-test",
                "captured-vector-tree-subject",
            ),
        )


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _canonical_json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            indent=2,
            sort_keys=True,
            separators=(",", ": "),
        )
        + "\n"
    ).encode("utf-8")


def _repository(root: Path) -> tuple[Path, Path]:
    repo = root / "repo"
    repo.mkdir(parents=True)
    source = repo / "sample.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    return repo, source


def _bm25_view(
    root: Path,
    *,
    documents: list[dict[str, object]] | None = None,
    metadata: dict[str, object] | None = None,
) -> tuple[Path, Path]:
    repo, _source = _repository(root)
    bm25 = root / "state" / "bm25"
    bm25.mkdir(parents=True)
    (bm25 / "documents.json").write_text(
        json.dumps(documents or []),
        encoding="utf-8",
    )
    (bm25 / "bm25_metadata.json").write_text(
        json.dumps(metadata or {}),
        encoding="utf-8",
    )
    return repo, bm25


def _write_faiss(
    path: Path,
    *,
    count: int = 1,
    dimension: int = 4,
    metric: str = "ip",
    index_type: str = "flat",
    trained: bool = True,
) -> None:
    faiss = importlib.import_module("faiss")
    numpy = importlib.import_module("numpy")
    if metric == "ip":
        quantizer = faiss.IndexFlatIP(dimension)
        metric_type = faiss.METRIC_INNER_PRODUCT
    else:
        quantizer = faiss.IndexFlatL2(dimension)
        metric_type = faiss.METRIC_L2
    if index_type == "ivf":
        index = faiss.IndexIVFFlat(quantizer, dimension, max(1, count), metric_type)
    else:
        index = quantizer
    if count:
        vectors = numpy.arange(count * dimension, dtype="float32").reshape(
            count, dimension
        )
        if index_type == "ivf":
            if trained:
                index.train(vectors)
            else:
                index.ntotal = count
        if index_type != "ivf" or trained:
            index.add(vectors)
    faiss.write_index(index, str(path))


def _vector_view(
    root: Path,
    repo: Path,
    *,
    document_format: str,
    document_bytes: bytes | None = None,
) -> Path:
    vector = root / "state" / "vector"
    level = vector / "l2"
    level.mkdir(parents=True)
    documents_path = level / f"documents_{_MODEL_SUFFIX}.{document_format}"
    if document_bytes is not None:
        documents_path.write_bytes(document_bytes)
    elif document_format == "pkl":
        with documents_path.open("wb") as handle:
            pickle.dump(
                [
                    SimpleNamespace(
                        page_content="VALUE = 1",
                        metadata={
                            "file": str(repo / "sample.py"),
                            "node_id": "sample.py",
                        },
                    )
                ],
                handle,
            )
    else:
        documents_path.write_text(
            json.dumps(
                [
                    {
                        "page_content": "VALUE = 1",
                        "metadata": {"file": "sample.py", "node_id": "sample.py"},
                    }
                ]
            ),
            encoding="utf-8",
        )
    _write_faiss(level / f"index_{_MODEL_SUFFIX}.faiss")
    config = {
        "embedding_model": "test/model",
        "embedding_provider": "huggingface",
        "dimension": 4,
        "index_type": "flat",
        "index_metric": "ip",
        "l0_documents": 0,
        "l2_documents": 1,
        "persistence_schema": VECTOR_PERSISTENCE_SCHEMA,
        "level_artifacts": {
            "l2": vector_level_artifact_records(
                level,
                _MODEL_SUFFIX,
                documents_file=documents_path.name,
            )
        },
    }
    (vector / f"config_{_MODEL_SUFFIX}.json").write_text(
        json.dumps(config),
        encoding="utf-8",
    )
    return vector


def _refresh_level_record(vector: Path, level: str = "l2") -> None:
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    documents = next(
        path
        for path in (
            vector / level / f"documents_{_MODEL_SUFFIX}.json",
            vector / level / f"documents_{_MODEL_SUFFIX}.pkl",
        )
        if path.is_file()
    )
    config["level_artifacts"][level] = vector_level_artifact_records(
        vector / level,
        _MODEL_SUFFIX,
        documents_file=documents.name,
    )
    config_path.write_text(json.dumps(config), encoding="utf-8")


def _schema6_identity(
    *,
    metric: str = "ip",
    revision: str = _REVISION,
) -> dict[str, object]:
    options = {"revision": revision, "trust_remote_code": False}
    route = resolve_inference_route(
        operation="embeddings",
        provider="huggingface",
        model="test/model",
        dimension=4,
        compatibility_options=options,
    )
    return {
        "builder_schema": 6,
        "embedding_model": route.model,
        "embedding_provider": route.provider,
        "embedding_dimension": 4,
        "dimension": 4,
        "embedding_endpoint": route.endpoint,
        "embedding_kwargs": route.compatibility_options,
        "embedding_route": route.public_identity(),
        "embedding_fingerprint": route.compatibility_fingerprint,
        "index_metric": metric,
        "levels": ["l2"],
    }


def _production_vector_view(
    root: Path,
    *,
    index_type: str = "flat",
    metric: str = "ip",
) -> tuple[Path, Path, dict[str, object]]:
    repo, _source = _repository(root)
    vector = _vector_view(root, repo, document_format="json")
    level = vector / "l2"
    _write_faiss(
        level / f"index_{_MODEL_SUFFIX}.faiss",
        metric=metric,
        index_type=index_type,
    )
    identity = _schema6_identity(metric=metric)
    (level / f"config_{_MODEL_SUFFIX}.json").write_text(
        json.dumps(
            {
                "embedding_model": "test/model",
                "embedding_provider": "huggingface",
                "embedding_revision": _REVISION,
                "dimension": 4,
                "index_type": index_type,
                "index_metric": metric,
                "level": "l2",
                "num_documents": 1,
            }
        ),
        encoding="utf-8",
    )
    documents = level / f"documents_{_MODEL_SUFFIX}.json"
    config = {
        "embedding_model": "test/model",
        "embedding_provider": "huggingface",
        "embedding_revision": _REVISION,
        "dimension": 4,
        "index_type": index_type,
        "index_metric": metric,
        "l0_documents": 0,
        "l2_documents": 1,
        "persistence_schema": VECTOR_PERSISTENCE_SCHEMA,
        "level_artifacts": {
            "l2": vector_level_artifact_records(
                level,
                _MODEL_SUFFIX,
                documents_file=documents.name,
            )
        },
        "artifact": identity,
    }
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    view_config = {
        **identity,
        "document_count": {"l2": 1},
        "persistence_config_fingerprint": vector_config_artifact_record(
            vector,
            _MODEL_SUFFIX,
        ),
    }
    if index_type != "flat":
        view_config["index_type"] = index_type
    return repo, vector, view_config


def _refresh_view_fingerprint(
    vector: Path,
    view_config: dict[str, object],
) -> None:
    view_config["persistence_config_fingerprint"] = vector_config_artifact_record(
        vector,
        _MODEL_SUFFIX,
    )


def test_normalize_bm25_rewrites_project_root_and_refreshes_fingerprints(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    bm25 = tmp_path / "state" / "bm25"
    bm25.mkdir(parents=True)
    (bm25 / "documents.json").write_text("[]\n", encoding="utf-8")
    (bm25 / "bm25_metadata.json").write_text(
        json.dumps({"project_root": str(repo), "max_k": 128}),
        encoding="utf-8",
    )

    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )

    metadata = json.loads((bm25 / "bm25_metadata.json").read_text(encoding="utf-8"))
    assert metadata["project_root"] == "source"
    assert adjustments == {
        "artifact_file_fingerprints": bm25_artifact_file_fingerprints(bm25)
    }


def test_normalize_bm25_keeps_known_tokenizer_and_rejects_unknown(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(tmp_path / "known", metadata={"tokenizer": "code-v2"})
    normalize_owned_query_view(bm25, repo_path=repo, view_type="bm25", view_config={})
    metadata = json.loads((bm25 / "bm25_metadata.json").read_text(encoding="utf-8"))
    assert metadata["tokenizer"] == "code-v2"

    for index, bad in enumerate(("code-v9", [], {})):
        repo, bm25 = _bm25_view(tmp_path / f"bad{index}", metadata={"tokenizer": bad})
        with pytest.raises(ValueError, match="tokenizer is invalid"):
            normalize_owned_query_view(
                bm25, repo_path=repo, view_type="bm25", view_config={}
            )


def test_normalize_bm25_rejects_unicode_escaped_secret_metadata(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    (bm25 / "documents.json").write_text(
        '[{"page_content":"safe","metadata":{"x\\u002dapi\\u002dkey":"value"}}]',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="secret field"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )


def test_normalize_bm25_does_not_scan_semantic_page_content(tmp_path: Path) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "example Authorization: Bearer documentation-token",
                "metadata": {"file": "sample.py"},
            }
        ],
    )

    normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )


@pytest.mark.parametrize("extra", ["extra.json", "nested/extra.txt"])
def test_normalize_bm25_rejects_every_extra_entry(
    tmp_path: Path,
    extra: str,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    path = bm25 / extra
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unexpected (file|directory)"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )


def test_normalize_bm25_rejects_source_symlink_component(tmp_path: Path) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "outside",
                "metadata": {"file": "linked/outside.py"},
            }
        ],
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside.py").write_text("OUTSIDE = 1\n", encoding="utf-8")
    (repo / "linked").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="stable contained source"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )


def test_portable_view_validator_detects_source_symlink_swap(tmp_path: Path) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
    )
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    outside = tmp_path / "outside.py"
    outside.write_text("OUTSIDE = 1\n", encoding="utf-8")
    (repo / "sample.py").unlink()
    (repo / "sample.py").symlink_to(outside)

    with pytest.raises(ValueError, match="stable contained source"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config=adjustments,
        )


@pytest.mark.parametrize("leak", ["path", "secret"])
def test_portable_bm25_validator_rejects_decoded_metadata_without_mutation(
    tmp_path: Path,
    leak: str,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
    )
    normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    documents_path = bm25 / "documents.json"
    documents = json.loads(documents_path.read_text(encoding="utf-8"))
    secret = "decoded-runtime-secret"
    documents[0]["metadata"]["innocent_note"] = str(repo) if leak == "path" else secret
    documents_path.write_bytes(_canonical_json_bytes(documents))
    view_config = {"artifact_file_fingerprints": bm25_artifact_file_fingerprints(bm25)}
    before = _tree(bm25)

    with pytest.raises(ValueError, match="build-machine path|configured credential"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config=view_config,
            environ={"MODELS_TOKEN": secret},
        )

    assert _tree(bm25) == before


def test_portable_bm25_accepts_contained_relative_source_symlink(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "alias.py"},
            }
        ],
    )
    (repo / "alias.py").symlink_to("sample.py")

    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    validate_portable_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config=adjustments,
    )


def test_portable_bm25_rejects_contained_source_symlink_swap_and_restore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "alias.py"},
            }
        ],
    )
    alias = repo / "alias.py"
    alias.symlink_to("sample.py")
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    import codenib._contained_source as contained_source_module

    real_verify = contained_source_module._BoundRepositoryFile.verify
    calls = 0

    def swap_then_restore(binding) -> None:
        nonlocal calls
        calls += 1
        if calls != 2:
            return real_verify(binding)
        alias.unlink()
        alias.symlink_to("../outside.py")
        try:
            return real_verify(binding)
        finally:
            alias.unlink()
            alias.symlink_to("sample.py")

    monkeypatch.setattr(
        contained_source_module._BoundRepositoryFile,
        "verify",
        swap_then_restore,
    )

    with pytest.raises(ValueError, match="stable contained source"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config=adjustments,
        )

    assert calls == 2


def test_portable_bm25_requires_complete_file_fingerprints(tmp_path: Path) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )

    for view_config in (None, {}, {"artifact_file_fingerprints": {}}):
        with pytest.raises(ValueError, match="view config|complete artifact"):
            validate_portable_query_view(
                bm25,
                repo_path=repo,
                view_type="bm25",
                view_config=view_config,
            )


def test_portable_bm25_rejects_metadata_max_k_mismatched_with_view_config(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
        metadata={"project_root": "source", "max_k": 99, "language": "english"},
    )
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )

    with pytest.raises(ValueError, match="max_k does not match"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={**adjustments, "max_k": 17},
        )


def test_vector_persistence_semantics_rejects_nonexact_json_without_traversal() -> None:
    class TrapDict(dict[str, object]):
        calls = 0

        def items(self):  # type: ignore[no-untyped-def]
            type(self).calls += 1
            raise AssertionError("hostile mapping was traversed")

    for config in (TrapDict(), {"nested": TrapDict()}):
        TrapDict.calls = 0
        with pytest.raises(ValueError, match="bounded exact JSON objects"):
            portable_views_module.validate_portable_vector_persistence_semantics(
                config,
                {},
            )
        assert TrapDict.calls == 0


def test_portable_bm25_rejects_documents_replaced_after_authentication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
    )
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    import codenib.artifacts.portable_views as portable_views_module

    real_authenticate = portable_views_module._OwnedViewReader.authenticate
    replaced = False

    def replace_after_authentication(reader, path, expected, **kwargs):
        nonlocal replaced
        result = real_authenticate(reader, path, expected, **kwargs)
        if Path(path).name == "documents.json" and not replaced:
            replaced = True
            Path(path).write_bytes(_canonical_json_bytes([]))
        return result

    monkeypatch.setattr(
        portable_views_module._OwnedViewReader,
        "authenticate",
        replace_after_authentication,
    )

    with pytest.raises(RuntimeError, match="changed during semantic validation"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config=adjustments,
        )

    assert replaced


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO requires POSIX")
@pytest.mark.timeout(2)
def test_portable_bm25_rejects_fifo_swapped_after_capture_without_blocking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    import codenib.artifacts.portable_views as portable_views_module

    real_capture = portable_views_module.capture_directory_ownership
    documents = bm25 / "documents.json"
    original = documents.read_bytes()
    swapped = False

    def capture_then_swap(path, **kwargs):
        nonlocal swapped
        token = real_capture(path, **kwargs)
        if Path(path) == bm25 and not swapped:
            swapped = True
            documents.unlink()
            os.mkfifo(documents)
        return token

    monkeypatch.setattr(
        portable_views_module,
        "capture_directory_ownership",
        capture_then_swap,
    )
    try:
        with pytest.raises(ValueError, match="private file|safely readable"):
            validate_portable_query_view(
                bm25,
                repo_path=repo,
                view_type="bm25",
                view_config=adjustments,
            )
    finally:
        if documents.exists():
            documents.unlink()
        documents.write_bytes(original)


def test_portable_validator_does_not_use_path_rglob(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )

    def forbidden_rglob(*_args, **_kwargs):
        raise AssertionError("portable validation must use its bounded fd inventory")

    monkeypatch.setattr(Path, "rglob", forbidden_rglob)
    validate_portable_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config=adjustments,
    )


def test_portable_documents_contract_has_a_fixed_nonconfigurable_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    monkeypatch.setattr(
        "codenib.artifacts.portable_views.MAX_PORTABLE_DOCUMENTS_JSON_BYTES",
        1,
    )

    with pytest.raises(ValueError, match="size mismatch"):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={**adjustments, "max_documents_bytes": 10**12},
        )


def test_normalize_json_disappearance_is_reported_as_value_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    documents = bm25 / "documents.json"
    import codenib.artifacts.portable_views as portable_views_module

    real_capture = portable_views_module.capture_directory_ownership
    disappeared = False

    def capture_then_disappear(path, **kwargs):
        nonlocal disappeared
        token = real_capture(path, **kwargs)
        if Path(path) == bm25 and not disappeared:
            disappeared = True
            documents.unlink()
        return token

    monkeypatch.setattr(
        portable_views_module,
        "capture_directory_ownership",
        capture_then_disappear,
    )

    with pytest.raises(ValueError, match="safely readable"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )

    assert disappeared


def test_normalize_vector_converts_trusted_pickle_and_strips_build_state(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    level = vector / "l2"
    (level / f"index_{_MODEL_SUFFIX}.pkl").write_bytes(b"legacy-docstore")
    for name in (
        "chunk_store.json",
        "chunk_store.pkl",
        "embeddings_cache.json",
        "embeddings_cache.npz",
        "embeddings_cache.pkl",
        "incremental_state.json",
    ):
        (vector / name).write_bytes(b"machine-local")

    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
        source_trust="trusted-local",
        native_index_authorization=_authorize_vector_runtime(
            vector,
            _VECTOR_CONFIG,
        ),
    )

    documents_path = level / f"documents_{_MODEL_SUFFIX}.json"
    documents = json.loads(documents_path.read_text(encoding="utf-8"))
    assert documents[0]["metadata"]["file"] == "sample.py"
    assert not list(vector.rglob("*.pkl"))
    assert not any(
        path.name.startswith(
            ("chunk_store.", "embeddings_cache.", "incremental_state.")
        )
        for path in vector.rglob("*")
    )
    config = json.loads(
        (vector / f"config_{_MODEL_SUFFIX}.json").read_text(encoding="utf-8")
    )
    assert config["level_artifacts"]["l2"]["documents"]["file"] == (documents_path.name)
    assert adjustments["persistence_config_fingerprint"] == (
        vector_config_artifact_record(vector, _MODEL_SUFFIX)
    )


def test_normalize_committed_json_vector_is_idempotent(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")

    first_adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    first_tree = _tree(vector)
    second_adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config={**_VECTOR_CONFIG, **first_adjustments},
    )

    assert _tree(vector) == first_tree
    assert second_adjustments == first_adjustments


def test_portable_vector_validator_rejects_noncanonical_json_without_mutation(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    documents_path = vector / "l2" / f"documents_{_MODEL_SUFFIX}.json"
    documents = json.loads(documents_path.read_text(encoding="utf-8"))
    documents_path.write_text(json.dumps(documents), encoding="utf-8")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["level_artifacts"]["l2"] = vector_level_artifact_records(
        vector / "l2",
        _MODEL_SUFFIX,
        documents_file=documents_path.name,
    )
    config_path.write_bytes(_canonical_json_bytes(config))
    view_config = {
        **_VECTOR_CONFIG,
        **adjustments,
        "persistence_config_fingerprint": vector_config_artifact_record(
            vector,
            _MODEL_SUFFIX,
        ),
    }
    before = _tree(vector)
    before_modes = {
        path.relative_to(vector).as_posix(): path.stat().st_mode
        for path in vector.rglob("*")
    }

    with pytest.raises(ValueError, match="not canonical JSON"):
        validate_portable_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )

    assert _tree(vector) == before
    assert {
        path.relative_to(vector).as_posix(): path.stat().st_mode
        for path in vector.rglob("*")
    } == before_modes


def test_portable_vector_validator_treats_authenticated_faiss_as_inert_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    level = vector / "l2"
    _write_faiss(level / f"index_{_MODEL_SUFFIX}.faiss", dimension=8)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["level_artifacts"]["l2"] = vector_level_artifact_records(
        level,
        _MODEL_SUFFIX,
        documents_file=f"documents_{_MODEL_SUFFIX}.json",
    )
    config_path.write_bytes(_canonical_json_bytes(config))
    view_config = {
        **_VECTOR_CONFIG,
        **adjustments,
        "persistence_config_fingerprint": vector_config_artifact_record(
            vector,
            _MODEL_SUFFIX,
        ),
    }

    faiss = importlib.import_module("faiss")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("portable validation must not parse FAISS bytes")

    monkeypatch.setattr(faiss, "read_index", fail_if_called)
    validate_portable_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=view_config,
    )


@pytest.mark.parametrize("artifact", ["config", "documents", "faiss"])
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO requires POSIX")
@pytest.mark.timeout(2)
def test_portable_vector_rejects_fifo_swapped_after_capture_without_blocking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    artifact: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    view_config = {**_VECTOR_CONFIG, **adjustments}
    targets = {
        "config": vector / f"config_{_MODEL_SUFFIX}.json",
        "documents": vector / "l2" / f"documents_{_MODEL_SUFFIX}.json",
        "faiss": vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss",
    }
    target = targets[artifact]
    original = target.read_bytes()
    import codenib.artifacts.portable_views as portable_views_module

    real_capture = portable_views_module.capture_directory_ownership
    swapped = False

    def capture_then_swap(path, **kwargs):
        nonlocal swapped
        token = real_capture(path, **kwargs)
        if Path(path) == vector and not swapped:
            swapped = True
            target.unlink()
            os.mkfifo(target)
        return token

    monkeypatch.setattr(
        portable_views_module,
        "capture_directory_ownership",
        capture_then_swap,
    )
    try:
        with pytest.raises(
            ValueError,
            match=(
                "private file|safely readable|manifest fingerprint|"
                "committed documents"
            ),
        ):
            validate_portable_query_view(
                vector,
                repo_path=repo,
                view_type="vector",
                view_config=view_config,
            )
    finally:
        if target.exists():
            target.unlink()
        target.write_bytes(original)


def test_portable_vector_normalize_and_validate_do_not_parse_faiss(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    import codenib.artifacts.portable_views as portable_views_module

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("portable normalization must not invoke native parsers")

    monkeypatch.setattr(
        portable_views_module,
        "importlib",
        SimpleNamespace(import_module=fail_if_called),
    )
    monkeypatch.setattr(portable_views_module.compat_pickle, "load", fail_if_called)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    validate_portable_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config={**_VECTOR_CONFIG, **adjustments},
    )


def test_portable_vector_rejects_external_symlink_swap_and_restore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    target = vector / "l2" / f"documents_{_MODEL_SUFFIX}.json"
    saved = target.with_name("saved-documents.json")
    outside = tmp_path / "outside.json"
    outside.write_text('[{"secret": "outside"}]', encoding="utf-8")
    import codenib.artifacts.portable_views as portable_views_module

    real_open = portable_views_module._OwnedViewReader._open_file
    swapped = False

    def swap_then_restore(reader, relative):
        nonlocal swapped
        if relative.name != target.name or swapped:
            return real_open(reader, relative)
        swapped = True
        target.rename(saved)
        target.symlink_to(outside)
        try:
            return real_open(reader, relative)
        finally:
            target.unlink()
            saved.rename(target)

    monkeypatch.setattr(
        portable_views_module._OwnedViewReader,
        "_open_file",
        swap_then_restore,
    )

    with pytest.raises(
        ValueError,
        match="private file|safely readable|committed documents",
    ):
        validate_portable_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config={**_VECTOR_CONFIG, **adjustments},
        )

    assert swapped


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="requires procfs")
def test_portable_validator_closes_anchored_descriptors(tmp_path: Path) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    adjustments = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    # Files that earlier tests in this process left to the garbage collector
    # must not close between the two counts.
    gc.collect()
    before = len(list(Path("/proc/self/fd").iterdir()))

    for _ in range(20):
        validate_portable_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config=adjustments,
        )

    # What is left open adds up. Fewer is no leak: a thread that an earlier test
    # left behind may close its pipe meanwhile.
    assert len(list(Path("/proc/self/fd").iterdir())) <= before


@pytest.mark.parametrize("mutation", ["faiss-dimension", "unicode-secret"])
def test_portable_vector_validator_rejects_late_synchronized_tree_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    view_config = {**_VECTOR_CONFIG, **adjustments}
    import codenib.artifacts.portable_views as portable_views_module

    real_validate = portable_views_module._validate_normalized_document_sources
    validation_calls = 0
    secret = "晚到的凭据秘密值-12345678"

    def mutate_after_document_validation(path, repo_path, **kwargs):
        nonlocal validation_calls
        result = real_validate(path, repo_path, **kwargs)
        validation_calls += 1
        if validation_calls == 1:
            level = vector / "l2"
            documents_path = level / f"documents_{_MODEL_SUFFIX}.json"
            if mutation == "faiss-dimension":
                _write_faiss(
                    level / f"index_{_MODEL_SUFFIX}.faiss",
                    dimension=8,
                )
            else:
                documents = json.loads(documents_path.read_text(encoding="utf-8"))
                documents[0]["metadata"]["innocent_note"] = secret
                documents_path.write_bytes(_canonical_json_bytes(documents))
            config_path = vector / f"config_{_MODEL_SUFFIX}.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["level_artifacts"]["l2"] = vector_level_artifact_records(
                level,
                _MODEL_SUFFIX,
                documents_file=documents_path.name,
            )
            config_path.write_bytes(_canonical_json_bytes(config))
        return result

    monkeypatch.setattr(
        portable_views_module,
        "_validate_normalized_document_sources",
        mutate_after_document_validation,
    )
    with pytest.raises(RuntimeError, match="changed during semantic validation"):
        validate_portable_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
            environ={"MODELS_TOKEN": secret},
        )

    assert validation_calls == 1


@pytest.mark.parametrize("extra", ["extra.json", "l2/nested/extra.json"])
def test_normalize_vector_rejects_every_extra_entry(
    tmp_path: Path,
    extra: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    path = vector / extra
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unexpected (file|directory)"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_vector_rejects_root_config_url_credentials(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["endpoint"] = "//user:password@example.test/api"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="URL credentials"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_vector_rejects_level_config_authorization_header(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    level_config = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    level_config.write_text(
        json.dumps(
            {
                "embedding_model": "test/model",
                "embedding_provider": "huggingface",
                "embedding_revision": None,
                "dimension": 4,
                "index_type": "flat",
                "index_metric": "ip",
                "level": "l2",
                "num_documents": 1,
                "Proxy-Authorization": "Basic dXNlcjpwYXNz",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="secret field"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_vector_rejects_document_metadata_secret(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    documents_path = vector / "l2" / f"documents_{_MODEL_SUFFIX}.json"
    documents = json.loads(documents_path.read_text(encoding="utf-8"))
    documents[0]["metadata"]["github_token"] = "value"
    documents_path.write_text(json.dumps(documents), encoding="utf-8")
    _refresh_level_record(vector)

    with pytest.raises(ValueError, match="secret field"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_portable_json_is_idempotent_in_a_different_checkout(
    tmp_path: Path,
) -> None:
    first_repo, _source = _repository(tmp_path / "first")
    vector = _vector_view(tmp_path, first_repo, document_format="json")
    first_adjustments = normalize_owned_query_view(
        vector,
        repo_path=first_repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )
    first_tree = _tree(vector)
    second_repo, _second_source = _repository(tmp_path / "second")

    normalize_owned_query_view(
        vector,
        repo_path=second_repo,
        view_type="vector",
        view_config={**_VECTOR_CONFIG, **first_adjustments},
    )

    assert _tree(vector) == first_tree


def test_normalize_upgrades_fully_legacy_vector_config(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    for field in (
        "l0_documents",
        "l2_documents",
        "persistence_schema",
        "level_artifacts",
    ):
        config.pop(field)
    config_path.write_text(json.dumps(config), encoding="utf-8")

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
        source_trust="trusted-local",
        native_index_authorization=_authorize_vector_runtime(
            vector,
            _VECTOR_CONFIG,
        ),
    )

    upgraded = json.loads(config_path.read_text(encoding="utf-8"))
    assert upgraded["l0_documents"] == 0
    assert upgraded["l2_documents"] == 1
    assert upgraded["persistence_schema"] == VECTOR_PERSISTENCE_SCHEMA
    assert set(upgraded["level_artifacts"]) == {"l2"}
    assert not list(vector.rglob("*.pkl"))


@pytest.mark.parametrize(
    ("stale_index_type", "stale_metric"),
    [("ivf", "ip"), ("flat", "l2")],
)
def test_normalize_prunes_semantically_mismatched_derived_empty_legacy_level(
    tmp_path: Path,
    stale_index_type: str,
    stale_metric: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    for field in (
        "l0_documents",
        "l2_documents",
        "persistence_schema",
        "level_artifacts",
    ):
        config.pop(field)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    empty = vector / "l0"
    empty.mkdir()
    (empty / f"documents_{_MODEL_SUFFIX}.json").write_text("[]\n", encoding="utf-8")
    _write_faiss(
        empty / f"index_{_MODEL_SUFFIX}.faiss",
        count=0,
        index_type=stale_index_type,
        metric=stale_metric,
    )
    (empty / f"config_{_MODEL_SUFFIX}.json").write_text("{}\n", encoding="utf-8")

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )

    upgraded = json.loads(config_path.read_text(encoding="utf-8"))
    assert upgraded["l0_documents"] == 0
    assert not empty.exists()


def test_normalize_preserves_format_when_later_legacy_level_is_empty(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    active = vector / "l0"
    (vector / "l2").rename(active)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    for field in (
        "l0_documents",
        "l2_documents",
        "persistence_schema",
        "level_artifacts",
    ):
        config.pop(field)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    empty = vector / "l2"
    empty.mkdir()
    (empty / f"documents_{_MODEL_SUFFIX}.json").write_text("[]\n", encoding="utf-8")
    _write_faiss(empty / f"index_{_MODEL_SUFFIX}.faiss", count=0)
    (empty / f"config_{_MODEL_SUFFIX}.json").write_text("{}\n", encoding="utf-8")

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )

    upgraded = json.loads(config_path.read_text(encoding="utf-8"))
    assert upgraded["l0_documents"] == 1
    assert upgraded["l2_documents"] == 0
    assert set(upgraded["level_artifacts"]) == {"l0"}
    assert active.is_dir()
    assert not empty.exists()


def test_normalize_rejects_partial_legacy_level_counts(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.pop("l0_documents")
    config.pop("persistence_schema")
    config.pop("level_artifacts")
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="partial level counts"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_prunes_current_model_files_for_zero_count(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    stale = vector / "l0"
    stale.mkdir()
    (stale / f"documents_{_MODEL_SUFFIX}.json").write_text("[]\n", encoding="utf-8")
    _write_faiss(stale / f"index_{_MODEL_SUFFIX}.faiss", count=0)
    (stale / f"index_{_MODEL_SUFFIX}.pkl").write_bytes(b"stale")
    (stale / f"config_{_MODEL_SUFFIX}.json").write_text("{}\n", encoding="utf-8")

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
        source_trust="trusted-local",
        native_index_authorization=_authorize_vector_runtime(
            vector,
            _VECTOR_CONFIG,
        ),
    )

    assert not stale.exists()


def test_inert_zero_and_nonzero_levels_never_invoke_native_parsers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    stale = vector / "l0"
    stale.mkdir()
    (stale / f"documents_{_MODEL_SUFFIX}.json").write_text("[]\n", encoding="utf-8")
    _write_faiss(stale / f"index_{_MODEL_SUFFIX}.faiss", count=0)
    (stale / f"config_{_MODEL_SUFFIX}.json").write_text("{}\n", encoding="utf-8")
    import codenib.artifacts.portable_views as portable_views_module

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("portable-inert levels must not invoke native parsers")

    monkeypatch.setattr(
        portable_views_module,
        "importlib",
        SimpleNamespace(import_module=fail_if_called),
    )
    monkeypatch.setattr(portable_views_module.compat_pickle, "load", fail_if_called)

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )

    assert not stale.exists()


def test_normalize_rejects_other_model_artifacts(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    other = vector / "l0" / "documents_other__model.json"
    other.parent.mkdir()
    other.write_text("[]\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unknown or other-model"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_inert_pickle_rejects_before_loading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    import codenib.artifacts.portable_views as portable_views_module

    called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("pickle loader must not run")

    monkeypatch.setattr(portable_views_module.compat_pickle, "load", fail_if_called)
    monkeypatch.setattr(
        portable_views_module,
        "importlib",
        SimpleNamespace(import_module=fail_if_called),
    )
    with pytest.raises(ValueError, match="portable-inert.*pickle"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            source_trust="trusted-local",
        )
    assert called is False


def test_malformed_native_authorization_rejects_before_parsers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    faiss = importlib.import_module("faiss")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("invalid authorization must not reach native parsers")

    monkeypatch.setattr(
        "codenib.artifacts.portable_views.compat_pickle.load", fail_if_called
    )
    monkeypatch.setattr(faiss, "read_index", fail_if_called)
    with pytest.raises(ValueError, match="authorization.*malformed"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            native_index_authorization=object(),  # type: ignore[arg-type]
        )


def test_native_authorization_tree_drift_rejects_before_parsers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    authorization = _authorize_vector_runtime(vector, _VECTOR_CONFIG)
    index_path = vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss"
    index_path.write_bytes(index_path.read_bytes() + b"drift")
    faiss = importlib.import_module("faiss")

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("drifted authorization must not reach native parsers")

    monkeypatch.setattr(
        "codenib.artifacts.portable_views.compat_pickle.load", fail_if_called
    )
    monkeypatch.setattr(faiss, "read_index", fail_if_called)
    with pytest.raises(ValueError, match="authorization does not match captured bytes"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            native_index_authorization=authorization,
        )


def test_native_authorization_config_drift_rejects_before_parsers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    authorization = _authorize_vector_runtime(vector, _VECTOR_CONFIG)
    changed_config = {**_VECTOR_CONFIG, "index_metric": "l2"}
    faiss = importlib.import_module("faiss")
    import codenib.artifacts.portable_views as portable_views_module

    real_close = portable_views_module._OwnedViewReader.close

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("config drift must not reach native parsers")

    monkeypatch.setattr(
        "codenib.artifacts.portable_views.compat_pickle.load", fail_if_called
    )
    monkeypatch.setattr(faiss, "read_index", fail_if_called)

    def close_then_fail(reader):
        real_close(reader)
        raise RuntimeError("injected reader close failure")

    monkeypatch.setattr(
        portable_views_module._OwnedViewReader,
        "close",
        close_then_fail,
    )
    with pytest.raises(
        ValueError,
        match="authorization does not match captured bytes",
    ) as exc_info:
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=changed_config,
            native_index_authorization=authorization,
        )
    notes = (
        *getattr(exc_info.value, "__notes__", ()),
        *getattr(exc_info.value, "_codenib_cleanup_notes", ()),
    )
    assert any(
        "reader cleanup also failed" in note and "injected reader close failure" in note
        for note in notes
    )


def test_portable_views_do_not_import_faiss_eagerly() -> None:
    script = (
        "import sys; import codenib.artifacts.portable_views; "
        "assert 'faiss' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


@pytest.mark.parametrize("index_type", ["flat", "ivf"])
def test_normalize_schema6_view_loads_with_runtime_contract(
    tmp_path: Path,
    index_type: str,
) -> None:
    from codenib.index.embedding.vector_store import CodeVectorStore

    class _Embedding:
        def embed_query(self, _text: str) -> list[float]:
            return [0.0] * 4

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 4 for _text in texts]

    repo, vector, view_config = _production_vector_view(
        tmp_path,
        index_type=index_type,
    )
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=view_config,
    )
    portable_config = {**view_config, **adjustments}
    store = CodeVectorStore(
        embedding_model="test/model",
        embedding_provider="huggingface",
        dimension=4,
        index_type=index_type,
        index_metric="ip",
        store_path=str(vector),
        embedding=_Embedding(),
        artifact_metadata=portable_config,
        revision=_REVISION,
        trust_remote_code=False,
    )

    store.load(
        native_index_authorization=_authorize_vector_runtime(
            vector,
            store.artifact_metadata,
        )
    )

    assert len(store.l2_documents) == 1
    assert int(store.l2_index.ntotal) == 1
    assert store.artifact_metadata["embedding_fingerprint"] == (
        view_config["embedding_fingerprint"]
    )


def test_normalize_schema6_rejects_top_revision_drift(tmp_path: Path) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["embedding_revision"] = "b" * 40
    config_path.write_text(json.dumps(config), encoding="utf-8")
    _refresh_view_fingerprint(vector, view_config)

    with pytest.raises(ValueError, match="embedding_revision"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_schema6_rejects_level_revision_drift(tmp_path: Path) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    config_path = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["embedding_revision"] = "b" * 40
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="l2 persistence embedding_revision"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_schema6_requires_persisted_artifact_identity(
    tmp_path: Path,
) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.pop("artifact")
    config["embedding_kwargs"] = view_config["embedding_kwargs"]
    config_path.write_text(json.dumps(config), encoding="utf-8")
    _refresh_view_fingerprint(vector, view_config)

    with pytest.raises(ValueError, match="missing.*artifact identity"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_schema6_rejects_persisted_artifact_revision_drift(
    tmp_path: Path,
) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["artifact"] = _schema6_identity(revision="b" * 40)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    _refresh_view_fingerprint(vector, view_config)

    with pytest.raises(ValueError, match="route identity|artifact revision"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_openai_compatible_bundled_model_has_no_hf_revision(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    model = "nomic-ai/CodeRankEmbed"
    model_suffix = model.replace("/", "__")
    level = vector / "l2"
    documents = level / f"documents_{_MODEL_SUFFIX}.json"
    index = level / f"index_{_MODEL_SUFFIX}.faiss"
    documents = documents.rename(level / f"documents_{model_suffix}.json")
    index.rename(level / f"index_{model_suffix}.faiss")

    route = resolve_inference_route(
        operation="embeddings",
        provider="openai",
        model=model,
        endpoint="https://embeddings.example.test/v1",
        dimension=4,
        compatibility_options={"dimensions": 4},
        environ={},
    )
    identity = {
        "builder_schema": 6,
        "embedding_model": route.model,
        "embedding_provider": route.provider,
        "embedding_dimension": route.dimension,
        "dimension": route.dimension,
        "embedding_endpoint": route.endpoint,
        "embedding_kwargs": route.compatibility_options,
        "embedding_route": route.public_identity(),
        "embedding_fingerprint": route.compatibility_fingerprint,
        "index_metric": "ip",
        "levels": ["l2"],
    }
    old_config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config_path = vector / f"config_{model_suffix}.json"
    config = json.loads(old_config_path.read_text(encoding="utf-8"))
    config.update(
        {
            "embedding_model": model,
            "embedding_provider": "openai",
            "embedding_revision": None,
            "level_artifacts": {
                "l2": vector_level_artifact_records(
                    level,
                    model_suffix,
                    documents_file=documents.name,
                )
            },
            "artifact": identity,
        }
    )
    config_path.write_text(json.dumps(config), encoding="utf-8")
    old_config_path.unlink()
    view_config = {
        **identity,
        "document_count": {"l2": 1},
        "persistence_config_fingerprint": vector_config_artifact_record(
            vector,
            model_suffix,
        ),
    }

    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=view_config,
    )

    normalized = json.loads(config_path.read_text(encoding="utf-8"))
    assert normalized["embedding_revision"] is None
    assert adjustments["persistence_config_fingerprint"] == (
        vector_config_artifact_record(vector, model_suffix)
    )


def test_normalize_schema6_rejects_faiss_metric_drift(tmp_path: Path) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    _write_faiss(
        vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss",
        metric="l2",
    )
    _refresh_level_record(vector)
    _refresh_view_fingerprint(vector, view_config)

    with pytest.raises(ValueError, match="FAISS metric mismatch"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
            native_index_authorization=_authorize_vector_runtime(
                vector,
                view_config,
            ),
        )


def test_normalize_schema6_rejects_faiss_index_type_drift(tmp_path: Path) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    _write_faiss(
        vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss",
        index_type="ivf",
    )
    _refresh_level_record(vector)
    _refresh_view_fingerprint(vector, view_config)

    with pytest.raises(ValueError, match="FAISS index type mismatch"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
            native_index_authorization=_authorize_vector_runtime(
                vector,
                view_config,
            ),
        )


def test_runtime_and_normalize_reject_untrained_active_ivf_before_first_search(
    tmp_path: Path,
) -> None:
    from codenib.index.embedding.vector_store import CodeVectorStore

    class _Embedding:
        def embed_query(self, _text: str) -> list[float]:
            return [0.0] * 4

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 4 for _text in texts]

    repo, vector, view_config = _production_vector_view(
        tmp_path,
        index_type="ivf",
    )
    _write_faiss(
        vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss",
        count=1,
        index_type="ivf",
        trained=False,
    )
    _refresh_level_record(vector)
    _refresh_view_fingerprint(vector, view_config)
    store = CodeVectorStore(
        embedding_model="test/model",
        embedding_provider="huggingface",
        dimension=4,
        index_type="ivf",
        index_metric="ip",
        store_path=str(vector),
        embedding=_Embedding(),
        artifact_metadata=view_config,
        revision=_REVISION,
        trust_remote_code=False,
    )
    with pytest.raises(ValueError, match="FAISS index is not trained"):
        store.load(
            native_index_authorization=_authorize_vector_runtime(
                vector,
                store.artifact_metadata,
            )
        )

    with pytest.raises(ValueError, match="active IVF index is untrained"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
            native_index_authorization=_authorize_vector_runtime(
                vector,
                view_config,
            ),
        )


@pytest.mark.parametrize(
    "document_count",
    [
        {"l2": 2},
        {"l0": 0, "l2": 1},
        {"other": 1, "l2": 1},
        [1],
    ],
)
def test_normalize_rejects_noncanonical_view_document_count(
    tmp_path: Path,
    document_count: object,
) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    view_config["document_count"] = document_count

    with pytest.raises(ValueError, match="document_count"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_vector_rejects_mixed_document_formats(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="pkl")
    json_path = vector / "l2" / f"documents_{_MODEL_SUFFIX}.json"
    json_path.write_text("[]\n", encoding="utf-8")

    with pytest.raises(ValueError, match="mixes pickle and JSON"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            native_index_authorization=_authorize_vector_runtime(
                vector,
                _VECTOR_CONFIG,
            ),
            source_trust="trusted-local",
        )

    assert json_path.is_file()
    assert (vector / "l2" / f"documents_{_MODEL_SUFFIX}.pkl").is_file()


def test_normalize_vector_rejects_missing_committed_documents(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    documents = vector / "l2" / f"documents_{_MODEL_SUFFIX}.json"
    documents.unlink()

    with pytest.raises(
        ValueError,
        match="invalid vector artifact file|committed documents|missing documents",
    ):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            source_trust="trusted-local",
        )


def test_normalize_vector_rejects_malformed_committed_json(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(
        tmp_path,
        repo,
        document_format="json",
        document_bytes=b'[{"page_content": "unterminated"',
    )

    with pytest.raises(ValueError, match="invalid JSON"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_trusted_local_string_does_not_authorize_residual_pickle(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    residual = vector / "unexamined.pkl"
    residual.write_bytes(b"must-not-publish")

    with pytest.raises(ValueError, match="portable-inert.*pickle"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            source_trust="trusted-local",
        )

    assert residual.is_file()


def test_normalize_vector_rejects_unowned_mutable_state(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    residual = vector / "l2" / "embeddings_cache.json"
    residual.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unexpected mutable state"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )

    assert residual.is_file()


@pytest.mark.parametrize("source_path", ["../outside.py", "/outside/sample.py"])
def test_normalize_vector_rejects_document_paths_outside_repository(
    tmp_path: Path,
    source_path: str,
) -> None:
    repo, _source = _repository(tmp_path)
    payload = json.dumps(
        [
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": source_path},
            }
        ]
    ).encode("utf-8")
    vector = _vector_view(
        tmp_path,
        repo,
        document_format="json",
        document_bytes=payload,
    )

    with pytest.raises(ValueError, match="outside the repository|repository-relative"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


@pytest.mark.parametrize("absolute", [False, True])
def test_normalize_vector_accepts_native_document_paths(
    tmp_path: Path,
    absolute: bool,
) -> None:
    repo, source = _repository(tmp_path)
    if absolute:
        source_path = str(source)
        expected = "sample.py"
    else:
        nested = repo / "nested" / "sample.py"
        nested.parent.mkdir()
        nested.write_text("VALUE = 2\n", encoding="utf-8")
        source_path = str(Path("nested") / "sample.py")
        expected = "nested/sample.py"
    payload = json.dumps(
        [{"page_content": "VALUE = 1", "metadata": {"file": source_path}}]
    ).encode("utf-8")
    vector = _vector_view(
        tmp_path,
        repo,
        document_format="json",
        document_bytes=payload,
    )

    normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=_VECTOR_CONFIG,
    )

    documents = json.loads(
        (vector / "l2" / f"documents_{_MODEL_SUFFIX}.json").read_text(encoding="utf-8")
    )
    assert documents[0]["metadata"]["file"] == expected


@pytest.mark.skipif(os.name == "nt", reason="Windows syntax is native on Windows")
@pytest.mark.parametrize(
    "source_path",
    ["C:\\repo\\sample.py", "\\\\server\\share\\sample.py", "dir\\sample.py"],
)
def test_normalize_vector_rejects_foreign_windows_document_paths(
    tmp_path: Path,
    source_path: str,
) -> None:
    repo, _source = _repository(tmp_path)
    payload = json.dumps(
        [{"page_content": "VALUE = 1", "metadata": {"file": source_path}}]
    ).encode("utf-8")
    vector = _vector_view(
        tmp_path,
        repo,
        document_format="json",
        document_bytes=payload,
    )

    with pytest.raises(ValueError, match="portable"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


@pytest.mark.parametrize(
    "source_path",
    [
        "C:sample.py",
        "//server/share/sample.py",
        "sample.py\x00tail",
        "sample.py\x1ftail",
        ".",
        "./sample.py",
        "dir/../sample.py",
        "/sample.py",
        "dir//sample.py",
    ],
)
def test_normalize_vector_rejects_nonportable_document_paths(
    tmp_path: Path,
    source_path: str,
) -> None:
    repo, _source = _repository(tmp_path)
    payload = json.dumps(
        [{"page_content": "VALUE = 1", "metadata": {"file": source_path}}]
    ).encode("utf-8")
    vector = _vector_view(
        tmp_path,
        repo,
        document_format="json",
        document_bytes=payload,
    )

    with pytest.raises(ValueError, match="portable|repository-relative|outside"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("embedding_model", "other/model", "embedding_model"),
        ("embedding_provider", "openai", "embedding provider"),
        ("dimension", 8, "dimension"),
        ("index_metric", "l2", "index metric"),
        ("index_type", "ivf", "index type"),
    ],
)
def test_normalize_rejects_persistence_semantic_drift(
    tmp_path: Path,
    field: str,
    value: object,
    message: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config[field] = value
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_rejects_level_config_semantic_drift(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    level_config = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    level_config.write_text(
        json.dumps(
            {
                "embedding_model": "test/model",
                "embedding_provider": "huggingface",
                "embedding_revision": None,
                "dimension": 4,
                "index_type": "flat",
                "index_metric": "l2",
                "level": "l2",
                "num_documents": 1,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="l2 persistence index_metric"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_uses_initial_inventory_for_level_config_presence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    level_config = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    level_config.write_text(
        json.dumps(
            {
                "embedding_model": "test/model",
                "embedding_provider": "huggingface",
                "embedding_revision": None,
                "dimension": 4,
                "index_type": "flat",
                "index_metric": "l2",
                "level": "l2",
                "num_documents": 1,
            }
        ),
        encoding="utf-8",
    )
    real_exists = Path.exists

    def temporarily_hidden(path: Path) -> bool:
        if path == level_config:
            return False
        return real_exists(path)

    monkeypatch.setattr(Path, "exists", temporarily_hidden)

    with pytest.raises(ValueError, match="l2 persistence index_metric"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX directory descriptors")
def test_normalize_level_config_symlink_race_cannot_write_external_victim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    level_config = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    level_payload = {
        "embedding_model": "test/model",
        "embedding_provider": "huggingface",
        "embedding_revision": None,
        "dimension": 4,
        "index_type": "flat",
        "index_metric": "ip",
        "level": "l2",
        "num_documents": 1,
    }
    level_config.write_text(json.dumps(level_payload), encoding="utf-8")
    victim = tmp_path / "external-victim.json"
    victim_payload = b"external victim must remain unchanged\n"
    victim.write_bytes(victim_payload)
    import codenib.artifacts.portable_views as portable_views_module

    real_write_all = portable_views_module._OwnedViewReader._write_all
    raced = False

    def write_then_swap(descriptor: int, payload: bytes) -> None:
        nonlocal raced
        real_write_all(descriptor, payload)
        if not raced:
            raced = True
            level_config.unlink()
            level_config.symlink_to(victim)

    monkeypatch.setattr(
        portable_views_module._OwnedViewReader,
        "_write_all",
        staticmethod(write_then_swap),
    )

    with pytest.raises(RuntimeError, match="replacement target changed"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )

    assert raced
    assert victim.read_bytes() == victim_payload
    assert level_config.is_symlink()
    assert not list(level_config.parent.glob(".codenib-canonical-*.tmp"))


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX directory descriptors")
def test_normalize_rejects_same_inode_mutation_when_ctime_advances(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filesystem_ctime_tick,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    level_config = vector / "l2" / f"config_{_MODEL_SUFFIX}.json"
    level_config.write_text(
        json.dumps(
            {
                "embedding_model": "test/model",
                "embedding_provider": "huggingface",
                "embedding_revision": None,
                "dimension": 4,
                "index_type": "flat",
                "index_metric": "ip",
                "level": "l2",
                "num_documents": 1,
            }
        ),
        encoding="utf-8",
    )
    import codenib.artifacts.portable_views as portable_views_module

    real_read_exact = portable_views_module._OwnedViewReader._read_exact
    injected = False
    target_reads = 0

    def read_then_mutate(
        descriptor: int,
        opened: os.stat_result,
        *,
        relative: PurePosixPath,
        max_bytes: int | None,
    ) -> bytearray:
        nonlocal injected, target_reads
        payload = real_read_exact(
            descriptor,
            opened,
            relative=relative,
            max_bytes=max_bytes,
        )
        if relative == PurePosixPath("l2", level_config.name):
            target_reads += 1
        if target_reads == 2 and not injected:
            injected = True
            mutated = bytes(payload).replace(
                b'"index_metric": "ip"', b'"index_metric": "l2"'
            )
            assert len(mutated) == len(payload)
            assert mutated != bytes(payload)
            filesystem_ctime_tick(opened.st_ctime_ns)
            os.lseek(descriptor, 0, os.SEEK_SET)
            portable_views_module._OwnedViewReader._write_all(descriptor, mutated)
            os.fsync(descriptor)
            assert os.fstat(descriptor).st_ctime_ns != opened.st_ctime_ns
        return payload

    monkeypatch.setattr(
        portable_views_module._OwnedViewReader,
        "_read_exact",
        staticmethod(read_then_mutate),
    )

    with pytest.raises(RuntimeError, match="canonical replacement changed"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )

    assert injected


def test_normalize_rejects_persisted_route_identity_drift(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["artifact"] = {**_VECTOR_CONFIG, "embedding_kwargs": {}}
    config["artifact"]["embedding_dimension"] = 8
    config["artifact"]["dimension"] = 8
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="route identity"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_rejects_persisted_embedding_options_drift(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["artifact"] = {
        **_VECTOR_CONFIG,
        "embedding_kwargs": {"encode_kwargs": {"normalize_embeddings": False}},
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")
    view_config = {
        **_VECTOR_CONFIG,
        "embedding_kwargs": {"encode_kwargs": {"normalize_embeddings": True}},
    }

    with pytest.raises(ValueError, match="route identity"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=view_config,
        )


def test_normalize_rejects_persisted_embedding_fingerprint_drift(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["artifact"] = {
        **_VECTOR_CONFIG,
        "embedding_fingerprint": "sha256:" + "0" * 64,
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="embedding fingerprint mismatch"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
        )


def test_normalize_rejects_persistence_commit_fingerprint_drift(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    expected = vector_config_artifact_record(vector, _MODEL_SUFFIX)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config_path.write_bytes(config_path.read_bytes() + b"\n")

    with pytest.raises(ValueError, match="manifest fingerprint"):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config={
                **_VECTOR_CONFIG,
                "persistence_config_fingerprint": expected,
            },
        )


@pytest.mark.parametrize(
    ("dimension", "count", "message"),
    [(8, 1, "FAISS dimension mismatch"), (4, 2, "FAISS count mismatch")],
)
def test_normalize_rejects_faiss_shape_drift(
    tmp_path: Path,
    dimension: int,
    count: int,
    message: str,
) -> None:
    repo, _source = _repository(tmp_path)
    vector = _vector_view(tmp_path, repo, document_format="json")
    _write_faiss(
        vector / "l2" / f"index_{_MODEL_SUFFIX}.faiss",
        dimension=dimension,
        count=count,
    )
    _refresh_level_record(vector)

    with pytest.raises(ValueError, match=message):
        normalize_owned_query_view(
            vector,
            repo_path=repo,
            view_type="vector",
            view_config=_VECTOR_CONFIG,
            native_index_authorization=_authorize_vector_runtime(
                vector,
                _VECTOR_CONFIG,
            ),
        )


@pytest.mark.parametrize("name", ["cache.PKL", "cache.pickle", "cache.PICKLE"])
def test_normalize_bm25_rejects_pickle_case_insensitively(
    tmp_path: Path,
    name: str,
) -> None:
    repo, _source = _repository(tmp_path)
    bm25 = tmp_path / "state" / "bm25"
    bm25.mkdir(parents=True)
    (bm25 / "documents.json").write_text("[]\n", encoding="utf-8")
    (bm25 / "bm25_metadata.json").write_text("{}\n", encoding="utf-8")
    (bm25 / name).write_bytes(b"unsafe")

    with pytest.raises(ValueError, match="must not contain pickle"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )


def test_normalize_rejects_invalid_source_trust(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    bm25 = tmp_path / "state" / "bm25"
    bm25.mkdir(parents=True)

    with pytest.raises(ValueError, match="invalid.*source trust"):
        normalize_owned_query_view(
            bm25,
            repo_path=repo,
            view_type="bm25",
            view_config={},
            source_trust="implicit-local",  # type: ignore[arg-type]
        )


def test_normalize_owned_view_rejects_repository_overlap(tmp_path: Path) -> None:
    repo, _source = _repository(tmp_path)
    view = repo / "copied-view"
    view.mkdir()

    with pytest.raises(ValueError, match="must not overlap"):
        normalize_owned_query_view(
            view,
            repo_path=repo,
            view_type="bm25",
            view_config={},
        )


def _validate_content_bound_view(
    view: Path,
    *,
    repository_source: RepositorySourceBinding,
    view_type: str,
    view_config: dict[str, object],
) -> None:
    ownership = capture_directory_ownership(view)

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module.validate_content_bound_portable_query_view_reader(
            publication,
            repository_source=repository_source,
            view_type=view_type,
            view_config=view_config,
            environ={},
        )

    reopen_authenticated_directory(view, ownership, validate)


def test_content_bound_portable_reader_has_stable_public_signature() -> None:
    validator = portable_views_module.validate_content_bound_portable_query_view_reader
    signature = inspect.signature(validator)

    assert list(signature.parameters) == [
        "publication",
        "repository_source",
        "view_type",
        "view_config",
        "forbidden_paths",
        "environ",
    ]
    assert (
        signature.parameters["publication"].kind
        is inspect.Parameter.POSITIONAL_OR_KEYWORD
    )
    for name in (
        "repository_source",
        "view_type",
        "view_config",
        "forbidden_paths",
        "environ",
    ):
        assert signature.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["view_config"].default is None
    assert signature.parameters["forbidden_paths"].default == ()
    assert signature.parameters["environ"].default is None
    assert validator.__name__ in portable_views_module.__all__

    assert list(inspect.signature(normalize_owned_query_view).parameters) == [
        "root",
        "repo_path",
        "view_type",
        "view_config",
        "source_trust",
        "native_index_authorization",
    ]
    assert list(inspect.signature(validate_portable_query_view).parameters) == [
        "root",
        "repo_path",
        "view_type",
        "view_config",
        "forbidden_paths",
        "environ",
    ]


def test_private_framework_sandwich_rejects_reader_without_expected_ownership(
    tmp_path: Path,
) -> None:
    repo, _source = _repository(tmp_path)

    def forbidden_capture(*_args: object, **_kwargs: object) -> object:
        pytest.fail("framework-sandwiched validation recaptured an unbound reader")

    reader = PublicationDirectoryReader(
        Path("/__unbound_portable_reader__"),
        (1,),
        forbidden_capture,  # type: ignore[arg-type]
        lambda *_args, **_kwargs: pytest.fail(
            "unbound framework reader opened a file"
        ),  # type: ignore[arg-type]
        None,
    )
    try:
        with capture_repository_source(repo) as repository_source:
            repository_identity = repository_source.authenticated_identity_snapshot()
            with pytest.raises(RuntimeError, match="no framework expected ownership"):
                portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
                    reader,
                    repository_source=repository_source,
                    repository_identity=repository_identity,
                    view_type="bm25",
                    view_config={},
                    environ={},
                    _framework_sandwiched=True,
                )
    finally:
        reader._deactivate()


def test_content_bound_reader_uses_one_detached_source_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    binding = capture_repository_source(repo)
    original_root = binding.root
    original_fingerprint = binding.fingerprint
    original_file_count = binding.file_count
    original_file_records = binding.file_records
    forged_root = tmp_path / "forged-public-root"
    snapshot_calls = 0
    observed_roots: list[Path] = []
    real_snapshot = RepositorySourceBinding.authenticated_identity_snapshot
    real_validate = portable_views_module._validate_portable_bm25_view

    def counted_snapshot(self):
        nonlocal snapshot_calls
        snapshot_calls += 1
        identity = real_snapshot(self)
        assert type(identity) is RepositorySourceIdentitySnapshot
        return identity

    def mutate_public_projection(root, repository, *args, **kwargs):
        observed_roots.append(repository)
        binding.root = forged_root
        binding.fingerprint = f"sha256-v2:{'0' * 64}"
        binding.file_count = 0
        binding.file_records = ()
        try:
            return real_validate(root, repository, *args, **kwargs)
        finally:
            binding.root = original_root
            binding.fingerprint = original_fingerprint
            binding.file_count = original_file_count
            binding.file_records = original_file_records

    monkeypatch.setattr(
        RepositorySourceBinding,
        "authenticated_identity_snapshot",
        counted_snapshot,
    )
    monkeypatch.setattr(
        portable_views_module,
        "_validate_portable_bm25_view",
        mutate_public_projection,
    )
    try:
        _validate_content_bound_view(
            bm25,
            repository_source=binding,
            view_type="bm25",
            view_config=view_config,
        )
        assert snapshot_calls == 1
        assert observed_roots == [original_root]
    finally:
        binding.close()


def test_content_bound_portable_reader_validates_bm25_without_documents_dom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
    )
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    real_load_json = portable_views_module._load_json

    def reject_documents_dom(path: Path, *args: object, **kwargs: object) -> object:
        if path.name == "documents.json":
            pytest.fail("content-bound BM25 documents used a whole-file DOM")
        return real_load_json(path, *args, **kwargs)

    real_read_bytes = portable_views_module._PublicationViewReader.read_bytes

    def reject_documents_read_bytes(
        reader: object,
        path: Path,
        *,
        max_bytes: int,
    ) -> bytes:
        if path.name == "documents.json":
            pytest.fail("content-bound BM25 documents used a whole-file byte read")
        return real_read_bytes(reader, path, max_bytes=max_bytes)  # type: ignore[arg-type]

    monkeypatch.setattr(portable_views_module, "_load_json", reject_documents_dom)
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "read_bytes",
        reject_documents_read_bytes,
    )

    with capture_repository_source(repo) as repository_source:
        _validate_content_bound_view(
            bm25,
            repository_source=repository_source,
            view_type="bm25",
            view_config=view_config,
        )


def test_content_bound_portable_reader_validates_vector_without_native_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, vector, original_config = _production_vector_view(tmp_path)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=original_config,
    )
    view_config = {**original_config, **adjustments}

    def forbidden_native(*_args: object, **_kwargs: object) -> object:
        pytest.fail("content-bound vector validation invoked native parsing")

    real_load_json = portable_views_module._load_json

    def reject_documents_dom(path: Path, *args: object, **kwargs: object) -> object:
        if path.name.startswith("documents_"):
            pytest.fail("content-bound vector documents used a whole-file DOM")
        return real_load_json(path, *args, **kwargs)

    real_read_bytes = portable_views_module._PublicationViewReader.read_bytes

    def reject_documents_read_bytes(
        reader: object,
        path: Path,
        *,
        max_bytes: int,
    ) -> bytes:
        if path.name.startswith("documents_"):
            pytest.fail("content-bound vector documents used a whole-file byte read")
        return real_read_bytes(reader, path, max_bytes=max_bytes)  # type: ignore[arg-type]

    monkeypatch.setattr(portable_views_module, "_faiss_contract", forbidden_native)
    monkeypatch.setattr(portable_views_module.compat_pickle, "load", forbidden_native)
    monkeypatch.setattr(portable_views_module, "_load_json", reject_documents_dom)
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "read_bytes",
        reject_documents_read_bytes,
    )

    with capture_repository_source(repo) as repository_source:
        _validate_content_bound_view(
            vector,
            repository_source=repository_source,
            view_type="vector",
            view_config=view_config,
        )


@pytest.mark.parametrize("persisted_schema", [7, 6, None])
def test_content_bound_vector_binds_retained_v7_label_without_native_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    persisted_schema: int | None,
) -> None:
    repo, vector, view_config = _production_vector_view(tmp_path)
    config_path = vector / f"config_{_MODEL_SUFFIX}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["artifact"]["builder_schema"] = 7
    config_path.write_text(json.dumps(config), encoding="utf-8")
    view_config["builder_schema"] = 7
    _refresh_view_fingerprint(vector, view_config)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=view_config,
    )
    view_config.update(adjustments)
    if persisted_schema != 7:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if persisted_schema is None:
            config["artifact"].pop("builder_schema")
        else:
            config["artifact"]["builder_schema"] = persisted_schema
        config_path.write_bytes(_canonical_json_bytes(config))
        _refresh_view_fingerprint(vector, view_config)

    def forbidden_native(*_args: object, **_kwargs: object) -> object:
        pytest.fail("retained schema label validation invoked native parsing")

    monkeypatch.setattr(portable_views_module, "_faiss_contract", forbidden_native)
    monkeypatch.setattr(portable_views_module.compat_pickle, "load", forbidden_native)
    with capture_repository_source(repo) as repository_source:
        if persisted_schema == 7:
            _validate_content_bound_view(
                vector,
                repository_source=repository_source,
                view_type="vector",
                view_config=view_config,
            )
        else:
            with pytest.raises(ValueError, match="builder schema does not match"):
                _validate_content_bound_view(
                    vector,
                    repository_source=repository_source,
                    view_type="vector",
                    view_config=view_config,
                )


def test_content_bound_vector_does_not_probe_model_or_source_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, vector, original_config = _production_vector_view(tmp_path)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=original_config,
    )
    view_config = {**original_config, **adjustments}
    (tmp_path / "test" / "model").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    def fail_ambient_probe(
        _path: Path,
        *_args: object,
        **_kwargs: object,
    ) -> Path | bool:
        pytest.fail("content-bound validation probed an ambient filesystem path")

    with capture_repository_source(repo) as repository_source:
        ownership = capture_directory_ownership(vector)

        def validate(publication: PublicationDirectoryReader) -> None:
            with monkeypatch.context() as probes:
                probes.setattr(Path, "is_dir", fail_ambient_probe)
                probes.setattr(Path, "expanduser", fail_ambient_probe)
                portable_views_module.validate_content_bound_portable_query_view_reader(
                    publication,
                    repository_source=repository_source,
                    view_type="vector",
                    view_config=view_config,
                    environ={},
                )

        reopen_authenticated_directory(vector, ownership, validate)


def test_content_bound_vector_rejects_absolute_local_model_before_fs_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, vector, original_config = _production_vector_view(tmp_path)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=original_config,
    )
    model = str(tmp_path / "local-model")
    options = {"revision": _REVISION, "trust_remote_code": False}
    route = resolve_inference_route(
        operation="embeddings",
        provider="huggingface",
        model=model,
        dimension=4,
        compatibility_options=options,
        environ={},
    )
    view_config = {
        **original_config,
        **adjustments,
        "embedding_model": model,
        "embedding_route": route.public_identity(),
        "embedding_fingerprint": route.compatibility_fingerprint,
    }

    with capture_repository_source(repo) as repository_source:
        ownership = capture_directory_ownership(vector)

        def validate(publication: PublicationDirectoryReader) -> None:
            def fail_ambient_probe(
                _path: Path,
                *_args: object,
                **_kwargs: object,
            ) -> object:
                pytest.fail("local artifact model reached a filesystem probe")

            with monkeypatch.context() as probes:
                probes.setattr(Path, "is_dir", fail_ambient_probe)
                probes.setattr(Path, "stat", fail_ambient_probe)
                with pytest.raises(ValueError, match="filesystem-shaped path"):
                    portable_views_module.validate_content_bound_portable_query_view_reader(
                        publication,
                        repository_source=repository_source,
                        view_type="vector",
                        view_config=view_config,
                        environ={},
                    )

        reopen_authenticated_directory(vector, ownership, validate)


@pytest.mark.parametrize(
    "source_path",
    [
        "~other/sample.py",
        "/outside/sample.py",
        "C:/repo/sample.py",
        "C:\\repo\\sample.py",
        "//server/share/sample.py",
        "\\\\server\\share\\sample.py",
        "./sample.py",
        "../sample.py",
    ],
)
def test_content_bound_bm25_rejects_filesystem_shaped_sources_without_expansion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_path: str,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    (bm25 / "documents.json").write_bytes(
        _canonical_json_bytes(
            [
                {
                    "page_content": "VALUE = 1",
                    "metadata": {"file": source_path},
                }
            ]
        )
    )
    view_config = {"artifact_file_fingerprints": bm25_artifact_file_fingerprints(bm25)}

    with capture_repository_source(repo) as repository_source:
        ownership = capture_directory_ownership(bm25)

        def validate(publication: PublicationDirectoryReader) -> None:
            with monkeypatch.context() as probes:
                probes.setattr(
                    Path,
                    "expanduser",
                    lambda _path: pytest.fail(
                        "content-bound source validation expanded an ambient path"
                    ),
                )
                portable_views_module.validate_content_bound_portable_query_view_reader(
                    publication,
                    repository_source=repository_source,
                    view_type="bm25",
                    view_config=view_config,
                    environ={},
                )

        with pytest.raises(ValueError, match="portable repository-relative path"):
            reopen_authenticated_directory(bm25, ownership, validate)


def test_content_bound_portable_reader_rejects_source_outside_frozen_records(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "LATE = 1",
                "metadata": {"file": "late.py"},
            }
        ],
    )
    late_source = repo / "late.py"
    late_source.write_text("LATE = 1\n", encoding="utf-8")
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    late_source.unlink()

    with capture_repository_source(repo) as repository_source:
        with pytest.raises(ValueError, match="authenticated repository source"):
            _validate_content_bound_view(
                bm25,
                repository_source=repository_source,
                view_type="bm25",
                view_config=view_config,
            )


def test_content_bound_portable_reader_rejects_source_drift(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )

    with capture_repository_source(repo) as repository_source:
        (repo / "sample.py").write_text("VALUE = 2\n", encoding="utf-8")
        with pytest.raises(RepositoryChangedError):
            _validate_content_bound_view(
                bm25,
                repository_source=repository_source,
                view_type="bm25",
                view_config=view_config,
            )


def test_content_bound_vector_rejects_extra_document_store(tmp_path: Path) -> None:
    repo, vector, original_config = _production_vector_view(tmp_path)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=original_config,
    )
    view_config = {**original_config, **adjustments}
    extra = vector / "l2" / "documents_uncommitted.json"
    extra.write_text("[]\n", encoding="utf-8")

    with capture_repository_source(repo) as repository_source:
        with pytest.raises(ValueError, match="unexpected|other-model"):
            _validate_content_bound_view(
                vector,
                repository_source=repository_source,
                view_type="vector",
                view_config=view_config,
            )


def test_content_bound_reader_keeps_semantic_primary_through_all_final_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    ownership = capture_directory_ownership(bm25)
    primary = ValueError("semantic primary")
    cleanup_failure = RuntimeError("reader cleanup secondary")
    final_calls: list[str] = []
    real_verify = portable_views_module._PublicationViewReader.verify_root

    def fail_semantics(*_args: object, **_kwargs: object) -> None:
        (repo / "sample.py").write_text("VALUE = 2\n", encoding="utf-8")
        (bm25 / "documents.json").write_text("[ ]\n", encoding="utf-8")
        raise primary

    def verify_reader(reader: object) -> None:
        final_calls.append("reader")
        real_verify(reader)  # type: ignore[arg-type]

    def fail_close(_reader: object) -> None:
        final_calls.append("close")
        raise cleanup_failure

    monkeypatch.setattr(
        portable_views_module,
        "_validate_portable_bm25_view",
        fail_semantics,
    )
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "verify_root",
        verify_reader,
    )
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "close",
        fail_close,
    )

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module.validate_content_bound_portable_query_view_reader(
            publication,
            repository_source=repository_source,
            view_type="bm25",
            view_config=view_config,
            environ={},
        )

    repository_source = capture_repository_source(repo)
    try:
        with pytest.raises(ValueError, match="semantic primary") as exc:
            reopen_authenticated_directory(
                bm25,
                ownership,
                validate,
            )
    finally:
        repository_source.close()

    assert exc.value is primary
    assert final_calls == ["reader", "close"]
    assert repository_source.failure_reason is not None
    notes = "\n".join(
        (
            *getattr(primary, "__notes__", ()),
            *getattr(primary, "_codenib_cleanup_notes", ()),
        )
    )
    assert "final ownership validation" in notes
    assert "reader cleanup" in notes
    assert "reader cleanup secondary" in notes


def test_content_bound_semantic_stop_closes_reader_and_source_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    ownership = capture_directory_ownership(bm25)
    repository_source = capture_repository_source(repo)
    repository_identity = repository_source.authenticated_identity_snapshot()
    stop = KeyboardInterrupt("injected portable semantic-policy stop")
    armed = False
    close_calls = 0
    real_policy = portable_views_module._assert_authenticated_publishable_json_value
    real_close = portable_views_module._PublicationViewReader.close

    def stop_in_policy(*args: object, **kwargs: object) -> None:
        nonlocal armed
        if str(kwargs.get("label", "")).endswith("view config"):
            armed = True
            callback = kwargs.get("check_cancelled")
            assert callable(callback)
            callback()
        real_policy(*args, **kwargs)  # type: ignore[arg-type]

    def track_close(reader: object) -> None:
        nonlocal close_calls
        close_calls += 1
        real_close(reader)  # type: ignore[arg-type]

    def check_cancelled() -> None:
        if armed:
            raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
            publication,
            repository_source=repository_source,
            repository_identity=repository_identity,
            view_type="bm25",
            view_config=view_config,
            environ={},
            check_cancelled=check_cancelled,
        )

    monkeypatch.setattr(
        portable_views_module,
        "_assert_authenticated_publishable_json_value",
        stop_in_policy,
    )
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "close",
        track_close,
    )
    try:
        with pytest.raises(KeyboardInterrupt) as caught:
            reopen_authenticated_directory(bm25, ownership, validate)
        assert caught.value is stop
        assert close_calls == 1
        assert repository_source.usable
    finally:
        repository_source.close()


def test_content_bound_document_preserves_exact_stop_iteration_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, bm25 = _bm25_view(
        tmp_path,
        documents=[
            {
                "page_content": "VALUE = 1",
                "metadata": {"file": "sample.py"},
            }
        ],
    )
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    ownership = capture_directory_ownership(bm25)
    repository_source = capture_repository_source(repo)
    repository_identity = repository_source.authenticated_identity_snapshot()
    stop = StopIteration("injected portable document stop")
    armed = False
    close_calls = 0
    real_secret_policy = portable_views_module._assert_no_secret_fields_interruptibly
    real_close = portable_views_module._PublicationViewReader.close

    def arm_document_policy(*args: object, **kwargs: object) -> None:
        nonlocal armed
        if "document 0 metadata" in str(kwargs.get("source", "")):
            armed = True
        real_secret_policy(*args, **kwargs)  # type: ignore[arg-type]

    def track_close(reader: object) -> None:
        nonlocal close_calls
        close_calls += 1
        real_close(reader)  # type: ignore[arg-type]

    def check_cancelled() -> None:
        if armed:
            raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
            publication,
            repository_source=repository_source,
            repository_identity=repository_identity,
            view_type="bm25",
            view_config=view_config,
            environ={},
            check_cancelled=check_cancelled,
        )

    monkeypatch.setattr(
        portable_views_module,
        "_assert_no_secret_fields_interruptibly",
        arm_document_policy,
    )
    monkeypatch.setattr(
        portable_views_module._PublicationViewReader,
        "close",
        track_close,
    )
    try:
        with pytest.raises(StopIteration) as caught:
            reopen_authenticated_directory(bm25, ownership, validate)
        assert caught.value is stop
        assert close_calls == 1
        assert repository_source.usable
    finally:
        repository_source.close()


def test_content_bound_vector_applies_callback_policy_to_level_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, vector, original_config = _production_vector_view(tmp_path)
    adjustments = normalize_owned_query_view(
        vector,
        repo_path=repo,
        view_type="vector",
        view_config=original_config,
    )
    view_config = {**original_config, **adjustments}
    ownership = capture_directory_ownership(vector)
    labels: list[str] = []
    real_policy = portable_views_module._assert_authenticated_publishable_json_value

    def record_policy(*args: object, **kwargs: object) -> None:
        labels.append(str(kwargs["label"]))
        real_policy(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        portable_views_module,
        "_assert_authenticated_publishable_json_value",
        record_policy,
    )
    with capture_repository_source(repo) as repository_source:
        repository_identity = repository_source.authenticated_identity_snapshot()

        def validate(publication: PublicationDirectoryReader) -> None:
            portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
                publication,
                repository_source=repository_source,
                repository_identity=repository_identity,
                view_type="vector",
                view_config=view_config,
                environ={},
                check_cancelled=lambda: None,
            )

        reopen_authenticated_directory(vector, ownership, validate)

    assert "portable vector l2 config" in labels


def test_content_bound_reader_stops_before_repository_record_poison(
    tmp_path: Path,
) -> None:
    repo, bm25 = _bm25_view(tmp_path)
    view_config = normalize_owned_query_view(
        bm25,
        repo_path=repo,
        view_type="bm25",
        view_config={},
    )
    (repo / "helper.py").write_text("HELPER = 1\n", encoding="utf-8")
    repository_source = capture_repository_source(repo)
    repository_identity = repository_source.authenticated_identity_snapshot()
    records = repository_identity.file_records
    assert len(records) == 2
    ownership = capture_directory_ownership(bm25)
    stop = RuntimeError("injected portable repository record stop")
    poison_consumed = False

    class PoisonedRecord:
        @property
        def path(self) -> str:
            nonlocal poison_consumed
            poison_consumed = True
            raise AssertionError(
                "portable validation consumed its poisoned repository tail"
            )

    object.__setattr__(
        repository_identity,
        "file_records",
        (records[0], PoisonedRecord()),
    )

    def check_cancelled() -> None:
        raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
            publication,
            repository_source=repository_source,
            repository_identity=repository_identity,
            view_type="bm25",
            view_config=view_config,
            environ={},
            check_cancelled=check_cancelled,
        )

    try:
        with pytest.raises(RuntimeError) as caught:
            reopen_authenticated_directory(bm25, ownership, validate)

        assert caught.value is stop
        assert not poison_consumed
        assert repository_source.usable
    finally:
        repository_source.close()


def test_portable_callback_snapshots_stop_before_poisoned_future_items() -> None:
    stop = KeyboardInterrupt("injected portable snapshot stop")
    armed = False
    poison_consumed = False

    class PoisonedConfig(Mapping[str, object]):
        def __getitem__(self, key: str) -> object:
            return 1

        def __iter__(self) -> Iterator[str]:
            nonlocal armed, poison_consumed
            armed = True
            yield "first"
            poison_consumed = True
            raise AssertionError("portable config consumed its poisoned tail")

        def __len__(self) -> int:
            return 2

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(KeyboardInterrupt) as caught:
        portable_views_module._bounded_json_object_snapshot(
            PoisonedConfig(),
            label="portable test config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not poison_consumed


def test_portable_snapshot_does_not_trust_mapping_length_for_cancellation() -> None:
    stop = KeyboardInterrupt("injected portable lying-mapping stop")
    armed = False
    poison_consumed = False

    class LyingConfig(Mapping[str, object]):
        def __getitem__(self, key: str) -> object:
            assert key == "first"
            return 1

        def __iter__(self) -> Iterator[str]:
            nonlocal armed, poison_consumed
            armed = True
            yield "first"
            poison_consumed = True
            raise AssertionError("portable config consumed its poisoned tail")

        def __len__(self) -> int:
            return 1

        def items(self):  # type: ignore[no-untyped-def]
            nonlocal poison_consumed
            poison_consumed = True
            raise AssertionError("portable config requested poisoned items")

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(KeyboardInterrupt) as caught:
        portable_views_module._bounded_json_object_snapshot(
            LyingConfig(),
            label="portable lying config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not poison_consumed


def test_portable_snapshot_polls_before_caller_mapping_methods() -> None:
    stop = SystemExit("injected portable entry stop")
    mapping_called = False

    class PoisonedConfig(Mapping[str, object]):
        def __getitem__(self, key: str) -> object:
            nonlocal mapping_called
            mapping_called = True
            raise AssertionError("portable snapshot read a poisoned mapping value")

        def __iter__(self) -> Iterator[str]:
            nonlocal mapping_called
            mapping_called = True
            raise AssertionError("portable snapshot iterated a poisoned mapping")

        def __len__(self) -> int:
            nonlocal mapping_called
            mapping_called = True
            raise AssertionError("portable snapshot measured a poisoned mapping")

        def items(self):  # type: ignore[no-untyped-def]
            nonlocal mapping_called
            mapping_called = True
            raise AssertionError("portable snapshot requested poisoned items")

    def check_cancelled() -> None:
        raise stop

    with pytest.raises(SystemExit) as caught:
        portable_views_module._bounded_json_object_snapshot(
            PoisonedConfig(),
            label="portable entry config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not mapping_called


def test_portable_environment_polls_after_hostile_iterator_acquisition() -> None:
    stop = RuntimeError("injected environment iterator stop")
    armed = False
    next_called = False

    class PoisonedItems(Iterator[tuple[str, str]]):
        def __iter__(self) -> Iterator[tuple[str, str]]:
            nonlocal armed
            armed = True
            return self

        def __next__(self) -> tuple[str, str]:
            nonlocal next_called
            next_called = True
            raise AssertionError("portable environment consumed a poisoned item")

    class PoisonedEnvironment(Mapping[str, str]):
        def __getitem__(self, key: str) -> str:
            raise KeyError(key)

        def __iter__(self) -> Iterator[str]:
            raise AssertionError("portable environment used raw key iteration")

        def __len__(self) -> int:
            return 1

        def keys(self) -> PoisonedItems:  # type: ignore[override]
            return PoisonedItems()

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(RuntimeError) as caught:
        portable_views_module._environment_snapshot(
            PoisonedEnvironment(),
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not next_called


def test_portable_forbidden_paths_poll_after_hostile_iter() -> None:
    stop = RuntimeError("injected forbidden-path iterator stop")
    armed = False
    next_called = False

    class PoisonedIterator(Iterator[Path]):
        def __iter__(self) -> Iterator[Path]:
            return self

        def __next__(self) -> Path:
            nonlocal next_called
            next_called = True
            raise AssertionError("portable paths consumed a poisoned item")

    class PoisonedPaths:
        def __iter__(self) -> Iterator[Path]:
            nonlocal armed
            armed = True
            return PoisonedIterator()

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(RuntimeError) as caught:
        portable_views_module._forbidden_paths_snapshot(
            PoisonedPaths(),
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not next_called


def test_portable_snapshot_attests_current_mapping_value_before_stop() -> None:
    stop = RuntimeError("injected portable current-value stop")
    armed = False

    class InvalidConfig(Mapping[str, object]):
        def __getitem__(self, key: str) -> object:
            nonlocal armed
            assert key == "current"
            armed = True
            return object()

        def __iter__(self) -> Iterator[str]:
            yield "current"

        def __len__(self) -> int:
            return 1

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(ValueError, match="not canonical JSON data") as caught:
        portable_views_module._bounded_json_object_snapshot(
            InvalidConfig(),
            label="portable invalid config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is not stop


def test_portable_snapshot_detaches_current_before_future_poll() -> None:
    value = {"current": {"nested": 1}, "future": 2}
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if polls == 1:
            value["current"]["nested"] = 9  # type: ignore[index]

    assert portable_views_module._bounded_json_object_snapshot(
        value,
        label="portable detached config",
        check_cancelled=check_cancelled,
    ) == {"current": {"nested": 1}, "future": 2}


def test_portable_snapshot_rejects_detached_key_collision() -> None:
    class CollidingKey(str):
        __hash__ = object.__hash__

        def __eq__(self, other: object) -> bool:
            return self is other

    first = CollidingKey("same")
    second = CollidingKey("same")
    value = {"nested": {first: 1, second: 2}}

    for callback in (None, lambda: None):
        with pytest.raises(ValueError, match="not canonical JSON data"):
            portable_views_module._bounded_json_object_snapshot(
                value,
                label="portable colliding-key config",
                check_cancelled=callback,
            )


@pytest.mark.parametrize("nested", [False, True])
def test_portable_snapshot_attests_lazy_current_key_collision_before_stop(
    nested: bool,
) -> None:
    class CollidingKey(str):
        __hash__ = object.__hash__

        def __eq__(self, other: object) -> bool:
            return self is other

    first = CollidingKey("same")
    second = CollidingKey("same")
    stop = RuntimeError("injected colliding-key future stop")
    armed = False
    second_value_touched = False

    class LazyKeys:
        def __iter__(self) -> Iterator[CollidingKey]:
            nonlocal armed
            yield first
            armed = True
            yield second

    class LazyMapping(Mapping[CollidingKey, object]):
        def keys(self) -> LazyKeys:
            return LazyKeys()

        def __getitem__(self, key: CollidingKey) -> object:
            nonlocal second_value_touched
            if key is second:
                second_value_touched = True
                raise AssertionError("snapshot touched duplicate-key value")
            return 1

        def __iter__(self) -> Iterator[CollidingKey]:
            return iter(LazyKeys())

        def __len__(self) -> int:
            return 2

    class LazyDict(dict[CollidingKey, object]):
        def keys(self) -> LazyKeys:  # type: ignore[override]
            return LazyKeys()

        def __getitem__(self, key: CollidingKey) -> object:
            nonlocal second_value_touched
            if key is second:
                second_value_touched = True
                raise AssertionError("snapshot touched nested duplicate-key value")
            return 1

    def check_cancelled() -> None:
        if armed:
            raise stop

    value: Mapping[str, object]
    if nested:
        value = {"nested": LazyDict({first: 1, second: 2})}
    else:
        value = LazyMapping()  # type: ignore[assignment]
    with pytest.raises(ValueError, match="not canonical JSON data") as caught:
        portable_views_module._bounded_json_object_snapshot(
            value,
            label="portable lazy-collision config",
            check_cancelled=check_cancelled,
        )
    assert caught.value is not stop
    assert not second_value_touched


def test_portable_snapshot_rejects_huge_current_key_before_armed_stop() -> None:
    stop = RuntimeError("injected huge-key stop")
    armed = False

    class ArmedKey(str):
        def __len__(self) -> int:
            nonlocal armed
            armed = True
            return super().__len__()

    key = ArmedKey("k" * (16 * 1024 * 1024))

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(ValueError, match="key exceeding") as caught:
        portable_views_module._bounded_json_object_snapshot(
            {key: 1},
            label="portable huge-key config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is not stop


def test_portable_snapshot_preserves_exact_encoding_stop() -> None:
    stop = ValueError("injected portable encoder stop")
    armed = False

    class ArmedText(str):
        def __len__(self) -> int:
            nonlocal armed
            armed = True
            return super().__len__()

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(ValueError) as caught:
        portable_views_module._bounded_json_object_snapshot(
            {"value": ArmedText("x" * (64 * 1024 + 1))},
            label="portable encoder config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop


def test_portable_snapshot_preserves_hostile_stop_iteration_identity() -> None:
    armed = False

    class HostileStop(StopIteration):
        def __str__(self) -> str:
            raise AssertionError("portable carrier stringified the callback stop")

    stop = HostileStop()

    class ArmedText(str):
        def __len__(self) -> int:
            nonlocal armed
            armed = True
            return super().__len__()

    def check_cancelled() -> None:
        if armed:
            raise stop

    with pytest.raises(HostileStop) as caught:
        portable_views_module._bounded_json_object_snapshot(
            {"value": ArmedText("x" * (64 * 1024 + 1))},
            label="portable hostile-stop config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop


def test_portable_outer_carrier_is_identity_gated_and_transfers_settlement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class CleanupOwner:
        closed = False

        def close(self) -> None:
            self.closed = True

    stop = StopIteration("injected outer portable stop")
    owner = CleanupOwner()
    source_owner = object()

    def settled_impl(*args: object, **kwargs: object) -> None:
        callback = kwargs["check_cancelled"]
        assert callable(callback)
        try:
            callback()
        except BaseException as carrier:
            add_note = getattr(BaseException, "add_note", None)
            if add_note is not None:
                add_note(carrier, "portable cleanup settlement")
            else:
                BaseException.__setattr__(
                    carrier,
                    "_codenib_cleanup_notes",
                    ("portable cleanup settlement",),
                )
            BaseException.__setattr__(
                carrier,
                "publication_cleanup_owners",
                (owner,),
            )
            BaseException.__setattr__(
                carrier,
                "source_cleanup_owner",
                source_owner,
            )
            raise

    monkeypatch.setattr(
        portable_views_module,
        "_validate_content_bound_portable_query_view_reader_with_identity_impl",
        settled_impl,
    )

    def check_cancelled() -> None:
        raise stop

    with pytest.raises(StopIteration) as caught:
        portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
            object(),
            repository_source=object(),
            repository_identity=object(),
            view_type="bm25",
            view_config={},
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    notes = (
        *getattr(stop, "__notes__", ()),
        *getattr(stop, "_codenib_cleanup_notes", ()),
    )
    assert "portable cleanup settlement" in notes
    assert stop.publication_cleanup_owners == (owner,)  # type: ignore[attr-defined]
    assert stop.source_cleanup_owner is source_owner  # type: ignore[attr-defined]

    foreign = portable_views_module._CallbackIterationStop(stop)

    def foreign_impl(*args: object, **kwargs: object) -> None:
        raise foreign

    monkeypatch.setattr(
        portable_views_module,
        "_validate_content_bound_portable_query_view_reader_with_identity_impl",
        foreign_impl,
    )
    with pytest.raises(portable_views_module._CallbackIterationStop) as foreign_caught:
        portable_views_module._validate_content_bound_portable_query_view_reader_with_identity(
            object(),
            repository_source=object(),
            repository_identity=object(),
            view_type="bm25",
            view_config={},
            check_cancelled=lambda: None,
        )
    assert foreign_caught.value is foreign


def test_portable_carrier_merges_source_cleanup_owners_descriptor_safely() -> None:
    class CleanupOwner:
        def __init__(self) -> None:
            self.closed = False
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            if self.close_calls > 1:
                raise AssertionError("cleanup owner closed twice")
            self.closed = True

    class HostileStop(StopIteration):
        def __getattribute__(self, name: str) -> object:
            if name == "source_cleanup_owner":
                raise AssertionError("callback descriptor was invoked")
            return super().__getattribute__(name)

        def __setattr__(self, name: str, value: object) -> None:
            if name == "source_cleanup_owner":
                raise AssertionError("callback descriptor was invoked")
            super().__setattr__(name, value)

    stop = HostileStop("injected hostile cleanup-owner stop")
    carrier = portable_views_module._CallbackIterationStop(stop)
    existing_owner = CleanupOwner()
    new_owner = CleanupOwner()
    BaseException.__setattr__(stop, "source_cleanup_owner", existing_owner)
    BaseException.__setattr__(carrier, "source_cleanup_owner", new_owner)

    portable_views_module._transfer_callback_exception_settlement(carrier, stop)

    merged = BaseException.__getattribute__(stop, "source_cleanup_owner")
    assert merged.pending_sources == (existing_owner, new_owner)
    merged.close()
    assert existing_owner.closed
    assert new_owner.closed

    overlapping_owner = CleanupOwner()
    overlapping_stop = StopIteration("injected overlapping cleanup-owner stop")
    overlapping_carrier = portable_views_module._CallbackIterationStop(overlapping_stop)
    BaseException.__setattr__(
        overlapping_stop,
        "source_cleanup_owner",
        portable_views_module._SourceCleanupGroup(overlapping_owner),
    )
    BaseException.__setattr__(
        overlapping_carrier,
        "source_cleanup_owner",
        overlapping_owner,
    )
    portable_views_module._transfer_callback_exception_settlement(
        overlapping_carrier,
        overlapping_stop,
    )
    overlapping_group = BaseException.__getattribute__(
        overlapping_stop,
        "source_cleanup_owner",
    )
    overlapping_group.close()
    assert overlapping_owner.close_calls == 1


def test_portable_carrier_handles_hostile_publication_owners() -> None:
    class CleanupOwner:
        def __init__(self) -> None:
            self.closed = False
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            if self.close_calls > 1:
                raise AssertionError("publication owner closed twice")
            self.closed = True

    class HostileStop(StopIteration):
        @property
        def publication_cleanup_owners(self) -> object:
            raise AssertionError("callback publication-owner getter was invoked")

        @publication_cleanup_owners.setter
        def publication_cleanup_owners(self, value: object) -> None:
            raise AssertionError("callback publication-owner setter was invoked")

    stop = HostileStop("injected hostile publication-owner stop")
    carrier = portable_views_module._CallbackIterationStop(stop)
    owner = CleanupOwner()
    BaseException.__setattr__(carrier, "publication_cleanup_owners", (owner,))

    def transfer_and_raise() -> None:
        portable_views_module._transfer_callback_exception_settlement(carrier, stop)
        raise stop

    with pytest.raises(HostileStop) as caught:
        transfer_and_raise()
    assert caught.value is stop

    overlapping_owner = CleanupOwner()
    overlapping_stop = StopIteration("injected overlapping publication-owner stop")
    overlapping_carrier = portable_views_module._CallbackIterationStop(overlapping_stop)
    BaseException.__setattr__(
        overlapping_stop,
        "publication_cleanup_owners",
        (overlapping_owner,),
    )
    BaseException.__setattr__(
        overlapping_carrier,
        "publication_cleanup_owners",
        (overlapping_owner,),
    )
    portable_views_module._transfer_callback_exception_settlement(
        overlapping_carrier,
        overlapping_stop,
    )
    retained = BaseException.__getattribute__(
        overlapping_stop,
        "publication_cleanup_owners",
    )
    assert retained == (overlapping_owner,)
    retained[0].close()
    assert overlapping_owner.close_calls == 1


def test_portable_load_json_preserves_exact_predecode_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = ValueError("injected predecode stop")
    loads_called = False

    class FakeReader:
        _check_cancelled = staticmethod(lambda: (_ for _ in ()).throw(stop))

        def validate_json(self, *args: object, **kwargs: object) -> None:
            return None

        def read_bytes(self, *args: object, **kwargs: object) -> bytes:
            return b"{}\n"

    def poisoned_loads(*args: object, **kwargs: object) -> object:
        nonlocal loads_called
        loads_called = True
        raise AssertionError("portable load entered JSON decode after cancellation")

    monkeypatch.setattr(portable_views_module, "_PublicationViewReader", FakeReader)
    monkeypatch.setattr(portable_views_module.json, "loads", poisoned_loads)
    with pytest.raises(ValueError) as caught:
        portable_views_module._load_json(
            Path("unused.json"),
            label="portable test JSON",
            max_bytes=1024,
            require_canonical=True,
            reader=FakeReader(),  # type: ignore[arg-type]
        )
    assert caught.value is stop
    assert not loads_called


def test_portable_snapshot_polls_before_json_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = ValueError("injected portable pre-decode stop")
    armed = False
    loads_called = False

    class ArmedText(str):
        def __len__(self) -> int:
            nonlocal armed
            armed = True
            return super().__len__()

    def check_cancelled() -> None:
        if armed:
            raise stop

    def poisoned_loads(*args: object, **kwargs: object) -> object:
        nonlocal loads_called
        loads_called = True
        raise AssertionError("portable snapshot entered its JSON round trip")

    monkeypatch.setattr(portable_views_module.json, "loads", poisoned_loads)

    with pytest.raises(ValueError) as caught:
        portable_views_module._bounded_json_object_snapshot(
            {"value": ArmedText("x")},
            label="portable pre-decode config",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert not loads_called


def test_portable_snapshot_current_errors_precede_armed_stop() -> None:
    stop = RuntimeError("injected portable snapshot stop")
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        raise stop

    with pytest.raises(TypeError, match="text pairs") as environment_error:
        portable_views_module._environment_snapshot(
            {"bad": object()},  # type: ignore[dict-item]
            check_cancelled=check_cancelled,
        )
    with pytest.raises(TypeError, match="Path values") as forbidden_error:
        portable_views_module._forbidden_paths_snapshot(
            (object(),),  # type: ignore[arg-type]
            check_cancelled=check_cancelled,
        )

    assert environment_error.value is not stop
    assert forbidden_error.value is not stop
    assert polls == 0


def test_portable_snapshot_none_uses_legacy_single_pass_shapes() -> None:
    class SinglePassMapping(Mapping[str, object]):
        def __init__(self, values: dict[str, object]) -> None:
            self.values = values
            self.iterations = 0

        def __getitem__(self, key: str) -> object:
            return self.values[key]

        def __iter__(self) -> Iterator[str]:
            self.iterations += 1
            if self.iterations > 1:
                raise AssertionError("portable snapshot reread caller mapping")
            return iter(self.values)

        def __len__(self) -> int:
            return len(self.values)

    config = SinglePassMapping({"value": 1})
    environment = SinglePassMapping({"NAME": "value"})

    assert portable_views_module._bounded_json_object_snapshot(
        config,
        label="portable test config",
    ) == {"value": 1}
    assert portable_views_module._environment_snapshot(environment) == {"NAME": "value"}
    assert config.iterations == 1
    assert environment.iterations == 1


def test_portable_semantic_scans_poll_one_maximum_string_exactly() -> None:
    value = "x" * (64 * 1024 * 1024)
    stop = BaseException("injected portable maximum-string stop")
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if polls == 3:
            raise stop

    with pytest.raises(BaseException) as caught:
        portable_views_module._assert_no_secret_fields_interruptibly(
            {"description": value},
            source="portable maximum string",
            check_cancelled=check_cancelled,
        )

    assert caught.value is stop
    assert polls == 3


def test_portable_semantic_current_string_matches_precede_armed_stop() -> None:
    stop = RuntimeError("injected portable current-string stop")
    armed = False

    class ArmedText(str):
        def __len__(self) -> int:
            nonlocal armed
            armed = True
            return super().__len__()

    def check_cancelled() -> None:
        if armed:
            raise stop

    credential = ArmedText(
        "https://user:password@example.test/" + "x" * (64 * 1024 * 1024)
    )
    with pytest.raises(ValueError, match="URL credentials") as caught:
        portable_views_module._assert_no_secret_fields_interruptibly(
            {"description": credential},
            source="portable credential string",
            check_cancelled=check_cancelled,
        )
    assert caught.value is not stop

    path_text = ArmedText("/forbidden/build/root" + "x" * (64 * 1024 * 1024))
    assert portable_views_module._contains_pattern(
        path_text,
        ("/forbidden/build/root",),
        check_cancelled=check_cancelled,
    )


def test_portable_route_scalar_equality_attests_current_chunk() -> None:
    stop = RuntimeError("injected portable route-equality stop")
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        raise stop

    assert not portable_views_module._json_values_equal_interruptibly(
        "a" + "x" * (128 * 1024),
        "b" + "x" * (128 * 1024),
        check_cancelled=check_cancelled,
    )
    assert polls == 0

    left = "".join(("x" * (64 * 1024), "x" * (64 * 1024)))
    right = "".join(("x" * (64 * 1024), "x" * (64 * 1024)))
    assert left is not right
    with pytest.raises(RuntimeError) as caught:
        portable_views_module._json_values_equal_interruptibly(
            left,
            right,
            check_cancelled=check_cancelled,
        )
    assert caught.value is stop


def test_portable_vector_model_suffix_is_interruptible_and_equivalent() -> None:
    model = "vendor/" + "m" * (16 * 1024 * 1024)
    stop = RuntimeError("injected model-suffix stop")

    def check_cancelled() -> None:
        raise stop

    with pytest.raises(RuntimeError) as caught:
        portable_views_module._vector_model_suffix(
            model,
            check_cancelled=check_cancelled,
        )
    assert caught.value is stop
    assert portable_views_module._vector_model_suffix(
        "vendor/model",
        check_cancelled=lambda: None,
    ) == portable_views_module._vector_model_suffix(
        "vendor/model",
        check_cancelled=None,
    )


def test_portable_document_canonicalization_polls_nested_key_sort() -> None:
    document = {
        "page_content": "VALUE = 1",
        "metadata": {f"key_{index:06d}": index for index in range(100_000)},
    }
    expected = b"".join(canonical_json_array_chunks((document,)))
    assert (
        b"".join(
            portable_views_module._canonical_json_array_chunks_interruptibly(
                (document,),
                check_cancelled=lambda: None,
            )
        )
        == expected
    )

    stop = RuntimeError("injected nested document-key stop")
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if polls == 2:
            raise stop

    with pytest.raises(RuntimeError) as caught:
        b"".join(
            portable_views_module._canonical_json_array_chunks_interruptibly(
                (document,),
                check_cancelled=check_cancelled,
            )
        )
    assert caught.value is stop


def test_portable_canonical_payload_comparison_is_interruptible() -> None:
    value = {"value": "x" * (128 * 1024)}
    payload = portable_views_module._json_bytes(value)
    stop = StopIteration("injected canonical payload stop")

    def check_cancelled() -> None:
        raise stop

    with pytest.raises(StopIteration) as caught:
        portable_views_module._canonical_json_payload_matches_interruptibly(
            value,
            payload,
            check_cancelled=check_cancelled,
        )
    assert caught.value is stop

    assert not portable_views_module._canonical_json_payload_matches_interruptibly(
        value,
        b"!" + payload[1:],
        check_cancelled=check_cancelled,
    )


def test_portable_route_and_inventory_long_passes_are_interruptible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = KeyboardInterrupt("injected portable long-semantic stop")
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if polls == 8:
            raise stop

    route_config = {
        "builder_schema": 2,
        "embedding_model": "test/model",
        "embedding_provider": "huggingface",
        "embedding_dimension": 4,
        "dimension": 4,
        "embedding_kwargs": {
            f"public_option_{index}": index for index in range(100_000)
        },
    }
    with pytest.raises(KeyboardInterrupt) as route_caught:
        portable_views_module.resolve_embedding_artifact_route(
            route_config,
            environ={},
            check_cancelled=check_cancelled,
        )
    assert route_caught.value is stop

    inventory = tuple((f"nested/file-{index}.bin", "file") for index in range(100_000))
    monkeypatch.setattr(
        portable_views_module,
        "_view_inventory",
        lambda _ownership: inventory,
    )
    polls = 0
    with pytest.raises(KeyboardInterrupt) as inventory_caught:
        portable_views_module._owned_inventory_paths(
            Path("/portable-view"),
            object(),
            kind="file",
            check_cancelled=check_cancelled,
        )
    assert inventory_caught.value is stop


def test_portable_inventory_current_policy_error_precedes_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = RuntimeError("injected portable inventory stop")
    inventory = (("unexpected.bin", "file"), ("future.bin", "file"))
    monkeypatch.setattr(
        portable_views_module,
        "_view_inventory",
        lambda _ownership: inventory,
    )

    def check_cancelled() -> None:
        raise stop

    with pytest.raises(ValueError, match="unexpected file") as caught:
        portable_views_module._assert_exact_view_tree(
            ownership=object(),
            allowed_files=set(),
            required_files=set(),
            label="portable test view",
            check_cancelled=check_cancelled,
        )

    assert caught.value is not stop


def test_portable_none_route_resolution_uses_legacy_call_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = object()
    calls = 0

    def legacy_resolve(
        config: Mapping[str, object],
        *,
        environ: Mapping[str, str] | None,
    ) -> object:
        nonlocal calls
        calls += 1
        assert config == {"dimension": 4}
        assert environ == {}
        return expected

    monkeypatch.setattr(
        portable_views_module,
        "resolve_embedding_artifact_route",
        legacy_resolve,
    )

    assert (
        portable_views_module._resolve_embedding_artifact_route_interruptibly(
            {"dimension": 4},
            environ={},
            check_cancelled=None,
        )
        is expected
    )
    assert calls == 1


@pytest.mark.parametrize("forgery", ("path", "size", "path-subclass"))
def test_portable_repository_identity_forgery_precedes_armed_stop(
    tmp_path: Path,
    forgery: str,
) -> None:
    repo, _bm25 = _bm25_view(tmp_path)
    repository_source = capture_repository_source(repo)
    try:
        retained = repository_source.authenticated_identity_snapshot()
        assert len(retained.file_records) == 1
        record = retained.file_records[0]

        class ForgedPath(str):
            pass

        if forgery == "path":
            forged_record = replace(record, path="forged.py")
            expected = ValueError
        elif forgery == "size":
            forged_record = replace(record, size=record.size + 1)
            expected = ValueError
        else:
            forged_record = replace(record, path=ForgedPath(record.path))
            expected = TypeError
        forged = replace(retained, file_records=(forged_record,))
        stop = BaseException("injected portable identity stop")
        polls = 0

        def check_cancelled() -> None:
            nonlocal polls
            polls += 1
            raise stop

        with pytest.raises(expected) as caught:
            portable_views_module._attest_repository_identity_snapshot(
                forged,
                retained,
                check_cancelled=check_cancelled,
            )

        assert caught.value is not stop
        assert polls == 0
    finally:
        repository_source.close()


def test_content_bound_repository_mismatch_precedes_terminal_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _bm25 = _bm25_view(tmp_path)
    (repo / "helper.py").write_text("HELPER = 1\n", encoding="utf-8")
    repository_source = capture_repository_source(repo)
    repository_identity = repository_source.authenticated_identity_snapshot()
    first, second = repository_identity.file_records
    object.__setattr__(
        repository_identity,
        "file_records",
        (first, replace(second, path=first.path)),
    )
    stop = RuntimeError("terminal portable repository record stop")
    polls = 0
    armed = False
    real_detach = portable_views_module._exact_repository_identity_value

    def detach_then_arm(value: object, **kwargs: object) -> object:
        nonlocal armed
        result = real_detach(value, **kwargs)  # type: ignore[arg-type]
        armed = True
        return result

    monkeypatch.setattr(
        portable_views_module,
        "_exact_repository_identity_value",
        detach_then_arm,
    )

    def check_cancelled() -> None:
        nonlocal polls
        if not armed:
            return
        polls += 1
        if polls > 1:
            raise stop

    try:
        with pytest.raises(RuntimeError, match="repeats a file record") as caught:
            portable_views_module._authenticated_repository_source_files(
                repository_identity,
                check_cancelled=check_cancelled,
            )

        assert caught.value is not stop
        assert polls == 1
        assert repository_source.usable
    finally:
        repository_source.close()


def test_publication_view_records_stop_before_poisoned_tail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _repo, bm25 = _bm25_view(tmp_path)
    ownership = capture_directory_ownership(bm25)
    records = tuple(portable_views_module.directory_ownership_file_records(ownership))
    assert len(records) == 2
    stop = ValueError("injected portable publication record stop")
    poison_consumed = False

    class PoisonedRecord:
        @property
        def path(self) -> str:
            nonlocal poison_consumed
            poison_consumed = True
            raise AssertionError("publication reader consumed its poisoned record")

    def guarded_records(_ownership: object) -> tuple[object, ...]:
        return (records[0], PoisonedRecord())

    monkeypatch.setattr(
        portable_views_module,
        "directory_ownership_file_records",
        guarded_records,
    )

    def check_cancelled() -> None:
        raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module._PublicationViewReader(
            publication,
            ownership,
            check_cancelled=check_cancelled,
        )

    with pytest.raises(ValueError) as caught:
        reopen_authenticated_directory(bm25, ownership, validate)

    assert caught.value is stop
    assert not poison_consumed


def test_publication_view_record_mismatch_precedes_terminal_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _repo, bm25 = _bm25_view(tmp_path)
    ownership = capture_directory_ownership(bm25)
    records = tuple(portable_views_module.directory_ownership_file_records(ownership))
    assert len(records) == 2
    duplicate = replace(records[1], path=records[0].path)
    stop = RuntimeError("terminal portable publication record stop")
    polls = 0

    def duplicate_records(_ownership: object) -> tuple[object, ...]:
        return (records[0], duplicate)

    monkeypatch.setattr(
        portable_views_module,
        "directory_ownership_file_records",
        duplicate_records,
    )

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if polls > 1:
            raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        portable_views_module._PublicationViewReader(
            publication,
            ownership,
            check_cancelled=check_cancelled,
        )

    with pytest.raises(RuntimeError, match="repeats a file record") as caught:
        reopen_authenticated_directory(bm25, ownership, validate)

    assert caught.value is not stop
    assert polls == 1


@pytest.mark.parametrize("mutate", (False, True))
def test_publication_view_root_reconciles_exact_cancellation(
    tmp_path: Path,
    mutate: bool,
) -> None:
    _repo, bm25 = _bm25_view(tmp_path)
    ownership = capture_directory_ownership(bm25)
    stop = KeyboardInterrupt("injected portable ownership stop")
    polls = 0

    def validate(publication: PublicationDirectoryReader) -> None:
        reader = portable_views_module._PublicationViewReader(
            publication,
            ownership,
            check_cancelled=check_cancelled,
        )
        reader.verify_root()

    def check_cancelled() -> None:
        nonlocal polls
        polls += 1
        if mutate:
            (bm25 / "documents.json").write_bytes(b"[]\n")
        raise stop

    expected = RuntimeError if mutate else KeyboardInterrupt
    with pytest.raises(expected) as caught:
        reopen_authenticated_directory(
            bm25,
            ownership,
            validate,
        )

    assert polls == 1
    if mutate:
        assert "changed" in str(caught.value)
        assert caught.value is not stop
    else:
        assert caught.value is stop


@pytest.mark.parametrize("operation", ("read_bytes", "validate_json"))
@pytest.mark.parametrize("mutate", (False, True))
def test_publication_file_reconciles_callback_before_leaving_authenticated_context(
    tmp_path: Path,
    operation: str,
    mutate: bool,
) -> None:
    _repo, bm25 = _bm25_view(tmp_path)
    target = bm25 / "large.json"
    payload = _canonical_json_bytes({"value": "x" * (2 * 1024 * 1024)})
    target.write_bytes(payload)
    ownership = capture_directory_ownership(bm25)
    stop = KeyboardInterrupt("injected authenticated file stop")
    reading = False
    polls = 0

    def check_cancelled() -> None:
        nonlocal polls
        if not reading:
            return
        polls += 1
        if mutate:
            replacement = payload.replace(b"x", b"y")
            assert len(replacement) == len(payload)
            target.write_bytes(replacement)
        raise stop

    def validate(publication: PublicationDirectoryReader) -> None:
        nonlocal reading
        reader = portable_views_module._PublicationViewReader(
            publication,
            ownership,
            check_cancelled=check_cancelled,
        )
        reading = True
        path = reader.root / "large.json"
        if operation == "read_bytes":
            reader.read_bytes(path, max_bytes=len(payload))
        else:
            reader.validate_json(
                path,
                label="portable authenticated callback JSON",
                max_bytes=len(payload),
            )

    expected = RuntimeError if mutate else KeyboardInterrupt
    with pytest.raises(expected) as caught:
        reopen_authenticated_directory(bm25, ownership, validate)

    assert polls == 1
    if mutate:
        assert caught.value is not stop
    else:
        assert caught.value is stop
