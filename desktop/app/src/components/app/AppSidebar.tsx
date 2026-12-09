import { ChevronRight, ChevronsUpDown, Inbox, MoreHorizontal, Plus, RotateCw, Search, UserRound } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Kbd } from "@/components/ui/kbd";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
} from "@/components/ui/sidebar";
import { backend, message, type RepoView } from "@/lib/backend";
import { agentName, ago, taskNeed, taskTitle, threadNeeds, type Task } from "@/lib/model";
import { useStore } from "@/lib/store";
import { CheckoutList } from "./Checkouts";
import { onTreeKey } from "@/lib/treeKeys";
import { RepoFiles } from "./RepoFiles";
import { NibMark } from "./NibMark";
import { StatusMark } from "./StatusMark";

function RepoActions({ repo }: { repo: RepoView }) {
  const { removeRepository, restart } = useStore();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <SidebarMenuAction showOnHover aria-label={`More for ${repo.name}`}>
          <MoreHorizontal />
        </SidebarMenuAction>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="right" align="start">
        {repo.alias ? (
          // A folder on a host is not on this Mac: Finder cannot show it.
          <DropdownMenuItem onSelect={() => backend.openTerminal(repo.path).catch((e) => toast.error(message(e)))}>
            Open in Terminal on {repo.alias}
          </DropdownMenuItem>
        ) : (
          <DropdownMenuItem onSelect={() => backend.showInFinder(repo.path).catch((e) => toast.error(message(e)))}>
            Show in Finder
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onSelect={() => restart(repo.path).catch((e) => toast.error(message(e)))}>
          Restart CodeNib for it
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => removeRepository(repo.path).catch((e) => toast.error(message(e)))}>
          Remove from CodeNib
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The mark beside a repository: failed, working, or how many need you. */
function repoMark(repo: RepoView, tasks: Task[], needs: number) {
  if (repo.status === "failed") return <StatusMark status="failed" />;
  if (repo.status === "starting" || tasks.some((t) => t.status === "queued" || t.status === "running"))
    return <StatusMark status="working" />;
  if (needs > 0)
    return (
      <span className="sb-count" aria-label={`${needs} need you`}>
        <StatusMark status="needs" />
        {needs}
      </span>
    );
  return null;
}

/** How many tasks the sidebar lists under a repository before "All in Inbox". */
const TASKS_SHOWN = 6;

/** A repository's tasks, the way an agent workspace lists its threads: the
 *  ones working or waiting for you first, then the latest; each opens its
 *  steps, changes and worktree in the task view. */
function RepoTasks({ repo }: { repo: RepoView }) {
  const { data, view, go, setNewTask } = useStore();
  const d = data[repo.path];
  const tasks = d?.notes?.tasks ?? [];
  const annotations = d?.notes?.annotations ?? [];
  const order = { working: 0, needs: 1, failed: 2, done: 3 } as const;
  const sorted = tasks
    .filter((t) => t.status !== "rejected")
    .map((t) => ({ t, need: taskNeed(t, annotations) }))
    .sort((a, b) => order[a.need] - order[b.need] || b.t.created.localeCompare(a.t.created));
  const shown = sorted.slice(0, TASKS_SHOWN);
  const current = view.kind === "task" && view.repo === repo.path ? view.task : null;
  return (
    <>
      <li className="co-head">
        <span>Tasks</span>
        <button
          type="button"
          className="co-add"
          title="New task (⌘N)"
          aria-label="New task"
          onClick={() => setNewTask({ repo: repo.path })}
        >
          <Plus />
        </button>
      </li>
      {/* Before the list arrives, say nothing rather than "none". */}
      {shown.length === 0 && d?.notes && (
        <li className="sb-note">
          <button type="button" className="sb-link" onClick={() => setNewTask({ repo: repo.path })}>
            Start one
          </button>
        </li>
      )}
      {shown.map(({ t, need }) => (
        <SidebarMenuSubItem key={t.id}>
          <SidebarMenuSubButton
            isActive={current === t.id}
            onClick={() => go({ kind: "task", repo: repo.path, task: t.id })}
            className="sb-task"
            title={taskTitle(t, annotations)}
          >
            <StatusMark status={need} />
            <span className="sb-task-name">{taskTitle(t, annotations)}</span>
            <span className="sb-task-age">{ago(t.started || t.created)}</span>
          </SidebarMenuSubButton>
        </SidebarMenuSubItem>
      ))}
      {sorted.length > TASKS_SHOWN && (
        <li className="sb-note">
          <button type="button" className="sb-link" onClick={() => go({ kind: "inbox" })}>
            All {sorted.length} in Inbox
          </button>
        </li>
      )}
    </>
  );
}

function RepoTree({ repo }: { repo: RepoView }) {
  const { data, view, open, lines, restart } = useStore();
  const d = data[repo.path];
  const isHere = "repo" in view && view.repo === repo.path;
  const [expanded, setExpanded] = useState(isHere);
  const tasks = d?.notes?.tasks ?? [];
  const annotations = d?.notes?.annotations ?? [];
  const needs = tasks.filter((t) => taskNeed(t, annotations) === "needs").length;
  const toggle = (next: boolean) => {
    setExpanded(next);
    if (next) open(repo.path);
  };

  return (
    <Collapsible open={expanded} onOpenChange={toggle} asChild>
      <SidebarMenuItem>
        <CollapsibleTrigger asChild>
          <SidebarMenuButton className="sb-repo" isActive={isHere && !expanded}>
            <ChevronRight className="sb-chev" data-open={expanded ? "yes" : "no"} />
            <span className="sb-repo-name">{repo.name}</span>
            {repo.alias && <span className="co-host">{repo.alias}</span>}
            <span className="sb-right">{repoMark(repo, tasks, needs)}</span>
          </SidebarMenuButton>
        </CollapsibleTrigger>
        <RepoActions repo={repo} />
        <CollapsibleContent>
          <SidebarMenuSub className="sb-sub">
            {repo.status === "starting" && (
              <li className="sb-note" aria-live="polite">
                Opening… <span className="sb-note-line">{(lines[repo.path] ?? []).slice(-1)[0] ?? repo.line}</span>
              </li>
            )}
            {repo.status === "failed" && (
              <li className="sb-note is-failed">
                <span>{repo.error || "CodeNib stopped"}</span>
                <button type="button" className="sb-link" onClick={() => restart(repo.path)}>
                  <RotateCw />
                  Try again
                </button>
              </li>
            )}
            {repo.status === "stopped" && !d?.tree && (
              <li className="sb-note">
                <button type="button" className="sb-link" onClick={() => open(repo.path)}>
                  Open
                </button>
              </li>
            )}
            {d?.error && <li className="sb-note is-failed">{d.error}</li>}
            {repo.status === "ready" && <RepoTasks repo={repo} />}
            {repo.status === "ready" && <CheckoutList repo={repo} />}
            {(repo.status === "ready" || d?.snapshot) && d?.tree && <RepoFiles repo={repo} />}
          </SidebarMenuSub>
        </CollapsibleContent>
      </SidebarMenuItem>
    </Collapsible>
  );
}

export function AppSidebar() {
  const { repos, data, view, go, openAdd, setPalette, setup, agents, github, taskAgent, setAccountsOpen } =
    useStore();
  const needs = repos.reduce((sum, repo) => {
    const d = data[repo.path];
    const annotations = d?.notes?.annotations ?? [];
    const proposals = (d?.revisions ?? []).filter((r) => r.status === "needs_review").length;
    return (
      sum +
      proposals +
      threadNeeds(d?.threads) +
      (d?.notes?.tasks ?? []).filter((t) => taskNeed(t, annotations) === "needs").length
    );
  }, 0);
  const running = repos.filter((r) => r.status === "ready").length;
  const agent = agents?.find((a) => a.id === taskAgent);
  const agentLine = !agents
    ? "Checking your agents…"
    : agent?.installed && agent.signed_in
      ? `${agentName(taskAgent)} signed in`
      : agents.some((a) => a.installed && a.signed_in)
        ? `${agentName(taskAgent)} not ready`
        : "No agent signed in";
  const ready = !!(agent?.installed && agent.signed_in);

  return (
    <Sidebar collapsible="none" className="app-sidebar" onKeyDown={onTreeKey}>
      <SidebarHeader className="sb-head">
        <div className="titlebar-room" data-tauri-drag-region />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="sb-brand">
              <NibMark size={16} />
              <span>CodeNib</span>
              <ChevronsUpDown className="sb-brand-chev" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-56">
            <DropdownMenuItem onSelect={() => openAdd()}>Add a repository…</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => setAccountsOpen(true)}>Accounts…</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem disabled>{setup?.version ?? "CodeNib"}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton onClick={() => setPalette({ open: true })}>
              <Search />
              <span>Search</span>
              <span className="sb-keys">
                <Kbd>⌘</Kbd>
                <Kbd>K</Kbd>
              </span>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <SidebarMenuButton onClick={() => go({ kind: "inbox" })} isActive={view.kind === "inbox"}>
              <Inbox />
              <span>Inbox</span>
              {needs > 0 && (
                <span className="sb-count" aria-label={`${needs} need you`}>
                  <StatusMark status="needs" />
                  {needs}
                </span>
              )}
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent className="sb-content">
        <SidebarGroup>
          <SidebarGroupLabel className="sb-label">Repositories</SidebarGroupLabel>
          <SidebarMenu>
            {repos.map((repo) => (
              <RepoTree key={repo.path} repo={repo} />
            ))}
            <SidebarMenuItem>
              <SidebarMenuButton onClick={() => openAdd()} className="sb-quiet">
                <Plus />
                <span>Add a repository</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarGroup>
      </SidebarContent>

      <SidebarFooter className="sb-foot">
        <button
          type="button"
          className="sb-service"
          onClick={() => setAccountsOpen(true)}
          aria-label="Accounts"
          title="Accounts (⌘,)"
        >
          <UserRound className="sb-service-icon" />
          <div>
            <div className="sb-service-line">
              {repos.length === 0 ? "No repositories yet" : `${running} of ${repos.length} open`}
            </div>
            <div className="sb-service-sub">
              <span className="sb-dot" data-ok={ready ? "yes" : "no"} />
              {agentLine}
              {github?.signed_in ? ` · GitHub ${github.login}` : ""}
            </div>
            {!setup?.codenib && setup !== null && <div className="sb-service-sub is-failed">CodeNib not found</div>}
          </div>
        </button>
      </SidebarFooter>
    </Sidebar>
  );
}
