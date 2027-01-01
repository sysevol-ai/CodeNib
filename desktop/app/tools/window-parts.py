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

    The agent's panel is closed unless ``beside`` opens it: a page that took it
    from the step before looked one way alone and another after the others.
    """
    step(
        name,
        local={"repo": repo, **view},
        answers=answers,
        reload=True,
        wait=wait,
        **{"timeout": 30000, "settle": 700, "beside": False, **does},
    )


def q(at: str) -> str:
    return f"document.querySelector({json.dumps(at)})"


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
    return {"GET .*/annotations$": {"annotations": annotations, "tasks": tasks, "agents": [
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


def about(n: int, **more) -> dict:
    return {"page": "", "path": "shop/pricing.py", "start_line": n, "end_line": n, "quote": "", "block": "", **more}


FILE_NOTES = notes(
    [note("F1", "Why is the code looked up before the total?", about(12), status="answered", task="T5"),
     note("F2", "A cart with nothing in it is charged nothing: `discount` returns the total as it is.", about(12), kind="answer", author="claude-code", reply_to="F1", task="T5"),
     note("F3", "Round to cents here, not at the till", about(14), task="T6")],
    [task("T5", "F1", results=["F2"]), task("T6", "F3", status="running", finished="")],
)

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
step("21a-inbox", click=".app-sidebar >> text=Inbox", wait=".inbox-title", settle=500)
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

page("30-inbox", {"kind": "inbox"}, THREAD, ".inbox .task-row", settle=500, rings=True)
# Its steps stood 24px to the right of its words.
step("30a-thread", click=".inbox .task-row", wait=".inbox-steps .tp-group-head", timeout=10000, settle=500, rings=True, expect=edge(".inbox-steps .tp-say-text", ".inbox-steps .tp-group-what"))

# -- What opens over the page -------------------------------------------------


def signed_out(device: bool) -> str:
    """GitHub answers that nobody is signed in, and a code that nobody uses."""
    answers = {
        "github_status": {"signed_in": False, "login": None, "name": None, "source": None, "device_sign_in": device, "problem": None},
        "github_device_start": {"user_code": "WDJB-MJHT", "verification_uri": "https://github.com/login/device", "device_code": "x", "interval": 5, "expires_in": 900},
        "github_device_wait": None,
    }
    return ("(() => { const core = window.__TAURI__.core, was = core.invoke, over = " + json.dumps(answers) + "; core.invoke = (cmd, args) =>"
            " !(cmd in over) ? was(cmd, args) : over[cmd] ? Promise.resolve(over[cmd]) : new Promise(() => {}); })()")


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
