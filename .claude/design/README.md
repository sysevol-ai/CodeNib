# Design notes

What each note is for now. A note marked history explains why something was
built or dropped; do not follow it as a plan. When a change ships, replaces or
abandons what a note describes, update its status line in the same change.

| Note | Status | About |
|------|--------|-------|
| [delta-comparison.md](delta-comparison.md) | current | The desktop app beside Zed's Delta: the comparison table and what is still to do |
| [desktop-look.md](desktop-look.md) | current | How the Mac app looks and why: what it took from Delta, Lody and t3code, the decisions of each round, and the sheet a round is scored against |
| [kernel-measurement.md](kernel-measurement.md) | current, one question open | `codenib/tune` and `codenib/lens`: what each measures and how both came to be on main |
| [kernel-instrument.md](kernel-instrument.md) | first cut on a branch, later stages open | Where kernel readings are shown and where they may come from: only from a thread, laid out by what a tuning engineer asks |
| [measuring-service.md](measuring-service.md) | first cut on a branch | A kernel that is measured elsewhere: the record a measuring service sends, and how a thread comes to show it |
| [agents-of-agents.md](agents-of-agents.md) | current | Subagents, Claude Code workflows and Codex's helpers in a thread: what each stream tells and how it is shown |
| [threads-together.md](threads-together.md) | current | Threads that message each other and move between machines |
| [wiki-threads-overlay.md](wiki-threads-overlay.md) | current | GitHub threads on the code a Wiki page explains |
| [deltadb-lessons.md](deltadb-lessons.md) | proposal | Turn fencing and other ideas from DeltaDB |
| [desktop-repo-workbench.md](desktop-repo-workbench.md) | partly replaced | Checkouts, worktrees and SSH hosts in the Mac app |
| [incremental-in-product-plan.md](incremental-in-product-plan.md) | shipped (#332) | Graph patching in the product |
| [incremental-evidence-ui.md](incremental-evidence-ui.md) | shipped in part | Showing patch cost in the Wiki |
| [graph-edge-labels-plan.md](graph-edge-labels-plan.md) | shipped, then left behind | Model-written labels on graph edges |
| [graph-frontend-direction.md](graph-frontend-direction.md) | history | The Wiki's graph view, removed in #1038 |
| [graph-viz-refactor-plan.md](graph-viz-refactor-plan.md) | abandoned | A Cytoscape refactor plan |
| [crew-orchestration.md](crew-orchestration.md) | history | Crew, our own split of a goal between agents, removed on 2026-12-31 |
| [agent-runtime.md](agent-runtime.md) | history | Pre-load versus skills: §0 is the verdict |
| [preload-vs-skill-architecture.md](preload-vs-skill-architecture.md) | history | The architecture that experiment tested |
| [preload-aware-harness.md](preload-aware-harness.md) | history | The adaptive pre-load runtime, now test-only |
