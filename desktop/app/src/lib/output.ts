// What a command printed, read for its shape: rows of the same fields are a
// table, one object is a list of fields, anything else is text. The shape is
// only a way to read it; what was printed stays a click away.

export type Shaped =
  /** `numbers`: the columns that hold nothing but numbers, which end at one edge. */
  | { kind: "table"; columns: string[]; numbers: boolean[]; rows: string[][]; more: number }
  | { kind: "fields"; pairs: [string, string][] }
  | { kind: "text"; lines: string[] };

const ROWS = 200;
const COLUMNS = 8;

const plain = (v: unknown) => v === null || ["string", "number", "boolean"].includes(typeof v);
const cell = (v: unknown) => (v === null || v === undefined ? "" : typeof v === "string" ? v : JSON.stringify(v));

export function shapeOf(output: string): Shaped {
  // Empty lines at either end say nothing.
  const text = output.replace(/^(?:[ \t]*\n)+|\s+$/g, "");
  const lines = text ? text.split("\n") : [];
  const first = text.trimStart()[0];
  if (first !== "[" && first !== "{") return { kind: "text", lines };
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return { kind: "text", lines };
  }
  if (Array.isArray(value)) {
    const objects = value.filter((v): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v));
    if (value.length < 2 || objects.length !== value.length) return { kind: "text", lines };
    const columns = [...new Set(objects.flatMap((o) => Object.keys(o)))];
    if (!columns.length || columns.length > COLUMNS || !objects.every((o) => Object.values(o).every(plain))) return { kind: "text", lines };
    return {
      kind: "table",
      columns,
      numbers: columns.map((c) => objects.every((o) => o[c] == null || typeof o[c] === "number") && objects.some((o) => o[c] != null)),
      rows: objects.slice(0, ROWS).map((o) => columns.map((c) => cell(o[c]))),
      more: Math.max(0, objects.length - ROWS),
    };
  }
  if (value && typeof value === "object") {
    const pairs = Object.entries(value as Record<string, unknown>);
    if (pairs.length < 2 || pairs.length > 40 || !pairs.every(([, v]) => plain(v) || (Array.isArray(v) && v.every(plain) && v.length <= 12))) return { kind: "text", lines };
    return { kind: "fields", pairs: pairs.map(([k, v]) => [k, Array.isArray(v) ? v.map(cell).join(", ") : cell(v)]) };
  }
  return { kind: "text", lines };
}

/** Long text keeps its two ends: a command says what it is doing first and
 *  how it went last. */
export const ENDS = 12;
export const LONG = 40;

export function endsOf(lines: string[]): { head: string[]; tail: string[]; between: number } | null {
  if (lines.length <= LONG) return null;
  return { head: lines.slice(0, ENDS), tail: lines.slice(-ENDS), between: lines.length - 2 * ENDS };
}
