// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

/* The results band, drawn in the hero's language of light.
 *
 * ContextBench: one point per task, lit when the agent resolved it on the
 * first attempt, as the hero draws one point per recorded symbol. Strips
 * share one pitch, so a longer strip is a benchmark with more tasks.
 * Thread context: each estimate travels from no change to where it landed.
 *
 * Both play once, when the band comes into view, and each figure counts with
 * its mark. Without script the page keeps its bars and final figures; with
 * reduced motion the final state is drawn at once. */

const band = document.querySelector("#results");
const ROWS = 6;
const DURATION = 1100;
const ease = (t) => 1 - Math.pow(1 - t, 3);
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

function setFigure(el, progress) {
  const target = Number(el.dataset.value);
  const decimals = (el.dataset.value.split(".")[1] || "").length;
  const value = Math.abs(target) * progress;
  const text = value.toFixed(decimals);
  const sign = target < 0 && Number(text) !== 0 ? "−" : "";
  el.firstChild.nodeValue = sign + text;
}

function stripsOf(root) {
  return [...root.querySelectorAll(".res-bars li[data-tasks]")].map((li) => {
    const canvas = document.createElement("canvas");
    canvas.className = "res-points";
    canvas.setAttribute("aria-hidden", "true");
    li.querySelector(".res-plot").append(canvas);
    return {
      li,
      canvas,
      plot: li.querySelector(".res-plot"),
      figure: li.querySelector(".res-fig"),
      tasks: Number(li.dataset.tasks),
      solved: Number(li.dataset.solved),
    };
  });
}

/** Points fill column by column, top to bottom, so the lit share reads left to right. */
function drawStrip(strip, pitch, progress) {
  const { canvas, tasks, solved } = strip;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const cols = Math.ceil(tasks / ROWS);
  const width = cols * pitch;
  const height = ROWS * pitch;
  if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const lit = Math.round(solved * progress);
  const r = Math.max(1.4, pitch * 0.26);
  const seat = (k) => [Math.floor(k / ROWS) * pitch + pitch / 2, (k % ROWS) * pitch + pitch / 2];
  const pass = (from, to, style, size) => {
    ctx.fillStyle = style;
    ctx.beginPath();
    for (let k = from; k < to; k += 1) {
      const [x, y] = seat(k);
      ctx.moveTo(x + size, y);
      ctx.arc(x, y, size, 0, Math.PI * 2);
    }
    ctx.fill();
  };
  pass(lit, tasks, "rgba(232, 234, 237, 0.14)", r * 0.8);
  ctx.globalCompositeOperation = "lighter";
  pass(0, lit, "rgba(138, 180, 248, 0.07)", r * 2.3);
  pass(0, lit, "rgba(174, 203, 250, 0.95)", r);
  ctx.globalCompositeOperation = "source-over";
}

if (band) {
  const strips = stripsOf(band);
  const intervals = [...band.querySelectorAll(".res-intervals li")].map((li) => ({
    plot: li.querySelector(".res-plot"),
    dot: li.querySelector(".res-plot b"),
    beam: li.querySelector(".res-plot i"),
    figure: li.querySelector(".res-fig"),
    at: Number(getComputedStyle(li).getPropertyValue("--at")) || 0,
  }));
  const figures = [...band.querySelectorAll(".res-fig[data-value]")];
  band.classList.add("has-points");

  // One clock for every mark and its figure, each row a beat after the one
  // above, so a figure always says where its mark stands.
  const STAGGER = 110;
  let elapsed = reduced ? Infinity : 0;
  const at = (index) => ease(Math.min(1, Math.max(0, (elapsed - index * STAGGER) / DURATION)));
  const draw = () => {
    if (strips.length) {
      const cols = Math.max(...strips.map((strip) => Math.ceil(strip.tasks / ROWS)));
      const room = Math.min(...strips.map((strip) => strip.plot.clientWidth));
      const pitch = Math.max(5, Math.min(10, Math.floor(room / cols)));
      strips.forEach((strip, index) => {
        drawStrip(strip, pitch, at(index));
        setFigure(strip.figure, at(index));
      });
    }
    // Each estimate leaves the zero line and lands; its interval lights as it arrives.
    intervals.forEach((row, index) => {
      const p = at(index);
      row.dot.style.transform = p < 1 ? `translateX(${((1 - p) * row.plot.clientWidth * row.at) / 70}px)` : "";
      row.beam.style.opacity = p < 1 ? String(Math.max(0, (p - 0.6) / 0.4)) : "";
      setFigure(row.figure, p);
    });
  };
  draw();
  new ResizeObserver(draw).observe(band);

  if (!reduced && typeof IntersectionObserver !== "undefined") {
    const seen = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        seen.disconnect();
        const start = performance.now();
        const last = Math.max(strips.length, intervals.length) - 1;
        const tick = (now) => {
          elapsed = now - start;
          draw();
          if (elapsed < DURATION + last * STAGGER) requestAnimationFrame(tick);
          else {
            elapsed = Infinity;
            draw();
          }
        };
        requestAnimationFrame(tick);
      },
      { threshold: 0.3 },
    );
    seen.observe(band.querySelector(".res-grid") || band);
  } else {
    elapsed = Infinity;
    draw();
  }
}
