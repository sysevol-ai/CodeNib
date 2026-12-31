// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Takes the README's images of the Mac app from codenib.ai, so they can be
// taken again whenever the pages change:
//
//   node scripts/capture-readme-app.mjs [https://codenib.ai]
//
// Writes to assets/readme/:
//   system-ade.webp   the System ADE on the transpose example's recorded H100
//                     runs, answering for three versions in turn
//   system-ade.png    its first answer, still, for readers who turn motion off
//   app-replay.webp   the app window replaying three recorded runs (a
//                     conversation, an edit the agent asks to make, the review
//                     of a change), as fast as the page plays them
//   app-replay.png    the review, still
//
// Both are taken at the width GitHub shows them, 830 pixels, at 1.5x: the
// System ADE's page, not the whole board, so its text is not shrunk. The app
// window's page times its own scenes, so frames are taken as it plays, and each
// is shown for as long as it was on screen. Packing needs python3 with Pillow.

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
// The board's rail and margins take 280 pixels: its page is 782 wide, and
// with 24 pixels of the board on each side the image is 830.
const BOARD = { width: 1062, height: 1000 };
const MARGIN = 24;
const VERSIONS = ["padded.cu", "Persistent", "swizzled.cu"];
const SHOW_MS = 3600;
const LIMIT_MS = 60000;

const pack = (...args) => execFileSync("python3", [join(here, "pack-readme-images.py"), ...args], { stdio: "inherit" });

const browser = await chromium.launch();
const frames = mkdtempSync(join(tmpdir(), "codenib-readme-app-"));
const answers = mkdtempSync(join(tmpdir(), "codenib-readme-system-"));
try {
  const board = await (await browser.newContext({ viewport: BOARD, deviceScaleFactor: SCALE, colorScheme: "dark" })).newPage();
  await board.goto(`${base}/system-ade/`, { waitUntil: "load" });
  await board.evaluate(() => document.fonts.ready);
  // Each answer, from the question to the sizes, at one height for all three.
  const boxes = [];
  for (const [i, name] of VERSIONS.entries()) {
    await board.locator(".ade-versions").getByText(name, { exact: true }).first().click();
    await board.waitForTimeout(600);
    boxes.push(
      await board.evaluate(() => {
        // What follows the sizes is left out; its place stays the board's.
        const sizes = document.querySelector(".ade-comparison");
        let next = sizes.nextElementSibling;
        for (; next; next = next.nextElementSibling) next.style.visibility = "hidden";
        const page = document.querySelector(".ade-summary").getBoundingClientRect();
        return { x: page.left, y: page.top, width: page.width, bottom: sizes.getBoundingClientRect().bottom };
      }),
    );
  }
  const height = Math.max(...boxes.map((b) => b.bottom - b.y)) + MARGIN;
  for (const [i, name] of VERSIONS.entries()) {
    await board.locator(".ade-versions").getByText(name, { exact: true }).first().click();
    await board.waitForTimeout(600);
    await board.evaluate(() => {
      for (let n = document.querySelector(".ade-comparison").nextElementSibling; n; n = n.nextElementSibling) n.style.visibility = "hidden";
    });
    const { x, y, width } = boxes[i];
    const clip = { x: x - MARGIN, y, width: width + 2 * MARGIN, height };
    await board.screenshot({ path: join(answers, `${String(i).padStart(4, "0")}.png`), clip });
  }
  writeFileSync(join(answers, "shown.json"), JSON.stringify(VERSIONS.map(() => SHOW_MS)));
  pack("film", answers, join(out, "system-ade.webp"), String(Math.round(830 * SCALE)));
  pack("still", join(answers, "0000.png"), join(out, "system-ade.png"), String(Math.round(830 * SCALE)));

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
  // Three scenes: stop when the tour starts over after the review.
  let reviewed = false;
  const over = async () => {
    const now = await scene();
    if (now === "review") reviewed = true;
    return reviewed && now !== "review";
  };
  while (Date.now() - start < LIMIT_MS && !(await over())) {
    await window.screenshot({ path: join(frames, `${String(taken.length).padStart(4, "0")}.png`) });
    // A frame taken as the tour moved on is not packed: shown.json ends before it.
    if (await over()) break;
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
  rmSync(answers, { recursive: true, force: true });
}
