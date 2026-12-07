# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A light record of every issue and pull request of a repository.

The thread store keeps whole logs only for the threads someone follows. To
search all of them, the catalog keeps one short record per thread: its title,
its opening post, its state, and for a pull request the issues its description
closes. GitHub's issue listing returns all of that for a hundred threads per
request, and a cursor on the update time makes a refresh fetch only what
changed since the last one.

Like the thread logs, the catalog is append-only: a thread that changed is
written again and the latest record is the one read.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .extract import clean_body
from .github_source import GitHubClient, _closing_refs, _login
from .log_store import ThreadStore

CATALOG_NAME = "catalog.jsonl"
CURSOR_NAME = "catalog.cursor"
FILES_NAME = "catalog_files.json"
# The opening post is kept up to this length; a search reads its start.
_BODY_CHARS = 6000
_PAGES_PER_REQUEST_ROUND = 10


@dataclass
class CatalogEntry:
    """One issue or pull request, as the issue listing describes it."""

    number: int
    is_pr: bool
    title: str
    state: str  # open | closed | merged
    created_at: str
    body: str = ""
    state_reason: str = ""  # completed | not_planned | duplicate | reopened
    author: str = ""
    labels: list[str] = field(default_factory=list)
    closed_at: str = ""
    updated_at: str = ""
    merged_at: str = ""
    # For a pull request: the issues its description closes ("Fixes #12").
    closes: list[int] = field(default_factory=list)

    @property
    def text(self) -> str:
        """What a search reads: the title, then the start of the opening post."""

        return f"{self.title}\n\n{self.body}".strip()

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "CatalogEntry":
        known = {name for name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known})


def entry_from_item(item: dict[str, Any]) -> CatalogEntry:
    """A catalog record from one item of GitHub's issue listing."""

    pull = item.get("pull_request")
    is_pr = pull is not None
    merged_at = (pull or {}).get("merged_at") or ""
    body = clean_body(item.get("body") or "")[:_BODY_CHARS]
    labels = [
        label.get("name", "") if isinstance(label, dict) else str(label)
        for label in item.get("labels") or []
    ]
    return CatalogEntry(
        number=int(item["number"]),
        is_pr=is_pr,
        title=item.get("title") or "",
        state="merged" if merged_at else (item.get("state") or "open"),
        created_at=item.get("created_at") or "",
        body=body,
        state_reason=item.get("state_reason") or "",
        author=_login(item.get("user")),
        labels=[name for name in labels if name],
        closed_at=item.get("closed_at") or "",
        updated_at=item.get("updated_at") or "",
        merged_at=merged_at,
        closes=sorted(set(_closing_refs(item.get("body") or ""))) if is_pr else [],
    )


class Catalog:
    """The catalog of one repository, kept beside its thread logs."""

    def __init__(self, store: ThreadStore) -> None:
        self.store = store
        self.path = store.dir / CATALOG_NAME
        self._cursor_path = store.dir / CURSOR_NAME
        self._files_path = store.dir / FILES_NAME

    def exists(self) -> bool:
        return self.path.exists()

    def entries(self) -> dict[int, CatalogEntry]:
        """The latest record of each thread, by number."""

        latest: dict[int, CatalogEntry] = {}
        if not self.path.exists():
            return latest
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    entry = CatalogEntry.from_json(json.loads(line))
                    latest[entry.number] = entry
        return latest

    def add(self, entries: list[CatalogEntry]) -> int:
        """Append the records that differ from the stored ones. Returns how many."""

        current = self.entries()
        fresh = [e for e in entries if current.get(e.number) != e]
        if not fresh:
            return 0
        self.store.dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for entry in fresh:
                handle.write(json.dumps(entry.to_json(), sort_keys=True) + "\n")
        return len(fresh)

    def cursor(self) -> str:
        if not self._cursor_path.exists():
            return ""
        return self._cursor_path.read_text(encoding="utf-8").strip()

    def set_cursor(self, value: str) -> None:
        self.store.dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(self._cursor_path, value)

    def fixed_by(
        self, number: int, entries: dict[int, CatalogEntry] | None = None
    ) -> list[CatalogEntry]:
        """Merged pull requests whose description closes this issue, oldest first."""

        entries = self.entries() if entries is None else entries
        pulls = [
            entry
            for entry in entries.values()
            if entry.is_pr and entry.merged_at and number in entry.closes
        ]
        return sorted(pulls, key=lambda entry: entry.merged_at)

    def pull_files(self, number: int) -> list[str] | None:
        """The files a pull request changed, if fetched before."""

        return self._files().get(str(number))

    def save_pull_files(self, number: int, paths: list[str]) -> None:
        files = self._files()
        files[str(number)] = paths
        self.store.dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(self._files_path, json.dumps(files, sort_keys=True))

    def _files(self) -> dict[str, list[str]]:
        if not self._files_path.exists():
            return {}
        return json.loads(self._files_path.read_text(encoding="utf-8"))


def _write_atomic(path, text: str) -> None:
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def sync_catalog(
    client: GitHubClient,
    store: ThreadStore,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> int:
    """Bring the catalog up to date. Returns how many records were written.

    Threads are listed oldest update first, so an interrupted first sync
    resumes where it stopped. GitHub's ``since`` includes the cursor's own
    second, so the threads at the boundary are listed twice and written once.
    """

    catalog = Catalog(store)
    cursor = catalog.cursor()
    written = 0
    while True:
        path = f"repos/{store.repo}/issues?state=all&sort=updated&direction=asc"
        if cursor:
            path += f"&since={cursor}"
        items = client.pages(path, max_pages=_PAGES_PER_REQUEST_ROUND)
        written += catalog.add([entry_from_item(item) for item in items])
        newest = max((item.get("updated_at") or "" for item in items), default="")
        full_round = len(items) >= 100 * _PAGES_PER_REQUEST_ROUND
        if newest and newest > cursor:
            cursor = newest
            catalog.set_cursor(cursor)
        elif full_round:
            break  # a full round that never moved the cursor: stop, do not loop
        if on_progress:
            on_progress(f"{written} threads catalogued, updated up to {cursor}")
        if not full_round:
            break
    return written


def fetch_pull_files(client: GitHubClient, repo: str, number: int) -> list[str]:
    """The paths a pull request changed, from GitHub's file listing."""

    listed = client.pages(f"repos/{repo}/pulls/{number}/files", max_pages=3)
    return [item["filename"] for item in listed if item.get("filename")]


__all__ = [
    "Catalog",
    "CatalogEntry",
    "entry_from_item",
    "fetch_pull_files",
    "sync_catalog",
]
