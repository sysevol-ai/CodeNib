# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Run only in the project's Python, as a child of an explicit guard verify.

The project interpreter need not have CodeNib installed. All coverage data
lives in this process. No previous test run can contribute a hit.
"""

from __future__ import annotations

import json
import sys
import tokenize
from collections import defaultdict
from pathlib import Path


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
    files = json.loads(request.read_text(encoding="utf-8"))
    source = {name: str(Path(name).resolve()) for name in files}
    cov = coverage.Coverage(
        data_file=None,
        config_file=False,
        include=list(source.values()),
    )
    called = set()
    failed = set()

    class Observe:
        def pytest_configure(self, config):
            if getattr(config.option, "numprocesses", None):
                raise pytest.UsageError(
                    "Guard measures one pytest process. Disable xdist with -n0."
                )

        @pytest.hookimpl(hookwrapper=True, tryfirst=True)
        def pytest_runtest_protocol(self, item):
            # Attribute setup, call and teardown. Leave imports and collection
            # in the empty context so they cannot stand in for a test.
            cov.switch_context(item.nodeid)
            try:
                yield
            finally:
                cov.switch_context("")

        def pytest_runtest_logreport(self, report):
            if report.when == "call" and not report.skipped:
                called.add(report.nodeid)
            if report.failed:
                failed.add(report.nodeid)

    sys.path.insert(0, str(Path.cwd()))
    cov.start()
    try:
        status = pytest.main(
            ["-p", "no:pytest_cov", "-p", "no:pytest-cov", *sys.argv[3:]],
            plugins=[Observe()],
        )
    finally:
        cov.stop()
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
        changed = {starts.get(line, line) for line in files[name]}
        hits = defaultdict(set)
        for line, contexts in cov.get_data().contexts_by_lineno(path).items():
            hits[starts.get(line, line)].update(contexts)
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
        results[name] = {
            "tests_by_line": tests,
            "outside_tests": outside,
            "missing": missing,
            "excluded": sorted(changed.intersection(excluded)),
        }
    response.write_text(
        json.dumps(
            {"tests_run": len(called), "failed_tests": sorted(failed), "files": results}
        ),
        encoding="utf-8",
    )
    return int(status)


if __name__ == "__main__":
    raise SystemExit(main())
