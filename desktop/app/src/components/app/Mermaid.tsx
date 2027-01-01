// A ```mermaid block drawn as a diagram, in the window's own colours. The
// output is sanitized before it reaches the page, as on the Wiki's site.

import mermaid from "mermaid";
import { type ReactNode, useEffect, useRef, useState } from "react";

function installSanitizedSvg(container: HTMLElement, svg: string): boolean {
  const parsed = new DOMParser().parseFromString(svg, "image/svg+xml");
  const root = parsed.documentElement;
  if (root.nodeName.toLowerCase() !== "svg" || parsed.querySelector("parsererror")) return false;
  parsed.querySelectorAll("script, iframe, object, embed, foreignObject").forEach((node) => node.remove());
  parsed.querySelectorAll("*").forEach((node) => {
    for (const attribute of Array.from(node.attributes)) {
      const name = attribute.name.toLowerCase();
      if (
        name.startsWith("on") ||
        name === "href" ||
        name === "xlink:href" ||
        name === "src" ||
        name === "formaction" ||
        (name === "style" && /(?:javascript:|vbscript:|data:|expression\s*\(|@import)/i.test(attribute.value))
      ) {
        node.removeAttribute(attribute.name);
      }
    }
  });
  parsed.querySelectorAll("style").forEach((node) => {
    if (/(?:javascript:|vbscript:|data:|expression\s*\(|@import)/i.test(node.textContent || "")) node.remove();
  });
  const installed = document.importNode(root, true) as unknown as SVGSVGElement;
  // At its natural size when it fits, and centred. Where it does not, it is
  // drawn smaller until its labels are as small as the page's smallest type;
  // past that the card scrolls.
  const naturalWidth = Number.parseFloat((installed.getAttribute("viewBox") || "").split(/\s+/)[2] || "");
  if (Number.isFinite(naturalWidth) && naturalWidth > 0) {
    installed.removeAttribute("height");
    installed.setAttribute("width", "100%");
    installed.style.maxWidth = `${Math.ceil(naturalWidth)}px`;
    installed.style.minWidth = `${Math.ceil((naturalWidth * SMALLEST) / LABELS)}px`;
    installed.style.height = "auto";
  }
  container.hidden = false;
  container.replaceChildren(installed);
  thinned(installed);
  return true;
}

/** A plan's dates stand as close as its days do. Where two would lie on each
 *  other the later one goes; its line stays. */
function thinned(svg: SVGSVGElement) {
  for (const axis of svg.querySelectorAll(".grid")) {
    let end = -Infinity;
    for (const date of axis.querySelectorAll(".tick text")) {
      const at = date.getBoundingClientRect();
      // Nothing is known of their places while the diagram is folded away.
      if (!at.width) continue;
      if (at.left < end + 8) date.remove();
      else end = at.right;
    }
  }
}

/** The sizes of a diagram's title and of its labels, and the smallest a page sets
 *  its words in. */
const TITLE = 16;
const LABELS = 14;
const SMALLEST = 13;

/** The page's face and its own colours (tokens.css): boxes a step lighter than
 *  the page with a hairline around them, quiet lines, and labels that wrap
 *  instead of crossing arrows. What only a colour tells apart, such as a pie's
 *  parts, takes the code's, which say nothing about a state. Left alone, Mermaid
 *  works out a pie, a branch and a table's rows from the boxes' colour: black on
 *  this page, or white under white words. *room* is how wide its column is. */
function config(room: number) {
  const at = getComputedStyle(document.documentElement);
  const token = (name: string) => at.getPropertyValue(name).trim();
  const [sheet, well, raised] = [token("--sheet"), token("--well"), token("--raised")];
  const [line, edge] = [token("--line"), token("--line-strong")];
  const [ink, ink2, quiet] = [token("--ink"), token("--ink-2"), token("--muted-ink")];
  const face = token("--font-sans");
  const along = { labelFontSize: LABELS, titleFontSize: LABELS };
  const wide = Math.min(Math.max(room, 360), 640);
  const hues = ["--hl-fn", "--hl-str", "--hl-num", "--hl-kw", "--hl-type", "--hl-attr", "--ink-2", "--faint"].map(token);
  const apart = Object.fromEntries(
    Array.from({ length: 12 }, (_, i) => [
      [`pie${i + 1}`, hues[i % hues.length]],
      [`git${i}`, hues[i % hues.length]],
      [`gitBranchLabel${i}`, sheet],
      [`cScale${i}`, edge],
      [`cScaleLabel${i}`, ink],
      [`actor${i}`, hues[i % hues.length]],
    ]).flat(),
  );
  return {
    startOnLoad: false,
    theme: "base" as const,
    darkMode: true,
    securityLevel: "strict" as const,
    // HTML labels sit in <foreignObject>, which the sanitizer removes.
    htmlLabels: false,
    fontFamily: face,
    flowchart: {
      htmlLabels: false,
      useMaxWidth: true,
      // Wide enough for a qualified name such as
      // SessionRedirectMixin.resolve_redirects() on one line.
      wrappingWidth: 330,
      nodeSpacing: 36,
      rankSpacing: 56,
      padding: 14,
      curve: "basis" as const,
    },
    // Close enough for three who talk to each other to stand in a page's column.
    sequence: {
      useMaxWidth: true,
      mirrorActors: false,
      diagramMarginX: 0,
      diagramMarginY: 8,
      width: 88,
      height: 40,
      actorMargin: 8,
      wrapPadding: 4,
      messageMargin: 32,
      actorFontSize: LABELS,
      messageFontSize: LABELS,
      noteFontSize: LABELS,
    },
    gantt: { useWidth: Math.max(room, 400), fontSize: LABELS, sectionFontSize: LABELS, barHeight: 24, leftPadding: 88 },
    pie: { legendPosition: "bottom" as const },
    // A section is as wide as its tasks where the two margins are one.
    journey: { taskFontFamily: face, taskFontSize: LABELS, leftMargin: 112, width: 112, taskMargin: 12, diagramMarginX: 12 },
    quadrantChart: {
      chartWidth: Math.min(wide, 480),
      chartHeight: Math.min(wide, 480),
      titleFontSize: TITLE,
      quadrantLabelFontSize: LABELS,
      pointLabelFontSize: LABELS,
      xAxisLabelFontSize: LABELS,
      yAxisLabelFontSize: LABELS,
    },
    xyChart: { width: wide, height: Math.round(wide * 0.64), titleFontSize: TITLE, xAxis: along, yAxis: along },
    themeVariables: {
      darkMode: true,
      fontFamily: face,
      fontSize: `${LABELS}px`,
      primaryColor: raised,
      primaryBorderColor: edge,
      primaryTextColor: ink,
      secondaryColor: well,
      tertiaryColor: sheet,
      lineColor: quiet,
      textColor: ink2,
      edgeLabelBackground: sheet,
      background: sheet,
      clusterBkg: well,
      clusterBorder: line,
      noteBkgColor: well,
      noteBorderColor: line,
      noteTextColor: ink2,
      actorBkg: raised,
      actorBorder: edge,
      actorTextColor: ink,
      actorLineColor: line,
      signalColor: quiet,
      signalTextColor: ink2,
      rowOdd: sheet,
      rowEven: well,
      ...apart,
      faceColor: ink2,
      // Each of them: what is not named here comes from Mermaid's light theme.
      xyChart: {
        backgroundColor: sheet,
        titleColor: ink,
        dataLabelColor: ink,
        xAxisTitleColor: ink2,
        xAxisLabelColor: quiet,
        xAxisTickColor: edge,
        xAxisLineColor: edge,
        yAxisTitleColor: ink2,
        yAxisLabelColor: quiet,
        yAxisTickColor: edge,
        yAxisLineColor: edge,
        plotColorPalette: hues.join(","),
      },
      pieTitleTextSize: `${TITLE}px`,
      pieTitleTextColor: ink,
      pieSectionTextSize: `${LABELS}px`,
      pieSectionTextColor: sheet,
      pieLegendTextSize: `${LABELS}px`,
      pieLegendTextColor: ink2,
      pieStrokeColor: sheet,
      pieOuterStrokeColor: sheet,
      pieOpacity: "1",
      commitLabelFontSize: `${LABELS}px`,
      commitLabelColor: ink2,
      commitLabelBackground: sheet,
      tagLabelFontSize: `${LABELS}px`,
      tagLabelColor: ink,
      tagLabelBackground: raised,
      tagLabelBorder: edge,
      sectionBkgColor: well,
      altSectionBkgColor: sheet,
      sectionBkgColor2: well,
      taskBkgColor: edge,
      taskBorderColor: edge,
      activeTaskBkgColor: edge,
      activeTaskBorderColor: quiet,
      doneTaskBkgColor: raised,
      doneTaskBorderColor: edge,
      critBkgColor: edge,
      critBorderColor: ink2,
      taskTextColor: ink,
      taskTextLightColor: ink,
      taskTextDarkColor: ink,
      taskTextOutsideColor: ink2,
      gridColor: line,
      todayLineColor: quiet,
    },
  };
}

const SIDEWAYS = /^(\s*(?:flowchart|graph)\s+)(LR|RL)\b/;

/** Node labels without the file path in front of a symbol: the flow is
 *  about calls, and "src/requests/auth.py:" breaks the name across lines. */
export function tidyLabels(chart: string): string {
  return chart.replace(/(^|[\["(\s|>])(?:[\w.-]+\/)*[\w-]+\.(?:py|pyi|go|rs|ts|tsx|js|jsx|mjs|java|kt|rb|php|cs|cpp|cc|cxx|hpp|h|c):(?=[A-Za-z_])/g, "$1");
}

/** The same flow drawn top to bottom. */
export function topDown(chart: string): string {
  return chart.replace(SIDEWAYS, "$1TD");
}

/** The diagram that *chart* describes, or *instead* while it describes none: an
 *  agent writes it a word at a time. */
export default function Mermaid({ chart: source, instead }: { chart: string; instead: ReactNode }) {
  // A sideways flow wider than the text column is drawn again top to bottom,
  // where it fits without scrolling or shrinking its labels.
  const [turned, setTurned] = useState(false);
  useEffect(() => setTurned(false), [source]);
  const tidy = tidyLabels(source);
  const chart = turned ? topDown(tidy) : tidy;
  const ref = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const render = async () => {
      // Of its column: the card itself may be put away yet.
      const room = (ref.current?.parentElement?.clientWidth ?? 0) - 34;
      mermaid.initialize(config(room));
      let ok = true;
      try {
        // A failed render leaves an error drawing in the page; check first.
        ok = (await mermaid.parse(chart, { suppressErrors: true })) !== false;
      } catch {
        ok = false;
      }
      if (cancelled) return;
      if (!ok) {
        setFailed(true);
        return;
      }
      try {
        const { svg } = await mermaid.render(`m${Math.random().toString(36).slice(2)}`, chart);
        if (!cancelled && ref.current) {
          const ok = installSanitizedSvg(ref.current, svg);
          setFailed(!ok);
          const natural = Number.parseFloat(
            (ref.current.querySelector("svg")?.getAttribute("viewBox") || "").split(/\s+/)[2] || "",
          );
          if (ok && !turned && SIDEWAYS.test(source) && natural > room * 1.1) setTurned(true);
        }
      } catch {
        if (!cancelled) setFailed(true);
      }
    };
    void render();
    return () => {
      cancelled = true;
    };
  }, [chart, source, turned]);

  return (
    <>
      <div className="mermaid-diagram" ref={ref} role="img" aria-label="Diagram" hidden={failed} />
      {failed && instead}
    </>
  );
}
