#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
#
# Install CodeNib.app on this Mac, or update the one that is there. With no
# argument it downloads the newest desktop release and checks its checksum;
# with one, it installs that disk image, such as a pull request's build. The
# app in place is replaced only once the new one is copied and its signature
# holds. Repositories, notes and settings live outside the app and are kept.
#
#   desktop/scripts/install.sh [path/to/CodeNib.dmg]
#
# CODENIB_APP_DIR names another folder than /Applications.
set -euo pipefail

RELEASES="https://api.github.com/repos/sysevol-ai/CodeNib/releases?per_page=50"
DEST="${CODENIB_APP_DIR:-/Applications}"
APP="$DEST/CodeNib.app"

if [[ "$(uname -s)-$(uname -m)" != "Darwin-arm64" ]]; then
  echo "CodeNib for macOS needs an Apple silicon Mac; elsewhere, run: codenib wiki <folder>" >&2
  exit 1
fi
if pgrep -f "^$APP/Contents/MacOS/" >/dev/null; then
  echo "CodeNib is open, and quitting it stops its running tasks. Quit it, then run this again." >&2
  exit 1
fi

WORK="$(mktemp -d)"
NEW="$DEST/.CodeNib.app.new"
cleanup() {
  hdiutil detach -quiet "$WORK/image" 2>/dev/null || true
  rm -rf "$WORK" "$NEW"
}
trap cleanup EXIT

if [[ $# -gt 0 ]]; then
  DMG="$1"
else
  # Releases come newest first; the Python package's have no disk image.
  URL="$(curl --fail --location --silent --show-error "$RELEASES" |
    grep -o 'https://[^"]*/desktop-v[^"]*\.dmg' | head -1 || true)"
  [[ -n "$URL" ]] || { echo "no desktop release found at $RELEASES" >&2; exit 1; }
  echo "Downloading $(basename "$URL")"
  DMG="$WORK/$(basename "$URL")"
  curl --fail --location --progress-bar --output "$DMG" "$URL"
  curl --fail --location --silent --show-error --output "$WORK/SHA256SUMS" "$(dirname "$URL")/SHA256SUMS"
  (cd "$WORK" && shasum -a 256 --check --status SHA256SUMS) ||
    { echo "the download does not match its checksum" >&2; exit 1; }
fi

mkdir -p "$DEST" "$WORK/image"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$WORK/image" "$DMG"
rm -rf "$NEW"
ditto "$WORK/image/CodeNib.app" "$NEW"
codesign --verify --deep --strict "$NEW"
rm -rf "$APP"
mv "$NEW" "$APP"
echo "Installed $("$APP/Contents/Resources/python/bin/python3.12" -P -B -m codenib --version) in $APP"
echo "Open it with: open '$APP'"
