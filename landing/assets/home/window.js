// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// The CodeNib window on the homepage: four scenes built from recorded Claude
// Code runs on a small project. A scene replays what the run showed, and the
// controls in it answer as the app's do (desktop/app/src/components/app:
// AskCard, ReviewView). Nothing here is sent anywhere.

const still = matchMedia("(prefers-reduced-motion: reduce)");


const SCENES = {
  talk: {
    title: "Talk to it while it works.",
    text: "Your message reaches the agent at its next step, so you can correct it without stopping it. Reads and commands fold into one line; edits stay open, because they are what you came to see.",
    try: '<b>Try it:</b> write a follow-up in the box<span class="if-side">, or pick the README task on the left</span>.',
    hint: "Try it: write a follow-up in the box",
    task: "talk",
    play: 4300,
    hold: 4200,
  },
  allow: {
    title: "Answer each edit as it comes.",
    text: "When the agent needs your permission, the question comes into the conversation with the exact lines it would change. Allow it once, allow everything like it, or say no.",
    try: "<b>Try it:</b> answer Claude Code's question about README.md.",
    hint: "Try it: answer the question",
    task: "allow",
    play: 5600,
    hold: 3000,
  },
  review: {
    title: "Read each change before you keep it.",
    text: "Read it file by file: apply one part, discard another, then merge or open a pull request. The agent worked in its own git worktree, from your uncommitted edits, so nothing reaches your branch until you merge.",
    try: '<b>Try it:</b> <span class="if-keys">press <kbd>a</kbd> to apply, <kbd>x</kbd> to discard, <kbd>v</kbd> to fold the next file as seen.</span><span class="if-touch">apply or discard a part, or tick Seen.</span>',
    hint: "Try it: press a, x or v in the window",
    task: "talk",
    play: 3600,
    hold: 3400,
  },
};
const ORDER = Object.keys(SCENES);

export function mountTour(tour) {
  const win = tour.querySelector(".appwin");
  const strip = tour.querySelector(".tabs");
  const tabs = [...tour.querySelectorAll('[role="tab"]')];
  const play = tour.querySelector(".tour-play");
  const toast = win.querySelector(".aw-toast");
  const say = {
    title: tour.querySelector("[data-say-title]"),
    text: tour.querySelector("[data-say-text]"),
    try: tour.querySelector("[data-say-try]"),
    hint: tour.querySelector("[data-say-hint]"),
    back: tour.querySelector("[data-say-back]"),
  };
  const heard = tour.querySelector("[data-status-heard]");
  const talk = win.querySelector('[data-stage="talk"]').cloneNode(true);
  let scene = "talk";
  let run = 0; // bumps on every change of scene, so old steps stop
  let playing = false; // the tour moves on by itself
  let frozen = false; // the visitor paused it
  let away = false; // the window is off screen, or the browser tab hidden
  let seen = false;
  let keys = null; // the keys of the scene on show, if it has any
  let kept = null; // the review, as left for the step that wrote a file
  const live = (id) => id === run;

  // ---- the scene clock: it runs only while the scene may move ----
  // Every step of a replay waits on it, so pausing the tour, scrolling away
  // or hiding the tab holds the replay where it is, and finishing a scene at
  // once (when the visitor takes over) lets every wait end now.
  let now = 0; // ms of scene time
  let last = 0;
  let ticking = false;
  let rush = 0; // the run that is to finish at once
  let doneAt = null; // scene time when this scene's replay ended
  let advanced = 0; // the run whose next scene is already on its way
  // While a mouse rests on the window, a scene that has finished waits: the
  // hold before the next scene does not count, and its line does not grow.
  let resting = false;
  let restMs = 0;
  const waiters = [];
  const moving = () => !frozen && !away;
  const tick = (t) => {
    const dt = last ? Math.min(100, t - last) : 0;
    last = t;
    if (moving()) {
      now += dt;
      if (resting && doneAt !== null) {
        restMs += dt;
        for (const w of waiters) if (w.real === "hold") w.at += dt;
      }
    }
    let woke = 0;
    for (let i = waiters.length - 1; i >= 0; i--) {
      const w = waiters[i];
      if (!live(w.id) || (rush === w.id && !w.real) || now >= w.at) {
        waiters.splice(i, 1);
        w.done();
        woke++;
      }
    }
    paint();
    // One more frame after a wait ends: the step it woke waits again soon.
    if (moving() && (waiters.length || playing || woke)) requestAnimationFrame(tick);
    else {
      ticking = false;
      last = 0;
    }
  };
  const kick = () => {
    if (ticking || !moving()) return;
    ticking = true;
    last = 0;
    requestAnimationFrame(tick);
  };
  // A replay's wait ends at once when the scene is rushed; a real wait (the
  // hold before the next scene) always takes its time.
  const sleep = (id, ms, real = false) =>
    new Promise((done) => {
      if (!live(id) || (rush === id && !real)) return done();
      waiters.push({ id, at: now + ms, done, real });
      kick();
    });
  // Finish the scene's replay now: the visitor wants to use it.
  const finish = () => {
    if (doneAt !== null) return;
    rush = run;
    for (let i = waiters.length - 1; i >= 0; i--) {
      if (waiters[i].real) continue;
      waiters.splice(i, 1)[0].done();
    }
  };

  // The progress line under the playing tab only ever grows within a scene.
  const paint = () => {
    const s = SCENES[scene];
    let f = 0;
    if (playing || frozen) {
      if (doneAt === null) f = Math.min(0.94, now / (s.play + s.hold));
      else {
        const from = Math.min(0.94, doneAt / (s.play + s.hold));
        // A still scene waits for its whole play and hold before it moves on.
        const tail = still.matches ? s.play + s.hold : s.hold;
        f = from + (1 - from) * Math.min(1, (now - doneAt - restMs) / tail);
      }
    }
    const tab = tabs.find((t) => t.dataset.scene === scene);
    tab.style.setProperty("--fill", f.toFixed(4));
  };

  const advance = async (id) => {
    if (advanced === id) return;
    advanced = id;
    await sleep(id, still.matches ? SCENES[scene].play + SCENES[scene].hold : SCENES[scene].hold, "hold");
    if (!live(id)) return;
    if (playing) show(ORDER[(ORDER.indexOf(scene) + 1) % ORDER.length], true);
    else advanced = 0;
  };

  // ---- the tour: scenes in turn, until the visitor takes over ----
  const mark = () => {
    tour.classList.toggle("is-playing", playing);
    tour.classList.toggle("is-paused", frozen);
  };
  // The tour holds still while its window is off screen, so playing it or
  // opening a scene from the tabs above the window brings the window up.
  const bringIn = () => {
    const box = win.getBoundingClientRect();
    const shown = Math.min(box.bottom, innerHeight) - Math.max(box.top, 0);
    if (shown < box.height * 0.35) tour.scrollIntoView({ block: "start", behavior: still.matches ? "auto" : "smooth" });
  };
  play.addEventListener("click", () => {
    if (playing) {
      playing = false;
      frozen = true;
    } else {
      playing = true;
      frozen = false;
      bringIn();
      kick();
      if (doneAt !== null) advance(run);
    }
    mark();
    paint();
  });
  const takeOver = () => {
    seen = true;
    if (!playing && !frozen) return;
    playing = false;
    frozen = false;
    mark();
    paint();
    kick();
  };
  win.addEventListener("pointerdown", () => {
    takeOver();
    finish();
  });
  win.addEventListener("focusin", takeOver);
  win.addEventListener("pointerenter", (e) => (resting = e.pointerType === "mouse"));
  win.addEventListener("pointerleave", () => (resting = false));

  // The page owns the wheel over the window until the visitor uses it, as
  // over the System ADE: then a scroller in the window takes it, and past
  // its end the page goes on. Leaving the window, or Esc, gives it back.
  let using = false;
  const room = (el, dy) => {
    for (; el && el !== win.parentElement; el = el.parentElement) {
      const y = getComputedStyle(el).overflowY;
      if (!/auto|scroll/.test(y) || el.scrollHeight <= el.clientHeight + 1) continue;
      if (dy > 0 ? el.scrollTop + el.clientHeight < el.scrollHeight - 8 : el.scrollTop > 8) return true;
    }
    return false;
  };
  win.addEventListener(
    "wheel",
    (e) => {
      if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
      if (using && room(e.target, e.deltaY)) return;
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? innerHeight : 1;
      scrollBy({ top: e.deltaY * unit, behavior: "instant" });
    },
    { passive: false },
  );
  win.addEventListener("pointerdown", () => (using = true));
  win.addEventListener("focusin", () => (using = true));
  win.addEventListener("pointerleave", () => (using = false));
  win.addEventListener("keydown", (e) => e.key === "Escape" && (using = false));
  win.addEventListener("keydown", (e) => {
    if (["Tab", "Shift", "Meta", "Control", "Alt"].includes(e.key)) return;
    takeOver();
    if (!e.target.closest("input")) finish();
  });

  // A tab back to a review the visitor left keeps their choices.
  const openScene = (name) => {
    if (name === "review" && kept) restore(false);
    else show(name, true);
  };
  tabs.forEach((tab, at) => {
    tab.addEventListener("click", () => {
      takeOver();
      openScene(tab.dataset.scene);
      bringIn();
    });
    tab.addEventListener("keydown", (e) => {
      const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      const next = tabs[(to + tabs.length) % tabs.length];
      next.focus();
      takeOver();
      openScene(next.dataset.scene);
    });
  });
  const go = (name) => {
    takeOver();
    show(name, true);
  };
  // Every button that names a scene opens it: the sidebar's tasks, the title
  // bar's Review and the captions' Next. Focus that the new scene would drop
  // goes to its tab.
  tour.addEventListener("click", (e) => {
    const next = e.target.closest("[data-go]");
    if (!next || !tour.contains(next)) return;
    const drops = !next.closest(".aw-side");
    const below = !!next.closest(".tour-say");
    if (next.dataset.go === "review" && kept) restore();
    else {
      go(next.dataset.go);
      if (drops) tabs.find((t) => t.dataset.scene === next.dataset.go)?.focus({ preventScroll: true });
    }
    if (below && win.getBoundingClientRect().top < 64) win.scrollIntoView({ block: "start", behavior: still.matches ? "auto" : "smooth" });
  });
  // Open a scene, and in the review a file's change, from anywhere: the window's
  // own lists, the Why card and the editor's files below. The file's change is
  // brought into view in the review and marked for a moment.
  // From below the window, the scene opens as the recording ends, and the
  // caption offers the way back to where the visitor was.
  const FROM_BELOW = {
    talk: "This is the conversation that asked for line 5.",
    allow: "This is the run that wrote the README line about the discount.",
    review: "This is the change to pricing.py, which line 5 calls.",
  };
  let back = null;
  const offerBack = (scene) => {
    if (!back) return;
    say.try.innerHTML = `${FROM_BELOW[scene] || ""} <button class="next" type="button" data-back-line>Back to the line</button>`;
  };
  tour.addEventListener("click", (e) => {
    if (!e.target.closest("[data-back-line]") || !back) return;
    const { y, el } = back;
    back = null;
    say.try.innerHTML = SCENES[win.dataset.scene]?.try ?? say.try.innerHTML;
    scrollTo({ top: y, behavior: still.matches ? "auto" : "smooth" });
    el?.focus?.({ preventScroll: true });
  });
  const openAt = (scene, file, bring) => {
    takeOver();
    back = bring ? { y: scrollY, el: document.activeElement } : null;
    const land = () => {
      offerBack(scene);
      if (file) bringFile(file);
    };
    if (bring && !(scene === "review" && kept)) show(scene, false, land);
    else {
      openScene(scene);
      setTimeout(land, 140);
    }
    tabs.find((t) => t.dataset.scene === scene)?.focus({ preventScroll: true });
    if (bring) scrollTo({ top: tour.getBoundingClientRect().top + scrollY - 72, behavior: still.matches ? "auto" : "smooth" });
  };
  const bringFile = (file) => {
    {
      const el = win.querySelector(`.aw-stage [data-file="${file}"]`);
      const pane = el?.closest(".aw-talk");
      if (!el || !pane) return;
      // A file near the end can still come to the top: room is made after the list.
      const want = pane.scrollTop + el.getBoundingClientRect().top - pane.getBoundingClientRect().top - 8;
      let room = pane.querySelector(".rv-room");
      if (!room) {
        room = document.createElement("div");
        room.className = "rv-room";
        room.setAttribute("aria-hidden", "true");
        pane.append(room);
      }
      room.style.height = `${Math.max(0, want - (pane.scrollHeight - room.offsetHeight - pane.clientHeight))}px`;
      pane.scrollTop = want;
      el.classList.add("is-flash");
      setTimeout(() => el.classList.remove("is-flash"), 1600);
    }
  };
  // In the talk scene: the thread's request, and the files the run changed.
  const opened = (el) => {
    const what = el.dataset.open;
    if (what === "request") {
      takeOver();
      const pane = el.closest(".aw-stage")?.querySelector(".aw-talk");
      const ask = pane?.querySelector(".tv-you");
      if (!pane || !ask) return;
      pane.scrollTo({ top: 0, behavior: still.matches ? "auto" : "smooth" });
      ask.classList.add("is-flash");
      setTimeout(() => ask.classList.remove("is-flash"), 1600);
    } else openAt("review", what, false);
  };
  tour.addEventListener("click", (e) => {
    const el = e.target.closest("[data-open]");
    if (el && tour.contains(el)) opened(el);
  });
  tour.addEventListener("keydown", (e) => {
    const el = e.target.closest?.("[data-open]");
    if (!el || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    opened(el);
  });
  document.addEventListener("click", (e) => {
    const el = e.target.closest("[data-tour]");
    if (!el || tour.contains(el)) return;
    const [scene, file] = el.dataset.tour.split(":");
    openAt(scene, file, true);
  });
  // The title bar's panel buttons hide and show the sidebar and the side panel.
  const LABELS = { side: ["Hide the sidebar", "Show the sidebar"], ctx: ["Hide the side panel", "Show the side panel"], focus: ["Focus mode: hide the panes", "Leave focus mode"] };
  tour.addEventListener("click", (e) => {
    const el = e.target.closest("[data-toggle]");
    if (!el || !tour.contains(el)) return;
    const which = el.dataset.toggle;
    // Focus mode hides both panes, or brings them back, as the app's does.
    if (which === "focus") {
      const on = !(win.classList.contains("is-folded") && win.classList.contains("is-bare"));
      win.classList.toggle("is-folded", on);
      win.classList.toggle("is-bare", on);
      sync();
      return;
    }
    win.classList.toggle(which === "side" ? "is-folded" : "is-bare");
    sync();
  });
  function sync() {
    const state = { side: win.classList.contains("is-folded"), ctx: win.classList.contains("is-bare") };
    win.querySelectorAll("[data-toggle][aria-pressed]").forEach((b) => {
      const which = b.dataset.toggle;
      const off = which === "focus" ? state.side && state.ctx : state[which];
      b.setAttribute("aria-pressed", String(off));
      b.setAttribute("aria-label", LABELS[which][off ? 1 : 0]);
    });
  }
  const unfold = () => {
    win.classList.remove("is-folded", "is-bare");
    sync();
    win.querySelectorAll("[data-fold]").forEach((el) => el.getAttribute("aria-expanded") === "false" && el.click());
    win.querySelectorAll(".tv-cmd.is-open").forEach((el) => { el.classList.remove("is-open"); el.setAttribute("aria-expanded", "false"); });
  };
  // What was not recorded says what it does in the app, as Merge does: the
  // words are the app's own (its tooltips, its shortcut sheet).
  const TELLS = {
    merge: "In the app, Merge runs git merge on the task's branch.",
    pr: "In the app, this pushes the branch and opens a pull request.",
    fork: "In the app, Fork starts a new task from here; this one stays as it is.",
    files: "In the app, this opens the files of the task's worktree.",
    python: "In the app, this chooses the Python for the task's commands and tests.",
    discard: "In the app, this discards the change and its worktree.",
    history: "In the app, the time machine plays back how the project came to be.",
    search: "In the app, Search (⌘K) finds tasks, pages, files and commands.",
    inbox: "In the app, the Inbox (⌘I) sorts every task into needs you, working and done.",
    ask: "In the app, Ask CodeNib has CodeNib run threads in your projects.",
    open: "In the app, Open a project (⌘O) opens a folder or a GitHub repository.",
    accounts: "In the app, Accounts (⌘,) is where Claude Code and Codex are signed in.",
    brand: "In the app, this menu opens a project or your accounts, and shows the version.",
    sub: "In the app, this opens what the subagent did, inside its task.",
    msg: ["In the app, this opens the whole message.", "This page shows its first line."],
    cmd: ["In the app, this unfolds the command and what it printed.", "The recording kept this line of it."],
    fold: "In the app, this unfolds the read and the command it stands for.",
    attach: "In the app, this adds files or pictures to your message.",
    stop: "In the app, this stops the agent (Esc).",
    earlier: ["This page replays the thread from its third message.", "In the app, this goes to that message."],
    turn: "In the app, Last turn shows only what the last message changed.",
    uses: "In the app, this opens cart.py at line 12, where Cart.total uses the change.",
    file: "In the app, this opens the file beside the conversation.",
    agent: "In the app, this picks who goes on with the thread: Claude Code or Codex.",
    mode: ["Auto: it works on its own; risky steps are held back.", "In the app, this sets how much it asks."],
    model: "In the app, this picks the model it runs on.",
    effort: "In the app, Effort sets how hard it thinks: more is slower and costs more.",
    worktree: ["task-escekz is this task's own git worktree.", "Your checkout stays as it was."],
    host: "In the app, this picks where it runs: this Mac, or a host over SSH.",
    context: ["3% of its context is used.", "In the app, this opens where it runs, its context, memory, MCP servers and skills."],
  };
  tour.addEventListener("click", (e) => {
    const el = e.target.closest("[data-tell]");
    if (!el || !tour.contains(el)) return;
    const key = el.dataset.tell;
    // A folded command shows the rest of its line, as far as it was recorded.
    if (key === "cmd") {
      const open = el.classList.toggle("is-open");
      el.setAttribute("aria-expanded", String(open));
    }
    if (key === "rename" || key === "sub") return sheet(key, el);
    const said = TELLS[key];
    if (!said) return;
    const [title, detail] = Array.isArray(said) ? said : [said, "This page only replays the run."];
    tell(title, detail);
  });
  // The rename task and the subagents open over the stage with what the
  // recording has of them: what the 10% task saw and said, and what it sent
  // them for. Their own conversations were not recorded.
  const CHEV = '<svg class="i" aria-hidden="true"><use href="#i-chevron-right"/></svg>';
  const SHEETS = {
    rename: () => ({
      crumb: "Rename the invoice's Total row to…",
      body: `<p class="sh-h">Another task, at the same time</p>
        <p>It ran in a worktree of its own while the 10% task worked. The 10% task checked on it:</p>
        <code class="sh-cmd">git status --short; git -C ../01mawv1ys4efjx5adh44gs0czf log --oneline …</code>
        <p>and wrote:</p>
        <blockquote>The other thread has committed its rename on the line just below the one I need, so I'll leave that line alone.</blockquote>
        <p class="sh-note">Its own conversation was not recorded for this page.</p>
        <p><button class="w-btn" type="button" data-sheet-go="said">See where the 10% task checked</button></p>`,
    }),
    sub: (el) => ({
      crumb: `10% off a line of 10 or more items. … ${CHEV} ${el.textContent.trim()}`,
      body: `<p class="sh-h">${el.textContent.trim()} <span>· subagent, done</span></p>
        <p>Subagent of “10% off a line of 10 or more items. Add a test and run it.”, sent for the thread's second message:</p>
        <blockquote>What uses price? Send two subagents, o…</blockquote>
        <p class="sh-note">Its steps were not recorded for this page. In the app, they open here, inside the task.</p>
        <p><button class="w-btn" type="button" data-sheet-go="talk">Back to the 10% task</button></p>`,
    }),
  };
  function sheet(key, from) {
    takeOver();
    const stage = win.querySelector(".aw-stage");
    stage.querySelector(".aw-sheet")?.remove();
    const { crumb, body } = SHEETS[key](from);
    const el = document.createElement("section");
    el.className = "aw-sheet";
    el.setAttribute("aria-label", from.textContent.trim());
    el.innerHTML = `<header class="aw-bar"><span class="aw-crumb"><span class="shop">shop</span>${CHEV}<span class="aw-title">${crumb}</span></span><span class="aw-acts"><button class="aw-ico" type="button" data-sheet-close aria-label="Close"><svg class="i" aria-hidden="true"><use href="#i-x"/></svg></button></span></header><div class="sh-body">${body}</div>`;
    stage.append(el);
    win.querySelectorAll(".aw-side .is-sheet").forEach((r) => r.classList.remove("is-sheet"));
    from.classList.add("is-sheet");
    el.querySelector("[data-sheet-close]").focus({ preventScroll: true });
  }
  const unsheet = () => {
    win.querySelector(".aw-sheet")?.remove();
    win.querySelectorAll(".aw-side .is-sheet").forEach((r) => r.classList.remove("is-sheet"));
  };
  tour.addEventListener("click", (e) => {
    if (e.target.closest("[data-sheet-close]")) return unsheet();
    const go2 = e.target.closest("[data-sheet-go]");
    if (!go2) return;
    const where = go2.dataset.sheetGo;
    unsheet();
    takeOver();
    // The conversation as the recording ends, with what was asked for marked.
    show("talk", false, (stage) => {
      if (where !== "said") return;
      stage.querySelectorAll(".tv-cmd, .tv-said").forEach((n) => {
        n.classList.add("is-flash");
        setTimeout(() => n.classList.remove("is-flash"), 1800);
      });
      stage.querySelector(".aw-talk")?.scrollTo({ top: 0 });
    });
    tabs.find((t) => t.dataset.scene === "talk")?.focus({ preventScroll: true });
  });
  tour.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && win.querySelector(".aw-sheet")) unsheet();
  });
  // Folders and the project fold their rows, as they do in the app.
  tour.addEventListener("click", (e) => {
    const el = e.target.closest("[data-fold]");
    if (!el || !tour.contains(el)) return;
    const open = el.getAttribute("aria-expanded") !== "true";
    el.setAttribute("aria-expanded", String(open));
    if (el.dataset.fold === "tasks") {
      const tasks = el.nextElementSibling;
      if (tasks) tasks.hidden = !open;
    } else {
      for (let row = el.nextElementSibling; row && row.classList.contains("in"); row = row.nextElementSibling) row.hidden = !open;
    }
  });
  // What acts as a button answers Enter and Space, as a button does.
  tour.addEventListener("keydown", (e) => {
    const el = e.target.closest?.('[role="button"]:is([data-tell], [data-fold], [data-go])');
    if (!el || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    el.click();
  });
  // The caption keeps one height through the scenes, its longest, so the page
  // below it does not move as they change.
  const sayBox = tour.querySelector(".tour-say");
  // Each scene with every line its caption can end on, and no other's.
  const back_ = (s) => `${FROM_BELOW[s]} <button class="next" type="button">Back to the line</button>`;
  const LONGEST = {
    talk: ['This is where Claude Code wrote tests/test_cart.py. <button class="next" type="button">Back to the review</button>', back_("talk")],
    allow: [
      'Allowed: Claude Code keeps the edit and goes on. <button class="next" type="button">Next: review a change</button>',
      'Claude Code is told no and goes on without that edit. <button class="next" type="button">Next: review a change</button>',
      back_("allow"),
    ],
    review: [back_("review")],
  };
  const fitSay = () => {
    const keep = [say.title.textContent, say.text.textContent, say.try.innerHTML];
    sayBox.style.minHeight = "";
    let most = 0;
    for (const [k, s] of Object.entries(SCENES)) {
      for (const line of [s.try, ...(LONGEST[k] || [])]) {
        say.title.textContent = s.title;
        say.text.textContent = s.text;
        say.try.innerHTML = line;
        most = Math.max(most, sayBox.offsetHeight);
      }
    }
    [say.title.textContent, say.text.textContent, say.try.innerHTML] = keep;
    sayBox.style.minHeight = `${most}px`;
  };
  let fitTimer = 0;
  addEventListener("resize", () => {
    clearTimeout(fitTimer);
    fitTimer = setTimeout(fitSay, 120);
  });
  document.fonts?.ready.then(fitSay);
  // A strip scrolled past its start fades on that side too; one that fits
  // does not fade at all.
  strip.addEventListener("scroll", () => strip.classList.toggle("is-scrolled", strip.scrollLeft > 2), { passive: true });
  const over = () => strip.classList.toggle("is-over", strip.scrollWidth > strip.clientWidth + 1);
  new ResizeObserver(over).observe(strip);
  document.fonts?.ready.then(over);
  // Start over replays the scene for the visitor, paused or not.
  tour.querySelector("[data-again]").addEventListener("click", () => {
    unfold();
    const was = playing;
    takeOver();
    if (was) {
      playing = true;
      mark();
    }
    show(scene, true);
  });

  let toastTimer = 0;
  // What the visitor last pressed, so a toast can stand near it.
  let pressed = [null, 0];
  const press = (e) => (pressed = [e.target, performance.now()]);
  win.addEventListener("pointerdown", press, true);
  win.addEventListener("keydown", press, true);
  // quiet: heard by a screen reader, while the scene shows the words itself.
  const tell = (title, detail = "", path = false, quiet = false) => {
    toast.innerHTML = "";
    toast.append(title);
    if (detail) {
      const small = document.createElement("small");
      small.className = path ? "is-path" : "";
      small.textContent = detail;
      toast.append(small);
    }
    // Low on the left, unless that covers what the visitor reads or uses: then
    // high or low on the right, whichever covers least. A control covered
    // counts far more than a line of text or code. A press in the title bar
    // is answered under the key that raised it, high on the right.
    const keep = (sel, weight) =>
      [...win.querySelectorAll(sel)].map((el) => [el.getBoundingClientRect(), weight]).filter(([r]) => r.height);
    const clear = [
      ...keep(".aw-stage .rv-head, .aw-stage .aw-box, .aw-stage .tv-you, .aw-stage .diff, .aw-stage .sh-cmd", 1),
      ...keep(".aw-stage .rv-seen, .aw-stage button, .aw-stage input", 50),
    ];
    const [by, at] = pressed;
    const high = by && performance.now() - at < 1500 && by.closest?.(".aw-bar");
    const covered = () => {
      const t = toast.getBoundingClientRect();
      return clear.reduce((sum, [r, w]) => sum + w * Math.max(0, Math.min(t.right, r.right) - Math.max(t.left, r.left)) * Math.max(0, Math.min(t.bottom, r.bottom) - Math.max(t.top, r.top)), 0);
    };
    let best = ["", Infinity];
    for (const spot of high ? ["is-top"] : ["", "is-top", "is-right"]) {
      toast.classList.remove("is-top", "is-right");
      if (spot) toast.classList.add(spot);
      const cost = covered();
      if (cost < best[1]) best = [spot, cost];
      if (!cost) break;
    }
    toast.classList.remove("is-top", "is-right");
    if (best[0]) toast.classList.add(best[0]);
    clearTimeout(toastTimer);
    if (quiet) {
      toast.classList.remove("is-on");
      return;
    }
    toast.classList.add("is-on");
    toastTimer = setTimeout(() => toast.classList.remove("is-on"), 2800);
  };

  // Keep the tab on show in the strip when the strip scrolls (phones).
  const reach = (tab) => {
    if (strip.scrollWidth <= strip.clientWidth) return;
    const box = strip.getBoundingClientRect();
    const r = tab.getBoundingClientRect();
    const left = strip.scrollLeft + r.left - box.left - 4;
    if (r.left < box.left || r.right > box.right - 28) strip.scrollTo({ left, behavior: still.matches ? "auto" : "smooth" });
  };

  // ---- one scene ----
  function frame(name) {
    scene = name;
    win.querySelectorAll(".aw-side .is-sheet").forEach((r) => r.classList.remove("is-sheet"));
    const s = SCENES[name];
    tabs.forEach((t) => {
      const on = t.dataset.scene === name;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      t.style.setProperty("--fill", 0);
      if (on) reach(t);
    });
    win.setAttribute("aria-labelledby", `tab-${name}`);
    win.dataset.scene = name;
    win.querySelectorAll(".aw-side [data-go]").forEach((b) => {
      const on = b.dataset.go === s.task;
      b.classList.toggle("is-on", on);
      if (on) b.setAttribute("aria-current", "true");
      else b.removeAttribute("aria-current");
    });
    say.title.textContent = s.title;
    say.text.textContent = s.text;
    say.try.innerHTML = s.try;
    say.hint.textContent = s.hint;
    say.back.hidden = true;
    toast.classList.remove("is-on");
  }
  // The review comes back with the visitor's choices in it.
  function restore(focus = true) {
    const back = kept;
    kept = null;
    const id = ++run;
    frame("review");
    keys = back.keys;
    now = 0;
    doneAt = 0;
    restMs = 0;
    rush = id;
    win.querySelector(".aw-stage").replaceWith(back.stage);
    if (focus) back.where.focus({ preventScroll: true });
    paint();
  }
  function show(name, animate, then) {
    const id = ++run;
    keys = null;
    if (name === "review") kept = null;
    now = 0;
    doneAt = null;
    rush = 0;
    frame(name);
    const s = SCENES[name];

    const stage = name === "talk" ? talk.cloneNode(true) : tour.querySelector(`#stage-${name}`).content.firstElementChild.cloneNode(true);
    win.querySelector(".aw-stage").replaceWith(stage);
    fitBoxes(stage);
    roving(win);
    stage.querySelectorAll("button.tv-file").forEach((b) =>
      b.addEventListener("click", () => b.setAttribute("aria-expanded", String(b.getAttribute("aria-expanded") === "false"))),
    );
    const moves = animate && !still.matches;
    if (!moves) rush = id;
    kick();
    const done = { talk: playTalk, allow: playAllow, review: playReview }[name](stage, id);
    Promise.resolve(done).then(() => {
      if (!live(id)) return;
      doneAt = now;
      restMs = 0;
      if (then) then(stage);
      if (playing) advance(id);
      paint();
    });
  }

  // Each group of buttons in the window is one stop for Tab, as a toolbar is
  // in the app: the arrow keys, Home and End move within it. The
  // conversation and the reply box keep their own stops.
  const GROUPS = ".aw-side, .aw-bar, .aw-ctx, .aw-status";
  const members = (g) =>
    [...g.querySelectorAll("a[href], button, [tabindex]")].filter(
      (e) => !e.disabled && e.closest(GROUPS) === g && !e.closest("[inert], [hidden]") && e.getClientRects().length,
    );
  const rove = (g, to) => members(g).forEach((e) => (e.tabIndex = e === to ? 0 : -1));
  const roving = (root) => {
    for (const g of root.querySelectorAll(GROUPS)) {
      if (g.matches(".aw-bar, .aw-status")) {
        g.setAttribute("role", "toolbar");
        if (!g.hasAttribute("aria-label")) g.setAttribute("aria-label", "Task");
      }
      const all = members(g);
      rove(g, all.find((e) => e.tabIndex === 0 && e.matches(":focus")) || all[0]);
    }
  };
  win.addEventListener("focusin", (e) => {
    const g = e.target.closest(GROUPS);
    if (g && members(g).includes(e.target)) rove(g, e.target);
  });
  win.addEventListener("keydown", (e) => {
    const g = e.target.closest(GROUPS);
    if (!g || e.altKey || e.metaKey || e.ctrlKey || e.target.matches("input, textarea")) return;
    const all = members(g),
      at = all.indexOf(e.target);
    if (at < 0) return;
    const across = g.matches(".aw-bar, .aw-status");
    const to = { [across ? "ArrowRight" : "ArrowDown"]: at + 1, [across ? "ArrowLeft" : "ArrowUp"]: at - 1, Home: 0, End: all.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = all[(to + all.length) % all.length];
    rove(g, next);
    next.focus();
  });
  roving(win);
  // A group's one stop must be one that shows: the sidebar and panes come
  // and go with the width.
  let roveTimer = 0;
  addEventListener("resize", () => {
    clearTimeout(roveTimer);
    roveTimer = setTimeout(() => {
      for (const g of win.querySelectorAll(GROUPS)) {
        const all = members(g);
        if (!all.some((e) => e.tabIndex === 0)) rove(g, all[0]);
      }
    }, 150);
  });

  // Reveal [data-at] steps in order; rows of a diff one after another.
  // On a phone the reply box says the first part of what the app says.
  const narrow = matchMedia("(max-width: 540px)");
  const fitBoxes = (root) =>
    root.querySelectorAll("input[data-short]").forEach((i) => {
      i.dataset.long ??= i.placeholder;
      i.placeholder = narrow.matches ? i.dataset.short : i.dataset.long;
    });
  narrow.addEventListener("change", () => fitBoxes(win));
  const steps = (stage) => [...stage.querySelectorAll("[data-at]")].sort((a, b) => a.dataset.at - b.dataset.at);
  const reveal = (el) => {
    el.classList.remove("is-later");
    el.classList.add("is-now");
  };
  // Scroll the conversation so that el shows whole, its top first.
  const follow = (stage, el) => {
    const pane = stage.querySelector(".aw-talk");
    if (!pane || !el) return;
    // Layout positions, so a step still sliding in is measured where it lands.
    const at = (e) => {
      let y = 0;
      for (let n = e; n && n !== pane; n = n.offsetParent) y += n.offsetTop;
      return y;
    };
    const view = pane.clientHeight;
    const top = at(el);
    const bottom = top + el.offsetHeight;
    if (bottom <= pane.scrollTop + view - 16) return;
    const least = Math.min(bottom - view + 16, top - 12);
    // The pane fades its top 10px: a step lands just below it, a diff row at
    // its edge, so no line is left half faded.
    const marks = [
      ...[...pane.querySelectorAll("[data-at]")].map((s) => at(s) - 10),
      ...[...pane.querySelectorAll("[data-rows] > div")].map(at),
    ];
    const down = marks.filter((m) => m >= least && m <= top - 12);
    const up = marks.filter((m) => m < least && m >= bottom - view);
    const to = down.length ? Math.min(...down) : up.length ? Math.max(...up) : least;
    // Room at the end of the conversation for the step to reach the top.
    let room = pane.querySelector(".tv-room");
    if (!room) {
      room = document.createElement("div");
      room.className = "tv-room";
      room.setAttribute("aria-hidden", "true");
      pane.append(room);
    }
    room.style.height = "0px";
    room.style.height = `${Math.max(0, to - (pane.scrollHeight - view))}px`;
    pane.scrollTop = to;
  };
  const status = (stage, text, working) => {
    const bar = stage.querySelector("[data-status]");
    if (!bar) return;
    bar.classList.toggle("is-working", working);
    bar.querySelector("[data-say]").textContent = text;
    if (seen && !playing && heard && heard.textContent !== text) heard.textContent = text;
    let spin = bar.querySelector(".spin");
    if (working && !spin) {
      bar.insertAdjacentHTML("afterbegin", '<svg class="i spin is-turning" aria-hidden="true"><use href="#i-loader-circle"/></svg>');
    } else if (!working && spin) spin.remove();
    bar.querySelector(".aw-dot").hidden = working;
  };
  async function stream(stage, id, list, gap) {
    for (const el of list) {
      if (!live(id)) return false;
      if (el.hasAttribute("data-words")) {
        const text = el.textContent;
        const words = text.split(" ");
        reveal(el);
        if (rush !== id) {
          el.classList.add("caret");
          for (let i = 0; i < words.length && rush !== id; i++) {
            el.textContent = words.slice(0, i + 1).join(" ");
            await sleep(id, 26);
            if (!live(id)) return false;
          }
          el.classList.remove("caret");
        }
        el.textContent = text;
      } else {
        const folded = el.querySelector('.tv-file[aria-expanded="false"]');
        const rows = folded ? [] : [...el.querySelectorAll("[data-rows] > div")];
        rows.forEach((r) => r.classList.add("is-later"));
        reveal(el);
        await sleep(id, 140);
        for (const r of rows) {
          if (!live(id)) return false;
          reveal(r);
          if (rush !== id) await sleep(id, 48);
        }
      }
      if (rush !== id) follow(stage, el);
      await sleep(id, gap);
    }
    return live(id);
  }
  const box = (stage, reply) => {
    const form = stage.querySelector("[data-box]");
    if (!form) return;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = form.elements.say;
      const words = input.value.trim();
      if (!words) return;
      input.value = "";
      finish();
      // The replay ends first, so the message comes after every step.
      queueMicrotask(() => {
        const list = stage.querySelector(".tv");
        list.querySelectorAll(".is-later").forEach(reveal);
        const you = document.createElement("li");
        you.className = "tv-you is-now";
        you.innerHTML = '<svg class="i" aria-hidden="true"><use href="#i-chevron-right"/></svg><span></span>';
        you.querySelector("span").textContent = words;
        const note = document.createElement("li");
        note.className = "tv-in";
        note.innerHTML = `<p class="tv-note is-now">${reply}</p>`;
        list.append(you, note);
        const pane = stage.querySelector(".aw-talk");
        pane.scrollTop = pane.scrollHeight;
      });
    });
  };

  async function playTalk(stage, id) {
    box(stage, "This page replays a recorded run, so nobody answers here. In the app, Claude Code takes it up now.");
    const list = steps(stage).slice(1);
    list.forEach((el) => el.classList.add("is-later"));
    // What the change adds up to shows once its edits have.
    stage.classList.add("is-replaying");
    status(stage, "Claude Code is working", true);
    // On a phone the window is mostly conversation: its first reply is
    // already there when the replay starts, not seconds of an empty window.
    const ready = narrow.matches ? 2 : 0;
    list.slice(0, ready).forEach(reveal);
    await sleep(id, 420);
    if (!(await stream(stage, id, list.slice(ready), 260))) return;
    stage.classList.remove("is-replaying");
    status(stage, "Waiting for your review", false);
  }

  async function playAllow(stage, id) {
    box(stage, "This page replays a recorded run, so nobody answers here. In the app, Claude Code reads it at its next step.");
    const ask = stage.querySelector("[data-ask]");
    const answer = (kind, byHand = false) => {
      if (ask.hidden) return;
      ask.hidden = true;
      const shown = stage.querySelector(kind === "deny" ? "[data-denied]" : "[data-edited]");
      shown.hidden = false;
      shown.classList.add("is-now");
      shown.tabIndex = -1;
      if (byHand) shown.focus({ preventScroll: true });
      status(stage, "Claude Code is working", true);
      follow(stage, shown);
      say.try.innerHTML = kind === "deny"
        ? 'Claude Code is told no and goes on without that edit. <button class="next" type="button" data-go="review">Next: review a change</button>'
        : 'Allowed: Claude Code keeps the edit and goes on. <button class="next" type="button" data-go="review">Next: review a change</button>';
      say.hint.textContent = kind === "deny" ? "Told no. Next: review a change" : "Allowed. Next: review a change";
      // The recording ends as the agent goes on: the spinner stops soon after.
      sleep(id, 2000, true).then(() => live(id) && stage.querySelector("[data-status] .spin")?.classList.remove("is-turning"));
    };
    ask.querySelectorAll("[data-answer]").forEach((b) => b.addEventListener("click", (e) => answer(b.dataset.answer, e.isTrusted)));
    const list = steps(stage).slice(1);
    list.forEach((el) => el.classList.add("is-later"));
    status(stage, "Claude Code is working", true);
    await sleep(id, 380);
    if (!(await stream(stage, id, list.slice(0, -1), 300))) return;
    reveal(ask);
    status(stage, "Claude Code asks for your OK", false);
    follow(stage, ask);
    if (!playing || rush === id) return;
    // Long enough to read the question and answer it yourself.
    await sleep(id, 4200);
    if (!live(id) || !playing || ask.hidden || rush === id) return;
    const yes = ask.querySelector('[data-answer="allow"]');
    yes.classList.add("is-pressed");
    await sleep(id, 220);
    if (live(id) && rush !== id) answer("allow");
  }

  async function playReview(stage, id) {
    const files = [...stage.querySelectorAll("[data-file]")].map((el) => ({
      el,
      path: el.getAttribute("aria-label"),
      box: el.querySelector("[data-seen]"),
      fold: el.querySelector("[data-fold]"),
      hunk: el.querySelector("[data-hunk]"),
      state: el.querySelector("[data-hunk]") ? "open" : "none",
    }));
    const count = stage.querySelector("[data-seen-n]");
    const hint = stage.querySelector("[data-v-hint]");
    const note = stage.querySelector("[data-rv-note]");
    let noteTimer = 0;
    const inRow = (title, detail, path = false) => {
      note.textContent = detail ? `${title} · ${detail}` : title;
      note.hidden = false;
      hint.classList.add("is-away");
      clearTimeout(noteTimer);
      noteTimer = setTimeout(() => {
        note.hidden = true;
        hint.classList.remove("is-away");
      }, 2800);
      tell(title, detail, path, true);
    };
    const seenNow = () => files.filter((f) => f.el.classList.contains("is-seen")).length;
    // The keys act on the first open part of a file not yet seen, as in the app.
    const nextHunk = () => files.find((f) => !f.el.classList.contains("is-seen") && f.state === "open");
    const relabel = () => {
      const next = nextHunk();
      for (const f of files) {
        if (!f.hunk) continue;
        const [x, a] = f.hunk.querySelectorAll("[data-key]");
        x.innerHTML = f === next ? " <kbd>x</kbd>" : "";
        a.innerHTML = f === next ? " <kbd>a</kbd>" : "";
        for (const [el, key] of [[x, "x"], [a, "a"]]) {
          if (f === next) el.parentElement.setAttribute("aria-keyshortcuts", key);
          else el.parentElement.removeAttribute("aria-keyshortcuts");
        }
      }
      const n = seenNow();
      count.textContent = String(n);
      hint.hidden = n === files.length;
    };
    const decide = (f, how) => {
      if (!f || f.state !== "open") return;
      f.state = how;
      f.hunk.querySelector("[data-hunk-acts]").hidden = true;
      const mark = f.hunk.querySelector("[data-hunk-done]");
      mark.hidden = false;
      mark.textContent = how === "accept" ? "Applied" : "Discarded";
      f.hunk.classList.toggle("is-discarded", how === "reject");
      inRow(how === "accept" ? "Applied to shop" : "Discarded", f.path, true);
      relabel();
    };
    const see = (f, on) => {
      f.el.classList.toggle("is-seen", on);
      f.box.checked = on;
      f.fold.setAttribute("aria-expanded", String(!on));
      f.fold.title = on ? "Show its changes" : "Fold it as seen";
      relabel();
    };
    for (const f of files) {
      f.box.addEventListener("change", () => see(f, f.box.checked));
      f.fold.addEventListener("click", () => see(f, !f.el.classList.contains("is-seen")));
      f.el.querySelectorAll("[data-decide]").forEach((b) => b.addEventListener("click", () => decide(f, b.dataset.decide)));
      // The speech mark leads to the step of the conversation that wrote it.
      const where = f.el.querySelector("[data-where]");
      if (where)
        where.addEventListener("click", () => {
          takeOver();
          const back = { stage, keys, where };
          show("talk", false, (talkStage) => {
            const file = [...talkStage.querySelectorAll("button.tv-file")].find((b) => f.path.endsWith(b.firstChild.textContent.trim()));
            if (!file) return;
            file.setAttribute("aria-expanded", "true");
            const step = file.closest("[data-at]") || file;
            const pane = talkStage.querySelector(".aw-talk");
            pane.scrollTop += step.getBoundingClientRect().top - pane.getBoundingClientRect().top - 12;
            step.classList.add("is-sought");
            file.focus({ preventScroll: true });
            say.try.innerHTML = `This is where Claude Code wrote ${f.path}. <button class="next" type="button" data-go="review" data-back>Back to the review</button>`;
            say.hint.textContent = "";
            say.back.hidden = false;
          });
          kept = back;
          // The title bar's Review leads back too: keep it on screen.
          if (win.getBoundingClientRect().top < 64) win.scrollIntoView({ block: "start", behavior: still.matches ? "auto" : "smooth" });
        });
    }
    stage.querySelector("[data-apply-all]").addEventListener("click", () => {
      const open = files.filter((f) => f.state === "open");
      open.forEach((f) => decide(f, "accept"));
      if (open.length) inRow("Applied to shop", `${open.length} ${open.length === 1 ? "part" : "parts"}`);
      else inRow("Nothing left to apply");
    });
    stage.querySelector('[data-merge="merge"]').addEventListener("click", () => tell("In the app, Merge runs git merge on the task's branch.", "This page only replays the run."));
    stage.querySelector('[data-merge="pr"]').addEventListener("click", () => tell("In the app, this pushes the branch and opens a pull request.", "This page only replays the run."));
    keys = (e) => {
      if (e.key === "a") decide(nextHunk(), "accept");
      else if (e.key === "x") decide(nextHunk(), "reject");
      else if (e.key === "v") {
        const f = files.find((g) => !g.el.classList.contains("is-seen"));
        if (f) see(f, true);
      } else return false;
      return true;
    };
    relabel();
    if (!playing) return;
    // The tour applies the first file and folds it as seen, as a reader would.
    await sleep(id, 1500);
    if (!live(id) || !playing || rush === id) return;
    const first = files[0];
    first.hunk.querySelector('[data-decide="accept"]').classList.add("is-pressed");
    await sleep(id, 220);
    if (!live(id) || rush === id) return;
    decide(first, "accept");
    await sleep(id, 1500);
    if (live(id) && playing && rush !== id) see(first, true);
  }

  // Review's keys: a applies, x discards, v folds as seen, as in the app.
  document.addEventListener("keydown", (e) => {
    if (scene !== "review" || !keys || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target.closest("input, textarea, [contenteditable]")) return;
    // The keys work while the visitor is at the tour: focus in it, the pointer
    // over it, or nothing focused and the window on screen.
    const box = win.getBoundingClientRect();
    const onScreen = box.bottom > 0 && box.top < innerHeight;
    const idle = document.activeElement === document.body || !document.activeElement;
    if (!tour.contains(document.activeElement) && !tour.matches(":hover") && !(idle && onScreen)) return;
    if (keys(e)) {
      takeOver();
      e.preventDefault();
    }
  });
  show("talk", false);
  fitSay();
  mark();

  // Start when the window is on screen; hold still while it is not.
  const io = new IntersectionObserver(
    ([entry]) => {
      if (entry.intersectionRatio >= 0.35 && !seen) {
        seen = true;
        if (!still.matches) {
          playing = true;
          mark();
          show("talk", true);
        }
      }
      away = !entry.isIntersecting || document.hidden;
      kick();
    },
    { threshold: [0, 0.35] },
  );
  io.observe(win);
  document.addEventListener("visibilitychange", () => {
    away = document.hidden;
    if (!document.hidden) {
      const r = win.getBoundingClientRect();
      away = r.bottom < 0 || r.top > innerHeight;
    }
    kick();
  });
}

// ---- Why: from a line to the words that asked for it ----
export function mountWhy(root) {
  const ed = root.querySelector(".ed");
  const card = root.querySelector("#why-card");
  const button = root.querySelector("[data-why]");
  const line = root.querySelector("[data-line]");
  const parts = root.querySelectorAll("[data-lit]");
  // The hint says what the next click, key or tap does, so it follows the card.
  const hint = {
    keys: root.querySelector(".why-try .if-keys"),
    touch: root.querySelector(".why-try .if-touch"),
  };
  const open = (on) => {
    card.hidden = !on;
    ed.classList.toggle("is-asking", on);
    button.setAttribute("aria-expanded", String(on));
    line.setAttribute("aria-expanded", String(on));
    if (hint.keys)
      hint.keys.innerHTML = on
        ? "<kbd>Esc</kbd> or a click on line 5 closes the card; <kbd>⌘Y</kbd> in the editor brings it back."
        : "click line 5, or press <kbd>⌘Y</kbd> in the editor, to open the card.";
    if (hint.touch) hint.touch.textContent = on ? "tap line 5 to close the card, and again to bring it back." : "tap line 5 to open the card, and again to close it.";
  };
  let lit = null;
  let pinned = null; // the row last clicked or tapped stays lit
  const light = (part) => {
    lit = part;
    card.querySelectorAll("[data-part]").forEach((s) => s.classList.toggle("is-lit", s.dataset.part === part));
    parts.forEach((b) => b.classList.toggle("is-lit", b.dataset.lit === part));
  };
  // The other lines answer too, with what the recording has for them: line 1
  // came from the same request as line 5; the rest the recorded run left as
  // they were. The app reads git and older sessions as well; this page has
  // only the recording.
  const note = root.querySelector("#why-note");
  const others = [...root.querySelectorAll("[data-line-n]")];
  const REQUEST = card.querySelector('[data-part="for"] .wc-go > span')?.textContent ?? "";
  const shut = () => {
    note.hidden = true;
    others.forEach((b) => {
      b.setAttribute("aria-expanded", "false");
      b.parentElement.classList.remove("is-asked");
    });
  };
  // The line last asked about by a click: Safari does not focus a clicked
  // button, so ⌘Y after a click on a line still knows which line it was.
  let asked = null;
  const ask = (b, toggle = true) => {
    const n = b.dataset.lineN;
    asked = b;
    if (!note.hidden && b.getAttribute("aria-expanded") === "true") return void (toggle && shut());
    open(false);
    shut();
    note.setAttribute("aria-label", `Why line ${n} is there`);
    note.innerHTML =
      n === "1"
        ? `<section><p class="wc-h">Written for</p><p>${REQUEST}</p><p class="by">Claude Code · the same run as line 5</p></section><p class="wn-more">This page has the full answer, with its uses and docs, for line 5. <button type="button" class="wn-go">Ask line 5</button></p>`
        : `<section><p class="wc-h">Line ${n}</p><p>Not changed in the recorded conversation.</p></section><p class="wn-more">In the app, <kbd>⌘Y</kbd> also reads git and older sessions for it; this page has only the recording. <button type="button" class="wn-go">Ask line 5</button></p>`;
    const box = note.offsetParent?.getBoundingClientRect();
    const r = b.getBoundingClientRect();
    if (box) note.style.top = `${Math.round(r.bottom - box.top + 6)}px`;
    note.hidden = false;
    b.setAttribute("aria-expanded", "true");
    b.parentElement.classList.add("is-asked");
  };
  others.forEach((b) => b.addEventListener("click", () => ask(b)));
  // A click anywhere else puts the card for another line away.
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-line-n]")) asked = null;
    if (!note.hidden && !note.contains(e.target) && !e.target.closest("[data-line-n]")) shut();
  });
  note.addEventListener("click", (e) => {
    if (!e.target.closest(".wn-go")) return;
    shut();
    open(true);
    line.focus();
  });
  button.addEventListener("click", () => {
    shut();
    open(card.hidden);
  });
  line.addEventListener("click", () => {
    asked = null;
    shut();
    open(card.hidden);
  });
  parts.forEach((b) => {
    const on = () => {
      open(true);
      light(b.dataset.lit);
    };
    b.addEventListener("pointerenter", on);
    b.addEventListener("focus", on);
    // Where the rows sit above the editor (narrow screens), a tap brings the
    // part it lights into view.
    b.addEventListener("click", () => {
      pinned = b.dataset.lit;
      on();
      const part = card.querySelector(`[data-part="${b.dataset.lit}"]`);
      const r = part?.getBoundingClientRect();
      // The editor clips its overflow, so the page itself is scrolled.
      const by = r ? (r.top < 72 ? r.top - 72 : r.bottom > innerHeight - 16 ? r.bottom - innerHeight + 16 : 0) : 0;
      if (by) scrollBy({ top: by, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    });
    b.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && lit === b.dataset.lit && pinned !== b.dataset.lit && light(pinned));
    b.addEventListener("blur", () => {
      if (pinned === b.dataset.lit) pinned = null;
      if (lit === b.dataset.lit) light(pinned);
    });
  });
  document.addEventListener("keydown", (e) => {
    const here = ed.contains(document.activeElement) || ed.matches(":hover");
    // Esc puts a card away from anywhere on the page while the editor is on
    // screen; ⌘Y needs the reader at the editor.
    const box = ed.getBoundingClientRect();
    const onScreen = box.bottom > 0 && box.top < innerHeight;
    if (!here && !(e.key === "Escape" && onScreen)) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      // ⌘Y asks about the line that has focus, or was last clicked; with
      // none, about line 5. It opens; it does not close.
      const at = document.activeElement?.closest?.("[data-line-n]") || asked;
      if (at) ask(at, false);
      else {
        shut();
        open(true);
      }
    } else if (e.key === "Escape" && !note.hidden) {
      const from = others.find((b) => b.getAttribute("aria-expanded") === "true");
      shut();
      if (here) from?.focus({ preventScroll: true });
    } else if (e.key === "Escape" && !card.hidden) {
      open(false);
      if (here) line.focus({ preventScroll: true });
    }
  });
  open(!card.hidden);
  if (still.matches) return;
  // Shown once as if ⌘Y were pressed, when the editor comes into view, unless
  // the reader got there first.
  open(false);
  let touched = false;
  for (const kind of ["pointerdown", "keydown"]) ed.addEventListener(kind, () => (touched = true), { once: true });
  const io = new IntersectionObserver(
    ([entry]) => {
      if (!entry.isIntersecting) return;
      io.disconnect();
      setTimeout(() => {
        const key = button.querySelector("kbd");
        key.classList.add("is-pressed");
        setTimeout(() => {
          key.classList.remove("is-pressed");
          if (card.hidden && (!note || note.hidden) && !touched) open(true);
        }, 240);
      }, 700);
    },
    { threshold: 0.6 },
  );
  io.observe(ed);
}
