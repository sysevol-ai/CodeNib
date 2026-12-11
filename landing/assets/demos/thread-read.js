// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Draws the thread figure: one point per 100 tokens, in the dots of the results
// figure. Columns are the six pieces of a thread, rows are tool calls. Reading
// with gh, call n sends the n - 1 pieces before it again (grey) and one new
// piece (blue); codenib threads sends all six in its one read. Both play on
// one clock, so the one read is done while gh is still on its first call.
// Readers who ask for less motion get the finished figure.
const root = document.querySelector("[data-thread-read]");

if (root) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const toggle = root.querySelector(".replay-toggle");
  const number = new Intl.NumberFormat("en-US");
  const PIECES = 6;
  const DOTS = 10; // 1,000 tokens at 100 a point, as 5 x 2.
  const CALL = 700;
  const START = 450;
  const RISE = 200;

  // Each block lists its dots with the time they light and how.
  const blocks = [...root.querySelectorAll(".read-block")].map((block) => {
    const gh = block.dataset.block === "gh";
    const dots = [];
    for (let row = 0; row < PIECES; row += 1) {
      for (let piece = 0; piece < PIECES; piece += 1) {
        for (let k = 0; k < DOTS; k += 1) {
          let kind = "ghost";
          let at = Infinity;
          if (gh && piece < row) {
            kind = "again";
            at = START + row * CALL + (piece * DOTS + k) * 5;
          } else if (gh && piece === row) {
            kind = "new";
            at = START + row * CALL + row * DOTS * 5 + 80 + k * 12;
          } else if (!gh && row === 0) {
            kind = "new";
            at = START + piece * 45 + k * 6;
          }
          dots.push({ row, piece, k, kind, at });
        }
      }
    }
    const rows = [...block.querySelectorAll(".read-n")];
    const rowAt = (row) => (gh ? START + row * CALL + row * DOTS * 5 + 80 : START + 300);
    return {
      gh,
      grid: block.querySelector(".read-grid"),
      canvas: block.querySelector(".read-dots"),
      total: block.querySelector("[data-total]"),
      rows,
      rowAt,
      dots,
      ctx: null,
      pitch: 9,
    };
  });
  const DURATION = START + PIECES * CALL + 900;

  let elapsed = DURATION;
  let startedAt = 0;
  let frame = 0;
  let started = false;
  let playing = false;

  const seat = (pitch, dot) => {
    const stride = pitch * 7; // a cluster of five, then a gap of two
    const x = dot.piece * stride + (dot.k % 5) * pitch + pitch / 2;
    const y = dot.row * pitch * 3.4 + pitch * 0.7 + Math.floor(dot.k / 5) * pitch + pitch / 2;
    return [x, y];
  };

  const drawBlock = (block) => {
    const { ctx, pitch } = block;
    if (!ctx) return;
    ctx.clearRect(0, 0, block.canvas.width, block.canvas.height);
    const r = Math.max(1.5, pitch * 0.26);
    const ghost = new Path2D();
    const again = new Path2D();
    const glow = new Path2D();
    const core = new Path2D();
    const flashes = [];
    for (const dot of block.dots) {
      const [x, y] = seat(pitch, dot);
      const since = elapsed - dot.at;
      if (since < 0) {
        ghost.moveTo(x + r * 0.8, y);
        ghost.arc(x, y, r * 0.8, 0, Math.PI * 2);
        continue;
      }
      if (dot.kind === "again") {
        again.moveTo(x + r, y);
        again.arc(x, y, r, 0, Math.PI * 2);
      } else {
        glow.moveTo(x + r * 2.3, y);
        glow.arc(x, y, r * 2.3, 0, Math.PI * 2);
        core.moveTo(x + r, y);
        core.arc(x, y, r, 0, Math.PI * 2);
        if (since < RISE * 2) flashes.push([x, y, 1 - since / (RISE * 2)]);
      }
    }
    ctx.fillStyle = "rgba(232, 234, 237, 0.14)";
    ctx.fill(ghost);
    ctx.fillStyle = "rgba(154, 160, 166, 0.62)";
    ctx.fill(again);
    ctx.fillStyle = "rgba(138, 180, 248, 0.08)";
    ctx.fill(glow);
    ctx.fillStyle = "rgba(174, 203, 250, 0.95)";
    ctx.fill(core);
    for (const [x, y, t] of flashes) {
      ctx.fillStyle = `rgba(138, 180, 248, ${(0.32 * t).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, r * (2.3 + 2.2 * t), 0, Math.PI * 2);
      ctx.fill();
    }
  };

  const count = (block) => {
    let sent = 0;
    block.rows.forEach((row, index) => {
      const on = elapsed >= block.rowAt(index);
      row.classList.toggle("is-on", on);
      if (on) sent += block.gh ? (index + 1) * 1000 : 6000;
    });
    block.total.textContent = number.format(sent);
  };

  const draw = () => {
    for (const block of blocks) {
      drawBlock(block);
      count(block);
    }
    root.classList.toggle("is-done", elapsed >= DURATION);
  };

  const layout = () => {
    for (const block of blocks) {
      const pitch = parseFloat(getComputedStyle(block.grid).getPropertyValue("--pitch")) || 9;
      const box = block.canvas.getBoundingClientRect();
      const scale = Math.min(2, window.devicePixelRatio || 1);
      block.canvas.width = Math.round(box.width * scale);
      block.canvas.height = Math.round(box.height * scale);
      block.ctx = block.canvas.getContext("2d");
      block.ctx.setTransform(scale, 0, 0, scale, 0, 0);
      block.pitch = pitch;
    }
    draw();
  };

  const tick = (now) => {
    frame = 0;
    elapsed = Math.min(DURATION, now - startedAt);
    draw();
    if (elapsed < DURATION) frame = requestAnimationFrame(tick);
    else playing = false;
  };

  const play = () => {
    started = true;
    playing = true;
    elapsed = 0;
    startedAt = performance.now();
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(tick);
  };

  const setMotion = () => {
    if (motion.matches) {
      cancelAnimationFrame(frame);
      frame = 0;
      playing = false;
      elapsed = DURATION;
      toggle.hidden = true;
    } else {
      toggle.hidden = false;
      if (!started) elapsed = 0;
    }
    draw();
  };

  toggle.addEventListener("click", play);
  layout();
  setMotion();
  motion.addEventListener("change", setMotion);
  new ResizeObserver(layout).observe(root);
  new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting) && !started && !motion.matches) play();
    },
    { threshold: 0.4 },
  ).observe(root);
  // A tab hidden mid-play skips to the end rather than freezing half drawn.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden || !playing) return;
    cancelAnimationFrame(frame);
    frame = 0;
    playing = false;
    elapsed = DURATION;
    draw();
  });
}
