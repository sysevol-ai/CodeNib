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
"""

import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
#: The colours themselves, and those of code.
PALETTES = {"tokens.css", "code.css"}
#: Sheets of one feature each. The others are layers that style the same things.
FEATURES = "code crew datapath experiment megakernel replay system versions".split()
SIZES = {"13px", "14px", "15px", "16px", "22px", "28px", "0", "inherit"}
WEIGHTS = {"400", "500", "600", "inherit", "normal"}

LIGHT = re.compile(r"(?<![\w-])(?:repeating-)?(?:linear|radial|conic)-gradient")
GLOW = re.compile(
    r"^(?:box-shadow|text-shadow):.*\d+px \d+px [1-9]\d*px.*"
    r"(?:--nib|--ok|--warn|--danger|#(?!000)[0-9a-f]{3}|rgba?\((?!0[ ,]+0[ ,]+0))"
)
BLUR = re.compile(r"^(?:-webkit-)?(?:backdrop-)?filter:.*blur\((?!0)")
BAR = re.compile(r"^border-left(?:-width)?: *[2-9]px|^box-shadow: inset [2-9]px 0")
RAW = re.compile(r"#[0-9a-f]{3,8}\b|rgba?\(\s*(?!0[ ,]+0[ ,]+0)\d")


def _light(line: str) -> bool:
    return bool(LIGHT.search(line)) and "mask" not in line


def _raw(line: str) -> bool:
    return bool(RAW.search(line)) and "mask" not in line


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
]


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
    if failed:
        print("See desktop/DESIGN.md.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
