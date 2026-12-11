# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Count words in prose that may be written in Chinese or Japanese."""

from __future__ import annotations

import re

# Chinese and Japanese put no spaces between words, so splitting on spaces
# counts a whole Chinese paragraph as two or three words. Kana and Han
# ideographs are counted two to a word instead.
CJK_CHAR = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def word_count(text: str) -> int:
    """Count words, taking every two Chinese or Japanese characters as one.

    Text without those characters counts exactly as splitting on whitespace.
    """

    cjk = len(CJK_CHAR.findall(text))
    return len(CJK_CHAR.sub(" ", text).split()) + (cjk + 1) // 2
