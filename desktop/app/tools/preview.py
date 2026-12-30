"""Serve the built window in a browser for checks, without the app process.

The page is served from dist/; requests to /__proxy/<port>/api/... are
forwarded to a real `codenib wiki` service on 127.0.0.1:<port>, with the
session header the page passes. tools/bridge-mock.js stands in for the app's
Tauri bridge and sends its `api` calls here.

    python tools/preview.py 8735

With PREVIEW_NO_GIT set to a folder, a POST to /__start-git runs `git init` in
it, as the app does when a person asks for it.
"""

from __future__ import annotations

import http.client
import http.server
import os
import subprocess
import sys
from pathlib import Path

DIST = Path(__file__).resolve().parent.parent / "dist"


#: Connections kept open to each service, as the app keeps them.
idle: dict[int, list[http.client.HTTPConnection]] = {}


def ask(port, method, path, body, headers) -> tuple[int, bytes]:
    kept = idle.setdefault(port, [])
    while True:
        again = method == "GET" and bool(kept)
        try:
            link = kept.pop() if again else None
        except IndexError:  # another request took it
            continue
        link = link or http.client.HTTPConnection("127.0.0.1", port, timeout=300)
        try:
            link.request(method, path, body=body, headers=headers)
            answer = link.getresponse()
            payload = answer.read()
        except (http.client.HTTPException, OSError):
            link.close()
            if again:  # it had been closed meanwhile
                continue
            raise
        if method == "GET" and not answer.will_close and len(kept) < 8:
            kept.append(link)
        else:
            link.close()
        return answer.status, payload


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def log_message(self, *_args):
        pass

    def _proxy(self) -> bool:
        if not self.path.startswith("/__proxy/"):
            return False
        _, _, port, rest = self.path.split("/", 3)
        if not port.isdigit() or not rest.startswith("api/"):
            self.send_error(400)
            return True
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {
            "Content-Type": self.headers.get("Content-Type", "application/json"),
            "X-CodeNib-Session": self.headers.get("X-CodeNib-Session", ""),
        }
        status, payload = ask(int(port), self.command, f"/{rest}", body, headers)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        return True

    def do_GET(self):  # noqa: N802
        if self._proxy():
            return
        if not (DIST / self.path.lstrip("/").split("?")[0]).is_file():
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self):  # noqa: N802
        folder = os.environ.get("PREVIEW_NO_GIT")
        if self.path == "/__start-git" and folder:
            ran = subprocess.run(["git", "init", "-q", folder], check=False)
            self.send_response(200 if ran.returncode == 0 else 500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._proxy()

    def do_PATCH(self):  # noqa: N802
        self._proxy()

    def do_PUT(self):  # noqa: N802
        self._proxy()

    def do_DELETE(self):  # noqa: N802
        self._proxy()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8735
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
