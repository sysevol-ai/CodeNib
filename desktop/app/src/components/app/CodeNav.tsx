import { X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { type ChangeSet, type Text } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { createPortal } from "react-dom";
import { toast } from "sonner";
import { highlightLines } from "@/lib/highlight";
import { paintNames, type KnownName } from "@/lib/nameColours";
import { withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Coloured } from "./CodeLines";

// Reading code by its names: hovering one says what it is, ⌘-click goes to
// where it is defined, and a list shows where it is used. The service answers
// by position, from the index of the worktree or branch on screen (see
// codenib/web/code_nav.py).

interface Definition {
  file: string;
  line: number;
  kind: string;
  name: string;
  /** The definition's own lines, and what it says of itself. */
  code: string;
  doc: string;
}

interface Use {
  line: number;
  start: number;
  end: number;
  text: string;
  definition: boolean;
}

export interface Found {
  name: string;
  word: string;
  kind: string;
  /** "name": only the word was matched, in files of the same language. */
  precision: "exact" | "name";
  definitions: Definition[];
  references: { total: number; files: { file: string; lines: Use[] }[] };
}

/** A name in the file: its columns, and whether it is the definition. */
type Name = [start: number, end: number, defines: boolean];

interface Names {
  byLine: Map<number, Name[]>;
  /** The index covers this file: a word it does not list leads nowhere. */
  indexed: boolean;
  /** An earlier service, with only the search by name. */
  old: boolean;
}

interface Hit {
  line: number;
  start: number;
  end: number;
  word: string;
  defines: boolean;
  known: boolean;
  /** Where it is in the window now. */
  box: () => DOMRect | null;
}

/** The editor a file's code is in. */
export interface Surface {
  view: EditorView;
  /** The name at a point of the window. */
  at: (x: number, y: number, names: Names | null) => Hit | null;
  show: (line: number) => void;
  /** Colour the names the index knows. */
  paint: (names: KnownName[]) => void;
}

// ---------- where a name is used: one list, kept while files are opened from it

let shownUses: { repo: string; at: string; found: Found } | null = null;
const listeners = new Set<() => void>();

export function showUses(next: typeof shownUses) {
  shownUses = next;
  for (const l of listeners) l();
}

/** The list of uses shown below the code of this place, if one is. */
function useUses(repo: string, at: string): Found | null {
  const shown = useSyncExternalStore(
    (l) => (listeners.add(l), () => listeners.delete(l)),
    () => shownUses,
  );
  return shown && shown.repo === repo && shown.at === at ? shown.found : null;
}

// ---------- the name under the pointer

const WORD = /[\w$]/;

/** The name a line's text has at a column. */
function nameIn(all: string, column: number, line: number, names: Names | null): Omit<Hit, "box"> | null {
  let start = column;
  let end = column;
  while (start > 0 && WORD.test(all[start - 1])) start--;
  while (end < all.length && WORD.test(all[end])) end++;
  const word = all.slice(start, end);
  if (!/^[A-Za-z_$]/.test(word)) return null;
  const name = names?.byLine.get(line)?.find(([from, to]) => from <= start && start < to);
  if (name) [start, end] = name;
  return { line, start, end, word, defines: name?.[2] ?? false, known: Boolean(name) };
}

/** Whether a point is on the name: a caret goes to the nearest letter, and
 *  the pointer may be well past it. */
const on = (box: DOMRect | null, x: number, y: number) =>
  Boolean(box) && x >= box!.left - 1 && x <= box!.right + 1 && y >= box!.top - 2 && y <= box!.bottom + 2;

/** The index knows the file as saved, so a place in the text being edited is
 *  first found in that; text typed since leads nowhere. */
export function editorSurface(view: EditorView, edits: () => { saved: Text; since: ChangeSet }): Surface {
  return {
    view,
    at: (x, y, names) => {
      const pos = view.posAtCoords({ x, y });
      if (pos === null) return null;
      const line = view.state.doc.lineAt(pos);
      const here = nameIn(line.text, pos - line.from, 0, null);
      if (!here) return null;
      const { saved, since } = edits();
      const from = line.from + here.start;
      const was = since.invertedDesc.mapPos(from, 1);
      if (saved.sliceString(was, was + here.word.length) !== here.word) return null;
      const old = saved.lineAt(was);
      const name = nameIn(old.text, was - old.from, old.number, names);
      if (!name || name.word !== here.word) return null;
      const start = from + name.start - (was - old.from);
      const box = () => {
        if (start < 0 || start + name.end - name.start > view.state.doc.length) return null;
        const a = view.coordsAtPos(start, 1);
        const b = view.coordsAtPos(start + name.end - name.start, -1);
        return a && b ? new DOMRect(a.left, a.top, b.right - a.left, b.bottom - a.top) : null;
      };
      return on(box(), x, y) ? { ...name, box } : null;
    },
    show: (line) => {
      const { saved, since } = edits();
      const pos = since.mapPos(saved.line(Math.max(1, Math.min(line, saved.lines))).from, 1);
      view.dispatch({ selection: { anchor: pos }, effects: EditorView.scrollIntoView(pos, { y: "center" }) });
      view.focus();
    },
    paint: (names) => {
      const { saved, since } = edits();
      paintNames(view, names, saved, (pos) => since.mapPos(pos, 1));
    },
  };
}

const same = (a: Hit | null, b: Hit | null) => a?.line === b?.line && a?.start === b?.start && a?.end === b?.end;
const tail = (path: string) => path.split("/").pop() ?? path;
const folder = (path: string) => path.split("/").slice(0, -1).join("/");
const count = (n: number) => `${n} ${n === 1 ? "use" : "uses"}`;

const HOVER_MS = 380;
const LEAVE_MS = 220;
const POLL_MS = 900;

export function CodeNav({
  repo,
  file,
  at,
  checkout,
  line,
  surface,
  text,
}: {
  repo: string;
  file: string;
  /** The worktree or branch the file is read from. */
  at: string;
  checkout?: string;
  /** The line the file was opened at. */
  line?: number;
  surface: Surface;
  /** The text shown: other text, other names. */
  text?: string;
}) {
  const { data, call, go } = useStore();
  const d = data[repo];
  const base = repoPath(d, "");
  const names = useRef<Names | null>(null);
  const answers = useRef(new Map<string, Promise<Found | null>>());
  const [link, setLink] = useState<DOMRect | null>(null);
  const [card, setCard] = useState<{ found: Found; box: DOMRect; choose: boolean } | null>(null);
  const uses = useUses(repo, at);

  // The file's names; again while the service is still checking this place.
  useEffect(() => {
    if (base === null || text === undefined) return;
    let live = true;
    let timer = 0;
    let turns = 0;
    const ask = () => {
      call<{ names: [number, number, number, number, string?][]; indexed: boolean; working: boolean }>(
        repo,
        "GET",
        withPlace(`${base}/nav/names?path=${encodeURIComponent(file)}`, at),
      ).then(
        (got) => {
          if (!live) return;
          const byLine = new Map<number, Name[]>();
          const known: KnownName[] = [];
          for (const [n, start, end, defines, kind] of got.names) {
            if (kind) known.push([n, start, end, kind]);
            const row = byLine.get(n);
            if (row) row.push([start, end, defines === 1]);
            else byLine.set(n, [[start, end, defines === 1]]);
          }
          names.current = { byLine, indexed: got.indexed, old: false };
          surface.paint(known);
          answers.current.clear();
          if (got.working && turns++ < 60) timer = window.setTimeout(ask, POLL_MS);
        },
        () => {
          if (live && !names.current) names.current = { byLine: new Map(), indexed: false, old: true };
        },
      );
    };
    ask();
    const again = () => {
      window.clearTimeout(timer);
      turns = 0;
      ask();
    };
    window.addEventListener("focus", again);
    return () => {
      live = false;
      window.clearTimeout(timer);
      window.removeEventListener("focus", again);
    };
  }, [repo, base, file, at, text, call, surface]);

  const look = useCallback(
    (hit: Hit): Promise<Found | null> => {
      if (base === null) return Promise.resolve(null);
      const key = `${hit.line}:${hit.start}:${hit.word}`;
      let answer = answers.current.get(key);
      if (!answer) {
        const path = encodeURIComponent(file);
        const word = encodeURIComponent(hit.word);
        answer = names.current?.old
          ? byWord(call<{ symbols: OldSymbol[] }>(repo, "GET", withPlace(`${base}/symbols?q=${word}&limit=20`, at)), hit.word)
          : call<{ found: Found | null }>(
              repo,
              "GET",
              withPlace(`${base}/nav/at?path=${path}&line=${hit.line}&column=${hit.start}&word=${word}`, at),
            ).then((r) => r.found);
        answer = answer.catch(() => null);
        answers.current.set(key, answer);
      }
      return answer;
    },
    [repo, base, file, at, call],
  );

  /** Go to a line; Back returns to the line it was asked from. */
  const jump = useCallback(
    (to: { file: string; line: number }, from?: number) => {
      setCard(null);
      setLink(null);
      if (to.file === file && to.line === line) {
        // Already opened at that line: only the scroll has moved since.
        surface.show(to.line);
        return;
      }
      const here = { kind: "files", repo, page: "", checkout } as const;
      go({ ...here, file: to.file, line: to.line }, to.file === file && from ? { ...here, file, line: from } : undefined);
    },
    [repo, file, line, checkout, go, surface],
  );

  const openUses = useCallback(
    (found: Found) => {
      setCard(null);
      showUses({ repo, at, found });
    },
    [repo, at],
  );

  // The pointer over the code: one name at a time.
  const hovering = useRef<{ timer: number; leave: number }>({ timer: 0, leave: 0 });
  const stay = useCallback(() => window.clearTimeout(hovering.current.leave), []);
  const leave = useCallback(() => {
    const h = hovering.current;
    window.clearTimeout(h.leave);
    h.leave = window.setTimeout(() => setCard((was) => (was?.choose ? was : null)), LEAVE_MS);
  }, []);
  useEffect(() => {
    const el = surface.view.dom;
    const box = el.parentElement;
    const h = hovering.current;
    let over: Hit | null = null;
    let linked: Hit | null = null;
    let frame = 0;
    let pressed = false;
    let meta = false;
    let x = 0;
    let y = 0;
    const unlink = () => {
      linked = null;
      box?.classList.remove("is-linking");
      setLink(null);
    };
    const underline = (hit: Hit) => {
      linked = hit;
      box?.classList.add("is-linking");
      setLink(hit.box());
    };
    const leads = (hit: Hit) => hit.known || !names.current?.indexed;
    const track = () => {
      const hit = pressed ? null : surface.at(x, y, names.current);
      const found = hit && leads(hit) ? hit : null;
      if (!same(found, over)) {
        over = found;
        window.clearTimeout(h.timer);
        if (found) {
          const asked = found;
          h.timer = window.setTimeout(() => {
            void look(asked).then((answer) => {
              const at = over === asked && answer ? asked.box() : null;
              if (!answer || !at || !answer.definitions.length) return;
              stay();
              setCard({ found: answer, box: at, choose: false });
            });
          }, HOVER_MS);
        }
        leave();
      }
      if (!meta || !found) return linked && unlink();
      if (same(linked, found)) return;
      if (found.known) return underline(found);
      // Not in the index: underlined once the service has found something.
      unlink();
      void look(found).then((answer) => answer?.definitions.length && over === found && underline(found));
    };
    const onMove = (e: MouseEvent) => {
      x = e.clientX;
      y = e.clientY;
      meta = e.metaKey || e.ctrlKey;
      if (!frame) frame = requestAnimationFrame(() => ((frame = 0), track()));
    };
    const onOut = () => {
      over = null;
      window.clearTimeout(h.timer);
      unlink();
      leave();
    };
    const onDown = (e: MouseEvent) => {
      pressed = true;
      window.clearTimeout(h.timer);
      setCard(null);
      // A ⌘-click on a name is a jump: never the start of a selection, nor
      // another cursor in the editor.
      const hit = e.metaKey || e.ctrlKey ? surface.at(e.clientX, e.clientY, names.current) : null;
      if (!hit || !leads(hit)) return;
      e.preventDefault();
      e.stopPropagation();
    };
    const onUp = () => {
      pressed = false;
    };
    const onClick = (e: MouseEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      const hit = surface.at(e.clientX, e.clientY, names.current);
      if (!hit) return;
      e.preventDefault();
      if (!leads(hit)) return;
      const at = hit.box();
      void look(hit).then((found) => {
        unlink();
        const places = found?.definitions ?? [];
        if (!found || !places.length) return toast(`No definition of ${hit.word} found`);
        const here = places.some((p) => p.file === file && p.line === hit.line);
        if (hit.defines || (here && places.length === 1)) return openUses(found);
        if (places.length === 1) return jump(places[0], hit.line);
        if (at) setCard({ found, box: at, choose: true });
      });
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Meta" || e.key === "Control") {
        meta = e.type === "keydown";
        return over && track();
      }
      if (e.type !== "keydown") return;
      if (e.key === "Escape") showUses(null);
      setCard(null);
    };
    // Esc closes what is shown here before it closes the editor.
    const onEscape = (e: KeyboardEvent) => {
      const shown = document.querySelector(".nav-card") || shownUses;
      if (e.key !== "Escape" || !shown || !(e.target instanceof Node) || !el.contains(e.target)) return;
      e.stopPropagation();
      e.preventDefault();
      onKey(e);
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Element && e.target.closest(".nav-card, .uses")) return;
      window.clearTimeout(h.timer);
      over = null;
      unlink();
      setCard(null);
    };
    const onPress = (e: MouseEvent) => {
      if (!(e.target instanceof Element) || !e.target.closest(".nav-card")) setCard(null);
    };
    el.addEventListener("mousemove", onMove);
    el.addEventListener("mouseleave", onOut);
    el.addEventListener("mousedown", onDown, true);
    el.addEventListener("click", onClick);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("mousedown", onPress);
    window.addEventListener("keydown", onEscape, true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", onKey);
    window.addEventListener("blur", onOut);
    window.addEventListener("scroll", onScroll, { capture: true, passive: true });
    return () => {
      el.removeEventListener("mousemove", onMove);
      el.removeEventListener("mouseleave", onOut);
      el.removeEventListener("mousedown", onDown, true);
      window.removeEventListener("keydown", onEscape, true);
      el.removeEventListener("click", onClick);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("mousedown", onPress);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      window.removeEventListener("blur", onOut);
      window.removeEventListener("scroll", onScroll, { capture: true });
      cancelAnimationFrame(frame);
      window.clearTimeout(h.timer);
      window.clearTimeout(h.leave);
      box?.classList.remove("is-linking");
    };
  }, [surface, file, look, jump, openUses, leave, stay]);

  return (
    <>
      {link &&
        createPortal(
          <div className="nav-link" style={{ left: link.left, top: link.bottom - 2, width: link.width }} aria-hidden="true" />,
          document.body,
        )}
      {card &&
        createPortal(
          <NameCard
            found={card.found}
            box={card.box}
            file={file}
            onEnter={stay}
            onLeave={leave}
            onGo={jump}
            onUses={() => openUses(card.found)}
          />,
          document.body,
        )}
      {uses && <UsesList found={uses} file={file} line={line} onGo={jump} onClose={() => showUses(null)} />}
    </>
  );
}

// ---------- an earlier service, which only searches by name

interface OldSymbol {
  name: string;
  kind: string;
  file: string;
  line: number;
}

async function byWord(asked: Promise<{ symbols: OldSymbol[] }>, word: string): Promise<Found | null> {
  // Names come as "Class.method()": compare the last part, without "()".
  const leaf = (name: string) => name.replace(/\(.*\)$/, "").split(/\.|::/).pop();
  const found = (await asked).symbols.filter((s) => leaf(s.name) === word);
  if (!found.length) return null;
  return {
    name: word,
    word,
    kind: found[0].kind,
    precision: "name",
    definitions: found.slice(0, 8).map((s) => ({ ...s, code: "", doc: "" })),
    references: { total: 0, files: [] },
  };
}

// ---------- what a name is

function NameCard({
  found,
  box,
  file,
  onEnter,
  onLeave,
  onGo,
  onUses,
}: {
  found: Found;
  box: DOMRect;
  file: string;
  onEnter: () => void;
  onLeave: () => void;
  onGo: (to: Definition) => void;
  onUses: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [spot, setSpot] = useState<{ left: number; top: number } | null>(null);
  // Above the name, or below it when there is no room above.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const { width, height } = el.getBoundingClientRect();
    const above = box.top - height - 6;
    setSpot({
      left: Math.max(12, Math.min(box.left, window.innerWidth - width - 12)),
      top: above >= 60 ? above : Math.min(box.bottom + 6, window.innerHeight - height - 12),
    });
  }, [box, found]);
  const many = found.definitions.length > 1;
  const one = found.definitions[0];
  const code = useMemo(() => (many || !one.code ? "" : highlightLines(one.code, one.file || file).join("\n")), [many, one, file]);
  return (
    <div
      ref={ref}
      className="nav-card"
      role="dialog"
      aria-label={found.name}
      style={spot ? { left: spot.left, top: spot.top } : { visibility: "hidden", left: 0, top: 0 }}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
    >
      {many ? (
        <div className="nav-choices">
          <p>{found.definitions.length} definitions</p>
          {found.definitions.map((to) => (
            <button key={`${to.file}:${to.line}`} type="button" onClick={() => onGo(to)}>
              <code>{to.code.split("\n")[0].trim() || to.name}</code>
              <span className="nav-where mono">
                {tail(to.file)}:{to.line}
              </span>
            </button>
          ))}
        </div>
      ) : (
        <>
          <pre className="nav-code hljs">
            {code ? <Coloured as="code" html={code} /> : <code>{found.name}</code>}
          </pre>
          {one.doc && <p className="nav-doc">{one.doc}</p>}
        </>
      )}
      <footer>
        <span className="nav-kind">{found.precision === "name" ? "Matched by name" : found.kind}</span>
        {!many && (
          <button type="button" className="mono" onClick={() => onGo(one)}>
            {tail(one.file)}:{one.line}
          </button>
        )}
        {found.references.total > 0 && (
          <button type="button" onClick={onUses}>
            {count(found.references.total)}
          </button>
        )}
      </footer>
    </div>
  );
}

// ---------- where it is used

function UsesList({
  found,
  file,
  line,
  onGo,
  onClose,
}: {
  found: Found;
  file: string;
  line?: number;
  onGo: (to: { file: string; line: number }) => void;
  onClose: () => void;
}) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.querySelector(".is-here")?.scrollIntoView({ block: "nearest" });
  }, [file, line]);
  const { total, files } = found.references;
  const listed = files.reduce((n, f) => n + f.lines.length, 0);
  return (
    <section
      className="uses"
      aria-label={`Uses of ${found.name}`}
    >
      <header>
        <strong className="mono">{found.name}</strong>
        <span>
          {count(total)} in {files.length} {files.length === 1 ? "file" : "files"}
          {listed < total && `, the first ${listed} shown`}
          {found.precision === "name" && ", matched by name"}
        </span>
        <button type="button" onClick={onClose} aria-label="Close">
          <X />
        </button>
      </header>
      <div
        ref={list}
        className="uses-list"
        onKeyDown={(e) => {
          if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
          e.preventDefault();
          const rows = [...(list.current?.querySelectorAll<HTMLElement>(".uses-row") ?? [])];
          const now = rows.indexOf(document.activeElement as HTMLElement);
          rows[Math.max(0, Math.min(rows.length - 1, now + (e.key === "ArrowDown" ? 1 : -1)))]?.focus();
        }}
      >
        {files.map((f) => (
          <div key={f.file} className="uses-file">
            <h4>
              <span>{tail(f.file)}</span> <span className="uses-folder">{folder(f.file)}</span>
            </h4>
            {f.lines.map((u) => {
              const lead = u.text.length - u.text.trimStart().length;
              const from = Math.max(lead, u.start);
              return (
                <button
                  key={`${u.line}:${u.start}`}
                  type="button"
                  className={cn("uses-row", f.file === file && u.line === line && "is-here")}
                  onClick={() => onGo({ file: f.file, line: u.line })}
                >
                  <span className="uses-n">{u.line}</span>
                  <code>
                    {u.text.slice(lead, from)}
                    <mark>{u.text.slice(from, u.end)}</mark>
                    {u.text.slice(u.end)}
                  </code>
                  {u.definition && <span className="uses-tag">defined here</span>}
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </section>
  );
}
