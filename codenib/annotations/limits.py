# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a person allows a change to touch, and what it has to pass.

Both are written on a card of the board (see ``board``) and kept on its task as
``limits``: ``{"only": [paths], "command": "...", "outside": [paths]}``. The
agent is told them before it starts. CodeNib then looks for itself, in the
worktree, after every turn that changed something:

- ``only``: the files the change may touch. What it touched besides them is
  kept as ``outside``;
- ``command``: run in place of the tests CodeNib would choose, with its result
  on the task like theirs.

A change that breaks either goes back to its agent once, as one whose tests
fail does (``runner._check_and_fix``). What is still broken then is shown
where the change is reviewed. Nothing is undone and nothing is refused: the
person may have a good reason to take it as it is.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set

from .agent_tests import plain
from .checks import (
    OUTPUT_TAIL,
    _has_python_tests,
    _in_virtualenv,
    _python,
    _source_path,
    run_whole,
)
from .model import AnnotationError
from .person_env import own_environ, person_path

MOST_PATHS = 50
MOST_COMMAND = 2000
#: Longest a command may take. The person chose it, so it gets more time than
#: the tests CodeNib picks.
TIMEOUT_SECONDS = 900.0


def clean(only: Iterable[str] = (), command: str = "") -> Dict[str, Any]:
    """The limits as they are kept; ``{}`` when there are none."""

    paths: List[str] = []
    for one in only:
        path = one.strip()
        while path.startswith("./"):
            path = path[2:]
        if not path:
            continue
        if path.startswith(("/", "~")) or ".." in path.split("/") or "\0" in path:
            raise AnnotationError(f"{path} is not a path inside the project")
        if path not in paths:
            paths.append(path)
    if len(paths) > MOST_PATHS:
        raise AnnotationError(f"at most {MOST_PATHS} paths")
    command = command.strip()
    if len(command) > MOST_COMMAND or "\0" in command:
        raise AnnotationError("that command is too long")
    found: Dict[str, Any] = {}
    if paths:
        found["only"] = paths
    if command:
        found["command"] = command
    return found


def _pattern(path: str) -> "re.Pattern[str]":
    """A path, with all that is under it when it is a folder. ``*`` stays in
    one folder and ``**`` does not; ``*.md``, without a folder, is any."""

    said = path.rstrip("/") or path
    out, at = "", 0
    if "/" not in said and "*" in said:
        out = "(?:.*/)?"
    while at < len(said):
        if said.startswith("**/", at):
            out, at = out + "(?:.*/)?", at + 3
        elif said.startswith("**", at):
            out, at = out + ".*", at + 2
        else:
            char = said[at]
            out += {"*": "[^/]*", "?": "[^/]"}.get(char, re.escape(char))
            at += 1
    return re.compile(rf"\A{out}(?:/.*)?\Z", re.S)


def outside(only: Sequence[str], changed: Iterable[str]) -> List[str]:
    """The changed files that no path of ``only`` allows."""

    if not only:
        return []
    allowed = [_pattern(path) for path in only]
    return sorted(p for p in changed if not any(a.match(p) for a in allowed))


def changed(worktree: Path, base: str) -> Optional[Set[str]]:
    """Every file that differs from ``base``, both names of one that moved.
    None when git cannot say."""

    found: Set[str] = set()
    for args in (
        ("diff", "--name-only", "--no-renames", "-z", base, "--"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    ):
        try:
            done = subprocess.run(
                ["git", *args],
                cwd=worktree,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0:
            return None
        found.update(os.fsdecode(p) for p in done.stdout.split(b"\0") if p)
    return {path for path in found if not path.startswith(".codenib/")}


def note(limits: Mapping[str, Any]) -> str:
    """What the agent is told of them; "" when there are none."""

    lines = []
    if limits.get("only"):
        paths = ", ".join(f"`{path}`" for path in limits["only"])
        lines.append(
            f"- Change only {paths}. When the request needs a change anywhere "
            "else, leave that out and say what it would take."
        )
    if limits.get("command"):
        lines.append(
            f"- This has to pass, run in this worktree:\n\n    {_line(limits)}"
        )
    if not lines:
        return ""
    return (
        "\n\nThe person set limits for this change. CodeNib checks them when you "
        "finish, and what breaks them comes back to you:\n\n" + "\n".join(lines) + "\n"
    )


def _line(limits: Mapping[str, Any]) -> str:
    return str(limits.get("command") or "").replace("\n", "\n    ")


def outside_prompt(limits: Mapping[str, Any]) -> str:
    """The prompt that sends back a change that touched too much."""

    files = "\n".join(f"- `{path}`" for path in (limits.get("outside") or [])[:40])
    allowed = ", ".join(f"`{path}`" for path in limits.get("only") or [])
    return (
        f"The person allowed this change to touch only {allowed}. It also "
        f"touches:\n\n{files}\n\nPut those files back as they were, and keep the "
        "rest of your change. When the request cannot work without them, still "
        "put them back, and say in two to five sentences of Markdown what it "
        "would take. No structured result is needed."
    )


def run(command: str, worktree: Path, repo: Path, run_dir: Path) -> Dict[str, Any]:
    """Run the person's command in the worktree: the ``checks`` of its task."""

    environ = {**own_environ(), "PATH": person_path()}
    if _has_python_tests(worktree):
        # As in ``checks``: an editable install must not test the checkout.
        environ.update(PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=_source_path(worktree))
        python = _python(worktree, repo)
        if _in_virtualenv(python):
            folder = str(Path(python).parent)
            environ["PATH"] = os.pathsep.join([folder, environ["PATH"]])
    if (worktree / "Cargo.toml").is_file():
        environ["CARGO_TARGET_DIR"] = str(run_dir / "cargo-target")
    started = time.monotonic()
    code: Optional[int] = None
    try:
        done = run_whole(["/bin/sh", "-c", command], worktree, environ, TIMEOUT_SECONDS)
        output, code = done.stdout, done.returncode
    except subprocess.TimeoutExpired as exc:
        output = str(exc.output or "")
    output = plain(output or "")
    last = next((s for s in reversed(output.splitlines()) if s.strip()), "").strip()
    if code is None:
        status, summary = "timeout", f"stopped after {int(TIMEOUT_SECONDS)} seconds"
    elif code == 0:
        status, summary = "passed", last[:200] or "passed"
    else:
        status = "failed"
        summary = f"exit code {code}" + (f": {last[:200]}" if last else "")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "checks.log").write_text(output, encoding="utf-8")
    return {
        "command": command,
        "status": status,
        "summary": summary,
        "output": output[-OUTPUT_TAIL:],
        "seconds": round(time.monotonic() - started, 1),
    }
