import { LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { backend, message } from "@/lib/backend";
import { repoPath, useStore } from "@/lib/store";

interface Words {
  title: string;
  body: string;
  /** The pull request the change has already; its words are GitHub's now. */
  opened: string;
  /** Where it is opened, `owner/repo` and the branch; older hosts say neither. */
  on?: string;
  into?: string;
}

/** The words written for a change that had none. */
interface Draft {
  title: string;
  body: string;
  by: "agent" | "template";
  error: string;
}

/** What a pull request will say, to read and change before anything is pushed.
 *  A change without a description gets one written while the window is open;
 *  what the person typed meanwhile is never replaced unasked. */
export function PullRequest({
  repo,
  task,
  onClose,
  onPushed,
}: {
  repo: string;
  task: string;
  onClose: () => void;
  onPushed: () => void;
}) {
  const { data, call } = useStore();
  const base = repoPath(data[repo], `/tasks/${task}`);
  const [was, setWas] = useState<Words | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const [pushing, setPushing] = useState(false);
  const [writing, setWriting] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [failed, setFailed] = useState("");
  // What the fields hold as the words come, long after this was drawn.
  const typed = useRef({ title: "", body: "" });
  typed.current = { title, body };
  useEffect(() => {
    if (!base) return;
    let gone = false;
    const write = async (words: Words) => {
      setWriting(true);
      try {
        const got = await call<Draft>(repo, "POST", `${base}/pull-request/draft`);
        if (gone) return;
        if (got.by === "template") setFailed(got.error);
        const now = typed.current;
        const title = now.title === words.title ? got.title : now.title;
        if (now.body) {
          // An empty template is no use to someone who has begun to write.
          if (got.by === "agent") setDraft(got);
        } else {
          setWas({ ...words, title: got.title, body: got.body });
          setTitle(title);
          setBody(got.body);
        }
      } catch (e) {
        if (!gone) setFailed(message(e));
      } finally {
        if (!gone) setWriting(false);
      }
    };
    call<Words>(repo, "GET", `${base}/pull-request`).then(
      (words) => {
        if (gone) return;
        setWas(words);
        setTitle(words.title);
        setBody(words.body);
        if (!words.opened && !words.body) void write(words);
      },
      (e) => !gone && setError(message(e)),
    );
    return () => {
      gone = true;
    };
  }, [base, call, repo]);
  const changed = !!was && (title !== was.title || body !== was.body);
  const opened = was?.opened;
  const where = was?.on ? `${was.on}${was.into ? `, into ${was.into}` : ""}. ` : "";
  const take = () => {
    if (!draft || !was) return;
    if (title === was.title) setTitle(draft.title);
    setBody(draft.body);
    setWas({ ...was, title: draft.title, body: draft.body });
    setDraft(null);
  };
  const push = async () => {
    if (pushing || !was || !base || !title.trim()) return;
    setPushing(true);
    try {
      const words = opened ? {} : { title, body };
      const r = await call<{ pull_request?: string }>(repo, "POST", `${base}/accept`, { mode: "pull_request", ...words });
      if (r?.pull_request) void backend.openExternal(r.pull_request);
      // GitHub gives the number as it opens one; a compare page has none.
      const number = r?.pull_request?.match(/\/pull\/(\d+)/)?.[1];
      toast(!number ? "Pushed the branch" : opened ? `Pushed to #${number}` : `Opened #${number}`);
      onClose();
      onPushed();
    } catch (e) {
      // It stays open, with what they wrote.
      toast.error(message(e));
      setPushing(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && !pushing && onClose()}>
      <DialogContent
        className="add-dialog"
        // A click beside it does not throw away what they wrote.
        onInteractOutside={(e) => changed && e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{opened ? "Update the pull request" : "Open a pull request"}</DialogTitle>
          <DialogDescription>
            {error ||
              (opened
                ? `This pushes the change to #${opened.split("/").pop()}. Its title and description stay as they are on GitHub.`
                : `${where}Nothing is pushed until you confirm.`)}
          </DialogDescription>
        </DialogHeader>
        <form
          className="grid min-w-0 gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void push();
          }}
        >
          {!opened && !error && (
            <>
              <label className="add-field">
                <span className="add-label">Title</span>
                <Input value={title} maxLength={256} disabled={!was || pushing} onChange={(e) => setTitle(e.target.value)} />
              </label>
              <div className="add-field">
                <div className="flex min-h-6 items-center justify-between gap-3">
                  <label className="add-label" htmlFor="pull-body">
                    Description
                  </label>
                  {writing && body && (
                    <span className="pull-writing">
                      <LoaderCircle className="animate-spin" /> Writing one
                    </span>
                  )}
                  {draft && (
                    <span className="pull-writing">
                      A description is ready
                      <Button type="button" size="sm" variant="outline" disabled={pushing} onClick={take}>
                        Use it
                      </Button>
                    </span>
                  )}
                </div>
                <div className="relative grid">
                  <Textarea
                    id="pull-body"
                    className="max-h-[45vh] min-h-40"
                    value={body}
                    maxLength={65536}
                    disabled={!was || pushing}
                    onChange={(e) => setBody(e.target.value)}
                  />
                  {writing && !body && (
                    <span className="pull-writing is-inside" role="status">
                      <LoaderCircle className="animate-spin" /> Writing a description…
                    </span>
                  )}
                </div>
                {failed && !writing && <span className="pull-failed">No description could be written: {failed}</span>}
              </div>
            </>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={pushing} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={pushing || !was || !title.trim()}>
              {pushing ? "Pushing…" : opened ? "Push" : "Push and open"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
