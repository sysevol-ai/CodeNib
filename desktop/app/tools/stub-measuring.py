#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A stand-in for a measuring service, for the window check.

It answers, over stdio, the two resources CodeNib reads of such a service
(``codenib/tune/record.py``), written out by hand so that the check needs no
package for it. A search of it goes on each time it is read, as a search on a
GPU machine goes on by itself: first one version timed and one being measured,
then one that does not build, and at its third reading its last version, which
is slower at another size, and the search has ended. It holds every search
whose name begins with ``softmax``, each from its start, so that one thread
after another can follow one of its own. A search whose name begins with
``begun`` stays as a search is in its first minutes: nothing has a time yet.

    stub-measuring.py <a file to count the readings in>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SEARCH = "softmax"
DIFF = """\
diff --git a/kernels/softmax.cu b/kernels/softmax.cu
--- a/kernels/softmax.cu
+++ b/kernels/softmax.cu
@@ -12,3 +12,2 @@
-  float m = row_max(x, row, cols);
-  float s = row_sum_exp(x, row, cols, m);
+  float s = row_max_and_sum(x, row, cols, &m);
"""


def version(name: str, title: str, why: str, found: dict, **more: str) -> dict:
    return {
        "id": name,
        "title": title,
        "why": why,
        "path": "kernels/softmax.cu",
        "diff": DIFF,
        "on": {"cuda": found},
        **more,
    }


def record(reads: int) -> dict:
    """What the service holds of its search at its ``reads``-th reading."""

    one = {"state": "timed", "verdict": "faster", "saved": 0.31, "evidence": "job-7f3a"}
    one["at"] = [{"at": "rows 1,023", "verdict": "same", "saved": 0.01}]
    two = {"state": "measuring"}
    if reads > 1:
        two = {
            "state": "timed",
            "verdict": "faster",
            "saved": 0.44,
            "evidence": "job-81c0",
        }
        two["over"] = {
            "id": "p_3f9a2c41d07be5a1c2d3",
            "verdict": "faster",
            "saved": 0.19,
        }
    versions = [
        version(
            "p_3f9a2c41d07be5a1c2d3",
            "One pass for the maximum and the sum",
            "Each row is read twice today",
            one,
            by="claude-1",
        ),
        version(
            "p_81c07be5a1c2d33f9a2c",
            "Four rows to a warp",
            "A row is shorter than a warp is wide",
            two,
            parent="p_3f9a2c41d07be5a1c2d3",
            by="codex-2",
        ),
    ]
    if reads > 1:
        broken = {
            "state": "failed",
            "stage": "the build",
            "note": "`row_max4` is not declared.",
        }
        versions.append(
            version(
                "p_c2d33f9a2c81c07be5a1",
                "Rows kept in registers",
                "The sum never needs shared memory",
                broken,
                parent="p_81c07be5a1c2d33f9a2c",
                by="claude-1",
            )
        )
    if reads > 2:
        last = {
            "state": "timed",
            "verdict": "faster",
            "saved": 0.52,
            "evidence": "job-9d21",
        }
        last["over"] = {
            "id": "p_81c07be5a1c2d33f9a2c",
            "verdict": "faster",
            "saved": 0.14,
        }
        last["at"] = [{"at": "rows 1,023", "verdict": "slower", "saved": -0.08}]
        versions.append(
            version(
                "p_a1c2d33f9a2c81c07be5",
                "Rows kept in registers, declared",
                "The same idea, with its helper declared",
                last,
                parent="p_81c07be5a1c2d33f9a2c",
                by="claude-1",
            )
        )
    return {
        "schema": 1,
        "title": "Row softmax",
        "state": "ended" if reads > 2 else "running",
        "total": len(versions),
        "kernel": {"function": "softmax_rows", "path": "kernels/softmax.cu"},
        "chips": [
            {
                "id": "cuda",
                "name": "H100 PCIe",
                "machine": "rack-7",
                "before": 1.84,
                "baseline": "the reference",
                "input": "rows 4,096 · cols 32,768",
                "how": "Each version is checked against the reference, then timed "
                "in turns beside it in one window with the GPU to itself",
                "also": [{"at": "rows 1,023"}],
            }
        ],
        "versions": versions,
        "best": versions[-1]["id"] if reads > 2 else versions[0]["id"],
    }


def begun() -> dict:
    """A search in its first minutes: the reference is not timed yet."""

    first = version(
        "p_3f9a2c41d07be5a1c2d3",
        "One pass for the maximum and the sum",
        "Each row is read twice today",
        {"state": "measuring"},
        by="claude-1",
    )
    chip = {"id": "cuda", "name": "H100 PCIe", "machine": "rack-7"}
    chip["baseline"] = "the reference"
    return {
        "schema": 1,
        "title": "Row softmax",
        "state": "running",
        "total": 1,
        "kernel": {"function": "softmax_rows", "path": "kernels/softmax.cu"},
        "chips": [chip],
        "versions": [first],
    }


def read(uri: str, counter: Path) -> dict:
    if uri == "measure://searches":
        one = {"id": SEARCH, "title": "Row softmax", "state": "running"}
        return {"schema": 1, "searches": [one]}
    search = uri.removeprefix("measure://searches/")
    if search.startswith("begun") and search.replace("-", "").isalnum():
        return begun()
    if (
        search != uri
        and search.startswith(SEARCH)
        and search.replace("-", "").isalnum()
    ):
        count = counter.with_name(f"{counter.name}.{search}")
        reads = (int(count.read_text()) if count.exists() else 0) + 1
        count.write_text(str(reads))
        return record(reads)
    raise KeyError(uri)


def main() -> int:
    counter = Path(sys.argv[1])
    for line in sys.stdin:
        if not line.strip():
            continue
        asked = json.loads(line)
        name, method = asked.get("id"), asked.get("method")
        if name is None:  # a notification: nothing is answered
            continue
        said: dict = {"jsonrpc": "2.0", "id": name}
        params = asked.get("params") or {}
        if method == "initialize":
            said["result"] = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"resources": {}},
                "serverInfo": {"name": "stub-measuring", "version": "0"},
            }
        elif method == "ping":
            said["result"] = {}
        elif method == "resources/read":
            try:
                text = json.dumps(read(str(params.get("uri")), counter))
                uri = params["uri"]
                held = {"uri": uri, "mimeType": "application/json", "text": text}
                said["result"] = {"contents": [held]}
            except KeyError:
                said["error"] = {
                    "code": -32002,
                    "message": f"Unknown resource: {params.get('uri')}",
                }
        else:
            said["error"] = {"code": -32601, "message": f"Method not found: {method}"}
        sys.stdout.write(json.dumps(said) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
