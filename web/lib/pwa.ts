// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

/// <reference types="vite/client" />

/** The installed app's service worker. */

import { assetUrl } from "@/lib/runtime";

const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/** Whether this page may register the service worker. */
export function serviceWorkerAllowed(
  location: Pick<Location, "protocol" | "hostname">,
  production: boolean,
  supported: boolean,
): boolean {
  if (!production || !supported) return false;
  return location.protocol === "https:" || LOOPBACK.has(location.hostname);
}

/**
 * Register sw.js, which caches nothing and only answers offline page loads.
 * Registration waits for the page to load, so it never delays the first view.
 */
export function registerServiceWorker(): void {
  if (
    !serviceWorkerAllowed(
      window.location,
      import.meta.env.PROD,
      "serviceWorker" in navigator,
    )
  )
    return;
  const register = () => {
    navigator.serviceWorker.register(assetUrl("/sw.js")).catch(() => {
      // The Wiki works the same without it; only installing as an app needs it.
    });
  };
  if (document.readyState === "complete") register();
  else window.addEventListener("load", register, { once: true });
}
