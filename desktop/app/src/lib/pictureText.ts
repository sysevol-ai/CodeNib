// How a message's text names the pictures and files it brings. Nothing here
// imports the app, so `tools/inbox-check.mts` can load it in Node.

/** A picture or another file as a message names it: the words alone are what
 *  the person typed, and what they added stands under them. */
const MARK =
  /\n*!?\[[^\]\n]*\]\((\/[^()\n]*\/(?:pictures\/[0-9a-f]{16}\.(?:png|jpg|gif|webp)|files\/[0-9a-f]{16}\/[^()\n/]+))\)/g;

export const isPicture = (path: string) => /\/pictures\/[0-9a-f]{16}\.\w+$/.test(path);

export function splitPictures(text: string): { words: string; paths: string[] } {
  const paths = [...text.matchAll(MARK)].map((m) => m[1]);
  return { words: paths.length ? text.replace(MARK, "") : text, paths };
}

export const joinPictures = (words: string, paths: string[]): string =>
  words + paths.map((p) => (isPicture(p) ? `\n\n![picture](${p})` : `\n\n[${p.split("/").pop()}](${p})`)).join("");

/** The words of a message, for a title or a line. */
export const wordsOnly = (text: string): string => splitPictures(text).words.trim();

/** What a message without words is called: the file it brings. */
export function addedName(text: string): string {
  const [first] = splitPictures(text).paths;
  return first && !isPicture(first) ? (first.split("/").pop() ?? "A file") : "A picture";
}
