# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import json

from codenib.cli import run
from codenib.work.store import WorkStore

from .conftest import edit, git


def test_status_json_note_and_check(capsys, repo):
    edit(
        repo.a / "pkg" / "session.py",
        "return adapter.send(request)",
        "return adapter.send(request) or 0",
    )
    assert (
        run(["work", "note", "--path", str(repo.a), "Return", "the", "response"]) == 0
    )
    assert "Recorded for feat-a" in capsys.readouterr().out

    assert run(["work", "status", "--json", str(repo.b)]) == 0
    data = json.loads(capsys.readouterr().out)
    (feat_a,) = [c for c in data["checkouts"] if c["label"] == "feat-a"]
    assert feat_a["intent"] == "Return the response"
    assert feat_a["symbols"] == ["pkg/session.py:Session.send()"]

    assert run(["work", "status", str(repo.b)]) == 0
    text = capsys.readouterr().out
    assert "1 of 3 checkouts have changes against main." in text
    assert '"Return the response"' in text

    assert run(["work", "check", "pkg/session.py:4", "--path", str(repo.b)]) == 0
    assert "Checkout `feat-a`" in capsys.readouterr().out
    assert run(["work", "check", "pkg/session.py:14", "--path", str(repo.b)]) == 0
    assert "No other checkout is changing that code." in capsys.readouterr().out

    assert run(["work", "note", "--path", str(repo.a), "--clear"]) == 0
    assert not WorkStore(repo.main / ".git").checkout(repo.a)["intent"]


def test_log_lists_merged_work(capsys, repo):
    assert run(["work", "log", str(repo.a)]) == 0
    assert "No merged work recorded." in capsys.readouterr().out
    edit(repo.a / "pkg" / "session.py", "return times", "return max(0, times)")
    git(repo.a, "commit", "-qam", "clamp")
    run(["work", "status", str(repo.a)])
    git(repo.main, "merge", "-q", "--no-ff", "feat-a", "-m", "merge")
    capsys.readouterr()
    assert run(["work", "log", str(repo.b)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("feat-a  merged just now") and "changed retry()" in out


def test_pages_imports_a_published_wiki(capsys, repo, tmp_path):
    site = tmp_path / "site"
    (site / "pages").mkdir(parents=True)
    (site / "wiki.json").write_text(json.dumps({"pages": [{"id": "retry"}]}))
    (site / "pages" / "retry.json").write_text(
        json.dumps(
            {
                "id": "retry",
                "title": "Retry",
                "citations": [
                    {"file": "pkg/session.py", "start_line": 14, "end_line": 15}
                ],
            }
        )
    )
    assert run(["work", "pages", str(site), "--path", str(repo.a)]) == 0
    assert "Saved the citations of 1 Wiki pages" in capsys.readouterr().out
    assert WorkStore(repo.main / ".git").pages()["pages"][0]["title"] == "Retry"
    assert run(["work", "pages", str(site), "--path", str(repo.a)]) == 0
    assert "Already had" in capsys.readouterr().out
