#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""
SCIP indexer for TypeScript and JavaScript projects using scip-typescript.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import List, Optional, Union

from ..log_utils import get_logger
from ..paths import PROJECT_INSTALL_SENTINEL, repo_state_dir
from ..profiler import Profiler
from .projects import merge_indexes, nested_ts_configs, ts_sources
from .scip_indexer_base import SCIPIndexerBase

logger = get_logger("scip_ts_indexer")

# Set to 1 to retry a dependency install that already failed for the same inputs.
RETRY_FAILED_INSTALL_ENV = "CODENIB_RETRY_FAILED_INSTALL"

_LOCKFILE_NAMES = (
    "yarn.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "bun.lock",
    "bun.lockb",
)


def _resolve_executable(name: str) -> str:
    """Resolve ``name`` through PATH (PATHEXT-aware on Windows), else keep it."""

    return shutil.which(name) or name


def _anchor_tsconfig_pattern(base_dir: Path, pattern: str) -> str:
    cleaned = str(pattern).strip()
    if not cleaned:
        return ""
    normalized = cleaned.replace("\\", "/")
    parts = normalized.split("/")
    glob_index = next(
        (i for i, part in enumerate(parts) if any(c in part for c in "*?[]{}")),
        len(parts),
    )
    dir_part = "/".join(parts[:glob_index])
    glob_part = "/".join(parts[glob_index:])
    resolved_dir = (
        (base_dir / dir_part).resolve().as_posix()
        if dir_part
        else base_dir.resolve().as_posix()
    )
    if glob_part:
        return f"{resolved_dir}/{glob_part}"
    return resolved_dir


class SCIPTypeScriptIndexer(SCIPIndexerBase):
    """
    SCIP indexer for TypeScript and JavaScript projects.

    Uses the scip-typescript tool to generate SCIP indices for TypeScript/JavaScript codebases.
    """

    def __init__(
        self,
        project_root: Union[str, Path],
        output_dir: Optional[Union[str, Path]] = None,
        exclude_patterns: Optional[List] = None,
        profiler: Optional[Profiler] = None,
        decoder_backend: Optional[str] = None,
    ):
        """
        Initialize the TypeScript SCIP indexer.

        Args:
            project_root: Root directory of the TypeScript/JavaScript project
            output_dir: Directory to store output files
                (defaults to ~/.codenib/{project_name})
            exclude_patterns: List of patterns to exclude from indexing
            profiler: Profiler instance for performance tracking
            decoder_backend: ``"serial"`` (default) or ``"core"``.
        """
        super().__init__(
            project_root=project_root,
            output_dir=output_dir,
            exclude_patterns=exclude_patterns,
            profiler=profiler,
            language="typescript",
            decoder_backend=decoder_backend,
        )

    def _check_indexer_available(self) -> bool:
        """
        Check if scip-typescript is available.

        Returns:
            bool: True if scip-typescript is available, False otherwise
        """
        executable = _resolve_executable("scip-typescript")
        try:
            result = subprocess.run(
                [executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            logger.info(f"scip-typescript version: {result.stdout.strip()}")
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            logger.error(
                "scip-typescript not found. Run make scip-typescript-tool and "
                "use make active-scip-env for PATH."
            )
            return False

    def _build_index_command(
        self,
        project_name: Optional[str] = None,
        infer_tsconfig: bool = False,
        yarn_workspaces: bool = False,
        pnpm_workspaces: bool = False,
        npm_workspaces: bool = False,
        patched_tsconfig: Optional[str] = None,
        **kwargs,
    ) -> List[str]:
        """
        Build the command to generate the SCIP index for TypeScript.

        Args:
            project_name: Project name (not used by scip-typescript, kept for compatibility)
            infer_tsconfig: Infer tsconfig for JavaScript projects
                without tsconfig.json and jsconfig.json
            yarn_workspaces: Enable Yarn workspaces support
            pnpm_workspaces: Enable pnpm workspaces support
            npm_workspaces: Enable npm workspaces support
            patched_tsconfig: Path to a patched tsconfig file to use instead of the default
            **kwargs: Additional arguments (ignored)

        Returns:
            List[str]: Command as list of strings
        """
        cmd = ["scip-typescript", "index"]

        # Set working directory
        cmd.extend(["--cwd", str(self.project_root)])

        # Output path
        cmd.extend(["--output", str(self.index_file)])

        # Handle workspace options (mutually exclusive)
        if yarn_workspaces:
            cmd.append("--yarn-workspaces")
        elif pnpm_workspaces:
            cmd.append("--pnpm-workspaces")
        elif npm_workspaces:
            cmd.append("--npm-workspaces")

        # Infer tsconfig for JavaScript projects
        if infer_tsconfig:
            cmd.append("--infer-tsconfig")

        # Use patched tsconfig via positional [projects...] argument
        if patched_tsconfig:
            cmd.append(patched_tsconfig)

        return cmd

    def _get_decoder_class(self):
        """
        Get the decoder class for TypeScript.

        Returns:
            SCIPTypeScriptGraphDecoder class
        """
        from .scip_decode_ts import SCIPTypeScriptGraphDecoder

        return SCIPTypeScriptGraphDecoder

    def _generate_nested(self, configs: List[Path]) -> bool:
        """Index each TypeScript project of the repository with its own config,
        and then the files none of them takes in.

        One config over the whole repository would lose every import written
        with a project's own path alias. Nothing is written into the checkout.
        """

        self.output_dir.mkdir(parents=True, exist_ok=True)
        made: List[Path] = []
        parts = []

        def index(name: str, projects: List[Path]) -> bool:
            part = self.output_dir / f".part-{name}.scip"
            made.append(part)
            command = [_resolve_executable("scip-typescript"), "index"]
            command += ["--cwd", str(self.project_root), "--output", str(part)]
            command += [str(project) for project in projects]
            try:
                subprocess.run(
                    command,
                    check=True,
                    cwd=self.project_root,
                    capture_output=True,
                    text=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                told = getattr(error, "stderr", "") or str(error)
                logger.warning("Could not index TypeScript (%s): %s", name, told[-500:])
                return False
            if part.is_file():
                parts.append((part, ""))
            return True

        def config(name: str, content: dict) -> Path:
            path = self.output_dir / f".tsconfig.scip.{name}.json"
            path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
            made.append(path)
            return path

        try:
            projects = [
                # scip-typescript knows only tsconfig.json by itself.
                (
                    config(f"js{number}", self._own_config(found))
                    if found.name == "jsconfig.json"
                    else found
                )
                for number, found in enumerate(configs)
            ]
            if not index("projects", projects):
                # One broken config stops the run: leave out only that one.
                for number, project in enumerate(projects):
                    index(f"project{number}", [project])
            covered = self._documents(parts)
            left = sorted(ts_sources(self.project_root) - covered)
            if left:
                rest = {
                    "compilerOptions": {
                        "allowJs": True,
                        "jsx": "preserve",
                        "module": "esnext",
                        "moduleResolution": "bundler",
                        "target": "esnext",
                        "skipLibCheck": True,
                    },
                    "files": [str(self.project_root / path) for path in left],
                }
                index("rest", [config("rest", rest)])
            if not parts:
                return False
            return merge_indexes(parts, self.index_file) > 0
        finally:
            for path in made:
                path.unlink(missing_ok=True)

    @staticmethod
    def _own_config(base: Path) -> dict:
        folder = base.parent.resolve().as_posix()
        return {
            "extends": str(base.resolve()),
            "compilerOptions": {"allowJs": True},
            "include": [
                f"{folder}/**/*.{suffix}"
                for suffix in ("js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts")
            ],
            "exclude": [f"{folder}/**/node_modules"],
        }

    @staticmethod
    def _documents(parts) -> set:
        from .scip_pb2 import Index

        found = set()
        for path, _ in parts:
            index = Index()
            index.ParseFromString(path.read_bytes())
            found.update(document.relative_path for document in index.documents)
        return found

    def _install_dependencies(self, timeout_sec: int = 600) -> None:
        """
        Install Node dependencies in project root before indexing.

        scip-typescript requires project dependencies to be available for
        reliable indexing, especially for JS projects inferred from package.json.
        """
        package_json = self.project_root / "package.json"
        if not package_json.exists():
            return

        # Indexer-only experiment: skip install if lockfile unchanged from
        # the cached prior install. Saves ~30s per cold-start on monorepos
        # like docusaurus where yarn install does a no-op integrity check.
        sentinel = self._install_sentinel
        node_modules = self.project_root / "node_modules"
        lockfile = self._find_lockfile()
        if lockfile and node_modules.is_dir() and sentinel.exists():
            cur_h = hashlib.sha1(lockfile.read_bytes()).hexdigest()
            try:
                saved_h = sentinel.read_text().strip()
                if cur_h == saved_h:
                    logger.info(
                        "Skipping install: %s unchanged (cached)",
                        lockfile.name,
                    )
                    return
            except Exception:
                pass  # missing/corrupt sentinel; fall through to install

        needs_pnpm = (self.project_root / "pnpm-lock.yaml").exists() or (
            self.project_root / "pnpm-workspace.yaml"
        ).exists()
        if needs_pnpm and not shutil.which("pnpm"):
            logger.info("pnpm needed but not installed; installing via npm...")
            try:
                subprocess.run(
                    [_resolve_executable("npm"), "install", "-g", "pnpm"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                logger.info("pnpm installed successfully")
            except Exception as e:
                logger.warning("Failed to install pnpm: %s", e)

        has_bun_lock = (self.project_root / "bun.lockb").exists() or (
            self.project_root / "bun.lock"
        ).exists()

        # Determine install command and a fallback without --frozen-lockfile.
        # The fallback is used when the lock file is out of sync with
        # package.json (common for old swebench commits). No command may
        # create or rewrite a lockfile: the checkout is the user's, and a
        # changed file would also mark the new index stale. The fallbacks
        # therefore install from package.json without a lockfile.
        cmd: List[str]
        fallback_cmd: Optional[List[str]] = None

        if has_bun_lock and shutil.which("bun"):
            cmd = ["bun", "install", "--frozen-lockfile"]
            fallback_cmd = ["bun", "install", "--no-save"]
        elif (self.project_root / "yarn.lock").exists() and shutil.which("yarn"):
            cmd = ["yarn", "install", "--frozen-lockfile"]
            fallback_cmd = ["yarn", "install", "--pure-lockfile"]
        elif (self.project_root / "pnpm-lock.yaml").exists() and shutil.which("pnpm"):
            cmd = ["pnpm", "install", "--frozen-lockfile"]
            fallback_cmd = [
                "pnpm",
                "install",
                "--no-frozen-lockfile",
                "--config.lockfile=false",
            ]
        elif (self.project_root / "pnpm-workspace.yaml").exists() and shutil.which(
            "pnpm"
        ):
            cmd = ["pnpm", "install", "--no-frozen-lockfile", "--config.lockfile=false"]
        elif (self.project_root / "package-lock.json").exists():
            cmd = ["npm", "ci"]
            fallback_cmd = ["npm", "install", "--no-package-lock"]
        else:
            cmd = ["npm", "install", "--no-package-lock"]

        if self._install_failed_before(cmd, fallback_cmd):
            return
        if self._run_install(cmd, fallback_cmd, timeout_sec):
            self._install_failure_record.unlink(missing_ok=True)
        else:
            self._record_install_failure(cmd, fallback_cmd)

    def _find_lockfile(self) -> Optional[Path]:
        for name in _LOCKFILE_NAMES:
            if (self.project_root / name).exists():
                return self.project_root / name
        return None

    # A failed install is remembered in CodeNib's per-repository state, so
    # rebuilds do not repeat a failure that costs tens of seconds. It stays out
    # of the checkout and of index view directories, which artifacts copy.
    # Changed inputs, expiry, or RETRY_FAILED_INSTALL_ENV retry it.
    _INSTALL_FAILURE_RECORD_NAME = "dependency_install_failure.json"
    _INSTALL_FAILURE_TTL_SEC = 24 * 60 * 60

    @property
    def _install_failure_record(self) -> Path:
        return repo_state_dir(self.project_root) / self._INSTALL_FAILURE_RECORD_NAME

    @property
    def _install_sentinel(self) -> Path:
        """Lockfile hash of the last successful install, kept out of the checkout."""

        return repo_state_dir(self.project_root) / PROJECT_INSTALL_SENTINEL

    def _install_inputs(
        self, cmd: List[str], fallback_cmd: Optional[List[str]]
    ) -> dict:
        """Return the inputs that decide whether a dependency install fails."""

        def sha1(path: Optional[Path]) -> Optional[str]:
            if path is None or not path.is_file():
                return None
            return hashlib.sha1(path.read_bytes()).hexdigest()

        versions = {}
        for tool in dict.fromkeys(["node", cmd[0]]):
            try:
                result = subprocess.run(
                    [_resolve_executable(tool), "--version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                versions[tool] = result.stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                versions[tool] = None
        lockfile = self._find_lockfile()
        return {
            "commands": [cmd, fallback_cmd],
            "lockfile": lockfile.name if lockfile else None,
            "lockfile_sha1": sha1(lockfile),
            "package_json_sha1": sha1(self.project_root / "package.json"),
            "tool_versions": versions,
        }

    def _install_failed_before(
        self, cmd: List[str], fallback_cmd: Optional[List[str]]
    ) -> bool:
        """Return True when the same install failed within the retry window."""
        record_path = self._install_failure_record
        if not record_path.is_file():
            return False
        if os.environ.get(RETRY_FAILED_INSTALL_ENV, "").lower() in ("1", "true", "yes"):
            logger.info(
                "%s is set; retrying dependency install", RETRY_FAILED_INSTALL_ENV
            )
            return False
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
            age = time.time() - float(record["failed_at"])
            same_inputs = record["inputs"] == self._install_inputs(cmd, fallback_cmd)
        except Exception:
            return False  # unreadable record; retry the install
        if not same_inputs or not 0 <= age < self._INSTALL_FAILURE_TTL_SEC:
            return False
        logger.warning(
            "Skipping dependency install: %s failed %.0f min ago with the same "
            "package.json, lockfile and toolchain; indexing without it. "
            "Set %s=1 or delete %s to retry.",
            " ".join(cmd),
            age / 60,
            RETRY_FAILED_INSTALL_ENV,
            record_path,
        )
        return True

    def _record_install_failure(
        self, cmd: List[str], fallback_cmd: Optional[List[str]]
    ) -> None:
        record_path = self._install_failure_record
        # Best-effort: without a record the next build simply retries.
        try:
            record = {
                "failed_at": time.time(),
                "inputs": self._install_inputs(cmd, fallback_cmd),
            }
            record_path.parent.mkdir(parents=True, exist_ok=True)
            record_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as record_err:
            logger.debug("install failure record write failed (%s)", record_err)

    def _run_install(
        self,
        cmd: List[str],
        fallback_cmd: Optional[List[str]],
        timeout_sec: int,
    ) -> bool:
        """Execute an install command, retrying with fallback on failure.

        Returns True when the install or its fallback succeeded.
        """
        logger.info("Installing TypeScript dependencies: %s", " ".join(cmd))
        try:
            subprocess.run(
                [_resolve_executable(cmd[0]), *cmd[1:]],
                check=True,
                cwd=self.project_root,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            # Cache: write lockfile hash so next call can skip if unchanged
            sentinel = self._install_sentinel
            lockfile = self._find_lockfile()
            if lockfile:
                # Best-effort: cache write is non-fatal; next run will retry.
                try:
                    sentinel.parent.mkdir(parents=True, exist_ok=True)
                    sentinel.write_text(hashlib.sha1(lockfile.read_bytes()).hexdigest())
                except Exception as cache_err:
                    logger.debug("skip-cache write failed (%s); continuing", cache_err)
            return True
        except FileNotFoundError:
            logger.warning(
                "Package manager command not found (%s). Continuing without install.",
                cmd[0],
            )
            return False
        except subprocess.TimeoutExpired:
            logger.warning(
                "Dependency install timed out after %ss. Continuing anyway.",
                timeout_sec,
            )
            return False
        except subprocess.CalledProcessError as e:
            logger.warning("Dependency install failed: %s", e)
            if e.stderr:
                logger.warning("install stderr: %s", e.stderr[:500].strip())

        # Retry without --frozen-lockfile if the strict install failed.
        if fallback_cmd is not None:
            logger.info("Retrying without frozen lockfile: %s", " ".join(fallback_cmd))
            try:
                subprocess.run(
                    [_resolve_executable(fallback_cmd[0]), *fallback_cmd[1:]],
                    check=True,
                    cwd=self.project_root,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                )
                return True
            except Exception as e2:
                logger.warning("Fallback install also failed: %s", e2)
        return False

    _PATCHED_TSCONFIG_NAME = ".tsconfig.scip.json"
    _READ_ONLY_TSCONFIG_NAME = ".tsconfig.scip.readonly.json"

    def _ensure_allow_js(self) -> Optional[Path]:
        """Create a temporary tsconfig with JS and repository-filter settings.

        The patched config is written to ``.tsconfig.scip.json`` in the
        project root — the original ``tsconfig.json`` is never modified.

        If the tsconfig has an ``include`` list with ``*.ts`` globs, also
        adds corresponding ``*.js`` / ``*.jsx`` / ``*.mjs`` globs so that
        JS source files in the same directories are covered.

        Returns the path to the patched tsconfig, or *None* if no patching
        was needed.
        """
        tsconfig_path = self.project_root / "tsconfig.json"
        jsconfig_path = self.project_root / "jsconfig.json"

        # scip-typescript won't recognise jsconfig.json.
        # Read jsconfig.json as a base when tsconfig.json is absent.
        created_from_jsconfig = False
        if not tsconfig_path.exists():
            if jsconfig_path.exists():
                created_from_jsconfig = True
                raw_content = jsconfig_path.read_text(encoding="utf-8")
                logger.info(
                    "No tsconfig.json found; using jsconfig.json as base in %s",
                    self.project_root,
                )
            else:
                return None
        else:
            raw_content = tsconfig_path.read_text(encoding="utf-8")

        try:
            # Strip JS-style comments while preserving string contents.
            # A naive /\*.*?\*/ regex corrupts glob patterns like
            # "src/**/*.ts" by treating /**/ as a comment delimiter.
            # Instead, skip over quoted strings so that only real
            # comments outside of strings are removed.
            stripped = re.sub(
                r'"(?:[^"\\]|\\.)*"|(/\*.*?\*/|//[^\n]*)',
                lambda m: "" if m.group(1) else m.group(0),
                raw_content,
                flags=re.DOTALL,
            )
            stripped = re.sub(r",\s*([}\]])", r"\1", stripped)
            config = json.loads(stripped)
        except json.JSONDecodeError:
            logger.warning(
                "Failed to parse %s; skipping patch",
                "jsconfig.json" if created_from_jsconfig else "tsconfig.json",
            )
            return None

        needs_patch = False

        # 1. Ensure allowJs is enabled
        compiler_opts = config.setdefault("compilerOptions", {})
        if compiler_opts.get("allowJs") is not True:
            compiler_opts["allowJs"] = True
            needs_patch = True

        # 2. Broaden include: *.ts → also *.js / *.jsx / *.mjs
        include = config.get("include")
        if isinstance(include, list):
            extra = []
            existing = set(include)
            for pat in include:
                if pat.endswith("*.ts"):
                    base = pat[: -len("*.ts")]
                    for ext in ("*.js", "*.jsx", "*.mjs"):
                        candidate = base + ext
                        if candidate not in existing and candidate not in extra:
                            extra.append(candidate)
                elif pat.endswith("*.tsx"):
                    base = pat[: -len("*.tsx")]
                    for ext in ("*.jsx",):
                        candidate = base + ext
                        if candidate not in existing and candidate not in extra:
                            extra.append(candidate)
            if extra:
                config["include"] = include + extra
                needs_patch = True
                logger.info(
                    "Broadened tsconfig include with %d JS patterns (e.g. %s)",
                    len(extra),
                    extra[0],
                )

        # 3. Apply the shared repository policy before scip-typescript scans
        # source. Post-decode filtering keeps graph semantics correct, but it
        # cannot recover time spent indexing generated or vendored trees.
        exclude = config.get("exclude")
        if exclude is None or isinstance(exclude, list):
            existing_excludes = [
                str(pattern)
                for pattern in (exclude or [])
                if isinstance(pattern, str) and pattern.strip()
            ]
            merged_excludes = list(
                dict.fromkeys([*existing_excludes, *self.exclude_patterns])
            )
            if merged_excludes != existing_excludes:
                config["exclude"] = merged_excludes
                needs_patch = True
                logger.info(
                    "Added %d repository exclusion patterns to temporary tsconfig",
                    len(merged_excludes) - len(existing_excludes),
                )

        if not needs_patch and not created_from_jsconfig:
            return None

        patched_path = self.project_root / self._PATCHED_TSCONFIG_NAME
        logger.info(
            "Writing patched tsconfig to %s (allowJs:true, source: %s)",
            patched_path,
            "jsconfig.json" if created_from_jsconfig else "tsconfig.json",
        )
        patched_path.write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return patched_path

    def _cleanup_patched_tsconfig(self) -> None:
        """Remove the temporary patched tsconfig after indexing."""
        patched_path = self.project_root / self._PATCHED_TSCONFIG_NAME
        patched_path.unlink(missing_ok=True)

    def _create_read_only_tsconfig(self) -> Path:
        """Create an external config without writing into the source tree.

        ``scip-typescript --infer-tsconfig`` writes ``tsconfig.json`` in its
        working directory, and it does not recognize ``jsconfig.json`` on its
        own.  A config in the artifact directory can extend either repository
        config while keeping a shared checkout byte-for-byte unchanged.
        """

        base_config = next(
            (
                candidate
                for candidate in (
                    self.project_root / "tsconfig.json",
                    self.project_root / "jsconfig.json",
                )
                if candidate.is_file()
            ),
            None,
        )
        project_root = self.project_root.resolve().as_posix().rstrip("/")
        payload: dict[str, object] = {
            "compilerOptions": {"allowJs": True},
            # A config's implicit include is relative to the config file, not
            # to the extended config. Make the repository surface explicit
            # because this wrapper intentionally lives outside the checkout.
            # Together these cover every extension TypeScript's implicit
            # ``**/*`` include accepts once allowJs is on (``*.ts``, ``*.mts``
            # and ``*.cts`` also match their ``.d.*`` declaration forms).
            "include": [
                f"{project_root}/**/*.js",
                f"{project_root}/**/*.jsx",
                f"{project_root}/**/*.mjs",
                f"{project_root}/**/*.cjs",
                f"{project_root}/**/*.ts",
                f"{project_root}/**/*.tsx",
                f"{project_root}/**/*.mts",
                f"{project_root}/**/*.cts",
            ],
        }
        anchored_excludes = []
        for raw_pattern in self.exclude_patterns:
            pattern = str(raw_pattern).strip()
            if not pattern:
                continue
            candidate = Path(pattern)
            anchored = (
                candidate.as_posix()
                if candidate.is_absolute()
                else f"{project_root}/{pattern.lstrip('/')}"
            )
            if anchored not in anchored_excludes:
                anchored_excludes.append(anchored)
        if anchored_excludes:
            payload["exclude"] = anchored_excludes
        if base_config is not None:
            payload["extends"] = str(base_config.resolve())
            surface = self._effective_tsconfig_surface(base_config)
            if surface is None:
                raise ValueError(
                    "cannot resolve the read-only config's source boundary"
                )
            inherited_excludes = surface.get("exclude", [])
            merged_excludes = list(
                dict.fromkeys([*inherited_excludes, *anchored_excludes])
            )
            if merged_excludes:
                payload["exclude"] = merged_excludes
        self.output_dir.mkdir(parents=True, exist_ok=True)
        config_path = self.output_dir / self._READ_ONLY_TSCONFIG_NAME
        config_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return config_path

    @staticmethod
    def _read_jsonc_object(path: Path) -> Optional[dict]:
        """Parse a tsconfig-style JSON-with-comments file into a dict."""

        try:
            raw_content = path.read_text(encoding="utf-8")
            stripped = re.sub(
                r'"(?:[^"\\]|\\.)*"|(/\*.*?\*/|//[^\n]*)',
                lambda match: "" if match.group(1) else match.group(0),
                raw_content,
                flags=re.DOTALL,
            )
            stripped = re.sub(r",\s*([}\]])", r"\1", stripped)
            parsed = json.loads(stripped)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _resolve_tsconfig_extends(self, config_dir: Path, spec: str) -> Optional[Path]:
        """Resolve an explicit local ``extends`` file, or decline the wrapper."""

        if spec.startswith(("./", "../")) or Path(spec).is_absolute():
            candidate = config_dir / spec
            candidates = [candidate]
            if candidate.suffix != ".json":
                candidates.append(Path(f"{candidate}.json"))
        else:
            # Bare packages can select a config through package metadata. Do
            # not infer their boundary from a fallback tsconfig.json: leave
            # those projects to TypeScript's own resolver without widening.
            return None
        return next((path for path in candidates if path.is_file()), None)

    def _effective_tsconfig_surface(
        self,
        config_path: Path,
        _stack: tuple = (),
    ) -> Optional[dict]:
        """Return effective source selection, with excludes anchored at their origin.

        Follows ``extends`` (string or list, later entries win) so that a
        repository config inheriting an explicit file list or ``allowJs`` is
        recognised. Returns None when any config in the chain cannot be
        located or parsed, so callers can fall back to the conservative path.
        """

        resolved = config_path.resolve()
        if resolved in _stack or len(_stack) > 16:
            return None
        config = self._read_jsonc_object(config_path)
        if config is None:
            return None
        extends = config.get("extends")
        if extends is None:
            bases: list = []
        elif isinstance(extends, str):
            bases = [extends]
        elif isinstance(extends, list):
            bases = extends
        else:
            return None
        surface: dict = {}
        for spec in bases:
            if not isinstance(spec, str):
                return None
            base_path = self._resolve_tsconfig_extends(config_path.parent, spec)
            if base_path is None:
                return None
            inherited = self._effective_tsconfig_surface(base_path, (*_stack, resolved))
            if inherited is None:
                return None
            surface.update(inherited)
        compiler_options = config.get("compilerOptions")
        if isinstance(compiler_options, dict) and "allowJs" in compiler_options:
            surface["allowJs"] = compiler_options["allowJs"]
        for key in ("include", "files"):
            if key in config:
                surface[key] = config[key]
        if "exclude" in config:
            excludes = config["exclude"]
            if not isinstance(excludes, list) or any(
                not isinstance(pattern, str) for pattern in excludes
            ):
                return None
            surface["exclude"] = [
                _anchor_tsconfig_pattern(config_path.parent, pattern)
                for pattern in excludes
            ]
        return surface

    def _read_only_config_needs_wrapper(self) -> bool:
        """Whether read-only indexing must wrap the repository config.

        Without a root ``tsconfig.json`` the wrapper is required (scip-typescript
        ignores ``jsconfig.json`` and ``--infer-tsconfig`` writes into the
        checkout). With one, wrap only when it leaves JavaScript out solely
        because ``allowJs`` is off: no explicit ``include``/``files`` anywhere
        in its ``extends`` chain and no project ``references`` (which an
        extending config would not inherit). Its implicit ``**/*`` include
        would cover JavaScript once allowJs is on, so the external wrapper
        (same base config plus allowJs, anchored at the checkout) selects the
        sources ``_ensure_allow_js`` would, without writing into the checkout.
        Configs with an explicit include list, package-based extends, or no
        root package manifest keep their own surface.
        """

        tsconfig_path = self.project_root / "tsconfig.json"
        if not tsconfig_path.is_file():
            return True
        # An external config is passed as SCIP's positional project root.
        # A checkout-local package manifest stops its symbol-owner lookup at
        # the repository. Without one, keep the existing directory-based run
        # rather than attributing sources to an unrelated ancestor package.
        if not (self.project_root / "package.json").is_file():
            return False
        root_config = self._read_jsonc_object(tsconfig_path)
        if root_config is None or root_config.get("references"):
            return False
        surface = self._effective_tsconfig_surface(tsconfig_path)
        if surface is None or surface.get("allowJs") is True:
            return False
        if "include" in surface or "files" in surface:
            return False
        logger.info(
            "tsconfig.json in %s leaves allowJs off with an implicit include; "
            "wrapping it externally so JavaScript sources are indexed",
            self.project_root,
        )
        return True

    def _infers_root_config(self, kwargs: dict) -> bool:
        """Whether scip-typescript would infer a config for the project root.

        That happens without a root ``tsconfig.json`` or ``jsconfig.json``.
        With a workspace flag scip-typescript indexes the member packages
        instead, and still infers a config inside each one that lacks it.
        """

        if not kwargs.get("infer_tsconfig"):
            return False
        if any(
            kwargs.get(flag)
            for flag in ("yarn_workspaces", "pnpm_workspaces", "npm_workspaces")
        ):
            return False
        return (
            not (self.project_root / "tsconfig.json").exists()
            and not (self.project_root / "jsconfig.json").exists()
        )

    def _normalize_workspace_kwargs(self, kwargs: dict) -> dict:
        """
        Ensure workspace flags are consistent with available package managers.
        """
        yarn_available = bool(shutil.which("yarn"))
        pnpm_available = bool(shutil.which("pnpm"))
        npm_available = bool(shutil.which("npm"))

        if kwargs.get("yarn_workspaces") and not yarn_available:
            logger.warning(
                "yarn_workspaces requested but yarn is not installed; disabling."
            )
            kwargs["yarn_workspaces"] = False
            if npm_available:
                kwargs["npm_workspaces"] = True

        if kwargs.get("pnpm_workspaces") and not pnpm_available:
            logger.warning(
                "pnpm_workspaces requested but pnpm is not installed; disabling."
            )
            kwargs["pnpm_workspaces"] = False
            if npm_available:
                kwargs["npm_workspaces"] = True

        if kwargs.get("npm_workspaces") and not npm_available:
            logger.warning(
                "npm_workspaces requested but npm is not installed; disabling."
            )
            kwargs["npm_workspaces"] = False

        # Keep flags mutually exclusive.
        if kwargs.get("yarn_workspaces"):
            kwargs["pnpm_workspaces"] = False
            kwargs["npm_workspaces"] = False
        elif kwargs.get("pnpm_workspaces"):
            kwargs["npm_workspaces"] = False

        return kwargs

    def generate_index(
        self,
        project_name: Optional[str] = None,
        infer_tsconfig: bool = False,
        yarn_workspaces: bool = False,
        pnpm_workspaces: bool = False,
        npm_workspaces: bool = False,
        patched_tsconfig: Optional[str] = None,
        nested_configs: Optional[List[Path]] = None,
    ) -> bool:
        """
        Generate SCIP index for the TypeScript/JavaScript project.

        Args:
            project_name: Project name (not used by scip-typescript)
            infer_tsconfig: Infer tsconfig for JavaScript projects without tsconfig.json
            yarn_workspaces: Enable Yarn workspaces support
            pnpm_workspaces: Enable pnpm workspaces support
            npm_workspaces: Enable npm workspaces support
            patched_tsconfig: Path to a patched tsconfig file to use
            nested_configs: Index with each of these configs instead (see
                ``_generate_nested``)

        Returns:
            bool: True if index generation was successful, False otherwise
        """
        if nested_configs:
            if not self._check_indexer_available():
                return False
            with self.profiler.section("generate_index"):
                return self._generate_nested(nested_configs)

        # Guardrail: if no explicit ts/js config exists, force infer mode.
        has_tsconfig = (self.project_root / "tsconfig.json").exists()
        has_jsconfig = (self.project_root / "jsconfig.json").exists()
        if (
            not infer_tsconfig
            and not patched_tsconfig
            and not has_tsconfig
            and not has_jsconfig
        ):
            infer_tsconfig = True
            logger.info(
                "No tsconfig.json/jsconfig.json in %s; forcing infer_tsconfig=True",
                self.project_root,
            )

        return super().generate_index(
            project_name=project_name,
            infer_tsconfig=infer_tsconfig,
            yarn_workspaces=yarn_workspaces,
            pnpm_workspaces=pnpm_workspaces,
            npm_workspaces=npm_workspaces,
            patched_tsconfig=patched_tsconfig,
        )

    def run_pipeline(
        self,
        output_file: Optional[str] = None,
        skip_level: Optional[str] = None,
        *,
        reset_profiler: bool = True,
        report_profile: bool = True,
        **kwargs,
    ):
        """
        Run TypeScript pipeline with language-specific defaults.

        If neither tsconfig.json nor jsconfig.json exists, enable
        --infer-tsconfig automatically unless caller explicitly sets it.
        """
        # Drop Python-specific kwargs that may be forwarded by callers.
        kwargs.pop("target_dir", None)
        kwargs.pop("cwd", None)
        allow_project_preparation = kwargs.pop("allow_project_preparation", True)
        if type(allow_project_preparation) is not bool:
            raise ValueError("allow_project_preparation must be a boolean")

        # Auto-select workspace mode when not explicitly provided.
        workspace_flags = ("yarn_workspaces", "pnpm_workspaces", "npm_workspaces")
        has_workspace_mode = any(kwargs.get(flag) for flag in workspace_flags)
        has_root_config = (self.project_root / "tsconfig.json").is_file() or (
            self.project_root / "jsconfig.json"
        ).is_file()
        if not has_workspace_mode and not has_root_config:
            # A root config is an explicit project boundary and may already
            # include every workspace source. Passing a workspace flag instead
            # makes scip-typescript enumerate package manifests and can turn a
            # healthy root project (for example Vue) into a successful but
            # nearly empty index when its member packages have no tsconfig.
            # pnpm defines workspaces in pnpm-workspace.yaml (not package.json),
            # so check for it independently.
            has_pnpm_workspace_yaml = (
                self.project_root / "pnpm-workspace.yaml"
            ).exists()

            has_pkg_workspaces = False
            package_json = self.project_root / "package.json"
            if package_json.exists():
                try:
                    payload = json.loads(package_json.read_text(encoding="utf-8"))
                    has_pkg_workspaces = bool(payload.get("workspaces"))
                except Exception:
                    pass

            if has_pnpm_workspace_yaml and shutil.which("pnpm"):
                kwargs["pnpm_workspaces"] = True
                logger.info("Detected pnpm workspace in %s", self.project_root)
            elif has_pkg_workspaces:
                if (self.project_root / "yarn.lock").exists() and shutil.which("yarn"):
                    kwargs["yarn_workspaces"] = True
                    logger.info("Detected yarn workspace in %s", self.project_root)
                else:
                    kwargs["npm_workspaces"] = True
                    logger.info("Detected npm workspace in %s", self.project_root)

        # Only enable --infer-tsconfig when no tsconfig/jsconfig exists.
        if "infer_tsconfig" not in kwargs:
            has_tsconfig = (self.project_root / "tsconfig.json").exists()
            has_jsconfig = (self.project_root / "jsconfig.json").exists()
            if not has_tsconfig and not has_jsconfig:
                kwargs["infer_tsconfig"] = True
                logger.info(
                    "No tsconfig.json/jsconfig.json; enabling infer_tsconfig for %s",
                    self.project_root,
                )
            else:
                kwargs["infer_tsconfig"] = False
                logger.info(
                    "Using existing tsconfig/jsconfig for %s", self.project_root
                )

        kwargs = self._normalize_workspace_kwargs(kwargs)

        # Determine whether index generation will actually run.
        # and dependency installation / tsconfig patching
        needs_generate = True
        if skip_level == "graph" and self.graph_file.exists():
            needs_generate = False
        elif skip_level in ("graph", "decode") and self.decoded_file.exists():
            needs_generate = False
        elif skip_level in ("graph", "decode", "raw") and self.index_file.exists():
            needs_generate = False

        cleanup_patched_tsconfig = False
        read_only_tsconfig: Optional[Path] = None
        if needs_generate:
            if allow_project_preparation:
                self._install_dependencies()
                if self._infers_root_config(kwargs):
                    # --infer-tsconfig writes tsconfig.json into the checkout,
                    # which also marks the new index stale. Use read-only
                    # onboarding's config, kept in the index directory.
                    read_only_tsconfig = self._create_read_only_tsconfig()
                    kwargs["patched_tsconfig"] = str(read_only_tsconfig)
                    kwargs["infer_tsconfig"] = False
                else:
                    patched_tsconfig = self._ensure_allow_js()
                    if patched_tsconfig is not None:
                        kwargs["patched_tsconfig"] = str(patched_tsconfig)
                        cleanup_patched_tsconfig = True
            else:
                logger.info(
                    "Skipping project dependency installation for read-only "
                    "CodeGraph onboarding"
                )
                nested = nested_ts_configs(self.project_root)
                if nested:
                    # The root's own project comes last: a file belongs to the
                    # config nearest it.
                    for name in ("tsconfig.json", "jsconfig.json"):
                        if (self.project_root / name).is_file():
                            nested.append(self.project_root / name)
                            break
                    kwargs["nested_configs"] = nested
                elif self._read_only_config_needs_wrapper():
                    read_only_tsconfig = self._create_read_only_tsconfig()
                    kwargs["patched_tsconfig"] = str(read_only_tsconfig)
                    kwargs["infer_tsconfig"] = False
        else:
            logger.info(
                "Skipping dependency install and tsconfig patching (cached artifacts exist)"
            )

        logger.info("TypeScript run_pipeline kwargs: %s", kwargs)
        try:
            return super().run_pipeline(
                output_file=output_file,
                skip_level=skip_level,
                reset_profiler=reset_profiler,
                report_profile=report_profile,
                **kwargs,
            )
        finally:
            if cleanup_patched_tsconfig:
                self._cleanup_patched_tsconfig()
            if read_only_tsconfig is not None:
                read_only_tsconfig.unlink(missing_ok=True)
