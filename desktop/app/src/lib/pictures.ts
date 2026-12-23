import { repoPath, type RepoData } from "./store";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

/** A picture as a message names it: the words alone are what the person
 *  typed, and the pictures stand under them. */
const MARK = /\n*!\[[^\]\n]*\]\((\/[^()\n]*\/pictures\/[0-9a-f]{16}\.(?:png|jpg|gif|webp))\)/g;

export function splitPictures(text: string): { words: string; paths: string[] } {
  const paths = [...text.matchAll(MARK)].map((m) => m[1]);
  return { words: paths.length ? text.replace(MARK, "") : text, paths };
}

export const joinPictures = (words: string, paths: string[]): string =>
  words + paths.map((p) => `\n\n![picture](${p})`).join("");

/** The words of a message, for a title or a line. */
export const wordsOnly = (text: string): string => splitPictures(text).words.trim();

/** The longest side the model looks at; more is only slower to send. */
const LONGEST = 2000;

async function encoded(file: File): Promise<string> {
  const bitmap = await createImageBitmap(file);
  const part = Math.min(1, LONGEST / Math.max(bitmap.width, bitmap.height));
  let blob: Blob = file;
  if (part < 1 || file.size > 3_000_000 || !/^image\/(png|jpeg|gif|webp)$/.test(file.type)) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * part));
    canvas.height = Math.max(1, Math.round(bitmap.height * part));
    canvas.getContext("2d")!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const made = (type: string) => new Promise<Blob | null>((ok) => canvas.toBlob(ok, type, 0.9));
    // A screenshot keeps its sharp letters unless that makes it too large.
    const png = await made("image/png");
    blob = png && png.size < 3_000_000 ? png : ((await made("image/jpeg")) ?? file);
  }
  bitmap.close();
  const url = await new Promise<string>((ok, no) => {
    const reader = new FileReader();
    reader.onload = () => ok(String(reader.result));
    reader.onerror = () => no(reader.error);
    reader.readAsDataURL(blob);
  });
  return url.slice(url.indexOf(",") + 1);
}

/** Keep a pasted or dropped picture; its path is what the message names. */
export async function keepPicture(call: Call, d: RepoData | undefined, repo: string, file: File): Promise<string> {
  const path = repoPath(d, "/pictures");
  if (!path) throw new Error("This project is not open yet");
  let data: string;
  try {
    data = await encoded(file);
  } catch {
    throw new Error(`${file.name || "That file"} is not a picture CodeNib can read`);
  }
  return (await call<{ path: string }>(repo, "POST", path, { data })).path;
}
