# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A repository with a main checkout and two worktrees, made with real git."""

import subprocess
from pathlib import Path

import pytest

SESSION = """\
class Session:
    def send(self, request):
        adapter = self.get_adapter(request.url)
        return adapter.send(request)

    def get_adapter(self, url):
        for prefix, adapter in self.adapters.items():
            if url.startswith(prefix):
                return adapter
        raise ValueError(url)


def retry(times):
    return times
"""


def git(repo, *args) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "maintenance.auto=false",
            "-c",
            "gc.auto=0",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, old
    path.write_text(text.replace(old, new, 1))


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.main = root / "repo"
        self.a = root / "wt-a"
        self.b = root / "wt-b"

    def worktree(self, name: str) -> Path:
        path = self.root / name
        git(self.main, "worktree", "add", "-q", "-b", name, str(path))
        return path


@pytest.fixture()
def repo(tmp_path) -> Repo:
    made = Repo(tmp_path)
    made.main.mkdir()
    git(made.main, "init", "-q", "-b", "main")
    (made.main / "pkg").mkdir()
    (made.main / "pkg" / "session.py").write_text(SESSION)
    (made.main / "tests").mkdir()
    (made.main / "tests" / "test_session.py").write_text("def test_x():\n    pass\n")
    git(made.main, "add", ".")
    git(made.main, "commit", "-qm", "base")
    git(made.main, "worktree", "add", "-q", "-b", "feat-a", str(made.a))
    git(made.main, "worktree", "add", "-q", "-b", "feat-b", str(made.b))
    return made
