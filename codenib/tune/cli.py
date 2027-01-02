# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What an agent runs in its worktree to make a kernel faster.

It measures nothing itself: it leaves a question in ``.codenib/tune`` and
waits for CodeNib, which measures on the chip and writes the answer. So an
agent whose sandbox hides the GPU can use it, and none writes its own result.
The kernel itself runs outside the agent's sandbox, as the project's tests do.
It needs nothing but Python.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

FOLDER = Path(".codenib") / "tune"
WAIT = 540.0

GUIDE = """\
Make one kernel faster (C, C++, CUDA or Metal), measured on this machine.
The person watches each step in the app, and picks the version to keep.

1. Write how the kernel is called to a JSON file outside the project:

{example}

   type: float double half int uint long int8 ... uint64 (add "as": "float4"
   where the parameter has another type). count and value are + - * / % of
   the sizes. role: in, out, inout or scratch. fill: {{"uniform": [a, b]}},
   {{"normal": [mean, sd]}}, {{"integers": [low, "n"]}}, {{"value": 0}} or
   {{"file": "path.npy"}}; take the values the program really has, with their
   extremes. For linked data (offsets, neighbour lists) add "inputs":
   "make.py", a file beside this one with inputs(sizes, rng) -> {{name: array}}.
   sizes: as large as in real use. also: other sizes it is called with. The
   answer must stay right at each, and a faster version is timed at the first
   three that take at least a tenth of the time, since it may be slower there.
   Begin with half and twice the size, where the project can have them, and end
   with a small odd one. tolerance: how far an answer may be from today's.
   On a GPU add "grid": ["rows"] (groups) and "group": ["256"] (threads in
   one), or name the CUDA host function that launches it, without them. An
   idle NVIDIA GPU is chosen for you; "gpu": "1" names one. On Metal,
   "threadgroup": {{"0": "bytes"}} for its threadgroup buffers, and for a
   texture2d "texture": ["w", "h"] in place of count, with type float, half or
   uint8 for each of its 4 channels. Textures and buffers are numbered apart,
   each in the order of args. For a kernel dispatched by threads, count the
   groups up: "grid": ["(w+7)/8", "(h+7)/8"], "group": ["8", "8"].
   flags: as the project builds it. A template is named with its arguments.

2. {me} start FILE.json
   Measures the kernel as it is and says why it is slow: how much of the time
   is waiting for memory, on which lines, and the least it could take. What
   counts as right is fixed from here on.
   {me} probe "Only its reads, nothing computed"
   Times what is in the worktree now as an experiment, which may answer wrong,
   and puts the kernel back. Do this before the first idea, unless waiting for
   memory explains most of the time: leave the arithmetic out and keep the
   reads (add up what is read, so that none is dropped). What is left is what
   no better arithmetic can save. It is no least time: if most is left, the
   ideas to try are other ways to read.

3. Edit the kernel, one idea at a time and the plainest first: a verdict takes
   seconds, and says more than thinking it through. Then
   {me} try "What you changed" "Why it should help, from what was measured"
   Both are for the person, in the language they wrote to you in.
   Checks the answer on new data, then takes turns with the code before and
   with the best version so far. It says what the change saves, whether it
   beats the best, whether it is slower at another size, and what it moved.
   Let that choose the next idea. The person may keep a version as soon as it
   was measured, which ends your turn.
   {me} use N   puts version N back in the worktree; 0 is the code before.

4. A first gain is seldom the last: look at the lines that lead now, and go on
   from the best version. Stop after two ideas in a row that do not beat it, or
   when little is left above the least time. End on the best version
   ({me} use N), and tell the person in a few sentences what held the kernel
   up, what worked, what did not, at which sizes the version is slower than
   the code before, if at any, and what is left.

Do not time anything yourself, and do not run this from a script.
"""

EXAMPLE = """\
{
  "function": "softmax", "file": "src/softmax.c",
  "sizes": {"rows": 64, "n": 4096},
  "also": [{"n": 2048}, {"n": 8192}, {"rows": 7, "n": 1023}],
  "args": [
    {"name": "x", "type": "float", "count": "rows*n", "fill": {"uniform": [-30, 30]}},
    {"name": "y", "type": "float", "count": "rows*n", "role": "out"},
    {"name": "rows", "type": "int", "value": "rows"},
    {"name": "n", "type": "int", "value": "n"}
  ],
  "tolerance": {"relative": 1e-4, "absolute": 1e-7},
  "flags": ["-O3", "-march=native"]
}"""


def _me() -> str:
    return f"{sys.executable} -I {Path(__file__).resolve()}"


def _root() -> Path:
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return here


def ask(question: dict) -> int:
    folder = _root() / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    path, answer = folder / f"{name}.ask", folder / f"{name}.answer"
    part = folder / f"{name}.part"
    part.write_text(json.dumps(question), encoding="utf-8")
    os.replace(part, path)
    until, taken = time.monotonic() + WAIT, time.monotonic() + 15
    try:
        while time.monotonic() < until:
            if answer.exists():
                got = json.loads(answer.read_text(encoding="utf-8"))
                print(got["text"])
                return 0 if got.get("ok") else 1
            if path.exists() and time.monotonic() > taken:
                print("CodeNib does not answer: this works only in its threads")
                return 2
            time.sleep(0.1)
        print("CodeNib is still measuring; ask again with: list")
        return 2
    finally:
        path.unlink(missing_ok=True)
        answer.unlink(missing_ok=True)


def main(argv: list) -> int:
    what = argv[0] if argv else ""
    if what == "start" and len(argv) == 2:
        try:
            path = Path(argv[1])
            launch = json.loads(path.read_text(encoding="utf-8"))
            script = ""
            if isinstance(launch, dict) and launch.get("inputs"):
                script = (path.parent / launch["inputs"]).read_text(encoding="utf-8")
        except (OSError, ValueError, TypeError) as exc:
            print(f"{argv[1]}: {exc}")
            return 1
        return ask({"do": "start", "launch": launch, "inputs": script})
    if what == "try" and len(argv) in (2, 3):
        return ask({"do": "try", "title": argv[1], "why": argv[2] if argv[2:] else ""})
    if what == "probe" and len(argv) == 2:
        return ask({"do": "probe", "title": argv[1]})
    if what == "use" and len(argv) == 2:
        return ask({"do": "use", "version": argv[1]})
    if what == "list" and len(argv) == 1:
        return ask({"do": "list"})
    if what == "show" and len(argv) == 3:  # a search of a measuring service
        return ask({"do": "show", "service": argv[1], "search": argv[2]})
    example = "\n".join(f"   {line}" for line in EXAMPLE.splitlines())
    print(GUIDE.format(me=_me(), example=example))
    return 0 if not argv else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
