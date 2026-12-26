// A document is a file with two faces: as it reads, and its source. Which one
// each shows is kept while the app is open, and what a tool pressed over the
// page asked of its lines waits here until the editor is there.

const inSource = new Set<string>();
const keyOf = (place: string, file: string) => `${place}\n${file}`;

export const showsSource = (place: string, file: string) => inSource.has(keyOf(place, file));

export function showSource(place: string, file: string, on: boolean) {
  if (on) inSource.add(keyOf(place, file));
  else inSource.delete(keyOf(place, file));
}

export type LineTool = "comment" | "history";
let wanted: LineTool | undefined;

export function wantTool(tool: LineTool) {
  wanted = tool;
}

export function takeWanted(): LineTool | undefined {
  const now = wanted;
  wanted = undefined;
  return now;
}
