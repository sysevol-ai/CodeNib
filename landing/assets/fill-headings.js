// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Section headings fill in word by word as they scroll into view, ending in
// the colours the page already gives them: white, then the dimmer second line.
// Without JavaScript, or with reduced motion, headings simply show as written.
const headings = matchMedia("(prefers-reduced-motion: reduce)").matches
  ? []
  : [...document.querySelectorAll("main h2")];

const groups = headings.map((heading) => {
  const words = [];
  const walker = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode);
  for (const text of texts) {
    const parts = text.textContent.split(/(\s+)/);
    if (parts.every((part) => !part.trim())) continue;
    const frag = document.createDocumentFragment();
    for (const part of parts) {
      if (!part) continue;
      if (!part.trim()) {
        frag.append(part);
        continue;
      }
      const word = document.createElement("span");
      word.className = "fill-word";
      word.textContent = part;
      frag.append(word);
      words.push(word);
    }
    text.replaceWith(frag);
  }
  return { heading, words };
});

let frame = 0;
function paint() {
  frame = 0;
  const view = innerHeight;
  const start = view * 0.92;
  const end = view * 0.5;
  for (const { heading, words } of groups) {
    const top = heading.getBoundingClientRect().top;
    const progress = Math.min(1, Math.max(0, (start - top) / (start - end)));
    const n = words.length;
    words.forEach((word, i) => {
      const f = Math.min(1, Math.max(0, (progress * (n + 2.5) - i) / 2.5));
      word.style.setProperty("--f", f.toFixed(3));
    });
  }
}
function schedule() {
  if (!frame) frame = requestAnimationFrame(paint);
}
if (groups.length) {
  paint();
  addEventListener("scroll", schedule, { passive: true });
  addEventListener("resize", schedule, { passive: true });
}
