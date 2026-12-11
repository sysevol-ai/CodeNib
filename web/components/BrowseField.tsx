// SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from "react";

import WikiField from "@/components/WikiField";
import { loadMap } from "@/components/MapThumb";
import type { WikiAreaMap } from "@/lib/api";
import type { FieldScene } from "@/lib/pointField";
import { fieldScene, loadRoute } from "@/lib/pointFieldScene";
import { AppLink, navigate } from "@/lib/router";
import "./BrowseField.css";

/** The catalog entry the field is showing: a prepared repository or a saved Wiki. */
export interface FieldFocus {
  kind: "repo" | "wiki";
  id: string;
  name: string;
  summary?: string;
  href: string;
}

const fmt = new Intl.NumberFormat("en-US");
/** How long the pointer rests on a card before its Overview's path is read. */
const ROUTE_REST_MS = 350;

/**
 * The browse page's live map: whichever card the reader points at, drawn as
 * one point per recorded symbol, its main path replaying once the Overview
 * is known. Points fly from one repository's map to the next.
 */
export default function BrowseField({ focus }: { focus: FieldFocus | null }) {
  const [map, setMap] = useState<{ key: string; value: WikiAreaMap } | null>(null);
  const [scene, setScene] = useState<FieldScene | null>(null);
  const [missing, setMissing] = useState(false);
  const key = focus ? `${focus.kind}:${focus.id}` : "";

  useEffect(() => {
    if (!focus) return;
    let active = true;
    setMissing(false);
    const load = focus.kind === "repo" ? loadMap(focus.id) : loadMap(undefined, focus.id);
    load
      .then((value) => {
        if (!active) return;
        const next = value.available ? fieldScene(key, value, null) : null;
        setMap({ key, value });
        setMissing(!next);
        if (next) setScene(next);
      })
      .catch(() => {
        if (active) setMissing(true);
      });
    return () => {
      active = false;
    };
    // The focus is identified by its key; a new object for the same card is not a new map.
  }, [key]);

  useEffect(() => {
    if (!focus || focus.kind !== "repo" || !map || map.key !== key || !map.value.available) return;
    let active = true;
    const timer = window.setTimeout(() => {
      loadRoute(focus.id, map.value).then((route) => {
        if (!active || !route) return;
        const next = fieldScene(key, map.value, route);
        if (next) setScene(next);
      });
    }, ROUTE_REST_MS);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [map, key]);

  const shown = map && map.key === key ? map.value : null;
  const symbols = shown?.areas.reduce((sum, area) => sum + area.symbols, 0) ?? 0;
  const refs = shown?.links.reduce((sum, link) => sum + link.weight, 0) ?? 0;

  return (
    <aside className="browse-field" aria-label={focus ? `Map of ${focus.name}` : "Map"}>
      <WikiField
        layout="panel"
        scene={missing ? null : scene}
        areaHref={(area) => `${focus?.href ?? "/"}?p=${encodeURIComponent(area)}`}
        onNavigate={navigate}
        placeholder={missing ? "No code map for this Wiki yet" : null}
        top={
          focus ? (
            <div className="browse-field-head">
              <div className="nf-head">
                <AppLink className="nf-repo" href={focus.href}>
                  {focus.name} <span aria-hidden="true">→</span>
                </AppLink>
                {shown?.available ? (
                  <span className="nf-count">
                    {shown.areas.length}&nbsp;areas · {fmt.format(symbols)}&nbsp;symbols · {fmt.format(refs)}
                    &nbsp;recorded references
                  </span>
                ) : null}
              </div>
              {focus.summary ? <p className="browse-field-summary">{focus.summary}</p> : null}
            </div>
          ) : null
        }
      />
    </aside>
  );
}
