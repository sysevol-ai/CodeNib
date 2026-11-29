# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
from types import SimpleNamespace

import pytest

from codenib.eval.benchmarks.swe_milestone_evaluator import (
    apply_prune_policy,
    load_prune_policy,
)


def _policy(tmp_path, exemptions=("db/migrations",)):
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"schema_version": 1, "prune_start_guard_exempt": list(exemptions)})
    )
    digest = hashlib.sha256(policy.read_bytes()).hexdigest()
    return policy, digest


def _target(tmp_path, source="repo-config-pinned", exempt=None):
    (tmp_path / "metadata.json").write_text("{}")
    return SimpleNamespace(
        residue_prune_enabled=True,
        workspace_root=tmp_path,
        repo_config_sha256="frozen-capture-config",
        repo_config={"source": "unchanged"},
        prune_extensions=[".go"],
        prune_keep_list=["keep.go"],
        prune_start_guard_exempt=list(exempt or []),
        _prune_filter=object(),
        residue_prune_policy_source=source,
        residue_prune_policy_sha256="upstream-policy",
        _eval_meta={
            "residue_prune_policy_source": source,
            "residue_prune_policy_sha256": "upstream-policy",
        },
    )


def test_grading_policy_keeps_capture_binding_and_partition(tmp_path):
    policy, digest = _policy(tmp_path)
    exemptions = load_prune_policy(policy, digest)
    target = _target(tmp_path)
    source_filter = target._prune_filter
    apply_prune_policy(target, exemptions, digest)
    assert target.prune_start_guard_exempt == ["db/migrations/"]
    assert target._eval_meta["residue_prune_start_guard_exempt"] == ["db/migrations/"]
    assert target.repo_config_sha256 == "frozen-capture-config"
    assert target.repo_config == {"source": "unchanged"}
    assert target._prune_filter is source_filter
    assert target.prune_extensions == [".go"]
    assert target.prune_keep_list == ["keep.go"]
    assert target.residue_prune_policy_sha256 not in {"upstream-policy", digest}
    assert (
        target._eval_meta["residue_prune_policy_sha256"]
        == target.residue_prune_policy_sha256
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        load_prune_policy(policy, "0" * 64)


@pytest.mark.parametrize("source", ["repo-config-pinned", "metadata-legacy"])
def test_grading_policy_keeps_evaluator_policy_source(tmp_path, source):
    # The evaluator only checks a pinned config's capture filter when the
    # source is "repo-config-pinned"; relabelling it would skip that check.
    policy, digest = _policy(tmp_path)
    target = _target(tmp_path, source=source)
    apply_prune_policy(target, load_prune_policy(policy, digest), digest)
    assert target.residue_prune_policy_source == source
    assert target._eval_meta["residue_prune_policy_source"] == source


def test_grading_policy_refuses_to_replace_pinned_exemptions(tmp_path):
    policy, digest = _policy(tmp_path)
    target = _target(tmp_path, exempt=["plugins/"])
    with pytest.raises(ValueError, match="already declares"):
        apply_prune_policy(target, load_prune_policy(policy, digest), digest)
    assert target.prune_start_guard_exempt == ["plugins/"]
    assert target._eval_meta["residue_prune_policy_sha256"] == "upstream-policy"


def test_grading_policy_requires_enabled_pruning(tmp_path):
    policy, digest = _policy(tmp_path)
    target = _target(tmp_path)
    target.residue_prune_enabled = False
    with pytest.raises(ValueError, match="requires enabled"):
        apply_prune_policy(target, load_prune_policy(policy, digest), digest)


@pytest.mark.parametrize("directory", ["../db", "/db", ".", "db/../src", "C:\\db"])
def test_pruning_policy_rejects_escaping_directories(tmp_path, directory):
    policy, digest = _policy(tmp_path, exemptions=[directory])
    with pytest.raises(ValueError, match="relative directories"):
        load_prune_policy(policy, digest)
