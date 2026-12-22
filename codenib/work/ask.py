# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``ask.py SOCKET EVENT AGENT -- COMMAND...``: run a hook in the helper of
``warm.py``, else run COMMAND. Started with ``python -I -S``, so it imports
the standard library only, and little of it."""

import json
import os
import socket
import sys


def main() -> None:
    path, event, agent, _, *command = sys.argv[1:]
    stdin = sys.stdin.buffer.read()
    try:
        helper = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        helper.connect(path)
    except (AttributeError, OSError):
        read, write = os.pipe()
        if os.fork() == 0:
            os.close(read)
            with os.fdopen(write, "wb") as stream:
                stream.write(stdin)
            os._exit(0)
        os.close(write)
        os.dup2(read, 0)
        os.execvp(command[0], command)
    asked = {
        "event": event,
        "agent": agent,
        "stdin": stdin.decode("utf-8", "replace"),
        "cwd": os.getcwd(),
        "env": dict(os.environ),
    }
    helper.sendall(json.dumps(asked).encode())
    helper.shutdown(socket.SHUT_WR)
    while True:
        part = helper.recv(65536)
        if not part:
            break
        sys.stdout.buffer.write(part)
    sys.stdout.flush()


main()
