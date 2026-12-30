import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { message } from "@/lib/backend";
import { taskTitle, taskWords } from "@/lib/model";
import { repoPath, useStore } from "@/lib/store";

/** Give a task a name of its own, or, left empty, its first words again. */
export function RenameTask({ repo, task: id, onClose }: { repo: string; task: string; onClose: () => void }) {
  const { data, call, refreshNotes } = useStore();
  const d = data[repo];
  const annotations = d?.notes?.annotations ?? [];
  const task = d?.notes?.tasks.find((t) => t.id === id);
  const path = repoPath(d, `/tasks/${id}`);
  const [was] = useState(() => (task ? taskTitle(task, annotations) : ""));
  const [text, setText] = useState(was);
  const [saving, setSaving] = useState(false);
  const save = async () => {
    if (saving) return;
    if (text.trim() === was.trim()) return onClose();
    if (!path) return;
    setSaving(true);
    try {
      await call(repo, "PATCH", path, { title: text });
      await refreshNotes(repo);
      onClose();
    } catch (e) {
      toast.error(message(e));
      setSaving(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="add-dialog tag-dialog">
        <DialogHeader>
          <DialogTitle>Rename task</DialogTitle>
          <DialogDescription>Leave it empty to go back to the words it began with.</DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <Input
            autoFocus
            // It opens selected: keep the words readable on the app's selection tint.
            className="selection:text-foreground"
            value={text}
            maxLength={200}
            placeholder={task ? taskWords(task, annotations) : ""}
            onFocus={(e) => e.target.select()}
            onChange={(e) => setText(e.target.value)}
            aria-label="Name"
          />
          <DialogFooter className="tag-foot">
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving || !path}>
              Rename
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
