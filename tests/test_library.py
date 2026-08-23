import errno
from pathlib import Path
import subprocess
import sys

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


def test_safe_filename_limits_utf8_bytes_without_splitting_unicode(tmp_path: Path) -> None:
    library = Library(tmp_path)

    filename = library.safe_filename("youtube", "video", "你好🚀" * 200)

    assert len(filename.encode("utf-8")) <= 240
    assert filename.endswith(".mp4")
    assert "🚀" in filename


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


def test_move_between_bounds_long_multibyte_collision_names_and_numeric_suffixes(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    stem = "你" * 78 + "aa"  # 236 UTF-8 bytes; with .mp4 this is exactly 240 bytes.
    source = library.bank_dir / f"{stem}.mp4"
    source.write_bytes(b"new")
    existing = library.used_dir / source.name
    existing.write_bytes(b"existing")
    first_collision = library.used_dir / f"{'\u4f60' * 73}_youtube_abc123.mp4"
    first_collision.write_bytes(b"first collision")

    destination = library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert not source.exists()
    assert len(destination.name.encode("utf-8")) <= 240
    assert destination.name.endswith("_youtube_abc123_2.mp4")
    assert destination.read_bytes() == b"new"
    assert existing.read_bytes() == b"existing"
    assert first_collision.read_bytes() == b"first collision"


def test_move_between_keeps_numeric_discriminators_for_long_multibyte_identities(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    platform = "平台" * 100
    platform_video_id = "视频" * 100
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    existing = library.used_dir / source.name
    existing.write_bytes(b"existing")
    first_collision = library._collision_candidate(
        source, library.used_dir, platform, platform_video_id, 1
    )
    first_collision.write_bytes(b"first collision")
    second_collision = library._collision_candidate(
        source, library.used_dir, platform, platform_video_id, 2
    )
    second_collision.write_bytes(b"second collision")
    result_path = tmp_path / "result.txt"
    script = f"""
from pathlib import Path
from app.library import Library

library = Library(Path({str(tmp_path)!r}))
destination = library.move_between(Path('Bank/clip.mp4'), 'used', {platform!r}, {platform_video_id!r})
Path({str(result_path)!r}).write_text(destination.name, encoding='utf-8')
"""

    subprocess.run([sys.executable, "-c", script], check=True, timeout=3)

    destination = library.used_dir / result_path.read_text(encoding="utf-8")
    assert destination.name.endswith("_3.mp4")
    assert len(destination.name.encode("utf-8")) <= 240
    assert destination.read_bytes() == b"new"
    assert existing.read_bytes() == b"existing"
    assert first_collision.read_bytes() == b"first collision"
    assert second_collision.read_bytes() == b"second collision"


def test_move_between_copies_exclusively_when_hard_links_are_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    existing = library.used_dir / "clip.mp4"
    existing.write_bytes(b"existing")
    monkeypatch.setattr("app.library.os.link", lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, "unsupported")))

    destination = library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert not source.exists()
    assert existing.read_bytes() == b"existing"
    assert destination.read_bytes() == b"new"


def test_ensure_structure_rejects_a_managed_directory_symlink_that_escapes_root(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (root / "Bank").symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryPathError, match="escapes the library root"):
        Library(root).ensure_structure()


def test_move_between_rejects_a_destination_symlink_that_escapes_root(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    library.used_dir.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        library.used_dir.symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryPathError, match="escapes the library root"):
        library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")


def test_move_between_reports_a_missing_managed_source(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()

    with pytest.raises(ManagedFileMissingError, match="Managed file does not exist"):
        library.move_between(Path("Bank") / "missing.mp4", "used", "youtube", "abc123")
