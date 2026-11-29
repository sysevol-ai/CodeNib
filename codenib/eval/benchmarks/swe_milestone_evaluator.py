# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Explicit grading-only pruning policy, independent of capture bindings."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath


def load_prune_policy(path: Path, expected_sha256: str) -> list[str]:
    """Read only the START-guard exemption; capture/source filters stay frozen."""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("grading prune policy digest mismatch")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {
        "schema_version",
        "prune_start_guard_exempt",
    }:
        raise ValueError("unsupported grading prune policy fields")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("unsupported grading prune policy version")
    values = data["prune_start_guard_exempt"]
    if not isinstance(values, list):
        raise ValueError("grading pruning exemptions must be a list")
    result = []
    for value in values:
        if (
            not isinstance(value, str)
            or not value
            or PurePosixPath(value).is_absolute()
            or any(part in {".", ".."} for part in value.split("/"))
            or "\\" in value
            or ":" in value
        ):
            raise ValueError("grading pruning exemptions need relative directories")
        result.append(str(PurePosixPath(value)).rstrip("/") + "/")
    return sorted(set(result))


def apply_prune_policy(target, exemptions: list[str], policy_sha256: str) -> None:
    """Set the upstream PR #44 option without changing snapshot/config bindings.

    The external evaluator still validates the original frozen repo config,
    runtime policy and snapshot. Only its grading-time START guard is changed.
    All source/test exclusions, extensions and keep rules remain authoritative.

    ``residue_prune_policy_source`` is left as the evaluator resolved it: the
    evaluator checks that a pinned repo config's capture filter matches only
    when that source is ``repo-config-pinned``. The grading policy is recorded
    through the effective policy digest and CodeNib's grading receipt instead.
    """
    if exemptions and not target.residue_prune_enabled:
        raise ValueError("grading exemption requires enabled source-residue pruning")
    if list(target.prune_start_guard_exempt or []):
        raise ValueError(
            "repo config already declares START-guard exemptions; "
            "a grading policy would replace them"
        )
    metadata_sha = hashlib.sha256(
        (target.workspace_root / "metadata.json").read_bytes()
    ).hexdigest()
    effective_sha = hashlib.sha256(
        json.dumps(
            {
                "repo_config_sha256": target.repo_config_sha256,
                "metadata_sha256": metadata_sha,
                "grading_prune_policy_sha256": policy_sha256,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    target.prune_start_guard_exempt = exemptions
    target.residue_prune_policy_sha256 = effective_sha
    target._eval_meta.update(
        residue_prune_start_guard_exempt=exemptions,
        residue_prune_policy_sha256=effective_sha,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("--grading-prune-policy", type=Path, required=True)
    parser.add_argument("--grading-prune-policy-sha256", required=True)
    args, remaining = parser.parse_known_args()
    exemptions = load_prune_policy(
        args.grading_prune_policy, args.grading_prune_policy_sha256
    )
    from harness.e2e import evaluator

    if not Path(evaluator.__file__).resolve().is_relative_to(Path.cwd().resolve()):
        raise RuntimeError("evaluator import is outside the verified checkout")
    original = evaluator.PatchEvaluator

    class PolicyEvaluator(original):
        def __init__(self, *positional, **keywords):
            super().__init__(*positional, **keywords)
            apply_prune_policy(self, exemptions, args.grading_prune_policy_sha256)

    evaluator.PatchEvaluator = PolicyEvaluator
    sys.argv = [sys.argv[0], *remaining]
    evaluator.main()


if __name__ == "__main__":
    main()
