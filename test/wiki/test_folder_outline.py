import json

from codenib.wiki.folder_outline import choose_folders, folder_outline, is_code

FILES = [
    "README.md",
    "setup.py",
    "pkg/__init__.py",
    "pkg/core.py",
    "pkg/io/read.py",
    "pkg/io/write.py",
    "pkg/io/tiny/one.py",
    "pkg/util/only.py",
    "tests/test_core.py",
    "docs/archive/old.py",
    "scripts/run.sh",
    "scripts/build.sh",
]
SIZES = {"pkg/util/only.py": 20, "pkg/io/tiny/one.py": 10}


def lines(path):
    return SIZES.get(path, 250)


def test_code_files_exclude_tests_archives_and_docs():
    assert is_code("pkg/core.py")
    assert not is_code("tests/test_core.py")
    assert not is_code("docs/archive/old.py")
    assert not is_code("README.md")


def test_small_folders_roll_into_their_parent():
    pages = choose_folders(FILES, lines)
    assert set(pages) == {"", "pkg", "pkg/io", "scripts"}
    # util/only.py (one small file) belongs to pkg; tiny/one.py to pkg/io.
    assert "pkg/util/only.py" in pages["pkg"]
    assert "pkg/io/tiny/one.py" in pages["pkg/io"]
    assert pages[""] == ["setup.py"]


def test_too_many_folders_merge_the_lightest_leaves():
    pages = choose_folders(FILES, lines, max_pages=3)
    assert len(pages) == 3
    # scripts/ (500 lines) is lighter than pkg/io/ (510), so it folds into the top.
    assert "scripts" not in pages and "scripts/run.sh" in pages[""]


def test_the_outline_nests_as_the_folders_do_and_names_pages():
    class LLM:
        def complete(self, _messages, **_kw):
            return json.dumps(
                {
                    "pkg": {"title": "Core package", "summary": "The library."},
                    "pkg/io": {"title": "Reading and writing files", "summary": "IO."},
                }
            )

    out = folder_outline("o/r", FILES, lines, readme_files=["README.md"], llm=LLM())
    top = out["pages"]
    assert top[0]["id"] == "overview" and top[0]["files"][0] == "README.md"
    by_folder = {p["folder"]: p for p in top}
    assert by_folder["pkg"]["title"] == "Core package"
    assert [c["folder"] for c in by_folder["pkg"]["children"]] == ["pkg/io"]
    assert by_folder["pkg"]["children"][0]["title"] == "Reading and writing files"
    # Without an answer for it, a folder keeps its own name.
    assert by_folder["scripts"]["title"] == "Scripts"


def test_below_a_supporting_folder_each_tool_gets_one_page():
    files = [
        "lib/a.py",
        "lib/b.py",
        "scripts/deploy/run.py",
        "scripts/deploy/steps/one.py",
        "scripts/deploy/steps/two.py",
        "scripts/deploy/steps/deep/three.py",
    ]
    pages = choose_folders(files, lambda _p: 250)
    assert set(pages) == {"", "lib", "scripts/deploy"}
    assert "scripts/deploy/steps/deep/three.py" in pages["scripts/deploy"]


def test_a_folder_of_two_small_files_has_no_page_of_its_own():
    files = ["lib/a.py", "lib/b.py", "lib/variant/x.py", "lib/variant/y.py"]
    pages = choose_folders(files, lambda p: 60 if "variant" in p else 250)
    assert set(pages) == {"", "lib"}
    assert "lib/variant/x.py" in pages["lib"]


def test_the_overview_reads_the_products_own_code_not_its_scripts():
    files = [
        "README.md",
        "core/engine.py",
        "core/rules.py",
        "scripts/run/a.py",
        "scripts/run/b.py",
    ]
    out = folder_outline("o/r", files, lambda _p: 250, readme_files=["README.md"])
    overview = out["pages"][0]["files"]
    assert overview[0] == "README.md"
    assert "core/engine.py" in overview and "scripts/run/a.py" not in overview


def test_the_package_named_after_the_repo_comes_first_then_the_heaviest():
    files = [
        "baselines/a.py",
        "engine/b.py",
        "scripts/run/c.py",
        "specsear/agent.py",
        "specsear/runtime/state.py",
        "specsear/runtime/steps.py",
    ]
    size = {"baselines/a.py": 900, "engine/b.py": 2000, "scripts/run/c.py": 5000}
    out = folder_outline("org/SpecsEAR", files, lambda p: size.get(p, 500))
    order = [p["folder"] for p in out["pages"][1:]]
    # Named after the repo; then product code by size, subfolders counted;
    # supporting folders last however large.
    assert order == ["specsear", "engine", "baselines", "scripts/run"]
    assert "specsear/agent.py" in out["pages"][0]["files"]


def test_the_overview_names_the_core_package_and_reads_its_largest_files():
    from codenib.wiki.agent_wiki import _page_planning_guidance

    files = ["core/a.py", "core/b.py", "core/c.py", "core/d.py", "tools/x/run.py"]
    size = {"core/a.py": 900, "core/b.py": 800, "core/c.py": 700, "core/d.py": 10}
    out = folder_outline("o/r", files, lambda p: size.get(p, 300))
    overview = out["pages"][0]
    assert overview["core"] == "core"
    assert overview["files"][:3] == ["core/a.py", "core/b.py", "core/c.py"]
    guidance = _page_planning_guidance(overview)
    assert "The product's own code is `core/`" in guidance
    assert "no more than four claims total" not in guidance


def test_a_flat_package_gives_its_large_files_pages_of_their_own():
    names = "sessions models adapters utils auth api hooks exceptions".split()
    files = [f"pkg/{n}.py" for n in names]
    size = {"pkg/sessions.py": 800, "pkg/models.py": 1000, "pkg/adapters.py": 700}
    out = folder_outline("o/r", files, lambda p: size.get(p, 120))
    pkg = out["pages"][1]
    assert pkg["folder"] == "pkg"
    kids = {k["file"]: k for k in pkg["children"]}
    assert set(kids) == {"pkg/models.py", "pkg/sessions.py", "pkg/adapters.py"}
    assert kids["pkg/models.py"]["only_files"] == ["pkg/models.py"]
    assert kids["pkg/models.py"]["title"] == "Models"
    # The folder page keeps the rest, and only the rest.
    assert "pkg/models.py" not in pkg["only_files"]
    assert set(pkg["only_files"]) == {f"pkg/{n}.py" for n in names[3:]}


def test_a_small_package_stays_one_page():
    files = [f"pkg/{n}.py" for n in "a b c d e".split()]
    out = folder_outline("o/r", files, lambda p: 300)
    assert out["pages"][1]["children"] == []


def test_only_a_packages_core_files_get_pages_of_their_own():
    from codenib.wiki.folder_outline import split_files

    package = {"pkg/models.py": 1200, "pkg/utils.py": 1100, "pkg/sessions.py": 900}
    package.update({f"pkg/m{i}.py": 300 for i in range(6)})
    ui = {"app/learn/flow.mjs": 4300}
    ui.update({f"app/learn/v{i}.mjs": 1000 for i in range(19)})
    examples = {f"examples/{i:02d}_demo.py": 450 for i in range(20)}
    sizes = {**package, **ui, **examples}
    pages = {
        "pkg": sorted(package),
        "app/learn": sorted(ui),
        "examples": sorted(examples),
    }

    split = split_files(pages, sizes.__getitem__, budget=20)

    # A flat package's few big modules get pages; a UI folder of many big
    # files keeps one page, and examples never split into a page each.
    assert set(split) == {"pkg/models.py", "pkg/utils.py", "pkg/sessions.py"}
