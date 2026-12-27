# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Keep a local Wiki on the working tree while it changes.

A local Wiki reads source through a binding captured when the server started;
once a file changes, those reads are refused, so the source panel and code
annotations stopped working after the first applied change or editor save.

``WorktreeFollower`` watches the checkout (``git status``, ignoring
``.codenib/``). When it has changed and stayed still for one poll, it runs
the same ``codenib index`` the Wiki was started with, and then the caller
publishes a new bundle generation and carries forward the written pages whose
files did not change. A failed update is not retried until the tree changes
again.

An update can take minutes and most of the machine. It runs at a low priority,
so code navigation, which follows each edit by itself (``code_nav``), and the
person's own work go first; and where updates are slow, it waits for a longer
pause than the one between two edits.
"""

from __future__ import annotations

import datetime as _dt
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence, Set, Tuple

from ..log_utils import get_logger

logger = get_logger(__name__)

Tree = Dict[str, object]
IGNORED_PREFIXES = (".codenib/",)
#: The longest an update waits for the edits to pause.
MAX_PAUSE_SECONDS = 20.0
#: An update shorter than this waits for no longer pause than one poll.
SLOW_UPDATE_SECONDS = 10.0


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class WorktreeFollower:
    def __init__(
        self,
        repo: Path,
        argv: Sequence[str],
        *,
        on_updated: Callable[[Set[str]], None],
        before_update: Optional[Callable[[], None]] = None,
        interval: float = 2.0,
        log_path: Optional[Path] = None,
        timeout: float = 3600.0,
        stale: bool = False,
        first_argv: Sequence[str] = (),
        fallback_argv: Sequence[str] = (),
    ):
        self.repo = Path(repo)
        self.argv = list(argv)
        #: Run and published once before ``argv``, for what is wanted soonest.
        self.first_argv = list(first_argv)
        #: Run instead when ``argv`` fails: from then on, or only this time if
        #: files changed while it ran.
        self.fallback_argv = list(fallback_argv)
        self.on_updated = on_updated
        self.before_update = before_update
        self.interval = interval
        self.log_path = log_path
        self.timeout = timeout
        #: "current", "updating" or "failed", for the page to show.
        self.state = "current"
        self.error = ""
        self.updated_at = ""
        self.changed: Set[str] = set()
        # Stale: the index lacks views it should have, so the first poll
        # brings it up to date even though no file changed.
        self._indexed: Tree = {} if stale else self.tree()
        self._pending: Optional[Tree] = None
        self._pending_since = 0.0
        #: How long the last update took.
        self._took = 0.0
        self._failed: Optional[Tree] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- reading the checkout ---------------------------------------------

    def _git(self, *args: str) -> Tuple[int, str]:
        completed = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
        return completed.returncode, completed.stdout

    def _stat(self, path: str) -> Optional[Tuple[int, int]]:
        try:
            stat = (self.repo / path).stat()
        except OSError:
            return None  # deleted
        return stat.st_mtime_ns, stat.st_size

    def _named_exactly(self, path: str, listed: Dict[Path, Set[str]]) -> bool:
        """Whether the disk spells ``path`` this way, case included."""

        # A case-insensitive file system also finds a file renamed in case only.
        folder = self.repo
        try:
            for part in Path(path).parts:
                if folder not in listed:
                    listed[folder] = set(os.listdir(folder))
                if part not in listed[folder]:
                    return False
                folder = folder / part
        except OSError:
            return False  # unreadable, so count the file as changed
        return True

    def tree(self) -> Tree:
        """HEAD and every changed or new file with its time and size."""

        code, head = self._git("rev-parse", "HEAD")
        tree: Tree = {"HEAD": head.strip() if code == 0 else ""}
        # Without rename detection a moved file is listed under both paths.
        code, status = self._git(
            "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"
        )
        if code != 0:
            return tree
        for record in status.split("\0"):
            path = record[3:]
            if path and not path.startswith(IGNORED_PREFIXES):
                tree[path] = self._stat(path)
        return tree

    def _committed_between(self, old: str, new: str) -> Set[str]:
        """Paths whose content differs between two commits."""

        code, diff = self._git(
            "diff", "--raw", "--no-abbrev", "--no-renames", "-z", old, new
        )
        if code != 0:
            return set()
        # Each entry is ":mode mode blob blob status", then the path. The last
        # separator leaves one unpaired empty field.
        fields = diff.split("\0")
        return {
            path
            for entry, path in zip(fields[::2], fields[1::2], strict=False)
            if entry.split()[2] != entry.split()[3]  # not only the mode
        }

    def changed_between(self, old: Tree, new: Tree) -> Set[str]:
        """Files that may not be as they were when ``old`` was indexed."""

        paths = set(old) | set(new)
        if old.get("HEAD") != new.get("HEAD") and old.get("HEAD") and new.get("HEAD"):
            paths |= self._committed_between(str(old["HEAD"]), str(new["HEAD"]))
        changed = set()
        listed: Dict[Path, Set[str]] = {}  # list each folder once
        for path in paths - {"HEAD"}:
            if path.startswith(IGNORED_PREFIXES):
                continue
            # A file listed in ``old`` is compared with that record, so
            # committing it changes nothing. Any other path was clean then.
            if path in old:
                now = new[path] if path in new else self._stat(path)
                if now == old[path] and (
                    now is None or self._named_exactly(path, listed)
                ):
                    continue
            changed.add(path)
        return changed

    # -- updating ----------------------------------------------------------

    def step(self) -> bool:
        """One poll; True when the Wiki was brought up to date."""

        current = self.tree()
        if current == self._indexed:
            self._pending = None
            if self.state == "failed":
                self.state, self.error = "current", ""
            return False
        if current == self._failed:
            return False
        if current != self._pending:
            # Wait for the tree to hold still for one poll before indexing.
            self._pending, self._pending_since = current, time.monotonic()
            return False
        slow = self._took >= SLOW_UPDATE_SECONDS
        pause = min(self._took / 4, MAX_PAUSE_SECONDS) if slow else 0.0
        if time.monotonic() - self._pending_since < pause:
            return False
        changed = self.changed_between(self._indexed, current)
        self.state, self.changed = "updating", changed
        started = time.monotonic()
        try:
            if self.before_update is not None:
                self.before_update()
            if self.first_argv:
                first, self.first_argv = self.first_argv, []
                if self._run(first).returncode == 0:
                    self.on_updated(changed)
            completed = self._run(self.argv)
            if completed.returncode != 0 and self.fallback_argv:
                # An optional view (the symbol graph) could not be built
                # here: keep following the tree without it.
                logger.warning(
                    "Indexing failed (exit %d); following without the optional views",
                    completed.returncode,
                )
                fallback = self.fallback_argv
                # An index is not published when a file changed under it, as
                # files do while an agent works. That says nothing about the
                # next run, which that same change starts.
                if self.tree() == current:
                    self.argv, self.fallback_argv = fallback, []
                completed = self._run(fallback)
            if completed.returncode != 0:
                raise RuntimeError(
                    f"updating the index failed (exit {completed.returncode})"
                )
            self.on_updated(changed)
        except Exception as exc:  # noqa: BLE001 - the Wiki keeps serving
            logger.warning("Could not follow the working tree: %s", exc)
            self.state, self.error = "failed", str(exc)
            self._failed = current
            return False
        self._took = time.monotonic() - started
        self._indexed, self._pending, self._failed = current, None, None
        self.state, self.error, self.updated_at = "current", "", _now()
        logger.info("Wiki updated for %d changed file(s)", len(changed))
        return True

    def _run(self, argv: Sequence[str]) -> "subprocess.CompletedProcess[bytes]":
        log = open(self.log_path, "a") if self.log_path else subprocess.DEVNULL
        polite = ["nice", "-n", "10"] if shutil.which("nice") else []
        try:
            process = subprocess.Popen(
                [*polite, *argv],
                cwd=str(self.repo),
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    code = process.wait(timeout=0.2)
                    return subprocess.CompletedProcess(list(argv), code)
                except subprocess.TimeoutExpired:
                    if self._stop.is_set() or time.monotonic() > deadline:
                        self._end(process)
                        raise RuntimeError("updating the index was stopped") from None
        finally:
            if self.log_path:
                log.close()  # type: ignore[union-attr]

    @staticmethod
    def _end(process: "subprocess.Popen[bytes]") -> None:
        """Stop an update as Ctrl-C would, so it ends what it started."""

        if os.name == "posix":
            process.send_signal(signal.SIGINT)
        else:  # pragma: no cover - Windows runner
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def status(self) -> Dict[str, object]:
        return {
            "state": self.state,
            "error": self.error,
            "updated_at": self.updated_at,
            "changed": sorted(self.changed)[:50],
        }

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.step()
            except Exception:  # noqa: BLE001 - keep watching
                logger.exception("worktree follower step failed")

    def start(self) -> "WorktreeFollower":
        self._thread = threading.Thread(
            target=self._loop, name="codenib-worktree", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            # An update under way is ended with the service, not left behind.
            self._thread.join(timeout=8)
