import type { MemoryAnswer, Source } from "./model";
import { withPlace } from "./places";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

/** Lines the service sends a request at most, and how many a file shows at
 *  once before it goes on by pages (see FileView). */
export const PAGE = 1000;
export const WHOLE_LINES = 5 * PAGE;

/** Files read this session: a file opened again (or hovered first) shows at
 *  once from here while a fresh copy is read, as Wiki pages do. Pages of one
 *  file by their API path; the latest files only, in memory. */
const files = new Map<string, Map<string, Source>>();
const KEEP_FILES = 40;

export function fileKey(repo: string, file: string, id: string, at = ""): string {
  return `${repo}\u0000${file}\u0000${id}\u0000${at}`;
}

/** The pages kept for a file, made the most recent. */
export function filePages(key: string): Map<string, Source> {
  let got = files.get(key);
  if (got) files.delete(key);
  else got = new Map();
  files.set(key, got);
  for (const old of [...files.keys()].slice(0, Math.max(0, files.size - KEEP_FILES))) files.delete(old);
  return got;
}

/** The API paths of a file's first ``upTo`` lines, a page each. */
export function pagePaths(base: string, file: string, upTo: number, at = ""): string[] {
  const paths: string[] = [];
  for (let start = 1; start <= upTo; start += PAGE) {
    const end = Math.min(start + PAGE - 1, upTo);
    paths.push(withPlace(`${base}/source?file=${encodeURIComponent(file)}&start=${start}&end=${end}&definition=false`, at));
  }
  return paths;
}

/** Pages joined in order while they follow on; a short page is the end. */
export function joinPages(pages: (Source | null | undefined)[]): Source | null {
  if (!pages[0]) return null;
  let joined: Source = pages[0];
  for (const page of pages.slice(1)) {
    if (!page || joined.end_line < page.start_line - 1 || page.end_line < page.start_line) break;
    joined = { ...joined, end_line: page.end_line, content: joined.content + page.content };
  }
  return joined;
}

/** The last line a page path asks for. */
function pageEnd(path: string): number {
  return Number(/[?&]end=(\d+)/.exec(path)?.[1] ?? 0);
}

/** A page that stops before the lines it was asked for: the file's end. */
function isLast(page: Source, path: string): boolean {
  return page.end_line < pageEnd(path);
}

/** Read a file's pages: the first, then the rest only when the first is
 *  full. The service answers one request at a time, so the four empty pages
 *  past a short file's end cost as much as the file (~80 ms). Pages kept in
 *  ``got`` are reused unless ``again``; a page that fails keeps its old
 *  copy, or is null. */
export async function readPages(
  call: Call,
  repo: string,
  got: Map<string, Source>,
  paths: string[],
  again: boolean,
  /** Given the first page when more follow, to show it meanwhile. */
  onFirst?: (page: Source) => void,
): Promise<(Source | null)[]> {
  const one = (path: string): Promise<Source | null> => {
    const kept = got.get(path);
    if (kept && !again) return Promise.resolve(kept);
    return call<Source>(repo, "GET", path)
      .then((page) => {
        got.set(path, page);
        return page;
      })
      .catch(() => kept ?? null);
  };
  const first = paths[0] ? await one(paths[0]) : null;
  if (!first || isLast(first, paths[0])) return [first];
  onFirst?.(first);
  return [first, ...(await Promise.all(paths.slice(1).map(one)))];
}

/** The caches below keep what a project's service answered by project and API
 *  path: a clone on another machine has the same paths as the one here. */
const keyOf = (repo: string, path: string) => `${repo}\u0000${path}`;

/** Files' text as on disk, whole: what the editor opens. */
const texts = new Map<string, string>();

export function rawPath(base: string, file: string, at = ""): string {
  return withPlace(`${base}/files/raw?path=${encodeURIComponent(file)}`, at);
}

export function cachedText(repo: string, path: string | null): string | undefined {
  return path ? texts.get(keyOf(repo, path)) : undefined;
}

export function rememberText(repo: string, path: string, text: string): void {
  const key = keyOf(repo, path);
  texts.delete(key);
  texts.set(key, text);
  for (const old of [...texts.keys()].slice(0, Math.max(0, texts.size - KEEP_FILES))) texts.delete(old);
}

/** Read a file's text as it is on disk now. */
export async function readText(call: Call, repo: string, path: string): Promise<string> {
  const { content } = await call<{ content: string }>(repo, "GET", path);
  rememberText(repo, path, content);
  return content;
}

/** Documents as the Wiki shows them: one opened again shows at once while it
 *  is read again. */
const documents = new Map<string, string>();

export function cachedDocument(repo: string, path: string | null): string | undefined {
  return path ? documents.get(keyOf(repo, path)) : undefined;
}

export async function readDocument(call: Call, repo: string, path: string): Promise<string> {
  const { markdown } = await call<{ markdown: string }>(repo, "GET", path);
  const key = keyOf(repo, path);
  documents.delete(key);
  documents.set(key, markdown);
  for (const old of [...documents.keys()].slice(0, Math.max(0, documents.size - KEEP_FILES))) documents.delete(old);
  return markdown;
}

/** Files' histories (repository memory). */
const histories = new Map<string, MemoryAnswer>();

export function cachedHistory(repo: string, path: string | null): MemoryAnswer | undefined {
  return path ? histories.get(keyOf(repo, path)) : undefined;
}

export function rememberHistory(repo: string, path: string, answer: MemoryAnswer): void {
  if (answer.status !== "ready") return;
  const key = keyOf(repo, path);
  histories.delete(key);
  histories.set(key, answer);
  for (const old of [...histories.keys()].slice(0, Math.max(0, histories.size - KEEP_FILES))) histories.delete(old);
}

const hovering = new Map<string, number>();

/** Read a file (and its history) the pointer rests on, 120 ms so passing
 *  over a list costs nothing: the click that follows shows it at once. */
export function prefetchFile(call: Call, repo: string, id: string | undefined, file: string): () => void {
  if (!id) return () => {};
  // A picture (or other binary) is not read as text: its view loads it whole.
  if (/\.(png|jpe?g|gif|webp|svg|avif|bmp|ico|pdf|zip|gz|woff2?|ttf)$/i.test(file)) return () => {};
  const base = `/api/repos/${encodeURIComponent(id)}`;
  const key = fileKey(repo, file, id);
  const raw = rawPath(base, file);
  const history = `${base}/memory/file?path=${encodeURIComponent(file)}`;
  if (cachedText(repo, raw) !== undefined && cachedHistory(repo, history)) return () => {};
  const timer = window.setTimeout(() => {
    hovering.delete(key);
    void readText(call, repo, raw).catch(() => {});
    if (!cachedHistory(repo, history))
      void call<MemoryAnswer>(repo, "GET", history)
        .then((answer) => rememberHistory(repo, history, answer))
        .catch(() => {});
  }, 120);
  window.clearTimeout(hovering.get(key));
  hovering.set(key, timer);
  return () => {
    window.clearTimeout(timer);
    hovering.delete(key);
  };
}
