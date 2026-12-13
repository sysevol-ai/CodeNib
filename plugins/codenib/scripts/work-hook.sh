#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
#
# Hand one lifecycle event of the agent to `codenib work hook`, which tells the
# agent what agents in other worktrees of this repository are changing. It
# prints nothing unless there is something to say, and it never fails the
# agent's turn: a missing or older CodeNib just means no message.
#
# Usage: work-hook.sh EVENT [AGENT]   EVENT is session-start, prompt, pre-edit,
# post-tool, stop or session-end; AGENT is claude or codex (auto-detected when
# omitted).
# The event's JSON arrives on stdin.
set -u

event="${1:-}"
agent="${2:-auto}"
[[ -n "$event" ]] || exit 0

payload="$(cat)"

run() {
  printf '%s' "$payload" | "$@" work hook "$event" --agent "$agent" 2>/dev/null
}

# CodeNib before 0.2.8 has no `work` command: its usage error goes to stderr,
# nothing reaches stdout, and uvx gets a turn.
if command -v codenib >/dev/null 2>&1 && run codenib; then
  exit 0
fi
if command -v uvx >/dev/null 2>&1; then
  run uvx --quiet --from "codenib[graph,mcp]>=0.2.8" codenib || true
fi
exit 0
