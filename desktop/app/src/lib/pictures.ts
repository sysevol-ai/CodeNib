import { repoPath, type RepoData } from "./store";

type Call = <T>(repo: string, method: string, path: string, body?: unknown) => Promise<T>;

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

/** A message for another machine: what is with it is kept there too, and it
 *  names it where it is there. */
export async function sendAlong(call: Call, data: Record<string, RepoData | undefined>, from: string, to: string, text: string): Promise<string> {
  const { words, paths } = splitPictures(text);
  return joinPictures(words, await keepAlong(call, data, from, to, paths));
}

/** Have another project's service keep files that one keeps: their paths there. */
export async function keepAlong(call: Call, data: Record<string, RepoData | undefined>, from: string, to: string, paths: string[]): Promise<string[]> {
  const kept: string[] = [];
  for (const p of paths) {
    const picture = isPicture(p);
    const [key, name] = p.split("/").slice(-2);
    const kind = picture ? "/pictures" : "/attachments";
    const its = repoPath(data[from], `${kind}/${picture ? name : key}`);
    const there = repoPath(data[to], kind);
    if (!its || !there) throw new Error("The project is not open on that machine yet");
    const found = await call<{ data: string }>(from, "GET", its);
    const body = picture ? { data: found.data } : { name, data: found.data };
    kept.push((await call<{ path: string }>(to, "POST", there, body)).path);
  }
  return kept;
}

/** The words of a message, for a title or a line. */
export const wordsOnly = (text: string): string => splitPictures(text).words.trim();

/** What a message without words is called: the file it brings. */
export function addedName(text: string): string {
  const [first] = splitPictures(text).paths;
  return first && !isPicture(first) ? (first.split("/").pop() ?? "A file") : "A picture";
}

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
  return base64(blob);
}

async function base64(blob: Blob): Promise<string> {
  const url = await new Promise<string>((ok, no) => {
    const reader = new FileReader();
    reader.onload = () => ok(String(reader.result));
    reader.onerror = () => no(reader.error);
    reader.readAsDataURL(blob);
  });
  return url.includes(",") ? url.slice(url.indexOf(",") + 1) : "";
}

const LARGEST = 20_000_000;

/** Keep what was added to a message, a picture or any other file. */
export async function keepAdded(call: Call, d: RepoData | undefined, repo: string, file: File): Promise<string> {
  // A drawing in SVG is text the agent reads.
  if (file.type.startsWith("image/") && file.type !== "image/svg+xml") return keepPicture(call, d, repo, file);
  const path = repoPath(d, "/attachments");
  if (!path) throw new Error("This project is not open yet");
  if (file.size > LARGEST) throw new Error(`${file.name} is larger than 20 MB`);
  let data: string;
  try {
    data = await base64(file);
  } catch {
    throw new Error(`${file.name || "That"} could not be read; a folder cannot be added`);
  }
  return (await call<{ path: string }>(repo, "POST", path, { name: file.name || "file", data })).path;
}

/** Keep a picture; its path is what the message names. */
async function keepPicture(call: Call, d: RepoData | undefined, repo: string, file: File): Promise<string> {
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
