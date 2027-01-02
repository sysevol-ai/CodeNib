import remarkCjk from "remark-cjk-friendly/parseOnly";
import remarkGfm from "remark-gfm";

interface Node {
  type: string;
  value?: string;
  children?: Node[];
  data?: { hProperties: Record<string, unknown> };
}

const ALERT = /^\[!(note|tip|important|warning|caution)\][ \t]*(?:\n|$)/i;

/** GitHub's alerts, `> [!NOTE]`: a quotation that says over its words what it
 *  is there for. Read by the common rules it shows the brackets. */
function alerts(node: Node): void {
  node.children?.forEach(alerts);
  const first = node.type === "blockquote" ? node.children?.[0] : undefined;
  const words = first?.type === "paragraph" ? first.children?.[0] : undefined;
  const kind = words?.type === "text" ? ALERT.exec(words.value ?? "") : null;
  if (!first?.children || !words?.value || !kind) return;
  words.value = words.value.slice(kind[0].length);
  if (!words.value) first.children.shift();
  if (!first.children.length) node.children!.shift();
  const name = kind[1][0].toUpperCase() + kind[1].slice(1).toLowerCase();
  node.children!.unshift({
    type: "paragraph",
    data: { hProperties: { className: "md-alert" } },
    children: [{ type: "text", value: name }],
  });
}

/** A document as it is read begins with its title. What it says about itself,
 *  which the service writes as a block of its own above, comes after. */
export function titleFirst(text: string): string {
  const own = /^(`{3,})yaml front-matter\n[\s\S]*?\n\1[ \t]*\n+(?=# )/.exec(text)?.[0];
  if (!own) return text;
  const [title, ...rest] = text.slice(own.length).split("\n");
  return [title, "", own.trimEnd(), ...rest].join("\n");
}

/** How the app reads Markdown. By the common rules alone, bold words that end
 *  in a Chinese or Japanese full stop keep their asterisks, as those languages
 *  put no space after it. */
export const MARKDOWN = [remarkGfm, remarkCjk, () => alerts];
