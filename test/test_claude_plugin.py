# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""The Claude Code plugin is well formed and starts the right server."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from codenib import cli

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codenib"
LAUNCHER = PLUGIN / "scripts" / "mcp.sh"


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no frontmatter"
    return yaml.safe_load(match.group(1))


def test_marketplace_lists_the_plugin_under_its_own_name():
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())

    (entry,) = marketplace["plugins"]
    assert entry["name"] == manifest["name"] == "codenib"
    assert (ROOT / entry["source"]).resolve() == PLUGIN
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])
    icon = (PLUGIN / ".claude-plugin" / "icon.png").read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n"
    # The Codex plugin catalog rejects an icon above 50 KB.
    assert len(icon) <= 50 * 1024


def test_the_mcp_server_runs_the_bundled_launcher_for_the_project():
    servers = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]

    assert servers == {
        "codenib": {
            "command": "${CLAUDE_PLUGIN_ROOT}/scripts/mcp.sh",
            # Grok Build reads this file too but may not set the project
            # variable; it starts the server in the project, so "." stands in.
            "args": ["${CLAUDE_PROJECT_DIR:-.}"],
        }
    }
    assert LAUNCHER.stat().st_mode & stat.S_IXUSR
    assert subprocess.run(["bash", "-n", str(LAUNCHER)]).returncode == 0


def test_codex_reads_the_same_plugin_with_its_own_server_command():
    codex = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text())
    claude = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())

    shared = ("name", "version", "description", "author", "homepage")
    shared += ("repository", "license", "keywords")
    for field in shared:
        assert codex[field] == claude[field], field
    assert codex["skills"] == "./skills/"
    for asset in ("composerIcon", "logo"):
        assert (PLUGIN / codex["interface"][asset]).is_file(), asset

    # Codex expands no variables in a plugin's MCP command and starts the
    # server in the project, so it runs the dsh bundle's script inline.
    (server,) = codex["mcpServers"].values()
    assert server["command"] == "sh" and server["args"][0] == "-c"
    (layer,) = yaml.safe_load(
        (ROOT / "plugins" / "dsh" / "cordis.patch.yml").read_text()
    )
    dsh_script = layer["insert"][0]["config"]["args"][1]
    assert server["args"][1] == dsh_script.replace(
        "start dsh inside one", "open Codex inside one"
    )
    # A first start downloads CodeNib and indexes; Codex waits 30 s by default.
    assert server["startup_timeout_sec"] >= 120


def test_skills_describe_when_to_use_them_and_side_effects_need_the_user():
    skills = {
        path.parent.name: _frontmatter(path)
        for path in PLUGIN.glob("skills/*/SKILL.md")
    }

    assert set(skills) == {"explain", "impact", "setup", "thread", "wiki"}
    for name, front in skills.items():
        # The directory already names the skill; a different name would rename it.
        assert front["name"] == name
        assert len(front["description"]) > 40, name
    # Installing software or starting servers happens only when asked.
    assert skills["setup"].get("disable-model-invocation") is True
    assert skills["wiki"].get("disable-model-invocation") is True
    assert "disable-model-invocation" not in skills["explain"]
    # Reading a thread changes nothing, so the agent may do it unasked.
    assert "disable-model-invocation" not in skills["thread"]


def test_each_plugin_directory_carries_the_repository_license():
    # A plugin is installed as a copy of its directory, without the root.
    for plugin in (PLUGIN, ROOT / "plugins" / "dsh"):
        assert (plugin / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()


def _subcommands(parser) -> dict:
    for action in parser._actions:
        if action.__class__.__name__ == "_SubParsersAction":
            return {name: _subcommands(sub) for name, sub in action.choices.items()}
    return {}


def test_every_codenib_command_the_plugin_mentions_exists():
    tree = _subcommands(cli.build_parser())
    texts = [
        path.read_text() for path in PLUGIN.rglob("*") if path.suffix in {".md", ".sh"}
    ]
    mentioned = set()
    for text in texts:
        mentioned.update(
            re.findall(r"codenib ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?", text)
        )
    assert mentioned
    for command, sub in mentioned:
        if command == "pages" and "pages" not in tree:
            continue  # The Wiki skill checks for `codenib pages` before using it.
        assert command in tree, command
        if tree[command] and sub:
            assert sub in tree[command], f"codenib {command} {sub}"


def _fake_tool(directory: Path, name: str, log: Path, current: bool = True) -> None:
    """A stand-in CLI that logs its calls; ``current`` decides what its help lists."""
    option = "--defer-graph" if current else "--tool-surface"
    script = directory / name
    script.write_text(
        "#!/usr/bin/env bash\n"
        f'if [[ "$*" == *"mcp --help" ]]; then echo "usage: [{option}]"; exit 0; fi\n'
        f'echo "{name} $*" >> {shlex.quote(str(log))}\n'
        'echo "chatter that must not reach the protocol stream"\n'
    )
    script.chmod(0o755)


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _run(
    project: Path | str, tools: Path, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(tools)}
    return subprocess.run(
        [str(LAUNCHER), str(project)],
        env=env,
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def test_launcher_indexes_then_serves_the_checkout_root(checkout, tmp_path):
    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    _fake_tool(tools, "codenib", log)

    result = _run(checkout / "pkg", tools)

    assert result.returncode == 0, result.stderr
    root = os.path.realpath(checkout)
    assert log.read_text().splitlines() == [
        f"codenib index {root} --preset fast",
        f"codenib mcp {root} --defer-graph --tool-surface explore",
    ]
    # Index output goes to stderr; only the server may write to stdout.
    assert result.stdout.count("chatter") == 1
    assert "chatter" in result.stderr


def test_launcher_falls_back_to_uvx(checkout, tmp_path):
    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    _fake_tool(tools, "uvx", log)

    assert _run(checkout, tools).returncode == 0
    assert (
        log.read_text()
        .splitlines()[0]
        .startswith("uvx --quiet --from codenib[graph,mcp]>=0.2.5 codenib index ")
    )


def test_launcher_passes_over_a_codenib_too_old_to_serve_it(checkout, tmp_path):
    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    _fake_tool(tools, "codenib", log, current=False)

    stuck = _run(checkout, tools)
    assert stuck.returncode == 1 and "older than 0.2.5" in stuck.stderr
    assert not log.exists()

    _fake_tool(tools, "uvx", log)
    assert _run(checkout, tools).returncode == 0
    assert all(line.startswith("uvx ") for line in log.read_text().splitlines())


def test_launcher_explains_what_is_missing(checkout, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    missing = _run(checkout, empty)
    assert missing.returncode == 1 and "/codenib:setup" in missing.stderr

    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    _fake_tool(tools, "codenib", log)
    outside = _run(tmp_path / "empty", tools)
    assert outside.returncode == 1 and "not inside one" in outside.stderr
    assert not log.exists()


def test_launcher_uses_the_working_directory_without_a_project(checkout, tmp_path):
    # A host that leaves the variable unexpanded passes its literal text.
    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    _fake_tool(tools, "codenib", log)

    result = _run("${CLAUDE_PROJECT_DIR}", tools, cwd=checkout / "pkg")

    assert result.returncode == 0, result.stderr
    root = os.path.realpath(checkout)
    assert log.read_text().splitlines()[0] == f"codenib index {root} --preset fast"


def test_the_documented_codex_install_fetches_only_the_plugin():
    # Without --sparse, Codex clones the whole repository (about a minute).
    command = (
        "codex plugin marketplace add sysevol-ai/CodeNib"
        " --sparse .claude-plugin --sparse plugins/codenib"
    )
    for page in ("README.md", "docs/codegraph.md", "plugins/codenib/README.md"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert command in text, page
        assert "codex plugin add codenib@codenib" in text, page


def test_the_documented_grok_install_uses_a_command_grok_has():
    # Grok Build has no --plugin-dir option; `grok plugin install` takes
    # a GitHub shorthand with a #subdir.
    for page in ("docs/codegraph.md", "plugins/codenib/README.md"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert "--plugin-dir" not in text, page
        assert 'grok plugin install "sysevol-ai/CodeNib#plugins/codenib"' in text, page


WORK_HOOK = PLUGIN / "scripts" / "work-hook.sh"


def _hook_commands(event_map: dict) -> dict:
    found = {}
    for event, groups in event_map.items():
        for group in groups:
            for handler in group["hooks"]:
                assert handler["type"] == "command"
                assert 0 < handler["timeout"] <= 60
                found[event] = (group.get("matcher", ""), handler["command"])
    return found


def test_claude_code_hooks_hand_each_event_to_the_work_hook():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    commands = _hook_commands(manifest["hooks"])
    script = "${CLAUDE_PLUGIN_ROOT}/scripts/work-hook.sh"
    assert commands == {
        "SessionStart": ("", f"{script} session-start claude"),
        "UserPromptSubmit": ("", f"{script} prompt claude"),
        "PreToolUse": ("Edit|Write|MultiEdit", f"{script} pre-edit claude"),
        # Agents edit with shell commands as often as with edit tools; reads and
        # searches are where repository memory about the opened code is handed over.
        "PostToolUse": (
            "Bash|Edit|Write|MultiEdit|NotebookEdit|Read|Grep|Glob",
            f"{script} post-tool claude",
        ),
        "Stop": ("", f"{script} stop claude"),
        # A session that ends is read for doc updates at once.
        "SessionEnd": ("", f"{script} session-end claude"),
    }
    assert WORK_HOOK.stat().st_mode & stat.S_IXUSR
    assert subprocess.run(["bash", "-n", str(WORK_HOOK)]).returncode == 0
    # A hooks/hooks.json would be loaded by both hosts; each has its own file.
    assert not (PLUGIN / "hooks" / "hooks.json").exists()


def test_codex_hooks_use_its_patch_tool_and_plugin_root():
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text())
    assert manifest["hooks"] == "./hooks/codex-hooks.json"
    data = json.loads((PLUGIN / "hooks" / "codex-hooks.json").read_text())
    commands = _hook_commands(data["hooks"])
    script = '"${PLUGIN_ROOT:-$CLAUDE_PLUGIN_ROOT}/scripts/work-hook.sh"'
    assert commands["PreToolUse"] == ("apply_patch", f"{script} pre-edit codex")
    assert commands["PostToolUse"] == ("Bash|apply_patch", f"{script} post-tool codex")
    assert {event: cmd for event, (_, cmd) in commands.items()} == {
        "SessionStart": f"{script} session-start codex",
        "UserPromptSubmit": f"{script} prompt codex",
        "PreToolUse": f"{script} pre-edit codex",
        "PostToolUse": f"{script} post-tool codex",
        "Stop": f"{script} stop codex",
    }


def _run_work_hook(tools: Path, stdin: str) -> subprocess.CompletedProcess:
    env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(tools)}
    return subprocess.run(
        [str(WORK_HOOK), "pre-edit", "claude"],
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
    )


def test_work_hook_passes_the_event_and_payload_to_codenib(tmp_path):
    tools, log = tmp_path / "tools", tmp_path / "calls.log"
    tools.mkdir()
    fake = tools / "codenib"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$* $(cat)" >> {shlex.quote(str(log))}\n'
        "echo '{\"hookSpecificOutput\": {}}'\n"
    )
    fake.chmod(0o755)
    result = _run_work_hook(tools, '{"session_id": "s"}')
    assert result.returncode == 0
    assert result.stdout.strip() == '{"hookSpecificOutput": {}}'
    assert (
        log.read_text().strip()
        == 'work hook pre-edit --agent claude {"session_id": "s"}'
    )


def test_work_hook_is_silent_without_a_codenib_that_knows_work(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    old = tools / "codenib"
    old.write_text(
        "#!/usr/bin/env bash\necho \"usage: invalid choice: 'work'\" >&2\nexit 2\n"
    )
    old.chmod(0o755)
    result = _run_work_hook(tools, "{}")
    assert result.returncode == 0 and result.stdout == ""
    old.unlink()
    result = _run_work_hook(tools, "{}")
    assert result.returncode == 0 and result.stdout == ""
