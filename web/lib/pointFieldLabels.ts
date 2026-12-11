// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import type { FieldScene, PlacedArea, Rect } from "@/lib/pointField";

export interface LabelSpot {
  title: string;
  side: "above" | "below" | "left" | "right" | "inside";
  x: number;
  y: number;
  w: number;
  /** False when every side collides; the label then shows only on hover. */
  fits: boolean;
}

const CHAR_PX = 7;
const LINE_PX = 17;
const MAX_LABEL = 180;

/**
 * Put each area's name beside its points without covering another name or
 * another area: largest areas first, trying above, below, right and left.
 */
export function planLabels(placed: PlacedArea[], region: Rect, scene: FieldScene | null): Map<string, LabelSpot> {
  const spots = new Map<string, LabelSpot>();
  if (!scene || !placed.length) return spots;
  const taken: { x0: number; y0: number; x1: number; y1: number }[] = [];
  const hitsDisc = (x0: number, y0: number, x1: number, y1: number, self: string) =>
    placed.some((area) => {
      if (area.id === self) return false;
      const cx = Math.max(x0, Math.min(area.x, x1));
      const cy = Math.max(y0, Math.min(area.y, y1));
      return Math.hypot(area.x - cx, area.y - cy) < area.r + 4;
    });
  for (const area of [...placed].sort((a, b) => b.r - a.r)) {
    const title = scene.areas.find((item) => item.id === area.id)?.title ?? area.id;
    const natural = title.length * CHAR_PX + 4;
    const w = Math.min(MAX_LABEL, natural);
    const h = Math.ceil(natural / MAX_LABEL) * LINE_PX;
    const lift = area.r * 0.72;
    const options: LabelSpot[] = [
      { title, side: "above", x: area.x - w / 2, y: area.y - area.r - 8 - h, w, fits: true },
      { title, side: "below", x: area.x - w / 2, y: area.y + area.r + 8, w, fits: true },
      { title, side: "right", x: area.x + area.r + 10, y: area.y - h / 2, w, fits: true },
      { title, side: "left", x: area.x - area.r - 10 - w, y: area.y - h / 2, w, fits: true },
      { title, side: "right", x: area.x + lift + 6, y: area.y - lift - h, w, fits: true },
      { title, side: "left", x: area.x - lift - 6 - w, y: area.y - lift - h, w, fits: true },
      { title, side: "right", x: area.x + lift + 6, y: area.y + lift, w, fits: true },
      { title, side: "left", x: area.x - lift - 6 - w, y: area.y + lift, w, fits: true },
    ];
    // A large area can carry its name over its own points, which cannot be misread.
    if (area.r >= 48) options.push({ title, side: "inside", x: area.x - w / 2, y: area.y - area.r * 0.5 - h / 2, w, fits: true });
    // A name never covers another name or another area's points, where it
    // would read as that area's name; one that cannot fit shows on hover.
    let pick: LabelSpot | null = null;
    let best = Infinity;
    options.forEach((spot, order) => {
      const box = { x0: spot.x - 4, y0: spot.y - 2, x1: spot.x + w + 4, y1: spot.y + h + 2 };
      const inside =
        box.x0 >= region.x - 8 && box.x1 <= region.x + region.w + 8 && box.y0 >= region.y - 8 && box.y1 <= region.y + region.h + 8;
      const clear = !taken.some((t) => box.x0 < t.x1 && box.x1 > t.x0 && box.y0 < t.y1 && box.y1 > t.y0);
      if (!inside || !clear || hitsDisc(box.x0, box.y0, box.x1, box.y1, area.id)) return;
      const cost = order;
      if (cost < best) {
        best = cost;
        pick = spot;
      }
    });
    const spot: LabelSpot = pick ?? { ...options[0], fits: false };
    if (pick) taken.push({ x0: spot.x - 4, y0: spot.y - 2, x1: spot.x + w + 4, y1: spot.y + h + 2 });
    spots.set(area.id, spot);
  }
  return spots;
}
