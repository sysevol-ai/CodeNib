#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Playwright's WebKit on a Linux machine that has only Chromium.

The app's window is WebKit, so ``window-check.sh`` has to pass in it, and a
cloud container comes with Chromium alone. The official Playwright image holds
the WebKit build that the installed Playwright expects. This takes that one
layer, checks its digest, unpacks it into a folder of its own and puts the
system libraries it lacks beside it. Nothing is installed into the system, and
the browsers already there are left as they are.

    eval "$(python3 desktop/app/tools/webkit-linux.py ~/.cache/codenib-webkit)"
    ENGINES=webkit desktop/app/tools/window-check.sh <out-dir>

It prints the variables the run needs. This is WebKit's Linux port: the engine
of the app's window, without the Mac's fonts, scrollbars and form controls.
Only the headless build is made whole. Written for Ubuntu 24.04.

The build is the one for the Playwright that ``window-check.sh`` opens the
window with: the one ``PLAYWRIGHT_FROM`` names, or else the one ``web/``
installs, wherever this is run from.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

REGISTRY = "https://mcr.microsoft.com/v2/playwright"
ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
# The package that holds each library the build lacks on a plain Ubuntu 24.04.
PACKAGES = {
    "libavif.so.16": "libavif16",
    "libenchant-2.so.2": "libenchant-2-2",
    "libevent-2.1.so.7": "libevent-2.1-7t64",
    "libgstcodecparsers-1.0.so.0": "libgstreamer-plugins-bad1.0-0",
    "libgstgl-1.0.so.0": "libgstreamer-gl1.0-0",
    "libmanette-0.2.so.0": "libmanette-0.2-0",
    "libwayland-server.so.0": "libwayland-server0",
    "libwoff2dec.so.1.0.2": "libwoff1",
}
# WebKit opens these by name when it starts, so `ldd` does not show them.
OPENED_BY_NAME = ["libegl1", "libgles2"]
PORTS = ("minibrowser-wpe", "minibrowser-gtk")
# Where `check.mjs` takes Playwright from when PLAYWRIGHT_FROM names none.
WEB = Path(__file__).resolve().parents[3] / "web/package.json"


def say(words: str) -> None:
    print(f"webkit-linux: {words}", file=sys.stderr)


def fetch(url: str, to: Path) -> None:
    """curl, because it already knows the machine's proxy and certificates."""
    subprocess.run(
        ["curl", "-fsSL", "--retry", "3", "-H", f"Accept: {ACCEPT}", "-o", to, url],
        check=True,
    )


def expected() -> tuple[str, str]:
    """The Playwright the checks use, and the WebKit build it asks for."""
    script = (
        "const { createRequire } = require('node:module');"
        "const from = createRequire(process.argv[1]);"
        "const own = createRequire(from.resolve('playwright/package.json'));"
        "const core = own.resolve('playwright-core/package.json');"
        "const list = require(core.replace(/package\\.json$/, 'browsers.json'));"
        "console.log(require(core).version,"
        " list.browsers.find((b) => b.name === 'webkit').revision);"
    )
    package = os.environ.get("PLAYWRIGHT_FROM") or str(WEB)
    out = subprocess.run(
        ["node", "-e", script, package], capture_output=True, text=True
    )
    if out.returncode:
        sys.stderr.write(out.stderr)
        raise SystemExit(
            f"webkit-linux: could not read the Playwright of {package}."
            " Run `npm ci` beside it, or name another package.json"
            " with PLAYWRIGHT_FROM."
        )
    version, revision = out.stdout.split()
    return version, revision


def step_with_webkit(steps: list[str]) -> int:
    """Which step of the image put WebKit in: its own, or, in the image of 1.56
    that ``web/`` asks for, the one that installs every browser at once."""
    for what in (
        "playwright-core install webkit",
        "playwright-core install --with-deps",
    ):
        for n, step in enumerate(steps):
            if what in step:
                return n
    raise SystemExit("webkit-linux: no step of the image installs WebKit")


def take_layer(dest: Path, version: str, revision: str, codename: str) -> Path:
    """The one layer of the image that installs WebKit, unpacked."""
    kit = dest / "browsers" / f"webkit-{revision}"
    if (kit / "INSTALLATION_COMPLETE").exists():
        return kit
    image = f"v{version}-{codename}"
    say(f"taking WebKit {revision} from the Playwright image {image}")
    work = dest / "layer"
    work.mkdir(parents=True, exist_ok=True)
    arch = subprocess.run(
        ["dpkg", "--print-architecture"], check=True, capture_output=True, text=True
    ).stdout.strip()

    fetch(f"{REGISTRY}/manifests/{image}", work / "index.json")
    index = json.loads((work / "index.json").read_text())
    digest = next(
        m["digest"]
        for m in index["manifests"]
        if m["platform"]["os"] == "linux" and m["platform"]["architecture"] == arch
    )
    fetch(f"{REGISTRY}/manifests/{digest}", work / "manifest.json")
    manifest = json.loads((work / "manifest.json").read_text())
    fetch(f"{REGISTRY}/blobs/{manifest['config']['digest']}", work / "config.json")
    history = json.loads((work / "config.json").read_text())["history"]
    steps = [h.get("created_by", "") for h in history if not h.get("empty_layer")]
    layer = manifest["layers"][step_with_webkit(steps)]

    blob = work / "webkit.tgz"
    fetch(f"{REGISTRY}/blobs/{layer['digest']}", blob)
    sha = hashlib.sha256()
    with blob.open("rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            sha.update(part)
    if f"sha256:{sha.hexdigest()}" != layer["digest"]:
        raise SystemExit("webkit-linux: the layer is not the one the image names")

    inside = f"ms-playwright/webkit-{revision}"
    unpacked = work / "unpacked"
    with tarfile.open(blob) as tar:
        members = [
            m for m in tar if m.name == inside or m.name.startswith(inside + "/")
        ]
        tar.extractall(unpacked, members=members, filter="data")
    kit.parent.mkdir(parents=True, exist_ok=True)
    (unpacked / inside).rename(kit)
    blob.unlink()
    return kit


def missing(kit: Path) -> set[str]:
    """The libraries the headless build asks for and the machine cannot find."""
    port = kit / PORTS[0]
    env = {**os.environ, "LD_LIBRARY_PATH": f"{port / 'lib'}:{port / 'sys/lib'}"}
    names: set[str] = set()
    for file in [*(port / "bin").iterdir(), *(port / "lib").glob("*.so*")]:
        out = subprocess.run(["ldd", file], env=env, capture_output=True, text=True)
        names |= {
            line.split()[0] for line in out.stdout.splitlines() if "not found" in line
        }
    return names


def add_libraries(dest: Path, kit: Path, packages: list[str], codename: str) -> None:
    """Download the packages without installing them, and lay their libraries
    beside the build, where its own start script looks."""
    apt = dest / "apt"
    (apt / "lists/partial").mkdir(parents=True, exist_ok=True)
    (apt / "archives/partial").mkdir(parents=True, exist_ok=True)
    arch = subprocess.run(
        ["dpkg", "--print-architecture"], check=True, capture_output=True, text=True
    ).stdout.strip()
    main, security = (
        ("https://archive.ubuntu.com/ubuntu", "https://security.ubuntu.com/ubuntu")
        if arch == "amd64"
        else ("https://ports.ubuntu.com/ubuntu-ports",) * 2
    )
    (apt / "sources.list").write_text(
        f"deb {main} {codename} main universe\n"
        f"deb {main} {codename}-updates main universe\n"
        f"deb {security} {codename}-security main universe\n"
    )
    own = [
        "apt-get",
        "-o",
        f"Dir::Etc::sourcelist={apt / 'sources.list'}",
        "-o",
        "Dir::Etc::sourceparts=/dev/null",
        "-o",
        f"Dir::State::lists={apt / 'lists'}",
        "-o",
        f"Dir::Cache::archives={apt / 'archives'}",
        "-o",
        "Dir::Cache::pkgcache=",
        "-o",
        "Dir::Cache::srcpkgcache=",
    ]
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    subprocess.run([*own, "update"], check=True, **quiet)
    subprocess.run(
        [*own, "install", "--download-only", "-y", "--no-install-recommends"]
        + packages,
        check=True,
        **quiet,
    )
    root = dest / "sysroot"
    for deb in sorted((apt / "archives").glob("*.deb")):
        subprocess.run(["dpkg-deb", "-x", deb, root], check=True)
    libraries = [
        *root.glob("usr/lib/*-linux-gnu/*.so*"),
        *root.glob("usr/lib/*-linux-gnu/libproxy/*.so*"),
    ]
    for port in PORTS:
        beside = kit / port / "sys/lib"
        if not beside.is_dir():
            continue
        for library in libraries:
            if not (beside / library.name).exists():
                (beside / library.name).symlink_to(library)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    dest = Path(sys.argv[1]).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    release = dict(
        line.split("=", 1)
        for line in Path("/etc/os-release").read_text().splitlines()
        if "=" in line
    )
    codename = release["VERSION_CODENAME"].strip('"')
    version, revision = expected()
    kit = take_layer(dest, version, revision, codename)

    lacking = missing(kit)
    unknown = sorted(lacking - PACKAGES.keys())
    if unknown:
        say(f"no package is known for {', '.join(unknown)}: add it to PACKAGES")
        return 1
    if lacking or not (dest / "sysroot").exists():
        packages = sorted({PACKAGES[name] for name in lacking} | set(OPENED_BY_NAME))
        say(f"adding {len(packages)} libraries beside it, not into the system")
        add_libraries(dest, kit, packages, codename)
        still = sorted(missing(kit))
        if still:
            say(f"still not found: {', '.join(still)}")
            return 1

    # One folder that holds every engine: the ones installed, and WebKit.
    installed = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        or Path.home() / ".cache/ms-playwright"
    )
    if installed.is_dir() and installed != kit.parent:
        for browser in installed.iterdir():
            link = kit.parent / browser.name
            if browser.name.startswith("webkit-") or link.exists():
                continue
            link.symlink_to(browser)

    print(f"export PLAYWRIGHT_BROWSERS_PATH={shlex.quote(str(kit.parent))}")
    # Playwright would ask for the windowed build's libraries too.
    print("export PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS=1")
    vendor = dest / "sysroot/usr/share/glvnd/egl_vendor.d/50_mesa.json"
    if vendor.exists():
        print(f"export __EGL_VENDOR_LIBRARY_FILENAMES={shlex.quote(str(vendor))}")
    say(f"WebKit {revision} is in {kit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
