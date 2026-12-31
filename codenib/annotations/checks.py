# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Run a change's tests after the agent, so its review says whether they pass.

A change task's agent runs the tests it needs as it works. Once it is done,
CodeNib runs the repository's own test command in the change's worktree
again, one fixed command per kind of project, and keeps the result on the
task, so the review shows the state the change was left in. When the agent
ended by running those tests itself and they passed, its run is taken instead
(see ``agent_tests``). The commands:

- Python (a ``test_*.py`` or ``*_test.py`` file, or a ``conftest.py``):
  ``python -m pytest``, with the checkout's own virtual environment when it
  has one; a checkout with none, whose Python has no pytest, runs it through
  ``uv`` in a throwaway environment (pytest, the test dependencies the project
  declares, and the project itself, if it is one), or without ``uv`` in one
  CodeNib makes and keeps outside the repository (see ``own_env``).
  The worktree's own source comes first on ``PYTHONPATH``, so an editable
  install in the checkout's environment does not test the checkout instead
  of the change; and the slow, external and serial tiers a project declares
  as pytest markers are left out, as its own quick test target does;
- Go (``go.mod``): ``go test ./...``;
- Rust (``Cargo.toml``): ``cargo test``;
- JavaScript and TypeScript (``package.json``): its ``test`` script, by the
  package manager its lockfile names. One that waits for edits (``--watch``)
  never ends, so it is not run.

Nothing is left in the worktree to be committed with the change: Python
writes no bytecode or pytest cache, and Cargo builds in the task's run folder.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import own_env
from .agent_tests import passing_run, plain
from .person_env import SYSTEM, chosen_python, own_environ, person_path

log = logging.getLogger(__name__)

#: Longest a test run may take before it is stopped.
TIMEOUT_SECONDS = 300.0
#: How much of the end of the output is kept for the review.
OUTPUT_TAIL = 4000
_SKIP_DIRS = {".git", ".codenib", "node_modules", ".venv", "venv", "target"}
_PYTEST_SUMMARY = re.compile(
    r"^=*\s*(\d+ (passed|failed|error|errors|skipped).*?)\s*=*$"
)


def _has_python_tests(root: Path, depth: int = 4) -> bool:
    stack: List[Tuple[Path, int]] = [(root, 0)]
    while stack:
        folder, level = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if level < depth and entry.name not in _SKIP_DIRS:
                    stack.append((entry, level + 1))
            elif entry.name == "conftest.py" or (
                entry.suffix == ".py"
                and (entry.name.startswith("test_") or entry.stem.endswith("_test"))
            ):
                return True
    return False


def _python(*checkouts: Path) -> str:
    """The interpreter of the environment the person chose for the repository, else
    of the first checkout that has a virtual environment,
    otherwise the first Python on PATH that is not CodeNib.app's own."""

    chosen = chosen_python(checkouts[-1]) if checkouts else ""
    if chosen and chosen != SYSTEM and Path(chosen).parent != checkouts[-1]:
        return str(Path(chosen) / "bin" / "python")
    folders = (Path(chosen).name,) if chosen else (".venv", "venv")
    for checkout in checkouts if chosen != SYSTEM else ():
        for folder in folders:
            candidate = checkout / folder / "bin" / "python"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    search = person_path()
    return (
        shutil.which("python3", path=search)
        or shutil.which("python", path=search)
        or "python3"
    )


def _has_pytest(python: str) -> bool:
    """Whether this interpreter can import pytest."""

    try:
        return (
            subprocess.run(
                [python, "-c", "import pytest"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def _uv_pytest(worktree: Path) -> Optional[List[str]]:
    """``uv run`` of pytest in a throwaway environment, when uv is installed:
    pytest, and the project itself when the checkout is a package. Nothing
    is written into the worktree (``--isolated``)."""

    uv = shutil.which("uv", path=person_path())
    if not uv:
        return None
    argv = [uv, "run", "--isolated", "--no-project", "--with", "pytest"]
    installable, dependencies = _project(worktree)
    if installable:
        argv += ["--with-editable", "."]
    else:
        # Not a package (an app, a book of scripts): its own dependencies,
        # and the tests import it from the checkout itself.
        for spec in dependencies[:50]:
            argv += ["--with", spec]
    for spec in own_env.declared_test_dependencies(worktree):
        argv += ["--with", spec]
    return argv + ["python"]


def _project(worktree: Path) -> Tuple[bool, List[str]]:
    """Whether the checkout can be installed as a package, and the
    dependencies its pyproject lists.

    Only a checkout that says how to build it (``setup.py``, or a
    ``[build-system]`` table) is one: without that, setuptools guesses, and
    refuses a checkout with several top-level folders. ``[tool.uv]
    package = false`` says outright that it is not one.
    """

    if (worktree / "setup.py").is_file():
        return True, []
    pyproject = worktree / "pyproject.toml"
    if not pyproject.is_file():
        return False, []
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False, []
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    uv = (
        (data.get("tool") or {}).get("uv") if isinstance(data.get("tool"), dict) else {}
    )
    dependencies = [
        str(spec)
        for spec in (project.get("dependencies") or [])
        if isinstance(spec, str)
    ]
    not_package = isinstance(uv, dict) and uv.get("package") is False
    installable = "build-system" in data and not not_package
    return installable, [] if installable else dependencies


#: Marker names of test tiers a change's automatic check leaves out: tests
#: that call billed models, reach other services, or mutate shared state.
_HEAVY_MARKER = re.compile(
    r"^(slow|integration\w*|e2e|external|network|online|serial\w*|gpu|"
    r"billed|expensive|live\w*)$"
)


def _declared_markers(worktree: Path) -> List[str]:
    """The pytest markers the project declares, in its configuration."""

    lines: List[str] = []
    pyproject = worktree / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            options = data.get("tool", {}).get("pytest", {}).get("ini_options", {})
            lines += [str(m) for m in options.get("markers", []) or []]
        except (OSError, ValueError):
            pass
    for name, section in (
        ("pytest.ini", "pytest"),
        ("tox.ini", "pytest"),
        ("setup.cfg", "tool:pytest"),
    ):
        path = worktree / name
        if not path.is_file():
            continue
        import configparser

        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(path, encoding="utf-8")
            lines += parser.get(section, "markers", fallback="").splitlines()
        except (configparser.Error, OSError, UnicodeDecodeError):
            continue
    names = []
    for line in lines:
        name = line.split(":", 1)[0].split("(", 1)[0].strip()
        if name and name not in names:
            names.append(name)
    return names


def _quick_tier(worktree: Path) -> List[str]:
    """``-m "not slow and not ..."`` for the heavy tiers the project declares,
    or nothing when it declares none."""

    heavy = [m for m in _declared_markers(worktree) if _HEAVY_MARKER.match(m)]
    if not heavy:
        return []
    return ["-m", " and ".join(f"not {m}" for m in heavy)]


def _source_path(worktree: Path) -> str:
    """``PYTHONPATH`` with the worktree's source first: ``src/`` for a src
    layout, and the worktree itself. Entries on ``PYTHONPATH`` come before
    site-packages and before an editable install's import hook, so the tests
    import the change, not the checkout an environment was installed from.

    CodeNib's own ``PYTHONPATH`` is not passed on: the person's tests would
    import CodeNib's packages where a folder of theirs has the same name
    (a ``scripts`` folder lost to CodeNib's ``scripts`` package)."""

    roots = [worktree / "src"] if (worktree / "src").is_dir() else []
    roots.append(worktree)
    return os.pathsep.join(str(r) for r in roots)


def _in_virtualenv(program: str) -> bool:
    """Whether this interpreter is a checkout's own (``.venv`` or ``venv``)."""

    return any(part in (".venv", "venv") for part in Path(program).parts)


def _own_python(worktree: Path, repo: Path, wait: bool) -> Optional[str]:
    """The Python of the environment CodeNib keeps for the repository's tests.
    Without ``wait`` it may still be in the making."""

    installable, dependencies = _project(worktree)

    def make() -> Optional[str]:
        try:
            return own_env.ensure(worktree, repo, installable, dependencies)
        except Exception:  # noqa: BLE001 - the tests then say they did not run
            log.exception("could not make a test environment for %s", repo)
            return None

    if wait or own_env.is_ready(worktree, repo):
        return make()
    if own_env.failed_lately(worktree, repo):
        return None
    threading.Thread(target=make, name="codenib-test-env", daemon=True).start()
    return str(own_env.env_python(repo, worktree))


#: The lockfile of each package manager besides npm.
_LOCKS = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "bun.lock": "bun",
    "bun.lockb": "bun",
}
_NODE_LABELS = ("npm test", "pnpm test", "yarn test", "bun run test")
#: What a test runner says when it has nothing to run, which it calls a failure.
_NODE_NO_TESTS = re.compile(
    r"^[^A-Za-z\n]*(?:Error: )?No tests? (?:files? )?found\b", re.M
)
#: The totals of Jest and Vitest, then of Node's own runner and of Mocha.
_NODE_TOTALS = re.compile(r"^[ \t]*Tests:?[ \t]+(\d.*)$", re.M)
_NODE_COUNTS = re.compile(
    r"^[^A-Za-z0-9\n]*(?:(pass|fail) (\d+)|(\d+) (passing|failing)\b.*)$", re.M
)


def _node_tests(
    worktree: Path,
) -> Optional[Tuple[List[str], Dict[str, str], str]]:
    """How to run the ``test`` script of the root ``package.json``; None when
    it has none, or one that would not end."""

    try:
        package = json.loads((worktree / "package.json").read_text("utf-8"))
        script = package["scripts"]["test"]
        named = str(package.get("packageManager") or "").partition("@")[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(script, str) or not script.strip():
        return None
    # What `npm init` writes, and scripts that wait for the next edit.
    if "no test specified" in script or re.search(r"--watch(?!=false)", script):
        return None
    locked = (name for lock, name in _LOCKS.items() if (worktree / lock).is_file())
    manager = named if named in ("npm", *_LOCKS.values()) else next(locked, "npm")
    return (
        [manager, "run", "test"],
        # Runners that watch by default run once under CI, and write nothing.
        {"CI": "1", "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"},
        "bun run test" if manager == "bun" else f"{manager} test",
    )


def _node_summary(output: str) -> str:
    totals = _NODE_TOTALS.findall(output)
    if totals:
        return totals[-1].strip()[:200]
    counts: Dict[str, str] = {}
    for kind, n, m, said in _NODE_COUNTS.findall(output):
        counts["failed" if (kind or said).startswith("fail") else "passed"] = n or m
    return ", ".join(
        f"{counts[k]} {k}" for k in ("passed", "failed") if counts.get(k, "0") != "0"
    )


def detect(
    worktree: Path, repo: Path, run_dir: Path, *, wait: bool = True
) -> Optional[Tuple[List[str], Dict[str, str], str]]:
    """The test command for this checkout, its extra environment and a label,
    or None when it has no tests CodeNib knows how to run."""

    if (worktree / "Cargo.toml").is_file():
        return (
            ["cargo", "test", "--quiet"],
            {"CARGO_TARGET_DIR": str(run_dir / "cargo-target")},
            "cargo test",
        )
    if (worktree / "go.mod").is_file():
        return ["go", "test", "./..."], {"GOFLAGS": "-count=1"}, "go test ./..."
    if _has_python_tests(worktree):
        python = _python(worktree, repo)
        program = [python]
        if not _in_virtualenv(python) and not _has_pytest(python):
            # A new checkout often has no environment yet: make one.
            program = _uv_pytest(worktree) or program
            if program == [python]:
                program = [_own_python(worktree, repo, wait) or python]
        return (
            [
                *program,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                *_quick_tier(worktree),
            ],
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "UV_NO_PROGRESS": "1",
                "PYTHONPATH": _source_path(worktree),
            },
            "pytest",
        )
    return _node_tests(worktree)


def test_hint(worktree: Path, repo: Path, run_dir: Path) -> str:
    """A line for the agent's prompt naming the test command CodeNib will run,
    so the agent runs the same one as it works; "" when there is none."""

    try:
        found = detect(worktree, repo, run_dir, wait=False)
    except Exception:  # noqa: BLE001 - a hint is a bonus
        return ""
    if found is None:
        return ""
    argv, extra, _label = found
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in extra.items())
    line = " ".join(shlex.quote(a) for a in argv)
    return (
        "\n\nThe repository's tests run in this worktree with the command below; "
        "CodeNib runs it when you finish and shows the result beside your change; "
        "if it fails, you get its output to fix. "
        "To check your work, run only the tests that cover it, by adding their "
        "files to the command; run everything only for a change that reaches "
        "everywhere:\n\n"
        f"    {env + ' ' if env else ''}{line}\n"
        + (
            "\nIts environment is being made right now: if that Python is not "
            "there yet, make your change first and run the tests after.\n"
            if "test-envs" in argv[0] and not own_env.is_ready(worktree, repo)
            else ""
        )
    )


def _summary(label: str, output: str, code: int, program: str = "") -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if label == "pytest":
        for line in reversed(lines):
            match = _PYTEST_SUMMARY.match(line)
            if match:
                return match.group(1)
        if "No module named pytest" in output:
            if not _in_virtualenv(program):
                return (
                    "not run: this repository has no Python environment, "
                    "and one could not be made for it"
                )
            return f"not run: pytest is not installed in {Path(program).parents[1]}"
    if label == "cargo test":
        results = [line for line in lines if line.startswith("test result:")]
        if results:
            return results[-1].removeprefix("test result:").strip()
    if label.startswith("go test"):
        failed = sum(1 for line in lines if line.startswith("FAIL"))
        passed = sum(1 for line in lines if line.startswith("ok"))
        if failed or passed:
            return f"{passed} packages ok, {failed} failed"
    if label in _NODE_LABELS:
        if code == 127:
            return "not run: the packages this repository needs are not installed"
        found = _node_summary(output)
        if found:
            return found
    if code == 0:
        return "passed"
    # The tests never started: setting up their environment failed. Its own
    # error line says why; the last line is often only a hint.
    if "Failed to build" in output or "Failed to install" in output:
        reason = next(
            (
                line.removeprefix("error:").strip()
                for line in lines
                if line.startswith("error:")
            ),
            "",
        )
        return "could not set up the tests" + (f": {reason[:160]}" if reason else "")
    return lines[-1][:200] if lines else f"exited {code}"


#: Files whose change can break any test: the whole suite runs.
_WHOLE_SUITE = {
    "conftest.py",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "pytest.ini",
    "tox.ini",
    "uv.lock",
    "poetry.lock",
}
#: A test file larger than this is not read when choosing tests.
_TEST_BYTES = 512_000


def changed_files(worktree: Path, base: str) -> Optional[List[str]]:
    """The paths a change touched since ``base``: committed, staged, edited
    and new files. None when git cannot say."""

    def git(*args: str) -> Optional[List[str]]:
        try:
            done = subprocess.run(
                ["git", *args],
                cwd=worktree,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0:
            return None
        return [line for line in done.stdout.splitlines() if line.strip()]

    edited = git("diff", "--name-only", base, "--")
    added = git("ls-files", "--others", "--exclude-standard")
    if edited is None or added is None:
        return None
    return sorted(set(edited) | set(added))


def _is_test_file(path: Path) -> bool:
    return path.suffix == ".py" and (
        path.name.startswith("test_") or path.stem.endswith("_test")
    )


def _test_files(root: Path, depth: int = 6) -> List[Path]:
    found: List[Path] = []
    stack: List[Tuple[Path, int]] = [(root, 0)]
    while stack:
        folder, level = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if level < depth and entry.name not in _SKIP_DIRS:
                    stack.append((entry, level + 1))
            elif _is_test_file(entry):
                found.append(entry)
    return sorted(found)


def _needles(path: str) -> List["re.Pattern[str]"]:
    """What a test that covers ``path`` would say: the module it imports,
    or for any other file its path, its name, or its folder."""

    file = Path(path)
    if file.suffix == ".py":
        parts = list(file.with_suffix("").parts)
        if parts and parts[0] == "src":
            parts = parts[1:]
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            return []
        dotted = re.escape(".".join(parts))
        stem = re.escape(parts[-1])
        return [
            re.compile(rf"\b{dotted}\b"),
            re.compile(rf"^\s*(from|import)\s[^\n]*\b{stem}\b", re.MULTILINE),
        ]
    needles = [re.compile(re.escape(path)), re.compile(re.escape(file.name))]
    if len(file.parts) > 1:
        # A test of a whole folder ("docs/", "examples/").
        needles.append(re.compile(rf"[\"'/]{re.escape(file.parts[0])}/"))
    return needles


def tests_near(worktree: Path, changed: List[str]) -> Optional[List[str]]:
    """The test files that cover a change: those it edited, and those that
    import its modules or name its files. None means run them all (a
    change to the test set-up, or to the project's configuration)."""

    if any(
        Path(path).name in _WHOLE_SUITE or Path(path).name.startswith("requirements")
        for path in changed
    ):
        return None
    picked = set()
    needles: List["re.Pattern[str]"] = []
    for path in changed:
        if _is_test_file(Path(path)) and (worktree / path).is_file():
            picked.add(path)
        else:
            needles += _needles(path)
    if needles:
        for test in _test_files(worktree):
            relative = test.relative_to(worktree).as_posix()
            if relative in picked:
                continue
            try:
                if test.stat().st_size > _TEST_BYTES:
                    continue
                text = test.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(needle.search(text) for needle in needles):
                picked.add(relative)
    return sorted(picked)


def run_whole(
    argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float
) -> "subprocess.CompletedProcess[str]":
    """Run a command to its end, with all it prints in ``stdout``. One that
    takes too long is stopped with everything it started, and raises
    ``TimeoutExpired`` with its output."""

    process = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            process.kill()
        output, _ = process.communicate()
        raise subprocess.TimeoutExpired(argv, timeout, output=output) from exc
    return subprocess.CompletedProcess(list(argv), process.returncode, output)


def run_checks(
    worktree: Path,
    repo: Path,
    run_dir: Path,
    *,
    base: str = "",
    timeout: float = TIMEOUT_SECONDS,
    events: Sequence[Mapping[str, Any]] = (),
    by: str = "the agent",
    others: Sequence[str] = (),
) -> Dict[str, Any]:
    """Run the checkout's tests in the worktree; ``{}`` when it has none.

    Given the change's ``base``, a Python checkout runs only the tests near
    what the change touched: a large suite would outlast the check, and a
    change to one file rarely needs all of it.

    ``events`` are the steps of the agent (``by``) that made the change: tests
    it ran last, and that passed, are not run again.

    ``others`` are the files as commits the agent pulled in left them: other
    people's work, so they choose no tests. A change that only pulled runs
    none, and its agent is not sent to fix what those commits broke."""

    found = detect(worktree, repo, run_dir)
    if found is None:
        return {}
    argv, extra, label = found
    scope = ""
    changed = changed_files(worktree, base) if base else None
    if changed and others:
        changed = [path for path in changed if path not in set(others)]
        if not changed:
            return {
                "command": label,
                "status": "none",
                "summary": "only pulled commits, nothing of its own to test",
                "output": "",
                "seconds": 0.0,
            }
    near: Optional[List[str]] = None
    if label == "pytest" and base:
        near = tests_near(worktree, changed) if changed is not None else None
        if near is not None:
            if not near:
                return {
                    "command": label,
                    "status": "none",
                    "summary": "no test covers the changed files",
                    "output": "",
                    "seconds": 0.0,
                }
    if changed is not None and events:
        own = passing_run(
            events,
            label=label,
            worktree=worktree,
            changed=changed,
            near=near,
            tier=_quick_tier(worktree) if label == "pytest" else (),
            source=extra.get("PYTHONPATH", ""),
        )
        if own is not None:
            return {
                "command": label,
                "status": "passed",
                "summary": f"{own['summary']} (run by {by})",
                "output": own["output"][-OUTPUT_TAIL:],
                "seconds": 0.0,
            }
    if near is not None:
        every = len(_test_files(worktree))
        if len(near) < every:
            argv = [*argv, "--", *near]
            scope = f" ({len(near)} of {every} test files, near the change)"
    run_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    env = {**own_environ(), **extra}
    try:
        done = run_whole(argv, worktree, env, timeout)
    except FileNotFoundError:
        return {
            "command": label,
            "status": "error",
            "summary": f"{argv[0]} is not installed",
            "output": "",
            "seconds": 0.0,
        }
    except subprocess.TimeoutExpired as exc:
        output = plain(exc.output) if isinstance(exc.output, str) else ""
        return {
            "command": label,
            "status": "timeout",
            "summary": f"stopped after {int(timeout)} seconds",
            "output": output[-OUTPUT_TAIL:],
            "seconds": round(time.monotonic() - started, 1),
        }
    output = plain(done.stdout or "")
    summary = _summary(label, output, done.returncode, argv[0])
    if scope and "could not set up" not in summary:
        summary += scope
    if done.returncode == 0:
        status = "passed"
    elif (
        label == "pytest"
        and done.returncode in (2, 3, 4)
        or summary.startswith("not run:")
    ):
        status = "error"  # interrupted, internal error, usage, or no pytest
    elif label == "pytest" and done.returncode == 5:
        status, summary = "none", "no tests were collected"
    elif label in _NODE_LABELS and _NODE_NO_TESTS.search(output):
        status, summary = "none", "it found no tests"
    else:
        status = "failed"
    (run_dir / "checks.log").write_text(output, encoding="utf-8")
    return {
        "command": label,
        "status": status,
        "summary": summary,
        "output": output[-OUTPUT_TAIL:],
        "seconds": round(time.monotonic() - started, 1),
    }
