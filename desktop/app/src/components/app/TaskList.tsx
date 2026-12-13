import { ChevronRight, FolderGit2, GitBranch, Plus, Server, X } from "lucide-react";
import { useMemo, useState } from "react";
import type { CheckoutView } from "@/lib/backend";
import { ago, recentThreads, taskInput, type Annotation, type Need, type RecentThread, type Task } from "@/lib/model";
import { useStore } from "@/lib/store";
import { useThreadMarks } from "@/lib/threadMarks";
import { cn } from "@/lib/utils";
import { IconButton } from "./IconButton";
import { StatusMark } from "./StatusMark";

const FOLDED = "codenib.tasks-folded";

const STATE: Record<Need, string> = {
  working: "Working",
  needs: "Needs you",
  done: "Done",
  failed: "Failed",
};

/** Where a task runs: its own worktree, or a checkout of the repository,
 *  and the host when that is not this Mac. */
export interface TaskEnv {
  worktree: boolean;
  /** The branch, shortened for a row. */
  label: string;
  /** The whole branch and folder, for the row's tooltip. */
  full: string;
  host: string | null;
}

/** A task branch the app names itself, `codenib/task-<id>`, by the start of
 *  its id; any other branch whole. */
function shortBranch(branch: string): string {
  const m = /^codenib\/task-([0-9a-z]+)$/i.exec(branch);
  return m ? `task-${m[1].slice(0, 6).toLowerCase()}` : branch;
}

export function taskEnv(
  task: Task | undefined,
  annotations: Annotation[],
  checkouts: CheckoutView[],
  repoAlias: string | null,
): TaskEnv | null {
  if (!task) return null;
  const own = checkouts.find((c) => c.task === task.id.toUpperCase());
  if (task.worktree || own) {
    const branch = task.branch ?? own?.branch ?? (task.worktree ?? own?.path ?? "").split("/").pop() ?? "worktree";
    return {
      worktree: true,
      label: shortBranch(branch),
      full: [branch, task.worktree ?? own?.path].filter(Boolean).join("\n"),
      host: own?.alias ?? repoAlias,
    };
  }
  // A question runs in the checkout it was asked from.
  const at = taskInput(task, annotations)?.on.at;
  const there = (at && checkouts.find((c) => c.key === at)) || checkouts.find((c) => c.kind === "source");
  const branch = there?.branch ?? (there ? `detached ${there.head.slice(0, 7)}` : "checkout");
  return {
    worktree: false,
    label: shortBranch(branch),
    full: [branch, there?.path].filter(Boolean).join("\n"),
    host: there?.alias ?? repoAlias,
  };
}

/** The repository's conversations at the top of the task pane, one row each,
 *  as an agent workspace lists its sessions: what it is about, where it is,
 *  and the worktree or branch it works in. */
export function TaskList({
  repo,
  current,
  onPick,
  onNew,
  onClose,
}: {
  repo: string;
  current: string | null;
  onPick: (task: string) => void;
  onNew: () => void;
  onClose: () => void;
}) {
  const { data, repos, checkouts } = useStore();
  const d = data[repo];
  const entry = repos.find((r) => r.path === repo);
  const [marks] = useThreadMarks(repo);
  const [folded, setFolded] = useState(() => localStorage.getItem(FOLDED) === "yes");
  const fold = (next: boolean) => {
    setFolded(next);
    localStorage.setItem(FOLDED, next ? "yes" : "no");
  };
  const live = useMemo(() => (d?.notes ? recentThreads(d.notes) : null), [d?.notes]);
  const all: RecentThread[] = live ?? d?.recent ?? [];
  // Archived threads that ended stay in the Inbox only; pinned ones lead.
  const shown = all.filter(
    (t) => t.id === current || !((t.need === "done" || t.need === "failed") && marks.archived.includes(t.id)),
  );
  const rows = [...shown.filter((t) => marks.pinned.includes(t.id)), ...shown.filter((t) => !marks.pinned.includes(t.id))];
  const tasks = d?.notes?.tasks ?? [];
  const annotations = d?.notes?.annotations ?? [];
  const list = checkouts[repo] ?? [];
  const working = rows.filter((t) => t.need === "working").length;

  return (
    <section className="tlist" data-folded={folded ? "yes" : "no"} aria-label="Tasks">
      <header className="tlist-head">
        <button type="button" className="tlist-fold" aria-expanded={!folded} onClick={() => fold(!folded)}>
          <ChevronRight className="tlist-chev" data-open={folded ? "no" : "yes"} />
          <span className="tlist-repo">{entry?.name ?? "Tasks"}</span>
          {entry?.alias && <span className="tlist-host">{entry.alias}</span>}
          <span className="tlist-count">
            {working > 0 ? `${working} working · ` : ""}
            {rows.length}
          </span>
        </button>
        <IconButton label="New conversation" keys="⌘L" onClick={onNew}>
          <Plus />
        </IconButton>
        <IconButton label="Hide the tasks" keys={"⌥⌘\\"} onClick={onClose}>
          <X />
        </IconButton>
      </header>
      {!folded && (
        <ol className="tlist-rows">
          {rows.map((t) => {
            const task = tasks.find((x) => x.id === t.id);
            const place = taskEnv(task, annotations, list, entry?.alias ?? null);
            return (
              <li key={t.id}>
                <button
                  type="button"
                  className={cn("tlist-row", current === t.id && "is-current")}
                  data-stale={live ? undefined : "yes"}
                  aria-current={current === t.id ? "true" : undefined}
                  title={t.title}
                  onClick={() => onPick(t.id)}
                >
                  <StatusMark status={t.need} />
                  <span className="tlist-title">{t.title}</span>
                  <span className="tlist-age">{ago(t.at)}</span>
                  <span className="tlist-where" title={place?.full}>
                    <span className={cn("tlist-state", `is-${t.need}`)}>{STATE[t.need]}</span>
                    {place && (
                      <>
                        <span className="tlist-env">
                          {place.worktree ? <FolderGit2 aria-label="Worktree" /> : <GitBranch aria-label="Branch" />}
                          <span className="tlist-branch">{place.label}</span>
                        </span>
                        {place.host && (
                          <span className="tlist-env tlist-env-host">
                            <Server aria-label="Host" />
                            {place.host}
                          </span>
                        )}
                      </>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
          {live && rows.length === 0 && <li className="tlist-empty">No conversations yet. Ask below to start one.</li>}
        </ol>
      )}
    </section>
  );
}
