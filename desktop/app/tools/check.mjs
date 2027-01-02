// Open the built window in Chromium and WebKit against real
// `codenib wiki` services, and check each screen: no page errors, no sideways
// scroll, no clipped or overlapping text. Writes screenshots for a person to
// look at.
//
//   node tools/check.mjs <out-dir> '<json list of {path,name,port,session}>'
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

/** What stands in the page: the end of the conversation, what is written and
 *  not sent, where the keys go, and what a toast says. */
const standing = () => {
  const words = (at, n) => (document.querySelector(at)?.innerText ?? "").trim().slice(-n);
  const on = document.activeElement;
  return {
    head: words(".tv-head", 200),
    log: words(".tv-log", 900),
    live: document.querySelector(".tp-events")?.dataset.live,
    by: words(".tv-by", 120),
    unsent: document.querySelector(".tv-box textarea")?.value,
    keys: on && `${on.tagName.toLowerCase()}.${on.className}`.slice(0, 120),
    toasts: [...document.querySelectorAll("[data-sonner-toast]")].map((t) => t.innerText),
  };
};
/** The parts of an expectation that `&&` joins at its top level, or the two
 *  sides of a comparison. One step holds a dozen rules in one expectation, and
 *  in CI the picture is a download away: a step that fails names the parts that
 *  were not met, and what stood on either side. */
const AND = /^&&/;
const COMPARED = /^(?:[!=]==?|[<>]=?)/;
const parts = (script, by = AND) => {
  const found = [];
  let [depth, from, before] = [0, 0, ""];
  for (let i = 0; i < script.length; i++) {
    const c = script[i];
    if (c === "'" || c === '"' || c === "`") {
      // To the quote that closes it.
      for (i++; i < script.length && script[i] !== c; i++) if (script[i] === "\\") i++;
    } else if (c === "/" && !/[\w)\]$]/.test(before)) {
      // A pattern and not a division: to the slash that closes it.
      for (i++; i < script.length && script[i] !== "/"; i++) {
        if (script[i] === "\\") i++;
        else if (script[i] === "[") while (i < script.length && script[i] !== "]") i += script[i] === "\\" ? 2 : 1;
      }
    } else if ("([{".includes(c)) depth++;
    else if (")]}".includes(c)) depth--;
    else if (c === "=" && script[i + 1] === ">") i++;
    else if (depth === 0 && by.test(script.slice(i, i + 3))) {
      found.push(script.slice(from, i));
      from = i + by.exec(script.slice(i, i + 3))[0].length;
      i = from - 1;
    }
    if (script[i]?.trim()) before = script[i];
  }
  return [...found, script.slice(from)].map((part) => part.trim()).filter(Boolean);
};
/** Which parts of a failed expectation are false. A part that cannot be read
 *  alone, as one that an earlier part guards, is left out. */
const unmet = async (page, script) => {
  const all = parts(script);
  let said = "";
  for (const part of all) {
    if (await page.evaluate(part).catch(() => true)) continue;
    const sides = parts(part, COMPARED);
    const read = sides.length === 2 ? await Promise.all(sides.map((side) => page.evaluate(`JSON.stringify(${side})`).catch(() => undefined))) : [];
    const values = read.length && read.every(Boolean) ? ` (${read.map((value) => value.slice(0, 120)).join(" and ")})` : "";
    if (all.length > 1 || values) said += `\n    not met: ${part}${values}`;
  }
  return said;
};
const here = path.dirname(fileURLToPath(import.meta.url));
// Playwright comes from the repository's web/ dev dependencies.
const require = createRequire(process.env.PLAYWRIGHT_FROM || path.join(here, "../../../web/package.json"));
const { chromium, webkit } = require("playwright");
const mock = readFileSync(path.join(here, "bridge-mock.js"), "utf8");
const [out, reposJson, base = "http://127.0.0.1:8735"] = process.argv.slice(2);
const repos = JSON.parse(reposJson);
const engines = (process.env.ENGINES || "chromium,webkit").split(",");
const schemes = (process.env.SCHEMES || "dark").split(",");
const sized = (size) => ((w, h) => ({ width: w, height: h }))(...size.split("x").map(Number));
// VIEWPORT=1000x650 checks a smaller window, and ALSO=1000x650 looks at each
// step in that one too.
const viewport = sized(process.env.VIEWPORT || "1320x860");
const also = process.env.ALSO && sized(process.env.ALSO);
// STEPS_FILE for a long list: Linux takes no more than 128 KB in one variable.
const steps = JSON.parse(process.env.STEPS_FILE ? readFileSync(process.env.STEPS_FILE, "utf8") : process.env.STEPS || "null");

/** Waits until what moves has come to rest, two looks running: on a busy machine
 *  the arrow of a file that had just closed was still read as pointing down, and a
 *  menu as standing where it had been before the window changed its size. What goes
 *  on for good, as a spinner does, is not waited for. */
const rested = (page) =>
  page.evaluate(async () => {
    const until = performance.now() + 1500;
    const look = () => {
      const moves = document.getAnimations().some((a) => a.playState === "running" && a.effect?.getComputedTiming().iterations !== Infinity);
      const floats = [...document.querySelectorAll("[data-radix-popper-content-wrapper], [role=dialog]")].map((el) => Object.values(el.getBoundingClientRect().toJSON()).join());
      return moves ? "" : `${innerWidth} ${floats.join(" ")}`;
    };
    for (let was = "", now = look(); (!now || now !== was) && performance.now() < until; was = now, now = look()) await new Promise((done) => setTimeout(done, 40));
  });

async function audit(page, label) {
  await rested(page);
  const report = await page.evaluate(() => {
    const issues = [];
    if (document.documentElement.scrollWidth > innerWidth + 1) issues.push("sideways scroll");
    const aside = "pre, .cm-scroller, .code-lines, .diff, .md-code, .md-table, .mermaid-diagram, .tp-tool-body, .tv-file-body, .src-pop-body, .file-tabs-row, .tv-tabs, .file-picture-frame, .cp-wrap, .dp-code, .ade-code, .ade-excerpt";
    const texts = [...document.querySelectorAll("h1,h2,h3,p,li,span,button,a,td,th,code,label")]
      .filter((el) => el.offsetParent && el.getClientRects().length && el.children.length === 0 && el.textContent.trim() && !el.closest(".sr-only"));
    for (const el of texts) {
      const cs = getComputedStyle(el);
      const fs = parseFloat(cs.fontSize);
      if (fs < 12.5 && !el.closest(".code-n,kbd,[data-slot=kbd]")) issues.push(`small text ${fs}px: ${el.textContent.trim().slice(0, 30)}`);
      if (cs.overflow === "hidden" && cs.textOverflow !== "ellipsis" && !/gradient/.test(cs.maskImage || cs.webkitMaskImage || "") && el.scrollWidth > el.clientWidth + 2 && cs.whiteSpace === "nowrap")
        issues.push(`clipped: ${el.textContent.trim().slice(0, 30)}`);
    }
    // Of the parts that share a row one gives way whole before the next begins
    // to: a name a hundredth of a pixel short of its room loses two letters to
    // its "…". Measured with the words as they are when nothing cuts them.
    for (const el of document.querySelectorAll("body *")) {
      const cs = getComputedStyle(el);
      if (cs.textOverflow !== "ellipsis" || cs.display === "inline" || !el.getClientRects().length) continue;
      const room = el.getBoundingClientRect().width - ["paddingLeft", "paddingRight", "borderLeftWidth", "borderRightWidth"].reduce((sum, k) => sum + parseFloat(cs[k]), 0);
      const own = el.style.textOverflow;
      el.style.textOverflow = "clip";
      const words = document.createRange();
      words.selectNodeContents(el);
      const short = words.getBoundingClientRect().width - room;
      el.style.textOverflow = own;
      if (short > 0.01 && short < 0.5) issues.push(`cut for ${short.toFixed(2)}px: ${el.textContent.trim().slice(0, 40)}`);
    }
    // A pane that only cuts off what is too wide can still be scrolled by the
    // browser, to show what has the focus: then its left side is gone.
    for (const el of document.querySelectorAll("body *")) {
      const room = el.scrollWidth - el.clientWidth;
      // Only code, a table, a picture and a row of tabs go on sideways. A table
      // that a command printed pushed a whole conversation out under the pane
      // beside it, with the key to read it as it was printed.
      if (room > 1 && /auto|scroll/.test(getComputedStyle(el).overflowX) && !el.matches(aside)) issues.push(`goes on sideways by ${room}: ${el.className.toString().slice(0, 60) || el.tagName}`);
      if (el.scrollLeft && getComputedStyle(el).overflowX === "hidden") issues.push(`moved sideways by ${el.scrollLeft}: ${el.className}`);
      if (room > 1 && el.matches(".tv-head, .toolbar, .sub-head, .ag-head")) issues.push(`${el.className} too wide by ${room}: ${[...el.children].map((c) => `${c.className.toString().slice(0, 24)} ${c.offsetWidth}`).join(", ")}`);
    }
    // Its parts end where a pane that lies over it begins: the foot of a
    // conversation ran on under the file, and "24%" stood there unseen.
    for (const bar of document.querySelectorAll(".tv-head, .toolbar, .sub-head, .ag-head, .ag-bar"))
      for (const part of bar.querySelectorAll("*")) {
        const r = part.getBoundingClientRect();
        if (!r.width || !r.height || ![...part.childNodes].some((n) => n.nodeType === 3 && n.data.trim()) || !part.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
        const over = document.elementFromPoint(r.right - 2, (r.top + r.bottom) / 2)?.closest(".window-main, .tv-file-pane, .context-pane, .agent-panel, .app-sidebar");
        if (over && !over.contains(bar)) issues.push(`under the pane beside it: ${part.textContent.trim().slice(0, 30)} in ${bar.className.toString().split(" ")[0]}`);
      }
    // The open file has its tab in sight, however many are open beside it.
    for (const strip of document.querySelectorAll(".file-tabs-row")) {
      const [on, room] = [strip.querySelector(".is-on")?.getBoundingClientRect(), strip.getBoundingClientRect()];
      if (on && room.width > on.width && (on.left < room.left - 1 || on.right > room.right + 1)) issues.push(`the open file's tab out of sight: ${strip.querySelector(".is-on").textContent}`);
    }
    // Bars side by side at the top of the window end on one line.
    const bars = [...document.querySelectorAll(".ag-head, .toolbar")].map((el) => el.getBoundingClientRect()).filter((r) => r.width && r.top < 60);
    if (new Set(bars.map((r) => Math.round(r.bottom))).size > 1) issues.push(`bars end at different heights: ${bars.map((r) => r.bottom).join(", ")}`);
    // Margin notes must not overlap each other.
    const notes = [...document.querySelectorAll(".note")].map((n) => n.getBoundingClientRect()).filter((r) => r.height);
    for (let i = 0; i < notes.length; i++)
      for (let j = i + 1; j < notes.length; j++)
        if (notes[i].bottom > notes[j].top && notes[j].bottom > notes[i].top) issues.push("overlapping notes");
    // A map line may touch only the two boxes it connects.
    for (const route of document.querySelectorAll("polyline.map-route")) {
      const svg = route.ownerSVGElement.getBoundingClientRect();
      const points = route.getAttribute("points").trim().split(/\s+/).map((p) => p.split(",").map(Number));
      const ends = new Set([route.dataset.from, route.dataset.to]);
      const boxes = [...document.querySelectorAll(".area-map [data-map]")].filter((b) => !ends.has(b.dataset.map));
      for (let i = 1; i < points.length; i++) {
        const [x1, y1] = points[i - 1];
        const [x2, y2] = points[i];
        const seg = { left: svg.left + Math.min(x1, x2), right: svg.left + Math.max(x1, x2), top: svg.top + Math.min(y1, y2), bottom: svg.top + Math.max(y1, y2) };
        for (const box of boxes) {
          const r = box.getBoundingClientRect();
          if (seg.left < r.right - 1 && seg.right > r.left + 1 && seg.top < r.bottom - 1 && seg.bottom > r.top + 1)
            issues.push(`map line ${route.dataset.from}>${route.dataset.to} crosses box ${box.dataset.map}`);
        }
      }
    }
    // Boxes must not overlap one another either.
    const placed = [...document.querySelectorAll(".area-map [data-map]")].map((b) => [b.dataset.map, b.getBoundingClientRect()]);
    for (let i = 0; i < placed.length; i++)
      for (let j = i + 1; j < placed.length; j++) {
        const [, a] = placed[i];
        const [, b] = placed[j];
        if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) issues.push(`map boxes ${placed[i][0]} and ${placed[j][0]} overlap`);
      }
    // macOS draws its close, minimize and zoom buttons over this corner.
    if (!document.querySelector("[role=dialog]"))
      for (const el of document.querySelectorAll("button, a, input, h1, h2, h3, .ag-head span, .toolbar span")) {
        const r = el.getBoundingClientRect();
        if (r.width && r.height && r.left < 78 && r.right > 8 && r.top < 26 && r.bottom > 8 && el.checkVisibility?.({ visibilityProperty: true }) !== false
          // Not what is scrolled away behind the title bar.
          && el.contains(document.elementFromPoint((Math.max(r.left, 8) + Math.min(r.right, 78)) / 2, (Math.max(r.top, 8) + Math.min(r.bottom, 26)) / 2)))
          issues.push(`under the window's buttons: ${el.getAttribute("aria-label") || el.textContent.trim().slice(0, 30) || el.className}`);
      }
    // The boxes that cut what passes their edge, with what each shows of it. A
    // part placed by itself is cut only by what holds its place, and above that.
    const cutters = function* (el) {
      let free = /absolute|fixed/.test(getComputedStyle(el).position);
      if (getComputedStyle(el).position === "fixed") return;
      for (let up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
        const cs = getComputedStyle(up);
        if (free && cs.position === "static" && cs.transform === "none") continue;
        const r = up.getBoundingClientRect();
        const [left, top] = [r.left + up.clientLeft, r.top + up.clientTop];
        yield { up, cs, left, top, right: left + up.clientWidth, bottom: top + up.clientHeight };
        if (cs.position === "fixed") return;
        free = cs.position === "absolute";
      }
    };
    // What floats over the page keeps clear of the window's edge. The branch
    // picker lay flush against it: its corner was cut off by the window's own.
    // And it is whole: the keys at a selection ended at the side of their pane.
    for (const el of document.querySelectorAll("[data-radix-popper-content-wrapper] > *, .ag-menu, .nav-card, .select-bar, .fe-ask, .origin")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
      const called = el.className.toString().split(" ")[0] || el.dataset.slot;
      const gap = Math.min(r.left, r.top, innerWidth - r.right, innerHeight - r.bottom);
      if (gap < 7.5) issues.push(`a floating box ${Math.round(gap)}px from the window's edge, not 8: ${called}`);
      for (const { up, cs, left, top, right, bottom } of cutters(el))
        if ((cs.overflowX !== "visible" && (r.left < left - 0.5 || r.right > right + 0.5)) || (cs.overflowY !== "visible" && (r.top < top - 0.5 || r.bottom > bottom + 0.5))) {
          issues.push(`a floating box cut by ${up.className.toString().split(" ")[0] || up.tagName}: ${called}`);
          break;
        }
    }
    // A toast stands over the bar at the window's foot, not on its keys.
    for (const el of document.querySelectorAll("[data-sonner-toast]")) {
      const r = el.getBoundingClientRect();
      if (r.height && !el.getAnimations().length && innerHeight - r.bottom < 36) issues.push(`a toast over the bar at the foot: ${el.textContent.slice(0, 40)}`);
    }
    // A dialog taller than the window scrolls under its head: the key that
    // closes it went up with the accounts.
    for (const el of document.querySelectorAll("[data-slot=dialog-content] > [data-slot=dialog-close]")) {
      const [key, box] = [el.getBoundingClientRect(), el.parentElement.getBoundingClientRect()];
      if (key.height && (key.top < box.top || key.bottom > box.bottom)) issues.push("the key that closes the dialog is out of sight");
    }
    // What ends in an ellipsis still says something. A key or a box within the
    // line is not cut but left out whole, and "From …" named nobody; and of a
    // part that gave way last one letter was left.
    for (const el of document.querySelectorAll("body *")) {
      const cs = getComputedStyle(el);
      if (cs.textOverflow !== "ellipsis" || /inline$|flex|grid/.test(cs.display) || el.scrollWidth <= el.clientWidth + 1 || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
      const box = el.getBoundingClientRect();
      // Not what fell to a second line, which does not show.
      if ([...cutters(el)].some(({ cs, top, bottom }) => cs.overflowY !== "visible" && (box.bottom <= top + 2 || box.top >= bottom - 2))) continue;
      const [left, right] = [box.left + el.clientLeft + parseFloat(cs.paddingLeft), box.left + el.clientLeft + el.clientWidth - parseFloat(cs.paddingRight)];
      const words = el.textContent.trim().slice(0, 40);
      // With no room at all it is gone whole, as a file's folders are before its name.
      if (words && right - left >= 1 && right - left < 24) issues.push(`cut to ${Math.round(right - left)}px: ${words}`);
      for (const part of el.querySelectorAll("*")) {
        if (!/^inline-/.test(getComputedStyle(part).display) || !part.textContent.trim()) continue;
        const r = part.getBoundingClientRect();
        if (r.left > left + 1 && r.left < right - 1 && r.right > right + 1) issues.push(`left out whole by an ellipsis: ${part.textContent.trim().slice(0, 40)}`);
      }
    }
    // Words are whole, or end in an ellipsis or a fade: never inside a letter.
    // (What scrolls is cut where it is scrolled to.)
    const inside = new Set();
    const drawn = []; // each run of words and each icon, as far as it shows
    const scrolls = new Set(); // the boxes that hold them and scroll
    const lines = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (lines.nextNode()) {
      const el = lines.currentNode.parentElement;
      if (!lines.currentNode.data.trim() || el.closest("script, style, .sr-only, .cm-editor, svg") || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
      const range = document.createRange();
      range.selectNodeContents(lines.currentNode);
      let shown = [...range.getClientRects()];
      // Where spaces are kept, the one that a full line ends with hangs over the
      // side of its box: only the words count there.
      if (shown.length > 1 && /^(pre-wrap|break-spaces)/.test(getComputedStyle(el).whiteSpace))
        shown = [...lines.currentNode.data.matchAll(/\S+/g)].flatMap((word) => {
          range.setStart(lines.currentNode, word.index);
          range.setEnd(lines.currentNode, word.index + word[0].length);
          return [...range.getClientRects()];
        });
      // A short word stands on one line: a column of 30px broke "Before" and
      // "10.00" in two, because what lay around the table breaks anywhere.
      let box = el;
      while (getComputedStyle(box).display === "inline") box = box.parentElement;
      if (shown.length > 1 && box.clientWidth < 160)
        for (const word of lines.currentNode.data.matchAll(/(?<![\w/-])[\w.,%]{2,12}(?![\w/-])/g)) {
          range.setStart(lines.currentNode, word.index);
          range.setEnd(lines.currentNode, word.index + word[0].length);
          if (new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size > 1) inside.add(`a word broken in its middle: ${word[0]}`);
        }
      for (const r of shown) {
        if (r.width < 2 || r.height < 5) continue;
        const at = { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
        const own = { up: el, cs: getComputedStyle(el), ...((b) => ({ left: b.left + el.clientLeft, top: b.top + el.clientTop, right: b.left + el.clientLeft + el.clientWidth, bottom: b.top + el.clientTop + el.clientHeight }))(el.getBoundingClientRect()) };
        let whole = true, held = true;
        for (const { up, cs, left, top, right, bottom } of [own, ...cutters(el)]) {
          if (cs.display === "inline") continue;
          if (/auto|scroll/.test(cs.overflowY)) scrolls.add(up);
          if (/auto|scroll/.test(cs.overflowX + cs.overflowY) || at.right <= left + 1 || at.left >= right - 1 || at.bottom <= top + 2 || at.top >= bottom - 2) whole = false;
          // A row of parts draws no ellipsis, whatever its style says.
          const soft = (cs.textOverflow === "ellipsis" && !/flex|grid/.test(cs.display)) || /gradient/.test(cs.maskImage || cs.webkitMaskImage || "");
          const by = () => `${(up.getAttribute("class") || up.tagName).split(" ")[0]}: ${lines.currentNode.data.trim().slice(0, 30)}`;
          // Nor do they stand past the side of what cuts them, where nothing
          // tells of them: a bar 30px short of its parts showed no "24%".
          if (/auto|scroll/.test(cs.overflowX) || soft) held = false;
          if (held && cs.overflowX !== "visible" && right > left && (at.left >= right - 1 || at.right <= left + 1)) inside.add(`words out of sight at the side of ${by()}`);
          if (cs.overflowX !== "visible") {
            if (whole && !soft && (at.right > right + 1 || at.left < left - 1)) inside.add(`words cut inside a letter by ${by()}`);
            [at.left, at.right] = [Math.max(at.left, left), Math.min(at.right, right)];
          }
          if (cs.overflowY !== "visible") {
            if (whole && !soft && (at.bottom > bottom + 3 || at.top < top - 3)) inside.add(`a line cut through its middle by ${by()}`);
            [at.top, at.bottom] = [Math.max(at.top, top), Math.min(at.bottom, bottom)];
          }
        }
        drawn.push({ el, ...at, what: lines.currentNode.data.trim().slice(0, 24) });
      }
    }
    // Two things in one place can be read as neither, unless the upper one has a
    // ground that covers the lower: a count that lies in the end of a title.
    for (const el of document.querySelectorAll("svg")) {
      const r = el.getBoundingClientRect();
      if (!r.width || r.width > 24 || el.parentElement.closest("svg, .cm-editor") || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
      const at = { left: r.left + 2, right: r.right - 2, top: r.top + 2, bottom: r.bottom - 2 };
      for (const { cs, left, top, right, bottom } of cutters(el)) {
        if (cs.display === "inline") continue;
        if (cs.overflowX !== "visible") [at.left, at.right] = [Math.max(at.left, left), Math.min(at.right, right)];
        if (cs.overflowY !== "visible") [at.top, at.bottom] = [Math.max(at.top, top), Math.min(at.bottom, bottom)];
      }
      drawn.push({ el, ...at, what: `the icon ${[...el.classList].at(-1) ?? ""}` });
    }
    const covers = (el) => { const cs = getComputedStyle(el); return cs.backgroundImage !== "none" || +(cs.backgroundColor.match(/^rgba\(.*, ([\d.]+)\)$/)?.[1] ?? 1) > 0.5; };
    drawn.sort((a, b) => a.top - b.top);
    drawn.forEach((a, i) => {
      for (let j = i + 1; j < drawn.length && drawn[j].top < a.bottom - 5; j++) {
        const b = drawn[j];
        const [left, right, top, bottom] = [Math.max(a.left, b.left), Math.min(a.right, b.right), b.top, Math.min(a.bottom, b.bottom)];
        if (a.el === b.el || right - left < 3 || bottom - top < 5) continue;
        const here = document.elementsFromPoint((left + right) / 2, (top + bottom) / 2);
        const [upper, lower] = [here.indexOf(a.el), here.indexOf(b.el)].sort((x, y) => x - y);
        if (upper >= 0 && !here.slice(upper, lower).some(covers)) inside.add(`one thing drawn over another: ${a.what} and ${b.what}`);
      }
    });
    // A box of limited height in a page fades where it goes on, or has a ground
    // whose edge cuts it: its bar shows only under the pointer, and a list of
    // eight rows that held twelve looked whole.
    for (const el of scrolls) {
      const cs = getComputedStyle(el);
      if (cs.maxHeight === "none" || el.scrollTop + el.clientHeight > el.scrollHeight - 2 || covers(el) || /gradient/.test(cs.maskImage || cs.webkitMaskImage || "")) continue;
      if (el.matches(":focus-visible, :has(:focus-visible)") || el.closest("[role=dialog], [role=menu], [role=listbox], [data-radix-popper-content-wrapper], .ag-menu, .origin")) continue;
      inside.add(`a box that goes on and does not show it: ${(el.getAttribute("class") || el.tagName).split(" ")[0]} in ${(el.parentElement.getAttribute("class") || el.parentElement.tagName).split(" ")[0]}`);
    }
    issues.push(...inside);
    // An empty field says what fits in it, and a box one writes in is as tall as
    // what was written: in a window made narrower its last line was hidden.
    const pen = document.createElement("canvas").getContext("2d");
    for (const el of document.querySelectorAll("input[placeholder], textarea")) {
      if (!el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true }) || !el.clientWidth) continue;
      const cs = getComputedStyle(el);
      if (el.value) {
        if (el.tagName === "TEXTAREA" && el.scrollHeight > el.clientHeight + 2 && !(el.offsetHeight >= parseFloat(cs.maxHeight) - 1)) issues.push(`a box that hides what is written in it: ${el.value.slice(-30)}`);
        continue;
      }
      pen.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const room = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      const rows = el.tagName === "INPUT" ? 1 : Math.max(1, Math.floor((el.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) + 1) / parseFloat(cs.lineHeight)));
      const wide = pen.measureText(el.placeholder).width;
      if (wide > room * rows + 1) issues.push(`an empty field's words are ${Math.round(wide)}px wide in ${Math.round(room)}: ${el.placeholder.slice(0, 50)}`);
    }
    // A chevron points right at what is closed and down into what is open. In an
    // open group of steps every closed command's pointed down with the group's.
    for (const key of document.querySelectorAll("[aria-expanded]:not([aria-haspopup])")) {
      const chevron = key.querySelector(":scope > svg.lucide-chevron-right");
      if (!chevron?.getClientRects().length) continue;
      const turn = getComputedStyle(chevron);
      const down = Math.abs(new DOMMatrix(turn.transform === "none" ? "" : turn.transform).b) > 0.5 || turn.rotate.startsWith("90");
      if (down !== (key.getAttribute("aria-expanded") === "true"))
        issues.push(`a chevron that points ${down ? "down at what is closed" : "right at what is open"}: ${(key.getAttribute("aria-label") || key.textContent.trim()).slice(0, 30)}`);
    }
    // The look's roles hold on whatever a step shows (desktop/DESIGN.md). A
    // dialog, a picker and the editor's find panel were at other sizes for as
    // long as only pages were measured.
    const shown = (el) => el.getClientRects().length && el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true }) !== false;
    // The height a part is laid out at, whatever turns or scales it meanwhile.
    const high = (el) => Math.round(parseFloat(getComputedStyle(el).height) * 10) / 10;
    const says = (el) => (el.getAttribute("aria-label") || el.textContent.trim() || el.getAttribute("placeholder") || el.className.toString()).slice(0, 30);
    const off = (el, role) => shown(el) && Math.abs(high(el) - role) > 0.5;
    for (const el of document.querySelectorAll("[data-slot=button]")) if (off(el, 24)) issues.push(`a key ${high(el)}px high, not 24: ${says(el)}`);
    // A field that draws its own box. The line a picker or a find bar is
    // searched on draws none: it is the line of its head.
    const boxed = (el) => ((cs) => parseFloat(cs.borderTopWidth) > 0 || !/^(transparent|rgba\(0, 0, 0, 0\))$/.test(cs.backgroundColor))(getComputedStyle(el));
    for (const el of document.querySelectorAll("input:not([type=checkbox], [type=radio], [type=range], [type=file], [type=hidden]), select, [data-slot=select-trigger]"))
      if (boxed(el) && off(el, 28)) issues.push(`a field ${high(el)}px high, not 28: ${says(el)}`);
    for (const el of document.querySelectorAll("[data-slot=command-input-wrapper]")) if (off(el, 36)) issues.push(`the head of a picker ${high(el)}px high, not 36`);
    // What was measured and stands by itself is in mono. A number among the
    // words of a sentence stays in the page's type, and the board's two
    // display readouts, of 32px and more, keep the light face they were drawn in.
    // What a document's author wrote in a table is words, not a reading.
    const reading = /^[−+–-]?\d[\d.,]*\s?(ms|µs|ns|s|min|h|d|%|×|KB|kB|MB|GB|MiB|GiB|MB\/s|GB\/s|TB\/s)$/;
    for (const el of document.querySelectorAll("body *")) {
      if (el.children.length || !reading.test(el.textContent.trim()) || !shown(el) || el.closest(".article")) continue;
      if ([...el.parentElement.childNodes].some((n) => n.nodeType === 3 && /\p{L}/u.test(n.nodeValue))) continue;
      const type = getComputedStyle(el);
      if (parseFloat(type.fontSize) < 32 && !/mono/i.test(type.fontFamily.split(",")[0]))
        issues.push(`a reading not in mono: ${el.textContent.trim()} in ${(el.parentElement.getAttribute("class") || el.parentElement.tagName).split(" ")[0]}`);
    }
    // A conversation is read at one size wherever it stands. Beside a page and in
    // the Inbox an answer was smaller than the steps around it.
    for (const el of document.querySelectorAll(".tp-say-text, .tp-letter-text, .tp-group-what")) {
      const px = getComputedStyle(el).fontSize;
      if (shown(el) && px !== "14px") issues.push(`words of a conversation at ${px}: ${el.textContent.trim().slice(0, 40)}`);
    }
    // A place in the code that stands by itself is code. The name of a thing is
    // a name: a file in a tree or a tab, and a row or a dialog by its title.
    const place = /^(?:~\/|\/[\w.@+-]+\/)[\w.@+/-]+$|^(?:[\w.@+-]+\/)+[\w@+-]+\.[a-z]{1,5}(?::\d+(?:[–-]\d+)?)?$|^[\w.@+-]+\.[a-z]{1,5}:\d+(?:[–-]\d+)?$/;
    for (const el of document.querySelectorAll("body *")) {
      if (el.children.length || !place.test(el.textContent.trim()) || !shown(el) || el.closest("h1, h2, h3, .task-title, svg")) continue;
      if ([...el.parentElement.childNodes].some((n) => n.nodeType === 3 && /\p{L}/u.test(n.nodeValue))) continue;
      if (!/mono/i.test(getComputedStyle(el).fontFamily.split(",")[0])) issues.push(`a place in the code not in mono: ${el.textContent.trim().slice(0, 50)} in ${(el.parentElement.getAttribute("class") || el.parentElement.tagName).split(" ")[0]}`);
    }
    // A reading narrows its spaces by a length worked out at its own size. A
    // unit set smaller inside it inherits that length, and its words run together.
    for (const el of document.querySelectorAll("body *")) {
      if (![...el.childNodes].some((n) => n.nodeType === 3 && /\S\s+\S/.test(n.nodeValue)) || !shown(el)) continue;
      const type = getComputedStyle(el);
      // In the page's own face a space is a quarter of the size, and all of it
      // goes: "still says CODES" read "stillsays".
      const closer = -parseFloat(type.wordSpacing) / parseFloat(type.fontSize);
      if (closer > (/mono/i.test(type.fontFamily.split(",")[0]) ? 0.4 : 0.05)) issues.push(`words run together at ${type.fontSize}: ${says(el)}`);
    }
    // An icon is 16px before a row, 14 on a key or among words and 12 for a mark
    // that belongs to a word. What it stands before has a name: a thread's place
    // had none for a moment, and its icon stood alone beside a gap.
    for (const icon of document.querySelectorAll("svg.lucide")) {
      if (!shown(icon)) continue;
      const px = parseFloat(getComputedStyle(icon).width);
      if (![12, 14, 16].some((n) => Math.abs(px - n) < 0.1)) issues.push(`an icon of ${px}px: ${[...icon.classList].at(-1)} in ${(icon.parentElement.getAttribute("class") || icon.parentElement.tagName).split(" ")[0]}`);
      const name = icon.nextElementSibling;
      if (name?.tagName === "SPAN" && !name.childNodes.length && shown(name.parentElement) && !name.getBoundingClientRect().width && name.className)
        issues.push(`an icon whose name is empty: ${name.className.toString().split(" ")[0]}`);
    }
    // A key that offers the rest of something stands where some of it is out of
    // sight: told by the number of letters, it stood under words that were all there.
    for (const key of document.querySelectorAll("button"))
      if (/^(Show all( of it)?|Show more|Read the whole answer)$/.test(key.textContent.trim()) && shown(key)) {
        const about = [...(key.closest(".rp-told, .rp-ask, .tv-goal, .sub-asked, .tp-letter, .note, li, section") ?? key.parentElement).querySelectorAll("h1, p, div")];
        if (!about.some((b) => b.scrollHeight > b.clientHeight + 1 && /hidden|clip/.test(getComputedStyle(b).overflowY))) issues.push(`a key that opens nothing more: ${key.textContent.trim()}`);
      }
    // A dot stands between two things on one line. Where the second goes on to
    // the next line, it does not take the dot along.
    const words = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const inked = (node, at) => {
      const one = document.createRange();
      one.setStart(node, at);
      one.setEnd(node, at + 1);
      return one.getClientRects()[0];
    };
    for (let node = words.nextNode(); node; node = words.nextNode()) {
      const el = node.parentElement;
      if (!node.nodeValue.includes("·") || !shown(el) || el.closest("pre, code, svg, .cm-editor, .note-md, .tp-say-text") || (el.closest(".article") && !el.closest(".doc-health"))) continue;
      for (let at = node.nodeValue.indexOf("·"); at >= 0; at = node.nodeValue.indexOf("·", at + 1)) {
        const dot = inked(node, at);
        let was = node;
        let end = node.nodeValue.slice(0, at).trimEnd().length;
        // The letters behind an ellipsis have no place in WebKit: words cut
        // short are on their line all the same.
        while (was && !(end > 0 && inked(was, end - 1)?.width)) {
          if (end > 1 && was.parentElement.getClientRects().length) end -= 1;
          else {
            was = words.previousNode();
            end = was ? was.nodeValue.trimEnd().length : 0;
          }
        }
        words.currentNode = node;
        const before = was && inked(was, end - 1);
        if (dot?.width && before && dot.top > before.bottom - 2) issues.push(`a line that begins with its dot: ${node.nodeValue.slice(at, at + 40)}`);
      }
    }
    // Type has five sizes and three weights, and a corner is 6px for a box, 4
    // for a key and 1 to 3 for a mark. design-check.py holds the sheets to them;
    // a class of Tailwind's and what the browser sets by itself pass it by.
    const type = new Set();
    const all = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (all.nextNode()) {
      const el = all.currentNode.parentElement;
      if (!all.currentNode.data.trim() || el.closest("script, style, noscript, .sr-only") || !shown(el)) continue;
      const [size, weight] = [parseFloat(getComputedStyle(el).fontSize), +getComputedStyle(el).fontWeight];
      if (![13, 14, 16, 22, 28].includes(size)) type.add(`type of ${size}px, a size of its own: ${says(el)}`);
      if (![400, 500, 600].includes(weight)) type.add(`type at ${weight}, a weight of its own: ${says(el)}`);
    }
    for (const el of document.querySelectorAll("body *")) {
      const cs = getComputedStyle(el);
      const drawn = cs.backgroundColor !== "rgba(0, 0, 0, 0)" || parseFloat(cs.borderTopWidth) > 0 || cs.boxShadow !== "none";
      if (!drawn || el.closest("svg") || !shown(el)) continue;
      for (const corner of [cs.borderTopLeftRadius, cs.borderTopRightRadius, cs.borderBottomRightRadius, cs.borderBottomLeftRadius])
        if (!corner.includes("%") && parseFloat(corner) < 100 && ![0, 1, 2, 3, 4, 6].includes(parseFloat(corner))) type.add(`a corner of ${corner}, one of its own: ${says(el)}`);
    }
    issues.push(...type);
    // Words can be read: 4.5:1 or more against what they lie on, as the window
    // draws it. design-check.py holds the pairs of colours it knows of; a row
    // that takes the plate, a label on a bar of a chart and a diagram's table
    // make pairs that nobody listed. A line's number, the › between two names and
    // what is switched off are marks, at 3:1, and so is an icon.
    const dab = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const paints = new Map();
    const paint = (colour) => {
      if (!paints.has(colour)) {
        dab.clearRect(0, 0, 1, 1);
        dab.fillStyle = "rgba(0, 0, 0, 0)";
        dab.fillStyle = colour;
        dab.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = dab.getImageData(0, 0, 1, 1).data;
        paints.set(colour, [r, g, b, a / 255]);
      }
      return paints.get(colour);
    };
    const faded = (el) => {
      let by = 1;
      for (let up = el; up; up = up.parentElement) by *= +getComputedStyle(up).opacity;
      return by;
    };
    const laid = (top, alpha, under) => under.map((c, i) => top[i] * alpha + c * (1 - alpha));
    const light = (c) => c.map((v) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    // What lies under a point of a part, from the top down; null where something
    // with a ground of its own lies over it, or its ground is a picture. An open
    // menu takes the pointer from the whole page, so every part has it meanwhile.
    const hit = document.head.appendChild(document.createElement("style"));
    hit.textContent = "* { pointer-events: auto !important }";
    const beneath = (el, x, y) => {
      const here = document.elementsFromPoint(x, y);
      const from = here.indexOf(el);
      if (from < 0) return null;
      const layers = [];
      for (const [i, h] of here.entries()) {
        const cs = getComputedStyle(h);
        const shape = h instanceof SVGGeometryElement;
        if (h === el && el.ownerSVGElement) continue;
        if (!shape && cs.backgroundImage !== "none") return null;
        const [r, g, b, a] = paint(shape ? (cs.fill === "none" ? "transparent" : cs.fill) : cs.backgroundColor);
        const alpha = a * (shape ? +cs.fillOpacity : 1) * faded(h);
        if (alpha < 0.01) continue;
        if (i < from) return null;
        layers.push([[r, g, b], alpha]);
        if (alpha > 0.99) break;
      }
      return layers.reverse().reduce((under, [top, alpha]) => laid(top, alpha, under), [0, 0, 0]);
    };
    const clear = (el, colour, x, y, own = 1) => {
      const ground = beneath(el, x, y);
      if (!ground) return Infinity;
      const [r, g, b, a] = paint(colour);
      const [one, two] = [light(laid([r, g, b], a * own * faded(el), ground)), light(ground)].sort((m, n) => n - m);
      return (one + 0.05) / (two + 0.05);
    };
    const offKey = "button:disabled, :disabled, [aria-disabled=true], [data-disabled], [data-disabled=true]";
    // Not what is on its way in or out.
    const moves = (el) => { for (let up = el; up; up = up.parentElement) if (up.getAnimations().some((a) => a.playState === "running" && a.effect.getComputedTiming().iterations !== Infinity)) return true; return false; };
    const dim = new Set();
    const inks = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (inks.nextNode()) {
      const [node, el] = [inks.currentNode, inks.currentNode.parentElement];
      const text = node.data.trim();
      if (!text || el.closest("script, style, noscript, .sr-only") || !shown(el)) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const r = [...range.getClientRects()].find((b) => b.width > 2 && b.height > 5 && b.top > 0 && b.bottom < innerHeight && b.left >= 0 && b.right <= innerWidth);
      if (!r) continue;
      const cs = getComputedStyle(el);
      // Words with a line of the page's colour around them lie on that.
      if (el.ownerSVGElement && cs.paintOrder.startsWith("stroke") && cs.stroke !== "none") continue;
      const mark = /^[›·,:;/|…–—-]$/.test(text) || el.closest(".cm-gutters, .code-n, .diff-n, .uses-n, .dp-no, .ade-code-no, .vs-line > .vs-n") || el.closest(offKey);
      const ratio = clear(el, el.ownerSVGElement ? cs.fill : cs.color, r.left + Math.min(r.width / 2, 6), (r.top + r.bottom) / 2);
      if (ratio < (mark ? 3 : 4.5) - 0.005 && !moves(el)) dim.add(`words at ${ratio.toFixed(2)}:1: ${text.slice(0, 30)} in ${(el.getAttribute("class") || el.parentElement.getAttribute("class") || el.tagName).split(" ")[0]}`);
    }
    // What is written in a field, or what an empty one says, is no text of the page's.
    for (const el of document.querySelectorAll("input, textarea")) {
      const text = el.value || el.placeholder;
      const r = el.getBoundingClientRect();
      if (!text || !shown(el) || !r.width || r.top < 0 || r.bottom > innerHeight || /^(checkbox|radio|range|file|color)$/.test(el.type)) continue;
      const cs = getComputedStyle(el);
      const line = el.tagName === "INPUT" ? r.height / 2 : el.clientTop + parseFloat(cs.paddingTop) + parseFloat(cs.fontSize) * 0.7;
      const ratio = clear(el, el.value ? cs.color : getComputedStyle(el, "::placeholder").color, r.left + el.clientLeft + parseFloat(cs.paddingLeft) + 4, r.top + line);
      if (ratio < (el.closest(offKey) ? 3 : 4.5) - 0.005 && !moves(el)) dim.add(`words at ${ratio.toFixed(2)}:1: ${text.slice(0, 30)} in a field`);
    }
    for (const icon of document.querySelectorAll("svg.lucide")) {
      const r = icon.getBoundingClientRect();
      if (!shown(icon) || !r.width || r.top < 0 || r.bottom > innerHeight || r.left < 0 || r.right > innerWidth || icon.closest(offKey)) continue;
      const { color, opacity } = getComputedStyle(icon);
      const ratio = clear(icon.parentElement, color, (r.left + r.right) / 2, (r.top + r.bottom) / 2, +opacity);
      if (ratio < 2.995 && !moves(icon)) dim.add(`an icon at ${ratio.toFixed(2)}:1: ${[...icon.classList].at(-1)} in ${(icon.parentElement.getAttribute("class") || icon.parentElement.tagName).split(" ")[0]}`);
    }
    hit.remove();
    issues.push(...dim);
    // One edge (desktop/DESIGN.md): the lines of a page begin 48px into its
    // column, with a word, a field or an icon, and the 24px before them hold a
    // mark and no words. So the first line of a page begins on the edge, and so
    // does any line that begins near it. The pages that no step opened stood at
    // 64 and at 72 for as long as this was measured by hand, a place at a time.
    const column = ".window-main, .agent-panel";
    const elsewhere = [
      ".toolbar, .file-tabs, .find-bar, .fe-strip, .tv-tabs, .web-bar, .ag-head", // a bar: its icon is at 16 and its words after that
      "pre, table, .cm-editor, .code-rows, .uses, .diff, svg", // code after its line numbers, and what is drawn
      "[role=dialog], [role=menu], [role=listbox], [role=tooltip], .ag-menu, .rp-tip, .fe-ask, .select-bar", // what floats over the page
      "[data-slot=button], .seg, .ag-chip", // a key or a chip: its plate stands on the edge, not its words
      ".pic", // a picture: it stands on the edge, and the key that takes it off lies on it
      ".welcome", // centred: no page has begun
      ".sr-only",
    ].join(", ");
    for (const main of document.querySelectorAll(column)) {
      const from = main.getBoundingClientRect().left;
      const words = [];
      const on = (x) => x > 47 && x < 50;
      // A box that is drawn on the edge keeps what it holds at an inset of its
      // own. The icon of a field lies on the field, beside it in the page.
      const drawn = (at) => {
        const cs = getComputedStyle(at);
        const box = (parseFloat(cs.borderLeftWidth) > 0 && cs.borderLeftColor !== "rgba(0, 0, 0, 0)") || cs.backgroundColor !== "rgba(0, 0, 0, 0)";
        return box && on(at.getBoundingClientRect().left - from);
      };
      const boxed = (el) => {
        for (let up = el; up && up !== main; up = up.parentElement) if (drawn(up)) return true;
        const field = el.parentElement?.querySelector(":scope > input");
        return !!field && drawn(field);
      };
      const walk = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) {
        const [node, el] = [walk.currentNode, walk.currentNode.parentElement];
        const text = node.data.trim();
        if (!text || el.closest(column) !== main || el.closest(elsewhere) || !shown(el)) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const r of range.getClientRects()) {
          const [x, end] = [r.left - from, r.right - from];
          if (r.width <= 1 || r.bottom <= 0 || r.top >= innerHeight) continue;
          if (text.length === 1 && x >= 23 && end <= 41) continue; // a letter in the box of a mark
          words.push({ el, text: text.slice(0, 30), x, top: r.top, bottom: r.bottom });
        }
      }
      for (const el of main.querySelectorAll("textarea, input, svg")) {
        const r = el.getBoundingClientRect();
        if (el.closest(column) !== main || el.parentElement.closest(elsewhere) || !shown(el) || r.width <= 1 || r.bottom <= 0 || r.top >= innerHeight) continue;
        const cs = getComputedStyle(el);
        const icon = el.tagName === "svg";
        // Its own width about its middle: a mark that turns takes more room than that as it goes.
        const [wide, middle] = [parseFloat(cs.width), (r.left + r.right) / 2 - from];
        if (icon && (wide > 20 || (middle - wide / 2 >= 23 && middle + wide / 2 <= 41))) continue; // a drawing, or a mark in its box
        const x = icon ? middle - wide / 2 : r.left - from + parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft);
        words.push({ el, text: icon ? "an icon" : "a field", x, top: r.top, bottom: r.bottom });
      }
      const where = (w) => `${w.text} in ${(w.el.parentElement.getAttribute("class") || w.el.parentElement.tagName).split(" ")[0]}`;
      // Two words stand on one line when each has its middle beside the other.
      const beside = (a, b) => Math.abs(a.top + a.bottom - b.top - b.bottom) < Math.max(a.bottom - a.top, b.bottom - b.top);
      const near = new Set();
      for (const w of words) {
        if (w.x > 60 || on(w.x)) continue;
        // A number set to the right of its column ends on a line, as a figure does,
        // and the name of a chart's column stands in the middle of it.
        if (/right|end|center/.test(getComputedStyle(w.el).textAlign) || words.some((b) => b.x < w.x - 1 && beside(w, b)) || boxed(w.el)) continue;
        near.add(`words at ${Math.round(w.x)}px, not on the page's edge at 48: ${where(w)}`);
      }
      issues.push(...near);
      // What is scrolled away was the first line, not what shows now.
      const top = words.reduce((a, b) => (b.top < a.top ? b : a), words[0]);
      if (!top) continue;
      let scrolled = false;
      for (const { el } of words) for (let up = el; up && up !== main && !scrolled; up = up.parentElement) scrolled = up.scrollTop > 0;
      const first = words.filter((w) => beside(w, top)).reduce((a, b) => (b.x < a.x ? b : a));
      if (!scrolled && !on(first.x) && !boxed(first.el)) issues.push(`a page whose first line begins at ${Math.round(first.x)}px, not 48: ${where(first)}`);
    }
    // What a row holds ends where the row does: its words and its icons, as far
    // as they show. An age stood 28px past the rows it was in.
    for (const row of document.querySelectorAll("button, a, summary, [role=button], [role=option], [class*=row]")) {
      const cs = getComputedStyle(row);
      if (cs.overflowX !== "visible" || cs.display.startsWith("inline") || row.scrollWidth <= row.clientWidth + 1 || !shown(row) || row.closest("svg, pre, .cm-editor")) continue;
      const end = row.getBoundingClientRect().right;
      const parts = document.createTreeWalker(row, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, (n) => (n.nodeType === 3 ? (n.data.trim() ? 1 : 3) : n.localName === "svg" ? 1 : n.closest("svg") ? 2 : 3));
      while (parts.nextNode()) {
        const part = parts.currentNode, holder = part.nodeType === 3 ? part.parentElement : part;
        if (!shown(holder)) continue;
        const range = document.createRange();
        range.selectNode(part);
        let right = range.getBoundingClientRect().right;
        for (let up = holder; up !== row; up = up.parentElement) if (getComputedStyle(up).overflowX !== "visible") right = Math.min(right, up.getBoundingClientRect().right);
        if (right <= end + 1) continue;
        issues.push(`a row whose parts end ${Math.round(right - end)}px past it: ${says(row)}`);
        break;
      }
    }
    // A drawing cuts what passes its edge: a label of a chart ends inside it.
    for (const el of document.querySelectorAll("svg text")) {
      const art = el.ownerSVGElement;
      if (!shown(el) || !el.textContent.trim() || getComputedStyle(art).overflow === "visible") continue;
      const [word, frame] = [el.getBoundingClientRect(), art.getBoundingClientRect()];
      if (word.right > frame.right + 0.5 || word.left < frame.left - 0.5) issues.push(`a label cut at the edge of its drawing: ${el.textContent.trim().slice(0, 30)}`);
    }
    // The browser draws no mark of ours: a choice and a part that folds carry
    // the app's chevron. (WebKit draws a summary's triangle another way, which
    // this does not see; the sheets hide both.)
    for (const el of document.querySelectorAll("summary, select")) {
      if (!shown(el)) continue;
      const cs = getComputedStyle(el);
      if (el.tagName === "SUMMARY" && cs.display === "list-item" && cs.listStyleType !== "none") issues.push(`the browser's triangle: ${says(el)}`);
      if (el.tagName === "SELECT" && !el.multiple && cs.appearance !== "none" && cs.webkitAppearance !== "none") issues.push(`the browser's arrow on a choice: ${says(el)}`);
    }
    return issues;
  });
  return report.map((r) => `${label}: ${r}`);
}

/** What can be pressed answers the pointer (desktop/DESIGN.md): a rule of the
 *  sheets changes it, or the row it stands in, while the pointer is on it. The
 *  sheets are asked, and no pointer is moved: that would open the tooltips and
 *  cards of the page. Each kind of part is told once in a run. */
const asked = new Set();
async function unanswered(page, label) {
  const found = await page.evaluate((asked) => {
    // Every selector with the pointer in it, which is an attribute here.
    const pointed = (window.__pointed ??= (() => {
      const all = [];
      // One selector of a list at a time: a part that is lit already, by
      // another selector of the same rule, is asked about its own.
      const each = (list) => {
        const out = [""];
        let depth = 0;
        for (const c of list) {
          depth += "([".includes(c) ? 1 : ")]".includes(c) ? -1 : 0;
          if (c === "," && !depth) out.push("");
          else out[out.length - 1] += c;
        }
        return out;
      };
      const walk = (rules, parent) => {
        for (const rule of rules) {
          const own = rule.selectorText && (parent ? rule.selectorText.replace(/&/g, `:is(${parent})`) : rule.selectorText);
          const seen = [...(rule.style ?? [])].some((p) => /color|background|opacity|decoration|border|shadow|visibility|fill|stroke/.test(p));
          if (rule.cssRules?.length) walk(rule.cssRules, own || parent);
          // Tailwind nests the pointer: the declarations stand in a rule of their own.
          if (own?.includes(":hover") && (seen || rule.cssRules?.length))
            for (const one of each(own)) if (one.includes(":hover")) all.push(one.replace(/:hover/g, "[data-check-pointer]").replace(/::?(before|after)\b/g, ""));
        }
      };
      for (const sheet of document.styleSheets) walk(sheet.cssRules, "");
      return all.filter((s) => { try { return document.body.matches(s) || true; } catch { return false; } });
    })());
    const found = [];
    for (const el of document.querySelectorAll("button, a[href], summary, [role=tab], [role=button], label:has(input[type=checkbox], input[type=radio])")) {
      const kind = `${el.tagName.toLowerCase()}.${[...el.classList].filter((c) => !/[:[]/.test(c)).slice(0, 3).join(".")}`;
      if (asked.includes(kind) || found.some(([k]) => k === kind)) continue;
      // A switch and a box to tick stand as the Mac's own do; the rows of a menu
      // are lit by the keys as well; what is chosen may stay as it is.
      if (el.disabled || el.matches("[aria-disabled=true], [role=switch], [role=checkbox], [role^=menuitem], [role=option], [aria-hidden=true]")) continue;
      if (el.matches("[aria-pressed=true], [aria-selected=true], [aria-current], [data-state=active], [data-state=open]")) continue;
      if (!el.getClientRects().length || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true }) || getComputedStyle(el).pointerEvents === "none") continue;
      const under = [el, el.parentElement, el.parentElement?.parentElement].filter(Boolean);
      const parts = [...under, ...el.querySelectorAll("*")];
      const met = () => pointed.map((s) => parts.map((p) => p.matches(s)).join());
      const before = met();
      for (const at of under) at.setAttribute("data-check-pointer", "");
      const after = met();
      for (const at of under) at.removeAttribute("data-check-pointer");
      const says = (el.getAttribute("aria-label") || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
      found.push([kind, before.some((m, i) => m !== after[i]) ? "" : says || kind]);
    }
    return found;
  }, [...asked]);
  for (const [kind] of found) asked.add(kind);
  return found.filter(([, says]) => says).map(([kind, says]) => `${label}: nothing answers the pointer on ${kind}: ${says}`);
}

/** Where the keyboard is, a ring says so (desktop/DESIGN.md): every part that
 *  takes the focus has one, whole, and clear of its words. Only a person who
 *  goes through a page with Tab sees that a row's ring is cut by what scrolls
 *  it, so a step with `rings` gives each part of its page the focus in turn. */
async function rings(page, label) {
  await page.evaluate(() => {
    window.__from = document.activeElement;
    window.__chosen = [...document.querySelectorAll("[role=tab][aria-selected=true]")];
  });
  // The ring is for who uses the keys: a key that does nothing, then the focus.
  await page.keyboard.press("Pause");
  const report = await page.evaluate(() => {
    const issues = new Set();
    // A ring that comes with a movement has no width yet when it is read.
    const still = document.head.appendChild(document.createElement("style"));
    still.textContent = "*, *::before, *::after { transition: none !important }";
    const named = (el) => `${el.getAttribute("aria-label") || el.textContent.trim().replace(/\s+/g, " ") || el.className}`.slice(0, 40);
    // A field shows where it is typed in, and the edge of a pane its own line.
    const typed = "input, textarea, select, [contenteditable], [role=separator], .sidebar-resizer";
    // With a dialog open the keys go round in it, not through the page below.
    const over = [...document.querySelectorAll("[role=dialog]")].at(-1) ?? document;
    for (const el of over.querySelectorAll("button, a[href], summary, [role=tab], [tabindex]:not([tabindex='-1'])")) {
      const at = el.getBoundingClientRect();
      if (el.disabled || el.matches(typed) || !at.width || at.top < 0 || at.bottom > innerHeight || !el.checkVisibility?.({ visibilityProperty: true })) continue;
      // As if Tab had come here. On a Mac a click on a button gives the focus to
      // the part around it, and WebKit 26.0 then goes on taking a focus set by
      // script for the pointer's, whatever is typed in between.
      // One that has the focus already does not take it anew.
      if (document.activeElement === el) el.blur();
      el.focus({ preventScroll: true, focusVisible: true });
      if (document.activeElement !== el) continue;
      const cs = getComputedStyle(el);
      const [wide, out] = [parseFloat(cs.outlineWidth), parseFloat(cs.outlineOffset)];
      if (cs.outlineStyle === "none" || !wide) {
        issues.add(`no ring where the keyboard is: ${named(el)}`);
        continue;
      }
      // Inside its part a ring runs beside the words, not over them.
      const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      while (out < 0 && walk.nextNode()) {
        if (!walk.currentNode.data.trim() || !walk.currentNode.parentElement.checkVisibility?.()) continue;
        range.selectNodeContents(walk.currentNode);
        // Words cut at the end of their own box go no further than it.
        const held = walk.currentNode.parentElement;
        const end = getComputedStyle(held).overflowX === "visible" ? Infinity : held.getBoundingClientRect().right;
        for (const r of range.getClientRects())
          if (r.width > 1 && r.right > at.left && r.left < at.right && (r.left - at.left < 1.5 - out || (at.right - Math.min(r.right, end) < 1.5 - out && at.right - Math.min(r.right, end) > -0.5))) issues.add(`a ring over its words: ${named(el)}`);
      }
      // What scrolls or cuts what it holds cuts the ring as well. A part placed
      // by itself is cut only by what holds its place, and above that.
      const grow = wide + out;
      let free = /absolute|fixed/.test(cs.position);
      // What scrolls on can bring it away from that edge, and from the same
      // edge of all that is around.
      let [above, below] = [false, false];
      for (let up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
        const ps = getComputedStyle(up);
        if (free && ps.position === "static" && ps.transform === "none") continue;
        const r = up.getBoundingClientRect();
        const box = { left: r.left + up.clientLeft, top: r.top + up.clientTop, right: r.left + up.clientLeft + up.clientWidth, bottom: r.top + up.clientTop + up.clientHeight };
        const cut = [];
        // Scrolled half out of sight, it is not cut by its place.
        if (ps.overflowX !== "visible" && at.left >= box.left - 0.5 && at.right <= box.right + 0.5) {
          if (at.left - grow < box.left - 0.5) cut.push("left");
          if (at.right + grow > box.right + 0.5) cut.push("right");
        }
        if (ps.overflowY !== "visible" && at.top >= box.top - 0.5 && at.bottom <= box.bottom + 0.5) {
          above ||= up.scrollTop > 0;
          below ||= up.scrollTop + up.clientHeight < up.scrollHeight - 1;
          if (at.top - grow < box.top - 0.5 && !above) cut.push("top");
          if (at.bottom + grow > box.bottom + 0.5 && !below) cut.push("bottom");
        }
        if (cut.length) issues.add(`a ring cut at its ${cut.join(" and ")} by ${(up.getAttribute("class") || up.tagName).split(" ")[0]}: ${named(el)}`);
        free = ps.position === "absolute";
        if (ps.position === "fixed") break;
      }
    }
    still.remove();
    return [...issues];
  });
  // The focus alone chooses a tab. Those chosen before are chosen again, once
  // the page has taken in the last one.
  await page.evaluate(() => {
    for (const tab of window.__chosen) tab.focus({ preventScroll: true });
    window.__from?.focus?.({ preventScroll: true });
    if (window.__from === document.body) document.activeElement?.blur?.();
  });
  return report.map((r) => `${label}: ${r}`);
}

/** The same step in another window size, and back: what scrolls stands where it
 *  stood. The pages were looked at in the smallest window one by one, where a
 *  dialog hid its own key and a page beside a conversation had 85px for words. */
async function again(page, label, size, was, picture) {
  const kept = await page.evaluateHandle(() =>
    [...document.querySelectorAll("body *")]
      .filter((e) => e.scrollHeight > e.clientHeight + 1 || e.scrollWidth > e.clientWidth + 1)
      // One that stood at its end goes back to its end: a thread at work has
      // grown meanwhile, and the place from before is no longer there. One that
      // stood a little over it goes back there: sent on to its end, the thread
      // beside a file was at its end as well when the file was closed.
      .map((e) => [e, e.scrollTop > 0 && e.scrollHeight - e.scrollTop - e.clientHeight < 1 ? Infinity : e.scrollTop, e.scrollLeft]),
  );
  // What one writes in stays in sight: the box at the end of a conversation went
  // out of the window with the words that were being typed.
  const writes = await page.evaluateHandle(() => {
    window.__inSight = (el) => {
      const r = el.getBoundingClientRect();
      return [r.top + 2, r.bottom - 2].every((y) => el.contains(document.elementFromPoint((r.left + r.right) / 2, y)));
    };
    const el = document.activeElement;
    return el?.matches("input, textarea") && window.__inSight(el) ? el : null;
  });
  await page.setViewportSize(size);
  await page.waitForTimeout(260);
  tell(...(await audit(page, label)));
  const gone = await writes.evaluate((el) => (el?.isConnected && document.activeElement === el && !window.__inSight(el) ? el.value || el.placeholder : ""));
  if (gone) tell(`${label}: the box one writes in went out of sight: ${gone.slice(0, 40)}`);
  await writes.dispose();
  await page.screenshot({ path: picture });
  await page.setViewportSize(was);
  await page.waitForTimeout(160);
  await kept.evaluate((all) => all.forEach(([el, top, left]) => ((el.scrollTop = top === Infinity ? el.scrollHeight : top), (el.scrollLeft = left))));
  await kept.dispose();
}

// Each is said as it is found: a step that gets stuck ends the run, and what the
// steps before it showed would go with it.
let found = 0;
const tell = (...problems) => {
  for (const problem of problems) console.log(problem);
  found += problems.length;
};
for (const name of engines) {
  const engine = { chromium, webkit }[name];
  const browser = await engine.launch();
  for (const scheme of schemes) {
    // SCALE=2 for screenshots a person will look at.
    const context = await browser.newContext({ viewport, colorScheme: scheme, deviceScaleFactor: Number(process.env.SCALE || 1) });
    await context.addInitScript(`window.__MOCK_REPOS__ = ${JSON.stringify(repos)}; window.__MOCK_PICK__ = "/Users/me/code/new-repo";`);
    // MOCK_EXTRA: a script that sets more mock data (checkouts, changes, hosts).
    if (process.env.MOCK_EXTRA) await context.addInitScript(readFileSync(process.env.MOCK_EXTRA, "utf8"));
    await context.addInitScript(mock);
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => !/access control checks/.test(e.message) && errors.push(e.message));
    // WebKit reports fetches cut off by a reload as access-control errors.
    // "Failed to load resource" alone does not say which: its address does.
    page.on("console", (m) => m.type() === "error" && !/access control checks/.test(m.text()) && errors.push(`${m.text()} ${/Failed to load/.test(m.text()) ? m.location().url.replace(/^https?:\/\/[^/]*/, "") : ""}`.trim()));
    await page.goto(base);
    for (const step of steps || []) {
      const label = `${name} ${scheme} ${step.name}`;
      if (step.local) await page.evaluate((v) => localStorage.setItem("codenib.last-view", JSON.stringify(v)), step.local);
      // beside: whether the agent's panel stands open beside the page. Left out,
      // it is as the step before left it.
      if (step.beside !== undefined) await page.evaluate((v) => localStorage.setItem("codenib.agent-open", JSON.stringify(v)), step.beside);
      // kept: what else the window finds kept as it opens, words as they are and
      // the rest as JSON; null takes it out.
      if (step.kept)
        await page.evaluate((v) => {
          for (const [key, value] of Object.entries(v)) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, typeof value === "string" ? value : JSON.stringify(value));
        }, step.kept);
      // answers: what a page is told in the service's place (bridge-mock.js). A
      // page seen before is drawn from its copy, so the copies go as well.
      if (step.answers)
        await page.evaluate((v) => {
          Object.keys(localStorage).filter((k) => k.startsWith("codenib.page")).forEach((k) => localStorage.removeItem(k));
          localStorage.setItem("codenib.mock-answers", JSON.stringify(v));
        }, step.answers);
      if (step.reload) await page.reload();
      if (step.hover) await page.locator(step.hover).first().hover();
      if (step.click) await page.locator(step.click).first().click();
      // carry: the first, taken to a place on the second and not let go until
      // release. What the page shows meanwhile is this step's picture.
      if (step.carry) {
        await page.locator(step.carry[0]).first().hover();
        await page.mouse.down();
        await page.locator(step.carry[1]).first().hover({ position: step.carry[2], force: true });
        const box = await page.locator(step.carry[1]).first().boundingBox();
        await page.mouse.move(box.x + step.carry[2].x, box.y + step.carry[2].y, { steps: 4 });
      }
      if (step.release) await page.mouse.up();
      // drag: an edge, pulled sideways by so many pixels.
      if (step.drag) {
        const box = await page.locator(step.drag[0]).first().boundingBox();
        const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
        await page.mouse.move(x, y);
        await page.mouse.down();
        // window.__drag: at each move, where the edge is and the conversation's
        // words begin and end, so a step can expect them to follow it.
        const seen = [];
        for (let i = 1; i <= 6; i++) {
          await page.mouse.move(x + (step.drag[1] * i) / 6, y);
          if (i === 6) await page.waitForTimeout(200);
          seen.push(await page.evaluate(`((q) => {
            const e = document.querySelector(${JSON.stringify(step.drag[0])})?.getBoundingClientRect() ?? { left: 0, width: 0 };
            const l = q && q.getBoundingClientRect(), c = q && getComputedStyle(q);
            // Only the edge in hand is lit.
            const lit = [...document.querySelectorAll("[role=separator]")].filter((x) => +getComputedStyle(x, "::after").opacity > 0.9).length;
            return { lit, edge: e.left + e.width / 2, start: l && l.left + parseFloat(c.paddingLeft), end: l && l.right, words: l && l.width - parseFloat(c.paddingLeft) - parseFloat(c.paddingRight) };
          })(document.querySelector(".tp-events.tv-events"))`));
        }
        if (seen.some((s) => s.lit > 1)) tell(`${label}: another edge lights up with ${step.drag[0]}`);
        await page.evaluate(`window.__drag = ${JSON.stringify(seen)}`);
        // back: and out again in the same move.
        if (step.back) await page.mouse.move(x, y, { steps: 4 });
        await page.mouse.up();
      }
      // hold: pressed on the first, let go once the script has moved the page.
      if (step.hold) {
        const box = await page.locator(step.hold[0]).first().boundingBox();
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        await page.mouse.down();
        await page.evaluate(step.hold[1]);
        await page.waitForTimeout(120);
        await page.mouse.up();
      }
      if (step.rightclick) await page.locator(step.rightclick).first().click({ button: "right" });
      // run: a script to run in the page first, e.g. to select some text.
      if (step.run) await page.evaluate(step.run);
      if (step.type) await page.keyboard.type(step.type);
      if (step.press) await page.keyboard.press(step.press);
      if (step.wait) {
        try {
          await page.locator(step.wait).first().waitFor({ timeout: step.timeout || 30000 });
        } catch (e) {
          // What was there instead says more than the wait does.
          await page.screenshot({ path: `${out}/${name}-${scheme}-${step.name}-stuck.png` });
          console.log(`${label}: stuck`, errors.join("\n"));
          // In CI the picture is a download away: say the most of it here.
          console.log(JSON.stringify(await page.evaluate(standing), null, 1));
          throw e;
        }
      }
      await page.waitForTimeout(step.settle ?? 500);
      // expect: a script that must be true in the page, e.g. about the mock's
      // state. A slow machine may still be closing what the step closed, so it
      // gets a few seconds; what never comes true is a problem.
      if (step.expect) {
        const until = Date.now() + 5000;
        // What cannot be read, as a part that is not there, is not met: the
        // run goes on, and the steps after it are still taken.
        let why = "";
        const look = () =>
          page.evaluate(step.expect).then(
            (met) => ((why = ""), met),
            (e) => ((why = ` (${e.message.split("\n")[0]})`), false),
          );
        let met = await look();
        while (!met && Date.now() < until) {
          await page.waitForTimeout(100);
          met = await look();
        }
        if (!met) tell(`${label}: expected ${step.expect}${why} (read ${await page.evaluate("JSON.stringify([window.__read, window.__now])")})${await unmet(page, step.expect)}`);
      }
      // allowErrors: this step breaks something on purpose.
      if (step.allowErrors) errors.length = 0;
      tell(...(await audit(page, label)));
      tell(...(await unanswered(page, label)));
      await page.screenshot({ path: `${out}/${name}-${scheme}-${step.name}.png` });
      // What the pointer opened goes when the page moves under it.
      if (also && !step.hover && !step.drag && !step.hold) await again(page, `${label} at ${process.env.ALSO}`, also, viewport, `${out}/${name}-${scheme}-${step.name}-${also.width}.png`);
      if (step.rings) tell(...(await rings(page, label)));
    }
    tell(...errors.map((e) => `${name} ${scheme}: page error ${e}`));
    await context.close();
  }
  await browser.close();
}
console.log(found ? `${found} to look at` : "all checks passed");
process.exitCode = found ? 1 : 0;
