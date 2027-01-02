# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The window check's steps for the parts that no stand-in agent makes.

    python tools/window-parts.py <repository> <width> > steps.json

window-check.sh walks through the window on real services. What they never
answer there (a note whose thread failed, a design that is not built, a commit
that was rewritten, a sign-in) no step had opened, and those parts kept the
look they had before the rest was brought to desktop/DESIGN.md: words 24px off
the edge, boxes and keys of their own, a ring cut in half. Here a page is
answered in the service's place, through bridge-mock.js, and held to the same
rules. The steps run in a wide window and in the smallest one.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

repo, width = sys.argv[1], int(sys.argv[2])
#: Where the window has room for the docs and files beside a page.
WIDE = width >= 1200
NOW = datetime.now(timezone.utc)
steps: list[dict] = []


def ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def step(name: str, **does) -> None:
    steps.append({"name": name if WIDE else f"{name}-small", **does})


def page(name: str, view: dict, answers: dict, wait: str, **does) -> None:
    """Open *view* with *answers* in place of the service's.

    The agent's panel is closed unless ``beside`` opens it and holds no thread, a
    change is read by its files, and the machines are those of the check, unless
    ``kept`` says otherwise: a page that took these from the step before looked
    one way alone and another after the others.
    """
    kept = {
        "codenib.agent-talks": None,
        "codenib.mock-hosts": None,
        "codenib.review-by": "file",
    }
    step(
        name,
        local={"repo": repo, **view},
        answers=answers,
        kept={**kept, **does.pop("kept", {})},
        reload=True,
        wait=wait,
        **{"timeout": 30000, "settle": 700, "beside": False, **does},
    )


def q(at: str) -> str:
    return f"document.querySelector({json.dumps(at)})"


def uncut(at: str) -> str:
    """Shows all of its lines."""
    return f"{q(at)}.scrollHeight <= {q(at)}.clientHeight + 1"


def box(at: str) -> str:
    return f"{q(at)}.getBoundingClientRect()"


def edge(*places: str, at: int = 48) -> str:
    """The words of each place begin *at* px into the window's main column."""
    return (
        f"((m) => {json.dumps(list(places))}.every((s) => ((e) => !!e && Math.abs(e.getBoundingClientRect().left"
        f" + parseFloat(getComputedStyle(e).paddingLeft) - m - {at}) <= 1)(document.querySelector(s))))"
        "(document.querySelector('.window-main').getBoundingClientRect().left)"
    )


def high(at: str, px: float) -> str:
    """Every *at* that is shown is *px* high."""
    return (
        f"((all) => all.length > 0 && all.every((h) => Math.abs(h - {px}) <= 1))"
        f"([...document.querySelectorAll({json.dumps(at)})].map((e) => e.getBoundingClientRect().height).filter(Boolean))"
    )


def copies(change: str) -> str:
    """The app is told that the project's copies are not as they were."""
    return (
        f"((at) => {{ {change}; window.__MOCK_EMIT__('codenib://checkouts', {json.dumps(repo)}); }})"
        f"(window.__MOCK_CHECKOUTS__[{json.dumps(repo)}])"
    )


def says(at: str, *words: str) -> str:
    """Every one of *words* is somewhere in *at*."""
    return (
        f"((t) => {json.dumps(list(words))}.every((w) => t.includes(w)))"
        f"([...document.querySelectorAll({json.dumps(at)})].map((e) => e.textContent.replace(/\\s+/g, ' ')).join(' | '))"
    )


def level(*places: str) -> str:
    """These stand in one line: their middles are at one height."""
    return (
        f"((at) => Math.max(...at) - Math.min(...at) <= 1)({json.dumps(list(places))}"
        ".map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return (r.top + r.bottom) / 2; }))"
    )


def quoted(at: str) -> str:
    """Words of someone else are set off one way: a hairline on one edge, and
    12px."""
    return (
        "((all) => all.length > 0 && all.every((e) => { const s = getComputedStyle(e);"
        " return s.borderLeftWidth === '2px' && s.paddingLeft === '12px' && Math.abs(e.getBoundingClientRect().left - all[0].getBoundingClientRect().left) <= 1; }))"
        f"([...document.querySelectorAll({json.dumps(at)})])"
    )


def whole(*places: str) -> str:
    """The words of each place are all there: none is cut at its end."""
    return (
        f"{json.dumps(list(places))}.every((s) => ((all) => all.length > 0 && all.every((e) => e.scrollWidth <= e.clientWidth + 1))"
        "([...document.querySelectorAll(s)].filter((e) => e.getBoundingClientRect().width)))"
    )


def instead(answers: dict) -> str:
    """Answer these of the shell's commands so, and never where it says None."""
    return (
        "(() => { const core = window.__TAURI__.core, was = core.invoke, over = "
        + json.dumps(answers)
        + "; core.invoke = (cmd, args) =>"
        " !(cmd in over) ? was(cmd, args) : over[cmd] ? Promise.resolve(over[cmd]) : new Promise(() => {}); })()"
    )


#: The words a note is about are marked on the page.
MARKED = "(CSS.highlights.get('note-anchor')?.size ?? 0)"

# What is answered and the steps are read line by line, one row for one thing.
# fmt: off

# -- What is answered --------------------------------------------------------

PAGE = "doc--docs-pricing"
TASK = {
    "kind": "change", "agent": "claude-code", "model": "", "effort": "", "mode": "", "approved": False,
    "status": "done", "created": ago(50), "started": ago(50), "finished": ago(48), "error": "", "results": [],
    "attempts": 1, "diff": {"files": []}, "usage": {}, "progress": "", "worktree": "", "parked": "", "opened": "",
    "branch": "", "base": "", "session": "", "by": "", "others": {}, "heard_to": -1, "pull_request": "",
    "parent": "", "parent_turn": "", "joining": "", "title": "", "away": {}, "turns": [], "checks": {}, "trials": {},
    "heard": [], "asking": [], "subagents": [], "auto_title": "", "change_title": "", "change_body": "",
}


def note(id: str, text: str, on: dict, **more) -> dict:
    return {"id": id, "kind": "request", "text": text, "author": "human", "status": "open", "on": on, "reply_to": "", "task": "",
            "files": [], "created": ago(50), "updated": ago(48), "anchor_state": None, **more}


def task(id: str, *inputs: str, **more) -> dict:
    return {**TASK, "id": id, "inputs": list(inputs), **more}


def held(id: str, took: list[dict], status: str = "done", hunks: list[dict] | None = None, **more) -> dict:
    """What a thread's page asks for: its steps, what it changed, and nothing else."""
    return {
        f"GET .*/tasks/{id}/events": {"saying": "", "next": len(took), "more": False, "done": True, "status": status,
                                      "events": [{"seq": n + 1, "at": ago(50 - n), **one} for n, one in enumerate(took)]},
        f"GET .*/tasks/{id}/diff": {"patch": "", "hunks": hunks or []},
        f"GET .*/tasks/{id}/docs": {"docs": []},
        f"GET .*/tasks/{id}/reach": {"places": []},
        **more,
        f".*/tasks/{id}(/|$)": {"__error": "HTTP 404: no such task"},
    }


def notes(annotations: list[dict], tasks: list[dict]) -> dict:
    # An answer that has been in front for a moment is marked as read: by a page
    # that is being left too, which is answered with what the next one brings.
    return {"PATCH .*/annotations/": {}, "GET .*/annotations$": {"annotations": annotations, "tasks": tasks, "agents": [
        {"id": "claude-code", "name": "Claude Code", "available": True}, {"id": "codex", "name": "Codex", "available": True}],
        "kinds": ["note", "question", "change", "comment"], "mode": "local", "worktree": {}}}


FIRST = "The checkout adds up a basket and takes at most one code."
TAXES = "Taxes are added in shop/tax.py after the code."
DESIGN = """# Checkout design

The checkout adds up a basket and takes at most one code. This page says what each part decides, and what is *not built yet*.

> A code is a promise to a customer: one that is typed wrong has to be said, never dropped in silence.

## What a code does

| Code | Takes off | Until |
| --- | ---: | --- |
| `HALF` | 50 % | spring |
| `SPRING` | 10 % | 31 May |

A code is read in `shop/pricing.py` and applied once, to the total:

```python
def discount(total: float, code: str) -> float:
    # Half off, until spring.
    if code == "HALF":
        return total / 2
    return total
```

### Rules

1. One code for each basket.
2. The sum comes first:
   - every line is rounded to a cent,
   - then the code is applied.
3. A code that is not known is **refused**, see [the prices](../shop/pricing.py#L3).

- [x] Half price
- [ ] Coupons by mail

## Coupons

Coupons come from `shop/coupons.py`, one line for each customer. The list is read when the shop starts and kept for a day.

## Taxes

Taxes are added in `shop/tax.py` after the code.
"""


def planned(file: str, line: int, section: str) -> dict:
    return {"kind": "path", "text": file, "file": file, "reason": "not built yet", "doc_line": line, "section": section,
            "request": f"Build {file}", "anchor": {"page": PAGE, "section": section}}


def cites(file: str, start: int, end: int, name: str) -> dict:
    return {"file": file, "start_line": start, "end_line": end, "node_name": name}


DOCUMENT = {f"GET .*/wiki/{PAGE}": {
    "id": PAGE, "title": "Checkout design", "markdown": DESIGN,
    "citations": [cites("docs/pricing.md", 1, 1, "docs/pricing.md"), cites("shop/pricing.py", 11, 16, "discount")],
    "evidence": {"items": [], "relations": []}, "generation": {"mode": "document"},
    "doc_health": {"checked": True, "links": 3, "design": True, "broken": [],
                   "planned": [planned("shop/coupons.py", 34, "Coupons"), planned("shop/tax.py", 38, "Taxes")]},
}}
LONG = (
    "It leaves out what happens to a code the shop does not know: `discount()` in `shop/pricing.py:11` gives the total back as it is, "
    "so a mistyped code costs the customer the discount and nobody is told.\n\nTwo things would be worth a sentence here:\n\n"
    "- an unknown code is ignored, not refused;\n- `HALF` and `SPRING` cannot be used together, since only one code is passed.\n\n"
    "The order matters as well: the sum is taken over every line first and the code is applied once, to the total, "
    "so a discount on one line is not possible today."
)


def words(quote: str, **more) -> dict:
    return {"page": PAGE, "quote": quote, "block": quote, **more}


NOTED = notes(
    [note("A1", "What does this leave out?", words(FIRST), status="answered", task="T1"),
     note("A2", LONG, words(FIRST), kind="answer", author="agent", reply_to="A1", task="T1"),
     note("C1", "Name every code there is", words("What a code does"), kind="change", status="failed", task="T3"),
     note("C3", "Is the file still planned?", words(TAXES, section="Taxes"), task="T4")],
    [task("T1", "A1", results=["A2"]), task("T3", "C1", status="failed", error="The agent's sign-in has expired."),
     task("T4", "C3", status="running", finished="", progress="Claude Code is editing a worktree")],
)
NOTED |= held("T1", [{"kind": "read", "path": "docs/pricing.md"}, {"kind": "read", "path": "shop/pricing.py"}, {"kind": "text", "text": LONG}])
NOBODY = notes([], [])

FILE = {"kind": "files", "page": "", "file": "shop/checkout.py"}


def line(n: int, start: int, text: str, **more) -> dict:
    return {"line": n, "start": start, "end": start + 8, "text": text, "definition": False, **more}


NAMES = {
    "GET .*/nav/names": {"names": [[3, 25, 33, 0, "function"], [3, 35, 43, 0, "function"], [8, 16, 24, 0, "function"], [10, 16, 24, 0, "function"]], "indexed": True, "working": False},
    "GET .*/nav/at.*word=discount": {"found": {
        "name": "discount", "word": "discount", "kind": "function", "precision": "exact",
        "definitions": [{"name": "discount", "kind": "function", "file": "shop/pricing.py", "line": 11, "end_line": 15, "code": "def discount(total, code):", "doc": "A total after a discount code."}],
        "references": {"total": 4, "files": [
            {"file": "shop/checkout.py", "lines": [line(3, 25, "from shop.pricing import discount, price_of"), line(10, 16, "        total = discount(total, code)")]},
            {"file": "shop/pricing.py", "lines": [line(11, 4, "def discount(total, code):", definition=True)]},
            {"file": "test/test_pricing.py", "lines": [line(9, 11, '    assert discount(4, "HALF") == 2')]}]}}},
}
#: A picture of one dark pixel, which the page shows at the size it has.
DOT = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNgYGD4DwABBAEAX+XDSwAAAABJRU5ErkJggg=="


def commit(n: int, subject: str, **more) -> dict:
    return {"kind": "commit", "key": f"c{n}", "sha": f"abc123df{n:02}" * 4, "subject": subject, "author": "Ada", "date": ago(60 * 24 * n),
            "body": "", "wrote": ["discount"], "rewritten": [], "files": ["shop/pricing.py"], **more}


talk = [
    {"turn": 1, "role": "user", "text": "HALF takes half off a cart that is already empty, and the till shows minus zero. Where is that decided?"},
    {"turn": 2, "role": "assistant", "text": "In `discount`: it multiplies before it looks at the total. I moved the check above it."},
]
session = {"kind": "session", "key": "s21", "title": "Why HALF shows minus zero on an empty cart", "agent": "Claude Code", "started": ago(60 * 24 * 11), "turns": 27,
           "checkout": "/Users/me/code/shop-tax", "in_source": False, "excerpts": talk}
HISTORY = {
    "GET .*/memory/file": {"status": "ready", "sessions": [session], "more_sessions": 0, "more_commits": 0, "commits": [
        commit(12, "Round every price to cents", body="A price of 1.005 was shown as 1.00 at the till and 1.01 on the receipt.",
               rewritten=[{"symbol": "discount", "kept": 2, "added": 9, "by": [{"sha": "9f3ab01c22", "subject": "Read codes in any case"}]}]),
        commit(14, "Read coupon codes from one table")]},
    "GET .*/memory/record": {**session, "conversation": [{"role": t["role"], "text": t["text"]} for t in talk]},
}

# A thread that holds one of each step: what it read and looked for, commands
# with what they printed, letters to and from other threads, a second agent,
# and an end that failed. Its tests were run, and two commits were made.
call = iter(range(1, 99))


def ran(command: str, output: str, exit: int = 0) -> list[dict]:
    id = f"c{next(call)}"
    return [{"kind": "run", "command": command, "call": id}, {"kind": "out", "call": id, "output": output, "exit": exit}]


TOOK = [
    {"kind": "text", "text": "I'll look at how `shop/pricing.py` handles codes today."},
    {"kind": "read", "path": "shop/pricing.py"}, {"kind": "read", "text": "grep discount"}, {"kind": "read", "path": "shop", "text": "list"},
    *ran("python tools/where.py", '{"python": "3.11.9", "platform": "darwin-arm64", "checked": true}'),
    *ran("python -m pytest -v", "\n".join(f"shop/test_pricing.py::test_case_{n} PASSED" for n in range(1, 40)), 1),
    {"kind": "letter", "name": "Make the scale kernel faster", "thread": "T0", "text": "The price table moved to `shop/prices.py`."},
    {"kind": "sent", "name": "What does HALF do at the till?", "thread": "T0", "text": "SPRING is in. It is read in any case.", "output": "held until that thread is done"},
    {"kind": "agent", "text": "Codex"},
    {"kind": "text", "text": "Both threads know now. The tests still have one failure, which is about `SPRING` in lower case."},
    {"kind": "error", "text": "The connection closed before the answer ended."},
]


def changed(path: str, added: int, deleted: int, *lines: str) -> dict:
    return {"id": path, "path": path, "header": "@@ -12,4 +12,6 @@ def discount(total, code):", "added": added, "deleted": deleted, "state": "open",
            "lines": list(lines) or [" context", "+added"]}


HUNKS = [
    changed("shop/pricing.py", 2, 0, '     if code == "HALF":', "         return total / 2", '+    if code == "SPRING":', "+        return total * 0.9", "     return total"),
    changed("shop/till/rounding.py", 12, 3), changed("docs/pricing.md", 2, 2), changed("test/test_pricing.py", 31, 0),
]
ASKED = note("S1", "Read SPRING in any case", {}, status="needs_review", task="T9")
THREAD = {
    **held("T9", TOOK, "needs_review", HUNKS, **{"POST .*/tasks/T9/run": {
        "command": "python -m pytest -q shop", "exit": 1, "output": "\n1 failed, 12 passed in 0.84s\n", "seconds": 1.4, "truncated": False, "timed_out": False}}),
    **notes([ASKED, note("S2", "Added `SPRING` beside `HALF`.", {}, kind="summary", author="agent", reply_to="S1", task="T9")], [
        task("T9", "S1", results=["S2"], status="needs_review", worktree="/tmp/w", branch="codenib/task-t9",
             checks={"command": "python -m pytest -q", "status": "failed", "summary": "1 failed, 12 passed in 0.84s", "seconds": 0.84,
                     "output": "FAILED shop/test_pricing.py::test_spring_is_read_in_capitals\n1 failed, 12 passed in 0.84s"},
             diff={"files": [{"path": h["path"], "added": h["added"], "deleted": h["deleted"]} for h in HUNKS], "commits": [
                 {"commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678", "subject": "Take ten percent off with SPRING"},
                 {"commit": "0f9e8d7c6b5a49382716050403020100ffeeddcc", "subject": "Say in the README which codes there are, and until when each can be used"}]})]),
}
# A fork whose last command failed: all that a thread's foot can say at once.
FORKED = {
    **held("T4", [{"kind": "text", "text": "`SUMMER` goes beside `SPRING`."}, *ran("python -m pytest -q", "1 failed, 12 passed in 0.84s", 1)], "needs_review", HUNKS[:1]),
    **notes([note("K0", "Which codes does the till take, and until when can each be used?", {}, status="answered", task="T1"), note("K1", "Take SUMMER as well", {}, status="needs_review", task="T4")],
            [task("T1", "K0"), task("T4", "K1", status="needs_review", parent="T1", worktree="/tmp/w", branch="codenib/task-t4",
                                    diff={"files": [{"path": h["path"], "added": h["added"], "deleted": h["deleted"]} for h in HUNKS[:1]], "commits": []})]),
}


def about(n: int, **more) -> dict:
    return {"page": "", "path": "shop/pricing.py", "start_line": n, "end_line": n, "quote": "", "block": "", **more}


FILE_NOTES = notes(
    [note("F1", "Why is the code looked up before the total?", about(12), status="answered", task="T5"),
     note("F2", "A cart with nothing in it is charged nothing: `discount` returns the total as it is.", about(12), kind="answer", author="claude-code", reply_to="F1", task="T5"),
     note("F3", "Round to cents here, not at the till", about(14), task="T6")],
    [task("T5", "F1", results=["F2"]), task("T6", "F3", status="running", finished="")],
)


def talk(id: str, asked: str, took: list[dict], said: str = "", status: str = "done", hunks: list[dict] | None = None, over: dict | None = None, **more) -> dict:
    """A project with one thread in it. *over* is answered before the rest."""
    ask = note(f"{id}-ask", asked, {}, task=id, status="answered" if status == "done" else status)
    told = [note(f"{id}-told", said, {}, kind="summary", author="agent", reply_to=ask["id"], task=id)] if said else []
    about = {"worktree": "/tmp/w", "branch": f"codenib/task-{id.lower()}"} if hunks or more.get("mode") == "plan" else {}
    if hunks:
        about["diff"] = {"files": [{"path": h["path"], "added": h["added"], "deleted": h["deleted"]} for h in hunks], "commits": []}
    return {**(over or {}), **held(id, took, status, hunks), **notes([ask, *told], [task(id, ask["id"], results=[t["id"] for t in told], status=status, **{**about, **more})])}


# An answer that uses all of Markdown.
ANSWER = """The totals agree now. What was wrong:

> A total is rounded once, when the tax is known.

## What I changed

`discount` in [shop/pricing.py](shop/pricing.py) takes the code in any case, and `checkout` rounds **once**.

1. Read the code
   - in any case
   - and no spaces
2. Round at the end

| Case | Before | After |
| :--- | ---: | ---: |
| `half` | 10.00 | 5.00 |
| A basket of three things whose prices have three decimals each | 9.99 | 10.00 |

- [x] the code
- [ ] the page that explains it

---

> [!WARNING]
> `SPRING` ends in May. ~~No one~~ The till should say so.
"""

# A document that says who keeps it, with a table wider than its words.
OWNED = """```yaml front-matter
title: Checkout design
owner: shop
status: draft
```

# Checkout design

The till asks for a code.

| Where | What is done there when a code is given | Who keeps it | Since |
| :--- | :--- | :---: | ---: |
| `shop/pricing.py` | The total is taken first and the code is applied once to it, after every line was rounded | till | 2024 |
| `shop/checkout.py` | Asks `discount` and rounds | till | 2023 |

> [!NOTE]
> Codes are read in any case.

## Codes

- [x] Half price
- [ ] Coupons by mail
"""

# A change that was read in part: comments in each state they have, hunks that
# were kept and taken out, and a file that only came along.
READ = [
    HUNKS[0],
    {**changed("shop/till/rounding.py", 3, 1, " def rounded(total):", "-    return round(total)", "+    # A cent is the smallest coin there is.", "+    cents = round(total * 100)", "+    return cents / 100"), "state": "accepted"},
    {**changed("docs/pricing.md", 1, 1, "-Half off.", "+Half off, until spring.", " "), "state": "rejected"},
    {**changed("test/test_pricing.py", 2, 0), "pulled": True},
]


def remark(id: str, text: str, path: str, line: int, quote: str, status: str) -> dict:
    return note(id, text, {"page": "", "path": path, "start_line": line, "end_line": line, "quote": quote, "side": "new"}, kind="comment", status=status, task="T9")


REVIEWED = {
    **held("T9", TOOK[:4], "needs_review", READ),
    "GET .*/tasks/T9/diff": {"patch": "", "hunks": READ, "pulled": {"commits": ["9f3ab01c22", "1d2e3f4a5b"], "files": 7}},
    **notes([ASKED, note("S2", "Added `SPRING` beside `HALF`.", {}, kind="summary", author="agent", reply_to="S1", task="T9"),
             remark("M1", "Why 0.9 and not a table of codes?", "shop/pricing.py", 15, "        return total * 0.9", "answered"),
             note("M2", "There are two codes so far. A table pays from the third on; `discount` stays one place either way.", {}, kind="answer", author="agent", reply_to="M1", task="T9"),
             remark("M3", "Lower case as well", "shop/pricing.py", 14, '    if code == "SPRING":', "draft"),
             remark("M4", "This one was not heard", "shop/pricing.py", 16, "    return total", "failed"),
             remark("M5", "Say until when", "docs/pricing.md", 3, "Half off for good.", "answered")],
            [task("T9", "S1", results=["S2"], status="needs_review", worktree="/tmp/w", branch="codenib/task-t9",
                  diff={"files": [{"path": h["path"], "added": h["added"], "deleted": h["deleted"]} for h in READ], "commits": []})]),
}


def does(state: str, *told: dict, **more) -> dict:
    """What the change does, as an agent tells it, or why it does not."""
    return {".*/behaviours$": {"state": state, "field": {"files": [], "steps": []}, "behaviours": list(told), "missed": [], "unread": 0, **more}, **REVIEWED}


DOES = does(
    "ready",
    {"now": "SPRING takes ten percent off", "before": "An unknown code changed nothing, and nobody was told", "kind": "new", "asked": True, "try": "checkout(items, 'SPRING')", "hunks": [READ[0]["id"]], "lines": 2, "tested": True},
    {"now": "A total is rounded to a cent", "before": "It was rounded to a whole number", "kind": "fixed", "asked": False, "try": "", "hunks": [READ[1]["id"]], "lines": 4, "tested": False},
    {"now": "The rounding has a helper of its own", "before": "", "kind": "inside", "asked": True, "try": "", "hunks": [READ[1]["id"]], "lines": 3, "tested": False},
    {"now": "Half price ends in spring", "before": "It had no end", "kind": "changed", "asked": False, "try": "", "hunks": [READ[2]["id"]], "lines": 2, "tested": False},
    missed=[READ[1]["id"]], unread=12)

# A plan that waits for a word.
PLAN = talk("T8", "Plan how to read SPRING in any case", [
    {"kind": "text", "text": "I read `shop/pricing.py` and its tests."}, {"kind": "read", "path": "shop/pricing.py"},
    {"kind": "text", "text": "1. Lower the code once in `discount()`.\n2. Add a test for `spring`."}],
    "1. Lower the code once in `discount()`.\n2. Add a test for `spring`.", mode="plan")

# An agent that handed a part of its work to another, with a long request.
REQUEST = (
    "Look at every place in `shop/` and in `test/` where a price, a total or a discount is rounded, and say for each of them what is rounded, to how many places, "
    "and who reads the result afterwards.\n\nLeave the tax alone: another agent is at work on it.\n\n- Name the file and the line.\n- Say whether the receipt reads it.\n"
    "- Say whether a test holds it, and which.\n\nAnswer with a list, the one that the receipt reads first, and nothing else. Do not change any file."
)
HANDED = talk("T7", "Where do prices round?", [
    {"kind": "text", "text": "I'll have one agent look at the rounding first."},
    {"kind": "run", "name": "Find where prices round", "text": REQUEST, "call": "h1", "command": "subagent: Find where prices round"},
    {"kind": "read", "path": "shop/pricing.py", "within": "h1"},
    {"kind": "run", "command": "grep -rn round shop", "within": "h1", "call": "h2"},
    {"kind": "out", "call": "h2", "output": "shop/pricing.py:14: return round(total, 2)", "exit": 0, "within": "h1"},
    {"kind": "text", "text": "`shop/pricing.py:14` rounds the total to 2 places. The receipt reads it; no test holds it.", "within": "h1"},
    {"kind": "out", "call": "h1", "output": "`shop/pricing.py:14` rounds the total to 2 places."},
    {"kind": "text", "text": "Only one place rounds, and the receipt reads it."},
], "Only one place rounds.", subagents=[{"call": "h1", "name": "Find where prices round", "at": ago(49), "ended": ago(44)}])

# What a thread runs in, nearly full.
SESSION = {
    "known": True, "model": "claude", "version": "2.1.0", "cwd": "/tmp/w", "context": 171000, "window": 200000, "compacted": 2,
    "mcp": [{"name": "codenib", "status": "connected", "calls": 4}, {"name": "github", "status": "needs-auth", "calls": 0},
            {"name": "a-connector-with-a-name-of-its-own-and-more", "status": "failed", "calls": 0}, {"name": "claude.ai Gmail", "status": "connected", "calls": 0}],
    "skills": ["pdf", "docx"], "skills_used": {"pdf": 2}, "tools": {"Read": 14, "Bash": 3},
    "instructions": [{"name": "CLAUDE.md", "path": "/tmp/w/CLAUDE.md", "of": "project"}],
    "memory": [{"path": "/Users/me/.claude/projects/shop/memory", "notes": ["rounding.md", "codes.md"]}],
}

# A change to a kernel whose line reads far memory again.
SCALE = {"id": "k", "path": "src/scale.metal", "header": "@@ -10,7 +10,8 @@ kernel void scale(", "added": 3, "deleted": 1, "state": "open", "lines": [
    " kernel void scale(device const float* src [[buffer(0)]],", "                   device float* dst [[buffer(1)]],", "                   uint i [[thread_position_in_grid]]) {",
    "-  dst[i] = src[i] * 2.0f;", "+  float x = src[i];", "+  dst[i] = x * 2.0f", "+         + src[i] * bias[i];", " }"]}


def moved(line: int, *moves: tuple[str, str, str]) -> dict:
    return {"line": line, "moves": [{"way": way, "what": what, "memory": [memory]} for way, what, memory in moves]}


AGAIN = talk("T6", "Add the bias to scale", TOOK[:2], status="needs_review", hunks=[SCALE], over={
    "GET .*/tasks/T6/kernels": {"kernels": [], "touched": []},
    "GET .*/tasks/T6/data-path": {
        "functions": [{"name": "scale", "path": "src/scale.metal", "line": 10, "end": 17, "kernels": ["scale"], "missed": [], "followed": True, "memories": ["threadgroup", "constant", "device"],
                       "lines": [moved(13, ("in", "src[i]", "device")), moved(14, ("out", "dst[i]", "device")), moved(15, ("in", "src[i]", "device"), ("in", "bias[i]", "constant"))],
                       "again": [{"line": 15, "what": "src[i]", "memory": "device", "kernels": ["scale"], "new": True, "first": {"path": "src/scale.metal", "line": 13, "way": "in", "what": "src[i]"}}], "unread": []}],
        "before": {"src/scale.metal": [moved(13, ("out", "dst[i]", "device"), ("in", "src[i]", "device"))]}, "gone": [], "edited_since": [], "whole": True}})

# A lesson that later threads hit again.
LESSON = {"path": "AGENTS.md", "kind": "pitfall", "why": "Three threads ran the tests without the shop on the path and read the failure as their own."}
LESSONS = {"GET .*/doc-updates$": {
    "watching": True, "threads": [], "broken": [],
    "proposals": [{
        "id": "U1", "agent": "claude-code", "status": "applied", "created": 1, "finished": 2, "summary": "One lesson on how the tests are run.",
        "thread": {"key": "codenib:T1", "source": "codenib", "title": "Make the discount apply once", "id": "T1", "started": ago(60 * 27), "updated": ago(60 * 26), "requests": 3, "state": "applied"},
        "edits": [{**LESSON, "evidence": "python -m pytest test/ failed until it ran from the root", "old": "Run the tests with pytest.", "new": "Run the tests with `python -m pytest` from the root.",
                   "diff": "@@ -3,1 +3,1 @@\n-Run the tests with pytest.\n+Run the tests with `python -m pytest` from the root."}],
        "dropped": [], "applied": [0], "written": ["AGENTS.md"]}],
    "lessons": [{**LESSON, "id": "l:U1:0", "proposal": "U1", "index": 0, "written": 1, "seen_before": 2, "threads": 5, "in_docs": True, "hit_again": [
        {"proposal": "U2", "title": "Add TWOOFF next", "source": "codenib", "ended": ago(300), "evidence": "ModuleNotFoundError: No module named 'shop'. I ran it from test/; from the root it passes."},
        {"proposal": "U3", "title": "What does HALF do at the till?", "source": "claude", "ended": ago(900), "evidence": ""}]}],
}}

# Who wrote a line, with the issues that its commit names.
ORIGIN = {"GET .*/origin": {
    "symbol": {"name": "discount", "leaf": "discount", "kind": "function", "line": 9, "end_line": 20}, "reading": False,
    "sessions": [{"key": "s1", "agent": "Claude Code", "started": ago(70), "title": "Make the discount apply once"}],
    "origins": [{"sha": "9be8ade7", "author": "Ada", "date": ago(72), "subject": "fix: apply the discount once (#12)", "agent": "Claude Code", "task": "", "title": "", "refs": [12, 9], "lines": 4, "line": 9, "uncommitted": False,
                 "said": "The total is a cent off when three things are in the basket. Find where it is rounded, and round it once."},
                {"sha": "1fe8ade7", "author": "Ada", "date": ago(900), "subject": "Start the shop", "refs": [], "lines": 2, "line": 11, "uncommitted": False}],
    "uses": {"total": 9, "tests": 2, "precision": "name", "shared": 0, "column": 4, "places": [{"path": "shop/checkout.py", "line": 6, "text": "    return discount(total, code)", "test": False}]},
    "docs": [{"path": "docs/pricing.md", "line": 3, "names": "discount", "section": "Pricing", "older": True}]}}

# The time machine, over three commits of four files: what was asked for at
# length, and a commit with files of every kind.
SAID = (
    "The total on the receipt is a cent off from what the till shows when three things are in the basket and a code is typed, because each line is rounded on its own "
    "before the code is applied. Find every place that rounds, say which of them the receipt reads, and round once, at the end. Keep the tests that are there, and add "
    "one with three lines and the code HALF. Do not touch the tax, which another thread is at work on, and do not change what a code takes off. When it is done, write "
    "in docs/pricing.md where the sum is rounded now, in one sentence."
)
DEEP = "shop/a/long/way/down/to/the/table_of_old_prices_by_year.py"


def step_of(n: int, subject: str, *changes: list, **more) -> dict:
    return {"sha": f"{n}" * 40, "date": ago(4000 - 1000 * n), "author": "Ada", "subject": subject, "body": "", "changes": list(changes), "wrote": 4, "gone": 2, "files": len(changes), **more}


PLAYED = {
    "GET .*/replay/talks": {
        "talks": [{"key": "k1", "agent": "Claude Code", "title": "Round the total once", "task": "", "place": "", "asks": [{"at": ago(2100), "text": SAID,
                   "answer": "Three places rounded: `line_total`, `discount` and the receipt itself. The receipt reads the second. Now only `total()` rounds, after the code. I added a test with three lines and `HALF`, "
                             "ran `python -m pytest -q` (13 passed), and wrote one sentence in `docs/pricing.md`. I did not touch the tax."}]}],
        "steps": {"2" * 40: {"asks": [[0, 0, 12]], "lines": 14, "matched": 12}}},
    "GET .*/replay/commit": {"files": [
        {"path": "shop/prices.py", "wrote": 2, "gone": 2, "hunks": [{"line": 3, "was": 3, "lines": [" PRICES = {", '-    "apple": 3, "pear": 4,', '+    "apple": 4, "pear": 5,', " }"]}]},
        {"path": "package-lock.json", "wrote": 1204, "gone": 977, "left": "made", "hunks": []}, {"path": "docs/pears.png", "wrote": 0, "gone": 0, "left": "binary", "hunks": []},
        {"path": DEEP, "wrote": 8, "gone": 6102, "left": "long", "hunks": []}, {"path": "run.sh", "wrote": 0, "gone": 0, "hunks": []}]},
    "GET .*/replay([?]|$)": {
        "head": "3" * 40, "left_out": 0,
        "files": [{"path": p, "before": ""} for p in ("README.md", "docs/pricing.md", "shop/checkout.py", "shop/pricing.py")],
        # A line is told by its shape (codenib/web/replay.py), three letters each.
        "steps": [step_of(1, "Start the shop", [0, [[0, 0, "#)###^"]]], [1, [[0, 0, "#,###`###-###G"]]], [2, [[0, 0, "#;###N#####B'O'R'/+H'="]]], [3, [[0, 0, "#>###C#####5'C'@#####='K'9+;'3"]]]),
                  step_of(2, "fix: round the total once, at the end", [3, [[9, 2, "'='K"]]], [2, [[4, 1, "B'O"]]], said=SAID, agent="Claude Code"),
                  step_of(3, "chore: bring the price table and the lock file up to date", [3, [[1, 1, "'='"]]], [0, [[1, 1, "#)"]]],
                          body="The table had prices of last year for two things.\n\nThe lock file was written by the tool with the new versions; nothing else in it was touched by hand.")]},
}

#: The last commit, written in two exchanges of one conversation.
BOTH = {
    "talks": [{"key": "k1", "agent": "Claude Code", "title": "Round the total once", "task": "T9", "place": "", "asks": [
        {"at": ago(2100), "text": SAID, "answer": "The table has this year's prices."},
        {"at": ago(2000), "text": "Also write the lock file again with `npm install`, and leave the rest of it as it is.", "answer": "Done. Only the versions changed."}]}],
    "steps": {"3" * 40: {"asks": [[0, 0, 1], [0, 1, 1]], "lines": 2, "matched": 2}}
}

# The project's web page: nothing that answers yet, and a server that stopped.
SERVER = {"running": False, "command": "npm run dev", "urls": [], "error": "", "log": "> shop@1.0.0 dev\n> vite --port 3000\n\nError: Port 3000 is in use, trying another one...\nError: no port is free",
          "commands": [{"command": "npm run dev", "name": "web/package.json", "port": 3000}, {"command": "python -m http.server 8000", "name": "Makefile", "port": 8000}]}

# Machines in each state that one can be in.
READY = {"alias": "build-box", "added": True, "codenib_command": None, "probed": True, "reachable": True, "outdated": False, "error": None, "version": "codenib 0.2.7", "git": True, "herdr": True,
         "agents": [{"id": "claude-code", "installed": True, "signed_in": True, "detail": None}]}
MACHINES = [READY, {**READY, "alias": "gpu-01", "version": None, "herdr": False, "agents": []}, {**READY, "alias": "lab-with-a-long-name-in-the-basement", "version": "codenib 0.2.4", "outdated": True},
            {**READY, "alias": "nas", "reachable": False, "version": None, "git": False, "agents": [], "error": "nas did not answer. Is it on, and on this network?"},
            {**READY, "alias": "old-mac", "added": False, "probed": False, "version": None, "agents": []}]
REASON = "No space left on device: '/home/dev/.local/share/codenib/venv/lib/python3.11/site-packages/igraph'"
INSTALL = ("Collecting codenib[graph,mcp]\n  Downloading codenib-0.2.7-py3-none-any.whl (4.1 MB)\nCollecting igraph>=0.11\n  Using cached igraph-0.11.8-cp39-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl.metadata (3.8 kB)\n"
           f"ERROR: Could not install packages due to an OSError: [Errno 28] {REASON}")

# The models of an agent, with earlier ones.
MODELS = {"GET .*/agent-commands": {"commands": [], "models": [
    {"id": "", "label": "Default model", "description": "What your account starts with", "efforts": [], "older": False},
    {"id": "large", "label": "Large", "description": "The most capable, for hard work", "efforts": ["low", "medium", "high"], "older": False},
    {"id": "quick", "label": "Quick", "description": "For everyday work", "efforts": [], "older": False},
    {"id": "large-4", "label": "Large 4", "description": "An earlier model", "efforts": [], "older": True}]}}

# -- A document --------------------------------------------------------------

pick = ("(() => { const p = [...document.querySelectorAll('.article .block p')].find((x) => x.textContent.startsWith('The checkout')); const r = document.createRange(); r.selectNodeContents(p);"
        " const s = getSelection(); s.removeAllRanges(); s.addRange(r); p.closest('.article').dispatchEvent(new PointerEvent('pointerup', { bubbles: true })); })()")


def scroll(to: int) -> str:
    return f"document.querySelector('.main-scroll [data-slot=\"scroll-area-viewport\"]').scrollTop = {to}"


page("20-design", {"kind": "page", "page": PAGE}, {**DOCUMENT, **NOBODY}, ".design-plan", rings=True,
     # What is written begins at the page's edge, whatever it is...
     expect=f"{edge('.article h1', '.article .block p', '.article h2', '.design-plan h2')}"
            # ...and one key builds what the page plans.
            f" && /^Build both with /.test({q('.design-plan button')}.textContent.trim()) && {high('.design-plan li', 28)}")
step("20a-middle", run=scroll(420), settle=300)
step("20b-end", run=scroll(9000), settle=300, rings=True)
# A source near the window's lower edge opens upward: under its words there
# was room for two lines of code.
step("20c-source", click=".sources .src-mark", wait=".src-pop .code-row", timeout=10000, settle=500,
     expect=f"{box('.src-pop')}.height > 180 && document.querySelectorAll('.src-pop .code-row').length > 8 && {box('.src-pop')}.bottom <= innerHeight - 8")
step("20d-shut", press="Escape", run=scroll(0), settle=300)
step("20e-menu", hover=".article .block >> nth=1", click=".article .block-handle >> nth=1", wait=".block-menu", settle=300, expect=high(".block-menu [role=menuitem]", 28))
step("20f-note", click=".block-menu >> text=Leave a note", wait=".composer textarea", settle=300)
step("20g-typed", type="Ask Kim before this page moves", settle=200, rings=True,
     # Its keys stand in one line with what it says about itself.
     expect=level(".composer-hint", ".composer-keys"))
step("20h-not", click=".composer >> text=Cancel", settle=300, expect="!document.querySelector('.composer')")
# Who improves it begins at the page's edge and the keys end with the box,
# also where the two take a line each.
ends = ("((box, by, keys) => Math.abs(keys.right - box.right) <= 1 && Math.abs(by.left + 8 - box.left) <= 1 && by.right <= box.right + 1)"
        f"({box('.composer textarea')}, {box('.composer-by')}, {box('.composer-keys')})")
step("20i-picked", run=pick, wait=".select-bar", settle=300)
step("20j-improve", click=".select-bar >> text=Improve this passage", wait=".composer textarea", settle=300, expect=ends)
step("20k-not", click=".composer >> text=Cancel", settle=300)

# Notes in each state they have, beside the words they are about.
page("21-notes", {"kind": "page", "page": PAGE}, {**DOCUMENT, **NOTED}, ".notes .note >> nth=2", rings=True,
     expect=f"{MARKED} === 3 && {says('.notes', 'You asked', 'Read the whole answer', 'Claude Code could not finish', 'Try again', 'Claude Code is working')}")
step("21a-inbox", click=".app-sidebar >> text=Board", wait=".inbox-title", settle=500)
# The words stay marked when the page is come back to: its notes are known then
# before its text is drawn, and the marks went with the text they were put on.
step("21b-back", run="window.__MENU__('go-back')", wait=".notes .note >> nth=2", timeout=10000, settle=700, expect=f"{MARKED} === 3")
# A thread is read and answered in one place, the panel.
step("21c-read", click=".notes >> text=Read the whole answer", wait=".agent-panel .tp-events", timeout=10000, settle=500)
step("21d-shut", run="document.querySelector('[aria-label^=\"Hide the agent\"], [aria-label^=\"Close the agent\"]')?.click()", settle=300)

# -- A file ------------------------------------------------------------------

# A comment on lines is as wide as the code that is seen. It was as wide as the
# longest line: writing in it drew the code out of sight on the left.
inside = ("((pane, one) => one.right <= pane.right + 1 && one.left >= pane.left)"
          f"({box('.file-editor')}, {box('.fe-comment')})")
# What is clicked is brought into sight first, so the code may stand scrolled a
# little to the side already: writing must not move it further.
aside = f"{q('.cm-scroller')}.scrollLeft"
# A line's number stands on its line, below a comment too.
numbered = ("((lines, numbers) => lines.length > 9 && lines.every((l, i) => !numbers[i] || Math.abs(numbers[i].getBoundingClientRect().top - l.getBoundingClientRect().top) <= 1))"
            "([...document.querySelectorAll('.cm-line')], [...document.querySelectorAll('.cm-lineNumbers .cm-gutterElement')].filter((n) => /\\d/.test(n.textContent) && n.getBoundingClientRect().height))")
# In the narrowest pane there is: a file with the agent's panel beside it.
page("22-file", FILE, {**NAMES, **NOBODY}, ".file-editor .cm-line", beside=True, rings=True)
step("22a-comments", click="[aria-label='Comment on lines']", wait=".fe-strip", settle=300)
step("22b-line", click=".cm-line >> text=Charge the customer", wait=".fe-comment textarea", settle=300)
step("22c-typed", run=f"window.__aside = {aside}", type="Say that it rounds to a cent, and that a cart with nothing in it is not charged.",
     settle=300, rings=True, expect=f"{inside} && {aside} === window.__aside && {numbered}")
step("22d-second", click=".cm-line >> text=return round", settle=300, expect=f"{inside} && {numbered}")

page("23-card", FILE, {**NAMES, **NOBODY}, ".file-editor .cm-line", settle=900)
step("23a-card", hover=".cm-line >> nth=9 >> text=discount", wait=".nav-card", timeout=10000, settle=300, expect=says(".nav-card", "def discount(total, code):", "A total after a discount code."))
step("23b-uses", click=".nav-card footer button >> nth=1", wait=".uses", settle=400, rings=True, expect=f"{high('.uses-row', 28)} && {high('.uses header', 36)}")

page("24-picture", {**FILE, "file": "docs/till.png"}, {"GET .*/files/image": {"type": "image/png", "data": DOT}, **NOBODY}, ".fp-picture img, .file-picture img", settle=500)
page("24a-not", {**FILE, "file": "docs/till.png"}, {"GET .*/files/image": {"__error": "HTTP 500: the picture could not be read"}, **NOBODY}, ".empty-state", settle=400,
     expect=f"{edge('.empty-state h2', '.empty-state p')} && {says('.empty-state', 'Try again')}")

# What was asked about a file is read beside it. It had a box of its own, with
# its words 24px from where a thread's are.
page("25-told", {**FILE, "file": "shop/pricing.py"}, FILE_NOTES, ".file-editor .cm-line", settle=900)
step("25a-told", press="Meta+l", wait=".ag-note >> nth=1", settle=500, rings=True,
     expect="((panel) => [...document.querySelectorAll('.ag-note .note-said, .ag-note .note-ask')].every((e) => Math.abs(e.getBoundingClientRect().left - panel.left - 48) <= 1)"
            " && [...document.querySelectorAll('.ag-note .status-mark')].every((e) => ((m) => m.left - panel.left >= 24 && m.right - panel.left <= 40)(e.getBoundingClientRect())))"
            f"({box('.agent-panel')})")
step("25b-threads", click=".ag-title", wait=".tlist-menu .tlist-row", settle=300, expect=high(".tlist-row", 44))
step("25c-shut", press="Escape", settle=200)


# A file's past: read, not there, and not to be read.
def past(name: str, answers: dict, wait: str, **does) -> None:
    page(name, {**FILE, "file": "shop/pricing.py"}, {**answers, **NOBODY}, ".file-editor .cm-line", beside=True, settle=600)
    step(f"{name}-more", click="[aria-label='More for this file']", wait="[role=menuitem]", settle=200)
    step(f"{name}-open", click="[role=menuitem] >> text=History", wait=wait, settle=500, **does)


# A commit's title comes first. In a narrow pane its hash and what became of
# it left it room for one letter.
titles = "[...document.querySelectorAll('.hist-sum .hist-title')].every((t) => t.scrollWidth <= t.clientWidth + 1 || t.getBoundingClientRect().width > 180)"
# The keyboard's ring is for who uses the keyboard: after a menu that was used
# with the pointer none stays on its key, and after one used by keys it does.
ring = "((e) => e.matches(\"[aria-label='More for this file']\") && getComputedStyle(e).outlineStyle !== 'none' && parseFloat(getComputedStyle(e).outlineWidth) > 0)(document.activeElement)"
past("26-past", HISTORY, ".hist-list .hist-sum >> nth=2", expect=f"{titles} && !{ring}")
step("26a-keys", press="Enter", wait="[role=menuitem]", settle=200)
step("26b-ring", press="Escape", settle=300, rings=True, expect=f"!document.querySelector('[role=menuitem]') && {ring}")
step("26c-session", click=".hist-sum >> text=Why HALF", wait=".hist-body .hist-turn", settle=300,
     # Words of a session are written as they were: code is set as code.
     expect="document.querySelector('.hist-body .hist-turn code')?.textContent === 'discount'")
step("26d-whole", click=".hist-body >> text=Read the whole session", wait=".hist-dialog .hist-turn", settle=400, rings=True)
step("26e-shut", press="Escape", settle=300)
step("26f-commit", click=".hist-sum >> text=Round every price", wait=".hist-body .hist-warn", settle=300, expect=says(".hist-body", "9f3ab01", "Read codes in any case"))
past("27-none", {"GET .*/memory/file": {"status": "ready", "sessions": [], "commits": [], "window": 5000}}, ".hist-note")
past("28-failed", {"GET .*/memory/file": {"status": "failed", "error": "git log ended with exit code 128"}}, ".hist-note >> text=Try again", rings=True)

# -- A thread ----------------------------------------------------------------

page("29-thread", {"kind": "task", "task": "T9"}, THREAD, ".tv-events[data-live=no] .tp-go-on", rings=True,
     expect=f"{edge('.tv-events .tp-say-text', '.tv-events .tp-group-what')} && {says('.tv-events', 'Make the scale kernel faster', 'Codex', 'Go on from here')}")
step("29a-steps", click=".tp-group-head", wait=".tp-group-steps .tp-tool", settle=300, rings=True,
     # A search says what was looked for. It was told as a file that was read.
     expect=says(".tp-group-steps", "Searched for", "Listed"))
step("29b-printed", click=".tp-group-steps .tp-tool-command >> nth=1", wait=".tp-group-steps .tp-tool-body", settle=300)
step("29c-checks", click="button.tp-checks-head", wait=".tp-checks .tp-tool-body", settle=300, rings=True)
# A command is one part of the thread, whoever ran it. The thread goes to its
# end for the person's own: the line they write on was pushed out of the window.
step("29d-typed", click=".tv-box textarea", type="! python -m pytest -q shop", settle=200)
step("29e-ran", press="Enter", wait=".tv-runs .tv-run", timeout=10000, settle=600, rings=True,
     expect=f"{says('.tv-runs', 'python -m pytest -q shop', 'exit 1')} && {edge('.tv-runs .tp-output')}"
            f" && {box('.tv-box textarea')}.bottom <= {box('.tv-log')}.bottom")

# How it stands is told in full at the thread's foot. Where a fork came from
# gives way to that: cut with a sign, or gone whole where no name would fit.
page("29f-fork", {"kind": "task", "task": "T4"}, FORKED, ".tv-head .tv-failed",
     expect=f"{whole('.tv-head > .tp-sub')} && {says('.tv-head', 'Waiting for your review', 'its last command failed', 'forked from')}"
            " && ((row, said) => said.top >= row.bottom || said.right <= row.right + 1)(document.querySelector('.tv-forked').getBoundingClientRect(), document.querySelector('.tv-forked > span').getBoundingClientRect())")

page("30-inbox", {"kind": "inbox"}, THREAD, ".inbox .task-row", kept={"codenib.inbox.view": "list"}, settle=500, rings=True)
# Its steps stood 24px to the right of its words.
step("30a-thread", click=".inbox .task-row", wait=".inbox-steps .tp-group-head", timeout=10000, settle=500, rings=True, expect=edge(".inbox-steps .tp-say-text", ".inbox-steps .tp-group-what"))

# What comes from GitHub, and what an agent proposes: nothing in the check's own
# project brings either. A draft that is longer than its box says so.
DRAFT = """Thanks for the report. `SPRING` is read in any case now: `discount()` turns the code to upper case before it looks it up, as the till does.

Two things to know before you take it over:
- a basket of 100.00 with `spring` now costs 90.00, where it cost 100.00 before;
- a code with a space at its end is still not found, because the till cuts it off itself;
- `HALF` was read in any case already, by a line of its own that is gone now.

The test is `test_a_code_is_read_in_any_case` in `test/test_pricing.py`. It fails on the commit before and passes now.

```python
def test_a_code_is_read_in_any_case():
    assert discount(100.0, "spring") == 90.0
```

If you would rather have the till turn it to upper case for every shop, say so and I will move it there."""
GITHUB = {
    "GET .*/threads/inbox$": {
        "available": True,
        "repo": "example/shop",
        "drafts": [
            {"id": "d1", "ticket": 41, "thread": 41, "url": "https://github.com/example/shop/issues/41", "kind": "reply", "status": "draft", "created": ago(12), "text": DRAFT},
            {"id": "d2", "ticket": 38, "thread": 38, "url": "https://github.com/example/shop/issues/38", "kind": "question", "status": "question", "created": ago(40),
             "text": "Should two codes ever be taken together? The till takes one, and the issue asks for both."},
        ],
        "tickets": [
            {"id": 41, "title": "SPRING is not taken when it is typed in lower case at the till or in the app", "thread": 41, "url": "https://github.com/example/shop/issues/41", "unread": 3, "updated": ago(25), "kind": "issue"},
            {"id": 44, "title": "Round each line of a basket", "thread": 44, "url": "https://github.com/example/shop/pull/44", "unread": 1, "updated": ago(300), "kind": "pull_request"},
        ],
    },
    "GET .*/doc-updates$": {
        "watching": True,
        "proposals": [
            {"id": "u1", "agent": "claude-code", "status": "needs_review", "created": 3, "dropped": [], "edits": [{"path": "docs/pricing.md"}, {"path": "README.md"}],
             "thread": {"key": "codenib:T9", "source": "codenib", "id": "T9", "title": "Read SPRING in any case", "started": ago(60), "updated": ago(20), "requests": 2}},
            {"id": "u2", "agent": "codex", "status": "working", "created": 2, "dropped": [], "edits": [],
             "thread": {"key": "codex:c1", "source": "codex", "id": "c1", "title": "Why do the totals differ?", "started": ago(90), "updated": ago(70), "requests": 1}},
            {"id": "u3", "agent": "claude-code", "status": "failed", "created": 1, "error": "the account's limit is reached", "dropped": [], "edits": [],
             "thread": {"key": "claude-code:s1", "source": "claude-code", "id": "s1", "title": "Move the codes into their own table", "started": ago(200), "updated": ago(180), "requests": 4}},
        ],
        "threads": [{"key": "codex:c2", "source": "codex", "id": "c2", "title": "Try a faster way to add up a long basket, line by line", "started": ago(400), "updated": ago(380), "requests": 5, "state": "new"}],
        "lessons": [{"id": "l1", "proposal": "u0", "index": 0, "path": "docs/pricing.md", "kind": "add", "why": "", "written": 1, "seen_before": 1, "threads": 3, "hit_again": [], "in_docs": True}],
        "broken": [{"path": "docs/till.md", "title": "The till", "references": 2}],
    },
    "GET .*/revisions$": {"revisions": [
        {"id": "r1", "page": PAGE, "page_title": "How a price is worked out", "quote": "The checkout adds up a basket and takes at most one code.", "comment": "Say why", "agent": "claude-code", "original": "The checkout adds up a basket and takes at most one code.", "status": "needs_review", "created": NOW.timestamp() - 900},
        {"id": "r2", "page": PAGE, "page_title": "How a price is worked out", "quote": "Taxes are added after the code.", "comment": "Say why", "agent": "codex", "original": "Taxes are added after the code.", "status": "working", "created": NOW.timestamp() - 960},
        {"id": "r3", "page": PAGE, "page_title": "How a price is worked out", "quote": "A price is rounded once.", "comment": "Say why", "agent": "codex", "original": "A price is rounded once.", "status": "failed", "created": NOW.timestamp() - 7800},
    ]},
}
page("30a-board", {"kind": "inbox"}, {**GITHUB, **THREAD}, ".inbox-title", kept={"codenib.inbox.view": "board"}, settle=500)
step("30b-github", click="[role=tab]:has-text('List')", wait=".inbox-more", settle=500, rings=True,
     expect=f"{says('.thread-draft', 'nothing reaches GitHub until you send it', 'Send to GitHub')} && {edge('.thread-draft .thread-text p')} && {q('.thread-text')}.dataset.more === 'below'"
            # Every age stands in one column.
            " && new Set([...document.querySelectorAll('.inbox .inbox-group > .task-row > .task-age')].map((e) => Math.round(e.getBoundingClientRect().right))).size === 1")
step("30c-folds", run="for (const d of document.querySelectorAll('.inbox details')) { d.open = true; } document.querySelector('.inbox details').scrollIntoView({ block: 'start' })", settle=300,
     expect=f"{edge('.inbox-lessons', '.inbox-more .task-title')} && ((keys, row) => keys.length === 2 && keys.every((k) => Math.abs(k.getBoundingClientRect().right - row.right + 8) <= 1))([...document.querySelectorAll('.inbox .doc-thread > button')], {box('.inbox .doc-thread')})")

# -- What an agent wrote -------------------------------------------------------

main = f"{box('.window-main')}.left"
page("32-answer", {"kind": "task", "task": "T2"}, talk("T2", "Why do the totals differ?", [{"kind": "text", "text": ANSWER}]), ".tv-events[data-live=no] blockquote", rings=True,
     # Words of someone else are set off, what a document warns of is told in a
     # word, and a box to tick stands where the words begin.
     expect=f"{quoted('.tv-events blockquote')} && /^Warning/.test({q('.tv-events .md-alert')}.textContent.trim()) && !{q('.tv-events')}.textContent.includes('[!')"
            f" && Math.abs({box('.tv-events li input')}.left - {main} - 48) <= 1 && {whole('.tv-events .md-table')}")
# A document has one title, and it comes first: who keeps it stands under it.
titled = f"document.querySelectorAll('.article h1').length === 1 && {box('.article .md-front')}.top >= {box('.article h1')}.bottom && !!{q('.md-front summary svg')}"
page("33-owned", {"kind": "page", "page": PAGE}, {f"GET .*/wiki/{PAGE}": {**DOCUMENT[f"GET .*/wiki/{PAGE}"], "markdown": OWNED, "doc_health": {"checked": True, "links": 3, "broken": [], "planned": []}}, **NOBODY}, ".article .md-front",
     expect=f"{titled} && {whole('.article .md-table')} && {quoted('.article blockquote')}")
step("33a-opened", click=".md-front summary", wait=".md-front[open]", settle=300, rings=True)
# In another checkout the document is a file, and reads the same.
page("33b-worktree", {**FILE, "file": "docs/pricing.md", "checkout": f"{repo}-tax"}, {"GET .*/files/markdown": {"markdown": OWNED}, **NOBODY}, ".article .md-front", expect=f"{titled} && {quoted('.article blockquote')}")

# The work that an agent handed to another: its request is read as words, and no
# empty line stands where it is cut.
page("34-handed", {"kind": "task", "task": "T7"}, HANDED, ".tv-events[data-live=no] .tp-handed", expect=says(".tp-handed", "Find where prices round"))
step("34a-asked", click=".tp-handed", wait=".sub-view .sub-asked", settle=500, rings=True,
     expect=f"document.querySelectorAll('.sub-asked code').length > 1 && !{q('.sub-asked')}.textContent.includes('`') && !/\\n\\s*\\n/.test({q('.sub-asked p')}.innerText)")
step("34b-whole", click=".sub-asked button", settle=300)

# What a thread runs in. Long names give way before what is said of them, and
# what is off is not brighter than its name.
page("35-session", {"kind": "task", "task": "T2"}, talk("T2", "Why do the totals differ?", [{"kind": "text", "text": ANSWER}], over={"GET .*/tasks/T2/session$": SESSION}), ".ss-open")
step("35a-open", click=".ss-open", wait=".ss-panel .ss-row", settle=500, rings=True,
     expect=f"{says('.ss-panel', 'github', 'not used', 'CLAUDE.md')} && {whole('.ss-panel .ss-row:not(:has(.ss-path)) .ss-what')} && {box('.ss-pop')}.top >= 8"
            " && [...document.querySelectorAll('.ss-row.is-off')].every((r) => new Set([...r.children].map((e) => getComputedStyle(e).color)).size === 1)")

# The panel beside a page: what its thread changed, with the failure at the end
# of a line that was cut there, and a plan that waits.
page("36-panel", {**FILE, "file": "shop/pricing.py"}, THREAD, ".agent-panel .ag-diff", beside=True, kept={"codenib.agent-talks": {repo: "T9"}}, rings=True,
     expect=f"{says('.ag-diff', '4 files', 'Review')} && {whole('.agent-panel .tp-group-what')} && {says('.agent-panel .tp-group-what', 'failed)')}")
page("36a-plan", {**FILE, "file": "shop/pricing.py"}, PLAN, ".agent-panel .ag-diff", beside=True, kept={"codenib.agent-talks": {repo: "T8"}}, rings=True, expect=says(".ag-diff", "Carry out the plan"))

# -- A change that is read ----------------------------------------------------

TOLD = {"codenib.review-by": "behaviour"}
page("37-read", {"kind": "review", "task": "T9"}, REVIEWED, ".rv-hunk .rv-note", rings=True,
     # A remark begins where the code it is about does...
     expect="((code, all) => all.length > 2 && all.every((e) => Math.abs(e.getBoundingClientRect().left - code) <= 1))"
            f"({box('.rv-hunk .diff-row.is-add .diff-t')}.left, [...document.querySelectorAll('.rv-notes:not(.is-loose) .rv-note-text')])"
            # ...and the key that shows what came along ends its sentence.
            " && ((p, key) => { const r = document.createRange(); r.selectNode(p.firstChild); r.setEndBefore(key); const last = [...r.getClientRects()].at(-1), at = key.getClientRects()[0];"
            f" return Math.abs(at.top - last.top) < 6 ? at.left - last.right <= 8 : Math.abs(at.left - p.getBoundingClientRect().left) <= 1; }})({q('.rv-pulled')}, {q('.rv-pulled .sb-link')})")
# What was discarded can be put back, so it can still be read.
step("37a-out", run=f"{q('.rv-hunk.is-discarded')}.scrollIntoView({{ block: 'center' }})", settle=500, expect=says(".rv-hunk.is-discarded", "Discarded"))
# What a change does, as its agent tells it: an opened line shows its code in
# the review's own card. One that was left out says so, and no longer counts
# among those to look at.
page("38-does", {"kind": "review", "task": "T9"}, DOES, ".bh-list .bh-head >> nth=2", kept=TOLD, rings=True,
     expect=f"{says('.bh-list', 'SPRING takes ten percent off', 'Not asked for')} && {says('.bh-one[data-out]', 'Left out')} && {says('.bh-sum', '1 of them you did not ask for')}"
            " && [...document.querySelectorAll('.bh-more')].every((e) => Number(getComputedStyle(e).opacity) > 0)")
step("38a-opened", click=".bh-head", wait=".bh-code .rv-file .diff-row", settle=500, rings=True)
page("38b-reading", {"kind": "review", "task": "T9"}, does("reading"), ".bh-state[role=status]", kept=TOLD, expect=level(".bh-state .bh-turning", ".bh-state"))
page("38c-failed", {"kind": "review", "task": "T9"}, does("failed", error="The agent stopped before it answered: the account's limit is reached until 15:00"), ".bh-state", kept=TOLD, rings=True,
     expect=says(".window-main", "the account's limit is reached until 15:00"))
# A line of a kernel that reads far memory which an earlier one has read.
page("39-again", {"kind": "review", "task": "T6"}, AGAIN, ".rv-hunk .diff-row.is-add", settle=1200, rings=True, expect=says(".window-main", "first at"))

# A fork that is being made: what is said of it does not move the keys.
at = f"Math.round({box('.new-task .ag-send')}.left)"
page("40-thread", {"kind": "task", "task": "T9"}, THREAD, ".tv-events[data-live=no]")
step("40a-menu", click="[aria-label='More for this thread']", wait="[role=menuitem] >> text=Fork", settle=300)
step("40b-fork", click="[role=menuitem] >> text=Fork", wait=".new-task .fork-pick", settle=500, rings=True)
step("40c-typed", run=f"window.__MOCK_HOLD__ = 'POST .*/tasks$'; window.__send = {at}", type="Try it with a table of codes", settle=200)
step("40d-starts", press="Enter", wait=".new-task .nt-state", settle=300, expect=f"{at} === window.__send")

# A lesson that later threads hit again, and when its own thread ended: days are
# said as days are, and both quotations stand on one line.
page("41-lesson", {"kind": "docupdate", "id": "U1"}, {**LESSONS, **NOBODY}, ".doc-lesson-since .doc-lesson-quote", rings=True,
     expect=f"{says('.window-main', 'ended yesterday', 'hit it again')} && {quoted('.doc-quote, .doc-lesson-quote')} && !/\\d{{4}}-\\d\\d-\\d\\d/.test({q('.window-main')}.textContent)")

# -- The project --------------------------------------------------------------

# Who wrote a line: the issue that its commit names is a link, and looks it.
page("42-line", {**FILE, "file": "shop/pricing.py"}, {**ORIGIN, **NOBODY}, ".file-editor .cm-line", settle=900)
step("42a-line", click=".cm-line >> nth=8", settle=200)
step("42b-why", press="Meta+y", wait=".origin .origin-ref", settle=500, rings=True,
     expect="getComputedStyle(document.querySelector('.origin-ref')).textDecorationLine === 'underline'")

# The time machine: in a row of a commit's files the name gives way last, and
# what is said of the file does not lie over it.
rows = ("((all) => all.length === 5 && all.every((row) => { const name = row.querySelector('.rp-name').getBoundingClientRect(), next = row.querySelector('.rp-left, .rp-count')?.getBoundingClientRect();"
        " return name.width > 48 && (!next || name.right <= next.left + 1); }))([...document.querySelectorAll('.rp-file-name')])")
page("43-played", {"kind": "replay"}, {**PLAYED, **NOBODY}, ".rp-file >> nth=4", settle=900, rings=True, expect=f"{rows} && {says('.rp-body', 'The lock file was written by the tool')}")
# The title says what was asked, and the story goes on from it.
step("43a-said", press="ArrowLeft", wait=".rp-sub .sb-link", settle=600, expect=f"{says('.rp-answer', 'Three places rounded: line_total')} && !{q('.rp-said')}")
step("43b-whole", click=".rp-sub .sb-link", settle=300, expect=uncut(".rp-title"))
step("43c-less", click=".rp-sub .sb-link", settle=300, expect=f"!({uncut('.rp-title')})")
step("43d-answer", click=".rp-more", settle=300, expect=uncut(".rp-answer"))
page("43f-both", {"kind": "replay"}, {**PLAYED, "GET .*/replay/talks": BOTH, **NOBODY}, ".rp-said >> nth=1", settle=900, expect="document.querySelectorAll('.rp-ask').length === 2")
page("43e-reading", {"kind": "replay"}, {"GET .*/replay([?]|$)": {"__held": True}, **NOBODY}, ".rp-wait", expect=edge(".rp-wait"))

# The project's own web page: what could serve it, one row for each, and a
# server that does not say yet where it answers.
page("44-web", {**FILE, "file": "web:"}, {"GET .*/preview": SERVER, **NOBODY}, ".web-start .web-offer >> nth=2", rings=True, expect=f"{high('.web-offer', 28)} && {says('.web-log', 'no port is free')}")
page("44a-waits", {**FILE, "file": "web:"}, {"GET .*/preview": {**SERVER, "running": True, "log": "> vite --port 3000"}, **NOBODY}, ".web-start [role=status]",
     expect=level(".web-start .status-spin", ".web-start [role=status]"))
# A copy on a machine that does not answer stays in the list.
step("44b-away", run=copies("at.find((c) => c.alias).error = 'build-box did not answer. Is it on, and on this network?'"), wait=".co-row[data-offline=yes]", settle=300, expect=says(".co-row[data-offline=yes]", "shop", "build-box"))

# -- Machines and models ------------------------------------------------------

page("45-machines", {"kind": "start"}, NOBODY, ".start textarea", kept={"codenib.mock-hosts": MACHINES})
# A machine that needs an install is not one that failed. Its row says its name
# once, and the command that it is told stands in one line with its key.
step("45a-hosts", click=".app-sidebar >> text=Accounts", wait=".host-command input", settle=800, run=f"{q('.hosts-section')}.scrollIntoView({{block: 'end'}})", rings=True,
     expect=f"{level('.host-command input', '.host-command button')} && !/nas\\s*nas/.test({q('.hosts-section')}.textContent)"
            " && ((dots) => dots[1] === dots[2] && dots[0] !== dots[1] && dots[1] !== dots[3] && dots[3] !== dots[4])([...document.querySelectorAll('.host-row .sb-dot')].map((d) => getComputedStyle(d).backgroundColor))")
# What a program said keeps its lines, and the mark stands by the first one.
step("45b-stops", run=f"window.__MOCK_NO_INSTALL__ = {json.dumps(INSTALL)}", settle=50)
step("45c-told", click=".host-row >> text=Install CodeNib", wait="[data-sonner-toast] >> text=No space left on device", timeout=10000, settle=600,
     expect=f"{box('[data-sonner-toast] [data-icon]')}.top - {box('[data-sonner-toast] [data-title]')}.top <= 4 && getComputedStyle({q('[data-sonner-toast] [data-description]')}).whiteSpace === 'pre-line'")
page("46-open", {"kind": "start"}, NOBODY, ".start textarea", kept={"codenib.mock-hosts": MACHINES}, run=f"window.__MOCK_NO_INSTALL__ = {json.dumps(INSTALL)}")
step("46a-open", click=".app-sidebar >> text=Open a project", wait=".add-dialog [cmdk-input]", settle=300)
step("46b-other", click=".add-dialog >> text=A folder on another machine", wait="#host-alias", settle=400)
step("46c-which", click="#host-alias", wait=".picker-menu >> text=gpu-01", settle=200)
# A key that cannot be pressed yet does not light up, and no half of one shows.
step("46d-bare", click=".picker-menu >> text=gpu-01", wait=".add-sub >> text=CodeNib not installed", timeout=10000, settle=500, rings=True,
     expect="((key) => key.disabled && getComputedStyle(key).opacity === '1')([...document.querySelectorAll('[role=dialog] button')].find((b) => b.textContent.trim() === 'Open'))")
# Why an install stopped is at the end of what it said: that is what is seen.
step("46e-log", click=".add-sub .sb-link", wait=".add-log", timeout=10000, settle=400,
     expect=f"((log) => log.scrollTop + log.clientHeight >= log.scrollHeight - 1)({q('.add-log')}) && {says('[role=dialog]', 'CodeNib did not install on gpu-01')}")

page("47-models", {"kind": "start"}, {**MODELS, **NOBODY}, ".start textarea")
step("47a-models", click=".start [title='The model it runs on']", wait=".mp-more", settle=300, expect=says(".mp-menu", "Large", "Quick"))
step("47b-earlier", click=".mp-more", wait=".mp-item >> text=Large 4", settle=300)

# -- A long change, and what it means for the rest ----------------------------

# More files than stand in a row stand in their folders, and two came with
# commits that someone else made. A command printed rows and another fields, a
# message came through another program, and what the change left alone uses it.
CODES = [{"code": "HALF", "off": 0.5, "until": None, "used": 1204, "where": "the till and the shop"}, {"code": "SPRING", "off": 0.1, "until": "2027-05-31", "used": 0, "where": "the shop"},
         *({"code": f"STAFF{n}", "off": 0.2, "until": None, "used": n * 37, "where": "the till"} for n in range(1, 210))]
LONG_CHANGE = [changed("shop/pricing.py", 24, 9), changed("shop/checkout.py", 3, 2), changed("shop/till/rounding.py", 12, 3), changed("shop/till/what_is_in_the_drawer_at_the_end_of_a_day.py", 1310, 0),
               changed("docs/pricing.md", 2, 2), changed("docs/codes.md", 41, 0), changed("README.md", 1, 1),
               {**changed("shop/tax.py", 4, 1), "pulled": True}, {**changed("shop/tax/rates_by_country_and_year.py", 2100, 0), "pulled": True}]
MOVED = talk("T10", "Move the codes into a table of their own", [
    {"kind": "text", "text": "Which codes there are stands in three places. I'll read them first."},
    {"kind": "read", "path": "shop/pricing.py", "pages": [{"id": PAGE, "title": "Pricing"}, {"id": "doc--readme", "title": "Shop"}]},
    *ran("python tools/codes.py --json", json.dumps(CODES)),
    *ran("python tools/till.py --json", json.dumps({"till": "2.4.1", "rounds": "at the end", "codes": ["HALF", "SPRING"], "open": True, "since": None})),
    {"kind": "you", "text": "Keep the old names working until May.", "name": "codenib app"},
    {"kind": "text", "text": "`discount` reads the table now, and an old name leads to its row until the end of May."},
], status="needs_review", hunks=LONG_CHANGE, over={
    "GET .*/tasks/T10/diff$": {"patch": "", "hunks": LONG_CHANGE, "pulled": {"commits": ["9f1e2d3c4b5a69788796a5b4c3d2e1f001122334", "8e0d1c2b3a495867768594a3b2c1d0e0ffeeddcc"], "files": 2}},
    "GET .*/tasks/T10/docs$": {"docs": [{"path": "README.md", "broken": [{"text": "CODES", "line": 1, "reason": "shop/pricing.py has no CODES any more"}]}]},
    "GET .*/tasks/T10/reach$": {"places": [
        {"path": f"shop/{at}.py", "line": line, "in": name, "uses": ["discount"], "text": text} for at, line, name, text in [
            ("checkout", 10, "checkout", "        total = discount(total, code)"), ("till/receipt", 41, "lines_of", "    return [*rows, discount(sum(row.total for row in rows), basket.code), footer(basket)]"),
            ("till/drawer", 8, "count", "from shop.pricing import discount"), ("report", 77, "by_code", "    saved[code] += total - discount(total, code)")]]},
}, diff={"files": [{"path": h["path"], "added": h["added"], "deleted": h["deleted"]} for h in LONG_CHANGE], "commits": [], "pages": [{"id": PAGE, "title": "Pricing", "files": ["shop/pricing.py"], "doc": True, "sections": ["Codes"]}]})
MOVED["GET .*/annotations$"]["annotations"] += [
    note("N1", "Ask the till's people before this moves: they read the codes at the start of a day", {"path": "shop/pricing.py", "start_line": 11, "end_line": 11}, kind="note"),
    note("N2", "Round once", {"path": "shop/checkout.py", "start_line": 9, "end_line": 9}, kind="note")]
page("48-long", {"kind": "task", "task": "T10"}, MOVED, ".tv-events[data-live=no] .tp-impact-doc", settle=900, rings=True)
step("48a-opened", click=".tv-events .tp-group-head >> nth=0", wait=".tp-group-steps .tp-tool", settle=300)
# Numbers end at one edge, and words begin at one.
step("48b-rows", click=".tp-group-steps .tp-tool-command >> nth=0", wait=".to-table", settle=300,
     expect="((of) => of('.is-n').length > 20 && of('.is-n').every((c) => c === 'right') && of(':not(.is-n)').every((c) => c !== 'right'))"
            "((which) => [...document.querySelectorAll('.to-table td' + which)].map((c) => getComputedStyle(c).textAlign))")
step("48c-fields", click=".tp-group-steps .tp-tool-command >> nth=1", wait=".to-fields", settle=300)
step("48d-printed", click=".to-raw >> nth=0", settle=300)

step("48e-pulled", click=".tv-pulled .tv-folder", wait=".tv-pulled .is-inside, .tv-pulled li .tv-file", settle=300,
     expect=f"{says('.tv-pulled', 'tax.py', 'rates_by_country_and_year.py')} && {says('.tv-docs', 'still says CODES', 'updated')}")
# Words that are picked in an answer can be taken into the next message.
step("48f-picked", run="(() => { const p = [...document.querySelectorAll('.tv-events .tp-say-text')].pop(); p.scrollIntoView({ block: 'center' }); const r = document.createRange(); r.selectNodeContents(p); const s = getSelection(); s.removeAllRanges(); s.addRange(r);"
     " const b = r.getBoundingClientRect(); p.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, clientX: b.left + 9, clientY: b.bottom - 4 })); })()", wait=".tv-quote-offer", settle=300)
step("48g-quoted", click=".tv-quote-offer", settle=300)
# A changed file is opened beside the conversation, and the next one from it.
step("48h-file", click=".tv-file >> text=checkout.py", wait=".tv-file-steps", settle=600, rings=True)
step("48i-next", click=".tv-file-steps button >> nth=1", settle=600)

# A thread at work: its first words have not come, nothing came for a while, and
# one that left no step behind.
STILL = {"saying": "", "more": False, "done": False, "status": "running"}
AT_WORK = {"finished": "", "progress": ""}
page("49-begins", {"kind": "task", "task": "T11"}, talk("T11", "Which codes does the till take?", [], status="running", over={"GET .*/events[?]after=[0-9]+&wait": {**STILL, "next": 0, "events": []}}, **AT_WORK), ".tv-events .tp-empty",
     expect=says(".tv-events", "Claude Code is reading the request"))
LOOKED = [{"seq": 1, "at": ago(4), "kind": "text", "text": "I'll read where a code is looked up."}, {"seq": 2, "at": ago(3), "kind": "edit", "path": "shop/pricing.py", "call": "e1"}, {"seq": 3, "at": ago(3), "kind": "out", "call": "e1", "output": "", "exit": 0}]
page("49a-quiet", {"kind": "task", "task": "T12"}, talk("T12", "Read SPRING in any case", [], status="running", hunks=HUNKS[:1], over={
    "GET .*/events[?]after=0": {**STILL, "next": 3, "events": LOOKED}, "GET .*/events[?]after=[1-9]": {"__held": True},
    "GET .*/tasks/T12/reach$": {"places": [{"path": "shop/checkout.py", "line": 10, "in": "checkout", "uses": ["discount"]}, {"path": "shop/till/receipt.py", "line": 41, "in": "lines_of_the_receipt_with_a_code", "uses": ["discount"]}]},
}, **{**AT_WORK, "started": ago(4)}), ".tp-quiet-for", settle=900)
# A kernel whose quickest version is timed at another size: the longest of the
# three readings at the sheet's head ends where the others do.
SCALED = {
    "kernel": {"function": "scale", "path": "shop/pricing.py"},
    "chips": [{"id": "m3", "name": "Apple M3", "before": 4.3, "input": "n 8,192", "limit": {"ms": 0.11, "name": "memory", "why": "Moving its data once"}}],
    "versions": [
        {"id": "1", "title": "Skip five additions", "why": "Five of them change nothing", "diff": "", "path": "shop/pricing.py", "on": {"m3": {"state": "wrong", "note": "3 of 64 numbers differ."}}},
        {"id": "2", "title": "Add six at once", "why": "The same sum in 8 additions instead of 48", "diff": "", "path": "shop/pricing.py",
         "on": {"m3": {"state": "timed", "verdict": "faster", "ms": 0.86, "saved": 0.8, "range": [0.79, 0.81], "pairs": [[4.3, 0.86]] * 8, "won": [8, 8], "checked": 3, "timing": "n 200,000"}}}],
    "now": "2",
}
within = f"((all, end) => all.length === 3 && all.every((dd, i) => dd.scrollWidth <= dd.clientWidth + 1 && dd.getBoundingClientRect().right <= (all[i + 1]?.getBoundingClientRect().left ?? end + 1)))([...document.querySelectorAll('.vs-read dd')], {box('.vs')}.right)"


def timed(name: str, trials: dict, shown: str) -> None:
    page(name, {"kind": "task", "task": "T12"}, talk("T12", "Make scale faster", [], status="running", hunks=HUNKS[:1], over={"GET .*/events[?]after=": {**STILL, "next": 3, "events": LOOKED}}, trials=trials, **{**AT_WORK, "started": ago(1)}),
         ".vs-read", expect=f"{within} && {says('.vs-read', shown)}")
    step(f"{name}-head", run=f"{q('.vs')}.scrollIntoView()", settle=400)


timed("49c-timing", SCALED, "n 200,000")
timed("49d-floor", {**SCALED, "chips": [{**SCALED["chips"][0], "limit": {"ms": 0.84, "name": "memory", "why": "Moving its data once"}}],
                    "versions": [SCALED["versions"][0], {**SCALED["versions"][1], "on": {"m3": {**SCALED["versions"][1]["on"]["m3"], "timing": ""}}}]}, "At the floor")
# What a measuring service says of a version may be longer than the row: it ends
# there, as the count of one that has no time yet does. A name that has the room
# is whole, in the small window too.
HELD = {**SCALED, "source": {"service": "gpu-box", "search": "scale", "read": ago(1)}, "state": "running", "now": "", "versions": [
    *SCALED["versions"],
    {"id": "3", "title": "Keep the sum in a register", "why": "", "diff": "", "path": "shop/pricing.py", "on": {"m3": {"state": "measuring", "turns": [3, 8]}}},
    {"id": "4", "title": "Read ahead", "why": "", "diff": "", "path": "shop/pricing.py", "on": {"m3": {"state": "none", "note": "Waits for the one before it, and for two searches of other people that came first"}}}]}
page("49e-held", {"kind": "task", "task": "T12"}, talk("T12", "Make scale faster", [], status="running", hunks=HUNKS[:1], over={"GET .*/events[?]after=": {**STILL, "next": 3, "events": LOOKED}}, trials=HELD, **{**AT_WORK, "started": ago(1)}),
     ".vs-says")
step("49e-held-rows", run=f"{q('.vs-rows')}.scrollIntoView({{ block: 'center' }})", settle=400,
     expect="((rows) => rows.length === 5 && [...document.querySelectorAll('.vs-says')].map((s) => s.textContent.slice(0, 22)).join() === 'Wrong answer,3 of 8 turns,Waits for the one befo'"
            " && rows.every((row) => Math.abs(row.getBoundingClientRect().height - 28) <= 1 && ((edge, says) => !says || says.getBoundingClientRect().right <= edge + 1)(row.getBoundingClientRect().right - parseFloat(getComputedStyle(row).paddingRight), row.querySelector('.vs-says')))"
            " && ((name) => name.scrollWidth <= name.clientWidth)(rows[1].querySelector('.vs-title')))([...document.querySelectorAll('.vs-pick')])")
step("49e-held-why", click=".vs-row:nth-child(5) .vs-pick", settle=300, expect=says(".vs-why", "and for two searches of other people that came first. gpu-box calls it 4."))
page("49b-nothing", {"kind": "task", "task": "T13"}, talk("T13", "Which codes does the till take?", []), ".tv-events[data-live=no]")

# What was asked about a file says where.
ASKED_OF = talk("T14", "Why is a total rounded here?", [{"kind": "text", "text": "So that the till and the receipt show the same cents."}], kind="question")
ASKED_OF["GET .*/annotations$"]["annotations"][0].update(kind="question", on={"path": "shop/checkout.py", "start_line": 9, "end_line": 11})
page("50-asked", {"kind": "task", "task": "T14"}, ASKED_OF, ".tv-events[data-live=no]", settle=700,
     expect=f"{q('.tv-where')}.textContent === 'shop/checkout.py:9-11' && /mono/i.test(getComputedStyle({q('.tv-where')}).fontFamily.split(',')[0])")

# A file of a worktree names the thread that works there.
page("51-line", {**FILE, "file": "shop/pricing.py", "checkout": f"{repo}-tax"}, THREAD, ".file-editor .cm-line, .main-scroll", run=copies("at[1].task = 'T9'"), settle=900,
     # The thread's name is words, the path after it is code.
     expect="((face) => /sans/i.test(face('.path-within')) && /mono/i.test(face('.path-file')))((at) => getComputedStyle(document.querySelector(at)).fontFamily.split(',')[0])"
            f" && {says('.path-whole', 'Read SPRING in any case')}")

# References of a document that no longer hold: no such file, a file that has no
# such name, and a link that leads nowhere.
BROKEN = [
    {"kind": "path", "text": "shop/till.py", "file": "shop/till.py", "doc_line": 12, "section": "At the till", "reason": "There is no shop/till.py", "request": "Fix it", "anchor": {"page": PAGE}},
    {"kind": "member", "text": "pricing.discount_of_a_code_at_the_till", "file": "shop/pricing.py", "doc_line": 31, "section": "At the till", "reason": "shop/pricing.py has no discount_of_a_code_at_the_till", "request": "Fix it", "anchor": {"page": PAGE}},
    {"kind": "link", "text": "#codes", "file": "docs/pricing.md", "doc_line": 40, "section": "", "reason": "No heading here reads “codes”", "request": "Fix it", "anchor": {"page": PAGE}}]
page("52-broken", {"kind": "page", "page": PAGE}, {f"GET .*/wiki/{PAGE}": {**DOCUMENT[f"GET .*/wiki/{PAGE}"], "doc_health": {"checked": True, "links": 9, "broken": BROKEN, "planned": []}}, **NOBODY}, ".doc-health .dh-reason", rings=True)

# The palette over the files: names, lines that hold the words, and code that a
# question is about.
FOUND = {
    "GET .*/symbols[?]": {"available": True, "symbols": [{"name": "discount", "kind": "function", "file": "shop/pricing.py", "line": 11}]},
    "GET .*/search-text": {"hits": [{"file": "shop/checkout.py", "line": 10, "column": 6, "text": "    # Discount the total, and round once."}, {"file": "shop/till/what_is_in_the_drawer.py", "line": 41, "column": 50, "text": "    return sum(row.total for row in rows)  # does discount the total of a basket whose codes the till took"}]},
    "GET .*/related-code": {"hits": [{"name": "price_of", "kind": "function", "file": "shop/pricing.py", "line": 6}, {"name": "rounding.py", "kind": "file", "file": "shop/till/rounding.py", "line": 1}]},
}
page("53-palette", {**FILE, "file": "shop/pricing.py"}, {**FOUND, **NOBODY}, ".file-editor .cm-line", settle=600)
# What Enter runs stands first, and what was looked for is seen in every line.
step("53a-found", click=".app-sidebar >> text=Search", type="discount the total", wait=".palette-line", timeout=10000, settle=500,
     expect=f"((on) => on === {q('[cmdk-item]')} && /^Ask:/.test(on.textContent))({q('[cmdk-item][data-selected=true]')})"
            " && [...document.querySelectorAll('.palette-line')].every((l) => { const m = l.querySelector('mark').getBoundingClientRect(), r = l.getBoundingClientRect(); return m.left >= r.left && m.right <= r.right - 8; })")
step("53b-shut", press="Escape", settle=300)
page("53c-symbols", {**FILE, "file": "shop/pricing.py"}, {"POST .*/files/outline": {"__held": True}, **NOBODY}, ".file-editor .cm-line", settle=600)
step("53d-reading", click=".crumb-pick >> text=pricing.py", wait=".palette-wait", settle=400, expect=says(".palette-wait", "Reading the symbols"))
page("53e-none", {**FILE, "file": "shop/pricing.py"}, {"POST .*/files/outline": {"available": True, "items": []}, **NOBODY}, ".file-editor .cm-line", settle=600)
step("53f-none", click=".crumb-pick >> text=pricing.py", wait=".palette-wait", settle=400, expect=says(".palette-wait", "no types or functions"))

# A name that several places define.
TWICE = {"name": "discount", "kind": "function", "end_line": 15, "doc": ""}
page("54-name", FILE, {**NAMES, "GET .*/nav/at.*word=discount": {"found": {"name": "discount", "word": "discount", "kind": "function", "precision": "name", "definitions": [
    {**TWICE, "file": "shop/pricing.py", "line": 11, "code": "def discount(total, code):"}, {**TWICE, "file": "shop/till/rounding.py", "line": 30, "code": "def discount(total: Decimal, code: str | None = None, *, at: date | None = None) -> Decimal:"}],
    "references": {"total": 4, "files": []}}}, **NOBODY}, ".file-editor .cm-line", settle=900)
step("54a-choices", hover=".cm-line >> nth=9 >> text=discount", wait=".nav-choices", timeout=10000, settle=300,
     expect="((ends) => ends.length === 2 && Math.abs(ends[0] - ends[1]) <= 1)([...document.querySelectorAll('.nav-where')].map((w) => w.getBoundingClientRect().right))")

# Code that a page cites is on its way, and does not come.
page("55-source", {"kind": "page", "page": PAGE}, {"GET .*/files/source": {"__held": True}, "GET .*/source": {"__held": True}, **DOCUMENT, **NOBODY}, ".sources .src-mark", settle=500)
step("55a-reading", click=".sources .src-mark", wait=".src-pop", timeout=10000, settle=400, expect=says(".src-pop", "shop/pricing.py", "Reading the code"))

# Why a line is here: asked, not known to git, and nothing uses it.
page("56-origin", {**FILE, "file": "shop/pricing.py"}, {"GET .*/origin": {"__held": True}, **NOBODY}, ".file-editor .cm-line", settle=900)
step("56a-line", click=".cm-line >> nth=8", settle=200)
step("56b-asked", press="Meta+y", wait=".origin-none", settle=400, expect=says(".origin-none", "Looking"))
page("56c-new", {**FILE, "file": "shop/pricing.py"}, {"GET .*/origin": {**ORIGIN["GET .*/origin"], "origins": [], "sessions": [], "docs": [], "uses": {"total": 0, "tests": 0, "precision": "exact", "shared": 0, "column": 4, "places": []}}, **NOBODY}, ".file-editor .cm-line", settle=900)
step("56d-line", click=".cm-line >> nth=8", settle=200)
step("56e-new", press="Meta+y", wait=".origin-none", settle=400, expect=says(".origin", "Git does not track this file yet", "No other code uses"))

# Tags and a pin in the sidebar, two documents of one name, and the tree's marks:
# a folder that holds what is not committed, and a file the docs catch up with.
TREE = {"id": "doc--docs-old-pricing", "title": "Pricing", "path": "docs/old/pricing.md", "source": "repository", "area": "architecture", "pages": []}
MARKED_TREE = {
    "GET .*/wiki$": {"repo": "shop", "pages": [], "docs": [{**TREE, "id": "doc--readme", "title": "Shop", "path": "README.md"}, {**TREE, "id": PAGE, "path": "docs/pricing.md"}, TREE], "coverage": {"areas": [], "undocumented_areas": [], "files": {"cited": 0, "documented": 0}, "undocumented_files": []}},
    "GET .*/uncommitted$": {"branch": "main", "files": [{"path": "shop/checkout.py", "kind": "modified", "added": 3, "deleted": 1}, {"path": "shop/till.py", "kind": "added", "added": 9, "deleted": 0}]},
    **THREAD}
MARKED_TREE[f"GET .*/wiki/{TREE['id']}"] = {**DOCUMENT[f"GET .*/wiki/{PAGE}"], "id": TREE["id"]}
MARKED_TREE["GET .*/annotations$"] = {**THREAD["GET .*/annotations$"], "worktree": {"state": "updating", "changed": ["docs/pricing.md", "README.md"]}}
page("57-marks", {"kind": "task", "task": "T9"}, MARKED_TREE, ".tv-events[data-live=no] .tp-go-on", kept={f"codenib.thread-marks:{repo}": {"pinned": ["T9"], "archived": [], "folded": [], "tags": {"T9": ["later", "till"]}}}, settle=900,
     # The marks of a row stand at its end, whichever it has.
     expect="((ends) => ends.length >= 4 && Math.max(...ends) - Math.min(...ends) <= 1)"
            "([...document.querySelectorAll('.rt-row')].map((r) => [...r.querySelectorAll('.rt-trail, .rt-changed, .rt-git')].pop()).filter(Boolean).map((m) => m.getBoundingClientRect().right))")
step("57a-inbox", click=".app-sidebar >> text=Board", wait=".inbox-title", settle=500, expect=says(".inbox-title", "1 needs your attention"))

# Beside a document the panel says what is picked there, and a new thread has
# its model and how it may act behind one key.
# What goes along is named under the line one writes on, which so stays where it
# is when that changes.
page("58-beside", {"kind": "page", "page": PAGE}, {**DOCUMENT, **NOBODY}, ".agent-panel .ag-chip", beside=True, settle=700,
     expect=f"{box('.agent-panel .ag-chip')}.top >= {box('.agent-panel .tv-box textarea')}.bottom")
step("58a-picked", run=pick, wait=".select-bar", settle=300)
# The bar stays with its words when the page moves under it.
step("58a0-moved", run=f"{q('.main-scroll [data-slot=scroll-area-viewport]')}.scrollBy(0, 60)", settle=300,
     expect=f"((bar, words) => Math.min(Math.abs(words.top - bar.bottom), Math.abs(bar.top - words.bottom)) < 10)({box('.select-bar')}, getSelection().getRangeAt(0).getBoundingClientRect())")
step("58a1-asked", click=".select-bar >> text=Ask", wait=".ag-chip-quote", settle=300, rings=True, expect=says(".ag-chip", "The checkout adds up a basket"))
step("58b-options", click="[aria-label='Model, effort and mode']", wait=".agent-panel .ag-row >> nth=1", settle=300)

# With the key held, a name is a link to where it is defined.
page("59-linked", FILE, {**NAMES, **NOBODY}, ".file-editor .cm-line", settle=900)
step("59a-leads", hover=".cm-line >> nth=9 >> text=discount", run="window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Meta', metaKey: true }))", wait=".nav-link", settle=300)
step("59b-not", run="window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Meta' }))", settle=300, expect="!document.querySelector('.nav-link')")

# A picture on its way: one that is read, and one that is added to a message.
page("60-reading", {**FILE, "file": "docs/till.png"}, {"GET .*/files/image": {"__held": True}, **NOBODY}, ".file-picture-wait", settle=500)
page("61-adding", {"kind": "start"}, NOBODY, ".start textarea")
step("61a-coming", click=".start textarea", type="What is wrong on this receipt?", run="""(async () => {
    window.__MOCK_HOLD__ = 'POST .*/pictures$';
    const c = Object.assign(document.createElement('canvas'), { width: 320, height: 200 });
    const file = new File([await new Promise((ok) => c.toBlob(ok))], 'receipt.png', { type: 'image/png' });
    const data = new DataTransfer(); data.items.add(file);
    document.querySelector('.start textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
  })()""", wait=".pic.is-coming", settle=400)

# A new version of the app, found and on its way.
page("62-update", {"kind": "start"}, NOBODY, ".start textarea")
step("62a-found", run="window.__UPDATE__ = { version: '1.4.0', page: 'https://codenib.ai', installs: true }; " + instead({"update_prepare": None}) + "; window.__MENU__('check-updates')", wait=".sb-update", settle=300)
step("62b-loading", click=".sb-update", wait=".sb-update .is-turning", settle=300, rings=True, expect=says(".sb-update", "Downloading 1.4.0"))

# More machines than three that are only named in ~/.ssh/config.
page("63-machines", {"kind": "start"}, NOBODY, ".start textarea", kept={"codenib.mock-hosts": [READY, *({**READY, "alias": f"node-{n}", "added": False, "probed": False, "version": None, "agents": []} for n in range(1, 8))]})
step("63a-hosts", click=".app-sidebar >> text=Accounts", wait=".host-more", settle=800, expect=says(".host-more", "Show 7 more"))
step("63b-all", click=".host-more", wait=".host-more >> text=Show fewer", settle=400)

# A thread that works on another machine says on which in the list of threads.
page("64-far", {**FILE, "file": "shop/pricing.py"}, THREAD, ".agent-panel .ag-diff", beside=True, run=copies("at.find((c) => c.alias).task = 'T9'"), kept={"codenib.agent-talks": {repo: "T9"}})
step("64a-threads", click=".ag-title", wait=".tlist-env-host", settle=300)

# A project on its way to another machine, and one that machine may not read.
page("65-place", {"kind": "start"}, NOBODY, ".start textarea")
for name, how in (("65a", "window.__MOCK_PLACE_MS__ = 600000"), ("65e", "window.__MOCK_PLACE_MS__ = 0; window.__MOCK_REFUSED__ = 'access'")):
    step(f"{name}-open", click=".app-sidebar >> text=Open a project", wait=".op-to .wb-pick", run=how, settle=300)
    step(f"{name}1-machine", click=".op-to .wb-pick", wait="[role=menuitem] >> text=gpu-01", settle=200)
    step(f"{name}2-gpu", click="[role=menuitem] >> text=gpu-01", wait=".op-to input", settle=300)
    if name == "65a":
        step("65b-going", click="[cmdk-item] >> text=octocat/Hello-World", wait=".op-busy", settle=500, rings=True)
        # The machine has not ended it yet, and the box is free again.
        step("65c-not", click=".op-busy >> text=Cancel", settle=400, expect="!document.querySelector('.op-busy')")
        step("65d-shut", press="Escape", settle=400)
step("65f-refused", click="[cmdk-item] >> text=octocat/Hello-World", wait=".op-why", timeout=10000, settle=500, expect=says(".op-why", "gpu-01 cannot read octocat/Hello-World on GitHub"))

# What an icon does is told under the pointer, with its key beside it.
page("66-hint", FILE, {**NAMES, **NOBODY}, ".file-editor .cm-line", settle=600)
step("66a-keys", hover="[aria-label='Find in this file']", wait=".icon-tool-keys", settle=500)

# A document whose titles are told by the line under them.
TITLED = "The till\n========\n\nWhat it prints, and when.\n\nRounding\n--------\n\n* once, at the end\n* to the cent\n\n.. code-block:: python\n\n   total = discount(total, code)\n"
page("66b-titled", {**FILE, "file": "docs/till.rst"}, {r"GET .*/files/raw\?path=docs%2Ftill": {"content": TITLED}, "GET .*/blame": {"status": "untracked", "runs": [], "commits": {}}, "POST .*/files/outline": {"available": True, "items": []}, **NOBODY}, ".cm-title-line >> nth=1", settle=600)

# A document that draws: a flow too wide for the column, who asks whom, a picture
# of the project, one that is not there, and a diagram that cannot be drawn.
DRAWN = """# How a total is worked out

A basket is added up first. One code is taken off at the end.

![The till from the front](?img=docs/till.png&w=120&h=120)

Seen from behind, ![the till](https://example.com/till.png) has no keys.

## The way of a total

```mermaid
flowchart LR
  basket[The basket] --> sum["price_of()"]
  sum --> round[Round each line to cents]
  round --> code{A code?}
  code -->|yes| discount["shop/pricing.py:discount()"]
  code -->|no| total[The total on the receipt]
  discount --> total
  subgraph till [At the till]
    total --> drawer[(The drawer)]
  end
```

## Who asks whom

```mermaid
sequenceDiagram
  participant Till
  participant Checkout
  participant Pricing
  Till->>Checkout: checkout(items, code)
  Checkout->>Pricing: discount(total, code)
  Pricing-->>Checkout: the total
  Note over Checkout: rounds once
  Checkout-->>Till: 12.40
```

```mermaid
flowchart LR
  this is [not one
```
"""
page("67-drawn", {"kind": "page", "page": PAGE}, {"GET .*/files/image": {"type": "image/png", "data": DOT}, f"GET .*/wiki/{PAGE}": {**DOCUMENT[f"GET .*/wiki/{PAGE}"], "title": "How a total is worked out", "markdown": DRAWN, "citations": [], "doc_health": {"checked": True, "links": 0, "broken": [], "planned": []}}, **NOBODY},
     ".mermaid-diagram svg >> nth=1", timeout=60000, settle=1500)
step("67a-below", run="document.querySelector('.article .mermaid-diagram').scrollIntoView()", settle=600)
step("67b-end", run="document.querySelector('.article .md-code').scrollIntoView({ block: 'end' })", settle=600)
# The kinds whose parts only a colour tells apart. Worked out from the boxes'
# colour, as Mermaid does when it is not told, they were black on this page.
KINDS = """# Plans and shares

```mermaid
pie title Which codes are used
  "HALF" : 42
  "SPRING" : 31
  "STAFF" : 18
  "none" : 9
```

```mermaid
erDiagram
  CUSTOMER ||--o{ ORDER : places
  ORDER {
    string id
    date made
  }
```

```mermaid
gantt
  title The move
  dateFormat YYYY-MM-DD
  section Table
  Write it :a1, 2027-01-04, 5d
  Read it :after a1, 3d
  section Till
  Switch over :crit, 2027-01-14, 2d
```

```mermaid
gitGraph
  commit
  branch tax
  commit
  checkout main
  commit
  merge tax
```

```mermaid
mindmap
  root((The till))
    Codes
      HALF
      SPRING
    Rounding
      at the end
```

```mermaid
journey
  title A day at the till
  section Morning
    Open: 5: Ada
    Count: 2: Ada, Ben
```

```mermaid
timeline
  title The codes
  2025 : HALF
  2026 : SPRING : STAFF
```

```mermaid
quadrantChart
  title What to do first
  x-axis Little work --> Much work
  y-axis Little use --> Much use
  quadrant-1 Plan
  quadrant-2 Now
  quadrant-3 Later
  quadrant-4 Never
  Codes: [0.3, 0.8]
```

```mermaid
xychart-beta
  title "Codes used"
  x-axis [jan, feb, mar]
  y-axis "Codes" 0 --> 100
  bar [20, 60, 90]
  line [10, 40, 70]
```
"""
page("67c-kinds", {"kind": "page", "page": PAGE}, {f"GET .*/wiki/{PAGE}": {**DOCUMENT[f"GET .*/wiki/{PAGE}"], "title": "Plans and shares", "markdown": KINDS, "citations": [], "doc_health": {"checked": True, "links": 0, "broken": [], "planned": []}}, **NOBODY},
     ".mermaid-diagram svg >> nth=8", timeout=60000, settle=1500, expect="getComputedStyle(document.querySelector('.pieCircle')).fill === 'rgb(115, 173, 233)'")
# People are told apart by the code's colours, and a chart stands on the page's
# own ground and in its column: each came from Mermaid's light theme.
SEEN = {
    "day": "getComputedStyle(document.querySelector('.mermaid-diagram .actor-0')).fill === 'rgb(115, 173, 233)'",
    "sales": "((card) => getComputedStyle(card.querySelector('rect.background')).fill === getComputedStyle(card).backgroundColor && card.scrollWidth <= card.clientWidth)([...document.querySelectorAll('.article .mermaid-diagram')].at(-1))",
}
for n, kind in enumerate(("tables", "plan", "branches", "map", "day", "years", "quarters", "sales"), 1):
    step(f"67{'cdefghij'[n - 1]}{n}-{kind}", run=f"document.querySelectorAll('.article .mermaid-diagram')[{n}].scrollIntoView()", settle=500, **({"expect": SEEN[kind]} if kind in SEEN else {}))

# -- What opens over the page -------------------------------------------------


def signed_out(device: bool) -> str:
    """GitHub answers that nobody is signed in, and a code that nobody uses."""
    answers = {
        "github_status": {"signed_in": False, "login": None, "name": None, "source": None, "device_sign_in": device, "problem": None},
        "github_device_start": {"user_code": "WDJB-MJHT", "verification_uri": "https://github.com/login/device", "device_code": "x", "interval": 5, "expires_in": 900},
        "github_device_wait": None,
    }
    return instead(answers)


page("31-keys", {"kind": "page", "page": PAGE}, {**DOCUMENT, **NOTED}, ".article h1", press="Control+/", expect="!!document.querySelector('.shortcuts')")
step("31a-shut", press="Escape", run=signed_out(True), settle=300, expect="!document.querySelector('[role=dialog]')")
step("31b-out", click=".app-sidebar >> text=Accounts", wait=".accounts-dialog >> text=Sign in", settle=500)
step("31c-code", click=".accounts-dialog button >> text=Sign in", wait=".acct-code", settle=400, rings=True, expect=says(".acct-code", "WDJB-MJHT"))
page("31d-token", {"kind": "page", "page": PAGE}, {**DOCUMENT, **NOTED}, ".article h1", run=signed_out(False))
step("31e-token", click=".app-sidebar >> text=Accounts", wait=".accounts-dialog >> text=Use a token", settle=500)
step("31f-token", click=".accounts-dialog button >> text=Use a token", wait=".acct-token", settle=400, rings=True)
step("31g-shut", press="Escape", settle=300)
step("31h-thread", rightclick=".sb-task >> text=What does this leave out", wait="[role=menuitem]", settle=300)
step("31i-tags", hover="[role=menuitem] >> text=Tags", wait="[role=menuitem] >> text=New tag", settle=400)
step("31j-new", click="[role=menuitem] >> text=New tag", wait=".tag-dialog input", settle=400)
# The menu's row took the focus back from the dialog it had opened.
step("31k-typed", type="later", settle=300, rings=True, expect=f"{q('.tag-dialog input')}.value === 'later'")
step("31l-not", press="Escape", settle=300)
step("31m-thread", rightclick=".sb-task >> text=What does this leave out", wait="[role=menuitem]", settle=300)
step("31n-rename", click="[role=menuitem] >> text=Rename", wait=".tag-dialog input", settle=400, rings=True)
step("31o-not", press="Escape", settle=300)
if WIDE:
    step("31p-branch", click="[aria-label='Look at a branch']", wait=".branch-menu", settle=500)
    step("31q-shut", press="Escape", settle=300)

# fmt: on
print(json.dumps(steps))
