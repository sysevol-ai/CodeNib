# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Pictures in a message, and those an agent looks at."""

import base64
import json

from codenib.annotations import pictures
from codenib.annotations.events import EventLog
from codenib.annotations.runner import _Emitter, task_title
from codenib.annotations.tasks import TaskStore

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
SENT = base64.b64encode(PNG).decode()


def test_a_picture_is_kept_once_and_only_if_it_is_one(tmp_path):
    folder = tmp_path / "pictures"
    path = pictures.save(folder, SENT)
    assert path is not None and path == pictures.save(folder, SENT)
    assert pictures.read(folder, path.name) == {"type": "image/png", "data": SENT}
    assert pictures.save(folder, base64.b64encode(b"<svg/>").decode()) is None
    assert pictures.save(folder, "not base64!") is None
    assert pictures.read(folder, "../secret.png") is None


def test_a_message_carries_the_pictures_it_names(tmp_path):
    path = pictures.save(tmp_path / "pictures", SENT)
    text = f"Why is it blue?\n\n![picture]({path})"
    record = json.loads(pictures.user_line(text, "id-1"))
    words, image = record["message"]["content"]
    assert words["text"] == text and record["uuid"] == "id-1"
    assert image["source"]["data"] == SENT
    assert pictures.without(text) == "Why is it blue?"
    assert task_title([text], "T") == "Why is it blue?"


def test_a_message_names_any_other_file(tmp_path):
    data = base64.b64encode(b"a,b\n1,2\n").decode()
    path = pictures.save_file(tmp_path / "files", "../till (1).csv", data)
    assert path is not None and path.read_bytes() == b"a,b\n1,2\n"
    assert path.is_relative_to(tmp_path / "files") and "(" not in path.name
    text = f"Sum this.\n\n[{path.name}]({path})"
    assert pictures.without(text) == "Sum this." and pictures.named(text) == []
    assert pictures.without("See [this](https://a.b/files/x)") != "See"
    assert pictures.save_file(tmp_path, "x", "not base64!") is None


def test_only_kept_pictures_are_read(tmp_path):
    other = tmp_path / "private.png"
    other.write_bytes(PNG)
    gone = tmp_path / "pictures" / f"{'0' * 16}.png"
    assert pictures.named(f"![a]({other}) ![b]({gone})") == []


def test_what_an_agent_looked_at_is_a_step(git_repo, tmp_path):
    from codenib.annotations.events import ClaudeStream

    tasks = TaskStore(git_repo)
    task = tasks.create([], "change")
    run = tasks.run_dir(task.id)
    run.mkdir(parents=True, exist_ok=True)
    log = EventLog(run / "events.jsonl")
    emit = _Emitter(tasks, task.id, log, [git_repo], "Claude Code")
    stream = ClaudeStream(outputs=True)
    shot = str(git_repo / "shot.png")
    call = {"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": shot}}
    source = {"type": "base64", "media_type": "image/png", "data": SENT}
    result = {
        "type": "tool_result",
        "tool_use_id": "1",
        "content": [{"type": "image", "source": source}],
    }
    for record in (
        {"type": "assistant", "message": {"content": [call]}},
        {"type": "user", "message": {"content": [result]}},
    ):
        for event in stream(record):
            emit(event)
    emit.end()
    steps = [json.loads(line) for line in log.path.read_text().splitlines()]
    looked = steps[-1]
    assert (looked["kind"], looked["path"]) == ("image", "shot.png")
    assert SENT not in log.path.read_text()
    assert pictures.read(run / pictures.FOLDER, looked["picture"])["data"] == SENT
