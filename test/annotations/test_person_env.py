# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""An agent, and a project's tests, run in the person's environment."""

from codenib.annotations import checks
from codenib.annotations.person_env import person_env


def test_the_service_keeps_its_own_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("CODENIB_DEMO_CONFIG", "/state/wiki.yaml")
    monkeypatch.setenv("CODENIB_DEMO_API_KEY", "not-for-the-agent")
    monkeypatch.setenv("CODENIB_LOCAL_SESSION_TOKEN", "not-for-the-agent")
    monkeypatch.setenv("CODENIB_HOME", "/home/me/.codenib")

    env = person_env(tmp_path)

    assert not [name for name in env if name.startswith("CODENIB_DEMO_")]
    assert "CODENIB_LOCAL_SESSION_TOKEN" not in env
    # What the person set for themselves stays.
    assert env["CODENIB_HOME"] == "/home/me/.codenib"
    assert "not-for-the-agent" not in checks.own_environ().values()
