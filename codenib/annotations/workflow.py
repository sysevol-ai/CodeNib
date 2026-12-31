# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the agents of a Claude Code workflow do.

A workflow is a script the agent writes, which starts agents of its own in
phases. It works beside the agent, and the agent's stream tells only how each of
them stands: queued, at work, done. What they read, ran and wrote is in a file
for each, in a folder that the stream names. A ``Flow`` turns both into the
steps of subagents, each marked ``within`` the call that started the workflow.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

#: The words of the script's ``meta`` that say what it is for.
_META = r"""\b{}\s*:\s*(['"`])((?:\\.|(?!\1).)*)\1"""
_HEAD = 4_000
#: The names Claude Code gives its agents, which are names of files too.
_NAME = re.compile(r"[A-Za-z0-9_-]+")

Event = Dict[str, Any]


def named(data: Dict[str, Any]) -> str:
    """What a workflow is for, in the words of whoever wrote it."""

    head = str(data.get("script") or "")[:_HEAD]
    for word in ("description", "name"):
        found = re.search(_META.format(word), head)
        if found and found.group(2).strip():
            return re.sub(r"\\(.)", r"\1", found.group(2)).strip()
    path = str(data.get("scriptPath") or "")
    return str(data.get("name") or "") or Path(path).stem or "A workflow"


@dataclass
class _Part:
    call: str
    #: Its place in the workflow; 0 until the stream told of it.
    index: int = 0
    #: Its files: a second attempt is an agent of its own.
    agents: List[str] = field(default_factory=list)
    said: str = ""
    over: bool = False


class Flow:
    """One workflow, by the ``call`` that started it."""

    def __init__(
        self, call: str, folder: str, steps: Callable[[Event, str], List[Event]]
    ) -> None:
        self.call = call
        self._folder = Path(folder) if folder else None
        #: Turns a record of an agent's file into its events.
        self._steps = steps
        self._parts: List[_Part] = []
        #: Of each file: how much of it was read.
        self._read: Dict[str, int] = {}

    def whose(self, agent: str) -> Optional[str]:
        """The call that stands for this agent."""

        return next((p.call for p in self._parts if agent in p.agents), None)

    def heard(self, agent: str) -> List[Event]:
        """It asks for something: it may be before the stream told of it."""

        if self._folder is None or not _NAME.fullmatch(agent) or self.whose(agent):
            return []
        try:
            told = (self._folder / f"agent-{agent}.meta.json").read_text("utf-8")
            about = json.loads(told)
        except (OSError, ValueError):
            return []
        part = _Part(f"{self.call}/{agent}", agents=[agent])
        label, phase = about.get("description"), about.get("workflowPhase")
        return [self._start(part, label, phase, "")]

    def _start(self, part: _Part, label: Any, phase: Any, asked: Any) -> Event:
        self._parts.append(part)
        name = str(label or "").strip() or f"Agent {len(self._parts)}"
        return {
            "kind": "run",
            "command": f"subagent: {name.splitlines()[0][:200]}",
            "text": str(asked or "").strip(),
            "call": part.call,
            "phase": str(phase or ""),
            "within": self.call,
        }

    def progress(self, items: Iterable[Any]) -> List[Event]:
        """How each agent stands, as the stream tells it."""

        events: List[Event] = []
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "workflow_agent":
                continue
            state, index = str(item.get("state") or ""), int(item.get("index") or 0)
            over = state in ("done", "error", "skipped")
            agent = str(item.get("agentId") or "")
            part = next(
                (p for p in self._parts if p.index == index or agent in p.agents), None
            )
            if part is None:
                if not over and not item.get("startedAt"):
                    continue  # it waits for its turn
                part = _Part(f"{self.call}/{index}")
                about = (item.get(k) for k in ("label", "phaseTitle", "promptPreview"))
                events.append(self._start(part, *about))
            part.index = index
            if _NAME.fullmatch(agent) and agent not in part.agents:
                part.agents.append(agent)
            if part.over:
                continue
            events += self._did(part)
            if over:
                told = item.get("error") if state == "error" else ""
                preview = str(told or item.get("resultPreview") or "").strip()
                events.append(self._end(part, preview, failed=state != "done"))
        return events

    def read(self) -> List[Event]:
        """What the agents at work did since the last time."""

        return [e for p in self._parts if not p.over for e in self._did(p)]

    def end(self) -> List[Event]:
        """The workflow is over: so is what still worked."""

        events = self.read()
        for part in self._parts:
            if not part.over:
                events.append(self._end(part, "", failed=True))
        return events

    def _end(self, part: _Part, told: str, failed: bool) -> Event:
        part.over = True
        # The stream tells only the start of a long answer.
        whole = not failed and told and part.said.startswith(told.rstrip(".…")[:80])
        return {
            "kind": "out",
            "call": part.call,
            "exit": int(failed),
            "output": part.said if whole else told,
            "within": self.call,
        }

    def _did(self, part: _Part) -> List[Event]:
        events: List[Event] = []
        for agent in part.agents:
            for record in self._records(agent):
                events += self._steps(record, part.call)
        for event in events:
            if event.get("kind") == "text" and event.get("within") == part.call:
                part.said = str(event["text"])
        return events

    def _records(self, agent: str) -> List[Event]:
        """The records its file has more of now, as the stream would hold them."""

        if self._folder is None:
            return []
        try:
            with (self._folder / f"agent-{agent}.jsonl").open("rb") as file:
                file.seek(self._read.get(agent, 0))
                lines, _, _ = file.read().rpartition(b"\n")
        except OSError:  # not written yet, or kept on another machine
            return []
        if not lines:
            return []
        self._read[agent] = self._read.get(agent, 0) + len(lines) + 1
        records = []
        for line in lines.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("type") in ("assistant", "user"):
                record["tool_use_result"] = record.get("toolUseResult")
                records.append(record)
        return records
