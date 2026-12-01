import hashlib

import pytest

from moodle_tasks.broker.files import freeze


@pytest.fixture
def inbox(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    (folder / "informe.pdf").write_bytes(b"%PDF-original")
    return folder


def test_freeze_copies_and_hashes(inbox, tmp_path):
    [f] = freeze(inbox, ["informe.pdf"], tmp_path / "stage")
    assert (f.name, f.size) == ("informe.pdf", 13)
    assert f.sha256 == hashlib.sha256(b"%PDF-original").hexdigest()
    assert f.path.read_bytes() == b"%PDF-original"


def test_later_changes_to_the_source_do_not_reach_the_copy(inbox, tmp_path):
    [f] = freeze(inbox, ["informe.pdf"], tmp_path / "stage")
    (inbox / "informe.pdf").write_bytes(b"cambiado")
    assert f.path.read_bytes() == b"%PDF-original"


@pytest.mark.parametrize("name", [
    "../secreto", "a/b.pdf", "/etc/passwd", ".oculto", "..", "a\\b", "a\x00b", "",
])
def test_names_must_be_plain_file_names(inbox, tmp_path, name):
    with pytest.raises(ValueError):
        freeze(inbox, [name], tmp_path / "stage")
    assert not (tmp_path / "stage").exists()


def test_symlinks_directories_and_missing_files_are_refused(inbox, tmp_path):
    (tmp_path / "secreto.txt").write_text("x")
    (inbox / "enlace.pdf").symlink_to(tmp_path / "secreto.txt")
    (inbox / "carpeta").mkdir()
    for name in ("enlace.pdf", "carpeta", "no-existe.pdf"):
        with pytest.raises(ValueError):
            freeze(inbox, [name], tmp_path / f"stage-{name}")
        assert not (tmp_path / f"stage-{name}").exists()


def test_limits_and_duplicates(inbox, tmp_path):
    with pytest.raises(ValueError, match="supera"):
        freeze(inbox, ["informe.pdf"], tmp_path / "s1", max_bytes=5)
    with pytest.raises(ValueError):
        freeze(inbox, ["informe.pdf", "informe.pdf"], tmp_path / "s2")
    with pytest.raises(ValueError):
        freeze(inbox, [], tmp_path / "s3")
    with pytest.raises(ValueError):
        freeze(inbox, ["a.pdf", "b.pdf"], tmp_path / "s4", max_files=1)
    assert not (tmp_path / "s1").exists()


def test_a_missing_inbox_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="bandeja"):
        freeze(tmp_path / "nada", ["a.pdf"], tmp_path / "stage")
