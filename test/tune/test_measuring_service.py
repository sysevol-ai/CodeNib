# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Reading a kernel's record from a measuring service, started as a person's
command would be: a child process that speaks MCP on its standard streams."""

import asyncio
import copy
import json
import sys
import textwrap

import pytest

pytest.importorskip("mcp")

from test_kernel_record import RECORD  # noqa: E402

from codenib.tune import service  # noqa: E402

#: A measuring service with one search, and a tool it offers an agent.
SERVER = """\
import json, sys
from mcp.server import MCPServer

held = json.load(open(sys.argv[1]))
server = MCPServer("measuring-stub")


@server.resource("measure://searches", mime_type="application/json")
def searches() -> str:
    return json.dumps({"schema": 1, "searches": held["searches"]})


@server.resource("measure://searches/{search}", mime_type="application/json")
def one(search: str) -> str:
    return json.dumps(held["records"][search])


@server.tool()
def propose(text: str) -> str:
    open(sys.argv[1] + ".called", "w").write(text)
    return "proposed"


server.run("stdio")
"""


@pytest.fixture
def named(tmp_path, monkeypatch):
    """A person's CodeNib folder that names one service, and what it holds."""

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CODENIB_HOME", str(home))
    script, held = tmp_path / "server.py", tmp_path / "held.json"
    script.write_text(SERVER)

    def hold(records, command=None):
        searches = [
            {"id": key, "title": "Row softmax", "state": "running"} for key in records
        ]
        held.write_text(json.dumps({"searches": searches, "records": records}))
        command = command or [sys.executable, str(script), str(held)]
        (home / service.FILE).write_text(
            json.dumps({"services": {"gpu-box": {"command": command}}})
        )
        return held

    return hold


def test_a_search_is_listed_and_read_as_the_service_holds_it(named):
    held = named({"s-1": copy.deepcopy(RECORD)})
    assert service.services() == {
        "gpu-box": [sys.executable, held.with_name("server.py").as_posix(), str(held)]
    }
    assert asyncio.run(service.searches("gpu-box")) == [
        {"id": "s-1", "title": "Row softmax", "state": "running"}
    ]
    found = asyncio.run(service.read("gpu-box", "s-1"))
    source = found.pop("source")
    assert found == RECORD
    assert (source["service"], source["search"]) == ("gpu-box", "s-1") and source[
        "read"
    ]
    # Reading asks for resources only: no tool of the service was called.
    assert not held.with_name(held.name + ".called").exists()


def test_what_a_service_says_of_its_source_is_not_believed(named):
    named(
        {
            "s-1": {
                **copy.deepcopy(RECORD),
                "source": {"service": "another", "search": "x"},
            }
        }
    )
    assert asyncio.run(service.read("gpu-box", "s-1"))["source"]["service"] == "gpu-box"


def test_a_record_that_is_none_is_refused_with_the_services_name(named):
    broken = copy.deepcopy(RECORD)
    broken["versions"][0]["path"] = "../outside.cu"
    named({"s-1": broken})
    with pytest.raises(
        service.ServiceError, match="gpu-box: .*not a file of the repository"
    ):
        asyncio.run(service.read("gpu-box", "s-1"))


def test_a_search_it_does_not_hold_is_said_so(named):
    named({"s-1": copy.deepcopy(RECORD)})
    with pytest.raises(
        service.ServiceError, match="gpu-box does not have measure://searches/s-9"
    ):
        asyncio.run(service.read("gpu-box", "s-9"))
    with pytest.raises(service.ServiceError, match="no name of a search"):
        asyncio.run(service.read("gpu-box", "../s-1"))
    with pytest.raises(service.ServiceError, match="No measuring service is named"):
        asyncio.run(service.read("another", "s-1"))


def test_a_command_that_fails_is_told_in_its_own_words(named, tmp_path):
    named({}, command=["codenib-no-such-command"])
    with pytest.raises(service.ServiceError, match="is not a command on this machine"):
        asyncio.run(service.searches("gpu-box"))
    quits = tmp_path / "quits.py"
    quits.write_text(
        "import sys\nprint('host unreachable: gpu-box', file=sys.stderr)\nsys.exit(3)\n"
    )
    named({}, command=[sys.executable, str(quits)])
    with pytest.raises(service.ServiceError, match="host unreachable: gpu-box"):
        asyncio.run(service.searches("gpu-box"))


def test_a_command_that_never_answers_is_given_up(named, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "WAIT", 1.5)
    sleeps = tmp_path / "sleeps.py"
    sleeps.write_text("import time\ntime.sleep(60)\n")
    named({}, command=[sys.executable, str(sleeps)])
    with pytest.raises(service.ServiceError, match="did not answer in 2 s"):
        asyncio.run(service.searches("gpu-box"))


def test_a_service_is_named_by_the_person_alone(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CODENIB_HOME", str(home))
    assert service.services() == {}
    for said in (
        "[]",
        '{"services": {"a b": {"command": ["x"]}}}',
        '{"services": {"a": {"command": "x y"}}}',
    ):
        (home / service.FILE).write_text(said)
        with pytest.raises(service.ServiceError):
            service.services()
    (home / service.FILE).write_text(
        textwrap.dedent(
            """\
        {"services": {"gpu-box": {"command": ["ssh", "gpu-box", "measure", "--mcp"]}}}
        """
        )
    )
    assert service.services() == {"gpu-box": ["ssh", "gpu-box", "measure", "--mcp"]}
