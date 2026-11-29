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


def test_grading_policy_keeps_capture_binding_and_partition(tmp_path):
    policy = tmp_path / "policy.json"
    raw = json.dumps(
        {"schema_version": 1, "prune_start_guard_exempt": ["db/migrations"]}
    )
    policy.write_text(raw)
    digest = hashlib.sha256(policy.read_bytes()).hexdigest()
    exemptions = load_prune_policy(policy, digest)
    (tmp_path / "metadata.json").write_text("{}")
    target = SimpleNamespace(
        residue_prune_enabled=True,
        workspace_root=tmp_path,
        repo_config_sha256="frozen-capture-config",
        repo_config={"source": "unchanged"},
        prune_extensions=[".go"],
        prune_keep_list=["keep.go"],
        src_filter=object(),
        _eval_meta={},
    )
    source_filter = target.src_filter
    apply_prune_policy(target, exemptions, digest)
    assert target.prune_start_guard_exempt == ["db/migrations/"]
    assert target.repo_config_sha256 == "frozen-capture-config"
    assert target.repo_config == {"source": "unchanged"}
    assert target.src_filter is source_filter
    assert target.prune_extensions == [".go"]
    assert target.prune_keep_list == ["keep.go"]
    assert (
        target._eval_meta["residue_prune_policy_source"]
        == "codenib-explicit-grading-policy"
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        load_prune_policy(policy, "0" * 64)


@pytest.mark.parametrize("directory", ["../db", "/db", ".", "db/../src", "C:\\db"])
def test_pruning_policy_rejects_escaping_directories(tmp_path, directory):
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps({"schema_version": 1, "prune_start_guard_exempt": [directory]})
    )
    digest = hashlib.sha256(policy.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="relative directories"):
        load_prune_policy(policy, digest)
