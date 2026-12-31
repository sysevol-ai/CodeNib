// The hero's tiled answers (deck.css). One pane is big and its deciding
// numbers lift off it. Choosing a small pane swaps it with the big one; the
// numbers lift again from the new big pane. Pointing at a lifted number names
// the file it was read from; choosing the big pane or one of its numbers opens
// that answer in the System ADE below. The plane leans a little toward the
// pointer.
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
  const resting = say.innerHTML;
  const layout = JSON.parse(deck.dataset.layout);
  // slots[i] is the pane in slot i; slot 0 is the big one.
  const slots = panes.slice();
  const big = () => slots[0];

  const text = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  let held = false;
  const name = (piece) => {
    held = !!piece;
    for (const p of deck.querySelectorAll(".deck-piece.is-named")) p.classList.remove("is-named");
    if (!piece) return void (say.innerHTML = resting);
    piece.classList.add("is-named");
    say.innerHTML = `<b>${text(piece.dataset.say)}</b> Read from <code>${text(piece.dataset.src)}</code>`;
  };

  // Where each slot sits, in pane units.
  const cellW = layout.cell,
    gap = layout.gap,
    small = cellW / 987,
    cellH = 772 * small;
  const at = ([c, r]) => [c * (cellW + gap), r * (cellH + gap)];
  const bigScale = (2 * cellW + gap) / 987;
  const where = (i) => (i === 0 ? [...at(layout.big), 0, bigScale] : [...at(layout.slots[i - 1]), 0, small]);
  const place = () =>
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

  // The big pane's lifted numbers, built for each answer.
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
    data[v].pieces.forEach((p, i) => {
      const box = `--x:${p.x};--y:${p.y};--w:${p.w};--h:${p.h}`;
      const hole = document.createElement("span");
      hole.className = "deck-socket";
      hole.style.cssText = box;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "deck-piece";
      b.dataset.piece = p.k;
      b.dataset.say = p.say;
      b.dataset.src = p.src;
      // A number grows as it lifts, so it can be read off the leaning pane.
      b.style.cssText = `${box};--z:${p.z};--i:${i};--g:${p.g || 1};--o:${p.o || "50% 50%"}`;
      b.setAttribute("aria-label", `${p.say} Open it in the System ADE.`);
      layer.append(hole, b);
    });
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
    if (still.matches) return lift(pane, true);
    setTimeout(() => mine === turn && lift(pane), 520);
  };

  // Scale the plane to the room right of the words: the big pane, and the
  // ratio that lifts past it, stay on screen; the small panes may run off.
  const words = [".hero h1", ".hero .lede", ".hero-ctas", ".hero-note"].map((s) => document.querySelector(s)).filter(Boolean);
  const fit = () => {
    deck.classList.remove("is-narrow");
    deck.style.removeProperty("--k");
    stage.style.removeProperty("left");
    for (const s of ["left", "top", "bottom"]) foot.style.removeProperty(s);
    top.style.removeProperty("min-height");
    if (getComputedStyle(deck).display === "none") return;
    const box = deck.getBoundingClientRect();
    const edge = Math.max(...words.map((el) => el.getBoundingClientRect().right)) + 40 - box.left;
    if (stage.offsetLeft < edge) stage.style.left = edge + "px";
    const left = stage.getBoundingClientRect().left;
    const [bx] = at(layout.big);
    // The scale moves in steps, so resizing the window does not keep
    // resizing the plane, and the page below it stays put between steps.
    const room = (innerWidth - left - 24) / (bx + 987 * bigScale + layout.lift);
    const steps = [0.9, 0.82, 0.74, 0.66, 0.58];
    let k = steps.find((s) => s <= room);
    if (!k) {
      // Short of room, the column left of the big pane goes under the words,
      // so the big pane starts where the words end.
      k = steps.find((s) => s <= (innerWidth - left - 24) / (987 * bigScale + layout.lift));
      if (!k) return void deck.classList.add("is-narrow");
      stage.style.left = stage.offsetLeft - Math.round(bx * k) + "px";
    }
    deck.style.setProperty("--k", k.toFixed(3));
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
    const low = Math.max(r.bottom, ...[...p.querySelectorAll(".deck-piece")].map((e) => e.getBoundingClientRect().bottom)) - from.top;
    // A small pane's tag under the words is left out.
    const words_ = edge + box.left;
    for (const q of panes) {
      const t = q.querySelector(".deck-tag").getBoundingClientRect();
      q.classList.toggle("is-under", q !== p && t.left + t.width / 4 < words_);
      // A pane wholly under the words can be neither seen nor chosen.
      const gone = q !== p && q.getBoundingClientRect().right < words_ + 8;
      q.classList.toggle("is-gone", gone);
      q.querySelector(".deck-pick").tabIndex = gone ? -1 : 0;
    }
    p.style.transition = moving;
    foot.style.left = Math.round(Math.max(r.left, words_) - from.left) + "px";
    if (low + 24 > foot.offsetTop) {
      foot.style.top = Math.round(low + 24) + "px";
      foot.style.bottom = "auto";
      top.style.minHeight = Math.round(low + 24 + foot.offsetHeight + 8) + "px";
    }
  };
  deck.classList.add("is-pending");
  place();
  fit();
  addEventListener("resize", fit, { passive: true });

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

  deck.addEventListener("pointerover", (e) => name(e.target.closest(".deck-piece")));
  deck.addEventListener("pointerleave", () => name(null));
  deck.addEventListener("focusin", (e) => name(e.target.closest(".deck-piece")));
  deck.addEventListener("focusout", () => name(null));
  for (const p of panes) {
    p.querySelector(".deck-pick").addEventListener("click", () => (p === big() ? open(p.dataset.v, "") : swap(p)));
    // Fetch the sharp image before the click lands.
    p.addEventListener("pointerenter", () => (new Image().src = `/assets/home/deck/${p.dataset.v}@2x.webp`), { once: true });
  }
  deck.addEventListener("click", (e) => {
    const piece = e.target.closest(".deck-piece");
    if (piece) open(big().dataset.v, piece.dataset.piece);
  });

  // Open the same answer in the System ADE below, at the size or the counter
  // the number came from.
  const open = async (v, what) => {
    document.getElementById("system").scrollIntoView({ behavior: still.matches ? "instant" : "smooth", block: "start" });
    const frame = document.querySelector(".sysade-frame iframe");
    if (!frame || getComputedStyle(frame).display === "none") return;
    if (!frame.getAttribute("src")) frame.src = frame.dataset.src;
    let doc = null;
    for (let i = 0; i < 100 && !doc; i++) {
      try {
        doc = frame.contentDocument?.querySelector(".ade-rail") ? frame.contentDocument : null;
      } catch {
        return;
      }
      if (!doc) await new Promise((r) => setTimeout(r, 100));
    }
    if (!doc) return;
    const d = data[v];
    const tick = () => new Promise((r) => requestAnimationFrame(r));
    [...doc.querySelectorAll(".ade-rail button")].find((b) => b.textContent.startsWith(d.rail))?.click();
    await tick();
    for (const [group, label] of Object.entries(d.set)) {
      [...doc.querySelectorAll(`[aria-label="${group}"] button`)].find((b) => b.textContent === label)?.click();
      await tick();
    }
    if ((what === "bar" || what === "ratio") && d.at >= 0) doc.querySelectorAll(".ade-bars button")[d.at]?.click();
    const view = doc.querySelector(".ade-overview");
    const target = what === "hbm" || what === "conflicts" ? doc.querySelector(".ade-path") : null;
    if (view) view.scrollTo({ top: target ? target.offsetTop - 120 : 0, behavior: "instant" });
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
