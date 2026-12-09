# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.repo_commands import repo_commands


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_repository_s_commands_are_named_by_their_files(tmp_path):
    commands = tmp_path / ".claude" / "commands"
    _write(
        commands / "review.md",
        "---\ndescription: Review the change\nargument-hint: [file]\n---\n"
        "Review $ARGUMENTS for bugs.\n",
    )
    _write(
        commands / "git" / "commit.md", "# Write a commit message\n\nUse the diff.\n"
    )
    _write(commands / "notes.txt", "not a command")
    _write(commands / "bad name.md", "skipped: a space cannot be typed after /")
    (commands / "huge.md").write_text("x" * 70_000, encoding="utf-8")
    outside = tmp_path / "secret.md"
    _write(outside, "outside the folder")
    (commands / "link.md").symlink_to(outside)

    found = {c["name"]: c for c in repo_commands(tmp_path)}

    assert sorted(found) == ["git:commit", "review"]
    assert found["review"]["description"] == "Review the change"
    assert found["review"]["hint"] == "[file]"
    assert found["review"]["body"] == "Review $ARGUMENTS for bugs."
    assert found["git:commit"]["description"] == "Write a commit message"
    assert found["git:commit"]["file"] == ".claude/commands/git/commit.md"


def test_no_command_folder_offers_nothing(tmp_path):
    assert repo_commands(tmp_path) == []


def test_the_route_lists_the_checkout_s_commands(monkeypatch, tmp_path):
    _write(tmp_path / ".claude" / "commands" / "explain.md", "Explain $ARGUMENTS.")
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(tmp_path))

    body = TestClient(web_app.app).get("/api/repos/r/commands").json()

    assert [c["name"] for c in body["commands"]] == ["explain"]
