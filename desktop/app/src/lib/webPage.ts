import { useSyncExternalStore } from "react";

// The project's web page in a tab: which address each checkout's shows.

const shown = new Map<string, string>();
const heard = new Set<() => void>();
const listen = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));

export const useWebAddress = (place: string): string => useSyncExternalStore(listen, () => shown.get(place) ?? "");

export function showAddress(place: string, url: string) {
  if (url) shown.set(place, url);
  else shown.delete(place);
  heard.forEach((tell) => tell());
}

/** An address of this machine, which the window can show; "" for any other.
 *  A server that listens everywhere is reached at localhost. */
export function ownAddress(text: string): string {
  const typed = text.trim();
  const full = /^https?:\/\//i.test(typed) ? typed : /^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|\d{2,5}(\/|$))/i.test(typed) ? `http://${typed.replace(/^(\d{2,5})(?=\/|$)/, "localhost:$1")}` : "";
  try {
    const url = new URL(full);
    if (["0.0.0.0", "[::1]", "[::]"].includes(url.hostname)) url.hostname = "localhost";
    return ["localhost", "127.0.0.1"].includes(url.hostname) ? url.href : "";
  } catch {
    return "";
  }
}
