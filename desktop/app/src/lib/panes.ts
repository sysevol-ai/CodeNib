// The window's side panes: the sidebar, next to it the task a file or page was
// opened from, and on the right what the work is about (its docs and files).
// Each closes on its own; with all closed the window is just the code or the
// page (focus mode). They are remembered across launches. The task's open
// state is the agent panel's (lib/agent).

import { useSyncExternalStore } from "react";
import { closeAgent, isAgentOpen, showAgent, useAgent } from "./agent";

const LEFT = "codenib.sidebar-hidden";
const RIGHT = "codenib.context-hidden";
const BEFORE_FOCUS = "codenib.before-focus";

let sidebarShown = localStorage.getItem(LEFT) !== "yes";
let contextShown = localStorage.getItem(RIGHT) !== "yes";
/** Shown over the page in a window with no room for it, until it is left. */
let contextOver = false;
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

function setContextShown(shown: boolean) {
  contextShown = shown;
  contextOver = false;
  keep(RIGHT, shown ? "no" : "yes");
  heard.forEach((f) => f());
}

/** Whether the docs and files show on the right: beside the page where there
 *  is room, over it when asked for where there is not. */
export function useContextPane(fits: boolean): "beside" | "over" | null {
  const how = useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => `${contextShown}:${contextOver}`,
  );
  const [shown, over] = how.split(":").map((x) => x === "true");
  if (fits) return shown ? "beside" : null;
  return over ? "over" : null;
}

/** Whether it shows in the window as it is. */
export function useContextShown(): boolean {
  return !!useContextPane(roomy);
}

/** Whether there is room for it now; the window's shell says so. */
let roomy = true;
export function contextFits(fits: boolean) {
  roomy = fits;
}

export function toggleContext() {
  if (roomy) return setContextShown(!contextShown);
  contextOver = !contextOver;
  heard.forEach((f) => f());
}

/** Something was opened from it: over a page, it steps aside. */
export function leaveContext() {
  if (!contextOver) return;
  contextOver = false;
  heard.forEach((f) => f());
}

/** Whether every pane is closed. */
export function useFocusMode(): boolean {
  return !useSidebarShown() && !useAgent().open && !useContextShown();
}

/** Close the panes, or open again the ones that were open before. */
export function toggleFocus() {
  const agentOpen = isAgentOpen();
  if (sidebarShown || agentOpen || (roomy && contextShown)) {
    keep(BEFORE_FOCUS, JSON.stringify({ left: sidebarShown, right: agentOpen, context: contextShown }));
    setContextShown(false);
    setSidebarShown(false);
    closeAgent();
    return;
  }
  let before = { left: true, right: true, context: true };
  try {
    before = { ...before, ...(JSON.parse(localStorage.getItem(BEFORE_FOCUS) ?? "null") ?? {}) };
  } catch {
    // Both, then.
  }
  // Leaving focus mode always brings something back.
  if (!before.left && !before.right && !before.context) before = { left: true, right: true, context: true };
  setSidebarShown(before.left);
  setContextShown(before.context);
  if (before.right) showAgent();
}
