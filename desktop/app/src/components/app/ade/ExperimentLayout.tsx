import type { ReactNode } from "react";

type OverviewProps = {
  toolbar: ReactNode;
  question: ReactNode;
  controls?: ReactNode;
  answer: ReactNode;
  reason?: ReactNode;
  selection?: ReactNode;
  rail?: ReactNode;
  children: ReactNode;
};

/** The experiment supplies all claims and evidence. Layout owns reading order. */
export function ExperimentLayout({ toolbar, controls, question, answer, reason, selection, rail, children }: OverviewProps) {
  return (
    <div className="ade-overview" data-rail={!!rail}>
      <header className="ade-toolbar">{toolbar}</header>
      <div className="ade-body">
      {rail && (
        <nav className="ade-rail" aria-label="Versions">
          {rail}
        </nav>
      )}
      <div className="ade-page">
        <div className="ade-summary">
          <div>
            <div className="ade-question">{question}</div>
            <h1>{answer}</h1>
            {reason && <p>{reason}</p>}
          </div>
          {selection && (
            <div className="ade-pick" aria-live="polite" aria-atomic="true">
              {selection}
            </div>
          )}
        </div>
        {controls}
        {children}
      </div>
      </div>
    </div>
  );
}

export function ExperimentFigure({ title, subtitle, children }: { title: ReactNode; subtitle?: ReactNode; children: ReactNode }) {
  return (
    <figure className="ade-comparison">
      <figcaption>
        <h2>{title}</h2>
        {subtitle && <span>{subtitle}</span>}
      </figcaption>
      {children}
    </figure>
  );
}
