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
from typing import Any

#: Seconds an idle connection stays open. The app keeps a few to a host over
#: SSH, where a new one costs a round trip before anything is asked.
KEEP_ALIVE = 90


def serve(app: Any, host: str, port: int) -> None:
    """Serve until told to stop; a request that waits for news ends then."""

    import uvicorn

    config = uvicorn.Config(app, host=host, port=port, timeout_keep_alive=KEEP_ALIVE)
    server = uvicorn.Server(config)
    app.state.leaving = lambda: server.should_exit
    server.run()


def main() -> int:
    try:
        import uvicorn  # noqa: F401 - loaded now, used once there is an address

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
    serve(app, given["host"], given["port"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
