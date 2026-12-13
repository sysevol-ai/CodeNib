// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Draws the thread figure: one point per 500 tokens, in the dots of the results
// figure. Each row is one turn of the recorded run. Its length is what the turn
// sent to the model: what was sent before (grey), then what is new (blue). The
// page's own numbers are the source. Both runs play on one clock, a turn at a
// time. Readers who ask for less motion get the finished figure.
const root = document.querySelector("[data-thread-read]");

if (root) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const toggle = root.querySelector(".replay-toggle");
  const number = new Intl.NumberFormat("en-US");
  const TOKENS = 500; // a point
  const COLUMNS = 43; // of two points: the longest turn, 42,581 tokens
  const CALL = 700;
  const START = 450;
  const RISE = 200;

  // Each block lists its dots with the time they light and how.
  const blocks = [...root.querySelectorAll(".read-block")].map((block) => {
    const rows = [...block.querySelectorAll(".read-n")].map((cell) => ({
      cell,
      sent: Number(cell.textContent.replace(/,/g, "")),
      again: Number(cell.dataset.again),
    }));
    const dots = [];
    rows.forEach((row, turn) => {
      const all = Math.round(row.sent / TOKENS);
      const again = Math.round(row.again / TOKENS);
      for (let k = 0; k < all; k += 1) {
        const seen = k < again;
        const wait = seen ? k * 3 : again * 3 + 80 + (k - again) * 9;
        dots.push({ turn, k, kind: seen ? "again" : "new", at: START + turn * CALL + wait });
      }
      row.at = START + turn * CALL + again * 3 + 80;
    });
    return {
      canvas: block.querySelector(".read-dots"),
      total: block.querySelector("[data-total]"),
      rows,
      dots,
      ctx: null,
      pitch: 9,
    };
  });
  const DURATION = START + Math.max(...blocks.map((block) => block.rows.length)) * CALL + 900;

  let elapsed = DURATION;
  let startedAt = 0;
  let frame = 0;
  let started = false;
  let playing = false;

  const seat = (block, dot) => {
    const { pitch, rowHeight } = block;
    const x = Math.floor(dot.k / 2) * pitch + pitch / 2;
    const y = (dot.turn + 0.5) * rowHeight + (dot.k % 2 ? 0.5 : -0.5) * pitch;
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
      const [x, y] = seat(block, dot);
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
    for (const row of block.rows) {
      const on = elapsed >= row.at;
      row.cell.classList.toggle("is-on", on);
      if (on) sent += row.sent;
    }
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
      const box = block.canvas.getBoundingClientRect();
      const scale = Math.min(2, window.devicePixelRatio || 1);
      block.canvas.width = Math.round(box.width * scale);
      block.canvas.height = Math.round(box.height * scale);
      block.ctx = block.canvas.getContext("2d");
      block.ctx.setTransform(scale, 0, 0, scale, 0, 0);
      block.pitch = box.width / COLUMNS;
      block.rowHeight = box.height / block.rows.length;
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
