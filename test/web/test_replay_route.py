# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The commits of a project, told so that a window can play them back."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException

from codenib.web import replay


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "shop"
    path.mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(path))
    (path / "a.py").write_text("one\ntwo\n    three\nfour\n")
    (path / "gone.py").write_text("x\ny\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "first")
    # Lines that read like a diff's own, no newline at the end, a tab.
    (path / "a.py").write_text("one\n-- two\n++ b/a.py\n\tthree\nfour\nfive")
    (path / "sp ace é.py").write_text("s\n")
    (path / "uv.lock").write_text("made\n" * 50)
    git(path, "add", ".")
    git(path, "commit", "-qm", "second", "-m", "Because.")
    git(path, "checkout", "-qb", "side")
    (path / "gone.py").unlink()
    (path / "b.py").write_text("b\n")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "on the side")
    git(path, "checkout", "-q", "main")
    (path / "a.py").write_text("zero\none\n-- two\n\tthree\nfour\nfive\n")
    git(path, "commit", "-qam", "third")
    git(path, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    return path


def play(told: dict, steps: int) -> dict:
    """The shapes of every file after so many steps."""

    lines = {
        n: [f["before"][i : i + 2] for i in range(0, len(f["before"]), 2)]
        for n, f in enumerate(told["files"])
    }
    for step in told["steps"][:steps]:
        for place, hunks in step["changes"]:
            for at, gone, wrote in reversed(hunks):
                lines[place][at : at + gone] = [
                    wrote[i : i + 2] for i in range(0, len(wrote), 2)
                ]
    return {f["path"]: "".join(lines[n]) for n, f in enumerate(told["files"])}


def shapes(repo: Path, ref: str, path: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{path}"],
        capture_output=True,
        text=True,
    )
    return "".join(map(replay.shape, done.stdout.splitlines()))


@pytest.mark.parametrize("count", [2, 3, 50])
def test_played_forward_every_step_is_what_git_has(repo: Path, count: int) -> None:
    told = replay.story(repo, count)

    subjects = ["first", "second", "third", "merge side"][-count:]
    assert [step["subject"] for step in told["steps"]] == subjects
    for done, step in enumerate(told["steps"], 1):
        for path, was in play(told, done).items():
            assert was == shapes(repo, step["sha"], path), (step["subject"], path)


@pytest.mark.parametrize(
    "setting",
    [
        ("diff.noprefix", "true"),
        ("diff.mnemonicPrefix", "true"),
        ("diff.interHunkContext", "3"),
        ("log.showRoot", "false"),
    ],
)
def test_a_persons_git_settings_change_nothing(repo: Path, setting: tuple) -> None:
    sha = git(repo, "rev-parse", "HEAD~1")
    plain = replay.story(repo, 50), replay.written(repo, sha)
    git(repo, "config", *setting)

    assert (replay.story(repo, 50), replay.written(repo, sha)) == plain


def test_a_step_says_what_it_wrote_and_leaves_out_made_files(repo: Path) -> None:
    told = replay.story(repo, 50)
    second = told["steps"][1]

    assert second["body"] == "Because."
    assert (second["wrote"], second["gone"], second["files"]) == (5, 2, 2)
    assert "sp ace é.py" in [f["path"] for f in told["files"]]
    assert "uv.lock" not in [f["path"] for f in told["files"]]


def test_a_commits_change_is_read_as_text(repo: Path) -> None:
    sha = git(repo, "rev-parse", "HEAD~1")
    told = replay.written(repo, sha)

    assert [f["path"] for f in told["files"]] == ["a.py"]
    assert told["files"][0]["hunks"][0]["lines"][0] == "+zero"
    assert replay.written(repo, sha, "b.py")["files"] == []


def test_every_file_of_a_commit_is_told_and_a_made_one_only_when_asked(
    repo: Path,
) -> None:
    (repo / "pic.png").write_bytes(b"\x89PNG\0\1\2")
    (repo / "uv.lock").write_text("made again\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "more")
    sha = git(repo, "rev-parse", "HEAD")

    files = {f["path"]: f for f in replay.written(repo, sha)["files"]}
    assert files["pic.png"]["left"] == "binary"
    lock = files["uv.lock"]
    assert (lock["left"], lock["wrote"], lock["gone"], lock["hunks"]) == (
        "made",
        1,
        50,
        [],
    )
    alone = replay.written(repo, sha, "uv.lock")["files"][0]
    assert "+made again" in alone["hunks"][0]["lines"]


def test_a_long_change_does_not_keep_out_the_others(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(replay, "MAX_READ", 20)
    (repo / "a_long.py").write_text("line\n" * 40)
    (repo / "short.py").write_text("line\n" * 3)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "more")
    sha = git(repo, "rev-parse", "HEAD")

    files = {f["path"]: f for f in replay.written(repo, sha)["files"]}
    assert files["a_long.py"]["left"] == "long" and files["a_long.py"]["wrote"] == 40
    assert len(files["short.py"]["hunks"][0]["lines"]) == 3


def test_a_folder_without_commits_is_an_error_to_show(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    with pytest.raises(HTTPException) as told:
        replay.story(tmp_path, 5)
    assert told.value.status_code == 409


def test_shapes_survive_json_and_long_lines() -> None:
    assert replay.shape("") == "##"
    assert replay.shape("x" * 500) == replay.shape("x" * 88)
    assert '"' not in "".join(replay._DIGITS) and "\\" not in "".join(replay._DIGITS)
    assert len(set(replay._DIGITS)) == 89
