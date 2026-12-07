# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A small repository with a decision in its history, and past sessions about it."""

import json
import subprocess
from pathlib import Path

import pytest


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
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


RETRY_DECIDED = '''\
"""Bounded retry."""
MAX_ATTEMPTS = 7


class GaveUp(Exception):
    pass


class Retrier:
    def run(self, func):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return func(attempt)
            except ValueError:
                continue
        raise GaveUp("exhausted")


def backoff_jitter(attempt):
    return attempt * 0.1
'''

RETRY_SIMPLIFIED = '''\
"""Bounded retry."""
MAX_ATTEMPTS = 10


class GaveUp(Exception):
    pass


class Retrier:
    def run(self, func):
        for attempt in range(MAX_ATTEMPTS):
            try:
                return func(attempt + 1)
            except ValueError:
                pass
        raise GaveUp("exhausted")


def backoff_jitter(attempt):
    return attempt * 0.1
'''

TEST = """\
from retryx import Retrier, GaveUp


def test_gives_up():
    pass
"""

DECISION = [
    ("user", "The upstream rate-limits us. Can you look at `retryx/retry.py`?"),
    ("assistant", "Retrier.run loops up to MAX_ATTEMPTS, currently 10."),
    ("user", "We measured the window: seven attempts fit, an eighth trips it."),
    ("assistant", "Settled: MAX_ATTEMPTS is exactly 7, measured, not round."),
]
FOLLOW_UP = [
    (
        "user",
        "Amendment to the attempt budget we settled last week: the upstream "
        "rate-limit window we measured shrank after their maintenance, and seven "
        "attempts now trip it.",
    ),
    (
        "assistant",
        "Amended budget: six attempts fit the measured window, superseding the "
        "seven we settled on; an eighth or seventh attempt trips the rate limit.",
    ),
]
JITTER = [
    ("user", "Is backoff_jitter() in retryx/retry.py full jitter or decorrelated?"),
    ("assistant", "Decorrelated. We keep backoff_jitter() linear for the dashboards."),
]
DECOY_TOPICS = [
    "the release checklist and changelog wording",
    "flaky socket tests on the CI runner",
    "documentation theme colours and fonts",
    "pinning the build tooling versions",
    "renaming the default branch",
    "a typo in the contributing guide",
    "the coverage badge in the readme",
    "issue templates for bug reports",
    "the sponsor link in the footer",
]


def write_jsonl(path: Path, turns, start="2026-10-01T10:00:00Z", sid=None) -> None:
    sid = sid or path.stem
    lines = []
    for role, text in turns:
        content = [{"type": "text", "text": text}] if role == "assistant" else text
        lines.append(
            json.dumps(
                {
                    "type": role,
                    "sessionId": sid,
                    "timestamp": start,
                    "message": {"role": role, "content": content},
                }
            )
        )
    path.write_text("\n".join(lines) + "\n")


class Memory:
    def __init__(self, root: Path):
        self.root = root
        self.repo = root / "repo"
        self.sessions = root / "sessions"


@pytest.fixture()
def memory_repo(tmp_path, monkeypatch) -> Memory:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    made = Memory(tmp_path)
    repo = made.repo
    (repo / "retryx").mkdir(parents=True)
    (repo / "tests").mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "retryx" / "__init__.py").write_text(
        "from .retry import Retrier, GaveUp\n\n__all__ = ['Retrier', 'GaveUp']\n"
    )
    (repo / "retryx" / "retry.py").write_text(RETRY_SIMPLIFIED.replace("= 10", "= 3"))
    (repo / "tests" / "test_regression.py").write_text(TEST)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "feat: add retryx module")
    (repo / "retryx" / "retry.py").write_text(RETRY_DECIDED)
    git(
        repo,
        "commit",
        "-qam",
        "fix: cap Retrier at the measured attempt budget",
        "-m",
        "MAX_ATTEMPTS is 7: measured against the rate-limit window, not round.",
    )
    (repo / "README.md").write_text("retryx\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "docs: readme")
    (repo / "retryx" / "retry.py").write_text(RETRY_SIMPLIFIED)
    git(repo, "commit", "-qam", "perf: simplify retry")

    made.sessions.mkdir()
    write_jsonl(made.sessions / "decision.jsonl", DECISION, "2026-10-02T09:00:00Z")
    write_jsonl(made.sessions / "followup.jsonl", FOLLOW_UP, "2026-10-09T09:00:00Z")
    write_jsonl(made.sessions / "jitter.jsonl", JITTER, "2026-10-20T09:00:00Z")
    for i, topic in enumerate(DECOY_TOPICS):
        write_jsonl(
            made.sessions / f"decoy{i}.jsonl",
            [
                ("user", f"Let's talk about {topic}; nothing in the code changes."),
                ("assistant", f"Agreed, {topic} is housekeeping. I'll draft a note."),
            ],
            f"2026-09-{10 + i:02d}T09:00:00Z",
        )
    return made
