# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run only in the project's Python, as a child of an explicit guard verify.

The project interpreter need not have CodeNib installed. All coverage data
lives in this process. No previous test run can contribute a hit.
"""

from __future__ import annotations

import ast
import json
import sys
import tokenize
from collections import Counter, defaultdict
from contextlib import contextmanager
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType


def _statement_starts(path: str) -> dict[int, int]:
    """Map physical lines to the start of a multi-line Python statement."""
    starts = {}
    first = None
    with tokenize.open(path) as source:
        for token in tokenize.generate_tokens(source.readline):
            if token.type == tokenize.NEWLINE:
                if first is not None and first != token.end[0]:
                    for line in range(first, token.end[0] + 1):
                        starts[line] = first
                first = None
            elif (
                first is None
                and token.string.strip()
                and token.type != tokenize.COMMENT
            ):
                first = token.start[0]
    return starts


def _excerpt(node: ast.AST) -> str:
    try:
        text = " ".join(ast.unparse(node).splitlines())
    except RecursionError:
        return "<see source>"
    return text if len(text) <= 120 else text[:117] + "..."


def _arm_action(body, changed, condition_changed):
    """Choose the same outcome before and after a test starts exercising it."""
    first = None
    for stmt in body:
        is_exit = isinstance(stmt, (ast.Return, ast.Raise))
        if not is_exit and not isinstance(
            stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)
        ):
            break
        if stmt.lineno in changed or condition_changed:
            if is_exit:
                return stmt
            first = first or stmt
        if is_exit:
            break
    return first


def _branch_evidence(path, changed, unexecuted, hits, called):
    """Find an unobserved arm of an if whose condition a test reached.

    Both the condition and the first statement need distinct line events.
    Only suggest a direct statement in the arm. A nested function or a
    second decision may need a different input to run its body.
    """
    if not changed or not called:
        return [], {}
    tree = ast.parse(Path(path).read_bytes(), filename=path)
    gaps = []
    branch_tests = {}
    stack = [(tree, ())]
    while stack:
        node, scope = stack.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = (*scope, node.name)
        stack.extend((child, scope) for child in ast.iter_child_nodes(node))
        if not isinstance(node, ast.If) or isinstance(node.test, ast.Constant):
            continue
        tests = called.intersection(hits.get(node.lineno, ()))
        if not tests:
            continue
        for arm, body in (("if", node.body), ("else", node.orelse)):
            if not body or body[0].lineno == node.lineno:
                continue
            action = _arm_action(body, changed, node.lineno in changed)
            if action is None:
                continue
            # An edited condition can change which unchanged code runs.
            # Keep the witness for that code separate from diff coverage.
            if action.lineno not in changed and action.lineno not in unexecuted:
                observed = tests.intersection(hits.get(action.lineno, ()))
                if observed:
                    branch_tests[action.lineno] = sorted(observed)
            if body[0].lineno not in unexecuted or action.lineno not in unexecuted:
                continue
            gaps.append(
                {
                    "function": ".".join(scope) or "<module>",
                    "condition_line": node.lineno,
                    "condition": _excerpt(node.test),
                    "arm": arm,
                    "line": action.lineno,
                    "statement": _excerpt(action),
                    "example_test": min(tests, key=lambda name: (len(name), name)),
                    "test_count": len(tests),
                }
            )
    return sorted(gaps, key=lambda gap: gap["line"]), branch_tests


class _Comparison:
    """Retain phase and location information only for paired executions."""

    def __init__(self):
        self.selection = []
        self.calls = []
        self.passed = []
        self.file_tests = {}
        self.changed_tests = {}
        self.hunk_tests = {}
        self.failed = []
        self.assertions = {}
        self.assertion_reads = {}
        self.collection_errors = []
        self.fixture_errors = []
        self.call_errors = {}
        self.error_frames = {}
        self.changed_error_lines = {}
        self.exit_sites = {}
        self.return_sites = {}

    def pytest_collection_finish(self, session):
        import pytest

        root = Path.cwd()
        for item in session.items:
            path = Path(item.path).resolve()
            if not path.is_relative_to(root):
                raise pytest.UsageError("Use test targets relative to the repository.")
            self.selection.append((item.nodeid, str(path.relative_to(root))))

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors.append(report.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.failed.append(report.nodeid)
            if report.when != "call":
                self.fixture_errors.append(report.nodeid)
        if (
            report.when == "call"
            and not report.skipped
            and not hasattr(report, "wasxfail")
        ):
            self.calls.append(report.nodeid)
            if report.passed:
                self.passed.append(report.nodeid)

    def pytest_runtest_makereport(self, item, call):
        error = call.excinfo
        if call.when != "call" or error is None:
            return
        if (
            error.errisinstance(AssertionError)
            and Path(error.traceback[-1].path).resolve() == Path(item.path).resolve()
        ):
            self.assertions[item.nodeid] = error.traceback[-1].lineno + 1
        else:
            self.call_errors[item.nodeid] = error.typename
            # Keep locations only. A helper may raise several frames below
            # the changed call site. Never record arguments or exception text.
            root = Path.cwd()
            frames = []
            for entry in error.traceback:
                path = Path(entry.path).resolve()
                if path.is_relative_to(root):
                    frames.append((str(path.relative_to(root)), entry.lineno + 1))
            self.error_frames[item.nodeid] = frames


@contextmanager
def _watch_result(item, site, paths, comparison):
    """Record a single direct call's exit location, never its arguments or value."""
    if sys.getprofile() is not None:
        yield
        return
    source = str(Path(item.path).resolve())
    files = {path: name for name, path in paths.items()}
    observed = []

    def observe(frame, event, _value):
        if event != "return" or len(observed) > 1:
            return
        code = frame.f_code
        if code.co_name != site["name"] or code.co_filename not in files:
            return
        caller = frame.f_back
        if (
            caller is not None
            and caller.f_code.co_filename == source
            and caller.f_lineno == site["call_line"]
        ):
            observed.append((files[code.co_filename], frame.f_lineno))

    sys.setprofile(observe)
    try:
        yield
    finally:
        if sys.getprofile() is observe:
            sys.setprofile(None)
            if len(observed) == 1:
                comparison.return_sites[item.nodeid] = observed[0]


@contextmanager
def _watch_exits(item, trace, paths, comparison):
    """Observe base returns from the failing test site, without recording values."""
    source = Path(item.path).resolve()
    target = str(source.relative_to(Path.cwd()))
    sites = [line for name, line in trace if name == target]
    files = {paths[name]: name for name, _ in trace if name in paths}
    if not sites or not files or sys.getprofile() is not None:
        yield
        return
    test_path = str(source)
    observed = defaultdict(dict)

    def observe(frame, event, _value):
        if event != "return" or frame.f_code.co_filename not in files:
            return
        # Match the complete stack within the test file (including helpers).
        caller = frame.f_back
        lines = []
        while caller is not None:
            if caller.f_code.co_filename == test_path:
                lines.append(caller.f_lineno)
            caller = caller.f_back
        if lines[::-1] == sites:
            entries = observed[files[frame.f_code.co_filename]]
            start = frame.f_code.co_firstlineno
            # Multiple calls at one site cannot identify the failing invocation.
            entries[start] = frame.f_lineno if start not in entries else None

    sys.setprofile(observe)
    try:
        yield
    finally:
        if sys.getprofile() is observe:
            sys.setprofile(None)
            comparison.exit_sites[item.nodeid] = {"lines": sites, "exits": observed}


def _frame_hits(data, paths, frames):
    """Only return call-phase lines for errors in the requested source files."""
    wanted = defaultdict(dict)
    for test, trace in frames.items():
        for name, _ in trace:
            if name in paths:
                wanted[name]["call|" + test] = test
    hits = {}
    for name, contexts in wanted.items():
        lines = defaultdict(list)
        for line, ids in data.contexts_by_lineno(paths[name]).items():
            for key in contexts.keys() & set(ids):
                lines[contexts[key]].append(line)
        hits[name] = lines
    return hits


def _loaded_modules(sources):
    """Only resolve modules with matching spec and file in the observed tree."""
    for name, module in tuple(sys.modules.items()):
        if type(module) is not ModuleType:
            continue
        spec = vars(module).get("__spec__")
        if (
            isinstance(spec, ModuleSpec)
            and spec.name == name
            and isinstance(spec.origin, str)
            and spec.origin in sources
            and vars(module).get("__file__") == spec.origin
        ):
            yield name, sources[spec.origin]


class _PairComparison(_Comparison):
    """Include imports inside test calls. Keep exception text out of the report."""

    __slots__ = ("_sources",)

    def __init__(self, counterpart):
        super().__init__()
        self._sources = {path: name for name, path in counterpart.items()}
        self.missing = {}

    def pytest_sessionfinish(self):
        self.modules = dict(_loaded_modules(self._sources))

    def pytest_runtest_makereport(self, item, call):
        super().pytest_runtest_makereport(item, call)
        if call.when == "call" and call.excinfo is not None:
            error = call.excinfo.value
            if isinstance(error, ModuleNotFoundError) and isinstance(error.name, str):
                self.missing[item.nodeid] = error.name


class _ImportComparison(_Comparison):
    """Observe collection without importing anything requested by an exception."""

    __slots__ = ("_sources",)

    def __init__(self, counterpart):
        super().__init__()
        self.modules = {}
        self.missing = {}
        self._sources = {path: name for name, path in counterpart.items()}

    def pytest_collection_finish(self, session):
        super().pytest_collection_finish(session)
        sources = self._sources
        self.modules = dict(_loaded_modules(sources))

    def pytest_exception_interact(self, call, report):
        if report.when != "collect" or not report.failed or not call.excinfo:
            return
        # pytest wraps import errors in CollectError. Avoid parsing tracebacks
        # or retaining exception messages, which may contain private values.
        error = call.excinfo.value
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            if isinstance(error, ModuleNotFoundError):
                if isinstance(error.name, str):
                    self.missing[report.nodeid] = error.name
                break
            error = error.__cause__ or error.__context__


def _record(data, run):
    """Invert call-phase hits, storing a pytest node ID only once per run."""
    root = Path.cwd()
    counts = Counter(node for node, _ in run.selection)
    passed = set(run.passed) - set(run.failed)
    tests = sorted(
        node
        for node, name in run.selection
        if node in passed
        and counts[node] == 1
        and node.startswith(Path(name).as_posix() + "::")
        and name.endswith(".py")
    )
    ids = {"call|" + test: i for i, test in enumerate(tests)}
    inputs = {Path(name) for _, name in run.selection}
    files = {}
    for source in sorted(data.measured_files()):
        path = Path(source)
        if path.suffix != ".py" or not path.is_relative_to(root):
            continue
        name = path.relative_to(root)
        if name in inputs or not path.is_file():
            continue
        lines = {}
        for line, contexts in data.contexts_by_lineno(source).items():
            hits = sorted(ids[c] for c in contexts if c in ids)
            if hits:
                lines[line] = hits
        if lines:
            files[name.as_posix()] = lines
    return {"tests": tests, "files": files}


def main() -> int:
    try:
        import coverage
        import pytest
    except ImportError as exc:
        print(
            f"{exc}. Install pytest and coverage in the test environment.",
            file=sys.stderr,
        )
        return 2

    request, response = map(Path, sys.argv[1:3])
    spec = json.loads(request.read_text(encoding="utf-8"))
    files = spec["files"]
    side = spec["side"]
    source = {name: str(Path(name).resolve()) for name in files}
    # For each hunk we need exact statement hits on the side that has
    # those lines and independent file-level execution on the other side.
    counterpart = {name: str(Path(name).resolve()) for name in spec["counterpart"]}
    cov = coverage.Coverage(
        data_file=None,
        config_file=False,
        include=(
            [str(Path.cwd() / "*")]
            if side == "record"
            else list((source | counterpart).values())
        ),
    )
    called = set()
    failed = set()
    call_ns = {}

    class Events:
        def pytest_configure(self, config):
            if getattr(config.option, "numprocesses", None):
                raise pytest.UsageError(
                    "Guard measures one pytest process. Disable xdist with -n0."
                )

        def pytest_runtest_logreport(self, report):
            if report.when == "call" and not report.skipped:
                called.add(report.nodeid)
                if side == "record":
                    # A shared fixture can move to the first remaining test.
                    # Only the test's own call is a candidate saving.
                    call_ns[report.nodeid] = int(report.duration * 1_000_000_000)
            if report.failed:
                failed.add(report.nodeid)

    class Observe(Events):
        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_protocol(self, item):
            # Attribute setup, call and teardown. Leave imports and collection
            # in the empty context so they cannot stand in for a test.
            cov.switch_context("fixture|" + item.nodeid if side else item.nodeid)
            try:
                yield
            finally:
                cov.switch_context("")

        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_call(self, item):
            # Teardown can exercise production code after an assertion has
            # already failed. Only the call phase supports version comparison.
            if side:
                cov.switch_context("call|" + item.nodeid)
            try:
                trace = (spec.get("error_frames") or {}).get(item.nodeid)
                site = (spec.get("result_calls") or {}).get(item.nodeid)
                if side == "trial" and site:
                    with _watch_result(item, site, counterpart, comparison):
                        yield
                elif side == "base" and trace:
                    with _watch_exits(item, trace, source | counterpart, comparison):
                        yield
                else:
                    yield
            finally:
                if side:
                    cov.switch_context("fixture|" + item.nodeid)

    trace = side not in ("calls", "fields")
    if side == "fields":
        from _field_probe import FieldTrace

        class Fields(Events):
            @pytest.hookimpl(hookwrapper=True, tryfirst=True)
            def pytest_runtest_call(self, item):
                plan = spec["field_plan"].get(item.nodeid)
                if plan is None:
                    yield
                    return
                observer = FieldTrace(plan)
                with observer.watch():
                    outcome = yield
                comparison.fields[item.nodeid] = observer.result(outcome.excinfo)

        plugins = [Fields()]
    else:
        plugins = [Observe() if trace else Events()]
    if side:
        if spec.get("inspect_imports"):
            comparison = _PairComparison(counterpart)
        elif side == "imports":
            comparison = _ImportComparison(counterpart)
        else:
            comparison = _Comparison()
        if side == "fields":
            comparison.fields = {}
        plugins.append(comparison)
    sys.path.insert(0, str(Path.cwd()))
    if trace:
        cov.start()
    try:
        status = pytest.main(
            ["-p", "no:pytest_cov", "-p", "no:pytest-cov", *sys.argv[3:]],
            plugins=plugins,
        )
    finally:
        if trace:
            cov.stop()
    if side == "record":
        record = _record(cov.get_data(), comparison) if not status else {}
        if record:
            record["call_ns"] = [call_ns[node] for node in record["tests"]]
        response.write_text(json.dumps(record), encoding="utf-8")
        return int(status)
    if side in ("current", "base"):
        frames = (
            comparison.error_frames if side == "current" else spec.get("error_frames")
        )
        if frames:
            comparison.frame_hits = _frame_hits(
                cov.get_data(), source | counterpart, frames
            )
    # A changed default can run at import time. Even without isolation,
    # check calls elsewhere in that source file on a failed comparison.
    observed = counterpart
    if (side == "current" and status) or spec.get("assertion_reads"):
        observed = source | counterpart
    for name, path in observed.items():
        hits = cov.get_data().contexts_by_lineno(path)
        comparison.file_tests[name] = sorted(
            {t[5:] for ids in hits.values() for t in ids if t.startswith("call|")}
        )
        for test, lines in (spec.get("assertion_reads") or {}).get(name, {}).items():
            for line in lines:
                if "call|" + test in hits.get(line, ()):
                    comparison.assertion_reads[test] = line
                    break
    results = {}
    for name, path in source.items():
        try:
            _, statements, excluded, unexecuted, _ = cov.analysis2(path)
            starts = _statement_starts(path)
        except (
            coverage.exceptions.CoverageException,
            OSError,
            SyntaxError,
            tokenize.TokenError,
        ) as exc:
            results[name] = {"error": str(exc)}
            continue
        # analysis2 reports logical statements, whereas contexts_by_lineno
        # reports raw trace events, sometimes only on a continuation line.
        # A deletion of only a continuation in a retained statement does
        # not show that the removed expression was evaluated on the base.
        changed = (
            set(files[name])
            if side == "base"
            else {starts.get(line, line) for line in files[name]}
        )
        statements = set(statements)
        hits = defaultdict(set)
        statement_calls = defaultdict(set)
        calls = set()
        for line, contexts in cov.get_data().contexts_by_lineno(path).items():
            start = starts.get(line, line)
            if start in statements:
                if side:
                    if name in counterpart:
                        statement_calls[start].update(
                            t[5:] for t in contexts if t.startswith("call|")
                        )
                    if start in changed:
                        calls.update(t[5:] for t in contexts if t.startswith("call|"))
                    contexts = [
                        t.partition("|")[2]
                        for t in contexts
                        if side != "base" or t.startswith("call|")
                    ]
                hits[start].update(contexts)
        if side:
            if name in counterpart:
                # Rank a continuation edit by calls to its enclosing
                # statement. Never use this hint as execution evidence
                # for the removed operand itself.
                comparison.hunk_tests[name] = {
                    line: sorted(ids)
                    for line in files[name]
                    if (ids := statement_calls.get(starts.get(line, line)))
                }
            comparison.changed_tests[name] = sorted(calls)
            for test in calls.intersection(comparison.error_frames):
                changed_frames = (
                    {
                        starts.get(line, line)
                        for file, line in comparison.error_frames[test]
                        if file == name
                    }
                    & changed
                    & statements
                )
                if changed_frames:
                    comparison.changed_error_lines.setdefault(test, {})[name] = sorted(
                        changed_frames
                    )
        unexecuted = set(unexecuted)
        tests = {}
        outside, missing = [], []
        for line in sorted(changed.intersection(statements)):
            contexts = hits.get(line, ())
            observed = sorted(called.intersection(contexts))
            if line in unexecuted:
                missing.append(line)
            elif observed:
                tests[line] = observed
            else:
                outside.append(line)
        gaps, branch_tests = (
            ([], {})
            if status or side == "base"
            else _branch_evidence(path, changed, unexecuted, hits, called)
        )
        results[name] = {
            "tests_by_line": tests,
            "outside_tests": outside,
            "missing": missing,
            "excluded": sorted(changed.intersection(excluded)),
            "test_gaps": gaps,
            "branch_tests": branch_tests,
        }
    result = {
        "tests_run": len(called),
        "failed_tests": sorted(failed),
        "files": results,
    }
    if side:
        result["run"] = vars(comparison)
    response.write_text(json.dumps(result), encoding="utf-8")
    return int(status)


if __name__ == "__main__":
    raise SystemExit(main())
