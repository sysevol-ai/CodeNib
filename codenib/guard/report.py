# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""One guard report: what a change puts at risk, and what is known about it."""

from __future__ import annotations

import hashlib
import shlex
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..utils import is_test_file
from .compare import python_diff
from .impact import (
    DEFAULT_DEPTH,
    Impact,
    ImpactGraph,
    base_changed_lines,
    base_rewritten_lines,
    rewritten_python_tests,
)
from .languages import convention_for, is_pytest_file, test_commands
from .notes import AnchorStatus, Note, anchor_states, load_notes
from .snapshot import (
    SnapshotError,
    build_snapshot,
    cached_snapshot,
    git,
    resolve_commit,
    source_diff,
)

SHOWN_TESTS = 10
COMMAND_TESTS = 20
CHANGED_TEST_FILES = 12
NOT_SEEN = (
    "The graph does not see calls that frameworks make by name, operators such "
    "as == and [], or code reached only from new files. Tests it does not list "
    "can still fail."
)


@dataclass
class GuardReport:
    repository: str
    base: str
    base_commit: str
    impact: Impact
    notes_on_change: List[Tuple[Note, List[str]]] = field(default_factory=list)
    stale_notes: List[Tuple[Note, List[AnchorStatus]]] = field(default_factory=list)
    note_errors: List[str] = field(default_factory=list)
    diff_sha256: str = ""
    tracked_diff_sha256: str = ""  # the diff of tracked files alone, without new files
    graph_seconds: Optional[float] = None
    # Current checkout, kept separate from graph reach and rewritten base tests.
    changed_test_files: List[str] = field(default_factory=list)

    @property
    def has_findings(self) -> bool:
        return bool(
            self.impact.tests
            or self.changed_test_files
            or self.notes_on_change
            or self.stale_notes
        )

    @property
    def findings_sha256(self) -> str:
        """Identify what the report tells the agent, independent of order."""

        parts = sorted(f"test {t.test_id}" for t in self.impact.tests)
        parts += sorted(f"edited {t}" for t in self.impact.edited_tests)
        parts += sorted(f"file {path}" for path in self.changed_test_files)
        parts += sorted(
            f"note {n.path} {' '.join(sorted(symbols))}"
            for n, symbols in self.notes_on_change
        )
        parts += sorted(
            f"stale {n.path} "
            + " ".join(sorted(f"{s.anchor.symbol}={s.state}" for s in states))
            for n, states in self.stale_notes
        )
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()

    def _regression_ids(self, *, remaining_only: bool) -> List[str]:
        edited = set(self.impact.edited_tests)
        # Keep JSON's standalone graph command intact. When presenting both
        # commands, spend the available slots on tests outside the first one.
        covered = (
            set(self.changed_test_files[:CHANGED_TEST_FILES])
            if remaining_only
            else set()
        )
        return [
            t.test_id
            for t in self.impact.tests
            if t.test_id not in edited and t.test_id.partition("::")[0] not in covered
        ]

    def test_commands(
        self, limit: int = COMMAND_TESTS, *, remaining_only: bool = False
    ) -> List[str]:
        """Commands, one per language, for the tests the change did not edit."""
        return test_commands(self._regression_ids(remaining_only=remaining_only), limit)

    def pytest_targets(self) -> List[str]:
        """Select current Python files and reachable tests without parsing shell text."""
        targets = self.changed_test_files[:CHANGED_TEST_FILES]
        for test in self._regression_ids(remaining_only=True)[:COMMAND_TESTS]:
            if test.partition("::")[0].endswith(".py"):
                targets.append(test)
        return [
            "./" + target if target.startswith(("-", "@")) else target
            for target in dict.fromkeys(targets)
        ]

    def untouched_pytest_targets(self, changed: set[str]) -> List[str]:
        """Keep the regression budget for calls from unchanged Python test files."""
        ids = dict.fromkeys(
            t.test_id
            for t in self.impact.tests
            if t.depth > 0
            and t.test_id.partition("::")[0].endswith(".py")
            and t.test_id.partition("::")[0] not in changed
        )
        return [
            "./" + name if name.startswith(("-", "@")) else name
            for name in list(ids)[:COMMAND_TESTS]
        ]

    def pytest_command(self, limit: int = COMMAND_TESTS) -> str:
        """The commands as one shell line; kept under its first name."""

        return " && ".join(self.test_commands(limit))

    def changed_tests_command(self) -> str:
        """Run current test files separately from the graph's regression tests."""
        # Pytest accepts both options and @response files on the command line.
        files = [
            "./" + path if path.startswith(("-", "@")) else path
            for path in self.changed_test_files[:CHANGED_TEST_FILES]
        ]
        return " && ".join(test_commands(files, CHANGED_TEST_FILES))

    def original_tests_command(self, limit: int = COMMAND_TESTS) -> str:
        """Replay original Python tests without checking out files in place."""
        return _original_command(self.base_commit, self.impact.edited_tests, limit)

    def to_dict(self) -> Dict[str, object]:
        def note(n: Note) -> Dict[str, object]:
            return {
                "path": str(n.path),
                "kind": n.kind,
                "text": n.text,
                "source": n.source,
            }

        return {
            "repository": self.repository,
            "base": self.base,
            "base_commit": self.base_commit,
            "depth": self.impact.depth,
            "changed": [asdict(c) for c in self.impact.changed],
            "tests_at_risk": [asdict(t) for t in self.impact.tests],
            "edited_tests_at_risk": self.impact.edited_tests,
            "changed_test_files": self.changed_test_files,
            "changed_tests_command": self.changed_tests_command(),
            "original_tests_command": self.original_tests_command(),
            "total_tests": self.impact.total_tests,
            "direct_callers": self.impact.direct_callers,
            "callers": {
                symbol: [asdict(hop) for hop in hops]
                for symbol, hops in self.impact.callers.items()
            },
            "tests_reaching": self.impact.tests_reaching,
            "tests_reaching_source": [asdict(t) for t in self.impact.source_tests],
            "new_files": self.impact.new_files,
            "unmapped_files": self.impact.unmapped_files,
            "notes_on_change": [
                {**note(n), "anchors": symbols} for n, symbols in self.notes_on_change
            ],
            "stale_notes": [
                {
                    **note(n),
                    "anchors": [
                        {"symbol": s.anchor.symbol, "state": s.state} for s in states
                    ],
                }
                for n, states in self.stale_notes
            ],
            "note_errors": self.note_errors,
            "pytest_command": self.pytest_command(),
            "test_commands": self.test_commands(),
            "diff_sha256": self.diff_sha256,
            "limits": NOT_SEEN,
        }


def _original_command(commit: str, tests: List[str], limit: int) -> str:
    ids = [
        "./" + test
        for test in tests
        if test.split("::", 1)[0].endswith((".py", ".pyi"))
    ][:limit]
    if not ids:
        return ""
    return shlex.join(
        [
            "python",
            "-m",
            "codenib",
            "guard",
            "original-tests",
            "--base",
            commit,
            "--",
            "python",
            "-m",
            "pytest",
            *ids,
        ]
    )


def rewritten_test_ids(repo: Path, commit: str, diff: str) -> List[str]:
    """Use the same base-side test definitions for the preview and paired run."""
    tests = set()
    for path, lines in base_rewritten_lines(diff).items():
        if not is_test_file(path):
            continue
        raw = git(repo, "cat-file", "blob", f"{commit}:{path}", binary=True)
        try:
            ids = rewritten_python_tests(path, raw, lines)
        except SyntaxError as exc:
            raise SnapshotError(f"Cannot parse base test {path!r}: {exc}") from exc
        if ids and ":" in path:
            raise SnapshotError(f"Ambiguous pytest path in base test {path!r}")
        tests.update(ids)
    return sorted(tests)


def original_test_plan(repo: Path, base: str) -> Dict[str, object]:
    """Inspect only the base versions of Python tests with rewritten lines."""
    commit = resolve_commit(repo, base)
    ids = rewritten_test_ids(repo, commit, python_diff(repo, commit))
    return {
        "base_commit": commit,
        "edited_tests_at_risk": ids,
        "original_tests_command": _original_command(commit, ids, COMMAND_TESTS),
        "verify_rewritten_command": (
            f"python -m codenib guard verify --base {commit} "
            "--check-regressions --rewritten --json -- -q"
            if ids
            else ""
        ),
        "omitted_from_command": max(0, len(ids) - COMMAND_TESTS),
    }


def working_tree_diff(repo: Path, commit: str) -> Tuple[str, List[str]]:
    """``git diff --unified=0`` from ``commit`` to the working tree, and new files."""

    diff = source_diff(repo, commit)
    untracked = [
        path
        for path in git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(
            "\0"
        )
        if path
    ]
    return diff, untracked


def change_digest(diff: str, untracked: List[str]) -> str:
    """Identify one working-tree change by its diff and the names of new files."""

    payload = diff + "\0" + "\0".join(sorted(untracked))
    return hashlib.sha256(payload.encode("utf-8", "surrogateescape")).hexdigest()


def working_tree_digest(repo: Path, commit: str) -> str:
    """The ``diff_sha256`` a report on ``commit`` would carry, without a graph.

    Two git calls, so a caller can recognise a change it has already reported
    before waiting for a graph build or running the impact query.
    """

    return change_digest(*working_tree_diff(repo.resolve(), commit))


def _changed_test_files(repo: Path, commit: str, untracked: List[str]) -> List[str]:
    """Find pytest files alongside source edits, including newly added tests.

    Use Git's current paths, including rename destinations. The graph and the
    changed-line walker only know base names. Do not import or collect PR code.
    """
    changes = git(
        repo,
        "diff",
        "--name-status",
        "-z",
        "--no-renames",
        "--no-ext-diff",
        commit,
        "--",
    ).split("\0")[:-1]
    # With rename detection off each status has exactly one path. Treat
    # destinations as additions and ignore the now missing old test files.
    paths = dict.fromkeys(untracked, "A")
    paths.update(zip(changes[1::2], changes[::2], strict=True))
    if not any(convention_for(p) and not is_test_file(p) for p in paths):
        return []
    candidates = []
    for path in sorted(paths, key=lambda p: (paths[p] != "A", p)):
        if paths[path] == "D":
            continue
        if not is_pytest_file(path):
            continue
        # Keep the shell snippet on one line and avoid pytest node selectors.
        if not path.isprintable() or "`" in path or "::" in path:
            continue
        file = repo / path
        if file.is_file() and not file.is_symlink():
            candidates.append(path)
    return candidates


def run_guard(
    repo: Path,
    base: str = "HEAD",
    *,
    depth: int = DEFAULT_DEPTH,
    build: bool = True,
) -> GuardReport:
    """Report the tests and notes that the working tree's changes since ``base`` touch."""

    repo = repo.resolve()
    commit = resolve_commit(repo, base)
    snapshot = cached_snapshot(repo, commit)
    if snapshot is None:
        if not build:
            raise SnapshotError(f"no graph for {commit[:12]} yet")
        snapshot = build_snapshot(repo, commit)
    diff, untracked = working_tree_diff(repo, commit)
    changed_test_files = _changed_test_files(repo, commit, untracked)
    changed, added = base_changed_lines(diff)
    graph = ImpactGraph(snapshot.load_graph(), snapshot.source)
    impact = graph.impact(
        changed,
        depth=depth,
        new_files=sorted({*added, *untracked}),
        rewritten_lines=base_rewritten_lines(diff),
    )
    report = GuardReport(
        repository=str(repo),
        base=base,
        base_commit=commit,
        impact=impact,
        diff_sha256=change_digest(diff, untracked),
        tracked_diff_sha256=hashlib.sha256(
            diff.encode("utf-8", "surrogateescape")
        ).hexdigest(),
        graph_seconds=snapshot.seconds,
        changed_test_files=changed_test_files,
    )
    notes, report.note_errors = load_notes(repo)
    touched = {c.symbol for c in impact.changed}
    near = touched | {
        caller for callers in impact.direct_callers.values() for caller in callers
    }
    for note in notes:
        matched = [a.symbol for a in note.anchors if a.symbol in near]
        if matched:
            report.notes_on_change.append((note, matched))
        states = [s for s in anchor_states(repo, note) if s.state != "current"]
        if states:
            report.stale_notes.append((note, states))
    return report


def _hop_label(symbol: str) -> str:
    qualified = symbol.split(":", 1)[-1]
    return ".".join(qualified.split(".")[-2:]) if "." in qualified else qualified


def describe_path(test) -> str:
    """``test_x (tests/a.py:12) -> helper (src/b.py:40) -> changed``."""

    parts = []
    for hop in test.path:
        label = _hop_label(hop.symbol)
        if hop.call_line is not None and hop.file:
            label += f" ({hop.file}:{hop.call_line})"
        parts.append(label)
    return " -> ".join(parts)


def changed_tests_label(report: GuardReport) -> str:
    count = len(report.changed_test_files)
    extra = max(0, count - CHANGED_TEST_FILES)
    return (
        "Run the Python test files added or modified with this change. "
        "The base graph cannot see new tests."
        + (f" The command omits {extra} more files listed in --json." if extra else "")
    )


def render_text(report: GuardReport, *, shown: int = SHOWN_TESTS) -> str:
    impact = report.impact
    lines = [f"CodeNib guard: changes since {report.base_commit[:12]} ({report.base})"]
    if not impact.changed:
        lines.append("No changed definitions.")
    else:
        lines.append(f"Changed code ({len(impact.changed)}):")
        lines.extend(f"  {c.symbol}" for c in impact.changed)
    if impact.new_files:
        lines.append(f"New files, not in the graph: {', '.join(impact.new_files[:8])}")
    if report.changed_test_files:
        lines.extend(
            ["", changed_tests_label(report), f"  {report.changed_tests_command()}"]
        )
    if impact.changed:
        lines.append("")
        lines.append(
            f"Tests at risk: {len(impact.tests)} of {impact.total_tests:,}, "
            f"within {impact.depth} calls of the change"
        )
        edited = set(impact.edited_tests)
        if edited:
            lines.append(
                f"Edited by this change ({len(edited)}). Check the original assertions "
                "on the base and current implementations."
            )
            lines.extend(f"  {test_id}" for test_id in impact.edited_tests[:shown])
            if len(edited) > shown:
                lines.append(f"  ... and {len(edited) - shown} more (--json lists all)")
            if report.original_tests_command():
                lines.append(f"  {report.original_tests_command()}")
            lines.append("Other tests at risk:")
        others = [t for t in impact.tests if t.test_id not in edited]
        for test in others[:shown]:
            lines.append(f"  {test.test_id}")
            lines.append(f"      {describe_path(test)}")
        if len(others) > shown:
            lines.append(f"  ... and {len(others) - shown} more (--json lists all)")
        command = " && ".join(report.test_commands(remaining_only=True))
        if command:
            lines.append(
                "Run additional tests" if report.changed_test_files else "Run them:"
            )
            lines.append(f"  {command}")
    if report.notes_on_change:
        lines.append("")
        lines.append(f"Notes on this code ({len(report.notes_on_change)}):")
        for note, _ in report.notes_on_change:
            lines.append(f"  [{note.kind}] {note.title}  ({note.path})")
    if report.stale_notes:
        lines.append("")
        lines.append(f"Notes that may be out of date ({len(report.stale_notes)}):")
        for note, states in report.stale_notes:
            what = ", ".join(f"{_hop_label(s.anchor.symbol)} {s.state}" for s in states)
            lines.append(f"  [{note.kind}] {note.title}  ({note.path}; {what})")
        lines.append("  After checking one, run `codenib guard note confirm <file>`.")
    for error in report.note_errors:
        lines.append(f"Unreadable note: {error}")
    if impact.changed:
        lines.append("")
        lines.append(NOT_SEEN)
    return "\n".join(lines)


def render_for_agent(report: GuardReport, *, shown: int = SHOWN_TESTS) -> str:
    """The report as factual context for a coding agent that is about to stop."""

    impact = report.impact
    lines = [
        "CodeNib guard compared this session's changes with the code graph of "
        f"commit {report.base_commit[:12]}."
    ]
    edited = impact.edited_tests
    others = [t for t in impact.tests if t.test_id not in set(edited)]
    if report.changed_test_files:
        lines.extend([changed_tests_label(report), report.changed_tests_command()])
    if edited:
        lines.append(
            f"{len(impact.tests)} tests reach the changed code within "
            f"{impact.depth} calls. {len(edited)} of them existed at commit "
            f"{report.base_commit[:12]} and were edited by this change. "
            "Check whether their original assertions still hold."
        )
        lines.extend(f"- {test_id}" for test_id in edited[:shown])
        if len(edited) > shown:
            lines.append(f"- and {len(edited) - shown} more")
        if report.original_tests_command():
            lines.append(
                "Run the base tests on both Python implementations in private copies:\n"
                f"{report.original_tests_command()}"
            )
        lines.append(
            "Check that the same tests ran and passed on the base. If an original "
            "assertion fails only on current code, check whether the task requires "
            "that change in behaviour."
        )
        if others:
            lines.append(
                f"The other {len(others)} test{'s' if len(others) != 1 else ''}, "
                "each with the call path from the test to the change:"
            )
    elif others:
        lines.append(
            f"{len(impact.tests)} tests reach the changed code within {impact.depth} "
            "calls. Each line shows the call path from the test to the change:"
        )
    if others:
        for test in others[:shown]:
            lines.append(f"- {test.test_id}: {describe_path(test)}")
        if len(others) > shown:
            lines.append(f"- and {len(others) - shown} more")
        command = " && ".join(report.test_commands(remaining_only=True))
        if command:
            if report.changed_test_files:
                lines.extend(["Run additional tests", command])
            else:
                lines.append(f"Command that runs them: {command}")
    if impact.tests:
        lines.append(
            "If the project uses another test runner, the same tests can be run with "
            "its own test runner. A failure that the change caused needs a fix "
            "before the work is done."
        )
    if report.notes_on_change:
        lines.append("Recorded notes about the changed code:")
        for note, _ in report.notes_on_change:
            lines.append(f"- [{note.kind}] {note.text.strip()} ({note.path})")
    if report.stale_notes:
        lines.append(
            "Notes whose code has changed and may now be wrong; update the note "
            "if it no longer holds:"
        )
        for note, states in report.stale_notes:
            what = ", ".join(f"{s.anchor.symbol} {s.state}" for s in states)
            lines.append(f"- [{note.kind}] {note.title} ({note.path}; {what})")
    return "\n".join(lines)
