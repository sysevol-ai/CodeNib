# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse
import errno
import json
import sys
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
import yaml

import codenib.web.local as local_module
from codenib import cli
from codenib._module_command import module_command
from codenib.repository_source_selection import RepositorySourceSelection
from codenib.source_fingerprint import RepositorySourceBinding
from codenib.web import launcher
from codenib.web.local import prepare_local_wiki

_TEST_COMMIT = "c" * 40
_TEST_SOURCE_FINGERPRINT = "sha256-v2:" + ("d" * 64)


def _current_manifest_with_fresh_index(repo: Path, entry) -> object:
    from codenib.compiler.manifest import RepoManifest

    selection = RepositorySourceSelection()
    entry.commit = _TEST_COMMIT
    entry.source_fingerprint = _TEST_SOURCE_FINGERPRINT
    entry.source_selection_digest = selection.digest
    return RepoManifest(
        repo_path=str(repo),
        commit=_TEST_COMMIT,
        last_indexed_commit=_TEST_COMMIT,
        source_fingerprint=_TEST_SOURCE_FINGERPRINT,
        last_indexed_source_fingerprint=_TEST_SOURCE_FINGERPRINT,
        source_selection=selection,
        last_indexed_source_selection_digest=selection.digest,
        languages=["python"],
        indexes={entry.index_type: entry},
    )


def test_parser_exposes_release_commands() -> None:
    parser = cli.build_parser()

    for command in ("index", "wiki", "export", "publish", "mcp", "doctor"):
        args = parser.parse_args([command])
        assert args.command == command

    toolchain = parser.parse_args(
        ["toolchain", "install", ".", "--scope", "all", "--dry-run"]
    )
    assert toolchain.command == "toolchain"
    assert toolchain.toolchain_command == "install"
    assert toolchain.scope == "all"
    assert toolchain.dry_run is True

    publish = parser.parse_args(["publish", "."])
    assert publish.preset == "auto"


def test_index_parser_accepts_exact_source_exclusions() -> None:
    args = cli.build_parser().parse_args(
        [
            "index",
            ".",
            "--exclude-dir",
            "ios/Pods",
            "--exclude-dir",
            "generated/api",
        ]
    )

    assert args.exclude_dir == ["ios/Pods", "generated/api"]
    assert args.clear_exclude_dirs is False


def test_api_level_prints_alone_for_the_desktop_host_check(capsys) -> None:
    from codenib._api import API_LEVEL

    with pytest.raises(SystemExit) as exc_info:
        cli.build_parser().parse_args(["--api-level"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out == f"{API_LEVEL}\n"


def test_api_level_matches_the_desktop_app() -> None:
    from codenib._api import API_LEVEL

    checkouts = (
        Path(__file__).resolve().parents[1] / "desktop/src-tauri/src/checkouts.rs"
    )
    assert f"pub const CODENIB_API: u32 = {API_LEVEL};" in checkouts.read_text()


def test_source_selection_flags_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.build_parser().parse_args(
            [
                "codegraph",
                "init",
                ".",
                "--exclude-dir",
                "ios",
                "--clear-exclude-dirs",
            ]
        )

    assert exc_info.value.code == 2


def test_source_selection_reuses_the_persisted_manifest_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import MANIFEST_FILENAME, RepoManifest
    from codenib.paths import repo_index_dir

    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    selection = RepositorySourceSelection(("generated/api", "ios/Pods"))
    RepoManifest(repo_path=str(repo), source_selection=selection).save(
        repo_index_dir(repo) / MANIFEST_FILENAME
    )
    args = cli.build_parser().parse_args(["index", str(repo), "--preset", "fast"])

    resolved = cli._resolve_repository_source_selection(repo, args)

    assert resolved.action == "reuse"
    assert resolved.selection == selection
    assert resolved.selection is not selection


def test_source_selection_migrates_legacy_manifest_without_aliasing_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import (
        LEGACY_MANIFEST_VERSION,
        MANIFEST_FILENAME,
        RepoManifest,
    )
    from codenib.paths import repo_index_dir

    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    RepoManifest(
        version=LEGACY_MANIFEST_VERSION,
        repo_path=str(repo),
        source_selection=None,
    ).save(repo_index_dir(repo) / MANIFEST_FILENAME)
    args = cli.build_parser().parse_args(["index", str(repo), "--preset", "fast"])

    resolved = cli._resolve_repository_source_selection(repo, args)

    assert resolved.action == "migrate"
    assert resolved.selection == RepositorySourceSelection()


def test_source_selection_rejects_noncanonical_cli_paths(tmp_path: Path) -> None:
    args = cli.build_parser().parse_args(
        ["index", str(tmp_path), "--exclude-dir", "ios/../secrets"]
    )

    with pytest.raises(cli.CLIError, match="invalid --exclude-dir"):
        cli._resolve_repository_source_selection(tmp_path, args)


def test_mcp_artifact_repo_is_explicit() -> None:
    parser = cli.build_parser()

    query_only = parser.parse_args(["mcp", "--artifact", "/tmp/context"])
    bound = parser.parse_args(
        ["mcp", "--artifact", "/tmp/context", "--repo", "/tmp/repo"]
    )

    assert query_only.repo is None
    assert bound.repo == "/tmp/repo"


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--port", "-1"),
        ("--port", "65536"),
        ("--api-port", "-1"),
        ("--api-port", "70000"),
    ],
)
def test_wiki_parser_rejects_invalid_tcp_ports(flag: str, value: str) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.build_parser().parse_args(["wiki", ".", flag, value])

    assert exc_info.value.code == 2


def test_wiki_parser_takes_zero_for_any_free_port() -> None:
    # The Mac app starts Wikis (also on SSH hosts) with 0 and reads the
    # chosen API port from the "CodeNib API is ready" line.
    args = cli.build_parser().parse_args(
        ["wiki", ".", "--port", "0", "--api-port", "0"]
    )
    assert (args.port, args.api_port) == (0, 0)


def test_wiki_rejects_colliding_ports_before_repository_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = cli.build_parser().parse_args(
        ["wiki", ".", "--port", "8123", "--api-port", "8123"]
    )
    monkeypatch.setattr(
        cli,
        "resolve_repo_path",
        lambda _value: pytest.fail("port preflight must run before repository work"),
    )

    with pytest.raises(cli.CLIError, match="must be different"):
        cli._run_wiki(args)


def test_export_parser_accepts_pages_mount_options() -> None:
    args = cli.build_parser().parse_args(
        [
            "export",
            ".",
            "--output",
            "/tmp/wiki",
            "--base-path",
            "/project",
            "--frontend-dir",
            "/tmp/frontend",
        ]
    )

    assert args.output == "/tmp/wiki"
    assert args.base_path == "/project"
    assert args.frontend_dir == "/tmp/frontend"


@pytest.mark.parametrize(
    "extra",
    [
        [],
        ["--frontend-dir", "/frontend"],
        ["--base-path", "/wiki"],
        ["--trial-api-base", "https://example.com"],
    ],
)
def test_okf_export_validates_inputs_before_repository_work(monkeypatch, extra):
    monkeypatch.setattr(
        cli, "resolve_repo_path", lambda _: pytest.fail("unexpected repository work")
    )
    values = ["export", "--format", "okf"]
    if extra:
        values += [
            "--wiki-config",
            "/wiki.yaml",
            "--wiki-repo",
            "demo",
            "--output",
            "/output",
        ] + extra
    with pytest.raises(cli.CLIError, match="OKF export"):
        cli._run_export(cli.build_parser().parse_args(values))


def test_okf_cli_routes_cached_export_and_explicit_agent_pointer(
    tmp_path, monkeypatch, capsys
):
    from codenib.web import static_export
    from codenib.wiki import agent_pointer

    calls = []
    output = tmp_path / "bundle"

    def export(config, repo_id, destination, **kwargs):
        calls.append((config, repo_id, destination, kwargs))
        return SimpleNamespace(
            output_dir=output,
            repo_id=repo_id,
            page_count=2,
            manifest_path=output / "codenib-okf.json",
        )

    monkeypatch.setattr(static_export, "export_cached_wiki", export)
    monkeypatch.setattr(
        agent_pointer,
        "write_agent_pointers",
        lambda bundle, directory: calls.append((bundle, directory)) or [],
    )
    args = cli.build_parser().parse_args(
        [
            "export",
            "--format",
            "okf",
            "--wiki-config",
            "/wiki.yaml",
            "--wiki-repo",
            "demo",
            "--output",
            str(output),
            "--agent-dir",
            str(tmp_path),
        ]
    )
    assert cli._run_export(args) == 0
    assert calls[0][3]["export_format"] == "okf"
    assert calls[1] == (output, tmp_path)
    assert "OKF Wiki:" in capsys.readouterr().out


def test_export_rejects_ambiguous_cached_source_before_repository_work(monkeypatch):
    monkeypatch.setattr(
        cli, "resolve_repo_path", lambda _: pytest.fail("unexpected repository work")
    )
    args = cli.build_parser().parse_args(
        [
            "export",
            ".",
            "--wiki-config",
            "/config.yaml",
            "--wiki-repo",
            "demo",
            "--output",
            "/site",
        ]
    )
    with pytest.raises(cli.CLIError, match="choose a repository path"):
        cli._run_export(args)


def test_cached_export_requires_all_operator_inputs():
    args = cli.build_parser().parse_args(["export", "--wiki-config", "/config.yaml"])
    with pytest.raises(
        cli.CLIError, match="requires --wiki-config, --wiki-repo and --output"
    ):
        cli._run_export(args)


def test_browser_trial_rejects_index_derived_export_before_repository_work(monkeypatch):
    monkeypatch.setattr(
        cli, "resolve_repo_path", lambda _: pytest.fail("unexpected repository work")
    )
    args = cli.build_parser().parse_args(
        ["export", ".", "--trial-api-base", "https://source.example"]
    )
    with pytest.raises(cli.CLIError, match="requires --wiki-config and --wiki-repo"):
        cli._run_export(args)


def test_publish_and_artifact_parsers_expose_distribution_options() -> None:
    publish = cli.build_parser().parse_args(
        [
            "publish",
            ".",
            "--preset",
            "semantic",
            "--site-output",
            "/tmp/site",
            "--context-output",
            "/tmp/context",
            "--repository",
            "example/project",
            "--base-path",
            "/project",
            "--embedding-provider",
            "openai",
            "--exclude-dir",
            "ios/Pods",
        ]
    )
    artifact = cli.build_parser().parse_args(
        [
            "artifact",
            "pack",
            ".",
            "--output",
            "/tmp/context",
            "--view",
            "bm25,vector",
        ]
    )

    assert publish.preset == "semantic"
    assert publish.site_output == "/tmp/site"
    assert publish.context_output == "/tmp/context"
    assert publish.repository == "example/project"
    assert publish.embedding_provider == "openai"
    assert publish.exclude_dir == ["ios/Pods"]
    assert publish.clear_exclude_dirs is False
    assert artifact.artifact_command == "pack"
    assert artifact.view == ["bm25,vector"]


def test_artifact_parser_exposes_only_supported_commands() -> None:
    parser = cli.build_parser()
    top_level = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    artifact = top_level.choices["artifact"]
    commands = next(
        action
        for action in artifact._actions
        if isinstance(action, argparse._SubParsersAction)
    )

    assert sorted(commands.choices) == ["fetch", "mcp-config", "pack", "verify"]


def test_wiki_parser_accepts_headless_quality_audit() -> None:
    args = cli.build_parser().parse_args(["wiki", ".", "--audit", "--audit-json"])

    assert args.audit is True
    assert args.audit_json is True


def test_doctor_parser_accepts_model_backend_options() -> None:
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--require",
            "agent",
            "--model",
            "openai/local-model",
            "--model-provider",
            "openai",
            "--api-base",
            "http://localhost:4000/v1",
            "--api-key-env",
            "LOCAL_LLM_KEY",
            "--model-option",
            "api_version=2025-01-01",
            "--model-option",
            "extra_body.reasoning.enabled=false",
            "--probe-model",
        ]
    )

    assert args.model == "openai/local-model"
    assert args.model_provider == "openai"
    assert args.api_base == "http://localhost:4000/v1"
    assert args.api_key_env == "LOCAL_LLM_KEY"
    assert args.model_option == [
        "api_version=2025-01-01",
        "extra_body.reasoning.enabled=false",
    ]
    assert args.probe_model is True


def test_index_parser_accepts_remote_embedding_route() -> None:
    args = cli.build_parser().parse_args(
        [
            "index",
            ".",
            "--preset",
            "semantic",
            "--embedding-provider",
            "openai",
            "--embedding-model",
            "text-embedding-3-small",
            "--embedding-dimension",
            "1536",
            "--embedding-endpoint",
            "https://inference.example.test/v1",
            "--embedding-api-key-env",
            "MODELS_TOKEN",
        ]
    )

    assert args.embedding_provider == "openai"
    assert args.embedding_model == "text-embedding-3-small"
    assert args.embedding_dimension == 1536
    assert args.embedding_endpoint == "https://inference.example.test/v1"
    assert args.embedding_api_key_env == "MODELS_TOKEN"


def test_doctor_parser_accepts_repository_graph_context() -> None:
    args = cli.build_parser().parse_args(
        [
            "doctor",
            ".",
            "--require",
            "graph",
            "--language",
            "python,typescript",
        ]
    )

    assert args.repo == "."
    assert args.require == ["graph"]
    assert args.language == ["python,typescript"]


@pytest.mark.parametrize(
    ("tools", "expected_code", "expected_status"),
    [
        ({"scip-go": "/tools/scip-go"}, 1, "[MISSING] Python (python)"),
        ({"scip-python": "/tools/scip-python"}, 1, "[MISSING] Python (python)"),
        (
            {
                "scip-python": "/tools/scip-python",
                "basedpyright-langserver": "/tools/basedpyright-langserver",
            },
            0,
            "[OK     ] Python (python)",
        ),
    ],
)
def test_doctor_requires_the_repository_language_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tools: dict[str, str],
    expected_code: int,
    expected_status: str,
) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "scip-python")
    monkeypatch.setattr(cli, "_check_module", lambda _name: True)
    monkeypatch.setattr(cli.shutil, "which", lambda command: tools.get(command))

    code = cli.run(
        [
            "doctor",
            str(tmp_path),
            "--require",
            "graph",
            "--language",
            "python",
        ]
    )

    output = capsys.readouterr().out
    assert code == expected_code
    assert expected_status in output
    assert "scip; command=scip-python index" in output


def test_doctor_needs_only_pyrefly_for_the_default_python_graph(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from codenib.toolchains import PYREFLY_VERSION

    pyrefly = tmp_path / "pyrefly"
    pyrefly.write_text(f'#!/bin/sh\necho "pyrefly {PYREFLY_VERSION}"\n')
    pyrefly.chmod(0o755)
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    monkeypatch.delenv("CODENIB_PYTHON_GRAPH_PROVIDER", raising=False)
    monkeypatch.setenv("CODENIB_PYREFLY", str(pyrefly))
    monkeypatch.setattr(cli, "_check_module", lambda _name: True)
    monkeypatch.setattr(cli.shutil, "which", lambda command: None)

    code = cli.run(
        ["doctor", str(tmp_path), "--require", "graph", "--language", "python"]
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "[OK     ] Python (python)" in output
    assert "scip; command=pyrefly check --report-glean" in output


def test_doctor_model_config_reports_missing_named_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MISSING_LLM_KEY", raising=False)
    args = SimpleNamespace(
        model="openai/local-model",
        api_base="http://localhost:4000/v1",
        api_key_env="MISSING_LLM_KEY",
    )

    label, ok, detail = cli._doctor_model_config(args)

    assert label == "Model configuration"
    assert ok is False
    assert "MISSING_LLM_KEY is unset" in detail


def test_doctor_model_config_uses_litellm_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import litellm

    captured = {}

    def validate_environment(**kwargs):
        captured.update(kwargs)
        return {"keys_in_environment": True, "missing_keys": []}

    monkeypatch.setenv("LOCAL_LLM_KEY", "secret")
    monkeypatch.setattr(cli, "_check_module", lambda _name: True)
    monkeypatch.setattr(litellm, "validate_environment", validate_environment)
    args = SimpleNamespace(
        model="openai/local-model",
        api_base="http://localhost:4000/v1",
        api_key_env="LOCAL_LLM_KEY",
    )

    _, ok, detail = cli._doctor_model_config(args)

    assert ok is True
    assert "endpoint=http://localhost:4000/v1" in detail
    assert captured == {
        "model": "openai/local-model",
        "api_base": "http://localhost:4000/v1",
        "api_key": "secret",
    }


def test_doctor_model_probe_checks_product_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import codenib.llm.litellm_chat as chat_module

    class FakeStructured:
        def __init__(self, schema):
            self.schema = schema

        def invoke(self, _messages):
            return self.schema(status="ok")

    class FakeLLM:
        def __init__(self, **_kwargs):
            pass

        def complete(self, _messages):
            return "OK"

        def _call_raw(self, _messages, **_kwargs):
            call = SimpleNamespace(
                function=SimpleNamespace(name="report_backend_ready")
            )
            message = SimpleNamespace(tool_calls=[call])
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

        def with_structured_output(self, schema):
            return FakeStructured(schema)

    monkeypatch.setattr(chat_module, "LiteLLMChat", FakeLLM)
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--model",
            "ollama/qwen3:8b",
            "--api-base",
            "http://localhost:11434",
            "--probe-model",
        ]
    )

    checks = cli._probe_doctor_model(args)

    assert checks == [
        ("Model text probe", True, "response received"),
        ("Model tool probe", True, "function call received"),
        ("Model structured probe", True, "schema response received"),
    ]


def test_doctor_model_probe_stops_after_text_failure_and_redacts_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import codenib.llm.litellm_chat as chat_module

    class FailingLLM:
        def __init__(self, **_kwargs):
            pass

        def complete(self, _messages):
            raise RuntimeError("authentication failed for secret-value")

    monkeypatch.setattr(chat_module, "LiteLLMChat", FailingLLM)
    monkeypatch.setenv("MODEL_KEY", "secret-value")
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--model",
            "openai/model",
            "--api-key-env",
            "MODEL_KEY",
            "--probe-model",
        ]
    )

    checks = cli._probe_doctor_model(args)

    assert checks[0] == (
        "Model text probe",
        False,
        "authentication failed for ***",
    )
    assert checks[1][2] == "skipped: text completion failed"
    assert checks[2][2] == "skipped: text completion failed"


def test_cli_model_options_layer_environment_and_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CODENIB_DEMO_MODEL_OPTIONS",
        '{"timeout":20,"extra_body":{"reasoning":{"enabled":true}}}',
    )
    monkeypatch.setenv(
        "CODENIB_DEMO_WIKI_MODEL_OPTIONS",
        '{"timeout":90,"extra_body":{"wiki_only":true}}',
    )
    args = SimpleNamespace(
        model="openai/local-model",
        model_option=[
            "timeout=45",
            "extra_body.reasoning.enabled=false",
        ],
    )

    assert cli._model_options_for_args(args) == {
        "timeout": 45,
        "extra_body": {"reasoning": {"enabled": False}},
    }
    assert cli._model_options_for_args(
        args,
        include_wiki_environment=True,
    ) == {
        "timeout": 45,
        "extra_body": {
            "reasoning": {"enabled": False},
            "wiki_only": True,
        },
    }


def test_openai_chat_route_maps_to_litellm_without_storing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELS_TOKEN", "runtime-secret")
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--model-provider",
            "openai",
            "--model",
            "gpt-4.1",
            "--api-base",
            "https://inference.example.test/v1",
            "--api-key-env",
            "MODELS_TOKEN",
        ]
    )

    backend = cli._model_backend_for_args(args)

    assert backend is not None
    assert backend.model == "openai/gpt-4.1"
    assert backend.api_base == "https://inference.example.test/v1"
    assert backend.api_key == "runtime-secret"
    assert backend.auth_source == "MODELS_TOKEN"
    assert "runtime-secret" not in repr(backend)


def test_remote_embedding_defaults_and_requires_dimension_for_custom_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "runtime-secret")
    default_args = cli.build_parser().parse_args(
        ["index", "--embedding-provider", "openai"]
    )

    route = cli._embedding_route_for_args(default_args)

    assert route.model == "text-embedding-3-small"
    assert route.dimension == 1536
    custom_args = cli.build_parser().parse_args(
        [
            "index",
            "--embedding-provider",
            "openai",
            "--embedding-model",
            "vendor/custom-model",
        ]
    )
    with pytest.raises(cli.CLIError, match="embedding-dimension"):
        cli._embedding_route_for_args(custom_args)


def test_embedding_dimension_rejects_boolean_values() -> None:
    with pytest.raises(cli.CLIError, match="positive integer"):
        cli._optional_int(True, source="embedding dimension")


def test_openai_embedding_reports_missing_credential_without_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    args = cli.build_parser().parse_args(["index", "--embedding-provider", "openai"])

    route = cli._embedding_route_for_args(args)

    with pytest.raises(ValueError) as raised:
        route.credential()
    assert str(raised.value) == (
        "credential environment variable is unset or empty: OPENAI_API_KEY"
    )


def test_fast_index_does_not_resolve_unused_embedding_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "sample.py").write_text("VALUE = 1\n")
    monkeypatch.setenv("CODENIB_EMBEDDING_PROVIDER", "not a provider")
    captured = {}

    def fake_index(repo_path, **kwargs):
        captured.update(repo_path=repo_path, **kwargs)
        return (
            SimpleNamespace(
                repo_path=str(repo_path),
                languages=kwargs["languages"],
                indexes={"bm25": SimpleNamespace(status="fresh", metadata={})},
            ),
            [],
        )

    monkeypatch.setattr(cli, "index_repository", fake_index)

    assert cli.run(["index", str(tmp_path), "--preset", "fast"]) == 0
    assert captured["views"] == ["bm25"]
    assert "embedding_provider" not in captured


def test_remote_semantic_dependency_check_does_not_require_sentence_transformers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked = []

    def check(module):
        checked.append(module)
        return module in {"faiss", "openai"}

    monkeypatch.setattr(cli, "_check_module", check)

    cli._check_view_dependencies(
        ["vector"],
        embedding_provider="openai",
    )

    assert "faiss" in checked
    assert "openai" in checked
    assert "sentence_transformers" not in checked


def test_doctor_reports_remote_embedding_route_without_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "doctor-secret")
    monkeypatch.setattr(
        cli, "_check_module", lambda module: module in {"faiss", "openai"}
    )
    args = cli.build_parser().parse_args(["doctor", "--embedding-provider", "openai"])

    semantic = cli._doctor_rows(args)["semantic"]
    checks = {label: (ok, detail) for label, ok, detail in semantic}

    assert checks["Embedding route"][0] is True
    assert "openai:text-embedding-3-small" in checks["Embedding route"][1]
    assert "auth=OPENAI_API_KEY" in checks["Embedding route"][1]
    assert "doctor-secret" not in str(semantic)
    assert checks["OpenAI SDK"] == (True, "installed")
    assert "sentence-transformers" not in checks


def test_doctor_embedding_probe_uses_resolved_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import codenib.index.embedding.vector_store as vector_module

    captured = {}

    class FakeStore:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.dimension = kwargs["dimension"]

        def close(self):
            captured["closed"] = True

    monkeypatch.setenv("OPENAI_API_KEY", "probe-secret")
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(vector_module, "CodeVectorStore", FakeStore)
    args = cli.build_parser().parse_args(
        ["doctor", "--embedding-provider", "openai", "--probe-embedding"]
    )

    check = cli._probe_doctor_embedding(args)

    assert check == ("Embedding probe", True, "vector received; dimension=1536")
    assert captured["embedding_provider"] == "openai"
    assert "base_url" not in captured
    assert captured["api_key"] == "probe-secret"
    assert captured["closed"] is True


def test_detect_languages_orders_by_file_count_and_skips_generated_dirs(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "one.py").write_text("def one():\n    pass\n")
    (tmp_path / "src" / "two.py").write_text("def two():\n    pass\n")
    (tmp_path / "main.go").write_text("package main\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "ignored.ts").write_text("export {};\n")
    (tmp_path / ".next").mkdir()
    (tmp_path / ".next" / "ignored.js").write_text("export {};\n")
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "ignored.cpp").write_text("int generated = 1;\n")

    assert cli.detect_languages(tmp_path) == ["python", "go"]


def test_detect_languages_uses_exact_repository_source_selection(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "kept.py").write_text("VALUE = 1\n")
    (tmp_path / "ios" / "Pods").mkdir(parents=True)
    (tmp_path / "ios" / "Pods" / "excluded.go").write_text("package hidden\n")
    (tmp_path / "packages" / "ios" / "Pods").mkdir(parents=True)
    (tmp_path / "packages" / "ios" / "Pods" / "kept.go").write_text("package kept\n")

    assert cli.detect_languages(
        tmp_path,
        source_selection=RepositorySourceSelection(("ios/Pods",)),
    ) == ["go", "python"]


def test_index_command_resolves_selection_before_language_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "kept.py").write_text("VALUE = 1\n")
    (tmp_path / "ios").mkdir()
    (tmp_path / "ios" / "excluded.go").write_text("package hidden\n")
    captured: dict[str, object] = {}

    def fake_index(repo_path, **kwargs):
        captured.update(repo_path=repo_path, **kwargs)
        return (
            SimpleNamespace(
                repo_path=str(repo_path),
                languages=kwargs["languages"],
                source_selection=kwargs["source_selection"],
                indexes={
                    "bm25": SimpleNamespace(status="fresh", metadata={}),
                },
            ),
            [],
        )

    monkeypatch.setattr(cli, "index_repository", fake_index)

    assert (
        cli.run(
            [
                "index",
                str(tmp_path),
                "--preset",
                "fast",
                "--exclude-dir",
                "ios",
            ]
        )
        == 0
    )
    assert captured["languages"] == ["python"]
    assert captured["source_selection"] == RepositorySourceSelection(("ios",))


def test_normalize_languages_accepts_aliases_and_commas() -> None:
    assert cli.normalize_languages(["py,typescript", "c++"]) == [
        "python",
        "typescript",
        "cpp",
    ]


def test_resolve_manifest_path_accepts_repository_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.paths import repo_index_dir

    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    manifest = repo_index_dir(tmp_path) / "repo_manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}")

    assert cli.resolve_manifest_path(str(tmp_path)) == manifest


def test_resolve_manifest_path_falls_back_to_legacy_repository_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    manifest = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest.parent.mkdir()
    manifest.write_text("{}")

    assert cli.resolve_manifest_path(str(tmp_path)) == manifest


def test_index_command_auto_preset_falls_back_without_dense_dependencies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "main.py").write_text("def main():\n    return 0\n")
    captured = {}
    monkeypatch.setattr(cli, "_check_module", lambda _module: False)

    def fake_index(repo_path, *, languages, views, source_selection, rebuild):
        captured.update(
            repo_path=repo_path,
            languages=languages,
            views=views,
            source_selection=source_selection,
            rebuild=rebuild,
        )
        entry = SimpleNamespace(
            status="fresh",
            metadata={"build_duration_seconds": 0.1},
        )
        manifest = SimpleNamespace(
            repo_path=str(repo_path),
            languages=list(languages),
            indexes={"bm25": entry},
        )
        return manifest, []

    monkeypatch.setattr(cli, "index_repository", fake_index)

    assert cli.run(["index", str(tmp_path)]) == 0
    assert captured == {
        "repo_path": tmp_path,
        "languages": ["python"],
        "views": ["bm25"],
        "source_selection": RepositorySourceSelection(),
        "rebuild": False,
    }


def test_auto_preset_selects_hybrid_views_when_semantic_extra_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = cli.build_parser().parse_args(["index", "."])
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)

    assert args.preset == "auto"
    assert cli._selected_views_for_args(args) == ["bm25", "vector"]


def test_auto_preset_preserves_an_explicit_embedding_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = cli.build_parser().parse_args(
        ["index", ".", "--embedding-provider", "openai"]
    )
    monkeypatch.setattr(cli, "_check_module", lambda _module: False)

    assert cli._selected_views_for_args(args) == ["bm25", "vector"]


def test_fast_index_builds_fresh_bm25_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.paths import repo_index_dir

    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "sample.py").write_text(
        "def greet(name: str) -> str:\n"
        '    """Return a greeting."""\n'
        '    return f"hello {name}"\n'
    )

    manifest, failed = cli.index_repository(
        repo,
        languages=["python"],
        views=["bm25"],
    )

    assert failed == []
    assert manifest.languages == ["python"]
    assert manifest.indexes["bm25"].status == "fresh"
    assert (repo_index_dir(repo) / "repo_manifest.json").is_file()
    assert not (repo / ".codenib_cache").exists()


def test_fast_index_accepts_expo_style_contained_absolute_directory_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX Expo-style absolute symlink fixture")
    from codenib.paths import repo_index_dir

    repo = tmp_path / "repo"
    package = repo / "node_modules" / ".pnpm" / "dependency" / "package"
    pods = repo / "ios" / "Pods"
    package.mkdir(parents=True)
    pods.mkdir(parents=True)
    (repo / "sample.py").write_text("def sample():\n    return 1\n")
    (package / "generated.py").write_text("raise AssertionError('ignored')\n")
    (pods / "Dependency").symlink_to(package, target_is_directory=True)
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))

    manifest, failed = cli.index_repository(
        repo,
        languages=["python"],
        views=["bm25"],
    )

    assert failed == []
    assert manifest.indexes["bm25"].status == "fresh"
    assert (repo_index_dir(repo) / "repo_manifest.json").is_file()


def test_index_exclusion_handles_expo_pods_symlink_and_is_reused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX Expo-style absolute symlink fixture")
    from codenib.compiler.manifest import MANIFEST_FILENAME, RepoManifest
    from codenib.paths import repo_index_dir

    repo = tmp_path / "repo"
    package = repo / "node_modules" / ".pnpm" / "dependency" / "package"
    pods = repo / "ios" / "Pods"
    package.mkdir(parents=True)
    pods.mkdir(parents=True)
    (repo / "sample.py").write_text("def sample():\n    return 1\n")
    (package / "generated.py").write_text("GENERATED = 1\n")
    (pods / "Dependency").symlink_to(package, target_is_directory=True)
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))

    first = cli.run(
        [
            "index",
            str(repo),
            "--preset",
            "fast",
            "--language",
            "python",
            "--exclude-dir",
            "ios/Pods",
        ]
    )
    second = cli.run(
        [
            "index",
            str(repo),
            "--preset",
            "fast",
            "--language",
            "python",
        ]
    )
    manifest = RepoManifest.load(repo_index_dir(repo) / MANIFEST_FILENAME)

    assert first == 0
    assert second == 0
    assert manifest.source_selection == RepositorySourceSelection(("ios/Pods",))
    assert manifest.indexes["bm25"].status == "fresh"


def test_semantic_preset_reports_required_extra(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    monkeypatch.setattr(
        cli,
        "_check_module",
        lambda module: module != "faiss",
    )

    assert cli.run(["index", str(tmp_path), "--preset", "semantic"]) == 2
    assert "codenib[semantic]" in capsys.readouterr().err


def test_semantic_index_passes_resolved_openai_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    monkeypatch.setenv("OPENAI_API_KEY", "runtime-secret")
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    captured = {}

    def fake_index(repo_path, **kwargs):
        captured.update(repo_path=repo_path, **kwargs)
        entries = {
            view: SimpleNamespace(status="fresh", metadata={})
            for view in kwargs["views"]
        }
        return (
            SimpleNamespace(
                repo_path=str(repo_path),
                languages=kwargs["languages"],
                indexes=entries,
            ),
            [],
        )

    monkeypatch.setattr(cli, "index_repository", fake_index)

    result = cli.run(
        [
            "index",
            str(tmp_path),
            "--preset",
            "semantic",
            "--embedding-provider",
            "openai",
        ]
    )

    assert result == 0
    assert captured["embedding_provider"] == "openai"
    assert captured["embedding_model"] == "text-embedding-3-small"
    assert captured["embedding_dimension"] == 1536
    assert captured["embedding_endpoint"] is None
    assert captured["embedding_credential_env"] == "OPENAI_API_KEY"
    assert "runtime-secret" not in str(captured)


def test_graph_preset_selects_bm25_and_symbol_graph(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    captured = {}

    def fake_index(repo_path, *, languages, views, source_selection, rebuild):
        assert source_selection == RepositorySourceSelection()
        captured["views"] = views
        entries = {view: SimpleNamespace(status="fresh", metadata={}) for view in views}
        return (
            SimpleNamespace(
                repo_path=str(repo_path),
                languages=list(languages),
                indexes=entries,
            ),
            [],
        )

    monkeypatch.setattr(cli, "_check_view_dependencies", lambda _views: None)
    monkeypatch.setattr(cli, "index_repository", fake_index)

    assert cli.run(["index", str(tmp_path), "--preset", "graph"]) == 0
    assert captured["views"] == ["bm25", "symbol_graph"]


def test_index_summary_reports_partial_graph_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    entry = SimpleNamespace(
        status="fresh",
        metadata={
            "build_duration_seconds": 1.25,
            "partial": True,
            "available_languages": ["python", "typescript"],
            "failed_languages": {"cpp": "compilation database missing"},
        },
    )
    manifest = SimpleNamespace(
        repo_path=str(tmp_path),
        languages=["python", "typescript", "cpp"],
        indexes={"symbol_graph": entry},
    )

    cli._print_index_summary(manifest, ["symbol_graph"])

    output = capsys.readouterr().out
    assert "symbol_graph" in output
    assert "partial: python, typescript" in output
    assert "unavailable: cpp" in output


def test_mcp_command_reports_required_extra(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "_check_module", lambda _module: False)

    assert cli.run(["mcp"]) == 2
    assert "codenib[mcp]" in capsys.readouterr().err


def test_mcp_parser_limits_tool_surface_and_defaults_to_full() -> None:
    parser = cli.build_parser()

    assert parser.parse_args(["mcp"]).tool_surface == "full"
    assert parser.parse_args(["mcp"]).path is None
    assert parser.parse_args(["mcp", "--tool-surface", "explore"]).tool_surface == (
        "explore"
    )
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["mcp", "--tool-surface", "hidden"])

    assert exc_info.value.code == 2


@pytest.mark.parametrize(
    "option",
    (
        "--catalog",
        "--cas-root",
        "--workspace-root",
        "--output",
        "--namespace",
        "--ref",
        "--snapshot",
        "--expected-generation",
    ),
)
def test_mcp_parser_rejects_removed_retained_storage_options(option: str) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.build_parser().parse_args(["mcp", option, "retired"])

    assert exc_info.value.code == 2


@pytest.mark.parametrize("option", ("--repo", "--repository"))
def test_mcp_source_constraints_require_an_artifact(option: str) -> None:
    args = cli.build_parser().parse_args(["mcp", option, "/tmp/context"])

    with pytest.raises(cli.CLIError, match="requires --artifact"):
        cli._mcp_context_mode(args)


def test_mcp_runtime_probe_checks_the_complete_codegraph_runtime(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from codenib.mcp import server

    required: list[tuple[tuple[str, ...], str]] = []
    monkeypatch.setattr(
        cli,
        "_require_modules",
        lambda modules, **kwargs: required.append((tuple(modules), kwargs["extra"])),
    )
    monkeypatch.setattr(
        server,
        "main",
        lambda _command: pytest.fail("runtime probe must not start the MCP server"),
    )

    assert cli.run(["mcp", "--runtime-probe"]) == 0
    assert required == [(("mcp", "igraph", "google.protobuf"), "graph,mcp")]
    assert capsys.readouterr().out == "codenib codegraph mcp runtime ready\n"


@pytest.mark.parametrize("defer_graph", [False, True])
def test_mcp_manifest_forwards_explore_tool_surface(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    defer_graph: bool,
) -> None:
    from codenib.mcp import server

    manifest_path = tmp_path / "repo_manifest.json"
    manifest_path.write_text("{}")
    calls = []
    monkeypatch.setattr(cli, "_require_modules", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr(server, "main", calls.append)
    args = cli.build_parser().parse_args(
        [
            "mcp",
            str(tmp_path),
            "--log-level",
            "WARNING",
            "--tool-surface",
            "explore",
            *(["--defer-graph", "--explore-output", "json"] if defer_graph else []),
        ]
    )

    assert cli._run_mcp(args) == 0
    assert calls == [
        [
            str(manifest_path),
            "--log-level",
            "WARNING",
            "--tool-surface",
            "explore",
            "--explore-output",
            "json" if defer_graph else "text",
            *(["--defer-graph"] if defer_graph else []),
        ]
    ]


def test_mcp_portable_artifact_forwards_full_tool_surface(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.mcp import server

    artifact_path = tmp_path / "portable-context"
    repo_path = tmp_path / "checkout"
    calls = []
    monkeypatch.setattr(cli, "_require_modules", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "resolve_repo_path", lambda _value: repo_path)
    monkeypatch.setattr(server, "main", calls.append)
    args = cli.build_parser().parse_args(
        [
            "mcp",
            "--artifact",
            str(artifact_path),
            "--repo",
            "ignored-checkout",
            "--repository",
            "owner/repository",
            "--log-level",
            "ERROR",
        ]
    )

    assert cli._run_mcp(args) == 0
    assert calls == [
        [
            "--artifact",
            str(artifact_path.resolve()),
            "--repo",
            str(repo_path),
            "--log-level",
            "ERROR",
            "--tool-surface",
            "full",
            "--explore-output",
            "text",
            "--repository",
            "owner/repository",
        ]
    ]


def _test_source_fingerprint(repo: Path, cache: Path) -> str:
    from codenib.source_fingerprint import fingerprint_repository

    return fingerprint_repository(repo, exclude_roots=(cache,)).value


def test_prepare_local_wiki_writes_single_repo_registry(
    tmp_path: Path,
) -> None:
    from codenib.compiler.manifest import IndexEntry, RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    manifest = RepoManifest(
        repo_path=str(tmp_path),
        commit="abc123",
        source_fingerprint=source,
        languages=["python"],
        indexes={
            "bm25": IndexEntry(
                index_type="bm25",
                path=str(manifest_path.parent / "bm25"),
                built_at="2026-07-25T00:00:00+00:00",
                built_at_epoch=0.0,
                status="fresh",
                commit="abc123",
                source_fingerprint=source,
            )
        },
    )
    manifest.save(str(manifest_path))

    local = prepare_local_wiki(
        tmp_path,
        manifest_path,
        frontend_port=3000,
    )

    assert local.config_path.is_file()
    assert (local.data_dir / "qa_registry.json").is_file()
    assert local.repo_id == tmp_path.name.lower()
    # A new Wiki's outline follows the repository's docs, and keeps doing so.
    import yaml as _yaml

    assert _yaml.safe_load(local.config_path.read_text())["wiki_doc_outline"] is True
    again = prepare_local_wiki(tmp_path, manifest_path, frontend_port=3000)
    assert _yaml.safe_load(again.config_path.read_text())["wiki_doc_outline"] is True


def test_an_existing_wiki_keeps_its_code_only_outline(tmp_path: Path) -> None:
    from codenib.web.local import DOC_OUTLINE_CHOICE, _doc_outline_choice

    written = tmp_path / "written"
    (written / "wiki_cache").mkdir(parents=True)
    assert _doc_outline_choice(written) is False
    assert json.loads((written / DOC_OUTLINE_CHOICE).read_text())["on"] is False
    # Decided once: a cache made later does not change it, nor the reverse.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert _doc_outline_choice(fresh) is True
    (fresh / "wiki_cache").mkdir()
    assert _doc_outline_choice(fresh) is True


def test_prepare_local_wiki_capture_return_cancellation_closes_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        source_fingerprint=source,
        languages=["python"],
    ).save(str(manifest_path))
    captured: list[RepositorySourceBinding] = []
    real_capture = local_module.capture_repository_source
    interruption = SystemExit("injected after local wiki capture returned")

    def capture(*args, **kwargs):
        binding = real_capture(*args, **kwargs)
        captured.append(binding)
        raise interruption

    monkeypatch.setattr(local_module, "capture_repository_source", capture)
    with pytest.raises(SystemExit) as caught:
        prepare_local_wiki(tmp_path, manifest_path, frontend_port=3000)

    assert caught.value is interruption
    assert len(captured) == 1
    assert captured[0].closed


def test_prepare_local_wiki_persistent_close_preserves_primary_and_owner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import RepoManifest

    source_path = tmp_path / "module.py"
    source_path.write_text("VALUE = 1\n")
    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        source_fingerprint=source,
        languages=["python"],
    ).save(str(manifest_path))
    source_path.write_text("VALUE = 2\n")
    captured: list[RepositorySourceBinding] = []
    real_capture = local_module.capture_repository_source
    real_close = RepositorySourceBinding.close

    def capture(*args, **kwargs):
        binding = real_capture(*args, **kwargs)
        captured.append(binding)
        return binding

    def persistent_eio(binding: RepositorySourceBinding) -> None:
        if binding in captured:
            raise OSError(errno.EIO, "injected local wiki source close EIO")
        real_close(binding)

    monkeypatch.setattr(local_module, "capture_repository_source", capture)
    monkeypatch.setattr(RepositorySourceBinding, "close", persistent_eio)
    with pytest.raises(ValueError, match="does not match the manifest") as caught:
        prepare_local_wiki(tmp_path, manifest_path, frontend_port=3000)

    assert len(captured) == 1
    owner = caught.value.source_cleanup_owner
    assert owner.pending_sources == (captured[0],)
    assert not captured[0].closed

    monkeypatch.setattr(RepositorySourceBinding, "close", real_close)
    owner.close()
    assert owner.closed
    assert captured[0].closed


def test_prepare_local_wiki_treats_manifest_commit_as_indexed_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        commit="a" * 40,
        source_fingerprint=source,
        languages=["python"],
    ).save(str(manifest_path))
    monkeypatch.setattr(
        "codenib.compiler.checkout_identity.checkout_commit",
        lambda _repo_path: pytest.fail(
            "local content authentication must not claim a Git HEAD attestation"
        ),
    )

    local = prepare_local_wiki(
        tmp_path,
        manifest_path,
        frontend_port=3000,
    )

    registry = json.loads((local.data_dir / "qa_registry.json").read_text())
    assert registry[0]["base_commit"] == "a" * 40


def test_prepare_local_wiki_rejects_changed_source_at_same_commit(
    tmp_path: Path,
) -> None:
    from codenib.compiler.manifest import RepoManifest
    from codenib.source_fingerprint import fingerprint_repository

    source = tmp_path / "module.py"
    source.write_text("VALUE = 1\n")
    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    fingerprint = fingerprint_repository(
        tmp_path,
        exclude_roots=(manifest_path.parent,),
    ).value
    RepoManifest(
        repo_path=str(tmp_path),
        source_fingerprint=fingerprint,
        languages=["python"],
    ).save(str(manifest_path))
    source.write_text("VALUE = 2\n")

    with pytest.raises(
        ValueError,
        match="repository source content does not match the manifest",
    ):
        prepare_local_wiki(
            tmp_path,
            manifest_path,
            frontend_port=3000,
        )


def test_prepare_local_wiki_can_leave_the_check_to_the_service(
    tmp_path: Path,
) -> None:
    """The service reads the source once more and refuses it just the same."""

    from codenib.compiler.manifest import RepoManifest
    from codenib.source_fingerprint import fingerprint_repository
    from codenib.web.config import QAConfig
    from codenib.web.repo_registry import RepoRegistry, load_registry

    source = tmp_path / "module.py"
    source.write_text("VALUE = 1\n")
    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    RepoManifest(
        repo_path=str(tmp_path),
        source_fingerprint=fingerprint_repository(
            tmp_path, exclude_roots=(manifest_path.parent,)
        ).value,
        languages=["python"],
    ).save(str(manifest_path))
    source.write_text("VALUE = 2\n")

    local = prepare_local_wiki(
        tmp_path, manifest_path, frontend_port=3000, check_source=False
    )

    (entry,) = load_registry(str(local.data_dir / "qa_registry.json"))
    with pytest.raises(ValueError, match="does not match the manifest"):
        RepoRegistry(QAConfig())._load_repo_metadata(entry)


@pytest.mark.parametrize(("extra", "checked"), [([], False), (["--no-index"], True)])
def test_wiki_reads_the_source_itself_only_without_an_index_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: list[str],
    checked: bool,
) -> None:
    from codenib.compiler.manifest import IndexEntry

    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    manifest_path = tmp_path / "repo_manifest.json"
    manifest = _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="bm25",
            path=str(tmp_path / "bm25"),
            built_at="2026-12-22T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
        ),
    )
    manifest.save(manifest_path)
    seen: dict[str, object] = {}
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr(cli, "index_repository", lambda *_a, **_k: (manifest, []))
    monkeypatch.setattr(cli, "_print_index_summary", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_args, **kwargs: seen.update(kwargs) or SimpleNamespace(runtime_env={}),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    assert (
        cli.run(["wiki", str(tmp_path), "--preset", "fast", "--no-open", *extra]) == 0
    )
    assert seen["check_source"] is checked


def test_prepare_local_wiki_uses_github_origin_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        commit="abc123",
        source_fingerprint=source,
        languages=["python"],
    ).save(str(manifest_path))
    monkeypatch.setattr(
        "codenib.web.local._origin_url",
        lambda _repo_path: "git@github.com:Example/Project.git",
    )

    local = prepare_local_wiki(
        tmp_path,
        manifest_path,
        frontend_port=3000,
    )

    registry = json.loads((local.data_dir / "qa_registry.json").read_text())
    assert local.repo_id == "project"
    assert registry[0]["repo"] == "example/project"


def test_prepare_generated_wiki_keeps_secret_out_of_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import IndexEntry, RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        commit="abc123",
        source_fingerprint=source,
        languages=["python"],
        indexes={
            "bm25": IndexEntry(
                index_type="bm25",
                path=str(manifest_path.parent / "bm25"),
                built_at="2026-07-25T00:00:00+00:00",
                built_at_epoch=0.0,
                status="fresh",
                commit="abc123",
                source_fingerprint=source,
            )
        },
    ).save(str(manifest_path))
    monkeypatch.setenv("LOCAL_LLM_KEY", "super-secret")

    local = prepare_local_wiki(
        tmp_path,
        manifest_path,
        frontend_port=3000,
        agent_wiki=True,
        model="openai/local-model",
        api_base="http://localhost:4000/v1",
        api_key_env="LOCAL_LLM_KEY",
        model_options={
            "api_version": "2025-01-01",
            "extra_body": {"reasoning": {"enabled": False}},
        },
    )

    config = yaml.safe_load(local.config_path.read_text())
    assert config["wiki_agent"] is True
    assert config["model"] == "openai/local-model"
    assert config["model_api_base"] == "http://localhost:4000/v1"
    assert config["model_options"] == {
        "api_version": "2025-01-01",
        "extra_body": {"reasoning": {"enabled": False}},
    }
    assert "key" not in local.config_path.read_text().lower()
    assert local.runtime_env == {
        "CODENIB_DEMO_MODEL": "openai/local-model",
        "CODENIB_DEMO_API_BASE": "http://localhost:4000/v1",
        "CODENIB_DEMO_MODEL_OPTIONS": (
            '{"api_version":"2025-01-01","extra_body":'
            '{"reasoning":{"enabled":false}}}'
        ),
        "CODENIB_DEMO_API_KEY": "super-secret",
    }


def test_prepare_local_wiki_keeps_embedding_secret_process_local(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import RepoManifest

    manifest_path = tmp_path / ".codenib_cache" / "repo_manifest.json"
    manifest_path.parent.mkdir()
    source = _test_source_fingerprint(tmp_path, manifest_path.parent)
    RepoManifest(
        repo_path=str(tmp_path),
        source_fingerprint=source,
        languages=["python"],
    ).save(str(manifest_path))
    monkeypatch.setenv("EMBEDDING_KEY", "embedding-secret")

    local = prepare_local_wiki(
        tmp_path,
        manifest_path,
        frontend_port=3000,
        embedding_api_key_env="EMBEDDING_KEY",
    )

    assert "embedding-secret" not in local.config_path.read_text()
    assert local.runtime_env["CODENIB_EMBEDDING_API_KEY"] == "embedding-secret"


def test_wiki_audit_injects_local_native_authority_resolver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = {}
    config = SimpleNamespace(
        model="model",
        model_api_base=None,
        model_api_key=None,
        embedding_api_key=None,
        wiki_generation_model="model",
        wiki_generation_api_base=None,
        wiki_generation_api_key=None,
        wiki_generation_options={},
    )
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="owner/sample", base_commit="abc123")
    )

    def resolver(_repo_entry, _manifest, _vector_entry):
        return object()

    class Registry:
        def __init__(self, supplied_config, **kwargs):
            captured["config"] = supplied_config
            captured.update(kwargs)

        def load_all(self):
            captured["loaded"] = True

        def get(self, repo_id):
            assert repo_id == "sample"
            return bundle

    monkeypatch.setattr("codenib.web.config.load_config", lambda _path: config)
    monkeypatch.setattr(
        "codenib.web.native_authority.authorize_local_manifest_vector",
        resolver,
    )
    monkeypatch.setattr("codenib.web.repo_registry.RepoRegistry", Registry)
    monkeypatch.setitem(
        sys.modules,
        "codenib.llm.litellm_chat",
        SimpleNamespace(LiteLLMChat=lambda **_kwargs: object()),
    )
    monkeypatch.setitem(
        sys.modules,
        "codenib.wiki.agent_wiki",
        SimpleNamespace(AgentWiki=lambda *_args, **_kwargs: object()),
    )
    monkeypatch.setitem(
        sys.modules,
        "codenib.wiki.quality",
        SimpleNamespace(audit_wiki=lambda _builder, **_kwargs: {"passed": True}),
    )
    local = SimpleNamespace(
        config_path=tmp_path / "config.yaml",
        runtime_env={},
        repo_id="sample",
        data_dir=tmp_path,
    )

    report = cli._audit_local_wiki(local)

    assert report["passed"] is True
    assert captured == {
        "config": config,
        "native_index_authorization_resolver": resolver,
        "loaded": True,
    }


def test_wiki_audit_exits_without_starting_frontend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from codenib.compiler.manifest import RepoManifest

    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    manifest = tmp_path / "repo_manifest.json"
    RepoManifest(repo_path=str(tmp_path)).save(manifest)
    prepared = SimpleNamespace(repo_id="sample")
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_args, **_kwargs: prepared,
    )
    monkeypatch.setattr(
        cli,
        "_audit_local_wiki",
        lambda _local: {
            "repository": "owner/sample",
            "passed": True,
            "expected_pages": 2,
            "generated_pages": 2,
            "ready_pages": 2,
            "grounding_valid": 2,
            "structural_valid": 2,
            "narrative_valid": 2,
            "fallbacks": 0,
            "details": [],
        },
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki",
        lambda *_args, **_kwargs: pytest.fail("frontend should not start"),
    )

    result = cli.run(["wiki", str(tmp_path), "--no-index", "--audit"])

    output = capsys.readouterr().out
    assert result == 0
    assert "Ready:      2/2" in output
    assert "Result: PASS" in output


def test_wiki_generate_resolves_openai_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from codenib.compiler.manifest import IndexEntry

    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    manifest_path = tmp_path / "repo_manifest.json"
    _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="bm25",
            path=str(tmp_path / "bm25"),
            built_at="2026-08-04T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
        ),
    ).save(manifest_path)
    captured = {}
    local = SimpleNamespace(runtime_env={})
    monkeypatch.setenv("MODELS_TOKEN", "runtime-secret")
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)

    def prepare(*_args, **kwargs):
        captured.update(kwargs)
        return local

    monkeypatch.setattr("codenib.web.local.prepare_local_wiki", prepare)
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki",
        lambda *_args, **_kwargs: 0,
    )

    result = cli.run(
        [
            "wiki",
            str(tmp_path),
            "--no-index",
            "--generate",
            "--model-provider",
            "openai",
            "--model",
            "gpt-4.1",
            "--api-base",
            "https://inference.example.test/v1",
            "--api-key-env",
            "MODELS_TOKEN",
            "--no-open",
        ]
    )

    assert result == 0
    assert captured["model"] == "openai/gpt-4.1"
    assert captured["api_base"] == "https://inference.example.test/v1"
    assert captured["api_key_env"] == "MODELS_TOKEN"
    assert "runtime-secret" not in str(captured)


def _bm25_manifest(tmp_path: Path) -> Path:
    from codenib.compiler.manifest import IndexEntry

    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    manifest_path = tmp_path / "repo_manifest.json"
    _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="bm25",
            path=str(tmp_path / "bm25"),
            built_at="2026-08-04T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
        ),
    ).save(manifest_path)
    return manifest_path


@pytest.mark.parametrize("installed", [True, False])
def test_wiki_generate_without_a_model_uses_claude_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    installed: bool,
) -> None:
    manifest_path = _bm25_manifest(tmp_path)
    for name in ("CODENIB_DEMO_WIKI_MODEL", "CODENIB_DEMO_MODEL"):
        monkeypatch.delenv(name, raising=False)
    captured = {}
    checked = []
    monkeypatch.setattr(
        cli, "_check_module", lambda module: checked.append(module) or True
    )
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr("codenib.llm.claude_code.available", lambda: installed)

    def prepare(*_args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(runtime_env={})

    monkeypatch.setattr("codenib.web.local.prepare_local_wiki", prepare)
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    argv = ["wiki", str(tmp_path), "--no-index", "--generate", "--no-open"]
    if not installed:
        assert cli.run(argv) != 0
        assert "install Claude Code" in capsys.readouterr().err
        return
    assert cli.run(argv) == 0
    assert captured["model"] == "claude-code/sonnet"
    assert captured["api_key_env"] is None and captured["api_base"] is None
    assert captured["prewarm"] is True
    reindex = captured["reindex_argv"]
    expected = module_command("codenib", "index", str(tmp_path))
    assert reindex[: len(expected)] == expected
    assert "litellm" not in checked  # no LiteLLM needed for Claude Code pages
    assert "written by your Claude Code" in capsys.readouterr().out


def test_wiki_without_generate_suggests_claude_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest_path = _bm25_manifest(tmp_path)
    captured = {}
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr("codenib.llm.claude_code.available", lambda: True)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_a, **kwargs: captured.update(kwargs) or SimpleNamespace(),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    assert cli.run(["wiki", str(tmp_path), "--no-index", "--no-open"]) == 0
    assert (
        "Add --generate to have your Claude Code write them" in capsys.readouterr().out
    )
    assert captured["prewarm"] is False
    rejected = cli.run(
        [
            "wiki",
            str(tmp_path),
            "--no-index",
            "--generate",
            "--model",
            "claude-code/opus",
            "--api-key-env",
            "X",
            "--no-open",
        ]
    )
    assert rejected != 0


@pytest.mark.parametrize(
    ("writer", "model", "said"),
    [
        ("claude-code", "claude-code/sonnet", "written by your Claude Code"),
        ("codex", "codex/default", "written by your Codex"),
    ],
)
def test_wiki_writer_picks_the_local_agent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    writer: str,
    model: str,
    said: str,
) -> None:
    manifest_path = _bm25_manifest(tmp_path)
    captured: dict = {}
    checked: list = []
    monkeypatch.setattr(
        cli, "_check_module", lambda module: checked.append(module) or True
    )
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr("codenib.llm.claude_code.available", lambda: True)
    monkeypatch.setattr("codenib.llm.codex_cli.available", lambda: True)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_a, **kwargs: captured.update(kwargs) or SimpleNamespace(),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    argv = ["wiki", str(tmp_path), "--no-index", "--writer", writer, "--no-open"]
    assert cli.run(argv) == 0
    assert captured["agent_wiki"] is True
    assert captured["model"] == model
    assert captured["api_key_env"] is None and captured["api_base"] is None
    assert captured["prewarm"] is True
    assert "litellm" not in checked
    assert said in capsys.readouterr().out


def test_wiki_writer_explains_a_missing_agent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest_path = _bm25_manifest(tmp_path)
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr("codenib.llm.codex_cli.available", lambda: False)

    argv = ["wiki", str(tmp_path), "--no-index", "--writer", "codex", "--no-open"]
    assert cli.run(argv) != 0
    assert "codex login" in capsys.readouterr().err
    both = argv + ["--model", "openai/gpt-5"]
    assert cli.run(both) != 0


def test_auto_graph_needs_the_graph_extra_and_a_graph_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "_check_module", lambda module: module == "igraph")
    assert cli._auto_graph_available(["python"]) is True
    assert cli._auto_graph_available(["markdown"]) is False
    monkeypatch.setattr(cli, "_check_module", lambda _module: False)
    assert cli._auto_graph_available(["python"]) is False


def _wiki_with_failed_views(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failed: list[str],
    extra_args: list[str],
    installed=lambda _module: True,
) -> tuple[int, dict, list]:
    from codenib.compiler.manifest import RepoManifest

    manifest_path = _bm25_manifest(tmp_path)
    captured: dict = {}
    requested: list = []
    monkeypatch.setattr(cli, "_check_module", installed)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr("codenib.llm.claude_code.available", lambda: False)

    def fake_index(_repo, **kwargs):
        requested.append(list(kwargs["views"]))
        return RepoManifest.load(str(manifest_path)), list(failed)

    monkeypatch.setattr(cli, "index_repository", fake_index)
    monkeypatch.setattr(cli, "_print_index_summary", lambda *_args: None)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_a, **kwargs: captured.update(kwargs) or SimpleNamespace(),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )
    result = cli.run(["wiki", str(tmp_path), "--no-open", *extra_args])
    return result, captured, requested


def test_wiki_auto_preset_builds_the_symbol_graph(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result, captured, requested = _wiki_with_failed_views(
        tmp_path, monkeypatch, [], [], installed=lambda module: module != "faiss"
    )
    assert result == 0
    # The first open does not wait for the graph: it is built right after.
    assert "symbol_graph" not in requested[0]
    out = capsys.readouterr().out
    assert "adding the symbol graph" in out
    assert "built in the background" in out
    assert "symbol_graph" in captured["reindex_argv"]
    assert captured["reindex_now"] is True
    assert "symbol_graph" not in captured["reindex_fallback_argv"]


def test_wiki_opens_without_auto_views_that_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result, captured, _requested = _wiki_with_failed_views(
        tmp_path, monkeypatch, ["vector", "symbol_graph"], []
    )
    assert result == 0
    out = capsys.readouterr().out
    assert "opens without semantic search and the symbol graph" in out
    assert "vector" not in captured["reindex_argv"]
    assert "symbol_graph" not in captured["reindex_argv"]


def test_wiki_still_stops_when_a_requested_view_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result, _captured, _requested = _wiki_with_failed_views(
        tmp_path, monkeypatch, ["symbol_graph"], ["--preset", "graph"]
    )
    assert result == 2
    assert "requested views failed: symbol_graph" in capsys.readouterr().err


def test_the_app_opens_a_project_whose_graph_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # GPU code without a compile_commands.json: it opened once, and never again.
    monkeypatch.setenv("CODENIB_WIKI_OPEN_FIRST", "1")
    monkeypatch.setattr(cli, "_graph_is_built", lambda _repo: True)
    result, captured, requested = _wiki_with_failed_views(
        tmp_path, monkeypatch, ["symbol_graph"], ["--preset", "graph"]
    )
    assert result == 0
    assert "symbol_graph" in requested[0]
    assert "opens without the symbol graph" in capsys.readouterr().out
    assert "symbol_graph" not in captured["reindex_argv"]


@pytest.mark.parametrize("status, built", [("fresh", True), ("failed", False)])
def test_a_graph_that_failed_is_tried_again_behind_the_open_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, built: bool
) -> None:
    noted = {"symbol_graph": SimpleNamespace(status=status)}
    monkeypatch.setattr(cli, "_built_views", lambda _repo: noted)
    assert cli._graph_is_built(tmp_path) is built


def test_wiki_visual_facts_publish_current_indexed_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The Wiki command owns visual-fact publication, not a demo script."""

    from codenib.compiler.manifest import IndexEntry

    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    (tmp_path / "architecture.png").write_bytes(b"not-decoded-by-this-unit-test")
    manifest_path = tmp_path / "repo_manifest.json"
    _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="bm25",
            path=str(tmp_path / "bm25"),
            built_at="2026-09-19T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
        ),
    ).save(manifest_path)
    captured: dict[str, object] = {}
    published: list[tuple[object, Path]] = []
    monkeypatch.setenv("VISUAL_FACTS_TOKEN", "runtime-secret")
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr(
        "codenib.wiki.media_pipeline.build_multimodal_repository_knowledge",
        lambda root, **kwargs: (
            captured.update({"root": root, **kwargs})
            or {
                "visual_facts_manifest": {
                    "facts": [{"artifact_path": "architecture.png"}]
                }
            }
        ),
    )
    monkeypatch.setattr(
        "codenib.wiki.media_storage.save_multimodal_knowledge_bundle",
        lambda bundle, path: published.append((bundle, Path(path))),
    )
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_args, **_kwargs: SimpleNamespace(runtime_env={}),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    result = cli.run(
        [
            "wiki",
            str(tmp_path),
            "--no-index",
            "--visual-facts-model",
            "models/example-vlm",
            "--visual-facts-api-base",
            "https://vlm.example.test/v1",
            "--visual-facts-api-key-env",
            "VISUAL_FACTS_TOKEN",
            "--visual-facts-provider",
            "example-vlm",
            "--visual-facts-max-artifacts",
            "7",
            "--no-open",
        ]
    )

    assert result == 0
    assert captured["root"] == tmp_path
    assert captured["commit"] == _TEST_COMMIT
    assert captured["max_artifacts"] == 7
    extractor = captured["extractor"]
    assert extractor.model == "models/example-vlm"
    assert extractor.provider == "example-vlm"
    assert extractor.repo_path == tmp_path.resolve()
    assert published == [
        (
            {
                "visual_facts_manifest": {
                    "facts": [{"artifact_path": "architecture.png"}]
                }
            },
            tmp_path / ".codenib" / "multimodal-knowledge.json",
        )
    ]
    output = capsys.readouterr().out
    assert "Published Wiki visual evidence: 1 artifact(s)" in output
    assert "runtime-secret" not in output


def test_wiki_visual_facts_rejects_partial_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n")
    monkeypatch.setattr(cli, "resolve_repo_path", lambda _value: tmp_path)

    result = cli.run(
        [
            "wiki",
            str(tmp_path),
            "--visual-facts-model",
            "models/example-vlm",
        ]
    )

    assert result == 2
    assert "--visual-facts-api-base is required" in capsys.readouterr().err


def test_wiki_rejects_embedding_route_that_disagrees_with_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from codenib.compiler.index_builders import VectorIndexBuilder
    from codenib.compiler.manifest import IndexEntry

    (tmp_path / "sample.py").write_text("VALUE = 1\n")
    manifest_path = tmp_path / "repo_manifest.json"
    _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="vector",
            path=str(tmp_path / "vector"),
            built_at="2026-08-04T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
            config=VectorIndexBuilder().artifact_identity(),
        ),
    ).save(manifest_path)
    monkeypatch.setenv("OPENAI_API_KEY", "runtime-secret")
    monkeypatch.setattr(cli, "_check_module", lambda _module: True)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)

    result = cli.run(
        [
            "wiki",
            str(tmp_path),
            "--no-index",
            "--embedding-provider",
            "openai",
        ]
    )

    assert result == 2
    error = capsys.readouterr().err
    assert "does not match the current vector artifact" in error
    assert "runtime-secret" not in error


def test_installed_package_frontend_is_prebuilt(
    tmp_path: Path,
) -> None:
    packaged = tmp_path / "site-packages" / "codenib" / "web" / "frontend"
    packaged.mkdir(parents=True)
    (packaged / "index.html").write_text("<title>CodeNib Wiki</title>\n")

    assert launcher.is_prebuilt_frontend(packaged) is True


def test_vite_source_checkout_is_not_treated_as_prebuilt(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text('<div id="root"></div>\n')
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"vite"}}\n')

    assert launcher.is_prebuilt_frontend(tmp_path) is False


def test_doctor_does_not_require_node_for_prebuilt_frontend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<title>CodeNib Wiki</title>\n")
    monkeypatch.setattr(launcher, "find_frontend_dir", lambda: frontend)
    monkeypatch.setattr(launcher, "node_runtime_status", lambda: (False, "missing"))
    monkeypatch.setattr("codenib.cli.shutil.which", lambda _command: None)

    rows = cli._doctor_rows()
    wiki = {name: (ok, detail) for name, ok, detail in rows["wiki"]}

    assert wiki["Node.js"] == (True, "not required (prebuilt frontend)")
    assert wiki["npm"] == (True, "not required (prebuilt frontend)")


@pytest.mark.parametrize(
    ("version", "expected_ok"),
    [
        ("v18.17.1", False),
        ("v20.18.1", False),
        ("v20.19.0", True),
        ("v21.7.3", False),
        ("v22.11.0", False),
        ("v22.12.0", True),
        ("v24.0.0", True),
    ],
)
def test_node_runtime_status_matches_vite_requirement(
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    expected_ok: bool,
) -> None:
    monkeypatch.setattr(launcher.shutil, "which", lambda command: f"/bin/{command}")
    monkeypatch.setattr(
        launcher.subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(args[0], 0, f"{version}\n", ""),
    )

    ok, detail = launcher.node_runtime_status()

    assert ok is expected_ok
    if expected_ok:
        assert detail == version
    else:
        assert detail == f"{version} (requires ^20.19.0 or >=22.12.0)"


def test_visual_failure_preserves_existing_bundle_and_explains_recovery(
    tmp_path,
    monkeypatch,
):
    from codenib.repository_source_selection import DEFAULT_REPOSITORY_SOURCE_SELECTION

    manifest_path = tmp_path / "repo_manifest.json"
    from codenib.compiler.manifest import IndexEntry

    _current_manifest_with_fresh_index(
        tmp_path,
        IndexEntry(
            index_type="bm25",
            path=str(tmp_path / "bm25"),
            built_at="2026-09-20T00:00:00+00:00",
            built_at_epoch=0.0,
            status="fresh",
        ),
    ).save(manifest_path)
    destination = tmp_path / ".codenib" / "multimodal-knowledge.json"
    destination.parent.mkdir()
    destination.write_text("previous evidence")

    def fail(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "codenib.wiki.media_pipeline.build_multimodal_repository_knowledge", fail
    )
    monkeypatch.setenv("VISUAL_TEST_TOKEN", "test-secret")
    backend = cli._visual_facts_backend_for_args(
        SimpleNamespace(
            visual_facts_model="vision",
            visual_facts_api_base="https://example.test/v1",
            visual_facts_api_key_env="VISUAL_TEST_TOKEN",
        )
    )
    assert backend.max_artifacts == 16
    with pytest.raises(cli.CLIError, match="without all --visual-facts"):
        cli._publish_wiki_visual_evidence(
            tmp_path,
            manifest_path,
            source_selection=DEFAULT_REPOSITORY_SOURCE_SELECTION,
            backend=backend,
        )
    assert destination.read_text() == "previous evidence"


def test_wiki_opens_on_the_docs_of_a_repository_with_no_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "linkrot"
    (repo / "docs").mkdir(parents=True)
    (repo / "README.md").write_text("# linkrot\n")
    (repo / "docs" / "design.md").write_text("# Design\n")
    (tmp_path / "state").mkdir()
    manifest_path = _bm25_manifest(tmp_path / "state")
    indexed = {}
    captured = {}

    def index(_repo, **kwargs):
        indexed.update(kwargs)
        return SimpleNamespace(), []

    monkeypatch.setattr(cli, "index_repository", index)
    monkeypatch.setattr(cli, "_print_index_summary", lambda *_a: None)
    monkeypatch.setattr(cli, "resolve_manifest_path", lambda _value: manifest_path)
    monkeypatch.setattr(
        "codenib.web.local.prepare_local_wiki",
        lambda *_a, **kwargs: captured.update(kwargs) or SimpleNamespace(),
    )
    monkeypatch.setattr(
        "codenib.web.launcher.launch_local_wiki", lambda *_args, **_kwargs: 0
    )

    # The Mac app always asks for the graph preset.
    assert cli.run(["wiki", str(repo), "--preset", "graph", "--no-open"]) == 0

    assert indexed["languages"] == [] and indexed["views"] == ["bm25"]
    assert "No source code found yet" in capsys.readouterr().out
    reindex = captured["reindex_argv"]
    assert "--language" not in reindex and reindex.count("--view") == 1


def test_index_accepts_no_code_only_for_a_keyword_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "README.md").write_text("# linkrot\n")
    indexed = {}
    monkeypatch.setattr(
        cli,
        "index_repository",
        lambda _repo, **kwargs: indexed.update(kwargs) or (SimpleNamespace(), []),
    )
    monkeypatch.setattr(cli, "_print_index_summary", lambda *_a: None)

    assert cli.run(["index", str(tmp_path), "--view", "bm25"]) == 0
    assert indexed["languages"] == []
    assert cli.run(["index", str(tmp_path), "--view", "symbol_graph"]) != 0
    assert "no supported source language" in capsys.readouterr().err


def test_wiki_graph_preset_also_opens_before_the_graph(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result, captured, requested = _wiki_with_failed_views(
        tmp_path, monkeypatch, [], ["--preset", "graph"]
    )
    assert result == 0
    assert "symbol_graph" not in requested[0]
    assert "symbol_graph" in captured["reindex_argv"]
    assert captured["reindex_now"] is True
