import { ChevronRight, ChevronsUpDown, FileDiff, Inbox, MoreHorizontal, Pin, Plus, RotateCw, Search, UserRound } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type UIEvent } from "react";
import { toast } from "sonner";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  ContextMenu,
  ContextMenuCheckboxItem,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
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
import { useAgent } from "@/lib/agent";
import { agentName, ago, holdPlace, placeOf, recentThreads, type HeldPlace, taskNeed, threadNeeds, type RecentThread, type Task } from "@/lib/model";
import { useStore } from "@/lib/store";
import { useUncommitted } from "@/lib/uncommitted";
import { cleanTag, tagsIn, toggleTag, useThreadMarks } from "@/lib/threadMarks";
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

/** How many threads the sidebar lists under a repository before "Show all". */
const THREADS_SHOWN = 8;

/** Name a new tag and put it on a thread. */
function NewTag({ repo, thread, onClose }: { repo: string; thread: RecentThread; onClose: () => void }) {
  const [text, setText] = useState("");
  const tag = cleanTag(text);
  const save = () => {
    if (!tag) return;
    toggleTag(repo, thread.id, tag);
    onClose();
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="add-dialog tag-dialog">
        <DialogHeader>
          <DialogTitle>New tag</DialogTitle>
          <DialogDescription>
            For “{thread.title.slice(0, 60)}”. Tags stay on this Mac; filter by them in the Inbox.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <Input
            autoFocus
            value={text}
            placeholder="e.g. bug, docs, later"
            onChange={(e) => setText(e.target.value)}
            aria-label="Tag"
          />
          <DialogFooter className="tag-foot">
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!tag}>
              {tag ? `Add #${tag}` : "Add"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** A thread that ended: only these leave the list when archived, so nothing
 *  working or waiting for you is ever hidden. */
const ended = (t: RecentThread) => t.need === "done" || t.need === "failed";

/** A repository's threads (its questions and changes) right under it, the
 *  way an agent workspace lists them: working or waiting for you first, then
 *  the latest; each opens its steps, changes and worktree. Before the service
 *  is up, the threads seen last time show, dimmed, so nothing waits on it. */
function RepoThreads({ repo }: { repo: RepoView }) {
  const { data, view, go, startTask } = useStore();
  const d = data[repo.path];
  const [every, setEvery] = useState(false);
  const live = useMemo(() => (d?.notes ? recentThreads(d.notes) : null), [d?.notes]);
  const listed = live ?? d?.recent ?? [];
  const agent = useAgent();
  const inRepo = "repo" in view && view.repo === repo.path;
  // The thread in view: on its own screen or in review, or beside a file
  // opened from it.
  const current = !inRepo
    ? null
    : view.kind === "task" || view.kind === "review"
      ? view.task
      : view.kind !== "start" && agent.open
        ? (agent.talks[repo.path] ?? null)
        : null;
  // Its row keeps the place it had when it was opened, until another is.
  const [held, setHeld] = useState<HeldPlace | null>(null);
  const place = current && current !== held?.id ? placeOf(listed, current) : null;
  if (place) setHeld(place);
  else if (!current && held) setHeld(null);
  const all = holdPlace(listed, held);
  const [marks, change] = useThreadMarks(repo.path);
  const tags = tagsIn(marks);
  const [tagging, setTagging] = useState<RecentThread | null>(null);
  const kept = all.filter((t) => t.id === current || !(ended(t) && marks.archived.includes(t.id)));
  // A fork is a subthread: listed under the thread it came from, as long as
  // that one is listed; otherwise, or once pinned, on its own.
  const keptIds = new Set(kept.map((t) => t.id));
  const isSub = (t: RecentThread) =>
    !!t.parent && t.parent !== t.id && keptIds.has(t.parent) && !marks.pinned.includes(t.id);
  const subs = new Map<string, RecentThread[]>();
  for (const t of kept) if (isSub(t)) subs.set(t.parent!, [...(subs.get(t.parent!) ?? []), t]);
  const top = kept.filter((t) => !isSub(t));
  const pinned = top.filter((t) => marks.pinned.includes(t.id));
  const rest = top.filter((t) => !marks.pinned.includes(t.id));
  const firsts = every ? [...pinned, ...rest] : [...pinned, ...rest.slice(0, Math.max(0, THREADS_SHOWN - pinned.length))];
  // The thread in view stays listed, with the thread it belongs to.
  const rootOf = (id: string): string => {
    const t = kept.find((x) => x.id === id);
    return t && isSub(t) ? rootOf(t.parent!) : id;
  };
  const here = current ? top.find((t) => t.id === rootOf(current)) : undefined;
  if (here && !firsts.includes(here)) firsts.push(here);
  const rows: { t: RecentThread; depth: number }[] = [];
  const add = (t: RecentThread, depth: number) => {
    rows.push({ t, depth });
    if (depth < 3) for (const s of subs.get(t.id) ?? []) add(s, depth + 1);
  };
  for (const t of firsts) add(t, 0);
  const archive = (t: RecentThread) => {
    change((m) => ({ ...m, pinned: m.pinned.filter((x) => x !== t.id), archived: [...m.archived, t.id] }));
    toast("Archived; it stays in the Inbox", {
      action: { label: "Undo", onClick: () => change((m) => ({ ...m, archived: m.archived.filter((x) => x !== t.id) })) },
    });
  };
  // File ▸ Pin Task, Archive Task and Tag Task act on the task in view,
  // as Delta's thread commands do.
  const actOn = useRef({ all, current, marks, change, archive, setTagging });
  actOn.current = { all, current, marks, change, archive, setTagging };
  useEffect(() => {
    const onAction = (e: Event) => {
      const { all, current, marks, change, archive, setTagging } = actOn.current;
      const t = current ? all.find((x) => x.id === current) : undefined;
      if (!t) return;
      const id = (e as CustomEvent<string>).detail;
      if (id === "pin-task") {
        const pinned = marks.pinned.includes(t.id);
        change((m) => ({ ...m, pinned: pinned ? m.pinned.filter((x) => x !== t.id) : [...m.pinned, t.id] }));
        toast(pinned ? "Unpinned" : "Pinned to the top", { id: "pin", duration: 1500 });
      } else if (id === "archive-task") {
        if (ended(t)) archive(t);
        else toast("A task can be archived once it ends", { id: "archive", duration: 2000 });
      } else if (id === "tag-task") setTagging(t);
    };
    window.addEventListener("codenib:task-action", onAction);
    return () => window.removeEventListener("codenib:task-action", onAction);
  }, []);
  return (
    <>
      {live && all.length === 0 && (
        <li className="sb-note">
          <button type="button" className="sb-link" onClick={() => startTask(repo.path)}>
            <Plus /> New task
          </button>
        </li>
      )}
      {rows.map(({ t, depth }) => {
        const isPinned = marks.pinned.includes(t.id);
        return (
          <SidebarMenuSubItem key={t.id}>
            <ContextMenu>
              <ContextMenuTrigger asChild>
                <SidebarMenuSubButton
                  isActive={current === t.id}
                  onClick={() => go({ kind: "task", repo: repo.path, task: t.id })}
                  className="sb-task"
                  data-task={t.id}
                  data-current={current === t.id ? "yes" : undefined}
                  data-repo={repo.path}
                  data-stale={live ? undefined : "yes"}
                  data-pinned={isPinned ? "yes" : undefined}
                  data-depth={depth || undefined}
                  style={depth ? ({ "--depth": depth } as CSSProperties) : undefined}
                  title={live ? t.title : `${t.title} (as last seen)`}
                >
                  <StatusMark status={t.need} />
                  <span className="sb-task-name">{t.title}</span>
                  {(marks.tags[t.id] ?? []).slice(0, 1).map((tag) => (
                    <span key={tag} className="sb-tag" title={(marks.tags[t.id] ?? []).map((x) => `#${x}`).join(" ")}>
                      #{tag}
                      {(marks.tags[t.id] ?? []).length > 1 && ` +${(marks.tags[t.id] ?? []).length - 1}`}
                    </span>
                  ))}
                  {isPinned && <Pin className="sb-pin" aria-label="Pinned" />}
                  <span className="sb-task-age">{ago(t.at)}</span>
                </SidebarMenuSubButton>
              </ContextMenuTrigger>
              <ContextMenuContent>
                <ContextMenuItem
                  onSelect={() =>
                    change((m) => ({
                      ...m,
                      pinned: isPinned ? m.pinned.filter((x) => x !== t.id) : [...m.pinned, t.id],
                    }))
                  }
                >
                  {isPinned ? "Unpin" : "Pin to top"}
                </ContextMenuItem>
                <ContextMenuItem disabled={!ended(t)} onSelect={() => archive(t)}>
                  {ended(t) ? "Archive" : "Archive once it ends"}
                </ContextMenuItem>
                <ContextMenuSeparator />
                <ContextMenuSub>
                  <ContextMenuSubTrigger>Tags</ContextMenuSubTrigger>
                  <ContextMenuSubContent>
                    {tags.map((tag) => (
                      <ContextMenuCheckboxItem
                        key={tag}
                        checked={(marks.tags[t.id] ?? []).includes(tag)}
                        onSelect={(e) => e.preventDefault()}
                        onCheckedChange={() => toggleTag(repo.path, t.id, tag)}
                      >
                        #{tag}
                      </ContextMenuCheckboxItem>
                    ))}
                    {tags.length > 0 && <ContextMenuSeparator />}
                    <ContextMenuItem onSelect={() => setTagging(t)}>New tag…</ContextMenuItem>
                  </ContextMenuSubContent>
                </ContextMenuSub>
              </ContextMenuContent>
            </ContextMenu>
          </SidebarMenuSubItem>
        );
      })}
      {tagging && <NewTag repo={repo.path} thread={tagging} onClose={() => setTagging(null)} />}
      {live && top.length > THREADS_SHOWN && (
        <li className="sb-note">
          <button type="button" className="sb-link" onClick={() => setEvery((x) => !x)} aria-expanded={every}>
            {every ? "Show fewer" : `Show all ${top.length}`}
          </button>
        </li>
      )}
    </>
  );
}

/** "3 uncommitted": the person's own edits in the checkout, shown when
 *  there are any, opening them as a diff. */
function RepoUncommitted({ repo }: { repo: RepoView }) {
  const { view, go } = useStore();
  const u = useUncommitted(repo.path);
  const n = u?.files.length ?? 0;
  if (repo.status !== "ready" || n === 0) return null;
  return (
    <SidebarMenuSubItem>
      <SidebarMenuSubButton
        isActive={view.kind === "uncommitted" && view.repo === repo.path}
        onClick={() => go({ kind: "uncommitted", repo: repo.path })}
        className="sb-task sb-unc"
        title={u?.files.map((f) => f.path).join("\n")}
      >
        <FileDiff className="sb-unc-icon" />
        <span className="sb-task-name">{n} uncommitted</span>
        {u?.branch && <span className="sb-task-age">{u.branch}</span>}
      </SidebarMenuSubButton>
    </SidebarMenuSubItem>
  );
}

/** The docs and files of a repository's checkouts, folded under one row so its
 *  threads lead. The row opens by itself while a file or a page is read with
 *  no task beside it; opened or folded by hand, it stays that way. */
function RepoWiki({ repo }: { repo: RepoView }) {
  const { data, view } = useStore();
  const d = data[repo.path];
  const agent = useAgent();
  const reading = (view.kind === "page" || view.kind === "files") && view.repo === repo.path;
  const alone = !agent.open || !agent.talks[repo.path];
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? (reading && alone);
  const hasTree = (repo.status === "ready" || d?.snapshot) && d?.tree;
  if (repo.status !== "ready" && !hasTree) return null;
  return (
    <>
      <li className="co-head sb-fold">
        <button type="button" className="sb-fold-btn" aria-expanded={open} onClick={() => setChosen(!open)}>
          <ChevronRight className="sb-chev" data-open={open ? "yes" : "no"} />
          <span>Docs and files</span>
        </button>
      </li>
      {open && repo.status === "ready" && <CheckoutList repo={repo} />}
      {open && hasTree && <RepoFiles repo={repo} />}
    </>
  );
}

function RepoTree({ repo }: { repo: RepoView }) {
  const { data, view, go, open, lines, restart, startTask } = useStore();
  const d = data[repo.path];
  const isHere = "repo" in view && view.repo === repo.path;
  // Open when it has threads to show, as an agent workspace lists every
  // project's threads; opening it does not start its service.
  const [expanded, setExpanded] = useState(isHere || !!d?.recent?.length || !!d?.notes?.tasks.length);
  const tasks = d?.notes?.tasks ?? [];
  // A task just started shows in the list, also in a repository that had none.
  const count = useRef(tasks.length);
  useEffect(() => {
    if (isHere && tasks.length > count.current) setExpanded(true);
    count.current = tasks.length;
  }, [isHere, tasks.length]);
  const annotations = d?.notes?.annotations ?? [];
  const needs = tasks.filter((t) => taskNeed(t, annotations) === "needs").length;
  // Its name goes to the repository, where a task starts, and opens its list;
  // named again there, or by the arrow, the list folds.
  const toggle = (next: boolean) => {
    if (isHere) return setExpanded(next);
    setExpanded(true);
    open(repo.path);
    go({ kind: "start", repo: repo.path });
  };

  return (
    <Collapsible open={expanded} onOpenChange={toggle} asChild>
      <SidebarMenuItem>
        <CollapsibleTrigger asChild>
          <SidebarMenuButton className="sb-repo" isActive={isHere && (!expanded || view.kind === "start")}>
            <ChevronRight
              className="sb-chev"
              data-open={expanded ? "yes" : "no"}
              onClick={(e) => {
                // Radix toggles on the row's click unless it is prevented.
                e.preventDefault();
                e.stopPropagation();
                setExpanded(!expanded);
              }}
            />
            <span className="sb-repo-name">{repo.name}</span>
            {repo.alias && <span className="co-host">{repo.alias}</span>}
            <span className="sb-right">{repoMark(repo, tasks, needs)}</span>
          </SidebarMenuButton>
        </CollapsibleTrigger>
        <SidebarMenuAction
          showOnHover
          className="sb-new"
          title="New task (⌘N)"
          aria-label={`New task in ${repo.name}`}
          onClick={() => startTask(repo.path)}
        >
          <Plus />
        </SidebarMenuAction>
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
            <RepoThreads repo={repo} />
            <RepoUncommitted repo={repo} />
            <RepoWiki repo={repo} />
          </SidebarMenuSub>
        </CollapsibleContent>
      </SidebarMenuItem>
    </Collapsible>
  );
}

/** The sidebar's scrollbar shows only while it scrolls, then hides again. */
const scrollTimers = new WeakMap<HTMLElement, number>();
function showScrollbar(e: UIEvent<HTMLElement>) {
  const el = e.currentTarget;
  el.dataset.scrolling = "yes";
  window.clearTimeout(scrollTimers.get(el));
  scrollTimers.set(
    el,
    window.setTimeout(() => {
      delete el.dataset.scrolling;
    }, 900),
  );
}

export function AppSidebar() {
  const { repos, data, view, go, openAdd, setPalette, setup, agents, github, taskAgent, setAccountsOpen } =
    useStore();
  const needs = repos.reduce((sum, repo) => {
    const d = data[repo.path];
    const annotations = d?.notes?.annotations ?? [];
    const proposals =
      (d?.revisions ?? []).filter((r) => r.status === "needs_review").length +
      (d?.docUpdates?.proposals ?? []).filter((p) => p.status === "needs_review").length;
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
      ? agentName(taskAgent)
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

      <SidebarContent className="sb-content" onScroll={showScrollbar}>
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
            <div
              className="sb-service-sub is-line"
              title={`${running} of ${repos.length} repositories open. ${agentLine}${ready ? " signed in" : ""}${github?.signed_in ? `, GitHub ${github.login}` : ""}`}
            >
              <span className="sb-dot" data-ok={ready ? "yes" : "no"} />
              {agentLine}
              {github?.signed_in ? ` · ${github.login}` : ""}
            </div>
            {!setup?.codenib && setup !== null && <div className="sb-service-sub is-failed">CodeNib not found</div>}
          </div>
        </button>
      </SidebarFooter>
    </Sidebar>
  );
}
