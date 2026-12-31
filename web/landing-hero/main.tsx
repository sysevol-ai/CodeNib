// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

// Entry for the codenib.ai hero, built by vite.landing.config.ts into
// landing/assets/hero-map/. A page with #codenib-hero-field gets the field of
// points; a page with #codenib-hero-map gets the boxed map. Either replaces
// the static preview inside its mount once it loads.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import FieldHero from "./FieldHero";
import LandingMap, { type CapturedMap } from "./LandingMap";
import captured from "./maps";

const field = document.getElementById("codenib-hero-field");
const boxed = document.getElementById("codenib-hero-map");
const mount = field ?? boxed;
if (mount) {
  const demo = mount.dataset.demo || "https://demo.codenib.ai";
  const maps = captured as CapturedMap[];
  createRoot(mount).render(
    <StrictMode>
      {field ? (
        <FieldHero maps={maps} demo={demo} pausable={field.dataset.pause === "true"} />
      ) : (
        <LandingMap maps={maps} demo={demo} />
      )}
    </StrictMode>,
  );
}
