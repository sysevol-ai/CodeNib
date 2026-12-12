# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A real Claude Code works a multi-part change the way it would on its own.

Billed: it runs the ``claude`` on this machine, on the person's own sign-in.
Runs only with ``CODENIB_LIVE_AGENT=1``::

    CODENIB_LIVE_AGENT=1 pytest -m slow test/annotations/test_live_change_task.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from codenib.annotations import AnnotationStore, TaskStore
from codenib.annotations.agents import ClaudeCode, _signed_in
from codenib.annotations.events import EVENTS_FILE, EventLog
from codenib.annotations.runner import dispatch, run_task, task_patch

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("CODENIB_LIVE_AGENT") != "1",
        reason="billed: set CODENIB_LIVE_AGENT=1 to run a real Claude Code",
    ),
]

STORE = textwrap.dedent("""
    from dataclasses import dataclass, field
    from typing import Dict, List


    @dataclass
    class Item:
        sku: str
        name: str
        qty: int
        price_cents: int


    @dataclass
    class Store:
        items: Dict[str, Item] = field(default_factory=dict)

        def add(self, item: Item) -> None:
            if item.sku in self.items:
                raise ValueError(f"duplicate sku {item.sku}")
            self.items[item.sku] = item

        def remove(self, sku: str, qty: int) -> None:
            item = self.items[sku]
            if qty > item.qty:
                raise ValueError("not enough stock")
            item.qty -= qty

        def list(self) -> List[Item]:
            return sorted(self.items.values(), key=lambda i: i.sku)
    """)

TESTS = textwrap.dedent("""
    import pytest

    from inventory.store import Item, Store


    def test_remove_too_many():
        s = Store()
        s.add(Item("a", "Apple", 1, 50))
        with pytest.raises(ValueError):
            s.remove("a", 2)
    """)

REQUEST = """\
Add stock movement history and a low-stock report:
1. Every add/remove on Store records a movement (sku, delta, reason) and
   Store.history(sku) returns them in order; remove() takes an optional reason.
2. Store.low_stock(threshold) returns the items whose qty is below threshold,
   sorted by sku.
3. Tests for both in tests/test_store.py. Run the tests and fix what fails."""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    claude = shutil.which("claude")
    if not claude or not _signed_in("claude-code", claude):
        pytest.skip("Claude Code is not installed or not signed in")
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    repo = tmp_path / "toy"
    (repo / "inventory").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "inventory" / "__init__.py").write_text("")
    (repo / "inventory" / "store.py").write_text(STORE.lstrip())
    (repo / "tests" / "test_store.py").write_text(TESTS.lstrip())
    # The checkout's own environment, the way a person's project has one:
    # CodeNib and the agent run its tests on it.
    # A wrapper, not a symlink: a symlink would lose the virtual
    # environment (and its pytest) of the interpreter running this test.
    venv = repo / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    (venv / "python").chmod(0o755)
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n.venv/\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return repo


def test_a_multi_part_change_plans_runs_its_tests_and_passes(toy: Path) -> None:
    store = AnnotationStore(toy)
    annotation = store.create(
        kind="change", text=REQUEST, on={"path": "inventory/store.py"}
    )
    task = dispatch(toy, [annotation.id])
    agent = ClaudeCode(model=os.environ.get("CODENIB_TASK_MODEL") or None)

    done = run_task(toy, task.id, agent=agent, page_lookup=lambda _: None)

    assert done.status == "needs_review", done.error
    events = EventLog(TaskStore(toy).run_dir(done.id) / EVENTS_FILE).read()
    ran = [str(e.get("command") or "") for e in events if e["kind"] == "run"]
    # It ran the tests itself, before CodeNib did.
    assert any("pytest" in command for command in ran), ran
    # Whether a request this size gets a to-do list is the agent's call; the
    # list's display is tested with a canned stream (test_task_sessions).
    assert done.checks.get("status") == "passed", done.checks
    patch = task_patch(toy, done.id)
    assert "def history" in patch and "def low_stock" in patch
    assert "__pycache__" not in patch and ".pytest_cache" not in patch
