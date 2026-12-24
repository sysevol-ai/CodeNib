#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
#
# Open a built CodeNib.app the way a person would, on a repository it
# remembers: the app reads its saved repositories (a throwaway set, made here;
# the person's own settings and logs are never read or changed), starts that repository's
# `codenib wiki` itself, and its window lists the repository's checkouts (a
# worktree included) beside the Wiki. Waits for the service the app started
# to say it is ready, then saves a screenshot of the screen and the app's
# logs. macOS only.
#
#   desktop/scripts/launch-check.sh path/to/CodeNib.app <out-dir>
set -euo pipefail

APP="$(cd "${1:?usage: launch-check.sh path/to/CodeNib.app <out-dir>}" && pwd)"
OUT="$(mkdir -p "${2:?usage: launch-check.sh path/to/CodeNib.app <out-dir>}" && cd "$2" && pwd)"
WORK="$(mktemp -d)"
# The app's settings and logs for this run only (see CODENIB_CONFIG_DIR and
# CODENIB_LOG_DIR in src-tauri/src/lib.rs).
CONFIG="$WORK/config"
LOGS="$WORK/logs"
PID=""
cleanup() {
  if [[ -n "$PID" ]]; then
    # Quitting the app stops the services it started.
    osascript -e 'tell application "CodeNib" to quit' >/dev/null 2>&1 || kill "$PID" 2>/dev/null || true
    for _ in $(seq 1 30); do kill -0 "$PID" 2>/dev/null || break; sleep 0.5; done
    kill -KILL "$PID" 2>/dev/null || true
  fi
  cp -R "$LOGS" "$OUT/logs" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

git_() { git -c user.name=check -c user.email=check@example.invalid "$@"; }

REPO="$WORK/launch-check-shop"
mkdir -p "$REPO/shop" "$REPO/docs"
printf 'def price_of(sku):\n    """The price of one item."""\n    return {"apple": 3}.get(sku, 0)\n' > "$REPO/shop/pricing.py"
printf 'from shop.pricing import price_of\n\n\ndef checkout(items):\n    """Charge for the items."""\n    return sum(price_of(s) for s in items)\n' > "$REPO/shop/checkout.py"
touch "$REPO/shop/__init__.py"
printf '# Launch check shop\n\nPrices in `shop/pricing.py`.\n' > "$REPO/README.md"
git_ -C "$REPO" init -q -b main
git_ -C "$REPO" add .
git_ -C "$REPO" commit -qm init
git_ -C "$REPO" worktree add -q -b feat/receipts "$WORK/launch-check-shop-receipts"

# The repository the app remembers, as Open a project would have saved it: by
# a path through a link, as where ~/code is a link to another disk.
ln -s "$WORK" "$WORK/code"
REPO="$WORK/code/launch-check-shop"
mkdir -p "$CONFIG" "$LOGS"
printf '[{"path": "%s"}]\n' "$REPO" > "$CONFIG/repositories.json"

BIN="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$APP/Contents/Info.plist")"
# The app opens only the repository last open by itself; name this one.
CODENIB_CONFIG_DIR="$CONFIG" CODENIB_LOG_DIR="$LOGS" CODENIB_OPEN_REPO="$REPO" CODENIB_LAUNCH_TIMES=1 \
  "$APP/Contents/MacOS/$BIN" >"$OUT/app.log" 2>&1 &
PID=$!

STARTED=$(python3 -c "import time; print(time.time())")
ready=""
for _ in $(seq 1 1200); do
  kill -0 "$PID" 2>/dev/null || { cat "$OUT/app.log"; echo "the app quit" >&2; exit 1; }
  if grep -aqs 'CodeNib Wiki is ready' "$LOGS"/*.log; then ready=yes; break; fi
  sleep 0.2
done
[[ -n "$ready" ]] || { cat "$LOGS"/*.log 2>/dev/null | tail -40; echo "the app's service never became ready" >&2; exit 1; }
python3 -c "import time; print(f'Ready {time.time() - $STARTED:.1f} s after the app was opened.')"
grep -a ' s  ' "$OUT/app.log" || true
echo "The app started its repository's CodeNib:"
grep -ah 'CodeNib Wiki is ready\|^# ' "$LOGS"/*.log | sed 's/session=[^ ]*/session=…/'

# Let the window load the repository, its checkouts and its first page.
sleep 20
if screencapture -x "$OUT/app-window.png" 2>/dev/null; then
  echo "Saved a screenshot: $OUT/app-window.png"
else
  echo "No screenshot (screen recording is not allowed here); the logs are kept."
fi
# The window told the app what it shows, for the next launch to start first.
[[ "$(cat "$CONFIG/last-shown" 2>/dev/null)" == "$REPO" ]] \
  || { echo "the app did not remember the repository it shows" >&2; exit 1; }
kill -0 "$PID" 2>/dev/null || { echo "the app quit while open" >&2; exit 1; }
echo "The app is still running with its window open."
