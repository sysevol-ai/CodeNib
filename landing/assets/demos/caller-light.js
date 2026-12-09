// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Light on the recorded caller figure, in the homepage field's terms: points
// on an 11px grid and light that runs along recorded calls. While the replay
// plays, a spark crosses each call as it is found. After it, light keeps
// flowing from the public methods down the recorded path to rebuild_auth(),
// and the points it passes over light up. Every name and line stays the
// recorded one; this only adds light. Nothing moves for readers who ask for
// less motion, and nothing runs off screen.
const NS = "http://www.w3.org/2000/svg";
const ACCENT = "#8ab4f8";
const root = document.querySelector("[data-replay]");
const layouts = root ? [...root.querySelectorAll("svg.caller-layout")] : [];

const make = (tag, attrs, parent) => {
  const element = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, String(value));
  if (parent) parent.append(element);
  return element;
};

const stop = (gradient, offset, color, opacity) =>
  make("stop", { offset, "stop-color": color, "stop-opacity": opacity }, gradient);

function setup(svg) {
  const id = `cl-${svg.dataset.layout || layouts.indexOf(svg)}`;
  const box = svg.viewBox.baseVal;
  const defs = svg.querySelector("defs") || make("defs", {}, null);
  if (!defs.parentNode) svg.prepend(defs);

  // The grid of points, and the brighter grid a passing light reveals. Both in
  // the figure's own units, so a lit point sits exactly on a resting one.
  const grid = (name, r, fill) => {
    const pattern = make("pattern", { id: `${id}-${name}`, width: 11, height: 11, patternUnits: "userSpaceOnUse" }, defs);
    make("circle", { cx: 5.5, cy: 5.5, r, fill }, pattern);
  };
  grid("dots", 0.85, "rgba(154,160,166,0.3)");
  grid("lit", 1.35, "#d2e3fc");
  const soft = make("radialGradient", { id: `${id}-soft` }, defs);
  stop(soft, 0, "#fff", 1);
  stop(soft, 0.55, "#fff", 0.7);
  stop(soft, 1, "#fff", 0);
  const fade = make("mask", { id: `${id}-fade`, maskContentUnits: "objectBoundingBox" }, defs);
  make("rect", { width: 1, height: 1, fill: `url(#${id}-soft)` }, fade);
  const glow = make("radialGradient", { id: `${id}-glow` }, defs);
  stop(glow, 0, ACCENT, 0.42);
  stop(glow, 0.5, ACCENT, 0.12);
  stop(glow, 1, ACCENT, 0);
  const halo = make("radialGradient", { id: `${id}-halo` }, defs);
  stop(halo, 0, "#e8eaed", 0.28);
  stop(halo, 1, "#e8eaed", 0);

  // Lit points stay in a band along the line: names sit just above and below
  // it (beside it in the tall layout), and a lit point never lands in a name.
  const wide = box.width >= box.height;
  const band = (along, across) => (wide ? { rx: along, ry: across } : { rx: across, ry: along });
  const firstEdge = svg.querySelector(".g-edge");
  const firstNode = svg.querySelector(".g-root, .g-node");
  const layer = (name, before) => {
    const group = make("g", { class: name, "aria-hidden": "true", "pointer-events": "none" }, null);
    svg.insertBefore(group, before);
    return group;
  };
  const field = layer("cl-field", firstEdge);
  const glows = layer("cl-glows", firstEdge);
  const area = make("radialGradient", { id: `${id}-area` }, defs);
  stop(area, 0, ACCENT, 0.16);
  stop(area, 0.6, ACCENT, 0.05);
  stop(area, 1, ACCENT, 0);
  const flow = layer("cl-flow", firstNode);

  // The resting grid fades out from the figure's middle.
  const pad = 44;
  const fieldRect = make(
    "rect",
    { x: box.x - pad, y: box.y - pad, width: box.width + pad * 2, height: box.height + pad * 2, fill: `url(#${id}-dots)` },
    field,
  );
  fieldRect.setAttribute("mask", `url(#${id}-fade)`);

  const dots = new Map();
  for (const node of svg.querySelectorAll("[data-node]")) {
    const dot = node.querySelector(".g-dot");
    if (dot) dots.set(node.dataset.node, { node, x: +dot.getAttribute("cx"), y: +dot.getAttribute("cy"), r: +dot.getAttribute("r") });
  }
  const rootNode = svg.querySelector(".g-root");
  const rootDot = rootNode && dots.get(rootNode.dataset.node);

  const edges = [...svg.querySelectorAll(".g-edge")].map((edge) => {
    const shine = make(
      "path",
      { d: edge.getAttribute("d"), fill: "none", stroke: ACCENT, "stroke-width": 6, "stroke-linecap": "round", opacity: 0 },
      glows,
    );
    shine.style.transition = "opacity .5s";
    return { edge, shine, length: edge.getTotalLength(), source: edge.dataset.source, target: edge.dataset.target, current: false };
  });

  const halos = [...dots.values()].map((dot) => {
    const isRoot = dot === rootDot;
    const circle = make(
      "circle",
      { cx: dot.x, cy: dot.y, r: isRoot ? 40 : dot.r * 3.6, fill: `url(#${id}-${isRoot ? "glow" : "halo"})`, opacity: 0 },
      glows,
    );
    circle.style.transition = "opacity .5s";
    return { dot, circle, isRoot };
  });
  // A soft light over the recorded path, brightest at the root.
  if (rootDot) {
    const trunk = [...dots.values()].filter((dot) => dot.r >= 5);
    const left = Math.min(...trunk.map((dot) => dot.x));
    const top = Math.min(...trunk.map((dot) => dot.y));
    const right = Math.max(...trunk.map((dot) => dot.x));
    const bottom = Math.max(...trunk.map((dot) => dot.y));
    make(
      "ellipse",
      { cx: (left + right) / 2, cy: (top + bottom) / 2, rx: (right - left) / 2 + 120, ry: (bottom - top) / 2 + 90, fill: `url(#${id}-area)` },
      field,
    );
  }
  const rootLit = rootDot
    ? make("ellipse", { cx: rootDot.x, cy: rootDot.y, ...band(46, 15), fill: `url(#${id}-lit)`, opacity: 0 }, field)
    : null;
  rootLit?.setAttribute("mask", `url(#${id}-fade)`);

  // Each public method's recorded path down to the root, call by call.
  const bySource = new Map(edges.map((edge) => [edge.source, edge]));
  const targets = new Set(edges.map((edge) => edge.target));
  const routes = [...dots.keys()]
    .filter((key) => !targets.has(key) && bySource.has(key))
    .map((key) => {
      const legs = [];
      for (let at = key, guard = 0; bySource.has(at) && guard < 12; guard += 1) {
        const edge = bySource.get(at);
        legs.push(edge);
        at = edge.target;
      }
      return { legs, length: legs.reduce((sum, leg) => sum + leg.length, 0) };
    })
    .filter((route) => route.legs.length > 1);

  return { svg, id, flow, field, edges, halos, rootLit, routes, band, sparks: [], lights: [], pulseAt: -1e9, nextSpawn: 0, order: [] };
}

if (layouts.length) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const figures = layouts.map(setup);
  const events = [...root.querySelectorAll("[data-at]")];
  let inView = false;
  let frame = 0;

  const replayDone = () => root.dataset.playing !== "true" && events.every((event) => event.classList.contains("is-on"));
  const visible = (figure) => figure.svg.getBoundingClientRect().width > 0;
  const flowing = () => !motion.matches && inView && !document.hidden && replayDone();

  // Mirror the replay's state into the light: found calls glow faintly, the
  // call being found glows bright and sends a spark down its line.
  const sync = () => {
    const armed = root.classList.contains("is-armed");
    for (const figure of figures) {
      for (const item of figure.edges) {
        const on = !armed || item.edge.classList.contains("is-on");
        const current = armed && item.edge.classList.contains("is-current");
        item.shine.setAttribute("opacity", current ? 0.34 : on ? 0.12 : 0);
        if (current && !item.current && !motion.matches && visible(figure)) spark(figure, item);
        item.current = current;
      }
      for (const halo of figure.halos) {
        const on = !armed || halo.dot.node.classList.contains("is-on");
        halo.circle.setAttribute("opacity", on ? (halo.isRoot ? 0.9 : 0.55) : 0);
      }
      if (figure.rootLit) figure.rootLit.setAttribute("opacity", replayDone() ? 0.5 : 0);
    }
    wake();
  };

  const spark = (figure, item) => {
    const length = item.length;
    const dash = Math.min(46, length * 0.32);
    const line = (stroke, width, opacity) =>
      make(
        "path",
        {
          d: item.edge.getAttribute("d"),
          fill: "none",
          stroke,
          "stroke-width": width,
          "stroke-linecap": "round",
          opacity,
          "stroke-dasharray": `${dash} ${length + dash}`,
          "stroke-dashoffset": dash,
        },
        figure.flow,
      );
    figure.sparks.push({ parts: [line(ACCENT, 7, 0.35), line("#fff", 1.8, 0.95)], dash, length, at: performance.now(), duration: 620 });
  };

  const spawn = (figure, now) => {
    if (!figure.order.length) figure.order = figure.routes.map((_, index) => index).sort(() => Math.random() - 0.5);
    const route = figure.routes[figure.order.pop()];
    if (!route) return;
    const lit = make("ellipse", { ...figure.band(32, 14), fill: `url(#${figure.id}-lit)`, opacity: 0 }, figure.field);
    lit.setAttribute("mask", `url(#${figure.id}-fade)`);
    const glow = make("circle", { r: 12, fill: `url(#${figure.id}-glow)`, opacity: 0 }, figure.flow);
    const core = make("circle", { r: 2.4, fill: "#fff", opacity: 0 }, figure.flow);
    figure.lights.push({ route, at: now, speed: 0.1 + Math.random() * 0.035, parts: [lit, glow, core] });
  };

  const place = (light, now) => {
    let along = (now - light.at) * light.speed;
    if (along >= light.route.length) return false;
    const fadeIn = Math.min(1, along / 64);
    for (const leg of light.route.legs) {
      if (along > leg.length) {
        along -= leg.length;
        continue;
      }
      const point = leg.edge.getPointAtLength(along);
      const [lit, glow, core] = light.parts;
      for (const part of light.parts) {
        part.setAttribute("cx", point.x.toFixed(1));
        part.setAttribute("cy", point.y.toFixed(1));
      }
      lit.setAttribute("opacity", fadeIn.toFixed(3));
      glow.setAttribute("opacity", fadeIn.toFixed(3));
      core.setAttribute("opacity", (0.95 * fadeIn).toFixed(3));
      return true;
    }
    return false;
  };

  const tick = (now) => {
    frame = 0;
    let busy = false;
    const flow = flowing();
    for (const figure of figures) {
      figure.sparks = figure.sparks.filter((spark) => {
        const t = Math.min(1, (now - spark.at) / spark.duration);
        const eased = 1 - (1 - t) ** 3;
        const offset = spark.dash - (spark.length + spark.dash) * eased;
        for (const part of spark.parts) part.setAttribute("stroke-dashoffset", offset.toFixed(1));
        if (t < 1) return true;
        spark.parts.forEach((part) => part.remove());
        return false;
      });
      busy ||= figure.sparks.length > 0;

      if (flow && visible(figure) && figure.routes.length) {
        if (now >= figure.nextSpawn) {
          spawn(figure, now);
          figure.nextSpawn = now + 380 + Math.random() * 260;
        }
        busy = true;
      }
      figure.lights = figure.lights.filter((light) => {
        if (place(light, now)) return true;
        light.parts.forEach((part) => part.remove());
        figure.pulseAt = now;
        return false;
      });
      busy ||= figure.lights.length > 0;

      // The root brightens a little each time a light reaches it.
      const pulse = Math.max(0, 1 - (now - figure.pulseAt) / 700);
      const rootHalo = figure.halos.find((halo) => halo.isRoot);
      if (rootHalo && replayDone()) rootHalo.circle.setAttribute("r", (40 + 14 * pulse).toFixed(1));
      if (figure.rootLit && replayDone()) figure.rootLit.setAttribute("opacity", (0.55 + 0.45 * pulse).toFixed(3));
      busy ||= pulse > 0;
    }
    if (busy) frame = requestAnimationFrame(tick);
  };

  const wake = () => {
    if (!frame) frame = requestAnimationFrame(tick);
  };

  const clearLights = () => {
    for (const figure of figures) {
      figure.lights.forEach((light) => light.parts.forEach((part) => part.remove()));
      figure.lights = [];
    }
  };

  new MutationObserver(() => {
    if (root.dataset.playing === "true") clearLights();
    sync();
  }).observe(root, { attributes: true, attributeFilter: ["data-playing", "class"], subtree: true });
  new IntersectionObserver((entries) => {
    inView = entries.some((entry) => entry.isIntersecting);
    wake();
  }).observe(root);
  document.addEventListener("visibilitychange", wake);
  motion.addEventListener("change", () => {
    if (motion.matches) clearLights();
    sync();
  });
  sync();
}
