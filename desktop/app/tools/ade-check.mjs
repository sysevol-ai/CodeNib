// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// Use the production components, compiled app CSS, fonts and actual Python reader.
// Run from the checkout after npm run build. No service or GPU is required.
// PYTHON names the Python that reads the example (default: python); it needs
// CodeNib's dependencies. PLAYWRIGHT_FROM names a package.json with Playwright.
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { copyFileSync, readFileSync, writeFileSync, readdirSync, mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { buildSync } from "esbuild";
const app = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const root = resolve(app, "../..");
const out = resolve(process.argv[2] || "runs/ade-shots/latest");
mkdirSync(out, { recursive: true });
const { chromium } = createRequire(process.env.PLAYWRIGHT_FROM || app + "/package.json")("playwright");
const data = execFileSync(
  process.env.PYTHON || "python",
  [
    "-c",
    `from pathlib import Path
import json
from codenib.web.datapath import told
d=told(Path('desktop/examples/transpose'))
assert not d["problems"],d["problems"]
print(json.dumps(d,separators=(',',':')))`,
  ],
  { cwd: root, encoding: "utf8", maxBuffer: 16000000, env: { ...process.env, CUDA_VISIBLE_DEVICES: "", PYTHONPATH: root } },
);
const input = `
import React, {useState,useEffect} from "react"
import {createRoot} from "react-dom/client"
import {KernelLab} from "./src/components/app/KernelLab"
const state=window.__ADE_TEST||"normal";
const {pipelines,pairs,systems,experiments}=JSON.parse(document.querySelector("#data").textContent);
function Fixture(){
 const [count,setCount]=useState(3);
 const running=state==="measuring";
 useEffect(()=>{if(!running)return;const timer=setInterval(()=>setCount(n=>Math.min(n+1,pipelines[0].trials.length)),340);return()=>clearInterval(timer)},[]);
 let items=experiments;
 if(state==="empty")items=[];
 if(running){
  const e=experiments[0];
  const modes=Object.fromEntries(Object.entries(e.modes).map(([k,m])=>[k,{...m,samples:Object.fromEntries(Object.entries(m.samples).map(([id,x])=>[id,x.slice(0,count)]))}]));
  items=[{...e,modes,complete:false},...experiments.slice(1)];
 }
 if(state==="failed") experiments[0].variants[experiments[0].candidate].label="very_long_variant_name_for_wrapping_shared_memory_banks.cu";
 return <div className="dp">
 {state!=="normal"&&<div className="scenario">Synthetic UI state · {state}</div>}
 <KernelLab canReplay={true} experiments={items} systems={systems} pairs={state==="empty"?[]:pairs} pipelines={state==="empty"?[]:pipelines} running={running} failure={state==="failed"?"Replay interrupted. Last complete measurements retained.":""} onDraft={(t)=>{window.__draft=t}}/>
 </div>
}
createRoot(document.querySelector("#root")).render(<Fixture/>)
`;
const js = buildSync({
  stdin: { contents: input, resolveDir: app, loader: "tsx" },
  jsx: "automatic",
  bundle: true,
  alias: { "@": app + "/src" },
  define: { "process.env.NODE_ENV": '"production"' },
  minify: true,
  write: false,
  legalComments: "inline",
}).outputFiles[0].text;
const files = app + "/dist/assets/",
  fonts = app + "/public/fonts/";
const css = readFileSync(files + readdirSync(files).find((f) => f.startsWith("index-") && f.endsWith(".css")), "utf8").replace(
  /url\(["']?\/fonts\/([^"')]+)["']?\)/g,
  (_, f) => "url(data:font/" + f.split(".").pop() + ";base64," + readFileSync(fonts + f).toString("base64") + ")",
);
const licenses = readdirSync(fonts)
  .filter((f) => f.endsWith(".txt"))
  .map((f) => readFileSync(fonts + f, "utf8"))
  .join("\n");
const html = out + "/System-ADE.html";
writeFileSync(
  html,
  `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>System ADE · CodeNib</title><!--${licenses}--><style>${css}
#root .ade{height:100dvh} .scenario{padding:4px 16px;font-size:13px;line-height:20px;background:var(--well);color:var(--warn)}#root .scenario+.ade{height:calc(100dvh - 28px)}#root:has(.ka){height:100vh;overflow:auto;padding:0 20px}</style></head>
<body><div id="root"></div><script type="application/json" id="data">${data.replaceAll("<", "\\u003c")}</script><script>${js.replaceAll("</script", "<\\/script")}</script></body></html>`,
);
function inspect() {
  const board = document.querySelector(".ade");
  const issues = { overlap: [], overflow: [], smallType: [], offPalette: [], noSource: [], clipped: [], tightColumns: [], brokenIdentifiers: [] },
    panels = {},
    scrollRegions = [];
  const tokenValues = new Set(["transparent", "rgba(0, 0, 0, 0)", "none"]);
  const styles = getComputedStyle(document.documentElement);
  const probe = document.createElement("span");
  document.body.append(probe);
  for (const key of styles)
    if (key.startsWith("--")) {
      const v = styles.getPropertyValue(key).trim();
      if (!CSS.supports("color", v)) continue;
      probe.style.color = v;
      tokenValues.add(getComputedStyle(probe).color);
    }
  probe.remove();
  const texts = [];
  for (const el of [board, ...board.querySelectorAll("*")]) {
    if (!el.getClientRects().length || el.matches("option,[hidden]")) continue;
    const style = getComputedStyle(el);
    const label = (el.getAttribute("class") || el.nodeName) + " " + el.textContent.trim().slice(0, 36);
    if (el instanceof HTMLElement && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) {
      if (el.matches(".ade-excerpt") && style.overflowX === "auto") scrollRegions.push({ name: "Source", pan: el.scrollWidth - el.clientWidth });
      else issues.overflow.push([label, el.scrollWidth - el.clientWidth]);
    }
    if (
      el.matches(".ade-fit") &&
      (el.querySelectorAll(":scope > span:not([hidden])").length > 1 || el.getBoundingClientRect().height > parseFloat(style.lineHeight) + 1)
    )
      issues.clipped.push(label);
    if (el.matches("code")) {
      for (const node of el.childNodes) {
        if (node.nodeType !== Node.TEXT_NODE) continue;
        for (const match of node.textContent.matchAll(/[A-Za-z_]{2,}/g)) {
          const part = document.createRange();
          part.setStart(node, match.index);
          part.setEnd(node, match.index + match[0].length);
          if (new Set([...part.getClientRects()].map((b) => b.y)).size > 1) issues.brokenIdentifiers.push(match[0]);
        }
      }
    }
    for (const prop of [
      "color",
      "backgroundColor",
      ...(el instanceof SVGElement ? ["stroke", "fill"] : []),
      ...["Top", "Left", "Right", "Bottom"].filter((k) => parseFloat(style["border" + k + "Width"]) > 0).map((k) => "border" + k + "Color"),
    ]) {
      const paint = prop === "fill" && style[prop].match(/^url\(["']?#([^"')]+)["']?\)$/);
      if (paint) {
        const stops = [...(document.getElementById(paint[1])?.querySelectorAll("stop") ?? [])];
        if (stops.length && stops.every((stop) => tokenValues.has(getComputedStyle(stop).stopColor))) continue;
      }
      if (!tokenValues.has(style[prop])) issues.offPalette.push([label, prop, style[prop]]);
    }
    // A text element and its tspan children share the same text run.
    if (el instanceof SVGTSpanElement) continue;
    for (const n of el instanceof SVGTextElement ? [document.createTextNode(el.textContent)] : el.childNodes) {
      if (n.nodeType !== Node.TEXT_NODE || !n.textContent.trim()) continue;
      const text = n.textContent.trim();
      if (parseFloat(style.fontSize) < 13) issues.smallType.push([text, style.fontSize]);
      if (/\d/.test(text) && !el.closest("[data-ref]")) issues.noSource.push(text);
      const range = document.createRange();
      if (!(el instanceof SVGElement)) range.selectNodeContents(n);
      const boxes = el instanceof SVGElement ? [el.getBoundingClientRect()] : [...range.getClientRects()];
      for (const b of boxes) {
        if (!b.width || !b.height) continue;
        const clip = el.closest("svg")?.getBoundingClientRect();
        if (clip && (b.x < clip.x - 1 || b.right > clip.right + 1 || b.top < clip.top - 1 || b.bottom > clip.bottom + 1)) issues.clipped.push(text);
        for (const [other, o] of texts)
          if (Math.min(b.right, o.right) - Math.max(b.left, o.left) > 1 && Math.min(b.bottom, o.bottom) - Math.max(b.top, o.top) > 1)
            issues.overlap.push([text, other]);
        texts.push([text, b]);
      }
    }
  }
  for (const el of board.querySelectorAll("figure")) {
    const name = el.querySelector("h2").innerText;
    panels[name] = { words: el.innerText.split(/\s+/).length };
  }
  const numbers = board.querySelector(".ade-page").innerText.match(/\b\d+(?:\.\d+)?/g) || [];
  const bottom = document.querySelector(".ade-evidence")?.getBoundingClientRect().bottom;
  return { issues, scrollRegions, panels, numberCount: numbers.length, numbers, evidenceBottom: bottom };
}

const folder = app + "/src/components/app/ade";
for (const f of readdirSync(folder)) {
  const src = readFileSync(folder + "/" + f, "utf8");
  if (/rms|persistent|fused|transpose|grid\.sync|tile|\.id\s*===/.test(src.toLowerCase())) throw Error("Experiment-specific component: " + f);
}
const raw = JSON.parse(data);
const ids = ["pipeline", "padding", "register", "swizzle"];
function verify() {
  let comparisons = 0;
  const summary = (xs) => {
    const r = [...xs].sort((a, b) => a - b);
    return [(r[Math.floor((r.length - 1) / 2)] + r[Math.floor(r.length / 2)]) / 2, r[0], r[r.length - 1]];
  };
  for (const e of raw.experiments) {
    const doc = JSON.parse(readFileSync(root + "/desktop/examples/transpose/" + e.source));
    for (const [j, t] of (e.targets ?? [e]).entries())
      for (const [m, mode] of Object.entries(t.modes)) {
        for (const [k, xs] of Object.entries(mode.samples))
          xs.forEach((x, i) => {
            const a = doc.trials ? doc.trials[i][m][k] : doc.kernels[j].points[i][k];
            if (JSON.stringify(summary(a)) !== JSON.stringify(x)) throw Error("Bad summary " + e.file);
            comparisons++;
          });
      }
  }
  return comparisons;
}
const summaries = verify();
const browser = await chromium.launch({ args: ["--disable-gpu"] }),
  report = [];
mkdirSync(out + "/details", { recursive: true });
try {
  for (const [width, height] of [
    [1320, 860],
    [1600, 1000],
    [1000, 650],
  ]) {
    for (const state of ["normal", "empty", "measuring", "failed"]) {
      const page = await browser.newPage({ viewport: { width, height }, offline: true });
      page.setDefaultTimeout(5000);
      const errors = [];
      page.on("console", (e) => {
        if (e.type() === "error") errors.push(e.text());
      });
      page.on("pageerror", (e) => errors.push(e.message));
      await page.addInitScript((v) => (window.__ADE_TEST = v), state);
      await page.goto(pathToFileURL(html).href);
      await page.waitForSelector(".ade-summary");
      const firstFrameMs = await page.evaluate(async () => {
        await document.fonts.ready;
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        return Math.ceil(performance.now());
      });
      const name = width + "x" + height + "-" + (state === "normal" ? "pipeline" : state);
      const capture = async (label, initial = false) => {
        await page.mouse.move(0, 0);
        await page.evaluate(() => (document.querySelector(".ade-overview").scrollTop = 0));
        const audit = await page.evaluate(inspect);
        if (state === "normal") {
          const checks = await page.evaluate(() => {
            const sheet = document.querySelector(".ade-toolbar"),
              font = (sel) => getComputedStyle(document.querySelector(sel)).fontSize;
            return {
              rows: document.querySelectorAll('.ade-rail button[data-recorded="true"]').length === 4 ? 1 : 0,
              cells: [...document.querySelectorAll(".ade-residency")].map((el) => Number(el.dataset.cells)),
              stages: document.querySelectorAll(".ade-stage").length,
              answer: font(".ade-summary h1"),
              ratio: font(".ade-pick strong"),
              duration: font(".ade-runtime b"),
              light: document.fonts.check('300 76px "IBM Plex Sans"'),
            };
          });
          audit.visual = checks;
          if (checks.rows !== 1 || checks.stages !== checks.cells.length || checks.cells.some((n) => n !== 114))
            errors.push("Header or occupancy " + label);
          if (width >= 1320 && (!checks.light || checks.answer !== "38px" || checks.ratio !== "76px" || checks.duration !== "32px"))
            errors.push("Display typography " + label);
        }
        await page.screenshot({ path: out + "/" + label + ".png" });
        if (width >= 1320 && state === "normal" && !label.includes("/")) {
          const sheet = await page.addStyleTag({
            content:
              "#root,body,html,.dp,#root .ade,.ade-overview{height:auto!important;max-height:none!important;overflow:visible!important}.ade-overview{flex:none}",
          });
          const full = out + "/details/" + label + "-full.png";
          await page.screenshot({ path: full, fullPage: true });
          // Keep the default full-page paths for existing consumers.
          if (width === 1320) copyFileSync(full, out + "/details/" + label.split("-").at(-1) + "-full.png");
          await sheet.evaluate((el) => el.remove());
        }
        report.push({ name: label, ...audit, errors, ...(initial ? { firstFrameMs } : {}) });
        return report.at(-1);
      };
      const first = await capture(name, true);
      if (state === "normal") {
        // Another version or timing changes the answer's length; the evidence under it must not move.
        const steady = await page.evaluate(async () => {
          const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          const below = () => Math.round(document.querySelector(".ade-summary").getBoundingClientRect().bottom);
          const heights = {},
            tops = new Set(),
            answers = new Set(),
            said = new Set();
          const pick = async (el) => {
            el.click();
            await frame();
            tops.add(below());
            if (!heights[below()]) heights[below()] = document.querySelector(".ade-summary").innerText.slice(0, 300);
            answers.add(document.querySelector(".ade-summary h1").textContent);
            said.add(document.querySelector(".ade-summary").innerText + "\n" + document.querySelector(".ade-rail").innerText);
          };
          const versions = () => document.querySelectorAll(".ade-rail button");
          for (let i = 0; i < versions().length; i++) {
            await pick(versions()[i]);
            for (const group of ["Against", "Timing", "Kernel"])
              for (let j = 0; j < document.querySelectorAll('[aria-label="' + group + '"] button').length; j++)
                await pick(document.querySelectorAll('[aria-label="' + group + '"] button')[j]);
          }
          await pick(versions()[0]);
          return { tops: [...tops], heights, answers: [...answers], said: [...said] };
        });
        if (steady.tops.length !== 1) errors.push("Summary height moves between answers " + JSON.stringify(steady.heights));
        for (const a of steady.answers) if (/\b1 sizes\b/.test(a)) errors.push("Plural for one size: " + a);
        for (const a of steady.said) for (const m of a.match(/[^\n·]*\b1 launches\b[^\n·]*/g) ?? []) errors.push("Plural for one launch: " + m.trim());
        first.answers = steady.answers;
        // While the sizes replay, the button shows what pressing it does now.
        const play = page.locator(".ade-play");
        if ((await play.count()) && (await play.isEnabled())) {
          await play.click();
          const icon = await play.evaluate((b) => [b.textContent.trim(), b.querySelector("svg")?.getAttribute("class") || ""]);
          if (icon[0] === "Pause" && !/lucide-pause/.test(icon[1])) errors.push("Replay shows a play icon beside Pause: " + icon[1]);
          await play.click();
        }
        // The kernel pairs view fills the page as the board does.
        const pairs = await page.evaluate(async () => {
          [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Kernel pairs")?.click();
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          return Math.round(document.querySelector(".ka")?.getBoundingClientRect().width ?? 0);
        });
        if (pairs < width * 0.8) errors.push("Kernel pairs view is " + pairs + "px wide at " + width);
        await page.reload();
        await page.waitForSelector(".ade-summary");
      }

      if (state === "measuring") {
        const n = await page.locator(".ade-bars button").count();
        await page.waitForFunction((n) => document.querySelectorAll(".ade-bars button").length > n, n);
        // The version's own strip takes in each size as the chart does.
        const [bars, strip] = await page.evaluate(() => [".ade-bars button", '.ade-rail [aria-pressed="true"] .ade-strip rect'].map((sel) => document.querySelectorAll(sel).length));
        if (bars !== strip) errors.push("Strip behind the chart: " + strip + " of " + bars);
      }
      if (state === "normal") {
        const tabs = page.locator('.ade-rail button[data-recorded="true"]'),
          bars = page.locator(".ade-bars button");
        const details = "details/" + width + "x" + height + "-";
        const button = (label, j) => page.locator('[aria-label="' + label + '"] button').nth(j);
        const expect = async (sel, str) => {
          if (!(await page.locator(sel).first().textContent()).includes(str)) errors.push(sel + " should include " + str);
        };
        await expect(".ade-pick", "0.83×");
        await expect(".ade-lanes", "200 blocks idle");
        await expect(".ade-summary", "never wins");
        await expect(".ade-summary", "At 512²");
        await expect(".ade-summary", "13 slower, 2 unclear");
        await expect(".ade-cache", "50 MB rated");
        await expect(".ade-dram", "2.0 TB/s");
        await expect(".ade-comparison:has(.ade-path)", "ncu at 4096²");
        await bars.nth(4).hover();
        await expect(".ade-pick", "512²");
        await page.waitForSelector(".ade-tip:not([hidden])");
        first.selectionMs = await page.evaluate(async () => {
          const btn = document.querySelectorAll(".ade-bars button")[4];
          const start = performance.now();
          btn.click();
          await new Promise((r) => setTimeout(r, 0));
          document.querySelector(".ade-lanes").getBoundingClientRect();
          return performance.now() - start;
        });
        await expect(".ade-pick", "768²");
        await bars.nth(8).hover();
        for (const other of ['.ade-hits [data-over="true"]', '.ade-rail [aria-pressed="true"] .ade-strip [data-at="true"]'])
          if ((await page.waitForSelector(other, { state: "attached", timeout: 1000 }).catch(() => null)) === null) errors.push("Not pointed at with the sweep: " + other);
        await page.mouse.move(0, 0);
        await page.waitForSelector('[data-over="true"]', { state: "detached", timeout: 1000 }).catch(() => errors.push("A size stays pointed at"));
        await bars.nth(4).focus();
        await page.keyboard.press("ArrowLeft");
        await expect(".ade-pick", "512²");
        if (!(await bars.nth(3).evaluate((el) => getComputedStyle(el).outlineColor === getComputedStyle(el).color))) errors.push("Keyboard outline");
        await button("Against", 0).click();
        // The versions take a column, so the page is narrower than the window.
        if (width === 1000 && (await page.locator(".ade-page").evaluate((el) => el.clientWidth)) > 820) {
          const headers = page.locator('.ade-lane[data-candidate="false"] .ade-launch header');
          if ((await headers.first().innerText()).trim() !== "8/SM") errors.push("Narrow launch label");
          const tops = await headers.evaluateAll((hs) => hs.map((h) => h.nextElementSibling.getBoundingClientRect().top));
          if (Math.max(...tops) - Math.min(...tops) > 1) errors.push("Unaligned launch headers");
        }
        await capture(details + "split");
        await button("Against", 1).click();
        await button("Timing", 1).click();
        await capture(details + "eager");
        await button("Timing", 0).click();
        await bars.last().click();
        await capture(details + "largest");
        await page.evaluate(() => (document.querySelector(".ade-overview").scrollTop = 3000));
        await page.mouse.move(0, 0);
        await page.screenshot({ path: out + "/" + details + "evidence.png" });
        await bars.nth(3).click();
        for (let j = 1; j < ids.length; j++) {
          await tabs.nth(j).click();
          if (await page.locator('[aria-label="Timing"],[aria-label="Against"]').count()) errors.push("Extra dimension");
          if (j === 2) {
            await expect(".ade-summary", "A/A");
            await expect(".ade-pick", "2560²");
            await expect(".ade-cache-row", "52.4 MB > L2");
            await expect(".ade-offscale", "35.84 µs →");
            if (
              !(await page
                .locator(".ade-cache-row .ade-meter")
                .first()
                .evaluate((el) => getComputedStyle(el, "::after").borderRightStyle === "solid"))
            )
              errors.push("Missing L2 boundary");
            const ranges = await page.locator(".ade-range i").evaluateAll((nodes) => nodes.map((el) => parseFloat(el.style.width)));
            if (ranges.length !== 2 || Math.min(...ranges) < 60 || Math.max(...ranges) < 93) errors.push("Reference distorts A/A ranges");
          }
          await capture(width + "x" + height + "-" + ids[j]);
          if (j === 1) {
            await expect(".ade-summary", "4.0 → 4.1 KiB");
            await expect(".ade-device [data-changed=true]", "4.1 KiB smem");
            await expect(".ade-copy", "(measured)");
            await expect(".ade-offscale", "5.04 µs");
            if ((await page.locator(".ade-device").allTextContents()).some((v) => v.includes("grid "))) errors.push("Repeated grid");
            if ((await page.locator(".ade-band polyline").count()) !== 3) errors.push("Copy profile missing");
            await expect(".ade-path-line", "line 8 changed");
            const inks = await page.locator(".ade-code-row code").evaluateAll((rows) => new Set(rows.flatMap((r) => [...r.querySelectorAll("span")].map((x) => getComputedStyle(x).color))).size);
            if (inks < 3) errors.push("Code without its colours: " + inks);
            await page.locator(".ade-path > header:has(.ade-path-line)").hover();
            if ((await page.locator('.ade-code-row[data-lit="true"]').count()) !== 1) errors.push("Path does not point at the changed line");
            await page.locator(".ade-path").scrollIntoViewIfNeeded();
            await page.screenshot({ path: out + "/" + details + "link.png" });
            // Every control a reader can reach is named in words, not by a bare number.
            const unnamed = await page.evaluate(() =>
              [...document.querySelectorAll("button")]
                .filter((b) => !b.closest('[aria-hidden="true"]') && b.getClientRects().length)
                .map((b) => (b.getAttribute("aria-label") || b.textContent || b.title || "").trim())
                .filter((name) => !name || /^[\d\s]+$/.test(name)),
            );
            if (unnamed.length) errors.push("Buttons without a name: " + JSON.stringify(unnamed.slice(0, 6)));
            const no = page.locator('.ade-code-row[data-kind="add"] .ade-code-no').first();
            await no.click();
            await page.locator(".ade-code-ask textarea").fill("Why does one column of padding remove the conflicts?");
            await page.locator(".ade-code").scrollIntoViewIfNeeded();
            await page.mouse.move(0, 0);
            await page.screenshot({ path: out + "/" + details + "ask.png" });
            await page.keyboard.press("Control+Enter");
            const draft = await page.evaluate(() => window.__draft || "");
            if (!draft.includes("kernels/padded.cu:8") || !draft.includes("bank conflicts 66M") || !draft.includes("--profile"))
              errors.push("Line note brief " + draft.slice(0, 80));
            if (await page.locator(".ade-code-ask").count()) errors.push("Note stays open after sending");
            await button("Kernel", 1).click();
            await expect(".ade-device", "transpose_scaled");
            await capture(details + "second");
          }
        }
        if (width === 1320) {
          await tabs.first().click();
          for (const k of ["SASS", "Runs", "Source", "Roofline"]) {
            await page.locator(".ade-footer").getByText(k, { exact: true }).click();
            await page.waitForSelector(".ade-drawer");
            await page.screenshot({ path: out + "/" + details + k + ".png" });
            await page.keyboard.press("Escape");
          }
          const checks = await page.evaluate(async () => {
            let verdicts = 0;
            const data = JSON.parse(document.querySelector("#data").textContent);
            const groups = data.experiments.filter((e, i, all) => all.findIndex((r) => r.file === e.file) === i);
            const tick = () => new Promise((r) => queueMicrotask(r));
            async function click(selector, i) {
              const b = document.querySelectorAll(selector + " button")[i];
              if (b) {
                b.click();
                await tick();
              }
            }
            for (const [j, e] of groups.entries()) {
              document.querySelectorAll('.ade-rail button[data-recorded="true"]')[j]?.click();
              await tick();
              for (const [u, t] of (e.targets ?? [e]).entries()) {
                await click("[aria-label=Kernel]", u);
                for (const [m, mode] of Object.values(t.modes).entries()) {
                  await click("[aria-label=Timing]", m);
                  for (const [a, k] of e.chain.slice(0, e.chain.indexOf(e.candidate)).entries()) {
                    await click("[aria-label=Against]", a);
                    const bars = [...document.querySelectorAll(".ade-bars button")];
                    if (bars.length !== e.sweep.length) throw Error(e.file + " sweep");
                    bars.forEach((bar, i) => {
                      const b = mode.samples[k][i],
                        c = mode.samples[e.candidate][i];
                      const [low, high] = [b[1] / c[2], b[2] / c[1]];
                      const expected =
                        low > 1 && b[0] > 1.03 * c[0]
                          ? "faster"
                          : high < 1 && c[0] > 1.03 * b[0]
                            ? "slower"
                            : low >= 1 / 1.03 && high <= 1.03
                              ? "even"
                              : "unclear";
                      if (!bar.ariaLabel.includes((b[0] / c[0]).toFixed(2) + "× · " + expected))
                        throw Error(e.file + " " + i + " " + bar.ariaLabel + " vs " + expected);
                      verdicts++;
                    });
                  }
                }
              }
            }
            return verdicts;
          });
          first.verdicts = checks;
          first.summaries = summaries;
        }
      }
      await page.close();
    }
  }
} finally {
  await browser.close();
  writeFileSync(out + "/audit.json", JSON.stringify(report, null, 2) + "\n");
}
const faults = report.flatMap((r) => [
  ...r.errors,
  ...Object.values(r.issues).flat(),
  ...(r.selectionMs >= 50 || r.firstFrameMs >= 1000 ? ["Performance " + r.name] : []),
]);
console.log(report.length, "frames", faults.length, "findings", JSON.stringify(faults.slice(0, 8)));
if (faults.length) process.exitCode = 1;
