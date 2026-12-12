// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The figures of the DGX Spark post, drawn in the page from the recorded
// acceptance smoke and the same-machine decode comparison. The data comes
// from scripts/build_dgx_post_data.py; the page's own numbers are checked
// against it by test/test_dgx_post_data.py.
(() => {
const SOURCE = "/assets/blogs/local-code-intelligence-dgx-spark.json";
let DATA = null;
const { el, txt, widthOf, sizeSvg, colors } = Post;
const s2 = n => n.toFixed(2);

/* The waits, each a range on one log time scale from half a millisecond to
   30 seconds. A range too short to see keeps a minimum width, centred. */
function drawWaits() {
  const C = colors(), svg = document.querySelector('svg.waits'), W = widthOf(svg), w = DATA.waits;
  const loads = [...w.view_load].sort((a, b) => a.s - b.s), fast = loads[0], slow = loads[loads.length - 1];
  const rows = [
    { name: 'Overview page already on disk', detail: `${w.page.warm_ms} ms warm, ${w.page.first_lo_ms}–${w.page.first_hi_ms} ms on the first read after a restart`,
      lo: w.page.warm_ms, hi: w.page.first_hi_ms, text: `${w.page.warm_ms}–${w.page.first_hi_ms} ms` },
    { name: 'Dense query, warm', detail: `across ${w.repositories} repositories`,
      lo: w.dense.lo_ms, hi: w.dense.hi_ms, text: `${w.dense.lo_ms}–${w.dense.hi_ms} ms` },
    { name: 'Authorize a repository and load its views', detail: `${fast.repo} to ${slow.repo}`,
      lo: fast.s * 1000, hi: slow.s * 1000, text: `${s2(fast.s)}–${s2(slow.s)} s` },
    { name: 'Local Qwen3.6 Ask, end to end', detail: 'three fixed questions',
      lo: w.ask.lo * 1000, hi: w.ask.hi * 1000, text: `${s2(w.ask.lo)}–${s2(w.ask.hi)} s` },
  ];
  const lo = Math.log10(0.5), hi = Math.log10(30000), X = v => (Math.log10(v) - lo) / (hi - lo) * W;
  const ticks = [[1, '1 ms'], [10, '10 ms'], [100, '100 ms'], [1000, '1 s'], [10000, '10 s']];
  svg.innerHTML = '';
  sizeSvg(svg, W, 400);
  const grid = el('g', {}, svg), marks = el('g', {}, svg);
  let y = 0;
  rows.forEach(r => {
    const name = txt(marks, 0, y + 15, r.name, { fill: C.ink2, 'font-size': 14 });
    const nw = name.getComputedTextLength();
    const detail = txt(marks, nw + 10, y + 15, r.detail, { fill: C.ink3, 'font-size': 13 });
    let top = y + 26;
    if (nw + 10 + detail.getComputedTextLength() > W) { detail.setAttribute('x', 0); detail.setAttribute('y', y + 34); top = y + 44; }
    let x0 = X(r.lo), x1 = X(r.hi);
    if (x1 - x0 < 8) { const c = (x0 + x1) / 2; x0 = c - 4; x1 = c + 4; }
    el('rect', { x: x0, y: top, width: x1 - x0, height: 24, rx: 3, fill: C.accent }, marks);
    const value = txt(marks, x1 + 10, top + 17, r.text, { fill: C.ink, 'font-size': 15, 'font-weight': 600 });
    if (x1 + 10 + value.getComputedTextLength() > W) { value.setAttribute('x', x0 - 10); value.setAttribute('text-anchor', 'end'); }
    y = top + 24 + 26;
  });
  const axisY = y - 10;
  ticks.forEach(([v, label]) => {
    el('line', { x1: X(v), x2: X(v), y1: 0, y2: axisY, stroke: C.line }, grid);
    txt(grid, X(v), axisY + 20, label, { fill: C.ink3, 'font-size': 13, 'text-anchor': 'middle' });
  });
  el('line', { x1: 0, x2: W, y1: axisY, y2: axisY, stroke: C.strong }, grid);
  sizeSvg(svg, W, axisY + 26);
}

/* Decode speed: two bars a prompt on one scale, the ordinary Qwen3.8 rate
   marked through them. Wide: names in a label column. Narrow: above. */
function drawDecode() {
  const C = colors(), svg = document.querySelector('svg.decode'), W = widthOf(svg), d = DATA.decode;
  const narrow = W < 520, L = narrow ? 0 : 156, numW = narrow ? 0 : 56, span = W - L - numW - (narrow ? 0 : 12), max = 70;
  const X = v => L + v / max * span;
  const systems = [['a3b_tok_s', 'Qwen3.6 A3B + MTP', true], ['dflash2_tok_s', 'Qwen3.8 + DFlash2', false]];
  svg.innerHTML = '';
  sizeSvg(svg, W, 400);
  const under = el('g', {}, svg), marks = el('g', {}, svg), over = el('g', {}, svg);
  const ref = X(d.ordinary_qwen38_tok_s), card = getComputedStyle(svg.closest('figure')).backgroundColor;
  let y = 0;
  const bands = [];
  d.prompts.forEach((p, g) => {
    if (g) y += 18;
    txt(marks, 0, y + 15, p.prompt, { fill: C.ink, 'font-size': 14, 'font-weight': 500 });
    y += 26;
    systems.forEach(([key, name, focus]) => {
      const v = p[key], value = s2(v), top = narrow ? y + 22 : y;
      txt(marks, 0, narrow ? y + 15 : y + 17, name, { fill: focus ? C.ink2 : C.ink3, 'font-size': 14 });
      txt(marks, W, narrow ? y + 15 : y + 17, value, { fill: focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
      el('rect', { x: L, y: top, width: X(v) - L, height: 24, rx: 3, fill: focus ? C.accent : C.base }, marks);
      el('line', { x1: ref, x2: ref, y1: top, y2: top + 24, stroke: card, 'stroke-width': 2 }, over);
      bands.push(top);
      y = top + 24 + (narrow ? 10 : 8);
    });
  });
  const bottom = y + 4;
  // Wide, the mark runs down the whole chart; narrow, the names sit above the
  // bars, so it is drawn through each bar and down to its label.
  const dash = (y1, y2) => el('line', { x1: ref, x2: ref, y1, y2, stroke: C.ink3, 'stroke-dasharray': '3 3' }, under);
  if (narrow) { bands.forEach(t => dash(t - 4, t + 28)); dash(bands[bands.length - 1] + 28, bottom); }
  else dash(bands[0] - 6, bottom);
  // The mark's label starts at the mark, on two lines if one would run past the edge.
  const label = txt(marks, ref, bottom + 20, `about ${d.ordinary_qwen38_tok_s} tok/s: Qwen3.8 decoding without DFlash2`, { fill: C.ink3, 'font-size': 13 });
  let H = bottom + 28;
  if (ref + label.getComputedTextLength() > W) {
    label.textContent = `about ${d.ordinary_qwen38_tok_s} tok/s:`;
    txt(marks, ref, bottom + 38, 'Qwen3.8 decoding without DFlash2', { fill: C.ink3, 'font-size': 13 });
    H += 18;
  }
  sizeSvg(svg, W, H);
}

function drawAll() { drawWaits(); drawDecode(); }
Post.load(SOURCE).then(data => {
  DATA = data;
  drawAll();
  Post.onResize(drawAll);
}).catch(error => Post.fail(SOURCE, error));
})();
