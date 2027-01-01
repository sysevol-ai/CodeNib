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
/** The parts of an expectation that `&&` joins at its top level. One step
 *  holds a dozen rules in one expectation, and in CI the picture is a
 *  download away: a step that fails names the parts that were not met. */
const parts = (script) => {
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
    else if (c === "&" && script[i + 1] === "&" && depth === 0) {
      found.push(script.slice(from, i));
      from = i + 2;
      i++;
    }
    if (script[i]?.trim()) before = script[i];
  }
  return [...found, script.slice(from)].map((part) => part.trim()).filter(Boolean);
};
/** Which parts of a failed expectation are false. A part that cannot be read
 *  alone, as one that an earlier part guards, is left out. */
const unmet = async (page, script) => {
  const all = parts(script);
  const no = [];
  if (all.length > 1) for (const part of all) if (!(await page.evaluate(part).catch(() => true))) no.push(part);
  return no.map((part) => `\n    not met: ${part}`).join("");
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
// STEPS_FILE for a long list: Linux takes no more than 128 KB in one variable.
const steps = JSON.parse(process.env.STEPS_FILE ? readFileSync(process.env.STEPS_FILE, "utf8") : process.env.STEPS || "null");

async function audit(page, label) {
  const report = await page.evaluate(() => {
    const issues = [];
    if (document.documentElement.scrollWidth > innerWidth + 1) issues.push("sideways scroll");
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
      if (el.scrollLeft && getComputedStyle(el).overflowX === "hidden") issues.push(`moved sideways by ${el.scrollLeft}: ${el.className}`);
      if (room > 1 && el.matches(".tv-head, .toolbar, .sub-head")) issues.push(`${el.className} too wide by ${room}: ${[...el.children].map((c) => `${c.className.toString().slice(0, 24)} ${c.offsetWidth}`).join(", ")}`);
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
    // What floats over the page keeps clear of the window's edge. The branch
    // picker lay flush against it: its corner was cut off by the window's own.
    for (const el of document.querySelectorAll("[data-radix-popper-content-wrapper] > *, .ag-menu, .nav-card, .select-bar, .fe-ask")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !el.checkVisibility?.({ visibilityProperty: true, opacityProperty: true })) continue;
      const gap = Math.min(r.left, r.top, innerWidth - r.right, innerHeight - r.bottom);
      if (gap < 7.5) issues.push(`a floating box ${Math.round(gap)}px from the window's edge, not 8: ${el.className.toString().split(" ")[0] || el.dataset.slot}`);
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
    // A reading narrows its spaces by a length worked out at its own size. A
    // unit set smaller inside it inherits that length, and its words run together.
    for (const el of document.querySelectorAll("body *")) {
      if (![...el.childNodes].some((n) => n.nodeType === 3 && /\S\s+\S/.test(n.nodeValue)) || !shown(el)) continue;
      const type = getComputedStyle(el);
      if (parseFloat(type.wordSpacing) < -0.4 * parseFloat(type.fontSize)) issues.push(`words run together at ${type.fontSize}: ${says(el)}`);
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
        if (w.x < 20 || w.x > 60 || on(w.x)) continue;
        // A number set to the right of its column ends on a line, as a figure does.
        if (/right|end/.test(getComputedStyle(w.el).textAlign) || words.some((b) => b.x < w.x - 1 && beside(w, b)) || boxed(w.el)) continue;
        near.add(`words at ${Math.round(w.x)}px, not on the page's edge at 48: ${where(w)}`);
      }
      issues.push(...near);
      // What is scrolled away was the first line, not what shows now.
      const top = words.reduce((a, b) => (b.top < a.top ? b : a), words[0]);
      if (!top) continue;
      let scrolled = false;
      for (let up = top.el; up && up !== main; up = up.parentElement) scrolled ||= up.scrollTop > 0;
      const first = words.filter((w) => beside(w, top)).reduce((a, b) => (b.x < a.x ? b : a));
      if (!scrolled && !on(first.x) && !boxed(first.el)) issues.push(`a page whose first line begins at ${Math.round(first.x)}px, not 48: ${where(first)}`);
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
            for (const one of each(own)) if (one.includes(":hover")) all.push(one.replace(/:hover/g, "[data-under]").replace(/::?(before|after)\b/g, ""));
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
      for (const at of under) at.setAttribute("data-under", "");
      const after = met();
      for (const at of under) at.removeAttribute("data-under");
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
    const named = (el) => `${el.getAttribute("aria-label") || el.textContent.trim().replace(/\s+/g, " ") || el.className}`.slice(0, 40);
    // A field shows where it is typed in, and the edge of a pane its own line.
    const typed = "input, textarea, select, [contenteditable], [role=separator], .sidebar-resizer";
    // With a dialog open the keys go round in it, not through the page below.
    const over = [...document.querySelectorAll("[role=dialog]")].at(-1) ?? document;
    for (const el of over.querySelectorAll("button, a[href], summary, [role=tab], [tabindex]:not([tabindex='-1'])")) {
      const at = el.getBoundingClientRect();
      if (el.disabled || el.matches(typed) || !at.width || at.top < 0 || at.bottom > innerHeight || !el.checkVisibility?.({ visibilityProperty: true })) continue;
      el.focus({ preventScroll: true });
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
          if (at.top - grow < box.top - 0.5 && !up.scrollTop) cut.push("top");
          if (at.bottom + grow > box.bottom + 0.5 && up.scrollTop + up.clientHeight >= up.scrollHeight - 1) cut.push("bottom");
        }
        if (cut.length) issues.add(`a ring cut at its ${cut.join(" and ")} by ${(up.getAttribute("class") || up.tagName).split(" ")[0]}: ${named(el)}`);
        free = ps.position === "absolute";
        if (ps.position === "fixed") break;
      }
    }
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
    // VIEWPORT=1000x650 checks a smaller window.
    const [vw, vh] = (process.env.VIEWPORT || "1320x860").split("x").map(Number);
    // SCALE=2 for screenshots a person will look at.
    const context = await browser.newContext({ viewport: { width: vw, height: vh }, colorScheme: scheme, deviceScaleFactor: Number(process.env.SCALE || 1) });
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
      if (step.rings) tell(...(await rings(page, label)));
    }
    tell(...errors.map((e) => `${name} ${scheme}: page error ${e}`));
    await context.close();
  }
  await browser.close();
}
console.log(found ? `${found} to look at` : "all checks passed");
process.exitCode = found ? 1 : 0;
