import { useSyncExternalStore } from "react";

// How the person likes code shown, kept on this Mac and the same in every file.

export interface CodeView {
  numbers: boolean;
  wrap: boolean;
  /** A line in the margin beside what an agent wrote. */
  agents: boolean;
  /** Who last changed each line, in a column. */
  blame: boolean;
}

const KEY = "codenib.code-view";
const USUAL: CodeView = { numbers: true, wrap: false, agents: true, blame: false };

function read(): CodeView {
  try {
    return { ...USUAL, ...(JSON.parse(localStorage.getItem(KEY) ?? "{}") as Partial<CodeView>) };
  } catch {
    return USUAL;
  }
}

let now = read();
const heard = new Set<() => void>();
const listen = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));

export const useCodeView = () => useSyncExternalStore(listen, () => now);

export function flipCodeView(what: keyof CodeView) {
  now = { ...now, [what]: !now[what] };
  localStorage.setItem(KEY, JSON.stringify(now));
  heard.forEach((tell) => tell());
}

/** The choices as a menu lists them, with Delta's own keys. */
export const CODE_VIEW: { what: keyof CodeView; on: string; off: string; keys?: string }[] = [
  { what: "numbers", on: "Hide line numbers", off: "Show line numbers", keys: "⌘;" },
  { what: "wrap", on: "Stop wrapping lines", off: "Wrap long lines", keys: "⌥Z" },
  { what: "agents", on: "Hide what agents wrote", off: "Mark what agents wrote" },
  { what: "blame", on: "Hide blame column", off: "Show blame column", keys: "⇧⌘B" },
];

window.addEventListener("keydown", (e) => {
  const what =
    e.metaKey && !e.shiftKey && !e.altKey && e.key === ";"
      ? "numbers"
      : e.altKey && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.code === "KeyZ"
        ? "wrap"
        : e.metaKey && e.shiftKey && !e.altKey && e.code === "KeyB"
          ? "blame"
          : null;
  if (!what || !document.querySelector(".file-editor")) return;
  // ⌥Z types a letter in a message; only the code takes it as a key.
  if (what === "wrap" && (e.target as HTMLElement).matches?.("input, textarea")) return;
  e.preventDefault();
  e.stopPropagation();
  flipCodeView(what);
}, true);
