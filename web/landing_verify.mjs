// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// Provider-free: node web/landing_verify.mjs LANDING_URL [OUTPUT]
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import { chromium } from "playwright";
import evidence from "../landing/assets/explore/requests.js";

const site = (process.argv[2] || "http://127.0.0.1:7894").replace(/\/$/, "");
// The Wiki's page; the homepage leads with the Mac app (checked at the end).
const base = `${site}/wiki`;
const output = process.argv[3] || "/tmp/codenib-question-first";
await fs.mkdir(output, { recursive: true });
const browser = await chromium.launch();
const reports = [];

async function revealPage(page) {
  // Every section is visible at rest; scrolling through only loads lazy media
  // before the full-page image.
  for (const section of await page.locator("main > section, .cta-block").all()) {
    await section.scrollIntoViewIfNeeded();
  }
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
  await page.waitForTimeout(700);
}

try {
  for (const width of [1440, 1024, 860, 768, 390, 320]) {
    const context = await browser.newContext({
      viewport: { width, height: 900 }, reducedMotion: "reduce",
    });
    context.setDefaultTimeout(10000);
    const page = await context.newPage(), errors = [], remote = [], failed = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      if (new URL(request.url()).origin !== new URL(base).origin) remote.push(request.url());
    });
    page.on("response", response => { if (response.status() >= 400) failed.push(response.url()); });
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    const explorer = page.locator("codenib-explorer");
    await explorer.locator(".node").first().waitFor();
    // The point field replaces its stand-in, and draws from bundled data.
    await page.locator("#codenib-hero-field .nf-canvas").waitFor();
    await page.locator("#codenib-hero-field .nf-area:not(.is-hidden)").first().waitFor();
    assert.equal(await page.locator("#codenib-hero-field .stage-map-preview").count(), 0);
    await page.evaluate(() => document.fonts.ready);
    assert.equal(await page.title(), "CodeNib Wiki: Understand Unfamiliar Code with Evidence.");
    assert.equal(await page.locator(".stage-ctas .btn-primary").count(), 1);
    assert.equal(await page.locator(".stage input").count(), 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    const card = await explorer.boundingBox(), form = await page.locator(".repo-entry").boundingBox();
    assert.ok(card.y < form.y, "the example must precede the own-repository form");
    const questions = await page.locator(".example-tasks").boundingBox();
    const questionsEnd = questions.y + questions.height;
    assert.ok(questionsEnd <= card.y && card.y - questionsEnd < 24, "the questions lead straight into the example");
    const heading = await page.locator(".example-band .section-head").boundingBox();
    assert.ok(questions.y - (heading.y + heading.height) < 48, "no gap between the heading and the questions");
    if (width > 860) {
      // The canvas spans the hero; the areas sit in the right column, beside the copy.
      const map = await page.locator("#codenib-hero-field .nf-stage").boundingBox();
      assert.ok(map.y + map.height <= 900, "the map must be visible in the desktop hero");
      assert.ok(card.x < map.x && card.width > map.width, "the example fills the page, not one column");
      const copy = await page.locator(".stage-copy").boundingBox();
      assert.ok(copy.x + copy.width <= map.x, "the hero copy stays clear of the map's areas");
      assert.ok(copy.y > map.y && copy.y + copy.height < map.y + map.height, "the hero copy sits beside the map");
    } else {
      const map = await page.locator("#codenib-hero-field").boundingBox();
      assert.ok(map.y < 620, "the map should follow a compact mobile introduction");
      assert.ok(card.y > map.y + map.height, "the example follows the map");
    }
    // One repository selector, and every map label keeps its whole name.
    assert.equal(await page.locator(".stage-ready").count(), 0);
    assert.equal(await page.locator('.stage a[href$="/browse"]').count(), 1);
    for (const tab of await page.locator("#codenib-hero-field .nf-tab").all()) {
      await tab.click();
      await page.locator("#codenib-hero-field .nf-area:not(.is-hidden)").first().waitFor();
      const labels = await page.locator("#codenib-hero-field .nf-area").allTextContents();
      assert.ok(labels.length && labels.every(label => !label.includes("…")), "map labels must not be cut");
    }
    await page.locator("#codenib-hero-field .nf-tab").first().click();
    // Every language has its own icon, and the heading counts them. The strip's
    // second copy exists only to make the loop seamless.
    const languages = page.locator('.lang-list:not([aria-hidden="true"]) .lang-item');
    assert.equal(parseInt(await page.locator("#languages-title").innerText(), 10), await languages.count());
    assert.equal(await languages.locator("svg").count(), await languages.count());
    for (const href of await languages.locator("use").evaluateAll(uses => uses.map(use => use.getAttribute("href")))) {
      assert.equal(await page.locator(href).count(), 1, `${href} must exist`);
    }
    // The agent and thread figures are in the page, in full for reduced motion.
    assert.equal(await page.locator("video").count(), 0);
    assert.equal(await page.locator("[data-guard] .guard-set li").count(), 10);
    assert.ok(await page.locator("[data-guard] li.is-fail").isVisible());
    assert.equal(await page.locator("[data-thread-read] canvas.read-dots").count(), 2);
    assert.match(await page.locator("[data-thread-read]").innerText(), /188,857[\s\S]*89,450/);
    // One dark family: no section inverts to a light background.
    const lightest = await page.evaluate(() => Math.max(...[...document.querySelectorAll("main section, .cta-block")].map(section => {
      const [red, green, blue, alpha = 1] = getComputedStyle(section).backgroundColor.match(/[\d.]+/g).map(Number);
      return alpha ? (red + green + blue) / 3 : 0;
    })));
    assert.ok(lightest < 40, "sections must stay in one dark family");
    // The ranking stays with its scope, away from the hero.
    assert.equal(await page.locator(".stage").getByText("ContextBench").count(), 0);
    assert.match(await page.locator(".proof-band").innerText(), /October 23, 2026 \(UTC\)[\s\S]*not the Wiki or the code graph/);
    assert.match(await page.locator(".methods").innerText(), /71\.4% code-block Recall@5 on 100 real issues/);
    const [question, answer, flow, source] = await explorer.evaluate(host => [".example-question", ".answer", ".flow", ".source"]
      .map(selector => {
        const { x, y } = host.shadowRoot.querySelector(selector).getBoundingClientRect();
        return { x, y };
      }));
    // The source follows the call path: below it, or beside it in the wide layout.
    assert.ok(question.y < answer.y && answer.y < flow.y && (flow.y < source.y || flow.x < source.x),
      "the example must read question, explanation, call path, source");
    assert.match(await explorer.locator(".syntax").innerText(), /del headers\["Authorization"\]/);
    await page.locator('.stage-ctas a[href="#example-source"]').click();
    assert.equal(new URL(page.url()).hash, "#example-source");
    assert.equal(await explorer.locator('[data-edge="2"]').evaluate(element =>
      element.getRootNode().activeElement === element), true, "Try an example must focus a source control");

    for (const [task, text] of [
      ["request", /authentication path within a request/],
      ["impact", /callers on this selected path/],
      ["auth", /removes the Authorization header/],
    ]) {
      const button = page.locator(`[data-example-task="${task}"]`);
      await button.focus();
      await page.keyboard.press("Enter");
      assert.equal(await button.getAttribute("aria-pressed"), "true");
      assert.equal(await page.locator('.example-tasks [aria-pressed="true"]').count(), 1);
      assert.match(await explorer.locator(".answer").innerText(), text);
      if (task === "request") assert.match(await explorer.locator(".syntax").innerText(), /def send\(/);
      if (task === "impact") assert.match(await explorer.locator(".syntax").innerText(), /self.rebuild_auth\(prepared_request, resp\)/);
    }

    // Capture page geometry after the explicit task switch. Source selection
    // must leave the card and page fixed, even when excerpts have different lengths.
    await explorer.locator(".flow").evaluate(element => window.scrollTo({
      top: scrollY + element.getBoundingClientRect().top - 100, behavior: "instant",
    }));
    const geometry = () => explorer.evaluate(host => ({
      y: host.getBoundingClientRect().y, height: host.getBoundingClientRect().height, scroll: scrollY,
    }));
    const before = await geometry();
    for (const [index, node] of evidence.nodes.entries()) {
      await explorer.locator(`[data-node="${index}"]`).click();
      assert.deepEqual(await geometry(), before);
      assert.ok((await explorer.locator(".syntax").innerText()).includes(`def ${node.symbol.split(".").at(-1).slice(0, -2)}(`));
      const href = await explorer.locator(".source-link").getAttribute("href");
      assert.ok(href.includes(`/blob/${evidence.commit}/${node.file}#L${node.start_line}-L`));
    }
    for (const [index, edge] of evidence.edges.entries()) {
      const control = explorer.locator(`[data-edge="${index}"]`);
      await control.focus();
      await page.keyboard.press("Enter");
      assert.deepEqual(await geometry(), before);
      assert.equal(await control.getAttribute("aria-pressed"), "true");
      assert.ok((await explorer.locator(".source-link").getAttribute("href"))
        .endsWith(`#L${edge.anchor.line}-L${edge.anchor.line}`));
      const band = await explorer.locator(".line-highlight").boundingBox();
      const line = await explorer.locator(".code-line.selected").boundingBox();
      assert.ok(Math.abs(band.y - line.y) < 1, "call highlight must align with the source line");
    }
    await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: async value => { window.copiedExample = value; } },
    }));
    await explorer.getByRole("button", { name: "Copy example link" }).click();
    assert.equal(await page.evaluate(() => window.copiedExample), `${base}/#requests-auth`);
    await page.goto(`${base}/#requests-auth`, { waitUntil: "networkidle" });
    assert.ok((await explorer.boundingBox()).y < 150, "shared links must open the example");
    await page.goto(`${base}/#example-source`, { waitUntil: "networkidle" });
    assert.ok((await explorer.boundingBox()).y < 150, "the existing example link must still work");

    const formText = await page.locator(".repo-entry").innerText();
    for (const value of ["OpenRouter", "$0.25–$5", "spending limit"]) {
      assert.ok(formText.includes(value), `${value} must be visible at the repository entry`);
    }
    assert.equal(await page.locator(".repo-details").getAttribute("open"), null);
    await page.locator(".repo-details summary").click();
    const detailsText = await page.locator(".repo-details").innerText();
    for (const value of ["20 MiB", "40 MiB", "4,000", "4 MiB", "can exceed"]) {
      assert.ok(detailsText.includes(value), `${value} must be one click away at the repository entry`);
    }
    // Chunks are an internal step, not a limit a visitor can check (#1000).
    assert.ok(!/chunk/i.test(detailsText), "the repository entry must not name a chunk limit");
    let submitted;
    await page.route("https://demo.codenib.ai/**", route => {
      submitted = route.request().url();
      return route.fulfill({ contentType: "text/html", body: "<p>Wiki handoff</p>" });
    });
    await page.getByRole("textbox", { name: "Public GitHub repository" }).fill("https://github.com/psf/requests");
    await page.getByRole("button", { name: "Open Wiki" }).click();
    await page.waitForURL("https://demo.codenib.ai/**");
    assert.equal(new URL(submitted).searchParams.get("repo"), "https://github.com/psf/requests");
    assert.deepEqual(remote, [submitted]); // Only the explicit Wiki handoff is remote.
    remote.length = 0;
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    await revealPage(page);
    await page.screenshot({ path: `${output}/landing-${width}.png`, fullPage: true });
    const pageBackground = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    for (const path of ["/blogs/", "/blogs/contextbench-500-tasks/", "/blogs/thread-context-for-coding-agents/"]) {
      await page.goto(`${site}${path}`, { waitUntil: "networkidle" });
      assert.equal(await page.evaluate(() => getComputedStyle(document.body).backgroundColor), pageBackground, `${path} must share the Wiki page's background`);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(remote, []);
    assert.deepEqual(failed, []);
    reports.push({ width, source: true, tasks: 3, keyboard: true, stableSelection: true, links: true, aligned: true, overflow: false });
    console.log(`Verified landing at ${width}px.`);
    await context.close();
  }

  // The figures play once they are reached and can be stopped.
  // The strip moves until it is stopped.
  const moving = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  moving.setDefaultTimeout(10000);
  const player = await moving.newPage();
  await player.goto(`${base}/`, { waitUntil: "networkidle" });
  const guard = player.locator("[data-guard]");
  assert.equal(await guard.locator("li.is-reached").count(), 0, "the guard figure waits to be reached");
  await guard.scrollIntoViewIfNeeded();
  await guard.locator("li.is-reached").first().waitFor();
  await guard.locator(".replay-toggle").click();
  assert.equal(await guard.locator(".replay-toggle").innerText(), "Play");
  const stopped = await guard.locator("li.is-reached").count();
  await player.waitForTimeout(1500);
  assert.equal(await guard.locator("li.is-reached").count(), stopped, "pause must stop the figure");
  await guard.locator(".replay-toggle").click();
  await guard.locator(".replay-toggle", { hasText: "Replay" }).waitFor({ timeout: 20000 });
  assert.equal(await guard.locator("li:not(.is-reached)").count(), 0, "every listed test must be reached");
  assert.equal(await guard.locator("li.is-fail.has-result").count(), 1);
  const reading = player.locator("[data-thread-read]");
  await reading.scrollIntoViewIfNeeded();
  await player.locator("[data-thread-read].is-done").waitFor({ timeout: 20000 });
  assert.deepEqual(await reading.locator("[data-total]").allInnerTexts(), ["188,857", "89,450"]);
  const strip = player.locator(".lang-track");
  assert.notEqual(await strip.evaluate(track => getComputedStyle(track).animationName), "none");
  await player.locator(".lang-toggle").click();
  assert.equal(await strip.evaluate(track => getComputedStyle(track).animationPlayState), "paused");
  await moving.close();

  const noJs = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } });
  noJs.setDefaultTimeout(10000);
  const fallback = await noJs.newPage();
  await fallback.goto(`${base}/`);
  assert.ok(await fallback.getByRole("link", { name: "Read the exact source on GitHub" }).isVisible());
  assert.ok(await fallback.getByRole("textbox", { name: "Public GitHub repository" }).isVisible());
  assert.equal(await fallback.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await noJs.close();

  // Existing events measure evidence inspection and the next meaningful step.
  // Merely viewing or switching a question must not count as opening source.
  for (const privacy of ["off", "dnt", "gpc"]) {
    const context = await browser.newContext();
    context.setDefaultTimeout(10000);
    if (privacy !== "off") await context.addInitScript(name => Object.defineProperty(navigator, name, {
      value: name === "doNotTrack" ? "1" : true,
    }), privacy === "dnt" ? "doNotTrack" : "globalPrivacyControl");
    const events = [];
    await context.route(`${base}/`, async route => {
      const response = await route.fetch();
      return route.fulfill({ response, body: (await response.text()).replace("</head>",
        '<meta name="codenib-experience-endpoint" content="/api/experience-events"></head>') });
    });
    await context.route("**/api/experience-events", route => {
      events.push(route.request().postDataJSON());
      return route.fulfill({ status: 204 });
    });
    const page = await context.newPage();
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    await page.locator('[data-example-task="impact"]').click();
    assert.equal(events.filter(event => event.event === "example_source_open").length, 0);
    await page.locator('codenib-explorer [data-node="2"]').click();
    await page.locator('codenib-explorer [data-node="3"]').click();
    await page.locator('.stage-ctas a[href="#get-started"]').click();
    await page.getByRole("textbox", { name: "Public GitHub repository" }).fill("private-example/do-not-log");
    await page.route("https://demo.codenib.ai/**", route => route.fulfill({ body: "Wiki handoff" }));
    await page.getByRole("button", { name: "Open Wiki" }).click();
    await page.waitForURL("https://demo.codenib.ai/**");
    if (privacy !== "off") assert.deepEqual(events, []);
    else {
      for (const event of ["example_source_open", "repository_submit", "agent_setup_open"]) {
        assert.equal(events.filter(item => item.event === event).length, 1);
      }
      for (const payload of events) {
        assert.deepEqual(Object.keys(payload).sort(), ["event", "surface", "visit"]);
        assert.equal(payload.surface, "landing");
        assert.ok(!JSON.stringify(payload).includes("do-not-log"));
      }
    }
    await context.close();
  }
  // The homepage leads with the Mac app; the Wiki is one link away, and a link
  // shared to one of the Wiki's old sections on this page still reaches it.
  for (const width of [1440, 1024, 768, 390, 320]) {
    const context = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion: "reduce" });
    context.setDefaultTimeout(10000);
    const page = await context.newPage(), errors = [], remote = [], failed = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      if (new URL(request.url()).origin !== new URL(site).origin) remote.push(request.url());
    });
    page.on("response", response => { if (response.status() >= 400) failed.push(response.url()); });
    await page.goto(`${site}/`, { waitUntil: "networkidle" });
    await revealPage(page);
    assert.equal(await page.title(), "CodeNib: Make Kernels Faster. Prove It.");
    const download = page.locator(".hero-ctas .btn-primary");
    assert.equal(await download.count(), 1);
    assert.match(await download.getAttribute("href"), /github\.com\/sysevol-ai\/CodeNib\/releases\?q=/);
    assert.equal(await page.locator('header a[href="/wiki/"]').count(), 1, "the Wiki is in the header");
    assert.ok(await page.locator('main a[href="/wiki/"]').count() >= 1, "and in the page");
    // An answer the hero has not shown yet waits to load (data-src), on purpose.
    const broken = await page.evaluate(() => [...document.images].filter(image => !image.dataset.src && (!image.complete || !image.naturalWidth)).map(image => image.src));
    assert.deepEqual(broken, []);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    const small = await page.evaluate(() => [...document.querySelectorAll("main *, header *, footer *")]
      .filter(node => node.offsetParent && [...node.childNodes].some(child => child.nodeType === 3 && child.textContent.trim())
        && parseFloat(getComputedStyle(node).fontSize) < 13).map(node => node.textContent.trim().slice(0, 40)));
    assert.deepEqual(small, [], "no text under 13px");
    await page.screenshot({ path: `${output}/home-${width}.png`, fullPage: true });
    if (width === 390) {
      await page.locator('.deck-pane[data-v="register"] .deck-pick').evaluate(b => b.click());
      const plot = page.locator(".sysade-card .sc-plot");
      assert.equal(await plot.locator('[data-verdict="even"]').count(), 16);
      const unclear = plot.locator('[data-verdict="unclear"]');
      assert.equal(await unclear.count(), 1);
      assert.equal(await unclear.evaluate(el => getComputedStyle(el, "::after").borderStyle), "solid");
      assert.match(await plot.getAttribute("aria-label"), /open dot.*unclear/i);
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(remote, []);
    assert.deepEqual(failed, []);
    await context.close();
    console.log(`Verified the homepage at ${width}px.`);
  }
  // A click while the board is still downloading must keep both the
  // requested counter and keyboard focus when the frame fires load.
  const early = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
  early.setDefaultTimeout(10000);
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  await early.route("**/system-ade/", async route => {
    await gate;
    await route.continue();
  });
  await early.goto(`${site}/`, { waitUntil: "domcontentloaded" });
  await early.locator('.deck-piece[data-piece="hbm"]').focus();
  await early.keyboard.press("Enter");
  release();
  await early.waitForFunction(() => {
    const frame = document.querySelector(".sysade-frame iframe");
    const doc = frame.contentDocument;
    const view = doc?.querySelector(".ade-overview"), target = doc?.querySelector(".ade-path");
    return document.activeElement === frame && target && view.scrollTop > 0 &&
      Math.abs(view.scrollTop - Math.min(target.offsetTop - 120, view.scrollHeight - view.clientHeight)) < 2;
  });
  await early.close();

  const moved = await browser.newPage();
  await moved.goto(`${site}/#requests-auth`, { waitUntil: "networkidle" });
  assert.equal(new URL(moved.url()).pathname + new URL(moved.url()).hash, "/wiki/#requests-auth");
  await moved.goto(`${site}/#questions`, { waitUntil: "networkidle" });
  assert.equal(new URL(moved.url()).pathname, "/", "the homepage keeps its own sections");
  await moved.close();

  await fs.writeFile(`${output}/acceptance.json`, JSON.stringify(reports, null, 2));
  console.log(JSON.stringify({ reports, noJavaScript: true, events: "source inspection, own repository, agent setup, deduplication, DNT and GPC pass" }, null, 2));
} finally {
  await browser.close();
}
