# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Who is changing what across the checkouts of one repository.

The board is computed on demand from git: each worktree's change since its
base, resolved to symbols, plus what agents recorded about themselves in the
shared store. Two checkouts *overlap* when they change the same symbol
(strong) or the same product source file elsewhere (weak). Tests, docs,
fixtures and generated files never make two changes overlap.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Optional

from ..threads.anchor import is_source_path
from ..threads.touched import language_for_path
from .changes import (
    Changes,
    checkout_changes,
    file_spans,
    regions_meet,
    symbol_path,
    symbols_at,
)
from .git import (
    Worktree,
    apart_from,
    best_base,
    common_dir,
    content_merged,
    given_edits,
    is_ancestor,
    merge_heads,
    same_as_in,
    start_of,
    toplevel,
    trunk_refs,
)
from .git import uncommitted as uncommitted_files
from .git import worktrees
from .store import WorkStore, utc_now

#: CodeNib's own notes never count as a change to the code.
_PRIVATE_PREFIXES = (".codenib/",)
_WHOLE_FILE_TYPES = {"header", "file", "module"}
#: Merged work older than this is not brought up when editing.
MERGED_RECENT_DAYS = 14


def _private(path: str) -> bool:
    return path.startswith(_PRIVATE_PREFIXES)


def _without_private(changes: Changes) -> Changes:
    if not any(_private(p) for p in changes.files):
        return changes
    return Changes(
        files=[p for p in changes.files if not _private(p)],
        symbols=[s for s in changes.symbols if not _private(symbol_path(s))],
        ranges={k: v for k, v in changes.ranges.items() if not _private(k)},
        untracked=[p for p in changes.untracked if not _private(p)],
        added=[p for p in changes.added if not _private(p)],
    )


def pages_reached(
    pages: Iterable[dict], ranges: dict[str, list[list[int]]], limit: int = 0
) -> list[dict]:
    """Wiki pages whose citations reach a changed line: ``[{id, title, files}]``.

    A citation counts when its range contains a changed line; a file's header
    or a whole-file citation does not, so a page that merely mentions a busy
    file is not reached by every change to it.
    """

    found = []
    for page in pages:
        hits: dict[str, int] = {}
        for citation in page.get("citations") or ():
            name = citation.get("file") or ""
            spans = ranges.get(name)
            if not spans or citation.get("type") in _WHOLE_FILE_TYPES:
                continue
            start = citation.get("start_line") or 0
            end = citation.get("end_line") or start
            if not start:
                continue
            for a, b in spans:
                if start <= b and a <= end:
                    hits[name] = hits.get(name, 0) + 1
        if hits:
            found.append(
                {
                    "id": page["id"],
                    "title": page.get("title") or page["id"],
                    "files": sorted(hits),
                    "_weight": sum(hits.values()),
                }
            )
    found.sort(key=lambda p: (-p.pop("_weight"), p["title"]))
    return found[:limit] if limit else found


@dataclass
class Checkout:
    """One worktree and what it has changed."""

    worktree: Worktree
    base: str
    changes: Changes
    entry: dict = field(default_factory=dict)
    here: bool = False
    #: Its committed work is already in the trunk (a squash or rebase merge).
    merged: bool = False
    #: The peer machine it is on (see ``peers``); "" for this machine's own.
    remote: str = ""
    #: How to reach that machine over ssh, when this machine syncs with it.
    host: str = ""
    _uncommitted: Optional[set[str]] = field(default=None, repr=False)

    def uncommitted(self) -> set[str]:
        """Files it has changed but not committed."""

        if self._uncommitted is None:
            found = uncommitted_files(self.path)
            self._uncommitted = set(self.changes.files) if found is None else found
        return self._uncommitted

    @property
    def path(self) -> Path:
        return self.worktree.path

    @property
    def label(self) -> str:
        if self.remote:
            return f"{self.remote}:{self.worktree.label}"
        return self.worktree.label

    @property
    def where(self) -> str:
        """Its path, with the machine for a peer's checkout."""

        return f"{self.remote}:{self.path}" if self.remote else str(self.path)

    def git_command(self, args: str) -> str:
        """The shell command that runs ``git <args>`` in this checkout."""

        command = f"git -C {self.path} {args}"
        if not self.remote:
            return command
        if self.host:
            return f"ssh {self.host} {shlex.quote(command)}"
        return ""

    @property
    def busy(self) -> bool:
        return not self.changes.empty

    @property
    def intent(self) -> str:
        return str(self.entry.get("intent") or "")

    @property
    def agent(self) -> str:
        return str(self.entry.get("agent") or "")

    @property
    def active(self) -> str:
        return str(self.entry.get("active") or "")

    def to_json(self, pages: Optional[list[dict]] = None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": str(self.path),
            "branch": self.worktree.branch,
            "label": self.label,
            "main": self.worktree.main,
            "here": self.here,
            "remote": self.remote,
            "head": self.worktree.head,
            "base": self.base,
            "intent": self.intent,
            "agent": self.agent,
            "active": self.active,
            "files": self.changes.files,
            "symbols": self.changes.symbols,
        }
        if pages is not None:
            data["pages"] = pages_reached(pages, self.changes.ranges)
        return data


@dataclass
class Overlap:
    checkout: Checkout
    symbols: list[str]
    files: list[str]  # shared source files with no shared symbol

    def to_json(self) -> dict[str, Any]:
        return {
            "path": str(self.checkout.path),
            "label": self.checkout.label,
            "symbols": self.symbols,
            "files": self.files,
        }


@dataclass
class EditHit:
    """Something another agent did to the code about to be edited."""

    kind: str  # "in_progress" | "merged"
    label: str
    path: str  # the other checkout ("" for merged work)
    file: str
    symbols: list[str]
    intent: str = ""
    base: str = ""
    when: str = ""
    record: dict = field(default_factory=dict)
    key: str = ""
    #: The first base line where ``git merge`` will stop on this file.
    conflict_line: Optional[int] = None
    #: Whether the two sides' lines were compared (only on a common base).
    compared: bool = False
    #: The command that shows the other change to this file; "" if none can.
    show: str = ""

    @property
    def _owner(self) -> str:
        return self.path or f"merged\0{self.record.get('head', '')}"

    @property
    def keys(self) -> list[str]:
        """One key per symbol, file or conflict, so that each is told once."""

        keys = [f"{self._owner}\0{symbol}" for symbol in self.symbols]
        if self.conflict_line is not None:
            keys.append(f"{self._owner}\0{self.file}\0conflict")
        return keys or [f"{self._owner}\0{self.file}"]

    def only(self, keys: set[str]) -> Optional["EditHit"]:
        """This hit cut to what has a key in ``keys``, if anything."""

        if not self.symbols and self.conflict_line is None:
            return self if self.keys[0] in keys else None
        symbols = [s for s in self.symbols if f"{self._owner}\0{s}" in keys]
        conflict = f"{self._owner}\0{self.file}\0conflict" in keys
        if not symbols and not conflict:
            return None
        return replace(
            self,
            symbols=symbols,
            conflict_line=self.conflict_line if conflict else None,
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "path": self.path,
            "file": self.file,
            "symbols": self.symbols,
            "intent": self.intent,
            "base": self.base,
            "when": self.when,
            "conflict_line": self.conflict_line,
        }


@dataclass
class Board:
    root: Path
    common: Path
    store: WorkStore
    trunk: list[str]
    checkouts: list[Checkout]
    #: Those that ``here`` is not told of (see ``apart_from``).
    apart: list[Path] = field(default_factory=list)
    _has_work: dict = field(default_factory=dict, repr=False)

    @property
    def here(self) -> Optional[Checkout]:
        return next((c for c in self.checkouts if c.here), None)

    @property
    def main(self) -> Optional[Checkout]:
        return next((c for c in self.checkouts if c.worktree.main), None)

    def busy(self) -> list[Checkout]:
        return [c for c in self.checkouts if c.busy]

    def has_work_of(self, of: Checkout, other: Checkout) -> bool:
        """Whether ``of`` has merged the commits ``other`` made since its base."""

        head, mine = other.worktree.head, of.worktree.head
        if not head or not mine or head == other.base:
            return False
        key = (head, str(of.path))
        if key not in self._has_work:
            # A merge in progress counts: its other side is what is being merged.
            tips = [mine] + merge_heads(of.path)
            self._has_work[key] = any(is_ancestor(self.root, head, tip) for tip in tips)
        return self._has_work[key]

    def settled(self, of: Checkout, other: Checkout, file: str) -> bool:
        """``other``'s change to ``file`` is all committed and merged into ``of``.

        Then the two share that change rather than meet in it, as when one
        checkout merges another's branch to put the work together. So do they
        when ``of`` was made with ``other``'s edits and they stand unchanged.
        """

        if not other.remote:
            given = given_edits(of.path)
            if given and same_as_in(other.path, given, file):
                return True
        return self.has_work_of(of, other) and file not in other.uncommitted()

    def others(self) -> list[Checkout]:
        return [c for c in self.busy() if not c.here and not self._kept_apart(c)]

    def _kept_apart(self, other: Checkout) -> bool:
        return bool(self.apart) and other.path.resolve() in self.apart

    def overlaps(self, of: Optional[Checkout] = None) -> list[Overlap]:
        of = of or self.here
        if of is None or not of.busy:
            return []
        mine_symbols = {s for s in of.changes.symbols if is_source_path(symbol_path(s))}
        mine_files = {f for f in of.changes.files if is_source_path(f)}
        found = []
        for other in self.busy():
            if other is of or (of.here and self._kept_apart(other)):
                continue
            shared = sorted(
                s
                for s in mine_symbols & set(other.changes.symbols)
                if not self.settled(of, other, symbol_path(s))
            )
            covered = {symbol_path(s) for s in shared}
            files = sorted(
                f
                for f in (mine_files & set(other.changes.files)) - covered
                if not self.settled(of, other, f)
            )
            if shared or files:
                found.append(Overlap(other, shared, files))
        found.sort(key=lambda o: (-len(o.symbols), -len(o.files), o.checkout.label))
        return found

    def pages(self) -> Optional[list[dict]]:
        data = self.store.pages()
        return data["pages"] if data else None

    def to_json(self) -> dict[str, Any]:
        pages = self.pages()
        here = self.here
        return {
            "root": str(self.root),
            "trunk": self.trunk,
            "wiki_pages": pages is not None,
            "checkouts": [c.to_json(pages) for c in self.checkouts],
            "overlaps": [o.to_json() for o in self.overlaps(here)] if here else [],
        }

    # ----------------------------------------------------------- edit check

    def check_edit(self, file: str, ranges: list[tuple[int, int]]) -> list[EditHit]:
        """What other agents are doing, or did, to the code at ``file:ranges``.

        ``ranges`` are 1-based lines of the file as it is in this checkout.
        Two kinds of hit: another checkout is changing the same symbol now, or
        work merged into the trunk changed it and this checkout does not have
        that work yet.
        """

        here = self.here
        if here is None or _private(file):
            return []
        mine = symbols_at(file_spans(here.path, file), ranges)
        # Without symbols to compare, only two cases say the changes meet: both
        # create the same new file, or both edit a source file that has no
        # symbols at all (a config file). An import line in a code file does not.
        file_level = is_source_path(file) and (
            not (here.path / file).exists() or language_for_path(file) is None
        )
        return self._hits(file, mine, file_level)

    def check_changes(self) -> list[EditHit]:
        """Where this checkout's change, as it stands, meets other agents' work.

        The same two kinds of hit as ``check_edit``, for every file this
        checkout has changed, however it was changed: an edit tool, a shell
        command or a script. With a checkout on the same base, any file whose
        changed lines meet theirs is a hit too, whatever kind of file it is,
        since ``git merge`` will stop there.
        """

        here = self.here
        if here is None or not here.busy:
            return []
        hits: list[EditHit] = []
        for file in sorted(set(here.changes.files) | set(here.changes.regions)):
            if _private(file):
                continue
            source = is_source_path(file)
            mine = set(here.changes.symbols_in(file)) if source else set()
            file_level = source and (
                file in here.changes.added or language_for_path(file) is None
            )
            regions = here.changes.regions.get(file) or []
            hits.extend(self._hits(file, mine, file_level, regions))
        return hits

    def _hits(
        self,
        file: str,
        mine: set[str],
        file_level: bool,
        regions: Optional[list[list[int]]] = None,
    ) -> list[EditHit]:
        here = self.here
        assert here is not None
        hits: list[EditHit] = []
        for other in self.others():
            if file not in other.changes.files and file not in other.changes.regions:
                continue
            if self.settled(here, other, file):
                continue
            compared = (
                regions is not None and bool(other.base) and other.base == here.base
            )
            line = None
            if compared and regions:
                line = regions_meet(regions, other.changes.regions.get(file) or [])
            shared = sorted(mine & set(other.changes.symbols_in(file)))
            whole = not shared and file_level and file in other.changes.files
            if not (shared or whole or line is not None):
                continue
            hits.append(
                EditHit(
                    "in_progress",
                    other.label,
                    other.where,
                    file,
                    shared,
                    other.intent,
                    other.base,
                    other.active,
                    conflict_line=line,
                    compared=compared,
                    show=other.git_command(
                        f"diff {other.base[:12] if other.base else 'HEAD'} -- {file}"
                    ),
                )
            )
        head = here.worktree.head
        for record in reversed(self.store.merged(days=MERGED_RECENT_DAYS)):
            shared = sorted(mine & set(record.get("symbols") or ()))
            if not shared or not record.get("head"):
                continue
            if head and content_merged(self.root, record["head"], head):
                continue  # this checkout already has that work, merged or rebased
            if record.get("path") and Path(record["path"]) == here.path:
                continue
            hits.append(
                EditHit(
                    "merged",
                    str(record.get("branch") or record.get("label") or "a branch"),
                    "",
                    file,
                    shared,
                    str(record.get("intent") or ""),
                    when=str(record.get("at") or ""),
                    record=record,
                    key=f"merged\0{record['head']}\0" + "\0".join(shared),
                )
            )
        return hits


def load_board(cwd: Path | str, *, record: bool = True) -> Optional[Board]:
    """The board of the repository ``cwd`` is in; ``None`` outside git.

    With ``record``, merged work is written back first (see ``merged``) and
    each busy checkout's change is saved in the store, so it can still be
    reported after its worktree is gone.
    """

    root = toplevel(cwd)
    common = common_dir(cwd) if root else None
    if root is None or common is None:
        return None
    store = WorkStore(common)
    refs = trunk_refs(root)
    checkouts: list[Checkout] = []
    for tree in worktrees(root):
        if tree.bare or tree.prunable or not tree.head or not tree.path.is_dir():
            continue
        base = (best_base(root, tree.head, refs) if refs else None) or tree.head
        merged = False
        if base != tree.head and any(
            content_merged(root, tree.head, ref) for ref in refs
        ):
            # Already in the trunk; only what is not committed is still work.
            base, merged = tree.head, True
        base = start_of(tree.path, base)
        changes = _without_private(
            checkout_changes(tree.path, base, store.cache_file(tree.path))
        )
        here = tree.path.resolve() == root
        checkouts.append(
            Checkout(
                tree,
                base,
                changes,
                store.checkout(tree.path) or {},
                here=here,
                merged=merged,
            )
        )
    apart = [path.resolve() for path in apart_from(root)]
    board = Board(root, common, store, refs, checkouts, apart)
    if record:
        from .merged import reconcile

        reconcile(board)
        now = utc_now()
        for checkout in checkouts:
            if not checkout.busy:
                continue
            checkout.entry = store.update_checkout(
                checkout.path,
                branch=checkout.worktree.branch,
                head=checkout.worktree.head,
                base=checkout.base,
                files=checkout.changes.files,
                symbols=checkout.changes.symbols,
                ranges=checkout.changes.ranges,
                seen=now,
            )
    # Checkouts on other machines, as the last sync brought them; read only.
    from .peers import remote_checkouts

    board.checkouts.extend(remote_checkouts(store))
    return board


__all__ = [
    "Board",
    "Checkout",
    "EditHit",
    "MERGED_RECENT_DAYS",
    "Overlap",
    "load_board",
    "pages_reached",
]
