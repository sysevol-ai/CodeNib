// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FieldEngine, type FieldScene, type RouteState } from "./pointField";

const scene: FieldScene = {
  key: "demo",
  areas: [
    { id: "intake", title: "Command Intake", color: "#1f77b4", x: 0, y: 0, symbols: 12 },
    { id: "store", title: "Data Store", color: "#ff7f0e", x: 200, y: 120, symbols: 20 },
  ],
  links: [{ source: "intake", target: "store", weight: 4 }],
  stops: [
    { areaId: "intake", label: "parse()", place: "cli.py:4", index: 1 },
    { areaId: "store", label: "put()", place: "store.py:9", index: 2 },
    { areaId: "store", label: "flush()", place: "store.py:30", index: 3 },
  ],
  total: 3,
  routeKind: "traced",
};

/** A canvas whose drawing goes nowhere. */
function canvas() {
  const gradient = { addColorStop() {} };
  const ctx = new Proxy({} as Record<string, unknown>, {
    get: (held, name) => held[name as string] ?? (() => gradient),
    set: (held, name, value) => ((held[name as string] = value), true),
  });
  return { width: 0, height: 0, style: {}, getContext: () => ctx, addEventListener() {}, removeEventListener() {} };
}

describe("FieldEngine's replay", () => {
  let now = 0;
  let frame: ((at: number) => void) | null = null;
  let seen: RouteState | null = null;
  let engine: FieldEngine;

  /** Draws a frame every 50ms for a while. */
  const run = (ms: number) => {
    for (const until = now + ms; now < until; ) {
      now += 50;
      const draw = frame;
      frame = null;
      draw?.(now);
    }
  };
  const size = (height: number) => engine.resize(800, height, { x: 0, y: 0, w: 800, h: height });

  beforeEach(() => {
    now = 1000;
    frame = null;
    seen = null;
    vi.stubGlobal("window", { devicePixelRatio: 1 });
    vi.stubGlobal("document", { createElement: canvas });
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    vi.stubGlobal("requestAnimationFrame", (draw: (at: number) => void) => ((frame = draw), 1));
    vi.stubGlobal("cancelAnimationFrame", () => {});
    vi.spyOn(performance, "now").mockImplementation(() => now);
    engine = new FieldEngine(canvas() as unknown as HTMLCanvasElement, { onRoute: (state) => (seen = state) });
    size(600);
    engine.setScene(scene);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("starts at the first stop and holds on the whole path", () => {
    run(2200);
    expect(seen).toMatchObject({ at: 0, moving: false });
    run(3 * 2220 + 800);
    expect(seen).toMatchObject({ at: -1 });
  });

  it("goes on from the same stop when the map is resized", () => {
    run(2000 + 1500 + 2220 + 1000);
    expect(seen).toMatchObject({ at: 2, moving: false });
    size(580);
    run(50);
    expect(seen).toMatchObject({ at: 2, moving: false });
  });

  it("keeps the points flying in when the map is resized on the way", () => {
    run(600);
    size(580);
    run(1000);
    expect(seen).toBeNull();
    run(1200);
    expect(seen).toMatchObject({ at: 0 });
  });
});
