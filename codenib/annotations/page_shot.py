# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A picture of a web page, for an agent to check what it built.

``python page_shot.py URL OUT.png [WIDTHxHEIGHT]`` draws the page with the
person's own Chrome (or Edge, Brave, Chromium), with no window and a profile
that is thrown away. The agent then opens the picture, and the conversation
shows it to the person. Only the standard library is used: it runs by its path.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional

_APPS = ("Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser")
_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
SECONDS = 40.0


def browser() -> Optional[str]:
    """The browser that can draw a page here; None without one."""

    chosen = os.environ.get("CODENIB_BROWSER")
    if chosen:
        return chosen if os.access(chosen, os.X_OK) else None
    for root in (Path("/Applications"), Path.home() / "Applications"):
        for name in _APPS:
            program = root / f"{name}.app" / "Contents" / "MacOS" / name
            if program.is_file():
                return str(program)
    return next(filter(None, map(shutil.which, _COMMANDS)), None)


def shoot(url: str, out: Path, width: int = 1280, height: int = 900) -> None:
    """Draw ``url`` into ``out``; raises RuntimeError saying what went wrong."""

    program = browser()
    if program is None:
        raise RuntimeError("no Chrome, Edge, Brave or Chromium is installed")
    out.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        argv = [
            program,
            "--headless=new",
            f"--screenshot={out}",
            f"--window-size={width},{height}",
            f"--user-data-dir={profile}",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--use-mock-keychain",
            # The page's own first moments: scripts, fonts, a drawing.
            "--virtual-time-budget=4000",
        ]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            argv.append("--no-sandbox")
        process = subprocess.Popen(
            argv + [url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        try:
            _, said = process.communicate(timeout=SECONDS)
        except subprocess.TimeoutExpired:
            said = f"it took longer than {SECONDS:g} seconds"
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
            process.wait()
        # Its helpers let go of the profile a moment later.
        time.sleep(0.1)
    if not out.is_file():
        last = (said or "").strip().splitlines()[-1:] or ["the browser drew nothing"]
        raise RuntimeError(last[0])


def main(argv: List[str]) -> int:
    size = re.fullmatch(r"(\d{2,4})x(\d{2,5})", argv[2]) if len(argv) == 3 else None
    if len(argv) not in (2, 3) or (len(argv) == 3 and not size):
        print("usage: page_shot.py URL OUT.png [WIDTHxHEIGHT]", file=sys.stderr)
        return 2
    out = Path(argv[1]).absolute()
    try:
        if size:
            shoot(argv[0], out, int(size[1]), int(size[2]))
        else:
            shoot(argv[0], out)
    except (RuntimeError, OSError) as exc:
        print(f"no picture: {exc}", file=sys.stderr)
        return 1
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
