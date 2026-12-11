// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Plays the guard figure: one real change to Requests and the calls that carry
// it to each test that reaches it, as its Stop hook sent them to the agent,
// then what running those tests found. Direct callers hang from the change;
// the rest hang from a backbone through rebuild_auth() and resolve_redirects().
// Lines are drawn from where the dots sit, so they follow any layout. The list
// reads complete without JavaScript and for readers who ask for less motion.
const NS = "http://www.w3.org/2000/svg";
const ACCENT = "#8ab4f8";
const root = document.querySelector("[data-guard]");

if (root) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const body = root.querySelector(".guard-body");
  const svg = root.querySelector(".guard-lines");
  const toggle = root.querySelector(".replay-toggle");
  const counter = root.querySelector("[data-count]");
  const change = root.querySelector('[data-node="change"]');
  const hops = ["rebuild", "resolve"].map((name) => root.querySelector(`[data-node="${name}"]`));
  const rows = [...root.querySelectorAll(".guard-set li")];
  const direct = rows.filter((row) => row.dataset.via === "change");
  const through = rows.filter((row) => row.dataset.via === "resolve");
  const failing = rows.find((row) => row.classList.contains("is-fail"));

  // Each segment: where it runs, when it starts, how long it draws, which
  // way it bends, and the test it reaches, if any.
  const plan = [];
  let at = 300;
  let previous = change;
  for (const row of direct) {
    plan.push({ from: previous, to: row, start: at, draw: 300, bend: "vh", row });
    at += 240;
    previous = row;
  }
  at = 300;
  plan.push({ from: change, to: hops[0], start: at, draw: 560, bend: "vh" });
  at += 560;
  plan.push({ from: hops[0], to: hops[1], start: at, draw: 360, bend: "hv" });
  at += 360;
  previous = hops[1];
  through.forEach((row, index) => {
    const draw = index ? 300 : 440;
    plan.push({ from: previous, to: row, start: at, draw, bend: "hv", row });
    at += draw * 0.8;
    previous = row;
  });
  const reachedAt = Math.max(...plan.map((step) => step.start + step.draw));
  const resultAt = (index) => reachedAt + 400 + index * 110;
  const duration = resultAt(rows.length - 1) + 500;

  // The segments light runs along to the failing test after the replay.
  const failPath = (() => {
    const chain = [];
    let node = failing;
    while (node && node !== change) {
      const step = plan.find((item) => item.to === node);
      if (!step) break;
      chain.unshift(step);
      node = step.from;
    }
    return chain;
  })();

  let lines = [];
  let elapsed = 0;
  let startedAt = 0;
  let frame = 0;
  let playing = false;
  let started = false;
  let inView = false;
  let sparks = [];
  let nextSpark = 0;

  const make = (tag, attrs, parent) => {
    const element = document.createElementNS(NS, tag);
    for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, String(value));
    parent.append(element);
    return element;
  };

  // A node's dot, in the figure's own coordinates.
  const anchor = (element) => {
    const outer = body.getBoundingClientRect();
    const dot = element.querySelector(".guard-dot") || element;
    const box = dot.getBoundingClientRect();
    return { x: box.left + box.width / 2 - outer.left, y: box.top + box.height / 2 - outer.top };
  };

  // Straight when two dots share a column or a row; otherwise one rounded
  // corner, turning down first ("vh") or across first ("hv").
  const route = (a, b, bend) => {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    if (Math.abs(dx) < 8) return `M${a.x} ${a.y}V${b.y}`;
    if (Math.abs(dy) < 2) return `M${a.x} ${a.y}H${b.x}`;
    const r = Math.min(14, Math.abs(dx) / 2, Math.abs(dy) / 2);
    const sx = Math.sign(dx);
    const sy = Math.sign(dy);
    if (bend === "vh") return `M${a.x} ${a.y}V${b.y - sy * r}Q${a.x} ${b.y} ${a.x + sx * r} ${b.y}H${b.x}`;
    return `M${a.x} ${a.y}H${b.x - sx * r}Q${b.x} ${a.y} ${b.x} ${a.y + sy * r}V${b.y}`;
  };

  const layout = () => {
    const outer = body.getBoundingClientRect();
    svg.setAttribute("viewBox", `0 0 ${outer.width} ${outer.height}`);
    svg.setAttribute("width", outer.width);
    svg.setAttribute("height", outer.height);
    svg.replaceChildren();
    lines = plan.map((step) => {
      const d = route(anchor(step.from), anchor(step.to), step.bend);
      const glow = make("path", { d, fill: "none", stroke: ACCENT, "stroke-width": 6, "stroke-linecap": "round", opacity: 0 }, svg);
      const line = make("path", { d, fill: "none", stroke: "rgba(232,234,237,0.5)", "stroke-width": 1.25, "stroke-linecap": "round" }, svg);
      return { ...step, line, glow, length: line.getTotalLength() };
    });
    sparks = [];
    render();
  };

  const ease = (t) => 1 - (1 - Math.min(1, Math.max(0, t))) ** 3;

  const render = () => {
    for (const item of lines) {
      const t = ease((elapsed - item.start) / item.draw);
      const offset = (item.length * (1 - t)).toFixed(1);
      const fresh = elapsed >= item.start && elapsed < item.start + item.draw + 400;
      for (const path of [item.line, item.glow]) {
        path.setAttribute("stroke-dasharray", `${item.length} ${item.length}`);
        path.setAttribute("stroke-dashoffset", offset);
      }
      item.glow.setAttribute("opacity", t > 0 ? (fresh ? 0.3 : 0.1) : 0);
    }
    let reached = 0;
    for (const step of plan) {
      if (!step.row) continue;
      const on = elapsed >= step.start + step.draw;
      step.row.classList.toggle("is-reached", on);
      if (on) reached += 1;
    }
    counter.textContent = String(reached);
    hops.forEach((hop) => {
      const step = plan.find((item) => item.to === hop);
      hop.classList.toggle("is-reached", elapsed >= step.start + step.draw);
    });
    rows.forEach((row, index) => row.classList.toggle("has-result", elapsed >= resultAt(index)));
    root.classList.toggle("has-results", elapsed >= resultAt(0));
    root.classList.toggle("is-done", elapsed >= duration);
  };

  // After the replay, light keeps running from the change to the one test
  // that failed.
  const tickSparks = (now) => {
    if (!failPath.length || motion.matches || !inView || document.hidden || elapsed < duration) return false;
    const path = failPath.map((step) => lines.find((item) => item.to === step.to)).filter(Boolean);
    const total = path.reduce((sum, item) => sum + item.length, 0);
    if (now >= nextSpark && total) {
      const core = make("circle", { r: 2.4, fill: "#fff", opacity: 0 }, svg);
      const halo = make("circle", { r: 9, fill: ACCENT, opacity: 0 }, svg);
      sparks.push({ at: now, core, halo });
      nextSpark = now + 1600;
    }
    sparks = sparks.filter((spark) => {
      const run = (now - spark.at) * 0.14;
      if (run >= total) {
        spark.core.remove();
        spark.halo.remove();
        failing.animate([{ backgroundColor: "rgba(242,139,130,0.22)" }, { backgroundColor: "rgba(242,139,130,0.06)" }], { duration: 600, easing: "ease-out" });
        return false;
      }
      let along = run;
      for (const item of path) {
        if (along > item.length) {
          along -= item.length;
          continue;
        }
        const point = item.line.getPointAtLength(along);
        const fade = Math.min(1, run / 30, (total - run) / 30);
        for (const part of [spark.core, spark.halo]) {
          part.setAttribute("cx", point.x.toFixed(1));
          part.setAttribute("cy", point.y.toFixed(1));
        }
        spark.core.setAttribute("opacity", (0.95 * fade).toFixed(2));
        spark.halo.setAttribute("opacity", (0.18 * fade).toFixed(2));
        break;
      }
      return true;
    });
    return true;
  };

  const tick = (now) => {
    frame = 0;
    if (playing) {
      elapsed = Math.min(duration, now - startedAt);
      render();
      if (elapsed >= duration) {
        playing = false;
        root.dataset.playing = "false";
        toggle.textContent = "Replay";
      }
    }
    const ambient = tickSparks(now);
    if (playing || ambient) frame = requestAnimationFrame(tick);
  };
  const wake = () => {
    if (!frame) frame = requestAnimationFrame(tick);
  };

  const play = () => {
    started = true;
    playing = true;
    if (elapsed >= duration) elapsed = 0;
    startedAt = performance.now() - elapsed;
    root.dataset.playing = "true";
    toggle.textContent = "Pause";
    sparks.forEach((spark) => (spark.core.remove(), spark.halo.remove()));
    sparks = [];
    wake();
  };
  const pause = () => {
    playing = false;
    root.dataset.playing = "false";
    toggle.textContent = elapsed >= duration ? "Replay" : "Play";
  };

  const setMotion = () => {
    if (motion.matches) {
      pause();
      elapsed = duration;
      toggle.hidden = true;
      root.classList.remove("is-armed");
    } else {
      root.classList.add("is-armed");
      toggle.hidden = false;
      if (!started) elapsed = 0;
    }
    render();
    if (!motion.matches && inView && !started) play();
  };

  toggle.addEventListener("click", () => (playing ? pause() : play()));
  layout();
  setMotion();
  motion.addEventListener("change", setMotion);
  new ResizeObserver(() => layout()).observe(body);
  document.fonts?.ready.then(layout);
  new IntersectionObserver(
    (entries) => {
      inView = entries.some((entry) => entry.isIntersecting);
      if (inView && !started && !motion.matches) play();
      wake();
    },
    { threshold: 0.35 },
  ).observe(root);
  document.addEventListener("visibilitychange", wake);
}
