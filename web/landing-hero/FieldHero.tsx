// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useMemo, useState } from "react";

import WikiField from "@/components/WikiField";
import { routeFromJourney, stopPlace } from "@/lib/mapRoute";
import type { FieldScene } from "@/lib/pointField";
import { buildWikiGraph } from "@/lib/wikiGraph";
import { extractJourney } from "@/lib/wikiPresentation";

import type { CapturedMap } from "./LandingMap";

const fmt = new Intl.NumberFormat("en-US");

/**
 * The codenib.ai hero as a field of points: the same captured maps, areas and
 * colours as the demo home, with one point per recorded symbol. The canvas
 * spans the whole hero; the areas sit beside the headline.
 */
export default function FieldHero({
  maps,
  demo,
  pausable = false,
}: {
  maps: CapturedMap[];
  demo: string;
  /** Offer a Pause control: the field moves on its own, and a reader who
   *  cannot point at it (a phone) or wants it still stops it here. */
  pausable?: boolean;
}) {
  const [selected, setSelected] = useState(maps[0]?.id);
  const [held, setHeld] = useState(false);
  const [still] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const current = maps.find((item) => item.id === selected) ?? maps[0];

  const scene = useMemo<FieldScene | null>(() => {
    if (!current) return null;
    const graph = buildWikiGraph(current.pages, current.map);
    const areaNodes = graph.nodes.filter((node) => node.kind === "area");
    const areaIds = new Set(areaNodes.map((node) => node.id));
    const route = routeFromJourney(
      extractJourney(current.overview).journey,
      current.citations,
      areaNodes.map((node) => node.id),
    );
    return {
      key: current.id,
      areas: areaNodes.map((node) => ({
        id: node.id,
        title: node.title,
        color: node.color,
        x: node.x,
        y: node.y,
        symbols: node.symbols ?? 0,
      })),
      links: current.map.links.map((link) => ({ source: link.source, target: link.target, weight: link.weight })),
      stops: (route?.stops ?? [])
        .filter((stop) => areaIds.has(stop.areaId))
        .map((stop) => ({ areaId: stop.areaId, label: stop.label, place: stopPlace(stop), index: stop.index })),
      total: route?.total ?? 0,
      routeKind: "traced",
    };
  }, [current]);

  if (!current) return null;
  const wiki = `${demo}/${encodeURIComponent(current.id)}`;
  const totalSymbols = current.map.areas.reduce((sum, area) => sum + area.symbols, 0);
  const totalRefs = current.map.links.reduce((sum, link) => sum + link.weight, 0);

  return (
    <WikiField
      layout="hero"
      scene={scene}
      held={held}
      areaHref={(area) => `${wiki}?p=${encodeURIComponent(area)}`}
      top={
        <>
          <div className="nf-bar">
            <div className="nf-tabs" role="tablist" aria-label="Choose a repository">
              {maps.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={item.id === current.id}
                  className={`nf-tab${item.id === current.id ? " is-active" : ""}`}
                  onClick={() => setSelected(item.id)}
                >
                  {item.label}
                  <span>{item.language}</span>
                </button>
              ))}
            </div>
            {pausable && !still ? (
              <button type="button" className="nf-hold" onClick={() => setHeld((on) => !on)}>
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  {held ? <path d="M7 4.5v15l12-7.5z" /> : <path d="M8 5v14M16 5v14" />}
                </svg>
                <span>{held ? "Play the map" : "Pause the map"}</span>
              </button>
            ) : null}
            <a className="nf-all" href={`${demo}/browse`}>
              All Wikis <svg className="nf-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ marginLeft: 2, verticalAlign: "-2px" }}><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></svg>
            </a>
          </div>
          <div className="nf-head">
            <a className="nf-repo" href={wiki}>
              {current.repo.repo} <svg className="nf-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ marginLeft: 2, verticalAlign: "-2px" }}><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></svg>
            </a>
            <span className="nf-count">
              {current.map.areas.length}&nbsp;areas · {fmt.format(totalSymbols)}&nbsp;symbols · {fmt.format(totalRefs)}
              &nbsp;recorded references
            </span>
          </div>
        </>
      }
    />
  );
}
