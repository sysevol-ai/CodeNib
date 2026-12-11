# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Asking a model whether an issue repeats one of the earlier issues search found."""

import asyncio
import json

from codenib.cli import run
from codenib.llm import claude_code
from codenib.llm.decisions import DecisionResult, OpenRouterDecisions
from codenib.threads.catalog import Catalog, entry_from_item
from codenib.threads.judge import (
    DEFAULT_JUDGE,
    SYSTEM,
    jev_confidence,
    jev_question,
    judge_duplicate,
    render_prompt,
    render_verdict,
    verdict_from_answer,
)
from codenib.threads.log_store import ThreadStore

REPO = "acme/widget"
USER = {"login": "ann", "type": "User"}


def _item(number, title, body="", state="closed", **extra):
    return {"number": number, "title": title, "body": body, "state": state,
            "user": USER, "created_at": f"2026-01-{number:02d}T00:00:00Z",
            "updated_at": f"2026-01-{number:02d}T00:00:00Z", "closed_at": "",
            "labels": [], **extra}  # fmt: skip


LISTING = [
    _item(7, "Crash on empty config", "It crashes in parse_config.",
          state_reason="completed"),
    _item(8, "Crash on empty config file", "Same as #7.", state_reason="duplicate"),
    _item(9, "Document the release process", "Steps are missing."),
    _item(12, "Crash when the config file is empty", "parse_config crashes again.",
          state="open"),
    _item(15, "Empty config crash, still", "parse_config crash.", state="open"),
]  # fmt: skip


def _catalog(root):
    catalog = Catalog(ThreadStore(REPO, root))
    catalog.add([entry_from_item(item) for item in LISTING])
    return catalog


class FakeClaude:
    """Stands in for `claude -p`: records each request, answers with a pick."""

    def __init__(self, pick=7, confidence="high", fail=None):
        self.answer = {"duplicate_of": pick, "confidence": confidence,
                       "reason": "Same crash in parse_config."}  # fmt: skip
        self.fail = fail
        self.calls = []

    def __call__(self, prompt, *, model, system="", **_):
        self.calls.append({"prompt": prompt, "model": model, "system": system})
        if self.fail:
            raise claude_code.ClaudeCodeError(self.fail)
        return {"text": json.dumps(self.answer), "usage": {"cost_usd": 0.02}}


def test_the_prompt_shows_the_issue_and_each_earlier_one(tmp_path):
    entries = _catalog(tmp_path).entries()
    prompt = render_prompt(REPO, entries[12], [entries[7], entries[8]])
    assert '<new_issue number="12">\nCrash when the config file is empty' in prompt
    assert '<issue number="7" opened="2026-01-07" state="closed">' in prompt
    assert 'state="closed as duplicate">\nCrash on empty config file' in prompt
    assert prompt.endswith('"reason": "<one sentence>"}\n')


def test_answers_become_verdicts(tmp_path):
    entries = _catalog(tmp_path).entries()
    shown = [entries[7], entries[9]]
    sure = verdict_from_answer("m", {"duplicate_of": "7", "confidence": "HIGH"}, shown)
    assert sure.original == 7 and sure.likely
    unshown = verdict_from_answer(
        "m", {"duplicate_of": 99, "confidence": "high"}, shown
    )
    assert unshown.original is None and not unshown.likely
    vague = verdict_from_answer("m", {"duplicate_of": 9, "confidence": "sure"}, shown)
    assert vague.confidence == "low" and not vague.likely

    titles = {7: "Crash on empty config", 9: "Document the release process"}
    assert render_verdict(sure, titles) == (
        "Judged by m: likely a duplicate of #7, Crash on empty config."
    )
    assert render_verdict(vague, titles).startswith(
        "Judged by m: possibly the same problem as #9 (low confidence)"
    )
    assert (
        render_verdict(unshown, titles) == "Judged by m: not a repeat of any of these."
    )


def test_claude_code_judges_with_the_measured_prompt(tmp_path, monkeypatch):
    entries = _catalog(tmp_path).entries()
    fake = FakeClaude()
    monkeypatch.setattr(claude_code, "run", fake)
    verdict = judge_duplicate(REPO, entries[12], [entries[7], entries[9]])
    assert verdict.original == 7 and verdict.likely and verdict.cost_usd == 0.02
    assert verdict.reason == "Same crash in parse_config."
    call = fake.calls[0]
    assert call["model"] == DEFAULT_JUDGE and call["system"] == SYSTEM
    assert call["prompt"] == render_prompt(REPO, entries[12], [entries[7], entries[9]])
    nothing = judge_duplicate(REPO, entries[12], [])
    assert nothing.original is None and len(fake.calls) == 1


def test_jev_picks_one_issue_or_none_with_a_probability(tmp_path, monkeypatch):
    import codenib.openrouter_auth as auth

    entries = _catalog(tmp_path).entries()
    state, questions = jev_question(REPO, entries[12], [entries[7], entries[9]])
    assert set(questions["duplicate"].criteria) == {"issue_7", "issue_9", "none"}
    assert state["earlier_issues"]["issue_7"]["title"] == "Crash on empty config"

    sent = {}

    def decide(self, *, state, questions):
        sent.update(model=self.model, key=self.api_key, state=state)
        return DecisionResult.model_validate({
            "answers": {"duplicate": {
                "type": "choice", "choice": "issue_7", "confidence": 0.95,
                "probabilities": {"issue_7": 0.97, "issue_9": 0.01, "none": 0.02}}},
            "model": self.model, "usage": {"cost": 0.0002}})  # fmt: skip

    monkeypatch.setattr(auth, "require_key", lambda: "sk-or-test")
    monkeypatch.setattr(OpenRouterDecisions, "decide", decide)
    verdict = judge_duplicate(
        REPO, entries[12], [entries[7], entries[9]], model="typesafe/jev-1.14"
    )
    assert (verdict.original, verdict.confidence, verdict.probability) == (
        7, "high", 0.97,
    )  # fmt: skip
    assert verdict.cost_usd == 0.0002 and sent["key"] == "sk-or-test"
    assert sent["model"] == "typesafe/jev-1.14" and sent["state"] == state
    bands = [jev_confidence(p) for p in (0.95, 0.94, 0.7, 0.69)]
    assert bands == ["high", "medium", "medium", "low"]


def _call(store, capsys, *args):
    capsys.readouterr()
    status = run(["threads", "search", *args, "--repo", REPO, "--store", str(store)])
    out = capsys.readouterr()
    return status, out.out, out.err


def test_cli_judges_only_issues_opened_before(tmp_path, capsys, monkeypatch):
    store = tmp_path / "store"
    _catalog(store)
    fake = FakeClaude()
    monkeypatch.setattr(claude_code, "run", fake)
    status, out, err = _call(
        store, capsys, "--like", "12", "--judge", "--words-only", "--offline"
    )
    assert status == 0, err
    prompt = fake.calls[0]["prompt"]
    assert '<issue number="7"' in prompt and '<issue number="15"' not in prompt
    assert out.startswith(
        "Threads like #12 in acme/widget: Crash when the config file is empty\n\n"
        "Judged by claude-code/claude-sonnet-5-5: likely a duplicate of #7, "
        "Crash on empty config. Same crash in parse_config.\n\n- #"
    )
    assert out.rstrip().endswith(
        "Matched by wording; the verdict above is a model's: read a thread "
        "before relying on it."
    )

    status, out, _ = _call(store, capsys, "--like", "12", "--judge", "--json",
                           "--words-only", "--offline")  # fmt: skip
    payload = json.loads(out)
    assert payload["verdict"]["original"] == 7 and payload["verdict"]["likely"]
    assert 15 not in [hit["number"] for hit in payload["hits"]]


def test_cli_explains_judge_mistakes_and_survives_a_failed_judge(
    tmp_path, capsys, monkeypatch
):
    store = tmp_path / "store"
    _catalog(store)
    base = ["--words-only", "--offline"]
    status, _, err = _call(store, capsys, "crash", "--judge", *base)
    assert status == 2 and "--judge needs --like N" in err
    status, _, err = _call(store, capsys, "--like", "12", "--judge", "--kind", "pr",
                           *base)  # fmt: skip
    assert status == 2 and "--judge compares issues" in err

    monkeypatch.setattr(claude_code, "run", FakeClaude(fail="not signed in"))
    status, out, err = _call(store, capsys, "--like", "12", "--judge", *base)
    assert status == 0 and "could not judge with" in err and "not signed in" in err
    assert "Judged by" not in out and "- #7 (issue, closed" in out


def test_mcp_thread_search_judges_when_asked(tmp_path, monkeypatch):
    from codenib.threads.mcp_server import build_server

    _catalog(tmp_path)
    monkeypatch.setattr(claude_code, "run", FakeClaude(pick=None, confidence="high"))
    server = build_server(REPO, tmp_path, None, words_only=True)

    async def scenario():
        result = await server.call_tool("thread_search", {"like": 12, "judge": True})
        text = "".join(part.text for part in result.content)
        assert "Judged by claude-code/claude-sonnet-5-5: not a repeat" in text
        plain = await server.call_tool("thread_search", {"like": 12})
        assert "Judged by" not in "".join(part.text for part in plain.content)

    asyncio.run(scenario())
