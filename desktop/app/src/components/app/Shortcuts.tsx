import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Kbd } from "@/components/ui/kbd";
import { useStore } from "@/lib/store";

/** The app's keyboard shortcuts, as the ⌘/ sheet and the palette show them. */
export const SHORTCUTS: { group: string; items: { keys: string[]; what: string }[] }[] = [
  {
    group: "Anywhere",
    items: [
      { keys: ["⌘", "K"], what: "Search tasks, pages, files and commands" },
      { keys: ["⌘", "T"], what: "Go to a task" },
      { keys: ["⌘", "P"], what: "Go to a file" },
      { keys: ["⌘", "J"], what: "Go to a symbol in the file shown" },
      { keys: ["⌘", "L"], what: "Write to the agent (Esc goes back to reading); beside a file, again hides the task" },
      { keys: ["⌘", "N"], what: "New thread" },
      { keys: ["⌘", "["], what: "Back" },
      { keys: ["⌘", "]"], what: "Forward" },
      { keys: ["⌘", "I"], what: "Board" },
      { keys: ["⇧", "⌘", "]"], what: "Next task (⇧⌘[ previous); also ⌥⌘↓ and ⌥⌘↑" },
      { keys: ["⌘", "\\"], what: "Show or hide the sidebar" },
      { keys: ["⌥", "⌘", "\\"], what: "Show or hide the task beside a file" },
      { keys: ["⌥", "⌘", "B"], what: "Show or hide the docs and files" },
      { keys: ["⌘", "/"], what: "Keyboard shortcuts" },
      { keys: ["⌘", "O"], what: "Open a project" },
      { keys: ["⌘", ","], what: "Accounts" },
      { keys: ["⌘", "="], what: "Larger text (⌘- smaller, ⌘0 actual size)" },
    ],
  },
  {
    group: "Reading code",
    items: [
      { keys: ["⌘", "Click"], what: "Go to a name's definition; on the definition, its uses" },
      { keys: ["Hover"], what: "What a name is, and where it is used" },
      { keys: ["⌘", "F"], what: "Find in the file or page shown (⌥⌘F replaces, in a file)" },
      { keys: ["⌘", "Y"], what: "Why the selected lines are there: who asked for them, what uses them, which docs describe them" },
      { keys: ["⇧", "⌘", "B"], what: "Show or hide who last changed each line" },
      { keys: ["⌘", ";"], what: "Show or hide line numbers" },
      { keys: ["⌥", "Z"], what: "Wrap long lines, or not" },
    ],
  },
  {
    group: "In the sidebar",
    items: [
      { keys: ["↑", "↓"], what: "Move between rows" },
      { keys: ["→", "←"], what: "Open or close a folder" },
      { keys: ["⌥", "↑"], what: "Put a project higher in the list (⌥↓ lower)" },
      { keys: ["a–z"], what: "Jump to the next row starting with what you type" },
    ],
  },
  {
    group: "In a task",
    items: [
      { keys: ["↩"], what: "Send (⇧↩ starts a line); it waits while the agent works" },
      { keys: ["⌥", "⌘", "↩"], what: "Stop the agent and send it now" },
      { keys: ["@"], what: "Name a file; / runs one of the agent's commands" },
      { keys: ["⇧", "⌘", "↑"], what: "Go to your message before (⇧⌘↓ after)" },
      { keys: ["←", "→"], what: "Choose an answer when the agent asks for your OK (↩ gives it, Esc says no)" },
      { keys: ["Esc"], what: "Close the file, or stop the agent" },
      { keys: ["⌃", "Tab"], what: "Next file beside the task (⌃⇧Tab previous)" },
    ],
  },
  {
    group: "Reviewing a change",
    items: [
      { keys: ["⇧", "⌘", "R"], what: "Review the task's change, or go back to the task" },
      { keys: ["A"], what: "Apply the next hunk" },
      { keys: ["X"], what: "Discard the next hunk" },
    ],
  },
];

export function ShortcutsDialog() {
  const { shortcutsOpen, setShortcutsOpen } = useStore();
  return (
    <Dialog open={shortcutsOpen} onOpenChange={setShortcutsOpen}>
      <DialogContent
        className="shortcuts"
        // To be read: the arrows scroll it, and no key of it is lit.
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          (e.currentTarget as HTMLElement).focus();
        }}
      >
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>Everything here also works from ⌘K.</DialogDescription>
        </DialogHeader>
        <dl className="shortcuts-list">
          {SHORTCUTS.map((g) => (
            <div key={g.group} style={{ display: "contents" }}>
              <div className="shortcuts-group">{g.group}</div>
              {g.items.map((s) => (
                <div key={s.what} style={{ display: "contents" }}>
                  <dt>{s.what}</dt>
                  <dd>
                    {s.keys.map((k) => (
                      <Kbd key={k}>{k}</Kbd>
                    ))}
                  </dd>
                </div>
              ))}
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}
