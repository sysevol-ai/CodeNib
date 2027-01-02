import {
  ChevronRight,
  ChevronsUpDown,
  FileDiff,
  Columns3,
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
import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type UIEvent } from "react";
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
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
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
import { ago, holdPlace, placeOf, type HeldPlace, type Need, threadNeeds, type RecentThread, type Subagent, type Task } from "@/lib/model";
import { listedSubagents, subagentNeed } from "@/lib/subagents";
import { listedId, nameAside, needsIn, placeName, projectKey, projectName, projectsOnce, projectThreads, THIS_MAC, type ListedThread, type Once } from "@/lib/machines";
import { forgetPlacing, isGoing, stopPlacing, usePlacing } from "@/lib/placing";
import { comingAt, comingProject, dropThread, type NewThread, ownThread, showThread, threadTitle, useAllNewThreads } from "@/lib/newThreads";
import { useReorder } from "@/lib/reorder";
import { threadView, useStore } from "@/lib/store";
import { useUncommitted } from "@/lib/uncommitted";
import { archiveThread, changeMarks, cleanTag, readMarks, tagsIn, toggleTag, useMarksVersion } from "@/lib/threadMarks";
import { onTreeKey } from "@/lib/treeKeys";
import { cn } from "@/lib/utils";
import { NibMark } from "./NibMark";
import { RenameTask } from "./RenameTask";
import { UpdateRow } from "./UpdateRow";
import { StatusMark } from "./StatusMark";

/** What can be done with a project's folder on one machine. */
function CopyActions({ repo }: { repo: RepoView }) {
  const { removeRepository, restart } = useStore();
  return (
    <>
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
    </>
  );
}

/** Each acts on one folder: with the project on several machines, the person
 *  says which one first. */
function ProjectActions({ name, all }: { name: string; all: RepoView[] }) {
  const { go } = useStore();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <SidebarMenuAction showOnHover aria-label={`More for ${name}`}>
          <MoreHorizontal />
        </SidebarMenuAction>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="right" align="start">
        <DropdownMenuItem onSelect={() => go({ kind: "inbox", project: projectKey(all[0]) })}>Open its board</DropdownMenuItem>
        <DropdownMenuSeparator />
        {all.length === 1 ? (
          <CopyActions repo={all[0]} />
        ) : (
          all.map((repo) => (
            <DropdownMenuSub key={repo.path}>
              <DropdownMenuSubTrigger title={repo.path}>{placeName(repo, all) || THIS_MAC}</DropdownMenuSubTrigger>
              <DropdownMenuSubContent>
                <CopyActions repo={repo} />
              </DropdownMenuSubContent>
            </DropdownMenuSub>
          ))
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The mark beside a project: the one in use did not open, one of its threads
 *  works, or how many need you. */
function projectMark(repo: RepoView, tasks: Task[], needs: number) {
  if (repo.status === "failed") return <StatusMark status="failed" />;
  if (repo.status === "starting" || tasks.some((t) => t.status === "queued" || t.status === "running"))
    return <StatusMark status="working" />;
  if (needs > 0)
    return (
      <span className="sb-count" aria-label={`${needs} ${needs === 1 ? "needs" : "need"} you`}>
        <StatusMark status="needs" />
        {needs}
      </span>
    );
  return null;
}

/** How many threads the sidebar lists under a project before "Show all". */
const THREADS_SHOWN = 8;

/** Name a new tag and put it on a thread. */
function NewTag({ thread, onClose }: { thread: ListedThread; onClose: () => void }) {
  const [text, setText] = useState("");
  const tag = cleanTag(text);
  const save = () => {
    if (!tag) return;
    toggleTag(thread.repo.path, thread.task, tag);
    onClose();
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="add-dialog tag-dialog">
        <DialogHeader>
          <DialogTitle>New tag</DialogTitle>
          <DialogDescription>
            For “{thread.title.slice(0, 60)}”. Tags stay on this Mac; filter by them on the board.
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

/** How far in a row can stand. What comes further down stands level with it, so
 *  a long chain of forks is all there. */
const DEEPEST = 3;

/** For rows that stand this deep, one after another: whether the line of each
 *  step in runs on past the row, to a later one. */
function treeLines(depths: number[]): boolean[][] {
  const lines: boolean[][] = [];
  const on: boolean[] = [];
  for (let at = depths.length - 1; at >= 0; at--) {
    const depth = depths[at];
    lines[at] = Array.from({ length: depth }, (_, i) => !!on[i]);
    on.length = depth;
    if (depth) on[depth - 1] = true;
  }
  return lines;
}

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

/** The machine a row is about, unless it is this Mac. */
const Where = ({ place }: { place: string }) => (place ? <span className="co-host" title={place}>{place}</span> : null);

/** A thread not sent yet; one on its way to a machine that did not take its
 *  project needs the person. */
function UnsentMark({ thread }: { thread: NewThread }) {
  const placing = usePlacing(thread.id);
  if (placing && placing.state !== "going") return <StatusMark status="needs" />;
  return thread.sending || thread.held || placing ? <StatusMark status="working" /> : <PenLine />;
}

/** `place` is where its project is, if it is to run there. */
function UnsentRow({ repo, thread: t, on, place = "" }: { repo: string; thread: NewThread; on: boolean; place?: string }) {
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
        <Where place={t.to ? t.to.alias || THIS_MAC : place} />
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

/** A project's threads (its questions and changes) right under it, from every
 *  machine it is on, the way an agent workspace lists them: working or waiting
 *  for you first, then the latest; each opens its steps, changes and worktree.
 *  Before the service of one is up, its threads seen last time show, dimmed, so
 *  nothing waits on it. */
function ProjectThreads({ all: copies }: { all: RepoView[] }) {
  const { data, view, go } = useStore();
  const unsent = useAllNewThreads();
  const [every, setEvery] = useState(false);
  const listed = useMemo(() => projectThreads(copies, data), [copies, data]);
  const agent = useAgent();
  const at = "repo" in view ? copies.find((r) => r.path === view.repo) : undefined;
  // The thread in view: on its own screen or in review, or beside a file
  // opened from it.
  const task = !at
    ? null
    : view.kind === "task" || view.kind === "review"
      ? view.task
      : view.kind !== "start" && agent.open
        ? (agent.talks[at.path] ?? null)
        : null;
  // Versions of one card share a row, whichever of them is in view.
  const inRow = listed.find(
    (t) => t.versions && t.repo === at && (view.kind === "versions" ? t.versions.card === view.card : !!task && t.versions.ids.includes(task)),
  );
  const current = inRow?.id ?? (at && task ? listedId(at.path, task) : null);
  // Its row keeps the place it had when it was opened, until another is.
  const [held, setHeld] = useState<HeldPlace | null>(null);
  const place = current && current !== held?.id ? placeOf(listed, current) : null;
  if (place) setHeld(place);
  else if (!current && held) setHeld(null);
  const all = holdPlace(listed, held);
  // The person's marks are kept for each copy, as the board reads them.
  useMarksVersion();
  const marked = (t: ListedThread, as: "pinned" | "archived" | "folded") => readMarks(t.repo.path)[as].includes(t.task);
  const mark = (t: ListedThread, as: "pinned" | "archived" | "folded", on: boolean) =>
    changeMarks(t.repo.path, (m) => ({ ...m, [as]: on ? [...m[as], t.task] : m[as].filter((x) => x !== t.task) }));
  const tagsOf = (t: ListedThread) => readMarks(t.repo.path).tags[t.task] ?? [];
  const tags = tagsIn(copies.map((r) => readMarks(r.path)));
  const [tagging, setTagging] = useState<ListedThread | null>(null);
  const [renaming, setRenaming] = useState<ListedThread | null>(null);
  const kept = all.filter((t) => t.id === current || !(ended(t) && marked(t, "archived")));
  // A fork is a subthread: listed under the thread it came from, as long as
  // that one is listed; otherwise, or once pinned, on its own.
  const keptIds = new Set(kept.map((t) => t.id));
  const isSub = (t: ListedThread) => !!t.parent && t.parent !== t.id && keptIds.has(t.parent) && !marked(t, "pinned");
  const subs = new Map<string, ListedThread[]>();
  for (const t of kept) if (isSub(t)) subs.set(t.parent!, [...(subs.get(t.parent!) ?? []), t]);
  const top = kept.filter((t) => !isSub(t));
  const pinned = top.filter((t) => marked(t, "pinned"));
  const rest = top.filter((t) => !marked(t, "pinned"));
  const firsts = every ? [...pinned, ...rest] : [...pinned, ...rest.slice(0, Math.max(0, THREADS_SHOWN - pinned.length))];
  // The thread in view stays listed, with the thread it belongs to.
  const rootOf = (id: string): string => {
    const t = kept.find((x) => x.id === id);
    return t && isSub(t) ? rootOf(t.parent!) : id;
  };
  const here = current ? top.find((t) => t.id === rootOf(current)) : undefined;
  if (here && !firsts.includes(here)) firsts.push(here);
  // What the thread's agent handed on stands there too, before its forks.
  const taskOf = (repo: RepoView | undefined, id: string | null) => (repo && data[repo.path]?.notes)?.tasks.find((x) => x.id === id);
  const opened = at && view.kind === "task" ? view.inside : undefined;
  // One of an earlier run is not listed: then its thread's row stands for it.
  const inside = taskOf(at, task)?.subagents?.some((s) => s.call === opened) ? opened : undefined;
  // Subthreads stand in the order they were started, as a plan lists them.
  // Folding a thread puts away those that ended, never one still at work,
  // waiting for the person or in view.
  const lively = (t: ListedThread): boolean =>
    !ended(t) || t.id === current || (subs.get(t.id) ?? []).some(lively);
  type Row = { t: ListedThread; depth: number; under: number; sub?: Subagent; need?: Need };
  const rows: Row[] = [];
  const add = (t: ListedThread, depth: number) => {
    const under = [...(subs.get(t.id) ?? [])].sort((a, b) => a.id.localeCompare(b.id));
    const task = taskOf(t.repo, t.task);
    const helpers = listedSubagents(task, t.need, t.id === current, t.id === current ? inside : undefined);
    rows.push({ t, depth, under: under.length + helpers.length });
    const isFolded = marked(t, "folded");
    const shown = isFolded ? under.filter(lively) : under;
    const works = (s: Subagent) => subagentNeed(s, task!) === "working" || s.call === inside;
    const seen = isFolded ? helpers.filter(works) : helpers;
    const calls = new Set(seen.map((s) => s.call));
    const next = (depth: number) => Math.min(depth + 1, DEEPEST);
    const hang = (from: string | undefined, depth: number) => {
      for (const s of seen) {
        if ((s.within && calls.has(s.within) ? s.within : undefined) !== from) continue;
        rows.push({ t, depth, under: 0, sub: s, need: subagentNeed(s, task!) });
        hang(s.call, next(depth));
      }
    };
    hang(undefined, next(depth));
    for (const s of shown) add(s, next(depth));
  };
  for (const t of firsts) add(t, 0);
  const lines = treeLines(rows.map((r) => r.depth));
  const archive = (t: ListedThread) => {
    archiveThread(t.repo.path, t.task);
    toast("Archived; the board lists it under Archived", { action: { label: "Undo", onClick: () => archiveThread(t.repo.path, t.task, false) } });
  };
  // Go ▸ Pin, Rename, Tag and Archive Task act on the task in view,
  // as Delta's thread commands do.
  const actOn = useRef({ all, current, marked, mark, archive, setTagging });
  actOn.current = { all, current, marked, mark, archive, setTagging };
  useEffect(() => {
    const onAction = (e: Event) => {
      const { all, current, marked, mark, archive, setTagging } = actOn.current;
      const t = current ? all.find((x) => x.id === current) : undefined;
      if (!t) return;
      const id = (e as CustomEvent<string>).detail;
      if (id === "pin-task") {
        const pinned = marked(t, "pinned");
        mark(t, "pinned", !pinned);
        toast(pinned ? "Unpinned" : "Pinned to the top", { id: "pin", duration: 1500 });
      } else if (id === "archive-task") {
        if (ended(t)) archive(t);
        else toast("A task can be archived once it ends", { id: "archive", duration: 2000 });
      } else if (id === "tag-task") setTagging(t);
      else if (id === "rename-task") {
        // The name is kept with the task, by the repository's service.
        if (t.live) setRenaming(t);
        else toast("A task can be renamed once its repository is open", { id: "rename", duration: 2000 });
      }
    };
    window.addEventListener("codenib:task-action", onAction);
    return () => window.removeEventListener("codenib:task-action", onAction);
  }, []);
  return (
    <>
      {copies.flatMap((repo) => {
        const { list, on } = unsent[repo.path] ?? { list: [], on: "" };
        const isOn = (t: NewThread) => at === repo && view.kind === "start" && t.id === on;
        return (
          list
            // One nothing was typed in is there while it is open.
            .filter((t) => !comingProject(t.to) && (t.text.trim() || (!repo.home && isOn(t))))
            .map((t) => <UnsentRow key={t.id} repo={repo.path} thread={t} on={isOn(t)} place={placeName(repo, copies)} />)
        );
      })}
      {rows.map(({ t, depth, under, sub, need }, i) => {
        if (sub && need) {
          const isOpen = current === t.id && inside === sub.call;
          return (
            <SidebarMenuSubItem key={`${t.id}/${sub.call}`}>
              <SidebarMenuSubButton
                isActive={isOpen}
                onClick={() => go({ kind: "task", repo: t.repo.path, task: t.task, inside: sub.call })}
                className="sb-task"
                data-subagent={sub.call}
                data-current={isOpen ? "yes" : undefined}
                data-depth={depth}
                data-ended={need === "working" ? undefined : "yes"}
                style={{ "--depth": depth } as CSSProperties}
                title={`${sub.name}\n${sub.agents === undefined ? "Subagent" : "Workflow"} of “${t.title}”`}
              >
                <StatusMark status={need} />
                <Tree lines={lines[i]} />
                <span className="sb-task-name">{sub.name}</span>
                {need === "working" && sub.agents ? (
                  <span className="sb-task-age" data-count="yes" title="Agents that are done, of those it started">
                    {sub.over} of {sub.agents}
                  </span>
                ) : (
                  <span className="sb-task-age">{ago(sub.at)}</span>
                )}
              </SidebarMenuSubButton>
            </SidebarMenuSubItem>
          );
        }
        const isPinned = marked(t, "pinned");
        const isFolded = marked(t, "folded");
        const itsTags = tagsOf(t);
        // Under a thread of the same machine that one's row says it; under one of
        // another, no name would read as that one's.
        const above = depth > 0 ? all.find((o) => o.id === t.parent)?.repo : undefined;
        const place = above === t.repo ? "" : placeName(t.repo, copies) || (above ? THIS_MAC : "");
        return (
          <SidebarMenuSubItem key={t.id} data-under={under || undefined} data-open={under && !isFolded ? "yes" : undefined}>
            <ContextMenu>
              <ContextMenuTrigger asChild>
                <SidebarMenuSubButton
                  isActive={current === t.id && !inside}
                  onClick={() => go(threadView(t.repo.path, t, t.task))}
                  className="sb-task"
                  data-task={t.task}
                  data-current={current === t.id && !inside ? "yes" : undefined}
                  data-inside={current === t.id && inside ? "yes" : undefined}
                  data-repo={t.repo.path}
                  data-stale={t.live ? undefined : "yes"}
                  data-pinned={isPinned ? "yes" : undefined}
                  data-depth={depth || undefined}
                  data-ended={depth && ended(t) ? "yes" : undefined}
                  style={depth ? ({ "--depth": depth } as CSSProperties) : undefined}
                  title={t.live ? t.title : `${t.title} (as last seen)`}
                >
                  <StatusMark status={t.need} />
                  <Tree lines={lines[i]} />
                  <span className="sb-task-name">{t.title}</span>
                  {itsTags.slice(0, 1).map((tag) => (
                    <span key={tag} className="sb-tag" title={itsTags.map((x) => `#${x}`).join(" ")}>
                      #{tag}
                      {itsTags.length > 1 && ` +${itsTags.length - 1}`}
                    </span>
                  ))}
                  {isPinned && <Pin className="sb-pin" aria-label="Pinned" />}
                  {t.versions && t.need === "working" ? (
                    <span className="sb-task-age" data-count="yes" title="Versions that are done">
                      {t.versions.ended} of {t.versions.ids.length}
                    </span>
                  ) : (
                    <span className="sb-task-age">{ago(t.at)}</span>
                  )}
                  <Where place={place} />
                </SidebarMenuSubButton>
              </ContextMenuTrigger>
              <ContextMenuContent>
                <ContextMenuItem onSelect={() => mark(t, "pinned", !isPinned)}>{isPinned ? "Unpin" : "Pin to top"}</ContextMenuItem>
                <ContextMenuItem disabled={!t.live} onSelect={() => setRenaming(t)}>
                  Rename…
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
                        checked={itsTags.includes(tag)}
                        onSelect={(e) => e.preventDefault()}
                        onCheckedChange={() => toggleTag(t.repo.path, t.task, tag)}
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
                onClick={() => mark(t, "folded", !isFolded)}
              >
                {under}
                <ChevronRight />
              </button>
            )}
          </SidebarMenuSubItem>
        );
      })}
      {tagging && <NewTag thread={tagging} onClose={() => setTagging(null)} />}
      {renaming && <RenameTask repo={renaming.repo.path} task={renaming.task} onClose={() => setRenaming(null)} />}
      {listed.some((t) => t.live) && top.length > THREADS_SHOWN && (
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
function Uncommitted({ repo, place }: { repo: RepoView; place: string }) {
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
        <Where place={place} />
      </SidebarMenuSubButton>
    </SidebarMenuSubItem>
  );
}

/** Where the person tells CodeNib itself what to do; its conversations stand
 *  below it, as threads do below their project. */
function AskCodeNib() {
  const { repos, view, askCodeNib, startTask } = useStore();
  const all = useMemo(() => repos.filter((r) => r.home), [repos]);
  const home = all[0];
  const here = !!home && "repo" in view && view.repo === home.path;
  return (
    <SidebarMenuItem>
      <SidebarMenuButton isActive={here && view.kind === "start"} data-current={here && view.kind === "start" ? "yes" : undefined} onClick={() => (home && here ? startTask(home.path) : void askCodeNib())} title="Have CodeNib run threads in your projects">
        <Waypoints />
        <span>Ask CodeNib</span>
      </SidebarMenuButton>
      {home && (
        <SidebarMenuSub className="sb-sub sb-home">
          <ProjectThreads all={all} />
        </SidebarMenuSub>
      )}
    </SidebarMenuItem>
  );
}

/** One project, once, whatever machines it is open on. What starts from its name
 *  is on the machine in use, or where the person last worked on it. `aside`
 *  tells it from another of its name. */
function ProjectTree({ project, aside, id, className, press, step }: { project: Once; aside: string; id: string; className?: string; press: (e: PointerEvent<HTMLElement>) => void; step: (by: -1 | 1) => void }) {
  const { repo, on, all } = project;
  const { data, view, go, open, restart, startTask } = useStore();
  const unsent = useAllNewThreads();
  // What is shown may be about a project still to come, listed as its own.
  const elsewhere = view.kind === "start" && !!unsent[view.repo] && !!comingAt(unsent[view.repo]);
  const isHere = "repo" in view && all.some((r) => r.path === view.repo) && !elsewhere;
  // Open when it has threads to show, as an agent workspace lists every
  // project's threads; opening it does not start its service.
  const [expanded, setExpanded] = useState(isHere || all.some((r) => !!data[r.path]?.recent?.length || !!data[r.path]?.notes?.tasks.length));
  const tasks = all.flatMap((r) => data[r.path]?.notes?.tasks ?? []);
  // A task just started shows in the list, also in a project that had none. So
  // does the new thread of one just added: it is listed, at times, a moment
  // before the window goes to it.
  const count = useRef(tasks.length);
  const was = useRef(isHere);
  useEffect(() => {
    if (isHere && (tasks.length > count.current || !(was.current || tasks.length))) setExpanded(true);
    count.current = tasks.length;
    was.current = isHere;
  }, [isHere, tasks.length]);
  // One sent to it from another project or machine: there it is.
  const arrives = all.some((r) => unsent[r.path]?.list.some((t) => t.held && !comingProject(t.to)));
  useEffect(() => {
    if (arrives) setExpanded(true);
  }, [arrives]);
  const needs = all.reduce((n, r) => n + needsIn(data[r.path]), 0);
  const name = projectName(project);
  // Its name goes to the project, where a task starts, and opens its list;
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
      <SidebarMenuItem data-row={id} className={className}>
        <CollapsibleTrigger asChild>
          <SidebarMenuButton
            className="sb-repo"
            onPointerDown={press}
            aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
            onKeyDown={(e) => {
              if (!e.altKey || e.metaKey || e.ctrlKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
              e.preventDefault();
              step(e.key === "ArrowUp" ? -1 : 1);
              // Its row is put elsewhere in the page, which can lose the focus.
              const row = e.currentTarget;
              window.requestAnimationFrame(() => row.focus());
            }}
            isActive={isHere && !expanded}
            title={on.some((m) => m !== THIS_MAC) ? `On ${on.join(", ")}` : undefined}
          >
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
            <span className="sb-repo-name">{name}</span>
            <Where place={aside} />
            <span className="sb-right">{projectMark(repo, tasks, needs)}</span>
          </SidebarMenuButton>
        </CollapsibleTrigger>
        <SidebarMenuAction
          showOnHover
          className="sb-new"
          title="New thread (⌘N)"
          aria-label={`New thread in ${name}`}
          onClick={() => {
            setExpanded(true);
            startTask(repo.path);
          }}
        >
          <Plus />
        </SidebarMenuAction>
        <ProjectActions name={name} all={all} />
        <CollapsibleContent>
          <SidebarMenuSub className="sb-sub">
            {all.map((r) => {
              const d = data[r.path];
              const place = placeName(r, all);
              const says = (what: string) => (all.length > 1 && place && !what.includes(place) ? `${place}: ${what}` : what);
              return (
                <Fragment key={r.path}>
                  {r.status === "failed" && (
                    <li className="sb-note is-failed">
                      <span>{says(r.error || "CodeNib stopped")}</span>
                      <button type="button" className="sb-link" onClick={() => restart(r.path)}>
                        <RotateCw />
                        Try again
                      </button>
                    </li>
                  )}
                  {r === repo && r.status === "stopped" && !d?.tree && (
                    <li className="sb-note">
                      <button type="button" className="sb-link" onClick={() => open(r.path)}>
                        Open
                      </button>
                    </li>
                  )}
                  {d?.error && <li className="sb-note is-failed">{says(d.error)}</li>}
                </Fragment>
              );
            })}
            <ProjectThreads all={all} />
            {all.map((r) => (
              <Uncommitted key={r.path} repo={r} place={placeName(r, all)} />
            ))}
          </SidebarMenuSub>
        </CollapsibleContent>
      </SidebarMenuItem>
    </Collapsible>
  );
}

/** The person's projects, in the order they drag them into. */
function Projects({ once }: { once: Once[] }) {
  const { arrangeProjects } = useStore();
  const byId = new Map(once.map((project) => [project.all[0].id ?? project.all[0].path, project]));
  const ids = [...byId.keys()];
  const { held, before, press, step } = useReorder(ids, (now) => void arrangeProjects(now.flatMap((id) => byId.get(id)?.all.map((r) => r.path) ?? [])));
  return ids.map((id, i) => (
    <ProjectTree
      key={id}
      id={id}
      project={byId.get(id)!}
      aside={nameAside(byId.get(id)!, once)}
      className={cn(id === held && "is-held", before === i && "is-before", before === ids.length && i === ids.length - 1 && "is-after")}
      press={press(id)}
      step={(by) => step(id, by)}
    />
  ));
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
    const proposals =
      (d?.revisions ?? []).filter((r) => r.status === "needs_review").length +
      (d?.docUpdates?.proposals ?? []).filter((p) => p.status === "needs_review" && p.thread.source !== "docs")
        .length;
    return (
      sum +
      proposals +
      threadNeeds(d?.threads) +
      needsIn(d)
    );
  }, 0);
  const using = "repo" in view ? view.repo : "";
  const once = useMemo(() => projectsOnce(projects, using), [projects, using]);
  const running = once.filter(({ all }) => all.some((r) => r.status === "ready")).length;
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
              <Columns3 />
              <span>Board</span>
              {needs > 0 && (
                <span className="sb-count" aria-label={`${needs} ${needs === 1 ? "needs" : "need"} you`}>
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
            <Projects once={once} />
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
                `${running} of ${once.length} projects open`,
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
