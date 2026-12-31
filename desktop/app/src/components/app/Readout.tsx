import type { Reading } from "@/lib/runSums";

/** A row of readings: each a number in the mono font with what it is a number
 *  of beneath. Large at the head of a page, on one line in passing. */
export function Readout({ readings, size = "large", label }: { readings: Reading[]; size?: "large" | "rail"; label: string }) {
  if (!readings.length) return null;
  return (
    <dl className="readout" data-size={size} aria-label={label}>
      {readings.map((r) => (
        <div key={r.what} data-tone={r.tone}>
          <dd className="mono">
            {r.value}
            {r.unit && (
              // Nothing removed is no reading: the zero keeps its place and loses its red.
              <span className="readout-unit" data-zero={r.unit === "\u22120" ? "" : undefined}>
                {r.unit}
              </span>
            )}
          </dd>
          <dt>{r.what}</dt>
        </div>
      ))}
    </dl>
  );
}
