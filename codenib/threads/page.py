# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""One pull request, or one issue, as a single HTML file to send to someone.

The other commands prepare a thread for an agent, inside a token budget. This
one prepares it for a person who was not there: where it stands, why it was
opened, what it changes with each review comment beside its lines, and what
was said. The file needs no account, runs no script and loads nothing.

Everything on the page comes from GitHub, read once when the page is made. No
model is asked, and what GitHub does not say is not guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from .events import FAILED_CONCLUSIONS, ThreadEvent
from .github_source import GitHubClient, _closing_refs, _login, fetch_thread
from .page_text import attr, link, render
from .serve import ThreadView, failure_groups, linked_numbers
from .touched import _HUNK_RE

_PROJECT_URL = "https://github.com/sysevol-ai/CodeNib"
# Past these a page is slow to open and nobody reads it to the end. A file with
# review comments is served first, since the comments need its lines.
MAX_FILE_LINES = 1_500
MAX_DIFF_LINES = 8_000
# A change this small is shown open; a longer one starts as a list of files.
_OPEN_LINES = 400
_HUNK_TAIL = 4
# In a longer change, the lines shown open above a review comment.
_LINES_ABOVE = 8
_MAX_LISTED = 40
_RUNNING = frozenset({"queued", "in_progress", "pending", "waiting", "requested", "?"})
_PASSED = frozenset({"success", "neutral"})
_VERDICTS = {
    "approved": "approved this",
    "changes_requested": "asked for changes",
    "dismissed": "had a review dismissed",
}
_HAPPENED = {
    "merged": "merged this",
    "closed": "closed this",
    "reopened": "reopened this",
    "ready_for_review": "marked this ready for review",
    "convert_to_draft": "turned this back into a draft",
}
_ROLES = {
    "OWNER": "owner",
    "MEMBER": "member",
    "COLLABORATOR": "collaborator",
    "CONTRIBUTOR": "contributor",
    "FIRST_TIME_CONTRIBUTOR": "first-time contributor",
    "FIRST_TIMER": "first-time contributor",
}
_LINK_RE = re.compile(
    r"^(?:https?://)?(?P<host>[\w.-]+\.[\w.-]+)/(?P<repo>[\w.-]+/[\w.-]+)"
    r"/(?:pull|issues)/(?P<number>\d+)(?:[/?#].*)?$"
)
_SHORT_RE = re.compile(r"^(?:(?P<repo>[\w.-]+/[\w.-]+)?#)?(?P<number>\d+)$")


def parse_target(text: str) -> tuple[str, str, int]:
    """``(host, owner/name, number)`` of a link, ``owner/name#12``, ``#12`` or 12.

    Host and repository are empty when the text does not name them.
    """

    match = _LINK_RE.match(text.strip())
    if match:
        return match["host"].lower(), match["repo"], int(match["number"])
    match = _SHORT_RE.match(text.strip())
    if match:
        return "", match["repo"] or "", int(match["number"])
    raise ValueError(
        f"{text!r} is not a pull request or issue: give its link, "
        "owner/name#number, or its number"
    )


def web_root(api_url: str, host: str = "") -> str:
    """Where a reader opens the thread, for the API it was read from.

    Raises ``ValueError`` when a link's host is not the one the API serves: a
    token must not go to a host only because a link names it.
    """

    api = urlsplit(api_url).hostname or ""
    if api == "127.0.0.1":
        return "https://github.com"
    served = api.removeprefix("api.")
    if host and host.removeprefix("www.") not in (served, api):
        raise ValueError(
            f"the link is on {host}, but requests go to {api}: "
            f"pass --api-url with the address of {host}'s API"
        )
    return f"https://{served}"


# ------------------------------------------------------------------ reading ---


@dataclass
class LinkedThread:
    number: int
    title: str
    is_pr: bool
    state: str
    relation: str  # closes | closed-by | mentions
    author: str
    body: str


@dataclass
class Place:
    """Where a review comment sits in the change as it is now."""

    path: str
    line: int = 0  # 0 when its line has changed since, or it is on the file
    side: str = "RIGHT"
    whole_file: bool = False
    reply_to: int = 0


@dataclass
class ThreadPage:
    view: ThreadView
    url: str
    repo: str
    read_at: datetime
    private: bool = False
    pull: dict[str, Any] = field(default_factory=dict)
    files: list[dict[str, Any]] = field(default_factory=list)
    places: dict[int, Place] = field(default_factory=dict)
    linked: list[LinkedThread] = field(default_factory=list)
    unlisted: int = 0  # linked threads past the most a page shows

    @property
    def repo_url(self) -> str:
        return self.url.rsplit("/", 2)[0]


class _Snapshot:
    """A client that answers a repeated read from its first answer.

    The page needs more of some responses than a thread's events keep. Reading
    them once costs fewer requests, and the parts of the page then agree.
    """

    def __init__(self, client: GitHubClient) -> None:
        self._client = client
        self._seen: dict[str, Any] = {}

    def get(self, path: str) -> Any:
        if path not in self._seen:
            self._seen[path] = self._client.get(path)
        return self._seen[path]

    def pages(self, path: str, key: str | None = None) -> list:
        if path not in self._seen:
            self._seen[path] = self._client.pages(path, key)
        return self._seen[path]

    def text(self, path: str) -> str | None:
        return self._client.text(path)


def fetch_page(
    client: GitHubClient,
    repo: str,
    number: int,
    web: str = "https://github.com",
    *,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    on_progress: Callable[[str], None] | None = None,
) -> ThreadPage | None:
    """Everything a page shows. ``None`` when the thread cannot be read."""

    source = _Snapshot(client)
    read_at = now()
    # Only the latest commit's checks are shown.
    fetched = fetch_thread(source, repo, number, max_commits=1, on_progress=on_progress)
    if fetched is None:
        return None
    header, events = fetched
    kind = "pull" if header.is_pr else "issues"
    page = ThreadPage(ThreadView(header, events), "", repo, read_at)
    if header.is_pr:
        page.pull = source.get(f"repos/{repo}/pulls/{number}") or {}
        about = (page.pull.get("base") or {}).get("repo") or {}
        page.files = source.pages(f"repos/{repo}/pulls/{number}/files")
        for comment in source.pages(f"repos/{repo}/pulls/{number}/comments"):
            page.places[int(comment["id"])] = Place(
                comment.get("path") or "",
                int(comment.get("line") or 0),
                comment.get("side") or "RIGHT",
                comment.get("subject_type") == "file",
                int(comment.get("in_reply_to_id") or 0),
            )
    else:
        about = source.get(f"repos/{repo}") or {}
    page.repo = about.get("full_name") or repo
    page.private = bool(about.get("private"))
    page.url = f"{web}/{page.repo}/{kind}/{number}"
    refs = linked_numbers(header, events)
    known = {int(ref) for ref in header.links if ref.isdigit()} - {number}
    page.unlisted = max(0, len(known) - len(refs))
    for ref in refs:
        if on_progress:
            on_progress(f"linked thread #{ref}")
        issue = source.get(f"repos/{repo}/issues/{ref}")
        if issue:
            page.linked.append(_linked(page.view, ref, issue))
    return page


def _linked(root: ThreadView, number: int, issue: dict) -> LinkedThread:
    pull = issue.get("pull_request")
    state = "merged" if pull and pull.get("merged_at") else issue.get("state") or "open"
    relation = root.header.links.get(str(number), "mentions")
    if pull is not None and root.number in _closing_refs(issue.get("body") or ""):
        relation = "closed-by"
    return LinkedThread(
        number,
        issue.get("title") or "",
        pull is not None,
        state,
        relation,
        _login(issue.get("user")),
        issue.get("body") or "",
    )


# ---------------------------------------------------------------- the words ---


def _text(value: Any) -> str:
    return escape(str(value), quote=False)


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}" + ("" if number == 1 else "s")


def _names(names: list[str], most: int = 4) -> str:
    shown = ", ".join(names[:most])
    return shown + (f" and {len(names) - most} more" if len(names) > most else "")


def _day(at: str) -> str:
    try:
        moment = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return _text(at[:10])
    return f"<time datetime={attr(at)}>{moment.day} {moment:%b} {moment.year}</time>"


def _ident(event: ThreadEvent) -> int:
    tail = event.address.rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else 0


_ANCHORS = {
    "comment": "#issuecomment-",
    "review": "#pullrequestreview-",
    "review_comment": "#discussion_r",
}


def _who(page: ThreadPage, event: ThreadEvent, verb: str = "") -> str:
    """The line above a post: who, their role, when, with a link to it."""

    role = "bot" if event.is_bot else _ROLES.get(event.association, "")
    day = _day(event.at)
    anchor = _ANCHORS.get(event.kind)
    if anchor and _ident(event):
        href = attr(f"{page.url}{anchor}{_ident(event)}")
        day = f'<a href={href} rel="noopener">{day}</a>'
    return (
        f'<p class="who"><b>{_text(event.actor.removesuffix("[bot]"))}</b>'
        + (f" <span>{role}</span>" if role else "")
        + (f" {verb}" if verb else "")
        + f" <span>{day}</span></p>"
    )


def _post(page: ThreadPage, event: ThreadEvent, verb: str = "") -> str:
    body = render(event.body, page.repo_url) if event.body.strip() else ""
    return (
        f'<div class="post">{_who(page, event, verb)}'
        + (f'<div class="md">{body}</div>' if body else "")
        + "</div>"
    )


# --------------------------------------------------------- where it stands ---


def _state(page: ThreadPage) -> str:
    state = page.view.header.state
    return "draft" if state == "open" and page.pull.get("draft") else state


def _verdicts(view: ThreadView) -> dict[str, list[str]]:
    """Who approved and who asked for changes, by each one's last review."""

    last: dict[str, str] = {}
    for event in view.events:
        state = event.meta.get("state")
        if event.kind == "review" and state in _VERDICTS:
            last[event.actor] = state
    found: dict[str, list[str]] = {}
    for name, state in last.items():
        found.setdefault(state, []).append(name)
    return found


def _checks(view: ThreadView) -> dict[str, list[ThreadEvent]]:
    """The latest commit's checks by how they ended. A check that was cancelled
    or that waits for a person did not pass, and is said so."""

    found: dict[str, list[ThreadEvent]] = {}
    for check in view.latest_checks():
        conclusion = check.meta.get("conclusion")
        if conclusion in FAILED_CONCLUSIONS:
            name = "failed"
        elif conclusion in _RUNNING:
            name = "still running"
        elif conclusion in _PASSED:
            name = "passed"
        elif conclusion == "skipped":
            name = "skipped"
        else:
            name = "did not finish"
        found.setdefault(name, []).append(check)
    return found


def _checks_line(view: ThreadView) -> str:
    checks = _checks(view)
    if not checks:
        return "None reported on the latest commit"
    parts = []
    for name in ("failed", "did not finish", "still running", "passed", "skipped"):
        group = checks.get(name, [])
        if group:
            said = f"{len(group)} {name}"
            if name in ("failed", "did not finish"):
                named = _names([str(c.meta.get("name") or "?") for c in group])
                tone = "bad" if name == "failed" else "warn"
                said = f"<span class={attr(tone)}>{said}</span> ({_text(named)})"
            parts.append(said)
    return ", ".join(parts)


def _talks(page: ThreadPage) -> list[list[ThreadEvent]]:
    """Review comments as conversations: each opening comment with its replies."""

    talks: dict[int, list[ThreadEvent]] = {}
    for event in page.view.events:
        if event.kind == "review_comment":
            place = page.places.get(_ident(event))
            root = (place.reply_to if place else 0) or _ident(event)
            talks.setdefault(root, []).append(event)
    return list(talks.values())


def _unanswered(talk: list[ThreadEvent]) -> bool:
    return len({event.actor for event in talk}) < 2


def _standing(page: ThreadPage) -> str:
    view = page.view
    rows: list[tuple[str, str]] = []
    if view.header.is_pr:
        verdicts = _verdicts(view)
        said = []
        if verdicts.get("changes_requested"):
            asked = _names(verdicts["changes_requested"])
            said.append(
                f'<span class="warn">Changes asked for</span> by {_text(asked)}'
            )
        if verdicts.get("approved"):
            names = _names(verdicts["approved"])
            said.append(f'<span class="good">Approved</span> by {_text(names)}')
        nobody = (
            "Nobody has approved it yet"
            if view.header.state == "open"
            else "Nobody approved it on GitHub"
        )
        rows.append(("Review", ", ".join(said) or nobody))
        talks = _talks(page)
        if talks:
            waiting = [talk for talk in talks if _unanswered(talk)]
            many = _count(len(talks), "comment")
            text = f'<a href="#changes">{many} on the code</a>, '
            text += (
                f'<a class="warn" href="#talk-{_ident(waiting[0][0])}">'
                f"{len(waiting)} with no reply</a>"
                if waiting
                else "each with a reply"
            )
            rows.append(("Comments", text))
        rows.append(("Checks", _checks_line(view)))
    for relation, state, name in (
        ("closes", "", "Closes"),
        ("closed-by", "merged", "Closed by"),
        ("closed-by", "open", "Open pull request"),
        ("closed-by", "closed", "Not merged"),
    ):
        found = [
            t for t in page.linked if t.relation == relation and state in ("", t.state)
        ]
        if found:
            rows.append((name, "<br>".join(_linked_line(page, t) for t in found)))
    labels = view.labels()
    if labels:
        rows.append(("Labels", _text(", ".join(labels))))
    if not rows:
        return ""
    body = "".join(f"<dt>{name}</dt><dd>{text}</dd>" for name, text in rows)
    return f'<dl class="standing">{body}</dl>'


def _linked_line(page: ThreadPage, thread: LinkedThread) -> str:
    kind = "pull" if thread.is_pr else "issues"
    href = f"{page.repo_url}/{kind}/{thread.number}"
    return (
        f"{link(href, f'#{thread.number}')} {_text(thread.title)} "
        f'<span class="quiet">({thread.state})</span>'
    )


# --------------------------------------------------------------- the change ---


@dataclass
class _Row:
    sign: str  # "+", "-", " ", "@" for a hunk's heading, "\\" for git's notes
    text: str
    old: int = 0
    new: int = 0


def diff_rows(patch: str) -> list[_Row]:
    """The lines of one file's patch with their numbers before and after."""

    rows: list[_Row] = []
    old = new = 0
    for line in patch.split("\n"):
        hunk = _HUNK_RE.match(line)
        if hunk:
            old, new = int(hunk.group(1)), int(hunk.group(3))
            rows.append(_Row("@", line))
        elif line.startswith("+"):
            rows.append(_Row("+", line[1:], new=new))
            new += 1
        elif line.startswith("-"):
            rows.append(_Row("-", line[1:], old=old))
            old += 1
        elif line.startswith("\\"):
            rows.append(_Row("\\", line[2:]))
        else:
            rows.append(_Row(" ", line[1:], old, new))
            old += 1
            new += 1
    return rows


# Characters that reorder the text around them. Code that holds one can read
# differently from what it does, so they are shown by name.
_REORDERING_RE = re.compile("[\u202a-\u202e\u2066-\u2069]")
_ROW_CLASS = {"+": "a", "-": "d", "@": "h", "\\": "h"}


def _row(row: _Row) -> str:
    kind = _ROW_CLASS.get(row.sign)
    number = row.new or row.old
    sign = row.sign if row.sign in "+- " else ""
    text = _REORDERING_RE.sub(lambda m: f"[U+{ord(m.group()):04X}]", row.text)
    return (
        "<span"
        + (f" class={kind}" if kind else "")
        + (f" data-n={number}" if number else "")
        + f">{sign}{_text(text)}\n</span>"
    )


def _talk(page: ThreadPage, talk: list[ThreadEvent], *, tail: bool = False) -> str:
    """One conversation. ``tail`` adds the lines it was about when it began."""

    code = ""
    if tail:
        hunk = str(talk[0].meta.get("hunk") or "")
        rows = [row for row in diff_rows(hunk) if row.sign != "@"][-_HUNK_TAIL:]
        if rows:
            code = f'<pre class="diff">{"".join(_row(row) for row in rows)}</pre>'
    posts = "".join(_post(page, event) for event in talk)
    return f'<div class="talk" id="talk-{_ident(talk[0])}">{code}{posts}</div>'


def _lines(rows: list[_Row], above: int | None) -> str:
    """Diff lines, folded but for the last ``above``. ``None`` folds nothing."""

    split = 0 if above is None else max(0, len(rows) - above)
    if split < 4:
        split = 0  # opening a fold for so little is more work than reading it
    folded = "".join(_row(row) for row in rows[:split])
    out = ""
    if folded:
        many = _count(sum(row.sign in "+- " for row in rows[:split]), "line")
        out = (
            f'<details class="fold"><summary>{many} of the diff'
            f'</summary><pre class="diff">{folded}</pre></details>'
        )
    if rows[split:]:
        shown = "".join(_row(row) for row in rows[split:])
        out += f'<pre class="diff">{shown}</pre>'
    return out


def _file(
    page: ThreadPage, item: dict, talks: list[list[ThreadEvent]], room: int
) -> tuple[str, int]:
    """One changed file, and how many lines of its diff are shown."""

    path = str(item.get("filename") or "?")
    rows = diff_rows(item["patch"]) if item.get("patch") else []
    shown = rows[: min(MAX_FILE_LINES, room)]
    on_line: dict[tuple[str, int], list] = {}
    on_file, moved = [], []
    present = {("RIGHT", r.new) for r in shown if r.new}
    present |= {("LEFT", r.old) for r in shown if r.old}
    for talk in talks:
        place = page.places.get(_ident(talk[0])) or Place(path)
        if place.whole_file:
            on_file.append(talk)
        elif place.line and (place.side, place.line) in present:
            on_line.setdefault((place.side, place.line), []).append(talk)
        else:
            moved.append((talk, bool(place.line)))
    small = sum(int(f.get("changes") or 0) for f in page.files) <= _OPEN_LINES
    whole = small or not talks
    out = [_talk(page, talk) for talk in on_file]
    lines: list[_Row] = []
    for row in shown:
        lines.append(row)
        here = on_line.pop(("RIGHT", row.new), []) if row.new else []
        here += on_line.pop(("LEFT", row.old), []) if row.old else []
        if here:
            out.append(_lines(lines, None if whole else _LINES_ABOVE))
            out += [_talk(page, talk) for talk in here]
            lines = []
    if lines:
        out.append(_lines(lines, None if whole else 0))
    if not rows:
        out.append(f'<p class="note">{_no_diff(item)}</p>')
    elif len(shown) < len(rows):
        left = f"{len(rows) - len(shown):,} more lines of this file's diff"
        out.append(f'<p class="note">{link(page.url + "/files", left)}</p>')
    for current, note in (
        (True, "On a line that is not shown here:"),
        (False, "On an earlier version of this file, since changed:"),
    ):
        group = [talk for talk, is_current in moved if is_current == current]
        if group:
            out.append(f'<p class="note">{note}</p>')
            out += [_talk(page, talk, tail=True) for talk in group]
    status = {"added": "new", "removed": "deleted"}.get(str(item.get("status")))
    notes = [status] if status else []
    if talks:
        notes.append(_count(len(talks), "comment"))
    said = f' <span class="quiet">{" · ".join(notes)}</span>' if notes else ""
    return (
        f'<details class="file"{" open" if talks or small else ""}>'
        f"<summary><code>{_text(_renamed(item, path))}</code> {_size(item)}{said}"
        f'</summary>{"".join(out)}</details>',
        len(shown),
    )


def _renamed(item: dict, path: str) -> str:
    before = item.get("previous_filename")
    return f"{before} → {path}" if before and before != path else path


def _no_diff(item: dict) -> str:
    if item.get("status") == "renamed" and not item.get("changes"):
        return "Moved, with nothing in it changed."
    if not item.get("changes"):
        return "Binary, empty, or only its mode changed: there are no lines to show."
    return "GitHub does not give the diff of a file this large."


def _size(item: dict) -> str:
    return (
        f'<span class="size"><span class="good">+{int(item.get("additions") or 0):,}'
        f'</span> <span class="bad">−{int(item.get("deletions") or 0):,}</span></span>'
    )


def _changes(page: ThreadPage) -> str:
    if not page.view.header.is_pr:
        return ""
    by_path: dict[str, list] = {}
    for talk in _talks(page):
        place = page.places.get(_ident(talk[0]))
        path = place.path if place else str(talk[0].meta.get("path") or "")
        by_path.setdefault(path, []).append(talk)
    commented = set(by_path)
    room = MAX_DIFF_LINES
    files: dict[int, str] = {}
    order = sorted(
        range(len(page.files)),
        key=lambda i: page.files[i].get("filename") not in commented,
    )
    for index in order:
        item = page.files[index]
        talks = by_path.pop(str(item.get("filename")), [])
        files[index], used = _file(page, item, talks, room)
        room -= used
    out, tail = [], []
    for index in sorted(files):
        listed = index < _MAX_LISTED or page.files[index].get("filename") in commented
        (out if listed else tail).append(files[index])
    if tail:
        out.append(
            f'<details class="more"><summary>{_count(len(tail), "more file")}</summary>'
            f'{"".join(tail)}</details>'
        )
    total = int(page.pull.get("changed_files") or 0)
    if total > len(page.files):
        left = f"{total - len(page.files):,} more files that GitHub did not list"
        out.append(f'<p class="note">{link(page.url + "/files", left)}</p>')
    rest = [talk for talks in by_path.values() for talk in talks]
    if rest:
        out.append(
            '<p class="note">On files that are no longer part of the change:</p>'
        )
        out += [_talk(page, talk, tail=True) for talk in rest]
    commits = [e for e in page.view.events if e.kind == "commit"]
    if commits:
        items = []
        for event in commits:
            sha = str(event.meta.get("sha") or "")
            to = link(f"{page.repo_url}/commit/{sha}", sha[:8])
            items.append(f"<li>{to} {_text(event.meta.get('subject') or '')}</li>")
        out.append(
            f'<details class="more"><summary>{_count(len(commits), "commit")}'
            f'</summary><ul class="commits">{"".join(items)}</ul></details>'
        )
    return "".join(out)


# ------------------------------------------------------------ the rest of it ---


def _failures(page: ThreadPage) -> str:
    failed = _checks(page.view).get("failed", [])
    groups, without_log = failure_groups(failed)
    out = []
    for group in groups:
        name = _text(group["event"].meta.get("name") or "?")
        same = _text(_names(group["same"]))
        also = f' <span class="quiet">and, the same way, {same}</span>' if same else ""
        href = f"{page.repo_url}/runs/{_ident(group['event'])}"
        out.append(
            f"<h3>{name}{also}</h3>"
            f'<pre class="log">{_text(group["lines"])}</pre>'
            f"<p>{link(href, 'The whole log')}</p>"
        )
    if without_log:
        named = ", ".join(
            link(
                f"{page.repo_url}/runs/{_ident(e)}", str(e.meta.get("name") or "check")
            )
            for e in without_log
        )
        out.append(f"<p>Failed with no log to show here: {named}</p>")
    return "".join(out)


def _discussion(page: ThreadPage) -> str:
    """What people said and decided, oldest first; what bots said, folded."""

    people: list[str] = []
    bots: list[tuple[str, str]] = []
    merged = False
    for event in page.view.events:
        if event.kind in _HAPPENED:
            # GitHub records "closed" right after "merged".
            if not merged:
                people.append(_post(page, event, _HAPPENED[event.kind]))
            merged = merged or event.kind == "merged"
            continue
        if event.kind not in ("comment", "review"):
            continue
        verb = _VERDICTS.get(event.meta.get("state", ""), "")
        post = _post(page, event, verb)
        if not verb and not re.search(r'<div class="md">.', post, re.S):
            continue  # nothing a person can see, such as a bot's hidden marks
        if event.is_bot and not verb:
            bots.append((event.actor.removesuffix("[bot]"), post))
        else:
            people.append(post)
    if bots:
        names = _names(list(dict.fromkeys(actor for actor, _ in bots)))
        people.append(
            f'<details class="more"><summary>{_count(len(bots), "post")} by bots '
            f'<span class="quiet">{_text(names)}</span></summary>'
            f'{"".join(post for _, post in bots)}</details>'
        )
    return "".join(people)


def _linked_section(page: ThreadPage) -> str:
    out = []
    for thread in page.linked:
        body = render(thread.body, page.repo_url)
        line = _linked_line(page, thread)
        how = {
            "closes": "the issue this closes",
            "closed-by": "says it closes this",
        }.get(thread.relation, "mentions this")
        about = f'<span class="quiet">{how}, by {_text(thread.author)}</span>'
        out.append(
            f'<details class="more"><summary>{line} {about}</summary>'
            f'<div class="md">{body or "<p>No description.</p>"}</div></details>'
        )
    if page.unlisted:
        left = _count(page.unlisted, "more linked thread")
        out.append(f'<p class="note">{link(page.url, left)} on GitHub</p>')
    return "".join(out)


def _title_block(page: ThreadPage) -> str:
    header = page.view.header
    state = _state(page)
    opened = next((e for e in page.view.events if e.kind == "opened"), None)
    role = _ROLES.get(opened.association, "") if opened else ""
    kind = "Pull request" if header.is_pr else "Issue"
    author = f"{_text(header.author)}{f' ({role})' if role else ''}"
    change = ""
    if header.is_pr:
        base = (page.pull.get("base") or {}).get("ref") or "?"
        head = (page.pull.get("head") or {}).get("ref") or "?"
        size = {
            "additions": page.pull.get("additions"),
            "deletions": page.pull.get("deletions"),
        }
        many = _count(int(page.pull.get("changed_files") or len(page.files)), "file")
        change = (
            f"<p>{_size(size)} in {many}, from <code>{_text(head)}</code> "
            f"into <code>{_text(base)}</code></p>"
        )
    private = '<span class="warn">Private repository</span> · ' if page.private else ""
    return (
        f'<p class="quiet">{private}{_text(page.repo)} · {kind} '
        f"{link(page.url, f'#{header.number}')}</p>"
        f"<h1>{_text(header.title)}</h1>"
        f'<p><span class="state {state}">{state.capitalize()}</span> '
        f"{author} opened it {_day(header.created_at)}</p>{change}"
    )


def render_page(page: ThreadPage) -> str:
    """The whole document."""

    opened = next((e for e in page.view.events if e.kind == "opened"), None)
    why = render(opened.body, page.repo_url) if opened else ""
    header = page.view.header
    sections = [
        (
            "why",
            "Why" if header.is_pr else "What was reported",
            f'<div class="md">{why or "<p>No description was given.</p>"}</div>',
        ),
        ("checks", "What fails", _failures(page)),
        ("changes", "What it changes", _changes(page)),
        ("said", "What was said", _discussion(page)),
        ("linked", "Linked threads", _linked_section(page)),
    ]
    sections = [(ident, name, body) for ident, name, body in sections if body]
    nav = " ".join(f'<a href="#{ident}">{name}</a>' for ident, name, _ in sections)
    body = "".join(
        f"<section id={attr(ident)}><h2>{name}</h2>{content}</section>"
        for ident, name, content in sections
    )
    read = page.read_at.astimezone(timezone.utc)
    when = f"{read.day} {read:%b} {read.year}, {read:%H:%M} UTC"
    title = f"#{header.number} {header.title} · {page.repo}"
    resolved = (
        " It does not know which review comments were marked resolved."
        if any(e.kind == "review_comment" for e in page.view.events)
        else ""
    )
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        # Nothing may load or run, even if something slipped past the cleaning.
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">\n"
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        f"<title>{_text(title)}</title>\n<style>{_STYLE}</style>\n</head>\n<body>\n"
        f"<header>{_title_block(page)}{_standing(page)}<nav>{nav}</nav></header>\n"
        f"<main>{body}</main>\n"
        f"<footer><p>Read from GitHub on {when}. This page does not update: "
        f"{link(page.url, 'open it on GitHub')} for what came later.{resolved} "
        "Images are links. Nothing people wrote was summarized or rewritten.</p>"
        f"<p>Made with {link(_PROJECT_URL, 'CodeNib')}.</p></footer>\n"
        "</body>\n</html>\n"
    )


def page_name(page: ThreadPage) -> str:
    kind = "pr" if page.view.header.is_pr else "issue"
    name = quote(page.repo.rsplit("/", 1)[-1].lower(), safe="")
    return f"{name}-{kind}-{page.view.number}.html"


# The colours of codenib.ai. On paper the same page is black on white.
_STYLE = """
:root{color-scheme:dark;--bg:#121315;--well:#17181b;--raised:#1f2023;
--line:rgba(232,234,237,.14);--ink:#e8eaed;--text:#c9ccd1;--quiet:#9aa0a6;
--link:#8ab4f8;--good:#81c995;--bad:#f28b82;--warn:#dec184;
--add:#1a2b22;--del:#331d20}
*{box-sizing:border-box}
body{max-width:920px;margin:0 auto;padding:40px 20px 64px;background:var(--bg);
color:var(--text);font:15px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,
"Helvetica Neue",Arial,"PingFang SC","Microsoft YaHei",sans-serif;
overflow-wrap:anywhere;-webkit-text-size-adjust:100%}
h1,h2,h3,h4,h5,h6,b,strong,dt{color:var(--ink);font-weight:600}
h1{font-size:26px;line-height:1.3;margin:4px 0 12px}
h2{font-size:19px;margin:0 0 14px}
h3,h4{font-size:16px;margin:22px 0 8px}
h5,h6{font-size:15px;margin:18px 0 6px}
p{margin:0 0 12px}
a{color:var(--link);text-decoration:none}
a:hover{text-decoration:underline}
code,pre{font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
summary{cursor:pointer}
.quiet,.who span,footer{color:var(--quiet)}
.good{color:var(--good)}.bad{color:var(--bad)}.warn{color:var(--warn)}
.state{color:var(--ink);font-weight:600;border:1px solid currentColor;
border-radius:6px;padding:1px 8px;margin-right:4px}
.state.open{color:var(--good)}.state.merged{color:var(--link)}
.state.closed{color:var(--bad)}.state.draft{color:var(--quiet)}
.standing{display:grid;grid-template-columns:max-content 1fr;gap:6px 20px;
margin:24px 0;padding:16px 0;border:solid var(--line);border-width:1px 0}
.standing dt,.standing dd{margin:0}
nav{display:flex;flex-wrap:wrap;gap:4px 20px}
section{margin-top:44px;scroll-margin-top:16px}
.md>:last-child{margin-bottom:0}
.md ul,.md ol,.commits{margin:0 0 12px;padding-left:24px}
.md li>p{margin-bottom:4px}
.md code{background:var(--raised);border-radius:4px;padding:1px 4px}
.md pre,.log{background:var(--well);border:1px solid var(--line);border-radius:6px;
padding:12px;margin:0 0 12px;white-space:pre-wrap}
.md pre code{background:none;padding:0}
.md blockquote{margin:0 0 12px 20px;color:var(--quiet)}
.md table{display:block;overflow-x:auto;border-collapse:collapse;margin:0 0 12px}
.md th,.md td{border:1px solid var(--line);padding:5px 10px;text-align:left;
overflow-wrap:normal}
.md sub,.md sup{font-size:12px;line-height:0}
.md hr{border:0;border-top:1px solid var(--line);margin:20px 0}
.md details,.more{margin:0 0 12px}
.who{margin:0 0 4px}
.post{padding:16px 0;border-top:1px solid var(--line)}
#said>.post:first-of-type,.talk>.post:first-child{border-top:0}
#said>.post:first-of-type{padding-top:0}
.more{border-top:1px solid var(--line);padding-top:12px}
.more[open]>summary{margin-bottom:12px}
.file{border-top:1px solid var(--line);padding:7px 0}
.file:last-of-type{border-bottom:1px solid var(--line)}
.file+.more{border-top:0}
.file>summary code{color:var(--ink)}
.size{white-space:nowrap}
.file .size{margin:0 6px}
.fold{margin:10px 0}
.fold>summary{color:var(--quiet)}
.diff{margin:10px 0;padding:6px 0;background:var(--well);border-radius:6px;
white-space:pre-wrap;tab-size:4}
.diff span{display:block;padding:0 10px 0 64px;position:relative}
.diff span::before{content:attr(data-n);position:absolute;left:0;width:48px;
text-align:right;color:var(--quiet)}
.diff .a{background:var(--add)}.diff .d{background:var(--del)}
.diff .h{color:var(--quiet);padding-top:6px;padding-bottom:6px}
.note{color:var(--quiet);margin:12px 0}
.talk{margin:10px 0 14px 20px;padding:0 16px;background:var(--raised);
border:1px solid var(--line);border-radius:6px}
.talk .post{padding:12px 0}
.talk .diff{margin:12px 0 0}
footer{margin-top:56px;padding-top:16px;border-top:1px solid var(--line);
font-size:13px}
@media (max-width:600px){body{padding:24px 14px 48px}
.standing{grid-template-columns:1fr;gap:0}.standing dd{margin-bottom:10px}
.diff{word-break:break-all}.diff span{padding-left:46px}.diff span::before{width:36px}
.talk{margin-left:0;padding:0 12px}}
@media print{:root{color-scheme:light;--bg:#fff;--well:#f6f7f8;--raised:#f6f7f8;
--line:#d0d3d6;--ink:#000;--text:#1f2124;--quiet:#5b6066;--link:#0b57d0;
--good:#186a3b;--bad:#b3261e;--warn:#7a5a00;--add:#e6f4ea;--del:#fce8e6}
body{max-width:none;padding:0}nav{display:none}}
""".strip()


__all__ = [
    "LinkedThread",
    "Place",
    "ThreadPage",
    "diff_rows",
    "fetch_page",
    "page_name",
    "parse_target",
    "render_page",
    "web_root",
]
