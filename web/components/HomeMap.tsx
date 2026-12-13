// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useState } from "react";

import SlowNote from "@/components/SlowNote";
import WikiField from "@/components/WikiField";
import { fieldScene, tracedRoute } from "@/lib/pointFieldScene";
import { AppLink, navigate } from "@/lib/router";
import "./HomeMap.css";
import {
  fetchWikiAreaMap,
  fetchWikiPage,
  fetchWikiTree,
  type RepoInfo,
  type WikiAreaMap,
  type WikiPageRef,
} from "@/lib/api";
import { routeFromJourney, type MapRoute } from "@/lib/mapRoute";
import { extractJourney, splitWikiMarkdown, type Journey } from "@/lib/wikiPresentation";

/** Repositories whose traced path lands in a named area at every step, one
 *  per language, so switching shows a different kind of system each time. */
export const HOME_MAP_REPOS: Array<{ id: string; label: string; language: string }> = [
  { id: "psf__requests", label: "requests", language: "Python" },
  { id: "gin-gonic__gin", label: "gin", language: "Go" },
  { id: "nushell__nushell", label: "nushell", language: "Rust" },
  { id: "fmtlib__fmt", label: "fmt", language: "C++" },
];

export interface Loaded {
  id: string;
  map: WikiAreaMap;
  pages: WikiPageRef[];
  journey: Journey | null;
}

type LoadedGraph = Pick<Loaded, "id" | "map" | "pages"> & { route: MapRoute | null };

const fmt = new Intl.NumberFormat("en-US");

const graphCache = new Map<string, Promise<LoadedGraph>>();

/** What the home map draws: the areas, the page tree and the Overview's main
 *  path. A missing Overview only leaves the path out. */
function loadRepoGraph(id: string): Promise<LoadedGraph> {
  let pending = graphCache.get(id);
  if (!pending) {
    pending = Promise.all([
      fetchWikiAreaMap(id),
      fetchWikiTree(id, { cachedOnly: true }),
      fetchWikiPage(id, "overview", { materializeMedia: false }).catch(() => null),
    ]).then(([map, tree, overview]) => ({
      id,
      map,
      pages: tree.pages,
      route: overview
        ? routeFromJourney(
            extractJourney(splitWikiMarkdown(overview.markdown || "").body).journey,
            overview.citations,
            map.areas.map((area) => area.id),
          )
        : null,
    }));
    pending.catch(() => graphCache.delete(id));
    graphCache.set(id, pending);
  }
  return pending;
}

const cache = new Map<string, Promise<Loaded>>();

/** Map, page tree and traced path of one prepared repository, shared. */
export function loadRepoMap(id: string): Promise<Loaded> {
  let pending = cache.get(id);
  if (!pending) {
    pending = Promise.all([
      fetchWikiAreaMap(id),
      fetchWikiTree(id, { cachedOnly: true }),
      fetchWikiPage(id, "overview", { materializeMedia: false }).catch(() => null),
    ]).then(([map, tree, overview]) => ({
      id,
      map,
      pages: tree.pages,
      journey: overview
        ? extractJourney(splitWikiMarkdown(overview.markdown || "").body).journey
        : null,
    }));
    pending.catch(() => cache.delete(id));
    cache.set(id, pending);
  }
  return pending;
}

/** The home page's live map: one indexed repository at a time, as a field of
 *  points spanning the stage, one per recorded symbol, the way codenib.ai
 *  draws its hero. Its Overview's main path replays across it. */
export default function HomeMap({ repos }: { repos: RepoInfo[] }) {
  // Only repositories this backend serves: a map is never requested for a
  // repository it does not have.
  const available = HOME_MAP_REPOS.filter((item) => repos.some((repo) => repo.id === item.id));
  const [chosen, setSelected] = useState<string | null>(null);
  const selected =
    chosen && available.some((item) => item.id === chosen) ? chosen : (available[0]?.id ?? null);
  const [loaded, setLoaded] = useState<LoadedGraph | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    setFailed(false);
    loadRepoGraph(selected)
      .then((value) => {
        if (!cancelled) setLoaded(value);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [selected]);

  // Warm the other maps after the first one is on screen.
  useEffect(() => {
    if (!loaded) return;
    const timer = window.setTimeout(() => {
      for (const item of available) if (item.id !== selected) void loadRepoGraph(item.id).catch(() => {});
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [loaded?.id]);

  const repo = repos.find((item) => item.id === selected) ?? null;
  const showing = loaded && loaded.id === selected ? loaded : null;
  // Keep the last map on screen while the next one loads, so a switch morphs
  // from one map to the other instead of blanking the stage.
  const drawn = showing ?? loaded;
  const scene = useMemo(
    () =>
      drawn && drawn.map.areas.some((area) => area.symbols > 0)
        ? fieldScene(drawn.id, drawn.map, tracedRoute(drawn.route))
        : null,
    [drawn],
  );

  // Before the repository list arrives, or when none of the prepared maps is
  // served here, there is nothing to draw.
  if (!selected) return null;

  const wiki = `/${encodeURIComponent(selected)}`;
  const counts = showing
    ? {
        areas: showing.map.areas.length,
        symbols: showing.map.areas.reduce((sum, area) => sum + area.symbols, 0),
        references: showing.map.links.reduce((sum, link) => sum + link.weight, 0),
      }
    : null;

  return (
    <WikiField
      layout="hero"
      scene={failed && !showing ? null : scene}
      areaHref={(area) => `${wiki}?p=${encodeURIComponent(area)}`}
      onNavigate={navigate}
      placeholder={
        failed ? (
          <span>This map could not be loaded. Pick another repository.</span>
        ) : (
          <SlowNote>Loading the map…</SlowNote>
        )
      }
      top={
        <>
          <div className="nf-bar">
            <div className="nf-tabs" role="tablist" aria-label="Choose a repository">
              {available.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={item.id === selected}
                  className={`nf-tab${item.id === selected ? " is-active" : ""}`}
                  onClick={() => setSelected(item.id)}
                >
                  {item.label}
                  <span>{item.language}</span>
                </button>
              ))}
            </div>
            <AppLink className="nf-all" href="/browse">
              All Wikis <span aria-hidden="true">→</span>
            </AppLink>
          </div>
          <div className="nf-head">
            <AppLink className="nf-repo" href={wiki}>
              {repo?.repo ?? selected.replace("__", "/")} <span aria-hidden="true">→</span>
            </AppLink>
            {counts ? (
              <span className="nf-count">
                {counts.areas}&nbsp;areas · {fmt.format(counts.symbols)}&nbsp;symbols ·{" "}
                {fmt.format(counts.references)}&nbsp;recorded references
              </span>
            ) : null}
          </div>
        </>
      }
    />
  );
}
