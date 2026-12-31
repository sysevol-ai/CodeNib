# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A kernel that is measured elsewhere: what a measuring service holds of it.

CodeNib measures a kernel itself where it can (``loop``). Where it cannot, a
measuring service on the machine with the GPUs builds each version, checks its
answer and times it, and keeps what was tried. This reads what such a service
holds of one search, as the record the window draws (``record``).

A service is a command the person named in ``measuring.json`` in their CodeNib
folder. It is never read from a project: opening a project starts nothing. The
command speaks the Model Context Protocol on its standard input and output,
and offers two resources:

- ``measure://searches``: the searches it holds, as
  ``{"schema": 1, "searches": [{"id", "title", "state"}]}``
- ``measure://searches/<id>``: the record of one of them

The same server may offer an agent its tools. Those are the agent's; the two
resources are for a window, and CodeNib calls no tool. A command is started for
one read and ends with it, so nothing is kept open and nothing is to recover.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from ..paths import user_state_dir
from .record import RecordError, check, listed

log = logging.getLogger(__name__)

FILE = "measuring.json"
SEARCHES = "measure://searches"
#: Seconds one read may take, the start of the command included.
WAIT = 30.0
#: Bytes of one answer.
MOST = 8 << 20
MOST_SERVICES = 8
#: A service's name, and a search's: they are put into an address.
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ServiceError(Exception):
    """Why a measuring service gave nothing, in words for the person."""


class NotHeld(ServiceError):
    """The service answers, and does not have what was asked for."""


def services(home: Optional[Path] = None) -> Dict[str, List[str]]:
    """The measuring services the person named, each with its command."""

    path = (home or user_state_dir()) / FILE
    try:
        named = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ServiceError(f"{path} cannot be read: {exc}") from exc
    named = named.get("services") if isinstance(named, dict) else None
    if not isinstance(named, dict) or len(named) > MOST_SERVICES:
        raise ServiceError(f"{path} names no services, or more than {MOST_SERVICES}")
    out: Dict[str, List[str]] = {}
    for name, one in named.items():
        argv = one.get("command") if isinstance(one, dict) else None
        if (
            not NAME.match(name)
            or not isinstance(argv, list)
            or not argv
            or not all(isinstance(word, str) and word for word in argv)
        ):
            raise ServiceError(
                f"{path}: {name!r} needs a plain name and a command as a list of words"
            )
        out[name] = list(argv)
    return out


def _command(name: str) -> List[str]:
    try:
        return services()[name]
    except KeyError:
        raise ServiceError(f"No measuring service is named {name!r}") from None


def _said(errors: Any) -> str:
    """The last thing the command wrote for a person, where it wrote one."""

    errors.seek(0)
    lines = [line.strip() for line in errors.read()[-4000:].splitlines()]
    return next((line[:300] for line in reversed(lines) if line), "")


async def _resource(name: str, uri: str) -> Any:
    """What one resource of a named service holds, as JSON. Its command lives
    for this read, and what goes wrong is told by the name the person gave."""

    argv = _command(name)
    try:
        from mcp import MCPError
        from mcp.client import Client
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp.types import CONNECTION_CLOSED
    except ImportError as exc:
        raise ServiceError("Reading a measuring service needs the mcp package") from exc
    from ..annotations.person_env import own_environ

    asked = StdioServerParameters(command=argv[0], args=argv[1:], env=own_environ())
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
        try:
            async with asyncio.timeout(WAIT):
                async with Client(stdio_client(asked, errlog=errors)) as client:
                    got = await client.read_resource(uri, cache_mode="bypass")
        except TimeoutError:
            raise ServiceError(
                f"{name} did not answer in {WAIT:.0f} s. {_said(errors)}".strip()
            ) from None
        except FileNotFoundError:
            raise ServiceError(
                f"{name}: {argv[0]} is not a command on this machine"
            ) from None
        except Exception as exc:  # whatever a process outside may do
            log.info("measuring service %s failed on %s", name, uri, exc_info=True)
            first = _first(exc)
            # It runs and said no; one that quit is told by its last words.
            if isinstance(first, MCPError) and first.code != CONNECTION_CLOSED:
                raise NotHeld(f"{name} does not have {uri}: {first}") from None
            why = _said(errors) or f"{type(first).__name__}: {first}"[:300]
            raise ServiceError(f"{name} gave no answer: {why}") from None
    text = next((c.text for c in got.contents if getattr(c, "text", None)), None)
    if text is None:
        raise ServiceError(f"{name} answered {uri} with no text")
    if len(text) > MOST:
        raise ServiceError(f"{name} answered {uri} with {len(text):,} characters")
    try:
        return json.loads(text, parse_constant=_no_number)
    except ValueError as exc:
        raise ServiceError(f"{name} answered {uri} with no JSON: {exc}") from None


def _no_number(name: str) -> None:
    raise ValueError(f"{name} is no number")


def _first(exc: BaseException) -> BaseException:
    """The first thing that went wrong, of several at once."""

    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


async def searches(name: str) -> List[Dict[str, str]]:
    """The searches a service holds, in the order it gives them."""

    try:
        return listed(await _resource(name, SEARCHES))
    except RecordError as exc:
        raise ServiceError(f"{name}: {exc}") from None


async def read(name: str, search: str) -> Dict[str, Any]:
    """The record of one search, checked, with where it came from."""

    _command(name)  # an unknown service is said before a bad search
    if not NAME.match(search):
        raise ServiceError(f"{search!r} is no name of a search")
    try:
        found = check(await _resource(name, f"{SEARCHES}/{quote(search, safe='')}"))
    except RecordError as exc:
        raise ServiceError(f"{name}: {exc}") from None
    # Whatever the answer said of its source, this is where it was read.
    found["source"] = {
        "service": name,
        "search": search,
        "read": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return found


def _names(source: Any) -> tuple:
    """Which search a ``source`` names, and at which service."""

    source = source if isinstance(source, dict) else {}
    return source.get("service"), source.get("search")


def show(
    tasks: Any,
    task_id: str,
    found: Dict[str, Any],
    following: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Make a thread show what a service holds of a search, and return what
    the thread shows from then on.

    What CodeNib measured in the thread itself is never replaced. The two are
    told apart by ``source``, and that is looked at under the lock of the
    thread's store in the same step as the write: a search that was read while
    the thread began to measure here is dropped, not written over it.

    A read again passes ``following``, the source it set out from, and is kept
    only while the thread still follows that search. The service can take
    seconds to answer; a thread whose agent named another search in that time
    keeps the agent's choice, looked at under the same lock in the same step.
    Without ``following``, as when the agent names a search, ``found`` is kept.
    """

    with tasks.lock:
        was = tasks.get(task_id).trials
        if was and not was.get("source"):
            return was
        if following is not None and _names(was.get("source")) != _names(following):
            return was
        return tasks.update(task_id, trials=found).trials
