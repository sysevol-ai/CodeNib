import { LoaderCircle, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { RepoView } from "@/lib/backend";
import { useStore } from "@/lib/store";
import { NibMark } from "./NibMark";
import { OpenProject } from "./OpenProject";

/** Nothing open yet: the line that opens a project is the page. */
export function Welcome() {
  const { adding } = useStore();
  return (
    <div className="welcome">
      <h1>
        <NibMark size={22} />
        Open a project
      </h1>
      {/* While the same line is open over this page, it stands there alone. */}
      {!adding && <OpenProject />}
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
        <p className="lead">{repo.error || "CodeNib stopped before the project was ready."}</p>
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
        <LoaderCircle className="status-spin" />
        <span>Opening {repo.name}</span>
      </p>
    </div>
  );
}
