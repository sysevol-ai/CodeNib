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
/** Asked for in a window with no room for it: the sidebar gives it its own
 *  until it is put away. Nothing in the window lies over it or under it. */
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
  if (sidebarLent()) return setContextOver(false);
  setSidebarShown(!sidebarShown);
}

const sidebarLent = () => contextOver && !roomy;

function setContextOver(over: boolean) {
  contextOver = over;
  heard.forEach((f) => f());
}

export function useSidebarShown(): boolean {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => sidebarShown && !sidebarLent(),
  );
}

/** Whether the person has it open, whatever the window has room for. */
export const sidebarAsked = () => sidebarShown;

function setContextShown(shown: boolean) {
  contextShown = shown;
  contextOver = false;
  keep(RIGHT, shown ? "no" : "yes");
  heard.forEach((f) => f());
}

/** Whether the docs and files show on the right. */
export function useContextPane(fits: boolean): boolean {
  const how = useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => `${contextShown}:${contextOver}`,
  );
  const [shown, over] = how.split(":").map((x) => x === "true");
  return fits ? shown : over;
}

/** Whether it shows in the window as it is. */
export function useContextShown(): boolean {
  return useContextPane(roomy);
}

/** Whether there is room for it now; the window's shell says so, and whether
 *  a task's own pane has to go too when it is asked for. */
let roomy = true;
let taskInTheWay = false;
export function contextFits(fits: boolean, taskToo: boolean) {
  taskInTheWay = taskToo;
  if (fits === roomy) return;
  roomy = fits;
  queueMicrotask(() => heard.forEach((f) => f()));
}

export function toggleContext() {
  if (roomy) return setContextShown(!contextShown);
  if (!contextOver && taskInTheWay) closeAgent();
  setContextOver(!contextOver);
}

/** Whether a task shows a file's changes beside its conversation: they need
 *  the room a file does. The task says so; the window's shell lays it out. */
let changesOpen = false;
export function setChangesOpen(open: boolean) {
  if (open === changesOpen) return;
  changesOpen = open;
  heard.forEach((f) => f());
}
export function useChangesOpen(): boolean {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => changesOpen,
  );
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
