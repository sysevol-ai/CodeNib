import { useSyncExternalStore } from "react";

/** Whether a repository shows the pages CodeNib writes (the Wiki) beside its
 *  own documents. The desktop app lands on what the authors wrote: off when
 *  the repository has documents of its own, on when it has none. The person
 *  chooses per repository, on this Mac. */
const KEY = "codenib.wiki-pages:";
const listeners = new Set<() => void>();

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function setWikiPages(repo: string, on: boolean) {
  try {
    localStorage.setItem(KEY + repo, on ? "on" : "off");
  } catch {
    // Forgotten next time only.
  }
  for (const l of listeners) l();
}

export function useWikiPages(repo: string, hasDocs: boolean): boolean {
  const choice = useSyncExternalStore(subscribe, () => {
    try {
      return localStorage.getItem(KEY + repo);
    } catch {
      return null;
    }
  });
  return choice === null ? !hasDocs : choice === "on";
}
