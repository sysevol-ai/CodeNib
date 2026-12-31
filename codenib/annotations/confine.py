# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Keep what an agent writes inside its worktree, with the system's own sandbox.

Codex brings a sandbox of its own. For an agent that has none that holds for
all it does, macOS's ``sandbox-exec`` runs the whole agent, and so every
command it starts, under one rule: it may write in the task's worktree and the
temporary folders, and nowhere else but in the agent's own data folder. A
question may not write in the repository at all.

Reading and the network are left as they are, so this keeps a mistake from
reaching the person's files; it is no wall against a hostile program. The rule
holds for the agent's children too, and cannot be taken off again.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Sequence

SANDBOX_EXEC = "/usr/bin/sandbox-exec"

#: Caches that a tool cannot do without, and that the person's own programs
#: trust: a confined agent gets its own instead, in the temporary folder.
_CACHES = {
    "UV_CACHE_DIR": "uv",
    "npm_config_cache": "npm",
    "GOCACHE": "go-build",
}


def available() -> bool:
    return sys.platform == "darwin" and os.access(SANDBOX_EXEC, os.X_OK)


def _real(path: Path | str) -> str:
    return os.path.realpath(path)


def caches() -> Dict[str, str]:
    """Where a confined agent's tools keep what they download."""

    root = Path(_real(tempfile.gettempdir())) / "codenib-agent-cache"
    return {name: str(root / folder) for name, folder in _CACHES.items()}


def _keychain() -> str:
    """The person's keychain, as a pattern: an agent that renews its sign-in
    writes it there, under a passing name first."""

    kept = _real(Path.home() / "Library" / "Keychains" / "login.keychain-db")
    return "^" + re.escape(kept).replace('"', '\\"').replace("\\ ", " ")


def confined(
    argv: Sequence[str],
    cwd: Path | str,
    *,
    edit: bool,
    data: Sequence[Path] = (),
    kept: Sequence[Path] = (),
) -> List[str]:
    """``argv``, run so that it writes only where it may.

    ``data``: the agent's own folders; ``kept``: what in them stays as it is,
    such as its settings.
    """

    params: List[str] = []

    def named(path: Path | str) -> str:
        name = f"P{len(params) // 2}"
        params.extend(["-D", f"{name}={_real(path)}"])
        return '(subpath (param "' + name + '"))'

    def rule(verb: str, paths: Sequence[Path | str]) -> str:
        return f"({verb} file-write* {' '.join(named(path) for path in paths)})"

    temporary = [tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev"]
    rules = ["(version 1)", "(allow default)", "(deny file-write*)"]
    rules.append(rule("allow", temporary))
    # The last rule that fits decides: a repository may lie in a temporary
    # folder, and the agent's data in the folder it works in.
    rules.append(rule("allow" if edit else "deny", [cwd]))
    if data:
        rules.append(rule("allow", data))
    if kept:
        rules.append(rule("deny", kept))
    if data:
        # An agent signs in; what has no data of its own does not.
        rules.append('(allow file-write* (regex #"' + _keychain() + '"))')
    return [SANDBOX_EXEC, "-p", "\n".join(rules), *params, *argv]
