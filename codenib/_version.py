# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Installed CodeNib version.

``pyproject.toml`` is the only authored version source. Package metadata makes
that value available at runtime without importing optional CodeNib subsystems.
"""

from __future__ import annotations


def package_version() -> str:
    """Return the installed distribution version."""
    # Read on first use: scanning the installed packages costs 30-40 ms,
    # which every start of the app and the CLI would otherwise pay.
    from importlib import metadata

    try:
        return metadata.version("codenib")
    except metadata.PackageNotFoundError:
        return "0+unknown"


__version__: str  # set on first use by __getattr__ below


def __getattr__(name: str) -> str:
    if name != "__version__":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    version = package_version()
    globals()["__version__"] = version
    return version


__all__ = ["__version__", "package_version"]
