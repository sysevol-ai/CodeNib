# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Helpers for invoking rust-analyzer consistently."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import MutableMapping

from ..paths import repo_state_dir
from ..toolchains import RUST_TOOLCHAIN

DEFAULT_RUST_TOOLCHAIN = RUST_TOOLCHAIN
CARGO_LOCKFILE_ENV = "CARGO_RESOLVER_LOCKFILE_PATH"
RUST_ANALYZER_ENV = "CODENIB_RUST_ANALYZER"


def rust_toolchain() -> str:
    """Return the rustup toolchain used for rust-analyzer."""
    return os.environ.get("CODENIB_RUST_TOOLCHAIN") or DEFAULT_RUST_TOOLCHAIN


def rust_analyzer_command(*args: str) -> list[str]:
    """Build a rust-analyzer command.

    An explicit executable is useful when a repository triggers a bug in the
    managed release and an operator needs to validate a newer rust-analyzer
    without replacing the project-wide pin.

    Prefer ``rustup run`` so PATH entries for standalone rust-analyzer binaries
    cannot bypass the requested toolchain.
    """
    executable = os.environ.get(RUST_ANALYZER_ENV)
    if executable:
        return [os.path.expanduser(executable), *args]
    toolchain = rust_toolchain()
    if toolchain and shutil.which("rustup"):
        own = _own_rust_analyzer()
        if own is not None:
            return [own, *args]
        return ["rustup", "run", toolchain, "rust-analyzer", *args]
    return ["rust-analyzer", *args]


@lru_cache(maxsize=1)
def _find_own_rust_analyzer() -> str | None:
    def which(*toolchain: str) -> str | None:
        try:
            done = subprocess.run(
                ["rustup", "which", *toolchain, "rust-analyzer"],
                capture_output=True,
                text=True,
                timeout=30,
                # Not where a project's own rust-toolchain.toml would choose.
                cwd=Path(os.path.abspath(os.sep)),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        path = done.stdout.strip()
        return path if done.returncode == 0 and path else None

    if which("--toolchain", DEFAULT_RUST_TOOLCHAIN):
        return None
    found = which()
    if found:
        return found
    # rustup puts a ``rust-analyzer`` on PATH that only stands in for the one
    # of a toolchain, and none has it.
    other = shutil.which("rust-analyzer")
    proxy = shutil.which("rustup")
    if other and proxy and Path(other).parent != Path(proxy).parent:
        return other
    return None


def _own_rust_analyzer() -> str | None:
    """The rust-analyzer the person has, where the pinned release is not
    installed; None to use the pinned one, or the one the environment names."""

    if os.environ.get("CODENIB_RUST_TOOLCHAIN"):
        return None
    return _find_own_rust_analyzer()


def pin_rust_toolchain(env: MutableMapping[str, str]) -> None:
    """Have cargo and rustc come from the toolchain rust-analyzer does."""

    explicit = os.environ.get(RUST_ANALYZER_ENV) or not shutil.which("rustup")
    if explicit or _own_rust_analyzer() is None:
        env["RUSTUP_TOOLCHAIN"] = rust_toolchain()


def read_only_cargo(env: MutableMapping[str, str]) -> None:
    """Have cargo start and load only what the person has installed.

    A repository's ``.cargo/config.toml`` can name the rustc to use, a program
    to wrap it in and flags that load a library, and its
    ``rust-toolchain.toml`` a whole toolchain kept beside the code. The
    environment wins over each of them, empty or not. Settings such as
    ``--cfg`` flags are lost with them.
    """

    pin_rust_toolchain(env)
    if "RUSTUP_TOOLCHAIN" not in env and shutil.which("rustup"):
        env["RUSTUP_TOOLCHAIN"] = _own_toolchain() or rust_toolchain()
    env["RUSTC"] = shutil.which("rustc", path=env.get("PATH")) or "rustc"
    for name in ("RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS"):
        env[name] = ""
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    env["CARGO_NET_OFFLINE"] = "true"


def _own_toolchain() -> str | None:
    """The person's default toolchain, whatever folder this runs in."""

    try:
        done = subprocess.run(
            ["rustup", "default"],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=Path(os.path.abspath(os.sep)),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    words = done.stdout.split()
    return words[0] if done.returncode == 0 and words else None


def redirect_cargo_lockfile(
    env: MutableMapping[str, str], project_root: str | Path, purpose: str
) -> None:
    """Point cargo at a lockfile in CodeNib's state instead of the checkout.

    rust-analyzer runs ``cargo metadata``, which writes ``Cargo.lock`` into a
    workspace that has none, as most libraries do. Until nightly-2026-02
    rust-analyzer redirected it with cargo's unstable ``--lockfile-path``; later
    cargo removed that flag in favour of the ``resolver.lockfile-path`` setting,
    so the file landed in the checkout and changed its source fingerprint. A
    repository's own ``Cargo.lock`` is copied first so that resolution matches
    it; the checkout's file is then neither read nor written. ``purpose`` keeps
    concurrent SCIP and LSP runs on separate files. A caller's own setting wins.
    """

    if CARGO_LOCKFILE_ENV in env:
        return
    root = Path(project_root)
    lockfile = repo_state_dir(root) / "cargo" / purpose / "Cargo.lock"
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    own = root / "Cargo.lock"
    if own.is_file() and not own.is_symlink():
        shutil.copyfile(own, lockfile)
    env[CARGO_LOCKFILE_ENV] = str(lockfile)
