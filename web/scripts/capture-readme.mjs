// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Captures the README's two product images from a running Wiki, so they can be
// taken again whenever the interface changes:
//
//   node scripts/capture-readme.mjs [https://demo.codenib.ai]
//
// Writes to assets/readme/:
//   wiki-map-requests.webp   the Requests map replaying its main path, one loop
//   wiki-map-requests.png    the same map, still, for readers who turn motion off
//   wiki-callpath-gin.png    the main path on the gin Overview
//
// Both are captured at the width GitHub shows them, at 2x. Packing the frames
// needs python3 with Pillow.

import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright";

const here = dirname(fileURLToPath(import.meta.url));
const out = resolve(here, "../../assets/readme");
const base = process.argv[2] ?? "https://demo.codenib.ai";

// The width of the README column on github.com.
const WIDTH = 830;
const MAP_HEIGHT = 540;
// One loop of the replay (lib/pointField.ts): each of six stops, then a hold.
const LOOP_MS = 6 * (1500 + 720) + 2800;
// Page time between frames, and how long each frame is shown: a little faster
// than the page plays it.
const FRAME_MS = 140;
const SHOWN_MS = 95;

const pack = (...args) => execFileSync("python3", [join(here, "pack-readme-images.py"), ...args], { stdio: "inherit" });

const browser = await chromium.launch();
const frames = mkdtempSync(join(tmpdir(), "codenib-readme-"));
try {
  const open = async (repo, viewport) => {
    const context = await browser.newContext({ viewport, deviceScaleFactor: 2, colorScheme: "dark" });
    const page = await context.newPage();
    await page.clock.install();
    await page.goto(`${base}/${repo}`, { waitUntil: "load" });
    await page.waitForSelector(".wiki-field-pane canvas");
    return page;
  };

  // The map pane, on its own and at the README's width.
  const map = await open("psf__requests", { width: 1280, height: 800 });
  await map.addStyleTag({
    content: `.wiki-field-pane { position: fixed !important; inset: 0 auto auto 0 !important; z-index: 9999 !important;
      width: ${WIDTH}px !important; height: ${MAP_HEIGHT}px !important; max-width: none !important; border: 0 !important; }
      .wiki-field-controls, .wiki-graph-splitter, .nf-legend { display: none !important; }
      .nf-caption { flex-wrap: nowrap !important; white-space: nowrap; }`,
  });
  const clip = { x: 0, y: 0, width: WIDTH, height: MAP_HEIGHT };
  // Start on the whole path, the moment the replay holds before it repeats.
  const says = (text) =>
    map.waitForFunction((t) => document.querySelector(".nf-says > p")?.textContent.includes(t), text, { timeout: 60000 });
  await says("Step\u00a06");
  await says("steps traced");
  await map.clock.pauseAt(new Date((await map.evaluate(() => Date.now())) + 200));
  const count = Math.round(LOOP_MS / FRAME_MS);
  for (let i = 0; i < count; i += 1) {
    await map.screenshot({ path: join(frames, `${String(i).padStart(4, "0")}.png`), clip });
    await map.clock.runFor(FRAME_MS);
  }
  pack("loop", frames, join(out, "wiki-map-requests.webp"), "1245", String(SHOWN_MS));
  pack("still", join(frames, "0000.png"), join(out, "wiki-map-requests.png"), "1245");
  await map.context().close();

  // The main path on the gin Overview, without the map beside it.
  const gin = await open("gin-gonic__gin", { width: 1280, height: 1600 });
  await gin.getByRole("button", { name: "Hide map" }).click();
  const path = gin.locator("figure.main-path:has(.main-path-steps)").first();
  await gin.addStyleTag({
    content: `figure.main-path:has(.main-path-steps) { position: fixed !important; inset: 0 auto auto 0 !important; z-index: 9999 !important;
      box-sizing: border-box !important; width: 980px !important; max-width: none !important; margin: 0 !important;
      padding: 34px 40px 14px !important; background: rgb(18, 19, 21) !important; }
      figure.main-path:has(.main-path-steps) > :not(ol) { display: none !important; } .main-path p { max-width: none !important; }`,
  });
  await gin.waitForTimeout(2500);
  await path.screenshot({ path: join(frames, "path.png") });
  pack("still", join(frames, "path.png"), join(out, "wiki-callpath-gin.png"), "1660");
} finally {
  await browser.close();
  rmSync(frames, { recursive: true, force: true });
}
