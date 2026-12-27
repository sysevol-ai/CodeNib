import { ChevronRight, CornerDownRight, FileText } from "lucide-react";
import { useState } from "react";
import { highlightLines, languageFor } from "@/lib/highlight";
import { Coloured } from "./CodeLines";

/** Code a change left as it was that uses what the change edits. */
export interface Reached {
  path: string;
  line: number;
  in: string;
  uses: string[];
  /** The line itself; an older service has none to give. */
  text?: string;
}

/** A document the change may have left behind. `says`: what it still shows
 *  that no longer holds, and `why`; without it, it only links to code that
 *  changed. */
export interface StaleDoc {
  path: string;
  line?: number;
  says?: string;
  why?: string;
  sections?: string[];
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Rows shown before the rest are asked for. */
const FEW = 3;

/** What a change means for the code and documents it did not touch, at the end
 *  of the conversation that made it: each is a click away, and the documents
 *  can be put right in the same change. */
export function Impact({
  places,
  docs,
  onOpen,
  onUpdateDocs,
}: {
  places: Reached[];
  docs: StaleDoc[];
  onOpen: (path: string, line?: number) => void;
  onUpdateDocs?: () => void;
}) {
  const [all, setAll] = useState(false);
  if (!places.length && !docs.length) return null;
  const names = [...new Set(places.flatMap((p) => p.uses))];
  const shown = all ? places : places.slice(0, FEW);
  const said = [
    places.length ? `${plural(places.length, "place uses", "places use")} ${names.length === 1 ? names[0] : "what it changed"}` : "",
    docs.length
      ? docs.every((d) => d.says)
        ? `${plural(docs.length, "doc is", "docs are")} out of date`
        : `${plural(docs.length, "doc", "docs")} may be out of date`
      : "",
  ].filter(Boolean);
  return (
    <section className="tp-impact" aria-label="What this change reaches">
      <h3>{said.join(" · ")}</h3>
      <ul>
        {shown.map((p) => {
          const at = `${p.path}:${p.line}`;
          const html = p.text ? highlightLines(p.text, languageFor(p.path))[0] : "";
          return (
            <li key={at}>
              <button
                type="button"
                className="tp-impact-row"
                onClick={() => onOpen(p.path, p.line)}
                title={`${at} uses ${p.uses.join(", ")}, which this change edits`}
              >
                <CornerDownRight aria-hidden="true" />
                {html ? (
                  <Coloured as="code" className="tp-impact-code" html={html} />
                ) : (
                  <code className="tp-impact-code">{p.in || p.path}</code>
                )}
                <span className="tp-impact-at mono">
                  {p.path.split("/").pop()}:{p.line}
                </span>
              </button>
            </li>
          );
        })}
        {places.length > shown.length && (
          <li>
            <button type="button" className="tp-impact-row is-more" onClick={() => setAll(true)}>
              <ChevronRight aria-hidden="true" />
              {places.length - shown.length} more
            </button>
          </li>
        )}
        {docs.map((d) => (
          <li key={d.path}>
            <button type="button" className="tp-impact-row" onClick={() => onOpen(d.path, d.line)} title={d.path}>
              <FileText aria-hidden="true" />
              <span className="tp-impact-doc">
                <span className="mono">{d.path}</span>{" "}
                {d.why ? (
                  d.why
                ) : d.says ? (
                  <>
                    still says <code>{d.says}</code>, which is gone
                  </>
                ) : d.sections?.length ? (
                  `describes this code in “${d.sections[0]}”`
                ) : (
                  "links to this code"
                )}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {docs.length > 0 && onUpdateDocs && (
        <button
          type="button"
          className="tp-checks-again"
          onClick={onUpdateDocs}
          title="The agent edits these docs to match the change, in the same worktree; you review them with the rest"
        >
          Update {docs.length === 1 ? "the doc" : "the docs"}
        </button>
      )}
    </section>
  );
}
