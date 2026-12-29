import {
  ChevronRight,
  ChevronsUpDown,
  FileDiff,
  Inbox,
  MoreHorizontal,
  PenLine,
  Pin,
  Plus,
  RotateCw,
  Search,
  UserRound,
  Waypoints,
  X,
} from "lucide-react";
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
import { ago, holdPlace, placeOf, recentThreads, type HeldPlace, type Need, taskNeed, threadNeeds, type RecentThread, type Subagent, type Task } from "@/lib/model";
import { listedSubagents, subagentNeed } from "@/lib/subagents";
import { THIS_MAC } from "@/lib/machines";
import { forgetPlacing, isGoing, stopPlacing, usePlacing } from "@/lib/placing";
import { comingAt, comingProject, dropThread, type NewThread, ownThread, showThread, threadTitle, useAllNewThreads, useNewThreads } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { useUncommitted } from "@/lib/uncommitted";
import { cleanTag, tagsIn, toggleTag, useThreadMarks } from "@/lib/threadMarks";
import { onTreeKey } from "@/lib/treeKeys";
import { NibMark } from "./NibMark";
import { UpdateRow } from "./UpdateRow";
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

/** The lines from a thread to what hangs under it. */
function Tree({ lines }: { lines: boolean[] }) {
  return lines.map((on, i) => (
    <i
      key={i}
      className="sb-tree"
      data-turn={i === lines.length - 1 ? "yes" : undefined}
      data-on={on ? "yes" : undefined}
      style={{ "--at": i } as CSSProperties}
    />
  ));
}

/** A thread not sent yet; one on its way to a machine that did not take its
 *  project needs the person. */
function UnsentMark({ thread }: { thread: NewThread }) {
  const placing = usePlacing(thread.id);
  if (placing && placing.state !== "going") return <StatusMark status="needs" />;
  return thread.sending || thread.held || placing ? <StatusMark status="working" /> : <PenLine />;
}

function UnsentRow({ repo, thread: t, on }: { repo: string; thread: NewThread; on: boolean }) {
  const { go } = useStore();
  return (
    <SidebarMenuSubItem className="sb-unsent">
      <SidebarMenuSubButton
        isActive={on}
        data-current={on ? "yes" : undefined}
        className="sb-task"
        onClick={() => {
          showThread(repo, t.id);
          go({ kind: "start", repo });
        }}
        title={t.sending ? "Starting" : t.held ? "Sends once the project is open" : t.text.trim() ? "Not sent yet" : "New thread"}
      >
        <UnsentMark thread={t} />
        <span className="sb-task-name">{threadTitle(t)}</span>
        {t.to && <span className="co-host">{t.to.alias || THIS_MAC}</span>}
      </SidebarMenuSubButton>
      {t.text.trim() && !t.sending && (
        <button
          type="button"
          className="sb-unsent-x"
          aria-label="Discard this thread"
          title="Discard; it was not sent"
          onClick={() => {
            if (isGoing(t.id)) stopPlacing(t.id);
            else forgetPlacing(t.id);
            dropThread(repo, t.id);
          }}
        >
          <X />
        </button>
      )}
    </SidebarMenuSubItem>
  );
}

/** Projects that threads not sent yet are about and that are not in CodeNib
 *  so far: sending the thread clones or creates them. */
function ComingProjects() {
  const { view } = useStore();
  const all = useAllNewThreads();
  const shown = new Map<string, { repo: string; thread: NewThread; on: boolean }[]>();
  for (const [repo, { list, on }] of Object.entries(all))
    for (const thread of list) {
      const name = comingProject(thread.to);
      const here = view.kind === "start" && view.repo === repo && thread.id === on;
      if (name && (here || thread.text.trim())) shown.set(name, [...(shown.get(name) ?? []), { repo, thread, on: here }]);
    }
  return [...shown].map(([name, threads]) => (
    <SidebarMenuItem key={name}>
      <SidebarMenuButton className="sb-repo" asChild>
        <div title="Comes when you send the thread">
          <ChevronRight className="sb-chev" data-open="yes" />
          <span className="sb-repo-name">{name}</span>
        </div>
      </SidebarMenuButton>
      <SidebarMenuSub className="sb-sub">
        {threads.map(({ repo, thread, on }) => (
          <UnsentRow key={thread.id} repo={repo} thread={thread} on={on} />
        ))}
      </SidebarMenuSub>
    </SidebarMenuItem>
  ));
}

/** A repository's threads (its questions and changes) right under it, the
 *  way an agent workspace lists them: working or waiting for you first, then
 *  the latest; each opens its steps, changes and worktree. Before the service
 *  is up, the threads seen last time show, dimmed, so nothing waits on it. */
function RepoThreads({ repo }: { repo: RepoView }) {
  const { data, view, go } = useStore();
  const d = data[repo.path];
  const threads = useNewThreads(repo.path);
  const [every, setEvery] = useState(false);
  const live = useMemo(() => (d?.notes ? recentThreads(d.notes) : null), [d?.notes]);
  const listed = live ?? d?.recent ?? [];
  const agent = useAgent();
  const inRepo = "repo" in view && view.repo === repo.path;
  const writing = inRepo && view.kind === "start";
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
  // What the thread's agent handed on stands there too, before its forks.
  const taskOf = (id: string | null) => d?.notes?.tasks.find((x) => x.id === id);
  const opened = inRepo && view.kind === "task" ? view.inside : undefined;
  // One of an earlier run is not listed: then its thread's row stands for it.
  const inside = taskOf(current)?.subagents?.some((s) => s.call === opened) ? opened : undefined;
  // Subthreads stand in the order they were started, as a plan lists them.
  // Folding a thread puts away those that ended, never one still at work,
  // waiting for the person or in view.
  const lively = (t: RecentThread): boolean =>
    !ended(t) || t.id === current || (subs.get(t.id) ?? []).some(lively);
  type Row = { t: RecentThread; tree: boolean[]; under: number; sub?: Subagent; need?: Need };
  const rows: Row[] = [];
  // `tree` says, for each thread above, whether its line runs on past the row.
  const add = (t: RecentThread, tree: boolean[]) => {
    const under = [...(subs.get(t.id) ?? [])].sort((a, b) => a.id.localeCompare(b.id));
    const task = taskOf(t.id);
    const helpers = listedSubagents(task, t.need, t.id === current, t.id === current ? inside : undefined);
    rows.push({ t, tree, under: under.length + helpers.length });
    if (tree.length >= 3) return;
    const isFolded = marks.folded.includes(t.id);
    const shown = isFolded ? under.filter(lively) : under;
    const works = (s: Subagent) => subagentNeed(s, task!) === "working" || s.call === inside;
    const seen = isFolded ? helpers.filter(works) : helpers;
    const calls = new Set(seen.map((s) => s.call));
    const hang = (from: string | undefined, line: boolean[]) => {
      const here = seen.filter((s) => (s.within && calls.has(s.within) ? s.within : undefined) === from);
      here.forEach((s, i) => {
        const more = i < here.length - 1 || (!from && shown.length > 0);
        rows.push({ t, tree: [...line, more], under: 0, sub: s, need: subagentNeed(s, task!) });
        if (line.length < 2) hang(s.call, [...line, more]);
      });
    };
    hang(undefined, tree);
    shown.forEach((s, i) => add(s, [...tree, i < shown.length - 1]));
  };
  for (const t of firsts) add(t, []);
  const fold = (id: string) =>
    change((m) => ({ ...m, folded: m.folded.includes(id) ? m.folded.filter((x) => x !== id) : [...m.folded, id] }));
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
      {threads.list
        // One nothing was typed in is there while it is open.
        .filter((t) => !comingProject(t.to) && (t.text.trim() || (!repo.home && writing && t.id === threads.on)))
        .map((t) => (
          <UnsentRow key={t.id} repo={repo.path} thread={t} on={writing && t.id === threads.on} />
        ))}
      {rows.map(({ t, tree, under, sub, need }) => {
        const depth = tree.length;
        if (sub && need) {
          const isOpen = current === t.id && inside === sub.call;
          return (
            <SidebarMenuSubItem key={`${t.id}/${sub.call}`}>
              <SidebarMenuSubButton
                isActive={isOpen}
                onClick={() => go({ kind: "task", repo: repo.path, task: t.id, inside: sub.call })}
                className="sb-task"
                data-subagent={sub.call}
                data-current={isOpen ? "yes" : undefined}
                data-depth={depth}
                data-ended={need === "working" ? undefined : "yes"}
                style={{ "--depth": depth } as CSSProperties}
                title={`${sub.name}\nSubagent of “${t.title}”`}
              >
                <StatusMark status={need} />
                <Tree lines={tree} />
                <span className="sb-task-name">{sub.name}</span>
                <span className="sb-task-age">{ago(sub.at)}</span>
              </SidebarMenuSubButton>
            </SidebarMenuSubItem>
          );
        }
        const isPinned = marks.pinned.includes(t.id);
        const isFolded = marks.folded.includes(t.id);
        return (
          <SidebarMenuSubItem key={t.id} data-under={under || undefined} data-open={under && !isFolded ? "yes" : undefined}>
            <ContextMenu>
              <ContextMenuTrigger asChild>
                <SidebarMenuSubButton
                  isActive={current === t.id && !inside}
                  onClick={() => go({ kind: "task", repo: repo.path, task: t.id })}
                  className="sb-task"
                  data-task={t.id}
                  data-current={current === t.id && !inside ? "yes" : undefined}
                  data-inside={current === t.id && inside ? "yes" : undefined}
                  data-repo={repo.path}
                  data-stale={live ? undefined : "yes"}
                  data-pinned={isPinned ? "yes" : undefined}
                  data-depth={depth || undefined}
                  data-ended={depth && ended(t) ? "yes" : undefined}
                  style={depth ? ({ "--depth": depth } as CSSProperties) : undefined}
                  title={live ? t.title : `${t.title} (as last seen)`}
                >
                  <StatusMark status={t.need} />
                  <Tree lines={tree} />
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
            {under > 0 && (
              <button
                type="button"
                className="sb-fold"
                aria-expanded={!isFolded}
                aria-label={`${isFolded ? "Show" : "Fold away"} what is finished under this thread`}
                title={`${under} under this thread`}
                onClick={() => fold(t.id)}
              >
                {under}
                <ChevronRight />
              </button>
            )}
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

/** Where the person tells CodeNib itself what to do; its conversations stand
 *  below it, as threads do below their project. */
function AskCodeNib() {
  const { repos, view, askCodeNib, startTask } = useStore();
  const home = repos.find((r) => r.home);
  const here = !!home && "repo" in view && view.repo === home.path;
  return (
    <SidebarMenuItem>
      <SidebarMenuButton isActive={here && view.kind === "start"} data-current={here && view.kind === "start" ? "yes" : undefined} onClick={() => (home && here ? startTask(home.path) : void askCodeNib())} title="Have CodeNib run threads in your projects">
        <Waypoints />
        <span>Ask CodeNib</span>
      </SidebarMenuButton>
      {home && (
        <SidebarMenuSub className="sb-sub sb-home">
          <RepoThreads repo={home} />
        </SidebarMenuSub>
      )}
    </SidebarMenuItem>
  );
}

function RepoTree({ repo }: { repo: RepoView }) {
  const { data, view, go, open, restart, startTask } = useStore();
  const d = data[repo.path];
  const unsent = useNewThreads(repo.path);
  // What is shown may be about a project still to come, listed as its own.
  const elsewhere = view.kind === "start" && !!comingAt(unsent);
  const isHere = "repo" in view && view.repo === repo.path && !elsewhere;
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
  // One sent to it from another project or machine: there it is.
  const arrives = unsent.list.some((t) => t.held && !comingProject(t.to));
  useEffect(() => {
    if (arrives) setExpanded(true);
  }, [arrives]);
  const annotations = d?.notes?.annotations ?? [];
  const needs = tasks.filter((t) => taskNeed(t, annotations) === "needs").length;
  // Its name goes to the repository, where a task starts, and opens its list;
  // named again there, or by the arrow, the list folds.
  const toggle = (next: boolean) => {
    if (isHere) return setExpanded(next);
    setExpanded(true);
    open(repo.path);
    ownThread(repo.path);
    go({ kind: "start", repo: repo.path });
  };

  return (
    <Collapsible open={expanded} onOpenChange={toggle} asChild>
      <SidebarMenuItem>
        <CollapsibleTrigger asChild>
          <SidebarMenuButton className="sb-repo" isActive={isHere && !expanded}>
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
          title="New thread (⌘N)"
          aria-label={`New thread in ${repo.name}`}
          onClick={() => {
            setExpanded(true);
            startTask(repo.path);
          }}
        >
          <Plus />
        </SidebarMenuAction>
        <RepoActions repo={repo} />
        <CollapsibleContent>
          <SidebarMenuSub className="sb-sub">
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
  const { repos, projects, data, view, go, openAdd, setPalette, setup, agents, github, setAccountsOpen } =
    useStore();
  const needs = repos.reduce((sum, repo) => {
    const d = data[repo.path];
    const annotations = d?.notes?.annotations ?? [];
    const proposals =
      (d?.revisions ?? []).filter((r) => r.status === "needs_review").length +
      (d?.docUpdates?.proposals ?? []).filter((p) => p.status === "needs_review" && p.thread.source !== "docs")
        .length;
    return (
      sum +
      proposals +
      threadNeeds(d?.threads) +
      (d?.notes?.tasks ?? []).filter((t) => taskNeed(t, annotations) === "needs").length
    );
  }, 0);
  const running = projects.filter((r) => r.status === "ready").length;
  // Any signed-in agent can take any thread, so none is named here; the line
  // speaks up only when there is none to work with.
  const signedIn = (agents ?? []).filter((a) => a.installed && a.signed_in);
  const stuck = agents !== null && signedIn.length === 0;

  return (
    <Sidebar collapsible="none" className="app-sidebar" onKeyDown={onTreeKey}>
      <SidebarHeader className="sb-head">
        <div className="titlebar-room" data-tauri-drag-region="deep" />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="sb-brand">
              <NibMark size={16} />
              <span>CodeNib</span>
              <ChevronsUpDown className="sb-brand-chev" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-56">
            <DropdownMenuItem onSelect={() => openAdd()}>Open a project…</DropdownMenuItem>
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
          <AskCodeNib />
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent className="sb-content" onScroll={showScrollbar}>
        <SidebarGroup>
          <SidebarGroupLabel className="sb-label">Projects</SidebarGroupLabel>
          <SidebarMenu>
            {projects.map((repo) => (
              <RepoTree key={repo.path} repo={repo} />
            ))}
            <ComingProjects />
            <SidebarMenuItem>
              <SidebarMenuButton onClick={() => openAdd()} className="sb-quiet">
                <Plus />
                <span>Open a project</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarGroup>
      </SidebarContent>

      <UpdateRow working={Object.values(data).reduce((n, d) => n + (d?.notes?.tasks.filter((t) => t.status === "running").length ?? 0), 0)} />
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
              title={[
                `${running} of ${projects.length} projects open`,
                ...signedIn.map((a) => `${a.name} signed in`),
                ...(github?.signed_in ? [`GitHub ${github.login}`] : []),
              ].join(" · ")}
            >
              {stuck && <span className="sb-dot" data-ok="no" />}
              {stuck ? "No agent signed in" : "Accounts"}
            </div>
            {!setup?.codenib && setup !== null && <div className="sb-service-sub is-failed">CodeNib not found</div>}
          </div>
        </button>
      </SidebarFooter>
    </Sidebar>
  );
}
