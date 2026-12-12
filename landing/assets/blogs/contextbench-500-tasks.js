// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The figures of the ContextBench post, drawn in the page from the recorded
// results. The data comes from scripts/build_contextbench_post_data.py; the
// page's own numbers are checked against it by test/test_contextbench_post_data.py.
(() => {
const SOURCE = "/assets/blogs/contextbench-500-tasks.json";
let DATA = null;
const { el, txt, widthOf, sizeSvg } = Post;
const pct = v => (v * 100).toFixed(2) + '%';
const usd = v => '$' + v.toFixed(2);
const pts = v => (v < 0 ? '−' : '+') + Math.abs(v * 100).toFixed(2);
// The whole a share is drawn against: all annotated lines, or the run's total usage.
const TRACK = 'rgba(232,234,237,0.07)';

// Break a label into lines no wider than w, measured in the page's font.
function wrap(svg, s, w, attrs) {
  const probe = txt(svg, 0, 0, '', attrs), lines = [];
  let cur = '';
  for (const word of s.split(' ')) {
    const next = cur ? cur + ' ' + word : word;
    probe.textContent = next;
    if (cur && probe.getComputedTextLength() > w) { lines.push(cur); cur = word; } else cur = next;
  }
  probe.remove();
  return cur ? [...lines, cur] : lines;
}

// Rows with two bar columns: what a stage or search scored, and what it cost.
// Each value is written above its 24px bar. Wide: the name and its note in a
// label column, column titles on top. Narrow (under 520px): the name and note
// above the bars, and each value carries its column's unit instead of a title.
// cols: [{ title, unit, max, track? }]; rows: [{ name, sub?, v: [a, b],
// from?: [a, b], t: [ta, tb], focus?, rule? }]. A bar starts at `from`, so
// the stages of one run add up along each column.
function pairs(svg, rows, cols, { lab = 172 } = {}) {
  const C = Post.colors(), W = widthOf(svg), narrow = W < 520, gap = narrow ? 20 : 32;
  const L = narrow ? 0 : lab + 20, colW = (W - L - gap) / 2;
  const X = j => L + j * (colW + gap);
  svg.innerHTML = '';
  let y = 0;
  if (!narrow) { cols.forEach((c, j) => txt(svg, X(j), 13, c.title, { fill: C.ink3, 'font-size': 13 })); y = 36; }
  rows.forEach(r => {
    const sub = r.sub ? wrap(svg, r.sub, narrow ? W : lab, { 'font-size': 13 }) : [];
    if (r.rule) { el('line', { x1: 0, x2: W, y1: y - 14, y2: y - 14, stroke: C.line }, svg); y += 6; }
    const ink = r.focus ? C.ink : C.ink2, fill = r.focus ? C.accent : C.base;
    txt(svg, 0, y + 15, r.name, { fill: ink, 'font-size': 14, 'font-weight': r.focus ? 500 : 400 });
    sub.forEach((s, k) => txt(svg, 0, y + 34 + k * 18, s, { fill: C.ink3, 'font-size': 13 }));
    const vy = narrow ? y + 34 + sub.length * 18 + 14 : y + 15, by = vy + 8;
    cols.forEach((c, j) => {
      const x = X(j), from = r.from ? r.from[j] / c.max * colW : 0;
      const t = txt(svg, x, vy, r.t[j], { fill: ink, 'font-size': 15, 'font-weight': 600 });
      if (narrow && c.unit) { const u = el('tspan', { fill: C.ink3, 'font-size': 13, 'font-weight': 400 }, t); u.textContent = ' ' + c.unit; }
      // A stage that starts part-way along is labelled where its bar starts.
      if (from) t.setAttribute('x', x + Math.min(from, colW - t.getComputedTextLength()));
      if (c.track) el('rect', { x, y: by, width: colW, height: 24, rx: 2, fill: TRACK }, svg);
      el('rect', { x: x + from, y: by, width: Math.max(2, r.v[j] / c.max * colW), height: 24, rx: 2, fill }, svg);
    });
    y = narrow ? by + 24 + 30 : Math.max(by + 24, y + 34 + (sub.length - 1) * 18 + 4) + 30;
  });
  sizeSvg(svg, W, y - 30);
}

// One 14px dot per difference with its 95% interval, against a line at zero.
// Like Post.dots, but on a phone the gridlines stop short of each name.
function intervals(svg, rows, { min, max, ticks, lab = 172, numW = 64 }) {
  const C = Post.colors(), W = widthOf(svg), narrow = W < 520, L = narrow ? 0 : lab + 20;
  const X = v => L + 8 + (v - min) / (max - min) * (W - L - numW - 24);
  const rowH = narrow ? 64 : 44, axisY = rows.length * rowH;
  svg.innerHTML = '';
  sizeSvg(svg, W, axisY + 26);
  rows.forEach((r, i) => {
    const y = i * rowH, cy = narrow ? y + 42 : y + rowH / 2, top = narrow ? y + 26 : y, bottom = y + rowH;
    ticks.forEach(v => el('line', { x1: X(v), x2: X(v), y1: top, y2: bottom, stroke: v === 0 ? C.strong : C.line }, svg));
    txt(svg, 0, narrow ? y + 16 : cy + 5, r.name, { fill: r.focus ? C.ink : C.ink2, 'font-size': 14, 'font-weight': r.focus ? 500 : 400 });
    el('line', { x1: X(r.lo), x2: X(r.hi), y1: cy, y2: cy, stroke: r.focus ? C.accent : C.ink3, 'stroke-width': 2, 'stroke-linecap': 'round' }, svg);
    el('circle', { cx: X(r.v), cy, r: 7, fill: r.focus ? C.accent : C.base }, svg);
    txt(svg, W, cy + 5, r.text, { fill: r.focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
  });
  ticks.forEach(v => txt(svg, X(v), axisY + 20, (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v), { fill: C.ink3, 'font-size': 13, 'text-anchor': 'middle' }));
}

/* What each stage added over the 500 tasks: search, then repair, in each column. */
function drawStages() {
  const s = DATA.submitted, u = s.usage;
  pairs(document.querySelector('svg.stages'), [
    { name: 'Search', sub: `Two Haiku 5.5 windows, passing at most ${Post.fmt(DATA.runtime.navigation_tokens)} tokens of locations`, v: [s.search.recall, u.search], t: [pct(s.search.recall), usd(u.search)], focus: true },
    { name: 'Repair', sub: `Opus 5.5; resolved ${s.resolved} of ${s.tasks}; final line recall ${pct(s.final.recall)}`,
      v: [s.final.recall - s.search.recall, u.repair], from: [s.search.recall, u.search],
      t: [pts(s.final.recall - s.search.recall), usd(u.repair)] },
  ], [{ title: 'Line recall', unit: 'line recall', max: 1, track: true }, { title: 'Model usage', unit: 'usage', max: u.total, track: true }]);
}

/* Native Pass@1 and model usage per task, by task source. */
function drawSources() {
  const s = DATA.submitted, worst = s.sources[s.sources.length - 1].name;
  const rows = s.sources.map(r => ({
    name: r.name, sub: `${r.resolved} of ${r.tasks} resolved`, focus: r.name === worst,
    v: [r.resolved / r.tasks, r.usage_per_task], t: [pct(r.resolved / r.tasks), usd(r.usage_per_task)],
  }));
  rows.push({ name: `All ${s.tasks} tasks`, sub: `${s.resolved} of ${s.tasks} resolved`, rule: true,
    v: [s.pass_at_1, s.usage.per_task], t: [pct(s.pass_at_1), usd(s.usage.per_task)] });
  const most = Math.max(...s.sources.map(r => r.usage_per_task));
  pairs(document.querySelector('svg.sources'), rows, [{ title: 'Pass@1', unit: 'Pass@1', max: 1, track: true }, { title: 'Model usage per task', unit: 'per task', max: most }]);
}

/* The held-out check: recall and usage of each search, then the pair's differences. */
function drawHeldout() {
  const h = DATA.heldout, most = Math.max(...h.searches.map(r => r.usage));
  pairs(document.querySelector('svg.searches'), h.searches.map(r => ({
    name: r.name, sub: `precision ${pct(r.line.precision)}, F1 ${pct(r.line.f1)}`, focus: r.key === 'haiku_scout_pair',
    v: [r.line.recall, r.usage], t: [pct(r.line.recall), usd(r.usage)],
  })), [{ title: 'Line recall', unit: 'line recall', max: 1, track: true }, { title: 'Search usage', unit: 'usage', max: most }]);
  const d = [['The pair − Opus search', h.pair_minus_opus.recall, true], ['The pair − one Haiku search', h.pair_minus_haiku.recall, false]];
  intervals(document.querySelector('svg.diffs'), d.map(([name, r, focus]) => ({ name, v: r.value * 100, lo: r.low * 100, hi: r.high * 100, text: pts(r.value), focus })),
    { min: -2, max: 7, ticks: [-2, 0, 2, 4, 6] });
}

function drawAll() { drawStages(); drawSources(); drawHeldout(); }
Post.load(SOURCE).then(data => {
  DATA = data;
  drawAll();
  Post.onResize(drawAll);
}).catch(error => Post.fail(SOURCE, error));
})();
