# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""How CodeNib starts one of its own modules in another process."""

from __future__ import annotations

import sys


def module_command(module: str, *arguments: str) -> list[str]:
    """The command that runs ``module`` with this Python.

    ``python -m`` looks for modules in the current folder first, and that is
    often the repository being read: a ``random.py`` at its top was imported
    in place of Python's own, which ran the repository's code and stopped
    CodeNib. ``-P`` leaves the folder out. Python 3.10 has no such option and
    keeps looking there.
    """

    safe = ["-P"] if sys.version_info >= (3, 11) else []
    return [sys.executable, *safe, "-m", module, *arguments]
