import { ChevronRight } from "lucide-react";
import { Children, isValidElement, lazy, memo, Suspense, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import { backend } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";
import { highlightLines } from "@/lib/highlight";
import { MARKDOWN } from "@/lib/markdownPlugins";
import { threadNamed } from "@/lib/appSteps";
import { isDocPage, taskTitle, type Page } from "@/lib/model";
import { checkoutOf, withPlace } from "@/lib/places";
import { placeOf, WEB } from "@/lib/openFiles";
import { ownAddress, showAddress } from "@/lib/webPage";
import type { FindFile } from "@/lib/fileRefs";
import { Coloured } from "./CodeLines";
import { SourceMark } from "./SourceMark";
import { TalkPlace } from "./Pictures";

// Mermaid is large; it loads the first time a page draws a diagram.
const Mermaid = lazy(() => import("./Mermaid"));

/** Whether a block is what the document says about itself, above its title. */
export const isProperties = (b: MdBlock | undefined) => /^`{3,}yaml front-matter\b/.test(b?.text ?? "");

/** One top-level block of a page: a heading, a paragraph, a list, a table or
 *  a code block. Each one gets its own handle for Ask, Change and Note. */
export interface MdBlock {
  text: string;
  heading: number;
  title: string;
}

export function splitBlocks(markdown: string): MdBlock[] {
  const blocks: MdBlock[] = [];
  let current: string[] = [];
  let fence = "";
  const flush = () => {
    const text = current.join("\n").trim();
    current = [];
    if (!text) return;
    const heading = /^(#{1,6})\s+(.*)$/.exec(text.split("\n")[0]);
    blocks.push({
      text,
      heading: heading && !text.includes("\n") ? heading[1].length : 0,
      title: heading ? heading[2].replace(/[`*_]/g, "").trim() : "",
    });
  };
  for (const line of markdown.split("\n")) {
    const trimmed = line.trim();
    const marker = /^(```|~~~)/.exec(trimmed)?.[1];
    if (fence) {
      current.push(line);
      if (marker === fence) {
        fence = "";
        flush();
      }
      continue;
    }
    if (marker) {
      flush();
      fence = marker;
      current.push(line);
      continue;
    }
    if (!trimmed) {
      flush();
      continue;
    }
    if (/^#{1,6}\s/.test(trimmed)) {
      flush();
      current.push(line);
      flush();
      continue;
    }
    current.push(line);
  }
  flush();
  return blocks;
}

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return textOf(node.props.children);
  return "";
}

/** What a cell of a table holds, for the room it gets (.md-table): a sentence
 *  needs some to be read, and a header of three words two lines and not three;
 *  a word or a number takes what it needs. */
const holds = (cell: ReactNode) => {
  const words = textOf(cell).trim();
  return words.length > 24 ? { "data-holds": "sentence" } : words.split(/\s+/).length > 2 ? { "data-holds": "words" } : {};
};

/** A fenced code block, coloured for the language its fence names. */
function CodeBlock({ code, lang }: { code: string; lang?: string }) {
  const lines = useMemo(() => highlightLines(code.replace(/\n$/, ""), lang), [code, lang]);
  return (
    <div className="code-card md-code">
      <pre className="code-lines hljs">
        <code>
          {lines.map((line, i) => (
            <span key={i} className="code-row">
              <Coloured className="code-t" html={line} />
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

/** Whether a fence holds the document's front matter (the server says so). */
function isFrontMatter(code: ReactNode): boolean {
  if (!isValidElement<{ node?: { data?: { meta?: string | null } } }>(code)) return false;
  return code.props.node?.data?.meta === "front-matter";
}

/** What a document says about itself above its text: its names on one quiet
 *  line, and all of it when asked for. */
function FrontMatter({ text }: { text: string }) {
  const names = text.split("\n").flatMap((line) => /^([A-Za-z_][\w .-]*):(?:\s|$)/.exec(line)?.[1] ?? []);
  return (
    <details className="md-front">
      <summary>
        <span>Properties</span>
        <ChevronRight />
        <span className="md-front-names">{names.join(", ")}</span>
      </summary>
      <CodeBlock code={text} lang="yaml" />
    </details>
  );
}

/** The language a fenced block names: ```python gives "python". */
function fenceLanguage(node: ReactNode): string {
  if (!isValidElement<{ className?: string }>(node)) return "";
  return /language-([\w#+.-]+)/.exec(node.props.className ?? "")?.[1]?.toLowerCase() ?? "";
}

/** A symbol as a reader names it: `pkg/mod.py:Store.get()` -> `Store.get`. */
function shortSymbol(symbol: string): string {
  const name = (symbol.split(":").pop() ?? symbol).replace(/\(\)$/, "").trim();
  const parts = name.split(".");
  return parts.length > 2 ? parts.slice(-2).join(".") : name;
}

/** A link's target as written: ``a%20b.py`` names ``a b.py``. */
function decoded(target: string): string {
  try {
    return decodeURIComponent(target);
  } catch {
    return target;
  }
}

/** Keep a chip short enough to sit inside a sentence. */
function clip(text: string, max = 32): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/**
 * The code an [E1](#evidence-E1) or [R2](#evidence-R2) citation names, with
 * a chip label that says what it is: the symbol for code evidence, "a → b"
 * for a recorded call.
 */
function citedCode(
  evidence: Page["evidence"],
  id: string,
): { file: string; start: number; end: number; what: string; label: string } | null {
  const item = evidence?.items?.find((e) => e.id === id);
  if (item?.file && item.start_line) {
    const name = item.symbol ? shortSymbol(item.symbol) : "";
    const base = item.file.split("/").pop() ?? item.file;
    return { file: item.file, start: item.start_line, end: item.end_line, what: name || item.file, label: clip(name || base) };
  }
  const relation = evidence?.relations?.find((r) => r.id === id);
  const anchor = relation?.anchors?.[0];
  const at = anchor ? /^(.*):(\d+)$/.exec(anchor) : null;
  if (relation && at) {
    const from = shortSymbol(relation.source);
    const to = shortSymbol(relation.target);
    return {
      file: at[1],
      start: Number(at[2]),
      end: Number(at[2]),
      what: `${from} calls ${to}`,
      label: `${clip(from, 18)} → ${clip(to, 18)}`,
    };
  }
  return null;
}

const CITE = /\[([ER]\d+)\]\(#evidence-\1\)/;
const CITE_RUN = /\[([ER]\d+)\]\(#evidence-\1\)(?:[ \t]*\[([ER]\d+)\]\(#evidence-\2\)){2,}/g;

/** A run of three or more citations keeps its first chip and says how many
 *  more: five chips after every sentence buried the words. */
export function compactCitations(text: string): string {
  return text.replace(CITE_RUN, (run) => {
    const ids = [...run.matchAll(new RegExp(CITE.source, "g"))].map((m) => m[1]);
    const unique = ids.filter((id, i) => ids.indexOf(id) === i);
    if (unique.length < 3) return unique.map((id) => `[${id}](#evidence-${id})`).join(" ");
    const [first, ...rest] = unique;
    return `[${first}](#evidence-${first}) [+${rest.length}](#evidence-more-${rest.join(",")})`;
  });
}

/** Pictures read from a checkout, as data URLs, kept for the session. */
const pictures = new Map<string, Promise<string>>();

/** A picture of the repository (a ``?img=`` link from the Wiki), read
 *  through the app, in its dark version on a dark window when it has one. */
function RepoImage({ repo, src, alt, at }: { repo: string; src: string; alt: string; at: string }) {
  const { data, call } = useStore();
  const d = data[repo];
  const query = new URLSearchParams(src.slice(1));
  const dark = document.documentElement.classList.contains("dark");
  const path = (dark && query.get("dark")) || query.get("img") || "";
  const width = Number(query.get("w")) || undefined;
  const height = Number(query.get("h")) || undefined;
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const api = repoPath(d, withPlace(`/files/image?path=${encodeURIComponent(path)}`, at));
  useEffect(() => {
    if (!api || !path) return;
    const key = `${repo}\0${at}\0${path}`;
    let made = pictures.get(key);
    if (!made) {
      made = call<{ type: string; data: string }>(repo, "GET", api).then((r) => `data:${r.type};base64,${r.data}`);
      pictures.set(key, made);
      made.catch(() => pictures.delete(key));
    }
    let live = true;
    made.then((u) => live && setUrl(u)).catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
    // The path names the picture; the API path only changes with the service.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, at, path, !!api]);
  if (failed || !path) return alt ? <span className="md-img-alt">{alt}</span> : null;
  if (!url)
    return <span className="md-img is-loading" style={{ width: width ?? 160, height: height ?? 90 }} aria-label={alt} />;
  return <img className="md-img" src={url} alt={alt} width={width} height={height} />;
}

/** The file a picture in an agent's words names, in the task's checkout. */
function ownPicture(src: string, worktree = ""): string {
  let path = src;
  try {
    path = decodeURIComponent(src);
  } catch {
    // As it is written.
  }
  if (worktree && path.startsWith(`${worktree}/`)) path = path.slice(worktree.length + 1);
  path = path.replace(/^\.\//, "");
  return /^(?![a-z][\w+.-]*:|[/?#])/i.test(path) && /\.(png|jpe?g|gif|webp|svg|avif|bmp)$/i.test(path) ? path : "";
}

/** An address on this Mac, as an agent gives it: it opens in a tab beside the
 *  conversation; with ⌘, in the browser. */
function OwnPage({ url, children }: { url: string; children: ReactNode }) {
  const place = useContext(TalkPlace);
  const { go, repos } = useStore();
  const here = place && !repos.find((r) => r.path === place.repo)?.alias;
  return (
    <a
      href={url}
      className="md-link"
      title={here ? "Open beside the conversation; ⌘-click for your browser" : undefined}
      onClick={(e) => {
        e.preventDefault();
        if (!here || e.metaKey) return void backend.openExternal(url);
        const checkout = checkoutOf(place.repo, place.worktree);
        showAddress(placeOf(place.repo, checkout), url);
        go({ kind: "files", repo: place.repo, page: "", file: WEB, checkout });
      }}
    >
      {children}
    </a>
  );
}

/** A thread CodeNib names in its report: it opens, by its own title. */
function ThreadLink({ project, id }: { project: string; id: string }) {
  const { repos, data, go } = useStore();
  const found = threadNamed(repos, data, project, id);
  if (!found) return <code>{`${project}#${id}`}</code>;
  return (
    <a
      href={`#thread-${id}`}
      className="md-link"
      title={taskTitle(found.task, data[found.repo.path]?.notes?.annotations ?? [])}
      onClick={(e) => {
        e.preventDefault();
        go({ kind: "task", repo: found.repo.path, task: found.task.id });
      }}
    >
      {`${project.split("/").pop()}#${id}`}
    </a>
  );
}

/** Words quoted from a session, kept as they were written: a quote may end in
 *  the middle of anything, so only what stands between backticks is drawn as
 *  the code it is. */
export function Quoted({ text }: { text: string }) {
  return <>{text.split(/`([^`\n]+)`/).map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}</>;
}

/** Words as Markdown: read again only when they, or what they are shown with,
 *  change. */
export const Markdown = memo(function Markdown({
  text,
  onPage,
  repo,
  evidence,
  at = "",
  findFile,
  whole = false,
}: {
  text: string;
  /** Open another page of the same Wiki. */
  onPage?: (page: string) => void;
  /** With the page's evidence, citations open the code they name. */
  repo?: string;
  evidence?: Page["evidence"];
  /** The worktree or branch its pictures are read from. */
  at?: string;
  /** With this, files the words name look like the links they are. */
  findFile?: FindFile;
  /** A document of its own: its first heading is its title. Within a page or
   *  an answer, which has one already, that is a heading like the others. */
  whole?: boolean;
}) {
  const place = useContext(TalkPlace);
  // One map for the life of the page shown: a new one would make react-markdown
  // build every link, picture and block of code again, closing a citation's
  // open code. What changes more often is read as each of them is drawn.
  const now = useRef({ findFile, onPage, place });
  now.current = { findFile, onPage, place };
  const components: Components = useMemo(() => ({
    h1: ({ children }) => (whole ? <h1>{children}</h1> : <h2>{children}</h2>),
    a: ({ href, children }) => {
      const { findFile, onPage, place } = now.current;
      const target = href ?? "";
      const more = /^#evidence-more-([ER\d,]+)$/.exec(target)?.[1];
      if (more) {
        const names = more
          .split(",")
          .map((id) => citedCode(evidence, id)?.what ?? id)
          .join(", ");
        return (
          <span className="cite cite-more" title={`Also from ${names}`}>
            {children}
          </span>
        );
      }
      const cited = /^#evidence-([ER]\d+)$/.exec(target)?.[1];
      if (cited) {
        const code = repo ? citedCode(evidence, cited) : null;
        if (!code) return <span className="cite is-plain">{cited}</span>;
        return (
          <SourceMark
            repo={repo!}
            file={code.file}
            start={code.start}
            end={code.end}
            label={code.label}
            className="cite"
            title={`${cited} · ${code.what} · ${code.file.split("/").pop()}:${code.start}`}
          />
        );
      }
      const thread = /^#thread-(.+)-([0-9a-z]{6})$/.exec(target);
      if (thread) return <ThreadLink project={decodeURIComponent(thread[1])} id={thread[2]} />;
      const page = /^\?p=([^&#]+)/.exec(target)?.[1];
      // A link to a page only the online Wiki has says its words here.
      if (page && !isDocPage(decodeURIComponent(page))) return <>{children}</>;
      if (page && onPage) {
        return (
          <a
            href={target}
            className="md-link"
            onClick={(e) => {
              e.preventDefault();
              onPage(decodeURIComponent(page));
            }}
          >
            {children}
          </a>
        );
      }
      if (/^https?:\/\//.test(target)) {
        const own = place && ownAddress(target);
        if (own) return <OwnPage url={own}>{children}</OwnPage>;
        return (
          <a
            href={target}
            className="md-link"
            onClick={(e) => {
              e.preventDefault();
              void backend.openExternal(target);
            }}
          >
            {children}
          </a>
        );
      }
      const named = findFile?.(decoded(target));
      if (named)
        return (
          <code className="md-file is-words" data-file={`${named.file}${named.line ? `:${named.line}` : ""}`} title={named.file}>
            {textOf(children)}
          </code>
        );
      return <span className="md-link-dead">{children}</span>;
    },
    code: ({ className, children }) => {
      const { findFile, place } = now.current;
      const words = textOf(children);
      const named = className || words.includes("\n") ? null : findFile?.(words);
      const own = place && !className && /^https?:\/\/\S+$/.test(words) ? ownAddress(words) : "";
      if (own) return <OwnPage url={own}>{children}</OwnPage>;
      return named ? (
        <code className="md-file" title={named.file}>
          {children}
        </code>
      ) : (
        <code className={className}>{children}</code>
      );
    },
    // A picture of the repository shows; a remote one would leave the
    // machine, so the Wiki shows its words.
    img: ({ src, alt }) => {
      const { place } = now.current;
      if (repo && src?.startsWith("?img=")) return <RepoImage repo={repo} src={src} alt={alt ?? ""} at={at} />;
      const own = place && src ? ownPicture(src, place.worktree) : "";
      if (own) return <RepoImage repo={place!.repo} src={`?img=${encodeURIComponent(own)}`} alt={alt ?? ""} at={place!.at ?? ""} />;
      return alt ? <span className="md-img-alt">{alt}</span> : null;
    },
    pre: ({ children }) => {
      const code = Children.toArray(children).find(isValidElement);
      const lang = fenceLanguage(code);
      const text = textOf(code ?? children);
      if (lang === "mermaid") {
        return (
          <Suspense fallback={<div className="mermaid-diagram is-loading">Drawing the diagram…</div>}>
            <Mermaid chart={text.replace(/\n$/, "")} instead={<CodeBlock code={text} />} />
          </Suspense>
        );
      }
      if (isFrontMatter(code)) return <FrontMatter text={text} />;
      return <CodeBlock code={text} lang={lang} />;
    },
    table: ({ children }) => (
      <div className="md-table">
        <table>{children}</table>
      </div>
    ),
    th: ({ node: _, children, ...rest }) => <th {...rest} {...holds(children)}>{children}</th>,
    td: ({ node: _, children, ...rest }) => <td {...rest} {...holds(children)}>{children}</td>,
  }), [repo, evidence, at, whole]);
  return (
    <ReactMarkdown remarkPlugins={MARKDOWN} components={components}>
      {compactCitations(text)}
    </ReactMarkdown>
  );
});
