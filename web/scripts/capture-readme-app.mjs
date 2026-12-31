// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Films the README's image of the Mac app: the app window on codenib.ai
// replaying three recorded runs (a conversation, an edit the agent asks to
// make, the review of a change), so it can be taken again whenever the window
// changes:
//
//   node scripts/capture-readme-app.mjs [https://codenib.ai]
//
// Writes to assets/readme/:
//   app-replay.webp   the three scenes, one loop, as fast as the page plays them
//   app-replay.png    the review, still, for readers who turn motion off
//
// The page times its own scenes, so frames are taken as it plays, and each is
// shown for as long as it was on screen. The window is filmed at the width
// GitHub shows it, at 1.5x. Packing the frames needs python3 with Pillow.

import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright";

const here = dirname(fileURLToPath(import.meta.url));
const out = resolve(here, "../../assets/readme");
const base = process.argv[2] ?? "https://codenib.ai";

// The window is the page's width less two gutters of 4vw: 902 pixels make it
// the 830 of the README column.
const VIEWPORT = { width: 902, height: 1100 };
const SCALE = 1.5;
const HOLD_MS = 2600;
const LIMIT_MS = 60000;

const pack = (...args) => execFileSync("python3", [join(here, "pack-readme-images.py"), ...args], { stdio: "inherit" });

const browser = await chromium.launch();
const frames = mkdtempSync(join(tmpdir(), "codenib-readme-app-"));
try {
  const context = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: SCALE, colorScheme: "dark" });
  const page = await context.newPage();
  await page.goto(base, { waitUntil: "load" });
  await page.evaluate(() => document.fonts.ready);
  // The tour starts once its window is in view.
  await page.evaluate(() => scrollTo({ top: document.querySelector(".tour").getBoundingClientRect().top + scrollY - 20, behavior: "instant" }));
  const scene = () => page.evaluate(() => document.querySelector('.tour [role="tab"][aria-selected="true"]')?.dataset.scene);
  const window = page.locator(".appwin");
  const taken = [];
  const start = Date.now();
  // Three scenes: stop when the tour moves on to the fourth.
  while (Date.now() - start < LIMIT_MS && (await scene()) !== "crew") {
    await window.screenshot({ path: join(frames, `${String(taken.length).padStart(4, "0")}.png`) });
    // A frame taken as the tour moved on is not packed: shown.json ends before it.
    if ((await scene()) === "crew") break;
    taken.push(Date.now() - start);
  }
  const shown = taken.map((at, i) => (i + 1 < taken.length ? taken[i + 1] - at : HOLD_MS));
  writeFileSync(join(frames, "shown.json"), JSON.stringify(shown));
  const last = join(frames, `${String(taken.length - 1).padStart(4, "0")}.png`);
  pack("film", frames, join(out, "app-replay.webp"), String(Math.round(830 * SCALE)));
  pack("still", last, join(out, "app-replay.png"), String(Math.round(830 * SCALE)));
} finally {
  await browser.close();
  rmSync(frames, { recursive: true, force: true });
}
