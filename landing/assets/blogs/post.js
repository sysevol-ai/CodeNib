// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// Shared by the blog posts (post.css): the contents rail, the copy buttons,
// and the helpers each post's own script uses to draw its figures in the
// page from a recorded data file. Load it before the post's script.
window.Post = (() => {
const NS = 'http://www.w3.org/2000/svg';
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const fmt = n => n.toLocaleString('en-US');
const ease = p => (p >= 1 ? 1 : 1 - Math.pow(2, -10 * p));
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function txt(parent, x, y, s, attrs = {}) { const t = el('text', { x, y, ...attrs }, parent); t.textContent = s; return t; }
function esc(s) { return s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c])); }
// Play a drawing once when it scrolls into view.
function onView(node, play) {
  if (reduce) { play(true); return; }
  const io = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) { io.disconnect(); play(false); } }, { threshold: 0.3 });
  io.observe(node);
}
function animate(ms, step, done) {
  const t0 = performance.now();
  const tick = now => { const p = Math.min(1, (now - t0) / ms); step(p); if (p < 1) requestAnimationFrame(tick); else if (done) done(); };
  requestAnimationFrame(tick);
}
const LAB = () => parseFloat(css('--lab')) || 64; // one label column for every row chart
const widthOf = node => {
  const p = node.parentElement, cs = getComputedStyle(p);
  return Math.max(240, p.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight));
};
const sizeSvg = (svg, W, H) => { svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('width', W); svg.setAttribute('height', H); };

/* Contents: mark the section being read. */
function spy() {
  const links = [...document.querySelectorAll('.toc a')], targets = links.map(a => document.querySelector(a.getAttribute('href')));
  const pick = () => {
    let on = -1;
    targets.forEach((t, i) => { if (t.getBoundingClientRect().top < innerHeight * 0.35) on = i; });
    links.forEach((a, i) => a.classList.toggle('on', i === on));
  };
  addEventListener('scroll', pick, { passive: true }); pick();
}

function wireCopy() {
  document.querySelectorAll('[data-copy]').forEach(b => b.addEventListener('click', async () => {
    const text = b.parentElement.querySelector('pre').innerText;
    try { await navigator.clipboard.writeText(text); b.textContent = 'Copied'; }
    catch { const r = document.createRange(); r.selectNodeContents(b.parentElement.querySelector('pre')); const s = getSelection(); s.removeAllRanges(); s.addRange(r); b.textContent = 'Selected'; }
    setTimeout(() => { b.textContent = 'Copy'; }, 1600);
  }));
}

// The record a post's figures are drawn from, once the fonts they measure with are in.
function load(source) {
  return Promise.all([fetch(source).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }), document.fonts.ready]).then(([data]) => data);
}
// Without the record, each drawn figure says where its data is.
function fail(source, error) {
  console.error(error);
  document.querySelectorAll('figure.fig[data-drawn]').forEach(fig => {
    const p = document.createElement('p');
    p.className = 'fig-fallback';
    p.innerHTML = `This figure did not load. Its data is in <a href="${source}">the record</a>.`;
    fig.querySelector('.fig-head').after(p);
  });
}
// Redraw when a figure's width changes: the window, a scrollbar or a late
// layout. A drawing sized to a stale width would otherwise stay scaled.
function onResize(draw) {
  const figs = [...document.querySelectorAll('figure.fig')];
  const seen = new Map(figs.map(f => [f, f.clientWidth]));
  let queued = false;
  const ro = new ResizeObserver(() => {
    if (!figs.some(f => f.clientWidth !== seen.get(f))) return;
    figs.forEach(f => seen.set(f, f.clientWidth));
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; draw(); });
  });
  figs.forEach(f => ro.observe(f));
}

/* Chart helpers. Read colours when drawing, never at load: before the
   stylesheet applies they are empty and the marks draw black. */
const colors = () => ({ accent: css('--accent'), base: css('--base'), ink: css('--ink'), ink2: css('--ink-2'), ink3: css('--ink-3'), line: 'rgba(232,234,237,0.09)', strong: 'rgba(232,234,237,0.22)' });

// One 24px bar per row on one scale. Wide: the name in a label column and the
// value at the right edge. Narrow (under 520px): the name above its bar.
// rows: [{ name, value, text?, focus? }]; a focus row is drawn in the accent.
function bars(svg, rows, { max, lab = 168, numW = 80, format = fmt, label } = {}) {
  const C = colors(), W = widthOf(svg), narrow = W < 520, L = narrow ? 0 : lab, span = W - L - numW - 10, rowH = narrow ? 62 : 40;
  const top = Math.max(max ?? 0, ...rows.map(r => r.value));
  svg.innerHTML = '';
  sizeSvg(svg, W, (rows.length - 1) * rowH + (narrow ? 50 : 30));
  if (label) svg.setAttribute('aria-label', label);
  rows.forEach((r, i) => {
    const y = i * rowH, by = narrow ? y + 24 : y + 3, ty = narrow ? y + 41 : y + 20;
    txt(svg, 0, narrow ? y + 15 : ty, r.name, { fill: r.focus ? C.ink : C.ink2, 'font-size': 14, 'font-weight': r.focus ? 500 : 400 });
    el('rect', { x: L, y: by, width: Math.max(2, r.value / top * span), height: 24, rx: 2, fill: r.focus ? C.accent : C.base }, svg);
    txt(svg, W, ty, r.text ?? format(r.value), { fill: r.focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
  });
}

// One 14px dot per result with its interval, on one scale, with a few ticks
// along the bottom. rows: [{ name, v, lo?, hi?, text?, focus? }]; ref draws a
// stronger line at one value (zero, or a gate).
function dots(svg, rows, { min, max, ticks = [], tick = v => String(v), ref, lab = 168, numW = 80 } = {}) {
  const C = colors(), W = widthOf(svg), narrow = W < 520, L = narrow ? 0 : lab, span = W - L - numW - 24, rowH = narrow ? 62 : 44;
  const X = v => L + 8 + (v - min) / (max - min) * span;
  const H = rows.length * rowH + 26;
  svg.innerHTML = '';
  sizeSvg(svg, W, H);
  const axisY = rows.length * rowH;
  ticks.forEach(v => {
    el('line', { x1: X(v), x2: X(v), y1: 0, y2: axisY, stroke: v === ref ? C.strong : C.line }, svg);
    txt(svg, X(v), axisY + 20, tick(v), { fill: C.ink3, 'font-size': 13, 'text-anchor': 'middle' });
  });
  if (ref != null && !ticks.includes(ref)) el('line', { x1: X(ref), x2: X(ref), y1: 0, y2: axisY, stroke: C.strong }, svg);
  rows.forEach((r, i) => {
    const y = i * rowH, cy = narrow ? y + 40 : y + rowH / 2, ty = cy + 5;
    txt(svg, 0, narrow ? y + 16 : ty, r.name, { fill: r.focus ? C.ink : C.ink2, 'font-size': 14, 'font-weight': r.focus ? 500 : 400 });
    if (r.lo != null) el('line', { x1: X(r.lo), x2: X(r.hi), y1: cy, y2: cy, stroke: r.focus ? C.accent : C.ink3, 'stroke-width': 2, 'stroke-linecap': 'round' }, svg);
    el('circle', { cx: X(r.v), cy, r: 7, fill: r.focus ? C.accent : C.base }, svg);
    txt(svg, W, ty, r.text ?? String(r.v), { fill: r.focus ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
  });
}

// The contents rail and the copy buttons work without any data.
spy();
wireCopy();
return { NS, css, reduce, fmt, ease, el, txt, esc, onView, animate, LAB, widthOf, sizeSvg, load, fail, onResize, colors, bars, dots };
})();
