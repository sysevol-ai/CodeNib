import type { KeyboardEvent } from "react";

const ROW = "[data-sidebar=menu-button], [data-sidebar=menu-sub-button]";

// Letters typed within a moment of each other, to jump to a row by name.
let typed = "";
let typedAt = 0;

function indent(row: HTMLElement): number {
  return row.getBoundingClientRect().left + parseFloat(getComputedStyle(row).paddingLeft || "0");
}

/** Arrow keys in the sidebar, as in an editor's project panel: up and down
 *  move between rows, right opens a folder (or steps into it), left closes
 *  it (or goes to its parent), Home and End go to the ends. */
export function onTreeKey(event: KeyboardEvent<HTMLElement>) {
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  const row = (event.target as HTMLElement).closest<HTMLElement>(ROW);
  if (!row || !event.currentTarget.contains(row)) return;
  const rows = [...event.currentTarget.querySelectorAll<HTMLElement>(ROW)].filter(
    (r) => r.offsetParent !== null && !r.closest("[inert]"),
  );
  const at = rows.indexOf(row);
  const chevron = row.querySelector<HTMLElement>(".sb-chev");
  const isOpen = chevron?.dataset.open === "yes";
  let next: HTMLElement | undefined;
  switch (event.key) {
    case "ArrowDown":
      next = rows[at + 1];
      break;
    case "ArrowUp":
      next = rows[at - 1];
      break;
    case "Home":
      next = rows[0];
      break;
    case "End":
      next = rows[rows.length - 1];
      break;
    case "ArrowRight":
      if (chevron && !isOpen) row.click();
      else if (chevron) next = rows[at + 1];
      else return;
      break;
    case "ArrowLeft":
      if (chevron && isOpen) row.click();
      else {
        const mine = indent(row);
        for (let i = at - 1; i >= 0; i--)
          if (rows[i].querySelector(".sb-chev") && indent(rows[i]) < mine - 1) {
            next = rows[i];
            break;
          }
        if (!next) return;
      }
      break;
    default: {
      // Type a name to jump to the next row that starts with it.
      if (event.key.length !== 1 || event.key === " ") return;
      const now = Date.now();
      typed = now - typedAt < 700 ? typed + event.key.toLowerCase() : event.key.toLowerCase();
      typedAt = now;
      const name = (r: HTMLElement) => (r.textContent ?? "").trim().toLowerCase().replace(/^[._]+/, "");
      const order = [...rows.slice(at + (typed.length === 1 ? 1 : 0)), ...rows.slice(0, at + (typed.length === 1 ? 1 : 0))];
      next = order.find((r) => name(r).startsWith(typed.replace(/^[._]+/, "")));
      if (!next) return;
    }
  }
  event.preventDefault();
  next?.focus();
  next?.scrollIntoView({ block: "nearest" });
}
