#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
#
# Open the built window against a real `codenib wiki` on a small repository
# with a changed worktree, and check the workbench's screens in a browser:
# the checkouts, a worktree's changes on its pages and on the Map, the agent
# sessions behind a worktree and a file, a new worktree, hosts, adding a
# repository on a host, and a task from its first words to its change. On macOS, with
# ENGINES=webkit, this is the engine the app's own window uses.
#
#   desktop/app/tools/window-check.sh <out-dir> [codenib command...]
#
# The command defaults to `codenib`; CI passes the app's own Python
# (`.../python3.12 -m codenib`). ENGINES and SCHEMES pass to check.mjs;
# PLAYWRIGHT_FROM names a package.json whose node_modules has Playwright.
# Each of the first steps is looked at in the smallest window as well; ALSO=
# (set, and empty) leaves that out, which takes a third less time.
set -euo pipefail

OUT="$(mkdir -p "${1:?usage: window-check.sh <out-dir> [codenib command...]}" && cd "$1" && pwd)"
shift
if [[ $# -gt 0 ]]; then CODENIB=("$@"); else CODENIB=(codenib); fi
HERE="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$(cd "$HERE/.." && pwd)"
TOP="$(mktemp -d)"
WORK="$TOP"
# A Mac keeps such a folder at the end of a path of sixty letters, and a path is
# what a dialog, a row and a command show: one that was whole under /tmp was pushed
# out at its side there.
if [[ ${#TOP} -lt 60 ]]; then
  WORK="$TOP/var/folders/33/6b1b6d6x2kb7fqp1yyxsl7bm0000gn/T"
  mkdir -p "$WORK"
fi
PIDS=()
# A set that finds something does not hide what the ones after it would: every
# set is walked, and the check fails at its end. A run on the Mac takes forty
# minutes, and it told of one set at a time.
FOUND=0
FINISHED=""
cleanup() {
  local status=$?
  for pid in "${PIDS[@]}"; do
    kill -INT "$pid" 2>/dev/null || true
  done
  for pid in "${PIDS[@]}"; do
    for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    pkill -KILL -P "$pid" 2>/dev/null || true
    kill -KILL "$pid" 2>/dev/null || true
  done
  rm -rf "$TOP"
  # Bash 3.2 can leave with status 0 on a script it cannot read to its end.
  if [[ -z "$FINISHED" && "$status" -eq 0 ]]; then
    echo "window-check.sh stopped before its checks ended" >&2
    status=1
  fi
  exit "$status"
}
trap cleanup EXIT

git_() { git -c user.name=check -c user.email=check@example.invalid "$@"; }

# A small shop with docs, and a worktree that changes one function.
REPO="$WORK/shop"
mkdir -p "$REPO/shop" "$REPO/docs" "$WORK/front"
printf '<!doctype html><title>check</title>\n' > "$WORK/front/index.html"
cat > "$REPO/shop/pricing.py" <<'PY'
"""Prices and discounts."""

PRICES = {"apple": 3, "pear": 4}


def price_of(sku):
    """The price of one item."""
    return PRICES.get(sku, 0)


def discount(total, code):
    """A total after a discount code."""
    if code == "HALF":
        return total / 2
    return total
PY
cat > "$REPO/shop/checkout.py" <<'PY'
"""Paying for a cart."""

from shop.pricing import discount, price_of


def checkout(items, code=None):
    """Charge the customer for the items."""
    total = sum(price_of(sku) for sku in items)
    if code:
        total = discount(total, code)
    return round(total, 2)
PY
touch "$REPO/shop/__init__.py"
printf '# Shop\n\nPrices in `shop/pricing.py`, paying in `shop/checkout.py`.\n' > "$REPO/README.md"
printf '# Pricing\n\nPrices live in `shop/pricing.py`; `discount()` takes a code.\n\n## Coupons\n\nCoupons come from `shop/coupons.py`.\n' > "$REPO/docs/pricing.md"
git_ -C "$REPO" init -q -b main
git_ -C "$REPO" add .
git_ -C "$REPO" commit -qm init
TREE="$WORK/shop-tax"
git_ -C "$REPO" worktree add -q -b feat/tax "$TREE"
python3 - "$TREE/shop/pricing.py" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
p.write_text(p.read_text().replace(
    '        return total / 2\n',
    '        return total / 2\n    if code == "TENOFF":\n        return total * 0.9\n'))
PY
git_ -C "$TREE" commit -qam "Add TENOFF"

# Past Claude Code sessions: one that settled the discount rule in the main
# checkout, one that added TENOFF in the worktree. Repository memory reads
# them from the session folders Claude Code keeps per checkout.
CLAUDE_HOME="$WORK/claude"
python3 - "$CLAUDE_HOME" "$REPO" "$TREE" <<'PY'
import json, re, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
home, repo, tree = sys.argv[1:]
def write(checkout, sid, start, turns, wrote=None):
    folder = Path(home) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(checkout).resolve()))
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"type": role, "sessionId": sid, "timestamp": start,
             "message": {"role": role, "content": [{"type": "text", "text": text}] if role == "assistant" else text}}
            for role, text in turns]
    if wrote:
        rows.append({"type": "assistant", "sessionId": sid, "timestamp": start, "message": {"role": "assistant",
                     "content": [{"type": "tool_use", "name": "Write", "input": {"content": wrote}}]}})
    (folder / f"{sid}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
write(repo, "settle-half", "2026-10-02T09:00:00Z", [
    ("user", "Support says HALF should take fifty percent off. What does discount() in shop/pricing.py do today?"),
    ("assistant", "discount() returns total / 2 for HALF and the total unchanged for any other code. That matches support's rule."),
    ("user", "Good. Keep HALF exactly half; marketing may add more codes later."),
    ("assistant", "Settled: HALF stays exactly half. New codes go next to it in discount()."),
])
write(tree, "add-tenoff", "2026-10-20T15:30:00Z", [
    ("user", "Marketing wants a TENOFF code for ten percent off. Add it to discount() in shop/pricing.py."),
    ("assistant", "Added TENOFF beside HALF in discount(): it returns total * 0.9. HALF is unchanged, as settled earlier."),
])
# And one, from just before the first commit, that wrote its documents.
before = datetime.now(timezone.utc) - timedelta(minutes=5)
write(repo, "write-docs", before.isoformat(), [
    ("user", "Write down where prices and coupons live, for people who join later and for the ones at the till, so that nobody has to ask in the channel again"),
    ("assistant", "Both are in the README and the pricing page now."),
], "\n".join((Path(repo) / f).read_text() for f in ("README.md", "docs/pricing.md", "shop/checkout.py", "shop/pricing.py")))
PY

# The service, on any free ports; its log carries the API port and the key.
# A stand-in answers as Claude Code does, so tasks run without an account.
mkdir -p "$WORK/bin"
# It must be one that runs: the search for `claude` goes on past a file that
# does not, to the real one and the person's account.
install -m 755 "$HERE/stub-agent.py" "$WORK/bin/claude"
LOG="$WORK/wiki.log"
# There is no GPU to sweep here: a stand-in says a sweep measured earlier,
# point by point, as the Metal program would.
SWEEP="python3 $HERE/stub-sweep.py $APP_DIR/../../test/web/fixtures/datapath/blur-baseline-sweep.json"
SERVE=(env PATH="$WORK/bin:$PATH" STUB_AGENT_PAUSE=0.8 STUB_AGENT_TUNE="$APP_DIR/../../codenib/tune/cli.py" CLAUDE_CONFIG_DIR="$CLAUDE_HOME" CODENIB_HOME="$WORK/state"
  CODENIB_SWEEP_PROGRAM="$SWEEP"
  CODENIB_TASK_WORKTREES="$WORK/task-worktrees" CODENIB_WEB_FRONTEND_DIR="$WORK/front" "${CODENIB[@]}" wiki)
"${SERVE[@]}" "$REPO" --no-open --port 0 --api-port 0 --preset fast >"$LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$LOG" && break
  kill -0 "${PIDS[0]}" 2>/dev/null || { cat "$LOG"; echo "codenib wiki exited early" >&2; exit 1; }
  sleep 1
done
API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$LOG" | grep -o '[0-9]*$' | head -1)"
KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$LOG" | head -1 | cut -d= -f2)"
[[ -n "$API" && -n "$KEY" ]] || { cat "$LOG"; echo "no API port or session key" >&2; exit 1; }

# The app's own project, where the person talks to CodeNib itself.
OWN="$WORK/state/home"
OWN_LOG="$WORK/home.log"
mkdir -p "$OWN"
printf '# CodeNib\n' > "$OWN/README.md"
git_ -C "$OWN" init -q
git_ -C "$OWN" add README.md
git_ -C "$OWN" commit -qm Start
"${SERVE[@]}" "$OWN" --no-open --port 0 --api-port 0 --preset fast >"$OWN_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$OWN_LOG" && break
  kill -0 "${PIDS[1]}" 2>/dev/null || { cat "$OWN_LOG"; echo "the app's own service exited early" >&2; exit 1; }
  sleep 1
done
OWN_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$OWN_LOG" | grep -o '[0-9]*$' | head -1)"
OWN_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$OWN_LOG" | head -1 | cut -d= -f2)"

# A folder that git keeps nothing of, opened further down.
NOTES="$WORK/notes"
NOTES_LOG="$WORK/notes.log"
mkdir -p "$NOTES"
printf '# Notes\n\nThings to remember.\n' > "$NOTES/README.md"
"${SERVE[@]}" "$NOTES" --no-open --port 0 --api-port 0 --preset fast >"$NOTES_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$NOTES_LOG" && break
  kill -0 "${PIDS[2]}" 2>/dev/null || { cat "$NOTES_LOG"; echo "the service of a folder without git exited early" >&2; exit 1; }
  sleep 1
done
NOTES_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$NOTES_LOG" | grep -o '[0-9]*$' | head -1)"
NOTES_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$NOTES_LOG" | head -1 | cut -d= -f2)"

# The project as another machine has it, once it was put there: a service of
# its own, over a clone, which keeps its state there and not with this one's.
FAR="$WORK/far/shop"
FAR_LOG="$WORK/far.log"
git_ clone -q "$REPO" "$FAR"
"${SERVE[@]/#CODENIB_HOME=*/CODENIB_HOME=$WORK/far/state}" "$FAR" --no-open --port 0 --api-port 0 --preset fast >"$FAR_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$FAR_LOG" && break
  kill -0 "${PIDS[3]}" 2>/dev/null || { cat "$FAR_LOG"; echo "the service of the project elsewhere exited early" >&2; exit 1; }
  sleep 1
done
FAR_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$FAR_LOG" | grep -o '[0-9]*$' | head -1)"
FAR_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$FAR_LOG" | head -1 | cut -d= -f2)"

# A project started from scratch: a repository with nothing in it, not even a
# commit, which is what the app makes.
FRESH="$WORK/notes-app"
FRESH_LOG="$WORK/fresh.log"
mkdir -p "$FRESH"
git_ -C "$FRESH" init -q
"${SERVE[@]}" "$FRESH" --no-open --port 0 --api-port 0 --preset fast >"$FRESH_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$FRESH_LOG" && break
  kill -0 "${PIDS[4]}" 2>/dev/null || { cat "$FRESH_LOG"; echo "the service of a new project exited early" >&2; exit 1; }
  sleep 1
done
FRESH_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$FRESH_LOG" | grep -o '[0-9]*$' | head -1)"
FRESH_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$FRESH_LOG" | head -1 | cut -d= -f2)"

# A project with GPU kernels, where the agent takes a loop out of one: it reads
# its input again instead of the result it had written. It also edits a function
# that the other is given as an argument, which cannot be followed.
NORM="$WORK/norm"
NORM_LOG="$WORK/norm.log"
mkdir -p "$NORM"
cat > "$NORM/norm.metal" <<'METAL'
#include <metal_stdlib>
using namespace metal;

// Each row, divided by the sum of its exponentials.
kernel void kernel_norm(
        device const float * src [[buffer(0)]],
        device       float * dst [[buffer(1)]],
        constant     uint  & n   [[buffer(2)]],
        threadgroup  float * part [[threadgroup(0)]],
        uint i  [[thread_position_in_threadgroup]],
        uint nt [[threads_per_threadgroup]]) {
    float sum = 0.0f;
    for (uint k = i; k < n; k += nt) {
        const float x = exp(src[k]);
        sum += x;
        dst[k] = x;
    }

    part[i] = sum;
    threadgroup_barrier(mem_flags::mem_threadgroup);

    float all = 0.0f;
    for (uint j = 0; j < nt; j++) {
        all += part[j];
    }

    for (uint k = i; k < n; k += nt) {
        dst[k] = dst[k] / all;
    }
}
METAL
cat > "$NORM/cast.cu" <<'CUDA'
// Eight bits as a number from zero to one.
__device__ void load_q8(const unsigned char * src, int i, float & x) {
    x = src[i] / 255.0f;
}

template <void (*load)(const unsigned char *, int, float &)>
__global__ void kernel_cast(const unsigned char * src, float * dst) {
    float x;
    load(src, threadIdx.x, x);
    dst[threadIdx.x] = x;
}

void cast_q8(const unsigned char * src, float * dst, int n) {
    kernel_cast<load_q8><<<1, n>>>(src, dst);
}
CUDA
cp "$APP_DIR/../examples/blur/kernels/blur.metal" "$NORM/blur.metal"
git_ -C "$NORM" init -q -b main
git_ -C "$NORM" add .
git_ -C "$NORM" commit -qm init
python3 - "$NORM/norm.metal" "$NORM/cast.cu" "$NORM/blur.metal" <<'PY'
import sys
from pathlib import Path
p, cast, blur = map(Path, sys.argv[1:])
blur.write_text(blur.read_text().replace("float weight = src.read(p).a;", "float weight = colour.a;"))
cast.write_text(cast.read_text().replace("src[i] / 255.0f", "src[i] * (1.0f / 255.0f)"))
p.write_text(p.read_text().replace(
    "        const float x = exp(src[k]);\n        sum += x;\n        dst[k] = x;\n",
    "        sum += exp(src[k]);\n",
).replace("dst[k] = dst[k] / all;", "dst[k] = exp(src[k]) / all;"))
PY
{ printf 'Each result is written once now.\n\n'; git_ -C "$NORM" diff; } > "$WORK/norm.patch"
git_ -C "$NORM" checkout -q .
env STUB_AGENT_PATCH="$WORK/norm.patch" "${SERVE[@]}" "$NORM" --no-open --port 0 --api-port 0 --preset fast >"$NORM_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$NORM_LOG" && break
  kill -0 "${PIDS[5]}" 2>/dev/null || { cat "$NORM_LOG"; echo "the service of the kernel project exited early" >&2; exit 1; }
  sleep 1
done
NORM_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$NORM_LOG" | grep -o '[0-9]*$' | head -1)"
NORM_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$NORM_LOG" | head -1 | cut -d= -f2)"

# What the app process would answer for checkouts, changes and hosts.
python3 - "$REPO" "$TREE" "$WORK/mock-extra.js" <<'PY'
import json, subprocess, sys
repo, tree, out = sys.argv[1:]
git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout
head = git("-C", repo, "rev-parse", "HEAD").strip()
base = git("-C", tree, "merge-base", "HEAD", head).strip()
patch = git("-C", tree, "diff", "-U0", "--no-renames", base, "--", ".")
files = git("-C", tree, "diff", "--name-only", base).split()
row = lambda key, branch, kind, **more: {"key": key, "host": more.get("host", "This Mac"), "alias": more.get("alias"),
    "path": key.split(":", 1)[-1], "branch": branch, "head": head[:12], "kind": kind, "task": None,
    "dirty": more.get("dirty", 0), "clone": more.get("clone", repo), "error": more.get("error")}
checkouts = {repo: [
    row(repo, "main", "source"),
    row(tree, "feat/tax", "worktree", dirty=1),
    row("build-box:/srv/shop", "main", "clone", host="build-box", alias="build-box", clone="build-box:/srv/shop"),
]}
changes = {
    tree: {"need_fetch": False, "merge_base": base, "patch": patch, "truncated": False, "files": files, "moved": []},
    "build-box:/srv/shop": {"need_fetch": True, "merge_base": "", "patch": "", "truncated": False, "files": [], "moved": []},
}
hosts = [{"alias": "build-box", "added": True, "codenib_command": None, "probed": True, "reachable": True,
          "error": None, "version": "codenib 0.2.7", "git": True, "herdr": True,
          "agents": [{"id": "claude-code", "installed": True, "signed_in": True, "detail": None}]}]
# Three that do not have the project: one ready, one not in use yet and bare,
# and one that does not answer.
hosts += [
    {**hosts[0], "alias": "gpu-01"},
    {**hosts[0], "alias": "lab-with-a-long-name-in-the-basement", "added": False, "version": None,
     "agents": [{"id": "claude-code", "installed": True, "signed_in": False, "detail": None}]},
    {**hosts[0], "alias": "nas", "reachable": False, "version": None, "git": False, "agents": [],
     "error": "nas did not answer. Is it on, and on this network?"},
]
with open(out, "w") as handle:
    handle.write(f"window.__MOCK_CHECKOUTS__ = {json.dumps(checkouts)};\n")
    handle.write(f"window.__MOCK_CHANGES__ = {json.dumps(changes)};\n")
    handle.write(f"window.__MOCK_HOSTS__ = {json.dumps(hosts)};\n")
    home = "/home/dev"
    folders = {"home": home, "git": [f"{home}/code/shop", f"{home}/code/receipts"],
               "folders": [f"{home}/{p}" for p in ("code", "code/shop", "code/receipts", "code/notes",
                                                    "Downloads", ".config", "srv")]}
    handle.write(f"window.__MOCK_FOLDERS__ = {json.dumps(folders)};\n")
PY

printf 'window.__MOCK_HOME__ = {"path": "%s", "port": %s, "session": "%s"};\n' "$OWN" "$OWN_API" "$OWN_KEY" >> "$WORK/mock-extra.js"

printf 'window.__MOCK_SERVICES__ = {"%s": {"port": %s, "session": "%s", "no_git": true}};\n' "$NOTES" "$NOTES_API" "$NOTES_KEY" >> "$WORK/mock-extra.js"
printf 'window.__MOCK_SERVICES__["gpu-01:/home/dev/CodeNib/example/shop"] = {"port": %s, "session": "%s"};\n' "$FAR_API" "$FAR_KEY" >> "$WORK/mock-extra.js"
printf 'window.__MOCK_SERVICES__["/Users/me/CodeNib/notes-app"] = {"port": %s, "session": "%s"};\n' "$FRESH_API" "$FRESH_KEY" >> "$WORK/mock-extra.js"
printf 'window.__MOCK_PARTS__ = {"%s": "%s"};\n' "$REPO/docs" "$REPO" >> "$WORK/mock-extra.js"

PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
(cd "$APP_DIR" && PREVIEW_NO_GIT="$NOTES" exec python3 tools/preview.py "$PORT") >"$WORK/preview.log" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 30); do curl -fs -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.5; done

# What a project's first page lists under the box: a part of its own, with its
# words on the line of what is written in the box and its marks under the ›.
export BELOW='((q, left) => {
  const words = left(q(".start textarea")), lists = [...document.querySelectorAll(".start-tasks section")];
  const text = (e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); };
  return lists.length > 0 && text(lists[0].querySelector("h2")).top - q(".where-bar").getBoundingClientRect().bottom >= 24
    && lists.every((l) => [...l.querySelectorAll("h2, .start-row-title, .start-more")].every((e) => Math.abs(text(e).left - words) < 1)
      && [...l.querySelectorAll(".status-mark")].every((m) => Math.abs(left(m) - left(q(".nt-box"))) < 1));
})((s) => document.querySelector(s), (e) => e.getBoundingClientRect().left)'
# Through a file: the bash of macOS (3.2) misreads quotes inside "$(... <<PY)".
python3 - "$REPO" "$TREE" "$NOTES" > "$WORK/steps.json" <<'PY'
import json, os, sys, time
from datetime import datetime, timezone
repo, tree, notes = sys.argv[1:]
code = "(document.querySelector('.file-editor .cm-content')?.textContent || '')"
# Where words stand and how they are set, kept to compare after a step: the
# first line's top and left inside its padding, its size and weight.
words = ("((e) => { const r = e.getBoundingClientRect(), c = getComputedStyle(e), l = parseFloat(c.lineHeight);"
         " return [r.left + parseFloat(c.paddingLeft), r.top + parseFloat(c.paddingTop) + l / 2,"
         " parseFloat(c.fontSize), +c.fontWeight]; })(document.querySelector('%s'))")
def place(name, at):
    # From its top: beside a file a thread ends sooner, without the places that
    # use what it changed, so one at its very end cannot stand where it stood.
    # The page hears of it before the step goes on, as it does of a person's
    # wheel: what the step clicks opened from where the thread stood before.
    return (f"for (const l of document.querySelectorAll('.tv-events')) {{ l.dispatchEvent(new WheelEvent('wheel', {{ deltaY: -60, bubbles: true }}));"
            f" l.scrollTop = 0; l.dispatchEvent(new Event('scroll')); }} window.__{name} = {words % at}")
def still(name, at):
    return f"((now) => {{ window.__now = now; return now.every((x, i) => Math.abs(x - window.__{name}[i]) < 1); }})({words % at})"
# A conversation stands at its end, where what comes next is followed.
at_end = "((l) => l.scrollHeight - l.scrollTop - l.clientHeight)(document.querySelector('.tv-events')) < 2"
def fork(name):
    """A thread's menu, and its entry that forks it."""
    entry = "[role=menuitem] >> text=Fork into a new thread"
    return [
        {"name": f"{name}-more", "click": "[aria-label=\"More for this thread\"]", "wait": entry, "timeout": 30000, "settle": 200},
        {"name": f"{name}-fork", "click": entry, "wait": ".new-task .wb-pick", "settle": 300},
    ]

# The tools of a bar stand in one row: keys of 24px with 4px between, and the
# last ends where the text of the column under it does.
bar = ("[...document.querySelectorAll('.toolbar-tools, .file-tools')].every((b) => {"
       " const all = [...b.querySelectorAll('button:not(.seg *)')].map((x) => x.getBoundingClientRect()).filter((r) => r.width);"
       " const end = b.closest('.toolbar, .file-tabs').getBoundingClientRect().right;"
       " return all.every((r, i) => Math.abs(r.height - 24) < 1 && Math.abs((all[i + 1]?.left ?? end - 11) - r.right - 4) < 1); })")
# A page in a small window has the docs and files put away; its button brings
# them back, in the sidebar's place.
# The docs and files stand beside the code: neither covers the other.
apart = "((side, main) => side.left >= main.right - 1 && main.width > 300)(document.querySelector('.context-pane').getBoundingClientRect(), document.querySelector('.file-editor').getBoundingClientRect())"
follows = ("window.__drag.every((d, i, all) => Math.abs(d.end - d.edge) < 6"
           " && (!i || d.end < all[i - 1].end && d.words < all[i - 1].words + 1))"
           # Its left margin is small, and no drag touches it.
           " && window.__drag.every((d) => d.start === window.__drag[0].start && d.start - document.querySelector('.window-main').getBoundingClientRect().left < 30)")
row = ("((r) => r('.tp-events').right <= r('.tv-file-pane').left + 1 && r('.tv-file-pane').right <= r('.tv-side').left + 1)"
       "((q) => document.querySelector(q).getBoundingClientRect())")
around = "document.querySelector('.context-pane') || document.querySelector('[aria-label=\"Show the docs and files\"]').click()"
# And the sidebar comes back when they are put away.
aside = "document.querySelector('.app-sidebar') || document.querySelector('[aria-label=\"Hide the docs and files\"]').click()"
# One edge: the words of a page begin 48px in from the main column, whichever
# page it is, and the 24px before them are kept for marks.
def edge(*places):
    return ("((m) => " + json.dumps(list(places)) + ".every((q) => ((e) => !!e && Math.abs("
            "e.getBoundingClientRect().left + parseFloat(getComputedStyle(e).paddingLeft) - m - 48) <= 1)"
            "(document.querySelector(q))))(document.querySelector('.window-main').getBoundingClientRect().left)")
# What to do with what a page shows stands in its bar.
def keys(*names):
    return ("[...document.querySelectorAll('.toolbar .tv-actions button')].map((b) => b.textContent.trim()).join(' | ') === "
            + json.dumps(" | ".join(names)))
# Two columns of one width, side by side.
# The passage as it is and as it was written anew: beside each other where a
# line of each has room, and one under the other beside a conversation.
pair = lambda how: f"((a, b) => Math.abs(a.width - b.width) <= 1 && {how})(...[...document.querySelectorAll('.revision-pair > section')].map((e) => e.getBoundingClientRect()))"
beside, under = pair("a.top === b.top && b.left > a.right"), pair("a.left === b.left && b.top > a.bottom")
# What a colour of the sheet is on the page, to hold another against.
def coloured(at, token):
    return ("((e, probe) => { probe.style.color = 'var(" + token + ")'; document.body.append(probe); const want = getComputedStyle(probe).color; probe.remove();"
            " return !!e && getComputedStyle(e).color === want; })(document.querySelector(" + json.dumps(at) + "), document.createElement('i'))")
def opened(view, answers=None):
    """The page of *view*, with *answers* in place of the service's."""
    stored = "" if answers is None else f"localStorage.setItem('codenib.mock-answers', {json.dumps(json.dumps(answers))}); "
    return stored + f"localStorage.setItem('codenib.last-view', {json.dumps(json.dumps({'repo': repo, **view}))}); location.reload()"
# What no stand-in agent makes: changes proposed to the docs from a thread and
# from a comment, and edits of the person's own that are not committed.
now = time.time()
ago = lambda hours: datetime.fromtimestamp(now - hours * 3600, timezone.utc).isoformat().replace("+00:00", "Z")
thread = {"key": "claude-code:s1", "source": "claude-code", "id": "s1", "title": "Make the discount apply once", "started": ago(5), "updated": ago(2), "requests": 6}
diff = lambda path, *lines: f"--- a/{path}\n+++ b/{path}\n" + "\n".join(lines) + "\n"
update = lambda id, status, **more: {"id": id, "thread": thread, "agent": "claude", "status": status, "created": now - 7200, "edits": [], "dropped": [], **more}
gone = {"kind": "symbol", "text": "pricing.total_of", "reason": "pricing.py has no total_of; total is close", "doc_line": 4}
made = {
    "GET .*/doc-updates$": {"watching": True, "threads": [], "proposals": [
        update("p1", "needs_review", summary="Two things this thread learned are not in the docs.", edits=[
            {"path": "docs/pricing.md", "kind": "gotcha", "why": "The total was a cent off until the rounding moved out of the loop.",
             "evidence": "Rounding each price first is what made the basket of three wrong.", "unverified": ["round_total"],
             "recurs": [{"key": "codex:a", "agent": "codex", "started": ago(90), "title": "Why is the total off by one cent?"}],
             "diff": diff("docs/pricing.md", "@@ -3,2 +3,3 @@", " # Pricing", "-`total` adds the prices up.", "+`total` adds the prices up and rounds once, at the end.", "+Round inside the loop and a basket of three is a cent off.")},
            {"path": "AGENTS.md", "kind": "convention", "why": "Two sessions looked for how the tests are run.", "evidence": "", "creates": True,
             "diff": diff("AGENTS.md", "@@ -0,0 +1,2 @@", "+# Notes for agents", "+- Run `pytest -q` from the repository's root.")}],
            dropped=[{"path": "docs/pricing.md", "kind": "decision", "why": "Codes are read in capitals", "reason": "already said there"}],
            hit_again=["l:p0:0"], hits=[{"id": "l:p0:0", "evidence": "It added 0.1 to a price again."}]),
        update("f1", "needs_review", summary="The function was renamed.", broken=[gone], still_broken=[gone],
               thread={**thread, "source": "docs", "title": "Pricing", "updated": ago(1), "requests": 0},
               edits=[{"path": "docs/pricing.md", "kind": "gotcha", "why": "It says total_of, which is total now.", "evidence": "",
                       "diff": diff("docs/pricing.md", "@@ -4,1 +4,1 @@", "-`total_of` adds the prices up.", "+`total` adds the prices up.")}]),
        update("p2", "working"), update("p3", "failed", error="The agent stopped before it answered.")],
        "lessons": [{"id": "l:p0:0", "proposal": "p0", "index": 0, "path": "AGENTS.md", "kind": "convention", "why": "Prices are whole cents",
                     "written": now - 90000, "seen_before": 0, "threads": 2, "hit_again": [], "in_docs": True}]},
    "GET .*/revisions$": {"revisions": [
        {"id": "r1", "page": "doc--docs-pricing", "page_title": "Pricing", "quote": "total adds the prices up", "comment": "Say where the rounding happens.",
         "agent": "claude", "original": "`total` adds the prices up.", "replacement": "`total` adds the prices up, and rounds once at the end.",
         "summary": "It now says where the rounding happens.", "status": "needs_review", "created": now - 2600}]},
    "GET .*/uncommitted/docs": {"docs": [
        {"id": "doc--docs-pricing", "path": "docs/pricing.md", "title": "Pricing", "files": ["shop/pricing.py"], "sections": ["Totals"]},
        {"id": "doc--readme", "path": "README.md", "title": "Shop", "files": ["shop/pricing.py"], "broken": [{"text": "total_of", "line": 12, "reason": "says total_of, which is gone"}]}]},
    "GET .*/uncommitted": {
        "branch": "fix-total", "against": "origin/main", "ahead": 2, "commits": [{"sha": "9be8ade7", "subject": "fix: round the total once"}],
        "files": [{"path": "shop/pricing.py", "kind": "modified"}, {"path": "shop/basket.py", "kind": "new"}, {"path": "docs/pricing.md", "kind": "modified"}, {"path": "shop/old_prices.py", "kind": "deleted"}],
        "added": 5, "deleted": 2, "truncated": False, "hunks": [
            {"id": "h1", "path": "shop/pricing.py", "header": "@@ -5,2 +5,3 @@ PRICES", "added": 2, "deleted": 1, "lines": [" def total(names):", "-    return sum(PRICES[name] for name in names)", "+    prices = [PRICES[name] for name in names]", "+    return round(sum(prices), 2)"]},
            {"id": "h2", "path": "shop/basket.py", "header": "@@ -0,0 +1,2 @@", "added": 2, "deleted": 0, "lines": ["+from shop.pricing import total", "+BASKET = []"]},
            {"id": "h3", "path": "docs/pricing.md", "header": "@@ -3,1 +3,1 @@", "added": 1, "deleted": 1, "lines": ["-`total_of` adds the prices up.", "+`total` adds the prices up."]}]},
}
# One height: every bar and head is as high as the title bar.
bars = ("[...document.querySelectorAll('.toolbar, .sb-foot, .task-view > .tv-head, .file-tabs, .rv-file > .hunk-head')]"
        ".every((b) => Math.abs(b.getBoundingClientRect().height - 36) <= 1)")
# One row: what is listed is 28px a row, in the sidebar, in a menu and in the palette.
listed = ("[...document.querySelectorAll('.sb-task, [cmdk-item], [role=menuitem]')].filter((r) => r.getBoundingClientRect().height)"
        ".every((r) => Math.abs(r.getBoundingClientRect().height - 28) <= 1)")
# One key: an icon alone on a key is 24px square, whichever part made the key.
square = ("[...document.querySelectorAll('.icon-tool, .ag-send, [data-size=\"icon-xs\"]')].filter((k) => k.getBoundingClientRect().width)"
        ".every((k) => ((b) => Math.abs(b.width - 24) <= 1 && Math.abs(b.height - 24) <= 1)(k.getBoundingClientRect()))")
# One corner: a key has corners of 4px, whichever part made it, and a tag has a
# mark's corners.
cornered = ("[...document.querySelectorAll('.icon-tool, .ag-send, [data-slot=\"button\"], .seg-option, .file-tab-x')]"
            ".filter((k) => ((b) => b.width && b.height <= 24.5)(k.getBoundingClientRect()))"
            ".every((k) => getComputedStyle(k).borderTopLeftRadius === '4px')"
            " && [...document.querySelectorAll('.co-tag, .co-host')].every((t) => parseFloat(getComputedStyle(t).borderTopLeftRadius) <= 3)")
# A kernel's sheet stands on the page's edge: its head, the numbers of its
# rows and what it found begin where the conversation's words do. A row is a
# row of a list, its mark stands in the 24px before the words, and what was
# measured is in mono. It began 24px before the edge, with rows of 30px.
sheet = (f"{edge('.vs-head', '.vs-row:nth-child(2) .vs-id', '.vs-why')}"
         " && [...document.querySelectorAll('.vs-pick:not(:has(.vs-there))')].every((r) => Math.abs(r.getBoundingClientRect().height - 28) <= 1)"
         " && ((m) => [...document.querySelectorAll('.vs-pick > .status-mark, .vs-idle')]"
         ".every((k) => ((b) => b.left - m >= 24 && b.right - m <= 40)(k.getBoundingClientRect())))(document.querySelector('.window-main').getBoundingClientRect().left)"
         " && [...document.querySelectorAll('.vs-input, .vs-ms, .vs-saved')].every((e) => /Mono/.test(getComputedStyle(e).fontFamily))")
# The bar, the page and the pane beside it lie on one surface, and the sidebar
# with its foot on one that is lighter. A sidebar as dark as the page, or
# darker, was a field of black down the left of the window.
ground = ("((e) => { for (; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor;"
          " if (c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') return c; } return ''; })")
face = ("((of, light) => { const on = (...qs) => [...new Set(qs.map((q) => document.querySelector(q)).filter(Boolean).map(of))];"
        " const page = on('.toolbar', '.window-main', '.context-pane'); const side = on('.app-sidebar', '.sb-foot');"
        " return page.length === 1 && side.length === 1 && light(side[0]) > light(page[0]); })"
        f"({ground}, (c) => c.match(/[0-9.]+/g).slice(0, 3).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0))")
print(json.dumps([
    {"name": "1-source", "local": {"kind": "files", "repo": repo, "page": "", "file": "shop/pricing.py"}, "reload": True,
     "wait": ".file-editor .cm-line", "timeout": 90000, "settle": 1500,
     "expect": f"{code}.includes('HALF') && !{code}.includes('TENOFF')"},
    # The path is one button, with the symbol the cursor is in at its end. It
    # opens the symbols of the file; moving through them shows each
    # in the code behind, and Esc leaves the file as it was.
    {"name": "1a-outline", "click": ".crumb-pick >> text=pricing.py", "wait": ".outline-row", "settle": 400,
     "expect": "[...document.querySelectorAll('.outline-label')].map((x) => x.textContent).join() === 'def price_of,def discount'"},
    {"name": "1a-peek", "press": "ArrowDown", "settle": 300,
     "expect": "document.querySelector('.outline-row[data-selected=true] .outline-name').textContent === 'discount'"
               " && document.querySelector('.cm-activeLine').textContent.includes('def discount')"},
    {"name": "1a-back", "press": "Escape", "settle": 400,
     "expect": "!document.querySelector('.outline-row') && document.querySelector('.cm-activeLine').textContent.includes('Prices and')"},
    # A file opens to edit: typing marks it unsaved, and leaving it keeps that.
    # Its symbols are part of the same button.
    {"name": "1a-line", "click": ".cm-line >> text=def discount", "wait": ".crumb-symbol", "settle": 200},
    {"name": "1a-symbol", "click": ".crumb-symbol", "wait": ".outline-row", "settle": 300},
    {"name": "1a-symbol-back", "press": "Escape", "settle": 300, "expect": "!document.querySelector('.outline-row')"},
    {"name": "1b-type", "run": "document.querySelector('.cm-content').focus()", "type": "# typed ", "wait": ".icon-tool.is-unsaved",
     "settle": 1000, "expect": f"{code}.includes('# typed')"},
    {"name": "1b-leave", "click": ".rt-file >> text=README.md", "wait": ".article", "settle": 600,
     "expect": "document.querySelector('.file-tab.is-on').textContent === 'README.md' && !!document.querySelector('.file-tab-x')"},
    {"name": "1b-return", "press": "Meta+[", "wait": ".icon-tool.is-unsaved", "settle": 600, "expect": f"{code}.includes('# typed')"},
    {"name": "1b-undo", "run": "Object.keys(localStorage).filter((k) => k.startsWith('codenib.draft')).forEach((k) => localStorage.removeItem(k))",
     "settle": 200},
    {"name": "1c-blame", "wait": ".cm-blame", "timeout": 20000, "settle": 300,
     # Nothing beside the numbers but the fold arrows, whoever wrote the file.
     "expect": "document.querySelectorAll('.cm-gutter').length === 2"},
    # Who wrote each line, in a column when asked for; and how code is shown.
    {"name": "1c1-column", "press": "Meta+Shift+B", "wait": ".cm-who-row > span", "settle": 300,
     "expect": "!document.querySelector('.cm-blame') && document.querySelector('.cm-who').getBoundingClientRect().left <= document.querySelector('.cm-lineNumbers').getBoundingClientRect().left"},
    {"name": "1c2-menu", "click": "[aria-label='More for this file']", "wait": "[role=menuitem] >> text=Hide blame column", "settle": 200,
     "expect": "document.querySelectorAll('[role=menuitem]').length === 6 && !!document.querySelector('.file-tabs .file-tools') && !document.querySelector('.toolbar [aria-label=\"Who wrote each line\"]')"},
    {"name": "1c3-off", "click": "[role=menuitem] >> text=Hide blame column", "settle": 300, "expect": "!document.querySelector('.cm-who')"},
    {"name": "1c4-plain", "press": "Meta+;", "settle": 200, "expect": "!document.querySelector('.cm-lineNumbers')"},
    {"name": "1c5-numbers", "press": "Meta+;", "settle": 200, "expect": "!!document.querySelector('.cm-lineNumbers')"},
    {"name": "1c6-wrap", "press": "Alt+z", "settle": 200, "expect": "!!document.querySelector('.cm-lineWrapping')"},
    {"name": "1c7-long", "press": "Alt+z", "settle": 200, "expect": "!document.querySelector('.cm-lineWrapping')"},
    # The same from the file's own tools: find, and who wrote each line. Find
    # is one line under the tabs, as wide as the code: one field, which of how
    # many, the one before, the one after, and away. CodeMirror's panel had a
    # field to replace with and eight more parts, on two rows.
    {"name": "1c8-find", "click": "[aria-label='Find in this file']", "wait": ".fe-find input", "settle": 200,
     "expect": "((f, at, tabs, code) => document.activeElement === f.querySelector('input') && at.height === 36"
               " && Math.abs(at.top - tabs.bottom) < 1 && at.left === code.left && at.right === code.right"
               " && f.querySelectorAll('input').length === 1 && f.querySelectorAll('button').length === 3"
               " && f.parentElement.children.length === 1 && !/replace/i.test(f.outerHTML)"
               ")(document.querySelector('.fe-find'), document.querySelector('.fe-find').getBoundingClientRect(),"
               " document.querySelector('.file-tabs').getBoundingClientRect(), document.querySelector('.file-editor').getBoundingClientRect())"},
    # The first one shows as the words are typed, and the keys beside a
    # selection stay away from what find has selected.
    {"name": "1c8a-typed", "type": "discount", "settle": 200,
     "expect": "/^[123] of 3$/.test(document.querySelector('.fe-find .find-count').textContent)"
               " && document.querySelectorAll('.cm-searchMatch').length === 3 && !document.querySelector('.fe-ask')"},
    {"name": "1c8b-next", "run": "window.__found = Number(document.querySelector('.fe-find .find-count').textContent.split(' ')[0])",
     "press": "Enter", "settle": 100,
     "expect": "document.querySelector('.fe-find .find-count').textContent === `${(window.__found % 3) + 1} of 3`"},
    {"name": "1c8c-none", "type": "zz", "settle": 100,
     "expect": "document.querySelector('.fe-find .find-count').textContent === 'No results'"
               " && document.querySelector(\".fe-find [aria-label='Next match']\").disabled"},
    # A word still being composed, as pinyin on its way to a Chinese word, is
    # not looked for letter by letter, and the Enter that ends it is not a
    # step: WebKit sends that Enter after the composing, with key code 229.
    {"name": "1c8d-composing",
     "run": "((f, as) => { f.dispatchEvent(new CompositionEvent('compositionstart')); f.value = 'disc';"
            " f.dispatchEvent(as(new InputEvent('input', { bubbles: true }), 'isComposing', true));"
            " })(document.querySelector('.fe-find input'), (e, k, v) => Object.defineProperty(e, k, { get: () => v }))",
     "settle": 100,
     "expect": "document.querySelector('.fe-find .find-count').textContent === 'No results'"},
    {"name": "1c8e-composed",
     "run": "((f, as) => { f.value = 'discount';"
            " f.dispatchEvent(as(new InputEvent('input', { bubbles: true }), 'isComposing', true));"
            " f.dispatchEvent(new CompositionEvent('compositionend', { data: 'discount' }));"
            " window.__found = document.querySelector('.fe-find .find-count').textContent;"
            " f.dispatchEvent(as(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }), 'keyCode', 229));"
            " })(document.querySelector('.fe-find input'), (e, k, v) => Object.defineProperty(e, k, { get: () => v }))",
     "settle": 100,
     "expect": "/^[123] of 3$/.test(window.__found) && document.querySelector('.fe-find .find-count').textContent === window.__found"},
    {"name": "1c9-found", "press": "Escape", "settle": 200,
     "expect": "!document.querySelector('.fe-find') && !!document.activeElement.closest('.cm-content')"},
    # Replacing is asked for, from the file's menu or with ⌥⌘F: a second line
    # under the first, with the caret in the first. Tab goes between the two.
    {"name": "1c9a-menu", "click": "[aria-label='More for this file']", "wait": "[role=menuitem] >> text=Replace", "settle": 200},
    {"name": "1c9b-replace", "click": "[role=menuitem] >> text=Replace", "wait": ".fe-replace input", "settle": 300,
     "expect": "((a, b) => document.activeElement === document.querySelector('.fe-find input') && b.height === 36"
               " && Math.abs(b.top - a.bottom) < 1 && b.left === a.left && b.right === a.right"
               " && document.querySelectorAll('.fe-finds input').length === 2 && document.querySelectorAll('.fe-replace button').length === 2"
               ")(document.querySelector('.fe-find').getBoundingClientRect(), document.querySelector('.fe-replace').getBoundingClientRect())"},
    {"name": "1c9c-words", "type": "pear", "settle": 100,
     "expect": "document.querySelector('.fe-find .find-count').textContent === '1 of 1'"},
    {"name": "1c9d-tab", "press": "Tab", "settle": 100,
     "expect": "document.activeElement === document.querySelector('.fe-replace input')"},
    {"name": "1c9e-with", "type": "plum", "settle": 100,
     "expect": "[...document.querySelectorAll('.fe-replace button')].every((k) => !k.disabled)"},
    # Enter replaces the one find is on; ⌘↩ all of them, here put back as they were.
    # The keys beside a selection stay away from what replacing selects, too.
    {"name": "1c9f-one", "press": "Enter", "settle": 200,
     "expect": f"{code}.includes('\"plum\"') && !{code}.includes('\"pear\"')"
               " && document.querySelector('.fe-find .find-count').textContent === 'No results'"
               " && !document.querySelector('.fe-ask')"},
    {"name": "1c9g-back", "run": "((f) => (f.focus(), f.select()))(document.querySelector('.fe-find input'))", "type": "plum", "settle": 100},
    {"name": "1c9h-with", "run": "((f) => (f.focus(), f.select()))(document.querySelector('.fe-replace input'))", "type": "pear", "settle": 100},
    {"name": "1c9i-all", "press": "Meta+Enter", "settle": 200,
     "expect": f"{code}.includes('\"pear\"') && !{code}.includes('\"plum\"')"},
    # A long file is looked through once the typing pauses. While such a look
    # waits, a change that is not typed into the code can leave the file
    # short: all of them replaced, as here, or an agent writing the file. The
    # look still comes after that change. It came inside it, which the editor
    # does not allow, and the editor then took the find line away for good.
    # Here 75,000 lines of three dots are pasted at the file's end, and each
    # is replaced by an ellipsis while a look waits. An ellipsis is found as
    # three dots, so the look has one to go to. Both changes are taken back.
    {"name": "1c9i2-end", "run": "document.querySelector('.file-editor .cm-content').focus()",
     "press": "ControlOrMeta+End", "settle": 100},
    {"name": "1c9i3-long",
     "run": "((find, code, pasted) => { find.value = '...'; find.dispatchEvent(new InputEvent('input', { bubbles: true }));"
            " pasted.setData('text/plain', '...\\n'.repeat(75000));"
            " code.dispatchEvent(new ClipboardEvent('paste', { clipboardData: pasted, bubbles: true, cancelable: true }));"
            " })(document.querySelector('.fe-find input'), document.querySelector('.file-editor .cm-content'), new DataTransfer())",
     "settle": 1200,
     "expect": "document.querySelector('.fe-find .find-count').textContent === '2000+ found'"},
    {"name": "1c9i4-short",
     "run": "((find, put) => { find.dispatchEvent(new InputEvent('input', { bubbles: true }));"
            " put.value = '\u2026'; put.dispatchEvent(new InputEvent('input', { bubbles: true }));"
            " put.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, bubbles: true, cancelable: true }));"
            " })(document.querySelector('.fe-find input'), document.querySelector('.fe-replace input'))",
     "settle": 1200,
     "expect": "document.querySelector('.fe-find .find-count')?.textContent === '1 of 2000+'"
               " && document.querySelectorAll('.fe-finds .find-bar').length === 2"},
    {"name": "1c9i5-back", "run": "document.querySelector('.file-editor .cm-content').focus()",
     "press": "ControlOrMeta+z", "settle": 1200,
     "expect": "/2000\\+/.test(document.querySelector('.fe-find .find-count')?.textContent)"},
    {"name": "1c9i6-as-it-was", "press": "ControlOrMeta+z", "settle": 600,
     "expect": f"{code}.includes('\"pear\"') && !{code}.includes('...') && !document.querySelector('.fe-ask')"
               " && document.querySelector('.fe-find .find-count')?.textContent === 'No results'"},
    # Both lines go together, and find comes back as one. The draft the two
    # changes left is taken away again, as after the words typed above.
    {"name": "1c9j-closed", "run": "document.querySelector('.fe-replace input')?.focus()",
     "press": "Escape", "settle": 900, "expect": "!document.querySelector('.fe-finds')"},
    {"name": "1c9k-alone", "run": "Object.keys(localStorage).filter((k) => k.startsWith('codenib.draft')).forEach((k) => localStorage.removeItem(k))",
     "click": "[aria-label='Find in this file']", "wait": ".fe-find input", "settle": 200,
     "expect": "document.querySelectorAll('.fe-finds .find-bar').length === 1"},
    {"name": "1c9l-away", "press": "Escape", "settle": 200, "expect": "!document.querySelector('.fe-finds')"},
    {"name": "1c10-who", "click": "[aria-label='Who wrote each line']", "wait": ".cm-who-row > span", "settle": 200,
     "expect": "document.querySelector(\"[aria-label='Who wrote each line']\").getAttribute('aria-pressed') === 'true'"},
    {"name": "1c11-off", "click": "[aria-label='Who wrote each line']", "settle": 200, "expect": "!document.querySelector('.cm-who')"},
    # Why some lines are there: what they were written for, what uses them and
    # which docs describe them, from the keyboard or beside a selection.
    {"name": "1c12-why", "run": "((l) => { const r = l.getBoundingClientRect(); window.__line = r.top; })([...document.querySelectorAll('.cm-line')].find((x) => x.textContent.includes('def discount')))",
     "click": ".cm-line >> text=def discount", "settle": 100},
    {"name": "1c13-open", "press": "Meta+y", "wait": ".origin section", "settle": 300,
     "expect": "((o) => /init/.test(o.textContent) && /Used in 1 place/.test(o.textContent) && /total = discount/.test(o.textContent)"
               " && /pricing.md › Pricing/.test(o.textContent) && o.getBoundingClientRect().top > window.__line && o.scrollWidth <= o.clientWidth)(document.querySelector('.origin'))"},
    {"name": "1c13a-talked", "wait": ".origin >> text=Talked about in", "timeout": 20000, "settle": 200,
     "expect": "/fifty percent off/.test(document.querySelector('.origin section:last-child').textContent)"},
    {"name": "1c14-close", "press": "Escape", "settle": 200,
     "expect": "!document.querySelector('.origin') && document.activeElement.matches('.cm-content')"},
    {"name": "1c15-select", "press": "Shift+ArrowDown", "wait": ".fe-ask >> text=Why", "settle": 200},
    {"name": "1c16-why", "click": ".fe-ask >> text=Why", "wait": ".origin .origin-row code", "settle": 200, "expect": "!document.querySelector('.fe-ask')"},
    {"name": "1c17-use", "click": ".origin-row code", "wait": ".cm-line >> text=def checkout", "settle": 400, "expect": "!document.querySelector('.origin')"},
    {"name": "1c18-back", "press": "Meta+[", "wait": ".cm-line >> text=def discount", "settle": 400},
    # Asking opens the agent beside the code, never the search.
    {"name": "1d-ask", "press": "Meta+l", "wait": ".agent-panel textarea", "settle": 500,
     "expect": "document.activeElement.closest('.agent-panel') && !document.querySelector('[cmdk-input]')"
               " && document.querySelector('.ag-chip').textContent.includes('pricing.py')"
               # The arrow stands on the line that is typed on, not under it.
               " && Math.abs(document.querySelector('.ag-box textarea').getBoundingClientRect().bottom"
               " - document.querySelector('.ag-box .ag-send').getBoundingClientRect().bottom) < 4"},
    {"name": "1d-close", "press": "Meta+l", "settle": 300, "expect": "!document.querySelector('.agent-panel')"},
    # Each side pane closes on its own.
    {"name": "1e-task-pane", "press": "Meta+Alt+Backslash", "wait": ".agent-panel .ag-head", "settle": 300,
     "expect": "!document.activeElement.closest('.agent-panel')"},
    {"name": "1f-sidebar", "press": "Meta+Backslash", "settle": 300,
     "expect": "!document.querySelector('.app-sidebar') && !!document.querySelector('.agent-panel') && !!document.querySelector('.cm-content')"},
    {"name": "1g-sidebar-back", "press": "Meta+Backslash", "wait": ".app-sidebar", "settle": 300,
     "expect": "!!document.querySelector('.agent-panel')"},
    {"name": "1h-task-pane-off", "click": '[aria-label="Hide the task"]', "settle": 300,
     "expect": "!document.querySelector('.agent-panel')"},
    {"name": "2-worktree", "local": {"kind": "files", "repo": repo, "page": "", "file": "shop/pricing.py"}, "reload": True,
     "wait": '.co-row[data-kind="worktree"]', "settle": 500},
    {"name": "2a-worktree-code", "click": '.co-row[data-kind="worktree"]', "wait": '[aria-label="More for this file"]', "settle": 1500,
     "expect": f"{code}.includes('TENOFF')"},
    {"name": "2a-worktree-more", "click": '[aria-label="More for this file"]', "wait": "[role=menuitem]", "settle": 200},
    {"name": "2a-worktree-about", "click": "[role=menuitem] >> text=About this worktree", "wait": ".checkout-banner .cb-chip", "settle": 400},
    {"name": "2b-worktree-sessions", "wait": ".cb-sessions summary", "timeout": 60000, "settle": 200},
    {"name": "2c-sessions-open", "click": ".cb-sessions summary", "wait": ".cb-session", "settle": 500},
    {"name": "2d-session", "click": ".cb-session", "wait": ".hist-conv .hist-turn", "settle": 600},
    {"name": "2e-close", "press": "Escape", "settle": 300},
    {"name": "3-doc-page", "local": {"kind": "page", "repo": repo, "page": "doc--docs-pricing"}, "reload": True,
     "wait": ".doc-health", "settle": 1000,
     # Its words keep a column wide enough to read, and begin at the page's edge.
     "expect": "document.querySelector('.dh-what').getBoundingClientRect().width > 180"
               f" && {edge('.article h1', '.doc-health h2', '.dh-what')} && {bars} && {cornered} && {face}"},
    # A document has the tools a code file has; those about lines show them.
    {"name": "3-0-tools", "wait": ".file-tabs [aria-label='Who wrote each line']", "settle": 100,
     "expect": "['Edit the source', 'Find in this file', 'Comment on lines', 'More for this file'].every((x) => document.querySelector(`.file-tabs [aria-label='${x}']`)) && !document.querySelector('.toolbar [aria-label=\\'Find in this file\\']') && " + bar},
    # Find is a line of the page under its tabs, and lies over nothing: it was
    # a box over the file's tools and the head of the files beside the page.
    {"name": "3-0-find", "click": "[aria-label='Find in this file']", "wait": ".find-bar input", "settle": 100,
     "expect": "((f, tabs, pane) => document.activeElement === document.querySelector('.find-bar input') && f.height === 36"
               " && Math.abs(f.top - tabs.bottom) < 1 && f.left === tabs.left && f.right === tabs.right && pane.left >= f.right"
               ")(document.querySelector('.find-bar').getBoundingClientRect(), document.querySelector('.file-tabs').getBoundingClientRect(),"
               " document.querySelector('.context-pane').getBoundingClientRect())"},
    {"name": "3-0-found", "press": "Escape", "settle": 100, "expect": "!document.querySelector('.find-bar')"},
    {"name": "3-0-who", "click": "[aria-label='Who wrote each line']", "wait": ".cm-who-row > span", "timeout": 20000, "settle": 200},
    {"name": "3-0-off", "click": "[aria-label='Who wrote each line']", "settle": 200, "expect": "!document.querySelector('.cm-who')"},
    {"name": "3-0-read", "click": "[aria-label='Read it rendered']", "wait": ".article", "settle": 600, "expect": "!document.querySelector('.file-editor')"},
    {"name": "4-pane", "run": around, "wait": ".context-pane .co-row", "settle": 200},
    {"name": "4-host-clone", "click": '.co-row[data-kind="clone"]', "wait": ".checkout-banner >> text=not this clone", "settle": 800,
     # One line, against the title bar and as wide as the page.
     "expect": "(() => { const all = document.querySelectorAll('.checkout-banner'), b = all[0].getBoundingClientRect(),"
               " p = all[0].parentElement.getBoundingClientRect(), t = document.querySelector('.file-tabs').getBoundingClientRect();"
               " return all.length === 1 && b.height < 36 && Math.abs(b.top - t.bottom) < 1 && Math.abs(b.left - p.left) < 1 && p.right - b.right < 18; })()"},
    {"name": "5-pane", "run": around, "wait": ".context-pane .co-row", "settle": 200},
    {"name": "5-new-worktree", "click": '[aria-label="New worktree"]', "wait": "#wt-branch", "type": "feat/receipts", "settle": 500},
    {"name": "6-close", "press": "Escape", "settle": 300},
    {"name": "6a-sidebar", "run": aside, "wait": ".sb-service", "settle": 200},
    {"name": "7-hosts", "click": ".sb-service", "wait": ".hosts-section", "settle": 800,
     # Every action ends at one edge, in line with its name: of a key that is an
     # icon, the icon does.
     "expect": "(() => { const at = [...document.querySelectorAll('.acct-action > :last-child, .host-actions > :last-child')]"
               ".map((e) => (e.dataset.size === 'icon-sm' ? e.querySelector('svg') : e).getBoundingClientRect().right);"
               " if (!(at.length > 1 && Math.max(...at) - Math.min(...at) < 1)) return false;"
               # Nothing touches the window's edge, and its top stays put as rows load.
               " const d = document.querySelector('.accounts-dialog'), r = d.getBoundingClientRect(),"
               " head = d.querySelector('[data-slot=\"dialog-title\"]').getBoundingClientRect();"
               " if (head.left - r.left < 20 || head.top - r.top < 16 || r.right - Math.max(...at) < 20) return false;"
               " const more = document.createElement('div'); more.style.height = '40px'; d.append(more);"
               " const top = d.getBoundingClientRect().top; more.remove(); return Math.abs(top - r.top) < 1; })()"},
    # Who compares the versions of a card, for every new one.
    {"name": "7a-compare", "click": "section[aria-label='Compare versions'] .wb-pick", "wait": "[role=menuitem] >> text=Codex", "settle": 200, "also": False},
    {"name": "7a1-codex", "click": "[role=menuitem] >> text=Codex", "wait": "section[aria-label='Compare versions'] .wb-pick >> text=Codex", "settle": 200,
     "expect": "JSON.parse(localStorage.getItem('codenib.compare-by')).agent === 'codex'"},
    {"name": "7a2-off", "click": "section[aria-label='Compare versions'] [role=switch]", "settle": 200,
     "expect": "JSON.parse(localStorage.getItem('codenib.compare-by')).on === false"},
    {"name": "7a3-as-was", "run": "localStorage.removeItem('codenib.compare-by')"},
    {"name": "7b-usage-on", "click": 'section[aria-label="Usage log"] [data-slot="switch"]',
     "wait": 'section[aria-label="Usage log"] [data-state="checked"]', "settle": 400,
     "expect": "window.__USAGE__.enabled === true"},
    {"name": "8-close", "press": "Escape", "settle": 300},
    {"name": "8b-pane", "run": around, "wait": ".context-pane .co-row", "settle": 200},
    {"name": "8b-navigate", "click": ".rt-file >> text=README.md", "settle": 800,
     "run": aside, "expect": "Object.values(window.__USAGE__.days).some((d) => Object.keys(d).some((k) => k.startsWith('view.')))"
               # The quiet rows are rows: their words shown, on one line.
               " && [...document.querySelectorAll('.app-sidebar .sb-quiet')].every((x) =>"
               " x.getBoundingClientRect().height < 32 && x.lastElementChild.getBoundingClientRect().width > 40)"},
    {"name": "9-add-on-host", "click": "text=Open a project", "wait": ".add-dialog [cmdk-input]", "settle": 400},
    {"name": "10-host-tab", "click": ".add-dialog >> text=A folder on another machine…", "wait": "#host-alias", "settle": 600},
    {"name": "10b-host-chosen", "click": "#host-alias", "wait": ".picker-menu", "settle": 200},
    {"name": "10c-host-home", "click": ".picker-menu >> text=build-box", "wait": "#host-path", "settle": 400},
    {"name": "10d-folders", "click": "#host-path", "wait": ".add-suggest >> text=code", "settle": 300},
    # Nothing opens in a folder that is seen to be no checkout.
    {"name": "10e-into-code", "click": ".add-suggest >> text=code", "wait": ".add-suggest >> text=receipts", "settle": 400,
     "expect": "/Not a git checkout/.test(document.querySelector('.op-form').textContent) && document.querySelector('.op-go').disabled"},
    # The pointer moves the choice of the keys: two rows were lit, and only one of
    # them was what Tab takes.
    {"name": "10e1-pointed", "hover": ".add-suggest >> text=receipts", "settle": 200,
     "expect": "((rows) => rows.length === 1 && /receipts/.test(rows[0].textContent))([...document.querySelectorAll('.add-suggest > li')].filter((li) => getComputedStyle(li).backgroundColor !== 'rgba(0, 0, 0, 0)'))"},
    {"name": "10f-checkout", "click": ".add-suggest >> text=shop", "wait": "text=A git checkout.", "settle": 400,
     "expect": "!document.querySelector('.op-go').disabled"},
    {"name": "11-close", "press": "Escape", "settle": 300},
    {"name": "12-file-history", "local": {"kind": "files", "repo": repo, "page": "", "file": "shop/pricing.py"},
     "reload": True, "wait": ".file-editor .cm-line", "timeout": 60000, "settle": 800},
    {"name": "12b-more", "click": "[aria-label='More for this file']", "wait": "[role=menuitem]", "settle": 200},
    {"name": "12b-history-open", "click": "[role=menuitem] >> text=History", "wait": ".hist-list .hist-sum", "timeout": 60000, "settle": 600},
    {"name": "13-file-session", "click": ".hist-list .hist-sum", "wait": ".hist-body .hist-turn", "settle": 600},
    # The window is about the task: a repository opens on a box to start one,
    # its conversation fills the middle, and files come and go beside it.
    {"name": "14-start", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 60000,
     "settle": 1000, "expect": "document.activeElement.matches('.start textarea') && !document.querySelector('.app-sidebar .rt-file')"},
    # The start page says where a task will run, before it does.
    # Its Python is found without a word, and named only where one was chosen.
    {"name": "14a0-where", "wait": ".where-bar .wb-pick", "timeout": 20000, "settle": 1500,
     "expect": "!/Python|venv/.test(document.querySelector('.where-bar').textContent) && document.activeElement.matches('.start textarea')"
               f" && {edge('.start textarea')} && {bars}"},
    {"name": "14a0p-find", "press": "Meta+k", "wait": "[cmdk-input]", "settle": 300},
    {"name": "14a0p1-palette", "type": "Choose the Python", "wait": "[cmdk-item] >> text=Choose the Python for commands", "timeout": 15000, "settle": 300,
     "expect": listed},
    {"name": "14a0p2-python", "press": "Enter", "wait": ".py-row >> nth=1", "timeout": 15000, "settle": 300,
     "expect": "document.activeElement === document.querySelector('.py-row[aria-pressed=true]') && document.querySelector('.py-dialog').scrollWidth <= document.querySelector('.py-dialog').clientWidth"},
    {"name": "14a0p3-chosen", "click": ".py-row >> nth=-1", "wait": ".where-bar .wb-pick >> nth=2", "timeout": 15000, "settle": 300,
     "expect": "!document.querySelector('.py-dialog')"},
    {"name": "14a0p4-again", "click": ".where-bar .wb-pick >> nth=2", "wait": ".py-row[aria-pressed=true]", "timeout": 15000, "settle": 200},
    {"name": "14a0p5-automatic", "click": ".py-row >> nth=0", "wait": ".where-bar", "settle": 1200,
     "expect": "document.querySelectorAll('.where-bar .wb-pick').length === 2"},
    {"name": "14a0p6-box", "click": ".start textarea", "wait": ".start textarea", "settle": 100},
    # "/" lists all the agent has, in groups, with what each takes and does.
    # A file goes along from the first message: beside the words, not in the bar.
    {"name": "14a0b-file", "run": """(() => {
        const data = new DataTransfer(); data.items.add(new File(['day,sum\\nmon,17\\n'], 'till.csv', { type: 'text/csv' }));
        document.querySelector('.nt-box textarea').dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".pics.is-draft .added-file >> text=till.csv", "timeout": 20000, "settle": 200,
     "expect": "((a, t) => a.left >= t.right - 1 && Math.abs(a.top - t.top) < 12)(document.querySelector('.nt-box .pic-add').getBoundingClientRect(), document.querySelector('.nt-box textarea').getBoundingClientRect()) && !document.querySelector('.nt-box textarea').value"},
    {"name": "14a0b1-named", "settle": 200, "expect": "document.querySelector('.app-sidebar').textContent.includes('till.csv')"},
    {"name": "14a0c-gone", "click": "[aria-label='Remove the file']", "settle": 100, "expect": "!document.querySelector('.added-file')"},
    {"name": "14a0d-box", "click": ".nt-box textarea", "settle": 50},
    {"name": "14a1-slash", "type": "/", "wait": ".ag-menu-item >> text=/release-notes", "timeout": 20000, "settle": 300,
     "expect": "[...document.querySelectorAll('.ag-menu-group')].map((x) => x.textContent).join() === 'This project,Commands'"
               " && ['/goal', '/model', '/effort', '/mode', '/compact'].every((x) => document.querySelector('.ag-menu').textContent.includes(x))"
               " && document.querySelector('.ag-menu').getBoundingClientRect().bottom < innerHeight - 34"},
    {"name": "14a2-none", "press": "Backspace", "settle": 100, "expect": "!document.querySelector('.ag-menu')"},
    # A model typed here drops an effort it does not take, which would stop the task.
    {"name": "14a3-effort", "type": "/effort high", "press": "Enter", "settle": 200,
     "expect": "!!document.querySelector('[aria-label=\"Effort: High\"]') && !document.querySelector('.start textarea').value"},
    {"name": "14a4-model", "type": "/model haiku", "press": "Enter", "settle": 200,
     "expect": "!!document.querySelector('[aria-label=\"Model: Haiku\"]') && !document.querySelector('[aria-label^=\"Effort\"]')"},
    {"name": "14a5-default", "type": "/model default", "press": "Enter", "settle": 200,
     "expect": "!!document.querySelector('[aria-label=\"Model: Default\"]') && !!document.querySelector('[aria-label=\"Effort: Effort\"]')"},
    # A long unsent thread stays on one line in the sidebar.
    {"name": "14a6-long", "type": "请先看看这个商店的结账流程，再说说折扣和小票应该怎么拆开，先不要改代码，只给出一个计划", "settle": 300,
     "expect": "((r, n) => r.height <= 30 && n.clientHeight <= 24)(document.querySelector('.sb-unsent .sb-task').getBoundingClientRect(), document.querySelector('.sb-unsent .sb-task-name'))"},
    {"name": "14a7-clear", "press": "ControlOrMeta+a", "settle": 50},
    {"name": "14a8-cleared", "press": "Backspace", "settle": 100, "expect": "!document.querySelector('.start textarea').value"},
    {"name": "14a-type", "type": "Please add SPRING for the spring sale", "settle": 100,
     "run": place("typed", ".start textarea")},
    # A project slow to answer: what was sent says so at once, also after a
    # look elsewhere, and a second Enter does not send it twice.
    {"name": "14a9-sent", "run": "window.__MOCK_HOLD__ = 'POST .*/tasks$'", "press": "Enter", "wait": ".nt-sent >> text=Starting the thread", "settle": 400,
     "expect": "window.__HELD__.length === 1 && !!document.querySelector('.sb-unsent .status-mark.is-working')"
               # It stays with the project it was sent to.
               " && document.querySelector('.where-bar .wb-pick').disabled"},
    {"name": "14a9a-away", "press": "Meta+i", "settle": 500,
     "expect": f"!document.querySelector('.start textarea') && {edge('.inbox-title')} && {bars}"},
    {"name": "14a9b-back", "click": ".sb-unsent .sb-task", "wait": ".nt-sent", "settle": 200},
    {"name": "14a9c-again", "click": ".start textarea", "press": "Enter", "settle": 400, "expect": "window.__HELD__.length === 1 && !!document.querySelector('.nt-sent')"},
    {"name": "14b-task", "run": "window.__MOCK_HOLD__ = ''", "wait": ".task-view .tp-say", "settle": 400,
     "expect": "document.activeElement.matches('.tv-box textarea') && document.querySelector('.tp-say').textContent.includes('SPRING')"
               " && !!document.querySelector('.sb-task[data-current=yes]')"
               # Sent, the words stay where they were typed: at the page's edge.
               f" && {still('typed', '.tp-say-text')} && {edge('.tp-say-text', '.tv-box textarea')} && {bars}"},
    # Words sent while the agent works wait, and go by themselves. Its steps
    # are held back meanwhile: it can hear them within a moment.
    {"name": "14c-more", "run": "window.__MOCK_HOLD__ = '^GET .*/events'", "click": ".tv-box textarea", "type": "How does checkout work out the total?", "settle": 1200},
    {"name": "14d-queued", "press": "Enter", "wait": ".ag-waiting", "settle": 100,
     "expect": "/checkout work out/.test(localStorage.getItem('codenib.unheard'))"},
    # Its steps were asked for as the person left: once that is answered, no
    # more are asked for until they are back.
    {"name": "14d1-left", "press": "Meta+i", "settle": 300, "expect": "!document.querySelector('.task-view')"},
    {"name": "14d2-quiet", "run": "window.__HELD__ = []; window.__MOCK_HOLD__ = ''; setTimeout(() => { window.__MOCK_HOLD__ = '^GET .*/events'; }, 300)", "settle": 3000,
     "expect": "window.__HELD__.length === 0"},
    {"name": "14d3-back", "click": ".app-sidebar li:not(.sb-unsent) > .sb-task", "wait": ".task-view .tp-say", "settle": 300, "expect": "window.__HELD__.length === 1"},
    {"name": "14e-went", "run": "window.__MOCK_HOLD__ = ''", "wait": '.tp-say[data-kind="you"] >> nth=1', "timeout": 60000, "settle": 300,
     "expect": "!document.querySelector('.ag-waiting')"},
    {"name": "14f-answered", "wait": "text=halves the total", "timeout": 60000, "settle": 2500},
    # An edit shows its lines in the conversation, a command what it printed.
    {"name": "14f-tools", "click": ".tp-tool[data-kind=run] .tp-tool-more", "wait": ".tp-output", "settle": 300,
     # A long printout keeps its two ends: how it began and how it went.
     "expect": "document.querySelectorAll('.to .tp-output').length === 2"
               " && document.querySelector('.to .tp-output:last-child').textContent.includes('1 failed, 3 passed')"
               " && /Show all 62 lines/.test(document.querySelector('.to-gap').textContent)"
               # The file it edited is listed, whether or not it is still at work.
               " && document.querySelector('.tv-files:not(.tv-contents)').textContent.includes('pricing.py')"
               " && document.querySelector('.tp-tool-exit').textContent === 'exit 1'"
               # Said again where the thread's state is told, not only in passing.
               " && /its last command failed/.test(document.querySelector('.tv-failed')?.textContent ?? '')"
               " && !!document.querySelector('.tp-tool[data-kind=edit] .diff-row.is-add .hljs-keyword')"
               " && !!document.querySelector('.tp-tool-command [class^=hljs-]')"},
    {"name": "14f-tools-all", "click": ".to-gap", "settle": 200,
     "expect": "document.querySelectorAll('.to .tp-output').length === 1"
               " && document.querySelector('.to .tp-output').textContent.includes('test_case_30 PASSED')"},
    {"name": "14f-tools-close", "click": ".tp-tool[data-kind=run] .tp-tool-more", "settle": 200,
     "expect": "!document.querySelector('.tp-output')"},
    # On its right: what it changed, the code that uses it, the docs that speak
    # of it, and the tree with a mark on each file it has been at.
    # While the task still runs, the last of them is marked as where the agent is.
    # What uses the change is listed once: beside the conversation while the
    # agent works, and at its end, with the line itself, once it rests.
    {"name": "14f0-around", "wait": ".tv-side .tv-tree .rt-row[data-trail=edited]",
     "timeout": 20000, "settle": 900,
     "expect": "/checkout.py:\\d+/.test(document.querySelector('.tv-reach, .tp-impact')?.textContent ?? '')"
               " && document.querySelectorAll('.tv-reach, .tp-impact:has(.tp-impact-row)').length === 1"
               " && !document.querySelector('.app-sidebar .rt-file')"},
    # What the change reaches ends its conversation: the very line that uses it,
    # a click away.
    {"name": "14f0-impact", "wait": ".tp-impact .tp-impact-row", "timeout": 20000, "settle": 300, "run": "document.querySelector('.tp-impact').scrollIntoView({block: 'center'})",
     "expect": "document.querySelector('.tp-impact').textContent.includes('discount(total, code)')"
               " && /checkout.py:\\d+/.test(document.querySelector('.tp-impact-at').textContent)"
               " && document.querySelector('.tp-impact-at').getBoundingClientRect().right <= document.querySelector('.tp-impact').getBoundingClientRect().right + 1"
               " && ((list) => list.scrollWidth <= list.clientWidth)(document.querySelector('.tv-events'))"},
    {"name": "14f0a-hide", "press": "Meta+Alt+b", "settle": 200, "expect": "!document.querySelector('.tv-side')"},
    {"name": "14f0b-show", "press": "Meta+Alt+b", "wait": ".tv-side .rt-row", "settle": 200},
    # Pulled past its least width, a side pane is put away; the sidebar comes
    # back out in the same move, and as wide as it was the next time.
    {"name": "14f0b1-away", "drag": [".side-edge", 230], "settle": 200, "expect": "!document.querySelector('.tv-side') && !localStorage['codenib.side-width']"},
    {"name": "14f0b2-shown", "press": "Meta+Alt+b", "wait": ".tv-side .rt-row", "settle": 200, "expect": "document.querySelector('.tv-side').offsetWidth === 300"},
    {"name": "14f0b3-left", "drag": [".sidebar-resizer", -230], "settle": 200, "expect": "!document.querySelector('.app-sidebar')"},
    {"name": "14f0b4-back", "press": "Meta+Backslash", "wait": ".app-sidebar", "settle": 200, "expect": "document.querySelector('.app-sidebar').offsetWidth === 272"},
    {"name": "14f0b5-out", "drag": [".sidebar-resizer", -230], "back": True, "settle": 200, "expect": "document.querySelector('.app-sidebar').offsetWidth === 272"},
    # The conversation follows the edge at every move, not once it is let go.
    {"name": "14f0c-follow", "drag": [".tv-side .side-edge, .side-edge", -90], "settle": 200, "expect": follows},
    {"name": "14f0d-usual", "run": "document.querySelector('.side-edge').dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))", "settle": 200},
    # Its code is coloured, and the files it names look like links.
    {"name": "14f-colours", "settle": 100,
     "expect": "!!document.querySelector('.tv-events .md-code .hljs-keyword')"
               " && document.querySelectorAll('.tv-events code.md-file').length > 3"
               " && !!document.querySelector('.tv-events code.md-file[data-file=\"shop/pricing.py:3\"]')"},
    # A part of the change leads back to the step that wrote it.
    {"name": "14f1-review", "press": "Meta+Shift+r", "wait": ".hunk-why", "timeout": 20000, "settle": 300},
    # What failed and what uses the change are said at the head of the review.
    {"name": "14f1-0-head", "wait": ".review .tp-impact-row", "timeout": 20000, "settle": 300,
     "expect": "/its last command failed.*pytest.*exit 1/.test(document.querySelector('.review-failed').textContent)"
               " && /checkout.py:\\d+/.test(document.querySelector('.review .tp-impact-at').textContent)"},
    {"name": "14f1a-seen", "press": "v", "wait": ".rv-file.is-seen", "settle": 200},
    {"name": "14f1b-unseen", "click": ".rv-file.is-seen .rv-name", "wait": ".rv-file:not(.is-seen) .hunk-why", "settle": 200},
    # A comment stays on its line, and goes to the agent with the others.
    {"name": "14f1c-comment", "click": ".diff-row.is-add .diff-n-pick", "wait": ".rv-note textarea", "settle": 200,
     "expect": "document.activeElement.matches('.rv-note textarea') && getComputedStyle(document.activeElement).outlineStyle === 'none'"},
    {"name": "14f1d-type", "click": ".rv-note textarea", "type": "Why ten percent? Name it in a constant", "settle": 100},
    {"name": "14f1e-kept", "press": "Enter", "wait": ".rv-send", "settle": 300,
     "expect": "/1 comment to send/.test(document.querySelector('.rv-send').textContent)"
               " && document.querySelector('.rv-notes').previousElementSibling.matches('.diff-row.is-add')"},
    {"name": "14f1f-dropped", "click": ".rv-note-x", "settle": 200, "expect": "!document.querySelector('.rv-note, .rv-send')"},
    # Words left in the box are kept when another line is picked.
    {"name": "14f1g-half", "click": ".diff-row.is-add .diff-n-pick", "wait": ".rv-note textarea", "settle": 100},
    {"name": "14f1h-typed", "click": ".rv-note textarea", "type": "Half a thought", "settle": 100},
    {"name": "14f1i-other", "click": ".rv-hunk .diff-n-pick", "wait": ".rv-send", "settle": 200,
     "expect": "/Half a thought/.test(document.querySelector('.rv-note-text').textContent) && !!document.querySelector('.rv-note textarea')"},
    {"name": "14f1j-esc", "press": "Escape", "settle": 200, "expect": "!document.querySelector('.rv-note textarea') && !!document.querySelector('.rv-page, .review-page')"},
    {"name": "14f1k-clean", "click": ".rv-note-x", "settle": 200, "expect": "!document.querySelector('.rv-note')"},
    # The same change by what the program does now: told by the agent once, with
    # what nobody asked for marked, and its code under each.
    {"name": "14f1l-does", "click": ".rv-by >> text=What it does", "wait": ".bh-one >> nth=1", "timeout": 30000, "settle": 1800,
     "expect": "/1 of them you did not ask for/.test(document.querySelector('.bh-sum').textContent) && document.querySelectorAll('.bh-besides').length === 1 && !document.querySelector('.rv-file')"},
    {"name": "14f1m-code", "click": ".bh-head >> nth=1", "wait": ".bh-code .hunk-why", "settle": 300,
     "expect": "/small letters/.test(document.querySelector('.bh-try').textContent) && [...document.querySelectorAll('.bh-code button')].find((b) => /Leave this out/.test(b.textContent)).disabled"},
    {"name": "14f1n-files", "click": ".rv-by >> text=Files", "wait": ".rv-file .hunk-why", "settle": 200, "expect": "!document.querySelector('.bh')"},
    {"name": "14f2-wrote", "click": ".hunk-why", "wait": ".tp-tool[data-kind=edit][data-sought=yes]", "timeout": 20000, "settle": 300,
     "expect": "!!document.querySelector('[data-sought=yes] .diff-row.is-add')"},
    # A path the agent names opens in the editor, on its line, beside the
    # conversation: its names lead on from there with no step between.
    {"name": "14g-file", "wait": ".file-editor .cm-line", "settle": 900,
     "run": place("read", ".tv-events .tp-say-text")
            + "; [...document.querySelectorAll('.tv-events code')].find((x) => x.textContent === 'shop/pricing.py:17').click()",
     "expect": f"{still('read', '.agent-panel .tv-events .tp-say-text')} && {code}.includes('SPRING')"
               " && !!document.querySelector('.cm-content[contenteditable=true]')"
               # Its lines end where the file begins: no word is cut.
               " && document.querySelector('.agent-panel .tp-events').getBoundingClientRect().right <= document.querySelector('.window-main').getBoundingClientRect().left + 1"},
    # What the change did to it is one click away, and so is the way back.
    {"name": "14g1-changes", "click": ".toolbar .tv-file-mode >> text=Changes", "wait": ".tv-file-pane .diff-row.is-add", "settle": 300},
    # A line of it takes a comment where it stands, as in the review.
    {"name": "14g1c-line", "click": ".tv-file-pane .diff-row.is-add .diff-n-pick", "wait": ".tv-file-pane .rv-note textarea", "settle": 100},
    {"name": "14g1d-typed", "click": ".tv-file-pane .rv-note textarea", "type": "Name this rate", "settle": 100},
    {"name": "14g1e-kept", "press": "Enter", "wait": ".tv-file-pane .rv-send", "settle": 300,
     "expect": "document.querySelector('.tv-file-pane .rv-notes').previousElementSibling.matches('.diff-row.is-add')"
               " && !document.querySelector('.tv-quote')"
               # Its edge is grabbed on the line and on both sides of it.
               " && [-3, 0, 3].every((x) => document.elementFromPoint(document.querySelector('.tv-file-pane').getBoundingClientRect().left + x, 400).matches('.file-edge'))"
               " && document.querySelector('.tv-file-pane').scrollWidth <= document.querySelector('.tv-file-pane').clientWidth"
               # Writing it did not push the code aside, and it stands in view.
               " && ((d, n) => !d.scrollLeft && n.width <= d.clientWidth + 1 && n.left >= d.getBoundingClientRect().left)"
               "(document.querySelector('.tv-file-pane .diff:has(.rv-notes)'), document.querySelector('.tv-file-pane .rv-notes').getBoundingClientRect())"},
    {"name": "14g1f-clean", "click": ".tv-file-pane .rv-note-x", "settle": 200, "expect": "!document.querySelector('.rv-note')"},
    # Showing the docs and files moves everything once: they stand beside the
    # changes, which stand beside the conversation, and it goes back.
    {"name": "14g1a-docs", "press": "Meta+Alt+b", "wait": ".tv-side .rt-row", "settle": 300,
     "expect": f"{row} && !document.querySelector('.app-sidebar')"},
    {"name": "14g1b-back", "press": "Meta+Alt+b", "settle": 300,
     "expect": "!document.querySelector('.tv-side') && !!document.querySelector('.app-sidebar') && !!document.querySelector('.tv-file-pane')"},
    {"name": "14g2-file", "click": ".tv-file-pane .tv-file-mode >> text=File", "wait": ".file-editor .cm-line", "settle": 500},
    # In a thread's own worktree the origin is what the person asked there.
    {"name": "14g2a-line", "click": ".file-editor .cm-line:has-text('SPRING')", "settle": 100},
    {"name": "14g2b-why", "press": "Meta+y", "wait": ".origin [data-said]", "settle": 300,
     "expect": "document.querySelector('.origin [data-said]').textContent.includes('SPRING for the spring sale') && document.querySelector('.origin').getBoundingClientRect().right <= innerWidth"},
    {"name": "14g2c-shut", "press": "Escape", "settle": 200, "expect": "!document.querySelector('.origin') && !!document.querySelector('.file-editor')"},
    {"name": "14h-close", "run": "document.activeElement.blur()", "press": "Escape", "wait": ".task-view .tp-say", "settle": 300,
     "expect": "!document.querySelector('.tv-file-pane')"},
    # What uses the change is found late and stands below the answer: a
    # conversation that fit whole stays at its top.
    {"name": "14h1-late", "wait": ".tv-events .tp-impact-row", "timeout": 20000, "settle": 300,
     "expect": "((e) => e.scrollTop === 0 && e.scrollHeight > e.clientHeight)(document.querySelector('.tv-events'))"},
    {"name": "14i-find", "press": "Meta+p", "run": place("read", ".tv-events .tp-say-text"), "wait": "[cmdk-input]", "type": "", "settle": 500},
    {"name": "14j-file", "run": "document.querySelector('[cmdk-input]').focus()", "type": "checkout.py", "settle": 600},
    {"name": "14k-beside", "press": "Enter", "wait": ".file-editor .cm-line", "settle": 800,
     "expect": f"{code}.includes('Paying for a cart') && document.querySelector('.agent-panel .tp-say').textContent.includes('SPRING')"
               # The file lies on the right; the conversation has not moved.
               f" && {still('read', '.agent-panel .tv-events .tp-say-text')}"
               # Its edge is grabbed on the line and on both sides of it.
               " && [-3, 0, 3].every((x) => document.elementFromPoint(document.querySelector('.window-main').getBoundingClientRect().left + x, 400).matches('.file-edge'))"
               # The line to write on ends the conversation; nothing is fixed below it.
               " && !!document.querySelector('.agent-panel .ag-steps .ag-box')"},
    # With no room for the docs and files beside the code, the sidebar makes
    # it: nothing covers the file.
    {"name": "14k1-room", "press": "Meta+Alt+b", "wait": ".context-pane .rt-row", "settle": 300,
     "expect": f"{apart} && !document.querySelector('.app-sidebar')"},
    # Their edge drags, and both keep out of each other's way.
    # It moves only the two it is between: the conversation and where the file
    # begins stay.
    {"name": "14k1a0-from", "run": "window.__from = [document.querySelector('.window-main').getBoundingClientRect().left, document.querySelector('.agent-panel .tp-events').getBoundingClientRect().width].join()", "settle": 50},
    {"name": "14k1a-drag", "drag": [".side-edge", 60], "settle": 200,
     "expect": f"{apart} && window.__from === [document.querySelector('.window-main').getBoundingClientRect().left, document.querySelector('.agent-panel .tp-events').getBoundingClientRect().width].join() && Math.abs(document.querySelector('.context-pane').offsetWidth - 240) < 2 && localStorage['codenib.side-width'] === '240'"},
    {"name": "14k1b-usual", "run": "document.querySelector('.side-edge').dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))", "settle": 200,
     "expect": "document.querySelector('.context-pane').offsetWidth === 300 && !localStorage['codenib.side-width']"},
    # Both files stay open, a tab each; one can stand beside the other, and
    # each keeps its own code in view.
    {"name": "14k1b1-other", "click": ".context-pane .rt-row >> text=pricing.py", "wait": ".file-tab.is-on >> text=pricing.py", "settle": 500},
    {"name": "14k1b2-again", "click": ".context-pane .rt-row >> text=checkout.py", "wait": ".file-tab.is-on >> text=checkout.py", "settle": 500},
    {"name": "14k1c-tabs", "wait": ".file-tab >> nth=1", "settle": 100,
     "expect": "document.querySelector('.file-tab.is-on').textContent === 'checkout.py' && document.querySelectorAll('.file-tab').length === 4"
               # Where the task runs shows here too, beside the file.
               " && ((s) => s.width > 60 && s.right <= document.querySelector('.window-main').getBoundingClientRect().left)(document.querySelector('.ag-bar .ss-open').getBoundingClientRect())"},
    # The project's web page is a tab like the files, served from its folder.
    {"name": "14k1c1-find-web", "press": "Meta+k", "type": "web page", "wait": "[cmdk-item] >> text=The project's web page", "settle": 200,
     "expect": "!document.querySelector('.file-tabs [aria-label=\"The project\\'s web page\"]')"},
    {"name": "14k1d-web", "click": "[cmdk-item] >> text=The project's web page", "wait": ".web-start >> text=The files as they are", "timeout": 20000, "settle": 200,
     "expect": "document.querySelector('.file-tab.is-on').textContent === 'Web page' && !document.querySelector('[aria-label=\"Two files side by side\"]')"},
    {"name": "14k1e-serve", "click": ".web-offer:has-text('The files as they are') >> text=Start", "wait": ".web-frame", "timeout": 20000, "settle": 900,
     "expect": "/^http:..(localhost|127.0.0.1):\\d+/.test(document.querySelector('.web-address').value) && ((f) => f.width > 200 && f.height > 200)(document.querySelector('.web-frame').getBoundingClientRect())"},
    {"name": "14k1f-stop", "click": "[aria-label^='Stop the server']", "wait": ".web-start", "timeout": 20000, "settle": 200},
    {"name": "14k1g-back", "press": "Control+w", "run": "document.querySelector('.file-tab.is-on .file-tab-x').click()", "settle": 500,
     "expect": "document.querySelectorAll('.file-tab').length === 4 && !document.querySelector('.web-page')"},
    {"name": "14k2-off", "press": "Meta+Alt+b", "settle": 200,
     "expect": "!document.querySelector('.context-pane') && !!document.querySelector('.app-sidebar')"},
    {"name": "14l-back", "click": '[aria-label="Close this, back to the task"]', "wait": ".task-view .tp-say", "settle": 300},
    # Where it runs and how full its context is are always in view; all it
    # works with is a click away.
    # The plus beside a file starts a new thread, whose page says so throughout.
    {"name": "14l0-file", "press": "Meta+p", "wait": "[cmdk-input]", "settle": 500},
    {"name": "14l0a-open", "run": "document.querySelector('[cmdk-input]').focus()", "type": "checkout.py", "settle": 600},
    {"name": "14l0b-beside", "press": "Enter", "wait": ".agent-panel [aria-label='New thread']", "settle": 400},
    {"name": "14l0c-plus", "click": ".agent-panel [aria-label='New thread']", "wait": ".start textarea", "settle": 400,
     "expect": "!document.querySelector('.agent-panel, .tv-reach')"},
    {"name": "14l0d-back", "press": "Meta+[", "settle": 300},
    {"name": "14l0e-task", "click": ".sb-task", "wait": ".task-view .tp-say", "settle": 400},
    # A changed file opens as what changed in it; the whole file is one click on.
    {"name": "14k8-diff", "click": ".tv-files:not(.tv-contents) .tv-file", "wait": ".tv-file-pane .diff-row.is-add", "settle": 200},
    {"name": "14k9-changes", "click": ".tv-file-mode [aria-checked=false]", "wait": ".file-editor .cm-line", "timeout": 20000, "settle": 300,
     # A narrow title keeps the path, and the arrow after it, on one line.
     "expect": "document.querySelector('.path-whole').getBoundingClientRect().height < 30 && ((x) => x.width > 10 && x.right <= innerWidth - 4)(document.querySelector('[aria-label=\"Close this, back to the task\"]').getBoundingClientRect())"},
    {"name": "14k9a-middle", "drag": [".file-edge", -80], "settle": 200, "expect": "window.__drag.every((d) => d.start === window.__drag[0].start) && window.__drag[0].start - document.querySelector('.window-main').getBoundingClientRect().left < 30 && window.__drag.at(-1).end < window.__drag[0].end"},
    {"name": "14k9b-usual", "run": "document.querySelector('.file-edge').dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))", "settle": 200},
    {"name": "14k9c-close", "click": '[aria-label="Close this, back to the task"]', "wait": ".task-view .tp-say", "settle": 300},
    # The last file closes from its tab, back to the task.
    {"name": "14k9d-again", "click": ".tv-files:not(.tv-contents) .tv-file", "wait": ".tv-file-pane .tv-tab", "settle": 200},
    {"name": "14k9e-whole", "click": ".tv-file-mode [aria-checked=false]", "wait": ".file-tab.is-on", "timeout": 20000, "settle": 200},
    {"name": "14k9f-others", "run": "document.querySelector('.file-tab.is-on').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 700, clientY: 60}))", "wait": "[role=menuitem] >> text=Close the others", "settle": 200},
    {"name": "14k9g-alone", "run": "[...document.querySelectorAll('[role=menuitem]')].find((x) => x.textContent === 'Close the others').dataset.disabled === undefined ? [...document.querySelectorAll('[role=menuitem]')].find((x) => x.textContent === 'Close the others').click() : document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))", "settle": 300,
     "expect": "document.querySelectorAll('.file-tab').length === 1"},
    {"name": "14k9h-last", "click": ".file-tab-x", "wait": ".task-view .tp-say", "settle": 300, "expect": "!document.querySelector('.file-tab, .tv-file-pane')"},
    {"name": "14l1-session", "click": ".tv-head .ss-open", "wait": ".ss-pop .ss-bar", "settle": 500,
     "expect": "document.querySelector('.tv-head .ss-open').textContent === 'This Mac24%'"
               " && ['48k of 200k', 'issues', '2 available', 'Symbol graph'].every((x) => document.querySelector('.ss-pop').textContent.includes(x))"
               " && document.querySelector('.ss-pop').scrollWidth <= document.querySelector('.ss-pop').clientWidth"},
    {"name": "14l2-closed", "press": "Escape", "settle": 200, "expect": "!document.querySelector('.ss-pop') && !!document.querySelector('.task-view')"},
    {"name": "14m-tasks", "press": "Meta+t", "wait": ".palette-task", "settle": 300,
     "expect": "[...document.querySelectorAll('[cmdk-group-heading]')].map((x) => x.textContent).join() === 'Tasks'"},
    {"name": "14n-close", "press": "Escape", "settle": 200},
    # A question in words finds the function it is about.
    {"name": "14n1-search", "press": "Meta+k", "wait": ".palette input", "settle": 200},
    {"name": "14n2-related", "click": ".palette input", "type": "a total after a code", "wait": ".palette >> text=Related code", "settle": 300,
     "expect": "/discount/.test([...document.querySelectorAll('[cmdk-group]')].find((g) => /Related code/.test(g.textContent)).textContent)"},
    {"name": "14n3-close", "press": "Escape", "settle": 200},
    # The plus of a project adds a thread under it, at once and in view; it
    # keeps the words typed in it, and a second one stands beside it.
    {"name": "14n1-plus", "run": "window.__rows = document.querySelectorAll('.sb-unsent').length; document.querySelector('.sb-new').click()",
     "wait": ".sb-unsent .sb-task[data-current=yes]", "settle": 300,
     "expect": "document.querySelectorAll('.sb-unsent').length === window.__rows + 1 && document.querySelectorAll('.sb-task[data-current=yes]').length === 1"
               " && document.querySelector('.sb-unsent .sb-task-name').textContent === 'New thread' && document.activeElement.matches('.start textarea')"},
    {"name": "14n2-words", "type": "Look at the totals later", "settle": 200,
     "expect": "document.querySelector('.sb-unsent .sb-task-name').textContent === 'Look at the totals later'"},
    {"name": "14n3-second", "run": "document.querySelector('.sb-new').click()", "settle": 400,
     "expect": "document.querySelector('.start textarea').value === '' && document.querySelectorAll('.sb-unsent').length === window.__rows + 2"},
    {"name": "14n4-back", "click": ".sb-unsent >> text=Look at the totals later", "settle": 400,
     "expect": "document.querySelector('.start textarea').value === 'Look at the totals later' && document.querySelectorAll('.sb-unsent').length === window.__rows + 1"},
    {"name": "14n5-drop", "run": "document.querySelector('.sb-unsent-x').click()", "settle": 300,
     "expect": "document.querySelectorAll('.sb-unsent').length === window.__rows + 1 && document.querySelector('.sb-unsent .sb-task-name').textContent === 'New thread'"},
    {"name": "14o-new", "press": "Meta+n", "wait": ".start textarea", "settle": 400,
     "expect": "document.activeElement.matches('.start textarea')"},
    # Option-Command-Return stops the agent to be heard at once.
    {"name": "14p-slow", "type": "Please add AUTUMN, slowly", "settle": 100},
    {"name": "14q-task", "press": "Enter", "wait": ".task-view .tp-say", "settle": 1200},
    {"name": "14r-instead", "click": ".tv-box textarea", "type": "Please add WINTER instead", "settle": 100},
    {"name": "14s-now", "press": "Alt+Meta+Enter", "wait": '.tp-say[data-kind="you"] >> nth=1', "timeout": 60000, "settle": 300,
     "expect": "!document.querySelector('.ag-waiting') && !!document.querySelector('.tp-say[data-kind=stopped]')"
               " && !document.querySelector('.tv-events').textContent.includes('Added AUTUMN')"},
    {"name": "14t-heard", "wait": "text=Added WINTER", "timeout": 60000, "settle": 500},
    # What is sent while it works is heard at its next step, not at the end.
    {"name": "14t1-rests", "wait": ".tv-box .ag-send[aria-label=Send]", "timeout": 60000, "settle": 300},
    {"name": "14t2-slow", "click": ".tv-box textarea", "type": "What does checkout do? Take it slowly", "settle": 100},
    {"name": "14t3-works", "press": "Enter", "wait": ".tv-box .ag-send[aria-label=Stop]", "timeout": 60000, "settle": 500,
     "expect": "/reads what you send at its next step/.test(document.querySelector('.tv-box textarea').placeholder)"},
    {"name": "14t4-aside", "click": ".tv-box textarea", "type": "Mention the tests too", "settle": 100},
    # A picture goes along while it works, though nobody is in the box.
    {"name": "14t4b-picture", "run": """(async () => {
        document.activeElement.blur();
        const c = Object.assign(document.createElement('canvas'), { width: 320, height: 200 }), g = c.getContext('2d');
        g.fillStyle = '#20314a'; g.fillRect(0, 0, 320, 200);
        const file = new File([await new Promise((ok) => c.toBlob(ok))], 'till.png', { type: 'image/png' });
        const data = new DataTransfer(); data.items.add(file);
        document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".tv-box .pics.is-draft .pic-open img", "timeout": 20000, "settle": 100,
     "expect": "!!document.querySelector('.tv-box [aria-label=\"Add files or pictures\"]')"},
    {"name": "14t4c-box", "click": ".tv-box textarea", "settle": 50},
    {"name": "14t5-sent", "press": "Enter", "wait": "text=Read at the next step: Mention the tests too", "timeout": 20000, "settle": 100},
    {"name": "14t6-in", "wait": '.tp-say[data-kind="you"]:has-text("Mention the tests too")', "timeout": 60000, "settle": 100,
     "expect": "!document.querySelector('.ag-waiting') && !!document.querySelector('.tv-box .ag-send[aria-label=Stop]')"},
    # What it does meanwhile is said, and for how long.
    {"name": "14t6b-thinks", "timeout": 20000, "settle": 100, "wait": "css=.tp-thinking[data-doing=thinking]",
     "expect": "(async () => { for (let n = 0; n < 150; n++) {"
               " if (/^(Waiting for the model|Thinking|Writing).*\\ds/.test(document.querySelector('.tp-thinking')?.textContent ?? '')) return true;"
               " await new Promise((ok) => setTimeout(ok, 100)); } return false; })()"},
    # Its words show as they are written, before the answer is whole.
    {"name": "14t6a-saying", "wait": ".tp-say.is-saying", "timeout": 60000, "settle": 700,
     "expect": "((t) => t.length > 10 && !t.includes('Also heard'))(document.querySelector('.is-saying').textContent)"
               " && /^Writing/.test(document.querySelector('.tp-thinking').textContent)"},
    {"name": "14t7-answered", "wait": "text=Also heard: Mention the tests too", "timeout": 60000, "settle": 1500,
     "expect": "document.querySelectorAll('.tp-say[data-kind=you]').length === 4"},
    # Heard once: it is not sent again when the agent is done.
    {"name": "14t8-rests", "wait": ".tv-box .ag-send[aria-label=Send]", "timeout": 60000, "settle": 1500,
     "expect": "document.querySelectorAll('.tp-say[data-kind=you]').length === 4"},
    # A dropped connection is said while it lasts, then only in passing.
    # The review stands in the very column its conversation has.
    {"name": "14t8c1-column", "run": "window.__col = [...document.querySelectorAll('.tv-events > .tp-say .tp-say-text')].at(-1).getBoundingClientRect().left", "settle": 50},
    # The thread's own menu opens the same window, and closing it leaves the page
    # to be clicked again.
    {"name": "14t8c2-more", "click": "[aria-label=\"More for this thread\"]", "wait": "[role=menuitem] >> text=Push and open a pull request", "settle": 200},
    {"name": "14t8c3-pull", "click": "[role=menuitem] >> text=Push and open a pull request", "wait": "[role=dialog] input:not([disabled])", "settle": 300,
     "expect": "/^Add [A-Z]+$/.test(document.querySelector('[role=dialog] input').value)"},
    {"name": "14t8c4-back", "press": "Escape", "settle": 500,
     "expect": "!document.querySelector('[role=dialog]') && getComputedStyle(document.body).pointerEvents !== 'none'"},
    {"name": "14t8d-review", "press": "Meta+Shift+r", "wait": ".rv-hunk .diff-n-pick", "timeout": 20000, "settle": 300,
     # What is done with the whole change is in the title bar, as in the task.
     "expect": "/Merge/.test(document.querySelector('.toolbar').textContent) && !document.querySelector('.review-page .tv-actions') && " + bar},
    {"name": "14t8d1-same", "wait": ".review-title", "settle": 100,
     "expect": "Math.abs(document.querySelector('.review-title').getBoundingClientRect().left - window.__col) < 2"
               f" && {edge('.review-title')} && {bars}"},
    # Before a branch is pushed, what its pull request will say can be read and
    # changed. A key pressed in that window decides nothing about the change.
    {"name": "14t8d2-pull", "click": ".toolbar >> text=Pull request", "wait": "[role=dialog] input:not([disabled])", "settle": 300,
     "expect": "((d) => /^Add [A-Z]+$/.test(d.querySelector('input').value) && d.querySelector('textarea').value.startsWith('## Summary')"
               " && d.scrollWidth <= d.clientWidth && d.getBoundingClientRect().bottom < innerHeight)(document.querySelector('[role=dialog]'))"},
    {"name": "14t8d3-back", "run": "document.querySelector('[role=dialog] [type=submit]').focus()", "type": "x", "press": "Escape", "settle": 500,
     "expect": "!document.querySelector('[role=dialog]') && !document.querySelector('[data-sonner-toast]')"
               " && /Merge/.test(document.querySelector('.toolbar').textContent)"},
    # A change without a description has one written while the window stands open.
    {"name": "14t8d4-none", "run": "window.__api = window.__TAURI__.core.invoke; window.__TAURI__.core.invoke = async (cmd, args, o) => { const path = (args || {}).path || ''; if (/pull-request.draft$/.test(path)) await new Promise((r) => setTimeout(r, 2500)); const got = await window.__api(cmd, args, o); return /pull-request$/.test(path) ? { ...got, title: 'Borrowed', body: '' } : got; }", "settle": 50},
    {"name": "14t8d4a-opens", "click": ".toolbar >> text=Pull request", "wait": ".pull-writing.is-inside", "settle": 200,
     "expect": "((d) => d.querySelector('input').value === 'Borrowed' && !d.querySelector('textarea').disabled && !d.querySelector('[type=submit]').disabled)(document.querySelector('[role=dialog]'))"},
    {"name": "14t8d5-written", "settle": 3500,
     "expect": "((d) => /^Add [A-Z]+$/.test(d.querySelector('input').value) && d.querySelector('textarea').value.startsWith('## Summary') && !d.querySelector('.pull-writing'))(document.querySelector('[role=dialog]'))"},
    {"name": "14t8d6-back", "press": "Escape", "settle": 500, "expect": "!document.querySelector('[role=dialog]')"},
    # What the person types meanwhile stays, until they take the other.
    {"name": "14t8d7-mine", "click": ".toolbar >> text=Pull request", "wait": ".pull-writing.is-inside", "settle": 100},
    {"name": "14t8d8-kept", "click": "[role=dialog] textarea", "type": "Mine", "settle": 3500,
     "expect": "((d) => d.querySelector('textarea').value === 'Mine' && /A description is ready/.test(d.textContent) && d.scrollWidth <= d.clientWidth)(document.querySelector('[role=dialog]'))"},
    {"name": "14t8d9-taken", "click": "[role=dialog] >> text=Use it", "settle": 300,
     "expect": "((d) => /^Add [A-Z]+$/.test(d.querySelector('input').value) && d.querySelector('textarea').value.startsWith('## Summary') && !d.querySelector('.pull-writing'))(document.querySelector('[role=dialog]'))"},
    {"name": "14t8d10-back", "run": "window.__TAURI__.core.invoke = window.__api", "press": "Escape", "settle": 500, "expect": "!document.querySelector('[role=dialog]')"},
    {"name": "14t8e-comment", "click": ".diff-row.is-add .diff-n-pick", "wait": ".rv-note textarea", "settle": 100},
    {"name": "14t8f-type", "click": ".rv-note textarea", "type": "Is this ten percent?", "settle": 100},
    # Kept, it is among the repository's notes: opened anew, the window has it.
    {"name": "14t8f1-kept", "press": "Enter", "wait": ".rv-send", "settle": 1500,
     "expect": "!Object.keys(localStorage).some((k) => k.startsWith('codenib.lines:'))"},
    {"name": "14t8f2-second", "click": ".diff-row.is-add .diff-n-pick >> nth=1", "wait": ".rv-note textarea", "settle": 100},
    {"name": "14t8f3-type", "click": ".rv-note textarea", "type": "And this?", "settle": 100},
    {"name": "14t8g-sent", "press": "Meta+Enter", "wait": ".rv-note.is-sent >> nth=1", "timeout": 20000, "settle": 300,
     "expect": "!document.querySelector('.rv-send')"},
    # Each answer comes back under the line it is about, without its mark.
    {"name": "14t8g1-answered", "wait": ".rv-answer >> nth=1", "timeout": 60000, "settle": 300,
     "expect": "((notes) => notes.length === 2 && notes.every((n) => n.querySelector('.rv-answer').textContent.trim() === 'This is about shop/pricing.py:'"
               " + n.closest('.rv-notes').previousElementSibling.querySelector('.diff-n-pick').textContent.trim() + '.'))([...document.querySelectorAll('.rv-note')])"},
    {"name": "14t8h-task", "press": "Meta+Shift+r", "wait": '.tp-say[data-kind="you"]:has-text("Is this ten percent?")', "timeout": 60000, "settle": 300,
     "expect": "/shop.pricing.py:\\d+/.test([...document.querySelectorAll('.tp-say[data-kind=you]')].pop().textContent) && !/\\[c:/.test(document.querySelector('.tv-events').textContent)"},
    {"name": "14t8i-rests", "wait": ".tv-box .ag-send[aria-label=Send]", "timeout": 60000, "settle": 300},
    # Words sent with a picture that turns out not to be one stay in the box.
    {"name": "14t8i0-words", "click": ".tv-box textarea", "type": "Does the till agree?", "settle": 100},
    {"name": "14t8i0a-broken", "run": """(async () => {
        const box = document.querySelector('.tv-box textarea'), read = window.createImageBitmap;
        window.createImageBitmap = () => new Promise((_, no) => setTimeout(() => no(new Error('no picture')), 400));
        const data = new DataTransfer(); data.items.add(new File(['words'], 'till.png', { type: 'image/png' }));
        box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
        await new Promise((ok) => setTimeout(ok, 100));
        box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
        window.createImageBitmap = read;
      })()""", "wait": "text=till.png is not a picture", "timeout": 20000, "settle": 600,
     "expect": "document.querySelector('.tv-box textarea').value === 'Does the till agree?' && ![...document.querySelectorAll('.tp-say')].some((x) => /Does the till/.test(x.textContent))"},
    # A pasted picture stands above the words, goes with them, and shows in
    # the conversation, as does what the agent looked at.
    {"name": "14t8i1-paste", "click": ".tv-box textarea", "run": """(async () => {
        const c = Object.assign(document.createElement('canvas'), { width: 640, height: 400 }), g = c.getContext('2d');
        g.fillStyle = '#20314a'; g.fillRect(0, 0, 640, 400); g.fillStyle = '#fff'; g.font = '48px sans-serif'; g.fillText('Total 90.00', 60, 200);
        const file = new File([await new Promise((ok) => c.toBlob(ok))], 'till.png', { type: 'image/png' });
        const data = new DataTransfer(); data.items.add(file);
        document.querySelector('.tv-box textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".pics.is-draft .pic-open img", "timeout": 20000, "settle": 200,
     "expect": "document.querySelector('.tv-box textarea').value === 'Does the till agree?'"},
    {"name": "14t8i3-sent", "press": "Enter", "wait": '.tp-say[data-kind="you"]:has-text("Does the till agree?") .pic-open img', "timeout": 60000, "settle": 200,
     "expect": "!document.querySelector('.pics.is-draft') && !/pictures.[0-9a-f]{16}/.test(document.querySelector('.tv-events').textContent)"},
    {"name": "14t8i4-looked", "wait": ".tp-looked .pic-open img", "timeout": 60000, "settle": 200},
    {"name": "14t8i5-saw", "wait": "text=I see 1 picture", "timeout": 60000, "settle": 1200},
    {"name": "14t8i6-whole", "click": ".tp-looked .pic-open", "wait": ".pic-whole img", "settle": 300},
    {"name": "14t8i7-back", "press": "Escape", "settle": 300, "expect": "!document.querySelector('.pic-whole') && !!document.querySelector('.task-view')"},
    # The conversation moves while the picture is pressed: that is a click still.
    {"name": "14t8i7a-held", "hold": [".tp-looked .pic-open", "window.__at = document.querySelector('.tp-looked .pic-open').getBoundingClientRect(); document.querySelector('.tv-tail').style.paddingBottom = '140px'"],
     "wait": ".pic-whole img", "settle": 300,
     "expect": "window.__at.top - document.querySelector('.tp-looked .pic-open').getBoundingClientRect().top > window.__at.height / 2"},
    {"name": "14t8i7b-back", "press": "Escape", "settle": 300, "run": "document.querySelector('.tv-tail').style.paddingBottom = ''", "expect": "!document.querySelector('.pic-whole')"},
    # A goal stands in the panel beside the task, with what its last check said.
    {"name": "14t8i8-goal", "click": ".tv-box textarea", "type": "/goal every test passes and the totals are rounded to cents", "settle": 100},
    {"name": "14t8i9-set", "press": "Enter", "wait": ".tv-goal >> text=One test still fails", "timeout": 60000, "settle": 300,
     "expect": "/every test passes/.test(document.querySelector('.tv-goal-text').textContent) && /1 check/.test(document.querySelector('.tv-goal-said').textContent)"},
    {"name": "14t8ia-rests", "wait": ".tv-box .ag-send[aria-label=Send]", "timeout": 60000, "settle": 600},
    {"name": "14t8ib-edit", "click": ".tv-goal [aria-label='Edit the goal']", "settle": 200,
     "expect": "document.querySelector('.tv-box textarea').value.startsWith('/goal every test')"},
    {"name": "14t8ic-emptied", "run": "document.querySelector('.tv-box textarea').select()", "press": "Backspace", "settle": 200},
    # Another turn leaves the code already shown as it was: what is selected
    # there stays selected.
    {"name": "14t8id-clear", "run": "window.__code = document.querySelector('.tv-events .md-code .code-t').firstChild",
     "click": ".tv-goal [aria-label='Clear the goal']", "settle": 3000, "wait": ".tv-box .ag-send[aria-label=Send]", "timeout": 60000,
     "expect": "!document.querySelector('.tv-goal') && window.__code.isConnected"},
    # The end stays in sight, with the box, whatever comes there late.
    {"name": "14t8ie-grew", "wait": ".tp-events[data-live=no]", "timeout": 60000,
     "run": "window.__off = () => { const l = document.querySelector('.tv-events'); return l.scrollHeight - l.scrollTop - l.clientHeight; };"
            " document.querySelector('.tv-tail').style.paddingBottom = '140px'", "settle": 200,
     "expect": "window.__off() < 24"},
    # A wheel turned down at the end does not leave it.
    {"name": "14t8ie1-down", "run": "(() => { const l = document.querySelector('.tv-events'), t = document.querySelector('.tv-tail'); l.dispatchEvent(new WheelEvent('wheel', { deltaY: 40, bubbles: true })); t.style.paddingBottom = '20px'; void l.scrollHeight; requestAnimationFrame(() => (t.style.paddingBottom = '200px')); })()", "settle": 200,
     "expect": "window.__off() < 24"},
    # Someone reading further up is left there, also when the page is drawn
    # again before their scroll is told: a key in the box draws it.
    {"name": "14t8if-up", "run": "(() => { const l = document.querySelector('.tv-events'), b = document.querySelector('.tv-box textarea');"
            " const put = (v) => { Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(b, v); b.dispatchEvent(new Event('input', { bubbles: true })); };"
            " l.dispatchEvent(new WheelEvent('wheel', { deltaY: -300, bubbles: true })); l.scrollTop -= 300; put('a'); put(''); })()", "settle": 200,
     "expect": "window.__off() > 200"},
    {"name": "14t8ig-stays", "run": "window.__top = document.querySelector('.tv-events').scrollTop; document.querySelector('.tv-tail').style.paddingBottom = '280px'", "settle": 200,
     "expect": "Math.abs(document.querySelector('.tv-events').scrollTop - window.__top) < 1"},
    # Its lines are no whole number of pixels high from here on, as on a Mac.
    {"name": "14t8ih-end", "run": "(() => { const l = document.querySelector('.tv-events'); document.querySelector('.tv-tail').style.paddingBottom = '';"
            " window.__sheet = document.head.appendChild(document.createElement('style')); window.__sheet.textContent = '.tp-events .tp-say-text { line-height: 22.3px }'; l.scrollTop = l.scrollHeight; })()", "settle": 200,
     "expect": "window.__off() < 24"},
    # A little way up, the box still in sight and the keyboard in it. Made
    # smaller, the window goes on showing the box: the second look reads that.
    {"name": "14t8ih1-near", "run": "(() => { const l = document.querySelector('.tv-events'); document.querySelector('.tv-box textarea').focus({ preventScroll: true });"
            " l.dispatchEvent(new WheelEvent('wheel', { deltaY: -60, bubbles: true })); l.scrollTop -= 60; window.__top = l.scrollTop; })()", "settle": 200,
     "expect": "window.__off() > 24 && document.activeElement.matches('.tv-box textarea')"},
    # A file beside it opened and closed again leaves the lines where they were
    # read, so close to the end too. What is said at the end is there at once: it
    # came a moment later, and the page had gone on to its end.
    # On the Mac the reply box can take focus before the new page gets its
    # first resize. Give it focus in that order even on a slower machine.
    {"name": "14t8ih1a-file", "click": ".tv-side .rt-row >> text=checkout.py", "wait": ".file-tab.is-on >> text=checkout.py", "settle": 500,
     "run": """new MutationObserver((_, watch) => {
       const box = document.querySelector('.task-view .tv-box textarea');
       if (box) {
         watch.disconnect();
         box.focus({preventScroll: true});
       }
     }).observe(document.body, {childList: true, subtree: true})"""},
    {"name": "14t8ih1b-closed", "click": ".file-tab.is-on .file-tab-x", "wait": ".task-view .tv-box", "settle": 800,
     "expect": "!document.querySelector('.file-tab') && Math.abs(document.querySelector('.tv-events').scrollTop - window.__top) < 1"},
    # Where its box stands was told by a scroll alone, and a conversation that
    # fits whole never scrolls. This one was seen last with the box out of sight.
    # Opened again it has the keyboard there, and a window made smaller goes on
    # showing it: the second look reads that.
    {"name": "14t8ih1c-start", "run": "(() => { const l = document.querySelector('.tv-events'); l.dispatchEvent(new WheelEvent('wheel', { deltaY: -60, bubbles: true })); l.scrollTop = 0; })()", "settle": 200,
     "expect": "window.__off() > 200"},
    {"name": "14t8ih1d-left", "press": "Meta+i", "wait": ".inbox", "settle": 200,
     "run": "window.__sheet.textContent = '.tv-events > :not(.tv-tail, :first-child) { display: none } .tv-events > :first-child { height: 500px }'"},
    {"name": "14t8ih1e-whole", "click": ".sb-task:has-text('AUTUMN')", "wait": ".task-view .tv-box", "settle": 400,
     "expect": "((l) => l.scrollHeight - l.clientHeight)(document.querySelector('.tv-events')) < 2 && document.activeElement.matches('.tv-box textarea')"},
    {"name": "14t8ih2-end", "run": "(() => { const l = document.querySelector('.tv-events'); window.__sheet.remove(); l.scrollTop = l.scrollHeight; })()", "settle": 200,
     "expect": "window.__off() < 24"},
    # What is unfolded at the end opens under the line that was clicked.
    {"name": "14t8ii-line", "run": "window.__head = [...document.querySelectorAll('.tv-events .tp-group-head')].pop(); window.__at = window.__head.getBoundingClientRect().top; window.__head.click()", "settle": 300,
     "expect": "window.__head.getAttribute('aria-expanded') === 'true' && window.__off() > 24 && Math.abs(window.__head.getBoundingClientRect().top - window.__at) < 1"},
    {"name": "14t8ij-folded", "run": "window.__head.click()", "settle": 300, "expect": "window.__head.getAttribute('aria-expanded') === 'false'"},
    # ⌘↩ sends the words to a new task that goes on from this one.
    # A reply can be forked: what is written then goes to a task that starts there.
    {"name": "14t8a-offer", "hover": ".tp-say:has(> .tp-fork)", "settle": 200,
     "expect": "document.querySelectorAll('.tp-fork').length >= 2"},
    # The box that the keyboard goes to stands whole in the window: WebKit had
    # brought its first line to the very foot, under the bar.
    {"name": "14t8b-from", "click": ".tp-fork", "wait": ".tv-fork", "settle": 200,
     "expect": "document.activeElement.matches('.tv-box textarea') && /earlier reply/.test(document.querySelector('.tv-fork').textContent)"
               " && ((b, l) => b.top >= l.top && b.bottom <= l.bottom)(document.querySelector('.tv-box').getBoundingClientRect(), document.querySelector('.tv-events').getBoundingClientRect())"},
    {"name": "14t8c-not", "click": ".tv-fork .tv-quote-x", "settle": 200, "expect": "!document.querySelector('.tv-fork')"},
    # A setting is chosen from the box: its values are listed, and nothing is sent.
    {"name": "14t8j-model", "click": ".tv-box textarea", "type": "/mo", "wait": ".ag-menu-item >> text=/model", "settle": 200,
     "expect": "document.querySelector('.ag-menu-item.is-on mark').textContent === 'mo' && !!document.querySelector('.ag-menu-about')"
               " && ((r) => r.top > 36 && r.bottom < innerHeight - 30)(document.querySelector('.ag-menu').getBoundingClientRect())"},
    {"name": "14t8k-values", "press": "Enter", "wait": ".ag-menu[data-kind=set] >> text=Haiku", "settle": 200,
     "expect": "/Fastest/.test(document.querySelector('.ag-menu').textContent)"
               # And nothing pushes the page sideways.
               " && ((q) => { const w = q.getBoundingClientRect().right; window.__now = [q.scrollWidth, q.clientWidth, q.scrollLeft, ...[...q.querySelectorAll('*')].filter((x) => x.getBoundingClientRect().right > w).slice(0, 3).map((x) => x.className)]; return q.scrollWidth <= q.clientWidth; })(document.querySelector('.tv-events'))"},
    {"name": "14t8l-pick", "type": "hai", "press": "Enter", "wait": ".tv-by >> text=Haiku", "timeout": 20000, "settle": 200,
     "expect": "document.querySelector('.tv-box textarea').value === '' && !document.querySelector('.tv-by [aria-label^=Effort]')"},
    # In a mode that asks, the agent waits for a yes, with the lines it would
    # change, in the place of the box.
    {"name": "14t8m-manual", "type": "/mode man", "press": "Enter", "wait": ".tv-by >> text=Manual", "timeout": 20000, "settle": 200},
    {"name": "14t8n-asks", "type": "Please add EASTER too", "press": "Enter", "wait": ".tp-ask", "timeout": 60000, "settle": 500,
     "expect": "/wants to change shop.pricing.py/.test(document.querySelector('.tp-ask').textContent) && !!document.querySelector('.tp-ask .diff-row.is-add')"
               " && /asks for your OK/.test(document.querySelector('.tv-head').textContent)"
               " && document.activeElement.matches('.tp-ask') && document.querySelector('.tv-box').dataset.away === 'yes'"},
    # An Enter meant for a message answers nothing.
    {"name": "14t8n0-enter", "press": "Enter", "settle": 1200,
     "expect": "!!document.querySelector('.tp-ask [data-answer=yes]:not(:disabled)')"},
    # It is in sight, and whole, wherever the conversation is scrolled.
    {"name": "14t8n0a-above", "hover": ".tv-events", "run": "(async () => { const l = document.querySelector('.tv-events'); l.dispatchEvent(new WheelEvent('wheel', { deltaY: -900, bubbles: true })); l.scrollTop = 0; })()", "settle": 500,
     "expect": "((l, a) => l.scrollTop === 0 && l.scrollHeight > l.clientHeight + 200 && Math.abs(a.getBoundingClientRect().bottom - l.getBoundingClientRect().bottom) < 2"
               " && a.contains(document.elementFromPoint(a.getBoundingClientRect().left + 60, a.getBoundingClientRect().top + 20)))(document.querySelector('.tv-events'), document.querySelector('.tp-ask'))"},
    # What is typed still goes to the box, which stands under it meanwhile.
    {"name": "14t8n0b-write", "type": "and the docs", "settle": 300,
     "expect": "((t) => t.value === 'and the docs' && document.activeElement === t && !t.form.dataset.away)(document.querySelector('.tv-box textarea')) && !!document.querySelector('.tp-ask')"},
    # With a file open beside it, Esc closes the file and answers nothing.
    {"name": "14t8n0c-file", "click": ".tv-side .tv-file >> text=pricing.py", "wait": ".tv-file-pane", "timeout": 20000, "settle": 500},
    {"name": "14t8n0d-shut", "run": "document.querySelector('.tp-ask').focus()", "press": "Escape", "settle": 500,
     "expect": "!document.querySelector('.tv-file-pane') && !!document.querySelector('.tp-ask [data-answer=yes]:not(:disabled)')"},
    # The same with a file over the conversation. However narrow that leaves
    # it, every answer and the stop are in sight.
    {"name": "14t8n0e-over", "click": ".tv-side .rt-row >> text=checkout.py", "wait": ".window-body[data-over] .agent-panel .tp-ask", "timeout": 20000, "settle": 500},
    {"name": "14t8n0f-narrow", "drag": [".file-edge", -900], "settle": 300,
     "expect": "((list, row) => list.width < 330 && [...row.querySelectorAll('button')].filter((b) => { const x = b.getBoundingClientRect(); return x.width > 0 && x.left >= list.left && x.right <= list.right; }).length === 4)"
               "(document.querySelector('.agent-panel .tp-events').getBoundingClientRect(), document.querySelector('.agent-panel .tp-ask-row'))"},
    {"name": "14t8n0g-usual", "run": "document.querySelector('.file-edge').dispatchEvent(new MouseEvent('dblclick', {bubbles: true})); document.querySelector('.agent-panel .tp-ask').focus()", "settle": 200},
    {"name": "14t8n0h-back", "press": "Escape", "wait": ".task-view .tp-ask", "timeout": 20000, "settle": 500,
     "expect": "!document.querySelector('.window-body[data-over]') && !!document.querySelector('.tp-ask [data-answer=yes]:not(:disabled)')"},
    # The Esc that closes a menu does not also answer, nor stop the agent.
    {"name": "14t8n1-menu", "click": ".tv-by [aria-label^=Mode]", "wait": ".mp-menu >> text=Never asks", "settle": 200},
    {"name": "14t8n2-esc", "press": "Escape", "settle": 1500,
     "expect": "!document.querySelector('.mp-menu') && !!document.querySelector('.tp-ask [data-answer=yes]:not(:disabled)')"},
    # The arrows choose an answer and Enter gives it. The box is back with
    # the words it held.
    {"name": "14t8n3-choose", "run": "document.querySelector('.tp-ask').focus()", "press": "ArrowRight", "settle": 200,
     "expect": "document.activeElement.matches('[data-answer=yes]')"},
    {"name": "14t8o-allowed", "press": "Enter", "wait": "text=Added EASTER", "timeout": 60000, "settle": 1500,
     "expect": "!document.querySelector('.tp-ask') && ((t) => t.value === 'and the docs' && document.activeElement === t && !t.form.dataset.away)(document.querySelector('.tv-box textarea'))"},
    {"name": "14t8o1-select", "press": "ControlOrMeta+a", "settle": 50},
    {"name": "14t8o2-clear", "press": "Backspace", "settle": 100, "expect": "document.querySelector('.tv-box textarea').value === ''"},
    {"name": "14t8p-modes", "click": ".tv-by [aria-label^=Mode]", "wait": ".mp-menu >> text=Never asks", "settle": 200},
    {"name": "14t8q-auto", "click": ".mp-menu >> text=risky steps", "wait": ".tv-by >> text=Auto", "timeout": 20000, "settle": 200},
    # A long conversation has its own contents: a click goes to a message, and
    # what followed each folds to its answer.
    # The agent's last words come before its turn is over, which changes what
    # stands below them and what can be folded.
    {"name": "14t8j1-contents", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 200,
     "expect": "!!document.querySelector('.tv-contents .tv-file[aria-current]') && document.querySelectorAll('.tv-contents li').length === document.querySelectorAll('.tp-events > [data-turn]').length"},
    {"name": "14t8j2-first", "run": "document.querySelector('.tv-contents .tv-file').click()", "settle": 400,
     "expect": "((e, l) => e.top >= l.top - 1 && e.top < l.top + 40)(document.querySelector('.tp-events > [data-turn]').getBoundingClientRect(), document.querySelector('.tp-events').getBoundingClientRect())"
               " && document.querySelector('.tv-contents li .tv-file').hasAttribute('aria-current')"},
    # It stays the one being read when the browser tells of the scroll late.
    {"name": "14t8j2-late", "run": "document.querySelector('.tp-events').dispatchEvent(new Event('scroll'))", "settle": 200,
     "expect": "document.querySelector('.tv-contents li .tv-file').hasAttribute('aria-current')"},
    # While an answer runs past the top, its question stays there in a line,
    # and opens all of them with what came of each.
    {"name": "14t8j2a-head", "run": "((l) => { const m = l.querySelectorAll(':scope > [data-turn]')[1]; l.scrollTop += m.getBoundingClientRect().bottom - l.getBoundingClientRect().top + 4; })(document.querySelector('.tp-events'))",
     "wait": ".tp-head-words", "settle": 200,
     "expect": "/^2 of/.test(document.querySelector('.tp-head-all').textContent) && !document.querySelector('.tp-head-all').offsetParent && Math.abs(document.querySelector('.tp-head').getBoundingClientRect().top - document.querySelector('.tp-events').getBoundingClientRect().top) < 1"},
    # The side pane lists them already; put away, the line has them.
    {"name": "14t8j2b-away", "click": "[aria-label='Hide the docs and files']", "wait": ".tp-head-all", "settle": 300,
     "expect": "!document.querySelector('.tv-contents')"},
    {"name": "14t8j2b-all", "click": ".tp-head-all", "wait": ".tp-head-menu", "settle": 200,
     "expect": "document.querySelectorAll('.tp-head-row').length === document.querySelectorAll('.tp-events > [data-turn]').length"},
    {"name": "14t8j2c-first", "click": ".tp-head-row", "settle": 400, "expect": "!document.querySelector('.tp-head') && !document.querySelector('.tp-head-menu')"},
    {"name": "14t8j2d-back", "click": "[aria-label='Show the docs and files']", "wait": ".tv-contents", "settle": 300},
    {"name": "14t8j3-fold", "run": "window.__tall = document.querySelector('.tp-events').scrollHeight; document.querySelector('.tv-contents h3 button').click()",
     "wait": ".tp-rest", "settle": 300,
     "expect": "document.querySelector('.tp-events').scrollHeight < window.__tall && document.querySelectorAll('.tp-events > [data-turn]').length === document.querySelectorAll('.tv-contents li').length"},
    {"name": "14t8j4-one", "run": "window.__at = document.querySelector('.tp-rest').previousElementSibling.getBoundingClientRect().top; window.__was = document.querySelectorAll('.tp-rest').length; document.querySelector('.tp-rest button').click()",
     "settle": 300, "expect": "document.querySelectorAll('.tp-rest').length === window.__was - 1"},
    {"name": "14t8j5-whole", "run": "document.querySelector('.tv-contents h3 button').click()", "settle": 300,
     "expect": "!document.querySelector('.tp-rest') && document.querySelector('.tp-events').scrollHeight === window.__tall"},
    {"name": "14t8j6-next", "run": "document.activeElement.blur()", "press": "Meta+Shift+ArrowDown", "settle": 300,
     "expect": "!document.querySelector('.tv-contents li .tv-file').hasAttribute('aria-current')"},
    {"name": "14t9-type", "click": ".tv-box textarea", "type": "Please add SUMMER too, and ask your parent which codes it has", "settle": 100},
    {"name": "14t10-fork", "press": "Meta+Enter", "wait": "text=forked from", "timeout": 60000, "settle": 300,
     "expect": "document.querySelector('.tp-say').textContent.includes('SUMMER')"},
    # A thread writes to another: both show the message, and the one at rest goes on.
    {"name": "14t10a-wrote", "wait": ".tp-letter[data-way=sent]", "timeout": 60000, "settle": 300,
     "expect": "!document.querySelector('.tp-letter[data-held]') && !!document.querySelector('.tp-letter-text em') && new Set([...document.querySelectorAll('.sb-task[data-task]')].map((x) => x.dataset.task)).size === document.querySelectorAll('.sb-task[data-task]').length"},
    {"name": "14t11-back", "click": ".tp-letter .sb-link", "wait": ".tp-letter[data-way=heard]", "timeout": 60000, "settle": 300,
     "expect": "/SUMMER/.test(document.querySelector('.tp-letter .sb-link').textContent)"},
    # The parent answers and comes to rest. The key to send is there before
    # its turn has begun as well as after it, so the wait is for the answer: a
    # thread at work has two rows in its menu and not the five that the next
    # step counts, and a turn that began late failed that step on the Mac.
    {"name": "14t11a-answered", "wait": ".tv-events[data-live=no] >> text=Added SUMMER", "timeout": 60000, "settle": 1500,
     "expect": "!!document.querySelector('.tv-box .ag-send[aria-label=Send]')"},
    # A fork can go to both kinds of agent; the other kind is handed the talk.
    # A menu holds the focus until a row does, and is not ringed for it.
    {"name": "14t11b-forks", "click": "[aria-label=\"More for this thread\"]", "wait": "[role=menu]", "settle": 250,
     "expect": "getComputedStyle(document.querySelector('[role=menu]')).outlineStyle === 'none' && " + bar
               + f" && document.querySelectorAll('[role=menuitem]').length > 2 && {listed} && {square} && {cornered} && {face}"},
    {"name": "14t11b1-fork", "click": "[role=menuitem] >> text=Fork into a new thread", "wait": ".new-task .fork-takers", "settle": 200},
    {"name": "14t11c-both", "click": ".fork-takers >> text=Codex", "settle": 200,
     "expect": "document.querySelectorAll('.fork-takers [aria-pressed=true]').length === 2 && /hands\\s+over/.test(document.querySelector('.new-task').textContent)"},
    {"name": "14t11d-not", "press": "Escape", "settle": 300, "expect": "!document.querySelector('.new-task')"},
    {"name": "14u-dropped", "click": ".tv-box textarea", "type": "What if the line is dropped?", "settle": 100},
    {"name": "14v-waits", "press": "Enter", "wait": ".tp-wait[data-live=yes]", "timeout": 60000, "settle": 100,
     "expect": "/Connection lost; trying again .[23] of 10/.test(document.querySelector('.tp-wait').textContent)"},
    # Back again, it thinks: the line above it no longer says that it is away.
    {"name": "14v1-is-back", "wait": ".tp-thinking[data-doing=thinking]", "timeout": 60000, "settle": 0,
     "expect": "document.querySelector('.tp-wait').dataset.live === 'no' && /carried on by itself/.test(document.querySelector('.tp-wait').textContent)"},
    {"name": "14w-went-on", "wait": ".tp-events[data-live=no] .tp-wait[data-live=no]", "timeout": 60000, "settle": 2500,
     "expect": "/carried on by itself/.test(document.querySelector('.tp-wait').textContent)"
               " && document.querySelectorAll('.tp-wait').length === 1 && !document.querySelector('.tp-say[data-kind=error]')"},
    # Work handed to subagents: a line each, which opens all that one did.
    {"name": "14w1-subagents", "click": ".tv-box textarea", "type": "Have subagents look at where prices round", "settle": 100},
    {"name": "14w2-at-work", "press": "Enter", "wait": ".tp-handed[data-live=yes] >> nth=1", "timeout": 60000, "settle": 300},
    # The sidebar lists them under their thread, at work as it is.
    {"name": "14w2a-listed", "wait": ".app-sidebar [data-subagent] >> nth=1", "timeout": 20000, "settle": 100,
     "expect": "[...document.querySelectorAll('.app-sidebar [data-subagent]')].some((x) => /Find where prices round/.test(x.textContent) && x.querySelector('.is-working'))"
               " && /subagent/.test(document.querySelector('.tp-thinking[data-doing=subagent]')?.textContent ?? '')"},
    {"name": "14w3-inside", "click": ".tp-handed >> text=Find where prices round", "wait": ".sub-view .tp-handed", "timeout": 60000, "settle": 300,
     "expect": "/Working/.test(document.querySelector('.sub-about').textContent) && /Say which of them round/.test(document.querySelector('.sub-asked').textContent)"
               " && /I'll start with the prices/.test(document.querySelector('.sub-view').textContent)"
               " && !/notes agree/.test(document.querySelector('.sub-view').textContent)"
               " && (() => { const v = document.querySelector('.sub-view').getBoundingClientRect(), l = document.querySelector('.tv-log > .tp-events').getBoundingClientRect(); return Math.abs(v.top - l.top) < 1 && v.right <= document.querySelector('.tv-side').getBoundingClientRect().left + 1 && Math.abs(v.height - l.height) < 1; })()"},
    {"name": "14w4-deeper", "click": ".sub-view .tp-handed", "wait": ".sub-view .sub-view >> text=ls test", "timeout": 60000, "settle": 300,
     "expect": "((x) => x.length === 1 && x[0].dataset.depth === '2' && /Read the tests/.test(x[0].textContent))([...document.querySelectorAll('.sb-task[data-current=yes]')])"},
    {"name": "14w5-up", "press": "Escape", "settle": 300,
     "expect": "document.querySelectorAll('.sub-view').length === 1"},
    {"name": "14w6-answered", "wait": ".sub-view >> text=Nothing rounds", "timeout": 60000, "settle": 1200,
     "expect": "!/Working/.test(document.querySelector('.sub-about').textContent) && (document.querySelector('.sub-view').textContent.match(/Nothing rounds/g) || []).length === 1"},
    {"name": "14w7-back", "press": "Escape", "settle": 300,
     "expect": "!document.querySelector('.sub-view') && document.activeElement.matches('.tp-handed')"},
    {"name": "14w8-rests", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "!document.querySelector('.tp-handed[data-live=yes]') && [...document.querySelectorAll('.tp-events')].pop().querySelectorAll('.tp-handed').length === 2 && !/Stopped/.test([...document.querySelectorAll('.tp-say')].pop().textContent)"},
    # From the sidebar too, straight to one that another one started.
    {"name": "14w8a-from-side", "click": ".app-sidebar [data-subagent][data-depth='2']", "wait": ".sub-view .sub-view", "settle": 300,
     "expect": "((l) => [...document.querySelectorAll('.sub-view')].every((v) => Math.abs(v.getBoundingClientRect().width - l.getBoundingClientRect().width) < 1))(document.querySelector('.tv-log > .tp-events'))"
               " && [...document.querySelectorAll('.app-sidebar [data-subagent]')].every((x) => x.querySelector('.is-done'))"},
    {"name": "14w8b-up", "press": "Escape", "settle": 300, "expect": "document.querySelectorAll('.sub-view').length === 1"},
    {"name": "14w8c-out", "press": "Escape", "settle": 300,
     "expect": "!document.querySelector('.sub-view') && document.querySelectorAll('.sb-task[data-current=yes]').length === 1 && !document.querySelector('[data-subagent][data-current=yes]')"},
    # One cut off with its run stays so: the next turn does not bring it back.
    {"name": "14w9-again", "click": ".tv-box textarea", "type": "Have subagents slowly look once more", "settle": 100},
    {"name": "14w9a-at-work", "press": "Enter", "wait": ".tp-handed[data-live=yes] >> nth=1", "timeout": 60000, "settle": 300},
    {"name": "14w9b-stopped", "press": "Escape", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "[...document.querySelectorAll('.tp-handed')].slice(-2).every((x) => x.dataset.live === 'no' && /did not finish/.test(x.textContent))"},
    {"name": "14w9c-next", "click": ".tv-box textarea", "type": "Now slowly add AUTUMN", "settle": 100},
    {"name": "14w9d-working", "press": "Enter", "wait": ".tp-events[data-live=yes] .tp-thinking", "timeout": 30000, "settle": 300,
     "expect": "!document.querySelector('.tp-handed[data-live=yes]') && [...document.querySelectorAll('.tp-handed')].slice(-2).every((x) => /did not finish/.test(x.textContent))"},
    # What the window reads on a timer is not asked again before it is answered.
    {"name": "14w9d1-slow", "run": "window.__HELD__ = []; window.__MOCK_HOLD__ = '^GET .*/(annotations|revisions|doc-updates)$'", "settle": 6000,
     "expect": "window.__HELD__.length > 0 && new Set(window.__HELD__).size === window.__HELD__.length"},
    {"name": "14w9d2-answered", "run": "window.__MOCK_HOLD__ = ''", "settle": 200},
    {"name": "14w9e-stops", "press": "Escape", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500},
    # Subagents that ask: each says which it is, and is answered in the thread
    # or on its own page, one at a time. A question cut off with its run is not
    # asked again.
    {"name": "14wa-manual", "click": ".tv-box textarea", "type": "/mode man", "press": "Enter", "wait": ".tv-by >> text=Manual", "timeout": 20000, "settle": 200},
    {"name": "14wa1-ask", "type": "Have subagents check the prices again", "press": "Enter", "wait": ".tp-ask-count", "timeout": 60000, "settle": 400,
     "expect": "((asks) => asks.length === 1 && /The subagent Find where prices round wants to run this/.test(asks[0].textContent) && /1 of 2/.test(asks[0].textContent))([...document.querySelectorAll('.tp-ask')])"
               " && /asks for your OK/.test(document.querySelector('.tv-head').textContent)"},
    # The conversation stays at its end through it, and after the answer.
    {"name": "14wa1a-next", "click": ".tp-ask [aria-label='The next request']", "settle": 300,
     "expect": f"/The subagent Check the notes on discounts wants.*2 of 2.*touch notes.txt/s.test(document.querySelector('.tp-ask').textContent) && {at_end}"},
    # Esc says no to the one shown; the agent goes on, and still asks the other.
    {"name": "14wa1b-esc", "press": "Escape", "wait": "text=You said no to: touch notes.txt", "timeout": 20000, "settle": 500,
     "expect": f"/The subagent Find where prices round/.test(document.querySelector('.tp-ask').textContent) && !document.querySelector('.tp-ask-count') && document.querySelector('.tv-events').dataset.live === 'yes' && {at_end}"},
    {"name": "14wa2-stopped", "click": ".tp-ask [aria-label=Stop]", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "!document.querySelector('.tp-ask') && !document.querySelector('.tv-box').dataset.away"},
    {"name": "14wa3-again", "click": ".tv-box textarea", "type": "Have subagents check them once more", "press": "Enter", "wait": ".tp-ask-count", "timeout": 60000, "settle": 400,
     "expect": "document.querySelectorAll('.tp-ask').length === 1"},
    {"name": "14wa4-page", "run": "[...document.querySelectorAll('.tp-handed[data-live=yes]')][0].click()", "wait": ".sub-view .tp-ask", "settle": 300,
     "expect": "document.querySelectorAll('.sub-view .tp-ask').length === 1 && /This subagent wants to run/.test(document.querySelector('.sub-view .tp-ask').textContent) && /Waits for your OK/.test(document.querySelector('.sub-about').textContent)"
               " && document.activeElement.matches('.sub-view .tp-ask')"},
    # Esc goes back from there, and answers nothing.
    {"name": "14wa4a-back", "press": "Escape", "settle": 400,
     "expect": "!document.querySelector('.sub-view') && /1 of 2/.test(document.querySelector('.tp-ask').textContent)"},
    {"name": "14wa4b-page", "run": "[...document.querySelectorAll('.tp-handed[data-live=yes]')][0].click()", "wait": ".sub-view .tp-ask", "settle": 300},
    {"name": "14wa5-allowed", "click": ".sub-view .tp-ask button >> text=Allow", "settle": 900,
     "expect": "!document.querySelector('.sub-view .tp-ask') && /asks for your OK in the thread/.test(document.querySelector('.sub-waits').textContent)"},
    {"name": "14wa6-other", "click": ".sub-waits", "settle": 400,
     "expect": "!document.querySelector('.sub-view') && document.querySelectorAll('.tp-ask').length === 1"},
    {"name": "14wa7-no", "click": ".tp-ask button >> text=Don", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "!document.querySelector('.tp-ask') && (document.querySelector('.tv-log').textContent.match(/You said no to: touch notes.txt/g) || []).length === 2"},
    # A long conversation lays out only what is near the window. It looks the
    # same, jumps land on their message, and nothing is cut off beside a step.
    {"name": "14wb-long", "run": "localStorage.setItem('codenib.long', '3'); location.reload()", "wait": ".tp-events[data-long] .tp-fork", "timeout": 30000, "settle": 1500,
     "expect": "((q) => q.scrollWidth <= q.clientWidth && [...q.querySelectorAll(':scope > .tp-say > :is(.tp-fork, .tp-fold)')].every((b) => { const a = b.getBoundingClientRect(), c = b.parentElement.getBoundingClientRect(); return a.left >= c.left && a.right <= c.right; }))(document.querySelector('.tp-events'))"},
    {"name": "14wb1-jump", "run": "document.querySelectorAll('.tv-contents .tv-file')[1].click()", "settle": 500,
     "expect": "((e, l) => Math.abs(e.top - l.top - 16) < 2)(document.querySelectorAll('.tp-events > [data-turn]')[1].getBoundingClientRect(), document.querySelector('.tp-events').getBoundingClientRect())"},
    {"name": "14wb2-usual", "run": "localStorage.removeItem('codenib.long'); location.reload()", "wait": ".tp-events:not([data-long]) .tp-fork", "timeout": 30000, "settle": 800},
    # A new version is one line in the sidebar: downloaded on a click, and the
    # app restarts on the next.
    {"name": "14wc-none", "run": "window.__MENU__('check-updates')", "wait": "text=CodeNib is up to date", "settle": 200, "expect": "!document.querySelector('.sb-update')"},
    {"name": "14wc1-found", "run": "window.__UPDATE__ = { version: '0.9.0', page: 'https://github.com', installs: true }; window.__MENU__('check-updates')", "wait": ".sb-update >> text=Update to 0.9.0", "settle": 300},
    {"name": "14wc2-ready", "click": ".sb-update", "wait": ".sb-update >> text=Restart to update", "settle": 200, "expect": "!window.__RESTARTED__"},
    {"name": "14wc3-restart", "click": ".sb-update", "settle": 200, "expect": "window.__RESTARTED__ === true"},
    # What waited for an agent when the app quit is in that thread's box again.
    {"name": "14wd-thread", "click": ".sb-task >> nth=0", "wait": ".tv-box textarea", "settle": 400},
    {"name": "14wd1-quit", "run": "localStorage.setItem('codenib.unheard', JSON.stringify([[JSON.parse(localStorage.getItem('codenib.last-view')).task, 'Kept for later']])); location.reload()",
     "wait": ".tv-box textarea", "timeout": 30000, "settle": 800,
     "expect": "document.querySelector('.tv-box textarea').value === 'Kept for later' && !localStorage.getItem('codenib.unheard')"},
    {"name": "14wd2-clear", "run": "localStorage.removeItem('codenib.unsent')", "wait": ".tv-box textarea"},
    # A thread deleted since the window was last open: its project's start page
    # opens in its place, without a word, and Back does not lead to it.
    {"name": "14we-deleted", "local": {"kind": "task", "repo": repo, "task": "01AAAAAAAAAAAAAAAAAAAAAAAA"}, "reload": True, "wait": ".start textarea", "settle": 500,
     "expect": "!/thread was deleted/.test(document.body.textContent) && !/no longer here/.test(document.body.textContent) && !/01AAAA/.test(localStorage.getItem('codenib.last-view'))"},
    # It was the one beside the files too: closing the last file does not lead
    # back to it either.
    {"name": "14we0-beside", "run": "localStorage.setItem('codenib.agent-talks', JSON.stringify({" + json.dumps(repo).replace('"', "'") + ": '01AAAAAAAAAAAAAAAAAAAAAAAA'})); localStorage.setItem('codenib.last-view', JSON.stringify({kind: 'files', repo: " + json.dumps(repo).replace('"', "'") + ", page: '', file: 'shop/pricing.py'})); localStorage.setItem('codenib.agent-open', 'true'); location.reload()", "wait": ".file-tab", "timeout": 30000, "settle": 1500},
    {"name": "14we0a-close", "run": "(async () => { for (let b; (b = document.querySelector('.file-tab button[aria-label^=\"Close\"]')); ) { b.click(); await new Promise((r) => setTimeout(r, 300)); } })()", "wait": ".start textarea", "settle": 2500,
     "expect": "!/thread was deleted/.test(document.body.textContent) && !/01AAAA/.test(localStorage.getItem('codenib.agent-talks') || '')"},
    # An answer from before a change comes after the list read since: the
    # threads stay.
    {"name": "14we1-late", "run": "window.__CHANGE__ = async () => { const row = (t) => [...document.querySelectorAll('.rt-row')].find((x) => x.textContent.trim().startsWith(t)); if (!row('pricing.py')) { row('shop').click(); await new Promise((ok) => setTimeout(ok, 400)); } row('pricing.py').click(); }; (async () => { const c = window.__TAURI__.core, real = c.invoke; const at = (a) => a && a.method === 'GET' && /\\/annotations$/.test(a.path); let held; c.invoke = async (cmd, a) => { const r = await real(cmd, a); if (held && at(a)) window.__TOLD__++; if (cmd === 'api' && at(a) && !held) { held = true; const now = Date.now; Date.now = () => now() + 16000; window.__now = () => { Date.now = now; }; window.__TOLD__ = 0; window.__CHANGE__(); await new Promise((ok) => setTimeout(ok, 9000)); return { ...r, tasks: [] }; } return r; }; window.__late = () => { c.invoke = real; window.__now(); }; })()",
     "settle": 30000, "expect": "window.__TOLD__ > 0 && document.querySelectorAll('.app-sidebar li:not(.sb-unsent) > .sb-task').length > 0 && (([sub]) => sub.querySelector('.status-mark, svg').getBoundingClientRect().left > document.querySelector('.app-sidebar li:not(.sb-unsent) > .sb-task:not([data-depth])').querySelector('.status-mark, svg').getBoundingClientRect().left + 8)(document.querySelectorAll('.app-sidebar .sb-task[data-depth]'))"},
    {"name": "14we2-again", "run": "window.__late(); document.querySelector('.app-sidebar li:not(.sb-unsent) > .sb-task').click()", "wait": ".tp-events .tp-fork", "settle": 500},
    # A subthread hangs from its thread by a line; folding that one keeps a
    # subthread which still waits for the person.
    {"name": "14we2a-tree", "expect": "!!document.querySelector('.sb-task[data-depth] .sb-tree[data-turn]') && document.querySelectorAll('.sb-fold').length === 1"},
    {"name": "14we2b-fold", "click": ".sb-fold", "settle": 200, "expect": "document.querySelector('.sb-fold').getAttribute('aria-expanded') === 'false' && !!document.querySelector('.sb-task[data-depth]')"},
    {"name": "14we2c-open", "click": ".sb-fold", "settle": 200, "expect": "document.querySelector('.sb-fold').getAttribute('aria-expanded') === 'true'"},
    # A thread started while its project still opens stays when the rest comes.
    {"name": "14we3-early", "run": "localStorage.setItem('codenib.mock-early', '1'); location.reload()", "wait": ".app-sidebar li:not(.sb-unsent) > .sb-task", "timeout": 30000, "settle": 9000,
     "expect": "window.__EARLY__ && document.querySelectorAll('.app-sidebar li:not(.sb-unsent) > .sb-task').length > 0 && !document.querySelector('.opening')"},
    {"name": "14we4-usual", "run": "localStorage.removeItem('codenib.mock-early'); location.reload()", "wait": ".tp-events .tp-fork", "timeout": 30000, "settle": 500},
    # An error in one page leaves the rest of the window standing. The report
    # is shown in full, without the home folder's name, before GitHub opens.
    {"name": "14wd-broken", "run": "window.__flat = Array.prototype.flatMap; Array.prototype.flatMap = function (...a) { if (this[0] && this[0].placeTitle !== undefined) throw new Error('no rows in /Users/me/code'); return window.__flat.apply(this, a); }; window.__MENU__('inbox')",
     "wait": ".window-main .report-page", "settle": 300, "allowErrors": True,
     "expect": "!!document.querySelector('.app-sidebar') && /no rows in ~.code/.test(document.querySelector('.report-text').textContent) && !/Users/.test(document.querySelector('.report-text').textContent)"},
    {"name": "14wd1-github", "click": "text=Continue on GitHub", "settle": 200,
     "expect": "((u) => u.host === 'github.com' && u.searchParams.get('template') === 'bug_report.yml' && /no rows/.test(u.searchParams.get('error')) && /0.1.0, macOS 15.1/.test(u.searchParams.get('environment')))(new URL(window.__OPENED__))"},
    {"name": "14wd2-again", "run": "Array.prototype.flatMap = window.__flat; [...document.querySelectorAll('.report-page button')].find((b) => /Try again/.test(b.textContent)).click()", "settle": 400,
     "expect": "!document.querySelector('.report-page') && document.querySelectorAll('.board .board-col').length === 4 && /^Board \\d+ needs? your attention$/.test(document.querySelector('.inbox-title').textContent)"},
    # Documents that point at code that is gone are one closed line in the
    # board's list, not a list of their own, and none is fixed before the person says so.
    {"name": "14wd2a-docs", "run": "window.__api = window.__TAURI__.core.invoke; window.__ASKED__ = []; const fix = (n, dir) => ({ id: 'f' + n, agent: 'claude-code', status: 'needs_review', created: n, edits: [{ path: dir + '/README.md' }], dropped: [], thread: { key: 'docs:' + n, source: 'docs', id: dir, title: dir + '/README.md', started: '', updated: new Date().toISOString(), requests: 0 } }); window.__TAURI__.core.invoke = async (cmd, args, o) => { const got = await window.__api(cmd, args, o); if (/doc-updates$/.test((args || {}).path || '')) { window.__ASKED__.push(args.method); if (args.method === 'GET') { got.proposals = [fix(1, 'experiments/results/a-very-long-experiment-name'), fix(2, 'notes'), { id: 'said', agent: 'claude-code', status: 'needs_review', created: 3, summary: 'Only `::selection` is worth keeping.', edits: [{ path: 'README.md', kind: 'gotcha', why: 'It hides `Input` text.', evidence: '', diff: '@@ -1 +1 @@\\n+new' }], dropped: [], thread: { key: 'codex:s1', source: 'codex', id: 's1', title: 'Name a thread', started: '', updated: new Date(Date.now() - 864e5).toISOString(), requests: 2 } }]; got.broken = [{ path: 'docs/moved.md', title: 'Moved', references: 2 }]; } } return got; }",
     "wait": ".board-source.is-docs", "timeout": 20000, "settle": 200,
     "expect": "((cards) => cards.length === 1 && !cards[0].draggable && /Doc update\\s· /.test(cards[0].textContent) && /From Codex/.test(cards[0].textContent) && !/README.md.*README.md/.test(document.querySelector('.board').textContent))([...document.querySelectorAll('.board-col[aria-label=Review] .board-card:has(.is-docs)')])"},
    {"name": "14wd2a1-list", "click": "[role=tab]:has-text('List')", "wait": ".inbox-broken", "settle": 200,
     "expect": "!document.querySelector('.inbox-broken').open && /3 documents point at code/.test(document.querySelector('.inbox-broken summary').textContent) && !window.__ASKED__.includes('POST')"},
    {"name": "14wd2b-docs-open", "click": ".inbox-broken summary", "settle": 300,
     "expect": "((rows) => rows.length === 3 && rows.every((r) => r.textContent.split('README.md').length <= 2) && /Fix$/.test(rows[2].textContent.trim()))([...document.querySelectorAll('.inbox-broken .task-row')])"},
    # What a thread taught: when it ended in words, and code words as code.
    {"name": "14wd2b1-taught", "click": ".task-title >> text=Name a thread", "wait": ".doc-update .doc-edit", "settle": 200,
     "expect": "((view) => /2 requests · ended yesterday$/.test(view.querySelector('.note-who').textContent.trim()) && view.querySelector('.review-sub code').textContent === '::selection' && view.querySelector('.doc-why code').textContent === 'Input' && !/`/.test(view.textContent))(document.querySelector('.doc-update'))"},
    {"name": "14wd2b2-inbox", "run": "window.__MENU__('go-back')", "wait": ".inbox-broken", "settle": 200},
    {"name": "14wd2c-docs-end", "run": "window.__TAURI__.core.invoke = window.__api; document.querySelector('.inbox-broken').open = false", "settle": 100},
    {"name": "14wd3-report", "run": "window.__MENU__('report-problem')", "wait": ".report-dialog", "settle": 300, "expect": "/macOS 15.1/.test(document.querySelector('.report-dialog .report-text').textContent)"},
    {"name": "14wd4-back", "press": "Escape", "settle": 200, "run": "window.__MENU__('go-back')", "expect": "!document.querySelector('.report-dialog')"},
    # What an agent proposes for the docs, what the person changed and has not
    # committed, and what did not open. No step had shown these pages, and they
    # kept an edge, boxes and keys of their own while every other page was
    # brought to the look: they are a review's head, cards, and keys in the bar.
    {"name": "14wf-taught", "run": opened({"kind": "docupdate", "id": "p1"}, made), "wait": ".doc-edit >> nth=1", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.doc-look', '.doc-why', '.doc-dropped')} && {bars} && {cornered}"
               f" && {keys('Write all 2 to the docs', 'Discard')} && document.querySelectorAll('.doc-edit > .rv-file').length === 2"
               # A document's words are words: only its marks are coloured.
               " && !document.querySelector('.doc-edit .hljs-keyword') && !!document.querySelector('.doc-edit .hljs-code')"
               # What to look at is amber. Red is for what failed.
               f" && {coloured('.doc-told .doc-look', '--warn')} && {coloured('.doc-edit .doc-look', '--warn')}"},
    {"name": "14wf1-skip", "click": ".doc-edit .rv-seen", "settle": 300,
     "expect": f"{keys('Write 1 of 2 to the docs', 'Discard')} && document.querySelectorAll('.doc-edit.is-skipped').length === 1"},
    # The old page has .doc-edit too. Wait for the broken reference in the
    # new proposal before checking its text and actions.
    {"name": "14wf2-fix", "run": opened({"kind": "docupdate", "id": "f1"}), "wait": ".doc-told li >> text=pricing.total_of", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.doc-told p', '.doc-told li', '.doc-why')} && {keys('Write it to the docs', 'Discard')}"
               " && !/`/.test([...document.querySelectorAll('.doc-look')].map((e) => e.textContent).join())"},
    {"name": "14wf3-failed", "run": opened({"kind": "docupdate", "id": "p3"}), "wait": ".review-failed", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.review-failed')} && {keys('Read it again')} && {coloured('.review-failed', '--danger')}"},
    {"name": "14wf4-reads", "run": opened({"kind": "docupdate", "id": "p2"}), "wait": ".doc-update .status-spin", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.review-sub')} && {keys()} && document.querySelectorAll('.doc-update .status-spin').length === 1"},
    {"name": "14wf5-improve", "run": opened({"kind": "revision", "id": "r1"}), "wait": ".revision-pair", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.revision-pair')} && {under} && {keys('Use the new paragraph', 'Discard')}"},
    {"name": "14wf5a-alone", "run": "window.__MENU__('toggle-task-pane')", "settle": 400, "expect": f"{edge('.review-title', '.revision-pair')} && {beside}"},
    {"name": "14wf5b-again", "run": "window.__MENU__('toggle-task-pane')", "settle": 400, "expect": under},
    # Your own edits: a row's letter is its mark, and which edits is a switch of the bar.
    {"name": "14wf6-edits", "run": opened({"kind": "uncommitted"}), "wait": ".uncommitted .hunk", "timeout": 20000, "settle": 500,
     "expect": f"{edge('.review-title', '.unc-file .mono', '.unc-docs h3', '.unc-docs .mono')} && {bars} && {cornered}"
               " && [...document.querySelectorAll('.unc-file')].every((r) => Math.abs(r.getBoundingClientRect().height - 28) <= 1)"
               " && document.querySelector('.toolbar .seg [role=radio][aria-checked=true]').textContent === 'Uncommitted'"
               f" && {coloured('.unc-file [data-kind=new]', '--ok')} && {coloured('.unc-file [data-kind=deleted]', '--danger')}"},
    {"name": "14wf7-branch", "click": ".toolbar .seg-option >> nth=1", "wait": ".unc-commits", "settle": 400, "expect": edge(".review-title", ".unc-commits")},
    # A project that opens, and one that did not, with what it said last.
    {"name": "14wf8-opening", "run": "window.__state = (status, error = '') => window.__TAURI__.core.invoke('repositories').then(([one]) => window.__MOCK_EMIT__('codenib://status', { ...one, status, error })); window.__state('starting')",
     "wait": ".opening-quiet", "settle": 700, "expect": edge(".opening-quiet > span")},
    {"name": "14wf9-stopped", "run": "for (const line of ['Views:', '  bm25           fresh (0.41s)', '  symbol_graph   stopped']) window.__MOCK_EMIT__('codenib://progress', { repo: " + json.dumps(repo).replace('"', "'") + ", line }); window.__state('failed', 'The index could not be read')",
     # The sidebar says it too, on the line of the threads' names and not past its rows.
     "wait": ".opening-log", "settle": 300, "expect": edge(".opening h1", ".opening .lead", ".opening-log")
               + " && ((note, side) => { const r = document.createRange(); r.selectNodeContents(note); const at = [...r.getClientRects()].filter((b) => b.width > 1);"
                 " return Math.abs(Math.min(...at.map((b) => b.left)) - side.left - 56) <= 1 && Math.max(...at.map((b) => b.right)) <= side.right - 8; })"
                 "(document.querySelector('.app-sidebar .sb-note.is-failed > span'), document.querySelector('.app-sidebar').getBoundingClientRect())"},
    {"name": "14wfa-said", "click": ".opening-log summary", "settle": 300, "expect": f"document.querySelector('.opening-log').open && {edge('.opening-log')}"},
    {"name": "14wfb-gone", "run": opened({"kind": "docupdate", "id": "nothing"}), "wait": ".empty-state", "timeout": 20000, "settle": 400, "expect": edge(".empty-state h2", ".empty-state p")},
    {"name": "14wfc-history", "run": opened({"kind": "replay"}, {"GET .*/replay": {"__error": "git log stopped: the repository has no commits"}}), "wait": ".empty-state", "timeout": 20000, "settle": 400,
     "expect": edge(".empty-state h2", ".empty-state p")},
    # A page seen before shows from its copy: one that does not open was never seen.
    {"name": "14wfd-page", "run": "Object.keys(localStorage).filter((k) => k.startsWith('codenib.page:')).forEach((k) => localStorage.removeItem(k)); " + opened({"kind": "page", "page": "doc--docs-pricing"}, {"GET .*/wiki/doc--": {"__error": "The page could not be read"}}), "wait": ".empty-state", "timeout": 20000, "settle": 400,
     "expect": f"{edge('.empty-state h2', '.empty-state p')} && {bars}"},
    {"name": "14wfe-end", "run": "localStorage.removeItem('codenib.mock-answers')", "settle": 100},
    # A workflow: the agents it starts, by phase, in one line of the thread.
    # The edge of the docs and files ends above the bar: it takes no click there.
    {"name": "14x-start", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start-row .status-mark", "settle": 500,
     "expect": "((edge, bar) => edge.bottom <= bar.top + 1)(document.querySelector('.side-edge').getBoundingClientRect(), document.querySelector('.start .composer-row button').getBoundingClientRect()) && " + os.environ["BELOW"]},
    {"name": "14x0-lately", "expect": "/^Last 7 days\\d+ threads? started: /.test(document.querySelector('.start-lately')?.textContent ?? '')"},
    {"name": "14x1-asked", "click": ".start textarea", "type": "Run a workflow over how a price is worked out", "press": "Enter",
     "wait": ".tp-handed[data-live=yes] >> text=Check how the shop works out a price", "timeout": 60000, "settle": 300},
    {"name": "14x2-listed", "wait": ".app-sidebar [data-subagent][title*='Workflow of'] >> text=0 of 2", "timeout": 20000, "settle": 100,
     "expect": "document.querySelectorAll('.app-sidebar [data-subagent][title*=\"Workflow of\"]').length === 1 && /Read · 2 at work/.test(document.querySelector('.tp-handed').textContent)"},
    # Its own page: the script for who asks for it, and an agent's own steps.
    {"name": "14x3-inside", "click": ".tp-handed", "wait": ".sub-view .tp-phase .tp-handed >> nth=1", "settle": 300,
     "expect": "((v) => v.querySelector('h4').textContent === 'Read' && !/export const/.test(v.textContent))(document.querySelector('.sub-view'))"},
    {"name": "14x4-script", "click": ".sub-view >> text=Show its script", "settle": 200, "expect": "/export const meta/.test(document.querySelector('.sub-asked pre').textContent)"},
    {"name": "14x4a-hidden", "click": ".sub-view >> text=Hide its script", "settle": 100, "expect": "!document.querySelector('.sub-asked pre')"},
    {"name": "14x5-agent", "click": ".sub-view .tp-handed >> text=read:pricing", "wait": ".sub-view .sub-view >> text=pricing.py", "timeout": 20000, "settle": 300,
     "expect": "/Look at shop.pricing.py/.test(document.querySelector('.sub-view .sub-view .sub-asked').textContent)"},
    {"name": "14x5a-back", "press": "Escape", "settle": 300, "expect": "document.querySelectorAll('.sub-view').length === 1"},
    {"name": "14x6-next", "wait": ".sub-view .tp-phase >> nth=1", "timeout": 60000, "settle": 200,
     "expect": "[...document.querySelectorAll('.sub-view h4')].map((h) => h.textContent).join() === 'Read,Check'"},
    # It answers before they are done, and once more when they are.
    {"name": "14x7-over", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "/^3 agents/.test(document.querySelector('.sub-about').textContent) && !document.querySelector('.tp-handed[data-live=yes]')"},
    # The thread writes its answer after the workflow is over. What is sent
    # before it is done goes to this turn, and the next steps want a new one.
    {"name": "14x8-thread", "press": "Escape", "wait": ".tv-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "!document.querySelector('.sub-view') && /Three agents are looking at it/.test(document.querySelector('.tv-log').textContent) && /adds up/.test([...document.querySelectorAll('.tp-say')].pop().textContent) && !/Stopped/.test(document.querySelector('.tv-log').textContent) && document.querySelector('.app-sidebar [data-subagent] .is-done')"},
    # Where the person is asked first, they read the script and say yes or no.
    {"name": "14x9-manual", "click": ".tv-box textarea", "type": "/mode man", "press": "Enter", "wait": ".tv-by >> text=Manual", "timeout": 20000, "settle": 200},
    {"name": "14x9a-asks", "type": "Run the workflow once more", "press": "Enter", "wait": ".tp-ask", "timeout": 60000, "settle": 400,
     "expect": "/wants to start the workflow Check how the shop works out a price/.test(document.querySelector('.tp-ask').textContent) && /export const meta/.test(document.querySelector('.tp-ask-what').textContent) && /Waits for your OK/.test([...document.querySelectorAll('.tp-handed')].pop().textContent)"},
    {"name": "14x9b-no", "press": "Escape", "wait": ".tp-events[data-live=no]", "timeout": 60000, "settle": 500,
     "expect": "/You said no to: workflow/.test(document.querySelector('.tv-log').textContent) && !document.querySelector('.tp-handed[data-live=yes]')"},
    # The time machine: every line of the project, commit by commit. It opens
    # at rest on the project as it is, and plays when asked to.
    {"name": "14y-replay", "press": "Meta+Shift+h", "wait": ".rp-title", "timeout": 20000, "settle": 900,
     "expect": "document.querySelector('.rp-field canvas').width > 300 && !document.querySelector('.agent-panel') && (() => { const i = document.querySelector('.rp-line input'); return i.value === i.max && !!document.querySelector('.rp-play[aria-label^=Play]'); })()"},
    # What the person had said comes first, in their own words, and then every
    # file; a file can be followed, with each change to it.
    {"name": "14y1-end", "press": "End", "wait": ".rp-talks i", "timeout": 20000, "settle": 600,
     "expect": "(() => { const i = document.querySelector('.rp-line input'); return i.value === i.max && !!document.querySelector('.rp-story .diff-row'); })()"},
    {"name": "14y2-start", "press": "Home", "wait": ".rp-story .rp-ask", "settle": 500,
     "expect": "(() => { const s = document.querySelector('.rp-story'), b = s.getBoundingClientRect(); return /Write down where prices/.test(document.querySelector('.rp-title').textContent) && document.querySelector('.rp-title').scrollHeight <= document.querySelector('.rp-title').clientHeight + 1 && /Both are in the README/.test(s.textContent) && s.querySelectorAll('.rp-file').length >= 4 && s.scrollWidth <= s.clientWidth && b.right <= innerWidth + 1; })()"},
    {"name": "14y3-session", "click": ".rp-ask >> text=Open the session", "wait": ".hist-dialog .hist-turn", "settle": 200},
    {"name": "14y3a-closed", "press": "Escape", "settle": 300, "expect": "!!document.querySelector('.replay') && !document.querySelector('.hist-dialog')"},
    {"name": "14y3b-one", "run": "(() => { const f = document.querySelector('.rp-field'), r = f.getBoundingClientRect(); f.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: r.left + 5, clientY: r.top + 28 })); setTimeout(() => f.dispatchEvent(new MouseEvent('click', { bubbles: true })), 150); })()", "wait": ".rp-changes [data-open] .diff-row", "settle": 300,
     "expect": "!!document.querySelector('.rp-chosen') && !document.querySelector('.rp-ask')"},
    {"name": "14y4-esc", "press": "Escape", "settle": 400, "expect": "!!document.querySelector('.replay') && !document.querySelector('.rp-changes')"},
    # Its icon leaves it for what was open before, and opens it again.
    {"name": "14y5-left", "click": "[aria-label='Leave the time machine']", "settle": 400, "expect": "!document.querySelector('.replay') && !!document.querySelector('[aria-label^=\"Time machine\"]')"},
    # A long path leaves the dialog's buttons in place, and a repository just
    # added takes what is typed next.
    {"name": "15-add", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300,
     # Nothing about indexes to decide, and nothing to press but what to open.
     "expect": "!/index|analysis/i.test(document.querySelector('.add-dialog').textContent) && !document.querySelector('.add-dialog [role=switch]') && document.activeElement.matches('.add-dialog [cmdk-input]')"},
    {"name": "15a-path", "run": "window.__MOCK_PICK__ = '/Volumes/work/' + 'a-long-folder-name/'.repeat(8) + 'shop'", "type": "/Volumes/work/shop", "wait": "[cmdk-item] >> text=Open /Volumes/work/shop", "settle": 200},
    {"name": "15b-github", "run": "(() => { const b = document.querySelector('.add-dialog [cmdk-input]'); b.focus(); b.select(); })()", "type": "octocat/hello", "wait": "[cmdk-item] >> text=clones to", "settle": 300,
     "expect": "(() => { const d = document.querySelector('.add-dialog'); return d.scrollWidth <= d.clientWidth + 1; })()"},
    {"name": "15b1-clear", "run": "(() => { const b = document.querySelector('.add-dialog [cmdk-input]'); b.focus(); b.select(); })()", "press": "Backspace", "settle": 200},
    {"name": "15c-added", "click": ".add-dialog >> text=Choose a folder…", "wait": ".start textarea", "settle": 600,
     "expect": "document.activeElement.matches('.start textarea')"},
    # Return opens what was typed though GitHub has not answered yet: not the
    # Finder's panel, and not one of the person's own with a longer name.
    {"name": "15d-again", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300},
    {"name": "15e-at-once", "run": "window.__MOCK_PICK__ = '/Volumes/work/not-this'", "type": "octocat/hello", "press": "Enter", "wait": '.app-sidebar >> text="hello"', "settle": 600,
     "expect": "!document.querySelector('.add-dialog') && !/not-this|Hello-World/.test(document.querySelector('.app-sidebar').textContent)"},
    # A path in the home folder is a new project, saved by its whole path;
    # opened a second time it is the same one.
    {"name": "15f-again", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300},
    {"name": "15g-home", "type": "~/code/tools", "press": "Enter", "wait": '.app-sidebar >> text="tools"', "settle": 600,
     "expect": "!document.querySelector('.add-dialog') && !/already in CodeNib/.test(document.body.textContent) && document.activeElement.matches('.start textarea')"},
    {"name": "15h-again", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300},
    {"name": "15i-same", "type": "/Users/me/code/tools", "press": "Enter", "wait": ".start textarea", "settle": 600,
     "expect": "!document.querySelector('.add-dialog') && document.querySelector('.app-sidebar').textContent.split('tools').length === 2"},
    # A folder of a project opens the project, and says so.
    {"name": "15j-again", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300},
    {"name": "15k-part", "type": f"{repo}/docs", "press": "Enter", "wait": "[data-sonner-toast] >> text=docs is a folder of shop, so shop is open.", "settle": 400,
     "expect": "!document.querySelector('.add-dialog') && /New thread in example.shop/.test(document.querySelector('.start h1').textContent) && !document.querySelector('.nt-folder')"},
    # One that git does not keep says what an agent lacks. What is sent waits,
    # and goes once git is started there.
    {"name": "15l-again", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300},
    {"name": "15m-no-git", "type": notes, "press": "Enter", "wait": ".nt-folder button >> text=Start git here", "timeout": 30000, "settle": 600,
     "expect": "document.activeElement.matches('.start textarea') && /Git does not keep this folder yet/.test(document.querySelector('.nt-folder').textContent)"},
    {"name": "15n-waits", "type": "Add a line to the README", "press": "Enter", "settle": 1500,
     "expect": "/What you wrote goes once git is started/.test(document.querySelector('.nt-folder').textContent) && !document.querySelector('.nt-sent')"},
    {"name": "15o-goes", "click": ".nt-folder button", "wait": ".tp-events", "timeout": 30000, "settle": 1500,
     "expect": "/Add a line to the README/.test(document.querySelector('.tp-events').textContent) && !document.querySelector('.nt-folder')"},
    # A thread runs on the machine the person picks. One that does not have the
    # project says what sending does first; nothing is done by picking it.
    {"name": "16a-bar", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".where-bar .wb-pick >> nth=1", "timeout": 30000, "settle": 1200,
     "expect": "[...document.querySelectorAll('.where-bar .wb-label')].map((x) => x.textContent).join('|') === 'shop / main|This Mac'"},
    {"name": "16b-machines", "click": ".where-bar .wb-pick >> nth=1", "wait": "[role=menuitem]:has-text('nas') >> text=offline", "settle": 300,
     "expect": "((t) => /This Mac/.test(t[0]) && /build-box.*srv.shop/.test(t[1]) && /gpu-01.*not there yet/.test(t[2]) && /Add a machine/.test(t[4]) && t.length === 5)([...document.querySelectorAll('.wb-menu [role=menuitem]')].map((x) => x.textContent))"},
    {"name": "16c-picked", "click": "[role=menuitem] >> text=gpu-01", "wait": ".nt-machine .nt-where input", "settle": 500,
     "expect": "/shop is not on gpu-01 yet. Sending clones it there from GitHub first/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.nt-where input').value === '~/CodeNib/example/shop' && document.querySelector('.sb-unsent .co-host').textContent === 'gpu-01' && !document.querySelector('.wb-branch') && !window.__PLACED__ && document.activeElement.matches('.start textarea')"},
    # Closed before it is sent: the app asks that machine again when it is back.
    {"name": "16c1-written", "type": "Say in the README where coupons live", "settle": 300},
    {"name": "16c2-restart", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".nt-machine .nt-where input", "timeout": 30000, "settle": 500,
     "expect": "document.querySelector('.nt-where input').value === '~/CodeNib/example/shop' && document.querySelector('.start textarea').value === 'Say in the README where coupons live'"},
    # Stopped, and sent again while the first still ends there: the second is
    # the one that shows.
    {"name": "16c3-going", "run": "window.__MOCK_PLACE_MS__ = 900", "click": ".start textarea", "press": "Enter", "wait": ".nt-going >> text=12%", "settle": 50},
    {"name": "16c4-cancel", "click": ".nt-machine button >> text=Cancel", "wait": ".nt-machine .nt-where input", "settle": 50,
     "expect": "!document.querySelector('.nt-going') && document.querySelector('.start textarea').value === 'Say in the README where coupons live'"},
    {"name": "16c5-again", "click": ".start textarea", "press": "Enter", "settle": 1300, "expect": "!!document.querySelector('.nt-going')"},
    {"name": "16c6-cancel", "click": ".nt-machine button >> text=Cancel", "wait": ".nt-machine .nt-where input", "settle": 50},
    # Its own access may not do: this Mac's copy goes there instead.
    {"name": "16d-refused", "run": "window.__MOCK_REFUSED__ = 'access'; window.__MOCK_PLACE_MS__ = 150", "click": ".start textarea", "press": "Enter", "wait": ".nt-machine >> text=Copy it from this Mac", "settle": 400,
     "expect": "/gpu-01 cannot read example.shop on GitHub/.test(document.querySelector('.nt-machine').textContent) && !!document.querySelector('.sb-unsent .is-needs') && document.querySelector('.start textarea').value === 'Say in the README where coupons live'"},
    {"name": "16e-copying", "run": "window.__MOCK_PLACE_MS__ = 900", "click": ".nt-machine >> text=Copy it from this Mac", "wait": ".nt-going >> text=Copying shop to gpu-01: 62%", "settle": 100,
     "expect": "/What you wrote sends as soon as it is there/.test(document.querySelector('.nt-going').textContent) && document.querySelector('.where-bar .wb-pick').disabled && window.__PLACED__.copy"},
    # The person reads something else meanwhile, and stays there: the thread
    # starts on that machine all the same.
    # What is chosen elsewhere by then is for other threads.
    {"name": "16e1-chosen", "run": "localStorage.setItem('codenib.task-mode', 'plan'); localStorage.setItem('codenib.task-model:claude-code', 'haiku')", "settle": 50},
    {"name": "16f-elsewhere", "click": ".app-sidebar >> text=Board", "wait": ".app-sidebar .sb-task:not(.sb-unsent *):has-text('Say in the README')", "timeout": 30000, "settle": 800,
     "expect": "!document.querySelector('.start textarea') && !document.querySelector('.sb-unsent') && !document.querySelector('.tp-events')"},
    {"name": "16g-there", "click": ".app-sidebar .sb-task:has-text('Say in the README')", "wait": ".tp-events", "timeout": 30000, "settle": 800,
     "expect": "/Say in the README where coupons live/.test(document.querySelector('.tp-events').textContent) && !!document.querySelector('[aria-label=\"Mode: Auto\"]') && !!document.querySelector('[aria-label=\"Model: Default\"]')"},
    {"name": "16g1-usual", "run": "localStorage.removeItem('codenib.task-mode'); localStorage.removeItem('codenib.task-model:claude-code')", "settle": 50},
    # What a person does with a row goes to the copy it is in.
    {"name": "16g2-pin", "run": "window.__MENU__('pin-task')", "settle": 300,
     "expect": "((row) => /Say in the README/.test(row.textContent) && row.dataset.pinned === 'yes' && document.querySelectorAll('.app-sidebar .sb-task[data-pinned]').length === 1)(document.querySelector('.app-sidebar li:not(.sb-unsent) > .sb-task[data-repo$=shop]'))"},
    {"name": "16g3-unpin", "run": "window.__MENU__('pin-task')", "settle": 300, "expect": "!document.querySelector('.app-sidebar .sb-task[data-pinned]')"},
    {"name": "16g4-more", "run": "(() => { const b = document.querySelector('.app-sidebar [aria-label=\"More for example/shop\"]'); b.focus(); })()", "press": "Enter", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200,
     "expect": "[...document.querySelectorAll('[role=menuitem]')].map((x) => x.textContent).join('|') === 'Open its board|This Mac|gpu-01' && getComputedStyle(document.querySelector('.app-sidebar [aria-label=\"More for example/shop\"]').closest('li').querySelector('.sb-right')).opacity === '0'"},
    {"name": "16g5-mac", "press": "ArrowDown", "settle": 100},
    {"name": "16g5a-there", "press": "ArrowDown", "settle": 100},
    {"name": "16g6-there", "press": "ArrowRight", "wait": "[role=menuitem] >> text=Open in Terminal on gpu-01", "settle": 200},
    {"name": "16g7-closed", "press": "Escape", "settle": 300, "expect": "!document.querySelector('[role=menuitem]')"},
    # A project is listed once, with the machines it is on; and the next thread
    # of this one starts there too.
    {"name": "16h-next", "press": "Meta+n", "wait": ".where-bar .wb-pick >> nth=1", "timeout": 15000, "settle": 800,
     "expect": "[...document.querySelectorAll('.where-bar .wb-label')].map((x) => x.textContent).join('|') === 'shop / main|gpu-01'"},
    {"name": "16h1-once", "click": ".where-bar .wb-pick >> nth=0", "wait": ".wb-projects [cmdk-item]", "settle": 300,
     "expect": "((t) => t.length === 1 && /This Mac, gpu-01/.test(t[0]))([...document.querySelectorAll('.wb-projects [cmdk-item]')].map((x) => x.textContent).filter((t) => /shop/.test(t)))"},
    {"name": "16h2-back", "press": "Escape", "settle": 300, "expect": "!document.querySelector('.wb-projects') && document.activeElement.matches('.start textarea')"},
    # A picture that does not get to the other machine stays with the words, and
    # sending tries again: the thread never starts without it.
    {"name": "16h3-picture", "click": ".start textarea", "type": "Does the till agree with the coupons?", "run": """(async () => {
        const c = Object.assign(document.createElement('canvas'), { width: 640, height: 400 }), g = c.getContext('2d');
        g.fillStyle = '#20314a'; g.fillRect(0, 0, 640, 400); g.fillStyle = '#fff'; g.font = '48px sans-serif'; g.fillText('Total 90.00', 60, 200);
        const file = new File([await new Promise((ok) => c.toBlob(ok))], 'till.png', { type: 'image/png' });
        const data = new DataTransfer(); data.items.add(file);
        document.querySelector('.start textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".start .pics.is-draft .pic-open img", "timeout": 20000, "settle": 300},
    {"name": "16h4-machines", "run": "window.__MOCK_FAIL__ = 'POST .*/pictures$'", "click": ".where-bar .wb-pick >> nth=1", "wait": "[role=menuitem] >> text=This Mac", "settle": 200},
    {"name": "16h5-lost", "click": "[role=menuitem] >> text=This Mac", "wait": "[data-sonner-toast] >> text=The files with your words did not go along", "timeout": 20000, "settle": 600,
     "expect": "!!document.querySelector('.start .pics.is-draft .pic-open img') && window.__FAILED__ === 1"},
    {"name": "16h6-again", "click": ".start textarea", "press": "Enter", "settle": 1500,
     "expect": "window.__FAILED__ === 2 && document.querySelector('.start textarea').value === 'Does the till agree with the coupons?' && !!document.querySelector('.start .pics.is-draft .pic-open img')"},
    # One added meanwhile is kept where the thread is by now. Its bar has what
    # was chosen when it was sent, whatever is chosen for others since.
    {"name": "16h7-more", "run": """(async () => {
        delete window.__MOCK_FAIL__;
        localStorage.setItem('codenib.task-mode', 'plan');
        const c = Object.assign(document.createElement('canvas'), { width: 320, height: 200 }), g = c.getContext('2d');
        g.fillStyle = '#4a3120'; g.fillRect(0, 0, 320, 200);
        const file = new File([await new Promise((ok) => c.toBlob(ok))], 'receipt.png', { type: 'image/png' });
        const data = new DataTransfer(); data.items.add(file);
        document.querySelector('.start textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".start .pics.is-draft .pic:nth-child(2) img", "timeout": 20000, "settle": 300,
     "expect": "document.querySelectorAll('.start .pics.is-draft .pic-open img').length === 2 && !!document.querySelector('.start [aria-label=\"Mode: Auto\"]')"},
    {"name": "16h8-sent", "click": ".start textarea", "press": "Enter", "wait": '.tp-say[data-kind="you"]:has-text("Does the till agree with the coupons?") .pic-open img', "timeout": 30000, "settle": 800,
     "expect": "document.querySelectorAll('.tp-say[data-kind=you] .pic-open img').length === 2"},
    {"name": "16h9-usual", "run": "localStorage.removeItem('codenib.task-mode')", "settle": 50},
    # The project still stands there once, with the threads from both machines
    # in one list, and only those that are not on this Mac say where they are.
    {"name": "16h9a-one-list", "expect": "((heads, rows) => heads.length === 1 && !heads[0].querySelector('.co-host') && /gpu-01/.test(heads[0].title) && new Set(rows.map((r) => r.dataset.repo)).size === 2 && rows.filter((r) => !r.dataset.depth).every((r) => (r.querySelector('.co-host')?.textContent ?? '') === (/^gpu-01:/.test(r.dataset.repo) ? 'gpu-01' : '')) && rows[0].closest('ul') === rows.at(-1).closest('ul'))([...document.querySelectorAll('.app-sidebar .sb-repo')].filter((x) => /shop/.test(x.textContent)), [...document.querySelectorAll('.app-sidebar .sb-task[data-repo$=shop]')])"},
    # The app is closed before a picture got to where its thread is now, and
    # comes back with that thread's project alone. Sending opens the one that
    # still has the picture, or says why it cannot; the words stay either way.
    {"name": "16ha-next", "press": "Meta+n", "wait": ".where-bar .wb-pick >> nth=1", "timeout": 15000, "settle": 600},
    {"name": "16hb-machines", "click": ".where-bar .wb-pick >> nth=1", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200},
    {"name": "16hc-far", "click": "[role=menuitem] >> text=gpu-01", "wait": ".where-bar .wb-label >> text=gpu-01", "settle": 600},
    {"name": "16hd-picture", "click": ".start textarea", "type": "Which total is right?", "run": """(async () => {
        const c = Object.assign(document.createElement('canvas'), { width: 500, height: 300 }), g = c.getContext('2d');
        g.fillStyle = '#204a31'; g.fillRect(0, 0, 500, 300);
        const file = new File([await new Promise((ok) => c.toBlob(ok))], 'total.png', { type: 'image/png' });
        const data = new DataTransfer(); data.items.add(file);
        document.querySelector('.start textarea').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      })()""", "wait": ".start .pics.is-draft .pic-open img", "timeout": 20000, "settle": 300},
    {"name": "16he-machines", "run": "window.__MOCK_FAIL__ = 'POST .*/pictures$'", "click": ".where-bar .wb-pick >> nth=1", "wait": "[role=menuitem] >> text=This Mac", "settle": 200},
    {"name": "16hf-lost", "click": "[role=menuitem] >> text=This Mac", "wait": "[data-sonner-toast] >> text=The files with your words did not go along", "timeout": 20000, "settle": 600},
    {"name": "16hg-removed", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start .pics.is-draft .pic", "timeout": 30000, "settle": 1200,
     "expect": "document.querySelector('.start textarea').value === 'Which total is right?' && !document.querySelector('[data-sonner-toast]')"},
    {"name": "16hh-says", "click": ".start textarea", "press": "Enter", "wait": "[data-sonner-toast] >> text=shop on gpu-01 has them, and is not in CodeNib any more", "timeout": 10000, "settle": 300,
     "expect": "document.querySelector('.start textarea').value === 'Which total is right?' && !document.querySelector('.nt-sent')"},
    # That machine does not answer: nothing is started there unasked, and its
    # threads stand in the list as they were last seen.
    {"name": "16hi-saved", "run": "localStorage.setItem('codenib.mock-saved', JSON.stringify(['gpu-01:/home/dev/CodeNib/example/shop'])); localStorage.setItem('codenib.mock-away', 'gpu-01')", "settle": 50},
    {"name": "16hj-back", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start .pics.is-draft .pic", "timeout": 30000, "settle": 1200,
     "expect": "!window.__STARTED__ && !document.querySelector('[data-sonner-toast]') && ((rows) => rows.length > 0 && rows.every((r) => r.dataset.stale === 'yes'))([...document.querySelectorAll('.app-sidebar .sb-task[data-repo^=\"gpu-01:\"]')]) && document.querySelectorAll('.app-sidebar .sb-task[data-repo^=\"/\"]:not([data-stale])').length > 0"},
    {"name": "16hk-offline", "run": "window.__MOCK_NO_START__ = 'gpu-01 did not answer in time'", "click": ".start textarea", "press": "Enter", "wait": "[data-sonner-toast] >> text=gpu-01 did not answer in time", "timeout": 10000, "settle": 300,
     "expect": "window.__STARTED__.length === 1 && document.querySelector('.start textarea').value === 'Which total is right?' && !!document.querySelector('.start .pics.is-draft .pic') && !document.querySelector('.nt-sent')"},
    {"name": "16hl-sent", "run": "delete window.__MOCK_NO_START__; window.__MOCK_HOLD__ = 'POST .*/pictures$'", "click": ".start textarea", "press": "Enter", "wait": ".nt-sent >> text=Sends once the files with it are here", "timeout": 10000, "settle": 600,
     "expect": "window.__STARTED__.length === 2"},
    {"name": "16hm-goes", "run": "delete window.__MOCK_HOLD__; localStorage.removeItem('codenib.mock-away')", "wait": '.tp-say[data-kind="you"]:has-text("Which total is right?") .pic-open img', "timeout": 30000, "settle": 800},
    # When it answers, what is there comes up with the project, so its threads
    # are those of now.
    {"name": "16hn-both", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".app-sidebar .sb-task[data-repo^='gpu-01:']:not([data-stale]):has-text('Say in the README')", "timeout": 30000, "settle": 600,
     "expect": "window.__STARTED__.length === 1 && /example.shop/.test(document.querySelector('.start h1').textContent) && !document.querySelector('[data-sonner-toast]')"},
    # A change continued on the other machine stands under the one it came from,
    # and so does one that comes back, which says that it is on this Mac.
    {"name": "16hn1-change", "click": ".start textarea", "type": "Add NINEOFF for nine percent off", "press": "Enter", "wait": "[aria-label=\"More for this thread\"]", "timeout": 30000, "settle": 300},
    *fork("16hn2"),
    {"name": "16hn3-where", "click": ".new-task .wb-pick", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200},
    {"name": "16hn4-there", "click": "[role=menuitem] >> text=gpu-01", "wait": ".new-task .wb-pick:has-text('gpu-01')", "settle": 200},
    {"name": "16hn5-sent", "click": ".new-task textarea", "type": "Add SIXOFF too", "press": "Enter", "wait": ".app-sidebar .sb-task[data-repo^='gpu-01:'][data-depth='1'][data-current]:has-text('SIXOFF') >> .co-host >> text=gpu-01", "timeout": 30000, "settle": 300},
    *fork("16hn6"),
    {"name": "16hn7-where", "click": ".new-task .wb-pick", "wait": "[role=menuitem] >> text=This Mac", "settle": 200},
    {"name": "16hn8-here", "click": "[role=menuitem] >> text=This Mac", "wait": ".new-task .wb-pick:has-text('This Mac')", "settle": 200},
    {"name": "16hn9-sent", "click": ".new-task textarea", "type": "Add FIVEOFF as well", "press": "Enter", "wait": ".app-sidebar .sb-task[data-depth='2'][data-current]:not([data-repo^='gpu-01:']):has-text('FIVEOFF') >> .co-host >> text=This Mac", "timeout": 30000, "settle": 300,
     "expect": "((first) => !!first && !first.querySelector('.co-host'))([...document.querySelectorAll('.app-sidebar .sb-task')].find((x) => /NINEOFF/.test(x.textContent) && !x.dataset.depth))"},
    # There and back again: past the third step in, the next stand level with it.
    *fork("16hn9a1"),
    {"name": "16hn9a2-where", "click": ".new-task .wb-pick", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200},
    {"name": "16hn9a3-pick", "click": "[role=menuitem] >> text=gpu-01", "wait": ".new-task .wb-pick:has-text('gpu-01')", "settle": 200},
    {"name": "16hn9a4-sent", "click": ".new-task textarea", "type": "Add FOUROFF next", "press": "Enter", "wait": "text=Add FOUROFF next", "timeout": 30000, "settle": 600,
     "expect": "((row) => !!row && row.dataset.depth === '3' && row.dataset.current === 'yes' && row.querySelector('.co-host').textContent === 'gpu-01')([...document.querySelectorAll('.app-sidebar .sb-task')].find((x) => /FOUROFF/.test(x.textContent)))"},
    *fork("16hn9b1"),
    {"name": "16hn9b2-where", "click": ".new-task .wb-pick", "wait": "[role=menuitem] >> text=This Mac", "settle": 200},
    {"name": "16hn9b3-pick", "click": "[role=menuitem] >> text=This Mac", "wait": ".new-task .wb-pick:has-text('This Mac')", "settle": 200},
    {"name": "16hn9b4-sent", "click": ".new-task textarea", "type": "Add TWOOFF next", "press": "Enter", "wait": "text=Add TWOOFF next", "timeout": 30000, "settle": 600,
     "expect": "((row) => !!row && row.dataset.depth === '3' && row.dataset.current === 'yes' && row.querySelector('.co-host').textContent === 'This Mac')([...document.querySelectorAll('.app-sidebar .sb-task')].find((x) => /TWOOFF/.test(x.textContent)))"},
    # Open a project lists it once as well; the path there means the copy there.
    {"name": "16hna-once", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item]", "settle": 300,
     "expect": "((rows) => rows.length === 1 && /This Mac, gpu-01$/.test(rows[0].textContent))([...document.querySelectorAll('.add-dialog [cmdk-item][data-value^=\"repo \"]')].filter((x) => /example.shop/i.test(x.textContent)))"},
    {"name": "16hnb-there", "run": "document.querySelector('.add-dialog [cmdk-input]').focus()", "type": "gpu-01:/home", "wait": ".add-dialog [cmdk-item][data-value^='repo gpu-01:'][aria-selected=true]", "settle": 200,
     "expect": "/gpu-01:.home.dev.*shop$/.test(document.querySelector('.add-dialog [cmdk-item][data-value^=\"repo gpu-01:\"]').textContent)"},
    {"name": "16hnc-opens", "press": "Enter", "wait": ".where-bar .wb-pick:has-text('gpu-01')", "settle": 300, "expect": "!document.querySelector('.add-dialog')"},
    # The palette has it once too, and its other copies by the machine's name,
    # also from the copy in view.
    {"name": "16hnd-find", "press": "Meta+k", "wait": ".palette input", "settle": 200},
    {"name": "16hnd1-palette", "type": "example shop", "wait": ".palette [cmdk-item]", "settle": 300,
     "expect": "((rows) => rows.length === 1 && /This Mac$/.test(rows[0].textContent))([...document.querySelectorAll('.palette [cmdk-item][data-value^=\"command repo:\"]')])"},
    {"name": "16hne-here", "click": ".palette [cmdk-item][data-value^='command repo:']", "wait": ".where-bar .wb-pick:has-text('This Mac')", "settle": 300},
    {"name": "16hnf-find", "press": "Meta+k", "wait": ".palette input", "settle": 200},
    {"name": "16hnf1-named", "type": "gpu-01", "wait": ".palette [cmdk-item][data-value^='command repo:gpu-01:'] >> text=gpu-01", "settle": 200},
    {"name": "16hng-there", "click": ".palette [cmdk-item][data-value^='command repo:gpu-01:']", "wait": ".where-bar .wb-pick:has-text('gpu-01')", "settle": 300},
    {"name": "16ho-usual", "run": "localStorage.removeItem('codenib.mock-saved')", "settle": 50},
    # A machine not in use yet, without CodeNib, whose agent is not signed in.
    {"name": "16i-lab", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".where-bar .wb-pick >> nth=1", "timeout": 30000, "settle": 1000},
    {"name": "16j-more", "click": ".where-bar .wb-pick >> nth=1", "wait": ".wb-more", "settle": 200},
    {"name": "16k-hosts", "press": "ArrowUp", "settle": 200},
    {"name": "16l-open", "press": "ArrowRight", "wait": ".wb-hosts [role=menuitem]", "settle": 300},
    {"name": "16m-bare", "press": "Enter", "wait": ".nt-machine >> text=Sending installs CodeNib there", "settle": 500,
     "expect": "/Claude Code is not signed in on lab-with/.test(document.querySelector('.nt-form').textContent)"},
    {"name": "16n-sign-in", "click": ".nt-machine button >> text=Sign in on", "settle": 300, "expect": "window.__ON_HOST__.agent === 'claude-code' && window.__ON_HOST__.action === 'sign-in'"},
    # What went wrong says so where the folder can be changed.
    {"name": "16o-full", "run": "(() => { const i = document.querySelector('.nt-where input'); i.focus(); i.select(); })()", "type": "~/full", "press": "Enter", "wait": ".nt-machine [role=alert]", "timeout": 15000, "settle": 400,
     "expect": "/has other files in it/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.nt-where input').value === '~/full'"},
    # Open a project always says which machine it opens on. One that this
    # machine does not have yet goes there with what is sent.
    {"name": "16oa-dialog", "click": "text=Open a project", "wait": ".op-to .wb-pick", "settle": 300},
    {"name": "16ob-machine", "click": ".op-to .wb-pick", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200},
    {"name": "16oc-gpu", "click": "[role=menuitem] >> text=gpu-01", "wait": ".op-to input", "settle": 300,
     "expect": "((t) => /example.shop.*not on gpu-01 yet/.test(t) && /Choose a folder….*on gpu-01/.test(t) && !/another machine/.test(t))(document.querySelector('.add-dialog').textContent)"},
    {"name": "16oca-folder", "run": "(() => { const i = document.querySelector('.op-to input'); i.focus(); i.select(); })()", "type": "~/work", "settle": 100},
    {"name": "16od-aimed", "click": ".add-dialog [cmdk-item] >> text=example/shop", "wait": ".where-bar .wb-pick:has-text('gpu-01')", "settle": 400,
     "expect": "!document.querySelector('.add-dialog') && /is not on gpu-01 yet/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.nt-where input').value === '~/work/example/shop'"},
    # A folder typed there is that machine's.
    {"name": "16oe-dialog", "click": "text=Open a project", "wait": ".op-to .wb-pick", "settle": 300},
    {"name": "16of-machine", "click": ".op-to .wb-pick", "wait": "[role=menuitem] >> text=build-box", "settle": 200},
    {"name": "16og-box", "click": "[role=menuitem] >> text=build-box", "wait": ".op-to input", "settle": 300},
    {"name": "16oh-folder", "click": ".add-dialog [cmdk-item] >> text=Choose a folder…", "wait": "#host-path", "settle": 300,
     "expect": "/build-box/.test(document.querySelector('#host-alias').textContent)"},
    {"name": "16oi-back", "click": ".add-dialog [aria-label=Back]", "wait": ".add-dialog [cmdk-input]", "settle": 300},
    {"name": "16oj-typed", "type": "~/code/receipts", "press": "Enter", "wait": ".app-sidebar .sb-repo:has-text('receipts')", "timeout": 15000, "settle": 400,
     "expect": "!document.querySelector('.add-dialog') && /build-box/.test(document.querySelector('.where-bar').textContent)"},
    # A project from GitHub can go straight to a machine.
    {"name": "16p-dialog", "click": "text=Open a project", "wait": ".op-to .wb-pick", "settle": 300, "expect": "/Open on\\s*This Mac\\s*new copies in ..CodeNib/.test(document.querySelector('.op-to').textContent)"},
    {"name": "16q-machine", "click": ".op-to .wb-pick", "wait": "[role=menuitem] >> text=gpu-01", "settle": 200},
    {"name": "16r-to", "click": "[role=menuitem] >> text=gpu-01", "wait": ".op-to input", "settle": 300},
    {"name": "16s-clone", "click": "[cmdk-item] >> text=octocat/Hello-World", "wait": ".app-sidebar .sb-repo[title='On gpu-01']:has-text('Hello-World')", "timeout": 15000, "settle": 600,
     "expect": "window.__PLACED__.folder === '~/CodeNib/octocat/Hello-World' && window.__PLACED__.alias === 'gpu-01' && !document.querySelector('.add-dialog') && /octocat.Hello-World/.test(document.querySelector('.start h1').textContent)"
               # It stands open, with the new thread in it.
               " && document.querySelector(\".sb-repo[title='On gpu-01'] .sb-chev\").dataset.open === 'yes' && /New thread/.test(document.querySelector('.app-sidebar [data-current=yes]').textContent)"},
    # The project is chosen beside the machine, from wherever it is. Picking one
    # that is not in CodeNib yet does nothing until the words are sent.
    {"name": "16t-shop", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".where-bar .wb-pick >> nth=1", "timeout": 30000, "settle": 1000},
    # Where it runs stands right under the words, in their column.
    {"name": "16t1-written", "click": ".start textarea", "type": "Greet people in French too", "settle": 200,
     "expect": "((b, w) => w.top >= b.bottom - 1 && w.top - b.bottom < 24 && Math.abs(w.left - b.left) < 20)(document.querySelector('.start .nt-box').getBoundingClientRect(), document.querySelector('.where-bar').getBoundingClientRect())"},
    {"name": "16t2-projects", "click": ".where-bar .wb-pick >> nth=0", "wait": ".wb-projects [cmdk-item] >> text=octocat/Hello-World", "settle": 400,
     "expect": "((t) => /example.shop.*This Mac, build-box/.test(t[0]) && !!document.querySelector('.wb-projects [cmdk-item] .wb-check[data-on=yes]') && t.slice(-3).map((x) => x.split('…')[0]).join('|') === 'Choose a folder|A folder on another machine|Start from scratch' && document.activeElement.matches('.wb-projects [cmdk-input]'))([...document.querySelectorAll('.wb-projects [cmdk-item]')].map((x) => x.textContent))"},
    {"name": "16t3-github", "click": ".wb-projects [cmdk-item] >> text=octocat/Hello-World", "wait": ".nt-machine .nt-where input", "settle": 500,
     "expect": "/Hello-World is not on This Mac yet. Sending clones it there from GitHub first, with your sign-in here/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.nt-where input').value === '~/CodeNib/octocat/Hello-World' && [...document.querySelectorAll('.where-bar .wb-label')].map((x) => x.textContent).join('|') === 'Hello-World|This Mac' && /New thread in octocat.Hello-World/.test(document.querySelector('.start h1').textContent) && document.querySelector('.start textarea').value === 'Greet people in French too' && document.activeElement.matches('.start textarea') && !window.__PLACED__ && /Those of Hello-World show here once/.test(document.querySelector('.context-pane').textContent) && !/README/.test(document.querySelector('.context-pane').textContent)"},
    # It stands in the sidebar as a project of its own, and the project it was
    # begun in has its own page.
    {"name": "16t4-listed", "click": ".app-sidebar .sb-repo:has-text('example/shop')", "wait": ".where-bar .wb-branch", "settle": 400,
     "expect": "/New thread in example.shop/.test(document.querySelector('.start h1').textContent) && document.querySelector('.start textarea').value === '' && /Greet people/.test([...document.querySelectorAll('.app-sidebar [data-sidebar=menu-item]')].find((x) => /^octocat.Hello-World/.test(x.textContent)).textContent)"},
    {"name": "16t5-back", "click": ".sb-unsent >> text=Greet people in French too", "wait": ".nt-machine .nt-where input", "settle": 300},
    {"name": "16t6-machines", "click": ".where-bar .wb-pick >> nth=1", "wait": "[role=menuitem]:has-text('gpu-01')", "settle": 300,
     "expect": "/Run Hello-World on/.test(document.querySelector('.wb-menu').textContent) && /This Macnot there yet/.test(document.querySelector('.wb-menu').textContent)"},
    {"name": "16t7-gpu", "click": "[role=menuitem] >> text=gpu-01", "wait": ".nt-machine >> text=not on gpu-01 yet", "settle": 300},
    {"name": "16t8-restart", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".sb-unsent >> text=Greet people in French too", "timeout": 30000, "settle": 800,
     "expect": "/New thread in example.shop/.test(document.querySelector('.start h1').textContent) && document.querySelector('.sb-unsent .co-host').textContent === 'gpu-01'"},
    {"name": "16t9-again", "click": ".sb-unsent >> text=Greet people in French too", "wait": ".nt-machine .nt-where input", "settle": 600},
    # That machine cannot read it: this Mac gets it, and sends its copy there.
    {"name": "16u-refused", "run": "window.__MOCK_REFUSED__ = 'access'", "click": ".start textarea", "press": "Enter", "wait": ".nt-machine button >> text=Send it from this Mac", "settle": 400,
     "expect": "/gpu-01 cannot read octocat.Hello-World on GitHub. This Mac can clone it with your sign-in/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.start textarea').value === 'Greet people in French too'"},
    {"name": "16u1-here", "run": "window.__MOCK_PLACE_MS__ = 700", "click": ".nt-machine button >> text=Send it from this Mac", "wait": ".nt-going >> text=Cloning Hello-World to This Mac: 12%", "settle": 50,
     "expect": "window.__PLACED__.slug === 'octocat/Hello-World' && !window.__PLACED__.alias && document.querySelector('.where-bar .wb-pick').disabled"},
    {"name": "16u2-on", "wait": ".nt-going >> text=Copying Hello-World to gpu-01: 62%", "timeout": 20000, "settle": 50,
     "expect": "window.__PLACED__.copy && window.__PLACED__.repo === '/Users/me/CodeNib/octocat/Hello-World' && window.__PLACED__.alias === 'gpu-01'"},
    {"name": "16u3-there", "wait": ".nt-sent >> text=Sends once the project is open", "timeout": 20000, "settle": 400,
     "expect": "document.querySelector('.start textarea').value === 'Greet people in French too' && [...document.querySelectorAll('.where-bar .wb-label')].map((x) => x.textContent.split(' /')[0]).join('|') === 'Hello-World|gpu-01'"},
    # What is in CodeNib nowhere starts from a name, and an agent works in it.
    {"name": "16v-shop", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".where-bar .wb-pick >> nth=1", "timeout": 30000, "settle": 1000},
    {"name": "16v1-named", "click": ".where-bar .wb-pick >> nth=0", "type": "notes-app", "wait": ".wb-projects [cmdk-item] >> text=Create notes-app", "settle": 300,
     "expect": "((all) => /^Create notes-app/.test(all[0].textContent) && all[0].dataset.selected === 'true')([...document.querySelectorAll('.wb-projects [cmdk-item]')])"},
    {"name": "16v2-chosen", "press": "Enter", "wait": ".nt-machine .nt-where input", "settle": 400,
     "expect": "/notes-app is a new, empty project on This Mac. Sending creates it there first/.test(document.querySelector('.nt-machine').textContent) && document.querySelector('.nt-where input').value === '~/CodeNib/notes-app' && document.activeElement.matches('.start textarea') && !window.__PLACED__"},
    {"name": "16v3-step", "click": ".where-bar .wb-pick >> nth=0", "wait": ".wb-projects [cmdk-item] >> text=Start from scratch…", "settle": 200},
    {"name": "16v3a-other", "click": ".wb-projects [cmdk-item] >> text=Start from scratch…", "wait": "#new-project", "settle": 300, "expect": "document.activeElement.id === 'new-project' && document.querySelector('.wb-projects .op-go').disabled"},
    {"name": "16v3b-other", "type": "/ledger/", "press": "Enter", "wait": ".nt-machine >> text=ledger is a new, empty project", "settle": 300, "expect": "document.querySelector('.nt-where input').value === '~/CodeNib/ledger'"},
    {"name": "16v3c-again", "click": ".where-bar .wb-pick >> nth=0", "type": "notes-app", "press": "Enter", "wait": ".nt-machine >> text=notes-app is a new, empty project", "settle": 300},
    {"name": "16v4-at", "type": "@", "wait": ".ag-menu-empty >> text=Its files show here once it is in CodeNib", "settle": 200},
    {"name": "16v5-clear", "press": "Backspace", "settle": 200},
    {"name": "16v6-full", "run": "(() => { const i = document.querySelector('.nt-where input'); i.focus(); i.select(); })()", "type": "~/full/notes-app", "press": "Enter", "wait": ".nt-machine [role=alert]", "timeout": 15000, "settle": 300,
     "expect": "/has other files in it/.test(document.querySelector('.nt-machine').textContent) && window.__PLACED__.fresh"},
    {"name": "16v7-folder", "run": "(() => { const i = document.querySelector('.nt-where input'); i.focus(); i.select(); })()", "type": "~/CodeNib/notes-app", "settle": 200},
    {"name": "16v8-sent", "click": ".start textarea", "type": "Start a README that says what this is", "press": "Enter", "wait": ".tp-events", "timeout": 30000, "settle": 1500,
     "expect": "/Start a README/.test(document.querySelector('.tp-events').textContent) && window.__PLACED__.folder === '~/CodeNib/notes-app' && !window.__PLACED__.copy && !document.querySelector('.sb-unsent')"},
    {"name": "16v9-empty", "wait": ".cx >> text=No files yet", "timeout": 15000, "settle": 200},
    # A folder opens at once, and what is written goes along.
    {"name": "16w-shop", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".where-bar .wb-pick >> nth=1", "timeout": 30000, "settle": 1000},
    {"name": "16w1-written", "click": ".start textarea", "type": "Which receipts are open?", "settle": 200},
    {"name": "16w2-projects", "run": "window.__MOCK_PICK__ = '/Volumes/work/receipts'", "click": ".where-bar .wb-pick >> nth=0", "wait": ".wb-projects [cmdk-item] >> text=A folder on another machine…", "settle": 200},
    {"name": "16w3-host", "click": ".wb-projects [cmdk-item] >> text=A folder on another machine…", "wait": ".wb-projects #host-alias", "settle": 300, "expect": "document.querySelector('.wb-projects .op-go').disabled"},
    {"name": "16w4-back", "click": ".wb-projects [aria-label=Back]", "wait": ".wb-projects [cmdk-input]", "settle": 200, "expect": "document.activeElement.matches('.wb-projects [cmdk-input]')"},
    {"name": "16w5-folder", "click": ".wb-projects [cmdk-item] >> text=Choose a folder…", "wait": ".start h1:has-text('New thread in receipts')", "settle": 500,
     "expect": "document.querySelector('.start textarea').value === 'Which receipts are open?' && document.activeElement.matches('.start textarea') && document.querySelectorAll('.sb-unsent').length === 1"},
    # One typed in full is the one in CodeNib, not a second copy of it.
    {"name": "16w6-typed", "click": ".where-bar .wb-pick >> nth=0", "type": "https://github.com/Example/Shop", "press": "Enter", "wait": ".where-bar .wb-label:has-text('shop / main')", "settle": 500,
     "expect": "!document.querySelector('.nt-machine') && document.querySelector('.start textarea').value === 'Which receipts are open?'"},
    # Half a name is the project in CodeNib that it fits, before GitHub's.
    {"name": "16w7-half", "click": ".where-bar .wb-pick >> nth=0", "type": "example/sh", "settle": 300,
     "expect": "((all) => /^example.shop/.test(all[0].textContent) && all[0].dataset.selected === 'true' && all.some((r) => /^example.sh($|looking|on GitHub)/.test(r.textContent)))([...document.querySelectorAll('.wb-projects [cmdk-item]')])"},
    {"name": "16w8-kept", "press": "Enter", "settle": 300, "expect": "!document.querySelector('.wb-projects') && document.activeElement.matches('.start textarea')"},
    # A folder on a host: the first return takes the one that fits, the next opens it.
    {"name": "16wa-host", "click": ".where-bar .wb-pick >> nth=0", "settle": 200},
    {"name": "16wb-host", "click": ".wb-projects [cmdk-item] >> text=A folder on another machine…", "wait": ".wb-projects #host-alias", "settle": 200},
    {"name": "16wc-alias", "click": ".wb-projects #host-alias", "wait": ".picker-menu >> text=build-box", "settle": 200},
    {"name": "16wd-chosen", "click": ".picker-menu >> text=build-box", "wait": ".wb-projects #host-path", "settle": 400},
    {"name": "16we-fits", "click": ".wb-projects #host-path", "type": "/home/dev/code/re", "wait": ".add-suggest >> text=receipts", "settle": 300},
    {"name": "16wf-taken", "press": "Enter", "wait": ".wb-projects >> text=A git checkout.", "settle": 400, "expect": "document.querySelector('.wb-projects #host-path').value.replace(/[/]$/, '') === '/home/dev/code/receipts'"},
    {"name": "16wg-open", "press": "Enter", "wait": ".start h1:has-text('New thread in receipts')", "timeout": 15000, "settle": 400, "expect": "!document.querySelector('.wb-projects') && document.querySelector('.start textarea').value === 'Which receipts are open?'"
               # Two projects of one name are told apart by the machine.
               " && [...document.querySelectorAll('.sb-repo')].filter((r) => r.querySelector('.sb-repo-name').textContent === 'receipts').map((r) => r.querySelector('.co-host')?.textContent ?? '').sort().join('|') === '|build-box'"},
    # One this Mac may not see can still be another machine's to clone.
    {"name": "16w9-unseen", "click": ".where-bar .wb-pick >> nth=0", "type": "https://github.com/acme/vault", "wait": ".wb-projects .op-note >> text=acme/vault was not found", "settle": 300,
     "expect": "((all) => /^acme.vault.*not seen from this Mac/.test(all[0].textContent) && all[0].dataset.selected === 'true')([...document.querySelectorAll('.wb-projects [cmdk-item]')])"},
    {"name": "16w10-chosen", "press": "Enter", "wait": ".nt-machine .nt-where input", "settle": 300, "expect": "document.querySelector('.nt-where input').value === '~/CodeNib/acme/vault'"},
    # The same from Open a project, where it is made at once.
    {"name": "16x-dialog", "click": "text=Open a project", "wait": ".add-dialog [cmdk-item] >> text=Start from scratch…", "settle": 200},
    {"name": "16x1-step", "click": ".add-dialog [cmdk-item] >> text=Start from scratch…", "wait": ".add-dialog #new-project", "settle": 300,
     "expect": "document.querySelector('.add-dialog .op-go').disabled && /Open on\\s*This Mac/.test(document.querySelector('.op-to').textContent)"},
    {"name": "16x2-made", "type": "sketches", "press": "Enter", "wait": ".start h1:has-text('New thread in sketches')", "timeout": 15000, "settle": 400,
     "expect": "!document.querySelector('.add-dialog') && window.__PLACED__.fresh && window.__PLACED__.folder === '~/CodeNib/sketches' && document.activeElement.matches('.start textarea')"
               " && /New thread/.test(document.querySelector('.app-sidebar [data-current=yes]')?.textContent)"},
    # CodeNib itself: told what to do, it has a thread do it in a project, and
    # its own conversation leads there. A mode chosen for changes is not for it:
    # Plan would have it start nothing.
    {"name": "17-ask", "click": '.app-sidebar >> text="Ask CodeNib"', "run": "localStorage.setItem('codenib.task-mode', 'plan')", "wait": ".nt-examples button >> nth=2", "timeout": 30000, "settle": 500,
     "expect": "document.activeElement.matches('.start textarea') && !document.querySelector('.where-bar') && !document.querySelector('.app-sidebar .sb-home button[title*=Finder]') && ![...document.querySelectorAll('.nt-examples button')].some((b) => /home/.test(b.textContent))"},
    {"name": "17a-told", "type": "Find out what HALF does in shop", "press": "Enter", "wait": '.tp-handed:has-text("What does HALF do") .is-needs', "timeout": 60000, "settle": 300},
    {"name": "17b-report", "run": "localStorage.removeItem('codenib.task-mode')", "wait": '.tp-say .md-link:has-text("shop#")', "timeout": 60000, "settle": 1200,
     "expect": "[...document.querySelectorAll('.tp-handed')].length === 2 && [...document.querySelectorAll('.tp-handed')].every((r) => r.scrollWidth <= r.clientWidth + 1 && /Claude Code in shop/.test(r.textContent)) && /Find out what HALF/.test(document.querySelector('.sb-home').textContent)"},
    {"name": "17b1-rests", "wait": 'textarea[placeholder^="Follow up"], textarea[placeholder^="Go ahead"]', "timeout": 60000,
     "expect": "!document.querySelector('textarea[placeholder^=\"Go ahead\"]')"},
    {"name": "17c-there", "click": ".tp-handed >> nth=0", "wait": '.tv-title:has-text("What does HALF do"), .tb-path:has-text("What does HALF do"), .toolbar:has-text("What does HALF do")', "timeout": 15000, "settle": 600},
    # A kernel is made faster in its thread: the sheet fills as it is measured.
    {"name": "18-kernel", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 30000, "settle": 600},
    {"name": "18a-looking", "click": ".start textarea", "type": "Make the scale kernel faster", "press": "Enter", "wait": ".vs", "timeout": 60000, "settle": 50},
    {"name": "18b-why", "wait": '.vs-row:first-child .vs-bar', "timeout": 60000, "settle": 200,
     "expect": "/^scale on the /.test(document.querySelector('.vs-head').textContent) && document.querySelector('.vs-input').textContent === 'n 400,000' && /ms$/.test(document.querySelector('.vs-ms').textContent)"},
    {"name": "18c-tried", "wait": '.vs-row[data-verdict="faster"] .status-mark', "timeout": 90000},
    {"name": "18d-rests", "wait": 'textarea[placeholder^="Follow up"]', "timeout": 60000, "settle": 600,
     "expect": sheet + " && ((rows) => rows.length === 3 && rows[1].dataset.state === 'wrong' && !rows[1].querySelector('.vs-keep, .vs-bar') && rows[2].getAttribute('aria-current') === 'true' && /^−\\d+%$/.test(rows[2].querySelector('.vs-saved').textContent) && /No loss could be told from chance at n 200,000\\..*Its answer is right on new data at 3 sets of sizes/.test(document.querySelector('.vs-why').textContent) && !document.querySelector('.vs-there'))([...document.querySelectorAll('.vs-row')])"
               # Names and bars begin on one line each, and figures end on one.
               " && [['.vs-title', 'left'], ['.vs-lane', 'left'], ['.vs-ms', 'right'], ['.vs-saved', 'right']].every(([part, side]) => ((at) => at.length > 1 && at.every((b) => Math.abs(b[side] - at[0][side]) <= 1))([...document.querySelectorAll('.vs-row ' + part)].map((e) => e.getBoundingClientRect())))"},
    # The chart over it: every turn is a dot, the wrong one is crossed out, the
    # best steps down, and a row pointed at is read above and marked there.
    {"name": "18d1-chart", "hover": ".vs-row:nth-child(2)", "wait": '.vs-col:nth-child(2)[data-on="true"]', "timeout": 5000, "settle": 200,
     "expect": "((cols, read) => cols[2].dataset.led === 'true' && cols[2].querySelectorAll('.vs-turn').length >= 8 && !!cols[2].querySelector('.vs-drop') && !!cols[1].querySelector('.vs-not') && !cols[1].querySelector('.vs-turn') && read[0].textContent === 'Wrong' && document.querySelectorAll('.vs-names > span').length >= 3)([...document.querySelectorAll('.vs-col')], [...document.querySelectorAll('.vs-read dd')])"},
    # An experiment stands with what it was made on, and is no version.
    {"name": "18e-before", "click": ".vs-row:first-child .vs-pick", "wait": ".vs-held li", "settle": 200,
     "expect": "((all) => all.length === 1 && /^\\d+(\\.\\d)?%One addition of the 48, to see what they take[\\d.]+ .s$/.test(all[0].textContent))([...document.querySelectorAll('.vs [aria-label=Experiments] li')])"},
    {"name": "18f-line", "click": ".vs-held li:first-child .icon-tool", "settle": 200, "type": "Unroll this one",
     "expect": "/fast.scale.c:\\d, \\d+% of the time/.test(document.body.textContent) && document.activeElement.value === 'Unroll this one'"},
    # Back to the code before, and to the fast one again, measured once more.
    {"name": "18g-back", "click": ".vs-row:first-child .vs-keep", "wait": ".vs-row:first-child .status-mark", "timeout": 30000, "settle": 600,
     "expect": "!document.querySelector('.vs-row:last-child .status-mark')"},
    {"name": "18h-kept", "click": ".vs-row:last-child .vs-keep", "wait": ".vs-why >> text=Measured again as you kept it", "timeout": 60000, "settle": 600,
     "expect": "!!document.querySelector('.vs-row:last-child .status-mark')"},
    {"name": "18i-change", "click": ".vs-why button", "wait": ".review-page .vs", "timeout": 30000, "settle": 800,
     "expect": sheet + " && document.querySelectorAll('.review-page .vs-row').length === 3 && !!document.querySelector('.review-page .diff')"},
    # It goes on with the code and does not measure it: the person does.
    {"name": "18j-unmeasured", "click": '.app-sidebar >> text="Make the scale kernel faster"', "wait": 'textarea[placeholder^="Follow up"]', "timeout": 15000, "settle": 400,
     "expect": "!document.querySelector('.tp-measure')"},
    {"name": "18k-unmeasured", "click": 'textarea[placeholder^="Follow up"]', "press": "Enter", "wait": ".tp-measure:enabled", "timeout": 60000, "settle": 400,
     "expect": "/^Measure scale on the /.test(document.querySelector('.tp-measure').innerText.trim()) && document.querySelectorAll('.vs-row').length === 3 && !document.querySelector('.vs-row .status-mark.is-done')"},
    {"name": "18l-measured", "click": ".tp-measure", "wait": '.vs-row:nth-child(4)[data-verdict="faster"]', "timeout": 90000},
    {"name": "18m-measured", "wait": '.vs-row:nth-child(4) .status-mark.is-done', "timeout": 30000, "settle": 800,
     "expect": "!document.querySelector('.tp-measure') && /Unroll this one/.test(document.querySelector('.vs-row:nth-child(4) .vs-title').textContent)"},
    # A version that was measured is kept without hearing the agent out.
    {"name": "18n-goes-on", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 30000, "settle": 600},
    {"name": "18o-measured", "click": ".start textarea", "type": "Make the scale kernel faster, and do not stop", "press": "Enter", "wait": '.vs-row[data-verdict="faster"] .vs-keep', "timeout": 90000, "settle": 600,
     "expect": "!document.querySelector('textarea[placeholder^=\"Follow up\"]') && document.querySelectorAll('.vs-keep').length === 1 && /It is being timed at n 200,000 now\\./.test(document.querySelector('.vs-why').textContent) && ((saved, keep) => /^−\\d+%$/.test(saved.textContent) && getComputedStyle(saved).visibility === 'visible' && saved.getBoundingClientRect().right <= keep.getBoundingClientRect().left)(document.querySelector('.vs-row:last-child .vs-saved'), document.querySelector('.vs-keep'))"},
    {"name": "18p-kept", "click": ".vs-row:last-child .vs-keep", "wait": ".vs-why >> text=Measured again as you kept it", "timeout": 60000, "settle": 600,
     "expect": "!!document.querySelector('.vs-row:last-child .status-mark') && !!document.querySelector('textarea[placeholder^=\"Follow up\"]')"},
    # It was kept before the other sizes were timed, so that is made up for: at
    # one of them it is the slower, which its row says without a click.
    {"name": "18q-slower", "click": ".vs-row:first-child .vs-pick", "wait": ".vs-row:last-child .vs-there", "timeout": 60000, "settle": 600,
     # With that line it is a row of two lines, 56px.
     "expect": "((there, title) => /^Slower at n 200,000, \\+\\d+%$/.test(there.textContent) && there.scrollWidth <= there.clientWidth + 1 && Math.abs(there.getBoundingClientRect().left - title.getBoundingClientRect().left) < 1 && Math.abs(there.parentElement.getBoundingClientRect().height - 56) <= 1)(document.querySelector('.vs-there'), document.querySelector('.vs-row:last-child .vs-title'))"},
    {"name": "18r-why", "click": ".vs-row:last-child .vs-pick", "wait": ".vs-why >> text=At n 200,000 it takes", "settle": 300,
     "expect": "/was quicker in [01] of \\d+ turns/.test(document.querySelector('.vs-why').textContent) && !document.querySelector('.vs .is-working')"},
]))
PY
# A fast, real-service pass for chart iterations. The default still
# exercises the whole shell before the kernel scenarios.
if [[ "${ADE_ONLY:-0}" != 1 ]]; then
REPOS="[{\"path\":\"$REPO\",\"name\":\"shop\",\"remote\":\"example/shop\",\"id\":\"github.com/example/shop\",\"clones\":[\"build-box:/srv/shop\"],\"port\":$API,\"session\":\"$KEY\"}]"
(cd "$APP_DIR" && MOCK_EXTRA="$WORK/mock-extra.js" STEPS_FILE="$WORK/steps.json" ALSO="${ALSO-1000x650}" \
  node tools/check.mjs "$OUT" "$REPOS" "http://127.0.0.1:$PORT") || FOUND=1

# The parts that no step above leads to, in a window of its own and then in a
# small one: a page with its notes, a comment on a line, a file's past, a thread
# with everything one can hold, and what opens over the page.
for size in 1320x860 1000x650; do
  python3 "$HERE/window-parts.py" "$REPO" "${size%x*}" > "$WORK/parts.json"
  (cd "$APP_DIR" && MOCK_EXTRA="$WORK/mock-extra.js" VIEWPORT="$size" STEPS_FILE="$WORK/parts.json" \
    node tools/check.mjs "$OUT" "$REPOS" "http://127.0.0.1:$PORT") || FOUND=1
done

# A card done three times: one version passes, one gets it wrong and one goes
# outside its limits. They are one card and one row until the person picks.
python3 - "$REPO" > "$WORK/versions-steps.json" <<'PY'
import json, sys
repo = sys.argv[1]
item = "[role=menuitem] >> text="
cards = "[...document.querySelectorAll('.board-col[aria-label=%s] .board-card')].filter((c) => /add TWICEOFF/.test(c.textContent))"
rows = "[...document.querySelectorAll('.app-sidebar .sb-task[data-task]')].filter((r) => /add TWICEOFF/.test(r.textContent))"
till = {"path": "/Users/me/code/till", "name": "till", "id": "till"}
had = {"snapshot": True, "tree": {"pages": [], "docs": []},
       "recent": [{"id": "SEEN1", "kind": "question", "title": "Which tills are open?", "need": "needs", "at": "2026-12-07T15:03:45Z"},
                  {"id": "SEEN2", "kind": "change", "title": "Name the tills", "need": "done", "at": "2026-12-06T15:03:45Z"}],
       "waiting": [{"id": "CARD1", "text": "Count the coins", "agent": "claude-code", "model": "", "effort": "", "mode": "auto", "limits": {}, "created": "2026-12-07T15:03:45Z"}]}
def model(row, name):
    at = f".card-makers li >> nth={row} >> [aria-label^='Model']"
    return [{"name": f"20c-{name}", "click": at, "wait": f"{item}{name}", "settle": 200},
            {"name": f"20c1-{name}", "click": f"{item}{name}", "wait": f".card-makers li >> nth={row} >> text={name}", "settle": 200}]
print(json.dumps([
    # From the project's own page, which leaves its threads listed.
    {"name": "20-project", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 60000, "settle": 500},
    {"name": "20-board", "run": "window.__MENU__('inbox')", "wait": ".board-new", "settle": 500},
    {"name": "20a-card", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 300,
     "expect": "!document.querySelector('.card-makers') && /1 version/.test(document.querySelector('.card-by').textContent) && document.querySelector('.card-foot [type=submit]').textContent.trim() === 'Start'"},
    {"name": "20a1-words", "click": ".card-dialog textarea", "type": "add TWICEOFF to discount(): sonnet takes five percent, haiku also writes notes.txt"},
    {"name": "20b-menu", "click": ".card-by >> text=1 version", "wait": item + "3 versions", "settle": 200},
    {"name": "20b1-three", "click": item + "3 versions", "wait": ".card-makers li >> nth=2", "settle": 300,
     "expect": "document.querySelectorAll('.card-makers li').length === 3 && /only the project's tests do/.test(document.querySelector('.card-dialog').textContent)"},
    *model(1, "Sonnet"), *model(2, "Haiku"),
    # A mode that asks would stop each of them for the same question.
    {"name": "20d-asks", "click": ".card-makers li >> nth=2 >> [aria-label^='Mode']", "wait": item + "Manual", "settle": 200},
    {"name": "20d1-asks", "click": item + "Manual", "wait": ".card-asks", "settle": 200,
     "expect": "document.querySelector('.card-foot [type=submit]').disabled"},
    {"name": "20d2-auto", "click": ".card-makers li >> nth=2 >> [aria-label^='Mode']", "wait": item + "Auto", "settle": 200},
    {"name": "20d3-auto", "click": item + "Auto", "settle": 300, "expect": "!document.querySelector('.card-asks')"},
    {"name": "20e-only", "click": "[placeholder='Any file']", "type": "shop"},
    {"name": "20e1-pass", "click": "[placeholder=\"The project's tests\"]", "type": "grep -A1 TWICEOFF shop/pricing.py | grep -q '0.9$'", "settle": 200},
    {"name": "20f-added", "click": ".card-foot >> text=Add to To do", "wait": ".board-col[aria-label='To do'] .board-card", "settle": 400,
     "expect": f"((c) => /Runs 3 agents/.test(c[0].textContent) && /Start it: runs 3 agents/.test(c[0].querySelector('.board-start').title))({cards % json.dumps('To do')})"},
    {"name": "20g-works", "click": ".board-start", "wait": ".board-col[aria-label='In progress'] >> text=/of 3 done/", "timeout": 30000, "settle": 100,
     "expect": f"{cards % json.dumps('In progress')}.length === 1 && {rows}.length === 1"},
    {"name": "20h-ended", "wait": ".board-col[aria-label='Review'] .board-card:has-text('add TWICEOFF') >> text=1 of 3 passed", "timeout": 60000, "settle": 400,
     "expect": f"{cards % 'Review'}.length === 1 && {rows}.length === 1"},
    # Back to In progress, it asks what to do next, and of which version.
    {"name": "20h1-back", "drop": [".board-col[aria-label='Review'] .board-card:has-text('add TWICEOFF')", ".board-col[aria-label='In progress']"], "wait": ".again-to label >> nth=2", "settle": 300,
     "expect": "((b) => b.textContent === 'Try again' && !b.disabled && document.querySelectorAll('.again-to [aria-checked=true]').length === 3 && /Passed its check/.test(document.querySelector('.again-to').textContent))(document.querySelector('.card-foot [type=submit]'))"},
    {"name": "20h2-words", "click": ".card-dialog textarea", "type": "And for two codes?", "expect": "document.querySelector('.card-foot [type=submit]').textContent === 'Send'"},
    {"name": "20h3-not", "press": "Escape", "settle": 300, "expect": f"!document.querySelector('.card-dialog') && {cards % 'Review'}.length === 1"},
    {"name": "20i-compare", "click": ".board-col[aria-label='Review'] .board-card:has-text('add TWICEOFF')", "wait": ".take", "settle": 400,
     "expect": "((shown) => shown.length === 1 && /Passed its check/.test(shown[0].textContent) && /Open pull request/.test(shown[0].textContent) && !document.querySelector('.take-more').open)([...document.querySelectorAll('.review-page > .take-grid .take')])"},
    {"name": "20i1-why", "click": ".take-more summary", "settle": 300,
     "expect": "((why) => why.length === 2 && /Its check failed/.test(why[0]) && /outside its limits.*notes.txt/.test(why[1]) && why.every((w) => !/Open pull request/.test(w)))([...document.querySelectorAll('.take-more .take')].map((t) => t.textContent))"},
    {"name": "20j-review", "click": ".take >> nth=0 >> text=Review", "wait": ".review-head >> text=Version 1 of 3", "timeout": 20000, "settle": 400},
    {"name": "20j1-back", "click": ".review-head >> text=Version 1 of 3", "wait": ".take", "settle": 300},
    # The project is on GitHub, so a version is taken as a pull request, whose
    # words are read first; merging it here is a click further.
    {"name": "20j2-pull", "click": ".take >> text=Open pull request", "wait": "[role=dialog] input:not([disabled])", "settle": 300,
     "expect": "document.querySelector('[role=dialog] input').value.length > 0 && /Nothing is pushed until you confirm/.test(document.querySelector('[role=dialog]').textContent)"},
    {"name": "20j3-not", "press": "Escape", "settle": 300, "expect": "!document.querySelector('[role=dialog]') && !!document.querySelector('.take')"},
    {"name": "20j4-other", "click": ".take [aria-label='Other ways to take it']", "wait": item + "/^Merge into /", "settle": 200},
    {"name": "20k-pick", "click": item + "/^Merge into /", "wait": ".review-head >> text=Version 1 was picked", "timeout": 30000, "settle": 500,
     "expect": "/2 not picked/.test(document.querySelector('.take-more summary').textContent) && !document.querySelector('.tv-actions')"},
    {"name": "20l-away", "click": ".take-more summary", "wait": ".take-more .take >> text=Bring back", "settle": 300},
    # A message to one put away makes no new thread of it.
    {"name": "20l0-thread", "click": ".take-more .take >> text=Open conversation", "wait": ".tv-box textarea[placeholder^='Bring this version back']", "settle": 300},
    {"name": "20l0a-sent", "click": ".tv-box textarea", "type": "Go on", "press": "Enter", "wait": "[data-sonner-toast] >> text=bring it back first", "timeout": 15000, "settle": 300, "allowErrors": True,
     "expect": "document.querySelector('.tv-box textarea').value === 'Go on'"},
    {"name": "20l0b-page", "run": "window.__MENU__('go-back')", "wait": ".take-more summary", "settle": 300},
    {"name": "20l0c-open", "run": "document.querySelector('.take-more').open = true", "settle": 200},
    {"name": "20l1-back", "click": ".take-more .take >> text=Bring back", "wait": ".take-more summary >> text=1 did not pass", "timeout": 30000, "settle": 500,
     "expect": "/1 not picked/.test(document.querySelector('.review-page').textContent) && document.querySelectorAll('.take').length === 3"},
    # It is a row of its own again, wherever the list ends.
    {"name": "20l2-rows", "run": "[...document.querySelectorAll('.app-sidebar button')].find((b) => /^Show all/.test(b.textContent))?.click()", "settle": 300,
     "expect": f"{rows}.length === 2"},
    # A new card can start at once, without waiting in To do.
    {"name": "20m-board", "run": "window.__MENU__('inbox')", "wait": ".board-new", "settle": 400},
    {"name": "20m1-card", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 200},
    {"name": "20m2-words", "click": ".card-dialog textarea", "type": "What does price_of() give for a plum?"},
    {"name": "20m3-start", "click": ".card-foot [type=submit]", "wait": ".board-card:has-text('for a plum')", "timeout": 20000, "settle": 300,
     "expect": "!document.querySelector('.card-dialog') && !/for a plum/.test(document.querySelector('.board-col[aria-label=\"To do\"]').textContent)"},
    # An answer that was read stays in Review until the person is done with it.
    {"name": "20n-answered", "wait": ".board-col[aria-label='Review'] .board-card:has(.board-start:not(.board-archive)):has-text('for a plum') .board-start", "timeout": 60000, "settle": 200},
    {"name": "20n1-read", "click": ".board-col[aria-label='Review'] .board-card:has(.board-start:not(.board-archive)):has-text('for a plum') .board-open", "wait": ".tv-actions >> text=Done", "settle": 2500,
     "expect": "[...document.querySelectorAll('.tv-actions button')].some((b) => b.textContent.trim() === 'Done')"},
    # Its doc update can have the same title and stay in Review. Follow the
    # answer's own card through the move.
    {"name": "20n2-stays", "run": "window.__MENU__('inbox')", "wait": ".board-col[aria-label='Review'] .board-card:has(.board-start:not(.board-archive)):has-text('for a plum')", "settle": 300,
     "expect": "!!(window.__plum = [...document.querySelectorAll('.board-col[aria-label=Review] .board-card')].find((c) => /for a plum/.test(c.textContent) && c.querySelector('.board-start:not(.board-archive)'))?.dataset.card)"},
    {"name": "20n3-done", "click": ".board-col[aria-label='Review'] .board-card:has(.board-start:not(.board-archive)):has-text('for a plum') .board-start", "wait": ".board-col[aria-label='Done'] .board-card:has-text('for a plum')", "settle": 300,
     "expect": "[...document.querySelectorAll('.board-col[aria-label=Done] .board-card')].some((c) => c.dataset.card === window.__plum)"
               " && ![...document.querySelectorAll('.board-col[aria-label=Review] .board-card')].some((c) => c.dataset.card === window.__plum)"
               " && !document.querySelector('.board-col[aria-label=Done] .board-start:not(.board-archive)')"},
    # Asked more, it comes back.
    {"name": "20n4-open", "click": ".board-col[aria-label='Done'] .board-card:has-text('for a plum') .board-open", "wait": ".tv-box textarea", "settle": 400,
     "expect": "![...document.querySelectorAll('.tv-actions button')].some((b) => b.textContent.trim() === 'Done')"},
    {"name": "20n5-more", "click": ".tv-box textarea", "type": "And for a pear?", "press": "Enter", "wait": ".tv-actions >> text=Done", "timeout": 60000, "settle": 300},
    {"name": "20n6-end", "click": ".tv-actions button:has-text('Done')", "settle": 1200,
     "expect": "document.querySelector('.task-view') && ![...document.querySelectorAll('.tv-actions button')].some((b) => b.textContent.trim() === 'Done')"},
    # Two answers, one of which is asked for again: the card is at work until it
    # is there, and only that version's agent runs.
    # One at work is stopped as it is archived. A message carries it on, which
    # puts it back; then it waits for the person, and can be archived as well.
    {"name": "20o-board", "run": "window.__MENU__('inbox')", "wait": ".board-new", "settle": 300},
    {"name": "20o1-new", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 200},
    {"name": "20o2-words", "click": ".card-dialog textarea", "type": "Say slowly what a kiwi costs"},
    {"name": "20o3-works", "click": ".card-foot [type=submit]", "wait": ".board-col[aria-label='In progress'] .board-card:has-text('a kiwi')", "timeout": 20000, "settle": 1500},
    {"name": "20o4-stopped", "hover": ".board-card:has-text('a kiwi')", "click": "[aria-label^='Stop and archive: Say slowly']", "wait": "[data-sonner-toast] >> text=Stopped and archived", "timeout": 20000, "settle": 300,
     "expect": "!/a kiwi/.test(document.querySelector('.board').textContent) && !/a kiwi/.test(document.querySelector('.app-sidebar').textContent)"},
    {"name": "20o5-archived", "click": ".inbox-away", "wait": ".task-row:has-text('a kiwi') >> text=/stopped by you/i", "timeout": 30000, "settle": 300},
    {"name": "20o6-open", "click": ".task-row:has-text('a kiwi') .task-main", "wait": ".tv-box textarea", "settle": 400},
    {"name": "20o7-more", "click": ".tv-box textarea", "type": "Go on", "press": "Enter", "wait": ".tv-actions >> text=Done", "timeout": 60000, "settle": 300},
    {"name": "20o8-back", "run": "window.__MENU__('inbox')", "wait": "[role=tab]:has-text('Board')", "settle": 300},
    {"name": "20o9-there", "click": "[role=tab]:has-text('Board')", "wait": ".board-col[aria-label='Review'] .board-card:has-text('a kiwi')", "settle": 300},
    {"name": "20o10-both", "hover": ".board-card:has-text('a kiwi')", "run": "window.__NEEDS__ = parseInt(document.querySelector('.inbox-title .two-tone').textContent)", "settle": 200,
     "expect": "((a, b) => a.right <= b.left)(...[...document.querySelectorAll('.board-col[aria-label=Review] .board-card')].filter((c) => /a kiwi/.test(c.textContent)).flatMap((c) => [c.querySelector('.board-archive'), c.querySelector('.board-start:not(.board-archive)')]).map((b) => b.getBoundingClientRect()))"},
    {"name": "20o11-waits", "click": "[aria-label^='Archive: Say slowly']", "settle": 300,
     "expect": "!/a kiwi/.test(document.querySelector('.board').textContent) && !/a kiwi/.test(document.querySelector('.app-sidebar').textContent) && (parseInt(document.querySelector('.inbox-title .two-tone')?.textContent) || 0) === window.__NEEDS__ - 1"},
    {"name": "20o12-list", "click": ".inbox-away", "wait": ".task-row:has-text('a kiwi')", "settle": 200},
    {"name": "20o13-restore", "click": ".task-row:has-text('a kiwi') >> text=Restore", "settle": 200},
    {"name": "20o14-as-was", "click": "[role=tab]:has-text('Board')", "wait": ".board-col[aria-label='Review'] .board-card:has-text('a kiwi')", "settle": 200},
    # Of a card with several versions, each is stopped, and nothing compares them.
    {"name": "20o15-new", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 200},
    {"name": "20o16-words", "click": ".card-dialog textarea", "type": "Say slowly what a lime costs"},
    {"name": "20o17-menu", "click": ".card-by >> text=1 version", "wait": item + "2 versions", "settle": 200},
    {"name": "20o18-two", "click": item + "2 versions", "wait": ".card-makers li >> nth=1", "settle": 200},
    {"name": "20o19-works", "click": ".card-foot [type=submit]", "wait": ".board-col[aria-label='In progress'] .board-card:has-text('a lime')", "timeout": 20000, "settle": 1500},
    {"name": "20o20-stopped", "hover": ".board-card:has-text('a lime')", "click": "[aria-label^='Stop and archive: Say slowly what a lime']", "wait": "[data-sonner-toast] >> text=Stopped and archived", "timeout": 20000, "settle": 4000,
     "expect": "!/a lime/.test(document.querySelector('.board').textContent) && !/a lime/.test(document.querySelector('.app-sidebar').textContent)"},
    {"name": "20o21-list", "click": ".inbox-away", "wait": ".task-row:has-text('a lime')", "settle": 300, "expect": "document.querySelectorAll('.inbox .task-row').length === 1"},
    {"name": "20o22-restore", "click": ".task-row:has-text('a lime') >> text=Restore", "settle": 200},
    {"name": "20o23-ended", "click": "[role=tab]:has-text('Board')", "wait": ".board-col[aria-label='Review'] .board-card:has-text('a lime')", "settle": 300,
     "expect": "!/a lime/.test(document.querySelector('.board-col[aria-label=\"In progress\"]').textContent) && !/Compar/.test(document.querySelector('.board').textContent)"},
    {"name": "20p-card", "run": "window.__MENU__('inbox')", "wait": ".board-new", "settle": 300},
    {"name": "20p1-new", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 200},
    {"name": "20p2-words", "click": ".card-dialog textarea", "type": "What does price_of() give for a fig?"},
    {"name": "20p3-menu", "click": ".card-by >> text=1 version", "wait": item + "2 versions", "settle": 200},
    {"name": "20p4-two", "click": item + "2 versions", "wait": ".card-makers li >> nth=1", "settle": 200,
     # Another agent compares them, unless the person says no.
     "expect": "document.querySelector('.card-compare [role=switch]').dataset.state === 'checked' && document.querySelectorAll('.card-compare .wb-pick').length > 1"},
    {"name": "20p4a-alone", "click": ".card-compare [role=switch]", "settle": 200, "expect": "!document.querySelector('.card-compare .wb-pick')"},
    {"name": "20p5-answers", "click": ".card-foot [type=submit]", "wait": ".board-col[aria-label='Review'] .board-card:has-text('for a fig') >> text=2 answers", "timeout": 60000, "settle": 300},
    {"name": "20p6-back", "drop": [".board-col[aria-label='Review'] .board-card:has-text('for a fig')", ".board-col[aria-label='In progress']"], "wait": ".again-to label >> nth=1", "settle": 200},
    {"name": "20p7-none", "click": ".again-to label >> nth=0", "settle": 100, "expect": "document.querySelectorAll('.again-to [aria-checked=true]').length === 1 && [...document.querySelectorAll('.again-to small')].every((s) => parseFloat(getComputedStyle(s).fontSize) >= 13)"},
    {"name": "20p8-again", "click": ".card-foot [type=submit]", "wait": ".board-col[aria-label='In progress'] .board-card:has-text('for a fig') >> text=1 of 2 done", "timeout": 20000, "settle": 50,
     "expect": "!document.querySelector('.card-dialog')"},
    {"name": "20p9-there", "wait": ".board-col[aria-label='Review'] .board-card:has-text('for a fig') >> text=2 answers", "timeout": 60000, "settle": 300},
    # Answers are not picked. An agent reads them against each other, and what
    # it found stands above them; the card stays one until the person is done.
    {"name": "20p10-page", "click": ".board-col[aria-label='Review'] .board-card:has-text('for a fig'):has-text('2 versions') .board-open", "wait": ".take >> nth=1", "settle": 400,
     "expect": "/2 answers$/.test(document.querySelector('.toolbar-path').textContent) && !/Take none/.test(document.querySelector('.tv-actions').textContent) && document.querySelectorAll('.take').length === 2"},
    {"name": "20p11-who", "click": ".tv-actions >> text=Compare", "wait": item + "Claude Code", "settle": 200,
     "expect": "/wrote version 1 and 2/.test(document.querySelector('[role=menu]').textContent)"},
    {"name": "20p12-works", "click": item + "Claude Code", "wait": ".take-compared", "timeout": 20000, "settle": 50},
    {"name": "20p13-there", "wait": ".take-compared >> text=Where they differ", "timeout": 60000, "settle": 400,
     "expect": "document.querySelectorAll('.take').length === 3 && document.querySelector('.take').matches('.take-compared') && /Compare again/.test(document.querySelector('.tv-actions').textContent)"},
    {"name": "20p14-thread", "click": ".take-compared >> text=Open conversation", "wait": ".tv-head >> text=Compares 2 versions", "timeout": 20000, "settle": 400},
    {"name": "20p15-back", "click": ".tv-head >> text=Compares 2 versions", "wait": ".take-compared", "settle": 300},
    {"name": "20p16-one", "run": "window.__MENU__('inbox')", "wait": ".board-col[aria-label='Review'] .board-card:has-text('for a fig'):has-text('2 versions')", "settle": 300,
     "expect": "!/Compare the 2 answers/.test(document.querySelector('.board').textContent + document.querySelector('.app-sidebar').textContent)"},
    {"name": "20p17-open", "click": ".board-col[aria-label='Review'] .board-card:has-text('for a fig'):has-text('2 versions') .board-open", "wait": ".take-compared", "settle": 200},
    {"name": "20p18-done", "click": ".tv-actions >> text=Done", "settle": 1200, "expect": "![...document.querySelectorAll('.tv-actions button')].some((b) => b.textContent.trim() === 'Done')"},
    {"name": "20p19-board", "run": "window.__MENU__('inbox')", "wait": ".board-col[aria-label='Done'] .board-card:has-text('for a fig'):has-text('2 versions')", "settle": 300},
    # Versions that changed files are compared by themselves, once.
    {"name": "20p20-new", "click": ".board-new", "wait": ".card-dialog textarea", "settle": 200},
    {"name": "20p21-words", "click": ".card-dialog textarea", "type": "add PAIROFF to discount()"},
    {"name": "20p22-menu", "click": ".card-by >> text=1 version", "wait": item + "3 versions", "settle": 200},
    {"name": "20p23-three", "click": item + "3 versions", "wait": ".card-compare .wb-pick >> nth=0", "settle": 200},
    {"name": "20p24-who", "click": ".card-compare .wb-pick >> nth=0", "wait": item + "Claude Code", "settle": 200},
    {"name": "20p25-claude", "click": item + "Claude Code", "wait": ".card-compare >> text=Claude Code", "settle": 200},
    {"name": "20p26-pass", "click": "[placeholder=\"The project's tests\"]", "type": "grep -q PAIROFF shop/pricing.py"},
    {"name": "20p27-start", "click": ".card-foot [type=submit]", "wait": ".board-card:has-text('add PAIROFF')", "timeout": 20000, "settle": 200},
    {"name": "20p28-open", "click": ".board-card:has-text('add PAIROFF') .board-open", "wait": ".take-compared >> text=Where the result differs", "timeout": 90000, "settle": 400,
     "expect": "((t) => t.length === 4 && t[0].matches('.take-compared') && t.slice(1).every((x) => /Passed its check/.test(x.textContent) && /Open pull request/.test(x.textContent)))([...document.querySelectorAll('.take')]) && /Compare again/.test(document.querySelector('.tv-actions').textContent)"},
    # The comparison is long, and still the versions are seen below it, beside
    # each other; each opens by itself.
    {"name": "20p28a-short", "settle": 100,
     "expect": "((t) => t.slice(1).every((x) => x.getBoundingClientRect().top === t[1].getBoundingClientRect().top && x.getBoundingClientRect().top < innerHeight - 200) && t.every((x) => x.querySelector('.clip-room').dataset.cut && x.querySelector('.clip > button').textContent === 'Show all'))([...document.querySelectorAll('.take')])"},
    {"name": "20p28b-all", "click": ".take-compared .clip > button", "settle": 200,
     "expect": "((c) => c.querySelector('button').textContent === 'Show less' && c.querySelector('.clip-room').offsetHeight === c.querySelector('.clip-words').offsetHeight)(document.querySelector('.take-compared .clip'))"},
    {"name": "20p28c-less", "click": ".take-compared .clip > button", "settle": 200, "expect": "document.querySelector('.take-compared .clip-room').offsetHeight === 240"},
    {"name": "20p28d-one", "click": ".take >> nth=1 >> text=Show all", "settle": 200,
     "expect": "((t) => t[1].offsetHeight > t[2].offsetHeight + 20 && t[2].offsetHeight === t[3].offsetHeight && !t[1].querySelector('.clip-room').dataset.cut)([...document.querySelectorAll('.take')])"},
    # Once a version goes on, it says that it is from before.
    {"name": "20p29-thread", "click": ".take >> nth=1 >> text=Open conversation", "wait": ".tv-box textarea", "settle": 400},
    {"name": "20p30-more", "click": ".tv-box textarea", "type": "Also for small letters", "press": "Enter", "wait": ".tv-events >> text=Also for small letters", "timeout": 20000, "settle": 300},
    {"name": "20p31-page", "run": "window.__MENU__('inbox')", "wait": ".board-col[aria-label='Review'] .board-card:has-text('add PAIROFF')", "timeout": 60000, "settle": 300},
    {"name": "20p32-since", "click": ".board-card:has-text('add PAIROFF') .board-open", "wait": ".take-compared >> text=A version went on since", "timeout": 20000, "settle": 300},
    # A second project, which is not open: the board shows what it had without
    # opening it, and says whose each card is.
    {"name": "20q-saved", "run": f"localStorage.setItem('codenib.mock-saved', {json.dumps(json.dumps([till]))}); localStorage.setItem('codenib.snapshot:{till['path']}', {json.dumps(json.dumps(had))})"},
    {"name": "20q1-off", "local": {"kind": "inbox"}, "reload": True, "wait": ".board-card >> text=Which tills are open?", "timeout": 30000, "settle": 800,
     "expect": "!window.__STARTED__ && [...document.querySelectorAll('.board-card')].every((c) => c.querySelector('.board-project')) && /tillCount the coins/.test(document.querySelector('.board-col[aria-label=\"To do\"]').textContent) && !document.querySelector('.board-card:not([draggable=true]) .board-start:not(.board-archive)')"},
    {"name": "20q2-archive", "hover": ".board-card:has-text('Name the tills')", "click": "[aria-label='Archive: Name the tills']", "settle": 300,
     "expect": "!/Name the tills/.test(document.querySelector('.board').textContent) && !/Name the tills/.test(document.querySelector('.app-sidebar').textContent)"},
    {"name": "20q3-archived", "click": ".inbox-away", "wait": ".task-row >> text=Name the tills", "settle": 300,
     "expect": "document.querySelector('.inbox-title').textContent === 'Board Archived' && !document.querySelector('[role=tab][data-state=active]') && !document.querySelector('.board-card')"},
    {"name": "20q4-restore", "click": ".task-row:has-text('Name the tills') >> text=Restore", "settle": 200, "expect": "!document.querySelector('.inbox .task-row')"},
    {"name": "20q5-board", "click": "[role=tab]:has-text('Board')", "wait": ".board-col[aria-label='Done'] >> text=Name the tills", "settle": 200},
    {"name": "20q6-list", "click": "[role=tab]:has-text('List')", "wait": ".inbox-list .task-row >> text=Name the tills", "settle": 200, "expect": "/^List/.test(document.querySelector('.inbox-title').textContent)"},
    {"name": "20q7-back", "click": "[role=tab]:has-text('Board')", "wait": ".board-new", "settle": 200},
    # A new card is for no project until the person says which.
    {"name": "20r-card", "click": ".board-new", "wait": ".card-by >> text=Choose a project", "settle": 200},
    {"name": "20r1-words", "click": ".card-dialog textarea", "type": "Count the notes", "expect": "document.querySelector('.card-foot [type=submit]').disabled"},
    {"name": "20r2-close", "press": "Escape", "settle": 300, "expect": "!document.querySelector('.card-dialog')"},
    # The board of one project.
    {"name": "20s-menu", "click": ".inbox-tags .wb-pick", "wait": item + "till", "settle": 200},
    {"name": "20s1-till", "click": item + "till", "wait": ".inbox-tags .wb-pick >> text=till", "settle": 300,
     "expect": "document.querySelectorAll('.board-card').length === 3 && !document.querySelector('.board-project') && !window.__STARTED__"},
]))
PY
(cd "$APP_DIR" && MOCK_EXTRA="$WORK/mock-extra.js" STEPS_FILE="$WORK/versions-steps.json" \
  node tools/check.mjs "$OUT" "$REPOS" "http://127.0.0.1:$PORT") || exit 1

# The kernel, in a window of its own and then in a small one: which memory its
# lines go to, at the end of the conversation and beside the change.
python3 - "$NORM" "$WORK" <<'PY'
import json, sys
from pathlib import Path
norm, work = sys.argv[1:]
# WebKit ends the text of a button like these with a line break.
rows = "[...document.querySelectorAll('.tp-far .tp-impact-row')].map((r) => r.innerText.replace(/\\s+/g, ' ').trim())"
says = (f"((all) => all.length === 3 && /^src.k. also read on line 14 New .*:26$/.test(all[0])"
        f" && /^dst.k. no longer read back/.test(all[1])"
        f" && /^load_q8 no kernel was seen to run it .*:2$/.test(all[2]))({rows})")
fits = ("[...document.querySelectorAll('.tp-far .tp-impact-row')].every((r) => r.scrollWidth <= r.clientWidth + 1)"
        " && [...document.querySelectorAll('.tp-far h3')].map((h) => h.textContent).join()"
        " === 'Read from device memory more than once,Memory not fully followed'")
# The words over the lines stand apart, and the line that reads again names
# where it was read first, in the colour of what to look at. A line that was not
# followed has a mark too, before the change and after it.
beside = """((pres) => pres.length === 4 && pres.every((pre) => {
  const words = [...pre.querySelectorAll('.mv-head .mv > span')].map((w) => w.getBoundingClientRect()).sort((a, b) => a.left - b.left);
  return words.length >= 2 && words.every((w, i) => !i || w.left >= words[i - 1].right + 4);
}))([...document.querySelectorAll('.diff.has-path')])
 && [...document.querySelectorAll('.is-add .mv-again.is-new')].map((a) => a.textContent).join() === 'line 14'
 && [...document.querySelectorAll('.is-add .mv-move')].some((m) => m.title === 'Reads src[k] from device memory, also read on line 14')
 && [...document.querySelectorAll('.is-del .mv-move:not(.is-lost)')].length === 5
 && ['.is-del', '.is-add'].every((side) => document.querySelector(`${side} .mv-move.is-lost`)?.title === 'May go to memory: it was not followed')"""
review = {"name": "18b-beside", "click": ".toolbar >> text=Review", "wait": ".rv-hunk .mv-move:not(.is-lost)", "timeout": 30000, "settle": 500, "expect": beside}
large = [
    {"name": "18-kernel", "local": {"kind": "start", "repo": norm}, "reload": True, "wait": ".start textarea", "timeout": 60000, "settle": 500},
    {"name": "18a-again", "click": ".start textarea", "type": "Write each result once", "press": "Enter", "wait": ".tp-far", "timeout": 60000, "settle": 500, "expect": f"{says} && {fits}"},
    review,
    {"name": "18c-line", "click": '.app-sidebar >> text="Write each result once"', "wait": ".tp-far", "settle": 500},
    {"name": "18d-line", "click": ".tp-far .tp-impact-row >> nth=0", "wait": ".file-editor .cm-content", "timeout": 15000, "settle": 500,
     # The list stays beside the code, to go on to its next line.
     "expect": f"/exp.src.k.. . all/.test(document.querySelector('.file-editor .cm-content').textContent) && {says}"},
]
small = [
    {"name": "18e-small", "local": {"kind": "start", "repo": norm}, "reload": True, "wait": '.app-sidebar >> text="Write each result once"', "timeout": 60000, "settle": 500},
    {"name": "18f-again", "click": '.app-sidebar >> text="Write each result once"', "wait": ".tp-far", "timeout": 30000, "settle": 500, "expect": fits},
]
for name, steps in (("large", large), ("small", small)):
    Path(work, f"norm-{name}.json").write_text(json.dumps(steps))
PY
for size in large:1320x860 small:1000x650; do
  (cd "$APP_DIR" && VIEWPORT="${size#*:}" STEPS_FILE="$WORK/norm-${size%%:*}.json" \
    node tools/check.mjs "$OUT" "[{\"path\":\"$NORM\",\"name\":\"norm\",\"port\":$NORM_API,\"session\":\"$NORM_KEY\"}]" "http://127.0.0.1:$PORT") || FOUND=1
done

# The first page, with no project in the app: it opens one from anywhere, on the
# machine it names.
FIRST='[
  {"name": "19-first", "wait": ".welcome .op-to .wb-pick", "timeout": 30000, "settle": 500,
   "expect": "((t) => /On GitHub/.test(t) && /Choose a folder….*on this Mac/.test(t) && /A folder on another machine…/.test(t) && /Start from scratch…/.test(t) && /Open on\\s*This Mac/.test(t))(document.querySelector(\".welcome\").textContent) && document.querySelector(\".op-to\").getBoundingClientRect().bottom < innerHeight"},
  {"name": "19a-machines", "click": ".op-to .wb-pick", "wait": "[role=menuitem] >> text=build-box", "settle": 300},
  {"name": "19b-box", "click": "[role=menuitem] >> text=build-box", "wait": ".op-to input", "settle": 300,
   "expect": "/Choose a folder….*on build-box/.test(document.querySelector(\".welcome\").textContent)"},
  {"name": "19c-opened", "click": ".welcome [cmdk-input]", "type": "~/code/receipts", "press": "Enter", "wait": ".where-bar .wb-pick:has-text(\"build-box\")", "timeout": 15000, "settle": 400,
   "expect": "!document.querySelector(\".welcome\") && !document.querySelector(\"[data-sonner-toast]\")"}
]'
for size in 1320x860 1000x650; do
  mkdir -p "$OUT/first-$size"
  (cd "$APP_DIR" && MOCK_EXTRA="$WORK/mock-extra.js" VIEWPORT="$size" STEPS="$FIRST" \
    node tools/check.mjs "$OUT/first-$size" "[]" "http://127.0.0.1:$PORT") || FOUND=1
done
fi

# Measurement files that no thread wrote: a project of kernels with records
# beside them, of a Mac and of a server GPU, one of which only a worktree has.
# They were made somewhere and checked in, so the window shows none of them: a
# reading is shown in the thread that measured it.
KERNELS="$WORK/blur"
cp -R "$APP_DIR/../examples/blur" "$KERNELS"
cp -R "$APP_DIR/../../test/web/fixtures/datapath" "$KERNELS/measurements"
cp "$APP_DIR/../examples/transpose/measurements/"h100-*.json "$KERNELS/measurements/"
cp "$APP_DIR/../examples/transpose/kernels/"*.cu "$KERNELS/kernels/"
cp -R "$APP_DIR/../examples/transpose/pipeline" "$KERNELS/"
git_ -C "$KERNELS" init -q -b main
git_ -C "$KERNELS" add .
git_ -C "$KERNELS" commit -qm init
git_ -C "$KERNELS" worktree add -q -b rows-in-shared-memory "$WORK/blur-rows"
python3 - "$WORK/blur-rows" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
one = json.loads((root / "measurements/blur-apple-m3-max.json").read_text())["measurements"][1]
one["version"] = {"name": "rows in shared memory", "from": "one read", "aims": "L2", "aim": "Keep the three rows in threadgroup memory"}
one["speed"]["value"] = 4.3
one["environment"]["compiler"] = "metal 32023.620"
for part, used in zip(one["path"], [0.61, 0.52, 0.66, 0.31, 0.77]):
    part["used"] = used
one["path"][4]["at"] = [{"file": "kernels/blur.metal", "line": 16, "end": 17, "why": "Nine multiply-adds for every pixel."}]
(root / "measurements/blur-rows.json").write_text(json.dumps(one, indent=2))
# A file of the folder that is the project's own, and one that is ours and wrong.
(root.parent / "blur/measurements/notes.json").write_text('{"rows": [1, 2]}')
(root.parent / "blur/measurements/wrong.json").write_text('{"schema": "codenib.datapath/1", "kernel": "blur 3x3", "chip": "Apple M3 Max", "path": [{"name": "L2", "used": 81}]}')
PY
# A measuring service the person named, standing for one on a GPU machine: its
# search goes on each time CodeNib reads it.
mkdir -p "$WORK/state"
python3 - "$WORK/state" "$HERE/stub-measuring.py" <<'PY'
import json, sys
from pathlib import Path
state, stub = Path(sys.argv[1]), sys.argv[2]
command = [sys.executable, stub, str(state / "search-reads")]
(state / "measuring.json").write_text(json.dumps({"services": {"gpu-box": {"command": command}}}))
PY
KERNELS_LOG="$WORK/kernels.log"
# No sweep runs in a check. Off a Mac CodeNib refuses one by itself. On a Mac it
# would take the GPU for a minute, so its `swift` is one that refuses.
mkdir -p "$WORK/no-gpu"
printf '#!/bin/sh\necho "this Mac has no Metal device" >&2\nexit 2\n' >"$WORK/no-gpu/swift"
chmod +x "$WORK/no-gpu/swift"
"${SERVE[@]/#PATH=/PATH=$WORK/no-gpu:}" "$KERNELS" --no-open --port 0 --api-port 0 --preset fast >"$KERNELS_LOG" 2>&1 &
PIDS+=($!)
disown
for _ in $(seq 1 180); do
  grep -aq 'CodeNib Wiki is ready' "$KERNELS_LOG" && break
  kill -0 "${PIDS[${#PIDS[@]}-1]}" 2>/dev/null || { cat "$KERNELS_LOG"; echo "codenib wiki exited early" >&2; exit 1; }
  sleep 1
done
KERNELS_API="$(grep -ao 'CodeNib API is ready: http://127.0.0.1:[0-9]*' "$KERNELS_LOG" | grep -o '[0-9]*$' | head -1)"
KERNELS_KEY="$(grep -ao 'session=[A-Za-z0-9_-]*' "$KERNELS_LOG" | head -1 | cut -d= -f2)"
[[ -n "$KERNELS_API" && -n "$KERNELS_KEY" ]] || { cat "$KERNELS_LOG"; echo "no API port or session key" >&2; exit 1; }
python3 - "$KERNELS" > "$WORK/kernel-steps.json" <<'PY'
import json, sys
repo = sys.argv[1]
print(json.dumps([
    # Its first page lists nothing of them, once the project is read...
    {"name": "18-start", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 40000, "settle": 2500,
     "expect": "!/H100|M3 Max|megakernel|Held up|System ADE/.test(document.querySelector('.window-main').textContent)"},
    # ...the palette does not lead to them...
    {"name": "18a-find", "press": "Meta+k", "wait": "[cmdk-input]", "settle": 300},
    {"name": "18b-palette", "type": "data path", "settle": 500,
     # What it finds for these words is in the project's files, not a screen.
     "expect": "[...document.querySelectorAll('[cmdk-item]')].every((i) => i.closest('[cmdk-group]')?.querySelector('[cmdk-group-heading]')?.textContent === 'In files')"},
    {"name": "18c-closed", "press": "Escape", "settle": 300},
    # ...and a bookmark of the screen that drew them opens the project.
    {"name": "18d-bookmark", "local": {"kind": "datapath", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 40000, "settle": 1500,
     "expect": "!document.querySelector('.dp, .sw, .ade-lane, .ka-matrix-row')"},
    # What is measured elsewhere is shown in the thread whose agent works in
    # it: a search of the person's measuring service, as that service holds
    # it, under its name and with nothing to keep from here...
    {"name": "19-search", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 40000, "settle": 500},
    {"name": "19a-shown", "click": ".start textarea", "type": "Follow the search for the softmax kernel on gpu-box", "press": "Enter", "wait": ".vs-from", "timeout": 60000, "settle": 300,
     "expect": "((rows) => /^softmax_rows on the H100 PCIe/.test(document.querySelector('.vs-head').textContent) && document.querySelector('.vs-from').textContent === 'gpu-box, still searching' && rows.length >= 3 && rows[0].querySelector('.vs-title').textContent === 'The reference' && !rows[0].querySelector('.status-mark') && rows[1].querySelector('.vs-id').textContent === '1' && rows[2].querySelector('.vs-id').textContent === '2' && !document.querySelector('.vs-keep, .tp-measure') && /Measured by gpu-box on rack-7, not by CodeNib\\./.test(document.querySelector('.vs-why').textContent))([...document.querySelectorAll('.vs-row')])"},
    # ...and read again by itself as the search goes on, until it has ended.
    {"name": "19b-ended", "wait": '.vs-from:text-is("gpu-box")', "timeout": 60000, "settle": 600,
     "expect": "((rows) => rows.length === 5 && rows[3].dataset.state === 'failed' && rows[3].querySelector('.vs-says').textContent === 'Stopped at the build' && /^Slower at rows 1,023, \\+8\\.0%$/.test(rows[4].querySelector('.vs-there').textContent) && !document.querySelector('.vs-keep, .tp-measure') && !/undefined|NaN/.test(document.querySelector('.vs').textContent))([...document.querySelectorAll('.vs-row')])"},
    {"name": "19c-version", "click": ".vs-row:nth-child(5) .vs-pick", "wait": ".vs-why >> text=gpu-box calls it", "settle": 300,
     "expect": "((why) => /It takes 52% less time\\./.test(why) && /It takes 14% less than version 2, the best until then\\./.test(why) && /At rows 1,023 it takes 8\\.0% more time than the reference\\./.test(why) && /Made by claude-1 from version 2\\./.test(why) && /gpu-box calls it p_a1c2d33f9a2c81c07be5, measured as job-9d21\\./.test(why) && !/undefined|NaN|See its change/.test(why))(document.querySelector('.vs-why').textContent)"},
    {"name": "19d-not-timed", "click": ".vs-row:nth-child(4) .vs-pick", "wait": ".vs-why >> text=It was not timed", "settle": 300,
     "expect": "/It was not timed: it stopped at the build\\. row_max4 is not declared\\./.test(document.querySelector('.vs-why').textContent)"},
    # A search in its first minutes, with nothing timed yet, is shown as that
    # and not left out until its first time comes.
    {"name": "19e-again", "local": {"kind": "start", "repo": repo}, "reload": True, "wait": ".start textarea", "timeout": 40000, "settle": 500},
    {"name": "19f-begun", "click": ".start textarea", "type": "Follow the search that has just begun on gpu-box", "press": "Enter", "wait": ".vs-from", "timeout": 60000, "settle": 300,
     "expect": "((rows) => document.querySelector('.vs-from').textContent === 'gpu-box, still searching' && rows.length === 2 && rows[0].querySelector('.vs-title').textContent === 'The reference' && rows[0].querySelector('.vs-says').textContent === 'Not timed yet' && rows[1].querySelector('.vs-says').textContent === 'Being measured' && !document.querySelector('.vs-keep, .tp-measure') && /^Measured by gpu-box on rack-7, not by CodeNib\\.\\s*$/.test(document.querySelector('.vs-why').textContent) && !/undefined|NaN|0\\.0+ ms/.test(document.querySelector('.vs').textContent))([...document.querySelectorAll('.vs-row')])"},
]))
PY
KERNEL_REPOS="[{\"path\":\"$KERNELS\",\"name\":\"blur\",\"remote\":\"example/blur\",\"port\":$KERNELS_API,\"session\":\"$KERNELS_KEY\"}]"
(cd "$APP_DIR" && STEPS_FILE="$WORK/kernel-steps.json" \
  node tools/check.mjs "$OUT" "$KERNEL_REPOS" "http://127.0.0.1:$PORT") || FOUND=1
FINISHED=yes
[[ "$FOUND" == 0 ]] || echo "window-check.sh: a set above has something to look at" >&2
exit "$FOUND"
