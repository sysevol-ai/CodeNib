// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useMemo, useState } from "react";

import HeroGraph from "@/components/HeroGraph";
import "@/components/HomeMap.css";
import type { RepoInfo, WikiAreaMap, WikiPageRef } from "@/lib/api";
import { routeFromJourney, type RouteCitation } from "@/lib/mapRoute";
import { AREA_COLORS } from "@/lib/wikiGraph";
import { extractJourney } from "@/lib/wikiPresentation";

export interface CapturedMap {
  id: string;
  label: string;
  language: string;
  repo: Pick<RepoInfo, "repo" | "commit_short" | "base_commit" | "source_url" | "file_count">;
  map: WikiAreaMap;
  pages: WikiPageRef[];
  /** The Overview's traced path, which the repository video reads. */
  overview: string;
  /** The Overview's citations, by evidence number, as file and first line. */
  citations?: (RouteCitation | null)[];
}

/**
 * The codenib.ai hero: the same map as the demo home, drawn from maps captured
 * at build time, so the marketing page makes no request to the demo. Pages and
 * the repository name open the Wiki on the demo.
 */
/** On codenib.ai blue marks links and what waits for the reader, so the
 *  map's areas take the other hues. */
const HOME_PALETTE = AREA_COLORS.filter((color) => color !== "#3987e5");

export default function LandingMap({ maps, demo }: { maps: CapturedMap[]; demo: string }) {
  const [selected, setSelected] = useState(maps[0]?.id);
  // The map walks on its own; a reader on a phone, who cannot point at it to
  // hold it, stops it here. A still map has nothing to stop.
  const [held, setHeld] = useState(false);
  const [still] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const current = maps.find((item) => item.id === selected) ?? maps[0];
  const route = useMemo(
    () =>
      current
        ? routeFromJourney(
            extractJourney(current.overview).journey,
            current.citations,
            current.map.areas.map((area) => area.id),
          )
        : null,
    [current],
  );
  if (!current) return null;
  const wiki = `${demo}/${encodeURIComponent(current.id)}`;
  return (
    <div className="home-map">
      <div className="home-map-bar">
        <div className="home-map-tabs" role="tablist" aria-label="Choose a repository">
          {maps.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={item.id === current.id}
              className={`home-map-tab${item.id === current.id ? " is-active" : ""}`}
              onClick={() => setSelected(item.id)}
            >
              {item.label}
              <span>{item.language}</span>
            </button>
          ))}
        </div>
        {!still && (
          <button type="button" className="home-map-hold" onClick={() => setHeld((on) => !on)}>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              {held ? <path d="M7 4.5v15l12-7.5z" /> : <path d="M8 5v14M16 5v14" />}
            </svg>
            <span>{held ? "Play the map" : "Pause the map"}</span>
          </button>
        )}
        <a className="home-map-all" href={`${demo}/browse`}>
          All Wikis <svg className="nf-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ marginLeft: 2, verticalAlign: "-2px" }}><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></svg>
        </a>
      </div>
      <HeroGraph
        key={current.id}
        repoName={current.repo.repo}
        pages={current.pages}
        map={current.map}
        route={route}
        held={held}
        palette={HOME_PALETTE}
        retryAreaLabels
        wikiHref={wiki}
        onPick={(page) => {
          window.location.href = `${wiki}?p=${encodeURIComponent(page)}`;
        }}
      />
    </div>
  );
}
