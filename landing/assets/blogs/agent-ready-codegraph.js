// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The charts of the CodeGraph architecture post, drawn in the page from the
// recorded gate results. The data comes from scripts/build_codegraph_post_data.py;
// the page's own numbers are checked against it by test/test_codegraph_post_data.py.
(() => {
const SOURCE = "/assets/blogs/agent-ready-codegraph.json";
let DATA = null;
const { el, txt, colors, widthOf, sizeSvg } = Post;
const MINUS = '−';
const secs = v => `${v.toFixed(4)} s`;
const signed = v => `${v > 0 ? '+' : v < 0 ? MINUS : ''}${Math.abs(v).toFixed(1)}%`;
const cap = s => s[0].toUpperCase() + s.slice(1);

/* The clangd promotion gate: per workload, the full graph and the native
   path on one time scale, each bar labelled with its time. */
function drawGate() {
  const svg = document.querySelector('svg.gate');
  const C = colors(), W = widthOf(svg), rows = DATA.clangd_gate.workloads;
  const L = 80, valW = 68, span = W - L - 8 - valW, groupH = 102;
  const max = Math.max(...rows.map(r => Math.max(r.legacy_s, r.native_s)));
  svg.innerHTML = '';
  sizeSvg(svg, W, rows.length * groupH - 22);
  rows.forEach((r, i) => {
    const y = i * groupH;
    txt(svg, 0, y + 15, cap(r.name), { fill: C.ink, 'font-size': 15, 'font-weight': 500 });
    txt(svg, W, y + 15, signed(-r.improvement_pct), { fill: C.ink, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    [['Full graph', r.legacy_s, C.base], ['Native', r.native_s, C.accent]].forEach(([name, v, fill], j) => {
      const by = y + 28 + j * 30, w = Math.max(2, v / max * span);
      txt(svg, 0, by + 17, name, { fill: C.ink3, 'font-size': 13 });
      el('rect', { x: L, y: by, width: w, height: 24, rx: 2, fill }, svg);
      const t = txt(svg, L + w + 8, by + 17, secs(v), { fill: j ? C.ink : C.ink2, 'font-size': 14, 'font-weight': j ? 600 : 400 });
      if (j) { const s = el('tspan', { dx: 10, fill: C.ink3, 'font-size': 13, 'font-weight': 400 }, t); s.textContent = `${r.native_graphs} graphs built`; }
    });
  });
}

/* The negative result: each consumer's change against the legacy path, as
   one dot on a scale that runs from slower to faster, with the gate marked. */
function drawBuffer() {
  const svg = document.querySelector('svg.buffer');
  const C = colors(), W = widthOf(svg), narrow = W < 520;
  const { rows, threshold_pct: gate } = DATA.fact_batch_buffer;
  const min = -12, max = 25, ticks = [-10, 0, 10, 20];
  const L = narrow ? 0 : 184, numW = narrow ? 60 : 136, top = narrow ? 0 : 26, rowH = narrow ? 78 : 58;
  const X = v => L + 8 + (v - min) / (max - min) * (W - L - numW - 24);
  const axisY = top + rows.length * rowH;
  svg.innerHTML = '';
  sizeSvg(svg, W, axisY + 46);
  // On a phone each row's label sits above its dots, so the scale's lines
  // run only through the dots and never through the text.
  const cyOf = i => top + i * rowH + (narrow ? 57 : 29);
  const vline = (v, attrs, from = top) => {
    if (!narrow) { el('line', { x1: X(v), x2: X(v), y1: from, y2: axisY, ...attrs }, svg); return; }
    rows.forEach((_, i) => el('line', { x1: X(v), x2: X(v), y1: cyOf(i) - 15, y2: i === rows.length - 1 ? axisY : cyOf(i) + 15, ...attrs }, svg));
  };
  ticks.forEach(v => {
    if (v !== 0 && v !== gate) vline(v, { stroke: C.line });
    const name = v === 0 ? '0' : narrow && v === gate ? `${gate}% gate` : `${v > 0 ? '+' : MINUS}${Math.abs(v)}%`;
    txt(svg, X(v), axisY + 20, name, { fill: narrow && v === gate ? C.ink2 : C.ink3, 'font-size': 13, 'text-anchor': 'middle' });
  });
  vline(0, { stroke: C.strong });
  vline(gate, { stroke: C.ink3, 'stroke-dasharray': '4 3' }, narrow ? top : top - 6);
  if (!narrow) txt(svg, X(gate), top - 12, `${gate}% gate`, { fill: C.ink2, 'font-size': 13, 'text-anchor': 'middle' });
  txt(svg, X(min), axisY + 40, '← slower', { fill: C.ink3, 'font-size': 13 });
  txt(svg, X(max), axisY + 40, 'faster →', { fill: C.ink3, 'font-size': 13, 'text-anchor': 'end' });
  rows.forEach((r, i) => {
    const y = top + i * rowH, cy = cyOf(i), change = `${secs(r.legacy_s).slice(0, -2)} → ${secs(r.buffer_s)}`;
    if (narrow) {
      txt(svg, 0, y + 17, `${r.subject}, ${r.consumer}`, { fill: C.ink2, 'font-size': 14 });
      txt(svg, 0, y + 35, change, { fill: C.ink3, 'font-size': 13 });
      txt(svg, W, cy + 5, signed(r.improvement_pct), { fill: C.ink, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    } else {
      txt(svg, 0, y + 22, r.subject, { fill: C.ink2, 'font-size': 14 });
      txt(svg, 0, y + 40, r.consumer, { fill: C.ink3, 'font-size': 13 });
      txt(svg, W, y + 22, signed(r.improvement_pct), { fill: C.ink, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
      txt(svg, W, y + 40, change, { fill: C.ink3, 'font-size': 13, 'text-anchor': 'end' });
    }
    el('circle', { cx: X(r.improvement_pct), cy, r: 7, fill: C.accent }, svg);
  });
}

function drawAll() { drawGate(); drawBuffer(); }
Post.load(SOURCE).then(data => {
  DATA = data;
  drawAll();
  Post.onResize(drawAll);
}).catch(error => Post.fail(SOURCE, error));
})();
