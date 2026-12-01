# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A project's GitHub Wiki as an optional source of documents.

Some projects keep their guides in the GitHub Wiki (``<repo>.wiki.git``)
rather than in the repository. When a local clone of it is configured, or
fetching is explicitly enabled, its pages join the repository's documents
with source ``github_wiki`` and the commit they were read at.

Fetching never prompts for credentials and never blocks a page: it runs in
the background with a time limit, at most once an hour per repository, and
a failure (no wiki, no network, a private repository) leaves the documents
as they were.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from ..log_utils import get_logger
from .repo_docs import DOC_SUFFIXES, MAX_BYTES, PREFIX, RepoDoc, _title

logger = get_logger(__name__)

SOURCE = "github_wiki"
MAX_WIKI_DOCS = 40
FETCH_TIMEOUT_S = 30
REFRESH_INTERVAL_S = 3600
_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_CHROME = {"_sidebar", "_footer", "_header"}
_SIDEBAR_LINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]|\]\(([^)#\s]+)\)")


def wiki_remote(repository: str) -> Optional[str]:
    """``https://github.com/<owner>/<repo>.wiki.git`` for an ``owner/repo``."""

    name = (repository or "").strip().removesuffix(".git")
    return f"https://github.com/{name}.wiki.git" if _SLUG.match(name) else None


def _git(args: List[str], *, cwd: Optional[Path] = None, timeout: float) -> str:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
    }
    result = subprocess.run(
        ["git", "-c", "credential.helper=", "-c", "core.askPass=", *args],
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        check=True,
    )
    return result.stdout.strip()


def head_commit(clone: Path | str) -> str:
    try:
        return _git(["rev-parse", "HEAD"], cwd=Path(clone), timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""


def sync_wiki(
    target: Path | str, url: str, *, timeout: float = FETCH_TIMEOUT_S
) -> Optional[str]:
    """Clone or update the wiki at *url* into *target*; its commit, or None.

    A shallow fetch of the default branch, without credentials. Any failure
    returns None and leaves an existing clone untouched.
    """

    target = Path(target)
    try:
        if (target / ".git").is_dir():
            _git(
                ["fetch", "--depth", "1", "--quiet", "origin"],
                cwd=target,
                timeout=timeout,
            )
            _git(
                ["reset", "--hard", "--quiet", "FETCH_HEAD"],
                cwd=target,
                timeout=timeout,
            )
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            shutil.rmtree(partial, ignore_errors=True)
            _git(
                ["clone", "--depth", "1", "--quiet", url, str(partial)],
                timeout=timeout,
            )
            partial.rename(target)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("GitHub Wiki unavailable at %s: %s", url, exc)
        return None
    return head_commit(target) or None


def _page_id(relative: str) -> str:
    stem = re.sub(r"\.(md|markdown|mdx|rst)$", "", relative, flags=re.IGNORECASE)
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    # A double dash never occurs in a repository document's id.
    return f"{PREFIX}wiki--{slug or 'home'}"


def wiki_docs(clone: Path | str, *, limit: int = MAX_WIKI_DOCS) -> List[RepoDoc]:
    """The pages of a wiki clone: Home, then the sidebar's order, then by name."""

    root = Path(clone)
    if not root.is_dir():
        return []
    pages: Dict[str, Path] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if (
            path.is_file()
            and path.suffix.lower() in DOC_SUFFIXES
            and path.stem.lower() not in _CHROME
            and path.stat().st_size <= MAX_BYTES
        ):
            pages[path.stem.lower().replace(" ", "-")] = path
    order: List[str] = ["home"]
    sidebar = next(
        (
            root / f"_Sidebar{suffix}"
            for suffix in DOC_SUFFIXES
            if (root / f"_Sidebar{suffix}").is_file()
        ),
        None,
    )
    if sidebar is not None:
        try:
            text = sidebar.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for match in _SIDEBAR_LINK.finditer(text):
            target = (match.group(1) or match.group(2) or "").strip()
            target = re.sub(r"\.(md|markdown|mdx|rst)$", "", target.rsplit("/", 1)[-1])
            order.append(target.lower().replace(" ", "-"))
    rank = {name: index for index, name in reversed(list(enumerate(order)))}
    revision = head_commit(root)
    docs: List[RepoDoc] = []
    for _key, path in sorted(
        pages.items(), key=lambda item: (rank.get(item[0], len(order)), item[0])
    )[:limit]:
        relative = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        title = _title(path, text)
        if title == "README" or title.lower() == path.stem.lower():
            title = path.stem.replace("-", " ")
        docs.append(
            RepoDoc(
                id=_page_id(relative),
                title=title[:120],
                path=relative,
                source=SOURCE,
                root=str(root),
                revision=revision,
            )
        )
    return docs


class GithubWikiSource:
    """One repository's GitHub Wiki: a configured clone, or a fetched one.

    ``docs()`` never waits for the network. With fetching enabled it starts a
    background sync when the clone is missing or older than an hour; the
    pages appear once it finishes.
    """

    def __init__(
        self,
        *,
        clone: Path | str,
        url: Optional[str] = None,
        fetch: bool = False,
        interval: float = REFRESH_INTERVAL_S,
    ) -> None:
        self.clone = Path(clone)
        self.url = url
        self.fetch = bool(fetch and url)
        self.interval = interval
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._attempted = 0.0

    def refresh(self, *, wait: bool = False) -> None:
        """Start a sync unless one ran within the interval."""

        if not self.fetch:
            return
        with self._lock:
            now = time.monotonic()
            busy = self._thread is not None and self._thread.is_alive()
            if busy or (self._attempted and now - self._attempted < self.interval):
                thread = self._thread
            else:
                self._attempted = now
                thread = threading.Thread(
                    target=sync_wiki,
                    args=(self.clone, self.url),
                    name="codenib-github-wiki",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
        if wait and thread is not None:
            thread.join(FETCH_TIMEOUT_S + 5)

    def docs(self) -> List[RepoDoc]:
        self.refresh()
        return wiki_docs(self.clone)


__all__ = [
    "GithubWikiSource",
    "SOURCE",
    "head_commit",
    "sync_wiki",
    "wiki_docs",
    "wiki_remote",
]
