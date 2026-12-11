# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Write every page of a Wiki in the background, only when the person asks.

A written page costs one to three minutes of the person's own coding agent.
By default a page is written when the person asks for it; the Architecture and
the pages read straight off the code need no writer. "Write all pages" is a
per-repository setting, kept in the repository's state directory so it
survives a restart, and a writer thread in the API process that works through
the unwritten pages, Overview first, and can be stopped between pages.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from ..log_utils import get_logger

logger = get_logger(__name__)

SETTINGS_FILE = "wiki.json"
#: Pages written at once. Each is several model calls; more than a few at a
#: time only queues behind the agent's own limits.
WORKERS = 3


def settings_path(state_dir: Path) -> Path:
    return Path(state_dir) / SETTINGS_FILE


def write_all_enabled(state_dir: Path) -> bool:
    try:
        data = json.loads(settings_path(state_dir).read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("write_all"))


def save_write_all(state_dir: Path, on: bool) -> None:
    path = settings_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["write_all"] = bool(on)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), "utf-8")
    tmp.replace(path)


def page_order(tree: Iterable[dict]) -> List[str]:
    """Overview first, then each level of the tree in turn."""

    level = [page for page in tree or () if isinstance(page, dict) and page.get("id")]
    ids: List[str] = []
    while level:
        ids.extend(str(page["id"]) for page in level)
        level = [
            child
            for page in level
            for child in page.get("children") or []
            if isinstance(child, dict) and child.get("id")
        ]
    first = ["overview"] if "overview" in ids else []
    return first + [page for page in dict.fromkeys(ids) if page != "overview"]


class PageWriter:
    """One background writer per repository."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: Dict[str, threading.Event] = {}
        self._threads: Dict[str, threading.Thread] = {}

    def running(self, repo_id: str) -> bool:
        with self._lock:
            thread = self._threads.get(repo_id)
            return bool(thread and thread.is_alive())

    def start(
        self,
        repo_id: str,
        pages: Callable[[], List[str]],
        written: Callable[[str], bool],
        write: Callable[[str], None],
    ) -> bool:
        """Write each page of ``pages()`` that ``written`` says is not yet.

        Returns False if a writer already runs for the repository.
        """

        with self._lock:
            thread = self._threads.get(repo_id)
            if thread and thread.is_alive():
                return False
            stop = threading.Event()
            self._runs[repo_id] = stop

            def run() -> None:
                try:
                    todo = [p for p in pages() if not stop.is_set() and not written(p)]
                except Exception as exc:  # noqa: BLE001 - logged, writer ends
                    logger.warning("Could not list the pages to write: %s", exc)
                    return
                queue = list(todo)
                guard = threading.Lock()

                def worker() -> None:
                    while not stop.is_set():
                        with guard:
                            if not queue:
                                return
                            page = queue.pop(0)
                        try:
                            write(page)
                        except Exception as exc:  # noqa: BLE001 - next page
                            logger.warning("Could not write page %s: %s", page, exc)

                helpers = [
                    threading.Thread(target=worker, daemon=True)
                    for _ in range(min(WORKERS, len(queue)) or 0)
                ]
                for helper in helpers:
                    helper.start()
                for helper in helpers:
                    helper.join()

            thread = threading.Thread(
                target=run, name=f"codenib-write-{repo_id}", daemon=True
            )
            self._threads[repo_id] = thread
            thread.start()
            return True

    def stop(self, repo_id: str) -> None:
        """Stop after the pages being written now; nothing new is started."""

        with self._lock:
            stop: Optional[threading.Event] = self._runs.get(repo_id)
        if stop is not None:
            stop.set()


__all__ = [
    "PageWriter",
    "page_order",
    "save_write_all",
    "write_all_enabled",
]
