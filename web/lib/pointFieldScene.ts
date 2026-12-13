// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { fetchWikiPage, fetchWikiTree, type WikiAreaMap, type WikiPage } from "@/lib/api";
import { routeFromJourney, stopPlace, type MapRoute } from "@/lib/mapRoute";
import type { FieldScene, FieldStop } from "@/lib/pointField";
import { buildWikiGraph } from "@/lib/wikiGraph";
import { extractJourney, splitWikiMarkdown } from "@/lib/wikiPresentation";

/**
 * A repository's map as a field of points: the areas laid out and coloured the
 * way its Wiki's own map draws them (the same call the catalog thumbnails
 * make), with the Overview's main path when there is one.
 */
export interface FieldRoute {
  kind: "traced" | "architecture";
  stops: FieldStop[];
  total: number;
}

/** The Overview's traced main path as field stops. */
export function tracedRoute(route: MapRoute | null): FieldRoute | null {
  if (!route) return null;
  return {
    kind: "traced",
    stops: route.stops.map((stop) => ({ areaId: stop.areaId, label: stop.label, place: stopPlace(stop), index: stop.index })),
    total: route.total,
  };
}

/**
 * Where an Overview has no traced path, the roles its architecture plan puts
 * on the primary path, each in the area the plan names. Like a traced path,
 * one that stays inside a single area is not worth replaying.
 */
export function architectureRoute(page: Pick<WikiPage, "media_slots">, areaIds: Iterable<string>): FieldRoute | null {
  const areas = new Set(areaIds);
  for (const slot of page.media_slots ?? []) {
    const contract = slot.render_contract;
    if (contract?.adapter !== "architecture" || contract.provenance !== "architecture-plan") continue;
    const nodes = new Map(contract.data.nodes.map((node) => [node.id, node]));
    const path = contract.data.primary_path.map((id) => nodes.get(id)).filter((node) => node !== undefined);
    const stops: FieldStop[] = [];
    path.forEach((node, index) => {
      const area = node.area?.id;
      if (area && areas.has(area)) stops.push({ areaId: area, label: node.label, place: null, index: index + 1 });
    });
    if (new Set(stops.map((stop) => stop.areaId)).size < 2) return null;
    return { kind: "architecture", stops, total: path.length };
  }
  return null;
}

export function fieldScene(key: string, map: WikiAreaMap, route: FieldRoute | null): FieldScene | null {
  if (!map.areas.length) return null;
  const graph = buildWikiGraph(
    map.areas.map((area) => ({ id: area.id, title: area.title, children: [] })),
    { ...map, available: true },
  );
  const areas = graph.nodes.filter((node) => node.kind === "area");
  const ids = new Set(areas.map((node) => node.id));
  return {
    key,
    areas: areas.map((node) => ({
      id: node.id,
      title: node.title,
      color: node.color,
      x: node.x,
      y: node.y,
      symbols: node.symbols ?? 0,
    })),
    links: map.links.map((link) => ({ source: link.source, target: link.target, weight: link.weight })),
    stops: (route?.stops ?? []).filter((stop) => ids.has(stop.areaId)),
    total: route?.total ?? 0,
    routeKind: route?.kind,
  };
}

const routes = new Map<string, Promise<FieldRoute | null>>();

/**
 * The main path of a prepared repository's Overview, or null when it has none.
 * Asking for a page that is not cached would start writing it, so the field
 * reads the Overview only when the cached page tree says it is ready.
 */
export function loadRoute(repoId: string, map: WikiAreaMap): Promise<FieldRoute | null> {
  let pending = routes.get(repoId);
  if (!pending) {
    pending = fetchWikiTree(repoId, { cachedOnly: true })
      .then((tree) =>
        tree.pages.find((page) => page.id === "overview")?.cache_state === "ready"
          ? fetchWikiPage(repoId, "overview", { materializeMedia: false })
          : Promise.reject(new Error("Overview not cached")),
      )
      .then((overview) => {
        const ids = map.areas.map((area) => area.id);
        const traced = routeFromJourney(
          extractJourney(splitWikiMarkdown(overview.markdown || "").body).journey,
          overview.citations,
          ids,
        );
        return tracedRoute(traced) ?? architectureRoute(overview, ids);
      })
      .catch(() => null);
    routes.set(repoId, pending);
  }
  return pending;
}
