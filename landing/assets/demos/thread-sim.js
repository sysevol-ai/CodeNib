// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Plays the thread board already in the page: three agents on three pull
// requests that share one store. The finished board stays visible without
// JavaScript and for readers who ask for less motion; this only replays how
// it got there. The pull requests are made up.
const root = document.querySelector("[data-thread-sim]");

if (root && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
  const rows = [...root.querySelectorAll(".sim-row")].map(row => ({
    agent: row.querySelector(".sim-agent"),
    track: row.querySelector(".sim-track"),
    count: row.querySelector(".sim-count"),
    note: row.querySelector(".sim-note"),
  }));
  // Light, in the homepage field's terms: a record its agent is sent leaves
  // its mark as a point of light and flies to that agent; two agents told
  // about each other are joined by a line of light.
  const sky = document.createElement("div");
  sky.className = "sim-sky";
  sky.setAttribute("aria-hidden", "true");
  const link = document.createElement("span");
  link.className = "sim-link";
  const linkSpark = document.createElement("i");
  link.append(linkSpark);
  sky.append(link);
  root.append(sky);
  const centre = element => {
    const outer = root.getBoundingClientRect();
    const box = element.getBoundingClientRect();
    return { x: box.left + box.width / 2 - outer.left, y: box.top + box.height / 2 - outer.top };
  };
  // A point of light along waypoints, each leg timed by its length. Legs run
  // in the gutters and along the tracks, never across a title.
  const travel = (points, delay) => {
    const dot = document.createElement("i");
    dot.className = "sim-spark";
    sky.append(dot);
    const lengths = points.slice(1).map((point, at) => Math.hypot(point.x - points[at].x, point.y - points[at].y));
    const total = lengths.reduce((sum, length) => sum + length, 0) || 1;
    let run = 0;
    const frames = points.map((point, at) => {
      if (at) run += lengths[at - 1];
      const end = at === points.length - 1;
      return {
        transform: `translate(${point.x}px, ${point.y}px) translate(-50%, -50%) scale(${end ? 0.6 : 1})`,
        opacity: at === 0 ? 0 : 1,
        offset: run / total,
      };
    });
    return dot
      .animate(frames, { duration: 480 + total * 1.1, delay, easing: "cubic-bezier(0.45, 0, 0.25, 1)", fill: "backwards" })
      .finished.then(
        () => dot.remove(),
        () => dot.remove(),
      );
  };
  const glowAgent = agent =>
    agent.animate(
      [
        { boxShadow: "0 0 0 0 rgba(138,180,248,0.7), 0 0 18px 4px rgba(138,180,248,0.45)", backgroundColor: "#5d6b85" },
        { boxShadow: "0 0 0 10px rgba(138,180,248,0), 0 0 0 0 rgba(138,180,248,0)", backgroundColor: "#44484f" },
      ],
      { duration: 700, easing: "ease-out" },
    );
  // A record sent to its agent: along its track to the gutter, then up to the agent.
  const fly = (mark, agent, delay) => {
    const from = centre(mark);
    const to = centre(agent);
    travel([from, { x: to.x, y: from.y }, to], delay).then(() => glowAgent(agent));
  };
  // A record the poll stored: down from the status line, then along the track.
  const land = (mark, delay) => {
    const from = centre(status);
    const to = centre(mark);
    mark.style.opacity = "0";
    return travel([from, { x: from.x, y: to.y }, to], delay).then(() => {
      mark.style.opacity = "";
      mark.animate(
        [{ transform: "scaleX(0.2)", filter: "brightness(2.4)" }, { transform: "none", filter: "none" }],
        { duration: 560, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
      );
    });
  };
  const join = (a, b) => {
    const top = centre(a);
    const bottom = centre(b);
    link.style.left = `${top.x}px`;
    link.style.top = `${top.y + 14}px`;
    link.style.height = `${Math.max(0, bottom.y - top.y - 28)}px`;
    link.classList.add("is-on");
    linkSpark.animate(
      [{ top: "0%", opacity: 0 }, { opacity: 1, offset: 0.2 }, { opacity: 1, offset: 0.8 }, { top: "100%", opacity: 0 }],
      { duration: 900, iterations: 2, direction: "alternate", easing: "ease-in-out" },
    );
  };
  let shown = null;
  const status = root.querySelector(".sim-status");
  const say = root.querySelector(".sim-say");
  const toggle = root.querySelector(".sim-toggle");
  const shared = number => `Also in progress on <code>Reader.read()</code>: ${number}`;

  // Each step changes the board: records stored per thread, records its agent
  // has read, and what the board says.
  const start = () => ({
    threads: [{ total: 4, read: 4, note: "" }, { total: 3, read: 3, note: "" }, { total: 2, read: 2, note: "" }],
    status: "poll · nothing changed",
    say: "Three agents, each on its own pull request, share one store.",
  });
  const STEPS = [
    board => {
      board.threads[0].total = 5;
      board.status = "poll · #812 changed";
      board.say = "A reviewer comments on #812. One record is added, and only Agent A has something unread.";
    },
    board => {
      board.threads[0].total = 6;
      board.say = "A check fails on #812. Its log is folded into one more record.";
    },
    board => {
      board.threads[0].read = 6;
      board.status = "Agent A · sent 2 of 6 records";
      board.say = "Agent A comes back and is sent the two new records, not the thread again.";
    },
    board => {
      board.threads[1].total = 4;
      board.threads[0].note = shared("#815");
      board.threads[1].note = shared("#812");
      board.status = "poll · #815 changed";
      board.say = "A push to #815 now changes Reader.read(), the function #812 is about. Both agents are told.";
    },
    board => {
      board.threads[1].read = 4;
      board.status = "Agent B · sent 1 of 4 records";
      board.say = "Agent B is sent the one new record.";
    },
    board => {
      board.status = "poll · nothing changed";
      board.say = "The next poll finds nothing new, so nothing is fetched and nothing is sent.";
    },
  ];

  let board = start();
  let next = 0;
  let timer = 0;
  let playing = false;

  const draw = () => {
    board.threads.forEach((thread, index) => {
      const row = rows[index];
      const before = shown?.[index];
      if (before && thread.read > before.read) {
        [...row.track.children].slice(before.read, thread.read).forEach((mark, at) => fly(mark, row.agent, at * 140));
      }
      const added = [];
      while (row.track.children.length < thread.total) {
        const mark = document.createElement("i");
        row.track.append(mark);
        if (before) added.push(mark);
      }
      // Placed first, so each flight knows where its mark sits.
      added.forEach((mark, at) => land(mark, at * 160));
      while (row.track.children.length > thread.total) row.track.lastChild.remove();
      [...row.track.children].forEach((mark, at) => mark.classList.toggle("is-new", at >= thread.read));
      const unread = thread.total - thread.read;
      row.count.textContent = unread ? `${unread} unread` : "up to date";
      row.count.classList.toggle("is-unread", unread > 0);
      row.note.innerHTML = thread.note;
    });
    const linked = board.threads[0].note && board.threads[1].note;
    if (linked && !(shown?.[0].note && shown?.[1].note)) join(rows[0].agent, rows[1].agent);
    else if (!linked) link.classList.remove("is-on");
    if (shown && status.textContent !== board.status) {
      status.animate([{ color: "#e8eaed" }, { color: "var(--ink-3)" }], { duration: 1400, easing: "ease-out" });
    }
    status.textContent = board.status;
    say.textContent = board.say;
    shown = board.threads.map(thread => ({ ...thread }));
  };

  const tick = () => {
    if (next >= STEPS.length) {
      board = start();
      next = 0;
    } else {
      STEPS[next](board);
      next += 1;
    }
    draw();
    // Hold the finished board a little longer before starting over.
    timer = setTimeout(tick, next >= STEPS.length ? 4200 : 2600);
  };

  const play = () => {
    if (playing) return;
    playing = true;
    timer = setTimeout(tick, 1200);
  };
  const pause = () => {
    playing = false;
    clearTimeout(timer);
  };

  let wanted = true; // the reader has not pressed Pause
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    wanted = !wanted;
    toggle.textContent = wanted ? "Pause" : "Play";
    if (wanted) play();
    else pause();
  });

  draw();
  new IntersectionObserver(entries => {
    if (entries.some(entry => entry.isIntersecting) && wanted) play();
    else pause();
  }, { threshold: 0.4 }).observe(root);
}
