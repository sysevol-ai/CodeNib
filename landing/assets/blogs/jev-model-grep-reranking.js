// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The figures of the Jev retrieval post, drawn in the page from the recorded
// results on 100 CodeNib Base issues, with labels aligned to base_commit. The
// data comes from scripts/build_jev_post_data.py; the page's numbers are
// checked against it by test/test_jev_post_data.py.
(() => {
const SOURCE = "/assets/blogs/jev-model-grep-reranking.json";
const { el, txt, css, colors, widthOf, sizeSvg, onView, animate, ease } = Post;
let DATA = null;
const pc = v => v.toFixed(2) + '%';
const RERANKER = { qwen06: 'Qwen3-Reranker-0.6B', qwen4b: 'Qwen3-Reranker-4B', jev: 'Jev 1.13' };

// Bars grow from zero the first time their figure scrolls into view; a
// redraw after that draws them whole.
const grown = {}, growing = {};
function bar(key, svg, x, y, w, fill) {
  const r = el('rect', { x, y, width: grown[key] ? w : 0, height: 24, rx: 2, fill }, svg);
  growing[key].push([r, w]);
}
function grow(key, instant) {
  grown[key] = true;
  const set = e => growing[key].forEach(([r, w]) => r.setAttribute('width', w * e));
  if (instant) set(1); else animate(800, p => set(ease(p)));
}

/* Each route's candidates: the track is the pool's coverage, the bars what
   reached the top five in its own order, after Qwen 4B and after Jev. */
function drawRoutes() {
  const key = 'routes', svg = document.querySelector('svg.routes'), C = colors(), track = css('--track');
  const W = widthOf(svg), narrow = W < 520, numW = narrow ? 58 : 70, lab = narrow ? 82 : 132;
  const span = W - lab - numW - 12, X = v => lab + v / 100 * span;
  const arms = [['none', 'no reranker'], ['qwen4b', 'Qwen 4B'], ['jev', 'Jev']];
  const head = narrow ? 48 : 32, pitch = 31, gap = 34;
  svg.innerHTML = ''; growing[key] = [];
  let y0 = 0;
  DATA.routes.forEach(r => {
    const cx = X(r.coverage), top = y0 + head, bottom = top + (arms.length - 1) * pitch + 24;
    const name = txt(svg, 0, y0 + 16, r.name, { fill: C.ink, 'font-size': 15, 'font-weight': 500 });
    if (narrow) txt(svg, 0, y0 + 36, r.how, { fill: C.ink3, 'font-size': 13 });
    else el('tspan', { fill: C.ink3, 'font-size': 13, 'font-weight': 400, dx: 10 }, name).textContent = r.how;
    arms.forEach(([k, label], i) => {
      const by = top + i * pitch, focus = r.key === 'grep' && k === 'jev';
      el('rect', { x: lab, y: by, width: cx - lab, height: 24, rx: 2, fill: track }, svg);
      bar(key, svg, lab, by, Math.max(2, X(r.recall5[k]) - lab), focus ? C.accent : C.base);
      txt(svg, 0, by + 17, label, { fill: focus ? C.ink : C.ink2, 'font-size': narrow ? 13 : 14, 'font-weight': focus ? 500 : 400 });
      txt(svg, W, by + 17, pc(r.recall5[k]), { fill: focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    });
    // The ceiling, labelled where it starts.
    const ly = narrow ? y0 + 36 : y0 + 16;
    el('line', { x1: cx, x2: cx, y1: ly - 11, y2: bottom + 4, stroke: C.ink3, 'stroke-width': 1.5 }, svg);
    txt(svg, cx + 7, ly, `coverage ${pc(r.coverage)}`, { fill: C.ink2, 'font-size': 13 });
    y0 = bottom + gap;
  });
  sizeSvg(svg, W, y0 - gap + 4);
}

// One 24px bar per row on a 0 to 100% scale. Wide: a name and a second line
// in the label column, the value at the right. Narrow: both above the bar.
// A ref line carries one value down through the rows below it.
function rows(key, svg, items, { ref } = {}) {
  const C = colors(), W = widthOf(svg), narrow = W < 520, numW = 70;
  const lab = narrow ? 0 : 196, span = W - lab - numW - 12, X = v => lab + v / 100 * span;
  svg.innerHTML = ''; growing[key] = [];
  const tops = [];
  let y = 0;
  items.forEach(r => {
    const ink = r.focus ? C.ink : C.ink2, weight = r.focus ? 500 : 400;
    let by;
    if (narrow) {
      const t = txt(svg, 0, y + 15, r.name, { fill: ink, 'font-size': 14, 'font-weight': weight });
      const sub = el('tspan', { fill: C.ink3, 'font-size': 13, 'font-weight': 400, dx: 8 }, t);
      sub.textContent = r.sub;
      // Too long for one line: the second part goes under the name.
      if (t.getComputedTextLength() > W) { sub.setAttribute('x', 0); sub.setAttribute('dx', 0); sub.setAttribute('dy', 19); y += 19; }
      by = y + 25;
      y = by + 24 + 24;
    } else {
      txt(svg, 0, y + 16, r.name, { fill: ink, 'font-size': 14, 'font-weight': weight });
      txt(svg, 0, y + 35, r.sub, { fill: C.ink3, 'font-size': 13 });
      by = y + 7;
      y += 56;
    }
    bar(key, svg, lab, by, Math.max(2, X(r.value) - lab), r.focus ? C.accent : C.base);
    txt(svg, W, by + 17, pc(r.value), { fill: ink, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
    tops.push(by);
  });
  const last = tops[tops.length - 1] + 24;
  sizeSvg(svg, W, Math.max(last, narrow ? 0 : y - 56 + 42) + 2);
  if (ref != null) {
    // Behind the bars, so a longer bar covers it.
    const line = el('line', { x1: X(ref), x2: X(ref), y1: tops[0] + 24, y2: last, stroke: C.ink3, 'stroke-width': 1.5, 'stroke-dasharray': '4 4' });
    svg.insertBefore(line, svg.firstChild);
  }
}

/* How deep BM25 has to go to match what grep's short list covers. */
function drawDepth() {
  const g = DATA.grep, at = k => DATA.bm25_depth.find(d => d.k === k).coverage;
  rows('depth', document.querySelector('svg.depth'), [
    { name: 'Model-planned grep', sub: `${g.candidates.mean.toFixed(2)} candidates on average`, value: g.coverage, focus: true },
    ...[50, 100, 1000].map(k => ({ name: 'BM25', sub: `top ${k.toLocaleString('en-US')} candidates`, value: at(k) })),
  ], { ref: g.coverage });
}

/* The same grep candidates, in grep's order and after each reranker. */
function drawOrder() {
  rows('order', document.querySelector('svg.order'), DATA.grep.order.map(o => ({
    name: o.key === 'none' ? "Grep's own order" : RERANKER[o.key],
    sub: o.gain == null ? 'no reranker' : `+${o.gain.toFixed(2)} points`,
    value: o.recall5,
    focus: o.key === 'jev',
  })));
}

function drawAll() { drawRoutes(); drawDepth(); drawOrder(); }
Post.load(SOURCE).then(data => {
  DATA = data;
  drawAll();
  ['routes', 'depth', 'order'].forEach(k => onView(document.getElementById(k), instant => grow(k, instant)));
  Post.onResize(drawAll);
}).catch(error => Post.fail(SOURCE, error));
})();
