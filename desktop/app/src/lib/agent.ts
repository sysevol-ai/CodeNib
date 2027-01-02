// The task beside a file or page: the conversation keeps its place next to the
// sidebar while what is read comes and goes on its right. Views say what is on
// screen (a file, its selected lines, a page), and that goes along with the
// next message, so nobody has to say which file they mean.

import { useSyncExternalStore } from "react";
import type { Anchor } from "./model";

/** Lines or words selected in the view. */
export interface Picked {
  quote: string;
  /** Lines of a file. */
  start?: number;
  end?: number;
  /** Where on a page. */
  section?: string;
  block?: string;
}

/** What the window shows. */
export interface OnScreen {
  repo: string;
  /** The worktree or branch it is read from; "" for the Wiki's checkout. */
  at: string;
  file?: string;
  page?: string;
  /** A page's title. */
  title?: string;
  /** The page is this repository document (its path). */
  doc?: string;
}

interface State {
  open: boolean;
  screen: OnScreen | null;
  picked: Picked | null;
  /** Words to start the message with; `n` counts the times it was asked for. */
  seed: { n: number; text: string };
  /** The task each repository's panel is talking to. */
  talks: Record<string, string>;
}

const OPEN = "codenib.agent-open";
const TALKS = "codenib.agent-talks";

function kept<T>(key: string, fallback: T): T {
  try {
    return (JSON.parse(localStorage.getItem(key) ?? "null") as T | null) ?? fallback;
  } catch {
    return fallback;
  }
}

function keep(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Forgotten next time only.
  }
}

let state: State = {
  open: kept(OPEN, false),
  screen: null,
  picked: null,
  seed: { n: 0, text: "" },
  talks: kept(TALKS, {}),
};
const heard = new Set<() => void>();

function set(next: Partial<State>) {
  state = { ...state, ...next };
  heard.forEach((f) => f());
}

/** As it is now, for what is not drawn. */
export function agentState(): State {
  return state;
}

export function useAgent(): State {
  return useSyncExternalStore(
    (f) => {
      heard.add(f);
      return () => heard.delete(f);
    },
    () => state,
  );
}

/** Say what is on screen now; what was selected before no longer is. */
export function showOnScreen(screen: OnScreen | null) {
  set({ screen, picked: null });
}

export function pick(picked: Picked | null) {
  if (picked || state.picked) set({ picked });
}

/** Open the panel with the cursor in its box. */
export function askAgent(text = "", picked?: Picked) {
  keep(OPEN, true);
  set({ open: true, seed: { n: state.seed.n + 1, text }, ...(picked ? { picked } : {}) });
}

/** Open the pane without moving the cursor into it. */
export function showAgent() {
  keep(OPEN, true);
  // Clear the last ask, so the panel mounting again does not take focus.
  set({ open: true, seed: { n: 0, text: "" } });
}

export function closeAgent() {
  keep(OPEN, false);
  set({ open: false });
}

/** ⌘L and the toolbar's button: open it, or close it when it is in use. */
export function toggleAgent() {
  if (!state.open) return askAgent();
  if (document.activeElement?.closest(".agent-panel")) return closeAgent();
  askAgent();
}

export function talkTo(repo: string, task: string | null) {
  const talks = { ...state.talks };
  if (task) talks[repo] = task;
  else delete talks[repo];
  keep(TALKS, talks);
  set({ talks });
}

/** The thread kept beside a project's files is let go of once *tasks*, the
 *  project's list as it was at *asked*, no longer has it: it was deleted. One
 *  started since then is only not listed yet; its id says when that was. */
export function dropDeletedTalk(repo: string, tasks: { id: string }[], asked: number) {
  const talk = state.talks[repo];
  if (talk && startedAt(talk) < asked - 60_000 && !tasks.some((t) => t.id === talk)) talkTo(repo, null);
}

/** When a thread was started, in milliseconds: the first ten letters of its
 *  ULID, in Crockford's base 32. */
function startedAt(id: string): number {
  let at = 0;
  for (const letter of id.slice(0, 10).toUpperCase()) at = at * 32 + Math.max(0, "0123456789ABCDEFGHJKMNPQRSTVWXYZ".indexOf(letter));
  return at;
}

/** "FileEditor.tsx:12–30", as the panel names what goes along. */
export function screenLabel(screen: OnScreen, picked: Picked | null): string {
  // A page that did not open has no title to go by.
  if (!screen.file) return screen.title || "This page";
  const name = screen.file.split("/").pop() ?? screen.file;
  if (!picked?.start) return name;
  return picked.end && picked.end !== picked.start ? `${name}:${picked.start}–${picked.end}` : `${name}:${picked.start}`;
}

/** What is on screen, as the place a message is about. */
export function anchorOf(screen: OnScreen | null, picked: Picked | null): Anchor {
  if (!screen) return {};
  const at = screen.at ? { at: screen.at } : {};
  if (screen.file)
    return {
      path: screen.file,
      ...at,
      ...(picked?.start ? { start_line: picked.start, end_line: picked.end, quote: picked.quote.slice(0, 400) } : {}),
    };
  if (screen.page)
    return {
      page: screen.page,
      ...at,
      ...(picked ? { quote: picked.quote.slice(0, 300), section: picked.section, block: picked.block } : {}),
    };
  return {};
}

/** The file or page shown, as one key: a message is about it again only
 *  when this changes. */
export function screenKey(screen: OnScreen | null): string {
  if (!screen) return "";
  return `${screen.at}\0${screen.file ?? screen.doc ?? screen.page ?? ""}`;
}

/** The same, at the head of a message that carries on a conversation: the
 *  agent has its session and needs only what is meant now. */
export function aboutLines(screen: OnScreen, picked: Picked | null): string {
  const lines = picked?.start ? `:${picked.start}${picked.end && picked.end !== picked.start ? `-${picked.end}` : ""}` : "";
  const where = screen.file
    ? `${screen.file}${lines}`
    : screen.doc
      ? `${screen.doc} (the page “${screen.title ?? screen.doc}”)`
      : `the page “${screen.title ?? screen.page}”`;
  const quoted = picked ? picked.quote.split("\n").slice(0, 12) : [];
  return [where, ...quoted].map((l) => `> ${l}`).join("\n") + "\n\n";
}

/** A message split into what it is about and its words. */
export function splitAbout(text: string): { about: string; words: string } {
  const m = /^((?:> .*\n|>\n)+)\n([\s\S]*)$/.exec(text);
  if (!m) return { about: "", words: text };
  return { about: m[1].split("\n")[0].replace(/^> /, ""), words: m[2] };
}

/** Whether the pane is open now, outside React. */
export function isAgentOpen(): boolean {
  return state.open;
}
