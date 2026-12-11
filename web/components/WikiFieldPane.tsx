// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useState, type ReactNode } from "react";

import SlowNote from "@/components/SlowNote";
import WikiField from "@/components/WikiField";
import type { WikiAreaMap } from "@/lib/api";
import { fieldScene, loadRoute, type FieldRoute } from "@/lib/pointFieldScene";
import type { WikiGraph } from "@/lib/wikiGraph";
import "./WikiFieldPane.css";

const number = new Intl.NumberFormat("en-US");

/** Which drawing the Wiki's map pane uses: the field of points, or the page graph. */
export type MapView = "points" | "graph";
const VIEW_KEY = "codenib:wiki-map-view";

export function storedMapView(): MapView {
  try {
    return window.localStorage.getItem(VIEW_KEY) === "graph" ? "graph" : "points";
  } catch {
    return "points";
  }
}

export function storeMapView(view: MapView) {
  try {
    window.localStorage.setItem(VIEW_KEY, view);
  } catch {
    // A private window keeps the choice for this page only.
  }
}

/** The two drawings of the map, side by side in the pane's controls. */
export function MapViewSwitch({ view, onChange }: { view: MapView; onChange: (view: MapView) => void }) {
  return (
    <div className="map-view-switch" role="group" aria-label="Map drawing">
      <button type="button" aria-pressed={view === "points"} onClick={() => onChange("points")}>
        Points
      </button>
      <button type="button" aria-pressed={view === "graph"} onClick={() => onChange("graph")}>
        Graph
      </button>
    </div>
  );
}

/** Whether a repository's map can be drawn as points: it records symbols. */
export function fieldReady(map: WikiAreaMap | null): map is WikiAreaMap {
  return !!map && map.areas.some((area) => area.symbols > 0);
}

/**
 * The Wiki's map pane as a field of points, one per recorded symbol, as the
 * home page draws it. The area of the page being read is lit; on the Overview
 * its main path replays. Pages under an area, open activity and the recorded
 * reference behind each line stay in the graph drawing.
 *
 * While the map is on its way the field is empty; its points fly in once it is
 * here, so nothing is drawn that then has to give way.
 */
export default function WikiFieldPane({
  repoId,
  map,
  graph,
  activeId,
  onPick,
  onHide,
  onResizeReader,
  controls,
}: {
  repoId: string;
  /** Null while it loads. */
  map: WikiAreaMap | null;
  graph: WikiGraph;
  activeId: string;
  onPick: (id: string) => void;
  onHide?: () => void;
  onResizeReader?: (delta: number) => void;
  /** Shown before "Hide map": the switch to the graph drawing. */
  controls?: ReactNode;
}) {
  const [route, setRoute] = useState<FieldRoute | null>(null);
  const overview = activeId === "overview";

  useEffect(() => {
    let cancelled = false;
    setRoute(null);
    if (!overview || !map) return;
    // Read only when the Overview is cached: a map never starts writing a page.
    loadRoute(repoId, map).then((found) => {
      if (!cancelled) setRoute(found);
    });
    return () => {
      cancelled = true;
    };
  }, [repoId, map, overview]);

  const scene = useMemo(
    () => (map ? fieldScene(repoId, map, overview ? route : null) : null),
    [repoId, map, overview, route],
  );
  const focus = graph.nodes.find((node) => node.id === activeId)?.areaId ?? null;
  const focusNode = focus ? graph.nodes.find((node) => node.id === focus && node.kind === "area") : undefined;

  return (
    <section className="wiki-graph wiki-field-pane" aria-label="Map of this Wiki">
      <WikiField
        layout="panel"
        scene={scene}
        areaHref={(area) => `?p=${encodeURIComponent(area)}`}
        onPickArea={onPick}
        focus={focusNode ? focus : null}
        placeholder={<SlowNote>Loading the map…</SlowNote>}
        top={
          <div className="wiki-field-bar">
            <span className="wiki-field-place">
              {focusNode ? (
                <>
                  <b>{focusNode.title}</b>
                  {focusNode.symbols ? <> · {number.format(focusNode.symbols)}&nbsp;symbols</> : null}
                  {focusNode.files ? <> · {number.format(focusNode.files)}&nbsp;files</> : null}
                </>
              ) : map ? (
                <>
                  {map.areas.length}&nbsp;areas · {number.format(map.areas.reduce((sum, area) => sum + area.symbols, 0))}
                  &nbsp;symbols
                </>
              ) : null}
            </span>
            <div className="wiki-field-controls">
              {controls}
              {onHide ? (
                <button type="button" onClick={onHide}>
                  Hide map
                </button>
              ) : null}
            </div>
          </div>
        }
      />
      {onResizeReader && (
        <div
          className="wiki-graph-splitter"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize the map and the reader"
          tabIndex={0}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") onResizeReader(32);
            if (event.key === "ArrowRight") onResizeReader(-32);
          }}
          onPointerDown={(event) => {
            event.currentTarget.setPointerCapture(event.pointerId);
            let last = event.clientX;
            const target = event.currentTarget;
            const move = (next: PointerEvent) => {
              onResizeReader(last - next.clientX);
              last = next.clientX;
            };
            const up = () => {
              target.removeEventListener("pointermove", move);
              target.removeEventListener("pointerup", up);
            };
            target.addEventListener("pointermove", move);
            target.addEventListener("pointerup", up);
          }}
        />
      )}
    </section>
  );
}
