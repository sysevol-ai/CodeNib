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
export default function FieldHero({ maps, demo }: { maps: CapturedMap[]; demo: string }) {
  const [selected, setSelected] = useState(maps[0]?.id);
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
            <a className="nf-all" href={`${demo}/browse`}>
              All Wikis <span aria-hidden="true">→</span>
            </a>
          </div>
          <div className="nf-head">
            <a className="nf-repo" href={wiki}>
              {current.repo.repo} <span aria-hidden="true">→</span>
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
