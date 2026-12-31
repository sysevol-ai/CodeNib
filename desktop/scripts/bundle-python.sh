#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
#
# Put a relocatable Python with this checkout's CodeNib into the app, so
# CodeNib.app works on a Mac with nothing else installed. Run on an Apple
# silicon Mac after building the Wiki frontend (cd web && npm ci && npm run
# build); the result lands in src-tauri/resources/python/.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP="$(dirname "$HERE")"
REPO="$(dirname "$DESKTOP")"
TARGET="$DESKTOP/src-tauri/resources/python"

# python-build-standalone, pinned by release and checksum.
RELEASE="20261026"
ARCHIVE="cpython-3.12.16+${RELEASE}-aarch64-apple-darwin-install_only.tar.gz"
SHA256="fbf4afef53c2a6b72bb741bc06d5671a9dfaf87bd84e5aa73ac9b3d0d589f14e"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/${RELEASE}/${ARCHIVE//+/%2B}"

if [[ "$(uname -s)-$(uname -m)" != "Darwin-arm64" ]]; then
  echo "bundle-python.sh builds the Apple silicon runtime; run it on an Apple silicon Mac" >&2
  exit 1
fi
if [[ ! -f "$REPO/web/dist/index.html" ]]; then
  echo "build the Wiki frontend first: cd web && npm ci && npm run build" >&2
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
curl --fail --location --silent --show-error --output "$WORK/$ARCHIVE" "$URL"
echo "$SHA256  $WORK/$ARCHIVE" | shasum -a 256 --check --status

find "$TARGET" -mindepth 1 -maxdepth 1 ! -name .gitkeep -exec rm -rf {} +
tar -xzf "$WORK/$ARCHIVE" -C "$WORK"
cp -R "$WORK/python/." "$TARGET/"

PY="$TARGET/bin/python3.12"
"$PY" -m pip install --quiet --no-cache-dir --upgrade pip
# mcp serves `codenib app mcp`, the tools Ask CodeNib starts threads with.
"$PY" -m pip install --quiet --no-cache-dir "$REPO[graph,mcp]"

# The tree-sitter grammars CodeNib reads code with. The language pack would
# otherwise download each from GitHub the first time it is used, so the app
# opened no repository offline or behind a company proxy; and a grammar signed
# by someone else is one a Developer ID build's hardened runtime refuses to
# load. In here, they are signed below with everything else. -P keeps the
# checkout in the current folder from standing in for the installed CodeNib.
"$PY" -P -m codenib.grammars

# What reads a project's TypeScript exactly. It runs with the person's own
# Node.js; without one, TypeScript is looked up by name.
SCIP_TYPESCRIPT="$("$PY" -P -c 'from codenib.toolchains import SCIP_TYPESCRIPT_VERSION as v; print(v)')"
npm install --silent --no-audit --no-fund --ignore-scripts --prefix "$TARGET/node-tools" \
  "@sourcegraph/scip-typescript@$SCIP_TYPESCRIPT"
rm -rf "$TARGET/node-tools/node_modules/.bin"
mkdir -p "$TARGET/node-tools/bin"
cat >"$TARGET/node-tools/bin/scip-typescript" <<'SH'
#!/bin/sh
exec node "$(dirname "$0")/../node_modules/@sourcegraph/scip-typescript/dist/src/main.js" "$@"
SH
chmod +x "$TARGET/node-tools/bin/scip-typescript"

# The same CodeNib as a source package, which the app sends to an SSH host
# to install or update CodeNib there: PyPI can be behind this build, and a
# host older than the window lacks endpoints it calls. It carries the built
# Wiki frontend (MANIFEST.in grafts web/), so the host needs no Node.
"$PY" -m pip install --quiet --no-cache-dir --target "$WORK/build" build
mkdir -p "$TARGET/codenib-source"
PYTHONPATH="$WORK/build" "$PY" -m build --sdist --outdir "$TARGET/codenib-source" "$REPO" >/dev/null
ls "$TARGET"/codenib-source/codenib-*.tar.gz

# Drop what the app never runs.
rm -rf "$TARGET"/lib/python3.12/{test,idlelib,tkinter,turtledemo,ensurepip}
rm -rf "$TARGET"/lib/{tcl*,tk*,itcl*,thread*} "$TARGET"/share
rm -f "$TARGET"/lib/libtcl* "$TARGET"/lib/libtk* "$TARGET"/lib/python3.12/lib-dynload/_tkinter.*
find "$TARGET" -name "__pycache__" -type d -prune -exec rm -rf {} +

# Compile the bytecode now, before signing: the app runs with
# PYTHONDONTWRITEBYTECODE, so nothing is written into the signed bundle, and
# unchecked-hash .pyc files stay valid whatever the files' times become.
# A file that does not compile (some packages ship Python 2 examples) just
# runs from source.
"$PY" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$TARGET/lib" >/dev/null ||
  echo "some files did not compile; they run from source"

# Apple silicon runs only signed code, and notarization wants every binary
# signed with the hardened runtime. CODENIB_SIGN_IDENTITY names a Developer ID
# Application identity in the keychain; without one, binaries are signed ad
# hoc, with the same runtime, so a local build behaves as a release does.
IDENTITY="${CODENIB_SIGN_IDENTITY:--}"
SIGN=(codesign --force --options runtime --sign "$IDENTITY")
EXECUTABLE_SIGN=("${SIGN[@]}")
if [[ "$IDENTITY" != "-" ]]; then
  SIGN+=(--timestamp)
  EXECUTABLE_SIGN+=(--timestamp)
else
  # The hardened runtime lets a process load only libraries signed by its own
  # team. An ad hoc signature names no team, so macOS refused Python's own
  # extension modules ("different Team IDs") and CodeNib stopped at
  # `import tree_sitter`. Python in an ad hoc build may load them anyway; a
  # Developer ID build signs everything with one team and needs no exception.
  cat >"$WORK/adhoc.entitlements" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.disable-library-validation</key>
  <true/>
</dict>
</plist>
PLIST
  EXECUTABLE_SIGN+=(--entitlements "$WORK/adhoc.entitlements")
fi
find "$TARGET" -type f \( -perm -u+x -o -name "*.so" -o -name "*.dylib" \) -print0 |
  while IFS= read -r -d '' file; do
    kind="$(file -b "$file")"
    if [[ "$kind" == *"Mach-O"*"executable"* ]]; then
      "${EXECUTABLE_SIGN[@]}" "$file"
    elif [[ "$kind" == *"Mach-O"* ]]; then
      "${SIGN[@]}" "$file"
    fi
  done

PYTHONDONTWRITEBYTECODE=1 "$PY" -m codenib --version
du -sh "$TARGET"
