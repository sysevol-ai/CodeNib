# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A crew: several agents on one goal, and one change to review at the end.

A goal becomes a *lead* task. An agent proposes how to split it, CodeNib
checks the split against the code (``crew_plan``), and the person says go.
Then:

- each part is a change of its own, forked from the lead's branch, so it has
  a worktree, a session, steps and tests like any other task. A part starts
  as soon as the parts it builds on are in, not when a whole round is over;
- its agent is told what the others are changing and where the code it needs
  is, so it need not look for either;
- while parts run, their changes are compared. When two reach the same lines,
  the agent that came later is told at its next step, before git has to;
- a finished part is merged into the lead's branch. One that conflicts goes
  back to its own agent, which knows best what it meant;
- the tests run once on everything together, and only if they fail does an
  agent look at the whole.

The lead is then a change waiting for review. Everything a crew needs to go
on after a restart is in its record, ``.codenib/crews/<lead id>.json``, and in
its tasks.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import context, workspace
from .agents import NEW_SESSION, STOPPED, add_usage, stop_agent, work_for
from .crew_plan import (
    PLAN_SCHEMA,
    PLAN_SYSTEM,
    Code,
    Part,
    Uses,
    arrange,
    plan_prompt,
    read_parts,
)
from .model import (
    Annotation,
    AnnotationError,
    AnnotationStore,
    _atomic_write,
    is_id,
    repo_lock,
    utc_now,
)
from .tasks import Task, TaskStore

log = logging.getLogger(__name__)

CREWS_DIR = Path(".codenib") / "crews"
#: How often a running crew looks at its agents, and at what they changed.
TICK_SECONDS = 0.5
WATCH_SECONDS = 4.0

#: A part, in the record: ``waiting``, ``running``, ``joining`` (its change is
#: being merged), ``fixing`` (its agent settles a conflict), then ``in``,
#: ``failed``, ``stopped`` or ``blocked`` (a part it needs is not in).
ACTIVE = ("running", "joining", "fixing")
ENDED = ("in", "failed", "stopped", "blocked")


@dataclass
class Crew:
    id: str
    goal: str
    summary: str = ""
    #: What CodeNib makes of the split: ``{"solo", "why", "notes"}``.
    verdict: Dict[str, Any] = field(default_factory=dict)
    parts: List[Dict[str, Any]] = field(default_factory=list)
    links: List[Dict[str, str]] = field(default_factory=list)
    #: ``{"at", "parts", "path", "line", "told"}``: two agents met.
    alerts: List[Dict[str, Any]] = field(default_factory=list)
    #: What the planning cost.
    planning: Dict[str, Any] = field(default_factory=dict)
    started: str = ""
    finished: str = ""
    stopping: bool = False

    def part(self, ident: str) -> Dict[str, Any]:
        for part in self.parts:
            if part["id"] == ident:
                return part
        raise AnnotationError(f"no part {ident}")


class CrewStore:
    def __init__(self, repo: Path):
        self.repo = Path(repo)
        self.directory = self.repo / CREWS_DIR
        self.lock = repo_lock(self.repo)

    def _path(self, ident: str) -> Path:
        if not is_id(ident):
            raise AnnotationError(f"bad crew id {ident!r}")
        return self.directory / f"{ident}.json"

    def get(self, ident: str) -> Crew:
        try:
            data = json.loads(self._path(ident).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise AnnotationError(f"no crew {ident}") from None
        known = Crew.__dataclass_fields__
        return Crew(**{k: v for k, v in data.items() if k in known})

    def save(self, crew: Crew) -> Crew:
        with self.lock:
            _atomic_write(
                self._path(crew.id),
                json.dumps(asdict(crew), indent=2, ensure_ascii=False) + "\n",
            )
        return crew

    def edit(self, ident: str, change: Callable[[Crew], None]) -> Crew:
        """Read, change and save in one step: the routes write here too."""

        with self.lock:
            crew = self.get(ident)
            change(crew)
            return self.save(crew)

    def set_part(self, ident: str, part_id: str, **values: Any) -> Crew:
        if values.get("state") == "in":
            values["joined"] = utc_now()
        return self.edit(ident, lambda c: c.part(part_id).update(values))


# --- Planning ----------------------------------------------------------------


def create(repo: Path, annotation_id: str, **options: str) -> Task:
    """A lead task for the goal one request states; ``plan`` runs next."""

    from .runner import dispatch

    goal = AnnotationStore(repo).get(annotation_id)
    task = dispatch(repo, [annotation_id], wait=True, **options)
    if task.kind != "change":
        raise AnnotationError("a crew works on a change, not a question")
    CrewStore(repo).save(Crew(id=task.id, goal=goal.text.strip()))
    return TaskStore(repo).update(
        task.id,
        crew=task.id,
        stage="planning",
        status="running",
        started=utc_now(),
        progress="Reading the code to split the work",
    )


def plan(repo: Path, lead_id: str, agent: Any, uses: Optional[Uses] = None) -> Task:
    """Have the agent split the goal and check the split against the code.

    Afterwards the lead waits for the person (``ready``); never raises for a
    failure of the agent.
    """

    from . import runner

    tasks, store = TaskStore(repo), CrewStore(repo)
    task, crew = tasks.get(lead_id), store.get(lead_id)
    run_dir = tasks.run_dir(lead_id)
    reading = run_dir / "reading"
    work_for(agent, repo)  # a crew runs on the person's own machine
    emit = None
    try:
        base = runner._task_base(repo, lead_id)
        runner._make_workspace(repo, reading, base, lead_id, shared=True)
        events = runner.EventLog(run_dir / runner.EVENTS_FILE)
        label = getattr(agent, "label", agent.name)
        emit = runner._emitter(tasks, lead_id, events, (reading, repo), label)
        goal = Annotation(id=lead_id, kind="request", text=crew.goal)
        given = context.gather(repo, reading, [goal])
        runner._say_given(emit, given)
        run = runner._run_agent(
            agent,
            plan_prompt(crew.goal, given.text),
            session=None,
            on_event=emit,
            cwd=reading,
            system=PLAN_SYSTEM,
            schema=PLAN_SCHEMA,
            edit=False,
            log_dir=run_dir,
        )
        if emit is not None:
            emit.held = None  # the plan itself is shown, not its JSON
        if run.error:
            raise AnnotationError(run.error)
        tasks.update(lead_id, progress="Checking the split against the code")
        code = Code(reading, uses)
        parts = read_parts(code, run.structured or {})
        if not parts:
            raise AnnotationError("the agent returned no plan")
        found = arrange(code, parts)
        crew.summary = str((run.structured or {}).get("summary") or "").strip()
        crew.verdict = {
            "solo": found.solo,
            "why": found.why,
            "notes": found.notes,
            "proposed": len(parts),
        }
        crew.links = found.links
        crew.parts = [_record(p) for p in found.parts]
        crew.planning = dict(run.usage)
        store.save(crew)
        if emit is not None:
            emit({"kind": "result", "text": _told(crew)})
        return tasks.update(
            lead_id,
            stage="ready",
            status="done",
            base=base,
            usage=add_usage(task.usage, run.usage),
            finished=utc_now(),
            progress="",
        )
    except Exception as exc:  # noqa: BLE001 - a task must end in a state
        if not isinstance(exc, AnnotationError):
            log.exception("planning crew %s failed", lead_id)
        text = str(exc) or exc.__class__.__name__
        if emit is not None:
            emit({"kind": "error", "text": text})
        for annotation_id in task.inputs:
            AnnotationStore(repo).update(annotation_id, status="failed")
        return tasks.update(
            lead_id,
            stage="",
            status="failed",
            error=text,
            finished=utc_now(),
            progress="",
        )
    finally:
        if reading.exists():
            runner._remove_worktree(repo, reading, shared=True)


def _record(part: Part) -> Dict[str, Any]:
    return {**asdict(part), "state": "waiting", "task": "", "note": "", "tries": 0}


def _told(crew: Crew) -> str:
    lines = [crew.summary or "Here is the split.", ""]
    for number, part in enumerate(crew.parts, start=1):
        lines.append(f"{number}. **{part['title']}**")
    lines += ["", str(crew.verdict.get("why") or "")]
    return "\n".join(lines).strip()


# --- What each agent is told ---------------------------------------------------


def _names(part: Dict[str, Any]) -> str:
    names = [f"`{p['name']}` ({p['path']})" for p in part.get("places") or []]
    held = {p["path"] for p in part.get("places") or []}
    names += [f for f in part.get("files") or [] if f not in held]
    names += [f"{f} (new)" for f in part.get("creates") or []]
    return ", ".join(names[:12]) or "not known yet"


def brief(repo: Path, task: Task) -> str:
    """What CodeNib adds to a part's prompt: the goal, where its code is and
    who else is working where. "" for a task of no crew."""

    try:
        crew = CrewStore(repo).get(task.crew or task.id)
    except AnnotationError:
        return ""
    if task.id == crew.id:
        # One agent does it all; it keeps what the planning found.
        lines = ["## Where the work is", ""]
        mine = crew.parts
    else:
        mine = [p for p in crew.parts if p.get("task") == task.id]
        if not mine:
            return ""
        lines = [
            "## Your part of a larger change",
            "",
            f"Several agents work towards this goal: {crew.goal[:1200]}",
            "",
            "You have one part of it, below, in a worktree of your own. Do only "
            "that part. CodeNib joins the parts and runs the tests on the whole.",
        ]
        needs = [p for p in crew.parts if p["id"] in mine[0].get("after", [])]
        if needs:
            lines += ["", "Already done and in your worktree (see `git log`):"]
            lines += [f"- {p['title']}: {_names(p)}" for p in needs]
        others = [
            p
            for p in crew.parts
            if p["id"] != mine[0]["id"] and p not in needs and p["state"] != "in"
        ]
        if others:
            lines += ["", "Other agents change these. Leave them as they are:"]
            lines += [f"- {p['title']}: {_names(p)}" for p in others]
    places = [place for p in mine for place in p.get("places") or []]
    if places:
        lines += ["", "The code to change, and what uses it:"]
        for place in places[:12]:
            at = f"{place['path']}:{place['start']}-{place['end']}"
            uses = [
                f"{u['path']}:{u['line']}" + (f" ({u['in']})" if u.get("in") else "")
                for u in place.get("uses") or []
            ]
            if place.get("more"):
                uses.append(f"{place['more']} more")
            used = f"; used at {', '.join(uses)}" if uses else ""
            lines.append(f"- `{place['name']}` at {at}{used}")
        lines += ["", "Line numbers are from before anyone changed the code."]
    return "\n".join(lines) + "\n\n" if len(lines) > 2 else ""


# --- Running -------------------------------------------------------------------


@dataclass
class Hands:
    """What a crew needs from the service that runs its tasks."""

    #: Run a queued task now, or once there is room.
    launch: Callable[[str], None]
    #: Continue a finished task's session with a message.
    message: Callable[[str, str], None]
    #: The agent for a task, as ``runner`` takes it.
    agent: Callable[[Task], Any]
    pages_citing: Optional[Callable[[Any], List[Dict[str, Any]]]] = None


def start(repo: Path, lead_id: str, drop: Sequence[str] = ()) -> Crew:
    """The person's go: make the lead's branch; ``run`` starts the agents."""

    from . import runner

    tasks, store = TaskStore(repo), CrewStore(repo)
    with tasks.lock:
        lead, crew = tasks.get(lead_id), store.get(lead_id)
        if lead.stage != "ready":
            raise AnnotationError("this crew is not waiting to start")
        gone = set(drop)
        kept = [p for p in crew.parts if p["id"] not in gone]
        if not kept:
            raise AnnotationError("keep at least one part")
        for part in kept:
            part["after"] = [a for a in part["after"] if a not in gone]
        crew.parts = kept
        crew.links = [
            x for x in crew.links if x["from"] not in gone and x["to"] not in gone
        ]
        crew.started = utc_now()
        worktree = runner.task_worktree(repo, lead_id)
        runner._make_workspace(repo, worktree, lead.base, lead_id, False)
        workspace.carry(repo, worktree, tasks.run_dir(lead_id))
        tasks.update(
            lead_id,
            stage="running",
            status="running",
            started=utc_now(),
            finished="",
            worktree=str(worktree),
            branch=runner.branch_name(lead_id),
            # Its first message starts a session: nobody spoke for it yet.
            session=f"{NEW_SESSION}{uuid.uuid4()}",
            progress="Starting the agents",
        )
        return store.save(crew)


def go_solo(repo: Path, lead_id: str) -> Task:
    """One agent instead: the lead becomes a task like any other, whose agent
    is still told what the planning found (``brief``)."""

    tasks = TaskStore(repo)
    with tasks.lock:
        if tasks.get(lead_id).stage != "ready":
            raise AnnotationError("this crew is not waiting to start")
        return tasks.update(
            lead_id,
            crew="",
            stage="",
            status="queued",
            finished="",
            progress="",
            base="",
        )


def stop(repo: Path, lead_id: str) -> None:
    """Stop every agent; what is in so far stays, to review or go on with."""

    if TaskStore(repo).get(lead_id).stage == "planning":
        stop_agent(TaskStore(repo).run_dir(lead_id) / "reading")
        return
    CrewStore(repo).edit(lead_id, lambda c: setattr(c, "stopping", True))


def retry(repo: Path, lead_id: str) -> Crew:
    """Give the parts that are not in another try, on top of those that are."""

    from . import runner

    tasks, store = TaskStore(repo), CrewStore(repo)
    with tasks.lock:
        lead, crew = tasks.get(lead_id), store.get(lead_id)
        worktree = runner.own_worktree(repo, lead)
        if lead.stage or lead.status in ("queued", "running"):
            raise AnnotationError("the crew is still working")
        if worktree is None or not worktree.is_dir():
            raise AnnotationError("this crew's change is finished")
        again = [p for p in crew.parts if p["state"] != "in"]
        if not again:
            raise AnnotationError("every part is in")
        for part in again:
            if part["task"]:
                _let_go(repo, part["task"])
            part.update(state="waiting", task="", note="", tries=0)
        crew.stopping, crew.finished = False, ""
        tasks.update(lead_id, stage="running", status="running", error="", finished="")
        return store.save(crew)


def _let_go(repo: Path, task_id: str) -> None:
    from .runner import drop_worktree, reject

    try:
        reject(repo, task_id)
    except AnnotationError:
        try:  # it left no change to discard
            drop_worktree(repo, task_id, delete_branch=True)
        except AnnotationError:
            pass


def run(repo: Path, lead_id: str, hands: Hands) -> Task:
    """See a started crew through to one change; never raises."""

    tasks = TaskStore(repo)
    try:
        _work(repo, lead_id, hands)
        return _finish(repo, lead_id, hands)
    except Exception as exc:  # noqa: BLE001 - a task must end in a state
        log.exception("crew %s failed", lead_id)
        for part in CrewStore(repo).get(lead_id).parts:
            if part["task"] and part["state"] in ACTIVE:
                _stop_part(repo, part["task"])
        return tasks.update(
            lead_id,
            stage="",
            status="failed",
            error=str(exc) or exc.__class__.__name__,
            finished=utc_now(),
            progress="",
        )


def _work(repo: Path, lead_id: str, hands: Hands) -> None:
    tasks, store = TaskStore(repo), CrewStore(repo)
    looked = 0.0
    said = ""
    while True:
        crew = store.get(lead_id)
        for part in crew.parts:
            if part["state"] in ("running", "fixing"):
                _look_at(repo, crew, part, hands)
            elif part["state"] == "joining":  # cut off by a restart
                _bring_in(repo, crew, part, hands)
        crew = store.get(lead_id)
        states = {p["id"]: p["state"] for p in crew.parts}
        for part in crew.parts:
            if part["state"] != "waiting":
                continue
            before = [states.get(a, "in") for a in part["after"]]
            if crew.stopping:
                store.set_part(lead_id, part["id"], state="stopped")
            elif any(s in ("failed", "stopped", "blocked") for s in before):
                store.set_part(
                    lead_id,
                    part["id"],
                    state="blocked",
                    note="A part it builds on is not in",
                )
            elif all(s == "in" for s in before):
                _set_going(repo, crew, part, hands)
        crew = store.get(lead_id)
        done = sum(p["state"] == "in" for p in crew.parts)
        busy = sum(p["state"] in ACTIVE for p in crew.parts)
        if all(p["state"] in ENDED for p in crew.parts):
            return
        words = (
            "Stopping the agents"
            if crew.stopping
            else f"{busy} at work, {done} of {len(crew.parts)} parts in"
        )
        if words != said:
            said = words
            tasks.update(lead_id, progress=words)
        if time.monotonic() - looked >= WATCH_SECONDS and not crew.stopping:
            try:
                _watch(repo, crew)
            except Exception:  # noqa: BLE001 - a warning is a bonus
                log.exception("could not compare the parts of crew %s", lead_id)
            looked = time.monotonic()
        time.sleep(TICK_SECONDS)


def _set_going(repo: Path, crew: Crew, part: Dict[str, Any], hands: Hands) -> None:
    from .runner import dispatch

    tasks, store = TaskStore(repo), CrewStore(repo)
    lead = tasks.get(crew.id)
    note = AnnotationStore(repo).create(
        kind="change", text=f"{part['title']}\n\n{part['text']}", on={}
    )
    task = dispatch(
        repo,
        [note.id],
        agent=lead.agent,
        model=lead.model,
        effort=lead.effort,
        parent=lead.id,
        wait=True,
    )
    tasks.update(task.id, crew=crew.id)
    store.set_part(crew.id, part["id"], state="running", task=task.id)
    hands.launch(task.id)


def _stop_part(repo: Path, task_id: str) -> None:
    from .runner import stop_task

    try:
        stop_task(repo, task_id)
    except AnnotationError:
        pass


def _look_at(repo: Path, crew: Crew, part: Dict[str, Any], hands: Hands) -> None:
    """Take a running part on once its agent is done."""

    store = CrewStore(repo)
    task = TaskStore(repo).get(part["task"])
    if task.status in ("queued", "running"):
        if crew.stopping:
            _stop_part(repo, task.id)
        return
    if task.error == STOPPED:
        store.set_part(crew.id, part["id"], state="stopped", note="Stopped")
    elif task.status == "failed":
        store.set_part(crew.id, part["id"], state="failed", note=task.error)
    elif task.status == "rejected":
        store.set_part(crew.id, part["id"], state="failed", note="Discarded")
    elif task.status == "needs_review":
        _bring_in(repo, crew, part, hands)
    else:
        store.set_part(
            crew.id, part["id"], state="in", note="Its agent found nothing to change"
        )


def _merging(where: Path) -> bool:
    from .runner import _git_run

    return _git_run(where, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0


def _bring_in(repo: Path, crew: Crew, part: Dict[str, Any], hands: Hands) -> None:
    """Merge a finished part into the lead; a conflict goes to its agent."""

    from . import runner

    tasks, store = TaskStore(repo), CrewStore(repo)
    lead, task = tasks.get(crew.id), tasks.get(part["task"])
    into, mine = runner.own_worktree(repo, lead), runner.own_worktree(repo, task)
    if into is None:
        raise AnnotationError("the crew's worktree is gone")
    branch = runner.branch_name(task.id)
    if mine is not None:
        left = runner.conflicts_left(mine, task.base) if part["tries"] else []
        if left:
            store.set_part(
                crew.id,
                part["id"],
                state="failed",
                note="Its agent left conflicts in " + ", ".join(left[:5]),
            )
            return
        runner._commit_all(mine, f"{part['title']}\n\nCodeNib task {task.id}")
        if _merging(mine):  # settled to exactly what it had: record the merge
            runner._git(mine, *runner._IDENTITY, "commit", "-q", "--no-edit")
        # Ignored files are in no commit, so no merge brings them.
        outside = (repo, mine, tasks.run_dir(task.id), into)
        try:
            clashes = workspace.join_outside(*outside, check=True)[1]
            why = f"It conflicts in {', '.join(clashes[:8])}" if clashes else ""
        except workspace.SubmoduleUnread as exc:
            why = str(exc)
        except OSError as exc:
            why = f"Its ignored files could not be read: {exc}"
        if why:
            store.set_part(crew.id, part["id"], state="failed", note=why)
            return
    store.set_part(crew.id, part["id"], state="joining")
    if _merging(into):
        runner._git_run(into, "merge", "--abort")
    title = f"{part['title']}\n\nPart of CodeNib task {lead.id}"
    merged = runner._git_run(
        into, *runner._IDENTITY, "merge", "--no-ff", "-m", title, branch
    )
    if merged.returncode == 0:
        size = []
        tip = runner._git(repo, "rev-parse", branch).strip()
        brought = runner._git_run(into, "rev-parse", "-q", "--verify", "HEAD^2")
        # A part that changed ignored files alone left nothing to merge.
        lines = (
            runner._git(into, "diff", "--numstat", "HEAD^1", "HEAD").split("\n")
            if brought.stdout.strip() == tip
            else []
        )
        for line in lines:
            added, deleted, path = (line.split("\t", 2) + ["", "", ""])[:3]
            if path:
                size.append(
                    {
                        "path": path,
                        "added": int(added) if added.isdigit() else 0,
                        "deleted": int(deleted) if deleted.isdigit() else 0,
                    }
                )
        if mine is not None:
            written, _ = workspace.join_outside(*outside)
            size += [
                {k: f[k] for k in ("path", "added", "deleted")}
                for f in task.diff.get("files") or []
                if f.get("outside") and f["path"] in written
            ]
        changes = runner._close_change(repo, task, "applied")
        shutil.rmtree(tasks.run_dir(task.id) / workspace.GIVEN, ignore_errors=True)
        runner._git_run(repo, "branch", "-D", branch)
        diff = {**task.diff, "merged_into": runner.branch_name(lead.id)}
        tasks.update(
            task.id, **{**changes, "status": "done", "diff": diff, "branch": ""}
        )
        store.set_part(crew.id, part["id"], state="in", note="", changed=size)
        return
    files = runner._git(into, "diff", "--name-only", "--diff-filter=U").split()
    if _merging(into):
        runner._git_run(into, "merge", "--abort")
    where = ", ".join(files[:8]) or runner._last_line(merged)
    if part["tries"] or mine is None or not files or crew.stopping:
        store.set_part(
            crew.id, part["id"], state="failed", note=f"It conflicts in {where}"
        )
        return
    # Its own agent settles it, with the other side already in its files.
    runner._git_run(
        mine,
        *runner._IDENTITY,
        "merge",
        "--no-ff",
        "--no-commit",
        runner.branch_name(lead.id),
    )
    store.set_part(
        crew.id,
        part["id"],
        state="fixing",
        tries=part["tries"] + 1,
        note=f"Settling a conflict in {where}",
    )
    others = "; ".join(p["title"] for p in crew.parts if p["state"] == "in")
    hands.message(
        task.id,
        f"Other parts of the change are done ({others}) and CodeNib has merged "
        f"them into your worktree. They conflict with yours in {where}. Edit "
        "those files so that both do what they were meant to, and leave no "
        "conflict marker (<<<<<<<, =======, >>>>>>>). Do not run git merge or "
        "commit; CodeNib does.",
    )


def _watch(repo: Path, crew: Crew) -> None:
    """Tell an agent when its edits reach lines another is changing."""

    from ..work.changes import compute, regions_meet
    from . import runner

    tasks = TaskStore(repo)
    going = []
    for part in crew.parts:
        if part["state"] != "running" or not part["task"]:
            continue
        task = tasks.get(part["task"])
        worktree = runner.own_worktree(repo, task)
        if task.status == "running" and task.base and worktree is not None:
            changes = compute(worktree, task.base)
            # One that ended meanwhile may have lost its worktree under the look.
            if runner._run_of(tasks.get(task.id)) == runner._run_of(task):
                going.append((part, task, changes))
    told = {(tuple(a["parts"]), a["path"]) for a in crew.alerts}
    for i, (part, task, changes) in enumerate(going):
        for other, other_task, theirs in going[i + 1 :]:
            if task.base != other_task.base:
                continue  # their line numbers do not compare
            for path, regions in changes.regions.items():
                line = regions_meet(regions, theirs.regions.get(path) or [])
                pair = (part["id"], other["id"])
                if line is None or (pair, path) in told:
                    continue
                told.add((pair, path))
                # Whoever did not say it would change the file gives way.
                late, first = (
                    ((part, task), other)
                    if path in other["files"] + other["creates"]
                    and path not in part["files"] + part["creates"]
                    else ((other, other_task), part)
                )
                words = (
                    f"CodeNib: the agent on “{first['title']}” is changing {path} "
                    f"around line {line} too, where you just edited. Leave those "
                    "lines to it if your part does not need them; if it does, keep "
                    "your edit there as small as you can."
                )
                heard = runner.steer_task(repo, late[1].id, str(uuid.uuid4()), words)
                alert = {
                    "at": utc_now(),
                    "parts": list(pair),
                    "path": path,
                    "line": line,
                    "told": late[0]["id"] if heard == "sent" else "",
                }
                CrewStore(repo).edit(crew.id, lambda c, a=alert: c.alerts.append(a))


def _finish(repo: Path, lead_id: str, hands: Hands) -> Task:
    """Test the whole, and leave it as one change to review."""

    from . import runner

    tasks, notes = TaskStore(repo), AnnotationStore(repo)
    crew, lead = CrewStore(repo).get(lead_id), tasks.get(lead_id)
    worktree = runner.own_worktree(repo, lead)
    if worktree is None:
        raise AnnotationError("the crew's worktree is gone")
    missing = [p for p in crew.parts if p["state"] != "in"]
    changed = runner._has_changes(worktree, lead.base)
    usage: Dict[str, Any] = {}
    error = ""
    if changed and not crew.stopping:
        lead = tasks.update(lead_id, stage="joining", progress="Running the tests")
        usage, error = _settle(repo, lead, crew, worktree, hands)
    run_dir = tasks.run_dir(lead_id)
    found = runner._change(repo, worktree, lead.base, run_dir)
    diff: Dict[str, Any] = {}
    if found:
        runner._commit_staged(worktree, f"Join the parts\n\nCodeNib task {lead_id}")
        runner.write_patch(run_dir / "diff.patch", found.pop("patch"))
        ranges = found.pop("ranges")
        diff = {"branch": runner.branch_name(lead_id), "base": lead.base, **found}
        if hands.pages_citing:
            try:
                diff["pages"] = hands.pages_citing(ranges)
            except Exception:  # noqa: BLE001 - placement is a bonus
                log.exception("could not place crew %s on pages", lead_id)
    text = _account(repo, crew)
    results = []
    for annotation_id in lead.inputs:
        annotation = notes.get(annotation_id)
        reply = notes.create(
            kind="summary",
            text=text,
            on=annotation.on,
            author="agent",
            status="open",
            reply_to=annotation_id,
            task=lead_id,
        )
        results.append(reply.id)
        notes.update(annotation_id, status="needs_review" if diff else "failed")
    runner.EventLog(tasks.run_dir(lead_id) / runner.EVENTS_FILE).append(
        "result", text=text
    )
    if missing and not error:
        error = STOPPED if crew.stopping else _missing(missing, len(crew.parts))
    now = utc_now()
    CrewStore(repo).edit(lead_id, lambda c: setattr(c, "finished", now))
    lead = tasks.get(lead_id)
    return tasks.update(
        lead_id,
        stage="",
        status="needs_review" if diff else "failed",
        error=error or ("" if diff else "the crew changed nothing"),
        diff=diff,
        results=[*lead.results, *results],
        usage=add_usage(lead.usage, usage),
        finished=now,
        progress="",
    )


def _missing(parts: Sequence[Dict[str, Any]], of: int) -> str:
    names = ", ".join(f"“{p['title']}”" for p in parts)
    return f"{len(parts)} of {of} parts did not make it in: {names}"


def _settle(repo: Path, lead: Task, crew: Crew, worktree: Path, hands: Hands) -> tuple:
    """Run the tests on all parts together; an agent fixes what only fails
    there. ``(usage, error)``."""

    from . import runner
    from .prompt import SYSTEM_PROMPT, checks_failed_prompt

    tasks = TaskStore(repo)
    runner._checks(tasks, lead.id, worktree, repo, lead.base)
    checks = tasks.get(lead.id).checks or {}
    if checks.get("status") != "failed" or not runner._fix_rounds():
        return {}, ""
    agent = hands.agent(lead)
    work_for(agent, repo)
    label = getattr(agent, "label", agent.name)
    run_dir = tasks.run_dir(lead.id)
    events = runner.EventLog(run_dir / runner.EVENTS_FILE)
    emit = runner._emitter(tasks, lead.id, events, (worktree, repo), label)
    said = (
        f"The parts are together, and the tests fail ({checks.get('summary')}); "
        f"{label} is looking at the whole"
    )
    tasks.update(lead.id, progress=said)
    if emit is not None:
        emit({"kind": "text", "text": said})
        emit.flush()
    run = runner._run_agent(
        agent,
        lead_note(repo, lead) + checks_failed_prompt(checks),
        session=lead.session,
        on_event=emit,
        cwd=worktree,
        system=SYSTEM_PROMPT,
        schema=None,
        edit=True,
        log_dir=run_dir,
    )
    runner._record_end(emit, run)
    usage, error = run.usage, run.error or ""
    if run.session:
        tasks.update(lead.id, session=run.session)
    if not error:
        fixed = runner._check_and_fix(
            tasks,
            lead.id,
            worktree,
            repo,
            lead.base,
            agent=agent,
            session=run.session,
            emit=emit,
            label=label,
        )
        usage, error = add_usage(usage, fixed["usage"]), fixed["error"]
    return usage, error


def lead_note(repo: Path, task: Task) -> str:
    """What an agent that first speaks for a whole crew must know: it did not
    see the parts being made. "" for any other task."""

    if task.crew != task.id or not task.session.startswith(NEW_SESSION):
        return ""
    try:
        crew = CrewStore(repo).get(task.id)
    except AnnotationError:
        return ""
    lines = [
        "Several agents made this change, each a part of it, and CodeNib joined "
        "the parts in your worktree. You now speak for the whole.",
        "",
        f"The goal: {crew.goal[:2000]}",
        "",
        "The parts:",
    ]
    lines += [f"- {p['title']} ({p['state']}): {_names(p)}" for p in crew.parts]
    lines += ["", f"See it all with `git diff {task.base[:12]}`.", "", ""]
    return "\n".join(lines)


def _account(repo: Path, crew: Crew) -> str:
    """What each part did, in its agent's own words."""

    tasks, notes = TaskStore(repo), AnnotationStore(repo)
    parts = []
    for part in crew.parts:
        said = ""
        if part["task"] and part["state"] == "in":
            for ident in tasks.get(part["task"]).results:
                try:
                    said = notes.get(ident).text.strip()
                    break
                except AnnotationError:
                    continue
        if part["state"] != "in":
            said = f"Not in: {part['note'] or part['state']}."
        parts.append(f"**{part['title']}**\n\n{said or 'Done.'}")
    return "\n\n".join(parts)


# --- What it came to -----------------------------------------------------------


def _seconds(start: str, end: str) -> float:
    try:
        a, b = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (start, end))
    except ValueError:
        return 0.0
    return max(0.0, (b - a).total_seconds())


#: What an agent did that a track shows.
_MARKED = ("read", "run", "edit")
#: Event log -> its size when read, and its marks.
_marks: Dict[str, Tuple[int, List[Dict[str, Any]]]] = {}


def _track(tasks: TaskStore, task_id: str) -> List[Dict[str, Any]]:
    """When the agent read, ran and edited what: one mark a step, with the
    lines an edit changed. Read again only when the log has grown."""

    from . import runner

    path = tasks.run_dir(task_id) / runner.EVENTS_FILE
    try:
        size = path.stat().st_size
    except OSError:
        return []
    kept = _marks.get(str(path))
    if kept and kept[0] == size:
        return kept[1]
    marks: List[Dict[str, Any]] = []
    calls: Dict[str, Dict[str, Any]] = {}
    for event in runner.EventLog(path).read(limit=5000):
        kind = event["kind"]
        if kind in _MARKED:
            what = event.get("path") or event.get("command") or event.get("text") or ""
            mark = {"at": event["at"], "kind": kind, "what": what[:80], "lines": 0}
            marks.append(mark)
            if event.get("call"):
                calls[event["call"]] = mark
        elif event.get("diff") and event.get("call") in calls:
            calls[event["call"]]["lines"] = sum(
                line[:1] in ("+", "-") for line in event["diff"].splitlines()
            )
    _marks[str(path)] = (size, marks)
    return marks


def report(repo: Path, lead_id: str) -> Dict[str, Any]:
    """The crew as the window shows it: its record, each part's task, and
    what was measured (nothing here is an estimate)."""

    tasks = TaskStore(repo)
    crew, lead = CrewStore(repo).get(lead_id), tasks.get(lead_id)
    now = utc_now()
    data = asdict(crew)
    data["now"] = now
    data["planning"] = {
        "started": lead.started if lead.stage == "planning" else "",
        "marks": _track(tasks, lead_id) if lead.stage == "planning" else [],
    }
    usage = dict(lead.usage)
    working = 0.0
    for part in data["parts"]:
        if not part["task"]:
            continue
        try:
            task = tasks.get(part["task"])
        except AnnotationError:
            continue
        seconds = _seconds(task.started, task.finished or now) if task.started else 0.0
        working += seconds
        usage = add_usage(usage, task.usage)
        part["run"] = {
            "status": task.status,
            "progress": task.progress,
            "started": task.started,
            "finished": task.finished,
            "marks": _track(tasks, task.id),
            "seconds": round(seconds),
            "usage": task.usage,
            "checks": {k: task.checks.get(k) for k in ("status", "summary")},
            "files": part.get("changed") or task.diff.get("files") or [],
        }
    wall = _seconds(crew.started, crew.finished or now) if crew.started else 0.0
    data["measured"] = {
        "usage": usage,
        "agent_seconds": round(working),
        "wall_seconds": round(wall),
    }
    return data
