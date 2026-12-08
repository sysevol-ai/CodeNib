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
