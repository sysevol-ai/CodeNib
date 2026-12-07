import { ChevronRight, ChevronsUpDown, FileText, Github, Inbox, MoreHorizontal, Plus, RotateCw, Search, UserRound } from "lucide-react";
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
import { useAreas } from "@/lib/useAreas";
import { agentName, flattenPages, taskNeed, taskPlace, taskTitle, threadNeeds, type Task } from "@/lib/model";
import { stillWriting, useStore } from "@/lib/store";
import { CheckoutList } from "./Checkouts";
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
        <DropdownMenuItem onSelect={() => backend.showInFinder(repo.path).catch((e) => toast.error(message(e)))}>
          Show in Finder
        </DropdownMenuItem>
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

function RepoTree({ repo }: { repo: RepoView }) {
  const { data, view, go, open, lines, restart, checkouts } = useStore();
  const d = data[repo.path];
  const withWorktree = new Set((checkouts[repo.path] ?? []).map((c) => c.task).filter(Boolean));
  const isHere = "repo" in view && view.repo === repo.path;
  const [expanded, setExpanded] = useState(isHere);
  const tasks = d?.notes?.tasks ?? [];
  const annotations = d?.notes?.annotations ?? [];
  const needs = tasks.filter((t) => taskNeed(t, annotations) === "needs").length;
  const pages = flattenPages(d?.tree?.pages ?? []);
  const { ofPage } = useAreas(repo.path);
  const currentPage = view.kind === "page" && isHere ? view.page : null;
  // Pages keep showing the checkout chosen above them.
  const shownCheckout = isHere && "checkout" in view ? view.checkout : undefined;
  // A task with its own worktree is listed with the checkouts.
  const shownTasks = [...tasks]
    .filter((t) => !withWorktree.has(t.id.toUpperCase()))
    .sort((a, b) => (a.created < b.created ? 1 : -1))
    .slice(0, 6);

  const toggle = (next: boolean) => {
    setExpanded(next);
    if (next) open(repo.path);
  };

  // Where the task's thread is: the page it was asked on, or its file.
  const openTask = (task: Task) => {
    const place = taskPlace(task, annotations);
    return place.kind === "file"
      ? go({ kind: "files", repo: repo.path, page: "", file: place.file })
      : go({ kind: "page", repo: repo.path, page: place.page });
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
            {repo.status === "ready" && <CheckoutList repo={repo} />}
            {repo.status === "ready" && (d?.tree?.docs?.length || pages.length) ? (
              <li className="co-head">
                <span>Wiki</span>
              </li>
            ) : null}
            {stillWriting(d?.progress) && (
              <li className="sb-note" aria-live="polite">
                {agentName(repo.writer)} is writing pages · {d!.progress!.written.length} of {d!.progress!.pages.length}
              </li>
            )}
            {(d?.tree?.docs ?? []).filter((doc) => !doc.area || !pages.some((p) => p.id === doc.area)).map((doc) => (
              <SidebarMenuSubItem key={doc.id}>
                <SidebarMenuSubButton
                  isActive={currentPage === doc.id}
                  onClick={() => go({ kind: "page", repo: repo.path, page: doc.id, checkout: shownCheckout })}
                >
                  <FileText />
                  <span>{doc.path === "README.md" ? "README" : doc.title}</span>
                </SidebarMenuSubButton>
              </SidebarMenuSubItem>
            ))}
            {pages.flatMap((p) => [
              <SidebarMenuSubItem key={p.id}>
                <SidebarMenuSubButton
                  isActive={currentPage === p.id}
                  onClick={() => go({ kind: "page", repo: repo.path, page: p.id, checkout: shownCheckout })}
                  style={{ paddingLeft: 8 + p.depth * 14 }}
                  data-unwritten={
                    stillWriting(d?.progress) && !d!.progress!.written.includes(p.id) ? "yes" : undefined
                  }
                  title={
                    stillWriting(d?.progress) && !d!.progress!.written.includes(p.id)
                      ? `Not written yet; ${agentName(repo.writer)} writes it when you open it`
                      : undefined
                  }
                >
                  <span className="sb-page-pad" aria-hidden="true">
                    <span className="area-mark" style={{ background: ofPage(p.id) }} />
                  </span>
                  <span>{p.title}</span>
                </SidebarMenuSubButton>
              </SidebarMenuSubItem>,
              ...(d?.tree?.docs ?? [])
                .filter((doc) => doc.area === p.id)
                .map((doc) => (
                  <SidebarMenuSubItem key={doc.id}>
                    <SidebarMenuSubButton
                      isActive={currentPage === doc.id}
                      onClick={() => go({ kind: "page", repo: repo.path, page: doc.id, checkout: shownCheckout })}
                      style={{ paddingLeft: 22 + p.depth * 14 }}
                      title={`A repository doc about ${p.title}: ${doc.path}`}
                    >
                      <FileText />
                      <span>{doc.title}</span>
                    </SidebarMenuSubButton>
                  </SidebarMenuSubItem>
                )),
            ])}
            {shownTasks.map((task) => (
              <SidebarMenuSubItem key={task.id}>
                <SidebarMenuSubButton
                  onClick={() =>
                    task.status === "needs_review"
                      ? go({ kind: "review", repo: repo.path, task: task.id })
                      : openTask(task)
                  }
                  isActive={view.kind === "review" && view.task === task.id}
                >
                  <StatusMark status={taskNeed(task, annotations)} />
                  <span>{taskTitle(task, annotations)}</span>
                </SidebarMenuSubButton>
              </SidebarMenuSubItem>
            ))}
          </SidebarMenuSub>
        </CollapsibleContent>
      </SidebarMenuItem>
    </Collapsible>
  );
}

export function AppSidebar() {
  const { repos, data, view, go, chooseFolder, openFromGitHub, setPalette, setup, agents, github, taskAgent, setAccountsOpen } =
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
    <Sidebar collapsible="none" className="app-sidebar">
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
            <DropdownMenuItem onSelect={() => openFromGitHub()}>Open from GitHub…</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => void chooseFolder()}>Add a folder…</DropdownMenuItem>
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
              <SidebarMenuButton onClick={() => openFromGitHub()} className="sb-quiet">
                <Github />
                <span>Open from GitHub</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
            <SidebarMenuItem>
              <SidebarMenuButton onClick={() => void chooseFolder()} className="sb-quiet">
                <Plus />
                <span>Add a folder</span>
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
