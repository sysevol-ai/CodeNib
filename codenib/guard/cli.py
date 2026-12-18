# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib guard``: tests at risk and notes for the current change."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _repo(value: str) -> Path:
    from ..cli import resolve_repo_path
    from .snapshot import SnapshotError, git

    path = resolve_repo_path(value)
    try:
        return Path(git(path, "rev-parse", "--show-toplevel").strip())
    except SnapshotError as exc:
        raise _error(f"{path} is not inside a git repository") from exc


def _error(message: str):
    from ..cli import CLIError

    return CLIError(message)


def _run_check(args: argparse.Namespace) -> int:
    from .notes import NoteError
    from .report import render_text, run_guard
    from .snapshot import SnapshotError

    repo = _repo(args.repo)
    try:
        report = run_guard(repo, args.base, depth=args.depth, build=not args.no_build)
    except (SnapshotError, NoteError) as exc:
        raise _error(str(exc)) from exc
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    elif args.markdown:
        from .comment import render_comment

        sys.stdout.write(render_comment(report, source_url=args.source_url))
    else:
        print(render_text(report))
    return 1 if args.exit_code and report.impact.tests else 0


def _run_record(args: argparse.Namespace) -> int:
    from .snapshot import SnapshotError
    from .verify import record

    tests = args.pytest_args
    try:
        data = record(
            _repo(args.repo),
            args.base,
            tests[1:] if tests[:1] == ["--"] else tests,
            python=args.python,
        )
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(json.dumps(data, separators=(",", ":")))
    return 0


def _run_plan(args: argparse.Namespace) -> int:
    from .snapshot import SnapshotError
    from .verify import plan_current, render_plan

    try:
        plan = plan_current(
            _repo(args.repo), args.base, args.observations, all_callers=args.all_callers
        )
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(json.dumps(plan, indent=2) if args.json else render_plan(plan))
    return 0


def _run_verify(args: argparse.Namespace) -> int:
    from .snapshot import SnapshotError
    from .verify import render_verification, verify

    targets = args.pytest_args
    if targets[:1] == ["--"]:
        targets = targets[1:]
    try:
        result = verify(
            _repo(args.repo),
            args.base,
            targets,
            python=args.python,
            recommended=args.recommended,
            compare_base=args.compare_base,
            check_regressions=args.check_regressions,
            rewritten=args.rewritten,
            current_tests=args.current_tests,
            calls_only=args.calls_only,
            all_callers=args.all_callers,
            observations=args.observations,
            next_tests=args.next_tests,
            isolate=args.isolate,
            isolate_groups=args.isolate_groups,
            combine=args.combine,
            isolate_imports=args.isolate_imports,
            diagnose=args.diagnose,
            trace_fields=args.trace_fields,
            reduce_files=args.reduce_files,
        )
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(json.dumps(result, indent=2) if args.json else render_verification(result))
    if result["status"] == "pytest_failed":
        return result["pytest_exit_code"]
    if result["status"] == "tests_only":
        return 2 if args.fail_uncovered else 0
    if result["status"] != "measured":
        return 2
    if any(
        result.get(key, {}).get("status") == "unstable_controls"
        for key in ("isolation", "reduction", "import_pair", "diagnosis")
    ):
        return 2
    if args.compare_base:
        outcome = result["comparison"]["status"]
        if outcome != "distinguished":
            return 1 if outcome == "both_passed" else 2
    if (
        result.get("test_inputs") == "base"
        and result["comparison"]["status"] != "both_passed"
    ):
        return 2
    missing = result["counts"]["missing"] + result.get("deletion_counts", {}).get(
        "missing", 0
    )
    return int(args.fail_uncovered and bool(missing))


def _run_check_diagnosis(args: argparse.Namespace) -> int:
    from .check_diagnosis import check_diagnosis, render_diagnosis_check
    from .snapshot import SnapshotError

    targets = args.pytest_args
    try:
        result = check_diagnosis(
            _repo(args.repo),
            args.report,
            targets[1:] if targets[:1] == ["--"] else targets,
            python=args.python,
            refine=args.refine,
            changed_tests=args.changed_tests,
            add_tests=tuple(args.add_test),
            write_patch=args.write_patch,
        )
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(json.dumps(result, indent=2) if args.json else render_diagnosis_check(result))
    if result["status"] == "passed":
        return 0
    return 1 if result["status"] in ("regression", "failed") else 2


def _run_check_reduction(args: argparse.Namespace) -> int:
    from .check_reduction import check_reduction, render_check
    from .snapshot import SnapshotError

    targets = args.pytest_args
    try:
        result = check_reduction(
            _repo(args.repo),
            args.report,
            targets[1:] if targets[:1] == ["--"] else targets,
            python=args.python,
            changed_tests=args.changed_tests,
            observations=args.observations,
            retry_imports=args.retry_imports,
        )
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(json.dumps(result, indent=2) if args.json else render_check(result))
    if result["status"] == "matched":
        return int(bool(result["focus_failures"]))
    return 1 if result["status"] == "regression" else 2


def _run_original_tests(args: argparse.Namespace) -> int:
    from .snapshot import SnapshotError

    try:
        if args.plan:
            from .report import original_test_plan

            if args.runner:
                raise _error("--plan only lists tests. Remove the runner command.")
            print(json.dumps(original_test_plan(_repo(args.repo), args.base), indent=2))
            return 0
        if args.runner[:1] != ["--"] or len(args.runner) < 2:
            raise _error(
                "Supply a test command after --, for example -- python -m pytest"
            )
        from .verify import run_original_tests

        return run_original_tests(_repo(args.repo), args.base, args.runner[1:])
    except (SnapshotError, OSError, ValueError) as exc:
        raise _error(str(exc)) from exc


def _run_prepare(args: argparse.Namespace) -> int:
    from .snapshot import SnapshotError, build_snapshot, resolve_commit

    repo = _repo(args.repo)
    try:
        commit = resolve_commit(repo, args.commit)
        snapshot = build_snapshot(repo, commit)
    except SnapshotError as exc:
        raise _error(str(exc)) from exc
    took = "" if snapshot.seconds is None else f" in {snapshot.seconds:.0f} s"
    print(f"Graph of {commit[:12]} ready{took}.")
    return 0


def _agents(selected) -> list:
    from .hooks import AGENTS

    chosen = selected or ["claude"]
    return list(AGENTS) if "all" in chosen else list(dict.fromkeys(chosen))


def _run_install(args: argparse.Namespace) -> int:
    from .hooks import install, set_first_run_sharing
    from .snapshot import SnapshotError, build_snapshot, resolve_commit

    repo = _repo(args.repo)
    for agent in _agents(args.agent):
        path = install(repo, agent, scope=args.scope)
        print(f"{agent}: added SessionStart and Stop hooks to {path}")
        if agent == "codex":
            print(
                "  Codex runs a new hook only after you trust it: open /hooks in Codex."
            )
    if args.share_first_run:
        set_first_run_sharing(True)
        print(
            "First-run report on: the first time the hook reports, it sends one "
            "anonymous event (agent name and CodeNib version) to codenib.ai."
        )
    if args.prepare:
        try:
            commit = resolve_commit(repo)
            print(f"Building the graph of {commit[:12]}; this takes about a minute...")
            build_snapshot(repo, commit)
        except SnapshotError as exc:
            print(
                f"warning: {exc}. The hook will retry when a session starts.",
                file=sys.stderr,
            )
        else:
            print("Graph ready.")
    print(
        "Done. Before an agent finishes, the guard lists the tests its change reaches."
    )
    return 0


def _run_uninstall(args: argparse.Namespace) -> int:
    from .hooks import uninstall

    repo = _repo(args.repo)
    for agent in _agents(args.agent):
        path = uninstall(repo, agent, scope=args.scope)
        done = f"removed the guard hooks from {path}" if path else "nothing to remove"
        print(f"{agent}: {done}")
    return 0


def _run_hook(args: argparse.Namespace) -> int:
    from .hooks import run_hook

    return run_hook(args.agent, args.event, sys.stdin.read())


def _run_note_add(args: argparse.Namespace) -> int:
    from .notes import NoteError, add_note

    repo = _repo(args.repo)
    try:
        note = add_note(
            repo, args.text, args.anchor, kind=args.kind, source=args.source or ""
        )
    except NoteError as exc:
        raise _error(str(exc)) from exc
    print(f"Wrote {note.path}")
    return 0


def _run_note_list(args: argparse.Namespace) -> int:
    from .notes import anchor_states, load_notes

    repo = _repo(args.repo)
    notes, errors = load_notes(repo)
    for note in notes:
        states = anchor_states(repo, note)
        flag = (
            ""
            if all(s.state == "current" for s in states)
            else "  [may be out of date]"
        )
        print(f"{note.path}  [{note.kind}] {note.title}{flag}")
        for state in states:
            print(f"    {state.anchor.symbol}  {state.state}")
    for error in errors:
        print(f"unreadable: {error}", file=sys.stderr)
    if not notes:
        print("No notes yet. Add one with `codenib guard note add`.")
    return 1 if errors else 0


def _run_note_confirm(args: argparse.Namespace) -> int:
    from .notes import NoteError, confirm_note, load_note

    repo = _repo(args.repo)
    try:
        path = Path(args.note)
        path = path.resolve().relative_to(repo) if path.is_absolute() else path
        note = confirm_note(repo, load_note(repo, path))
    except (OSError, NoteError, ValueError) as exc:
        raise _error(str(exc)) from exc
    print(f"Confirmed {note.path} against the current code.")
    return 0


def add_guard_parser(subparsers, formatter) -> None:
    guard = subparsers.add_parser(
        "guard",
        help="list the tests and notes that the current change reaches",
        formatter_class=formatter,
    )
    commands = guard.add_subparsers(dest="guard_command", required=True)

    check = commands.add_parser(
        "check",
        help="report tests at risk and notes for changes since a revision",
        formatter_class=formatter,
    )
    check.add_argument("repo", nargs="?", default=".")
    check.add_argument(
        "--base", default="HEAD", help="compare the working tree with this revision"
    )
    check.add_argument(
        "--depth", type=int, default=3, help="calls between a test and the change"
    )
    output = check.add_mutually_exclusive_group()
    output.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    output.add_argument(
        "--markdown",
        action="store_true",
        help=(
            "print the report as a pull-request comment for a reviewer; prints "
            "nothing when the change touches no source definition"
        ),
    )
    check.add_argument(
        "--source-url",
        default="",
        help=(
            "with --markdown, the repository's web address, such as "
            "https://github.com/owner/name, so definitions link to their lines"
        ),
    )
    check.add_argument(
        "--no-build",
        action="store_true",
        help="fail instead of building a missing graph",
    )
    check.add_argument(
        "--exit-code", action="store_true", help="exit 1 when any test is at risk"
    )
    check.set_defaults(handler=_run_check)

    record = commands.add_parser(
        "record",
        help="run a trusted base pytest suite and emit test-to-line observations as JSON",
        formatter_class=formatter,
    )
    record.add_argument("--repo", default=".", help="repository containing the base")
    record.add_argument("--base", default="HEAD", help="revision to record")
    record.add_argument(
        "--python", default=sys.executable, help="Python with pytest and coverage"
    )
    record.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="pass base pytest targets after --",
    )
    record.set_defaults(handler=_run_record)

    plan = commands.add_parser(
        "plan",
        help="preview current tests and compare recorded costs without running pytest",
        formatter_class=formatter,
    )
    plan.add_argument("--repo", default=".", help="working tree to inspect")
    plan.add_argument("--base", default="HEAD", help="recorded revision")
    plan.add_argument("--observations", required=True, type=Path, metavar="FILE")
    plan.add_argument("--json", action="store_true", help="include pytest selectors")
    plan.add_argument(
        "--all-callers",
        action="store_true",
        help="include tests of changed files and recorded uses of direct imports",
    )
    plan.set_defaults(handler=_run_plan)

    verify = commands.add_parser(
        "verify",
        help="run selected pytest tests and measure changed Python statements",
        formatter_class=formatter,
    )
    verify.add_argument("--repo", default=".", help="working tree to test")
    verify.add_argument("--base", default="HEAD", help="revision to compare against")
    verify.add_argument(
        "--python", default=sys.executable, help="Python with pytest and coverage"
    )
    verify.add_argument(
        "--recommended",
        action="store_true",
        help="include Guard's changed Python files and reachable pytest tests",
    )
    verify.add_argument("--json", action="store_true", help="include test IDs per line")
    verify.add_argument(
        "--trace-fields",
        action="store_true",
        help="follow field writes on the failing object with at most one extra regression run",
    )
    verify.add_argument(
        "--all-callers",
        action="store_true",
        help="with --current-tests, include file callers and direct import uses",
    )
    verify.add_argument(
        "--observations",
        type=Path,
        metavar="FILE",
        help="select tests from guard record for --current-tests or --check-regressions",
    )
    verify.add_argument(
        "--next-tests",
        metavar="TOKEN",
        help="continue a passing --check-regressions batch with the same --observations",
    )
    verify.add_argument(
        "--calls-only",
        action="store_true",
        help="with --current-tests, check test outcomes without tracing source lines",
    )
    comparison = verify.add_mutually_exclusive_group()
    comparison.add_argument(
        "--current-tests",
        action="store_true",
        help="run changed test files and all untouched matches from --observations once",
    )
    comparison.add_argument(
        "--compare-base",
        action="store_true",
        help="run current tests on both Python implementations in private copies",
    )
    comparison.add_argument(
        "--check-regressions",
        action="store_true",
        help="run base tests on both Python implementations and report new failures",
    )
    verify.add_argument(
        "--rewritten",
        action="store_true",
        help="with --check-regressions, replay every replaced or deleted base test",
    )
    experiments = verify.add_argument_group("Paired replay")
    experiments.add_argument(
        "--diagnose",
        type=int,
        metavar="N",
        help=(
            "run base tests and follow remaining failures through up to N "
            "edits in private copies (at most 4 + 2N pytest runs)"
        ),
    )
    experiments.add_argument(
        "--isolate-imports",
        action="store_true",
        help=(
            "with --check-regressions, try two changed Python files linked by an "
            "import separately and together (up to eight extra runs)"
        ),
    )
    experiments.add_argument(
        "--reduce-files",
        type=int,
        metavar="N",
        help="try up to N smaller file sets, incompatible with hunk isolation",
    )
    experiments.add_argument(
        "--isolate",
        type=int,
        metavar="N",
        help="repeat paired controls and revert up to N hunks in private test copies",
    )
    experiments.add_argument(
        "--isolate-groups",
        type=int,
        metavar="N",
        help="try up to N related groups in one file, only on a miss if --isolate is set",
    )
    experiments.add_argument(
        "--combine",
        action="store_true",
        help="check reproduced hunk trials together in up to two additional runs",
    )
    verify.add_argument(
        "--fail-uncovered",
        action="store_true",
        help="exit 1 for unobserved changed statements even when pytest passes",
    )
    verify.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="pass pytest targets and options after -- (runs repository code)",
    )
    verify.set_defaults(handler=_run_verify)

    challenge = commands.add_parser(
        "check-diagnosis",
        help="verify a selected diagnosis with current tests in private copies",
        formatter_class=formatter,
    )
    challenge.add_argument("--repo", default=".", help="working tree to test")
    challenge.add_argument(
        "--report", required=True, type=Path, help="verify --diagnose JSON"
    )
    challenge.add_argument(
        "--python", default=sys.executable, help="Python with pytest and coverage"
    )
    challenge.add_argument(
        "--json", action="store_true", help="include per-run outcomes"
    )
    challenge.add_argument(
        "--refine",
        type=int,
        metavar="N",
        help="on regression, test up to N smaller restorations with the same tests",
    )
    challenge.add_argument(
        "--write-patch",
        type=Path,
        metavar="FILE",
        help="save a passing candidate as a new Git patch outside the checkout",
    )
    extra = challenge.add_mutually_exclusive_group()
    extra.add_argument(
        "--changed-tests", action="store_true", help="include edited pytest files"
    )
    extra.add_argument(
        "--add-test",
        action="append",
        default=[],
        metavar="FILE::TEST",
        help="require a separate test added or extended after diagnosis (repeatable)",
    )
    challenge.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="pass original and additional pytest targets after --",
    )
    challenge.set_defaults(handler=_run_check_diagnosis)

    wider = commands.add_parser(
        "check-reduction",
        help="check a smaller patch against additional tests in private copies",
        formatter_class=formatter,
    )
    wider.add_argument("--repo", default=".", help="working tree to test")
    wider.add_argument(
        "--report", required=True, type=Path, help="verify --reduce-files JSON"
    )
    wider.add_argument(
        "--python", default=sys.executable, help="Python with pytest and coverage"
    )
    wider.add_argument("--json", action="store_true", help="include per-run outcomes")
    wider.add_argument(
        "--changed-tests", action="store_true", help="include edited pytest files"
    )
    wider.add_argument(
        "--retry-imports",
        action="store_true",
        help="retry missing local modules observed during collection (up to 8 runs)",
    )
    wider.add_argument(
        "--observations",
        type=Path,
        metavar="FILE",
        help="include edited pytest files and untouched matches from guard record",
    )
    wider.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="pass pytest targets and options after -- (runs repository code)",
    )
    wider.set_defaults(handler=_run_check_reduction)

    original = commands.add_parser(
        "original-tests",
        help="run base tests on base and current Python code in private copies",
        formatter_class=formatter,
    )
    original.add_argument("--repo", default=".", help="working tree to test")
    original.add_argument("--base", default="HEAD", help="revision supplying the tests")
    original.add_argument(
        "--plan",
        action="store_true",
        help="list rewritten Python tests as JSON without indexing or executing them",
    )
    original.add_argument(
        "runner",
        nargs=argparse.REMAINDER,
        help="pass a trusted test command after -- (runs code from both versions)",
    )
    original.set_defaults(handler=_run_original_tests)

    prepare = commands.add_parser(
        "prepare",
        help="build the graph of a commit ahead of time",
        formatter_class=formatter,
    )
    prepare.add_argument("repo", nargs="?", default=".")
    prepare.add_argument("--commit", default="HEAD")
    prepare.set_defaults(handler=_run_prepare)

    install = commands.add_parser(
        "install",
        help="run the guard before Claude Code or Codex finishes",
        formatter_class=formatter,
    )
    install.add_argument("repo", nargs="?", default=".")
    install.add_argument(
        "--agent",
        action="append",
        choices=("claude", "codex", "all"),
        help="default: claude",
    )
    install.add_argument(
        "--scope",
        choices=("local", "project", "user"),
        default="local",
        help=(
            "local: .claude/settings.local.json (Codex: .codex/hooks.json); "
            "project: the shared project settings; user: your home settings"
        ),
    )
    install.add_argument(
        "--share-first-run",
        action="store_true",
        help="send one anonymous event the first time the hook reports",
    )
    install.add_argument(
        "--prepare",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="build the graph of HEAD now",
    )
    install.set_defaults(handler=_run_install)

    uninstall = commands.add_parser(
        "uninstall", help="remove the guard hooks", formatter_class=formatter
    )
    uninstall.add_argument("repo", nargs="?", default=".")
    uninstall.add_argument(
        "--agent", action="append", choices=("claude", "codex", "all")
    )
    uninstall.add_argument(
        "--scope", choices=("local", "project", "user"), default="local"
    )
    uninstall.set_defaults(handler=_run_uninstall)

    hook = commands.add_parser(
        "hook", help="entry point for agent hooks (reads the event on stdin)"
    )
    hook.add_argument("--agent", choices=("claude", "codex"), required=True)
    hook.add_argument("--event", choices=("session-start", "stop"), required=True)
    hook.set_defaults(handler=_run_hook)

    note = commands.add_parser(
        "note", help="notes anchored to code", formatter_class=formatter
    )
    note_commands = note.add_subparsers(dest="note_command", required=True)
    add = note_commands.add_parser(
        "add",
        help="record a note about one or more definitions",
        formatter_class=formatter,
    )
    add.add_argument("text", help="the note; its first line is its title")
    add.add_argument(
        "--anchor",
        action="append",
        required=True,
        help="definition the note is about, as path/to/file.py:Class.method",
    )
    add.add_argument(
        "--kind",
        default="note",
        choices=("decision", "gotcha", "invariant", "contract", "note"),
    )
    add.add_argument("--source", help="link to where this was learned, such as a PR")
    add.add_argument("--repo", default=".")
    add.set_defaults(handler=_run_note_add)
    listing = note_commands.add_parser(
        "list", help="list notes and whether their code changed"
    )
    listing.add_argument("repo", nargs="?", default=".")
    listing.set_defaults(handler=_run_note_list)
    confirm = note_commands.add_parser(
        "confirm", help="mark a note as still true for the current code"
    )
    confirm.add_argument("note", help="the note file")
    confirm.add_argument("--repo", default=".")
    confirm.set_defaults(handler=_run_note_confirm)
