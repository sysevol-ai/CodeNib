// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";

import type { WikiAreaMap, WikiMediaSlot } from "./api";
import { planLabels } from "./pointFieldLabels";
import { architectureRoute, fieldScene } from "./pointFieldScene";

const map: WikiAreaMap = {
  available: true,
  areas: [
    { id: "intake", title: "Command Intake", symbols: 120, files: 4 },
    { id: "store", title: "Data Store", symbols: 300, files: 9 },
    { id: "replica", title: "Replication", symbols: 0, files: 2 },
  ],
  links: [
    { source: "intake", target: "store", weight: 40, calls: 12, example: { source: "parse", target: "put", anchor: null } },
    { source: "store", target: "replica", weight: 6, calls: 3, example: { source: "put", target: "feed", anchor: null } },
  ],
};

function plan(path: string[], areaOf: Record<string, string | undefined>): WikiMediaSlot {
  return {
    render_contract: {
      schema_version: 1,
      adapter: "architecture",
      provenance: "architecture-plan",
      evidence: [],
      data: {
        nodes: Object.entries(areaOf).map(([id, area]) => ({
          id,
          label: `Role ${id}`,
          detail: "",
          evidence: [],
          area: area ? { id: area, title: area } : undefined,
        })),
        edges: [],
        primary_path: path,
      },
    },
  } as unknown as WikiMediaSlot;
}

describe("architectureRoute", () => {
  it("places each primary role in the area the plan names, numbered along the whole path", () => {
    const route = architectureRoute(
      { media_slots: [plan(["client", "parse", "apply"], { client: undefined, parse: "intake", apply: "store" })] },
      ["intake", "store", "replica"],
    );
    expect(route?.kind).toBe("architecture");
    expect(route?.total).toBe(3);
    expect(route?.stops.map((stop) => [stop.areaId, stop.index])).toEqual([
      ["intake", 2],
      ["store", 3],
    ]);
  });

  it("does not replay a path that stays inside one area", () => {
    const route = architectureRoute(
      { media_slots: [plan(["a", "b"], { a: "store", b: "store" })] },
      ["intake", "store"],
    );
    expect(route).toBeNull();
  });
});

describe("fieldScene", () => {
  it("keeps symbol counts, including areas with none, and the route's kind", () => {
    const scene = fieldScene("demo", map, {
      kind: "architecture",
      stops: [
        { areaId: "intake", label: "Parse", place: null, index: 1 },
        { areaId: "gone", label: "Elsewhere", place: null, index: 2 },
      ],
      total: 2,
    });
    expect(scene?.areas.map((area) => [area.id, area.symbols])).toEqual([
      ["intake", 120],
      ["store", 300],
      ["replica", 0],
    ]);
    expect(scene?.stops.map((stop) => stop.areaId)).toEqual(["intake"]);
    expect(scene?.routeKind).toBe("architecture");
  });
});

describe("planLabels", () => {
  it("never lets a name cover another area or another name", () => {
    const scene = fieldScene("demo", map, null)!;
    const region = { x: 0, y: 0, w: 600, h: 400 };
    const placed = [
      { id: "intake", x: 150, y: 200, r: 40, color: "#fff" },
      { id: "store", x: 330, y: 200, r: 70, color: "#fff" },
      { id: "replica", x: 520, y: 120, r: 20, color: "#fff" },
    ];
    const spots = planLabels(placed, region, scene);
    const shown = [...spots.entries()].filter(([, spot]) => spot.fits);
    expect(shown.length).toBeGreaterThan(0);
    for (const [id, spot] of shown) {
      const box = { x0: spot.x, y0: spot.y, x1: spot.x + spot.w, y1: spot.y + 17 };
      for (const area of placed) {
        if (area.id === id) continue;
        const cx = Math.max(box.x0, Math.min(area.x, box.x1));
        const cy = Math.max(box.y0, Math.min(area.y, box.y1));
        expect(Math.hypot(area.x - cx, area.y - cy)).toBeGreaterThanOrEqual(area.r);
      }
      for (const [other, next] of shown) {
        if (other === id) continue;
        const apart =
          box.x1 <= next.x || next.x + next.w <= box.x0 || box.y1 <= next.y || next.y + 17 <= box.y0;
        expect(apart).toBe(true);
      }
    }
  });
});
