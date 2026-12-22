# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Load tree-sitter grammars, from CodeNib's own copy when it carries one.

``tree-sitter-language-pack`` downloads each grammar from GitHub the first
time it is used, so a new install cannot read any code offline or behind a
proxy that the pack's fixed certificate list does not know. The Mac app
therefore carries the grammars: ``desktop/scripts/bundle-python.sh`` runs
``python -m codenib.grammars`` to put them beside this module, where they are
signed with the rest of the app. Every other install has no such folder and
downloads them as before.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
from importlib.metadata import version
from pathlib import Path

import tree_sitter_language_pack as language_pack

from .languages import chunker_languages

#: Where an install that carries its grammars keeps them.
CARRIED = Path(__file__).with_name("_grammars")

_lock = threading.Lock()
_configured = False


def grammar_languages() -> tuple[str, ...]:
    """Every grammar CodeNib asks the pack for."""

    # The TypeScript decoder reads .tsx files with a grammar of their own.
    return (*chunker_languages(), "tsx")


def _use_carried() -> None:
    global _configured
    with _lock:
        if not _configured:
            if CARRIED.is_dir():
                language_pack.configure(
                    language_pack.PackConfig(cache_dir=str(CARRIED))
                )
            _configured = True


def get_language(name: str):
    """The pack's ``get_language``, from the carried grammars when present."""

    _use_carried()
    return language_pack.get_language(name)


def get_parser(name: str):
    """The pack's ``get_parser``, from the carried grammars when present."""

    _use_carried()
    return language_pack.get_parser(name)


def carry(folder: Path) -> list[Path]:
    """Download every grammar CodeNib uses and put the libraries in ``folder``."""

    names = list(grammar_languages())
    with tempfile.TemporaryDirectory() as work:
        manager = language_pack.DownloadManager.with_cache_dir(
            version("tree-sitter-language-pack"), work
        )
        manager.ensure_languages(names)
        folder.mkdir(parents=True, exist_ok=True)
        return [Path(shutil.copy2(manager.lib_path(name), folder)) for name in names]


if __name__ == "__main__":
    carried = carry(CARRIED)
    size = sum(library.stat().st_size for library in carried)
    print(f"{len(carried)} grammars, {size / 1e6:.0f} MB, in {CARRIED}")
