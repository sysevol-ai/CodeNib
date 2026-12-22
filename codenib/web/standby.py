# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The Wiki's API server, started before it is known what it will serve.

Loading the API's modules takes about as long as checking a repository's
index, and neither needs the other. ``codenib wiki`` starts this process
first; it loads the modules, then waits on its input for one line of JSON:
the address and the environment to serve with. When the input closes without
one (the command failed, or was stopped) it ends.
"""

from __future__ import annotations

import json
import os
import sys


def main() -> int:
    try:
        import uvicorn

        from codenib.web.app import app

        line = sys.stdin.readline()
        if not line.strip():
            return 0
        given = json.loads(line)
        # What this process starts later must not read from the launcher.
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
    except KeyboardInterrupt:
        return 130
    os.environ.clear()
    os.environ.update(given["env"])
    uvicorn.run(app, host=given["host"], port=given["port"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
