import { useEffect, useSyncExternalStore } from "react";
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
export function refreshUncommitted(repo: string) {
  watchers.get(repo)?.ask();
}

/** The repository's uncommitted files, asked when shown and every few
 *  seconds while the window is in front; null until first known. */
export function useUncommitted(repo: string): Uncommitted | null {
  const { data, call, repos } = useStore();
  const d = data[repo];
  const ready = repos.find((r) => r.path === repo)?.status === "ready";
  const path = ready ? repoPath(d, "/uncommitted") : null;
  const now = useSyncExternalStore(subscribe, () => known.get(repo) ?? null);
  useEffect(() => {
    if (!path) return;
    const ask = () => {
      if (document.visibilityState !== "visible" || asking.has(repo)) return;
      asking.add(repo);
      call<Uncommitted>(repo, "GET", path)
        .then((u) => {
          if (JSON.stringify(known.get(repo)) !== JSON.stringify(u)) {
            known.set(repo, u);
            tell();
          }
        })
        .catch(() => {
          // Not a git checkout, or the service is restarting: no marks.
        })
        .finally(() => asking.delete(repo));
    };
    return watch(repo, ask);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, path]);
  return now;
}
