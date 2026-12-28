// A project on its way to a machine that does not have it. It goes on while
// the person looks elsewhere, so how far it is stands here and not in the box
// that asked for it.

import { useSyncExternalStore } from "react";
import { backend, listen, message, type PlaceProgress, type RepoView } from "./backend";
import type { Place } from "./newThreads";
import { useStore } from "./store";

/** `alias` is the machine it goes to; none is this Mac. */
export type Placing = { alias: string } & (
  /** `copying`: this Mac sends its copy; else the machine clones it. */
  | { state: "going"; step: "install" | PlaceProgress["step"]; percent: number | null; copying: boolean }
  /** The machine cannot read it, or cannot reach where it comes from. */
  | { state: "refused"; why: "access" | "network"; copy: boolean }
  | { state: "failed"; error: string; copying: boolean }
);

let all: Record<string, Placing | undefined> = {};
const heard = new Set<() => void>();
const subscribe = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));
function put(run: string, now: Placing | undefined) {
  all = { ...all, [run]: now };
  heard.forEach((tell) => tell());
}

/** How far the one that *run* names is; nothing when none is on its way. */
export const usePlacing = (run: string): Placing | undefined => useSyncExternalStore(subscribe, () => all[run]);
export const forgetPlacing = (run: string) => all[run] && put(run, undefined);
export const isGoing = (run: string) => all[run]?.state === "going";

let listening = false;
function follow() {
  if (listening) return;
  listening = true;
  void listen<PlaceProgress>("codenib://placing", ({ run, step, percent }) => {
    const now = all[run];
    if (now?.state === "going") put(run, { ...now, step, percent });
  });
}

// Which try of a run is the one that counts: stopping it, or trying again,
// makes the last one nobody's, also while it still ends on the machine.
const tries = new Map<string, number>();
const nextTry = (run: string) => {
  const n = (tries.get(run) ?? 0) + 1;
  tries.set(run, n);
  return n;
};

export function stopPlacing(run: string) {
  nextTry(run);
  put(run, undefined);
  void backend.stopPlacing(run);
}

/** Puts a project on a machine: CodeNib first, where it is missing, then the
 *  project, by its path in the app or its name on GitHub, or a new, empty one.
 *  Gives it as it is there, or nothing when it did not get there. */
export function usePlaceProject() {
  const { hosts, probeHost, updateHost, refreshRepos, refreshHosts } = useStore();
  return async (run: string, what: { repo?: string; slug?: string; fresh?: boolean }, to: Place, copying = false): Promise<RepoView | null> => {
    if (isGoing(run)) return null;
    follow();
    const mine = nextTry(run);
    const stopped = () => tries.get(run) !== mine;
    const { alias } = to;
    const going = (step: "install" | "connect") => put(run, { state: "going", alias, step, percent: null, copying });
    going("connect");
    try {
      if (to.alias) {
        const known = hosts.find((h) => h.alias === to.alias);
        const host = known?.probed && known.reachable && known.version && !known.outdated ? known : await probeHost(to.alias);
        if (!host?.reachable) throw new Error(host?.error ?? `${to.alias} did not answer`);
        if (!host.git) throw new Error(`Git is not installed on ${to.alias}`);
        if (!host.version || host.outdated) {
          if (stopped()) return null;
          going("install");
          const failed = await updateHost(to.alias);
          if (stopped()) return null;
          if (failed) throw new Error(`CodeNib did not install on ${to.alias}. ${failed}`);
          going("connect");
        }
      }
      if (stopped()) return null;
      const placed = await backend.placeProject({
        run,
        alias: to.alias || null,
        folder: to.folder,
        repo: what.repo ?? null,
        slug: what.slug ?? null,
        copy: copying,
        fresh: !!what.fresh,
      });
      if (placed.project) {
        await refreshRepos();
        void refreshHosts();
      }
      if (stopped()) return null;
      put(run, placed.refused ? { state: "refused", alias, why: placed.refused, copy: placed.copy } : undefined);
      return placed.project;
    } catch (error) {
      // One the person stopped has nothing more to say.
      if (!stopped()) put(run, { state: "failed", alias, error: message(error), copying });
      return null;
    }
  };
}
