// The code a view shows: the Wiki's own checkout, another worktree of it, or
// a branch read from git with no worktree made. The window names it by a
// checkout key (an absolute path, `alias:/path`, or `branch:name`); the
// repository's service, which runs on one machine, by `at` (a path there, or
// `branch:name`; "" for its own checkout).

import { useEffect, useSyncExternalStore } from "react";
import type { CheckoutView } from "./backend";
import { repoPath, useStore, type RepoFile } from "./store";

const BRANCH = "branch:";

/** The branch a checkout key names, if it names one. */
export function branchOf(checkout: string | undefined): string | null {
  return checkout?.startsWith(BRANCH) ? checkout.slice(BRANCH.length) : null;
}

export function branchKey(name: string): string {
  return BRANCH + name;
}

/** "alias:/path" as its host and path; a path on this Mac has no host. */
function split(key: string): { alias: string | null; path: string } {
  const remote = !key.startsWith("/") && key.includes(":/");
  return remote
    ? { alias: key.slice(0, key.indexOf(":")), path: key.slice(key.indexOf(":") + 1) }
    : { alias: null, path: key };
}

/** How the service names a checkout; null when it cannot read it (another
 *  clone, or one on another machine). */
export function placeOf(repo: string, checkout: string | undefined, list?: CheckoutView[]): string | null {
  if (!checkout || checkout === repo) return "";
  if (branchOf(checkout) !== null) return checkout;
  const known = list?.find((c) => c.key === checkout);
  if (known && (known.error || known.clone !== repo)) return null;
  const { alias, path } = split(checkout);
  return alias === split(repo).alias ? path : null;
}

/** The checkout key of a place the service named (a question's `at`). */
export function checkoutOf(repo: string, at: string | undefined): string | undefined {
  if (!at) return undefined;
  const { alias } = split(repo);
  return alias && branchOf(at) === null ? `${alias}:${at}` : at;
}

/** "feat/x" or "my-worktree": a place in a word or two. */
export function placeName(at: string): string {
  return branchOf(at) ?? at.split("/").pop() ?? at;
}

/** Where a change asked in `at` is merged, in a few words; undefined while
 *  the checkouts are not known. */
export function mergeTarget(repo: string, at: string | undefined, list?: CheckoutView[]): string | undefined {
  if (!at) return list?.find((c) => c.kind === "source")?.branch ?? undefined;
  const branch = branchOf(at);
  // A remote branch is never checked out: a local one that follows it is.
  if (branch !== null) return branch.startsWith("origin/") ? `the worktree of ${branch}` : branch;
  return list?.find((c) => c.key === checkoutOf(repo, at))?.branch ?? placeName(at);
}

/** An API path, read from a place. */
export function withPlace(path: string, at: string): string {
  return at ? `${path}${path.includes("?") ? "&" : "?"}at=${encodeURIComponent(at)}` : path;
}

export interface Shown {
  /** Where the service reads from; "" also for a checkout it cannot read. */
  at: string;
  /** The branch, when that is what is shown: there is nothing to edit. */
  branch: string | null;
  /** A clone the service cannot read: its own checkout is shown instead. */
  unread: boolean;
  /** The checkout key its files are on disk at; null for a branch. */
  disk: string | null;
}

export function useShown(repo: string, checkout: string | undefined): Shown {
  const { checkouts } = useStore();
  const at = placeOf(repo, checkout, checkouts[repo]);
  const branch = branchOf(checkout);
  return {
    at: at ?? "",
    branch,
    unread: at === null,
    disk: branch !== null ? null : at ? (checkout ?? repo) : repo,
  };
}

/** How often a place's files are listed again while the window is in front:
 *  an agent may be adding some. */
const EVERY_MS = 20_000;
const lists = new Map<string, RepoFile[]>();
const listeners = new Set<() => void>();

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** The files of the place shown; undefined until they are listed. */
export function usePlaceFiles(repo: string | undefined, at: string): RepoFile[] | undefined {
  const { data, call } = useStore();
  const d = repo ? data[repo] : undefined;
  const key = `${repo}\0${at}`;
  const path = at ? repoPath(d, withPlace("/files", at)) : null;
  const listed = useSyncExternalStore(subscribe, () => lists.get(key));
  useEffect(() => {
    if (!path || !repo) return;
    const ask = () => {
      if (document.visibilityState !== "visible") return;
      call<{ files: RepoFile[] }>(repo, "GET", path)
        .then(({ files }) => {
          const was = lists.get(key);
          if (was && was.length === files.length && was.every((f, i) => f.path === files[i].path)) return;
          lists.set(key, files);
          for (const l of listeners) l();
        })
        .catch(() => {
          // Gone (a removed worktree): the file view says so.
          if (lists.has(key)) return;
          lists.set(key, []);
          for (const l of listeners) l();
        });
    };
    ask();
    const timer = window.setInterval(ask, EVERY_MS);
    window.addEventListener("focus", ask);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", ask);
    };
  }, [repo, path, key, call]);
  return at ? listed : d?.files;
}
