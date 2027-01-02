import { toast } from "sonner";
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { listen } from "@/lib/backend";
import { AccountsDialog } from "@/components/app/AccountsDialog";
import { OpenProjectDialog } from "@/components/app/OpenProject";
import { AgentPanel, agentWidth } from "@/components/app/AgentPanel";
import { ContextPane } from "@/components/app/ContextPane";
import { PaneEdge, fileWidth, sideWidth } from "@/components/app/PaneEdge";
import { Guard, ReportDialog } from "@/components/app/Report";
import { AppSidebar } from "@/components/app/AppSidebar";
import { SidebarResizer } from "@/components/app/SidebarResizer";
import { PythonDialog } from "@/components/app/PythonDialog";
import { CheckoutBanner, NewWorktreeDialog, checkoutLabel } from "@/components/app/Checkouts";
import { TaskLine, TaskTools, TaskView } from "@/components/app/TaskPane";
import { ArchivedThreads } from "@/lib/archive";
import { WaitingMessages } from "@/lib/followUp";
import { WaitingThreads } from "@/lib/sending";
import { taskTitle, versionsOf } from "@/lib/model";
import { pageName } from "@/lib/takes";
import { CommandPalette } from "@/components/app/CommandPalette";
import { OutlinePalette } from "@/components/app/OutlinePalette";
import { ForkDialog } from "@/components/app/NewTask";
import { StartScreen } from "@/components/app/StartView";
import { ShortcutsDialog } from "@/components/app/Shortcuts";
import { InboxView } from "@/components/app/InboxView";
import { ReplayView } from "@/components/app/ReplayView";
import { ReviewView } from "@/components/app/ReviewView";
import { TakesView } from "@/components/app/TakesView";
import { RevisionView } from "@/components/app/RevisionView";
import { DocUpdateView } from "@/components/app/DocUpdateView";
import { FileTabs, tabOf } from "./components/app/FileTabs";
import { WebPage } from "./components/app/WebPage";
import { placeOf, WEB } from "./lib/openFiles";
import { DocTools, FileScreen } from "@/components/app/FileView";
import { Opening, Welcome } from "@/components/app/Screens";
import { Toolbar, type Mode } from "@/components/app/Toolbar";
import { WikiView } from "@/components/app/WikiView";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SidebarProvider } from "@/components/ui/sidebar";
import { useInSight } from "@/hooks/use-box";
import { useSidebarWidth, useWindowWidth } from "@/hooks/use-sidebar-width";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { closeAgent, showAgent, toggleAgent, useAgent } from "@/lib/agent";
import { contextFits, sidebarAsked, toggleContext, toggleSidebar, useChangesOpen, useContextPane, useSidebarShown } from "@/lib/panes";
import { toggleTypewriter } from "@/lib/look";
import { FindBar } from "@/components/app/FindBar";
import { warmPages } from "@/lib/pageCache";
import { showingView } from "@/lib/scrollMemory";
import { openReport } from "@/lib/report";
import { lookForUpdate, watchForUpdates } from "@/lib/update";
import { stepZoom } from "@/lib/zoom";
import { branchOf, useShown } from "@/lib/places";
import { StoreProvider, repoPath, useStore } from "@/lib/store";
import { UncommittedView } from "@/components/app/UncommittedView";

/** The page's scroll. A new page starts at its top; the worktree's pane
 *  above it stays mounted, so its draft and open steps survive the move. */
function PageScroll({ at, children }: { at: string; children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    root.current?.querySelector("[data-slot=scroll-area-viewport]")?.scrollTo(0, 0);
  }, [at]);
  return (
    <ScrollArea ref={root} className="main-scroll">
      {children}
    </ScrollArea>
  );
}

function PageScreen({
  repo,
  page,
  mode,
  file,
  line,
  checkout,
}: {
  repo: string;
  page: string;
  mode: Mode;
  file?: string;
  line?: number;
  checkout?: string;
}) {
  const { repos, data, setPalette, go, checkouts, open } = useStore();
  const agent = useAgent();
  const entry = repos.find((r) => r.path === repo);
  const d = data[repo];
  const { unread } = useShown(repo, checkout);
  // The path bar's slots, which the view shown fills.
  const [tools, setTools] = useState<HTMLElement | null>(null);
  const [trail, setTrail] = useState<HTMLElement | null>(null);
  // Shown from last time without a service yet: start it.
  const needsStart = entry?.status === "stopped" && !!d?.snapshot;
  useEffect(() => {
    if (needsStart) open(repo);
  }, [needsStart, open, repo]);
  if (!entry) return <Welcome />;
  // The outline seen last time opens at once while the service starts.
  const fromLastTime = entry.status !== "ready" && !!d?.tree && entry.status !== "failed";
  if ((entry.status !== "ready" && !fromLastTime) || !d?.tree) {
    return (
      <>
        <Toolbar parts={[entry.name]} />
        <Opening repo={entry.status === "ready" && d?.error ? { ...entry, status: "failed", error: d.error } : entry} />
      </>
    );
  }
  const docs = d.tree.docs ?? [];
  // The desktop app shows the repository's own documents; the pages CodeNib
  // writes (the Wiki) and its Architecture drawing belong to the online
  // product. A bookmark or link to one of those opens the README instead.
  const pageId =
    (page && docs.some((doc) => doc.id === page) ? page : "") ||
    docs.find((doc) => doc.path === "README.md")?.id ||
    docs[0]?.id ||
    "";
  const doc = docs.find((x) => x.id === pageId);
  const title = doc?.title ?? pageId;
  // A file is opened from the repository's tree in the sidebar; there is no
  // Files view.
  // In another checkout a document is that checkout's own file, too.
  const shown =
    mode === "files" && file
      ? file
      : checkout && !unread && doc && doc.source !== "github_wiki"
        ? doc.path
        : undefined;
  // A document has its tab among the open files.
  const tab = shown ?? (doc && tabOf(doc));
  const other = checkouts[repo]?.find((c) => c.key === checkout);
  // The task beside the file names itself, and the worktree is its own.
  const itsTask = !!other?.task && agent.open && agent.talks[repo] === other.task;
  const head =
    checkout && !itsTask
      ? [entry.name, branchOf(checkout) ?? (other ? checkoutLabel(other, d.notes) : "Checkout")]
      : [entry.name];
  const parts = pageId ? [...head, title] : head;
  if (file === WEB && mode === "files")
    return (
      <>
        <Toolbar parts={[...head, "Web page"]} onCrumb={(i) => i === 0 && go({ kind: "start", repo })} />
        <FileTabs repo={repo} file={WEB} checkout={checkout} />
        <WebPage key={placeOf(repo, checkout)} repo={repo} checkout={checkout} />
      </>
    );
  const pickCrumb = (i: number) => {
    if (i === 0) return go({ kind: "start", repo });
    if (i >= head.length) setPalette({ open: true });
  };
  // A file's path opens its symbols; where it has none to list, the file
  // search on its folder.
  const pickPath = () => {
    if (!shown) return;
    const folder = shown.split("/").slice(0, -1).join("/");
    const symbols = mode === "files" && !/\.(md|markdown|mdx)$/i.test(shown);
    setPalette({ open: true, mode: symbols ? "outline" : "files", query: folder ? `${folder}/` : "" });
  };
  // A worktree's banner and task scroll with the page, so reading the page
  // moves them out of the way instead of leaving it a strip below them.
  const about = checkout ? (
    <CheckoutBanner
      repo={repo}
      checkout={checkout}
      page={shown ? (docs.find((x) => x.path === shown)?.id ?? "") : pageId}
      open={!!shown}
    />
  ) : null;
  const working = other?.task && !itsTask ? <TaskLine repo={repo} taskId={other.task} /> : null;
  return (
    <>
      <Toolbar
        parts={parts}
        onCrumb={pickCrumb}
        path={shown}
        within={shown && head[1]}
        onPath={pickPath}
        trail={setTrail}
      />
      {tab && (
        <FileTabs repo={repo} file={tab} checkout={checkout} tools={shown ? setTools : undefined}>
          {!shown && doc && doc.source !== "github_wiki" && <DocTools repo={repo} file={doc.path} checkout={checkout} />}
        </FileTabs>
      )}
      {shown ? (
          <div className="file-sides">
            <FileScreen
              repo={repo}
              file={shown}
              line={line}
              checkout={checkout}
              tools={tools}
              trail={trail}
              banner={working}
              about={about}
            />
          </div>
      ) : (
      <div className="file-sides">
      <PageScroll at={`${mode}:${pageId}`}>
        {about}
        {working}
        <Fragment key={`${mode}:${pageId}`}>
        {pageId ? (
          <WikiView
            key={`${repo}:${pageId}`}
            repo={repo}
            pageId={pageId}
            onReview={(task) => go({ kind: "review", repo, task })}
          />
        ) : (
          <div className="empty-state">
            <h2>{entry.name}</h2>
            <p>
              This project has no documents of its own yet. Open a file from the sidebar, or press ⌘K to find one.
            </p>
          </div>
        )}
        </Fragment>
      </PageScroll>
      </div>
      )}
    </>
  );
}

/** A thread the list does not have: it was deleted, or the list is behind.
 *  Look once more, and only then leave its page. That is told only when it
 *  went while the person had it before them. */
function useGone(repo: string, task: string, listed: boolean, missing: boolean) {
  const { refreshNotes, leaveThread } = useStore();
  const still = useRef(missing);
  still.current = missing;
  const had = useRef("");
  if (listed) had.current = task;
  useEffect(() => {
    if (!missing) return;
    let left = false;
    let timer = 0;
    const look = async () => {
      const came = await refreshNotes(repo);
      if (left) return;
      // The new list is drawn first.
      timer = window.setTimeout(() => {
        if (!still.current) return;
        if (!came) return void look();
        if (had.current === task) toast("This thread was deleted");
        leaveThread(repo, task);
      }, came ? 50 : 2000);
    };
    void look();
    return () => {
      left = true;
      window.clearTimeout(timer);
    };
  }, [missing, repo, task, refreshNotes, leaveThread]);
}

function TaskScreen({ repo, task, inside }: { repo: string; task: string; inside?: string }) {
  const { repos, data, open, go } = useStore();
  const entry = repos.find((r) => r.path === repo);
  const notes = data[repo]?.notes;
  const shown = notes?.tasks.find((t) => t.id === task);
  const [tools, setTools] = useState<HTMLElement | null>(null);
  // Its name is known from last time while the service starts.
  const title = shown
    ? taskTitle(shown, notes?.annotations ?? [])
    : (data[repo]?.recent?.find((t) => t.id === task)?.title ?? "Task");
  // A thread chosen from last time's list: start its repository.
  const needsStart = entry?.status === "stopped";
  useEffect(() => {
    if (needsStart) open(repo);
  }, [needsStart, open, repo]);
  const missing = entry?.status === "ready" && !!notes && !shown;
  useGone(repo, task, !!shown, missing);
  if (!entry) return <Welcome />;
  const bar = <Toolbar parts={[entry.name, title]} tools={setTools} onCrumb={(i) => i === 0 && go({ kind: "start", repo })} />;
  if (entry.status !== "ready" || !notes || missing)
    return (
      <>
        {bar}
        <Opening repo={entry} />
      </>
    );
  return (
    <>
      {bar}
      <TaskTools.Provider value={tools}>
        <TaskView key={task} repo={repo} taskId={task} inside={inside ?? null} />
      </TaskTools.Provider>
    </>
  );
}

function ReviewScreen({ repo, task }: { repo: string; task: string }) {
  const { repos, data } = useStore();
  const [tools, setTools] = useState<HTMLElement | null>(null);
  const entry = repos.find((r) => r.path === repo);
  const notes = data[repo]?.notes;
  const listed = !!notes?.tasks.some((t) => t.id === task);
  const missing = entry?.status === "ready" && !!notes && !listed;
  useGone(repo, task, listed, missing);
  if (!entry) return <Welcome />;
  if (entry.status !== "ready" || !notes || missing)
    return (
      <>
        <Toolbar parts={[entry.name]} />
        <Opening repo={entry} />
      </>
    );
  return (
    <>
      <Toolbar parts={[entry.name, "Review the change"]} tools={setTools} />
      <ScrollArea className="main-scroll">
        <ReviewView key={task} repo={repo} taskId={task} tools={tools} />
      </ScrollArea>
    </>
  );
}

function VersionsScreen({ repo, card }: { repo: string; card: string }) {
  const { repos, data } = useStore();
  const [tools, setTools] = useState<HTMLElement | null>(null);
  const entry = repos.find((r) => r.path === repo);
  if (!entry) return <Welcome />;
  if (entry.status !== "ready" || !data[repo]?.notes)
    return (
      <>
        <Toolbar parts={[entry.name]} />
        <Opening repo={entry} />
      </>
    );
  return (
    <>
      <Toolbar parts={[entry.name, pageName(versionsOf(data[repo]!.notes!.tasks, card), data[repo]!.notes!.annotations)]} tools={setTools} />
      <ScrollArea className="main-scroll">
        <TakesView key={card} repo={repo} card={card} tools={tools} />
      </ScrollArea>
    </>
  );
}

function UncommittedScreen({ repo }: { repo: string }) {
  const { repos, data } = useStore();
  const [tools, setTools] = useState<HTMLElement | null>(null);
  const entry = repos.find((r) => r.path === repo);
  if (!entry) return <Welcome />;
  if (entry.status !== "ready" || !data[repo]?.notes)
    return (
      <>
        <Toolbar parts={[entry.name]} />
        <Opening repo={entry} />
      </>
    );
  return (
    <>
      <Toolbar parts={[entry.name, "Changes"]} tools={setTools} />
      <ScrollArea className="main-scroll">
        <UncommittedView repo={repo} tools={tools} />
      </ScrollArea>
    </>
  );
}

/** A change proposed to a document: what to do with it stands in the bar, as
 *  on a review. */
function ProposalScreen({ called, children }: { called: string; children: (tools: HTMLElement | null) => ReactNode }) {
  const [tools, setTools] = useState<HTMLElement | null>(null);
  return (
    <>
      <Toolbar parts={["Board", called]} tools={setTools} />
      <ScrollArea className="main-scroll">{children(tools)}</ScrollArea>
    </>
  );
}

function ReplayScreen({ repo, file }: { repo: string; file?: string }) {
  const { repos, data, go } = useStore();
  const entry = repos.find((r) => r.path === repo);
  if (!entry) return <Welcome />;
  return (
    <>
      <Toolbar parts={[entry.name, "Time machine"]} onCrumb={(i) => i === 0 && go({ kind: "start", repo })} />
      {entry.status === "ready" && data[repo]?.info ? <ReplayView key={file ?? ""} repo={repo} file={file} /> : <Opening repo={entry} />}
    </>
  );
}

function Shell() {
  const { view, go, goBack, goForward, setPalette, palette, openAdd, openFromGitHub, setAccountsOpen, startTask, setShortcutsOpen } =
    useStore();
  // Back and Forward come back to where the page was scrolled.
  useEffect(() => showingView(JSON.stringify(view)), [view]);
  const agentOpen = useAgent().open;
  const mainRef = useRef<HTMLElement>(null);
  const findRoot = useCallback(() => mainRef.current, []);
  useInSight(mainRef);
  const sidebarShown = useSidebarShown();
  // The task beside a file, from the keys and the menu: show or hide it
  // without taking the cursor there (⌘L is for asking).
  const toggleTaskPane = useCallback(() => (agentOpen ? closeAgent() : showAgent()), [agentOpen]);

  // A key the window handled may reach the menu bar too; its menu event is
  // then the same action again (twice would undo a toggle), so it is skipped.
  const keyAt = useRef(0);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      keyAt.current = Date.now();
      const key = e.key.toLowerCase();
      // ⌘\ the sidebar, ⌥⌘\ the task pane. By the key's place,
      // since ⌥ changes the character it types. ⌥⌘B, an
      // editor's own key for its second side bar, the docs and files.
      if (e.code === "KeyB" && e.altKey) {
        e.preventDefault();
        toggleContext();
        return;
      }
      if (e.code === "Backslash" && !e.shiftKey) {
        e.preventDefault();
        if (e.altKey) toggleTaskPane();
        else toggleSidebar();
        return;
      }
      const brace = e.shiftKey && !e.altKey && (e.code === "BracketLeft" || e.code === "BracketRight");
      if (brace || (e.altKey && (key === "arrowdown" || key === "arrowup"))) {
        // The next or previous task as the sidebar lists them, by Delta's own
        // keys (⇧⌘[ and ⇧⌘]) or ⌥⌘↑ and ⌥⌘↓.
        e.preventDefault();
        const rows = [...document.querySelectorAll<HTMLElement>(".sb-task[data-task]")];
        if (!rows.length) return;
        const at = rows.findIndex((r) => r.dataset.current === "yes" || r.dataset.inside === "yes");
        const step = key === "arrowdown" || e.code === "BracketRight" ? 1 : -1;
        const next = rows[at < 0 ? (step > 0 ? 0 : rows.length - 1) : (at + step + rows.length) % rows.length];
        next.click();
        next.scrollIntoView({ block: "nearest" });
        return;
      }
      if (key === "r" && e.shiftKey && !e.altKey && (view.kind === "task" || view.kind === "review")) {
        // The task and the review of its change, by Delta's own key.
        e.preventDefault();
        go({ kind: view.kind === "task" ? "review" : "task", repo: view.repo, task: view.task });
      } else if (key === "h" && e.shiftKey && !e.altKey && "repo" in view) {
        e.preventDefault();
        if (view.kind !== "replay") go({ kind: "replay", repo: view.repo, ...(view.kind === "files" && view.file ? { file: view.file } : {}) });
        else if (!goBack()) go({ kind: "start", repo: view.repo });
      } else if (key === "k") {
        e.preventDefault();
        setPalette({ open: !palette.open });
      } else if (key === "p" && !e.shiftKey) {
        e.preventDefault();
        setPalette({ open: true, mode: "files" });
      } else if (key === "t" && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        setPalette({ open: true, mode: "tasks" });
      } else if (key === "j" && !e.shiftKey && view.kind === "files" && view.file) {
        e.preventDefault();
        setPalette({ open: true, mode: "outline" });
      } else if (key === "n" && !e.shiftKey) {
        e.preventDefault();
        startTask();
      } else if (key === "[") {
        e.preventDefault();
        goBack();
      } else if (key === "]") {
        e.preventDefault();
        goForward();
      } else if (key === "i" && !e.shiftKey) {
        e.preventDefault();
        go({ kind: "inbox" });
      } else if (key === "l" && !e.shiftKey && "repo" in view) {
        e.preventDefault();
        // A task and the start screen have the box in view already.
        if (view.kind === "task" || view.kind === "start") window.dispatchEvent(new Event("codenib:focus-box"));
        else if (view.kind === "review") go({ kind: "task", repo: view.repo, task: view.task });
        else toggleAgent();
      } else if (key === "/" && !e.defaultPrevented) {
        e.preventDefault();
        setShortcutsOpen(true);
      } else if (key === "o" && e.shiftKey) {
        e.preventDefault();
        openFromGitHub();
      } else if (key === "o") {
        e.preventDefault();
        openAdd();
      } else if (key === ",") {
        e.preventDefault();
        setAccountsOpen(true);
      } else if (key === "=" || key === "+" || key === "-" || key === "0") {
        e.preventDefault();
        const level = stepZoom(key === "0" ? 0 : key === "-" ? -1 : 1);
        toast(`Text size ${Math.round(level * 100)}%`, { id: "zoom", duration: 1200 });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [palette.open, setPalette, openAdd, openFromGitHub, setAccountsOpen, startTask, setShortcutsOpen, go, goBack, goForward, view, agentOpen, toggleTaskPane]);

  useEffect(watchForUpdates, []);

  // File ▸ Add a Repository… and Open from GitHub… in the menu bar.
  useEffect(() => {
    let stop: (() => void) | undefined;
    let gone = false;
    void listen<string>("codenib://menu", (id) => {
      if (Date.now() - keyAt.current < 400) return;
      if (id === "check-updates") void lookForUpdate(true);
      else if (id === "add-repository") openAdd();
      else if (id === "open-from-github") openFromGitHub();
      else if (id === "new-task") startTask();
      else if (id === "search") setPalette({ open: true });
      else if (id === "find-file") setPalette({ open: true, mode: "files" });
      else if (id === "inbox") go({ kind: "inbox" });
      else if (id === "go-back") goBack();
      else if (id === "go-forward") goForward();
      else if (id === "toggle-sidebar") toggleSidebar();
      else if (id === "toggle-task-pane") toggleTaskPane();
      else if (id === "zoom-in" || id === "zoom-out" || id === "zoom-reset") {
        const level = stepZoom(id === "zoom-reset" ? 0 : id === "zoom-out" ? -1 : 1);
        toast(`Text size ${Math.round(level * 100)}%`, { id: "zoom", duration: 1200 });
      } else if (id === "typewriter") toggleTypewriter();
      else if (id.startsWith("find")) window.dispatchEvent(new CustomEvent("codenib:find", { detail: id }));
      else if (id === "pin-task" || id === "archive-task" || id === "tag-task" || id === "rename-task")
        window.dispatchEvent(new CustomEvent("codenib:task-action", { detail: id }));
      else if (id === "next-task" || id === "previous-task")
        // The same step as ⌥⌘↓ and ⌥⌘↑, which knows the task in view.
        window.dispatchEvent(
          new KeyboardEvent("keydown", { key: id === "next-task" ? "ArrowDown" : "ArrowUp", metaKey: true, altKey: true }),
        );
      else if (id === "shortcuts") setShortcutsOpen(true);
      else if (id === "report-problem") openReport("");
    })
      .then((unlisten) => (gone ? unlisten() : (stop = unlisten)))
      .catch(() => undefined);
    return () => {
      gone = true;
      stop?.();
    };
  }, [openAdd, openFromGitHub, startTask, setPalette, go, goBack, goForward, setShortcutsOpen, agentOpen, toggleTaskPane]);

  // Fetch the repository's documents while idle, so opening one is instant.
  const { data, call, repos } = useStore();
  const warmRepo = "repo" in view ? view.repo : undefined;
  const warmTree = warmRepo ? data[warmRepo]?.tree : undefined;
  const warmId = warmRepo ? data[warmRepo]?.info?.id : undefined;
  useEffect(() => {
    if (!warmRepo || !warmTree || !warmId) return;
    const d = data[warmRepo];
    const ids = (warmTree.docs ?? []).map((doc) => doc.id).slice(0, 40);
    const paths = ids.map((id) => repoPath(d, `/wiki/${encodeURIComponent(id)}`)).filter((p): p is string => !!p);
    return warmPages(call, warmRepo, paths);
    // Once per repository and outline, not on every change of its data.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [warmRepo, warmTree, warmId, call]);

  const sidebar = useSidebarWidth();
  const talks = useAgent().talks;
  // A review is read on its own; the conversation is a key away.
  const besideTask = agentOpen && "repo" in view && !["task", "start", "review", "versions", "replay"].includes(view.kind);
  // Opened from a conversation, a file or a page lies over its right side and
  // the conversation stays as it was. With none open before, the task is a
  // pane beside what is read.
  const cameFrom = useRef("");
  if (view.kind === "task") cameFrom.current = view.task;
  else if (view.kind === "start" || view.kind === "home" || view.kind === "inbox") cameFrom.current = "";
  const over = besideTask && "repo" in view && !!cameFrom.current && talks[view.repo] === cameFrom.current;
  // Esc puts away what was opened over a conversation, as it does its changes;
  // in the code, Esc is the editor's.
  const under = over && "repo" in view ? view.repo : "";
  useEffect(() => {
    if (!under) return;
    const back = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if ((e.target as HTMLElement).closest?.("input, textarea, [contenteditable=true]")) return;
      if (document.querySelector("[role=dialog], [role=menu]")) return;
      e.preventDefault();
      go({ kind: "task", repo: under, task: cameFrom.current });
    };
    window.addEventListener("keydown", back);
    return () => window.removeEventListener("keydown", back);
  }, [under, go]);
  // The docs and files stand on the right while there is room left to read in.
  const own = "repo" in view && !!repos.find((r) => r.path === view.repo)?.home;
  const hasContext = !own && (view.kind === "start" || view.kind === "page" || view.kind === "files" || view.kind === "review");
  // Where there is not, asking for them puts the sidebar away meanwhile: the
  // window's panes stand side by side and none covers another.
  const changesOpen = useChangesOpen();
  const across = useWindowWidth() - sideWidth();
  const enough = view.kind === "files" ? 420 : 600;
  const task = view.kind === "task" ? 320 + fileWidth() - enough : !besideTask ? 0 : over ? 320 + fileWidth() - enough : agentWidth();
  // A file, or its changes, beside a conversation: that needs its column too.
  const fits = (view.kind === "task" && !changesOpen) || across - (sidebarAsked() ? sidebar.width : 0) - task >= enough;
  contextFits(fits, besideTask && !over && across - task < enough);
  const context = useContextPane(fits);

  return (
    <div className="app-window">
      <SidebarProvider
        className="window-body"
        data-sidebar-shown={sidebarShown ? "yes" : "no"}
        data-context={hasContext && context ? "yes" : undefined}
        data-over={over ? "yes" : undefined}
        style={{ "--sidebar-width": `${sidebar.width}px`, "--left": sidebarShown ? `${sidebar.width}px` : "0px" } as React.CSSProperties}
      >
        {sidebarShown && (
          <>
            <Guard at="sidebar">
              <AppSidebar />
            </Guard>
            <SidebarResizer {...sidebar} />
          </>
        )}
        {/* The task keeps its place beside the sidebar; what is opened from it
            comes and goes on its right. */}
        {besideTask && (
          <Guard at={`${view.repo} ${talks[view.repo] ?? ""}`}>
            <AgentPanel key={view.repo} repo={view.repo} wide={over} />
          </Guard>
        )}
        <main className="window-main" ref={mainRef} data-over={over ? "yes" : undefined}>
          {over && <PaneEdge pane="file" />}
          <FindBar root={findRoot} />
          <Guard at={JSON.stringify(view)}>
            {view.kind === "start" && <StartScreen repo={view.repo} />}
            {(view.kind === "page" || view.kind === "files") && (
              <PageScreen
                repo={view.repo}
                page={view.page}
                mode={view.kind}
                file={view.kind === "files" ? view.file : undefined}
                line={view.kind === "files" ? view.line : undefined}
                checkout={view.checkout}
              />
            )}
            {view.kind === "inbox" && (
              <>
                <Toolbar parts={view.archived ? ["Board", "Archived"] : ["Board"]} />
                <ScrollArea className="main-scroll">
                  <InboxView project={view.project} away={view.archived} />
                </ScrollArea>
              </>
            )}
            {view.kind === "review" && <ReviewScreen repo={view.repo} task={view.task} />}
            {view.kind === "versions" && <VersionsScreen repo={view.repo} card={view.card} />}
            {view.kind === "task" && <TaskScreen repo={view.repo} task={view.task} inside={view.inside} />}
            {view.kind === "replay" && <ReplayScreen repo={view.repo} file={view.file} />}
            {view.kind === "uncommitted" && <UncommittedScreen repo={view.repo} />}
            {view.kind === "revision" && (
              <ProposalScreen called="Improve this passage">
                {(tools) => <RevisionView key={view.id} repo={view.repo} id={view.id} tools={tools} />}
              </ProposalScreen>
            )}
            {view.kind === "docupdate" && (
              <ProposalScreen called="Doc updates">
                {(tools) => <DocUpdateView key={view.id} repo={view.repo} id={view.id} tools={tools} />}
              </ProposalScreen>
            )}
            {view.kind === "home" && (
              <>
                <Toolbar parts={["CodeNib"]} />
                <Welcome />
              </>
            )}
          </Guard>
        </main>
        {hasContext && context && (
          <Guard at={view.repo}>
            <ContextPane repo={view.repo} task={view.kind === "review" ? view.task : over ? talks[view.repo] ?? undefined : undefined} />
          </Guard>
        )}
      </SidebarProvider>
    </div>
  );
}

export default function App() {
  return (
    <Guard at="app">
      <StoreProvider>
        <TooltipProvider delayDuration={400}>
          <Shell />
          <CommandPalette />
          <OutlinePalette />
          <WaitingMessages />
          <ArchivedThreads />
          <WaitingThreads />
          <ForkDialog />
          <ShortcutsDialog />
          <OpenProjectDialog />
          <NewWorktreeDialog />
          <AccountsDialog />
          <PythonDialog />
          <ReportDialog />
          {/* Over the bar at the foot of a page, whose keys it would cover. */}
          <Toaster position="bottom-right" offset={{ right: 16, bottom: 48 }} />
        </TooltipProvider>
      </StoreProvider>
    </Guard>
  );
}
