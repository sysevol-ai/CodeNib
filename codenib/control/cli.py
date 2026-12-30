# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""``codenib app``: the running app's projects and threads, from a terminal."""

from __future__ import annotations

import argparse
import sys

from . import client
from .services import ControlError


def _text(args: argparse.Namespace) -> str:
    text = " ".join(args.text)
    if text == "-":
        text = sys.stdin.read()
    if not text.strip():
        raise ControlError("say what to do")
    return text


def _run(args: argparse.Namespace) -> int:
    try:
        print(args.does(args))
    except ControlError as exc:
        print(f"codenib app: {exc}", file=sys.stderr)
        return 1
    return 0


def _mcp(_args: argparse.Namespace) -> int:
    from .mcp_server import serve

    serve()
    return 0


def add_app_parser(subparsers, formatter_class) -> None:
    app = subparsers.add_parser(
        "app",
        help="drive the running CodeNib app: open projects, start and steer threads",
        description=(
            "Drive the CodeNib app that runs on this machine. A thread is named "
            "<project>#<id>, or by its id alone. Merging a change, allowing a "
            "permission and agreeing to a plan stay in the app."
        ),
        formatter_class=formatter_class,
    )
    actions = app.add_subparsers(dest="app_command", required=True)

    def add(name: str, does, text: str) -> argparse.ArgumentParser:
        parser = actions.add_parser(name, help=text, description=text)
        parser.set_defaults(handler=_run, does=does)
        return parser

    def words(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("text", nargs="+", help="what to say; - reads stdin")

    add("projects", lambda a: client.projects(), "list the open projects")
    one = add("open", lambda a: client.open_(a.what), "open a project in the app")
    one.add_argument("what", help="a folder, or owner/repo on GitHub")

    one = add("threads", lambda a: client.threads(a.project), "list threads")
    one.add_argument("-p", "--project", default="", help="only of this project")

    one = add(
        "start",
        lambda a: client.start(
            _text(a),
            a.project,
            agent=a.agent,
            model=a.model,
            effort=a.effort,
            plan=a.plan,
            parent=a.continue_from,
        ),
        "start a thread",
    )
    one.add_argument("-p", "--project", default="", help="name or folder")
    one.add_argument(
        "-a", "--agent", default="claude", help="claude, codex or antigravity"
    )
    one.add_argument("-m", "--model", default="")
    one.add_argument("--effort", default="")
    one.add_argument("--plan", action="store_true", help="plan first, then ask me")
    one.add_argument(
        "--continue-from", default="", metavar="THREAD", help="go on from this thread"
    )
    words(one)

    one = add(
        "read", lambda a: client.read(a.thread, since=a.since), "print a conversation"
    )
    one.add_argument("thread")
    one.add_argument("--since", type=int, default=0, help="only what came after this")

    one = add(
        "wait",
        lambda a: client.wait(a.threads, timeout=a.timeout, all_=not a.any),
        "wait until threads rest",
    )
    one.add_argument("threads", nargs="+")
    one.add_argument("--timeout", type=float, default=300.0, help="seconds")
    one.add_argument("--any", action="store_true", help="until one of them does")

    one = add(
        "send", lambda a: client.send(a.thread, _text(a)), "tell a thread something"
    )
    one.add_argument("thread")
    words(one)

    one = add(
        "hand-over",
        lambda a: client.hand_over(a.thread, a.agent, _text(a)),
        "let the other agent go on with a thread",
    )
    one.add_argument("thread")
    one.add_argument("agent", help="claude, codex or antigravity")
    words(one)

    one = add("stop", lambda a: client.stop(a.thread), "stop a thread's agent")
    one.add_argument("thread")

    one = actions.add_parser("mcp", help="serve all of this to an agent, over MCP")
    one.set_defaults(handler=_mcp)
