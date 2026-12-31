// SPDX-FileCopyrightText: 2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

import remarkCjk from "remark-cjk-friendly/parseOnly";
import remarkGfm from "remark-gfm";

/** How a page's Markdown is read. By the common rules alone, bold words that
 *  end in a Chinese or Japanese full stop keep their asterisks, as those
 *  languages put no space after it. */
export const MARKDOWN = [remarkGfm, remarkCjk];
