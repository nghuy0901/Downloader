from pathlib import Path

import pytest

from app.library import Library, LibraryPathError, ManagedFileMissingError


def test_ensure_structure_creates_the_managed_library_directories(tmp_path: Path) -> None:
    library = Library(tmp_path / "videos")

    library.ensure_structure()

    assert library.bank_dir.is_dir()
    assert library.used_dir.is_dir()
    assert library.metadata_dir.is_dir()
    assert library.thumbnails_dir.is_dir()
    assert library.temp_dir.is_dir()


def test_safe_filename_preserves_unicode_and_removes_windows_invalid_characters(tmp_path: Path) -> None:
    library = Library(tmp_path)

    filename = library.safe_filename("youtube", "abc:123", "Café / 你好: a <bad> title? ")

    assert filename == "youtube_abc123_Café 你好 a bad title.mp4"


def test_safe_filename_has_a_bounded_component_length(tmp_path: Path) -> None:
    library = Library(tmp_path)

    filename = library.safe_filename("youtube", "video", "x" * 500)

    assert len(filename) <= 240
    assert filename.endswith(".mp4")


def test_resolve_relative_path_rejects_traversal_and_absolute_paths(tmp_path: Path) -> None:
    library = Library(tmp_path)

    with pytest.raises(LibraryPathError):
        library.resolve_relative_path(Path("..") / "outside.mp4")
    with pytest.raises(LibraryPathError):
        library.resolve_relative_path(tmp_path / "outside.mp4")


def test_move_between_never_overwrites_a_collision(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    existing = library.used_dir / "clip.mp4"
    existing.write_bytes(b"existing")

    destination = library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert not source.exists()
    assert existing.read_bytes() == b"existing"
    assert destination.parent == library.used_dir
    assert destination.read_bytes() == b"new"
    assert "youtube_abc123" in destination.name


def test_move_between_reports_a_missing_managed_source(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()

    with pytest.raises(ManagedFileMissingError, match="Managed file does not exist"):
        library.move_between(Path("Bank") / "missing.mp4", "used", "youtube", "abc123")
