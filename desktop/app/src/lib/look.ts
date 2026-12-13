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
