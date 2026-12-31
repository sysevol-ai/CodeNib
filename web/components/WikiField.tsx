// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { FieldEngine, type FieldScene, type FieldStop, type PlacedArea, type Rect, type RouteState } from "@/lib/pointField";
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
  /** Follows an area link inside a single-page app; without it, a pick loads
   *  the page. */
  onNavigate?: (href: string) => void;
  /** Opens an area inside the host instead of following its link. */
  onPickArea?: (areaId: string) => void;
  /** Paused by the reader: the points and the route stand still. */
  held?: boolean;
  /** The area of the page being read, lit while nothing is pointed at. */
  focus?: string | null;
}

/** What the map says under it: the stop the replay is at, or the whole path. */
function Caption({ scene, stop }: { scene: FieldScene; stop: FieldStop | null }) {
  const role = scene.routeKind === "architecture";
  const first = scene.stops[0];
  const last = scene.stops[scene.stops.length - 1];
  if (stop && role) {
    return (
      <>
        <b>{stop.label}</b> Role&nbsp;{stop.index}&nbsp;of&nbsp;{scene.total} in the Overview&apos;s architecture
      </>
    );
  }
  if (stop) {
    return (
      <>
        <code>{stop.label}</code> Step&nbsp;{stop.index}&nbsp;of&nbsp;{scene.total}
        {stop.place ? (
          <>
            {" · "}
            <code>{stop.place}</code>
          </>
        ) : null}
      </>
    );
  }
  if (first && last && role) {
    return (
      <>
        From <b>{first.label}</b> to <b>{last.label}</b>, {scene.stops.length}&nbsp;of&nbsp;{scene.total}&nbsp;roles the
        Overview&apos;s architecture names
      </>
    );
  }
  if (first && last) {
    return (
      <>
        From <code>{first.label}</code> to <code>{last.label}</code>, {scene.stops.length}&nbsp;of&nbsp;{scene.total}
        &nbsp;steps traced in the code index
      </>
    );
  }
  return <>Areas joined by the references the code index recorded</>;
}

/**
 * A repository's map as a field of points, one per recorded symbol, with the
 * Overview's main path replaying across it. Names are links to each area's page.
 */
export default function WikiField({
  scene,
  layout,
  areaHref,
  top,
  placeholder,
  onNavigate,
  onPickArea,
  focus = null,
  held = false,
}: WikiFieldProps) {
  const rootRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const engineRef = useRef<FieldEngine | null>(null);
  const hrefRef = useRef(areaHref);
  hrefRef.current = areaHref;
  const navigateRef = useRef(onNavigate);
  navigateRef.current = onNavigate;
  const pickRef = useRef(onPickArea);
  pickRef.current = onPickArea;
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
        if (pickRef.current) return pickRef.current(area);
        const href = hrefRef.current(area);
        if (navigateRef.current) navigateRef.current(href);
        else window.location.href = href;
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

  useEffect(() => {
    engineRef.current?.setFocus(focus);
  }, [focus, scene]);
  useEffect(() => {
    engineRef.current?.setHeld(held);
  }, [held]);

  const labels = useMemo(() => planLabels(placed, region, scene), [placed, region, scene]);
  const stopRef = useRef<HTMLSpanElement>(null);
  const [stopAt, setStopAt] = useState<{ left: number; top: number } | null>(null);
  const stops = scene?.stops ?? [];
  const stop = route && route.at >= 0 ? stops[route.at] : null;
  const role = scene?.routeKind === "architecture";
  // The step's tag goes beside its point on whichever side leaves every shown
  // area name readable: right, then left, below, above.
  const tagKey = scene && stop && route && !route.moving ? `${scene.key}:${route.at}:${route.x}:${route.y}` : "";
  useLayoutEffect(() => {
    const tag = stopRef.current;
    const root = rootRef.current;
    if (!tag || !root || !route) {
      setStopAt(null);
      return;
    }
    const frame = root.getBoundingClientRect();
    const w = tag.offsetWidth;
    const h = tag.offsetHeight;
    const names = [...root.querySelectorAll<HTMLElement>(".nf-area:not(.is-hidden)")].map((el) => {
      const box = el.getBoundingClientRect();
      return { x: box.left - frame.left, y: box.top - frame.top, w: box.width, h: box.height };
    });
    const { x, y } = route;
    const sides = [
      { left: x + 14, top: y - h / 2 },
      { left: x - 14 - w, top: y - h / 2 },
      { left: x - w / 2, top: y + 12 },
      { left: x - w / 2, top: y - 12 - h },
    ];
    const clear = (spot: { left: number; top: number }) =>
      spot.left >= 0 &&
      spot.left + w <= frame.width &&
      names.every(
        (name) =>
          spot.left + w <= name.x - 2 ||
          spot.left >= name.x + name.w + 2 ||
          spot.top + h <= name.y - 2 ||
          spot.top >= name.y + name.h + 2,
      );
    setStopAt(sides.find(clear) ?? sides[0]);
  }, [tagKey, labels, hover]);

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
                }${!hover && focus === area.id ? " is-focus" : ""}${shown ? "" : " is-hidden"}`}
                aria-current={focus === area.id ? "page" : undefined}
                href={areaHref(area.id)}
                style={spot ? { left: spot.x, top: spot.y, width: spot.w } : undefined}
                onClick={(event) => {
                  if (!(onPickArea || onNavigate) || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                  event.preventDefault();
                  if (onPickArea) onPickArea(area.id);
                  else onNavigate?.(areaHref(area.id));
                }}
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
            ref={stopRef}
            className={`nf-stop${role ? " is-role" : ""}`}
            style={stopAt ? { left: stopAt.left, top: stopAt.top, transform: "none" } : { left: route.x + 14, top: route.y }}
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
          <div className="nf-caption" aria-live="off">
            <div className="nf-says">
              <p>{scene ? <Caption scene={scene} stop={stop} /> : "\u00a0"}</p>
              {/* Every line the replay will show, unseen, so the tallest one sets
                  the height and the map above never moves as they change. */}
              {scene && stops.length
                ? [null, ...stops].map((line, i) => (
                    <p key={i} className="nf-spare" aria-hidden="true">
                      <Caption scene={scene} stop={line} />
                    </p>
                  ))
                : null}
            </div>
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
