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

/** Forget a file's pages, after it was saved or edited here. */
export function forgetFile(key: string): void {
  files.delete(key);
  readAt.delete(key);
}

/** When each file's pages were last read from the service. */
const readAt = new Map<string, number>();
const FRESH_MS = 10_000;

export function touchFile(key: string): void {
  readAt.set(key, Date.now());
}

/** Read so recently that opening it need not ask again. */
export function fresh(key: string): boolean {
  return Date.now() - (readAt.get(key) ?? 0) < FRESH_MS;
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

/** What is kept of a file's first ``upTo`` lines: every page up to the
 *  file's end, or nothing. */
export function cachedSource(key: string, base: string | null, file: string, upTo: number, at = ""): Source | null {
  const got = files.get(key);
  if (!got || !base) return null;
  const pages: Source[] = [];
  for (const path of pagePaths(base, file, upTo, at)) {
    const page = got.get(path);
    if (!page) return null;
    pages.push(page);
    if (isLast(page, path)) break;
  }
  return joinPages(pages);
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

/** Files' histories (repository memory), by their API path. */
const histories = new Map<string, MemoryAnswer>();

export function cachedHistory(path: string | null): MemoryAnswer | undefined {
  return path ? histories.get(path) : undefined;
}

export function rememberHistory(path: string, answer: MemoryAnswer): void {
  if (answer.status !== "ready") return;
  histories.delete(path);
  histories.set(path, answer);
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
  const history = `${base}/memory/file?path=${encodeURIComponent(file)}`;
  if (cachedSource(key, base, file, WHOLE_LINES) && histories.has(history)) return () => {};
  const timer = window.setTimeout(() => {
    hovering.delete(key);
    void readPages(call, repo, filePages(key), pagePaths(base, file, WHOLE_LINES), false)
      .then((pages) => pages[0] && touchFile(key))
      .catch(() => {});
    if (!histories.has(history))
      void call<MemoryAnswer>(repo, "GET", history)
        .then((answer) => rememberHistory(history, answer))
        .catch(() => {});
  }, 120);
  window.clearTimeout(hovering.get(key));
  hovering.set(key, timer);
  return () => {
    window.clearTimeout(timer);
    hovering.delete(key);
  };
}
