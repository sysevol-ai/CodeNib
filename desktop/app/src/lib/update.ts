import { useSyncExternalStore } from "react";
import { toast } from "sonner";
import { invoke } from "./backend";

/** A newer version of the app, from its releases. */
interface NewVersion {
  version: string;
  page: string;
  /** This copy can put it in its own place; one built from source cannot. */
  installs: boolean;
}

export type Update = NewVersion & { stage: "found" | "loading" | "ready" };

let update: Update | null = null;
const listeners = new Set<() => void>();
const set = (next: Update | null) => {
  update = next;
  listeners.forEach((tell) => tell());
};

export function useUpdate(): Update | null {
  return useSyncExternalStore(
    (tell) => {
      listeners.add(tell);
      return () => listeners.delete(tell);
    },
    () => update,
  );
}

const why = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** Look for a newer version. Only when the person asked is it said that there
 *  is none, or that it could not be found out. */
export async function lookForUpdate(asked = false) {
  if (update && update.stage !== "found") return;
  try {
    const found = await invoke<NewVersion | null>("update_check");
    set(found ? { ...found, stage: "found" } : null);
    if (asked) toast(found ? `CodeNib ${found.version} is out` : "CodeNib is up to date");
  } catch (error) {
    if (asked) toast.error("Could not look for a new version", { description: why(error) });
  }
}

/** The next step towards it: download it, then restart into it. */
export async function takeUpdate() {
  const now = update;
  if (!now || now.stage === "loading") return;
  if (!now.installs) return void invoke("open_external", { url: now.page });
  if (now.stage === "ready") return void invoke("update_restart").catch((error) => toast.error("Could not restart", { description: why(error) }));
  set({ ...now, stage: "loading" });
  try {
    await invoke("update_prepare");
    set({ ...now, stage: "ready" });
  } catch (error) {
    set(now);
    toast.error("Could not update CodeNib", { description: why(error), action: { label: "Open its page", onClick: () => void invoke("open_external", { url: now.page }) } });
  }
}

const DAY = 24 * 60 * 60 * 1000;

/** Look soon after the app opens, once it is done starting, then daily. */
export function watchForUpdates() {
  const first = window.setTimeout(() => void lookForUpdate(), 20_000);
  const daily = window.setInterval(() => void lookForUpdate(), DAY);
  return () => {
    window.clearTimeout(first);
    window.clearInterval(daily);
  };
}
