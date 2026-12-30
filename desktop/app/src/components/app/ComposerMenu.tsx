import { Check, FileText, Folder, Sparkles, SquareSlash } from "lucide-react";
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useOffers, type AgentCommand, type AgentModel } from "@/lib/agentOffers";
import type { WriterId } from "@/lib/backend";
import { agentName } from "@/lib/model";
import { useStore } from "@/lib/store";
import { effortLabel, modeOf, modesOf } from "@/lib/taskModel";
import { cn } from "@/lib/utils";
import { Marked } from "./Marked";
import { effortsOf, modelsOf, withModel, type Settings } from "./ModelPick";

/** A command the repository keeps for itself, for an agent that does not list it. */
export interface ExtraCommand {
  name: string;
  description: string;
  hint: string;
}

interface Item {
  key: string;
  insert: string;
  label: string;
  detail: string;
  icon: "file" | "folder" | "command" | "skill" | "choice";
  hint?: string;
  /** What it is listed under, while nothing is typed. */
  group?: string;
  /** Does it at once, in place of going into the box. */
  run?: () => void;
  on?: boolean;
}

/** The word the caret is in, when it starts with @ or /. */
interface Token {
  /** "set": the words after `/model`, `/effort` or `/mode`. */
  kind: "@" | "/" | "set";
  /** The setting a "set" is of. */
  of?: "model" | "effort" | "mode";
  start: number;
  end: number;
  query: string;
}

const SHOWN = 60;

function tokenAt(text: string, caret: number, sets: boolean): Token | null {
  const set = sets && /^\/(model|effort|mode)\s+([^\n]*)$/.exec(text.slice(0, caret));
  if (set) return { kind: "set", of: set[1] as Token["of"], start: 0, end: caret, query: set[2].trim() };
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

/** The settings an agent's commands change in its own terminal. CodeNib keeps
 *  them with the task, so it answers these itself: their values are listed. */
function settingCommands(s: Settings): AgentCommand[] {
  const own = (name: string, hint: string, description: string): AgentCommand => ({ name, insert: `/${name}`, kind: "command", hint, description });
  return [
    own("model", "<model>", "Choose the model it runs on, from its next turn"),
    own("effort", "<level>", "Choose how hard it thinks; more is slower and costs more"),
    ...(s.modes ? [own("mode", "<mode>", "Choose what it may do without asking: Manual, Accept edits, Plan, Auto or Bypass permissions")] : []),
  ];
}

function choicesOf(of: Token["of"], s: Settings, listed: AgentModel[] | undefined): { id: string; label: string; says: string; on: boolean }[] {
  if (of === "model") return modelsOf(s.agent, listed).map((m) => ({ id: m.id, label: m.label, says: m.description, on: m.id === s.model }));
  if (of === "effort") return effortsOf(s.agent, s.model, listed).map((e) => ({ id: e, label: effortLabel(e), says: "", on: e === s.effort }));
  const now = modeOf(s.agent, s.mode);
  return modesOf(s.agent).map((m) => ({ id: m.id, label: m.label, says: m.says, on: m === now }));
}

/** The first one is what was typed: a name it starts, then one in it, then
 *  its letters in order; an alias counts as the name. */
function commandScore(c: AgentCommand, query: string): number | null {
  const scores = [c.name, ...(c.aliases ?? [])].map((name) => score(name, query)).filter((x) => x !== null);
  return scores.length ? Math.min(...scores) : null;
}

const GROUP = (c: AgentCommand) => (c.source === "project" ? "This project" : c.kind === "skill" ? "Skills" : "Commands");
const GROUPS = ["This project", "Commands", "Skills"];
/** What people reach for first, ahead of the rest of the commands. */
const FIRST = ["goal", "model", "effort", "mode", "compact", "context", "clear", "review", "code-review"];
const rank = (c: AgentCommand) => (FIRST.includes(c.name) ? FIRST.indexOf(c.name) : FIRST.length);

/** @ for files and folders, / for the agent's own commands and skills, as in
 *  Claude Code and Codex: the menu follows the word at the caret. */
export function useComposerMenu({
  repo,
  away,
  agent,
  text,
  setText,
  box,
  settings,
  extra,
}: {
  repo: string;
  /** The words are about a project that is not in the app yet: *repo* is not
   *  the one whose files and commands they can name. */
  away?: boolean;
  agent: WriterId;
  /** What `/model`, `/effort` and `/mode` change. */
  settings?: Settings;
  extra?: ExtraCommand[];
  text: string;
  setText: (text: string) => void;
  box: React.RefObject<HTMLTextAreaElement | null>;
}) {
  const { data, loadFiles } = useStore();
  const d = away ? undefined : data[repo];
  const [caret, setCaret] = useState(0);
  const [index, setIndex] = useState(0);
  /** A menu the person closed stays closed for that word. */
  const [closedAt, setClosedAt] = useState(-1);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const token = useMemo(() => tokenAt(text, Math.min(caret, text.length), !!settings), [text, caret, !!settings]);
  const open = !!token && token.start !== closedAt;
  // The models are the person's, wherever they are asked for.
  const offers = useOffers(repo, agent, open && token?.kind !== "@" && !(away && token?.kind === "/"));
  const commands = useMemo(() => {
    const own = settings ? settingCommands(settings) : [];
    const listed = (away ? undefined : offers)?.commands.filter((c) => !own.some((o) => o.name === c.name)) ?? [];
    const more = ((away ? undefined : extra) ?? [])
      .filter((c) => !listed.some((l) => l.name === c.name))
      .map((c): AgentCommand => ({ ...c, insert: `/${c.name}`, kind: "skill", source: "project" }));
    return [...own, ...listed, ...more];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offers, extra, away, settings?.agent, settings?.modes]);

  useEffect(() => {
    if (open && token?.kind === "@" && !away && !d?.files) void loadFiles(repo);
  }, [open, token?.kind, away, d?.files, loadFiles, repo]);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const items: Item[] = useMemo(() => {
    if (!open || !token) return [];
    if (token.kind === "set" && settings) {
      const q = token.query.toLowerCase();
      return choicesOf(token.of, settings, offers?.models)
        .map((c) => ({ c, s: q ? score(`${c.label} ${c.id}`.trim(), q) : 0 }))
        .filter((x) => x.s !== null)
        .sort((a, b) => a.s! - b.s!)
        .map(({ c }) => ({
          key: `set:${c.id}`,
          insert: "",
          label: c.label,
          detail: c.says,
          icon: "choice",
          on: c.on,
          run: () => settings.set(token.of === "model" ? withModel(settings, c.id, offers?.models) : { [token.of!]: c.id }),
        }));
    }
    if (token.kind === "/") {
      const q = token.query.toLowerCase();
      const found = commands
        // A command is one only where the message starts with it.
        .filter((c) => token.start === 0 || c.insert[0] !== "/" || c.kind === "skill")
        .map((c) => ({ c, s: q ? commandScore(c, q) : 0 }))
        .filter((x) => x.s !== null)
        .sort((a, b) =>
          q ? Math.floor(a.s!) - Math.floor(b.s!) || rank(a.c) - rank(b.c) || a.s! - b.s! : GROUPS.indexOf(GROUP(a.c)) - GROUPS.indexOf(GROUP(b.c)) || rank(a.c) - rank(b.c),
        );
      return (q ? found.slice(0, SHOWN) : found).map(({ c }) => ({
        key: c.insert,
        insert: c.insert,
        label: c.insert,
        detail: c.description,
        icon: c.kind,
        hint: c.hint,
        group: q ? undefined : GROUP(c),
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
  }, [open, token, commands, offers, settings?.model, settings?.effort, settings?.mode, d?.files, d?.tree?.docs]);

  // A list of choices opens on the one in use.
  const inUse = token?.kind === "set" && !token.query ? Math.max(0, items.findIndex((i) => i.on)) : 0;
  useEffect(() => setIndex(inUse), [token?.kind, token?.query, inUse]);

  const choose = useCallback(
    (item: Item) => {
      if (!token) return;
      // A folder is a step on the way: its files come next.
      const space = item.icon === "folder" || item.run ? "" : " ";
      const next = text.slice(0, token.start) + item.insert + space + text.slice(token.end).replace(/^ /, "");
      const at = token.start + item.insert.length + space.length;
      item.run?.();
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
    // A setting is never a message, however it was spelled.
    if (!items.length && token.kind === "set" && e.key === "Enter") return (e.preventDefault(), true);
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
    if (closedAt >= 0 && !tokenAt(e.currentTarget.value, at, !!settings)) setClosedAt(-1);
  };

  const menu =
    open && token ? (
      <MenuList
        kind={token.kind}
        items={items}
        index={index}
        query={token.kind === "@" ? "" : token.query}
        loading={!away && (token.kind === "/" ? offers === null : token.kind === "@" && !d?.files)}
        away={away}
        agent={agent}
        onHover={setIndex}
        onChoose={choose}
      />
    ) : null;

  return { menu, onKey, track };
}

const ICON = { file: FileText, folder: Folder, skill: Sparkles, command: SquareSlash, choice: Check };

function MenuList({
  kind,
  items,
  index,
  query,
  loading,
  away,
  agent,
  onHover,
  onChoose,
}: {
  kind: Token["kind"];
  items: Item[];
  index: number;
  query: string;
  loading: boolean;
  away?: boolean;
  agent: WriterId;
  onHover: (i: number) => void;
  onChoose: (item: Item) => void;
}) {
  const list = useRef<HTMLDivElement>(null);
  // It opens where there is room for it: over the words at the window's foot.
  const menu = useRef<HTMLDivElement>(null);
  const [up, setUp] = useState(false);
  useLayoutEffect(() => {
    const box = menu.current?.offsetParent?.getBoundingClientRect();
    if (!box) return;
    const under = window.innerHeight - 40 - box.bottom;
    setUp(under < 350 && box.top - 40 > under);
  }, []);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${index}"]`)?.scrollIntoView({ block: "nearest" });
  }, [index]);
  const asking = kind === "/" && loading;
  const empty = loading
    ? "Listing the files…"
    : away && kind !== "set"
      ? `Its ${kind === "@" ? "files" : "commands"} show here once it is in CodeNib`
      : kind === "@"
      ? "No file matches"
      : kind === "set"
        ? "Nothing by that name"
        : agent === "codex"
          ? "No Codex skill matches"
          : agent === "antigravity"
            ? "Antigravity's commands are not listed here"
            : "No command or skill matches";
  const at = items[Math.min(index, items.length - 1)];
  // A row has space for its first words; the one chosen is told in full.
  const about = kind === "/" ? at?.detail : "";
  return (
    <div className="ag-menu" data-kind={kind} data-up={up || undefined} ref={menu}>
      <div className="ag-menu-list" role="listbox" aria-label={kind === "@" ? "Files" : kind === "set" ? "Choices" : "Commands"} ref={list}>
        {items.map((item, i) => {
          const Icon = ICON[item.icon];
          const isPath = item.icon === "file" || item.icon === "folder";
          return (
            <Fragment key={item.key}>
              {item.group && item.group !== items[i - 1]?.group && <div className="ag-menu-group">{item.group}</div>}
              <button
                type="button"
                role="option"
                data-i={i}
                aria-selected={i === index}
                className={cn("ag-menu-item", i === index && "is-on")}
                // Keep the caret in the box.
                onMouseDown={(e) => e.preventDefault()}
                onMouseMove={() => i !== index && onHover(i)}
                onClick={() => onChoose(item)}
              >
                <Icon data-off={item.icon === "choice" && !item.on ? "yes" : undefined} />
                <span className="ag-menu-label">
                  <Marked text={item.label} query={query} />
                  {item.hint && <span className="ag-menu-hint"> {item.hint}</span>}
                </span>
                {item.detail && <span className={cn("ag-menu-detail", isPath && "mono")}>{item.detail}</span>}
              </button>
            </Fragment>
          );
        })}
        {asking ? (
          <div className="ag-menu-empty">Asking {agentName(agent)} for its commands…</div>
        ) : (
          items.length === 0 && <div className="ag-menu-empty">{empty}</div>
        )}
      </div>
      {about && <p className="ag-menu-about">{about}</p>}
    </div>
  );
}
