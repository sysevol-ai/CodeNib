# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A repository's own slash commands, for the task composer.

Teams keep prompts they reuse as Markdown files in ``.claude/commands``
(``review.md`` is ``/review``; ``git/commit.md`` is ``/git:commit``).
CodeNib offers them when a task starts with ``/`` and writes the
command's text into the task itself, so either agent can carry it out.
"""

from __future__ import annotations

import re
from pathlib import Path

COMMAND_DIRS = (".claude/commands",)
MAX_COMMANDS = 200
MAX_BYTES = 64_000
_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    """The ``key: value`` lines of a leading front matter block, and the rest."""

    match = _FRONT.match(text)
    if not match:
        return {}, text
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() and not key.startswith((" ", "\t")):
            fields[key.strip().lower()] = value.strip().strip("\"'")
    return fields, text[match.end() :]


def repo_commands(repo_dir: str | Path) -> list[dict[str, str]]:
    """Each command file under the repository's command folders, by name."""

    root = Path(repo_dir)
    found: dict[str, dict[str, str]] = {}
    for folder in COMMAND_DIRS:
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            if len(found) >= MAX_COMMANDS:
                break
            # A link may point anywhere; only files inside the folder count.
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(base.resolve()) or not path.is_file():
                    continue
                if path.stat().st_size > MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            parts = path.relative_to(base).with_suffix("").parts
            if not all(_NAME.match(part) for part in parts):
                continue
            name = ":".join(parts)
            if name in found:
                continue
            fields, body = _front_matter(text)
            body = body.strip()
            first = next(
                (ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), ""
            )
            found[name] = {
                "name": name,
                "description": fields.get("description") or first[:120],
                "hint": fields.get("argument-hint", ""),
                "body": body,
                "file": f"{folder}/{path.relative_to(base).as_posix()}",
            }
    return sorted(found.values(), key=lambda c: c["name"])
