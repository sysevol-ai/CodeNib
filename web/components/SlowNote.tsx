// SPDX-FileCopyrightText: 2026 CodeNib Contributors
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState, type ReactNode } from "react";

/** A loading message, said only once the wait is long enough to notice: one
 *  shown for a tenth of a second is a flash, not information. */
export default function SlowNote({ children }: { children: ReactNode }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 600);
    return () => window.clearTimeout(timer);
  }, []);
  return slow ? <span role="status">{children}</span> : null;
}
