# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Shared state of the agents working in one repository.

It lives in the git common directory (``<common>/codenib/work/``), which every
worktree of the repository shares and git never commits, so an agent in any
checkout reads what the others wrote without anyone registering anything::

    checkouts/<key>.json   what each checkout is doing, last seen
    merged.jsonl           work that reached the trunk, newest last
    sessions/<id>.json     what each agent session was already told
    cache/<key>.json       parsed changes, keyed by a fingerprint
    pages.json             the Wiki's page citations, when a Wiki has run

Each file is written whole and atomically; ``merged.jsonl`` grows under a lock.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator, Optional

try:  # POSIX; on other platforms writes still are atomic, only unlocked
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

WORK_SUBDIR = Path("codenib") / "work"
#: Intents and notes longer than this are cut: they are a headline, not a log.
MAX_INTENT = 400
#: Merged records older than this are dropped when the log is rewritten.
MERGED_KEEP_DAYS = 30


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: str) -> Optional[_dt.datetime]:
    try:
        return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=_dt.timezone.utc
        )
    except (TypeError, ValueError):
        return None


def age(value: str, now: Optional[_dt.datetime] = None) -> str:
    """``3 min ago`` style, for agents and people."""

    when = parse_time(value)
    if when is None:
        return "at an unknown time"
    seconds = max(
        0, int(((now or _dt.datetime.now(_dt.timezone.utc)) - when).total_seconds())
    )
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    if seconds < 172800:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


def checkout_key(path: Path | str) -> str:
    resolved = str(Path(path).resolve())
    return hashlib.sha256(resolved.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def clip(text: str, limit: int = MAX_INTENT) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


class WorkStore:
    """The ``codenib/work`` directory of one repository's git common dir."""

    def __init__(self, common: Path | str):
        self.common = Path(common)
        self.dir = self.common / WORK_SUBDIR

    # ------------------------------------------------------------ checkouts

    def _checkout_path(self, path: Path | str) -> Path:
        return self.dir / "checkouts" / f"{checkout_key(path)}.json"

    def checkout(self, path: Path | str) -> Optional[dict]:
        data = _read_json(self._checkout_path(path))
        return data if isinstance(data, dict) else None

    def save_checkout(self, entry: dict) -> dict:
        _write_json(self._checkout_path(entry["path"]), entry)
        return entry

    def update_checkout(self, path: Path | str, **values: Any) -> dict:
        entry = self.checkout(path) or {"path": str(Path(path).resolve())}
        entry.update({k: v for k, v in values.items() if v is not None})
        return self.save_checkout(entry)

    def remove_checkout(self, path: Path | str) -> None:
        with contextlib.suppress(OSError):
            self._checkout_path(path).unlink()

    def checkouts(self) -> list[dict]:
        found = []
        for item in sorted((self.dir / "checkouts").glob("*.json")):
            data = _read_json(item)
            if isinstance(data, dict) and data.get("path"):
                found.append(data)
        return found

    # --------------------------------------------------------------- merged

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / ".lock", "a+", encoding="utf-8") as handle:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)

    def append_merged(self, record: dict) -> None:
        """Add one record; call it while holding ``lock``."""

        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "merged.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def merged(self, days: Optional[int] = None) -> list[dict]:
        try:
            lines = (self.dir / "merged.jsonl").read_text("utf-8").splitlines()
        except OSError:
            return []
        cutoff = None
        if days is not None:
            cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=days)
        found = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            when = parse_time(str(record.get("at") or ""))
            if cutoff is not None and (when is None or when < cutoff):
                continue
            found.append(record)
        return found

    # ------------------------------------------------------------- sessions

    def _session_path(self, session: str) -> Path:
        name = hashlib.sha256(session.encode("utf-8", "surrogateescape")).hexdigest()[
            :24
        ]
        return self.dir / "sessions" / f"{name}.json"

    def session(self, session: str) -> dict:
        data = _read_json(self._session_path(session))
        return data if isinstance(data, dict) else {}

    def save_session(self, session: str, data: dict) -> None:
        data = dict(data)
        data["updated"] = utc_now()
        _write_json(self._session_path(session), data)

    # ---------------------------------------------------------------- cache

    def cache_file(self, path: Path | str) -> Path:
        return self.dir / "cache" / f"{checkout_key(path)}.json"

    # ---------------------------------------------------------------- pages

    def pages(self) -> Optional[dict]:
        data = _read_json(self.dir / "pages.json")
        return (
            data
            if isinstance(data, dict) and isinstance(data.get("pages"), list)
            else None
        )

    def save_pages(
        self, pages: list[dict], *, commit: str = "", repo: str = ""
    ) -> bool:
        """Keep the Wiki's page citations for checkouts to read. True if changed."""

        clean = []
        for page in pages:
            citations = [
                {
                    "file": str(c.get("file") or ""),
                    "start_line": c.get("start_line") or 0,
                    "end_line": c.get("end_line") or c.get("start_line") or 0,
                    "type": c.get("type") or "",
                }
                for c in page.get("citations") or []
                if c.get("file")
            ]
            clean.append(
                {
                    "id": str(page["id"]),
                    "title": str(page.get("title") or page["id"]),
                    "citations": citations,
                }
            )
        data = {"commit": commit, "repo": repo, "pages": clean}
        current = self.pages()
        if current is not None and {k: current.get(k) for k in data} == data:
            return False
        data["saved"] = utc_now()
        _write_json(self.dir / "pages.json", data)
        return True


__all__ = [
    "MAX_INTENT",
    "WorkStore",
    "age",
    "checkout_key",
    "clip",
    "parse_time",
    "utc_now",
]
