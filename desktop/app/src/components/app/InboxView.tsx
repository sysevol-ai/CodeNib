import { Archive, ChevronRight, Columns3, Copy, ExternalLink, FileText, Folder, Folders, List, MessageSquare, Search, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { goesOn } from "@/hooks/use-box";
import { backend, message } from "@/lib/backend";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ago,
  isAnswer,
  hasEnded,
  laneNeed,
  idsOf,
  lanesOf,
  tasksIn,
  planWaits,
  taskPlace,
  taskTitle,
  threadNeeds,
  threadSource,
  waitingDrafts,
  type Annotation,
  type DocThread,
  type DocUpdate,
  type Need,
  type RecentThread,
  type Task,
  type TaskPlace,
  type ThreadDraft,
} from "@/lib/model";
import { byRecency, needsIn, projectKey, projectsOnce } from "@/lib/machines";
import { checkoutOf } from "@/lib/places";
import { repoPath, threadView, useStore, type RepoData } from "@/lib/store";
import { Markdown } from "./markdown";
import { StepList, useTaskEvents } from "./TaskPane";
import { tally } from "@/lib/takes";
import { canStop, useArchive } from "@/lib/archive";
import { archiveThread, isArchived, readMarks, useMarksVersion } from "@/lib/threadMarks";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Board, type BoardItem } from "./Board";
import { StatusMark } from "./StatusMark";
import { Choice, Pick } from "./WhereBar";
import { agentName } from "@/lib/model";

const SHOWN = "codenib.inbox.view";
/** What a proposal's state asks of the person. */
const NEED: Record<DocUpdate["status"], Need> = {
  needs_review: "needs",
  working: "working",
  failed: "failed",
  nothing: "done",
  applied: "done",
  rejected: "done",
};
const GROUPS: { key: Need; label: string }[] = [
  { key: "needs", label: "Needs you" },
  { key: "working", label: "Working" },
  { key: "done", label: "Done" },
  { key: "failed", label: "Failed" },
];

interface Row {
  repo: string;
  repoName: string;
  /** Where it runs: the host and, for a change, its worktree's branch. */
  where: string;
  /** A change task's worktree, to watch it work. */
  checkout?: string;
  task: Task;
  need: Need;
  title: string;
  /** Where its thread is shown, and so where a click opens. */
  place: TaskPlace;
  /** That place in words: a page's title, or a file's path. */
  placeTitle: string;
  what: string;
  age: string;
  /** What it taught, as edits to the docs that wait for review. */
  docs: DocUpdate[];
  /** All versions of its card, while the person has not picked one. */
  versions: Task[];
  /** All its threads: these versions and what compares them, or the one. */
  ids: string[];
  /** An agent works in it that archiving it stops. */
  stops: boolean;
}

function what(task: Task, need: Need, annotations: Annotation[]): string {
  if (task.status === "needs_review") return "Review the change";
  if (planWaits(task)) return "Its plan waits for your go";
  if (need === "needs") return task.status === "running" ? "Asks for your OK" : "New answer";
  if (need === "working") return task.progress || (task.status === "queued" ? "Waiting" : "Working");
  if (need === "failed") return task.error ? task.error.slice(0, 60) : "Did not finish";
  if (!isAnswer(task, annotations)) {
    const applied = annotations.some((a) => task.inputs.includes(a.id) && a.status === "applied");
    return applied ? "Applied" : "Closed";
  }
  return "Answered";
}

function rowsOf(
  repo: string,
  repoName: string,
  host: string,
  d: RepoData | undefined,
  worktrees: { key: string; task: string | null; branch: string | null; host: string }[],
): Row[] {
  const annotations = d?.notes?.annotations ?? [];
  const titles = new Map<string, string>([
    ...(d?.tree?.docs ?? []).map((doc) => [doc.id, doc.path === "README.md" ? "README" : doc.title] as [string, string]),
  ]);
  return lanesOf(d?.notes?.tasks ?? []).map(({ task, versions, compare }) => {
    const need = laneNeed({ task, versions, compare }, annotations);
    const place = taskPlace(task, annotations);
    const tree = worktrees.find((c) => c.task === task.id.toUpperCase());
    return {
      repo,
      repoName,
      where: tree ? `${tree.host} · ${tree.branch ?? ""}` : host,
      checkout: tree?.key,
      task,
      need,
      title: taskTitle(task, annotations),
      place,
      placeTitle:
        place.kind === "file" ? place.file : place.kind === "page" ? (titles.get(place.page) ?? place.page) : "",
      what: compare && !hasEnded(compare) ? "Comparing the versions" : versions.length ? tally(versions, annotations) : what(task, need, annotations),
      versions,
      ids: tasksIn({ task, versions, compare }).map((t) => t.id),
      stops: tasksIn({ task, versions, compare }).some(canStop),
      age: ago(task.finished || task.created),
      docs: (d?.docUpdates?.proposals ?? []).filter(
        (u) => u.status === "needs_review" && u.thread.source === "codenib" && (u.thread.id === task.id || versions.some((v) => v.id === u.thread.id)),
      ),
    };
  });
}

/** One proposal of edits to documents. */
function DocRow({ repo, repoName, update }: { repo: string; repoName: string; update: DocUpdate }) {
  const { go } = useStore();
  const isFix = update.thread.source === "docs";
  const files = [...new Set(update.edits.map((e) => e.path))].join(", ");
  return (
    <button type="button" className="task-row" onClick={() => go({ kind: "docupdate", repo, id: update.id })}>
      <StatusMark
        status={update.status === "needs_review" ? "needs" : update.status === "failed" ? "failed" : "working"}
      />
      <span className="task-main">
        <span className="task-title">{update.thread.title}</span>
        <span className="task-where">
          <span className={update.status === "needs_review" ? "task-what is-needs" : "task-what"}>
            {update.status === "needs_review"
              ? `${update.edits.length} ${update.edits.length === 1 ? "edit" : "edits"} to review`
              : update.status === "working"
                ? isFix
                  ? "Fixing references"
                  : "Reading the thread"
                : "Did not finish"}
          </span>
          {/* A fix is titled by the one document it edits. */}
          {[
            repoName,
            isFix ? "" : threadSource(update.thread.source),
            update.status === "needs_review" ? (isFix ? "" : files) : `${isFix ? "" : "read by "}${agentName(update.agent)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      </span>
      <span className="task-age">{ago(update.thread.updated)}</span>
      <ChevronRight className="task-chev" aria-hidden="true" />
    </button>
  );
}

/** A thread of a project that is not open, as it was last seen. */
interface Seen {
  repo: string;
  repoName: string;
  thread: RecentThread;
}

/** What is known of it: less than of one whose project is open. */
const seenSays = (t: RecentThread) =>
  t.need === "needs" ? "Waits for you" : t.need === "working" ? "At work when last seen" : t.need === "failed" ? "Did not finish" : "Done";
const seenWords = ({ thread: t }: Seen) => `${seenSays(t)} · ${ago(t.at)}`;

/** The board of every project, or of the one named; with *away*, the threads
 *  archived from it instead. */
export function InboxView({ project, away: showsAway }: { project?: string; away?: boolean }) {
  const { repos: everyRepo, projects, data, go, checkouts, call, reload, refreshDocs, taskAgent } = useStore();
  const once = byRecency(projectsOnce(projects, ""), data);
  const several = once.length;
  // One that was removed since has no board: then it is everyone's.
  const only = once.find((p) => projectKey(p.repo) === project);
  const repos = only ? only.all : everyRepo;
  // A running repository whose tasks have not arrived yet: say nothing
  // rather than "nothing".
  const loading = repos.some((r) => r.status === "ready" && !r.no_git && !data[r.path]?.notes);
  useMarksVersion();
  const tagsOf = (r: Row) => readMarks(r.repo).tags[r.task.id] ?? [];
  const [tag, setTag] = useState<string | null>(null);
  const allRows = repos
    .flatMap((r) => rowsOf(r.path, r.name, r.host, data[r.path], checkouts[r.path] ?? []))
    .sort((a, b) => (a.task.created < b.task.created ? 1 : -1));
  const away = (r: Row) => isArchived(r.repo, r.ids);
  const everyRow = allRows.filter((r) => !away(r));
  const allSeen: Seen[] = repos.flatMap((r) =>
    data[r.path]?.notes ? [] : (data[r.path]?.recent ?? []).map((thread) => ({ repo: r.path, repoName: r.name, thread })),
  );
  const seenAway = (s: Seen) => isArchived(s.repo, idsOf(s.thread));
  const allTags = [...new Set([...allRows.map((r) => [r.repo, r.task.id]), ...allSeen.map((s) => [s.repo, s.thread.id])].flatMap(([repo, id]) => readMarks(repo).tags[id] ?? []))].sort();
  // Filtered by a tag the person chose; a tag no longer used shows all.
  const tagged = tag && allTags.includes(tag) ? everyRow.filter((r) => tagsOf(r).includes(tag)) : everyRow;
  // Every word typed must appear somewhere on the row: its title, where it
  // was asked, the repository, the agent, what it is doing, or a tag.
  const [find, setFind] = useState("");
  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const rows = words.length
    ? tagged.filter((r) => {
        const hay = [r.title, r.placeTitle, r.repoName, r.what, r.where, agentName(r.task.agent), ...tagsOf(r).map((x) => `#${x}`)]
          .join(" ")
          .toLowerCase();
        return words.every((w) => hay.includes(w));
      })
    : tagged;
  const found = (s: Seen) => {
    const tags = readMarks(s.repo).tags[s.thread.id] ?? [];
    const hay = [s.thread.title, s.repoName, ...tags.map((x) => `#${x}`)].join(" ").toLowerCase();
    return (!tag || !allTags.includes(tag) || tags.includes(tag)) && words.every((w) => hay.includes(w));
  };
  const seen = allSeen.filter((s) => !seenAway(s) && found(s));
  const openSeen = (s: Seen) => go(threadView(s.repo, s.thread, s.thread.id));
  // What was put away, from every project, the latest first.
  const archived = [
    ...allRows.filter(away).map((r) => ({ repo: r.repo, repoName: r.repoName, ids: r.ids, title: r.title, need: r.need, what: r.what, at: r.task.finished || r.task.created, open: () => open(r), show: found({ repo: r.repo, repoName: r.repoName, thread: { id: r.task.id, title: r.title } as RecentThread }) })),
    ...allSeen.filter(seenAway).map((s) => ({ repo: s.repo, repoName: s.repoName, ids: idsOf(s.thread), title: s.thread.title, need: s.thread.need, what: seenSays(s.thread), at: s.thread.at, open: () => openSeen(s), show: found(s) })),
  ]
    .filter((a) => a.show)
    .sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
  const archive = useArchive();
  const proposals = repos
    .flatMap((r) => (data[r.path]?.revisions ?? []).map((revision) => ({ repo: r.path, repoName: r.name, revision })))
    .filter((p) => p.revision.status === "needs_review" || p.revision.status === "working" || p.revision.status === "failed")
    .sort((a, b) => b.revision.created - a.revision.created);
  const waiting = proposals.filter((p) => p.revision.status === "needs_review").length;
  const docRepos = repos.filter((r) => data[r.path]?.docUpdates);
  const everyDocUpdate = docRepos
    .flatMap((r) => data[r.path]!.docUpdates!.proposals.map((update) => ({ repo: r.path, repoName: r.name, update })))
    .filter((p) => p.update.status === "needs_review" || p.update.status === "working" || p.update.status === "failed")
    .sort((a, b) => b.update.created - a.update.created);
  // A fix to a document that points at code that moved is housekeeping the
  // person asked for: it waits in its own fold and is not counted as needing
  // them. What a thread taught is.
  const docUpdates = everyDocUpdate.filter((p) => p.update.thread.source !== "docs");
  const docFixes = everyDocUpdate.filter((p) => p.update.thread.source === "docs");
  const brokenDocs = docRepos.flatMap((r) =>
    (data[r.path]!.docUpdates!.broken ?? []).map((doc) => ({ repo: r.path, repoName: r.name, doc })),
  );
  const docsWaiting = docUpdates.filter((p) => p.update.status === "needs_review").length;
  const unread = docRepos.flatMap((r) =>
    data[r.path]!.docUpdates!.threads.filter((t) => t.state === "new").map((thread) => ({ repo: r.path, repoName: r.name, thread })),
  );
  const watching = docRepos.some((r) => data[r.path]!.docUpdates!.watching);
  const lessons = docRepos.flatMap((r) => data[r.path]!.docUpdates!.lessons ?? []);
  const lessonThreads = lessons.reduce((n, l) => n + l.threads, 0);
  const lessonsHit = lessons.filter((l) => l.hit_again.length > 0).length;
  const readThread = async (repo: string, thread: DocThread) => {
    const path = repoPath(data[repo], "/doc-updates");
    if (!path) return;
    try {
      await call(repo, "POST", path, { thread: thread.key, agent: taskAgent });
      // Antigravity's threads are read by Claude Code or Codex.
      const who = taskAgent === "antigravity" ? "An agent" : agentName(taskAgent);
      toast(`${who} is reading “${thread.title.slice(0, 50)}”`);
      await refreshDocs(repo);
    } catch (e) {
      toast.error(message(e));
    }
  };
  const fixDoc = async (repo: string, doc: string) => {
    const path = repoPath(data[repo], "/doc-updates");
    if (!path) return;
    try {
      await call(repo, "POST", path, { thread: `docs:${doc}`, agent: taskAgent });
      await refreshDocs(repo);
    } catch (e) {
      toast.error(message(e));
    }
  };
  const setWatching = async (on: boolean) => {
    for (const r of docRepos) {
      const path = repoPath(data[r.path], "/doc-updates/watch");
      if (!path) continue;
      try {
        await call(r.path, "POST", path, { on });
        await refreshDocs(r.path);
      } catch (e) {
        toast.error(message(e));
      }
    }
  };
  const threads = repos
    .filter((r) => data[r.path]?.threads?.available)
    .map((r) => ({ repo: r.path, repoName: r.name, inbox: data[r.path]!.threads! }));
  const threadsWaiting = threads.reduce((n, t) => n + threadNeeds(t.inbox), 0);
  const count = (need: Need) =>
    rows.filter((r) => r.need === need).length +
    // Nothing works in a project that is not open.
    (need === "needs" ? waiting + threadsWaiting + docsWaiting + seen.filter((s) => s.thread.need === "needs").length : 0);
  // A task opens as its own view, as the sidebar opens it (a change that
  // waits for review, its review); where it was asked, the page or the file,
  // is the second button. No page takes on a task's worktree by this.
  const open = (row: Pick<Row, "repo" | "task" | "versions">) => {
    if (row.versions.length) return go({ kind: "versions", repo: row.repo, card: row.task.take!.card! });
    if (row.task.status === "needs_review") return go({ kind: "review", repo: row.repo, task: row.task.id });
    return go({ kind: "task", repo: row.repo, task: row.task.id });
  };
  const openPlace = (row: Row) => {
    if (row.place.kind === "file")
      go({
        kind: "files",
        repo: row.repo,
        page: "",
        file: row.place.file,
        checkout: checkoutOf(row.repo, row.place.at),
      });
    else if (row.place.kind === "page") go({ kind: "page", repo: row.repo, page: row.place.page });
  };
  const [expanded, setExpanded] = useState<string | null>(null);
  // It opens as it was left.
  const [shown, setShown] = useState(() => localStorage.getItem(SHOWN) ?? "board");
  const show = (view: string) => {
    localStorage.setItem(SHOWN, view);
    setShown(view);
    if (showsAway) look(only && projectKey(only.repo), false);
  };
  const decideDraft = async (repo: string, draft: ThreadDraft, action: "discard" | "send") => {
    const path = repoPath(data[repo], `/threads/drafts/${encodeURIComponent(draft.id)}/${action}`);
    if (!path) return;
    try {
      const done = await call<ThreadDraft>(repo, "POST", path);
      toast(action === "send" ? `Posted on #${draft.thread}` : "Discarded the draft", {
        action:
          action === "send" && done?.comment_url
            ? { label: "Open", onClick: () => void backend.openExternal(done.comment_url!) }
            : undefined,
      });
      await reload(repo);
    } catch (e) {
      toast.error(message(e));
    }
  };

  const draftActs = (repo: string, draft: ThreadDraft) => (
    <>
      <Button
        size="sm"
        variant="outline"
        onClick={() =>
          void navigator.clipboard
            .writeText(draft.text)
            .then(() => toast("Copied the draft"))
            .catch(() => toast.error("Could not copy"))
        }
      >
        <Copy />
        Copy
      </Button>
      {draft.url && (
        <Button size="sm" variant="ghost" onClick={() => void backend.openExternal(draft.url)}>
          <ExternalLink />
          Open
        </Button>
      )}
      {draft.kind === "reply" && (
        <Button size="sm" onClick={() => void decideDraft(repo, draft, "send")}>
          Send to GitHub
        </Button>
      )}
      <Button size="sm" variant="ghost" onClick={() => void decideDraft(repo, draft, "discard")}>
        <Trash2 />
        Discard
      </Button>
    </>
  );
  // A drafted reply has no view of its own: its card opens it over the board.
  const [reading, setReading] = useState<{ repo: string; id: string } | null>(null);
  const read = reading && threads.flatMap(({ repo, inbox }) => (repo === reading.repo ? waitingDrafts(inbox).filter((d) => d.id === reading.id) : []))[0];

  // What the board shows beside the threads. Edits to the docs that a thread
  // here led to are on that thread's card instead.
  const onCards = new Set(everyRow.flatMap((r) => r.docs.map((u) => `${r.repo}:${u.id}`)));
  const said = (...parts: (string | false)[]) => parts.filter(Boolean).join(" · ");
  const items: BoardItem[] = [
    ...docUpdates
      .filter((p) => !onCards.has(`${p.repo}:${p.update.id}`))
      .map(({ repo, repoName, update }) => ({
        id: `${repo}:docs:${update.id}`,
        from: "docs" as const,
        kind: "Doc update",
        title: update.thread.title,
        detail: said(
          update.status === "working" ? "Reading the thread" : update.status === "failed" && "Did not finish",
          `From ${threadSource(update.thread.source)}`,
          [...new Set(update.edits.map((e) => e.path))].join(", "),
        ),
        repoName,
        need: NEED[update.status],
        at: update.created * 1000,
        open: () => go({ kind: "docupdate", repo, id: update.id }),
      })),
    ...proposals.map(({ repo, repoName, revision }) => ({
      id: `${repo}:wiki:${revision.id}`,
      from: "docs" as const,
      kind: "Wiki passage",
      title: `Improve “${revision.quote.slice(0, 70)}”`,
      detail: said(
        revision.status === "working" ? "Writing" : revision.status === "failed" && "Did not finish",
        revision.page_title,
      ),
      repoName,
      need: NEED[revision.status],
      at: revision.created * 1000,
      open: () => go({ kind: "revision", repo, id: revision.id }),
    })),
    ...threads.flatMap(({ repo, repoName, inbox }) => [
      ...waitingDrafts(inbox).map((draft) => ({
        id: `${repo}:draft:${draft.id}`,
        from: "github" as const,
        kind: draft.kind === "question" ? "GitHub question" : "GitHub reply",
        title: draft.text,
        detail: said(draft.kind === "question" ? "Needs your answer" : "Not sent", `#${draft.thread}`),
        repoName,
        need: "needs" as const,
        at: Date.parse(draft.created) || 0,
        open: () => setReading({ repo, id: draft.id }),
      })),
      ...inbox.tickets
        .filter((ticket) => ticket.unread > 0)
        .map((ticket) => ({
          id: `${repo}:ticket:${ticket.id}`,
          from: "github" as const,
          kind: ticket.kind === "pull_request" ? "GitHub pull request" : "GitHub issue",
          title: ticket.title || String(ticket.thread),
          detail: said(`${ticket.unread} new ${ticket.unread === 1 ? "post" : "posts"}`, `#${ticket.thread}`),
          repoName,
          need: "needs" as const,
          at: Date.parse(ticket.updated) || 0,
          open: () => ticket.url && void backend.openExternal(ticket.url),
        })),
    ]),
  ].filter((i) => words.every((w) => [i.kind, i.title, i.detail, i.repoName].join(" ").toLowerCase().includes(w)));
  const lastSeen: BoardItem[] = seen.map((s) => ({
    id: `${s.repo}:${s.thread.id}`,
    from: s.thread.versions && "versions",
    kind: s.thread.versions ? `${s.thread.versions.ids.length} versions` : "",
    title: s.thread.title,
    detail: seenWords(s),
    repoName: s.repoName,
    need: s.thread.need,
    seen: true,
    at: Date.parse(s.thread.at) || 0,
    open: () => openSeen(s),
    archive: () => void archive(s.repo, idsOf(s.thread)),
  }));

  const Line = ({ row }: { row: Row }) => {
    const key = `${row.repo}:${row.task.id}`;
    const isOpen = expanded === key;
    return (
      <div key={key} className={isOpen ? "task-item is-open" : "task-item"}>
        <button
          type="button"
          className="task-row"
          aria-expanded={row.versions.length ? undefined : isOpen}
          onClick={() => (row.versions.length ? open(row) : setExpanded(isOpen ? null : key))}
        >
          <StatusMark status={row.need} />
          <span className="task-main">
            <span className="task-title">{row.title}</span>
            <span className="task-where">
              <span className={row.need === "needs" ? "task-what is-needs" : "task-what"}>{row.what}</span>
              {row.repoName}
              {row.placeTitle ? ` · ${row.placeTitle}` : ""}
              {tagsOf(row).map((t) => (
                <span key={t} className="task-tag">
                  #{t}
                </span>
              ))}
            </span>
          </span>
          <span className="task-age">{row.age}</span>
          <ChevronRight className="task-chev" aria-hidden="true" />
        </button>
        {isOpen && <TaskSteps row={row} onOpen={() => open(row)} onPlace={() => openPlace(row)} />}
      </div>
    );
  };

  const look = (at: string | undefined, archived = showsAway) =>
    go({ kind: "inbox", ...(at && { project: at }), ...(archived && { archived }) });
  // Only where there is nothing to see.
  const listed = showsAway ? archived.length : rows.length + seen.length;
  const says = listed
    ? ""
    : words.length
      ? `No task matches “${find.trim()}”.`
      : showsAway
        ? "Archive a thread from its card, or with a right click in the sidebar. Its conversation and branch are kept."
        : loading || count("needs")
          ? ""
          : "Ask about a paragraph or request a change on any page; your agent's answers and changes land here.";

  return (
    <div className="inbox">
      <Tabs value={showsAway ? "" : shown} onValueChange={show} className="inbox-tabs">
        <div className="inbox-head">
          <h1 className="inbox-title">
            {shown === "list" ? "List" : "Board"}
            {(showsAway || count("needs") > 0) && (
              <span className="two-tone">
                {" "}
                {showsAway ? "Archived" : `${count("needs")} ${count("needs") === 1 ? "needs" : "need"} your attention`}
              </span>
            )}
          </h1>
          <TabsList aria-label="View">
            <TabsTrigger value="board">
              <Columns3 />
              Board
            </TabsTrigger>
            <TabsTrigger value="list">
              <List />
              List
            </TabsTrigger>
          </TabsList>
        </div>

        {(several > 1 || allRows.length + allSeen.length > 0 || find) && (
          <div className="inbox-tags" role="group" aria-label="Find and filter tasks">
            {several > 1 && (
              <Pick icon={only ? <Folder /> : <Folders />} label={only ? only.repo.name : "All projects"} title="Whose board this is">
                <Choice on={!only} icon={<Folders />} label="All projects" onPick={() => look(undefined)} />
                {once.map((p) => {
                  const waits = p.all.reduce((n, r) => n + needsIn(r.path, data), 0);
                  return (
                    <Choice
                      key={projectKey(p.repo)}
                      on={p === only}
                      icon={<Folder />}
                      label={p.repo.name}
                      detail={waits ? `${waits} need you` : undefined}
                      onPick={() => look(projectKey(p.repo))}
                    />
                  );
                })}
              </Pick>
            )}
            <label className="inbox-find">
              <Search aria-hidden="true" />
              <Input
                type="search"
                value={find}
                onChange={(e) => setFind(e.target.value)}
                onKeyDown={(e) => e.key === "Escape" && find && (e.preventDefault(), setFind(""))}
                placeholder="Find a task"
                aria-label="Find a task"
              />
            </label>
            {allTags.map((t) => (
              <button
                key={t}
                type="button"
                className="inbox-tag"
                aria-pressed={tag === t}
                onClick={() => setTag(tag === t ? null : t)}
              >
                #{t}
              </button>
            ))}
            <button type="button" className="inbox-away" aria-pressed={!!showsAway} title={showsAway ? "Back to the board" : "Threads put away"} onClick={() => look(only && projectKey(only.repo), !showsAway)}>
              <Archive />
              Archived
            </button>
          </div>
        )}
        {says && <p className="inbox-sub">{says}</p>}

        {/* Its rows take the keyboard: the list as a whole is no stop of its own. */}
        <TabsContent value="list" className="inbox-list" tabIndex={-1}>
          {threadsWaiting > 0 && (
            <section className="inbox-group" aria-label="GitHub threads">
              <h2 className="inbox-group-head">
                GitHub threads <span className="inbox-n">{threadsWaiting}</span>
              </h2>
              {threads.flatMap(({ repo, repoName, inbox }) => [
                ...waitingDrafts(inbox).map((draft) => (
                  <div key={`${repo}:draft:${draft.id}`} className="task-row thread-draft">
                    <StatusMark status="needs" />
                    <div className="task-main">
                      <span className="task-title">
                        {draft.kind === "question" ? "A question for you on" : "A reply drafted on"} #{draft.thread}
                      </span>
                      <span className="task-where">
                        <span className="task-what is-needs">
                          {draft.kind === "question" ? "The agent needs an answer" : "Not sent: nothing reaches GitHub until you send it"}
                        </span>
                        {repoName}
                      </span>
                      <div className="thread-text note-md" ref={goesOn} tabIndex={0} role="region" aria-label="The draft">
                        <Markdown text={draft.text} />
                      </div>
                      <div className="thread-actions">
                        {draftActs(repo, draft)}
                      </div>
                    </div>
                    <span className="task-age">{ago(draft.created)}</span>
                  </div>
                )),
                ...inbox.tickets
                  .filter((t) => t.unread > 0)
                  .map((ticket) => (
                    <button
                      key={`${repo}:ticket:${ticket.id}`}
                      type="button"
                      className="task-row"
                      onClick={() => ticket.url && void backend.openExternal(ticket.url)}
                    >
                      <StatusMark status="needs" />
                      <span className="task-main">
                        <span className="task-title">{ticket.title || ticket.thread}</span>
                        <span className="task-where">
                          <span className="task-what is-needs">
                            {ticket.unread} new {ticket.unread === 1 ? "post" : "posts"}
                          </span>
                          {repoName} · {ticket.kind === "pull_request" ? "pull request" : "issue"} #{ticket.thread}
                        </span>
                      </span>
                      <span className="task-age">{ago(ticket.updated)}</span>
                      <ExternalLink className="task-chev" aria-hidden="true" />
                    </button>
                  )),
              ])}
            </section>
          )}
          {docRepos.length > 0 && (
            <section className="inbox-group" aria-label="Doc updates">
              <h2 className="inbox-group-head">
                Doc updates {docUpdates.length > 0 && <span className="inbox-n">{docUpdates.length}</span>}
                <span className="inbox-head-aside">
                  {watching ? "Reading threads as they end" : "Not reading new threads"}
                  <Button size="sm" variant="ghost" onClick={() => void setWatching(!watching)}>
                    {watching ? "Stop" : "Start"}
                  </Button>
                </span>
              </h2>
              {lessons.length > 0 && (
                <p className="inbox-lessons">
                  {lessons.length} {lessons.length === 1 ? "lesson" : "lessons"} written ·{" "}
                  {lessonThreads === 0
                    ? `no thread on ${lessons.length === 1 ? "its" : "their"} code read since`
                    : `${lessonThreads} later ${lessonThreads === 1 ? "thread" : "threads"} on ${lessons.length === 1 ? "its" : "their"} code, ${
                        lessonsHit === 0
                          ? `none hit ${lessons.length === 1 ? "it" : "one"} again`
                          : `${lessonsHit} ${lessonsHit === 1 ? "lesson" : "lessons"} hit again`
                      }`}
                </p>
              )}
              {docUpdates.map((row) => (
                <DocRow key={row.update.id} {...row} />
              ))}
              {docUpdates.length === 0 && (
                <p className="inbox-empty">
                  When a thread with your agent ends, what it taught that the docs lack shows up here as edits to
                  review. Most threads teach nothing new.
                </p>
              )}
              {docFixes.length + brokenDocs.length > 0 && (
                <details className="inbox-more inbox-broken">
                  <summary>
                    <ChevronRight className="task-chev" aria-hidden="true" />
                    {docFixes.length + brokenDocs.length}{" "}
                    {docFixes.length + brokenDocs.length === 1 ? "document points" : "documents point"} at code that
                    moved or is gone
                  </summary>
                  {docFixes.map((row) => (
                    <DocRow key={row.update.id} {...row} />
                  ))}
                  {brokenDocs.map(({ repo, repoName, doc }) => (
                    <div key={`${repo}:${doc.path}`} className="task-row doc-thread">
                      <span className="status-mark" role="img" aria-label="Document">
                        <FileText />
                      </span>
                      <span className="task-main">
                        <span className="task-title">{doc.path}</span>
                        <span className="task-where">
                          {repoName} · {doc.references} {doc.references === 1 ? "reference" : "references"}
                        </span>
                      </span>
                      <Button size="sm" variant="ghost" onClick={() => void fixDoc(repo, doc.path)}>
                        Fix
                      </Button>
                    </div>
                  ))}
                </details>
              )}
              {unread.length > 0 && (
                <details className="inbox-more">
                  <summary>
                    <ChevronRight className="task-chev" aria-hidden="true" />
                    {unread.length} earlier {unread.length === 1 ? "thread" : "threads"} not read yet
                  </summary>
                  {unread.map(({ repo, repoName, thread }) => (
                    <div key={`${repo}:${thread.key}`} className="task-row doc-thread">
                      <span className="status-mark" role="img" aria-label="Ended thread">
                        <MessageSquare />
                      </span>
                      <span className="task-main">
                        <span className="task-title">{thread.title}</span>
                        <span className="task-where">
                          {repoName} · {threadSource(thread.source)} · {thread.requests}{" "}
                          {thread.requests === 1 ? "request" : "requests"}
                        </span>
                      </span>
                      <span className="task-age">{ago(thread.updated)}</span>
                      <Button size="sm" variant="ghost" onClick={() => void readThread(repo, thread)}>
                        Look for doc edits
                      </Button>
                    </div>
                  ))}
                </details>
              )}
            </section>
          )}
          {proposals.length > 0 && (
            <section className="inbox-group" aria-label="Wiki proposals">
              <h2 className="inbox-group-head">
                Wiki proposals <span className="inbox-n">{proposals.length}</span>
              </h2>
              {proposals.map(({ repo, repoName, revision }) => (
                <button
                  key={revision.id}
                  type="button"
                  className="task-row"
                  onClick={() => go({ kind: "revision", repo, id: revision.id })}
                >
                  <StatusMark
                    status={revision.status === "needs_review" ? "needs" : revision.status === "failed" ? "failed" : "working"}
                  />
                  <span className="task-main">
                    <span className="task-title">Improve “{revision.quote.slice(0, 70)}”</span>
                    <span className="task-where">
                      <span className={revision.status === "needs_review" ? "task-what is-needs" : "task-what"}>
                        {revision.status === "needs_review"
                          ? "Review the paragraph"
                          : revision.status === "working"
                            ? "Writing"
                            : "Did not finish"}
                      </span>
                      {repoName} · {revision.page_title} · {agentName(revision.agent)}
                    </span>
                  </span>
                  <span className="task-age">{ago(new Date(revision.created * 1000).toISOString())}</span>
                  <ChevronRight className="task-chev" aria-hidden="true" />
                </button>
              ))}
            </section>
          )}
          {GROUPS.map((g) => {
            const group = rows.filter((r) => r.need === g.key);
            const last = seen.filter((s) => s.thread.need === g.key);
            if (!group.length && !last.length) return null;
            return (
              <section key={g.key} className="inbox-group" aria-label={g.label}>
                <h2 className="inbox-group-head">
                  {g.label} <span className="inbox-n">{group.length + last.length}</span>
                </h2>
                {group.map((r) => Line({ row: r }))}
                {last.map((s) => (
                  <button key={`${s.repo}:${s.thread.id}`} type="button" className="task-row" title="Its project is not open; this opens it" onClick={() => openSeen(s)}>
                    <StatusMark status={s.thread.need} still />
                    <span className="task-main">
                      <span className="task-title">{s.thread.title}</span>
                      <span className="task-where">
                        <span className="task-what">{seenSays(s.thread)}</span>
                        {s.repoName}
                      </span>
                    </span>
                    <span className="task-age">{ago(s.thread.at)}</span>
                    <ChevronRight className="task-chev" aria-hidden="true" />
                  </button>
                ))}
              </section>
            );
          })}
        </TabsContent>

        <TabsContent value="board" className="board">
          <Board
            rows={rows}
            every={everyRow}
            items={[...items, ...lastSeen]}
            words={words}
            open={open}
            archive={(row) => void archive(row.repo, row.ids)}
            repos={repos}
            project={only?.repo.path}
          />
        </TabsContent>

        {showsAway && <div className="inbox-list inbox-group">
          {archived.map((a) => (
            <div key={`${a.repo}:${a.ids[0]}`} className="task-row doc-thread">
              <StatusMark status={a.need} />
              <button type="button" className="task-main" onClick={a.open}>
                <span className="task-title">{a.title}</span>
                <span className="task-where">
                  {a.repoName} · {a.what}
                </span>
              </button>
              <Button size="sm" variant="ghost" title="Back to the board and the sidebar" onClick={() => archiveThread(a.repo, a.ids, false)}>
                Restore
              </Button>
              <span className="task-age">{ago(a.at)}</span>
              <span aria-hidden="true" />
            </div>
          ))}
        </div>}
      </Tabs>
      {reading && read && (
        <Dialog open onOpenChange={(is) => !is && setReading(null)}>
          <DialogContent className="add-dialog draft-dialog">
            <DialogHeader>
              <DialogTitle>
                {read.kind === "question" ? "A question for you on" : "A reply drafted on"} #{read.thread}
              </DialogTitle>
              <DialogDescription>
                {read.kind === "question" ? "The agent needs an answer." : "Nothing reaches GitHub until you send it."}
              </DialogDescription>
            </DialogHeader>
            <div className="draft-text note-md" ref={goesOn} tabIndex={0} role="region" aria-label="The draft"><Markdown text={read.text} /></div>
            <DialogFooter>{draftActs(reading.repo, read)}</DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

/** A task's steps, opened in place in the list: the only place besides its
 *  own view that shows them. */
function TaskSteps({ row, onOpen, onPlace }: { row: Row; onOpen: () => void; onPlace: () => void }) {
  const { go, data } = useStore();
  const { events, missing, running, saying, doing } = useTaskEvents(row.repo, row.task.id);
  return (
    <div className="task-steps">
      <StepList
        className="ag-steps inbox-steps"
        events={events} saying={saying} doing={doing}
        missing={missing}
        running={running}
        waiting={`${agentName(row.task.agent)} is reading the request`}
        since={row.task.started}
        onPage={(page) => go({ kind: "page", repo: row.repo, page })}
      />
      <div className="task-steps-acts">
        <Button size="sm" onClick={onOpen}>
          {row.task.status === "needs_review" ? "Review the change" : !isAnswer(row.task, data[row.repo]?.notes?.annotations ?? []) ? "Open the task" : "Open the answer"}
        </Button>
        {row.placeTitle && (
          <Button size="sm" variant="ghost" onClick={onPlace}>
            Open {row.place.kind === "file" ? "the file" : "its page"}
          </Button>
        )}
        <span className="task-steps-where">{row.where}</span>
      </div>
    </div>
  );
}
