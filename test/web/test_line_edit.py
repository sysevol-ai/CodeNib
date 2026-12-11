import pytest

from codenib.web.line_edit import LineEditConflict, LineEditError, write_file


@pytest.mark.parametrize("path", ["../out.py", "/etc/hosts", "", "missing.py"])
def test_only_files_inside_the_repository_are_written(tmp_path, path):
    (tmp_path / "repo").mkdir()
    with pytest.raises(LineEditError):
        write_file(str(tmp_path / "repo"), path, "", "x")


def test_a_whole_file_is_read_and_saved_keeping_its_endings(tmp_path):
    from codenib.web.line_edit import read_file

    (tmp_path / "w.py").write_bytes(b"a\r\nb\r\n")
    (tmp_path / "w.py").chmod(0o755)
    opened = read_file(str(tmp_path), "w.py")["content"]
    assert opened == "a\nb\n"
    write_file(str(tmp_path), "w.py", opened, "a\nB\nc\n")
    assert (tmp_path / "w.py").read_bytes() == b"a\r\nB\r\nc\r\n"
    assert (tmp_path / "w.py").stat().st_mode & 0o777 == 0o755


def test_a_whole_file_changed_on_disk_is_not_overwritten(tmp_path):
    from codenib.web.line_edit import read_file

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
