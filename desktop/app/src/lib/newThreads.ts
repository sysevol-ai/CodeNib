import { useSyncExternalStore } from "react";
import { addedName, splitPictures, wordsOnly } from "./pictures";

// Threads not sent yet. Each stands in the sidebar under its project from the
// moment it is made, as the ones that ran do, and keeps the words typed in it
// until they are sent, also over a restart.

export interface NewThread {
  id: string;
  text: string;
  /** It was sent and its thread is being made: it is not sent again. */
  sending?: boolean;
  /** It was sent before it could start: it goes once its project is open. */
  held?: { crew: boolean };
  /** The machine it is to run on, which does not have the project yet. No
   *  alias is this Mac; `folder` is where the project goes there. */
  to?: Place;
  /** The project whose service keeps the files its words name, when that is
   *  not the one the thread is in. */
  kept?: string;
}

export interface Place {
  alias: string;
  folder: string;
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
  const kept = Object.entries(all).flatMap(([path, { list }]) => (list.some(filled) ? [[path, list.filter(filled).map(({ id, text, to, kept }) => ({ id, text, to, kept }))]] : []));
  localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(kept)));
  heard.forEach((tell) => tell());
}

const of = (repo: string) => all[repo] ?? NONE;

export function useNewThreads(repo: string): Threads {
  return useSyncExternalStore(listen, () => of(repo));
}

/** Every project's threads not sent yet, by its path. */
export const useAllNewThreads = () => useSyncExternalStore(listen, () => all);

/** A blank thread to write in: the one there is, or one more. */
export function newThread(repo: string) {
  const { list } = of(repo);
  const blank = list.find((t) => !filled(t)) ?? { id: crypto.randomUUID(), text: "" };
  put(repo, { list: [blank, ...list.filter((t) => t !== blank)], on: blank.id });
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

function change(repo: string, id: string, what: Partial<NewThread>) {
  const { list, on } = of(repo);
  if (list.some((t) => t.id === id)) put(repo, { list: list.map((t) => (t.id === id ? { ...t, ...what } : t)), on });
}

export const sendingThread = (repo: string, id: string, sending: boolean) => change(repo, id, { sending });
export const holdThread = (repo: string, id: string, held: NewThread["held"]) => change(repo, id, { held });
export const aimThread = (repo: string, id: string, to: Place | undefined) => change(repo, id, { to });
/** The files its words name are kept by its own project now. */
export const settleThread = (repo: string, id: string, text: string) => change(repo, id, { text, kept: undefined });
export const theThread = (repo: string, id: string) => of(repo).list.find((t) => t.id === id);

/** The unsent threads on screen: once sent, the person is taken to its page
 *  only from its own box. */
export const onScreen = new Set<string>();

/** It was sent, or is not wanted. */
export function dropThread(repo: string, id: string) {
  const { list, on } = of(repo);
  const left = list.filter((t) => t.id !== id);
  put(repo, { list: left, on: on === id ? (left[0]?.id ?? "") : on });
}

/** Its words turn out to be about another project, or are to run on another
 *  machine: they go to that project. */
export function moveThread(from: string, to: string, id: string) {
  const { list } = of(from);
  const moved = list.find((t) => t.id === id);
  if (!moved || from === to) return;
  dropThread(from, id);
  const kept = moved.kept ?? (splitPictures(moved.text).paths.length ? from : undefined);
  const there = { ...moved, to: undefined, kept: kept === to ? undefined : kept };
  put(to, { list: [there, ...of(to).list.filter(filled)], on: id });
}

export const threadTitle = (t: NewThread) => (filled(t) ? wordsOnly(t.text).split("\n")[0] || addedName(t.text) : "New thread");
