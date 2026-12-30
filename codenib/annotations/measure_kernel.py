# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Asks CodeNib to measure the kernel an agent changed, and waits for it.

``python measure_kernel.py 'what this version does'`` leaves a request in the
worktree, where every agent may write, also in Codex's sandbox. CodeNib, which
may use the GPU, takes it (``agent_measuring``) and writes the answer beside it.
Only the standard library is used: it runs by its path.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

FOLDER = Path(".codenib") / "measure"
#: CodeNib looks more than once a second: it is not there when this has passed.
TAKEN_SECONDS = 30.0
#: Longer than the longest measurement, with another one before it.
SECONDS = 2000.0


def main(argv: list[str]) -> int:
    title = " ".join(argv).strip()
    if not title or title.startswith("-"):
        print("usage: measure_kernel.py 'what this version does'", file=sys.stderr)
        return 2
    here = Path.cwd()
    top = next((one for one in (here, *here.parents) if (one / ".git").exists()), here)
    folder = top / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    asked, answer = folder / f"{name}.ask", folder / f"{name}.json"
    draft = folder / f".{name}"
    draft.write_text(json.dumps({"title": title}), encoding="utf-8")
    os.replace(draft, asked)
    start = time.monotonic()
    try:
        while not answer.exists():
            waited = time.monotonic() - start
            if waited > TAKEN_SECONDS and asked.exists():
                print("CodeNib is not there to measure it", file=sys.stderr)
                return 1
            if waited > SECONDS:
                print("CodeNib did not answer", file=sys.stderr)
                return 1
            time.sleep(0.2)
        told = json.loads(answer.read_text(encoding="utf-8"))
    finally:
        asked.unlink(missing_ok=True)
        answer.unlink(missing_ok=True)
    print(told["text"])
    return 0 if told["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
