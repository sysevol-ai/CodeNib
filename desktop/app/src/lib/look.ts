import { useEffect, useState } from "react";

type Mode = "light" | "dark";
const KEY = "codenib.look";
const CHANGED = "codenib:look";

/** Light or dark as the person last chose it, if they did. */
function chosen(): Mode | null {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

/** Light or dark: the system's, unless the person switched it (View ▸ Toggle
 *  Light/Dark, kept between launches). It lands on <html> as .light or .dark
 *  so portalled menus and dialogs follow it too. */
export function useSystemMode(): Mode {
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const [system, setSystem] = useState<Mode>(media.matches ? "dark" : "light");
  const [pick, setPick] = useState<Mode | null>(chosen);
  useEffect(() => {
    const update = () => setSystem(media.matches ? "dark" : "light");
    const picked = () => setPick(chosen());
    media.addEventListener("change", update);
    window.addEventListener(CHANGED, picked);
    return () => {
      media.removeEventListener("change", update);
      window.removeEventListener(CHANGED, picked);
    };
  }, [media]);
  const mode = pick ?? system;
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", mode === "dark");
    root.classList.toggle("light", mode === "light");
  }, [mode]);
  return mode;
}

/** Switch to the other look; the one switched to. Switching back to the
 *  system's own look follows the system again. */
export function toggleLook(): Mode {
  const now: Mode = document.documentElement.classList.contains("dark") ? "dark" : "light";
  const next: Mode = now === "dark" ? "light" : "dark";
  const system: Mode = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  try {
    if (next === system) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, next);
  } catch {
    // Only the next launch's look depends on it.
  }
  window.dispatchEvent(new Event(CHANGED));
  return next;
}

/** Typewriter scrolling in the code editor: the line typed on stays in the
 *  middle. Kept between launches; an editor open now switches at once. */
export function toggleTypewriter() {
  const key = "codenib.typewriter";
  try {
    const on = localStorage.getItem(key) === "on";
    if (!document.querySelector(".cm-editor")) {
      localStorage.setItem(key, on ? "off" : "on");
      return;
    }
  } catch {
    // Only the next launch's choice depends on it.
  }
  window.dispatchEvent(new Event("codenib:typewriter"));
}
