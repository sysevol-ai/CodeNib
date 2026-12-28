import { FileText, ImageOff, LoaderCircle, Paperclip, X } from "lucide-react";
import { createContext, useContext, useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { message } from "@/lib/backend";
import { isPicture, joinPictures, keepAdded, splitPictures } from "@/lib/pictures";
import { repoPath, useStore } from "@/lib/store";
import { IconButton } from "./IconButton";

/** Whose conversation is on screen: where its pictures are read from. */
export const TalkPlace = createContext<{ repo: string; task?: string; worktree?: string; at?: string } | null>(null);

/** Pictures read, as data URLs, kept for the session. */
const kept = new Map<string, Promise<string>>();

function usePicture(repo: string, name: string, task: string): string | null | "gone" {
  const { data, call } = useStore();
  const [url, setUrl] = useState<string | null | "gone">(null);
  const path = repoPath(data[repo], `/pictures/${name}${task ? `?task=${task}` : ""}`);
  useEffect(() => {
    if (!path) return;
    const key = `${repo}\0${task}\0${name}`;
    let made = kept.get(key);
    if (!made) {
      made = call<{ type: string; data: string }>(repo, "GET", path).then((r) => `data:${r.type};base64,${r.data}`);
      kept.set(key, made);
      made.catch(() => kept.delete(key));
    }
    let live = true;
    made.then((u) => live && setUrl(u)).catch(() => live && setUrl("gone"));
    return () => {
      live = false;
    };
  }, [call, repo, task, name, path]);
  return url;
}

/** One picture, small; a click shows it whole. */
export function Picture({ repo, name, task = "", label, onDrop }: { repo: string; name: string; task?: string; label?: string; onDrop?: () => void }) {
  const url = usePicture(repo, name, task);
  const [open, setOpen] = useState(false);
  const title = label || "Picture";
  return (
    <span className="pic">
      <button type="button" className="pic-open" title={label ? `${label} · show it whole` : "Show it whole"} aria-label={title} disabled={!url || url === "gone"} onClick={() => setOpen(true)}>
        {url === "gone" ? <ImageOff /> : url ? <img src={url} alt={title} /> : <LoaderCircle className="spin" />}
      </button>
      {onDrop && (
        <button type="button" className="pic-drop" aria-label="Remove the picture" title="Remove the picture" onClick={onDrop}>
          <X />
        </button>
      )}
      {url && url !== "gone" && (
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogContent className="pic-whole" aria-describedby={undefined}>
            <DialogTitle className="pic-title">{title}</DialogTitle>
            <img src={url} alt={title} />
          </DialogContent>
        </Dialog>
      )}
    </span>
  );
}

const nameOf = (path: string) => path.split("/").pop() ?? "";

/** Something added to a message: a picture as itself, another file by name. */
export function Added({ repo, path, onDrop }: { repo: string; path: string; onDrop?: () => void }) {
  if (isPicture(path)) return <Picture repo={repo} name={nameOf(path)} onDrop={onDrop} />;
  return (
    <span className="added-file" title={nameOf(path)}>
      <FileText aria-hidden="true" />
      <span>{nameOf(path)}</span>
      {onDrop && (
        <button type="button" aria-label="Remove the file" title="Remove the file" onClick={onDrop}>
          <X />
        </button>
      )}
    </span>
  );
}

/** What a message the person sent has with it. */
export function SentPictures({ paths }: { paths: string[] }) {
  const place = useContext(TalkPlace);
  if (!place || !paths.length) return null;
  return (
    <span className="pics">
      {paths.map((p) => (
        <Added key={p} repo={place.repo} path={p} />
      ))}
    </span>
  );
}


const isFiles = (types: readonly string[]) => types.includes("Files");

/** The boxes on screen that take files, the last one shown first: what is
 *  pasted or dropped outside any box goes to it. */
const takers: ((files: File[]) => void)[] = [];
const filesIn = (list: FileList | null | undefined) => [...(list ?? [])];
const writing = (target: EventTarget | null) =>
  target instanceof HTMLElement && (target.isContentEditable || target.matches("textarea, input"));

window.addEventListener("paste", (e) => {
  const files = filesIn(e.clipboardData?.files);
  if (e.defaultPrevented || !files.length || !takers.length || writing(e.target)) return;
  e.preventDefault();
  takers[takers.length - 1](files);
});
window.addEventListener("dragover", (e) => {
  if (e.defaultPrevented || !takers.length || !isFiles(e.dataTransfer?.types ?? [])) return;
  e.preventDefault();
});
window.addEventListener("drop", (e) => {
  if (e.defaultPrevented || !isFiles(e.dataTransfer?.types ?? [])) return;
  // Never let the window open the file in place of the app.
  e.preventDefault();
  const files = filesIn(e.dataTransfer?.files);
  if (files.length && takers.length) takers[takers.length - 1](files);
});

/** Pictures and files in a box the person writes in: they are part of its text, kept
 *  out of the words shown, and stand in a row above them. */
export function usePastedPictures({ repo, kept, thread, text, setText }: { repo: string; /** Those another project keeps: that one, by their path. */ kept?: Record<string, string>; thread?: string; text: string; setText: (text: string | ((was: string) => string)) => void }) {
  const { data, call } = useStore();
  const [coming, setComing] = useState(0);
  const { words, paths } = splitPictures(text);
  // Asked to send while a file is still on its way: it goes once it is here.
  const [held, setHeld] = useState<(() => void) | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const add = async (files: File[]) => {
    setComing((n) => n + files.length);
    for (const file of files) {
      try {
        const path = await keepAdded(call, data[repo], repo, file);
        setText((was) => {
          const now = splitPictures(was);
          return now.paths.includes(path) ? was : joinPictures(now.words, [...now.paths, path]);
        });
      } catch (e) {
        // Words about a picture that did not come stay in the box.
        setHeld(null);
        toast.error(message(e));
      } finally {
        setComing((n) => n - 1);
      }
    }
  };
  const adds = useRef(add);
  adds.current = add;
  useEffect(() => {
    const take = (files: File[]) => void adds.current(files);
    takers.push(take);
    return () => void takers.splice(takers.indexOf(take), 1);
  }, []);
  // Another thread's box holds another message: that one was not sent.
  useEffect(() => setHeld(null), [thread]);
  useEffect(() => {
    if (!held || coming > 0) return;
    setHeld(null);
    held();
  }, [held, coming]);
  return {
    words,
    busy: coming > 0,
    /** Sends now, or as soon as the pictures being added are here. */
    whenHere: (send: () => void) => (coming > 0 ? setHeld(() => send) : send()),
    button: (
      <>
        <IconButton label="Add files or pictures" className="pic-add" onClick={() => picker.current?.click()}>
          <Paperclip />
        </IconButton>
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          aria-label="Files to add"
          onChange={(e) => {
            void add(filesIn(e.target.files));
            e.target.value = "";
          }}
        />
      </>
    ),
    setWords: (next: string) => setText(joinPictures(next, paths)),
    onPaste: (e: ClipboardEvent) => {
      const files = filesIn(e.clipboardData?.files);
      if (!files.length) return;
      e.preventDefault();
      void add(files);
    },
    onDragOver: (e: DragEvent) => {
      if (!isFiles(e.dataTransfer.types)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    },
    onDrop: (e: DragEvent) => {
      if (!isFiles(e.dataTransfer.types)) return;
      e.preventDefault();
      void add(filesIn(e.dataTransfer.files));
    },
    row: (paths.length > 0 || coming > 0) && (
      <div className="pics is-draft">
        {paths.map((p) => (
          <Added key={p} repo={kept?.[p] ?? repo} path={p} onDrop={() => setText(joinPictures(words, paths.filter((x) => x !== p)))} />
        ))}
        {coming > 0 && (
          <span className="pic is-coming" role="status" aria-label="Adding the file">
            <LoaderCircle className="spin" />
          </span>
        )}
      </div>
    ),
  };
}
