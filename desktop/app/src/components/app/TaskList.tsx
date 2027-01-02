import { ChevronsUpDown, FolderGit2, GitBranch, Server } from "lucide-react";
import { useMemo } from "react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import type { CheckoutView } from "@/lib/backend";
import { ago, recentThreads, taskInput, type Annotation, type Need, type RecentThread, type Task } from "@/lib/model";
import { useStore } from "@/lib/store";
import { useThreadMarks } from "@/lib/threadMarks";
import { cn } from "@/lib/utils";
import { StatusMark } from "./StatusMark";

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

/** A task branch the app names itself, `codenib/task-<id>`, by the end of its
 *  id (the start is the time, the same for tasks of one hour); any other
 *  branch whole. */
function shortBranch(branch: string): string {
  const m = /^codenib\/task-([0-9a-z]+)$/i.exec(branch);
  return m ? `task-${m[1].slice(-6).toLowerCase()}` : branch;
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
    // A record's branch is empty once its worktree is given up, a moment before
    // the list of checkouts says so.
    const branch = task.branch || own?.branch || (task.worktree || own?.path || "").split("/").pop() || "worktree";
    return {
      worktree: true,
      label: shortBranch(branch),
      full: [branch, task.worktree || own?.path].filter(Boolean).join("\n"),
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

/** One task in a list: what it is about, where it is, and the worktree or
 *  branch it works in, as an agent workspace lists its sessions. */
export function TaskRow({ repo, thread }: { repo: string; thread: RecentThread }) {
  const { data, repos, checkouts } = useStore();
  const notes = data[repo]?.notes;
  const place = taskEnv(
    notes?.tasks.find((x) => x.id === thread.id),
    notes?.annotations ?? [],
    checkouts[repo] ?? [],
    repos.find((r) => r.path === repo)?.alias ?? null,
  );
  return (
    <>
      <StatusMark status={thread.need} />
      <span className="tlist-title">{thread.title}</span>
      <span className="tlist-age">{ago(thread.at)}</span>
      <span className="tlist-where" title={place?.full}>
        <span className={cn("tlist-state", `is-${thread.need}`)}>{STATE[thread.need]}</span>
        {place && <TaskWhere place={place} />}
      </span>
    </>
  );
}

/** The worktree or branch a task works in, and its host. */
export function TaskWhere({ place }: { place: TaskEnv }) {
  return (
    <>
      <span className="tlist-env" title={place.full}>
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
  );
}

/** A repository's tasks as every list shows them: working and waiting ones
 *  first, pinned ones before those, and the archived ones left out. */
export function useTasks(repo: string, current: string | null = null): RecentThread[] {
  const { data } = useStore();
  const d = data[repo];
  const [marks] = useThreadMarks(repo);
  const live = useMemo(() => (d?.notes ? recentThreads(d.notes, true) : null), [d?.notes]);
  const shown = (live ?? d?.recent ?? []).filter(
    (t) => t.id === current || !((t.need === "done" || t.need === "failed") && marks.archived.includes(t.id)),
  );
  return [...shown.filter((t) => marks.pinned.includes(t.id)), ...shown.filter((t) => !marks.pinned.includes(t.id))];
}

/** The task beside a file, by name; the name opens the others, so the pane
 *  can change its task with the sidebar closed. */
export function TaskSwitch({
  repo,
  current,
  onPick,
}: {
  repo: string;
  current: string | null;
  onPick: (task: string) => void;
}) {
  const rows = useTasks(repo, current);
  const at = rows.find((t) => t.id === current);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className="ag-title" title={at?.title} disabled={rows.length === 0}>
          {at && at.need !== "done" && <StatusMark status={at.need} />}
          <span>{at?.title ?? "New thread"}</span>
          {rows.length > 0 && <ChevronsUpDown />}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="tlist-menu">
        {rows.map((t) => (
          <DropdownMenuItem
            key={t.id}
            className={cn("tlist-row", current === t.id && "is-current")}
            title={t.title}
            onSelect={() => onPick(t.id)}
          >
            <TaskRow repo={repo} thread={t} />
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
