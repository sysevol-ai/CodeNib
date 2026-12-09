// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { FieldEngine, type FieldScene, type PlacedArea, type Rect, type RouteState } from "@/lib/pointField";
import { planLabels } from "@/lib/pointFieldLabels";
import "./WikiField.css";

export interface WikiFieldProps {
  scene: FieldScene | null;
  /** `hero` spans its container and keeps the areas in the right column;
   *  `panel` fills its own box. */
  layout: "hero" | "panel";
  areaHref: (areaId: string) => string;
  /** Shown above the areas: repository tabs, a name, counts. */
  top?: ReactNode;
  /** Shown while there is no scene yet. */
  placeholder?: ReactNode;
}

/**
 * A repository's map as a field of points, one per recorded symbol, with the
 * Overview's main path replaying across it. Names are links to each area's page.
 */
export default function WikiField({ scene, layout, areaHref, top, placeholder }: WikiFieldProps) {
  const rootRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const engineRef = useRef<FieldEngine | null>(null);
  const hrefRef = useRef(areaHref);
  hrefRef.current = areaHref;
  const [placed, setPlaced] = useState<PlacedArea[]>([]);
  const [unit, setUnit] = useState(1);
  const [route, setRoute] = useState<RouteState | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [region, setRegion] = useState<Rect>({ x: 0, y: 0, w: 0, h: 0 });

  useEffect(() => {
    const canvas = canvasRef.current;
    const root = rootRef.current;
    const stage = stageRef.current;
    if (!canvas || !root || !stage) return;
    const engine = new FieldEngine(canvas, {
      onLayout: (areas, perPoint, box) => {
        setPlaced(areas.map((area) => ({ ...area })));
        setUnit(perPoint);
        setRegion(box);
      },
      onRoute: setRoute,
      onHover: setHover,
      onPick: (area) => {
        window.location.href = hrefRef.current(area);
      },
    });
    engineRef.current = engine;
    const measure = () => {
      const box = root.getBoundingClientRect();
      const inner = stage.getBoundingClientRect();
      engine.resize(box.width, box.height, {
        x: inner.left - box.left,
        y: inner.top - box.top,
        w: inner.width,
        h: inner.height,
      });
    };
    measure();
    const resize = new ResizeObserver(measure);
    resize.observe(root);
    resize.observe(stage);
    const seen = new IntersectionObserver(([entry]) => engine.setVisible(entry.isIntersecting));
    seen.observe(root);
    const hidden = () => engine.setVisible(!document.hidden);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      resize.disconnect();
      seen.disconnect();
      document.removeEventListener("visibilitychange", hidden);
      engine.destroy();
      engineRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (scene) engineRef.current?.setScene(scene);
    setRoute(null);
  }, [scene]);

  const labels = useMemo(() => planLabels(placed, region, scene), [placed, region, scene]);
  const stops = scene?.stops ?? [];
  const stop = route && route.at >= 0 ? stops[route.at] : null;
  const role = scene?.routeKind === "architecture";
  const first = stops[0];
  const last = stops[stops.length - 1];
  const point = (area: string) => {
    setHover(area);
    engineRef.current?.setHover(area);
  };
  const unpoint = () => {
    setHover(null);
    engineRef.current?.setHover(null);
  };

  return (
    <div className={`nf is-${layout}`} ref={rootRef}>
      <canvas className="nf-canvas" ref={canvasRef} aria-hidden="true" />
      <div className="nf-labels">
        {scene &&
          placed.map((area) => {
            const spot = labels.get(area.id);
            const shown = spot && (spot.fits || hover === area.id);
            return (
              <a
                key={`${scene.key}:${area.id}`}
                className={`nf-area is-${spot?.side ?? "above"}${hover === area.id ? " is-hover" : ""}${
                  hover && hover !== area.id ? " is-dim" : ""
                }${shown ? "" : " is-hidden"}`}
                href={areaHref(area.id)}
                style={spot ? { left: spot.x, top: spot.y, width: spot.w } : undefined}
                onPointerEnter={() => point(area.id)}
                onPointerLeave={unpoint}
                onFocus={() => point(area.id)}
                onBlur={unpoint}
              >
                {spot?.title ?? area.id}
              </a>
            );
          })}
        {scene && stop && route && !route.moving ? (
          <span
            key={`${scene.key}:${route.at}`}
            className={`nf-stop${role ? " is-role" : ""}`}
            style={{ left: route.x + 14, top: route.y }}
          >
            {stop.label}
          </span>
        ) : null}
      </div>
      <div className="nf-grid">
        <div className="nf-region">
          {top}
          <div className="nf-stage" ref={stageRef}>
            {!scene && placeholder ? <div className="nf-placeholder">{placeholder}</div> : null}
          </div>
          <div className="nf-caption" aria-live="polite">
            {!scene ? (
              <p>&nbsp;</p>
            ) : stop && role ? (
              <p>
                <b>{stop.label}</b> Role&nbsp;{stop.index}&nbsp;of&nbsp;{scene.total} in the Overview&apos;s architecture
              </p>
            ) : stop ? (
              <p>
                <code>{stop.label}</code> Step&nbsp;{stop.index}&nbsp;of&nbsp;{scene.total}
                {stop.place ? (
                  <>
                    {" · "}
                    <code>{stop.place}</code>
                  </>
                ) : null}
              </p>
            ) : first && last && role ? (
              <p>
                From <b>{first.label}</b> to <b>{last.label}</b>, {stops.length}&nbsp;of&nbsp;{scene.total}&nbsp;roles
                the Overview&apos;s architecture names
              </p>
            ) : first && last ? (
              <p>
                From <code>{first.label}</code> to <code>{last.label}</code>, {stops.length}&nbsp;of&nbsp;
                {scene.total}&nbsp;steps traced in the code index
              </p>
            ) : (
              <p>Areas joined by the references the code index recorded</p>
            )}
            {scene ? (
              <p className="nf-legend">
                {unit === 0
                  ? "Areas of the map"
                  : unit === 1
                    ? "One point per symbol"
                    : `One point per ${unit} symbols`}{" "}
                · lines carry recorded references
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
