"use client";

import { useEffect, useRef, useState } from "react";
import mermaid from "mermaid";

function installSanitizedSvg(container: HTMLElement, svg: string): boolean {
  const parsed = new DOMParser().parseFromString(svg, "image/svg+xml");
  const root = parsed.documentElement;
  if (
    root.nodeName.toLowerCase() !== "svg" ||
    parsed.querySelector("parsererror")
  ) {
    return false;
  }

  parsed
    .querySelectorAll("script, iframe, object, embed, foreignObject")
    .forEach((node) => node.remove());
  parsed.querySelectorAll("*").forEach((node) => {
    for (const attribute of Array.from(node.attributes)) {
      const name = attribute.name.toLowerCase();
      const value = attribute.value;
      if (
        name.startsWith("on") ||
        name === "href" ||
        name === "xlink:href" ||
        name === "src" ||
        name === "formaction" ||
        (name === "style" &&
          /(?:javascript:|vbscript:|data:|expression\s*\(|@import)/i.test(value))
      ) {
        node.removeAttribute(attribute.name);
      }
    }
  });
  parsed.querySelectorAll("style").forEach((node) => {
    if (
      /(?:javascript:|vbscript:|data:|expression\s*\(|@import)/i.test(
        node.textContent || "",
      )
    ) {
      node.remove();
    }
  });

  const installed = document.importNode(root, true);
  // Mermaid emits width="100%" with a viewBox, so a wide left-to-right flow
  // is scaled down to fit and its labels become unreadable. Keep the
  // diagram at its natural size and let the container scroll instead.
  const viewBox = (installed.getAttribute("viewBox") || "").split(/\s+/);
  const naturalWidth = Number.parseFloat(viewBox[2] || "");
  if (Number.isFinite(naturalWidth) && naturalWidth > 0) {
    installed.setAttribute("width", String(Math.ceil(naturalWidth)));
    installed.style.maxWidth = "none";
  }
  container.replaceChildren(installed);
  return true;
}

/** Site tokens for the few flows that still draw as a diagram, so they
 *  share the page's palette and type instead of Mermaid's grey default. */
function themeVariables(): Record<string, string> {
  if (typeof window === "undefined") return {};
  const css = getComputedStyle(document.documentElement);
  const token = (name: string, fallback: string) =>
    css.getPropertyValue(name).trim() || fallback;
  return {
    fontFamily: "\"Geist Mono\", ui-monospace, SFMono-Regular, Menlo, monospace",
    fontSize: "13px",
    primaryColor: token("--accent-soft", "#1f2a3a"),
    primaryBorderColor: token("--accent-border", "#41536e"),
    primaryTextColor: token("--text-primary", "#e8eaed"),
    lineColor: token("--accent", "#8ab4f8"),
    textColor: token("--text-secondary", "#bdc1c6"),
    edgeLabelBackground: token("--bg-surface", "#1a1b1e"),
    background: token("--bg-surface", "#1a1b1e"),
  };
}

export function mermaidConfig() {
  return {
    startOnLoad: false,
    theme: "base" as const,
    darkMode: true,
    themeVariables: themeVariables(),
    securityLevel: "strict" as const,
    // Mermaid 12 defaults to the ELK layout and the "neo" look, which re-lay
    // out and recolour every flow; keep the dagre layout and classic look the
    // diagrams were designed with.
    layout: "dagre",
    look: "classic" as const,
    // Mermaid reads the top-level flag; the flowchart-scoped one alone still
    // emits HTML labels inside <foreignObject>, which the sanitizer above
    // deletes, leaving every node box empty.
    htmlLabels: false,
    // Symbol names are single tokens; wrapping splits them mid-name.
    flowchart: { htmlLabels: false, wrappingWidth: 360 },
  };
}

export default function Mermaid({ chart }: { chart: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const render = async () => {
      mermaid.initialize(mermaidConfig());
      // Validate first: a failed mermaid.render() appends an error graphic to
      // the DOM as a side effect, so on invalid charts we fall back instead.
      let ok = true;
      try {
        ok = (await mermaid.parse(chart, { suppressErrors: true })) !== false;
      } catch {
        ok = false;
      }
      if (cancelled) return;
      if (!ok) {
        setErr("invalid");
        return;
      }
      setErr(null);
      try {
        const id = "m" + Math.random().toString(36).slice(2);
        const { svg } = await mermaid.render(id, chart);
        if (
          !cancelled &&
          ref.current &&
          !installSanitizedSvg(ref.current, svg)
        ) {
          setErr("unsafe diagram output");
        }
      } catch (e) {
        if (!cancelled) setErr(String(e));
      }
    };
    render();
    return () => {
      cancelled = true;
    };
  }, [chart]);

  if (err) {
    return (
      <pre className="mermaid-error" title={err}>
        {chart}
      </pre>
    );
  }
  return <div className="mermaid-diagram" ref={ref} aria-label="diagram" />;
}
