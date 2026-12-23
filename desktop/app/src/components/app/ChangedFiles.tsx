import { ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { buildTree, lone, type Folder } from "@/lib/tree";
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

/** A few files read best by their whole paths; more of them as folders. */
const FLAT = 6;

interface Rows {
  files: Changed[];
  shown?: string | null;
  open?: string[];
  onPick: (path: string) => void;
}

function FileRow({ file, name, depth, shown, open, onPick }: Omit<Rows, "files"> & { file: Changed; name: string; depth: number }) {
  return (
    <li>
      <button
        type="button"
        className={cn("tv-file", shown === file.path && "is-on")}
        style={depth ? { paddingLeft: 6 + depth * 12 } : undefined}
        aria-pressed={shown === file.path}
        data-open={open?.includes(file.path) || undefined}
        onClick={() => onPick(file.path)}
        title={`What changed in ${file.path}`}
      >
        <span className="mono tv-path">{name}</span>
        <span className="tv-count">
          <span className="is-add">+{file.added}</span> <span className="is-del">−{file.deleted}</span>
        </span>
      </button>
    </li>
  );
}

function FolderRows({ folder, depth, by, ...rest }: Omit<Rows, "files"> & { folder: Folder; depth: number; by: Map<string, Changed> }) {
  const [shut, setShut] = useState<Set<string>>(() => new Set());
  return (
    <>
      {[...folder.folders.values()].map((child) => {
        const { name, folder: at } = lone(child);
        const open = !shut.has(at.path);
        return (
          <li key={at.path} className="tv-in">
            <button
              type="button"
              className="tv-file tv-folder"
              style={{ paddingLeft: 6 + depth * 12 }}
              aria-expanded={open}
              onClick={() =>
                setShut((was) => {
                  const next = new Set(was);
                  if (!next.delete(at.path)) next.add(at.path);
                  return next;
                })
              }
            >
              <ChevronRight aria-hidden="true" />
              <span className="mono tv-path">{name}</span>
            </button>
            {open && (
              <ul>
                <FolderRows folder={at} depth={depth + 1} by={by} {...rest} />
              </ul>
            )}
          </li>
        );
      })}
      {folder.files.map((f) => (
        // Under its folder's arrow, a file's name starts where the folder's does.
        <FileRow key={f.path} file={by.get(f.path)!} name={f.name} depth={depth + (depth ? 0.5 : 0)} {...rest} />
      ))}
    </>
  );
}

/** Changed files: a short list by path, a long one under its folders. */
export function FileRows({ files, ...rest }: Rows) {
  const tree = useMemo(() => buildTree(files.map(({ path }) => ({ path, cited_by: [] }))), [files]);
  const by = useMemo(() => new Map(files.map((f) => [f.path, f])), [files]);
  return (
    <ul>
      {files.length <= FLAT
        ? files.map((f) => <FileRow key={f.path} file={f} name={f.path} depth={0} {...rest} />)
        : <FolderRows folder={tree} depth={0} by={by} {...rest} />}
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
