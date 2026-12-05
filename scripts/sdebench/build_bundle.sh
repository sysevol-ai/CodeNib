#!/bin/sh
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
#
# Build the offline CodeNib bundle the `codenib` sdebench arm mounts at /opt/codenib.
# The agent container has no network, so the bundle carries its own Python
# (a python-build-standalone "install_only" build for x86_64 Linux, 3.12), the
# packages `codenib memory` and `codenib work hook` import, CodeNib itself, and
# the tree-sitter Python parser, fetched once into its cache.
#
# Usage: scripts/sdebench/build_bundle.sh <cpython-3.12-install_only.tar.gz> <out_dir> [codenib_src]
set -eu
TARBALL=${1:?python-build-standalone install_only tarball}
OUT=${2:?output directory}
SRC=${3:-$(cd "$(dirname "$0")/../.." && pwd)}
rm -rf "$OUT"
mkdir -p "$OUT/bin" "$OUT/cache"
tar -xzf "$TARBALL" -C "$OUT"
mv "$OUT/python" "$OUT/py"
PY="$OUT/py/bin/python3"
# The interpreter is private to the bundle, so its PEP 668 marker does not apply.
"$PY" -m pip install --quiet --no-warn-script-location --break-system-packages \
  filelock==4.3.2 rank_bm25==0.2.2 tree-sitter==0.27.0 tree-sitter-language-pack==1.8.1 \
  numpy==2.5.5 pyyaml==6.0.4 regex==2026.12.2 rich==15.0.0 click==8.5.1 \
  pydantic==2.14.4 fastapi==0.165.1 uvicorn==0.55.0 opentelemetry-api==1.45.3
SP=$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
rm -rf "$SP/codenib"
cp -r "$SRC/codenib" "$SP/codenib"
find "$SP/codenib" -name __pycache__ -prune -exec rm -rf {} +
cat > "$OUT/bin/codenib" <<'SH'
#!/bin/sh
XDG_CACHE_HOME=/opt/codenib/cache exec /opt/codenib/py/bin/python3 -m codenib "$@"
SH
chmod +x "$OUT/bin/codenib"
# Fetch the Python parser into the bundle's cache now, while there is network.
XDG_CACHE_HOME="$OUT/cache" "$PY" -c \
  'from codenib.memory.symbols import source_spans; source_spans("x.py", "def f():\n    pass\n")'
git -C "$SRC" rev-parse HEAD > "$OUT/CODENIB_COMMIT" 2>/dev/null || true
echo "bundle ready: $OUT (mount it at /opt/codenib)"
