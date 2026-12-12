# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""When the Python part of a merged multi-language graph can be patched alone."""

import pytest

from codenib.compiler.index_builders import _combined_graph_refusal

LANGUAGES = ["python", "typescript", "rust"]
BUILT = {
    "index_generation_reports": {
        "python": {"backend": "pyrefly", "complete": True},
        "rust": {"backend": "rust-analyzer", "complete": True},
    },
    "compiler_available_languages": ["python", "typescript", "rust"],
    "failed_languages": {},
}


def _refusal(changed, metadata=BUILT):
    return _combined_graph_refusal(LANGUAGES, changed, metadata)


@pytest.mark.parametrize(
    "changed",
    [
        ["codenib/cli.py"],
        ["codenib/cli.py", "codenib/types.pyi", "docs/index.md", "CHANGELOG.md"],
        ["settings.toml", "notes.txt"],
    ],
)
def test_a_change_only_python_or_no_language_reads_can_be_patched(changed):
    assert _refusal(changed) is None


@pytest.mark.parametrize(
    "path",
    [
        "web/src/app.tsx",
        "web/types/global.d.ts",
        "web/scripts/build.mjs",
        "web/scripts/config.cjs",
        "desktop/src/lib.rs",
        "web/tsconfig.json",
        "web/tsconfig.base.json",
        "web/package.json",
        "desktop/Cargo.toml",
        "desktop/Cargo.lock",
    ],
)
def test_a_change_another_language_reads_is_rebuilt(path):
    assert _refusal(["codenib/cli.py", path]) == (
        f"{path} belongs to another language's build"
    )


def test_a_c_header_is_rebuilt_when_c_is_built():
    languages = ["python", "cpp"]
    metadata = {**BUILT, "compiler_available_languages": languages}
    assert _combined_graph_refusal(languages, ["core/graph.h"], metadata)
    # Without C in the graph, a header belongs to nothing that was built.
    assert _refusal(["core/graph.h"]) is None


@pytest.mark.parametrize(
    "metadata",
    [
        {**BUILT, "index_generation_reports": {"python": {"backend": "scip-python"}}},
        {**BUILT, "index_generation_reports": {}},
        {**BUILT, "compiler_available_languages": ["python", "typescript"]},
        {
            **BUILT,
            "compiler_available_languages": ["typescript", "rust"],
            "failed_languages": {"python": "pyrefly failed"},
        },
    ],
    ids=["scip-python", "no report", "missing language", "Python failed"],
)
def test_a_merged_graph_without_a_whole_pyrefly_build_is_rebuilt(metadata):
    assert _refusal(["codenib/cli.py"], metadata)


# Rust could not be built: it has no part in the graph, and the patch builds
# it again rather than judge what a change to it does.
RUST_FAILED = {
    **BUILT,
    "compiler_available_languages": ["python", "typescript"],
    "failed_languages": {"rust": "Cargo.toml not found"},
}


@pytest.mark.parametrize("path", ["desktop/src/lib.rs", "Cargo.toml"])
def test_a_change_to_a_language_left_out_is_not_judged_here(path):
    assert _refusal(["codenib/cli.py", path], RUST_FAILED) is None


def test_a_language_that_built_still_guards_its_files_when_another_failed():
    assert _refusal(["web/src/app.tsx"], RUST_FAILED)
