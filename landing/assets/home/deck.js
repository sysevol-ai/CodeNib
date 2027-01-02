// The hero's tiled answers (deck.css). One pane is big and its deciding
// numbers lift off it. Choosing a small pane swaps it with the big one; the
// numbers lift again from the new big pane. Pointing at a lifted number names
// the file it was read from; choosing the big pane or one of its numbers opens
// that answer in the System ADE below. The plane leans a little toward the
// pointer. Below 1024px the plane stands under the words instead of beside
// them (deck.css), smaller, and the panes it cannot show leave the tab order.
// A step under the plane, and the arrow keys on it, bring each of the twelve
// forward in turn, the ones off screen too.
const deck = document.querySelector(".deck");
const foot = document.querySelector(".deck-foot");
const data = JSON.parse(document.getElementById("deck-data")?.textContent || "null");
if (deck && foot && data) {
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const world = deck.querySelector(".deck-world");
  const stage = deck.querySelector(".deck-stage");
  const panes = [...deck.querySelectorAll(".deck-pane")];
  const top = deck.parentElement;
  const say = foot.querySelector(".deck-say");
  // A choice is said once to a screen reader; pointing at numbers is not.
  const heard = document.createElement("p");
  heard.className = "sr-status";
  heard.setAttribute("aria-live", "polite");
  foot.append(heard);
  const chevron = (d) =>
    `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="${d}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const step = document.createElement("div");
  step.className = "deck-step";
  step.innerHTML =
    `<button type="button" class="deck-prev" aria-label="Previous answer">${chevron("M10 3.5 5.5 8l4.5 4.5")}</button>` +
    `<span class="deck-n" aria-hidden="true"></span>` +
    `<button type="button" class="deck-next" aria-label="Next answer">${chevron("M6 3.5 10.5 8 6 12.5")}</button>`;
  foot.prepend(step);
  const count = step.querySelector(".deck-n");
  const layout = JSON.parse(deck.dataset.layout);
  // slots[i] is the pane in slot i; slot 0 is the big one.
  const slots = panes.slice();
  const big = () => slots[0];

  const text = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const touchy = matchMedia("(hover: none)");
  // At rest the caption says the answer in front, in the board's own words.
  const resting = (v = big().dataset.v) => {
    const d = data[v];
    const how = touchy.matches
      ? "Tap the big answer to open it in the board below; tap a lifted number to see the file it was read from."
      : "Click the big answer to open it in the board below; point at a lifted number to see the file it was read from.";
    return `Answers from recorded runs on an NVIDIA&nbsp;H100 PCIe. <b>${text(d.label)}:</b> ${text(d.short)} ${how}`;
  };
  let held = false;
  // Where a number was read: the recorded file, linked, and its place in the
  // experiment.json the board builds from it.
  const source = (src) => {
    const m = /^measurements\/([\w.-]+\.json) → experiment\.json · (.+)$/.exec(src);
    if (!m) return `Read from <code>${text(src)}</code>`;
    const url = `https://github.com/sysevol-ai/CodeNib/blob/main/desktop/examples/transpose/measurements/${m[1]}`;
    return `From the recorded runs in <a href="${url}" title="${text("experiment.json field " + m[2])}">${m[1]}</a>.`;
  };
  const name = (piece) => {
    held = !!piece;
    for (const p of deck.querySelectorAll(".deck-piece.is-named")) p.classList.remove("is-named");
    if (!piece) return void (say.innerHTML = resting());
    piece.classList.add("is-named");
    say.innerHTML = `<b>${text(piece.dataset.say)}</b> ${source(piece.dataset.src)}`;
  };

  // Where each slot sits, in pane units.
  const cellW = layout.cell,
    gap = layout.gap,
    small = cellW / 987,
    cellH = 772 * small;
  const at = ([c, r]) => [c * (cellW + gap), r * (cellH + gap)];
  const bigScale = (2 * cellW + gap) / 987;
  const where = (i) => (i === 0 ? [...at(layout.big), 0, bigScale] : [...at(layout.slots[i - 1]), 0, small]);
  const place = () => {
    count.textContent = `${panes.indexOf(big()) + 1} / ${panes.length}`;
    slots.forEach((p, i) => {
      const [x, y, z, s] = where(i);
      p.style.setProperty("--tx", x);
      p.style.setProperty("--ty", y);
      p.style.setProperty("--tz", z);
      p.style.setProperty("--ts", s);
      p.classList.toggle("is-big", i === 0);
      const pick = p.querySelector(".deck-pick");
      const d = data[p.dataset.v];
      pick.setAttribute("aria-label", i === 0 ? `${d.aria} Open it in the System ADE.` : `${d.aria} Bring it forward.`);
    });
  };

  // The big pane's lifted numbers, built for each answer.
  const asText = document.documentElement.dataset.lift === "text";
  let compact = false;
  const SMALL = 0.42;
  // How many screen pixels one pixel of a lifted piece is, once lifted.
  const size = (pane) => {
    const v = pane.dataset.v;
    for (const b of pane.querySelectorAll(".deck-piece.is-text")) {
      const box = data[v].pieces.find((q) => q.k === b.dataset.piece);
      b.style.setProperty("--x", box.x);
      b.style.setProperty("--y", box.y);
      b.style.setProperty("--w", box.w);
      const r = b.getBoundingClientRect();
      const g = parseFloat(b.style.getPropertyValue("--g")) || 1;
      const lifted = b.closest(".deck-pieces").classList.contains("is-low") ? g : 1;
      b.style.setProperty("--u", ((r.width / b.offsetWidth) * lifted).toFixed(3));
    }
    // The ratio takes the width its lines need, from its right edge; the
    // answer keeps the rest, 12px short of it.
    const a = pane.querySelector('.deck-piece.is-text[data-piece="answer"]');
    const q = pane.querySelector('.deck-piece.is-text[data-piece="ratio"]');
    if (a && !q) {
      // Across the pane, from just under its title bar, clear of the stem.
      a.style.setProperty("--x", 24);
      a.style.setProperty("--y", 36);
      a.style.setProperty("--w", 987 - 48);
      // A lifted number the card would reach stays in the picture.
      // (48px more: lifted toward the eye, both draw a little apart from their boxes.)
      const bottom = a.offsetTop + a.offsetHeight + 56;
      for (const piece of pane.querySelectorAll(".deck-piece:not(.is-text)")) {
        const st = piece.style;
        const y = +st.getPropertyValue("--y"),
          h = +st.getPropertyValue("--h"),
          g = parseFloat(st.getPropertyValue("--g")) || 1;
        const oy = parseFloat((st.getPropertyValue("--o") || "50% 50%").split(" ")[1]) / 100;
        if (y + oy * h * (1 - g) >= bottom) continue;
        if (piece.previousElementSibling?.classList.contains("deck-socket")) piece.previousElementSibling.remove();
        piece.remove();
      }
      if (!pane.querySelector('[data-piece="hbm"], [data-piece="conflicts"]')) pane.querySelector('.deck-shade[data-k="counters"]')?.remove();
    }
    if (!a || !q) return;
    const right = +q.style.getPropertyValue("--x") + +q.style.getPropertyValue("--w");
    const pad = parseFloat(getComputedStyle(q).paddingLeft) * 2;
    const need = Math.ceil(Math.max(+q.style.getPropertyValue("--w"), ...[...q.children].map((c) => c.scrollWidth + pad)));
    q.style.setProperty("--x", right - need);
    q.style.setProperty("--w", need);
    const ax = +a.style.getPropertyValue("--x");
    a.style.setProperty("--w", Math.min(+a.style.getPropertyValue("--w"), right - need - 12 - ax));
  };
  const lift = (pane, now) => {
    for (const p of panes) if (p !== pane) p.querySelector(".deck-pieces").replaceChildren();
    const layer = pane.querySelector(".deck-pieces");
    const v = pane.dataset.v;
    const img = `/assets/home/deck/${v}@2x.webp`;
    const face = pane.querySelector("img");
    if (face.getAttribute("src") !== img) face.src = img;
    pane.style.setProperty("--img", `url(${img})`);
    layer.replaceChildren();
    layer.classList.add("is-low");
    for (const shade of data[v].shades || []) {
      const s = document.createElement("span");
      s.className = "deck-shade";
      s.dataset.k = shade.k;
      s.style.cssText = `--x:${shade.x};--y:${shade.y};--w:${shade.w};--h:${shade.h}`;
      layer.append(s);
    }
    // On a small plane the answer carries its ratio: one card, not two.
    const unit = pane.getBoundingClientRect().width / pane.offsetWidth;
    compact = asText && unit < SMALL;
    const pieces = compact ? data[v].pieces.filter((p) => p.k !== "ratio") : data[v].pieces;
    pieces.forEach((p, i) => {
      const box = `--x:${p.x};--y:${p.y};--w:${p.w};--h:${p.h}`;
      const hole = document.createElement("span");
      hole.className = "deck-socket";
      hole.style.cssText = `${box};--i:${i}`;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "deck-piece";
      b.dataset.piece = p.k;
      b.dataset.say = p.say;
      b.dataset.src = p.src;
      // A number grows as it lifts, so it can be read off the leaning pane.
      b.style.cssText = `${box};--z:${p.z};--i:${i};--g:${p.g || 1};--o:${p.o || "50% 50%"}`;
      b.setAttribute("aria-label", `${p.say} Open it in the System ADE.`);
      if (p.noun) b.insertAdjacentHTML("beforeend", `<span class="deck-noun" aria-hidden="true">${text(p.noun)}</span>`);
      // In the text preview, the answer and its ratio lift as the board's own
      // words, set large enough to read on the leaning plane.
      if (asText && (p.k === "answer" || p.k === "ratio")) {
        const c = data[v].card || {};
        b.classList.add("is-text");
        b.innerHTML =
          p.k === "answer"
            ? `<span class="lt-q">${esc(c.q)}</span><span class="lt-a">${esc(c.a)}</span>${c.why ? `<span class="lt-why">${esc(c.why)}</span>` : ""}` +
              (compact ? `<span class="lt-row"><span class="lt-r">${esc(data[v].ratio)}</span><span class="lt-sub">${esc(c.sub || "")}</span></span>` : "")
            : `<span class="lt-r">${esc(data[v].ratio)}</span><span class="lt-sub">${(c.sub || "")
                .split(/ (?=at )/)
                .map((s) => `<span>${esc(s)}</span>`)
                .join("")}</span>`;
        // Its own type is large enough: it lifts without growing.
        b.style.setProperty("--g", "1.04");
      }
      layer.append(hole, b);
    });
    if (asText) size(pane);
    nouns(pane);
    if (deck.classList.contains("is-tiny") || getComputedStyle(deck).position !== "absolute") reach44(pane);
    if (now) return void layer.classList.remove("is-low");
    layer.getBoundingClientRect();
    requestAnimationFrame(() => layer.classList.remove("is-low"));
  };

  let turn = 0;
  const swap = (pane) => {
    const j = slots.indexOf(pane);
    if (j <= 0) return;
    const mine = ++turn;
    name(null);
    big().querySelector(".deck-pieces").classList.add("is-low");
    [slots[0], slots[j]] = [slots[j], slots[0]];
    place();
    fit();
    name(null);
    const d = data[pane.dataset.v];
    heard.textContent = `Answer ${panes.indexOf(pane) + 1} of ${panes.length}: ${d.label}. ${d.short}`;
    card(pane.dataset.v);
    if (frame?.getAttribute("src")) follow(pane.dataset.v);
    if (still.matches) return lift(pane, true);
    setTimeout(() => mine === turn && lift(pane), 520);
  };

  // Scale the plane to the room right of the words: the big pane, and the
  // ratio that lifts past it, stay on screen; the small panes may run off.
  const words = [".hero h1", ".hero .lede", ".hero-ctas", ".hero-note"].map((s) => document.querySelector(s)).filter(Boolean);
  // Laying the hero out clears its height to measure it; the page must not
  // keep its place by scrolling while it does (Chromium's scroll anchoring
  // would carry the reader down the page).
  // And it is measured at the plane's resting lean, not wherever the pointer
  // has turned it, so the same answer always lays out the same way.
  const fit = () => {
    const root = document.documentElement.style;
    root.overflowAnchor = "none";
    const lean = ["--rx", "--ry"].map((k) => world.style.getPropertyValue(k));
    world.style.removeProperty("--rx");
    world.style.removeProperty("--ry");
    try {
      fit_();
    } finally {
      ["--rx", "--ry"].forEach((k, i) => lean[i] && world.style.setProperty(k, lean[i]));
      requestAnimationFrame(() => root.removeProperty("overflow-anchor"));
    }
  };
  const fit_ = () => {
    deck.classList.remove("is-narrow", "is-tiny");
    deck.style.removeProperty("--k");
    deck.style.removeProperty("height");
    stage.style.removeProperty("left");
    for (const s of ["left", "top", "bottom"]) foot.style.removeProperty(s);
    top.style.removeProperty("min-height");
    if (getComputedStyle(deck).display === "none") return;
    if (getComputedStyle(deck).position !== "absolute") return under();
    const box = deck.getBoundingClientRect();
    const edge = Math.max(...words.map((el) => el.getBoundingClientRect().right)) + 40 - box.left;
    if (stage.offsetLeft < edge) stage.style.left = edge + "px";
    const left = stage.getBoundingClientRect().left;
    const [bx] = at(layout.big);
    // The scale moves in steps, so resizing the window does not keep
    // resizing the plane, and the page below it stays put between steps.
    const room = (innerWidth - left - 24) / (bx + 987 * bigScale + layout.lift);
    let k = STEPS.find((s) => s <= room),
      shift = false;
    if (!k) {
      // Short of room, the column left of the big pane goes under the words,
      // so the big pane starts where the words end.
      k = STEPS.find((s) => s <= (innerWidth - left - 24) / (987 * bigScale + layout.lift));
      if (!k) return void deck.classList.add("is-narrow");
      shift = true;
    }
    // And the plane, its numbers and their caption end above the window's
    // bottom on the first screen, down to the step where tags still read.
    // A step that does not raise the caption (the words above it hold it
    // down) is not taken.
    const base = stage.offsetLeft;
    const at_ = (s) => {
      stage.style.left = (shift ? base - Math.round(bx * s) : base) + "px";
      lay(s, box, edge);
      return foot.getBoundingClientRect().bottom + scrollY;
    };
    let was = Infinity,
      last = k;
    for (const s of STEPS.filter((s) => s <= k)) {
      const end = at_(s);
      if (end <= innerHeight - 16) break;
      if (end >= was - 1) {
        at_(last);
        break;
      }
      [was, last] = [end, s];
    }
  };
  const lay = (k, box, edge) => {
    for (const s of ["left", "top", "bottom"]) foot.style.removeProperty(s);
    top.style.removeProperty("min-height");
    deck.style.setProperty("--k", k.toFixed(3));
    deck.classList.toggle("is-tight", k <= 0.66);
    // Measure where the big pane comes to rest, without its move.
    const p = big();
    const moving = p.style.transition;
    p.style.transition = "none";
    let r = p.getBoundingClientRect();
    // The tilt brings the pane's lower left corner toward the words: keep 32px.
    const clear = edge + box.left - 40 + 32 - r.left;
    if (clear > 0) {
      stage.style.left = stage.offsetLeft + Math.ceil(clear) + "px";
      r = p.getBoundingClientRect();
    }
    const from = top.getBoundingClientRect();
    const low = Math.max(r.bottom, lowest(p), ...[...p.querySelectorAll(".deck-piece")].map((e) => e.getBoundingClientRect().bottom)) - from.top;
    // A small pane's tag under the words is left out.
    const words_ = edge + box.left;
    for (const q of panes) {
      const t = q.querySelector(".deck-tag").getBoundingClientRect();
      q.classList.toggle("is-under", q !== p && t.left + t.width / 4 < words_);
      // A pane wholly under the words, or past the window's edge, can be
      // neither seen nor chosen.
      const s = q.getBoundingClientRect();
      show(q, s);
      hide(q, q !== p && (s.right < words_ + 8 || s.left > innerWidth - 24));
    }
    p.style.transition = moving;
    if (asText) {
      if ((p.getBoundingClientRect().width / p.offsetWidth < SMALL) !== compact && p.querySelector(".deck-piece")) lift(p, true);
      size(p);
    }
    clip();
    nouns(p);
    foot.style.left = Math.round(Math.max(r.left, words_) - from.left) + "px";
    roomy();
    if (low + 24 > foot.offsetTop) {
      foot.style.top = Math.round(low + 24) + "px";
      foot.style.bottom = "auto";
      top.style.minHeight = Math.round(low + 24 + foot.offsetHeight + 8) + "px";
    }
  };
  const STEPS = [0.9, 0.82, 0.74, 0.66, 0.58];
  // The lowest any answer's numbers reach once lifted, measured with unseen
  // stand-ins in the big pane: the step under the plane, and the page below
  // it, stay put whichever answer is in front.
  const lowest = (p) => {
    const probe = document.createElement("span");
    probe.className = "deck-pieces";
    probe.style.visibility = "hidden";
    for (const d of Object.values(data))
      for (const q of d.pieces) {
        const s = document.createElement("span");
        s.className = "deck-piece";
        s.style.cssText = `--x:${q.x};--y:${q.y};--w:${q.w};--h:${q.h};--z:${q.z};--i:0;--g:${q.g || 1};--o:${q.o || "50% 50%"};transition:none`;
        probe.append(s);
      }
    p.append(probe);
    const bottom = Math.max(...[...probe.children].map((e) => e.getBoundingClientRect().bottom));
    probe.remove();
    return bottom;
  };
  // And the caption keeps the height of its longest words, at rest or naming
  // a number, so it does not move what is under it either.
  let roomyAt = "";
  const roomy = () => {
    const at = `${say.getBoundingClientRect().width}|${touchy.matches}|${document.fonts?.status}`;
    if (at === roomyAt) return;
    roomyAt = at;
    const keep = say.innerHTML;
    say.style.minHeight = "0px";
    let tall = 0;
    for (const v of Object.keys(data)) {
      say.innerHTML = resting(v);
      tall = Math.max(tall, say.offsetHeight);
      for (const q of data[v].pieces) {
        say.innerHTML = `<b>${text(q.say)}</b> ${source(q.src)}`;
        tall = Math.max(tall, say.offsetHeight);
      }
    }
    say.innerHTML = keep;
    say.style.minHeight = tall + "px";
  };
  const hide = (q, gone) => {
    q.classList.toggle("is-gone", gone);
    q.querySelector(".deck-pick").tabIndex = gone ? -1 : 0;
  };
  // A small pane's picture loads once any of it is on screen.
  const show = (q, s) => {
    const img = q.querySelector("img[data-src]");
    if (img && s.right > 0 && s.left < innerWidth && s.bottom > 0) {
      img.src = img.dataset.src;
      img.removeAttribute("data-src");
    }
  };
  // The window's edge may cut a small pane, never its tag. A tag that would
  // be cut gathers at its pane's left; if it is still cut, the pane stays a
  // picture, neither read nor chosen. Panes on the move are measured again
  // where they come to rest.
  const reach = (q) => Math.max(...[...q.querySelector(".deck-tag").children].map((c) => c.getBoundingClientRect().right));
  // Safari paints text on the leaning plane up to 46px right of where it
  // measures it (Chromium paints it where it measures it), so keep the tags
  // that much further from the window's edge there.
  const safari = /AppleWebKit/.test(navigator.userAgent) && !/Chrome\/|Chromium\//.test(navigator.userAgent);
  const clip = () => {
    const p = big();
    // Measured: up to 21px at 1440 and 1288, 46px at 1000.
    const edge = innerWidth - 24 - (safari ? (innerWidth >= 1200 ? 28 : 56) : 0);
    for (const q of panes) {
      const tag = q.querySelector(".deck-tag");
      if (q.classList.contains("is-cut")) hide(q, false);
      q.classList.remove("is-edge", "is-cut");
      tag.style.removeProperty("padding-right");
      if (q === p || q.classList.contains("is-gone") || q.classList.contains("is-under") || deck.classList.contains("is-tiny")) continue;
      if (reach(q) <= edge) continue;
      // Wrap the tag within the part of the pane on screen.
      const was = tag.getBoundingClientRect().height;
      q.classList.add("is-edge");
      const r = tag.getBoundingClientRect();
      const unit = r.width / tag.offsetWidth;
      const pad = parseFloat(getComputedStyle(tag).paddingLeft);
      tag.style.paddingRight = Math.max(pad, (r.right - edge + 4) / unit) + "px";
      // Two thirds of a small pane, the most a tag may cover of its picture,
      // or as much as it covered before it wrapped: Safari keeps its tags
      // further from the edge, and a wrap that adds no line must not cost it
      // a pane that Chromium shows.
      const tall = tag.getBoundingClientRect().height > Math.max(q.getBoundingClientRect().height * 0.68, was + 2);
      if (reach(q) <= edge && !tall) continue;
      q.classList.add("is-cut");
      hide(q, true);
    }
  };
  world.addEventListener("transitionend", (e) => {
    if (e.propertyName === "transform" && e.target.classList.contains("deck-pane")) clip();
  });
  // Below 1024px: the plane under the words, from the text's left edge, as
  // large as the window lets the big pane and its lifted numbers be.
  const under = () => {
    deck.style.removeProperty("height");
    const box = deck.getBoundingClientRect();
    const inner = document.querySelector(".hero-top > .wrap");
    const from = inner.getBoundingClientRect().left + parseFloat(getComputedStyle(inner).paddingLeft);
    stage.style.left = Math.round(from - box.left) + "px";
    const room = (innerWidth - from - 16) / (987 * bigScale + layout.lift);
    const k = [...STEPS, 0.5, 0.44, 0.38, 0.32].find((s) => s <= room) ?? 0.32;
    deck.style.setProperty("--k", k.toFixed(3));
    deck.classList.toggle("is-tight", k <= 0.66);
    deck.classList.toggle("is-tiny", k < 0.58);
    const p = big();
    const moving = p.style.transition;
    p.style.transition = "none";
    const r = p.getBoundingClientRect();
    const low = Math.max(r.bottom, lowest(p), ...[...p.querySelectorAll(".deck-piece")].map((e) => e.getBoundingClientRect().bottom));
    for (const q of panes) {
      q.classList.remove("is-under");
      const s = q.getBoundingClientRect();
      show(q, s);
      const seen = Math.min(s.right, innerWidth) - Math.max(s.left, 0);
      // Where the panes are thumbnails with no tag, one the edge cuts is not
      // offered, and none is a Tab stop: Prev and Next step through them all.
      const tiny = deck.classList.contains("is-tiny");
      hide(q, q !== p && seen < s.width * (tiny ? 0.9 : 0.5));
      if (tiny && q !== p) q.querySelector(".deck-pick").tabIndex = -1;
    }
    p.style.transition = moving;
    if (asText) {
      if ((p.getBoundingClientRect().width / p.offsetWidth < SMALL) !== compact && p.querySelector(".deck-piece")) lift(p, true);
      size(p);
    }
    clip();
    reach44(p);
    nouns(p);
    roomy();
    deck.style.height = Math.round(low - box.top + 16) + "px";
  };
  // A noun on a lifted number reads at 14px on screen, whatever the scale.
  const nouns = (p) => {
    for (const piece of p.querySelectorAll(".deck-piece:has(.deck-noun)")) {
      const lifted = piece.closest(".deck-pieces").classList.contains("is-low") ? parseFloat(piece.style.getPropertyValue("--g")) || 1 : 1;
      const unit = (piece.getBoundingClientRect().width / piece.offsetWidth) * lifted || 1;
      piece.style.setProperty("--u", unit.toFixed(3));
    }
  };
  // A lifted number a finger can hit: at least 44px each way on screen.
  const reach44 = (p) => {
    for (const piece of p.querySelectorAll(".deck-piece")) {
      const r = piece.getBoundingClientRect();
      // Its box on screen is wider than the leaning shape, so size it by
      // its own width and height at the plane's scale.
      const unit = r.width / piece.offsetWidth || 1;
      piece.style.setProperty("--hx", Math.max(0, (48 - piece.offsetWidth * unit) / 2 / unit).toFixed(1));
      piece.style.setProperty("--hy", Math.max(0, (48 - piece.offsetHeight * unit) / 2 / unit).toFixed(1));
    }
  };
  deck.classList.add("is-pending");
  place();
  fit();
  name(null);
  addEventListener("resize", fit, { passive: true });
  // The caption's longest words are measured in the page's own type.
  document.fonts?.ready.then(() => fit());

  // Show the plane once the big pane has drawn; then its numbers lift.
  const face = big().querySelector("img");
  const shown = () =>
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        deck.classList.remove("is-pending");
        fit();
        if (still.matches) lift(big(), true);
        else setTimeout(() => lift(big()), 450);
      }),
    );
  if (face.complete && face.naturalWidth) shown();
  else if (face.complete) deck.classList.add("is-failed");
  else {
    face.addEventListener("load", shown, { once: true });
    face.addEventListener("error", () => deck.classList.add("is-failed"), { once: true });
  }

  // A finger has no hover: its first tap on a number names it, the second
  // opens it, and lifting the finger does not clear it.
  // Safari follows a tap with mouse events of its own, and when the page then
  // scrolls they leave the deck as a mouse would; for a second after a touch,
  // mouse hover means nothing.
  let touched = -1e9;
  const pointed = (e) => e.pointerType !== "touch" && performance.now() - touched > 1000;
  // Whether the number was already named when the finger came down.
  let tapped = false,
    named = false;
  deck.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "touch") touched = performance.now();
    tapped = e.pointerType === "touch";
    named = !!e.target.closest(".deck-piece")?.classList.contains("is-named");
  });
  // A tap focuses the number without scrolling to it: Safari places a number
  // on the leaning plane wrongly, and scrolled the page to reach it.
  deck.addEventListener("mousedown", (e) => {
    const piece = e.target.closest(".deck-piece");
    if (!piece || performance.now() - touched > 1000) return;
    e.preventDefault();
    piece.focus({ preventScroll: true });
  });
  // A named number's caption links the file it was read from, so it stays a
  // moment after the pointer leaves the number, and while the pointer is on
  // the caption or its link has focus.
  let leaving = 0;
  const later = () => {
    clearTimeout(leaving);
    leaving = setTimeout(() => name(null), 500);
  };
  let crossing = 0;
  deck.addEventListener("pointerover", (e) => {
    if (!pointed(e)) return;
    clearTimeout(crossing);
    const piece = e.target.closest(".deck-piece");
    if (!piece) return void later();
    clearTimeout(leaving);
    if (!held || piece.classList.contains("is-named")) return void name(piece);
    crossing = setTimeout(() => name(piece), 160);
  });
  deck.addEventListener("pointerleave", (e) => {
    clearTimeout(crossing);
    if (pointed(e)) later();
  });
  foot.addEventListener("pointerenter", (e) => pointed(e) && clearTimeout(leaving));
  foot.addEventListener("pointerleave", (e) => pointed(e) && later());
  deck.addEventListener("focusin", (e) => {
    clearTimeout(leaving);
    name(e.target.closest(".deck-piece"));
  });
  deck.addEventListener("focusout", (e) => foot.contains(e.relatedTarget) || name(null));
  foot.addEventListener("focusout", (e) => deck.contains(e.relatedTarget) || foot.contains(e.relatedTarget) || name(null));
  const stepBy = (d) => swap(panes[(panes.indexOf(big()) + d + panes.length) % panes.length]);
  step.querySelector(".deck-prev").addEventListener("click", () => stepBy(-1));
  step.querySelector(".deck-next").addEventListener("click", () => stepBy(1));
  const arrows = (e) => {
    const at = panes.indexOf(big());
    const d = { ArrowLeft: -1, ArrowRight: 1, Home: -at, End: panes.length - 1 - at }[e.key];
    if (d === undefined || e.altKey || e.metaKey || e.ctrlKey) return;
    e.preventDefault();
    if (!d) return;
    const fromPane = !!e.target.closest(".deck-pane");
    stepBy(d);
    if (fromPane) big().querySelector(".deck-pick").focus({ preventScroll: true });
  };
  deck.addEventListener("keydown", arrows);
  step.addEventListener("keydown", arrows);
  for (const p of panes) {
    p.querySelector(".deck-pick").addEventListener("click", () => (p === big() ? open(p.dataset.v, "") : swap(p)));
    // Fetch the sharp image before the click lands.
    p.addEventListener("pointerenter", () => (new Image().src = `/assets/home/deck/${p.dataset.v}@2x.webp`), { once: true });
  }
  deck.addEventListener("click", (e) => {
    const piece = e.target.closest(".deck-piece");
    if (!piece) return;
    if (tapped && !named) return void name(piece);
    open(big().dataset.v, piece.dataset.piece);
  });

  // Open the same answer in the System ADE below, at the size or the counter
  // the number came from.
  // Where the board is a picture, the answer below is drawn as text and stems;
  // it shows the answer chosen here. Kept in step with card() in the script
  // that writes the page, which draws padded.cu's.
  const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  const card = (v) => {
    const el = document.querySelector(".sysade-card");
    const c = data[v]?.card;
    if (!el || !c) return;
    const grid = c.grid.map(([y, t]) => `<span class="sc-grid${t === "1×" ? " is-one" : ""}" style="--y:${y}%"><span>${t}</span></span>`).join("");
    const stems = c.stems.map(([x, lo, hi, up, verdict], i) => `<i class="sc-stem${up ? " is-up" : ""}${i === c.at ? " is-at" : ""}" data-verdict="${verdict}" style="--x:${x}%;--a:${lo}%;--b:${hi}%"></i>`).join("");
    const sizes = c.sizes.map(([x, s, at]) => `<span class="${at ? "is-at" : ""}" style="--x:${x}%">${s}</span>`).join("");
    const why = c.why ? `<p class="sc-why">${esc(c.why)}</p>` : "";
    el.innerHTML =
      `<p class="sc-q">${esc(c.q)}</p><p class="sc-a">${esc(c.a)}</p>${why}` +
      `<p class="sc-r"><b>${esc(data[v].ratio)}</b> <span>${esc(c.sub)}</span></p>` +
      `<div class="sc-plot" role="img" aria-label="${esc(c.plot)}">${grid}${stems}</div>` +
      `<p class="sc-sizes" aria-hidden="true">${sizes}</p>`;
  };
  // The board below shows the answer in front of the hero: when it loads,
  // whenever the front changes, and when an answer is opened.
  const frame = document.querySelector(".sysade-frame iframe");
  const ready = async () => {
    if (!frame || !frame.getAttribute("src")) return null;
    for (let i = 0; i < 100; i++) {
      try {
        const doc = frame.contentDocument;
        // While the still is showing the frame is hidden and cannot take focus.
        if (frame.closest(".is-live") && doc?.querySelector(".ade-rail")) return doc;
      } catch {
        return null;
      }
      await new Promise((r) => setTimeout(r, 100));
    }
    return null;
  };
  let following = 0;
  // Kept in step with the answer in front, the board moves its own focus to
  // its headline; unless the visitor asked for the board, that focus, and the
  // scroll that comes with it, go back to where they were.
  const follow = async (v, what = "", keep = true) => {
    const mine = ++following;
    const doc = await ready();
    if (!doc || mine !== following) return null;
    const d = data[v];
    const tick = () => new Promise((r) => requestAnimationFrame(r));
    const had = document.activeElement,
      y = scrollY;
    const press = (b) => {
      b?.click();
      if (!keep || had === frame || document.activeElement !== frame) return;
      if (had && had !== document.body) had.focus({ preventScroll: true });
      else doc.activeElement?.blur();
      if (scrollY !== y) scrollTo({ top: y, behavior: "instant" });
    };
    press([...doc.querySelectorAll(".ade-rail button")].find((b) => b.textContent.startsWith(d.rail)));
    await tick();
    for (const [group, label] of Object.entries(d.set)) {
      if (mine !== following) return null;
      press([...doc.querySelectorAll(`[aria-label="${group}"] button`)].find((b) => b.textContent === label));
      await tick();
    }
    if (mine !== following) return null;
    if ((what === "bar" || what === "ratio") && d.at >= 0) press(doc.querySelectorAll(".ade-bars button")[d.at]);
    const view = doc.querySelector(".ade-overview");
    const target = what === "hbm" || what === "conflicts" ? doc.querySelector(".ade-path") : null;
    if (view) view.scrollTo({ top: target ? target.offsetTop - 120 : 0, behavior: "instant" });
    return doc;
  };
  // An open or a swap after the download began already waits for ready().
  // Starting another follow here would cancel its counter and keyboard focus.
  frame?.addEventListener("load", () => {
    if (!following) follow(big().dataset.v);
  });
  const open = async (v, what) => {
    card(v);
    // The caption goes back to rest now, not when focus leaves: its height
    // changes, and the page would move under the scroll.
    clearTimeout(leaving);
    name(null);
    const live = frame && getComputedStyle(frame).display !== "none";
    // On a wide screen the board itself comes into view, whole; on a narrow
    // one, its section, whose answer is drawn as text.
    const into = live ? document.querySelector(".sysade-frame") : document.getElementById("system");
    into.scrollIntoView({ behavior: still.matches ? "instant" : "smooth", block: "start" });
    // The keyboard goes where the page went: into the board, or to its
    // heading where the board is a picture.
    if (!live) return void document.getElementById("sysade-title")?.focus({ preventScroll: true });
    if (!frame.getAttribute("src")) frame.src = frame.dataset.src;
    if (await follow(v, what, false)) frame.focus({ preventScroll: true });
  };

  // Lean toward the pointer, a few degrees, while the hero is on screen and
  // no number is being read.
  if (!still.matches && matchMedia("(pointer: fine)").matches) {
    const base = { rx: 5, ry: 12 };
    let now = { ...base },
      aim = { ...base },
      frame = 0,
      near = true;
    const step = () => {
      if (held) return void (frame = 0);
      now.rx += (aim.rx - now.rx) * 0.08;
      now.ry += (aim.ry - now.ry) * 0.08;
      world.style.setProperty("--rx", now.rx.toFixed(2) + "deg");
      world.style.setProperty("--ry", now.ry.toFixed(2) + "deg");
      frame = Math.abs(aim.rx - now.rx) + Math.abs(aim.ry - now.ry) > 0.02 ? requestAnimationFrame(step) : 0;
    };
    addEventListener(
      "pointermove",
      (e) => {
        if (!near || held) return;
        aim = { rx: base.rx - (e.clientY / innerHeight - 0.5) * 4, ry: base.ry + (e.clientX / innerWidth - 0.5) * 6 };
        if (!frame) frame = requestAnimationFrame(step);
      },
      { passive: true },
    );
    new IntersectionObserver(([entry]) => (near = entry.isIntersecting)).observe(deck);
  }
}
