import { FileText, Folder, Sparkles, SquareSlash } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { WriterId } from "@/lib/backend";
import { agentName } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";

/** One of the agent's own commands or skills, as Claude Code or Codex lists it. */
export interface AgentCommand {
  name: string;
  /** What goes into the box: `/name` for Claude Code, `$name` for a Codex skill. */
  insert: string;
  kind: "command" | "skill";
  description: string;
}

interface Item {
  key: string;
  insert: string;
  label: string;
  detail: string;
  icon: "file" | "folder" | "command" | "skill";
}

/** The word the caret is in, when it starts with @ or /. */
interface Token {
  kind: "@" | "/";
  start: number;
  end: number;
  query: string;
}

const SHOWN = 40;

function tokenAt(text: string, caret: number): Token | null {
  let start = caret;
  while (start > 0 && !/\s/.test(text[start - 1])) start--;
  const word = text.slice(start, caret);
  const kind = word[0];
  if (kind !== "@" && kind !== "/") return null;
  if (/\s/.test(word)) return null;
  return { kind, start, end: caret, query: word.slice(1) };
}

/** Lower is better; null when the name does not match at all. */
function score(path: string, query: string): number | null {
  if (!query) return path.split("/").length;
  const p = path.toLowerCase();
  const q = query.toLowerCase();
  const base = p.slice(p.lastIndexOf("/", p.length - 2) + 1);
  if (base.startsWith(q)) return 0 + base.length / 100;
  if (base.includes(q)) return 1 + base.length / 100;
  if (p.includes(q)) return 2 + p.length / 1000;
  // The letters in order, anywhere: "agpan" finds AgentPanel.tsx.
  let at = -1;
  let gaps = 0;
  for (const ch of q) {
    const next = p.indexOf(ch, at + 1);
    if (next < 0) return null;
    gaps += next - at - 1;
    at = next;
  }
  return 3 + gaps / 100;
}

const commandCache = new Map<string, Promise<AgentCommand[]>>();

/** The agent's commands for this repository, asked for once per window. */
function useCommands(repo: string, agent: WriterId, wanted: boolean) {
  const { data, call } = useStore();
  const [commands, setCommands] = useState<AgentCommand[] | null>(null);
  const path = repoPath(data[repo], `/agent-commands?agent=${agent}`);
  useEffect(() => {
    if (!wanted || !path) return;
    let live = true;
    const key = `${repo}\0${agent}`;
    let asked = commandCache.get(key);
    if (!asked) {
      asked = call<{ commands: AgentCommand[] }>(repo, "GET", path).then((r) => r.commands ?? []);
      commandCache.set(key, asked);
      // An empty answer (the agent was still starting) is asked again later.
      asked.then((found) => found.length || commandCache.delete(key)).catch(() => commandCache.delete(key));
    }
    setCommands(null);
    asked.then((found) => live && setCommands(found)).catch(() => live && setCommands([]));
    return () => {
      live = false;
    };
  }, [wanted, path, repo, agent, call]);
  return commands;
}

/** @ for files and folders, / for the agent's own commands and skills, as in
 *  Claude Code and Codex: the menu follows the word at the caret. */
export function useComposerMenu({
  repo,
  agent,
  text,
  setText,
  box,
}: {
  repo: string;
  agent: WriterId;
  text: string;
  setText: (text: string) => void;
  box: React.RefObject<HTMLTextAreaElement | null>;
}) {
  const { data, loadFiles } = useStore();
  const d = data[repo];
  const [caret, setCaret] = useState(0);
  const [index, setIndex] = useState(0);
  /** A menu the person closed stays closed for that word. */
  const [closedAt, setClosedAt] = useState(-1);
  const token = useMemo(() => tokenAt(text, Math.min(caret, text.length)), [text, caret]);
  const open = !!token && token.start !== closedAt;
  const commands = useCommands(repo, agent, open && token?.kind === "/");

  useEffect(() => {
    if (open && token?.kind === "@" && !d?.files) void loadFiles(repo);
  }, [open, token?.kind, d?.files, loadFiles, repo]);

  const items: Item[] = useMemo(() => {
    if (!open || !token) return [];
    if (token.kind === "/") {
      const q = token.query.toLowerCase();
      return (commands ?? [])
        .map((c) => ({ c, s: !q ? 0 : c.name.toLowerCase().startsWith(q) ? 0 : c.name.toLowerCase().includes(q) ? 1 : null }))
        .filter((x) => x.s !== null)
        .sort((a, b) => a.s! - b.s! || (a.c.kind === b.c.kind ? 0 : a.c.kind === "command" ? -1 : 1))
        .slice(0, SHOWN)
        .map(({ c }) => ({
          key: c.insert,
          insert: c.insert,
          label: c.insert,
          detail: c.description,
          icon: c.kind,
        }));
    }
    const files = d?.files ?? [];
    const folders = new Set<string>();
    for (const f of files) {
      const parts = f.path.split("/");
      for (let i = 1; i < parts.length; i++) folders.add(parts.slice(0, i).join("/") + "/");
    }
    const docs = d?.tree?.docs?.filter((doc) => (doc.source ?? "repository") === "repository").map((doc) => doc.path) ?? [];
    const paths = [...new Set([...files.map((f) => f.path), ...docs])];
    return [...paths, ...folders]
      .map((path) => ({ path, s: score(path, token.query) }))
      .filter((x) => x.s !== null)
      .sort((a, b) => a.s! - b.s! || a.path.length - b.path.length)
      .slice(0, SHOWN)
      .map(({ path }) => {
        const folder = path.endsWith("/");
        const name = folder ? path.slice(0, -1) : path;
        const cut = name.lastIndexOf("/");
        return {
          key: path,
          insert: `@${path}`,
          label: folder ? `${name.slice(cut + 1)}/` : name.slice(cut + 1),
          detail: cut > 0 ? name.slice(0, cut) : "",
          icon: folder ? "folder" : "file",
        } as Item;
      });
  }, [open, token, commands, d?.files, d?.tree?.docs]);

  useEffect(() => setIndex(0), [token?.kind, token?.query]);

  const choose = useCallback(
    (item: Item) => {
      if (!token) return;
      // A folder is a step on the way: its files come next.
      const space = item.icon === "folder" ? "" : " ";
      const next = text.slice(0, token.start) + item.insert + space + text.slice(token.end).replace(/^ /, "");
      const at = token.start + item.insert.length + space.length;
      setText(next);
      setCaret(at);
      window.requestAnimationFrame(() => {
        const el = box.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(at, at);
      });
    },
    [token, text, setText, box],
  );

  /** Keys the menu takes before the box does; true when it took the key. */
  const onKey = (e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (!open || !token) return false;
    if (e.key === "Escape") {
      e.preventDefault();
      setClosedAt(token.start);
      return true;
    }
    if (!items.length) return false;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setIndex((i) => (i + step + items.length) % items.length);
      return true;
    }
    if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") {
      e.preventDefault();
      choose(items[Math.min(index, items.length - 1)]);
      return true;
    }
    return false;
  };

  /** Keep the caret known as it moves without typing. */
  const track = (e: React.SyntheticEvent<HTMLTextAreaElement>) => {
    const at = e.currentTarget.selectionStart ?? 0;
    setCaret(at);
    if (closedAt >= 0 && !tokenAt(e.currentTarget.value, at)) setClosedAt(-1);
  };

  const menu =
    open && token ? (
      <MenuList
        kind={token.kind}
        items={items}
        index={index}
        loading={token.kind === "/" ? commands === null : !d?.files}
        agent={agent}
        onHover={setIndex}
        onChoose={choose}
      />
    ) : null;

  return { menu, onKey, track };
}

function MenuList({
  kind,
  items,
  index,
  loading,
  agent,
  onHover,
  onChoose,
}: {
  kind: "@" | "/";
  items: Item[];
  index: number;
  loading: boolean;
  agent: WriterId;
  onHover: (i: number) => void;
  onChoose: (item: Item) => void;
}) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${index}"]`)?.scrollIntoView({ block: "nearest" });
  }, [index]);
  const empty = loading
    ? kind === "/"
      ? `Asking ${agentName(agent)} for its commands…`
      : "Listing the files…"
    : kind === "/"
      ? agent === "codex"
        ? "No Codex skills match. Codex runs no slash commands outside its terminal."
        : "No command or skill matches"
      : "No file matches";
  return (
    <div className="ag-menu" role="listbox" aria-label={kind === "@" ? "Files" : "Commands"} ref={list}>
      {items.length === 0 ? (
        <div className="ag-menu-empty">{empty}</div>
      ) : (
        items.map((item, i) => (
          <button
            key={item.key}
            type="button"
            role="option"
            data-i={i}
            aria-selected={i === index}
            className={cn("ag-menu-item", i === index && "is-on")}
            // Keep the caret in the box.
            onMouseDown={(e) => e.preventDefault()}
            onMouseEnter={() => onHover(i)}
            onClick={() => onChoose(item)}
          >
            {item.icon === "file" ? (
              <FileText />
            ) : item.icon === "folder" ? (
              <Folder />
            ) : item.icon === "skill" ? (
              <Sparkles />
            ) : (
              <SquareSlash />
            )}
            <span className={cn("ag-menu-label", item.icon !== "command" && item.icon !== "skill" ? "" : "mono")}>
              {item.label}
            </span>
            {item.detail && <span className={cn("ag-menu-detail", (item.icon === "file" || item.icon === "folder") && "mono")}>{item.detail}</span>}
          </button>
        ))
      )}
    </div>
  );
}
