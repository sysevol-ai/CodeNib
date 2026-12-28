import { useEffect, useSyncExternalStore } from "react";
import { withPlace } from "./places";
import { repoPath, useStore } from "./store";

/** A file changed in the checkout and not committed yet. */
export type ChangedFile = { path: string; kind: "modified" | "added" | "deleted" | "renamed" | "new" };
export type Uncommitted = { branch: string; files: ChangedFile[] };

/** The letter a changed file carries in the tree, as editors mark it. */
export const KIND_LETTER: Record<ChangedFile["kind"], string> = {
  modified: "M",
  added: "A",
  new: "A",
  deleted: "D",
  renamed: "R",
};

/** How often the checkout is asked again while the window is in front. */
const EVERY_MS = 10_000;

const known = new Map<string, Uncommitted>();
const listeners = new Set<() => void>();
const asking = new Set<string>();

function tell() {
  for (const l of listeners) l();
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** One timer per repository, however many places show its changes. */
const watchers = new Map<string, { count: number; ask: () => void; stop: () => void }>();

function watch(repo: string, ask: () => void): () => void {
  let w = watchers.get(repo);
  if (!w) {
    const tick = () => watchers.get(repo)?.ask();
    const timer = window.setInterval(tick, EVERY_MS);
    window.addEventListener("focus", tick);
    w = {
      count: 0,
      ask,
      stop: () => {
        window.clearInterval(timer);
        window.removeEventListener("focus", tick);
      },
    };
    watchers.set(repo, w);
  }
  w.count += 1;
  w.ask = ask;
  ask();
  return () => {
    const now = watchers.get(repo);
    if (!now) return;
    now.count -= 1;
    if (now.count <= 0) {
      now.stop();
      watchers.delete(repo);
    }
  };
}

/** Ask the checkout again now (after a save, a commit). */
export function refreshUncommitted(repo: string, at = "") {
  watchers.get(`${repo}\0${at}`)?.ask();
}

/** The uncommitted files of the repository, or of another worktree of it
 *  (`at`), asked when shown and every few seconds while the window is in
 *  front; null until first known. */
export function useUncommitted(repo: string, at = ""): Uncommitted | null {
  const { data, call, repos } = useStore();
  const d = data[repo];
  const project = repos.find((r) => r.path === repo);
  const ready = project?.status === "ready" && !project.no_git;
  const path = ready ? repoPath(d, withPlace("/uncommitted", at)) : null;
  const key = `${repo}\0${at}`;
  const now = useSyncExternalStore(subscribe, () => known.get(key) ?? null);
  useEffect(() => {
    if (!path) return;
    const ask = () => {
      if (document.visibilityState !== "visible" || asking.has(key)) return;
      asking.add(key);
      call<Uncommitted>(repo, "GET", path)
        .then((u) => {
          if (JSON.stringify(known.get(key)) !== JSON.stringify(u)) {
            known.set(key, u);
            tell();
          }
        })
        .catch(() => {
          // Not a git checkout, or the service is restarting: no marks.
        })
        .finally(() => asking.delete(key));
    };
    return watch(key, ask);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, path]);
  return now;
}
