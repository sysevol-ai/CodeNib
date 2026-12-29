import { useSyncExternalStore } from "react";
import { addedName, wordsOnly } from "./pictures";

// Threads not sent yet. Each stands in the sidebar under its project from the
// moment it is made, as the ones that ran do, and keeps the words typed in it
// until they are sent, also over a restart.

export interface NewThread {
  id: string;
  text: string;
  /** It was sent and its thread is being made: it is not sent again. */
  sending?: boolean;
}

/** `list` is newest first; `on` is the one its project's start page shows. */
interface Threads {
  list: NewThread[];
  on: string;
}

const KEY = "codenib.new-threads";
const NONE: Threads = { list: [], on: "" };

function read(): Record<string, Threads> {
  try {
    const kept = JSON.parse(localStorage.getItem(KEY) ?? "{}") as Record<string, NewThread[]>;
    return Object.fromEntries(Object.entries(kept).map(([repo, list]) => [repo, { list, on: list[0]?.id ?? "" }]));
  } catch {
    return {};
  }
}

let all = read();
const heard = new Set<() => void>();
const listen = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));

const filled = (t: NewThread) => !!t.text.trim();

function put(repo: string, next: Threads) {
  all = { ...all, [repo]: next };
  const kept = Object.entries(all).flatMap(([path, { list }]) => (list.some(filled) ? [[path, list.filter(filled).map(({ id, text }) => ({ id, text }))]] : []));
  localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(kept)));
  heard.forEach((tell) => tell());
}

const of = (repo: string) => all[repo] ?? NONE;

export function useNewThreads(repo: string): Threads {
  return useSyncExternalStore(listen, () => of(repo));
}

/** A blank thread to write in: the one there is, or one more. */
export function newThread(repo: string) {
  const { list } = of(repo);
  const blank = list.find((t) => !filled(t)) ?? { id: crypto.randomUUID(), text: "" };
  put(repo, { list: [blank, ...list.filter((t) => t !== blank)], on: blank.id });
}

/** A blank thread with words to begin from, for the person to finish and send. */
export function draftThread(repo: string, text: string) {
  newThread(repo);
  writeThread(repo, of(repo).on, text);
}

/** The start page is shown: it needs a thread to be about. */
export function someThread(repo: string) {
  const { list, on } = of(repo);
  if (list.some((t) => t.id === on)) return;
  if (list.length) put(repo, { list, on: list[0].id });
  else newThread(repo);
}

export const showThread = (repo: string, id: string) => put(repo, { ...of(repo), on: id });

export function writeThread(repo: string, id: string, text: string) {
  const { list, on } = of(repo);
  if (list.some((t) => t.id === id && t.text !== text)) put(repo, { list: list.map((t) => (t.id === id ? { ...t, text } : t)), on });
}

export function sendingThread(repo: string, id: string, sending: boolean) {
  const { list, on } = of(repo);
  put(repo, { list: list.map((t) => (t.id === id ? { ...t, sending } : t)), on });
}

/** The unsent threads on screen: once sent, the person is taken to its page
 *  only from its own box. */
export const onScreen = new Set<string>();

/** It was sent, or is not wanted. */
export function dropThread(repo: string, id: string) {
  const { list, on } = of(repo);
  const left = list.filter((t) => t.id !== id);
  put(repo, { list: left, on: on === id ? (left[0]?.id ?? "") : on });
}

/** Its words turn out to be about another project: they go there. */
export function moveThread(from: string, to: string, id: string) {
  const { list } = of(from);
  const moved = list.find((t) => t.id === id);
  if (!moved || from === to) return;
  dropThread(from, id);
  put(to, { list: [moved, ...of(to).list.filter(filled)], on: id });
}

export const threadTitle = (t: NewThread) => (filled(t) ? wordsOnly(t.text).split("\n")[0] || addedName(t.text) : "New thread");
