"use client";

import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
} from "react";
import AskIcon from "@/components/AskIcon";
import Header from "@/components/Header";
import Markdown from "@/components/Markdown";
import SystemArchitecture, { type ArchitectureCascade, type ArchitectureJourney } from "@/components/SystemArchitecture";
import CodeActivity from "@/components/CodeActivity";
import { activityMarks } from "@/lib/codeActivity";
import PageBoundaryCard from "@/components/PageBoundary";
import CallPathFigure from "@/components/CallPathFigure";
import ChapterCards from "@/components/ChapterCards";
import MainPath from "@/components/MainPath";
import ReadNext from "@/components/ReadNext";
import WikiToc from "@/components/WikiToc";
import WikiGraphPane from "@/components/WikiGraphPane";
import WikiFieldPane, { MapViewSwitch, fieldReady, storeMapView, storedMapView, type MapView } from "@/components/WikiFieldPane";
import Walkthrough, { WalkthroughList } from "@/components/Walkthrough";
import type { WalkthroughSet } from "@/lib/walkthrough";
import { buildWikiGraph, NEUTRAL_COLOR } from "@/lib/wikiGraph";
import JumpPalette, { type JumpPage } from "@/components/JumpPalette";
import { childPages } from "@/lib/wikiNav";
import { displaySymbol } from "@/lib/symbols";
import AreaMap from "@/components/AreaMap";
import RepoPoster from "@/components/RepoPoster";
import { ghFileUrl } from "@/lib/github";
import AskBar from "@/components/AskBar";
import RelatedVisuals from "@/components/RelatedVisuals";
import { generatedByHref } from "@/lib/experience";
import {
  AppLink,
  walkFromLocation,
  walkLocation,
  wikiPageFromLocation,
  wikiPageLocation,
  wikiRoute,
} from "@/lib/router";
import { isStaticRuntime, mediaAssetUrl } from "@/lib/runtime";
import { trialBase } from "@/lib/openrouterTrial";
import {
  type PageLink,
  extractJourney,
  partitionWikiMediaSlots,
  splitPageLinks,
  splitWikiMarkdown,
  wikiRetryNotice,
  repositoryFacts,
  titleOverviewLead,
  type Journey,
} from "@/lib/wikiPresentation";
import {
  fetchCommits,
  fetchRepos,
  fetchWikiAreaMap,
  fetchCodeActivity,
  fetchWikiBoundary,
  fetchWikiVisualEvidence,
  fetchWikiPage,
  fetchWikiTree,
  fetchWalkthroughs,
  isSourceCheckedWikiPage,
  repoRelative,
  shouldWithholdWikiPage,
  type CodeActivityOverlay,
  type PageBoundary,
  type WikiAreaLink,
  type WikiAreaMap,
  type Citation,
  type CommitRef,
  type RepoInfo,
  type WikiMediaSlot,
  type WikiVisualEvidence,
  type WikiPage,
  type WikiPageRef,
} from "@/lib/api";

import { AnnotationLayer, NotesButton, useAnnotations } from "@/components/Annotations";
import { revertPage } from "@/lib/annotations";
const CodePanel = lazy(() => import("@/components/CodePanel"));
const PageEditor = lazy(() => import("@/components/PageEditor"));
const Codemap = lazy(() => import("@/components/Codemap"));
const LEADING_VISUAL_WAIT_MS = 5000;

interface Heading {
  id: string;
  text: string;
  level: number;
}

// The wiki page now leads with an interactive subsystem graph, so the narrator's
// generated mermaid diagrams (and any heading left empty once removed) are
// redundant — strip them before rendering.
/** Drop diagrams unless they came from the validated structured plan.
 *
 *  The WikiBuilder path emits a mechanical fan-out of every module it found,
 *  which Mermaid's auto-layout renders as noise. Free-form model Markdown is
 *  also not trusted to supply executable Mermaid directives. A generated
 *  fact-plan diagram is different: its directed edges were validated against
 *  the page's evidence before the backend rendered the fence. */
function stripGeneratedDiagrams(
  md: string,
  keepValidatedPlan: boolean,
): string {
  if (keepValidatedPlan) return md;
  return md
    // a heading, its diagram, and the caption paragraph under it
    .replace(/\n#{1,6}[^\n]*\n+```mermaid[\s\S]*?```(?:\n+(?![#\n])[^\n]*)?/g, "")
    .replace(/```mermaid[\s\S]*?```(?:\n+(?![#\n])[^\n]*)?/g, "") // any stray diagram
    .trimEnd();
}


/** The Overview's first prose paragraph: no heading, reader-question quote,
 *  or list, which the poster has no room for. */
function posterLead(markdown: string): string {
  const paragraphs = markdown.replace(/\r\n?/g, "\n").split(/\n\s*\n/);
  return (
    paragraphs.find((block) => {
      const text = block.trim();
      return text && !/^(#|>|[-*]\s|\d+\.\s|```|\|)/.test(text);
    }) ?? ""
  ).trim();
}

function flattenPages(pages: WikiPageRef[]): WikiPageRef[] {
  return pages.flatMap((page) => [page, ...flattenPages(page.children)]);
}

function markPageCacheState(
  pages: WikiPageRef[],
  pageId: string,
  cacheState: WikiPageRef["cache_state"],
): WikiPageRef[] {
  return pages.map((item) => ({
    ...item,
    cache_state: item.id === pageId ? cacheState : item.cache_state,
    children: markPageCacheState(item.children, pageId, cacheState),
  }));
}

// Timed cold graph-build or warm patch section for the selected snapshot. This
// excludes LSP startup and transition overhead and does not imply equality with
// a fresh rebuild.
function commitEvidence(commits: CommitRef[], selected?: string): string | null {
  if (!commits.length) return null;
  const i = commits.findIndex((c) => c.sha === selected);
  const c = i >= 0 ? commits[i] : commits[0];
  if (!c) return null;

  if (c.method === "cold") {
    return c.build_seconds != null ? `cold build · ${c.build_seconds.toFixed(1)}s` : null;
  }

  const parts: string[] = [];
  if (c.build_seconds != null) parts.push(`warm patch · ${c.build_seconds.toFixed(2)}s`);
  if (c.changed_files != null) {
    parts.push(`${c.changed_files} file${c.changed_files === 1 ? "" : "s"} changed`);
  }
  // commits[] is newest-first, so this commit's predecessor is the next entry.
  const prev = i >= 0 ? commits[i + 1] : commits[1];
  if (prev && c.node_count != null && prev.node_count != null) {
    const d = c.node_count - prev.node_count;
    parts.push(d === 0 ? "±0 nodes" : `${d > 0 ? "+" : "−"}${Math.abs(d)} nodes`);
  }
  return parts.length ? parts.join(" · ") : null;
}

function mediaKindLabel(kind: WikiMediaSlot["kind"]): string {
  switch (kind) {
    case "diagram":
      return "Diagram";
    case "image":
      return "Illustration";
    case "storyboard":
      return "Storyboard";
    case "chart":
      return "Chart";
    case "video":
      return "Video";
    default:
      return "Media";
  }
}

function MediaPreview({
  slot,
  trace,
  cascade,
}: {
  slot: WikiMediaSlot;
  trace?: ArchitectureJourney;
  cascade?: ArchitectureCascade;
}) {
  const adapter = slot.render_contract?.adapter;
  if (adapter === "flow") return <CallPathFigure slot={slot} />;
  const asset = slot.asset;
  const src = asset?.uri ? mediaAssetUrl(asset.uri) : null;
  if (!src || !asset) return null;
  if (
    adapter === "architecture" &&
    slot.render_contract?.provenance === "architecture-plan"
  ) {
    return <SystemArchitecture slot={slot} trace={trace} cascade={cascade} />;
  }
  if (adapter === "storyboard") {
    return <StoryPath slot={slot} />;
  }
  if (asset.mime_type.startsWith("video/")) {
    return (
      <video className="wiki-media-asset" controls src={src}>
        Video preview is unavailable in this browser.
      </video>
    );
  }
  return (
    <img
      className={`wiki-media-asset ${
        asset.provider === "repository"
          ? "repository-owned"
          : slot.render_contract
            ? "contract-visual"
            : ""
      }`}
      src={src}
      alt={slot.title}
      referrerPolicy="no-referrer"
    />
  );
}

function StoryPath({ slot }: { slot: WikiMediaSlot }) {
  const contract = slot.render_contract;
  if (contract?.adapter !== "storyboard") return null;

  return (
    <ol className="wiki-story-path" aria-label={slot.title}>
      {contract.data.panels.map((panel, index) => (
        <li className="wiki-story-path-step" key={panel.id}>
          <span className="wiki-story-path-index" aria-hidden="true">
            {String(index + 1).padStart(2, "0")}
          </span>
          <div className="wiki-story-path-copy">
            {panel.role && <span className="wiki-story-path-role">{panel.role}</span>}
            <strong>{panel.title}</strong>
            {panel.detail && <p>{panel.detail}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}

function MediaStatus({ slot }: { slot: WikiMediaSlot }) {
  const repositoryOwned = slot.asset?.provider === "repository";
  const adapter = slot.render_contract?.adapter.replace("-", " ");
  return (
    <div className="wiki-media-status">
      <span className="ready">
        {repositoryOwned
          ? "Provided by repository"
          : adapter
            ? "Sources"
            : "Generated from cited source"}
      </span>
    </div>
  );
}

function mediaOpenLabel(slot: WikiMediaSlot): string {
  switch (slot.render_contract?.adapter) {
    case "architecture":
      return "Open as image";
    case "flow":
      return "Open as image";
    case "storyboard":
      return "Open as image";
    default:
      return "Open generated asset ↗";
  }
}

function MediaCitations({
  slot,
  repo,
}: {
  slot: WikiMediaSlot;
  repo: RepoInfo | null;
}) {
  if (!(slot.source_citations ?? []).length) return null;
  return (
    <div className="wiki-media-citations">
      {(slot.source_citations ?? []).slice(0, 4).map((file) => {
        const url = ghFileUrl(
          repo?.repo,
          repo?.source_url,
          repo?.base_commit,
          file,
        );
        return url ? (
          <a
            className="wiki-media-citation mono"
            href={url}
            target="_blank"
            rel="noreferrer"
            key={file}
            title={`Open ${file} on GitHub`}
          >
            {repoRelative(file)}
          </a>
        ) : (
          <span className="wiki-media-citation mono" key={file}>
            {repoRelative(file)}
          </span>
        );
      })}
    </div>
  );
}

function MultimodalMedia({
  slots,
  repo,
  variant = "section",
  trace,
  cascade,
}: {
  slots: WikiMediaSlot[];
  repo: RepoInfo | null;
  variant?: "lead" | "bridge" | "section";
  /** The Overview's entry path, drawn inside the architecture card. */
  trace?: ArchitectureJourney;
  /** The architecture drawn as the main path is, in the map's colours. */
  cascade?: ArchitectureCascade;
}) {
  // A call path is drawn from its contract, so it needs no stored image.
  const visibleSlots = slots.filter(
    (slot) =>
      slot.render_contract?.adapter === "flow" ||
      (slot.asset?.uri ? Boolean(mediaAssetUrl(slot.asset.uri)) : false),
  );
  if (!visibleSlots.length) return null;

  if (variant === "bridge") {
    return (
      <section className="wiki-media wiki-media-bridge" aria-label="Page reading map">
        {visibleSlots.map((slot) => {
          const assetUrl = slot.asset?.uri ? mediaAssetUrl(slot.asset.uri) : null;
          return (
            <article className="wiki-story-map" key={slot.id}>
              <div className="wiki-story-map-frame">
                <MediaPreview slot={slot} trace={trace} cascade={cascade} />
              </div>
              {/* A call path's own caption says where it came from. */}
              {slot.render_contract?.adapter !== "flow" && (
                <div className="wiki-story-map-footer">
                  <MediaStatus slot={slot} />
                  <MediaCitations slot={slot} repo={repo} />
                  {/* A planned architecture is drawn here as the page's own
                      waterfall; its older generated picture is not offered. */}
                  {assetUrl && slot.render_contract?.provenance !== "architecture-plan" && (
                    <a
                      className="wiki-media-open"
                      href={assetUrl}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {mediaOpenLabel(slot)}
                    </a>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </section>
    );
  }

  const [primary, ...secondary] = visibleSlots;
  const primaryAssetUrl = primary?.asset?.uri
    ? mediaAssetUrl(primary.asset.uri)
    : null;

  // The repository's own figure leads as a figure: the image, then one
  // line saying where it comes from. No card, label or chips around it.
  if (variant === "lead" && primary && primary.asset?.provider === "repository" && !secondary.length) {
    const files = primary.source_citations ?? [];
    const asset = files.find((file) => !/(^|\/)readme[^/]*$/i.test(file)) ?? files[0];
    const assetHref = asset ? ghFileUrl(repo?.repo, repo?.source_url, repo?.base_commit, asset) : null;
    return (
      <figure className="wiki-repo-figure" aria-label="Figure from the repository">
        <MediaPreview slot={primary} trace={trace} cascade={cascade} />
        <figcaption>
          From the repository&apos;s README
          {asset && (
            <>
              {": "}
              {assetHref ? (
                <a className="mono" href={assetHref} target="_blank" rel="noreferrer">
                  {repoRelative(asset)}
                </a>
              ) : (
                <span className="mono">{repoRelative(asset)}</span>
              )}
            </>
          )}
          {primaryAssetUrl && (
            <>
              {" · "}
              <a href={primaryAssetUrl} target="_blank" rel="noreferrer">
                Open full size
              </a>
            </>
          )}
        </figcaption>
      </figure>
    );
  }

  return (
    <section
      className={`wiki-media ${variant === "lead" ? "wiki-media-lead" : ""}`}
      aria-label={variant === "lead" ? "Overview visual" : "Source-linked visuals"}
    >
      {variant !== "lead" && (
        <div className="wiki-media-head">
          <div>
            <h2>Source-linked visuals</h2>
            <p>
              Generated visual explanations grounded in the source citations on this page.
            </p>
          </div>
          <span className="wiki-media-count">
            {visibleSlots.length} visual{visibleSlots.length === 1 ? "" : "s"}
          </span>
        </div>
      )}

      {primary && (
        <article className="wiki-media-feature">
          <div className="wiki-media-feature-preview">
            <MediaPreview slot={primary} trace={trace} cascade={cascade} />
          </div>
          <div className="wiki-media-feature-body">
            <h3>{primary.title}</h3>
            <p>{primary.purpose}</p>
            <MediaStatus slot={primary} />
            <MediaCitations slot={primary} repo={repo} />
            {primaryAssetUrl && (
              <a
                className="wiki-media-open"
                href={primaryAssetUrl}
                target="_blank"
                rel="noreferrer"
              >
                {primary.asset?.provider === "repository"
                  ? "Open repository asset ↗"
                  : "Open generated asset ↗"}
              </a>
            )}
          </div>
        </article>
      )}

      {secondary.length > 0 && (
        <div className="wiki-media-grid">
          {secondary.map((slot) => (
            <article className="wiki-media-slot" key={slot.id}>
              <MediaPreview slot={slot} trace={trace} cascade={cascade} />
              <div className="wiki-media-body">
                <div className="wiki-media-meta">
                  <span>{mediaKindLabel(slot.kind)}</span>
                  <span>{slot.placement}</span>
                </div>
                <h3>{slot.title}</h3>
                <p>{slot.purpose}</p>
                <MediaStatus slot={slot} />
                <MediaCitations slot={slot} repo={repo} />
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

// Below this width the map would squeeze the reader, so the page stays a document.
const WORKSPACE_MEDIA = "(min-width: 1200px)";
const DRAWER_MEDIA = "(max-width: 820px)";
const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
const MAP_HIDDEN_KEY = "cm-wiki-map-hidden";
const READER_WIDTH_KEY = "cm-wiki-reader-width";

function readStored(key: string): string | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStored(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // A reader without storage still gets the setting for this visit.
  }
}

/** A main path whose steps name their top-level area: a step told on a
 *  detail page takes the area that page sits under, as the map draws it. */
/** How a page's sources were found, in words a reader knows. */
const ROUTE_WORDS: Record<string, string> = {
  bm25: "keyword search",
  embedding: "meaning search",
  vector: "meaning search",
  outline: "the page outline",
  repository: "the repository's README and manifests",
  "entry path": "the traced call path",
  graph: "the code graph",
  regex: "pattern search",
  trigram: "text search",
};

/** The architecture's primary path as a journey through the map's areas,
 *  so the poster can mark it as it marks a traced call path. */
function architectureJourney(page: WikiPage | null, pages: WikiPageRef[]): Journey | null {
  const slot = page?.media_slots?.find(
    (item) => item.render_contract?.adapter === "architecture" && item.render_contract.provenance === "architecture-plan",
  );
  const contract = slot?.render_contract;
  if (!contract || contract.adapter !== "architecture" || contract.provenance !== "architecture-plan") return null;
  const nodes = new Map(contract.data.nodes.map((node) => [node.id, node]));
  const stages = contract.data.primary_path
    .map((id) => nodes.get(id))
    .filter((node) => node !== undefined)
    .map((node, index) => ({
      index: index + 1,
      symbol: node.label,
      text: node.detail,
      evidence: node.evidence,
      page: node.area ? topAreaOf(pages, node.area.id) ?? { id: node.area.id, title: node.area.title } : undefined,
    }));
  return stages.length >= 2 ? { title: slot?.title ?? "", stages } : null;
}

/** The top-level area a page belongs to, as the map colours it. */
function topAreaOf(pages: WikiPageRef[], pageId: string): { id: string; title: string } | undefined {
  for (const area of pages) {
    const stack = [area];
    while (stack.length) {
      const item = stack.pop()!;
      if (item.id === pageId) return { id: area.id, title: area.title };
      stack.push(...item.children);
    }
  }
  return undefined;
}

function journeyByArea(journey: Journey, pages: WikiPageRef[]): Journey {
  const top = new Map<string, { id: string; title: string }>();
  for (const area of pages) {
    const visit = (list: WikiPageRef[]) => {
      for (const item of list) {
        top.set(item.id, { id: area.id, title: area.title });
        visit(item.children);
      }
    };
    top.set(area.id, { id: area.id, title: area.title });
    visit(area.children);
  }
  return {
    ...journey,
    stages: journey.stages.map((stage) =>
      stage.page && top.has(stage.page.id) ? { ...stage, page: top.get(stage.page.id)! } : stage,
    ),
  };
}

export default function WikiPageView({
  repoId,
  initialPageId = "overview",
}: {
  repoId: string;
  initialPageId?: string;
}) {

  const staticRuntime = isStaticRuntime();

  const [repo, setRepo] = useState<RepoInfo | null>(null);
  const [pages, setPages] = useState<WikiPageRef[]>([]);
  const [repoDocs, setRepoDocs] = useState<{ id: string; title: string; path: string }[]>([]);
  const [activeId, setActiveId] = useState<string>(initialPageId);
  // A walkthrough replaces the map and the reader; the page list stays.
  // Undefined while loading; null when the repository has none.
  const [walkthroughs, setWalkthroughs] = useState<WalkthroughSet | null | undefined>(undefined);
  const [walkAt, setWalkAt] = useState(() =>
    typeof window === "undefined" ? null : walkFromLocation(window.location.search),
  );
  // Picking a page only replaces the address. A navigation the Wiki did not
  // make, such as the CodeNib mark or the browser's Back button, names the
  // page to show in the address it leaves.
  useEffect(() => {
    function follow() {
      setActiveId(wikiPageFromLocation(window.location.pathname, window.location.search));
      setWalkAt(walkFromLocation(window.location.search));
    }
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, []);
  const [loadedPage, setPage] = useState<WikiPage | null>(null);
  const [pageLoadSeconds, setPageLoadSeconds] = useState(0);
  const [boundary, setBoundary] = useState<PageBoundary | null>(null);
  const [codeActivity, setCodeActivity] = useState<CodeActivityOverlay | null>(null);
  const [boundaryReadyFor, setBoundaryReadyFor] = useState<string | null>(null);
  const [areaMap, setAreaMap] = useState<WikiAreaMap | null>(null);
  // The map pane draws points by default; the graph keeps pages, activity and
  // each line's recorded reference. The reader's choice is remembered.
  const [mapView, setMapView] = useState<MapView>(() => storedMapView());
  const chooseMapView = (view: MapView) => {
    setMapView(view);
    storeMapView(view);
  };
  const [wideEnough, setWideEnough] = useState(
    () => typeof window !== "undefined" && window.matchMedia(WORKSPACE_MEDIA).matches,
  );
  const [mapHidden, setMapHidden] = useState(() => readStored(MAP_HIDDEN_KEY) === "1");
  const [readerWidth, setReaderWidth] = useState<number | null>(() => {
    const stored = Number(readStored(READER_WIDTH_KEY));
    return Number.isFinite(stored) && stored > 0 ? stored : null;
  });
  const [areaMapError, setAreaMapError] = useState(false);
  const [areaMapAttempt, setAreaMapAttempt] = useState(0);
  const areaMapDeadline = useRef({ repoId, attempt: -1, expiresAt: 0 });
  // The dependency map opens as a full-screen modal, optionally seeded on a
  // symbol picked from the page's callers and calls.
  const [graphSeed, setGraphSeed] = useState<string | undefined>(undefined);
  const [graphOpen, setGraphOpen] = useState(false);
  const [sourceCitation, setSourceCitation] = useState<Citation | null>(null);
  const [headings, setHeadings] = useState<Heading[]>([]);
  const [activeHeading, setActiveHeading] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);
  const [tocLoading, setTocLoading] = useState(true);
  const [tocOpen, setTocOpen] = useState(false);
  // At phone and tablet widths the page list is a drawer; closed, it is off
  // screen and must not take keyboard focus.
  const [drawerMode, setDrawerMode] = useState(
    () => typeof window !== "undefined" && window.matchMedia(DRAWER_MEDIA).matches,
  );
  const tocRef = useRef<HTMLElement>(null);
  const [jumpOpen, setJumpOpen] = useState(false);
  const jumpTriggerRef = useRef<HTMLButtonElement>(null);
  // Commit window: empty when this repo has no prebuilt snapshots, in which
  // case the rail keeps its static "Last indexed" label.
  const [commits, setCommits] = useState<CommitRef[]>([]);
  const [selectedCommit, setSelectedCommit] = useState<string | undefined>(undefined);
  const [visualEvidence, setVisualEvidence] = useState<WikiVisualEvidence | null>(null);
  const commitCost = commitEvidence(commits, selectedCommit);
  const contentRef = useRef<HTMLDivElement>(null);
  // Annotations exist only on a local Wiki that `codenib wiki` started; the
  // backend reports them as a capability and every call carries its session.
  const annotationsOn = !staticRuntime && !!repo?.capabilities?.annotations;
  const [notesOpen, setNotesOpen] = useState(false);
  const notes = useAnnotations(repoId, activeId, annotationsOn);
  // Lines of code that carry an open annotation, marked in the source panel.
  const notedLines = useMemo(() => {
    const lines = new Map<string, Set<number>>();
    for (const note of notes.annotations) {
      const { path, start_line: from, end_line: to } = note.on;
      if (!path || !from || note.author !== "human" || note.status === "resolved") continue;
      const set = lines.get(path) ?? new Set<number>();
      for (let line = from; line <= (to ?? from) && line < from + 500; line += 1) set.add(line);
      lines.set(path, set);
    }
    return lines;
  }, [notes.annotations]);
  // People write the Wiki: edit a page in place; a saved edit reloads it.
  const [editing, setEditing] = useState(false);
  const [pageVersion, setPageVersion] = useState(0);
  const shownPage = useRef({ repoId, activeId });
  useEffect(() => setEditing(false), [repoId, activeId]);
  // Publish the reading surface once its leading visual has resolved, including
  // an unavailable/error result. Rendering prose first lets a later map or
  // boundary card insert itself above the reader's current paragraph.
  const visualReady = activeId === "overview"
    ? areaMap !== null || areaMapError
    : boundaryReadyFor === activeId;
  const page = visualReady && loadedPage?.id === activeId ? loadedPage : null;

  useEffect(() => {
    let cancelled = false;
    const visualDeadline = Date.now() + LEADING_VISUAL_WAIT_MS;
    setCommits([]);
    setSelectedCommit(undefined);
    setVisualEvidence(null);

    fetchRepos()
      .then((rs) => {
        if (!cancelled) setRepo(rs.find((x) => x.id === repoId) ?? null);
      })
      .catch(() => {});
    // Optional feature: repos without a prebuilt window just keep the static
    // commit label, so a failure here is not surfaced as a page error.
    fetchCommits(repoId)
      .then((w) => {
        if (cancelled || !w.available) return;
        setCommits(w.commits);
        setSelectedCommit(w.selected ?? undefined);
      })
      .catch(() => {});
    fetchWikiVisualEvidence(repoId)
      .then((evidence) => {
        if (!cancelled && Date.now() <= visualDeadline &&
            !contentRef.current?.querySelector(".wiki-story")) {
          setVisualEvidence(evidence);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setVisualEvidence(null);
        }
      });
    setTocLoading(true);
    setError(null);
    setWalkthroughs(undefined);
    fetchWalkthroughs(repoId).then((set) => {
      if (!cancelled) setWalkthroughs(set);
    });
    fetchWikiTree(repoId)
      .then((t) => {
        if (!cancelled) {
          setPages(t.pages);
          setRepoDocs(t.docs ?? []);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!cancelled) setTocLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [repoId]);

  useEffect(() => {
    let cancelled = false;
    // A reload of the same page (after an edit) keeps it on screen until the
    // new text arrives; moving to another page clears it.
    const reload =
      shownPage.current.repoId === repoId && shownPage.current.activeId === activeId && pageVersion > 0;
    shownPage.current = { repoId, activeId };
    if (!reload) {
      setPage(null);
      setSourceCitation(null);
    }
    setPageError(null);
    fetchWikiPage(repoId, activeId, { refresh: pageVersion > 0 })
      .then((p) => !cancelled && setPage(p))
      .catch(
        (e) =>
          !cancelled && setPageError(e instanceof Error ? e.message : String(e)),
      );
    return () => {
      cancelled = true;
    };
  }, [repoId, activeId, pageVersion]);

  useEffect(() => {
    setPageLoadSeconds(0);
    if (page || pageError) return;
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setPageLoadSeconds(Math.floor((Date.now() - startedAt) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [repoId, activeId, !!page, pageError]);

  useEffect(() => {
    if (!page) return;
    setPages((current) =>
      markPageCacheState(
        current,
        page.id,
        shouldWithholdWikiPage(page) ? "degraded" : "ready",
      ),
    );
  }, [page]);

  // Background prewarming changes cache states without navigating this tab.
  useEffect(() => {
    if (staticRuntime || tocLoading) return;
    let cancelled = false;
    let pending = false;
    const refresh = async () => {
      if (pending || document.visibilityState === "hidden") return;
      pending = true;
      try {
        const tree = await fetchWikiTree(repoId, { cachedOnly: true });
        if (!cancelled) setPages(tree.pages);
      } catch {
        // Keep the last known tree when a background refresh fails.
      } finally {
        pending = false;
      }
    };
    const timer = window.setInterval(() => void refresh(), 15000);
    const onVisible = () => void refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [repoId, staticRuntime, tocLoading]);

  // Preload at most two adjacent pages that the server already reports as
  // cached. This makes sidebar navigation instant without turning browsing
  // into hidden model spend for cold pages.
  useEffect(() => {
    if (!page || pages.length === 0) return;
    const flattened = flattenPages(pages);
    const activeIndex = flattened.findIndex((item) => item.id === activeId);
    if (activeIndex < 0) return;
    [flattened[activeIndex + 1], flattened[activeIndex - 1]]
      .filter(
        (item): item is WikiPageRef =>
          Boolean(item && item.cache_state === "ready"),
      )
      .slice(0, 2)
      .forEach((item) => {
        void fetchWikiPage(repoId, item.id, { materializeMedia: false }).catch(
          () => {},
        );
      });
  }, [repoId, activeId, page, pages]);

  // Include the outline prerequisite in the visual deadline. Once prose is
  // released without its map, late responses must not insert one above it.
  useEffect(() => {
    if (areaMapDeadline.current.repoId !== repoId || areaMapDeadline.current.attempt !== areaMapAttempt) {
      areaMapDeadline.current = { repoId, attempt: areaMapAttempt, expiresAt: Date.now() + LEADING_VISUAL_WAIT_MS };
    }
    setAreaMap(null);
    setAreaMapError(false);
    const remaining = areaMapDeadline.current.expiresAt - Date.now();
    if (remaining <= 0) {
      setAreaMapError(true);
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      cancelled = true;
      controller.abort();
      setAreaMapError(true);
    }, remaining);
    // Fetch only after the outline; earlier calls can retain outline_pending.
    if (!tocLoading) {
      fetchWikiAreaMap(repoId, { signal: controller.signal })
        .then((m) => {
          if (!cancelled) setAreaMap(m);
        })
        .catch(() => {
          if (!cancelled) setAreaMapError(true);
        })
        .finally(() => window.clearTimeout(timer));
    }
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [repoId, tocLoading, areaMapAttempt]);

  const activityMarksByPage = useMemo(() => activityMarks(codeActivity), [codeActivity]);

  // Activity on the cited code renders below the prose, so its arrival never
  // moves what the reader is looking at. One overlay serves every page.
  useEffect(() => {
    setCodeActivity(null);
    let cancelled = false;
    void fetchCodeActivity(repoId).then((overlay) => {
      if (!cancelled) setCodeActivity(overlay);
    });
    return () => {
      cancelled = true;
    };
  }, [repoId]);

  // The graph card is deterministic and cheap; load it with the page rather
  // than behind a toggle so the reader meets the code's shape first.
  useEffect(() => {
    setBoundary(null);
    setBoundaryReadyFor(null);
    if (activeId === "overview") return;
    let cancelled = false;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), LEADING_VISUAL_WAIT_MS);
    fetchWikiBoundary(repoId, activeId, { signal: controller.signal })
      .then((b) => {
        if (!cancelled) setBoundary(b);
      })
      .catch(() => {})
      .finally(() => {
        window.clearTimeout(timer);
        if (!cancelled) setBoundaryReadyFor(activeId);
      });
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [repoId, activeId]);

  // Build "On this page" from the actually-rendered heading ids (matches rehype-slug).
  const rescanHeadings = useCallback(() => {
    const root = contentRef.current;
    if (!root) return setHeadings([]);
    const hs = Array.from(root.querySelectorAll<HTMLElement>("h1, h2, h3"))
      .filter((h) => h.id)
      .map((h) => ({ id: h.id, text: h.textContent || "", level: Number(h.tagName[1]) }));
    setHeadings(hs);
  }, []);

  useEffect(() => {
    const t = setTimeout(rescanHeadings, 80);
    return () => clearTimeout(t);
  }, [page, rescanHeadings]);

  // Scroll-spy: highlight the heading currently in view in the right rail.
  useEffect(() => {
    if (headings.length === 0) return;
    const els = headings
      .map((h) => document.getElementById(h.id))
      .filter((e): e is HTMLElement => !!e);
    if (els.length === 0) return;
    const obs = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible[0]) setActiveHeading(visible[0].target.id);
      },
      { rootMargin: "-64px 0px -70% 0px", threshold: 0 }
    );
    els.forEach((e) => obs.observe(e));
    setActiveHeading((cur) => cur || headings[0].id);
    return () => obs.disconnect();
  }, [headings]);

  function pick(id: string) {
    // Chosen from the drawer, the new page's heading takes the focus the
    // drawer had, once the page is on screen.
    if (drawerMode && tocOpen) headingFocus.current = true;
    setActiveId(id);
    setWalkAt(null);
    setTocOpen(false);
    const url = wikiPageLocation(window.location.pathname, id, staticRuntime);
    window.history.replaceState(null, "", url);
    window.scrollTo({ top: 0 });
  }

  function openWalk(id: string, step = 0, scroll = true) {
    setWalkAt({ id, step });
    setTocOpen(false);
    window.history.replaceState(null, "", walkLocation(window.location.pathname, id, step));
    if (scroll) window.scrollTo({ top: 0 });
  }

  // The document carries a `<base href>`, so a bare `#id` link resolves
  // against the site root and would leave the wiki for the landing page.
  // Scroll in place and record the fragment ourselves.
  function jumpToHeading(event: MouseEvent<HTMLAnchorElement>, id: string) {
    if (
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    const el = document.getElementById(id);
    if (!el) return;
    event.preventDefault();
    el.scrollIntoView({ block: "start" });
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${window.location.search}#${id}`,
    );
    setActiveHeading(id);
  }

  useEffect(() => {
    const query = window.matchMedia(DRAWER_MEDIA);
    const update = () => setDrawerMode(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    if (tocRef.current) tocRef.current.inert = drawerMode && !tocOpen;
  }, [drawerMode, tocOpen]);

  // As a drawer, the page list takes focus on the current page when it opens,
  // keeps Tab inside itself, closes on Esc, and hands focus back to its toggle.
  const tocToggleRef = useRef<HTMLButtonElement>(null);
  const headingFocus = useRef(false);
  useEffect(() => {
    if (!drawerMode || !tocOpen) return undefined;
    const list = tocRef.current;
    const current =
      list?.querySelector<HTMLElement>('[aria-current="page"], .toc-link.active') ??
      list?.querySelector<HTMLElement>("a[href], button");
    current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setTocOpen(false);
        tocToggleRef.current?.focus();
        return;
      }
      if (event.key !== "Tab" || !list) return;
      const focusable = [
        ...list.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), select, [tabindex]:not([tabindex="-1"])'),
      ].filter((element) => element.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const inside = list.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawerMode, tocOpen]);

  useEffect(() => {
    if (!headingFocus.current || !page) return;
    const heading = document.querySelector<HTMLElement>(".wiki-main h1");
    if (!heading) return;
    headingFocus.current = false;
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }, [page]);

  // Cmd/Ctrl+K anywhere, or "/" outside a text field, opens the jump palette.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        !!target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      // The palette takes over from the page-list drawer, so the two never
      // trap focus against each other.
      if (event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey) {
        event.preventDefault();
        setTocOpen(false);
        setJumpOpen((open) => !open);
      } else if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        setTocOpen(false);
        setJumpOpen(true);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // Esc closes the graph explorer modal.
  useEffect(() => {
    if (!graphOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setGraphOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [graphOpen]);

  useEffect(() => {
    if (!sourceCitation) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSourceCitation(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [sourceCitation]);

  // The source dialog takes focus when it opens and gives it back when it
  // closes, so the keyboard never stays on the page behind it.
  const sourceModalRef = useRef<HTMLDivElement>(null);
  const sourceOpen = !!sourceCitation;
  useEffect(() => {
    if (!sourceOpen) return undefined;
    const before = document.activeElement as HTMLElement | null;
    sourceModalRef.current?.querySelector<HTMLElement>(".source-modal-close")?.focus();
    return () => {
      if (before && document.contains(before)) before.focus();
    };
  }, [sourceOpen]);

  // An address naming a walkthrough this repository does not have shows the page.
  const walk = walkAt ? walkthroughs?.walks.find((item) => item.id === walkAt.id) ?? null : null;
  const walking = !!walkAt && (walkthroughs === undefined || !!walk);
  // Decided before the page list loads, so the reader never jumps on first paint.
  const workspace = wideEnough && !mapHidden && !walking;
  // Points until the map turns out to hold none. Deciding only once it is here
  // would draw the page graph first and then swap it for the points.
  const drawPoints = mapView === "points" && (areaMap ? fieldReady(areaMap) : !areaMapError);
  const areaPath = useMemo(() => new Set(areaMap?.colour_first ?? []), [areaMap]);
  const wikiGraph = useMemo(
    () => buildWikiGraph(pages, areaMap),
    [pages, areaMap],
  );
  // Every page for the jump palette, each with its area's colour and name.
  const jumpPages = useMemo(() => {
    const found: JumpPage[] = [];
    const visit = (list: WikiPageRef[], area?: string) => {
      for (const item of list) {
        found.push({ id: item.id, title: item.title, area, color: wikiGraph.colors.get(item.id) ?? NEUTRAL_COLOR });
        visit(item.children, area ?? (item.id === "overview" ? undefined : item.title));
      }
    };
    visit(pages);
    return found;
  }, [pages, wikiGraph]);

  useEffect(() => {
    const query = window.matchMedia(WORKSPACE_MEDIA);
    const update = () => setWideEnough(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  let mapNote: string | null = null;
  if (areaMapError) mapNote = "The recorded references could not be loaded.";
  else if (!areaMap) mapNote = "Loading recorded references…";
  else if (areaMap.reason === "graph_unavailable")
    mapNote = "No code graph for this repository, so this map shows the outline only.";
  else if (areaMap.reason === "outline_pending") mapNote = "The outline is still being prepared.";
  else if (!areaMap.available || areaMap.links.length === 0)
    mapNote = "No references between these areas were found in the current index.";

  const setMapPreference = (hidden: boolean) => {
    setMapHidden(hidden);
    writeStored(MAP_HIDDEN_KEY, hidden ? "1" : "0");
  };

  // The reader takes between 480 px and whatever leaves the map 320 px.
  const resizeReader = (delta: number) => {
    setReaderWidth((current) => {
      const start = current ?? window.innerWidth / 2;
      const next = Math.round(Math.min(window.innerWidth - 244 - 320, Math.max(480, start + delta)));
      writeStored(READER_WIDTH_KEY, String(next));
      return next;
    });
  };

  const openRecordedReference = (link: WikiAreaLink) => {
    const anchor = link.example.anchor;
    if (!anchor?.file || anchor.line == null) return;
    setSourceCitation({
      file: anchor.file,
      start_line: anchor.line,
      end_line: anchor.line,
      node_name: link.example.target,
      type: "reference",
      score: null,
      content: null,
    });
  };

  const hasGraph = !!repo?.capabilities?.codemap;
  const browserTrial =
    staticRuntime &&
    !!repo?.capabilities?.browser_retrieval &&
    !!trialBase(window.__CODENIB_RUNTIME__?.trialApiBase);
  const canAsk = !!repo?.capabilities?.chat || browserTrial;
  const generationMode = page?.generation?.mode ?? "offline";
  // "Source checked" is the strict claim: source identifiers resolve and the
  // complete page passes its planned coverage checks. Generation mode is an
  // operator diagnostic, so it must not override those reader-facing checks.
  const sourceChecked = isSourceCheckedWikiPage(page);
  const withheldByQualityGuard = shouldWithholdWikiPage(page);
  const retryNotice = wikiRetryNotice(page);
  const evidenceRoutes = [
    ...new Set(page?.evidence?.items.flatMap((item) => item.routes) ?? []),
  ];
  // A fact-plan diagram was validated edge-by-edge against the page's
  // evidence before the backend rendered the fence, so it stays even when a
  // prose check later marked the page degraded; losing it left an orphan
  // caption under the heading.
  const wikiMedia = partitionWikiMediaSlots(page?.media_slots);
  // A typed visual (storyboard or architecture) draws the same validated
  // path as the fact-plan mermaid fence; showing both is two competing
  // pictures of one flow, so the fence yields to the richer rendering.
  const hasTypedVisual = [...wikiMedia.lead, ...wikiMedia.bridge, ...wikiMedia.body].some(
    (slot) => !!slot.render_contract?.adapter,
  );
  const renderedMarkdown = page
    ? stripGeneratedDiagrams(
        page.markdown,
        page.generation?.renderer === "fact_plan" && !hasTypedVisual,
      )
    : "";
  const wikiMarkdown = splitWikiMarkdown(renderedMarkdown);
  // On the Overview the recorded entry path gets its own figure, the first
  // thing after the map, so the prose below can stop repeating it.
  const lifted =
    page && activeId === "overview"
      ? extractJourney(wikiMarkdown.body)
      : { journey: null, rest: wikiMarkdown.body };
  // The Overview opens on the poster: areas, recorded references and the
  // traced path, drawn from the index. It replaces the lead paragraph, the
  // compact area map and the architecture card's own copy of the path.
  const showPoster =
    !workspace &&
    activeId === "overview" &&
    !!page &&
    !withheldByQualityGuard &&
    !!areaMap &&
    areaMap.reason !== "outline_pending" &&
    areaMap.areas.filter((area) => area.symbols > 0).length >= 2;
  // The poster marks the Overview's path: its traced calls, or where there
  // are none, the architecture's parts through the areas they sit in.
  const posterJourney = activeId === "overview" ? lifted.journey ?? architectureJourney(page, pages) : null;
  // Beside the map the Overview is titled with the repository and carries the
  // index's counts, as the poster does when the map is hidden.
  // The Overview is headed by the repository's name at every width; its
  // counts line runs beside the map, where the poster does not show them.
  const overviewTitled = activeId === "overview";
  const overviewWide = workspace && activeId === "overview";
  const overviewFacts =
    // Counted once the repository's own file count is in, so the line never
    // changes under the reader.
    // A map with areas but no references between them still has its counts.
    overviewWide && areaMap && (areaMap.available || areaMap.areas.length > 0) && repo
      ? repositoryFacts(areaMap, repo.file_count)
      : null;
  const renderStageText = (markdown: string) => (
    <Markdown
      citations={page?.citations}
      relations={page?.evidence?.relations}
      onCite={(index) => setSourceCitation(page?.citations[index] ?? null)}
      repoId={repoId}
      onPageLink={pick}
    >
      {markdown}
    </Markdown>
  );
  const trace = lifted.journey
    ? {
        journey: lifted.journey,
        citations: page?.citations,
        onPick: pick,
        renderText: renderStageText,
      }
    : undefined;
  // Without a traced path, the architecture's roles fall as the path would.
  const cascade =
    activeId === "overview" && page
      ? {
          colors: wikiGraph.colors,
          areaOf: (pageId: string) => topAreaOf(pages, pageId),
          citations: page.citations,
          onPick: pick,
          onSource: (index: number) => setSourceCitation(page.citations[index] ?? null),
          renderText: renderStageText,
        }
      : undefined;
  // The main path figure replaces its own contract slot, and the semantic
  // architecture waits behind a disclosure so the page leads with real calls.
  const bridgeSlots = wikiMedia.bridge.filter(
    (slot) => !(lifted.journey && slot.id === "overview-main-path"),
  );
  const architectureSlots = lifted.journey
    ? bridgeSlots.filter((slot) => slot.render_contract?.adapter === "architecture")
    : [];
  const figureSlots = bridgeSlots.filter((slot) => !architectureSlots.includes(slot));
  // "Related pages" and "Explore the system" are lists of links; the reader
  // shows them once after the text, with the detail pages below this one.
  const pageLinks = splitPageLinks(lifted.rest);
  const readNext: PageLink[] = [];
  for (const link of [
    ...childPages(pages, activeId).map((item) => ({ id: item.id, title: item.title })),
    ...pageLinks.links,
  ]) {
    if (link.id !== activeId && !readNext.some((item) => item.id === link.id)) readNext.push(link);
  }
  const openGraph = (seed?: string) => {
    setGraphSeed(seed);
    setGraphOpen(true);
  };

  // An address with no repository behind it gets a plain answer and a way on,
  // not the reader's chrome around a backend message.
  if (error?.includes("(404)")) {
    return (
      <div className="wiki wiki-missing">
        <Header />
        <main className="wiki-missing-body">
          <h1>
            No Wiki at this address. <span>The catalog has the ones that exist.</span>
          </h1>
          <p>
            <code>{repoId}</code> is not a repository mapped here. The link may be old, or the name mistyped.
          </p>
          <div className="wiki-missing-actions">
            <AppLink className="btn-primary" href="/browse">Browse Wikis</AppLink>
            <AppLink className="btn-ghost" href="/">Explore your own repository</AppLink>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className="wiki wiki-reading">
      <Header
        actions={
          <>
          {(repo || !staticRuntime) && (
            <button
              ref={jumpTriggerRef}
              type="button"
              className="jump-trigger"
              onClick={() => {
                setTocOpen(false);
                setJumpOpen(true);
              }}
              aria-label={`Search ${repo?.repo ?? repoId.replace("__", "/")}`}
              aria-keyshortcuts="Meta+K Control+K /"
              title={`Jump to a page, walkthrough or function (${IS_MAC ? "⌘K" : "Ctrl+K"})`}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <circle cx="11" cy="11" r="7" />
                <path d="M20 20l-3.5-3.5" />
              </svg>
              <span className="jump-trigger-label">Search</span>
              <kbd>{IS_MAC ? "⌘K" : "Ctrl K"}</kbd>
            </button>
          )}
          {!repo && !staticRuntime && (
            // Ask's place is held until the repository's record says it may.
            <span className="icon-btn header-ask" aria-hidden="true" style={{ visibility: "hidden" }}>
              <AskIcon />
            </span>
          )}
          {repo && canAsk ? (
            <AppLink
              className="icon-btn header-ask"
              href={`/${encodeURIComponent(repoId)}/ask`}
              aria-label={browserTrial
                ? `Find code in ${repo.repo} with OpenRouter`
                : `Ask a question about ${repo.repo}`}
              title={browserTrial
                ? "Find code with your OpenRouter account"
                : "Ask this repository"}
            >
              <AskIcon />
            </AppLink>
          ) : null}
          </>
        }
        center={
          <nav className="breadcrumb" aria-label="Breadcrumb">
            <button
              ref={tocToggleRef}
              className="toc-toggle"
              aria-label="Toggle section list"
              aria-expanded={tocOpen}
              onClick={() => setTocOpen((o) => !o)}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <path d="M4 7h16M4 12h16M4 17h16" />
              </svg>
            </button>
            <span className="crumb-sep">/</span>
            <span className="crumb-repo mono">{repo ? repo.repo : repoId.replace("__", "/")}</span>
            {walking ? (
              <>
                <span className="crumb-sep">/</span>
                <span className="crumb-page">{walk ? `Walkthrough: ${walk.tab}` : "Walkthrough"}</span>
              </>
            ) : (
              page && (
                <>
                  <span className="crumb-sep">/</span>
                  <span className="crumb-page">{page.title}</span>
                </>
              )
            )}
            {(!staticRuntime || hasGraph) && (
              <button
                className={`codegraph-launch ${hasGraph ? "" : "unavailable"}`}
                onClick={() => openGraph()}
                title={
                  hasGraph
                    ? "Open the interactive code dependency graph"
                    : "Dependency graph is not indexed for this repository"
                }
                aria-label={
                  hasGraph
                    ? "Open dependency map"
                    : "Set up dependency map"
                }
              >
                <svg
                  width="13"
                  height="13"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  aria-hidden
                >
                  <circle cx="5" cy="6" r="2" />
                  <circle cx="19" cy="7" r="2" />
                  <circle cx="12" cy="19" r="2" />
                  <path d="m7 6.2 10 .6M6.5 8l4.4 9.2m6.5-8.3-4.3 8.4" />
                </svg>
                <span>Dependency Map</span>
              </button>
            )}
            {annotationsOn && (
              <NotesButton model={notes} open={notesOpen} onClick={() => setNotesOpen((o) => !o)} />
            )}
            {!repo && !staticRuntime && (
              // Notes' place is held until the repository's record arrives,
              // so the header never moves under the reader.
              <span className="cn-launch" aria-hidden="true" style={{ visibility: "hidden" }}>
                <span className="cn-dot is-on" />
                <span>Notes</span>
              </span>
            )}
            {annotationsOn && notes.local && !notes.needsSession && page && !walking && (
              <button
                type="button"
                className="cn-launch cn-edit-launch"
                aria-pressed={editing}
                onClick={() => setEditing((on) => !on)}
                title="Edit this page's Markdown"
              >
                {editing ? "Editing" : "Edit page"}
              </button>
            )}
          </nav>
        }
      />

      <div
        className={`wiki-grid${activeId === "overview" && !walking ? " is-overview" : ""}${workspace ? " is-workspace" : ""}${walking ? " is-walk" : ""}${annotationsOn && notesOpen && !walking ? " has-notes" : ""}`}
        style={
          workspace && readerWidth
            ? ({ "--reader-w": `${readerWidth}px` } as CSSProperties)
            : undefined
        }
      >
        {tocOpen && (
          <div
            className="toc-scrim"
            onClick={() => {
              setTocOpen(false);
              tocToggleRef.current?.focus();
            }}
            aria-hidden
          />
        )}
        <aside
          ref={tocRef}
          className={`wiki-toc ${tocOpen ? "open" : ""}`}
          data-rail="left"
          // Open as a drawer, the page list is a modal dialog over the page.
          {...(drawerMode && tocOpen
            ? { role: "dialog", "aria-modal": true, "aria-label": "Pages in this Wiki" }
            : {})}
        >
          <div className="rail-title">{repo ? repo.repo : repoId.replace("__", "/")}</div>
          {commits.length > 0 ? (
            <div className="rail-sub commit-picker">
              <label className="commit-picker-label" htmlFor="commit-select">
                Graph snapshot
              </label>
              <select
                id="commit-select"
                className="commit-select mono"
                value={selectedCommit ?? ""}
                onChange={(e) => setSelectedCommit(e.target.value || undefined)}
                title="Show the symbol graph as of this commit"
              >
                {commits.map((c) => (
                  <option key={c.sha} value={c.sha}>
                    {c.short} · {c.date} · {c.subject.slice(0, 40)}
                  </option>
                ))}
              </select>
              {commitCost && <div className="commit-evidence">{commitCost}</div>}
            </div>
          ) : (
            repo?.commit_short ? (
              <div className="rail-sub mono">Last indexed {repo.commit_short}</div>
            ) : (
              // Its room is kept until the record arrives, so the list never moves.
              !repo && <div className="rail-sub mono" aria-hidden="true" style={{ visibility: "hidden" }}>Last indexed 0000000</div>
            )
          )}
          {error ? (
            <div className="page-load-error" role="alert">
              <div>Failed to load this wiki.</div>
              <div className="page-load-error-detail mono">{error}</div>
            </div>
          ) : tocLoading ? (
            <div className="toc-skeleton" aria-hidden>
              {Array.from({ length: 7 }).map((_, i) => (
                <div key={i} className="toc-skeleton-row" />
              ))}
            </div>
          ) : pages.length === 0 ? (
            <div className="muted small">No pages in this wiki yet.</div>
          ) : (
            <>
              {wideEnough && mapHidden && (
                <button type="button" className="wiki-map-show" onClick={() => setMapPreference(false)}>
                  Show map
                </button>
              )}
              <WikiToc
                pages={pages}
                activeId={walking ? "" : activeId}
                onPick={pick}
                colors={workspace || showPoster ? wikiGraph.colors : undefined}
                promote={areaPath}
                walks={walkthroughs?.walks.map((item) => ({ id: item.id, label: item.tab }))}
                docs={repoDocs}
                activeWalk={walking ? walkAt?.id : undefined}
                onWalk={(id) => openWalk(id)}
              />
            </>
          )}
        </aside>

        {workspace &&
          (drawPoints ? (
            <WikiFieldPane
              repoId={repoId}
              map={areaMap}
              graph={wikiGraph}
              activeId={activeId}
              onPick={pick}
              onHide={() => setMapPreference(true)}
              onResizeReader={resizeReader}
              controls={<MapViewSwitch view={mapView} onChange={chooseMapView} />}
            />
          ) : (
            <WikiGraphPane
              graph={wikiGraph}
              activeId={activeId}
              hasReferences={wikiGraph.edges.some((edge) => edge.kind === "references")}
              note={mapNote}
              onRetry={
                areaMapError || areaMap?.reason === "outline_pending"
                  ? () => {
                      setAreaMapError(false);
                      setAreaMapAttempt((attempt) => attempt + 1);
                    }
                  : undefined
              }
              onPick={pick}
              onOpenReference={openRecordedReference}
              onHide={() => setMapPreference(true)}
              onResizeReader={resizeReader}
              activity={activityMarksByPage}
              extraControls={
                fieldReady(areaMap) ? <MapViewSwitch view={mapView} onChange={chooseMapView} /> : undefined
              }
            />
          ))}

        {walking ? (
          <main className="wiki-main wiki-walk-main" aria-busy={!walk}>
            {walk && walkthroughs ? (
              <Walkthrough
                set={walkthroughs}
                walk={walk}
                step={walkAt?.step ?? 0}
                onGo={(id, step) => openWalk(id, step, id !== walk.id)}
                onPage={pick}
                colors={wikiGraph.colors}
              />
            ) : (
              <div className="walk-loading muted" role="status">
                Loading the walkthrough…
              </div>
            )}
          </main>
        ) : (
        <main className="wiki-main" aria-busy={!page && !pageError}>
          {annotationsOn && page && !withheldByQualityGuard && (
            <AnnotationLayer
              repoId={repoId}
              pageId={activeId}
              pageTitle={page.title}
              contentRef={contentRef}
              renderKey={`${page.id}:${page.markdown.length}`}
              model={notes}
              open={notesOpen}
              onOpenChange={setNotesOpen}
              onPageChanged={() => setPageVersion((v) => v + 1)}
              onCodeAnnotated={() => setSourceCitation(null)}
              onOpenCode={(ref) =>
                setSourceCitation({
                  file: ref.path,
                  start_line: ref.start_line ?? 1,
                  end_line: ref.end_line ?? ref.start_line ?? 1,
                  node_name: "",
                  type: "reference",
                  score: null,
                  content: null,
                })
              }
              onPage={pick}
            />
          )}
          {showPoster && areaMap && (
            <RepoPoster
              repoId={repoId}
              repo={repo}
              map={areaMap}
              pages={pages}
              journey={posterJourney}
              lead={posterLead(wikiMarkdown.lead)}
              onPick={pick}
              onOpenGraph={hasGraph ? () => openGraph() : undefined}
              titleAs="h1"
              colors={wikiGraph.colors}
              pathLabel={lifted.journey ? "Traced call path" : "The parts in order"}
              roles={!lifted.journey}
            />
          )}
          <div className="wiki-content" ref={contentRef}>
              {editing && page && (
                <Suspense fallback={<div className="muted">Opening the editor…</div>}>
                  <PageEditor
                    repoId={repoId}
                    pageId={activeId}
                    onDone={(saved) => {
                      setEditing(false);
                      if (saved) setPageVersion((v) => v + 1);
                    }}
                  />
                </Suspense>
              )}
              {page && !withheldByQualityGuard && !editing && (
                <div className="wiki-story">
                  {wikiMarkdown.lead && !showPoster && (
                    <Markdown
                      citations={page.citations}
                      relations={page.evidence?.relations}
                      onCite={(index) =>
                        setSourceCitation(page.citations[index] ?? null)
                      }
                      repoId={repoId}
                      onPageLink={pick}
                    >
                      {overviewTitled
                        ? titleOverviewLead(wikiMarkdown.lead, repo?.repo ?? repoId.replace("__", "/"))
                        : wikiMarkdown.lead}
                    </Markdown>
                  )}
                  {!overviewFacts && overviewWide && !areaMapError && (!areaMap || (areaMap.available && !repo)) && (
                    // The facts' line is kept while its counts arrive, so the
                    // path below never moves.
                    <dl className="wiki-repo-facts" aria-hidden="true" style={{ visibility: "hidden" }}>
                      <div>
                        <dt>files</dt>
                        <dd>0</dd>
                      </div>
                    </dl>
                  )}
                  {overviewFacts && (
                    <dl className="wiki-repo-facts">
                      {overviewFacts.map((fact) => (
                        <div key={fact.label}>
                          <dt>{fact.label}</dt>
                          <dd>{fact.value.toLocaleString("en-US")}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {/* A repository with no map to draw says nothing here; only a
                      map still loading, failed or pending holds a line. */}
                  {activeId === "overview" && !showPoster && !workspace &&
                    (areaMap?.available || !areaMap || areaMapError || areaMap.reason === "outline_pending") && (
                    areaMap?.available ? (
                      <AreaMap map={areaMap} commit={repo?.commit_short} onPick={pick} />
                    ) : (
                      <figure className="area-map" aria-label="System map" aria-busy={!areaMap && !areaMapError}>
                        <figcaption className="area-map-head">
                          <span className="boundary-kicker">System map</span>
                        </figcaption>
                        <p className="area-map-caption" role="status">
                          {areaMapError ? "The system map could not be loaded. "
                            : !areaMap ? "Loading the system map…"
                            : areaMap.reason === "graph_unavailable" ? "The code graph for this repository is unavailable."
                            : areaMap.reason === "outline_pending" ? "The repository outline is still being prepared. "
                            : "No calls between these areas were found in the current index."}
                          {(areaMapError || areaMap?.reason === "outline_pending") && (
                            <button type="button" className="btn btn-ghost" onClick={() => setAreaMapAttempt((n) => n + 1)}>Retry map</button>
                          )}
                        </p>
                      </figure>
                    )
                  )}
                  {wikiMedia.lead.length > 0 && (
                    <MultimodalMedia
                      slots={wikiMedia.lead}
                      repo={repo}
                      variant="lead"
                      trace={trace}
                      cascade={cascade}
                    />
                  )}
                  {lifted.journey && (
                    <MainPath
                      journey={journeyByArea(lifted.journey, pages)}
                      onPick={pick}
                      renderText={renderStageText}
                      colors={wikiGraph.colors}
                      citations={page.citations}
                      onSource={(index) => setSourceCitation(page.citations[index] ?? null)}
                    />
                  )}
                  {figureSlots.length > 0 && (
                    <MultimodalMedia
                      slots={figureSlots}
                      repo={repo}
                      variant="bridge"
                      trace={trace}
                      cascade={cascade}
                    />
                  )}
                  {boundary?.available && (
                    <details className="wiki-disclosure">
                      <summary>
                        Callers and calls in the code graph ({boundary.inbound.length} in,{" "}
                        {boundary.outbound.length} out
                        {boundary.truncated ? ", more in the map" : ""})
                      </summary>
                      <PageBoundaryCard
                        boundary={boundary}
                        commit={repo?.commit_short}
                        onFocus={hasGraph ? (symbol) => openGraph(symbol) : undefined}
                        onOpenMap={hasGraph ? () => openGraph() : undefined}
                      />
                    </details>
                  )}
                  {pageLinks.body && (
                    <Markdown
                      citations={page.citations}
                      relations={page.evidence?.relations}
                      onCite={(index) =>
                        setSourceCitation(page.citations[index] ?? null)
                      }
                      repoId={repoId}
                      onPageLink={pick}
                    >
                      {pageLinks.body}
                    </Markdown>
                  )}
                  {wikiMedia.body.length > 0 && (
                    <MultimodalMedia slots={wikiMedia.body} repo={repo} trace={trace} />
                  )}
                  {architectureSlots.length > 0 && (
                    <details className="wiki-disclosure">
                      <summary>How the parts fit together</summary>
                      <MultimodalMedia
                        slots={architectureSlots}
                        repo={repo}
                        variant="bridge"
                        trace={trace}
                        cascade={cascade}
                      />
                    </details>
                  )}
                </div>
              )}
              {page && page.id === activeId && !withheldByQualityGuard && (
                <CodeActivity overlay={codeActivity} pageId={activeId} />
              )}
              {/* A withheld page must not strand a reader above its detail pages. */}
              {page && activeId === "overview" && walkthroughs && (
                <WalkthroughList
                  set={walkthroughs}
                  colors={wikiGraph.colors}
                  onOpen={(id) => openWalk(id)}
                  hrefFor={(id) => walkLocation(wikiRoute(repoId), id, 0)}
                />
              )}
              {page && activeId === "overview" ? (
                <ChapterCards
                  hrefFor={(id) => `${wikiRoute(repoId)}?p=${encodeURIComponent(id)}`}
                  links={readNext}
                  pages={pages}
                  areas={areaMap?.available ? areaMap.areas : undefined}
                  colors={wikiGraph.colors}
                  onPick={pick}
                />
              ) : page ? (
                <ReadNext
                  title="Read next"
                  links={readNext}
                  colors={workspace ? wikiGraph.colors : undefined}
                  onPick={pick}
                />
              ) : null}
              {page && (
                <div
                  className={`page-provenance ${
                    sourceChecked ? "source-checked" : "needs-review"
                  }`}
                  role="status"
                >
                  <span
                    className="provenance-state"
                    title={page.generation?.model ? `Model: ${page.generation.model}` : undefined}
                  >
                    {generationMode === "document"
                      ? `From the repository: ${page.generation?.path ?? page.title}`
                      : generationMode === "offline"
                      ? "Built from the index"
                      : withheldByQualityGuard
                        ? page.grounding?.valid === false
                          ? "Explanation withheld: it did not pass source checks"
                          : "Explanation withheld: it did not pass reader checks"
                        : sourceChecked
                          ? "Written by a model, every claim linked to source"
                          : page.generation?.fallback
                            ? "Built from the index"
                            : "Written by a model, not yet checked against source"}
                  </span>
                  {page.edited && (
                    <span className="cn-edited">
                      <span>
                        Edited by you
                        {page.edited.stale ? "; the generated page has changed since" : ""}
                      </span>
                      {annotationsOn && notes.local && (
                        <button
                          type="button"
                          className="cn-link"
                          onClick={async () => {
                            await revertPage(repoId, activeId);
                            setPageVersion((v) => v + 1);
                          }}
                        >
                          Show the generated page
                        </button>
                      )}
                    </span>
                  )}
                  {page.grounding && (
                    // The reader gets counts they can check, and how the
                    // sources were found if they hover.
                    <span
                      className="provenance-detail"
                      // How the sources were found, for a reader who asks;
                      // the pipeline's review notes stay out of the page.
                      title={
                        evidenceRoutes.length > 0
                          ? `Sources found by: ${evidenceRoutes.map((route) => ROUTE_WORDS[route] ?? route).join(", ")}`
                          : undefined
                      }
                    >
                      {page.grounding.evidence_count} cited symbols
                      {page.grounding.relation_count > 0 &&
                        ` · ${page.grounding.relation_count} recorded calls`}
                      {page.grounding.citation_coverage < 1 &&
                        ` · ${Math.round(page.grounding.citation_coverage * 100)}% of blocks sourced`}
                    </span>
                  )}
                </div>
              )}
              {page?.evidence && page.evidence.items.length > 0 ? (
                <details className="evidence-ledger">
                  <summary>
                    Source evidence ({page.evidence.items.length})
                  </summary>
                  <div className="evidence-list">
                    {page.evidence.items.map((item) => {
                      const url = ghFileUrl(
                        repo?.repo,
                        repo?.source_url,
                        repo?.base_commit,
                        item.file,
                        item.start_line,
                        item.end_line
                      );
                      return (
                        <a
                          id={`evidence-${item.id}`}
                          key={item.id}
                          className="evidence-row"
                          href={url ?? undefined}
                          target={url ? "_blank" : undefined}
                          rel={url ? "noreferrer" : undefined}
                        >
                          <span className="evidence-id mono">{item.id}</span>
                          <span className="evidence-symbol mono">{displaySymbol(item.symbol)}</span>
                          <span className="evidence-location mono">
                            {item.file}
                            {item.start_line ? `:${item.start_line}` : ""}
                          </span>
                          {item.routes.length > 0 && (
                            <span className="evidence-route">{item.routes.join(" + ")}</span>
                          )}
                        </a>
                      );
                    })}
                    {page.evidence.relations.map((item) => (
                      <div
                        id={`evidence-${item.id}`}
                        key={item.id}
                        className="evidence-row relation"
                      >
                        <span className="evidence-id mono">{item.id}</span>
                        <span className="evidence-symbol mono">
                          {displaySymbol(item.source)} → {displaySymbol(item.target)}
                        </span>
                        <span className="evidence-location mono">
                          {item.anchors[0] ?? "static reference"}
                        </span>
                      </div>
                    ))}
                  </div>
                </details>
              ) : page && page.citations.length > 0 ? (
                <details className="relevant-files-wiki">
                  {(() => {
                    const wikiFiles = [
                      ...new Set(
                        page.citations.map((c) => repoRelative(c.file)).filter(Boolean)
                      ),
                    ];
                    return (
                      <>
                        <summary>Relevant source files ({wikiFiles.length})</summary>
                        <div className="relevant-files-list">
                          {wikiFiles.map((f) => {
                            const url = ghFileUrl(
                              repo?.repo,
                              repo?.source_url,
                              repo?.base_commit,
                              f,
                            );
                            return url ? (
                              <a
                                key={f}
                                className="relevant-file mono"
                                href={url}
                                target="_blank"
                                rel="noreferrer"
                                title={`Open ${f} on GitHub`}
                              >
                                {f} ↗
                              </a>
                            ) : (
                              <span key={f} className="relevant-file mono">
                                {f}
                              </span>
                            );
                          })}
                        </div>
                      </>
                    );
                  })()}
                </details>
              ) : null}
              {page ? (
                withheldByQualityGuard && (
                  <div className="page-load-error" role="alert">
                    <p>{retryNotice.headline}</p>
                    <p className="page-load-error-detail">
                      {retryNotice.detail}
                      {retryNotice.nextAttemptEpoch !== null && (
                        <>
                          {" "}
                          Cooldown ends{" "}
                          <time
                            dateTime={new Date(
                              retryNotice.nextAttemptEpoch * 1000,
                            ).toISOString()}
                          >
                            {new Date(retryNotice.nextAttemptEpoch * 1000).toLocaleString()}
                          </time>
                          .
                        </>
                      )}
                    </p>
                  </div>
                )
              ) : pageError ? (
                <div className="page-load-error" role="alert">
                  <p>
                    {staticRuntime
                      ? "This page is unavailable in this preview. Choose another section or use CodeNib in your agent."
                      : "Couldn't load this page. Pick another section or retry after fixing the backend."}
                  </p>
                  {staticRuntime && <AppLink href={wikiRoute(repoId)}>Back to overview</AppLink>}
                  {!staticRuntime && <p className="page-load-error-detail mono">{pageError}</p>}
                </div>
              ) : (
                <div className="page-loading-state" role="status" aria-live="polite">
                  <div className="page-loading-title">
                    {staticRuntime
                      ? "Loading the precomputed page…"
                      : pageLoadSeconds < 2
                      ? "Loading the indexed page…"
                      : "Preparing a source-linked page…"}
                  </div>
                  {pageLoadSeconds >= 2 && (
                    <div className="page-loading-detail">
                      {staticRuntime
                        ? "Downloading the exported page."
                        : "A first load retrieves evidence and may generate prose."}
                      <span className="mono"> {pageLoadSeconds}s</span>
                    </div>
                  )}
                </div>
              )}
              {!pageError && !error && page && page.id === activeId && !shouldWithholdWikiPage(page) && visualEvidence && (
                <RelatedVisuals
                  key={`${repoId}:${activeId}`}
                  evidence={visualEvidence}
                  page={page}
                  repoId={repoId}
                  onOpenCitation={setSourceCitation}
                />
              )}
          </div>
        </main>
        )}

        {!walking && (
        <aside className="wiki-onthispage" data-rail="right">
          <div className="rail-title">On this page</div>
          {headings.length > 0 ? (
            <ul className="onthispage-list">
              {headings.map((h) => (
                <li key={h.id} className={`lvl-${h.level}`}>
                  <a
                    href={`#${h.id}`}
                    className={h.id === activeHeading ? "active" : ""}
                    onClick={(event) => jumpToHeading(event, h.id)}
                  >
                    {h.text}
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <div className="muted small">—</div>
          )}
        </aside>
        )}
      </div>

      {graphOpen && (
        <div
          className="graph-modal-scrim"
          onClick={() => setGraphOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Repository dependency map"
        >
          <div className="graph-modal" onClick={(e) => e.stopPropagation()}>
            <div className="graph-modal-head">
              <b>Dependency Map</b>
              <span aria-hidden>·</span>
              <span className="graph-modal-repo mono">
                {repo ? repo.repo : repoId}
              </span>
              <span className="graph-modal-hint muted small">
                Symbol references at the indexed commit · Esc to close
              </span>
              <button
                className="graph-modal-close"
                onClick={() => setGraphOpen(false)}
                aria-label="Close graph"
              >
                ×
              </button>
            </div>
            <div className="graph-modal-body">
              <Suspense
                fallback={
                  <div className="codemap-loading">Loading dependency map…</div>
                }
              >
                <Codemap
                  repoId={repoId}
                  initialSymbol={graphSeed}
                  commit={selectedCommit}
                  coverage={repo?.graph_coverage}
                />
              </Suspense>
            </div>
          </div>
        </div>
      )}

      {sourceCitation && (
        <div
          className="source-modal-scrim"
          onClick={() => setSourceCitation(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Source definition"
        >
          <div
            ref={sourceModalRef}
            className="source-modal"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => {
              // Keep Tab inside the source while it is open.
              if (event.key !== "Tab") return;
              const focusable = [
                ...event.currentTarget.querySelectorAll<HTMLElement>(
                  'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
                ),
              ].filter((element) => element.offsetParent !== null);
              if (!focusable.length) return;
              const first = focusable[0];
              const last = focusable[focusable.length - 1];
              if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
              } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
              }
            }}
          >
            <div className="source-modal-head">
              <div>
                <span className="source-modal-kicker">Indexed definition</span>
                <div className="source-modal-title mono">
                  {(sourceCitation.node_name && displaySymbol(sourceCitation.node_name)) ||
                    repoRelative(sourceCitation.file)}
                </div>
                <div className="source-modal-location mono">
                  {repoRelative(sourceCitation.file)}
                  {sourceCitation.start_line != null
                    ? `:${sourceCitation.start_line}-${
                        sourceCitation.end_line ??
                        sourceCitation.start_line
                      }`
                    : ""}
                </div>
              </div>
              <button
                className="source-modal-close"
                onClick={() => setSourceCitation(null)}
                aria-label="Close source"
              >
                ×
              </button>
            </div>
            <div className="source-modal-body">
              <Suspense
                fallback={
                  <div className="codemap-loading">Loading source…</div>
                }
              >
                <CodePanel
                  repoId={repoId}
                  citations={[sourceCitation]}
                  repo={repo?.repo}
                  commit={repo?.base_commit}
                  notedLines={notedLines}
                />
              </Suspense>
            </div>
          </div>
        </div>
      )}

      {jumpOpen && repo && (
        <JumpPalette
          repoId={repoId}
          repoName={repo.repo}
          pages={jumpPages}
          walks={(walkthroughs?.walks ?? []).map((item) => ({
            id: item.id,
            title: item.tab || item.title,
            also: item.title,
          }))}
          searchCode={hasGraph && !staticRuntime}
          onClose={() => {
            setJumpOpen(false);
            // The source dialog, when one opens, takes focus from here and
            // hands it back to the trigger when it closes.
            jumpTriggerRef.current?.focus();
          }}
          onPage={pick}
          onWalk={(id) => openWalk(id)}
          onSymbol={(symbol) =>
            setSourceCitation({
              file: symbol.file,
              start_line: symbol.line,
              end_line: symbol.end_line ?? symbol.line,
              node_name: symbol.name,
              type: "definition",
              score: null,
              content: null,
            })
          }
        />
      )}

      {/* A walkthrough's narration sits where the Ask bar floats; the header keeps Ask. */}
      {repo && canAsk && !walking && (
        <AskBar
          repoId={repoId} repo={repo.repo} collapsible browserTrial={browserTrial}
          compact={showPoster}
          docked={!drawerMode}
        />
      )}
      {staticRuntime && (
        <footer className="preview-footer wiki-preview-footer">
          <span>Precomputed Wiki · Browse without an account</span>
          <AppLink href={`/${encodeURIComponent(repoId)}/ask`}>
            {browserTrial ? "Find code with OpenRouter →" : "Ask in your agent →"}
          </AppLink>
          <a href={generatedByHref(repo?.repo)} target="_blank" rel="noopener">Generated by CodeNib</a>
        </footer>
      )}
    </div>
  );
}
