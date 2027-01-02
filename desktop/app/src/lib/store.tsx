// The window's state: the repositories the person added, each one's data
// from its local service, and what the window shows.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { markHistoryNav } from "./scrollMemory";
import { toast } from "sonner";
import {
  backend,
  hostOf,
  isAgent,
  isBusy,
  listen,
  message,
  type AgentStatus,
  type CheckoutView,
  type GitHubStatus,
  type HostView,
  type Overlay,
  type Progress,
  type RepoView,
  type Setup,
  type WriterId,
} from "./backend";
import { arranged, useMachines } from "./machines";
import { deriveFileAreas, type FileAreas, type FileEdge, type FileNode, type MapArea } from "./areas";
import { isDocPage, recentThreads, type DocUpdates, type NotesState, type Card, type RecentThread, type RepoInfo, type Revision, type Task, type ThreadsInbox, type Tree } from "./model";
import { agentState, dropDeletedTalk, showAgent, talkTo } from "./agent";
import { branchOf } from "./places";
import { apiEvent, track, usageEnabled, viewEvent } from "./usage";
import { moveThread, newThread } from "./newThreads";

/** `checkout`: another checkout of the repository (a key) or a branch
 *  (`branch:name`), whose files are shown; absent for the Wiki source. */
export type View =
  | { kind: "home" }
  /** The board: of every project, or of the one named (by `projectKey`); or
   *  what was archived from it. */
  | { kind: "inbox"; project?: string; archived?: boolean }
  /** A repository, before anything in it is chosen: a box to start a task. */
  | { kind: "start"; repo: string }
  | { kind: "page"; repo: string; page: string; checkout?: string }
  | { kind: "review"; repo: string; task: string }
  /** The versions made of one card, side by side, for the person to pick one. */
  | { kind: "versions"; repo: string; card: string }
  /** A task as its own screen: its steps, what it changed, how to end it; or
   *  the steps of one of its subagents, by the call that started it. */
  | { kind: "task"; repo: string; task: string; inside?: string }
  | { kind: "revision"; repo: string; id: string }
  | { kind: "docupdate"; repo: string; id: string }
  /** The person's own edits in the checkout, not committed yet. */
  | { kind: "uncommitted"; repo: string }
  /** The project's commits played back; one file followed when it is named. */
  | { kind: "replay"; repo: string; file?: string }
  /** How data moves through the chip while a kernel runs, as it was measured. */
  /** The repository's files, as a mode of the page the person came from. */
  | { kind: "files"; repo: string; page: string; file?: string; checkout?: string; line?: number }
  /** The repository's architecture (the page is where the person came from). */

/** Where a thread of a list opens: several versions of a card are compared. */
export function threadView(repo: string, thread: Pick<RecentThread, "versions">, task: string): View {
  return thread.versions ? { kind: "versions", repo, card: thread.versions.card } : { kind: "task", repo, task };
}

/** How a checkout differs from the Wiki, as far as it is known. */
export type OverlayState =
  | { status: "loading" }
  | { status: "ready"; overlay: Overlay; files: number; truncated: boolean; at: number }
  | { status: "need_fetch"; base: string }
  | { status: "error"; error: string };

/** A worktree to make: of which clone, and what to start the form with. */
export interface NewWorktree {
  repo: string;
  clone?: string;
  branch?: string;
  base?: string;
}

/** The checkout a view shows: another checkout, else none (the source). */
export function viewCheckout(view: View): string | undefined {
  return "checkout" in view ? view.checkout : undefined;
}

export interface RepoFile {
  path: string;
  cited_by: { page: string; title: string; lines: [number, number][] }[];
}

export interface WikiProgress {
  writing: boolean;
  pages: string[];
  written: string[];
  /** Every page is being written in the background ("write all pages"). */
  write_all?: boolean;
  /** A coding agent writes this Wiki's pages, so a page can be asked for. */
  can_write?: boolean;
}

/** True while an agent is still writing some of a repository's pages. */
export function stillWriting(progress: WikiProgress | undefined): boolean {
  return !!progress?.writing && progress.written.length < progress.pages.length;
}

export interface RepoData {
  info?: RepoInfo;
  tree?: Tree;
  notes?: NotesState;
  mapAreas?: MapArea[] | null;
  /** Without an outline: areas derived from the file call graph. */
  fileAreas?: FileAreas | null;
  /** The repository's files and the pages that cite each one. */
  files?: RepoFile[];
  /** Better paragraphs proposed from comments. */
  revisions?: Revision[];
  /** Doc edits proposed from finished work threads, and the threads. */
  docUpdates?: DocUpdates;
  /** Which pages a writing agent has finished. */
  progress?: WikiProgress;
  /** GitHub threads the repository's tickets follow, and drafted replies. */
  threads?: ThreadsInbox;
  threadsAt?: number;
  progressAt?: number;
  error?: string;
  loadedAt?: number;
  /** When the checkouts were last listed (worktrees come and go outside the app). */
  checkoutsAt?: number;
  /** The tree shown is the cached one (docs and pages already written)
   * while the agent still plans the pages; the poll asks again. */
  treePartial?: boolean;
  treeAt?: number;
  /** Shown from the last session while the service starts: the outline
   *  and drawings, and the threads as last seen; notes and tasks themselves
   *  come only from the service. */
  snapshot?: boolean;
  /** The threads listed last time, until the service gives the live ones. */
  recent?: RecentThread[];
  /** The cards that waited in To do last time, likewise. */
  waiting?: Card[];
}

const SNAPSHOT = "codenib.snapshot:";
/** How many threads a repository's snapshot keeps for the next launch: the
 *  board shows those of a project that is not open, archived ones too. */
const RECENT_KEPT = 200;

/** What a repository's window showed last time, to open on at once. */
function saveSnapshot(path: string, d: Partial<RepoData>) {
  try {
    const keep: RepoData = { ...loadSnapshot(path), ...d, snapshot: true };
    // A very large file list is not worth the space; ⌘P waits for it then.
    if (keep.files && JSON.stringify(keep.files).length > 600_000) delete keep.files;
    localStorage.setItem(SNAPSHOT + path, JSON.stringify(keep));
  } catch {
    // A full store only costs the instant open.
  }
}

function loadSnapshot(path: string): RepoData | undefined {
  try {
    const raw = localStorage.getItem(SNAPSHOT + path);
    return raw ? (JSON.parse(raw) as RepoData) : undefined;
  } catch {
    return undefined;
  }
}

function loadSnapshots(): Record<string, RepoData> {
  const all: Record<string, RepoData> = {};
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(SNAPSHOT)) continue;
      const path = key.slice(SNAPSHOT.length);
      const d = loadSnapshot(path);
      if (d?.tree) all[path] = d;
    }
  } catch {
    // Nothing saved: open as before.
  }
  return all;
}

interface Store {
  setup: Setup | null;
  /** Every checkout of each repository, by the repository's path. */
  checkouts: Record<string, CheckoutView[]>;
  refreshCheckouts: (repo: string) => Promise<void>;
  /** How each checkout differs from its repository's Wiki, by checkout key. */
  overlays: Record<string, OverlayState>;
  loadOverlay: (repo: string, checkout: string) => Promise<void>;
  hosts: HostView[];
  refreshHosts: () => Promise<void>;
  probeHost: (alias: string) => Promise<HostView | undefined>;
  /** Install or update CodeNib on a host with the one this app carries, then
   *  restart the repositories there on it. Resolves to the install's log when
   *  it failed, else null. */
  updateHost: (alias: string) => Promise<string | null>;
  /** The new-worktree dialog, when it is open: for which repository. */
  newWorktree: NewWorktree | null;
  setNewWorktree: (open: NewWorktree | null) => void;
  refreshRepos: () => Promise<RepoView[]>;
  repos: RepoView[];
  data: Record<string, RepoData>;
  lines: Record<string, string[]>;
  view: View;
  /** Show a view. Back returns to `from` instead of the view left, when it
   *  says more closely where the person was (a line of the same file). */
  go: (view: View, from?: View) => void;
  open: (path: string) => void;
  reload: (path: string) => Promise<void>;
  /** Ask for a project's threads again; whether they came. */
  refreshNotes: (path: string) => Promise<boolean>;
  /** The edits proposed to the documents, after one was decided on. */
  refreshDocs: (path: string) => Promise<void>;
  /** A thread that no longer exists: leave it for its project's start page. */
  leaveThread: (path: string, task: string) => void;
  /** Turn writing every page in the background on or off. */
  setWriteAll: (path: string, on: boolean) => Promise<void>;
  loadFiles: (path: string) => Promise<void>;
  call: <T>(path: string, method: string, apiPath: string, body?: unknown) => Promise<T>;
  /** The person's own projects, without the app's own. */
  projects: RepoView[];
  /** Go to where the person tells CodeNib itself what to do. */
  askCodeNib: () => Promise<void>;
  /** The add-a-repository dialog, when it is open. */
  adding: Adding | null;
  setAdding: (adding: Adding | null) => void;
  /** Pick a folder, then show the dialog for it. */
  /** Show the dialog on its GitHub side, with a name or address filled in. */
  openFromGitHub: (input?: string) => void;
  /** Add a repository: the one dialog, on the tab used last. */
  openAdd: () => void;
  /** Open a project, with the unsent *thread* that is about it. */
  addRepository: (path: string, thread?: { repo: string; id: string }) => Promise<void>;
  /** Have git keep a project's folder, so that agents can work in it. */
  startGit: (path: string) => Promise<void>;
  /** The coding agents on this Mac; null until first checked. */
  agents: AgentStatus[] | null;
  github: GitHubStatus | null;
  setGithub: (status: GitHubStatus) => void;
  refreshAccounts: () => Promise<void>;
  accountsOpen: boolean;
  setAccountsOpen: (open: boolean) => void;
  /** The agent questions and changes go to. */
  taskAgent: WriterId;
  setTaskAgent: (id: WriterId) => void;
  removeRepository: (path: string) => Promise<void>;
  /** Put the projects in this order, by their paths. */
  arrangeProjects: (paths: string[]) => Promise<void>;
  restart: (path: string) => Promise<void>;
  palette: Palette;
  setPalette: (palette: Palette) => void;
  /** Back and forward through the views shown, as ⌘[ and ⌘] do. Back says
   *  whether there was one. */
  goBack: () => boolean;
  goForward: () => void;
  /** Start a task in a repository, or in the one shown: its own screen, with
   *  the cursor in the box. */
  startTask: (repo?: string) => void;
  /** The fork dialog, when it is open: a new task from this change. */
  fork: { repo: string; parent: string } | null;
  setFork: (open: { repo: string; parent: string } | null) => void;
  shortcutsOpen: boolean;
  setShortcutsOpen: (open: boolean) => void;
}

/** The command palette: `files` opens it on the repository's files (⌘P),
 *  `outline` on the symbols of the file shown (⌘J, or the path bar). */
export interface Palette {
  open: boolean;
  mode?: "files" | "outline" | "tasks";
  /** Words to start with, as a folder from the path bar ("src/requests/"). */
  query?: string;
}


export type Adding = { tab: "find"; input: string };

const StoreContext = createContext<Store | null>(null);

export function useStore(): Store {
  const store = useContext(StoreContext);
  if (!store) throw new Error("useStore outside the store");
  return store;
}

const LAST = "codenib.last-view";
const LINES = 40;
const TASK_AGENT = "codenib.task-agent";

function savedView(): View {
  try {
    const raw = localStorage.getItem(LAST);
    const view = raw
      ? (JSON.parse(raw) as View | { kind: "impact" | "walkthrough" | "map"; repo: string; page: string } | { kind: "datapath"; repo: string })
      : null;
    // Impact, Walkthrough and Architecture are gone: their bookmarks open the page.
    if (view && (view.kind === "impact" || view.kind === "walkthrough" || view.kind === "map"))
      return { ...view, kind: "page" };
    // The screen that drew a project's measurement files is gone: a reading is
    // shown in the thread that measured it. Its bookmark opens the project.
    if (view && view.kind === "datapath") return { kind: "start", repo: view.repo };
    // A page without a name was "the repository", which now opens on its tasks.
    if (view && view.kind === "page" && !view.page && !view.checkout) return { kind: "start", repo: view.repo };
    if (view && view.kind !== "home") return view as View;
  } catch {
    // A missing or unreadable bookmark just starts at home.
  }
  return { kind: "home" };
}

/** The repository id inside its service, for API paths. */
export function repoPath(data: RepoData | undefined, rest: string): string | null {
  const id = data?.info?.id;
  return id ? `/api/repos/${encodeURIComponent(id)}${rest}` : null;
}

export function StoreProvider({ children }: { children: ReactNode }) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [checkouts, setCheckouts] = useState<Record<string, CheckoutView[]>>({});
  const [overlays, setOverlays] = useState<Record<string, OverlayState>>({});
  const [hosts, setHosts] = useState<HostView[]>([]);
  const [newWorktree, setNewWorktree] = useState<NewWorktree | null>(null);
  const overlaysRef = useRef(overlays);
  overlaysRef.current = overlays;
  const [repos, setRepos] = useState<RepoView[]>([]);
  const [data, setData] = useState<Record<string, RepoData>>(loadSnapshots);
  const [lines, setLines] = useState<Record<string, string[]>>({});
  const [view, setView] = useState<View>(savedView);
  const [adding, setAdding] = useState<Adding | null>(null);
  const [agents, setAgents] = useState<AgentStatus[] | null>(null);
  const [github, setGithub] = useState<GitHubStatus | null>(null);
  const [accountsOpen, setAccountsOpen] = useState(false);
  const [chosenAgent, setChosenAgent] = useState<WriterId | null>(() => {
    try {
      const saved = localStorage.getItem(TASK_AGENT);
      return isAgent(saved) ? saved : null;
    } catch {
      return null;
    }
  });
  // Without a choice: the first agent that is signed in, Claude Code first.
  const taskAgent: WriterId =
    chosenAgent ?? agents?.find((a) => a.installed && a.signed_in)?.id ?? "claude-code";
  const setTaskAgent = useCallback((id: WriterId) => {
    setChosenAgent(id);
    try {
      localStorage.setItem(TASK_AGENT, id);
    } catch {
      // The choice still holds until the app quits.
    }
  }, []);
  const [palette, setPaletteState] = useState<Palette>({ open: false });
  // What had focus when the palette opened, to give it back on close.
  const opener = useRef<HTMLElement | null>(null);
  const setPalette = useCallback((next: Palette) => {
    if (next.open) {
      const active = document.activeElement;
      if (active instanceof HTMLElement && !active.closest("[role=dialog]")) opener.current = active;
    } else {
      const back = opener.current;
      opener.current = null;
      // After the dialog's own focus handling, put focus where it was.
      if (back) setTimeout(() => back.isConnected && back.focus({ preventScroll: true }), 0);
    }
    setPaletteState(next);
  }, []);
  const [fork, setFork] = useState<{ repo: string; parent: string } | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  // The views behind and ahead of the one shown; the list is kept short.
  const behind = useRef<View[]>([]);
  const ahead = useRef<View[]>([]);
  const viewRef = useRef<View | null>(null);
  viewRef.current = view;
  const loading = useRef(new Set<string>());
  // How many times each repository's Wiki answered "busy" in a row.
  const busyTries = useRef(new Map<string, number>());
  const reloadRef = useRef<(path: string) => Promise<void>>(async () => {});
  const dataRef = useRef(data);
  // The threads last saved per repository, so an unchanged list is not saved again.
  const savedRecent = useRef<Record<string, string>>({});
  dataRef.current = data;

  const show = useCallback((next: View) => {
    setView(next);
    track(viewEvent(next));
    try {
      localStorage.setItem(LAST, JSON.stringify(next));
    } catch {
      // Remembering the last page is a convenience only.
    }
  }, []);

  const go = useCallback(
    (next: View, from?: View) => {
      const now = from ?? viewRef.current;
      if (now && JSON.stringify(now) !== JSON.stringify(next)) {
        behind.current = [...behind.current.slice(-49), now];
        ahead.current = [];
      }
      // A task stays in view: what is opened from it opens beside it.
      if (now?.kind === "task" && (next.kind === "files" || next.kind === "page") && next.repo === now.repo) {
        talkTo(now.repo, now.task);
        showAgent();
      }
      if (next.kind === "task") talkTo(next.repo, next.task);
      show(next);
    },
    [show],
  );
  const goBack = useCallback(() => {
    const prev = behind.current.pop();
    if (!prev) return false;
    markHistoryNav();
    if (viewRef.current) ahead.current.push(viewRef.current);
    show(prev);
    return true;
  }, [show]);
  const goForward = useCallback(() => {
    const next = ahead.current.pop();
    if (!next) return;
    markHistoryNav();
    if (viewRef.current) behind.current.push(viewRef.current);
    show(next);
  }, [show]);

  const call = useCallback(<T,>(path: string, method: string, apiPath: string, body?: unknown) => {
    const event = apiEvent(method, apiPath, body);
    const answer = backend.api<T>(path, method, apiPath, body);
    if (event) void answer.then(() => track(event), () => undefined);
    return answer;
  }, []);

  const patchData = useCallback((path: string, patch: Partial<RepoData>) => {
    setData((all) => ({ ...all, [path]: { ...all[path], ...patch } }));
  }, []);

  const setWriteAll = useCallback(
    async (path: string, on: boolean) => {
      const d = dataRef.current[path];
      const write = repoPath(d, "/wiki/write-all");
      const progressPath = repoPath(d, "/wiki-progress");
      if (!write || !progressPath) return;
      await backend.api(path, "POST", write, { on });
      const progress = await backend.api<WikiProgress>(path, "GET", progressPath);
      patchData(path, { progress, progressAt: Date.now() });
    },
    [patchData],
  );

  const leaveThread = useCallback(
    (path: string, task: string) => {
      const gone = (v: View) => "task" in v && v.repo === path && v.task === task;
      behind.current = behind.current.filter((v) => !gone(v));
      ahead.current = ahead.current.filter((v) => !gone(v));
      if (agentState().talks[path] === task) talkTo(path, null);
      const now = viewRef.current;
      if (now && gone(now)) show({ kind: "start", repo: path });
    },
    [show],
  );

  // How many times each project's threads were asked for, and which of those
  // answers is shown. Answers can overtake each other: one asked for before a
  // thread was started must not take it off the list again.
  const asked = useRef<Record<string, number>>({});
  const told = useRef<Record<string, number>>({});
  const askThreads = useCallback((path: string) => {
    const turn = (asked.current[path] = (asked.current[path] ?? 0) + 1);
    const at = Date.now();
    return (tasks: Pick<Task, "id" | "status">[]) => {
      if (turn < (told.current[path] ?? 0)) return false;
      told.current[path] = turn;
      const was = new Map(dataRef.current[path]?.notes?.tasks.map((t) => [t.id, t.status]));
      if (tasks.some((t) => was.has(t.id) && was.get(t.id) !== t.status)) backend.threadsMoved(path);
      dropDeletedTalk(path, tasks, at);
      return true;
    };
  }, []);
  // Edits proposed to the documents, and what threads taught about them. To
  // find those the service reads the documents and sessions, which takes
  // seconds in a large repository: no thread's status waits for it.
  const docsAt = useRef<Record<string, number>>({});
  /** Threads and proposals need git: without it there is nothing to ask for. */
  const gitless = useCallback((path: string) => !!reposRef.current.find((r) => r.path === path)?.no_git, []);
  const refreshDocs = useCallback(
    async (path: string) => {
      const base = repoPath(dataRef.current[path], "");
      if (!base || gitless(path)) return;
      docsAt.current[path] = Date.now();
      await Promise.all([
        backend
          .api<{ revisions: Revision[] }>(path, "GET", `${base}/revisions`)
          // One about a page this app does not show has nowhere to go.
          .then((r) => patchData(path, { revisions: r.revisions.filter((x) => isDocPage(x.page)) }))
          .catch(() => undefined),
        backend
          .api<DocUpdates>(path, "GET", `${base}/doc-updates`)
          .then((docUpdates) => patchData(path, { docUpdates }))
          .catch(() => undefined),
      ]);
    },
    [patchData, gitless],
  );
  const refreshNotes = useCallback(
    async (path: string) => {
      const notesPath = repoPath(dataRef.current[path], "/annotations");
      if (!notesPath || gitless(path)) return false;
      const isNewest = askThreads(path);
      const reading = dataRef.current[path]?.docUpdates?.proposals.some((p) => p.status === "working");
      if (Date.now() - (docsAt.current[path] ?? 0) > (reading ? 2000 : 15000)) void refreshDocs(path);
      try {
        const notes = await backend.api<NotesState>(path, "GET", notesPath);
        if (!isNewest(notes.tasks)) return true;
        patchData(path, { notes });
        // The threads, as the sidebar lists them, for the next launch.
        const recent = recentThreads(notes).slice(0, RECENT_KEPT);
        const waiting = notes.cards;
        const key = JSON.stringify([recent, waiting]);
        if (savedRecent.current[path] !== key) {
          savedRecent.current[path] = key;
          saveSnapshot(path, { recent, waiting });
        }
        return true;
      } catch {
        // The next poll tries again.
        return false;
      }
    },
    [patchData, askThreads, refreshDocs, gitless],
  );

  const refreshCheckouts = useCallback(async (repo: string) => {
    try {
      const list = await backend.checkouts(repo);
      setCheckouts((all) => ({ ...all, [repo]: list }));
    } catch {
      // A repository that cannot be read keeps its last list.
    }
  }, []);

  const reload = useCallback(
    async (path: string) => {
      if (loading.current.has(path)) return;
      loading.current.add(path);
      try {
        const infos = await backend.api<RepoInfo[]>(path, "GET", "/api/repos");
        const info = infos[0];
        if (!info) throw new Error("CodeNib found no project in this folder");
        const base = `/api/repos/${encodeURIComponent(info.id)}`;
        void backend
          .api<ThreadsInbox>(path, "GET", `${base}/threads/inbox`)
          .then((threads) => patchData(path, { threads, threadsAt: Date.now() }))
          .catch(() => patchData(path, { threadsAt: Date.now() }));
        // Planning the pages takes a writing agent a minute or more; the
        // cached tree (the repository's docs, pages already written) comes at
        // once, so the window opens on it instead of waiting.
        const shown = dataRef.current[path]?.tree;
        const cached = shown
          ? null
          : await backend.api<Tree>(path, "GET", `${base}/wiki?cached_only=true`).catch(() => null);
        if (cached && (cached.pages.length || cached.docs?.length)) {
          patchData(path, { info, tree: cached, treePartial: true, treeAt: Date.now(), error: undefined });
        }
        const early = cached && (cached.pages.length || cached.docs?.length) ? cached : shown;
        // Its tasks come at once too, and are shown at once: placing its
        // documents can take a while, and more can be started meanwhile.
        const isNewest = askThreads(path);
        const askNotes = gitless(path)
          ? Promise.resolve(undefined)
          : backend.api<NotesState>(path, "GET", `${base}/annotations`).catch(() => undefined);
        void askNotes.then((notes) => {
          if (notes && isNewest(notes.tasks)) patchData(path, { info, notes });
        });
        const [listed, , map, progress] = await Promise.all([
          backend.api<Tree>(path, "GET", `${base}/wiki`).then(
            (full) => ({ full, partial: false }),
            // Still preparing: show what is cached, or keep it opening.
            (error: unknown) => (early ? { full: early, partial: true } : { error }),
          ),
          askNotes,
          backend
            .api<{ available: boolean; areas: MapArea[] }>(path, "GET", `${base}/wiki-map`)
            .catch(() => ({ available: false, areas: [] })),
          backend.api<WikiProgress>(path, "GET", `${base}/wiki-progress`).catch(() => undefined),
        ]);
        if ("error" in listed) {
          // Its questions and answers still reach the board meanwhile. While
          // it is only busy, keep its info too: reviews and the notes poll
          // need the repository's id. (Until it has a tree, open() reloads it.)
          if (isBusy(listed.error)) patchData(path, { info });
          throw listed.error;
        }
        const tree = listed;
        // Areas from the files, for a project whose pages name none. Reading
        // every file takes a while, so they come after the project is shown.
        const mapAreas = map.available ? map.areas : null;
        const save = (fileAreas: FileAreas | null) => {
          if (!tree.partial) saveSnapshot(path, { info, tree: tree.full, mapAreas, fileAreas });
        };
        void refreshCheckouts(path);
        patchData(path, {
          info,
          tree: tree.full,
          treePartial: tree.partial,
          treeAt: Date.now(),
          mapAreas,
          ...(mapAreas ? { fileAreas: null } : {}),
          progress,
          progressAt: Date.now(),
          error: undefined,
          loadedAt: Date.now(),
          snapshot: false,
          // The saved file list served until now; the live one replaces it.
          ...(dataRef.current[path]?.snapshot ? { files: undefined } : {}),
        });
        busyTries.current.delete(path);
        if (mapAreas) save(null);
        else
          void backend
            .api<{ available: boolean; nodes: FileNode[]; edges: FileEdge[] }>(path, "GET", `${base}/modulemap`)
            .catch(() => null)
            .then((found) => {
              const fileAreas = found?.available ? deriveFileAreas(found.nodes, found.edges) : null;
              if (found) patchData(path, { fileAreas });
              save(fileAreas ?? dataRef.current[path]?.fileAreas ?? null);
            });
      } catch (error) {
        if (isBusy(error)) {
          // Still preparing (a cold open writes the Overview first): keep
          // showing it opening, and ask again, less often the longer it takes.
          const tries = (busyTries.current.get(path) ?? 0) + 1;
          busyTries.current.set(path, tries);
          patchData(path, { error: undefined });
          window.setTimeout(() => void reloadRef.current(path), Math.min(2000 * 2 ** (tries - 1), 15000));
        } else {
          patchData(path, { error: message(error) });
        }
      } finally {
        loading.current.delete(path);
      }
    },
    [patchData, refreshCheckouts, askThreads, gitless],
  );
  reloadRef.current = reload;

  const loadFiles = useCallback(
    async (path: string) => {
      // The names alone: which Wiki pages cite each file is not shown here,
      // and to find out reads every page.
      const filesPath = repoPath(dataRef.current[path], "/files?cited_by=false");
      if (!filesPath) return;
      try {
        const r = await backend.api<{ files: RepoFile[] }>(path, "GET", filesPath);
        patchData(path, { files: r.files });
        saveSnapshot(path, { files: r.files });
      } catch {
        // While the service starts the saved list stays; it is asked again then.
        if (!dataRef.current[path]?.snapshot) patchData(path, { files: [] });
      }
    },
    [patchData],
  );

  const loadOverlay = useCallback(async (repo: string, checkout: string) => {
    if (branchOf(checkout) !== null) return;
    const d = dataRef.current[repo];
    const base = d?.info?.base_commit || d?.info?.commit_short || "";
    const path = repoPath(d, "/overlay");
    if (!base || !path) return;
    if (!overlaysRef.current[checkout]) setOverlays((all) => ({ ...all, [checkout]: { status: "loading" } }));
    try {
      const changes = await backend.checkoutChanges(checkout, base);
      if (changes.need_fetch) {
        setOverlays((all) => ({ ...all, [checkout]: { status: "need_fetch", base } }));
        return;
      }
      const overlay = await backend.api<Overlay>(repo, "POST", path, {
        patch: changes.patch,
        files: changes.files,
        moved: changes.moved,
      });
      setOverlays((all) => ({
        ...all,
        [checkout]: { status: "ready", overlay, files: changes.files.length, truncated: changes.truncated, at: Date.now() },
      }));
    } catch (error) {
      setOverlays((all) => ({ ...all, [checkout]: { status: "error", error: message(error) } }));
    }
  }, []);

  const refreshHosts = useCallback(async () => {
    try {
      const list = await backend.hosts();
      // Keep what earlier probes learned.
      setHosts((old) => list.map((h) => old.find((o) => o.alias === h.alias && o.probed) ? { ...old.find((o) => o.alias === h.alias)!, added: h.added, codenib_command: h.codenib_command } : h));
    } catch {
      setHosts([]);
    }
  }, []);

  const probeHost = useCallback(async (alias: string) => {
    try {
      const probed = await backend.probeHost(alias);
      setHosts((all) => (all.some((h) => h.alias === alias) ? all.map((h) => (h.alias === alias ? probed : h)) : [...all, probed]));
      return probed;
    } catch (error) {
      toast.error(message(error));
    }
  }, []);

  const refreshRepos = useCallback(async () => {
    const list = await backend.repositories();
    setRepos(list);
    return list;
  }, []);

  const start = useCallback(
    (path: string) =>
      backend
        .start(path)
        .then((started) => setRepos((all) => all.map((r) => (r.path === path ? started : r))))
        .catch((error) => toast.error(message(error))),
    [],
  );
  const open = useCallback(
    (path: string) => {
      const repo = repos.find((r) => r.path === path);
      if (repo?.status === "ready") {
        const d = dataRef.current[path];
        if (!d?.info || !d.tree) void reload(path);
        return;
      }
      if (repo?.status !== "starting") void start(path);
    },
    [repos, reload, start],
  );

  // A project's threads stand in one list, whatever machines they are on: with
  // one copy in use, the others that have some come up too, each once, and do
  // not wait for it, since its machine may be the one that does not answer. A
  // host that does not is left alone: its threads stay as last seen.
  const cameUp = useRef(new Set<string>());
  useEffect(() => {
    const used = "repo" in view ? repos.find((r) => r.path === view.repo) : undefined;
    if (!used?.id || used.home || used.status === "stopped") return;
    for (const r of repos) {
      if (r.id !== used.id || r === used || r.status !== "stopped" || cameUp.current.has(r.path)) continue;
      if (!dataRef.current[r.path]?.recent?.length || (r.alias && !hosts.find((h) => h.alias === r.alias)?.reachable)) continue;
      cameUp.current.add(r.path);
      void start(r.path);
    }
  }, [view, repos, hosts, start]);

  // Status and progress come from the app process as events.
  useEffect(() => {
    let stop = false;
    const unlisten: (() => void)[] = [];
    void listen<RepoView>("codenib://status", (repo) => {
      setRepos((all) => all.map((r) => (r.path === repo.path ? repo : r)));
      if (repo.status === "ready") {
        void reload(repo.path);
        void refreshCheckouts(repo.path);
      } else if (repo.status === "failed" || repo.status === "stopped") {
        // What the stopped service said is no longer true: its notes, tasks
        // and badges come back from the next service, not from before.
        // The outline seen last time stays on screen, marked as such.
        setData((all) => {
          const next = { ...all };
          const saved = loadSnapshot(repo.path);
          if (saved?.tree) next[repo.path] = saved;
          else delete next[repo.path];
          return next;
        });
        void refreshCheckouts(repo.path);
      }
    }).then((u) => (stop ? u() : unlisten.push(u)));
    void listen<string>("codenib://checkouts", (repo) => {
      void refreshCheckouts(repo);
    }).then((u) => (stop ? u() : unlisten.push(u)));
    // Another program had a project opened (`codenib app open`).
    void listen<string>("codenib://projects", (path) => {
      void refreshRepos().then((list) => {
        if (list.find((r) => r.path === path)?.status === "ready") void reload(path);
      });
    }).then((u) => (stop ? u() : unlisten.push(u)));
    void listen<Progress>("codenib://progress", ({ repo, line }) => {
      setLines((all) => ({ ...all, [repo]: [...(all[repo] ?? []), line].slice(-LINES) }));
    }).then((u) => (stop ? u() : unlisten.push(u)));
    return () => {
      stop = true;
      unlisten.forEach((u) => u());
    };
  }, [reload, refreshCheckouts, refreshRepos]);

  // Worktrees come and go outside the app: check again when the window
  // comes back, and keep the shown checkout's changes fresh.
  useEffect(() => {
    void refreshHosts();
    const onFocus = () => {
      for (const repo of repos) if (repo.status === "ready") void refreshCheckouts(repo.path);
      const shown = viewCheckout(view);
      if (shown && "repo" in view) void loadOverlay(view.repo, shown);
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [repos, view, refreshCheckouts, loadOverlay, refreshHosts]);

  useEffect(() => {
    const shown = viewCheckout(view);
    if (!shown || !("repo" in view)) return;
    const repo = view.repo;
    if (!dataRef.current[repo]?.info) return;
    const state = overlaysRef.current[shown];
    if (!state || state.status !== "ready" || Date.now() - state.at > 15000) void loadOverlay(repo, shown);
    const timer = window.setInterval(() => void loadOverlay(repo, shown), 20000);
    return () => window.clearInterval(timer);
    // data: once the repository's info arrives the overlay can load.
  }, [view, loadOverlay, data]);

  const shownRepo = "repo" in view ? view.repo : null;
  const firstLoad = useRef(true);
  useEffect(() => {
    // Until the first load is over, the view is only what was saved.
    if (!firstLoad.current) void backend.showsRepository(shownRepo);
  }, [shownRepo]);

  // First load: what is installed, which repositories, and open the one shown.
  useEffect(() => {
    void backend.setup().then(setSetup).catch(() => setSetup(null));
    void Promise.all([refreshRepos(), backend.launchRepository()]).then(([list, launch]) => {
      // A launch that names a saved repository (CODENIB_OPEN_REPO) opens it.
      const asked = launch ? list.find((r) => r.path === launch) : undefined;
      if (asked) setView({ kind: "start", repo: asked.path });
      const shown: View = asked ? { kind: "start", repo: asked.path } : savedView();
      const first = "repo" in shown ? list.find((r) => r.path === shown.repo) : undefined;
      // Only the repository the person last had open starts by itself (the
      // board, which spans them, still needs one); otherwise the app waits at
      // home, so launching it never indexes or writes a Wiki unasked.
      firstLoad.current = false;
      void backend.showsRepository(first?.path ?? null);
      const target = first ?? (shown.kind === "inbox" ? list[0] : undefined);
      if (!first && "repo" in shown) setView({ kind: "home" });
      if (target) {
        if (target.status === "ready") void reload(target.path);
        else
          // It may be on its way since launch, and be ready by now.
          void backend.start(target.path).then((r) => {
            setRepos((all) => all.map((x) => (x.path === r.path ? r : x)));
            if (r.status !== "ready") return;
            void reload(r.path);
            void refreshCheckouts(r.path);
          });
      }
    });
  }, [refreshRepos, reload]);

  useMachines(repos, data, refreshNotes);

  // Tasks move on their own: poll quickly while one runs, slowly otherwise.
  useEffect(() => {
    const timer = window.setInterval(() => {
      for (const repo of repos) {
        if (repo.status !== "ready") continue;
        const d = dataRef.current[repo.path];
        if (!d?.info) continue;
        const busy =
          d.notes?.tasks.some((t) => t.status === "queued" || t.status === "running") ||
          d.revisions?.some((r) => r.status === "working") ||
          d.docUpdates?.proposals.some((p) => p.status === "working");
        // The window opened on the cached tree: ask for the planned one again.
        if (d.treePartial && Date.now() - (d.treeAt ?? 0) > 10000) {
          patchData(repo.path, { treeAt: Date.now() });
          void reload(repo.path);
        }
        if (Date.now() - (d.checkoutsAt ?? 0) > 60000) {
          patchData(repo.path, { checkoutsAt: Date.now() });
          void refreshCheckouts(repo.path);
        }
        const age = Date.now() - (d.loadedAt ?? 0);
        if (busy || age > 15000) {
          patchData(repo.path, { loadedAt: Date.now() });
          void refreshNotes(repo.path);
        }
        // Threads change on GitHub's schedule: a minute is fresh enough.
        const threadsPath = repoPath(d, "/threads/inbox");
        if (threadsPath && Date.now() - (d.threadsAt ?? 0) > 60000) {
          patchData(repo.path, { threadsAt: Date.now() });
          void backend
            .api<ThreadsInbox>(repo.path, "GET", threadsPath)
            .then((threads) => patchData(repo.path, { threads }))
            .catch(() => undefined);
        }
        // While an agent writes pages, check every few seconds which are done.
        const progressPath = repoPath(d, "/wiki-progress");
        if (progressPath && stillWriting(d.progress) && Date.now() - (d.progressAt ?? 0) > 8000) {
          patchData(repo.path, { progressAt: Date.now() });
          void backend
            .api<WikiProgress>(repo.path, "GET", progressPath)
            .then((progress) => patchData(repo.path, { progress }))
            .catch(() => undefined);
        }
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [repos, patchData, refreshNotes, reload, refreshCheckouts]);

  const openFromGitHub = useCallback((input = "") => setAdding({ tab: "find", input }), []);

  const openAdd = useCallback(() => setAdding({ tab: "find", input: "" }), []);

  const projects = useMemo(() => repos.filter((r) => !r.home), [repos]);

  const startTask = useCallback(
    (repo?: string) => {
      const now = viewRef.current;
      const path =
        repo ??
        (now && "repo" in now ? now.repo : undefined) ??
        (projects.find((r) => r.status === "ready") ?? projects[0])?.path;
      if (!path) return openAdd();
      open(path);
      newThread(path);
      if (now?.kind === "start" && now.repo === path) window.dispatchEvent(new Event("codenib:focus-box"));
      else go({ kind: "start", repo: path });
    },
    [projects, open, openAdd, go],
  );

  const askCodeNib = useCallback(async () => {
    try {
      let home = repos.find((r) => r.home);
      if (home) open(home.path);
      else {
        const made = await backend.openHome();
        // As it stands now: it may have come up while it was being made.
        home = (await refreshRepos()).find((r) => r.path === made.path) ?? made;
        if (home.status === "ready") void reload(home.path);
      }
      go({ kind: "start", repo: home.path });
      window.dispatchEvent(new Event("codenib:focus-box"));
    } catch (error) {
      toast.error(message(error));
    }
  }, [repos, open, go, refreshRepos, reload]);

  const refreshAccounts = useCallback(async () => {
    await Promise.all([
      backend
        .agents()
        .then(setAgents)
        .catch(() => setAgents([])),
      backend
        .github()
        .then(setGithub)
        .catch(() => setGithub(null)),
    ]);
  }, []);

  // The opt-in usage log: an opening, and a return after half an hour away.
  useEffect(() => {
    let away = 0;
    void backend
      .usageStatus()
      .then((status) => {
        usageEnabled(status.enabled);
        track("app.open");
      })
      .catch(() => undefined);
    const leave = () => {
      away = away || Date.now();
    };
    const back = () => {
      if (document.visibilityState === "hidden") return;
      if (away && Date.now() - away > 30 * 60 * 1000) track("app.active");
      away = 0;
    };
    const onVisibility = () => (document.visibilityState === "hidden" ? leave() : back());
    window.addEventListener("blur", leave);
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("blur", leave);
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  // Sign-ins change outside the app (in Terminal, on github.com): check on
  // start and whenever the window comes back to the front.
  useEffect(() => {
    void refreshAccounts();
    const onFocus = () => void refreshAccounts();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshAccounts]);

  const addRepository = useCallback(
    async (path: string, thread?: { repo: string; id: string }) => {
      // Saved under a path of its own: `~/x` is typed, /Users/me/x is saved.
      const { joined, part, ...added } = await backend.add(path);
      if (part) {
        const whole = added.name.split("/").pop();
        toast(`${part.split("/").pop()} is a folder of ${whole}, so ${whole} is open.`, {
          description: "Agents work on the whole project.",
        });
      }
      if (joined && thread) {
        // Another checkout of it, for a thread to run in: a clone does as a
        // project of its own. A worktree does not, and its project stands in.
        const there = await backend.openClone(added.path, joined).catch(() => added);
        await refreshRepos();
        void refreshCheckouts(added.path);
        moveThread(thread.repo, there.path, thread.id);
        go({ kind: "start", repo: there.path });
        return;
      }
      if (joined) {
        // Another checkout of a repository already here: one Wiki, so it
        // joins that repository and opens on its changes.
        setRepos((all) => all.map((r) => (r.path === added.path ? added : r)));
        void refreshCheckouts(added.path);
        toast(`${added.name} is already in CodeNib. This checkout joins it and shows how it differs from its Wiki.`);
        go({ kind: "page", repo: added.path, page: "", checkout: joined });
        return;
      }
      if (reposRef.current.some((r) => r.path === added.path)) {
        setRepos((all) => all.map((r) => (r.path === added.path ? added : r)));
      } else {
        setRepos((all) => [...all, added]);
        track("repo.add");
        setLines((all) => ({ ...all, [added.path]: [] }));
        setData((all) => {
          const next = { ...all };
          delete next[added.path];
          return next;
        });
      }
      if (thread) moveThread(thread.repo, added.path, thread.id);
      go({ kind: "start", repo: added.path });
    },
    [go, refreshCheckouts, refreshRepos],
  );

  const startGit = useCallback(
    async (path: string) => {
      const kept = await backend.startGit(path);
      const now = reposRef.current.map((r) => (r.path === path ? kept : r));
      // At once, not with the next render: its threads are asked for here.
      reposRef.current = now;
      setRepos(now);
      await refreshNotes(path);
    },
    [refreshNotes],
  );

  const arrangeProjects = useCallback(
    async (paths: string[]) => {
      setRepos((all) => arranged(all, paths));
      try {
        await backend.arrange(paths);
      } catch (error) {
        toast.error(message(error));
        await refreshRepos();
      }
    },
    [refreshRepos],
  );

  const removeRepository = useCallback(
    async (path: string) => {
      await backend.remove(path);
      setRepos((all) => all.filter((r) => r.path !== path));
      if ("repo" in view && view.repo === path) go({ kind: "home" });
      toast(`Removed from CodeNib. The folder and its .codenib/ notes stay.`);
    },
    [view, go],
  );

  const restart = useCallback(async (path: string) => {
    setLines((all) => ({ ...all, [path]: [] }));
    const started = await backend.restart(path);
    setRepos((all) => all.map((r) => (r.path === path ? started : r)));
  }, []);

  const reposRef = useRef(repos);
  reposRef.current = repos;
  const updateHost = useCallback(
    async (alias: string) => {
      const done = await backend.installCodenibOnHost(alias);
      await probeHost(alias);
      if (!done.ok) return done.log || "The install stopped without saying why.";
      // A service already running there keeps the old code: start the
      // repositories on that host again, on the CodeNib just installed.
      const there = reposRef.current.filter((r) => hostOf(r.path) === alias);
      await Promise.all(there.map((r) => restart(r.path).catch(() => undefined)));
      toast.success(`CodeNib on ${alias} is up to date`, {
        description: there.length
          ? `${there.length === 1 ? "Its project" : `Its ${there.length} projects`} started again on it.`
          : undefined,
      });
      return null;
    },
    [probeHost, restart],
  );

  // A repository on a host whose CodeNib is older than this app fails in
  // many places, and what is there works as slowly as it did: check each
  // such host once, and say so once, with the update a click away.
  const warned = useRef(new Set<string>());
  const remoteHosts = [...new Set(repos.map((r) => hostOf(r.path)).filter((a): a is string => !!a))].join(",");
  useEffect(() => {
    for (const alias of remoteHosts ? remoteHosts.split(",") : []) {
      const h = hosts.find((x) => x.alias === alias);
      if (!h?.probed) {
        if (!warned.current.has(`probe:${alias}`)) {
          warned.current.add(`probe:${alias}`);
          void probeHost(alias);
        }
        continue;
      }
      if (!h.outdated || warned.current.has(alias)) continue;
      warned.current.add(alias);
      toast.warning(`CodeNib on ${alias} is older than this app`, {
        description: "Until it is updated, projects there are slower, and what is new, such as the time machine, does not open.",
        duration: Infinity,
        action: {
          label: "Update",
          onClick: () =>
            void toast.promise(
              updateHost(alias).then((failed) => {
                if (failed) throw new Error(failed);
              }),
              {
                loading: `Updating CodeNib on ${alias}… (a few minutes)`,
                success: () => `CodeNib on ${alias} is updated`,
                error: (e) => ({ message: `CodeNib on ${alias} did not update`, description: message(e) }),
              },
            ),
        },
      });
    }
  }, [remoteHosts, hosts, probeHost, updateHost]);

  const store = useMemo<Store>(
    () => ({
      setup,
      checkouts,
      refreshCheckouts,
      overlays,
      loadOverlay,
      hosts,
      refreshHosts,
      probeHost,
      updateHost,
      newWorktree,
      setNewWorktree,
      refreshRepos,
      repos,
      projects,
      askCodeNib,
      data,
      lines,
      view,
      go,
      open,
      reload,
      refreshNotes,
      refreshDocs,
      leaveThread,
      setWriteAll,
      loadFiles,
      call,
      adding,
      setAdding,
      openFromGitHub,
      openAdd,
      addRepository,
      startGit,
      agents,
      github,
      setGithub,
      refreshAccounts,
      accountsOpen,
      setAccountsOpen,
      taskAgent,
      setTaskAgent,
      removeRepository,
      arrangeProjects,
      restart,
      palette,
      setPalette,
      goBack,
      goForward,
      startTask,
      fork,
      setFork,
      shortcutsOpen,
      setShortcutsOpen,
    }),
    [
      setup,
      checkouts,
      refreshCheckouts,
      overlays,
      loadOverlay,
      hosts,
      refreshHosts,
      probeHost,
      updateHost,
      newWorktree,
      refreshRepos,
      repos,
      projects,
      askCodeNib,
      data,
      lines,
      view,
      go,
      open,
      reload,
      refreshNotes,
      refreshDocs,
      leaveThread,
      setWriteAll,
      loadFiles,
      call,
      adding,
      openFromGitHub,
      openAdd,
      addRepository,
      startGit,
      agents,
      github,
      refreshAccounts,
      accountsOpen,
      taskAgent,
      setTaskAgent,
      removeRepository,
      arrangeProjects,
      restart,
      palette,
      goBack,
      goForward,
      startTask,
      fork,
      shortcutsOpen,
    ],
  );

  return <StoreContext.Provider value={store}>{children}</StoreContext.Provider>;
}
