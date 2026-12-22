import { LoaderCircle, Plus, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import type { RepoView } from "@/lib/backend";
import { useStore } from "@/lib/store";
import { NibMark } from "./NibMark";

/** No repository yet: one thing to do. */
export function Welcome() {
  const { openAdd, repos, github } = useStore();
  return (
    <div className="welcome">
      <NibMark size={28} />
      <h1>{repos.length ? "Open a repository" : "Add a repository"}</h1>
      <p className="lead">
        Read its docs and code, ask about them and change them with your own Claude Code or Codex. Notes and tasks stay in the
        repository, on this Mac.
      </p>
      <div className="welcome-actions">
        <Button onClick={() => openAdd()}>
          <Plus />
          Add a repository…
          <Kbd>⌘O</Kbd>
        </Button>
      </div>
      {github?.signed_in && <p className="add-sub">Signed in to GitHub as {github.login}.</p>}
    </div>
  );
}

/** A repository whose service is starting, or failed to. */
export function Opening({ repo }: { repo: RepoView }) {
  const { lines, restart } = useStore();
  const shown = (lines[repo.path] ?? []).slice(-10);
  if (repo.status === "failed") {
    return (
      <div className="opening">
        <h1>{repo.name} did not open</h1>
        <p className="lead">{repo.error || "CodeNib stopped before the repository was ready."}</p>
        {shown.length > 0 && (
          <details className="opening-log">
            <summary>What it said last</summary>
            <ol className="opening-lines">
              {shown.map((line, i) => (
                <li key={i}>{line}</li>
              ))}
            </ol>
          </details>
        )}
        <Button onClick={() => void restart(repo.path)}>
          <RotateCw />
          Try again
        </Button>
      </div>
    );
  }
  return (
    <div className="opening late-in" aria-live="polite">
      <p className="opening-quiet">
        <LoaderCircle className="status-spin" /> Opening {repo.name}
      </p>
    </div>
  );
}
