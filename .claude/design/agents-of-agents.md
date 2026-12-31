# Agents that an agent starts

> **Status, 2026-12-31:** current. CodeNib splits no work itself; it shows what
> Claude Code and Codex split. Tried with Claude Code 2.1.358 and Codex 0.180.0
> against a stand-in for the model.

## The rule

A subagent, a workflow and an agent of a workflow are each one line in the
thread. The line opens a page with all that one did, and the sidebar lists it
under the thread. There is no board of its own: work that nobody has to steer
does not get more room than the answer.

## Claude Code

| Way | In the app |
|---|---|
| Subagents (`Agent`, `Task`) | Offered. Their steps come in the main stream with `parent_tool_use_id` |
| Workflow (`Workflow`) | Offered where a thread may edit and run commands on the person's own machine. A version that does not know the tool ignores its name |
| Agent teams ("swarm") | Not possible: they do not work in `claude -p` |

What a workflow needs that a subagent does not:

- **Its agents' steps are not in the stream.** `task_progress` tells the state
  and phase of each agent. What an agent read and ran is in
  `<transcriptDir>/agent-<id>.jsonl`, and the folder is named in the result of
  the call. `workflow.py` reads on from where it was at each notice.
- **An agent may ask for the person's OK before the stream has named it.** Its
  name and phase are then in `agent-<id>.meta.json`.
- **It works beside its agent, which answers first.** The first `result` is not
  the end while `background_tasks_changed` lists a `local_agent` or a
  `local_workflow`. Afterwards Claude Code begins one more turn by itself.
  `Talk` in `live_input.py` keeps the input open for it.
- **`claude -p` stops what still works beside it after ten minutes**, unless
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` says otherwise. CodeNib sets it to the
  thread's own limit.
- **Asking.** In Manual the request shows the script. In Auto, Claude Code's own
  classifier decides; that has not been tried with the real one.

## Codex

Codex starts up to four agents, all in the thread's folder. It has no workflows.

- The two generations tell of them in other items: `subAgentActivity` now,
  `collabAgentToolCall` with older models. Both send a `turn/completed` for each
  agent's own thread, and `codex_live.py` reads both.
- Codex can end its turn while they work. CodeNib used to close it then, which
  stopped them. It now waits, and begins one more turn that asks Codex to take
  up what they did.
- In a question, which runs with `codex exec --ephemeral`, an agent that is
  given the whole history cannot be started ("no rollout found"). Codex goes on
  alone. Only `agents.enabled=false` would take the offer away, and an older
  Codex may refuse that setting, so it is left as it is.

## Not done

- A run with the real models, for either.
- A workflow of dozens of agents on the page: its agents are a plain list under
  each phase.
