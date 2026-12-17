# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Follow residual failures without changing the test set or the caller's tree."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import partial

from .import_pair import candidates


@dataclass
class _State:
    index: int
    edits: dict
    outcomes: dict
    calls: dict
    witnesses: dict


def _failed(outcomes):
    return {t for t, result in outcomes.items() if result != ("pass",)}


def _proposals(state, files, imports, trials, base):
    """Use the latest failing calls. None denotes a complete file restoration."""
    edits = state.edits
    pending = _failed(state.outcomes)
    remaining = files - {path for path, hunks in edits.items() if hunks is None}
    for edge in sorted(imports, key=lambda e: -len(pending.intersection(e["shared"]))):
        paths = {edge["importer"], edge["provider"]}
        if paths <= remaining and pending.intersection(edge["shared"]):
            yield "import", dict.fromkeys(sorted(paths)), edge

    support = {}
    for path in remaining:
        reached = set(state.calls["file_tests"].get(path, ()))
        reached.update(base["file_tests"].get(path, ()))
        if pending & reached:
            support[path] = pending & reached
    for path in sorted(support, key=lambda p: (-len(support[p]), p)):
        local = [t for t in trials if t.path == path and pending & t.hits]
        local.sort(key=lambda t: -len(pending & t.hits))
        # Prefer a related group over discarding all edits in the file.
        for group in (True, False):
            if not group:
                yield "file", {path: None}, None
            for trial in local:
                if (len(trial.restore) > 1) != group:
                    continue
                chosen = set(edits.get(path, ())) | set(trial.restore)
                hunks = tuple(h for h in trial.hunks if h in chosen)
                if hunks != edits.get(path) and len(hunks) < len(trial.hunks):
                    yield "group" if group else "hunk", {path: hunks}, None


def _trial(row, state, replay, base, initial):
    """A changed assertion can guide another trial, but cannot earn credit."""
    before = state.outcomes
    after, calls = replay(receipts=row["runs"])
    if after is None:
        row["status"] = "invalid_run"
        return None
    pending = _failed(after)
    previous = _failed(before)
    row.update(remaining=sorted(pending), lost=sorted(pending - previous))
    if row["lost"]:
        row["status"] = "regressed"
        return None
    moved = {t for t in pending if before[t] != after[t]}
    if any(before[t][0] != "assertion" or after[t][0] != "assertion" for t in moved):
        row["status"] = "different_failure"
        return None
    gained = previous - pending
    if not gained and not moved:
        row["status"] = "no_change"
        return None

    again, repeated = replay(receipts=row["runs"])
    if (
        again != after
        or row["runs"][0] != row["runs"][1]
        or calls["file_tests"] != repeated["file_tests"]
        or calls["modules"] != repeated["modules"]
        or calls["missing"] != repeated["missing"]
    ):
        row["status"] = "unstable_variant"
        return None

    # A later change can bypass the code checked by an earlier passing
    # test. Keep at least one of its original file witnesses on each step.
    reached = {
        path: set(base["file_tests"].get(path, ())).intersection(
            calls["file_tests"].get(path, ())
        )
        for path in row["files"]
    }
    witnesses = {}
    for test in sorted((_failed(initial) - pending) | moved):
        paths = row["changed"] if test in previous else state.witnesses[test]
        hits = [p for p in paths if test in reached[p]]
        if not hits:
            row.update(status="missing_execution", missing=test)
            return None
        witnesses[test] = hits
    row["witnesses"] = witnesses
    row["moved"] = sorted(t for t in pending if after[t] != initial[t])
    row["restored"] = sorted(_failed(initial) - pending)
    row["status"] = "shifted" if row["moved"] else ("partial" if pending else "matched")
    return after, calls, witnesses


def follow_failures(report, files, previous, run, patch, trials, current, base, now):
    """Explore an improving prefix first. Never score an endpoint or sum siblings."""
    imports = candidates(previous, files, base, _failed(now))
    hunks = {t.path: t.hunks for t in trials}
    seen = {r["python_sha256"] for r in report["controls"]}
    report.update(status="no_match", remaining=sorted(_failed(now)))
    tried = set()
    stack = [_State(0, {}, now, current, {})]
    while stack and len(report["trials"]) < report["limit"]:
        state = stack.pop()
        for kind, delta, edge in _proposals(state, files, imports, trials, base):
            plan = state.edits | delta
            key = tuple(sorted(plan.items()))
            if key in tried:
                continue
            tried.add(key)
            kept = files - {p for p, h in plan.items() if h is None}
            if not kept:
                continue
            patches = {
                p: patch(p, h, hunks[p]) for p, h in plan.items() if h is not None
            }
            if any(data is None for data in patches.values()):
                continue
            row = {
                "kind": kind,
                "parent": state.index,
                "changed": sorted(delta),
                "runs": [],
                "files": {
                    p: None if h is None else [asdict(item) for item in h]
                    for p, h in sorted(plan.items())
                },
                "restored": [],
                "moved": [],
            }
            if edge:
                row["import"] = edge

            replay = partial(run, previous, patches=patches, kept=kept, skip=seen)

            result = _trial(row, state, replay, base, now)
            if not row["runs"]:
                continue
            seen.add(row["runs"][0]["python_sha256"])
            report["trials"].append(row)
            index = len(report["trials"])
            if result is not None:
                if not row["moved"] and len(row["restored"]) > len(report["restored"]):
                    report.update(
                        status=row["status"],
                        selected=index,
                        restored=row["restored"],
                        remaining=row["remaining"],
                    )
                if row["status"] == "matched":
                    return report
                stack.extend([state, _State(index, plan, *result)])
                break
            if len(report["trials"]) >= report["limit"]:
                break
    report["budget_reached"] = len(report["trials"]) == report["limit"]
    return report


def render_diagnosis(report):
    lines = [
        f"Regression diagnosis — {report['status']}, {len(report['trials'])} trials, "
        f"{report['extra_runs']} extra runs."
    ]
    for test in report.get("not_run", ()):
        lines.append(f"  Missing test — {test}")
    if report.get("budget_reached"):
        lines.append("  Trial limit reached.")
    for i, row in enumerate(report["trials"], 1):
        marker = " (selected)" if i == report["selected"] else ""
        origin = f"trial {row['parent']}" if row["parent"] else "the current edits"
        lines.append(f"  {i}. {row['kind']} from {origin} — {row['status']}{marker}")
        for path, hunks in row["files"].items():
            extent = "whole file" if hunks is None else f"{len(hunks)} edits"
            lines.append(f"    {path} ({extent})")
        if "missing" in row:
            lines.append(f"    Missing file execution for {row['missing']}")
        for test in row["moved"]:
            lines.append(f"    Assertion changed, still failing — {test}")
        for test in row.get("lost", ()):
            lines.append(f"    Previously passed — {test}")
    for test in report["restored"]:
        lines.append(f"  Passed twice in the selected trial — {test}")
    for test in report["remaining"]:
        lines.append(f"  Still failing — {test}")
    return lines
