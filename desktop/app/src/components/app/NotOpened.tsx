import { Button } from "@/components/ui/button";

/** A page that did not open: which one, why, and a key to try it again. It
 *  stands on the page's own edge and says it the same way wherever it is. */
export function NotOpened({ what, why, onAgain }: { what: string; why: string; onAgain: () => void }) {
  return (
    <div className="empty-state">
      <h2>{what} did not open</h2>
      <p>{why}</p>
      <Button size="sm" variant="outline" onClick={onAgain}>
        Try again
      </Button>
    </div>
  );
}
