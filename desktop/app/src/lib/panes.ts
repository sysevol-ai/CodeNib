// The window's two side panes: the sidebar, and next to it the task a file or
// page was opened from. Each closes on its own; with both closed the window is
// just the code or the page (focus mode). Both are remembered across
// launches. The task's open state is the agent panel's (lib/agent).

import { useSyncExternalStore } from "react";
import { closeAgent, isAgentOpen, showAgent, useAgent } from "./agent";

const LEFT = "codenib.sidebar-hidden";
const BEFORE_FOCUS = "codenib.before-focus";

let sidebarShown = localStorage.getItem(LEFT) !== "yes";
const heard = new Set<() => void>();

function keep(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // Forgotten next time only.
  }
}

export function setSidebarShown(shown: boolean) {
  if (shown === sidebarShown) return;
  sidebarShown = shown;
  keep(LEFT, shown ? "no" : "yes");
  heard.forEach((f) => f());
}

export function toggleSidebar() {
  setSidebarShown(!sidebarShown);
}

export function useSidebarShown(): boolean {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => sidebarShown,
  );
}

/** Focus mode is both panes closed. */
export function useFocusMode(): boolean {
  return !useSidebarShown() && !useAgent().open;
}

/** Close both panes, or open again the ones that were open before. */
export function toggleFocus() {
  const agentOpen = isAgentOpen();
  if (sidebarShown || agentOpen) {
    keep(BEFORE_FOCUS, JSON.stringify({ left: sidebarShown, right: agentOpen }));
    setSidebarShown(false);
    closeAgent();
    return;
  }
  let before = { left: true, right: true };
  try {
    before = { ...before, ...(JSON.parse(localStorage.getItem(BEFORE_FOCUS) ?? "null") ?? {}) };
  } catch {
    // Both, then.
  }
  // Leaving focus mode always brings something back.
  if (!before.left && !before.right) before = { left: true, right: true };
  setSidebarShown(before.left);
  if (before.right) showAgent();
}
