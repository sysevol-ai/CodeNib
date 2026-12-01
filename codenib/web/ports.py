# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""TCP port validation shared by the local Wiki entry points."""

from __future__ import annotations

import argparse
import socket
from typing import Any, Collection

MIN_TCP_PORT = 1
MAX_TCP_PORT = 65_535
#: ``--port 0``: any free port, chosen when the service starts.
ANY_TCP_PORT = 0


def validate_tcp_port(
    value: Any, *, name: str = "port", allow_any: bool = False
) -> int:
    """Return a usable TCP port or raise a user-facing value error.

    With ``allow_any``, 0 is accepted and means "any free port".
    """
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{name} must be between {MIN_TCP_PORT} and {MAX_TCP_PORT}")
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{name} must be between {MIN_TCP_PORT} and {MAX_TCP_PORT}"
        ) from exc
    if allow_any and port == ANY_TCP_PORT:
        return port
    if not MIN_TCP_PORT <= port <= MAX_TCP_PORT:
        raise ValueError(f"{name} must be between {MIN_TCP_PORT} and {MAX_TCP_PORT}")
    return port


def free_tcp_port(host: str = "127.0.0.1", *, avoid: Collection[int] = ()) -> int:
    """A port nothing listens on now, other than those in ``avoid``."""
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((host, 0))
            port = int(probe.getsockname()[1])
        if port not in avoid:
            return port
    raise OSError("no free local port")


def argparse_tcp_port(value: str) -> int:
    """Argparse ``type`` adapter for :func:`validate_tcp_port`."""
    try:
        return validate_tcp_port(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def argparse_tcp_port_or_any(value: str) -> int:
    """Like :func:`argparse_tcp_port`, also taking 0 for any free port."""
    try:
        return validate_tcp_port(value, allow_any=True)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def validate_local_wiki_ports(
    *, frontend_port: Any, api_port: Any, allow_any: bool = False
) -> tuple[int, int]:
    """Validate both local services and reject a deterministic bind conflict.

    With ``allow_any``, a port of 0 becomes a free port chosen now, which lets
    an app start several Wikis (or one on a remote host) without guessing.
    """
    frontend = validate_tcp_port(
        frontend_port, name="frontend port", allow_any=allow_any
    )
    api = validate_tcp_port(api_port, name="API port", allow_any=allow_any)
    if frontend == ANY_TCP_PORT:
        frontend = free_tcp_port(avoid={api})
    if api == ANY_TCP_PORT:
        api = free_tcp_port(avoid={frontend})
    if frontend == api:
        raise ValueError("frontend port and API port must be different")
    return frontend, api


__all__ = [
    "ANY_TCP_PORT",
    "MAX_TCP_PORT",
    "MIN_TCP_PORT",
    "argparse_tcp_port",
    "argparse_tcp_port_or_any",
    "free_tcp_port",
    "validate_local_wiki_ports",
    "validate_tcp_port",
]
