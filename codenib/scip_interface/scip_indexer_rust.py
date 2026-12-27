#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""
SCIP indexer for Rust projects using rust-analyzer.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Union

from ..log_utils import get_logger
from ..paths import repo_state_dir
from ..profiler import Profiler
from .projects import cargo_config_runs, cargo_workspaces, merge_indexes
from .rust_analyzer import (
    pin_rust_toolchain,
    read_only_cargo,
    redirect_cargo_lockfile,
    rust_analyzer_command,
    rust_toolchain,
)
from .scip_indexer_base import SCIPIndexerBase

logger = get_logger("scip_rust_indexer")


class SCIPRustIndexer(SCIPIndexerBase):
    """
    SCIP indexer for Rust projects.

    Uses the rust-analyzer tool to generate SCIP indices for Rust codebases.
    rust-analyzer scip generates a SCIP index from Rust source code.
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
        Initialize the Rust SCIP indexer.

        Args:
            project_root: Root directory of the Rust project (must contain Cargo.toml)
            output_dir: Directory to store output files (defaults to /tmp/project_name)
            exclude_patterns: List of patterns to exclude from indexing
            profiler: Profiler instance for performance tracking
            decoder_backend: ``"serial"`` (default) or ``"core"``.
        """
        super().__init__(
            project_root=project_root,
            output_dir=output_dir,
            exclude_patterns=exclude_patterns,
            profiler=profiler,
            language="rust",
            decoder_backend=decoder_backend,
        )
        self.index_generation_report: Optional[dict] = None

    def _discard_generation_outputs(self) -> bool:
        """Remove artifacts that must never survive a failed full generation."""

        removed = True
        for path in (self.index_file, self.decoded_file):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                removed = False
                logger.error(
                    "Could not remove stale Rust SCIP artifact %s: %s", path, exc
                )
        return removed

    @staticmethod
    def _generation_report(*, status: str, complete: bool, document_count: int) -> dict:
        return {
            "backend": "rust-analyzer-scip",
            "status": status,
            "complete": complete,
            "partial": False,
            "document_count": document_count,
        }

    def _check_indexer_available(self) -> bool:
        """
        Check if rust-analyzer is available.

        Returns:
            bool: True if rust-analyzer is available, False otherwise
        """
        env = os.environ.copy()
        pin_rust_toolchain(env)
        try:
            result = subprocess.run(
                rust_analyzer_command("--version"),
                check=True,
                capture_output=True,
                text=True,
                env=env,
            )
            logger.info(
                "rust-analyzer version: %s",
                result.stdout.strip(),
            )
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            logger.error(
                "rust-analyzer not found. Please install it with: "
                "rustup component add rust-analyzer "
                f"--toolchain {rust_toolchain()}"
            )
            return False

    def _build_index_command(
        self,
        config_path: Optional[str] = None,
        exclude_vendored_libraries: bool = False,
        **kwargs,
    ) -> List[str]:
        """
        Build the command to generate the SCIP index for Rust.

        Args:
            config_path: Path to a JSON configuration file for customizing cargo behavior
            exclude_vendored_libraries: Exclude code from vendored libraries from the index
            **kwargs: Additional arguments (ignored)

        Returns:
            List[str]: Command as list of strings
        """
        cmd = rust_analyzer_command("scip", str(self.project_root))

        # Output path
        cmd.extend(["--output", str(self.index_file)])

        # Config path for cargo customization
        if config_path:
            cmd.extend(["--config-path", str(config_path)])

        # Exclude vendored libraries
        if exclude_vendored_libraries:
            cmd.append("--exclude-vendored-libraries")

        return cmd

    def _index_environment(self) -> dict:
        """Pin rust-analyzer's toolchain and keep cargo's lockfile in state.

        The repository's own toolchain file is overridden so SCIP generation
        uses CodeNib's selected rust-analyzer version.
        """

        env = os.environ.copy()
        pin_rust_toolchain(env)
        redirect_cargo_lockfile(env, self.project_root, "scip")
        return env

    #: Nothing of the project is run: no build script and no procedural macro.
    #: What a macro writes is then not seen, and the rest is.
    _READ_ONLY_CONFIG = {
        "cargo": {"buildScripts": {"enable": False, "overrideCommand": ["true"]}},
        "procMacro": {"enable": False},
    }

    def _generate_read_only(self) -> bool:
        """Index every Rust project of the repository without running any of
        its code, writing into the checkout, or reaching the network."""

        projects = cargo_workspaces(self.project_root)
        if not projects or not self._check_indexer_available():
            return False
        self.output_dir.mkdir(parents=True, exist_ok=True)
        config = self.output_dir / ".rust-analyzer.readonly.json"
        config.write_text(json.dumps(self._READ_ONLY_CONFIG), encoding="utf-8")
        parts = []
        try:
            for number, folder in enumerate(projects):
                part = self.output_dir / f".part-{number}.scip"
                inside = folder.relative_to(self.project_root).as_posix()
                runs = cargo_config_runs(self.project_root, folder)
                if runs:
                    logger.warning(
                        "Left out the Rust project in %s, which is only read: %s",
                        inside,
                        runs,
                    )
                    continue
                env = os.environ.copy()
                read_only_cargo(env)
                redirect_cargo_lockfile(
                    env, folder, f"scip-{number}" if number else "scip"
                )
                env["CARGO_TARGET_DIR"] = str(
                    repo_state_dir(self.project_root) / "cargo" / "target"
                )
                command = rust_analyzer_command("scip", str(folder))
                command += ["--output", str(part), "--config-path", str(config)]
                command[0] = shutil.which(command[0]) or command[0]
                try:
                    subprocess.run(
                        command,
                        check=True,
                        cwd=self.project_root,
                        capture_output=True,
                        text=True,
                        env=env,
                    )
                except subprocess.CalledProcessError as error:
                    logger.warning(
                        "Could not index the Rust project in %s: %s",
                        inside,
                        (error.stderr or "")[-500:],
                    )
                    continue
                parts.append((part, "" if inside == "." else inside))
            if not parts:
                return False
            merge_indexes(parts, self.index_file)
            return True
        finally:
            for part, _ in parts:
                part.unlink(missing_ok=True)

    def _get_decoder_class(self):
        """
        Get the decoder class for Rust.

        Returns:
            SCIPRustGraphDecoder class for Rust-specific symbol handling
        """
        from .scip_decode_rust import SCIPRustGraphDecoder

        return SCIPRustGraphDecoder

    def generate_index(
        self,
        config_path: Optional[str] = None,
        exclude_vendored_libraries: bool = False,
        read_only: bool = False,
    ) -> bool:
        """
        Generate SCIP index for the Rust project.

        Args:
            config_path: Path to a JSON configuration file for customizing cargo behavior
            exclude_vendored_libraries: Exclude code from vendored libraries from the index
            read_only: Index every Rust project of the repository, and run none
                of its code (see ``_generate_read_only``)

        Returns:
            bool: True if index generation was successful, False otherwise
        """
        self.index_generation_report = None
        if not self._discard_generation_outputs():
            self.index_generation_report = self._generation_report(
                status="failed", complete=False, document_count=0
            )
            return False

        # Check if Cargo.toml exists
        cargo_toml = self.project_root / "Cargo.toml"
        if not read_only and (cargo_toml.is_symlink() or not cargo_toml.is_file()):
            logger.error(
                f"Cargo.toml not found at {cargo_toml}. "
                "This doesn't appear to be a Rust project."
            )
            self.index_generation_report = self._generation_report(
                status="failed", complete=False, document_count=0
            )
            return False

        try:
            if read_only:
                success = self._generate_read_only()
            else:
                success = super().generate_index(
                    config_path=config_path,
                    exclude_vendored_libraries=exclude_vendored_libraries,
                )
        except Exception:
            self._discard_generation_outputs()
            self.index_generation_report = self._generation_report(
                status="failed", complete=False, document_count=0
            )
            raise

        document_count = self._usable_index_document_count()
        if success and not self.index_file.is_symlink() and self.index_file.is_file():
            self.index_generation_report = self._generation_report(
                status="complete", complete=True, document_count=document_count
            )
            return True

        self._discard_generation_outputs()
        self.index_generation_report = self._generation_report(
            status="failed", complete=False, document_count=document_count
        )
        return False

    def _usable_index_document_count(self) -> int:
        """Count path-addressable documents in a parseable SCIP artifact."""

        if self.index_file.is_symlink() or not self.index_file.is_file():
            return 0
        try:
            from google.protobuf.message import DecodeError

            from .scip_pb2 import Index

            index = Index()
            index.ParseFromString(self.index_file.read_bytes())
        except (OSError, DecodeError, ValueError):
            return 0
        return sum(bool(document.relative_path) for document in index.documents)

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
        Run Rust pipeline while ignoring Python-specific kwargs.
        """
        kwargs.pop("project_name", None)
        kwargs.pop("target_dir", None)
        kwargs.pop("cwd", None)
        if kwargs.pop("allow_project_preparation", True) is False:
            kwargs["read_only"] = True

        return super().run_pipeline(
            output_file=output_file,
            skip_level=skip_level,
            reset_profiler=reset_profiler,
            report_profile=report_profile,
            **kwargs,
        )
