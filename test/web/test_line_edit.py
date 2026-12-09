import pytest

from codenib.web.line_edit import LineEditConflict, LineEditError, replace_lines


def test_selected_lines_are_replaced_and_the_rest_kept(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\n")
    done = replace_lines(str(tmp_path), "a.py", 2, 3, "two\nthree", "TWO\n2.5\nTHREE")
    assert (tmp_path / "a.py").read_text() == "one\nTWO\n2.5\nTHREE\nfour\n"
    assert done["start_line"] == 2 and done["end_line"] == 4


def test_line_endings_and_a_missing_last_newline_are_kept(tmp_path):
    (tmp_path / "w.txt").write_bytes(b"a\r\nb\r\nc")
    replace_lines(str(tmp_path), "w.txt", 2, 3, "b\nc", "B\nC")
    assert (tmp_path / "w.txt").read_bytes() == b"a\r\nB\r\nC"


def test_an_empty_edit_removes_the_lines(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    replace_lines(str(tmp_path), "a.py", 2, 2, "two", "")
    assert (tmp_path / "a.py").read_text() == "one\nthree\n"


def test_a_file_changed_since_it_was_read_is_left_alone(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    with pytest.raises(LineEditConflict):
        replace_lines(str(tmp_path), "a.py", 2, 2, "TWO", "2")
    assert (tmp_path / "a.py").read_text() == "one\ntwo\n"


@pytest.mark.parametrize("path", ["../out.py", "/etc/hosts", "", "missing.py"])
def test_only_files_inside_the_repository_are_written(tmp_path, path):
    (tmp_path / "repo").mkdir()
    with pytest.raises(LineEditError):
        replace_lines(str(tmp_path / "repo"), path, 1, 1, "", "x")


def test_a_whole_file_is_read_and_saved_keeping_its_endings(tmp_path):
    from codenib.web.line_edit import read_file, write_file

    (tmp_path / "w.py").write_bytes(b"a\r\nb\r\n")
    (tmp_path / "w.py").chmod(0o755)
    opened = read_file(str(tmp_path), "w.py")["content"]
    assert opened == "a\nb\n"
    write_file(str(tmp_path), "w.py", opened, "a\nB\nc\n")
    assert (tmp_path / "w.py").read_bytes() == b"a\r\nB\r\nc\r\n"
    assert (tmp_path / "w.py").stat().st_mode & 0o777 == 0o755


def test_a_whole_file_changed_on_disk_is_not_overwritten(tmp_path):
    from codenib.web.line_edit import read_file, write_file

    (tmp_path / "a.py").write_text("one\n")
    opened = read_file(str(tmp_path), "a.py")["content"]
    (tmp_path / "a.py").write_text("someone else\n")
    with pytest.raises(LineEditConflict):
        write_file(str(tmp_path), "a.py", opened, "mine\n")
    assert (tmp_path / "a.py").read_text() == "someone else\n"
    with pytest.raises(LineEditError):
        read_file(str(tmp_path), "../a.py")


def test_a_picture_is_read_as_base64_and_other_files_are_not(tmp_path):
    from codenib.web.line_edit import read_image

    (tmp_path / "art").mkdir()
    (tmp_path / "art" / "logo.SVG").write_text("<svg/>")
    (tmp_path / "notes.txt").write_text("hi")
    got = read_image(str(tmp_path), "art/logo.SVG")
    assert got == {"path": "art/logo.SVG", "type": "image/svg+xml", "data": "PHN2Zy8+"}
    with pytest.raises(LineEditError):
        read_image(str(tmp_path), "notes.txt")
    with pytest.raises(LineEditError):
        read_image(str(tmp_path), "../outside.png")
