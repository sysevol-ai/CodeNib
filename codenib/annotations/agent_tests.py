# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Take the agent's own passing test run in place of running the tests again.

An agent usually ends by running the command CodeNib gave it, the one CodeNib
would run next. Repeating it only makes the person wait: minutes, for a slow
suite. Its run counts when it says the same as CodeNib's would:

- it ran the whole suite, or at least the test files near the change, with no
  other selection, and its output ends in a pass;
- every changed file is older than the run, and nothing was edited after it;
- for Python, the worktree's source came first on ``PYTHONPATH``: without that
  an editable install tests the person's checkout, not the change;
- nothing before it changed the shell in a way that is not read here.

Anything unclear about a command means CodeNib runs the tests itself.
"""

from __future__ import annotations

import os
import re
import shlex
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

_ENDS = {";", "&&", "||", "&", "\n"}
_ASSIGNMENT = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.S)
_MOVES = re.compile(r"(?:^|[\s;&|(])(?:cd|pushd)\s+([^\s;&|)]+)")
#: What takes a file away or back, which no time on a changed file shows.
_UNDOES = re.compile(
    r"\b(?:rm|mv|git\s+(?:checkout|restore|stash|reset|clean|apply|revert|switch"
    r"|merge|rebase|pull))\b"
)
#: Words a command may follow without being an argument of theirs.
_OPENS = {
    *("{", "!", "if", "then", "elif", "else", "while", "until", "do", "time"),
    *("command", "builtin"),
}
#: Commands that change the shell the next command runs in.
_CHANGES_SHELL = {
    *(".", "source", "eval", "exec", "export", "unset", "set", "shopt", "alias"),
    *("declare", "typeset", "local", "readonly", "read", "function"),
}
#: Settings of a shell that say when it stops, not what a test run does.
_STOPS = re.compile(r"^(?:[-+][eux]*o?|errexit|nounset|pipefail|xtrace)$")
#: What decides which tests run, or on which code.
_DECIDES = {"PYTEST_ADDOPTS", "PYTHONPATH", "GOFLAGS"}
#: Options for later runs. Some agents keep one shell for all their commands,
#: and ``go env -w`` outlives any.
_OPTIONS = re.compile(
    r"\bPYTEST_ADDOPTS\+?="
    r"|\bGOFLAGS\+?=(?!(?P<q>[\"']?)-count=1(?P=q)(?:[\s;&|)]|$))"
)
_PASSED = re.compile(r"^=*\s*(\d+ passed\b.*?)\s*=*$")
_FAILED = re.compile(r"\b\d+ (?:failed|errors?)\b")
_PLAIN = re.compile(r"^(?:-[qvxs]+|--no-header|--tb=\w+|--color=\w+)$")


#: Colours a project's settings turn on even when nobody sees a terminal.
_COLOURS = re.compile(r"\x1b\[[0-9;]*m")


def plain(output: str) -> str:
    """The output of a test run without its colours."""

    return _COLOURS.sub("", output)


def _here(path: str, worktree: Path) -> str:
    for name in ("${PWD}", "$PWD"):
        path = path.replace(name, str(worktree))
    return os.path.realpath(os.path.join(worktree, path))


def _segments(command: str) -> Optional[List[List[str]]]:
    """The command's parts as words, a pipe kept in its part. None when a
    shell would read it in ways these words do not show."""

    if "<<" in command or "`" in command or "$(" in command:
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        words = list(lexer)
    except ValueError:
        return None
    found: List[List[str]] = [[]]
    for word in words:
        if word in _ENDS or not word.strip("\n;&"):
            found.append([])
        else:
            found[-1].append(word)
    return [part for part in found if part]


def _exported(parts: Sequence[List[str]]) -> Optional[Dict[str, str]]:
    """What these commands export to the next one. None when they change the
    shell in a way that does not show here: ``source dev.sh`` may export
    anything."""

    env: Dict[str, str] = {}
    for part in parts:
        words = list(part)
        while words and words[0] in _OPENS:
            words.pop(0)
        if "()" in words:  # a function: what it does shows where it is called
            return None
        given = [_ASSIGNMENT.match(word) for word in words]
        if words and all(given):
            # Exported only where the name already was.
            if any(m and m.group(1) in _DECIDES for m in given):
                return None
            continue
        while words and given[0]:
            words, given = words[1:], given[1:]
        if not words or words[0] not in _CHANGES_SHELL:
            continue
        rest, given = words[1:], given[1:]
        if words[0] == "export" and rest and all(given):
            env.update((m.group(1), m.group(2)) for m in given if m)
        elif words[0] in (".", "source") and [Path(w).name for w in rest] == [
            "activate"
        ]:
            continue  # a virtual environment's own
        elif words[0] != "set" or not all(map(_STOPS.match, rest)):
            return None
    return env


def _test_words(part: List[str], worktree: Path) -> Optional[Dict[str, Any]]:
    """``{"env", "words"}`` of one command whose output, if piped, only goes
    through ``tail``: the end of a test run is where it says it failed."""

    words = list(part)
    if "|" in words:
        at = words.index("|")
        words, rest = words[:at], words[at + 1 :]
        if rest[:1] != ["tail"] or "|" in rest:
            return None
    # "2>&1" is read as these words.
    if words[-3:] == ["2", ">&", "1"]:
        words = words[:-3]
    if any(set(w) & set("()<>") for w in words if not _ASSIGNMENT.match(w)):
        return None
    env: Dict[str, str] = {}
    while words:
        match = _ASSIGNMENT.match(words[0])
        if match:
            env[match.group(1)] = match.group(2)
            words.pop(0)
        elif words[0] in ("env", "time"):
            words.pop(0)
        elif words[0] == "timeout" and len(words) > 1 and words[1][:1].isdigit():
            words = words[2:]
        else:
            break
    return {"env": env, "words": words}


def _pytest_args(words: Sequence[str]) -> Optional[List[str]]:
    if words and Path(words[0]).name == "pytest":
        return list(words[1:])
    if (
        len(words) > 2
        and re.match(r"^python[\d.]*$", Path(words[0]).name)
        and list(words[1:3]) == ["-m", "pytest"]
    ):
        return list(words[3:])
    return None


def _covers(
    args: List[str], near: Optional[Sequence[str]], tier: Sequence[str], worktree: Path
) -> bool:
    """Whether a pytest run with ``args`` ran at least the files ``near`` the
    change (None: the whole suite)."""

    paths: List[str] = []
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "-p" and rest[:1] == ["no:cacheprovider"]:
            rest.pop(0)
        elif arg == "-m" and list(tier) == ["-m", *rest[:1]]:
            rest.pop(0)
        elif arg.startswith("-"):
            if not _PLAIN.match(arg):
                return False
        elif "::" in arg or not (worktree / arg).exists():
            return False
        else:
            paths.append(_here(arg, worktree))
    if not paths:
        return True
    if near is None:
        return False
    return all(
        any(os.path.commonpath([path, _here(test, worktree)]) == path for path in paths)
        for test in near
    )


def _pass_line(label: str, output: str) -> str:
    """What the output says of a pass; "" when it does not end in one."""

    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if label == "pytest":
        found = [m.group(1) for m in map(_PASSED.match, lines) if m]
        if len(found) != 1 or _FAILED.search(found[0]):
            return ""
        return found[0]
    if any(re.match(r"FAIL\b|--- FAIL|panic:|error\b", line) for line in lines):
        return ""
    if label.startswith("go test"):
        passed = sum(1 for line in lines if re.match(r"ok\s+\S+\s+\S", line))
        return f"{passed} package{'' if passed == 1 else 's'} ok" if passed else ""
    if label == "cargo test":
        results = [line for line in lines if line.startswith("test result:")]
        if results and all(line.startswith("test result: ok") for line in results):
            return results[-1].removeprefix("test result:").strip()
    return ""


def _is_whole_run(
    label: str,
    call: Dict[str, Any],
    near: Optional[Sequence[str]],
    tier: Sequence[str],
    source: str,
    worktree: Path,
) -> bool:
    words, env = call["words"], call["env"]
    if env.get("GOFLAGS", "-count=1") != "-count=1" or "PYTEST_ADDOPTS" in env:
        return False
    if label.startswith("go test"):
        return words in (["go", "test", "./..."], ["go", "test", "-v", "./..."])
    if label == "cargo test":
        return words in (["cargo", "test"], ["cargo", "test", "--quiet"])
    args = _pytest_args(words)
    if args is None or not _covers(args, near, tier, worktree):
        return False
    given = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    wanted = [os.path.realpath(p) for p in source.split(os.pathsep) if p]
    return [_here(p, worktree) for p in given][: len(wanted)] == wanted


def _unchanged_since(worktree: Path, changed: Sequence[str], at: str) -> bool:
    try:
        started = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
        return all((worktree / p).lstat().st_mtime < started for p in changed)
    except (OSError, ValueError):  # a file that is gone has no time to compare
        return False


def passing_run(
    events: Sequence[Mapping[str, Any]],
    *,
    label: str,
    worktree: Path,
    changed: Sequence[str],
    near: Optional[Sequence[str]],
    tier: Sequence[str] = (),
    source: str = "",
) -> Optional[Dict[str, str]]:
    """``{"summary", "output"}`` of the agent's last test run, when it stands
    for the one CodeNib would do; None when CodeNib has to run the tests."""

    outputs = {e.get("call"): e for e in events if e.get("kind") == "out"}
    root = os.path.realpath(worktree)
    for event in reversed(events):
        if event.get("kind") == "edit":
            return None
        if event.get("kind") != "run":
            continue
        command = str(event.get("command") or "")
        if _UNDOES.search(command):
            return None
        if not re.search(r"pytest|go test|cargo test", command):
            continue
        # The latest test run decides: an older pass says nothing over it.
        done = outputs.get(event.get("call")) if event.get("call") else None
        parts = _segments(command)
        if not done or done.get("exit") or parts is None:
            return None
        whole = []
        for at, part in enumerate(parts):
            call = _test_words(part, worktree)
            before = _exported(parts[:at]) if call else None
            if call is None or before is None:
                continue
            call["env"] = {**before, **call["env"]}
            if _is_whole_run(label, call, near, tier, source, worktree):
                whole.append(call)
        tests = re.findall(r"\bpytest\b|\bgo test\b|\bcargo test\b", command)
        if len(whole) != 1 or len(tests) != 1:
            return None
        # A shell the agent moved elsewhere tests something else.
        earlier = [
            str(e.get("command") or "")
            for e in events
            if e.get("kind") == "run" and e.get("seq", 0) <= event.get("seq", 0)
        ]
        if any(_here(m, worktree) != root for c in earlier for m in _MOVES.findall(c)):
            return None
        if any(map(_OPTIONS.search, earlier)):
            return None
        output = plain(str(done.get("output") or ""))
        summary = _pass_line(label, output)
        if not summary or not _unchanged_since(
            worktree, changed, str(event.get("at") or "")
        ):
            return None
        return {"summary": summary, "output": output}
    return None
