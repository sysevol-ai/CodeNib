# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Exercise actual interpreter imports across private Guard checkouts."""

import os
import py_compile
import sys
from pathlib import Path

import pytest

from codenib.guard import verify as verification


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setattr(sys, "pycache_prefix", None)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)


def _shop(repo, test):
    repo.commit({"shop.py": "def rate(): return 1\n", "test_shop.py": test})
    path = repo.root / "shop.py"
    path.write_text("def rate(): return 2\n")
    return path


def _replay(repo):
    r = verification.verify(
        repo.root, "HEAD", ["-q", "test_shop.py"], check_regressions=True
    )
    assert r["pytest_exit_code"] == 1 and r["comparison"]["status"] == "new_failure"
    assert r["failed_tests"] == ["test_shop.py::test_rate"]


@pytest.mark.skipif(
    sys.implementation.name != "cpython", reason="CPython import audit events"
)
def test_private_copies_can_read_installed_bytecode_without_writing(
    git_repo, tmp_path, monkeypatch
):
    # Install a hash-checked dependency outside the checkout. Observe
    # reads in the actual interpreter before accepting a passing control.
    lib = tmp_path / "installed"
    lib.mkdir()
    path = lib / "guard_external_fee.py"
    path.write_text("def fee(): return 3\n")
    cache = Path(
        py_compile.compile(
            str(path),
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    )
    marker = tmp_path / "reads"
    saved = cache.stat().st_mtime_ns, cache.read_bytes()
    monkeypatch.setenv("PYTHONPATH", str(lib))
    _shop(
        git_repo,
        (
            "import sys\nfrom pathlib import Path\n"
            "def test_rate():\n"
            "    assert sys.dont_write_bytecode\n"
            "    opened, compiled = [], []\n"
            "    def observe(event,args):\n"
            "        if event=='open': opened.append(str(args[0]))\n"
            "        if event=='compile': compiled.append(str(args[1]))\n"
            "    sys.addaudithook(observe)\n"
            "    from guard_external_fee import fee\n"
            "    from shop import rate\n"
            f"    with open({str(marker)!r},'a') as out:\n"
            f"        print({str(cache)!r} in opened, {str(path)!r} in compiled, file=out)\n"
            "    assert not list(Path.cwd().rglob('*.pyc'))\n"
            "    assert rate()+fee()==4\n"
        ),
    )
    _replay(git_repo)
    assert marker.read_text().splitlines() == ["True False", "True False"]
    assert (cache.stat().st_mtime_ns, cache.read_bytes()) == saved
    assert not list(git_repo.root.rglob("*.pyc"))


def test_direct_checkout_ignores_same_size_same_time_pyc(git_repo):
    code = _shop(git_repo, "from shop import rate\ndef test_rate(): assert rate()==2\n")
    code.write_text("def rate(): return 1\n")
    stamp = code.stat()
    py_compile.compile(
        str(code),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
    )
    code.write_text("def rate(): return 2\n")
    os.utime(code, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert code.stat().st_size == stamp.st_size
    r = verification.verify(git_repo.root, "HEAD", ["-q", "test_shop.py"])
    assert r["pytest_exit_code"] == 0 and r["tests_run"] == 1


@pytest.mark.parametrize("fallback", ["committed", "prefix"])
def test_private_copies_keep_isolation_when_cache_possible(
    git_repo, tmp_path, monkeypatch, fallback
):
    marker = tmp_path / "prefixes"
    code = _shop(
        git_repo,
        (
            "import sys\n"
            "from shop import rate\n"
            "def test_rate():\n"
            f"    with open({str(marker)!r},'a') as out:\n"
            "        print(sys.pycache_prefix,file=out)\n"
            "    assert rate()==1\n"
        ),
    )
    if fallback == "committed":
        code.write_text("def rate(): return 1\n")
        stamp = code.stat()
        cache = py_compile.compile(
            str(code),
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
        )
        git_repo.git("add", "-f", cache)
        git_repo.git("commit", "-qm", "include bytecode")
        code.write_text("def rate(): return 2\n")
        os.utime(code, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    else:
        monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "inherited"))
    _replay(git_repo)
    prefixes = marker.read_text().splitlines()
    assert len(set(prefixes)) == len(prefixes) == 2
    assert all(Path(p).name == "cache" for p in prefixes)


def test_recheck_unchecked_dependency_bytecode(git_repo, tmp_path, monkeypatch):
    lib = tmp_path / "installed"
    lib.mkdir()
    dep = lib / "guard_external_fee.py"
    dep.write_text("fee=2\n")
    py_compile.compile(
        str(dep),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )
    dep.write_text("fee=3\n")
    monkeypatch.setenv("PYTHONPATH", str(lib))
    _shop(
        git_repo,
        "from shop import rate\nfrom guard_external_fee import fee\n"
        "def test_rate(): assert rate()+fee==4\n",
    )
    _replay(git_repo)


def test_disallow_ambiguous_cache_paths(tmp_path):
    nested = tmp_path / "nested"
    assert not verification._cache_free(nested)
    nested.mkdir()
    assert verification._cache_free(tmp_path)
    (nested / "STALE.PYC").touch()
    assert not verification._cache_free(tmp_path)
    (nested / "STALE.PYC").unlink()
    (nested / "__PYCACHE__").mkdir()
    assert not verification._cache_free(tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="symlink creation may need privileges")
def test_disallow_link_to_external_bytecode(tmp_path):
    root = tmp_path / "copy"
    root.mkdir()
    (root / "outside").symlink_to(tmp_path, target_is_directory=True)
    assert not verification._cache_free(root)
