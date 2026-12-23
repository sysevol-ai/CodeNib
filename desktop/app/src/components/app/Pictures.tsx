import { ImageOff, LoaderCircle, X } from "lucide-react";
import { createContext, useContext, useEffect, useState, type ClipboardEvent, type DragEvent } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { message } from "@/lib/backend";
import { joinPictures, keepPicture, splitPictures } from "@/lib/pictures";
import { repoPath, useStore } from "@/lib/store";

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

/** The pictures of a message the person sent. */
export function SentPictures({ paths }: { paths: string[] }) {
  const place = useContext(TalkPlace);
  if (!place || !paths.length) return null;
  return (
    <span className="pics">
      {paths.map((p) => (
        <Picture key={p} repo={place.repo} name={nameOf(p)} />
      ))}
    </span>
  );
}

const isFiles = (types: readonly string[]) => types.includes("Files");

/** Pictures in a box the person writes in: they are part of its text, kept
 *  out of the words shown, and stand in a row above them. */
export function usePastedPictures({ repo, text, setText }: { repo: string; text: string; setText: (text: string | ((was: string) => string)) => void }) {
  const { data, call } = useStore();
  const [coming, setComing] = useState(0);
  const { words, paths } = splitPictures(text);
  const add = async (files: File[]) => {
    setComing((n) => n + files.length);
    for (const file of files) {
      try {
        const path = await keepPicture(call, data[repo], repo, file);
        setText((was) => {
          const now = splitPictures(was);
          return now.paths.includes(path) ? was : joinPictures(now.words, [...now.paths, path]);
        });
      } catch (e) {
        toast.error(message(e));
      } finally {
        setComing((n) => n - 1);
      }
    }
  };
  const pictures = (list: FileList | undefined) => [...(list ?? [])].filter((f) => f.type.startsWith("image/"));
  return {
    words,
    busy: coming > 0,
    setWords: (next: string) => setText(joinPictures(next, paths)),
    onPaste: (e: ClipboardEvent) => {
      const files = pictures(e.clipboardData?.files);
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
      const files = pictures(e.dataTransfer.files);
      if (files.length) void add(files);
      else toast.info("Only pictures can be dropped here; type @ to point at a file");
    },
    row: (paths.length > 0 || coming > 0) && (
      <div className="pics is-draft">
        {paths.map((p) => (
          <Picture key={p} repo={repo} name={nameOf(p)} onDrop={() => setText(joinPictures(words, paths.filter((x) => x !== p)))} />
        ))}
        {coming > 0 && (
          <span className="pic is-coming" role="status" aria-label="Adding the picture">
            <LoaderCircle className="spin" />
          </span>
        )}
      </div>
    ),
  };
}
