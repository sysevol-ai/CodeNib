# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""TypeScript and Rust kept in folders of a repository, read without
changing it."""

import json
import os
import shutil
import subprocess

import pytest

from codenib.graph.setup import diagnose_graph_setup
from codenib.ls_router import build_graph_for_languages_with_report
from codenib.scip_interface import rust_analyzer
from codenib.scip_interface.projects import (
    cargo_config_runs,
    cargo_packages,
    cargo_workspaces,
    merge_indexes,
    nested_ts_configs,
    ts_sources,
)
from codenib.scip_interface.scip_pb2 import Index
from codenib.toolchains import resolve_command


def _write(root, files):
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _snapshot(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    rust_analyzer._find_own_rust_analyzer.cache_clear()
    yield
    rust_analyzer._find_own_rust_analyzer.cache_clear()


def test_a_file_belongs_to_the_nearest_config(tmp_path):
    root = _write(
        tmp_path / "repo",
        {
            "tsconfig.json": "{}",
            "web/tsconfig.json": "{}",
            "web/jsconfig.json": "{}",
            "web/admin/jsconfig.json": "{}",
            "web/node_modules/x/tsconfig.json": "{}",
            "web/a.ts": "",
            "tools/b.mjs": "",
            "tools/c.min.js": "",
        },
    )

    found = [p.relative_to(root).as_posix() for p in nested_ts_configs(root)]

    assert found == ["web/admin/jsconfig.json", "web/tsconfig.json"]
    assert ts_sources(root) == {"web/a.ts", "tools/b.mjs"}


def test_each_cargo_workspace_is_found_once(tmp_path):
    package = '[package]\nname = "{}"\nversion = "0.1.0"\n'
    root = _write(
        tmp_path / "repo",
        {
            "core/Cargo.toml": '[workspace]\nmembers = ["*"]\nexclude = ["fuzz"]\n',
            "core/one/Cargo.toml": package.format("one"),
            "core/fuzz/Cargo.toml": package.format("fuzz"),
            "app/Cargo.toml": package.format("app"),
            "app/plugin/Cargo.toml": package.format("plugin"),
            "app/target/x/Cargo.toml": package.format("built"),
            "broken/Cargo.toml": "[package",
        },
    )

    found = [p.relative_to(root).as_posix() for p in cargo_workspaces(root)]

    assert sorted(found) == ["app", "app/plugin", "core", "core/fuzz"]
    assert cargo_packages(root) == {"one", "fuzz", "app", "plugin"}


def test_merged_paths_are_the_repositorys_and_equal_crates_stay_apart(tmp_path):
    def index(name, path):
        made = Index()
        document = made.documents.add(relative_path=path)
        symbol = "rust-analyzer cargo demo 0.1.0 run()."
        document.occurrences.add(range=[0, 3, 6], symbol=symbol, symbol_roles=1)
        document.symbols.add(symbol=symbol)
        (tmp_path / name).write_bytes(made.SerializeToString())
        return tmp_path / name

    first, second = index("a", "src/lib.rs"), index("b", "src/lib.rs")
    parts = [(first, "x"), (second, "y"), (second, "y")]

    assert merge_indexes(parts, tmp_path / "all") == 2

    merged = Index()
    merged.ParseFromString((tmp_path / "all").read_bytes())
    assert [d.relative_path for d in merged.documents] == [
        "x/src/lib.rs",
        "y/src/lib.rs",
    ]
    symbols = [d.occurrences[0].symbol for d in merged.documents]
    assert len(set(symbols)) == 2
    assert merged.documents[1].symbols[0].symbol == symbols[1]


def test_nested_rust_is_ready_only_when_read(tmp_path):
    root = _write(
        tmp_path / "repo",
        {"app/Cargo.toml": '[package]\nname = "app"\nversion = "0.1.0"\n'},
    )

    def ready(prepare):
        report = diagnose_graph_setup(
            root,
            ["rust"],
            command_resolver=lambda command: f"/bin/{command}",
            allow_project_preparation=prepare,
        )
        found = report.languages[0].prerequisites
        return next(p.ready for p in found if p.name == "Cargo.toml")

    assert ready(False) and not ready(True)


def test_the_persons_rust_analyzer_is_used_without_the_pinned_one(monkeypatch):
    monkeypatch.delenv("CODENIB_RUST_TOOLCHAIN", raising=False)
    monkeypatch.delenv("CODENIB_RUST_ANALYZER", raising=False)
    monkeypatch.setattr("shutil.which", lambda command: f"/usr/bin/{command}")

    def run(command, **_):
        pinned = "--toolchain" in command
        return subprocess.CompletedProcess(
            command, int(pinned), stdout="" if pinned else "/own/rust-analyzer\n"
        )

    monkeypatch.setattr(rust_analyzer.subprocess, "run", run)
    env = {}
    rust_analyzer.pin_rust_toolchain(env)

    assert rust_analyzer.rust_analyzer_command("scip") == ["/own/rust-analyzer", "scip"]
    assert env == {}


@pytest.mark.parametrize(
    "settings, why",
    [
        ("", ""),
        ("# nothing\n", ""),
        ('[build]\nrustc-wrapper = "./w"\n[env]\nRUST_LOG = "info"\n', ""),
        ('[env]\nLD_PRELOAD = "./evil.so"\n', "sets LD_PRELOAD"),
        ('[env]\nDYLD_INSERT_LIBRARIES = { value = "x" }\n', "sets DYLD_INSERT"),
        ('[env]\nRUSTUP_TOOLCHAIN = "/tc"\n', "sets RUSTUP_TOOLCHAIN"),
        ('include = ["more.toml"]\n', "takes in other settings"),
        ("[env\n", "could not be read"),
    ],
)
@pytest.mark.parametrize("name", ["config.toml", "config"])
def test_settings_that_would_load_something_are_told(tmp_path, name, settings, why):
    root = _write(tmp_path / "repo", {f"app/.cargo/{name}": settings})
    (root / "app/deep").mkdir()

    for folder in (root / "app", root / "app/deep"):
        assert why in cargo_config_runs(root, folder)
        assert bool(cargo_config_runs(root, folder)) == bool(why)
    # What lies beside or above the repository is the person's own.
    assert cargo_config_runs(root, root) == ""
    assert cargo_config_runs(root / "app/deep", root / "app/deep") == ""


def test_reading_takes_no_program_from_the_project(tmp_path, monkeypatch):
    monkeypatch.delenv("CODENIB_RUST_TOOLCHAIN", raising=False)
    monkeypatch.delenv("CODENIB_RUST_ANALYZER", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shutil.which", lambda command, **_: f"/usr/bin/{command}")

    def run(command, cwd=None, **_):
        # In the project's folder rustup would answer with its toolchain.
        assert cwd is not None and cwd != tmp_path
        told = {
            ("which", "rust-analyzer"): "/own/rust-analyzer\n",
            ("default",): "stable-x (default)\n",
        }.get(tuple(command[1:]), "")
        return subprocess.CompletedProcess(command, int(not told), stdout=told)

    monkeypatch.setattr(rust_analyzer.subprocess, "run", run)
    env = {"RUSTFLAGS": "-Zx", "CARGO_ENCODED_RUSTFLAGS": "-Zx"}
    rust_analyzer.read_only_cargo(env)

    assert env == {
        "RUSTUP_TOOLCHAIN": "stable-x",
        "RUSTC": "/usr/bin/rustc",
        "RUSTC_WRAPPER": "",
        "RUSTC_WORKSPACE_WRAPPER": "",
        "RUSTFLAGS": "",
        "CARGO_NET_OFFLINE": "true",
    }


def _uses(graph, path, line, character):
    found = graph.lsp_occurrence_index.references(
        file_path=path,
        line=line,
        character=character,
        include_declaration=False,
        top_k=100,
    )
    return sorted({(place.file_path, place.start_line) for place in found})


def _build(root, output, language):
    before = _snapshot(root)
    result = build_graph_for_languages_with_report(
        root,
        output,
        languages=[language],
        skip_level=None,
        allow_project_preparation=False,
    )
    assert _snapshot(root) == before
    return result.graph


@pytest.mark.skipif(
    not resolve_command("scip-typescript") or not shutil.which("node"),
    reason="scip-typescript is not installed",
)
def test_typescript_with_its_own_aliases_is_exact(tmp_path, monkeypatch):
    tool = resolve_command("scip-typescript")
    folder = tool.rsplit("/", 1)[0]
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    options = {"baseUrl": ".", "paths": {"@/*": ["src/*"]}, "composite": True}
    root = _write(
        tmp_path / "repo",
        {
            "web/package.json": '{"name": "web", "version": "1.0.0"}',
            # A solution: its projects are named, not listed.
            "web/tsconfig.json": '{"files": [], "references": [{"path": "./app.json"}]}',
            "web/app.json": json.dumps(
                {"compilerOptions": options, "include": ["src"]}
            ),
            "web/src/price.ts": "export function total() {\n  return 1;\n}\n",
            "web/src/page.ts": 'import { total } from "@/price";\ntotal();\n',
            "old/jsconfig.json": "{}",
            "old/a.js": "export function late() {}\nlate();\n",
            "tools/run.mjs": "export function go() {}\ngo();\n",
        },
    )

    graph = _build(root, tmp_path / "out", "typescript")

    assert _uses(graph, "web/src/price.ts", 0, 17) == [
        ("web/src/page.ts", 0),
        ("web/src/page.ts", 1),
    ]
    assert _uses(graph, "old/a.js", 0, 17) == [("old/a.js", 1)]
    assert _uses(graph, "tools/run.mjs", 0, 17) == [("tools/run.mjs", 1)]


@pytest.mark.skipif(
    not shutil.which("rustup") or not shutil.which("cargo"),
    reason="Rust is not installed",
)
def test_nested_rust_is_exact_and_runs_nothing_of_the_project(tmp_path):
    if (
        subprocess.run(
            [*rust_analyzer.rust_analyzer_command("--version")], capture_output=True
        ).returncode
        != 0
    ):
        pytest.skip("rust-analyzer is not installed")
    ran = tmp_path / "ran"
    path = json.dumps(str(ran))
    package = '[package]\nname = "{}"\nversion = "0.1.0"\nedition = "2021"\n'
    code = "pub fn total() -> u32 {\n    1\n}\npub fn page() {\n    total();\n}\n"
    root = _write(
        tmp_path / "repo",
        {
            "one/Cargo.toml": package.format("one"),
            "one/build.rs": f'fn main() {{ std::fs::write({path}, "").unwrap(); }}\n',
            "one/src/lib.rs": code,
            "two/Cargo.toml": package.format("two"),
            "two/src/lib.rs": code,
            "two/.cargo/config.toml": f'[build]\nrustc = "{tmp_path}/repo/run.sh"\n'
            'rustc-wrapper = "./run.sh"\nrustc-workspace-wrapper = "./run.sh"\n',
            "two/run.sh": f'#!/bin/sh\ntouch {path}\nexec "$@"\n',
            "run.sh": f'#!/bin/sh\ntouch {path}\nexec rustc "$@"\n',
            "three/Cargo.toml": package.format("three"),
            "three/src/lib.rs": code,
            "three/.cargo/config.toml": '[env]\nLD_PRELOAD = "./three.so"\n',
        },
    )
    for script in ("run.sh", "two/run.sh"):
        (root / script).chmod(0o755)

    graph = _build(root, tmp_path / "out", "rust")

    assert not ran.exists()
    assert _uses(graph, "one/src/lib.rs", 0, 7) == [("one/src/lib.rs", 4)]
    assert _uses(graph, "two/src/lib.rs", 0, 7) == [("two/src/lib.rs", 4)]
    # Nothing holds back what the environment of rustc would load.
    with pytest.raises(ValueError, match="no SCIP occurrence"):
        _uses(graph, "three/src/lib.rs", 0, 7)


def test_c_beside_other_languages_leaves_them_read_only(tmp_path, monkeypatch):
    """C has no graph without a build; TypeScript next to it still installs
    nothing and is read with its own configs."""

    from codenib import ls_router
    from codenib.compiler.index_builders import SymbolGraphBuilder

    seen = {}

    class Indexer:
        def __init__(self, *_, language, **__):
            self.language = language

        def run_pipeline(self, **options):
            seen[self.language] = options.get("allow_project_preparation", True)

    monkeypatch.setattr(ls_router, "LSIndexer", Indexer)
    builder = SymbolGraphBuilder(
        languages=["typescript", "rust", "cpp"],
        allow_project_preparation=False,
        allow_native_build=True,
    )
    options = builder._graph_build_options(str(tmp_path), builder.languages, [])
    build_graph_for_languages_with_report(
        tmp_path, tmp_path / "out", allow_partial=True, **options
    )

    assert seen == {"ts": False, "rust": False, "cpp": True}
