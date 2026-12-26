import { ExternalLink, RotateCw } from "lucide-react";
import { Component, useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { invoke } from "@/lib/backend";
import { aboutApp, environment, errorText, openReport, reportAddress, useReport, withoutHome, type About } from "@/lib/report";

/** What a report holds, word for word, and the way to GitHub with it. */
function ReportBody({ error, children }: { error: string; children?: ReactNode }) {
  const [app, setApp] = useState<About | null>(null);
  useEffect(() => {
    void aboutApp().then(setApp, () => undefined);
  }, []);
  return (
    <>
      <pre className="report-text">
        {environment(app)}
        {error && `\n\n${error}`}
      </pre>
      <div className="report-acts">
        {children}
        <Button variant={children ? "outline" : "default"} onClick={() => void invoke("open_external", { url: reportAddress(app, error) })}>
          <ExternalLink />
          Continue on GitHub
        </Button>
      </div>
    </>
  );
}

export function ReportDialog() {
  const error = useReport();
  // An error that took the app process down is told at the next start.
  useEffect(() => {
    void aboutApp().then(
      (app) => {
        const last = app.last_error;
        if (last) toast("CodeNib ran into an error last time", { duration: 20_000, action: { label: "Report…", onClick: () => openReport(withoutHome(last)) } });
      },
      () => undefined,
    );
  }, []);
  return (
    <Dialog open={error !== null} onOpenChange={(open) => !open && openReport(null)}>
      <DialogContent className="report-dialog">
        <DialogHeader>
          <DialogTitle>Report a problem</DialogTitle>
          <DialogDescription>Continuing fills this text into a form on GitHub, where you say what happened. It becomes public when you submit it there.</DialogDescription>
        </DialogHeader>
        <ReportBody error={error ?? ""} />
      </DialogContent>
    </Dialog>
  );
}

/** Keeps an error in one part of the window from emptying all of it. Going
 *  elsewhere (a new `at`) or trying again draws the part anew. */
export class Guard extends Component<{ at: string; children: ReactNode }, { error: unknown; at: string }> {
  state = { error: null as unknown, at: this.props.at };

  static getDerivedStateFromError(error: unknown) {
    return { error: error ?? new Error("unknown") };
  }

  static getDerivedStateFromProps(props: { at: string }, state: { at: string }) {
    return props.at === state.at ? null : { at: props.at, error: null };
  }

  render() {
    if (this.state.error === null) return this.props.children;
    return (
      <div className="opening report-page" role="alert">
        <h1>This part of CodeNib stopped</h1>
        <p className="lead">An error kept it from being shown. Your code and conversations are not affected.</p>
        <ReportBody error={errorText(this.state.error)}>
          <Button onClick={() => this.setState({ error: null })}>
            <RotateCw />
            Try again
          </Button>
        </ReportBody>
      </div>
    );
  }
}
