import { ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { cn } from "@/lib/utils";

export interface Changed {
  path: string;
  added: number;
  deleted: number;
  /** As a commit the agent pulled in left it: someone else's work. */
  pulled?: boolean;
}

/** What the agent brought in instead of writing. */
export interface Pulled {
  commits: string[];
  files: number;
}

/** A few files stand by themselves; more of them under their folders. */
const FLAT = 6;

const splitPath = (path: string) => {
  const at = path.lastIndexOf("/");
  return { name: path.slice(at + 1), folder: at < 0 ? "" : path.slice(0, at) };
};

/** The row says about how much; hovering it says exactly. */
const short = (n: number) => (n < 1000 ? String(n) : `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`);

/** A name too long for the row loses its middle: how it starts tells files
 *  apart, how it ends tells what they are. */
function Name({ name }: { name: string }) {
  const dot = name.lastIndexOf(".");
  const end = Math.max(name.length - (dot > 0 ? Math.min(name.length - dot, 6) + 4 : 6), Math.ceil(name.length / 2));
  return (
    <span className="tv-name">
      <span>{name.slice(0, end)}</span>
      <span>{name.slice(end)}</span>
    </span>
  );
}

/** A file in a row of its own: its name, and its folder while there is room. */
export function FileLabel({ path }: { path: string }) {
  const { name, folder } = splitPath(path);
  return (
    <>
      <Name name={name} />
      {folder && (
        <span className="tv-dir">
          <span>{folder}</span>
        </span>
      )}
    </>
  );
}

interface Rows {
  files: Changed[];
  shown?: string | null;
  open?: string[];
  onPick: (path: string) => void;
}

function FileRow({ file, inside, shown, open, onPick }: Omit<Rows, "files"> & { file: Changed; inside?: boolean }) {
  return (
    <li>
      <button
        type="button"
        className={cn("tv-file", inside && "is-inside", shown === file.path && "is-on")}
        aria-pressed={shown === file.path}
        data-open={open?.includes(file.path) || undefined}
        onClick={() => onPick(file.path)}
        title={`${file.path}: ${file.added} added, ${file.deleted} removed`}
      >
        {inside ? <Name name={splitPath(file.path).name} /> : <FileLabel path={file.path} />}
        <span className="tv-count">
          {/* A side nothing happened on is not worth its room. */}
          {(file.added > 0 || !file.deleted) && <span className="is-add">+{short(file.added)}</span>}
          {file.deleted > 0 && <span className="is-del">−{short(file.deleted)}</span>}
        </span>
      </button>
    </li>
  );
}

/** Changed files: a few by name, more under the folder they are in. A folder is
 *  one row however deep it lies, so no name is pushed to the right. */
export function FileRows({ files, ...rest }: Rows) {
  const [shut, setShut] = useState<Set<string>>(() => new Set());
  const folders = useMemo(() => {
    const by = new Map<string, Changed[]>();
    for (const file of files) {
      const { folder } = splitPath(file.path);
      by.set(folder, [...(by.get(folder) ?? []), file]);
    }
    // Files of the top folder come last, as in the file tree.
    return [...by].sort(([a], [b]) => Number(!a) - Number(!b) || a.localeCompare(b));
  }, [files]);
  if (files.length <= FLAT)
    return (
      <ul>
        {files.map((f) => (
          <FileRow key={f.path} file={f} {...rest} />
        ))}
      </ul>
    );
  return (
    <ul>
      {folders.map(([folder, inIt]) => {
        const rows = inIt.map((f) => <FileRow key={f.path} file={f} inside={!!folder} {...rest} />);
        if (!folder) return rows;
        const open = !shut.has(folder);
        return (
          <li key={folder} className="tv-in">
            <button
              type="button"
              className="tv-file tv-folder"
              aria-expanded={open}
              title={folder}
              onClick={() =>
                setShut((was) => {
                  const next = new Set(was);
                  if (!next.delete(folder)) next.add(folder);
                  return next;
                })
              }
            >
              <ChevronRight aria-hidden="true" />
              <span className="tv-path">
                <bdi>{folder}</bdi>
              </span>
            </button>
            {open && <ul>{rows}</ul>}
          </li>
        );
      })}
    </ul>
  );
}

const count = (n: number, word: string) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;
export const pulledWords = (p: Pulled) => `${count(p.commits.length, "commit")}, ${count(p.files, "file")}`;

/** What came with commits the agent pulled in, folded: it is not its work,
 *  but merging the change brings it along. */
export function PulledFiles({ files, pulled, ...rest }: Rows & { pulled: Pulled }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="tv-files tv-pulled">
      <h3>Pulled in</h3>
      <button
        type="button"
        className="tv-file tv-folder"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        title="Commits other people made. They come along when you merge."
      >
        <ChevronRight aria-hidden="true" />
        <span>{pulledWords(pulled)}</span>
      </button>
      {open && <FileRows files={files} {...rest} />}
    </section>
  );
}
