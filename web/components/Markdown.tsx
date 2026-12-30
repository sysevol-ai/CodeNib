"use client";

import {
  Children,
  isValidElement,
  lazy,
  Suspense,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import rehypeSlug from "rehype-slug";
import { AppLink, wikiRoute } from "@/lib/router";
import { isStaticRuntime } from "@/lib/runtime";
import { matchCitation, lineLabel } from "@/lib/citations";
import { callPaths, parseFlowchart } from "@/lib/flowchart";
import CallChain from "./CallChain";
import { breakableCode } from "@/lib/breakable";
import { MARKDOWN } from "@/lib/markdownPlugins";
import { stripEmoji } from "@/lib/landing";
import { cleanTemplateArguments, displaySymbol, tidyInteractionRows } from "@/lib/symbols";
import {
  fetchSource,
  repoRelative,
  type Citation,
  type WikiRelationItem,
} from "@/lib/api";
import { parseSegmentStarts, type ExcerptSource } from "@/lib/sourceExcerpt";

// Mermaid (~1MB) is only needed when a diagram actually appears; load it on
// demand so it never weighs down pages that have none (wiki strips diagrams).
const Mermaid = lazy(() => import("./Mermaid"));
const HighlightedBlock = lazy(() => import("./HighlightedBlock"));

/** Parse a fence meta such as `hl=2,5-7` into 1-based line numbers. */
function parseHighlightLines(meta: string): Set<number> {
  const lines = new Set<number>();
  const match = /(?:^|\s)hl=([\d,-]+)/.exec(meta || "");
  if (!match) return lines;
  for (const part of match[1].split(",")) {
    const range = part.split("-").map((value) => Number.parseInt(value, 10));
    if (range.some((value) => Number.isNaN(value))) continue;
    const [start, end = start] = range;
    for (let line = start; line <= end && line - start < 200; line += 1) {
      if (line > 0) lines.add(line);
    }
  }
  return lines;
}

/** The definition an excerpt fence names with `cite=E3`, loadable on demand.
 *  A served Wiki reads it from the pinned source; a static or saved Wiki
 *  carries it in the citation. */
function excerptSource(
  meta: string,
  citations: Citation[] | undefined,
  repoId: string | undefined,
): ExcerptSource | null {
  const cite = /(?:^|\s)cite=E(\d+)/.exec(meta || "");
  const c = cite ? citations?.[Number(cite[1]) - 1] : undefined;
  if (!c?.file || c.start_line == null || c.end_line == null) return null;
  const { file, start_line: start, end_line: end, content } = c;
  const lines = (text: string) => text.replace(/\n$/, "").split("\n");
  return {
    start,
    end,
    load: async () => {
      if (repoId && !isStaticRuntime()) {
        try {
          const slice = await fetchSource(repoId, repoRelative(file), start, end);
          if (slice.start_line === start) return lines(slice.content);
        } catch {}
      }
      return typeof content === "string" && content ? lines(content) : null;
    },
  };
}

/** Is this rendered child one of our citation references? */
function isCitationElement(child: ReactNode): boolean {
  return (
    isValidElement<{ href?: string }>(child) &&
    /^#evidence-[ER]\d+$/.test(String(child.props.href || ""))
  );
}

/** Resolves a citation link (`#evidence-E3`) to the file it points at. */
type CitationFileResolver = (href: string) => string;

function citationHref(child: ReactNode): string {
  return isValidElement<{ href?: string }>(child) ? String(child.props.href || "") : "";
}

/** A paragraph's sources, folded into one quiet marker: the first file and a
 *  count. The full list, each entry still opening its source, is one click
 *  away. Six `file.py:a-b` strings after every sentence read as noise. */
function CiteGroup({
  items,
  fileOf,
}: {
  items: ReactNode[];
  fileOf?: CitationFileResolver;
}) {
  const [open, setOpen] = useState(false);
  const files = Array.from(
    new Set(items.map((item) => fileOf?.(citationHref(item)) || "").filter(Boolean)),
  );
  const label = files[0] || "source";
  const more = items.length - 1;
  return (
    <span className={`cite-group${open ? " open" : ""}`}>
      <button
        type="button"
        className="cite-group-toggle"
        aria-expanded={open}
        title={open ? "Hide sources" : `${items.length} source${items.length === 1 ? "" : "s"}: ${files.join(", ")}`}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="cite-group-file">{label}</span>
        {more > 0 && <span className="cite-group-more">+{more}</span>}
      </button>
      {open && <span className="cite-group-list">{items}</span>}
    </span>
  );
}

/** Move the trailing run of citations into one group so they read as a
 *  reference list at the end of the block rather than as words in it. */
function groupTrailingCitations(
  children: ReactNode,
  fileOf?: CitationFileResolver,
): ReactNode {
  const items = Children.toArray(children);
  let end = items.length;
  while (end > 0) {
    const item = items[end - 1];
    if (isCitationElement(item) || (typeof item === "string" && !item.trim())) {
      end -= 1;
    } else {
      break;
    }
  }
  const tail = items.slice(end).filter(isCitationElement);
  if (tail.length === 0) return children;
  const body = items.slice(0, end);
  // The sources go with the last word: a browser may break a line beside a
  // chip even with no space before it, so the word and its sources are held
  // on one line, and a line never ends leaving them alone.
  let word: ReactNode = null;
  const last = body[body.length - 1];
  if (typeof last === "string") {
    const trimmed = last.replace(/\s+$/, "");
    const lead = /(\S+)$/.exec(trimmed);
    body[body.length - 1] = lead ? trimmed.slice(0, trimmed.length - lead[1].length) : trimmed;
    word = lead ? lead[1] : null;
  } else if (isValidElement(last) && nodeText(last).length <= GLUE_MAX_CHARS) {
    word = body.pop() ?? null;
  }
  // One source is short enough to show as it is, line number included.
  const group =
    tail.length === 1 ? (
      <span className="cite-group" data-single="">{tail}</span>
    ) : (
      <CiteGroup items={tail} fileOf={fileOf} />
    );
  return (
    <>
      {body}
      <span className="cite-tail">
        {word}
        {group}
      </span>
    </>
  );
}

/**
 * A cited name is drawn as a button, and a line may break after a button, so
 * the full stop after `get` could start the next line on its own. A short
 * name and the punctuation after it are held together; a long one keeps its
 * own break points, since it may need them on a phone.
 */
const GLUE_MAX_CHARS = 32;
export function glueTrailingPunctuation(children: ReactNode): ReactNode {
  const items = Children.toArray(children);
  const out: ReactNode[] = [];
  for (let index = 0; index < items.length; index += 1) {
    const item = items[index];
    const next = items[index + 1];
    const mark = typeof next === "string" ? /^[.,;:!?)\]]+/.exec(next) : null;
    if (
      mark &&
      isValidElement(item) &&
      !isCitationElement(item) &&
      nodeText(item).length <= GLUE_MAX_CHARS
    ) {
      out.push(
        <span className="md-glue" key={`glue-${index}`}>
          {item}
          {mark[0]}
        </span>,
        (next as string).slice(mark[0].length),
      );
      index += 1;
    } else {
      out.push(item);
    }
  }
  return out;
}

/** Emoji copied from a README are decoration, not part of the explanation. */
function withoutEmoji(children: ReactNode): ReactNode {
  return Children.map(children, (child) => (typeof child === "string" ? stripEmoji(child) : child));
}

/**
 * A section's bridging sentence arrives as a paragraph that is all emphasis
 * (`*Once the parser…* [E3]`). Set in italics, every section opened in the
 * same slanted voice; it reads better as the plain first line it is.
 */
function bridgeSentence(children: ReactNode): ReactNode[] | null {
  const items = Children.toArray(children);
  const first = items.findIndex((item) => !(typeof item === "string" && !item.trim()));
  const lead = items[first];
  if (!isValidElement<{ children?: ReactNode }>(lead) || lead.type !== "em") return null;
  const rest = items.slice(first + 1);
  if (!rest.every((item) => isCitationElement(item) || (typeof item === "string" && !item.trim()))) {
    return null;
  }
  return [...Children.toArray(lead.props.children), ...rest];
}

type ChildElement = ReactElement<{ children?: ReactNode }>;

function childElements(children: ReactNode): ChildElement[] {
  return Children.toArray(children).filter(
    (child): child is ChildElement =>
      isValidElement<{ children?: ReactNode }>(child),
  );
}

// Recursively collect plain text from React children (to recover raw code).
function nodeText(n: ReactNode): string {
  if (n == null || n === false) return "";
  if (typeof n === "string" || typeof n === "number") return String(n);
  if (Array.isArray(n)) return n.map(nodeText).join("");
  // @ts-expect-error - runtime prop access on element
  if (n.props?.children) return nodeText(n.props.children);
  return "";
}

function ResponsiveTable({ children }: { children: ReactNode }) {
  const sections = childElements(children);
  const head = sections.find((section) => section.type === "thead");
  const body = sections.find((section) => section.type === "tbody");
  const headerRow = head
    ? childElements(head.props.children).find((row) => row.type === "tr")
    : undefined;
  const headers = headerRow
    ? childElements(headerRow.props.children).map((cell) =>
        nodeText(cell.props.children),
      )
    : [];
  const rows = body
    ? childElements(body.props.children)
        .filter((row) => row.type === "tr")
        .map((row) => childElements(row.props.children))
    : [];

  return (
    <>
      <div className="table-scroll">
        <table>{children}</table>
      </div>
      {headers.length > 0 && rows.length > 0 && (
        <div className="table-cards" role="list">
          {rows.map((cells, rowIndex) => (
            <div className="table-card" role="listitem" key={rowIndex}>
              {cells.map((cell, cellIndex) => (
                <div className="table-card-field" key={cellIndex}>
                  <div className="table-card-label">
                    {headers[cellIndex] || `Column ${cellIndex + 1}`}
                  </div>
                  <div className="table-card-value">{cell.props.children}</div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </>
  );
}

/** Inline `code` span that names a cited symbol/file: click to jump the code pane. */
function CiteChip({
  text,
  label = text,
  c,
  showLoc,
  onClick,
}: {
  text: string;
  /** What the reader sees; `text` stays the name the citation matched. */
  label?: string;
  c: Citation;
  /** Only symbol matches carry a meaningful range; a file has many symbols. */
  showLoc: boolean;
  onClick: () => void;
}) {
  // The line range belongs with the source reference at the end of the block,
  // not wedged into the middle of a sentence.
  const loc = "";
  void showLoc;
  return (
    <button
      type="button"
      className="cite-chip"
      onClick={onClick}
      title={
        loc
          ? `Jump to ${c.node_name || text} (lines ${loc})`
          : `Jump to ${text} in the code panel`
      }
    >
      <code>{breakableCode(label)}</code>
      {loc && <span className="cite-chip-loc">:{loc}</span>}
    </button>
  );
}

/** A wiki page link the generator writes as `?p=<page-id>`. */
const WIKI_PAGE_LINK_RE = /^\?p=([^&#]+)$/;

export default function Markdown({
  children,
  citations,
  relations,
  onCite,
  repoId,
  onPageLink,
  allowRemoteImages = true,
  pageBasePath,
}: {
  children: string;
  /** When provided (with onCite), inline code naming a citation becomes a clickable chip. */
  citations?: Citation[];
  /** Static relations, so an R# marker can name the call site it stands for. */
  relations?: WikiRelationItem[];
  onCite?: (index: number) => void;
  /** Repository the `?p=<page>` links belong to. The document carries a
   *  `<base href>`, so a relative `?p=` link would otherwise resolve against
   *  the site root and land on the landing page instead of the wiki page. */
  repoId?: string;
  /** Switch wiki pages in place instead of routing through the app shell. */
  onPageLink?: (pageId: string) => void;
  allowRemoteImages?: boolean;
  /** App-relative reader route for saved visitor Wikis. */
  pageBasePath?: string;
}) {
  const citationFileOf: CitationFileResolver = (href) => {
    const m = /^#evidence-([ER])(\d+)$/.exec(href);
    if (!m) return "";
    let path = "";
    if (m[1] === "E") {
      path = citations?.[Number(m[2]) - 1]?.file || "";
    } else {
      const anchor = relations?.find((r) => r.id === `R${m[2]}`)?.anchors?.[0] || "";
      const at = anchor.lastIndexOf(":");
      path = at > 0 ? anchor.slice(0, at) : anchor;
    }
    const shown = repoRelative(path) ?? path;
    return shown.split("/").pop() || shown;
  };
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={MARKDOWN}
        rehypePlugins={[rehypeSlug]}
        components={{
          h1({ node: _node, children, ...props }) {
            // A repository's own name, "owner/name", heads its Overview: the
            // owner steps back, as on the home page and the phone poster.
            const text =
              typeof children === "string"
                ? children
                : Array.isArray(children) && children.length === 1 && typeof children[0] === "string"
                  ? children[0]
                  : null;
            const slug = text ? /^([\w.-]+\/)([\w.-]+)$/.exec(text.trim()) : null;
            if (!slug) return <h1 {...props}>{children}</h1>;
            return (
              <h1 {...props} className="is-repo-title">
                <span className="title-owner">{slug[1]}</span>
                <wbr />
                {slug[2]}
              </h1>
            );
          },
          img({ alt, ...props }) {
            // Exported illustrations are shown through validated media slots.
            // Markdown from a cached page must not load a remote/live image.
            return isStaticRuntime() || !allowRemoteImages
              ? <span className="muted">{alt || "Illustration"} ({isStaticRuntime() ? "not included in this export" : "external image omitted"})</span>
              : <img alt={alt || ""} {...props} />;
          },
          a({ href, children, ...rest }) {
            // `[E3]` is an internal handle; the reader wants the source it
            // stands for. Resolve it to file and line range, the way a
            // reference in a technical document reads.
            const m = /^#evidence-([ER]\d+)$/.exec(String(href || ""));
            const marker = m ? m[1] : "";
            const index = marker.startsWith("E") ? Number(marker.slice(1)) - 1 : -1;
            const cite =
              index >= 0 && citations ? citations[index] : undefined;
            if (!cite && marker.startsWith("R") && relations) {
              // A relation stands for a call site; name that, not the handle.
              const rel = relations.find((r) => r.id === marker);
              const anchor = rel?.anchors?.[0];
              if (anchor) {
                const at = anchor.lastIndexOf(":");
                const file = at > 0 ? anchor.slice(0, at) : anchor;
                const line = at > 0 ? anchor.slice(at + 1) : "";
                const shown = repoRelative(file) ?? file;
                return (
                  <span className="cite-src" title={`${shown}${line ? `:${line}` : ""}`}>
                    {shown.split("/").pop() || shown}
                    {line && <span className="cite-src-loc">:{line}</span>}
                  </span>
                );
              }
            }
            const pageMatch = WIKI_PAGE_LINK_RE.exec(String(href || ""));
            if (pageMatch && (repoId || pageBasePath)) {
              let pageId = pageMatch[1];
              try {
                pageId = decodeURIComponent(pageId);
              } catch {
                // Keep the raw id; the page lookup will report it as missing.
              }
              const target = `${pageBasePath || wikiRoute(repoId!)}?p=${encodeURIComponent(pageId)}`;
              return (
                <AppLink
                  href={target}
                  onClick={
                    onPageLink
                      ? (event) => {
                          if (
                            event.button !== 0 ||
                            event.metaKey ||
                            event.ctrlKey ||
                            event.shiftKey ||
                            event.altKey
                          ) {
                            return;
                          }
                          event.preventDefault();
                          onPageLink(pageId);
                        }
                      : undefined
                  }
                  {...rest}
                >
                  {children}
                </AppLink>
              );
            }
            if (cite) {
              const rel = repoRelative(cite.file) ?? cite.file;
              const loc = lineLabel(cite);
              return (
                <button
                  type="button"
                  className="cite-src"
                  title={`${rel}${loc ? `:${loc}` : ""}`}
                  onClick={() => onCite?.(index)}
                >
                  {rel.split("/").pop() || rel}
                  {loc && <span className="cite-src-loc">:{loc}</span>}
                </button>
              );
            }
            return (
              <a href={href} {...rest}>
                {children}
              </a>
            );
          },
          table({ children }) {
            return <ResponsiveTable>{children}</ResponsiveTable>;
          },
          p({ children }) {
            const bridge = bridgeSentence(children);
            return (
              <p className={bridge ? "md-bridge" : undefined}>
                {groupTrailingCitations(glueTrailingPunctuation(withoutEmoji(bridge ?? children)), citationFileOf)}
              </p>
            );
          },
          li({ children }) {
            return <li>{groupTrailingCitations(glueTrailingPunctuation(withoutEmoji(children)), citationFileOf)}</li>;
          },
          pre({ children }) {
            const codeEl = (Array.isArray(children) ? children[0] : children) as
              | ReactElement<{ className?: string; children?: ReactNode }>
              | undefined;
            const className = codeEl?.props?.className || "";
            const text = nodeText(codeEl?.props?.children);
            if (/language-mermaid/.test(className)) {
              // A straight call chain reads better as a list than as a row of
              // boxes; only a flow that branches is drawn.
              const flow = parseFlowchart(text);
              const paths = flow ? callPaths(flow) : null;
              if (paths) {
                return (
                  <CallChain
                    paths={paths}
                    relations={relations}
                    renderSymbol={(label) => {
                      const m = citations && onCite ? matchCitation(label, citations) : null;
                      const shown = displaySymbol(label, { short: true });
                      return m != null && onCite ? (
                        <CiteChip
                          text={label}
                          label={shown}
                          c={citations![m.index]}
                          showLoc={false}
                          onClick={() => onCite(m.index)}
                        />
                      ) : (
                        <code title={shown !== label ? label : undefined}>{shown}</code>
                      );
                    }}
                  />
                );
              }
              return (
                <Suspense fallback={<div className="mermaid-loading">Loading diagram…</div>}>
                  <Mermaid chart={text} />
                </Suspense>
              );
            }
            const lang = (className.match(/language-(\w+)/) || [])[1] || "";
            // The fence info string (`python hl=3,5-6`) names the lines the
            // surrounding prose is about; remark keeps it as the node's meta.
            const meta = String(
              (codeEl?.props as { node?: { data?: { meta?: string } } } | undefined)
                ?.node?.data?.meta || "",
            );
            return (
              <Suspense
                fallback={
                  <div className="code-block">
                    <pre>
                      <code>{text}</code>
                    </pre>
                  </div>
                }
              >
                <HighlightedBlock
                  text={text}
                  language={lang}
                  highlightLines={parseHighlightLines(meta)}
                  segmentStarts={parseSegmentStarts(meta)}
                  source={excerptSource(meta, citations, repoId)}
                />
              </Suspense>
            );
          },
          code({ className, children }) {
            // Inline code only; block code has a language-* class or newlines.
            const text = nodeText(children);
            const inline = !/language-/.test(className || "") && !text.includes("\n");
            if (inline && citations && onCite) {
              const m = matchCitation(text, citations);
              if (m != null) {
                return (
                  <CiteChip
                    text={text}
                    label={cleanTemplateArguments(text)}
                    c={citations[m.index]}
                    showLoc={m.kind === "symbol"}
                    onClick={() => onCite(m.index)}
                  />
                );
              }
            }
            const shown = inline ? cleanTemplateArguments(text) : "";
            return (
              // A short call with spaces stays on one line ("pow(i, d, n)",
              // not "n)" alone); short code without spaces cannot break.
              <code
                className={[className, inline && shown.length < 23 && /\s/.test(shown) ? "is-whole" : ""].filter(Boolean).join(" ") || undefined}
              >
                {inline ? breakableCode(shown) : children}
              </code>
            );
          },
        }}
      >
        {tidyInteractionRows(children)}
      </ReactMarkdown>
    </div>
  );
}
