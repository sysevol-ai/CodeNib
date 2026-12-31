# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Pack captures into README images: ``capture-readme.mjs`` calls this.

``still SRC OUT WIDTH`` writes one PNG; ``loop FRAMES OUT WIDTH MS`` writes an
endless animated WebP showing each frame for ``MS`` milliseconds; ``film FRAMES
OUT WIDTH`` writes one showing each frame for as long as ``shown.json`` in
FRAMES says it was on screen, losslessly, with repeated frames merged. All are
scaled to ``WIDTH`` pixels and given rounded, transparent corners, so a dark
capture sits on a light page.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

# The corner radius as shown, in the README's 830-pixel column.
COLUMN, RADIUS = 830, 12


def rounded(path: Path, width: int) -> Image.Image:
    image = Image.open(path).convert("RGB")
    height = round(image.height * width / image.width)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    # Drawn at four times the size, then reduced, for a smooth edge.
    mask = Image.new("L", (image.width * 4, image.height * 4), 0)
    box = (0, 0, mask.width - 1, mask.height - 1)
    radius = RADIUS * width / COLUMN * 4
    ImageDraw.Draw(mask).rounded_rectangle(box, radius, fill=255)
    image.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    return image


def main() -> None:
    mode, source, out, width, *rest = sys.argv[1:]
    if mode == "still":
        rounded(Path(source), int(width)).save(out, optimize=True)
    elif mode == "film":
        paths = sorted(Path(source).glob("[0-9]*.png"))
        shown = json.loads((Path(source) / "shown.json").read_text(encoding="utf-8"))
        frames: list[Image.Image] = []
        durations: list[int] = []
        # A frame taken as the page moved on has no entry in shown.json.
        for path, ms in zip(paths, shown, strict=False):
            frame = rounded(path, int(width))
            if frames and frame.tobytes() == frames[-1].tobytes():
                durations[-1] += ms
                continue
            frames.append(frame)
            durations.append(ms)
        # Text and flat colour: lossless is sharp and still small.
        frames[0].save(
            out,
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            lossless=True,
            method=6,
        )
    else:
        paths = sorted(Path(source).glob("[0-9]*.png"))
        frames = [rounded(path, int(width)) for path in paths]
        frames[0].save(
            out,
            save_all=True,
            append_images=frames[1:],
            duration=int(rest[0]),
            loop=0,
            # Slow to pack, and a fifth smaller for it.
            quality=58,
            method=6,
            minimize_size=True,
        )
    print(f"{out}  {Path(out).stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main()
