import { useEffect, useState } from "react";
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
}

/** What a pull request will say, to read and change before anything is pushed. */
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
  useEffect(() => {
    if (!base) return;
    let gone = false;
    call<Words>(repo, "GET", `${base}/pull-request`).then(
      (words) => {
        if (gone) return;
        setWas(words);
        setTitle(words.title);
        setBody(words.body);
      },
      (e) => !gone && setError(message(e)),
    );
    return () => {
      gone = true;
    };
  }, [base, call, repo]);
  const changed = !!was && (title !== was.title || body !== was.body);
  const opened = was?.opened;
  const push = async () => {
    if (pushing || !was || !base || !title.trim()) return;
    setPushing(true);
    try {
      const words = opened ? {} : { title, body };
      const r = await call<{ pull_request?: string }>(repo, "POST", `${base}/accept`, { mode: "pull_request", ...words });
      if (r?.pull_request) void backend.openExternal(r.pull_request);
      toast("Pushed the branch");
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
                : "Nothing is pushed until you confirm.")}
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
              <label className="add-field">
                <span className="add-label">Description</span>
                <Textarea
                  className="max-h-[45vh] min-h-40"
                  value={body}
                  maxLength={65536}
                  disabled={!was || pushing}
                  placeholder={was ? "Its agent wrote none" : ""}
                  onChange={(e) => setBody(e.target.value)}
                />
              </label>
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
