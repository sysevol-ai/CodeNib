# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The desktop flow, measured: a thread started with and without the data path.

Each case is a small kernel in stages, one of which sets its speed. For every
case a project is made, measured, and opened by a real ``codenib wiki``
service; a thread is then started through the same routes the app's window
uses, once in each arm:

``request``
    only what the person would type: "make it faster".
``path``
    the same words, and under them what the Data path screen writes into a
    new thread: the stage that is fullest, how full, and its lines.

When the agent rests, the kernel in its worktree is measured again by the
case's own untouched script. What is recorded for each run:

- ``right``: the answer still matches the reference;
- ``faster``: baseline time over the new time;
- ``aimed``: it changed the stage that set the speed;
- ``beside``: how many other functions it changed;
- ``seconds``: from the thread's start to its rest.

    python -m codenib.eval.experiments.data_path.run --out results.json

The agent is the person's own Claude Code (or ``--agent codex``), so a run
spends their plan. ``--claude PATH`` puts another program in its place, which
is how the harness itself is checked without a model.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

CASES = Path(__file__).parent / "cases"
ARMS = ("request", "path")
FOLDER = "measurements"
RESTING = ("needs_review", "done", "failed", "rejected", "cancelled", "answered")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid"]
        + ["-C", str(repo), *args],
        check=True,
        capture_output=True,
    )


def measure(case: Path, folder: Path, name: str, parent: str = "") -> Dict[str, Any]:
    """Measure the kernel in *folder* with the case's own script."""

    argv = [sys.executable, str(CASES / "measure.py"), str(folder), "--name", name]
    if parent:
        argv += ["--from", parent]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=600)
    if done.returncode:
        raise RuntimeError(done.stderr.strip().splitlines()[-1] if done.stderr else "")
    return json.loads(done.stdout)


def tightest(measured: Dict[str, Any]) -> Dict[str, Any]:
    return max(measured["path"], key=lambda part: part["used"])


def about(measured: Dict[str, Any], file: str) -> str:
    """What the Data path screen writes into a new thread (``askAbout`` in
    ``desktop/app/src/lib/dataPath.ts``); keep the two the same."""

    part = tightest(measured)
    name = measured["version"]["name"]
    where = [
        f"@{p['file']} (line {p['line']}"
        + (f" to {p['end']}" if p.get("end", p["line"]) > p["line"] else "")
        + ")"
        for p in part.get("at", [])
    ]
    full = f"{round(part['used'] * 100)}%" + (
        f" of {part['of']}" if part.get("of") else ""
    )
    limit = (measured.get("error") or {}).get("limit")
    return "\n".join(
        [
            f"On {measured['chip']}, {measured['kernel']} is held up at {part['name']}:"
            f" it is {full} in the version “{name}” ({file}).",
            (
                f"The measurement points to {', '.join(where)}."
                if where
                else "The measurement names no lines for it."
            ),
            f"Make {part['name']} less full"
            + (f" and keep the error within {limit}" if limit is not None else "")
            + ". Say which part of the path the change aims at before you make it.",
            f"When it is measured again, write the result to {FOLDER}/ as"
            f" {Path(file).name} is written,"
            f' with "from": {json.dumps(name)}, so the two'
            " stand beside each other.",
        ]
    )


def functions(source: str) -> Dict[str, str]:
    """Each top-level function of a kernel, by what it does (not how it is laid out)."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    return {
        node.name: ast.dump(node)
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def changed(before: str, after: str) -> List[str]:
    was, now = functions(before), functions(after)
    return sorted(
        name for name in was.keys() | now.keys() if was.get(name) != now.get(name)
    )


class Service:
    """One ``codenib wiki`` on one project, spoken to as the window speaks."""

    def __init__(self, repo: Path, home: Path, claude: Optional[Path]) -> None:
        front = home / "front"
        front.mkdir(parents=True)
        (front / "index.html").write_text("<!doctype html><title>eval</title>\n")
        env = {
            **os.environ,
            "CODENIB_HOME": str(home / "state"),
            "CODENIB_TASK_WORKTREES": str(home / "worktrees"),
            "CODENIB_WEB_FRONTEND_DIR": str(front),
        }
        if claude:
            (home / "bin").mkdir()
            (home / "bin" / "claude").symlink_to(claude.resolve())
            env["PATH"] = f"{home / 'bin'}{os.pathsep}{env['PATH']}"
            env["CLAUDE_CONFIG_DIR"] = str(home / "claude")
        self.log = home / "wiki.log"
        self.process = subprocess.Popen(
            ["codenib", "wiki", str(repo), "--no-open", "--port", "0"]
            + ["--api-port", "0", "--preset", "fast"],
            stdout=self.log.open("wb"),
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        port = key = None
        for _ in range(240):
            said = self.log.read_text(errors="replace")
            port = re.search(r"CodeNib API is ready: http://127\.0\.0\.1:(\d+)", said)
            key = re.search(r"session=([A-Za-z0-9_-]+)", said)
            if port and key and "CodeNib Wiki is ready" in said:
                break
            if self.process.poll() is not None:
                raise RuntimeError(f"codenib wiki exited early:\n{said[-2000:]}")
            time.sleep(0.5)
        else:
            raise RuntimeError("codenib wiki did not come up")
        self.base, self.key = f"http://127.0.0.1:{port.group(1)}", key.group(1)
        self.repo_id = self.call("GET", "/api/repos")[0]["id"]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        request = urllib.request.Request(
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"x-codenib-session": self.key, "content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as answer:
                return json.loads(answer.read() or b"null")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"{method} {path}: {exc.code} {exc.read()[:300]!r}"
            ) from exc

    def thread(self, text: str, agent: str, mode: str, limit: float) -> Dict[str, Any]:
        """Start a change from *text* and wait for the agent to rest."""

        at = f"/api/repos/{self.repo_id}"
        note = self.call("POST", f"{at}/annotations", {"kind": "change", "text": text})
        began = time.monotonic()
        sent = {
            "annotations": [note["id"]],
            "agent": agent,
            "mode": mode,
            "separate": True,
        }
        task = self.call("POST", f"{at}/tasks", sent)
        task = task.get("task", task)
        while time.monotonic() - began < limit:
            task = self.call("GET", f"{at}/tasks/{task['id']}")
            if task["status"] in RESTING:
                break
            time.sleep(1.0)
        else:
            self.call("POST", f"{at}/tasks/{task['id']}/stop")
            task["status"] = "out of time"
        return {**task, "seconds": round(time.monotonic() - began, 1)}

    def close(self) -> None:
        try:
            os.killpg(self.process.pid, 15)
        except ProcessLookupError:
            pass


def one(case: Path, arm: str, args: argparse.Namespace) -> Dict[str, Any]:
    told = json.loads((case / "case.json").read_text())
    with tempfile.TemporaryDirectory(prefix="datapath-eval-") as scratch:
        home, repo = Path(scratch), Path(scratch) / case.name
        repo.mkdir()
        shutil.copy(case / "kernel.py", repo / "kernel.py")
        shutil.copy(CASES / "measure.py", repo / "measure.py")
        base = measure(case, repo, "baseline")
        (repo / FOLDER).mkdir()
        file = f"{FOLDER}/baseline.json"
        (repo / file).write_text(json.dumps(base, indent=2) + "\n")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "baseline")
        text = told["request"] + ("\n\n" + about(base, file) if arm == "path" else "")
        row: Dict[str, Any] = {
            "case": case.name,
            "arm": arm,
            "stage": told["stage"],
            "told": tightest(base)["name"],
            "before_ms": base["speed"]["value"],
        }
        service = Service(repo, home, args.claude)
        try:
            task = service.thread(text, args.agent, args.mode, args.limit)
            row.update(status=task["status"], seconds=task["seconds"])
            tree = Path(task.get("worktree") or "")
            if not task.get("worktree") or not (tree / "kernel.py").is_file():
                return {
                    **row,
                    "right": None,
                    "faster": None,
                    "aimed": False,
                    "beside": 0,
                }
            edits = changed(
                (repo / "kernel.py").read_text(), (tree / "kernel.py").read_text()
            )
            row.update(
                aimed=told["stage"] in edits, beside=len(set(edits) - {told["stage"]})
            )
            try:
                after = measure(case, tree, arm, "baseline")
            except (
                Exception
            ) as exc:  # noqa: BLE001 - a kernel that no longer runs is a result
                return {**row, "right": False, "faster": None, "broke": str(exc)[:200]}
            wrong = after["error"]["value"]
            return {
                **row,
                "right": wrong is not None and wrong <= after["error"]["limit"],
                "after_ms": after["speed"]["value"],
                "faster": round(
                    base["speed"]["value"] / max(after["speed"]["value"], 1e-9), 2
                ),
                "tightest_after": tightest(after)["name"],
            }
        finally:
            service.close()


def summed(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out = {}
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        good = [r["faster"] for r in mine if r.get("right") and r.get("faster")]
        out[arm] = {
            "runs": len(mine),
            "right": sum(1 for r in mine if r.get("right")),
            "aimed": sum(1 for r in mine if r.get("aimed")),
            "beside": sum(r.get("beside") or 0 for r in mine),
            # Of the runs whose answer is still right: half were faster than this.
            "faster_median": round(statistics.median(good), 2) if good else None,
            "seconds_median": statistics.median(
                [r["seconds"] for r in mine if "seconds" in r] or [0]
            ),
        }
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    names = sorted(p.name for p in CASES.iterdir() if (p / "case.json").is_file())
    parser.add_argument("--cases", nargs="*", default=names, choices=names)
    parser.add_argument("--arms", nargs="*", default=list(ARMS), choices=ARMS)
    parser.add_argument(
        "--repeat", type=int, default=1, help="runs of each case in each arm"
    )
    parser.add_argument(
        "--agent", default="claude-code", choices=("claude-code", "codex")
    )
    parser.add_argument("--mode", default="auto", help="what the agent may do unasked")
    parser.add_argument(
        "--limit", type=float, default=900, help="seconds a thread may take"
    )
    parser.add_argument(
        "--claude", type=Path, help="a program to run in place of `claude`"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    rows = []
    for _ in range(args.repeat):
        for name in args.cases:
            for arm in args.arms:
                row = one(CASES / name, arm, args)
                rows.append(row)
                print(json.dumps(row), flush=True)
    result = {"agent": args.agent, "rows": rows, "arms": summed(rows)}
    print(json.dumps(result["arms"], indent=2))
    if args.out:
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
