// The bridge to the app process. The window never reaches a repository's
// service itself: `api` asks the app to forward the request, and the app adds
// the session key.

type TauriGlobal = {
  core: { invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T> };
  event: {
    listen: <T>(event: string, handler: (event: { payload: T }) => void) => Promise<() => void>;
  };
  window?: { getCurrentWindow?: () => { startDragging: () => Promise<void> } };
};

function tauri(): TauriGlobal {
  const found = (window as unknown as { __TAURI__?: TauriGlobal }).__TAURI__;
  if (!found) throw new Error("CodeNib's app bridge is unavailable");
  return found;
}

export function invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  return tauri().core.invoke<T>(cmd, args);
}

export function listen<T>(event: string, handler: (payload: T) => void): Promise<() => void> {
  return tauri().event.listen<T>(event, (e) => handler(e.payload));
}

export type RepoStatus = "stopped" | "starting" | "ready" | "failed";

export type WriterId = "claude-code" | "codex" | "antigravity";

/** The agents a task can run on, in the order the pickers show them. */
export const AGENT_IDS: WriterId[] = ["claude-code", "codex", "antigravity"];

export const isAgent = (id: unknown): id is WriterId => AGENT_IDS.includes(id as WriterId);

export interface RepoView {
  /** The Wiki source: a folder on this Mac, or `alias:/path` on a host. */
  path: string;
  name: string;
  /** The repository's identity (normalised origin, else first commit). */
  /** The app's own: where the person talks to CodeNib itself. */
  home?: boolean;
  id: string | null;
  /** "This Mac" or the host's alias, for the Wiki source. */
  host: string;
  alias: string | null;
  /** Other clones of the repository, here or on hosts. */
  clones: string[];
  generate: boolean;
  /** The agent that writes the pages, if one does. */
  writer: WriterId | null;
  /** The GitHub repository the folder was cloned from, as owner/repo. */
  remote: string | null;
  /** A folder git keeps nothing of: an agent has no copy to work on. */
  no_git: boolean;
  /** For a project saved on a folder of a repository, as earlier versions
   *  could: the repository's top, which is where agents work. */
  part_of: string | null;
  status: RepoStatus;
  error: string;
  line: string;
}

export type CheckoutKind = "source" | "worktree" | "task" | "clone";

/** One checkout of a repository: its Wiki source, a worktree, a task's
 *  worktree, or another clone (on this Mac or a host). */
export interface CheckoutView {
  key: string;
  host: string;
  alias: string | null;
  path: string;
  branch: string | null;
  head: string;
  kind: CheckoutKind;
  task: string | null;
  dirty: number;
  clone: string;
  /** Why the clone could not be read, such as its host being offline. */
  error: string | null;
}

/** What a checkout changed since it met the Wiki's commit. */
export interface Changes {
  need_fetch: boolean;
  merge_base: string;
  patch: string;
  truncated: boolean;
  files: string[];
  moved: string[];
}

export interface OverlayPage {
  id: string;
  title: string;
  files: string[];
  lines: Record<string, [number, number][]>;
  by_file: string[];
  /** A repository doc, reached through the code its sections link to. */
  doc?: boolean;
  sections?: string[];
  /** Files a design plans that these changes wrote. */
  builds?: string[];
}

/** The Wiki pages a checkout's changes reach. */
export interface Overlay {
  files: string[];
  ranges: Record<string, [number, number][]>;
  by_file: string[];
  pages: OverlayPage[];
  unplaced: string[];
}

export interface HostAgent {
  id: WriterId;
  installed: boolean;
  signed_in: boolean;
  detail: string | null;
  /** Why the sign-in could not be read (a version too old to report it). */
  problem?: string | null;
  version?: string | null;
}

export interface HostInstall {
  ok: boolean;
  /** The install's last lines, for a failure. */
  log: string;
  /** It installed the CodeNib this app carries (else PyPI's). */
  from_app: boolean;
}

export interface HostFolder {
  /** The folder listed, absolute. */
  dir: string;
  /** Its subfolders: [name, is a git checkout]. */
  entries: [string, boolean][];
}

/** An SSH host: added to CodeNib, or only named in ~/.ssh/config. */
/** A folder on a host that completes what was typed in a folder field. */
export interface HostFolder {
  path: string;
  /** A git checkout: the folder has `.git` in it. */
  git: boolean;
}

export interface HostFolders {
  /** The home folder on the host. */
  home: string;
  /** The folder whose subfolders are listed, ending in `/`. */
  base: string;
  folders: HostFolder[];
  /** More folders matched than are listed. */
  more: boolean;
}

export interface HostView {
  alias: string;
  added: boolean;
  codenib_command: string | null;
  probed: boolean;
  reachable: boolean;
  error: string | null;
  version: string | null;
  /** What `codenib --api-level` printed; null before the flag existed. */
  api: number | null;
  /** CodeNib there is older than this app's: files and outlines fail. */
  outdated: boolean;
  git: boolean;
  agents: HostAgent[];
  /** herdr is installed there. */
  herdr: boolean;
}

export interface Setup {
  codenib: string | null;
  version: string | null;
  bundled: boolean;
  /** herdr (herdr.dev) on this Mac, if installed. */
  herdr?: string | null;
}

export interface Progress {
  repo: string;
  line: string;
}

export interface AgentStatus {
  id: WriterId;
  name: string;
  installed: boolean;
  signed_in: boolean;
  /** How it is signed in, in a few words. */
  detail: string | null;
  /** Why its sign-in could not be read, when that is the trouble. */
  problem?: string | null;
  path: string | null;
  install: string;
  docs: string;
  /** The host it is on, when that is not this Mac. */
  host?: string;
}

export type GitHubSource = "codenib" | "github-cli" | "environment" | "git";

export interface GitHubStatus {
  signed_in: boolean;
  login: string | null;
  name: string | null;
  source: GitHubSource | null;
  device_sign_in: boolean;
  problem: string | null;
}

export interface GitHubRepository {
  full_name: string;
  description: string | null;
  private: boolean;
  pushed_at: string | null;
  language: string | null;
}

export interface GitHubLookup {
  repository: GitHubRepository;
  destination: string;
  present: boolean;
}

export interface DeviceCode {
  user_code: string;
  verification_uri: string;
  device_code: string;
  interval: number;
  expires_in: number;
}

/** How far a project is on its way to a machine that does not have it. */
export interface PlaceProgress {
  run: string;
  step: "connect" | "receive" | "unpack";
  percent: number | null;
}

/** How that ended. With neither a project nor a refusal, it was stopped. */
export interface Placed {
  project: RepoView | null;
  /** Why the machine could not get it where it comes from. */
  refused: "access" | "network" | null;
  /** This Mac has a copy to send instead. */
  copy: boolean;
}

export interface CloneProgress {
  slug: string;
  line: string;
}

/** A service on a host that answers 404 "Not Found", FastAPI's answer for a path
 *  it does not have, runs a CodeNib older than this app. Whatever asked says
 *  so, and where to update it. */
const olderThere = (host: string) => `CodeNib on ${host} is older than this app and does not have this. Update it under Accounts → Hosts.`;

/** One forwarded request. A 503 means CodeNib is re-reading a repository
 *  whose files changed under it; wait a moment and ask again, four times at most,
 *  so the person never sees the hiccup. */
async function askApi<T>(repo: string, method: string, path: string, body?: unknown): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await invoke<T>("api", { repo, method, path, body: body ?? null });
    } catch (error) {
      const text = error instanceof Error ? error.message : String(error);
      if (text === "HTTP 404: Not Found" && hostOf(repo)) throw new Error(`HTTP 404: ${olderThere(hostOf(repo)!)}`);
      if (attempt >= 4 || !text.startsWith("HTTP 503")) throw error;
      await new Promise((resolve) => setTimeout(resolve, 1500 * (attempt + 1)));
    }
  }
}

// What is being read now, and how often each project was told something. The
// window reads on timers: were each asked again while the last answer is on its
// way, one slow project would hold every connection the app has, and a message
// to any other would wait behind them.
const reading = new Map<string, { after: number; answer: Promise<unknown> }>();
const changes = new Map<string, number>();
const changed = (repo: string) => void changes.set(repo, (changes.get(repo) ?? 0) + 1);

/** One forwarded request; the same read asked twice at once goes out once. A
 *  read never joins one from before a change, which may not know of it. */
function callApi<T>(repo: string, method: string, path: string, body?: unknown): Promise<T> {
  const after = changes.get(repo) ?? 0;
  if (method !== "GET") {
    const answer = askApi<T>(repo, method, path, body);
    const over = () => changed(repo);
    void answer.then(over, over);
    return answer;
  }
  const key = `${repo}\0${path}`;
  const same = reading.get(key);
  if (same?.after === after) return same.answer as Promise<T>;
  const answer = askApi<T>(repo, method, path);
  const entry = { after, answer };
  reading.set(key, entry);
  const over = () => void (reading.get(key) === entry && reading.delete(key));
  void answer.then(over, over);
  return answer;
}

/** The opt-in usage log: counts per day of fixed event names, kept on this Mac. */
export interface UsageStatus {
  enabled: boolean;
  path: string | null;
  since: string | null;
  days: number;
}

export const backend = {
  setup: () => invoke<Setup>("setup_status"),
  repositories: () => invoke<RepoView[]>("repositories"),
  /** The place to talk to CodeNib itself, made on first use. */
  openHome: () => invoke<RepoView>("open_home"),
  /** Tell the app which repository is shown, to start it first next time. */
  showsRepository: (path: string | null) => invoke<void>("shows_repository", { path }).catch(() => undefined),
  launchRepository: () => invoke<string | null>("launch_repository").catch(() => null),
  pickFolder: () => invoke<string | null>("pick_folder"),
  /** `joined` and `part` name the folder asked for, when it is another
   *  checkout of the project, or a folder in the one that opened instead. */
  add: (path: string) =>
    invoke<RepoView & { joined: string | null; part: string | null }>("add_repository", { path, writer: null }),
  /** Have git keep a project's folder; its files stay as they are. */
  startGit: (path: string) => invoke<RepoView>("start_git", { path }),
  /** Look again which project it is, for one that had no commits. */
  identify: (path: string) => invoke<RepoView>("identify_repository", { path }),
  remove: (path: string) => invoke<void>("remove_repository", { path }),
  /** Keep the projects in this order. */
  arrange: (paths: string[]) => invoke<void>("arrange_repositories", { paths }),
  start: (path: string) => invoke<RepoView>("start_repository", { path }),
  restart: (path: string) => invoke<RepoView>("restart_repository", { path }),
  api: <T>(repo: string, method: string, path: string, body?: unknown) => callApi<T>(repo, method, path, body),
  /** A thread of the project began or ended. That is a change too: what is
   *  read because of it must not be the answer to a question from before. */
  threadsMoved: (repo: string) => changed(repo),
  openExternal: (url: string) => invoke<void>("open_external", { url }),
  showInFinder: (path: string) => invoke<void>("show_in_finder", { path }),
  agents: () => invoke<AgentStatus[]>("agents_status"),
  agentSignIn: (id: WriterId) => invoke<void>("agent_sign_in", { id }),
  agentInstall: (id: WriterId) => invoke<void>("agent_install", { id }),
  github: () => invoke<GitHubStatus>("github_status"),
  githubUseToken: (token: string) => invoke<GitHubStatus>("github_use_token", { token }),
  githubSignOut: () => invoke<GitHubStatus>("github_sign_out"),
  githubDeviceStart: () => invoke<DeviceCode>("github_device_start"),
  githubDeviceWait: (code: DeviceCode) => invoke<GitHubStatus>("github_device_wait", { code }),
  githubDeviceCancel: () => invoke<void>("github_device_cancel"),
  githubRepositories: () => invoke<GitHubRepository[]>("github_repositories"),
  githubLookup: (input: string) => invoke<GitHubLookup>("github_lookup", { input }),
  cloneRepository: (input: string) => invoke<string>("clone_repository", { input }),
  checkouts: (repo: string) => invoke<CheckoutView[]>("checkouts", { repo }),
  checkoutChanges: (checkout: string, base: string) => invoke<Changes>("checkout_changes", { checkout, base }),
  fetchCheckout: (checkout: string) => invoke<void>("fetch_checkout", { checkout }),
  addWorktree: (repo: string, clone: string | null, branch: string, base: string | null) =>
    invoke<string>("add_worktree", { repo, clone, branch, base }),
  removeWorktree: (repo: string, checkout: string, force: boolean) =>
    invoke<void>("remove_worktree", { repo, checkout, force }),
  openTerminal: (checkout: string) => invoke<void>("open_terminal", { checkout }),
  openInHerdr: (checkout: string, label: string) => invoke<void>("open_in_herdr", { checkout, label }),
  setWikiSource: (repo: string, checkout: string) => invoke<RepoView>("set_wiki_source", { repo, checkout }),
  openClone: (repo: string, clone: string) => invoke<RepoView>("open_clone", { repo, clone }),
  /** Put a project (one in the app, a GitHub one by its name, or a new, empty
   *  one) in a folder on a machine and open it there; no alias is this Mac. */
  placeProject: (ask: { run: string; alias: string | null; folder: string; repo: string | null; slug: string | null; copy: boolean; fresh: boolean }) =>
    invoke<Placed>("place_project", ask),
  stopPlacing: (run: string) => invoke<void>("stop_placing", { run }),
  hosts: () => invoke<HostView[]>("hosts"),
  probeHost: (alias: string) => invoke<HostView>("probe_host", { alias }),
  hostFolders: (alias: string, typed: string) => invoke<HostFolders>("host_folders", { alias, typed }),
  addHost: (alias: string, codenib: string | null) => invoke<HostView[]>("add_host", { alias, codenib }),
  removeHost: (alias: string) => invoke<HostView[]>("remove_host", { alias }),
  installOnHost: (alias: string) => invoke<void>("install_on_host", { alias }),
  installCodenibOnHost: (alias: string) => invoke<HostInstall>("install_codenib_on_host", { alias }),
  listHostFolders: (alias: string, dir: string) => invoke<HostFolder>("list_host_folders", { alias, dir }),
  agentOnHost: (alias: string, agent: WriterId, action: "sign-in" | "update") =>
    invoke<void>("agent_on_host", { alias, agent, action }),
  usageStatus: () => invoke<UsageStatus>("usage_status"),
  usageSet: (enabled: boolean, day: string) => invoke<UsageStatus>("usage_set", { enabled, day }),
  usageRecord: (day: string, event: string) => invoke<void>("usage_record", { day, event }),
  usageClear: () => invoke<UsageStatus>("usage_clear"),
  usageReveal: () => invoke<void>("usage_reveal"),
};

/** `alias:/path` names a folder on a host; a plain path one on this Mac. */
export function hostOf(key: string): string | null {
  return key.startsWith("/") ? null : (key.split(":", 1)[0] ?? null);
}

export function pathOf(key: string): string {
  return key.startsWith("/") ? key : key.slice(key.indexOf(":") + 1);
}

/** CodeNib answered 503: busy (writing the Wiki's first page, re-reading a
 *  changed repository, starting up), not broken. Asking again later works. */
export function isBusy(error: unknown): boolean {
  const text = error instanceof Error ? error.message : String(error);
  return text.startsWith("HTTP 503");
}

/** An error message without the transport's prefix. */
export function message(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error);
  return text.replace(/^HTTP \d+: /, "");
}
