import remarkCjk from "remark-cjk-friendly/parseOnly";
import remarkGfm from "remark-gfm";

/** How the app reads Markdown. By the common rules alone, bold words that end
 *  in a Chinese or Japanese full stop keep their asterisks, as those languages
 *  put no space after it. */
export const MARKDOWN = [remarkGfm, remarkCjk];
