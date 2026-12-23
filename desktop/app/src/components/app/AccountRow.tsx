import { Check } from "lucide-react";
import { Children } from "react";

/** One line of Accounts: what it is and how it stands, its one action at the
 *  right edge, and anything longer below, under the name. */
export function Row({
  icon,
  name,
  state,
  ok,
  action,
  className,
  children,
}: {
  icon: React.ReactNode;
  name: string;
  state: string;
  ok: boolean | null;
  action?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}) {
  const more = Children.toArray(children);
  return (
    <section className={`acct-row ${className ?? ""}`} aria-label={name}>
      <div className="acct-head">
        <span className="acct-icon">{icon}</span>
        <div className="acct-title">
          <strong>{name}</strong>
          <span className="acct-state" data-ok={ok === null ? "unknown" : ok ? "yes" : "no"}>
            {ok && <Check />}
            <span>{state}</span>
          </span>
        </div>
        {action && <div className="acct-action">{action}</div>}
      </div>
      {more.length > 0 && <div className="acct-body">{more}</div>}
    </section>
  );
}
