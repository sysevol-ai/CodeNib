// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0
// The figures of the thread context article, drawn in the page from one
// recorded takeover of caddyserver/caddy#8024. The data comes from
// scripts/build_thread_article_data.py; the page's own numbers are checked
// against it by test/test_thread_article_data.py.
(() => {
const SOURCE = "/assets/blogs/thread-context-8024.json";
let DATA = null;
const NS = 'http://www.w3.org/2000/svg';
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const C = { blue: css('--blue'), teal: css('--teal'), again: css('--again'), out: css('--out'), rest: css('--rest'), ink: css('--ink'), ink2: css('--ink-2'), ink3: css('--ink-3'), line: 'rgba(232,234,237,0.09)', strong: 'rgba(232,234,237,0.22)' };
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

/* The recorded run: one row per turn, one bar per request, on one scale for both arms. */
const runSel = { arm: 'ctx', i: 2 };
let runPlayed = false;
function drawRun() {
  const all = [...DATA.run.gh.turns, ...DATA.run.ctx.turns];
  const max = Math.max(...all.map(t => t.sent));
  document.querySelectorAll('.arm').forEach(arm => {
    const key = arm.dataset.arm, turns = DATA.run[key].turns, svg = arm.querySelector('svg');
    const who = key === 'gh' ? 'Reading with gh' : 'From the document';
    arm.querySelector('[data-total]').textContent = fmt(turns.reduce((s, t) => s + t.sent, 0));
    arm.querySelector('[data-again]').textContent = fmt(turns.reduce((s, t) => s + t.again, 0));
    const W = widthOf(svg), lab = LAB(), numW = 56, span = W - lab - numW - 10, rowH = 36, barH = 24;
    svg.innerHTML = '';
    sizeSvg(svg, W, turns.length * rowH);
    const bars = [];
    turns.forEach((t, i) => {
      const y = i * rowH;
      const g = el('g', { class: 'row', tabindex: 0, role: 'button', 'data-i': i, 'aria-label': `${who}, turn ${i + 1}: ${fmt(t.sent)} tokens, ${fmt(t.again)} of them sent again` }, svg);
      el('rect', { class: 'band-r', x: -8, y: y + 1, width: W + 16, height: rowH - 2, rx: 4 }, g);
      txt(g, 0, y + 22.5, `turn ${i + 1}`, { class: 'lab', 'font-size': 13 });
      txt(g, W, y + 22.5, fmt(t.sent), { class: 'num', 'font-size': 13, 'text-anchor': 'end' });
      const wa = t.again / max * span, wb = (t.sent - t.again) / max * span, gap = wa > 0 ? 2 : 0;
      const ra = el('rect', { x: lab, y: y + 6, height: barH, width: 0, rx: 2, fill: C.again }, g);
      const rb = el('rect', { x: lab + wa + gap, y: y + 6, height: barH, width: 0, rx: 2, fill: C.blue }, g);
      bars.push({ ra, rb, wa, wb, i });
      g.addEventListener('click', () => selectTurn(key, i));
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectTurn(key, i); } });
      g.addEventListener('mouseenter', () => showTurn(key, i));
    });
    svg.addEventListener('mouseleave', () => showTurn(runSel.arm, runSel.i));
    // Each turn starts a third of a second after the one before, as the conversation grows.
    arm._set = ms => bars.forEach(b => {
      const e = ease(Math.max(0, Math.min(1, (ms - b.i * 320) / 640)));
      b.ra.setAttribute('width', b.wa * e);
      b.rb.setAttribute('width', b.wb * e);
      b.rb.setAttribute('x', lab + b.wa * e + (b.wa > 0 ? 2 : 0));
    });
    arm._set(runPlayed || reduce ? 1e9 : 0);
  });
  markTurn();
  showTurn(runSel.arm, runSel.i);
}
function playRun(instant) {
  runPlayed = true;
  const arms = [...document.querySelectorAll('.arm')];
  if (instant) { arms.forEach(a => a._set(1e9)); return; }
  // The shorter run finishes first.
  const total = 6 * 320 + 640;
  animate(total, p => arms.forEach(a => a._set(p * total)));
}
function selectTurn(arm, i) { runSel.arm = arm; runSel.i = i; markTurn(); showTurn(arm, i); }
function markTurn() {
  document.querySelectorAll('.arm').forEach(a => a.querySelectorAll('.row').forEach(r => {
    const on = a.dataset.arm === runSel.arm && +r.dataset.i === runSel.i;
    r.classList.toggle('sel', on); r.setAttribute('aria-pressed', on);
  }));
}
function showTurn(arm, i) {
  const t = DATA.run[arm].turns[i];
  const who = arm === 'gh' ? 'Reading with <code>gh</code>' : 'From the document';
  const calls = t.calls.length ? '<ol>' + t.calls.map(c => `<li><span class="tool">${esc(c.tool)}</span><span>${esc(c.input)}${c.denied ? '<span class="deny">refused by the command list</span>' : ''}</span></li>`).join('') + '</ol>'
    : `<p class="none">No tool calls: the agent wrote its answer.</p>`;
  document.querySelector('.turn-detail').innerHTML = `<p class="td-head">${who}, turn ${i + 1}: <b>${fmt(t.sent)}</b> tokens sent, ${fmt(t.again)} of them again</p>${calls}`;
}

/* The document, part by part, and readable. */
let docLock = null;
function drawDoc() {
  const list = document.querySelector('.parts'), text = document.querySelector('.doc-text');
  const max = Math.max(...DATA.doc.map(p => p.tokens)), total = DATA.doc.reduce((s, p) => s + p.tokens, 0);
  document.querySelector('[data-doc-total]').textContent = fmt(total);
  list.innerHTML = DATA.doc.map((p, i) => `<li><button type="button" data-p="${i}" aria-pressed="false"><span>${esc(p.name)}</span><span class="n">${fmt(p.tokens)}</span><i style="--w:${(p.tokens / max).toFixed(4)}"></i></button></li>`).join('');
  const line = l => /^#{1,3} /.test(l) ? `<span class="h">${esc(l)}</span>` : esc(l).replace(/\[(#\d+\/[^\]\s]+)\]/g, '<span class="ad">[$1]</span>');
  text.innerHTML = DATA.doc.map((p, i) => `<section data-p="${i}">${p.text.split('\n').map(line).join('\n')}</section>`).join('');
  list.querySelectorAll('button').forEach(b => b.addEventListener('click', () => pickPart(+b.dataset.p, true)));
  text.addEventListener('scroll', () => {
    const secs = [...text.querySelectorAll('section')];
    if (docLock !== null) { if (Math.abs(text.scrollTop - docLock) < 2) docLock = null; else return; }
    let on = 0;
    secs.forEach((s, i) => { if (s.offsetTop - 16 <= text.scrollTop) on = i; });
    if (text.scrollTop + text.clientHeight >= text.scrollHeight - 2) on = secs.length - 1;
    markPart(on);
  }, { passive: true });
  markPart(0);
}
function markPart(i) { document.querySelectorAll('.parts button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.p === i)); }
function pickPart(i, scroll) {
  markPart(i);
  if (!scroll) return;
  const text = document.querySelector('.doc-text'), sec = text.querySelector(`section[data-p="${i}"]`);
  const top = Math.min(sec.offsetTop - 14, text.scrollHeight - text.clientHeight);
  docLock = Math.max(0, top);
  text.scrollTo({ top: docLock, behavior: reduce ? 'auto' : 'smooth' });
  setTimeout(() => { docLock = null; }, 900);
}
/* Under each technique: which part of the document it fills. */
function drawStrips() {
  const total = DATA.doc.reduce((s, p) => s + p.tokens, 0), n = DATA.doc.length, gap = 2;
  document.querySelectorAll('.strip').forEach(a => {
    const lit = a.dataset.parts.split(',').map(Number), svg = a.querySelector('svg'), W = a.clientWidth;
    if (W < 120) return;
    svg.innerHTML = ''; svg.setAttribute('viewBox', `0 0 ${W} 8`);
    let x = 0;
    const avail = W - gap * (n - 1);
    DATA.doc.forEach((p, i) => { const w = p.tokens / total * avail; el('rect', { x, y: 0, width: w, height: 8, rx: 1.5, fill: lit.includes(i) ? C.teal : C.rest }, svg); x += w + gap; });
    const sum = lit.reduce((s, i) => s + DATA.doc[i].tokens, 0);
    a.querySelector('[data-sum]').textContent = `${fmt(sum)} of ${fmt(total)}`;
    if (!a._wired) {
      a._wired = true;
      a.addEventListener('click', e => { e.preventDefault(); document.getElementById('doc').scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' }); pickPart(lit[0], true); });
    }
  });
}

/* Cost: one bar per way of handing over the thread. */
function drawCost() {
  const svg = document.querySelector('svg.cost'), W = widthOf(svg);
  const rows = [['Pasted', 17.49], ['gh', 11.34], ['Prepared context', 8.37]];
  const narrow = W < 520, lab = narrow ? 0 : 136, numW = 64, span = W - lab - numW - 10, rowH = narrow ? 62 : 40;
  svg.innerHTML = ''; sizeSvg(svg, W, (rows.length - 1) * rowH + (narrow ? 48 : 32));
  rows.forEach(([name, usd], i) => {
    const y = i * rowH, last = i === rows.length - 1, by = narrow ? y + 24 : y + 8;
    txt(svg, 0, narrow ? y + 15 : y + 25, name, { fill: last ? C.ink : C.ink2, 'font-size': 14, 'font-weight': last ? 500 : 400, class: name === 'gh' ? 'mono' : '' });
    el('rect', { x: lab, y: by, width: usd / 17.49 * span, height: 24, rx: 2, fill: last ? C.ink2 : '#4a4e54' }, svg);
    txt(svg, W, narrow ? y + 41 : y + 25, '$' + usd.toFixed(2), { fill: last ? C.ink : C.ink2, 'font-size': 15, 'font-weight': 600, 'text-anchor': 'end' });
  });
}

/* Technique 1: each post a run of squares, one per 10 tokens. */
function drawPosts() {
  const svg = document.querySelector('svg.kept'), info = document.querySelector('[data-info]'), W = widthOf(svg);
  const pitch = 10, s = 8, cols = Math.floor((W + pitch - s) / pitch), narrow = W < 520;
  const rest = info.dataset.rest ??= info.innerHTML;
  svg.innerHTML = '';
  let y = 0;
  const groups = [];
  DATA.threads.forEach((th, ti) => {
    const posts = th.posts;
    if (ti) y += 26;
    const kept = posts.reduce((a, p) => a + p.kept, 0), tot = posts.reduce((a, p) => a + p.tokens, 0);
    txt(svg, 0, y + 15, `#${th.n}`, { fill: C.ink, 'font-size': 14, 'font-weight': 600, class: 'mono' });
    txt(svg, 58, y + 15, th.role, { fill: C.ink3, 'font-size': 13 });
    txt(svg, narrow ? 0 : W, y + (narrow ? 35 : 15), `${fmt(kept)} of ${fmt(tot)} tokens kept`, { fill: kept === tot ? C.ink : C.ink2, 'font-size': 13, 'text-anchor': narrow ? 'start' : 'end' });
    y += narrow ? 46 : 26;
    let c = 0, r = 0;
    posts.forEach(p => {
      const n = Math.max(1, Math.round(p.tokens / 10)), k = p.status === 'omitted' ? 0 : Math.max(1, Math.round(p.kept / 10));
      const say = p.status === 'full' ? 'kept whole' : p.status === 'short' ? `cut to its first line: ${p.kept} of ${p.tokens} tokens kept` : `left out, ${p.tokens} tokens`;
      const what = p.kind === 'opened' ? 'opening post' : p.kind.replace('_', ' ');
      const g = el('g', { class: 'post', role: 'button', tabindex: groups.length ? -1 : 0, 'aria-label': `${p.addr}, ${what} by ${p.actor}, ${p.at}: ${say}. ${p.first}` }, svg);
      for (let j = 0; j < n; j++) {
        if (c >= cols) { c = 0; r++; }
        el('rect', { x: c * pitch - 1, y: y + r * pitch - 1, width: pitch, height: pitch, fill: 'transparent' }, g);
        el('rect', { class: 'sq', x: c * pitch, y: y + r * pitch, width: s, height: s, rx: 1.5, fill: j < k ? C.teal : C.out }, g);
        c++;
      }
      c++;
      g._show = () => { groups.forEach(q => q.setAttribute('opacity', q === g ? 1 : 0.25)); info.innerHTML = `<code>${esc(p.addr)}</code> · ${what} by ${esc(p.actor)}, ${p.at} · ${say}<br><span class="q">${esc(p.first)}</span>`; };
      g.addEventListener('mouseenter', g._show); g.addEventListener('click', g._show);
      g.addEventListener('focus', () => { groups.forEach(q => q.setAttribute('tabindex', q === g ? 0 : -1)); g._show(); });
      g.addEventListener('keydown', e => {
        const i = groups.indexOf(g), to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: groups.length - 1 }[e.key];
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); g._show(); return; }
        if (to === undefined) return;
        e.preventDefault();
        groups[Math.max(0, Math.min(groups.length - 1, to))].focus();
      });
      groups.push(g);
    });
    y += (r + 1) * pitch - (pitch - s);
  });
  // Leaving the figure shows the focused post again, or the default line.
  const settle = to => {
    const held = groups.find(q => q === to || q === document.activeElement);
    if (held) { held._show(); return; }
    groups.forEach(q => q.setAttribute('opacity', 1)); info.innerHTML = rest;
  };
  svg.addEventListener('mouseleave', () => settle(null));
  svg.addEventListener('focusout', e => settle(e.relatedTarget));
  sizeSvg(svg, W, y);
}

/* Technique 2: one point per log line; the fold leaves the teal ones. */
let logSel = 0;
function drawLogs() {
  const svg = document.querySelector('svg.logs'), W = widthOf(svg);
  const pitch = 7, cols = Math.floor(W / pitch), narrow = W < 520;
  svg.innerHTML = '';
  let y = 0;
  const outs = [];
  DATA.logs.forEach((lg, li) => {
    const rows = Math.ceil(lg.lines / cols);
    const g = el('g', { style: 'cursor:pointer' }, svg);
    txt(g, 0, y + 15, lg.name, { fill: C.ink, 'font-size': 14, 'font-weight': 600 });
    txt(g, narrow ? 0 : W, y + (narrow ? 35 : 15), `${fmt(lg.lines)} lines → ${lg.shown}${lg.counted ? ` + ${lg.counted} counted` : ''} · ${fmt(lg.raw_tokens)} → ${fmt(lg.excerpt_tokens)} tokens`, { fill: C.ink3, 'font-size': 13, 'text-anchor': narrow ? 'start' : 'end' });
    const gy = y + (narrow ? 50 : 30);
    [...lg.status].forEach((s, j) => {
      const cx = (j % cols) * pitch + pitch / 2, cy = gy + Math.floor(j / cols) * pitch + pitch / 2;
      if (s === 's') el('circle', { cx, cy, r: 2.9, fill: C.teal }, g);
      else if (s === 'c') el('circle', { cx, cy, r: 2.4, fill: 'none', stroke: C.teal, 'stroke-width': 1.3 }, g);
      else outs.push(el('circle', { cx, cy, r: 2.1, fill: C.out }, g));
    });
    g.addEventListener('click', () => pickLog(li));
    y = gy + rows * pitch + 26;
  });
  y -= 26;
  sizeSvg(svg, W, y);
  if (!svg._played) onView(svg, inst => {
    svg._played = true;
    if (inst) return;
    // Every line starts lit; the ones the document leaves out fade back.
    const now = [...svg.querySelectorAll('circle')].filter(c => c.getAttribute('fill') === C.out);
    now.forEach(c => c.setAttribute('fill', C.ink3));
    setTimeout(() => animate(900, p => { const k = ease(p); now.forEach(c => c.setAttribute('fill', k >= 1 ? C.out : mix(C.ink3, C.out, k))); }), 250);
  });
}
function mix(a, b, t) {
  const h = s => [1, 3, 5].map(i => parseInt(s.slice(i, i + 2), 16));
  const [x, y] = [h(a), h(b)];
  return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, '0')).join('');
}
function pickLog(i) {
  logSel = i;
  document.querySelectorAll('[data-log]').forEach(b => b.setAttribute('aria-pressed', +b.dataset.log === i));
  const box = document.querySelector('[data-excerpt]');
  box.innerHTML = DATA.logs[i].excerpt.split('\n').map(l => {
    const e = esc(l) || ' ';
    if (/^\[\.\.\. /.test(l)) return `<div class="ln fold">${e}</div>`;
    if (/##\[error\]|error|FAIL/i.test(l)) return `<div class="ln err">${e}</div>`;
    return `<div class="ln">${e}</div>`;
  }).join('');
  box.scrollTop = 0;
}

/* Technique 3: the file as a strip of its functions. */
function drawFile() {
  const svg = document.querySelector('svg.file'), W = widthOf(svg), a = DATA.anchor;
  const top = 30, h = 28, x = L => (L - 1) / a.lines * W;
  svg.innerHTML = '';
  const H = top + h + 52;
  sizeSvg(svg, W, H);
  a.funcs.forEach(([s, e], i) => el('rect', { x: x(s), y: top, width: Math.max(1, x(e) - x(s) - 0.5), height: h, fill: i % 2 ? '#2e3136' : '#3a3d42' }, svg));
  const hit = a.funcs.find(([s, e]) => s <= a.line && a.line <= e);
  el('rect', { x: x(hit[0]), y: top - 4, width: x(hit[1]) - x(hit[0]), height: h + 8, fill: C.teal, rx: 2 }, svg);
  const lx = x(a.line);
  el('line', { x1: lx, x2: lx, y1: 6, y2: top + h + 6, stroke: C.ink, 'stroke-width': 1.5 }, svg);
  const flip = lx > W - 170;
  txt(svg, lx + (flip ? -7 : 7), 16, 'line 658, from the log', { fill: C.ink, 'font-size': 13, 'text-anchor': flip ? 'end' : 'start' });
  const fx = x(hit[0]), right = fx > W - 300;
  txt(svg, right ? W : fx, top + h + 26, hit[2], { fill: C.ink, 'font-size': 14, 'font-weight': 600, class: 'mono', 'text-anchor': right ? 'end' : 'start' });
  txt(svg, right ? W : fx, top + h + 46, `lines ${hit[0]}–${hit[1]}, the function to open`, { fill: C.ink3, 'font-size': 13, 'text-anchor': right ? 'end' : 'start' });
  if (!right && W - fx > 420) txt(svg, W, top + h + 26, `${a.funcs.length} functions, ${fmt(a.lines)} lines`, { fill: C.ink3, 'font-size': 13, 'text-anchor': 'end' });
  // The locations table
  const short = p => p.replace(/^modules\/caddyhttp\//, '…/').replace(/^caddytest\/integration\/caddyfile_adapt\//, 'caddytest/…/');
  const brk = s => esc(s).replace(/\//g, '/<wbr>').replace(/_/g, '_<wbr>');
  const diffs = DATA.locations.filter(l => l.kind === 'diff');
  const rows = DATA.locations.filter(l => l.kind !== 'diff');
  const html = rows.map(l => {
    const where = l.start ? `${brk(short(l.path))}:${l.start}-${l.end} <b>${esc(l.symbol)}</b>` : brk(short(l.path));
    return `<tr class="${l.start === hit[0] && /reverseproxy\.go$/.test(l.path) ? 'hit' : ''}"><td class="k">${l.kind}</td><td class="p">${where}</td></tr>`;
  }).join('');
  const names = diffs.map(l => l.path.split('/').pop());
  document.querySelector('[data-locs]').innerHTML = html + `<tr><td class="k">diff</td><td class="p">${diffs.length} files a linked pull request changed: ${brk(names.join(', '))}</td></tr>`;
}

/* Technique 4: events on a time line, with a cursor that snaps to events. */
let evIdx = 120;
function drawEvents() {
  const svg = document.querySelector('svg.events'), W = widthOf(svg), slider = document.querySelector('.slider'), info = document.querySelector('[data-evinfo]');
  const ev = DATA.events, T = ev.map(e => Date.parse(e.at)), t0 = T[0], t1 = T[T.length - 1];
  const order = ['8024', '8023', '8285', '8443'], lab = LAB(), rowH = 36, top = 26, x0 = lab, x1 = W - 8;
  const X = ms => x0 + (ms - t0) / (t1 - t0) * (x1 - x0);
  svg.innerHTML = '';
  const H = top + order.length * rowH;
  sizeSvg(svg, W, H);
  const day = s => new Date(s).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
  const ticks = [[t0, 'start'], [Date.parse('2026-10-01T00:00:00Z'), 'middle'], [Date.parse('2026-11-01T00:00:00Z'), 'middle'], [t1, 'end']];
  let lastX = -1e9;
  ticks.forEach(([ms, anchor], ti) => {
    if (X(ms) - lastX < 64 && ti < ticks.length - 1) return;
    lastX = X(ms);
    txt(svg, X(ms), 13, day(ms), { fill: C.ink3, 'font-size': 13, 'text-anchor': anchor });
  });
  order.forEach((n, i) => {
    const cy = top + i * rowH + rowH / 2;
    el('line', { x1: x0, x2: x1, y1: cy, y2: cy, stroke: C.line }, svg);
    txt(svg, 0, cy + 4.5, '#' + n, { fill: C.ink2, 'font-size': 13, class: 'mono' });
  });
  // Events close in time stack up and down, then step right, so none hide another.
  const bins = {};
  const dots = ev.map((e, j) => {
    const i = order.indexOf(e.t), x = X(T[j]), key = e.t + ':' + Math.round(x / 6);
    const k = bins[key] = (bins[key] || 0) + 1;
    const lane = [0, -1, 1, -2, 2][(k - 1) % 5], step = Math.floor((k - 1) / 5);
    return el('circle', { cx: x + (x > (x0 + x1) / 2 ? -1 : 1) * step * 5, cy: top + i * rowH + rowH / 2 + lane * 5.5, r: e.p ? 3.4 : 2.3, fill: C.again }, svg);
  });
  const cur = el('line', { y1: top - 6, y2: H + 14, stroke: C.ink, 'stroke-width': 1.3 }, svg);
  // The thumb is 16px wide: its centre runs from x0 to x1 when the track is 16px longer.
  slider.style.marginLeft = (x0 - 8) + 'px';
  slider.style.width = (x1 - x0 + 16) + 'px';
  const span = Math.round((t1 - t0) / 60000);
  slider.max = span;
  const minuteOf = j => Math.round((T[j] - t0) / 60000);
  const nearest = m => { let b = 0; T.forEach((t, j) => { if (Math.abs((t - t0) / 60000 - m) < Math.abs((T[b] - t0) / 60000 - m)) b = j; }); return b; };
  const update = () => {
    const c = evIdx;
    slider.value = minuteOf(c);
    const cx = X(T[c]);
    cur.setAttribute('x1', cx); cur.setAttribute('x2', cx);
    let newN = 0, newP = 0;
    dots.forEach((d, j) => { const after = j > c; d.setAttribute('fill', after ? C.blue : C.again); if (after) { newN++; if (ev[j].p) newP++; } });
    const when = new Date(T[c]).toLocaleDateString('en-US', { month: 'long', day: 'numeric', timeZone: 'UTC' });
    slider.setAttribute('aria-valuetext', `${when}, ${newN} events after it`);
    info.innerHTML = newN ? `An agent that last read on <b>${when}</b>, at <code>${esc(ev[c].a)}</code>, is sent the <b>${newN}</b> events after it, ${newP} of them written by people.`
      : `Nothing has happened since <code>${esc(ev[c].a)}</code>, the cursor the document ends with: an agent coming back is sent nothing.`;
  };
  slider.oninput = () => { evIdx = nearest(+slider.value); update(); };
  slider.onkeydown = e => {
    const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 10, PageDown: -10 }[e.key];
    if (step) { e.preventDefault(); evIdx = Math.max(0, Math.min(ev.length - 1, evIdx + step)); update(); }
    else if (e.key === 'Home' || e.key === 'End') { e.preventDefault(); evIdx = e.key === 'Home' ? 0 : ev.length - 1; update(); }
  };
  update();
}

/* Over the life of an issue: two medians. */
function drawLife() {
  const svg = document.querySelector('svg.life'), W = widthOf(svg);
  const rows = [['Reading the thread again each time', 21103, C.again], ['A first context, then only what changed', 2897, C.blue]];
  const rowH = 70, numW = 84, span = W - numW - 8;
  svg.innerHTML = ''; sizeSvg(svg, W, (rows.length - 1) * rowH + 50);
  rows.forEach(([name, n, col], i) => {
    const y = i * rowH;
    txt(svg, 0, y + 15, name, { fill: C.ink2, 'font-size': 14 });
    el('rect', { x: 0, y: y + 26, width: Math.max(3, n / 21103 * span), height: 24, rx: 2, fill: col }, svg);
    txt(svg, W, y + 46, fmt(n), { fill: C.ink, 'font-size': 22, 'font-weight': 600, 'text-anchor': 'end', 'letter-spacing': '-0.02em' });
  });
}

/* Results: an interval in each row, on one scale. */
function drawIntervals() {
  const lo = -60, hi = 0, W = 140, X = v => 6 + (v - lo) / (hi - lo) * (W - 12);
  document.querySelectorAll('table.res svg.ivs').forEach(svg => {
    svg.innerHTML = ''; svg.setAttribute('viewBox', `0 0 ${W} 22`);
    if (svg.hasAttribute('data-axis')) {
      [[-60, 'start'], [-30, 'middle'], [0, 'end']].forEach(([v, a]) => txt(svg, X(v) + (a === 'start' ? -6 : a === 'end' ? 6 : 0), 14, v === 0 ? '0' : '−' + Math.abs(v) + '%', { fill: C.ink3, 'font-size': 13, 'text-anchor': a }));
      return;
    }
    [-60, -30, 0].forEach(v => el('line', { x1: X(v), x2: X(v), y1: 2, y2: 20, stroke: v === 0 ? C.strong : C.line }, svg));
    el('line', { x1: X(+svg.dataset.a), x2: X(+svg.dataset.b), y1: 11, y2: 11, stroke: C.ink3, 'stroke-width': 2, 'stroke-linecap': 'round' }, svg);
    el('circle', { cx: X(+svg.dataset.v), cy: 11, r: 7, fill: C.ink }, svg);
  });
}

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

function drawAll() { drawRun(); drawStrips(); drawCost(); drawPosts(); drawLogs(); drawFile(); drawEvents(); drawLife(); drawIntervals(); }
function fail(error) {
  console.error(error);
  document.querySelectorAll('figure.fig[data-drawn]').forEach(fig => {
    const p = document.createElement('p');
    p.className = 'fig-fallback';
    p.innerHTML = `This figure did not load. Its data is in <a href="${SOURCE}">the record</a>.`;
    fig.querySelector('.fig-head').after(p);
  });
}
// The contents rail and the copy button work without the data.
spy();
wireCopy();
Promise.all([fetch(SOURCE).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }), document.fonts.ready]).then(([data]) => {
  DATA = data;
  drawDoc();
  drawAll();
  onView(document.querySelector('#run'), inst => playRun(inst));
  document.querySelectorAll('[data-log]').forEach(b => b.addEventListener('click', () => pickLog(+b.dataset.log)));
  pickLog(0);
  let w = innerWidth;
  addEventListener('resize', () => { if (Math.abs(innerWidth - w) < 2) return; w = innerWidth; drawAll(); });
}).catch(fail);
})();
