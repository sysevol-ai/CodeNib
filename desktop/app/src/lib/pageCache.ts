import type { Page } from "./model";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

/** Wiki pages already fetched this session, by their API path. A page
 *  opened again shows at once from here while a fresh copy is fetched, the
 *  way a native app shows what it has in memory. */
const pages = new Map<string, Page>();
const inFlight = new Map<string, Promise<Page>>();

// The latest pages also stay on disk, so the next launch opens on them
// before the service is up.
const SAVED = "codenib.page:";
const ORDER = "codenib.page-order";
const KEEP = 60;

function save(path: string, page: Page) {
  try {
    const order = (JSON.parse(localStorage.getItem(ORDER) ?? "[]") as string[]).filter((p) => p !== path);
    order.push(path);
    for (const old of order.splice(0, Math.max(0, order.length - KEEP))) localStorage.removeItem(SAVED + old);
    localStorage.setItem(SAVED + path, JSON.stringify(page));
    localStorage.setItem(ORDER, JSON.stringify(order));
  } catch {
    // A full store only costs the instant open.
  }
}

export function cachedPage(path: string): Page | undefined {
  const held = pages.get(path);
  if (held) return held;
  try {
    const raw = localStorage.getItem(SAVED + path);
    if (!raw) return undefined;
    const page = JSON.parse(raw) as Page;
    pages.set(path, page);
    return page;
  } catch {
    return undefined;
  }
}

/** Fetch a page (an earlier version or a draft when it is not written yet;
 *  this never starts writing it), sharing one request between callers. */
export function fetchPage(call: Call, repo: string, path: string): Promise<Page> {
  const running = inFlight.get(path);
  if (running) return running;
  const request = call<Page>(repo, "GET", `${path}?stale_ok=1`)
    .then((page) => {
      pages.set(path, page);
      save(path, page);
      return page;
    })
    .finally(() => inFlight.delete(path));
  inFlight.set(path, request);
  return request;
}

/** Keep a newer copy of a page, such as one the writer just finished. */
export function rememberPage(path: string, page: Page): void {
  pages.set(path, page);
  save(path, page);
}

let warming: { stop: boolean } | null = null;

/** While nothing else happens, fetch the given pages one at a time, so the
 *  first visit to each is instant too. A new call stops the last one. */
export function warmPages(call: Call, repo: string, paths: string[]): () => void {
  if (warming) warming.stop = true;
  const run = { stop: false };
  warming = run;
  void (async () => {
    for (const path of paths) {
      if (run.stop) return;
      if (pages.has(path)) continue;
      // Wait for the page shown first, and leave the service room between.
      await new Promise((r) => window.setTimeout(r, 250));
      if (run.stop) return;
      try {
        await fetchPage(call, repo, path);
      } catch {
        // A page that fails here is fetched again when it is opened.
      }
    }
  })();
  return () => {
    run.stop = true;
  };
}

const hoverTimers = new Map<string, number>();

/** Fetch a page the pointer rests on (120 ms, so passing over a list costs
 *  nothing), so the click that follows opens it at once. */
export function prefetchOnHover(call: Call, repo: string, path: string | null): () => void {
  if (!path || pages.has(path) || inFlight.has(path)) return () => {};
  const timer = window.setTimeout(() => {
    hoverTimers.delete(path);
    void fetchPage(call, repo, path).catch(() => {});
  }, 120);
  hoverTimers.set(path, timer);
  return () => {
    window.clearTimeout(timer);
    hoverTimers.delete(path);
  };
}
