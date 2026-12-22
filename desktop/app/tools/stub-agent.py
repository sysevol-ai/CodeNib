#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Stands in for ``claude`` in the window check, so a task runs for real.

The service starts it as it starts Claude Code (``CODENIB_CLAUDE_EXECUTABLE``)
and reads the same ``stream-json`` lines, so tasks, worktrees, steps, diffs and
follow-ups are the product's own; only the thinking is canned. A request that
says "add <CODE>" edits ``shop/pricing.py``; anything else is answered.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

PAUSE = float(os.environ.get("STUB_AGENT_PAUSE", "0.3"))


def main() -> int:
    argv = sys.argv[1:]
    if argv[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "subscriptionType": "max"}))
        return 0
    if "-p" not in argv:
        print("2.0.0 (stub)")
        return 0
    prompt = sys.stdin.read()
    # Asked to take its time, a turn is still running when it is interrupted.
    pause = PAUSE * (8 if "slowly" in prompt else 1)
    session = "stub"
    for flag in ("--resume", "--session-id"):
        if flag in argv:
            session = argv[argv.index(flag) + 1]

    def emit(record):
        print(json.dumps({**record, "session_id": session}), flush=True)

    def say(*blocks):
        time.sleep(pause)
        emit({"type": "assistant", "message": {"content": list(blocks)}})

    def text(words):
        return {"type": "text", "text": words}

    def tool(name, **data):
        return {"type": "tool_use", "id": name, "name": name, "input": data}

    pricing = Path("shop/pricing.py").resolve()
    emit({"type": "system", "subtype": "init", "cwd": os.getcwd()})
    say(
        text("I'll look at how `shop/pricing.py` handles codes today."),
        tool("Read", file_path=str(pricing)),
        tool("Read", file_path=str(Path("shop/checkout.py").resolve())),
        tool("Grep", pattern="discount"),
    )
    code = re.search(r"\badd ([A-Z]{3,})\b", prompt, re.IGNORECASE)
    if code and "--permission-mode" in argv:
        name = code.group(1).upper()
        body = pricing.read_text()
        rule = '    if code == "NAME":\n        return total * 0.9\n'.replace(
            "NAME", name
        )
        if rule not in body:
            pricing.write_text(
                body.replace("    return total\n", f"{rule}    return total\n")
            )
        say(
            tool("Edit", file_path=str(pricing)),
            tool("Bash", command="python -m pytest -q"),
        )
        answer = (
            f"Added `{name}` beside `HALF` in `shop/pricing.py:17`: it takes ten percent "
            "off. `HALF` is unchanged, and `shop/checkout.py` needs no edit because it "
            "passes any code through."
        )
    else:
        answer = (
            "`checkout()` in `shop/checkout.py:6` adds up `price_of()` for each item, then "
            "passes the total and the code to `discount()` in `shop/pricing.py:11`.\n\n"
            "- `HALF` halves the total.\n- Any other code leaves it as it is."
        )
    say(text(answer))
    asked = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": answer,
            "structured_output": {
                "results": [
                    {"annotation": i, "answer": answer, "files": []} for i in asked
                ]
            },
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
