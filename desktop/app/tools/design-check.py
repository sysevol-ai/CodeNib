#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Check the app's styles against desktop/DESIGN.md.

A rule that the styles keep already allows nothing. One they do not keep yet
allows as many places as there are today: the number may only go down. A line
that has a reason to differ says it in a comment, ``/* design: ... */``.

A class belongs to one feature: every sheet is loaded on every page, so a name
that two of them style is laid out by both.

The colours are checked as well: each must stand out from what it lies on by
the ratio ``FLOORS`` gives it, and each surface of ``STEPS`` lies above or
below the page by a step inside its range. The window opens on the colour of
the page, so that nothing flashes before the app is drawn.
"""

import json
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
#: The colours themselves, and those of code.
PALETTES = {"tokens.css", "code.css"}
#: Sheets of one feature each. The others are layers that style the same things.
FEATURES = "code datapath experiment megakernel replay system versions".split()
SIZES = {"13px", "14px", "16px", "22px", "28px", "0", "inherit"}
WEIGHTS = {"400", "500", "600", "inherit", "normal"}

LIGHT = re.compile(r"(?<![\w-])(?:repeating-)?(?:linear|radial|conic)-gradient")
GLOW = re.compile(
    r"^(?:box-shadow|text-shadow):.*\d+px \d+px [1-9]\d*px.*"
    r"(?:--nib|--ok|--warn|--danger|#(?!000)[0-9a-f]{3}|rgba?\((?!0[ ,]+0[ ,]+0))"
)
BLUR = re.compile(r"^(?:-webkit-)?(?:backdrop-)?filter:.*blur\((?!0)")
BAR = re.compile(r"^border-left(?:-width)?: *[2-9]px|^box-shadow: inset [2-9]px 0")
RAW = re.compile(r"#[0-9a-f]{3,8}\b|rgba?\(\s*(?!0[ ,]+0[ ,]+0)\d")
#: A box is 6px (``--radius``), a key 4, a mark or a fill 1 to 3; a dot is
#: round and a track is a pill.
CORNERS = {"0", "1px", "2px", "3px", "4px", "6px", "50%", "999px", "inherit"}
OF_THE_BOX = re.compile(r"calc\(var\(--radius\) - \dpx\)|var\(--radius\)|!important")
TIME = re.compile(r"(?<![\w.-])(\d*\.?\d+)(ms|s)\b")
#: The longest a part may take to move, in milliseconds. The beat is 120.
SLOWEST = 150


def _light(line: str) -> bool:
    return bool(LIGHT.search(line)) and "mask" not in line


def _raw(line: str) -> bool:
    return bool(RAW.search(line)) and "mask" not in line


def _corner(line: str) -> bool:
    found = re.match(r"border-(?:[a-z]+-)*radius: *([^;]+)", line)
    return bool(found) and any(
        part not in CORNERS for part in OF_THE_BOX.sub("", found[1]).split()
    )


def _slow(line: str) -> bool:
    """Whether a part takes longer than ``SLOWEST`` to move, its wait aside."""

    found = re.match(r"(?:transition|animation)(?:-duration)?: *([^;]+)", line)
    for part in re.sub(r"\([^()]*\)", "", found[1]).split(",") if found else ():
        first = TIME.search(part)
        if first and float(first[1]) * (1000 if first[2] == "s" else 1) > SLOWEST:
            return True
    return False


def _not_in(name: str, allowed: set):
    def broken(line: str) -> bool:
        found = re.match(rf"{name}: *([^;!]+)", line)
        value = found[1].strip() if found else ""
        return bool(found) and value not in allowed and not value.startswith("var(")

    return broken


#: What it is, how a line breaks it, and how many places still do.
RULES = [
    ("light behind things", _light, 0),
    ("a glow", lambda line: bool(GLOW.search(line)), 0),
    ("a blur", lambda line: bool(BLUR.search(line)), 0),
    ("endless movement", lambda line: "infinite" in line, 0),
    ("a size of type of its own", _not_in("font-size", SIZES), 0),
    ("a weight of its own", _not_in("font-weight", WEIGHTS), 0),
    ("a bar down the left side", lambda line: bool(BAR.search(line)), 0),
    ("a colour that is not a token", _raw, 0),
    ("a corner of its own", _corner, 0),
    ("a slow movement", _slow, 0),
]


#: What must stand out from what, and by how much (the WCAG contrast ratio).
#: Words to read clear 4.5, a mark 3, and a hairline has only to be seen.
FLOORS = [
    ("--ink", "--sheet", 13.0),
    ("--ink-2", "--sheet", 8.0),
    ("--muted-ink", "--sheet", 5.0),
    ("--faint", "--sheet", 3.0),
    ("--line-soft", "--sheet", 1.2),
    ("--line", "--sheet", 1.4),
    ("--line-strong", "--sheet", 2.0),
    ("--nib", "--sheet", 4.5),
    ("--ok", "--sheet", 4.5),
    ("--danger", "--sheet", 4.5),
    ("--warn", "--sheet", 4.5),
    ("--changed", "--sheet", 4.5),
    ("--ink", "--sidebar", 13.0),
    ("--ink-2", "--sidebar", 8.0),
    ("--muted-ink", "--sidebar", 5.0),
    ("--faint", "--sidebar", 3.0),
    ("--line-soft", "--sidebar", 1.2),
    ("--line", "--sidebar", 1.4),
    ("--line-strong", "--sidebar", 2.0),
    ("--nib", "--sidebar", 4.5),
    ("--ink", "--desk", 13.0),
    ("--ink-2", "--desk", 8.0),
    ("--muted-ink", "--desk", 5.0),
    ("--ink", "--raised", 13.0),
    ("--muted-ink", "--raised", 5.0),
    ("--ink", "--plate", 10.0),
    ("--primary-foreground", "--primary", 7.0),
    ("--nib-ink", "--nib", 7.0),
    ("--select", "--sheet", 1.6),
    ("--select", "--code-bg", 1.6),
    ("--ink", "--select", 8.0),
    ("--ink-2", "--select", 5.5),
    ("--muted-ink", "--select", 3.5),
    ("--add-fg", "--add-bg", 4.5),
    ("--del-fg", "--del-bg", 4.5),
    ("--hl-text", "--code-bg", 7.0),
    ("--hl-kw", "--code-bg", 4.5),
    ("--hl-fn", "--code-bg", 4.5),
    ("--hl-type", "--code-bg", 4.5),
    ("--hl-str", "--code-bg", 4.5),
    ("--hl-num", "--code-bg", 4.5),
    ("--hl-com", "--code-bg", 4.5),
    ("--hl-attr", "--code-bg", 4.5),
    ("--hl-builtin", "--code-bg", 4.5),
    ("--hl-punct", "--code-bg", 4.5),
    ("--gutter-ink", "--code-bg", 3.0),
    ("--hl-text", "--add-bg", 7.0),
    ("--hl-text", "--del-bg", 7.0),
    ("--muted-ink", "--mark-bg", 4.5),
    ("--ink-2", "--mark-bg", 7.0),
    # A line that was added or removed, or a word that was found or noted, is
    # still there to read: each colour of the syntax holds on its tint too. A
    # comment was at 4.13 on an added line and 3.1 on a word that was found.
    *(
        (f"--hl-{part}", ground, 4.5)
        for ground in ("--add-bg", "--del-bg", "--mark-bg")
        for part in (
            "kw",
            "fn",
            "type",
            "str",
            "num",
            "com",
            "attr",
            "builtin",
            "punct",
        )
    ),
]

#: What marks a part as the one that is chosen.
CHOSEN = re.compile(
    r"\.is-on\b|\[aria-(?:pressed|selected|checked)=\"?true\"?\]|\[aria-current"
    r"|\[data-(?:state=\"?(?:active|on|checked)\"?|active=\"?(?:true|yes)\"?"
    r"|selected=\"?true\"?)\]"
)
#: The colours of the hairlines and of the edges of boxes.
EDGES = "line|line-soft|line-strong|frame-color|box-color|border|input"
#: The sheets of the board, which is a page of its own and not in the window.
BOARD = {"experiment.css", "megakernel.css", "system.css"}
#: The sheets that may say how the keyboard's ring is drawn: the one the whole
#: window takes it from, and the board's.
RINGS = BOARD | {"paper.css"}
STOCK_RING = re.compile(
    r"(?<![\w-])focus(?:-visible)?:(?:ring|border|outline-(?!none|hidden))"
)
#: What a part takes under the pointer: the step that is for it, the plate
#: where it stands on that step already, or the filled key's own.
POINTED = {"var(--hover)", "var(--plate)", "var(--primary-hover)"}


#: The page, with its bars and panes, is one surface: these name it.
PAGE = ["--sheet", "--background"]
#: The app's window, which the system paints before the page is in it.
WINDOW = SRC.parents[1] / "src-tauri" / "tauri.conf.json"
#: The sidebar lies a step above the page and code in wells a step below it:
#: the token, which side of the page it is on, and how far. A sidebar as dark
#: as the page, or darker, was a field of black down the left of the window.
#: Above 1.06 it is as light as what floats, and a menu over it is lost.
#: Beside a well deeper than the largest step there was before the look
#: changed (1.046), the page looks grey.
STEPS = [
    ("--sidebar", "above", 1.03, 1.06),
    ("--desk", "below", 1.03, 1.046),
    ("--code-bg", "below", 1.03, 1.046),
]


def _light_of(colour: str) -> float:
    """The relative luminance of ``#rrggbb``."""

    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one: str, other: str) -> float:
    lighter, darker = sorted((_light_of(one), _light_of(other)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _named() -> dict:
    """Each token of the palettes that is a plain colour."""

    named = {}
    for name in sorted(PALETTES):
        text = (SRC / "themes" / name).read_text("utf-8")
        named.update(re.findall(r"^\s*(--[\w-]+): *(#[0-9a-f]{6});", text, re.M))
    return named


def wrong_steps() -> list:
    """The surfaces that do not lie where ``PAGE`` and ``STEPS`` put them."""

    named = _named()
    page = named.get(PAGE[0])
    if page is None:
        return [f"{PAGE[0]}: no plain colour"]
    wrong = [
        f"{name} is {named.get(name, 'no plain colour')}, {PAGE[0]} is {page}"
        for name in PAGE[1:]
        if named.get(name) != page
    ]
    wrong += [
        f"the window opens on {opens} ({WINDOW.name}), {PAGE[0]} is {page}"
        for window in json.loads(WINDOW.read_text("utf-8"))["app"]["windows"]
        if (opens := window.get("backgroundColor", "no colour")) != page
    ]
    for name, side, least, most in STEPS:
        if name not in named:
            wrong.append(f"{name}: no plain colour")
            continue
        lies = "above" if _light_of(named[name]) > _light_of(page) else "below"
        step = contrast(page, named[name])
        if lies != side or not least <= step <= most:
            wrong.append(
                f"{name} is {step:.3f} {lies} {PAGE[0]}, "
                f"not {least} to {most} {side} it"
            )
    return wrong


def fills():
    """Each rule that fills a part: its place, its selector and the colour."""

    for path in sorted(SRC.glob("themes/*.css")):
        # Comments are blanked, not cut, so that a rule keeps its line.
        text = re.sub(
            r"/\*.*?\*/",
            lambda comment: "\n" * comment[0].count("\n"),
            path.read_text("utf-8"),
            flags=re.S,
        )
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
            fill = re.search(r"background(?:-color)?:\s*([^;]+)", rule[2])
            if not fill:
                continue
            lead = len(rule[1]) - len(rule[1].lstrip())
            number = text.count("\n", 0, rule.start(1) + lead) + 1
            place = f"{path.relative_to(SRC.parent)}:{number}"
            yield place, " ".join(rule[1].split()), " ".join(fill[1].split())


def lined_plates() -> list:
    """Each chosen part that is filled with the colour of a hairline.

    What is chosen takes ``--plate``. A hairline's colour is set for an edge
    and moves with the strength of the edges: muted words on a chosen row
    filled with ``--line`` were at 4.21:1.
    """

    return [
        f"{place}: {selector[:80]}"
        for place, selector, colour in fills()
        if CHOSEN.search(selector) and re.fullmatch(rf"var\(--(?:{EDGES})\)", colour)
    ]


def pointed_fills() -> list:
    """Each part that takes a colour of its own under the pointer.

    A key of the sidebar took ``--well``, the sidebar's own colour, and showed
    nothing under the pointer; the first page's rows, the cross of a tab and a
    line's number each had another one.
    """

    return [
        f"{place}: {selector[:80]}, {colour}"
        for place, selector, colour in fills()
        if ":hover" in selector
        and "::-webkit-scrollbar" not in selector
        and colour not in POINTED | {"none", "transparent"}
    ]


def lit_in_blue() -> list:
    """Each part that takes the nib's blue under the pointer.

    Blue says "this needs you" and "this is at work", and it is a link among
    words. Fourteen parts said "you can press me" in it as well, each part's
    neighbours in the ink: the pointer is answered with the ground or the ink,
    and with a line under words that are ink already.
    """

    found = []
    for path in sorted(SRC.glob("themes/*.css")):
        if path.name in BOARD:
            continue
        text = re.sub(
            r"/\*.*?\*/",
            lambda comment: "\n" * comment[0].count("\n"),
            path.read_text("utf-8"),
            flags=re.S,
        )
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
            if ":hover" in rule[1] and "--nib" in rule[2]:
                number = text.count("\n", 0, rule.end(1)) + 1
                place = f"{path.relative_to(SRC.parent)}:{number}"
                found.append(f"{place}: {' '.join(rule[1].split())[:80]}")
    return found


def own_rings() -> list:
    """Each part that shows where the keyboard is in a way of its own.

    The ring is one rule of ``paper.css``. The stock parts brought a halo of
    3px as well: a key had two rings, and the halo stayed on "Cancel" when
    the pointer had opened the dialog.
    """

    found = []
    for path in sorted(SRC.rglob("*.tsx")):
        for number, line in enumerate(path.read_text("utf-8").split("\n"), 1):
            if ring := STOCK_RING.search(line):
                found.append(f"{path.relative_to(SRC.parent)}:{number}: {ring[0]}")
    for path in sorted(SRC.glob("themes/*.css")):
        if path.name in RINGS:
            continue
        text = re.sub(
            r"/\*.*?\*/",
            lambda comment: ("design:" if "design:" in comment[0] else "")
            + "\n" * comment[0].count("\n"),
            path.read_text("utf-8"),
            flags=re.S,
        )
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
            if ":focus" not in rule[1] or "design:" in rule[2]:
                continue
            if re.search(r"outline:\s*(?!\s|none|0\b)", rule[2]):
                number = text.count("\n", 0, rule.end(1)) + 1
                place = f"{path.relative_to(SRC.parent)}:{number}"
                found.append(f"{place}: {' '.join(rule[1].split())[:80]}")
    return found


def own_selections() -> list:
    """Each part that colours the words selected in it by itself.

    A field took the colour of its words from the stock part and their ground
    from ``paper.css``: a folder selected to type another was dark on dark,
    at 1.18:1. Selected words are ``--select`` everywhere.
    """

    found = []
    for path in sorted([*SRC.rglob("*.tsx"), *SRC.rglob("*.css")]):
        lines = path.read_text("utf-8").split("\n")
        for number, line in enumerate(lines, 1):
            own = re.search(r"\bselection:[\w-]+", line)
            rule = "::selection" in line and "--select" not in "".join(
                lines[number - 1 : number + 3]
            )
            if own or rule:
                place = f"{path.relative_to(SRC.parent)}:{number}"
                found.append(f"{place}: {own[0] if own else line.strip()[:80]}")
    return found


def faint_colours() -> list:
    """The pairs of colours that are closer than their floor."""

    named = _named()
    faint = []
    for above, below, floor in FLOORS:
        if above not in named or below not in named:
            faint.append(f"{above} on {below}: one of them is no plain colour")
        elif (found := contrast(named[above], named[below])) < floor:
            faint.append(f"{above} on {below}: {found:.2f}, under {floor}")
    return faint


def lines_of(path: Path):
    """Each declaration line with its number, but not those with a reason."""

    in_comment = False
    for number, line in enumerate(path.read_text("utf-8").split("\n"), 1):
        reason = "design:" in line
        text = re.sub(r"/\*.*?\*/", "", line)
        if in_comment:
            if "*/" not in text:
                continue
            text, in_comment = text.partition("*/")[2], False
        if "/*" in text:
            text, in_comment = text.partition("/*")[0], True
        if text.strip() and not reason:
            yield number, text.strip()


def classes_of(path: Path) -> set:
    """The classes a sheet styles by their name alone, outside of any other."""

    text = re.sub(r"/\*.*?\*/", "", path.read_text("utf-8"), flags=re.S)
    selectors = ",".join(re.findall(r"([^{};]+)\{", text)).split(",")
    return {m[1] for s in selectors if (m := re.fullmatch(r"\.([\w-]+)", s.strip()))}


def shared_classes() -> list:
    """Each class that the sheets of two features style, with those sheets."""

    owners = {}
    for feature in FEATURES:
        for name in classes_of(SRC / "themes" / f"{feature}.css"):
            owners.setdefault(name, []).append(f"{feature}.css")
    return [
        f".{name}: {', '.join(sheets)}"
        for name, sheets in sorted(owners.items())
        if len(sheets) > 1
    ]


def main() -> int:
    found = {name: [] for name, _, _ in RULES}
    for path in sorted([*SRC.glob("themes/*.css"), SRC / "index.css"]):
        for number, line in lines_of(path):
            for name, broken, _ in RULES:
                if path.name in PALETTES and "token" in name:
                    continue
                if broken(line):
                    place = f"{path.relative_to(SRC.parent)}:{number}"
                    found[name].append(f"{place}: {line[:90]}")
    failed = False
    for name, _, allowed in RULES:
        places = found[name]
        if len(places) > allowed:
            failed = True
            print(f"{name}: {len(places)} places, {allowed} allowed")
            print("\n".join(f"  {place}" for place in places))
        elif len(places) < allowed:
            failed = True
            print(f"{name}: down to {len(places)}; write that in RULES")
    if shared := shared_classes():
        failed = True
        print("a class of two features; name one of them anew")
        print("\n".join(f"  {place}" for place in shared))
    if faint := faint_colours():
        failed = True
        print(f"colours too close to what they lie on: {len(faint)}")
        print("\n".join(f"  {pair}" for pair in faint))
    if lined := lined_plates():
        failed = True
        print("a chosen part filled with a hairline's colour; it takes --plate")
        print("\n".join(f"  {place}" for place in lined))
    if pointed := pointed_fills():
        failed = True
        print("a colour of its own under the pointer; it takes --hover")
        print("\n".join(f"  {place}" for place in pointed))
    if lit := lit_in_blue():
        failed = True
        print("the nib's blue under the pointer; it takes the ground or the ink")
        print("\n".join(f"  {place}" for place in lit))
    if rings := own_rings():
        failed = True
        print("a ring of its own; where the keyboard is, paper.css says")
        print("\n".join(f"  {place}" for place in rings))
    if selected := own_selections():
        failed = True
        print("selected words in a colour of their own; they take --select")
        print("\n".join(f"  {place}" for place in selected))
    if wrong := wrong_steps():
        failed = True
        print("surfaces: the sidebar a step above the page, code a step below")
        print("\n".join(f"  {place}" for place in wrong))
    if failed:
        print("See desktop/DESIGN.md.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
