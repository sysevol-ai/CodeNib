// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The figures of the always-on agent post, drawn in the page from the
// recorded replays. The data comes from scripts/build_agent_memory_post_data.py;
// the page's own numbers are checked against it by
// test/test_agent_memory_post_data.py.
(() => {
const SOURCE = "/assets/blogs/what-memory-buys-an-always-on-agent.json";
let DATA = null;
const { el, txt, fmt, widthOf, sizeSvg, colors } = Post;
// The record keeps three decimals; a value such as 0.475 is written 0.48.
const f2 = v => (Math.round(v * 100 + 1e-6) / 100).toFixed(2);
const pct = v => Math.round(v * 100 + 1e-6) + '%';
const minus = s => s.replace(/-/g, '−');

/* Against the stateless agent: one dot per measure, with its interval, on one scale. */
function drawRatios() {
  const svg = document.querySelector('svg.ratios'), C = colors(), W = widthOf(svg), narrow = W < 520;
  const rows = DATA.results.measures;
  const money = v => '$' + v.toFixed(2);
  const count = v => fmt(Math.round(v * 10) / 10);
  const pair = r => r.key === 'cost_usd' ? `${money(r.codenib)} against ${money(r.stateless)}` : `${count(r.codenib)} against ${count(r.stateless)}`;
  const lab = narrow ? 0 : 224, numW = narrow ? 0 : 92, max = 1.1, ticks = [0, 0.5, 1];
  const x0 = lab + 8, x1 = W - numW - 16, X = v => x0 + v / max * (x1 - x0);
  // Wide, the scale runs the full height beside the names. Narrow, the names
  // and numbers sit above each row's dot, so the scale is drawn under the dot
  // only, and the line at 1× is named under the axis.
  const top = narrow ? 0 : 28, rowH = narrow ? 88 : 60, axisY = top + rows.length * rowH;
  svg.innerHTML = '';
  sizeSvg(svg, W, axisY + (narrow ? 44 : 24));
  const rowCy = i => (narrow ? top + i * rowH + 64 : top + i * rowH + rowH / 2);
  ticks.forEach(v => {
    const stroke = v === 1 ? C.strong : C.line;
    if (narrow) rows.forEach((_, i) => el('line', { x1: X(v), x2: X(v), y1: rowCy(i) - 15, y2: rowCy(i) + 15, stroke }, svg));
    else el('line', { x1: X(v), x2: X(v), y1: top - 8, y2: axisY, stroke }, svg);
    txt(svg, X(v), axisY + 20, v ? `${v}×` : '0', { fill: C.ink3, 'font-size': 13, 'text-anchor': 'middle' });
  });
  // The line at 1× is the stateless agent; its label stays inside the figure.
  const ref = txt(svg, X(1), narrow ? axisY + 38 : 13, 'the stateless agent', { fill: C.ink2, 'font-size': 13, 'text-anchor': 'middle' });
  const half = ref.getComputedTextLength() / 2;
  ref.setAttribute('x', Math.min(X(1), W - half));
  rows.forEach((r, i) => {
    const y = top + i * rowH, cy = rowCy(i), [lo, hi] = r.ratio_ci95;
    const ny = narrow ? y + 18 : cy - 4, sy = narrow ? y + 37 : cy + 15;
    txt(svg, 0, ny, r.name, { fill: C.ink, 'font-size': 14, 'font-weight': 500 });
    txt(svg, 0, sy, pair(r), { fill: C.ink3, 'font-size': 13 });
    txt(svg, W, ny, f2(r.ratio) + '×', { fill: C.ink, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    txt(svg, W, sy, `${f2(lo)}–${f2(hi)}`, { fill: C.ink3, 'font-size': 13, 'text-anchor': 'end' });
    el('line', { x1: X(lo), x2: X(hi), y1: cy, y2: cy, stroke: C.accent, 'stroke-width': 2, 'stroke-linecap': 'round' }, svg);
    el('circle', { cx: X(r.ratio), cy, r: 7, fill: C.accent }, svg);
  });
}

/* Passes in which something changed: the part read by code, and the part that woke the model. */
function drawWakes() {
  const svg = document.querySelector('svg.wakes'), C = colors(), W = widthOf(svg), narrow = W < 520;
  const w = DATA.wakes;
  const rows = [
    { name: 'All five repositories', changed: w.passes_with_a_change, news: w.passes_with_news_for_the_agent, all: true },
    ...w.repositories.map(r => ({ name: r.repo.split('/')[1], changed: r.passes_with_a_change, news: r.passes_with_news_for_the_agent })),
  ];
  const L = narrow ? 0 : 184, numW = narrow ? 0 : 76, span = W - L - numW, gap = 2;
  svg.innerHTML = '';
  let y = 0;
  rows.forEach(r => {
    const code = r.changed - r.news, share = code / r.changed, counts = `${fmt(code)} of ${fmt(r.changed)} passes`;
    const name = { fill: r.all ? C.ink : C.ink2, 'font-size': 14, 'font-weight': r.all ? 500 : 400 };
    const value = { fill: r.all ? C.ink : C.ink2, 'font-weight': 600, 'text-anchor': 'end' };
    let by;
    if (narrow) {
      const t = txt(svg, 0, y + 16, r.name, name);
      const s = el('tspan', { dx: 8, fill: C.ink3, 'font-size': 13, 'font-weight': 400 }, t);
      s.textContent = counts;
      txt(svg, W, y + 16, pct(share), { ...value, 'font-size': r.all ? 18 : 15 });
      by = y + 26;
    } else {
      txt(svg, 0, y + 18, r.name, name);
      txt(svg, 0, y + 36, counts, { fill: C.ink3, 'font-size': 13 });
      txt(svg, W, y + (r.all ? 32 : 30), pct(share), { ...value, 'font-size': r.all ? 22 : 15 });
      by = y + 12;
    }
    const wa = share * span;
    el('rect', { x: L, y: by, width: Math.max(0, wa - gap / 2), height: 24, rx: 2, fill: C.accent }, svg);
    el('rect', { x: L + wa + gap / 2, y: by, width: Math.max(0, span - wa - gap / 2), height: 24, rx: 2, fill: C.base }, svg);
    if (r.all) {
      // Name the two parts once, under the bar that sums them.
      txt(svg, L, by + 43, 'read by code, no model', { fill: C.accent, 'font-size': 13 });
      txt(svg, L + span, by + 43, 'woke the model', { fill: C.ink3, 'font-size': 13, 'text-anchor': 'end' });
      y = by + 62;
      el('line', { x1: 0, x2: W, y1: y, y2: y, stroke: C.line }, svg);
      y += 14;
    } else {
      y = by + 24 + (narrow ? 22 : 14);
    }
  });
  sizeSvg(svg, W, y - (narrow ? 22 : 14));
}

/* First-look reviews: what any of one to four found, and three merged into one draft. */
function drawSamples() {
  const svg = document.querySelector('svg.samples'), C = colors(), W = widthOf(svg), narrow = W < 520;
  const s = DATA.first_look_sampling, any = s.raised_by_any_of_k_reviews;
  const [lo, hi] = s.merge_minus_one_review_ci95;
  const signed = v => (v > 0 ? '+' : '') + v;
  // One review is a mean of four counts, exact in quarters; the others are
  // means over the ways of choosing two or three, written to one decimal.
  const rows = [
    { name: 'One review, on average', v: any['1'], text: String(any['1']) },
    { name: 'Any of two', v: any['2'], text: any['2'].toFixed(1) },
    { name: 'Any of three', v: any['3'], text: any['3'].toFixed(1) },
    { name: 'Any of four', v: any['4'], text: any['4'].toFixed(1) },
    { name: 'Three merged into one draft', v: s.raised_by_their_merge, of: s.raised_by_the_union_of_reviews_1_to_3,
      text: `${s.raised_by_their_merge} of ${s.raised_by_the_union_of_reviews_1_to_3}`, focus: true,
      note: minus(`+${s.merge_minus_one_review} over one review, 95% interval ${signed(lo)} to ${signed(hi)}`) },
  ];
  const L = narrow ? 0 : 224, numW = 72, span = W - L - numW - 10, rowH = narrow ? 62 : 40;
  const top = Math.max(...rows.map(r => r.of ?? r.v)), X = v => v / top * span;
  svg.innerHTML = '';
  let y = 0;
  rows.forEach(r => {
    if (r.focus) {
      el('line', { x1: 0, x2: W, y1: y + 2, y2: y + 2, stroke: C.line }, svg);
      y += 16;
    }
    const by = narrow ? y + 24 : y + 3, ty = narrow ? y + 41 : y + 20;
    txt(svg, 0, narrow ? y + 15 : ty, r.name, { fill: r.focus ? C.ink : C.ink2, 'font-size': 14, 'font-weight': r.focus ? 500 : 400 });
    if (r.of) el('rect', { x: L + 0.75, y: by + 0.75, width: X(r.of) - 1.5, height: 22.5, rx: 2, fill: 'none', stroke: C.base, 'stroke-width': 1.5 }, svg);
    el('rect', { x: L, y: by, width: X(r.v), height: 24, rx: 2, fill: r.focus ? C.accent : C.base }, svg);
    txt(svg, W, ty, r.text, { fill: r.focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    if (r.note) {
      txt(svg, L, by + 44, r.note, { fill: C.ink3, 'font-size': 13 });
      y = by + 50;
    } else {
      y += rowH;
    }
  });
  sizeSvg(svg, W, y);
}

function drawAll() { drawRatios(); drawWakes(); drawSamples(); }
Post.load(SOURCE).then(data => {
  DATA = data;
  drawAll();
  Post.onResize(drawAll);
}).catch(error => Post.fail(SOURCE, error));
})();
