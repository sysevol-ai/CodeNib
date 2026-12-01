# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse

import pytest

from codenib.web.ports import (
    free_tcp_port,
    validate_local_wiki_ports,
    validate_tcp_port,
)


@pytest.mark.parametrize("port", [1, 80, 8_000, 65_535, "3000"])
def test_validate_tcp_port_accepts_socket_range(port) -> None:
    assert validate_tcp_port(port) == int(port)


@pytest.mark.parametrize("port", [0, -1, 65_536, True, 1.5, "not-a-port", None])
def test_validate_tcp_port_rejects_unusable_values(port) -> None:
    with pytest.raises(ValueError, match="between 1 and 65535"):
        validate_tcp_port(port)


def test_validate_local_wiki_ports_rejects_collision() -> None:
    with pytest.raises(ValueError, match="must be different"):
        validate_local_wiki_ports(frontend_port=3_000, api_port=3_000)


def test_zero_means_any_free_port_only_when_allowed() -> None:
    with pytest.raises(ValueError, match="between 1 and 65535"):
        validate_local_wiki_ports(frontend_port=0, api_port=8_000)
    frontend, api = validate_local_wiki_ports(
        frontend_port=0, api_port=0, allow_any=True
    )
    assert 1 <= frontend <= 65_535 and 1 <= api <= 65_535
    assert frontend != api
    assert (
        validate_local_wiki_ports(frontend_port=3_000, api_port=0, allow_any=True)[0]
        == 3_000
    )


def test_free_tcp_port_avoids_the_ports_named() -> None:
    first = free_tcp_port()
    assert free_tcp_port(avoid={first}) != first


def test_wiki_cli_accepts_port_zero() -> None:
    from codenib.web.ports import argparse_tcp_port, argparse_tcp_port_or_any

    assert argparse_tcp_port_or_any("0") == 0
    with pytest.raises(argparse.ArgumentTypeError):
        argparse_tcp_port("0")
