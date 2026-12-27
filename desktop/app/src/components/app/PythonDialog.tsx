import { Check } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { message } from "@/lib/backend";
import { closePython, pythonChosen, useChoosing, type Environment } from "@/lib/environment";
import { repoPath, useStore } from "@/lib/store";

/** The Python a project's commands and tests run on, for whoever wants
 *  another than the one CodeNib finds. */
export function PythonDialog() {
  const { repos, data, call } = useStore();
  const { repo } = useChoosing();
  const path = repo ? repoPath(data[repo], "/environment") : null;
  const [env, setEnv] = useState<Environment | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setEnv(null);
    setError("");
    if (!repo || !path) return;
    let live = true;
    call<Environment>(repo, "GET", path)
      .then((e) => live && setEnv(e))
      .catch((e) => live && setError(message(e)));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repo, path]);
  const choose = (python: string) => {
    if (!repo || !path) return;
    call(repo, "POST", path, { python })
      .then(pythonChosen)
      .catch((e) => toast.error(message(e)));
  };
  const own = env?.pythons.some((p) => /^\.?venv$/.test(p.name));
  const row = (id: string, name: string, detail: string) => (
    <button key={id} type="button" className="py-row" autoFocus={env?.chosen === id} aria-pressed={env?.chosen === id} onClick={() => choose(id)}>
      <Check className="wb-check" data-on={env?.chosen === id ? "yes" : "no"} />
      <span className="py-name">{name}</span>
      {detail && <span className="wb-detail">{detail}</span>}
    </button>
  );
  return (
    <Dialog open={!!repo} onOpenChange={(open) => !open && closePython()}>
      <DialogContent className="add-dialog py-dialog">
        <DialogHeader>
          <DialogTitle>Python for commands and tests</DialogTitle>
          <DialogDescription>In {repos.find((r) => r.path === repo)?.name.split("/").pop() ?? "this project"}. A new choice counts from the next run.</DialogDescription>
        </DialogHeader>
        {env ? (
          <div className="py-list">
            {row("", "Automatic", own ? "the project's own" : "")}
            {env.pythons.map((p) => row(p.id, p.name, p.version))}
          </div>
        ) : (
          <p className="wb-note" role="status">
            {error || "Looking…"}
          </p>
        )}
        {env?.proxy && <p className="wb-note">Proxy from {env.proxy}</p>}
      </DialogContent>
    </Dialog>
  );
}
