import errno
import json
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.library import (
    Library,
    LibraryInitializationError,
    LibraryMoveRollbackError,
    LibraryPathError,
    ManagedFileMissingError,
)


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
    assert destination.parent == Path("Used")
    assert library.resolve_relative_path(destination).read_bytes() == b"new"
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
    assert library.resolve_relative_path(destination).read_bytes() == b"new"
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
    assert library.resolve_relative_path(destination).read_bytes() == b"new"


def test_move_rolls_back_hard_link_destination_when_source_deletion_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    original_unlink = Path.unlink

    def fail_source_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == source:
            raise OSError("source locked")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_source_unlink)

    with pytest.raises(OSError, match="source locked"):
        library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert source.read_bytes() == b"new"
    assert not (library.used_dir / source.name).exists()


def test_move_rolls_back_copy_destination_when_source_deletion_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")
    original_unlink = Path.unlink

    def fail_source_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == source:
            raise OSError("source locked")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr("app.library.os.link", lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, "unsupported")))
    monkeypatch.setattr(Path, "unlink", fail_source_unlink)

    with pytest.raises(OSError, match="source locked"):
        library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert source.read_bytes() == b"new"
    assert not (library.used_dir / source.name).exists()


def test_move_reports_both_errors_when_destination_rollback_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    destination = library.used_dir / source.name
    source.write_bytes(b"new")
    original_unlink = Path.unlink

    def fail_rollbacks(path: Path, *args: object, **kwargs: object) -> None:
        if path == source:
            raise OSError("source locked")
        if path == destination:
            raise OSError("rollback locked")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_rollbacks)

    with pytest.raises(LibraryMoveRollbackError, match="source locked.*rollback locked"):
        library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")

    assert source.read_bytes() == b"new"
    assert destination.read_bytes() == b"new"


def test_move_rejects_an_in_root_source_symlink(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    target = library.bank_dir / "real.mp4"
    target.write_bytes(b"real")
    source_link = library.bank_dir / "linked.mp4"
    try:
        source_link.symlink_to(target)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryPathError, match="symlink"):
        library.move_between(Path("Bank") / source_link.name, "used", "youtube", "abc123")


def test_ensure_structure_rejects_bank_linked_to_used_inside_the_root(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    library.bank_dir.rmdir()
    try:
        library.bank_dir.symlink_to(library.used_dir, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryPathError, match="real directory"):
        library.ensure_structure()


def test_move_returns_relative_paths_that_support_a_bank_used_round_trip(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.bank_dir / "clip.mp4"
    source.write_bytes(b"new")

    used_path = library.move_between(Path("Bank") / source.name, "used", "youtube", "abc123")
    bank_path = library.move_between(used_path, "bank", "youtube", "abc123")

    assert used_path.parent == Path("Used")
    assert bank_path.parent == Path("Bank")
    assert library.resolve_relative_path(bank_path).read_bytes() == b"new"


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


def test_place_completed_uses_unique_attempt_owned_filenames_and_journal(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    first_job = library.temp_dir / "one"
    second_job = library.temp_dir / "two"
    first_job.mkdir()
    second_job.mkdir()
    first = first_job / "normalized.mp4"
    second = second_job / "normalized.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    filename = library.safe_filename("youtube", "abc123", "Title")

    first_path = library.place_completed(first, filename, "youtube", "abc123", record_id=1)
    second_path = library.place_completed(second, filename, "youtube", "abc123", record_id=1)

    pattern = re.compile(r"^youtube_abc123_Title__lvdl_([0-9a-f]{32})\.mp4$")
    first_match = pattern.fullmatch(first_path.name)
    second_match = pattern.fullmatch(second_path.name)
    assert first_match is not None
    assert second_match is not None
    assert second_path != first_path
    assert len(second_path.name.encode("utf-8")) <= library.max_filename_length
    assert library.resolve_relative_path(first_path).read_bytes() == b"first"
    assert library.resolve_relative_path(second_path).read_bytes() == b"second"
    first_journal = json.loads((first_job / "placement.json").read_text(encoding="utf-8"))
    second_journal = json.loads((second_job / "placement.json").read_text(encoding="utf-8"))
    assert set(first_journal) == {
        "record_id", "source_path", "final_path", "placement_token",
        "source_identity", "reservation_identity",
    }
    assert first_journal["placement_token"] == first_match.group(1)
    assert second_journal["placement_token"] == second_match.group(1)
    assert first_journal["final_path"] == str(first_path)
    assert second_journal["final_path"] == str(second_path)


def test_racing_destination_after_journal_is_never_treated_as_attempt_owned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    job_dir = library.temp_dir / "racing-destination"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"attempt")
    original_write = library._write_placement_journal

    def replace_destination_after_journal(*args: object, **kwargs: object) -> None:
        original_write(*args, **kwargs)
        final = args[3]
        assert isinstance(final, Path)
        final.unlink(missing_ok=True)
        final.write_bytes(b"unrelated racer")

    monkeypatch.setattr(library, "_write_placement_journal", replace_destination_after_journal)
    with pytest.raises((FileExistsError, LibraryMoveRollbackError)):
        library.place_completed(
            source, "youtube_abc_Title.mp4", "youtube", "abc", record_id=1
        )
    journal = json.loads((job_dir / "placement.json").read_text(encoding="utf-8"))
    final = library.resolve_relative_path(Path(journal["final_path"]))
    monkeypatch.setattr(library, "_write_placement_journal", original_write)

    with pytest.raises(LibraryInitializationError, match="identity"):
        library.recover_attempt_placements(
            lambda _: ("processing", None), lambda _: set()
        )

    assert final.read_bytes() == b"unrelated racer"
    assert (job_dir / "placement.json").is_file()


def test_crash_after_reservation_before_replace_rolls_back_only_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    job_dir = library.temp_dir / "reserved-attempt"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"attempt")

    def crash_before_replace(*_: object) -> None:
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(library, "_replace_reserved_source", crash_before_replace, raising=False)
    with pytest.raises(OSError, match="before replace"):
        library.place_completed(
            source, "youtube_abc_Title.mp4", "youtube", "abc", record_id=1
        )
    journal = json.loads((job_dir / "placement.json").read_text(encoding="utf-8"))
    final = library.resolve_relative_path(Path(journal["final_path"]))
    assert source.read_bytes() == b"attempt"
    assert final.read_bytes() == b""

    monkeypatch.undo()
    library.recover_attempt_placements(
        lambda _: ("processing", None), lambda _: set()
    )
    assert source.read_bytes() == b"attempt"
    assert not final.exists()
    assert not (job_dir / "placement.json").exists()


def test_source_identity_failure_does_not_leave_an_unjournaled_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    job_dir = library.temp_dir / "identity-failure"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"attempt")
    original_identity = library._path_identity

    def fail_source_identity(path: Path) -> tuple[int, int]:
        if path == source:
            raise OSError("source identity unavailable")
        return original_identity(path)

    monkeypatch.setattr(library, "_path_identity", fail_source_identity)

    with pytest.raises(OSError, match="source identity unavailable"):
        library.place_completed(
            source, "youtube_abc_Title.mp4", "youtube", "abc", record_id=1
        )

    assert list(library.bank_dir.iterdir()) == []
    assert not (job_dir / "placement.json").exists()


def test_orphan_reservation_sweep_removes_only_untracked_unjournaled_zero_files(
    tmp_path: Path,
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    orphan = library.bank_dir / f"orphan__lvdl_{'a' * 32}.mp4"
    tracked = library.bank_dir / f"tracked__lvdl_{'b' * 32}.mp4"
    journaled = library.bank_dir / f"journaled__lvdl_{'c' * 32}.mp4"
    nonzero = library.bank_dir / f"nonzero__lvdl_{'d' * 32}.mp4"
    ordinary = library.bank_dir / "ordinary.mp4"
    orphan.write_bytes(b"")
    tracked.write_bytes(b"")
    journaled.write_bytes(b"")
    nonzero.write_bytes(b"video")
    ordinary.write_bytes(b"")
    job_dir = library.temp_dir / "journaled-reservation"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"source")
    (job_dir / "placement.json").write_text(
        json.dumps(
            {
                "record_id": 2,
                "source_path": str(source.relative_to(library.root)),
                "final_path": str(journaled.relative_to(library.root)),
                "placement_token": "c" * 32,
                "source_identity": list(library._path_identity(source)),
                "reservation_identity": list(library._path_identity(journaled)),
            }
        ),
        encoding="utf-8",
    )

    library.recover_orphan_reservations(
        lambda path: {1} if library.managed_paths_match(path, tracked) else set()
    )

    assert not orphan.exists()
    assert tracked.is_file()
    assert journaled.is_file()
    assert nonzero.read_bytes() == b"video"
    assert ordinary.is_file()


def test_orphan_reservation_sweep_fails_closed_for_an_attempt_symlink(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"")
    linked = library.bank_dir / f"linked__lvdl_{'e' * 32}.mp4"
    try:
        linked.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryInitializationError, match="symlink"):
        library.recover_orphan_reservations(lambda _: set())

    assert linked.is_symlink()
    assert outside.is_file()


def test_managed_path_match_uses_samefile_for_existing_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    first = library.bank_dir / "first.mp4"
    second = library.bank_dir / "second.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    monkeypatch.setattr(Path, "samefile", lambda *_: True)

    assert library.managed_paths_match(first, second) is True


def test_managed_path_match_fails_closed_when_samefile_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    first = library.bank_dir / "first.mp4"
    second = library.bank_dir / "second.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    def fail_samefile(*_: object) -> bool:
        raise OSError("identity unavailable")

    monkeypatch.setattr(Path, "samefile", fail_samefile)

    with pytest.raises(LibraryInitializationError, match="identity comparison failed"):
        library.managed_paths_match(first, second)


def test_managed_path_match_keeps_native_case_sensitive_files_distinct(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    upper = library.bank_dir / "Case.mp4"
    lower = library.bank_dir / "case.mp4"
    upper.write_bytes(b"upper")
    lower.write_bytes(b"lower")
    try:
        if upper.samefile(lower):
            pytest.skip("filesystem is case-insensitive")
    except OSError as error:
        pytest.skip(f"samefile is unavailable: {error}")

    assert library.managed_paths_match(upper, lower) is False


def test_attempt_token_collision_is_skipped_before_journaling_or_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    job_dir = library.temp_dir / "collision-attempt"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"attempt")
    filename = "youtube_abc_Title.mp4"
    collision_token = "a" * 32
    selected_token = "b" * 32
    unrelated = library.bank_dir / library._attempt_filename(filename, collision_token)
    unrelated.write_bytes(b"unrelated")
    tokens = iter((collision_token, selected_token))
    monkeypatch.setattr("app.library.uuid4", lambda: SimpleNamespace(hex=next(tokens)))

    def crash_before_move(*_: object) -> None:
        raise OSError("simulated crash before move")

    monkeypatch.setattr(library, "_replace_reserved_source", crash_before_move)
    with pytest.raises(OSError, match="before move"):
        library.place_completed(source, filename, "youtube", "abc", record_id=1)

    journal = json.loads((job_dir / "placement.json").read_text(encoding="utf-8"))
    assert journal["placement_token"] == selected_token
    assert collision_token not in journal["final_path"]
    monkeypatch.undo()
    library.recover_attempt_placements(
        lambda _: ("processing", None), lambda _: set()
    )
    assert unrelated.read_bytes() == b"unrelated"
    assert list(library.bank_dir.iterdir()) == [unrelated]


def test_place_completed_rejects_sources_outside_temp_and_symlinks(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")

    with pytest.raises(LibraryPathError, match="managed temp"):
        library.place_completed(outside, "clip.mp4", "youtube", "abc123")

    target = library.temp_dir / "target.mp4"
    target.write_bytes(b"target")
    source_link = library.temp_dir / "linked.mp4"
    try:
        source_link.symlink_to(target)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(LibraryPathError, match="symlink"):
        library.place_completed(source_link, "clip.mp4", "youtube", "abc123")


def test_place_completed_rejects_a_nested_destination_filename(tmp_path: Path) -> None:
    library = Library(tmp_path)
    library.ensure_structure()
    source = library.temp_dir / "source.mp4"
    source.write_bytes(b"source")

    with pytest.raises(LibraryPathError, match="filename"):
        library.place_completed(source, "../outside.mp4", "youtube", "abc123")
