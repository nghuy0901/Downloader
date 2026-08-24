"""Filesystem boundaries for the managed video library."""

import ctypes
import errno
import json
import os
import re
import shutil
import stat
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4


_PLACEMENT_SUFFIX = re.compile(r"__lvdl_([0-9a-f]{32})\.mp4$")


class LibraryInitializationError(RuntimeError):
    """The selected library root cannot be prepared for use."""


class LibraryPathError(ValueError):
    """A caller supplied a path outside the managed library."""


class ManagedFileMissingError(FileNotFoundError):
    """A tracked file was absent before it could be moved."""


class LibraryMoveRollbackError(RuntimeError):
    """A completed destination could not be rolled back after source deletion failed."""


class Library:
    """Owns the fixed directory layout and safe file moves within a library root."""

    max_filename_length = 240

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.bank_dir = self.root / "Bank"
        self.used_dir = self.root / "Used"
        self.metadata_dir = self.root / ".downloader"
        self.thumbnails_dir = self.metadata_dir / "thumbnails"
        self.temp_dir = self.metadata_dir / "tmp"
        self.operation_lock = threading.RLock()

    def ensure_structure(self) -> None:
        """Create every managed directory and prove that it accepts writes."""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.root = self.root.resolve(strict=True)
            for directory in (
                self.bank_dir,
                self.used_dir,
                self.metadata_dir,
                self.thumbnails_dir,
                self.temp_dir,
            ):
                directory.mkdir(parents=True, exist_ok=True)
                resolved_directory = self._managed_directory(directory)
                with tempfile.NamedTemporaryFile(
                    dir=resolved_directory, prefix=".write-check-", delete=True
                ):
                    pass
            if self._managed_directory(self.bank_dir, require_real=True) == self._managed_directory(
                self.used_dir, require_real=True
            ):
                raise LibraryPathError("Bank and Used must be distinct real directories")
        except LibraryPathError:
            raise
        except OSError as error:
            raise LibraryInitializationError(
                f"Library root '{self.root}' cannot be prepared for writing: {error}"
            ) from error

    def clear_temp(self) -> None:
        """Remove abandoned files from the managed temp directory without following links."""
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        try:
            for entry in temp_dir.iterdir():
                if self._is_link(entry) or not entry.is_dir():
                    entry.unlink()
                else:
                    shutil.rmtree(entry)
        except OSError as error:
            raise LibraryInitializationError(
                f"Managed temp directory '{temp_dir}' could not be cleaned: {error}"
            ) from error

    def safe_filename(self, platform: str, platform_video_id: str, title: str) -> str:
        prefix = f"{self._sanitize_component(platform)}_{self._sanitize_component(platform_video_id)}"
        safe_title = self._sanitize_component(title) or "video"
        extension = ".mp4"
        limit = self.max_filename_length - len(extension.encode("utf-8"))
        safe_prefix = self._truncate_utf8(prefix, limit)
        remaining = limit - len(safe_prefix.encode("utf-8"))
        title_prefix = "_" if safe_prefix and remaining else ""
        safe_title = self._truncate_utf8(safe_title, remaining - len(title_prefix.encode("utf-8")))
        return f"{safe_prefix}{title_prefix}{safe_title}".rstrip(". ") + extension

    def resolve_relative_path(self, relative_path: Path) -> Path:
        if relative_path.is_absolute():
            raise LibraryPathError("Library paths must be relative to the library root")
        resolved = (self.root / relative_path).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise LibraryPathError("Library path escapes the library root") from error
        return resolved

    def managed_video_path(self, relative_path: Path, status: str) -> Path:
        if status not in {"bank", "used"}:
            raise LibraryPathError("Managed videos must be in Bank or Used")
        if relative_path.is_absolute():
            raise LibraryPathError("Managed video paths must be relative")
        entry = self.root / relative_path
        if self._is_link(entry):
            raise LibraryPathError("Managed video files cannot be symlinks or junctions")
        resolved = self.resolve_relative_path(relative_path)
        expected_dir = self._managed_directory(
            self.bank_dir if status == "bank" else self.used_dir, require_real=True
        )
        if resolved.parent != expected_dir:
            raise LibraryPathError("Tracked video is outside its status directory")
        try:
            mode = resolved.stat().st_mode
        except FileNotFoundError as error:
            raise ManagedFileMissingError(f"Managed file does not exist: {resolved}") from error
        if not stat.S_ISREG(mode):
            raise ManagedFileMissingError(f"Managed file does not exist: {resolved}")
        return resolved

    def managed_thumbnail_path(self, relative_path: Path) -> Path:
        if relative_path.is_absolute():
            raise LibraryPathError("Managed thumbnail paths must be relative")
        entry = self.root / relative_path
        if self._is_link(entry):
            raise LibraryPathError("Managed thumbnails cannot be symlinks or junctions")
        resolved = self.resolve_relative_path(relative_path)
        thumbnails_dir = self._managed_directory(self.thumbnails_dir, require_real=True)
        try:
            resolved.relative_to(thumbnails_dir)
        except ValueError as error:
            raise LibraryPathError("Tracked thumbnail is outside the thumbnail directory") from error
        try:
            mode = resolved.stat().st_mode
        except FileNotFoundError:
            raise
        if not stat.S_ISREG(mode):
            raise FileNotFoundError(resolved)
        return resolved

    def move_between(
        self,
        source_relative_path: Path,
        destination_status: str,
        platform: str,
        platform_video_id: str,
        *,
        journal: Path | None = None,
        record_id: int | None = None,
    ) -> Path:
        destination_dir, source_dir = self._move_directories(destination_status)
        source_status = "bank" if destination_status == "used" else "used"
        source = self.managed_video_path(source_relative_path, source_status)
        source_dir = self._managed_directory(source_dir, require_real=True)
        destination_dir = self._managed_directory(destination_dir, require_real=True)
        if source.parent != source_dir:
            raise LibraryPathError("Managed files can move only between Bank and Used")
        if (journal is None) != (record_id is None):
            raise ValueError("Move journal and record id must be provided together")
        source_identity = self._path_identity(source)

        collision_number = 0
        while True:
            candidate = self._collision_candidate(
                source, destination_dir, platform, platform_video_id, collision_number
            )
            if journal is None:
                try:
                    self._move_without_overwrite(source, candidate)
                except FileExistsError:
                    collision_number += 1
                    continue
                return candidate.relative_to(self.root)

            token = uuid4().hex
            reservation = self.temp_dir / f"move-{record_id}-{token}.reserve"
            prepared = self.temp_dir / f"move-{record_id}-{token}.prepared"
            self._write_move_journal(
                journal,
                record_id,
                source_status,
                destination_status,
                source,
                candidate,
                token,
                reservation,
                prepared,
                source_identity,
                None,
                None,
                "pending",
            )
            reservation_identity = self._create_move_reservation(reservation, token)
            self._write_move_journal(
                journal,
                record_id,
                source_status,
                destination_status,
                source,
                candidate,
                token,
                reservation,
                prepared,
                source_identity,
                reservation_identity,
                None,
                "pending",
            )
            prepared_identity: tuple[int, int] | None = None
            try:
                try:
                    os.link(reservation, candidate)
                    owned_identity = reservation_identity
                except OSError as error:
                    if error.errno not in _HARD_LINK_UNSUPPORTED_ERRORS:
                        raise
                    prepared_identity = self._copy_move_reservation(reservation, prepared)
                    self._write_move_journal(
                        journal,
                        record_id,
                        source_status,
                        destination_status,
                        source,
                        candidate,
                        token,
                        reservation,
                        prepared,
                        source_identity,
                        reservation_identity,
                        prepared_identity,
                        "pending",
                    )
                    self._rename_without_overwrite(prepared, candidate)
                    owned_identity = prepared_identity
            except FileExistsError:
                self._write_move_journal(
                    journal,
                    record_id,
                    source_status,
                    destination_status,
                    source,
                    candidate,
                    token,
                    reservation,
                    prepared,
                    source_identity,
                    reservation_identity,
                    prepared_identity,
                    "collision",
                )
                self.finish_move(journal)
                collision_number += 1
                continue
            if self._path_identity(candidate) != owned_identity:
                raise OSError("Move reservation changed before video replace")
            os.replace(source, candidate)
            return candidate.relative_to(self.root)

    def new_move_journal(self, record_id: int) -> Path:
        self._managed_directory(self.temp_dir, require_real=True)
        if record_id < 1:
            raise ValueError("Move journal record id must be positive")
        journal = self.temp_dir / f"move-{record_id}.json"
        if journal.exists():
            raise FileExistsError("A move recovery is already pending for this video")
        return journal

    def move_recovery_pending(self, record_id: int | None) -> bool:
        if record_id is None or record_id < 1:
            return False
        journal = self.temp_dir / f"move-{record_id}.json"
        return journal.exists() or self._is_link(journal)

    def restore_move(
        self,
        destination_relative_path: Path,
        source_relative_path: Path,
        source_status: str,
        *,
        journal: Path,
        record_id: int,
    ) -> Path:
        if source_status not in {"bank", "used"}:
            raise LibraryPathError("Move source status must be Bank or Used")
        destination_status = "used" if source_status == "bank" else "bank"
        destination = self.managed_video_path(destination_relative_path, destination_status)
        source = self._managed_move_path(source_relative_path, source_status)
        source_entry = self.root / source_relative_path
        if source.exists() or self._is_link(source_entry):
            raise FileExistsError("Original move source is no longer available")

        (
            journal_record_id,
            journal_source_status,
            _,
            journal_source,
            journal_destination,
            _,
            _,
            _,
            source_identity,
            _,
            _,
            _,
        ) = self._read_move_journal(journal)
        if (
            journal_record_id != record_id
            or journal_source_status != source_status
            or journal_source != source
            or journal_destination != destination
            or self._path_identity(destination) != source_identity
        ):
            raise LibraryPathError("Move rollback does not match its journal")
        os.replace(destination, source)
        return source.relative_to(self.root)

    def finish_move(self, journal: Path) -> None:
        self._validate_move_journal_path(journal)
        if not journal.exists():
            return
        (
            _,
            _,
            _,
            _,
            _,
            token,
            reservation,
            prepared,
            _,
            reservation_identity,
            prepared_identity,
            _,
        ) = self._read_move_journal(journal)
        self._remove_move_marker(prepared, token, prepared_identity)
        self._remove_move_marker(reservation, token, reservation_identity)
        journal.unlink(missing_ok=True)

    def recover_move_journals(
        self,
        state_for: Callable[[int], tuple[str | None, str | None]],
        tracked_owners_for: Callable[[Path], set[int]],
    ) -> None:
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        for journal in temp_dir.glob("move-*.json"):
            try:
                (
                    record_id,
                    source_status,
                    destination_status,
                    source,
                    destination,
                    token,
                    reservation,
                    prepared,
                    source_identity,
                    reservation_identity,
                    prepared_identity,
                    destination_state,
                ) = self._read_move_journal(journal)
                status, tracked_value = state_for(record_id)
                if status not in {source_status, destination_status} or not tracked_value:
                    raise ValueError("record state does not match move journal")
                tracked = self._managed_move_path(Path(tracked_value), status)
                expected = source if status == source_status else destination
                if tracked != expected:
                    raise ValueError("tracked path does not match move journal")
                for path in (source, destination):
                    if path.exists():
                        other_owners = tracked_owners_for(path) - {record_id}
                        if other_owners:
                            raise ValueError(
                                f"move path is tracked by another video: {min(other_owners)}"
                            )
                source_exists = source.exists()
                if source_exists and self._path_identity(source) != source_identity:
                    raise ValueError("source identity does not match move journal")
                destination_identity = (
                    self._path_identity(destination) if destination.exists() else None
                )
                owned_reservation_identities = {
                    identity
                    for identity in (reservation_identity, prepared_identity)
                    if identity is not None
                }
                if status == destination_status:
                    if (
                        destination_identity != source_identity
                        or source_exists
                    ):
                        raise ValueError("committed move files do not match move journal")
                elif source_exists:
                    if destination_identity in owned_reservation_identities:
                        destination.unlink()
                    elif destination.exists() and not (
                        destination_state == "collision"
                        or reservation.exists()
                        or prepared.exists()
                        or (reservation_identity is None and prepared_identity is None)
                    ):
                        raise ValueError("destination identity does not match move journal")
                elif destination_identity == source_identity:
                    os.replace(destination, source)
                else:
                    raise ValueError("move files do not match move journal")
                allow_incomplete_markers = (
                    status == source_status
                    and source_exists
                    and destination_identity is None
                    and destination_state == "pending"
                )
                self._remove_move_marker(
                    prepared,
                    token,
                    prepared_identity,
                    allow_incomplete=(
                        allow_incomplete_markers and prepared_identity is None
                    ),
                )
                self._remove_move_marker(
                    reservation,
                    token,
                    reservation_identity,
                    allow_incomplete=(
                        allow_incomplete_markers and reservation_identity is None
                    ),
                )
                journal.unlink(missing_ok=True)
            except Exception as error:
                raise LibraryInitializationError(
                    f"Move journal '{journal}' could not be recovered: {error}"
                ) from error

    def place_completed(
        self,
        source_path: Path,
        filename: str,
        platform: str,
        platform_video_id: str,
        *,
        record_id: int | None = None,
    ) -> Path:
        """Move a completed regular file from managed temp into Bank without overwrite."""
        source_entry = source_path.absolute()
        if self._is_link(source_entry):
            raise LibraryPathError("Completed source files cannot be symlinks or junctions")
        source = source_entry.resolve()
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        try:
            source.relative_to(temp_dir)
        except ValueError as error:
            raise LibraryPathError("Completed files must come from managed temp") from error
        if not source.is_file():
            raise ManagedFileMissingError(f"Managed file does not exist: {source}")
        destination_dir = self._managed_directory(self.bank_dir, require_real=True)
        if not filename or Path(filename).name != filename:
            raise LibraryPathError("Completed destination filename must be one plain filename")
        source_identity = self._path_identity(source)
        while True:
            token = uuid4().hex
            candidate = destination_dir / self._attempt_filename(filename, token)
            try:
                with candidate.open("xb") as reservation:
                    reservation.flush()
                    os.fsync(reservation.fileno())
                    stat = os.fstat(reservation.fileno())
                    reservation_identity = (stat.st_dev, stat.st_ino)
                break
            except FileExistsError:
                continue
        journal = source.parent / "placement.json" if record_id is not None else None
        if journal is not None:
            try:
                self._write_placement_journal(
                    journal,
                    record_id,
                    source,
                    candidate,
                    token,
                    source_identity,
                    reservation_identity,
                )
            except Exception as journal_error:
                try:
                    if self._path_identity(candidate) == reservation_identity:
                        candidate.unlink()
                except Exception as cleanup_error:
                    raise LibraryMoveRollbackError(
                        f"Placement journal failed ({journal_error}); reservation cleanup failed ({cleanup_error})"
                    ) from journal_error
                raise
        self._replace_reserved_source(source, candidate, reservation_identity)
        return candidate.relative_to(self.root)

    @staticmethod
    def finish_placement(job_dir: Path) -> None:
        """Remove a placement journal after its database handoff is resolved."""
        (job_dir / "placement.json").unlink(missing_ok=True)

    def recover_orphan_reservations(
        self, tracked_owners_for: Callable[[Path], set[int]]
    ) -> None:
        """Remove empty attempt reservations that have neither journal nor DB ownership."""
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        bank_dir = self._managed_directory(self.bank_dir, require_real=True)
        journal_finals: list[Path] = []
        for journal in temp_dir.glob("*/placement.json"):
            try:
                _, _, final, _, _ = self._read_attempt_placement(
                    journal, temp_dir, bank_dir
                )
            except Exception:
                continue
            journal_finals.append(final)

        for candidate in bank_dir.iterdir():
            if _PLACEMENT_SUFFIX.search(candidate.name) is None:
                continue
            try:
                if self._is_link(candidate):
                    raise LibraryInitializationError(
                        "Attempt reservation cannot be a symlink or junction"
                    )
                if not candidate.is_file() or candidate.stat().st_size != 0:
                    continue
                if tracked_owners_for(candidate):
                    continue
                if any(
                    self.managed_paths_match(candidate, final)
                    for final in journal_finals
                ):
                    continue
                candidate.unlink()
            except LibraryInitializationError:
                raise
            except OSError as error:
                raise LibraryInitializationError(
                    f"Attempt reservation '{candidate}' could not be recovered: {error}"
                ) from error

    def recover_attempt_placements(
        self,
        state_for: Callable[[int], tuple[str | None, str | None]],
        tracked_owners_for: Callable[[Path], set[int]],
    ) -> None:
        """Resolve attempt-owned Bank moves whose database handoff was interrupted."""
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        bank_dir = self._managed_directory(self.bank_dir, require_real=True)
        for journal in temp_dir.glob("*/placement.json"):
            try:
                (
                    record_id,
                    source,
                    final,
                    source_identity,
                    reservation_identity,
                ) = self._read_attempt_placement(
                    journal, temp_dir, bank_dir
                )
            except Exception as error:
                raise LibraryInitializationError(
                    f"Attempt placement journal '{journal}' is invalid: {error}"
                ) from error
            status, tracked_value = state_for(record_id)
            tracked = self.resolve_relative_path(Path(tracked_value)) if tracked_value else None
            if tracked is not None and tracked.parent != bank_dir:
                raise LibraryInitializationError(
                    f"Tracked placement for video {record_id} is outside Bank"
                )
            tracked_matches = (
                tracked is not None and self.managed_paths_match(tracked, final)
            )
            owners = tracked_owners_for(final)
            other_owners = owners - {record_id}
            if other_owners:
                raise LibraryInitializationError(
                    f"Attempt final is tracked by another video: {min(other_owners)}"
                )
            if owners and not (status == "bank" and tracked_matches):
                raise LibraryInitializationError(
                    f"Attempt final is still tracked by video {record_id}"
                )
            if status == "bank" and tracked_matches:
                journal.unlink(missing_ok=True)
                continue
            if final.exists():
                try:
                    final_identity = self._path_identity(final)
                except OSError as error:
                    raise LibraryInitializationError(
                        f"Attempt final identity could not be read: {error}"
                    ) from error
                if final_identity not in {source_identity, reservation_identity}:
                    raise LibraryInitializationError(
                        "Attempt final identity does not match its journal"
                    )
                if source.exists():
                    final.unlink()
                else:
                    self._move_without_overwrite(final, source)
            journal.unlink(missing_ok=True)

    def return_completed_to_temp(self, source_relative_path: Path, destination: Path) -> None:
        """Roll an uncommitted Bank placement back into its managed job directory."""
        source = self.resolve_relative_path(source_relative_path)
        source_entry = self.root / source_relative_path
        bank_dir = self._managed_directory(self.bank_dir, require_real=True)
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        destination = destination.absolute()
        try:
            destination.parent.resolve(strict=True).relative_to(temp_dir)
        except (FileNotFoundError, ValueError) as error:
            raise LibraryPathError("Rollback destination must be inside managed temp") from error
        if self._is_link(source_entry) or self._is_link(destination):
            raise LibraryPathError("Rollback files cannot be symlinks or junctions")
        if source.parent != bank_dir or not source.is_file():
            raise ManagedFileMissingError(f"Managed Bank file does not exist: {source}")
        self._move_without_overwrite(source, destination)

    def _write_placement_journal(
        self,
        journal: Path,
        record_id: int | None,
        source: Path,
        final: Path,
        token: str,
        source_identity: tuple[int, int],
        reservation_identity: tuple[int, int],
    ) -> None:
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=journal.parent, delete=False
            ) as file:
                temporary = Path(file.name)
                json.dump(
                    {
                        "record_id": record_id,
                        "source_path": str(source.relative_to(self.root)),
                        "final_path": str(final.relative_to(self.root)),
                        "placement_token": token,
                        "source_identity": list(source_identity),
                        "reservation_identity": list(reservation_identity),
                    },
                    file,
                )
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, journal)
        except Exception:
            if temporary is not None:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
            raise

    def _write_move_journal(
        self,
        journal: Path,
        record_id: int | None,
        source_status: str,
        destination_status: str,
        source: Path,
        destination: Path,
        token: str,
        reservation: Path,
        prepared: Path,
        source_identity: tuple[int, int],
        reservation_identity: tuple[int, int] | None,
        prepared_identity: tuple[int, int] | None,
        destination_state: str,
    ) -> None:
        self._validate_move_journal_path(journal)
        if record_id is None:
            raise ValueError("Move journal record id is required")
        if journal.name != f"move-{record_id}.json":
            raise LibraryPathError("Move journal does not belong to its record")
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=journal.parent, delete=False
            ) as file:
                temporary = Path(file.name)
                json.dump(
                    {
                        "record_id": record_id,
                        "source_status": source_status,
                        "destination_status": destination_status,
                        "source_path": str(source.relative_to(self.root)),
                        "destination_path": str(destination.relative_to(self.root)),
                        "move_token": token,
                        "reservation_path": str(reservation.relative_to(self.root)),
                        "prepared_path": str(prepared.relative_to(self.root)),
                        "source_identity": list(source_identity),
                        "reservation_identity": (
                            list(reservation_identity)
                            if reservation_identity is not None
                            else None
                        ),
                        "prepared_identity": (
                            list(prepared_identity) if prepared_identity is not None else None
                        ),
                        "destination_state": destination_state,
                    },
                    file,
                )
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, journal)
        except Exception:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise

    def _read_move_journal(
        self, journal: Path
    ) -> tuple[
        int,
        str,
        str,
        Path,
        Path,
        str,
        Path,
        Path,
        tuple[int, int],
        tuple[int, int] | None,
        tuple[int, int] | None,
        str,
    ]:
        data = json.loads(journal.read_text(encoding="utf-8"))
        if set(data) != {
            "record_id",
            "source_status",
            "destination_status",
            "source_path",
            "destination_path",
            "move_token",
            "reservation_path",
            "prepared_path",
            "source_identity",
            "reservation_identity",
            "prepared_identity",
            "destination_state",
        }:
            raise ValueError("move journal schema is not supported")
        source_status = str(data["source_status"])
        destination_status = str(data["destination_status"])
        if {source_status, destination_status} != {"bank", "used"}:
            raise ValueError("move journal statuses are invalid")
        source = self._managed_move_path(Path(data["source_path"]), source_status)
        destination = self._managed_move_path(
            Path(data["destination_path"]), destination_status
        )
        record_id = data["record_id"]
        if not isinstance(record_id, int) or isinstance(record_id, bool) or record_id < 1:
            raise ValueError("move journal record id is invalid")
        token = str(data["move_token"])
        if re.fullmatch(r"[0-9a-f]{32}", token) is None:
            raise ValueError("move journal token is invalid")
        reservation = self._move_marker_path(
            Path(data["reservation_path"]), record_id, token, "reserve"
        )
        prepared = self._move_marker_path(
            Path(data["prepared_path"]), record_id, token, "prepared"
        )
        reservation_value = data["reservation_identity"]
        reservation_identity = (
            None if reservation_value is None else self._read_identity(reservation_value)
        )
        prepared_value = data["prepared_identity"]
        prepared_identity = (
            None if prepared_value is None else self._read_identity(prepared_value)
        )
        destination_state = str(data["destination_state"])
        if destination_state not in {"pending", "collision"}:
            raise ValueError("move journal destination state is invalid")
        return (
            record_id,
            source_status,
            destination_status,
            source,
            destination,
            token,
            reservation,
            prepared,
            self._read_identity(data["source_identity"]),
            reservation_identity,
            prepared_identity,
            destination_state,
        )

    def _validate_move_journal_path(self, journal: Path) -> None:
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        if journal.parent.resolve(strict=True) != temp_dir or not re.fullmatch(
            r"move-(?:[1-9][0-9]*|[0-9a-f]{32})\.json", journal.name
        ):
            raise LibraryPathError("Move journal is outside managed temp")

    def _managed_move_path(self, relative_path: Path, status: str) -> Path:
        if relative_path.is_absolute():
            raise LibraryPathError("Move journal paths must be relative")
        entry = self.root / relative_path
        if self._is_link(entry):
            raise LibraryPathError("Move journal paths cannot be symlinks or junctions")
        resolved = self.resolve_relative_path(relative_path)
        expected_dir = self._managed_directory(
            self.bank_dir if status == "bank" else self.used_dir, require_real=True
        )
        if resolved.parent != expected_dir:
            raise LibraryPathError("Move journal path is outside its status directory")
        return resolved

    def _move_marker_path(
        self, relative_path: Path, record_id: int, token: str, suffix: str
    ) -> Path:
        if relative_path.is_absolute():
            raise LibraryPathError("Move marker paths must be relative")
        entry = self.root / relative_path
        if self._is_link(entry):
            raise LibraryPathError("Move markers cannot be symlinks or junctions")
        marker = self.resolve_relative_path(relative_path)
        temp_dir = self._managed_directory(self.temp_dir, require_real=True)
        if marker.parent != temp_dir or marker.name != f"move-{record_id}-{token}.{suffix}":
            raise LibraryPathError("Move marker is outside managed temp")
        return marker

    def _read_attempt_placement(
        self, journal: Path, temp_dir: Path, bank_dir: Path
    ) -> tuple[int, Path, Path, tuple[int, int], tuple[int, int]]:
        data = json.loads(journal.read_text(encoding="utf-8"))
        if set(data) != {
            "record_id",
            "source_path",
            "final_path",
            "placement_token",
            "source_identity",
            "reservation_identity",
        }:
            raise ValueError("placement journal schema is not supported")
        token = str(data["placement_token"])
        source_relative = Path(data["source_path"])
        final_relative = Path(data["final_path"])
        source_entry = self.root / source_relative
        final_entry = self.root / final_relative
        if self._is_link(source_entry) or self._is_link(final_entry):
            raise ValueError("placement paths cannot be symlinks or junctions")
        source = self.resolve_relative_path(source_relative)
        final = self.resolve_relative_path(final_relative)
        source.relative_to(temp_dir)
        match = _PLACEMENT_SUFFIX.search(final.name)
        if final.parent != bank_dir or match is None or match.group(1) != token:
            raise ValueError("placement token does not own final path")
        source_identity = self._read_identity(data["source_identity"])
        reservation_identity = self._read_identity(data["reservation_identity"])
        return int(data["record_id"]), source, final, source_identity, reservation_identity

    @staticmethod
    def _read_identity(value: object) -> tuple[int, int]:
        if (
            not isinstance(value, list)
            or len(value) != 2
            or any(not isinstance(item, int) or isinstance(item, bool) for item in value)
        ):
            raise ValueError("placement identity is invalid")
        return value[0], value[1]

    @staticmethod
    def _path_identity(path: Path) -> tuple[int, int]:
        stat = path.stat(follow_symlinks=False)
        return stat.st_dev, stat.st_ino

    @staticmethod
    def _create_move_reservation(path: Path, token: str) -> tuple[int, int]:
        with path.open("xb") as marker:
            marker.write(token.encode("ascii"))
            marker.flush()
            os.fsync(marker.fileno())
            marker_stat = os.fstat(marker.fileno())
        return marker_stat.st_dev, marker_stat.st_ino

    @staticmethod
    def _copy_move_reservation(source: Path, destination: Path) -> tuple[int, int]:
        with source.open("rb") as source_file, destination.open("xb") as destination_file:
            shutil.copyfileobj(source_file, destination_file)
            destination_file.flush()
            os.fsync(destination_file.fileno())
            destination_stat = os.fstat(destination_file.fileno())
        return destination_stat.st_dev, destination_stat.st_ino

    def _remove_move_marker(
        self,
        marker: Path,
        token: str,
        expected_identity: tuple[int, int] | None,
        *,
        allow_incomplete: bool = False,
    ) -> None:
        try:
            marker_stat = marker.stat(follow_symlinks=False)
        except FileNotFoundError:
            return
        if self._is_link(marker) or not stat.S_ISREG(marker_stat.st_mode):
            raise OSError("Move marker must be a regular file")
        marker_identity = marker_stat.st_dev, marker_stat.st_ino
        if expected_identity is not None:
            if marker_identity != expected_identity:
                raise OSError("Move marker identity does not match its journal")
        elif not allow_incomplete and marker.read_bytes() != token.encode("ascii"):
            raise OSError("Move marker token does not match its journal")
        marker.unlink()

    @staticmethod
    def _rename_without_overwrite(source: Path, destination: Path) -> None:
        if os.name == "nt":
            os.rename(source, destination)
            return
        if hasattr(os, "uname") and os.uname().sysname == "Linux":
            renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
            if renameat2 is None:
                raise OSError(errno.ENOTSUP, "Atomic no-overwrite rename is unavailable")
            renameat2.argtypes = [
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            renameat2.restype = ctypes.c_int
            result = renameat2(
                -100,
                os.fsencode(source),
                -100,
                os.fsencode(destination),
                1,
            )
            if result != 0:
                error_number = ctypes.get_errno()
                raise OSError(error_number, os.strerror(error_number), destination)
            return
        raise OSError(errno.ENOTSUP, "Atomic no-overwrite rename is unavailable")

    def _replace_reserved_source(
        self, source: Path, final: Path, reservation_identity: tuple[int, int]
    ) -> None:
        if self._path_identity(final) != reservation_identity:
            raise LibraryMoveRollbackError("Reserved placement path changed before replace")
        os.replace(source, final)

    @staticmethod
    def managed_paths_match(first: Path, second: Path) -> bool:
        if first == second:
            return True
        if not first.exists() or not second.exists():
            return False
        try:
            return first.samefile(second)
        except OSError as error:
            raise LibraryInitializationError(
                f"Managed file identity comparison failed: {error}"
            ) from error

    def _attempt_filename(self, filename: str, token: str) -> str:
        suffix = f"__lvdl_{token}.mp4"
        stem = self._truncate_utf8(
            Path(filename).stem,
            self.max_filename_length - len(suffix.encode("utf-8")),
        )
        return f"{stem}{suffix}"

    def _collision_candidate(
        self,
        source: Path,
        destination_dir: Path,
        platform: str,
        platform_video_id: str,
        collision_number: int,
    ) -> Path:
        if collision_number == 0:
            return destination_dir / source.name
        extension = source.suffix
        numeric_suffix = "" if collision_number == 1 else f"_{collision_number}"
        content_limit = self.max_filename_length - len(extension.encode("utf-8"))
        identity_limit = content_limit - len(numeric_suffix.encode("utf-8"))
        identity = f"_{self._sanitize_component(platform)}_{self._sanitize_component(platform_video_id)}"
        identity = self._truncate_utf8(identity, identity_limit)
        stem_limit = identity_limit - len(identity.encode("utf-8"))
        stem = self._truncate_utf8(source.stem, stem_limit)
        return destination_dir / f"{stem}{identity}{numeric_suffix}{extension}"

    def _move_without_overwrite(
        self,
        source: Path,
        destination: Path,
        destination_created: Callable[[], None] | None = None,
    ) -> None:
        try:
            # Hard-link first makes destination creation exclusive, so no file is overwritten.
            os.link(source, destination)
        except OSError as error:
            if error.errno not in _HARD_LINK_UNSUPPORTED_ERRORS:
                raise
            self._copy_without_overwrite(source, destination, destination_created)
            return
        try:
            if destination_created is not None:
                destination_created()
        except Exception:
            destination.unlink()
            raise
        self._remove_source_or_rollback(source, destination)

    @staticmethod
    def _copy_without_overwrite(
        source: Path,
        destination: Path,
        destination_created: Callable[[], None] | None = None,
    ) -> None:
        created_destination = False
        completed = False
        try:
            with source.open("rb") as source_file:
                destination_file = destination.open("xb")
                created_destination = True
                with destination_file:
                    shutil.copyfileobj(source_file, destination_file)
                    destination_file.flush()
                    os.fsync(destination_file.fileno())
            try:
                shutil.copystat(source, destination, follow_symlinks=False)
            except OSError:
                pass
            if destination_created is not None:
                destination_created()
            completed = True
        except Exception:
            if created_destination and not completed:
                try:
                    destination.unlink()
                except FileNotFoundError:
                    pass
            raise
        Library._remove_source_or_rollback(source, destination)

    @staticmethod
    def _remove_source_or_rollback(source: Path, destination: Path) -> None:
        try:
            source.unlink()
        except OSError as source_error:
            try:
                destination.unlink()
            except OSError as rollback_error:
                raise LibraryMoveRollbackError(
                    f"Source deletion failed ({source_error}); destination rollback failed ({rollback_error})"
                ) from source_error
            raise

    def _move_directories(self, destination_status: str) -> tuple[Path, Path]:
        if destination_status == "used":
            return self.used_dir, self.bank_dir
        if destination_status == "bank":
            return self.bank_dir, self.used_dir
        raise LibraryPathError("Destination status must be 'bank' or 'used'")

    def _managed_directory(self, directory: Path, *, require_real: bool = False) -> Path:
        resolved = directory.resolve(strict=True)
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise LibraryPathError("Managed directory escapes the library root") from error
        if not resolved.is_dir():
            raise LibraryPathError("Managed library path is not a directory")
        if require_real and self._is_link(directory):
            raise LibraryPathError("Bank and Used must be real directories, not symlinks or junctions")
        return resolved

    @staticmethod
    def _is_link(path: Path) -> bool:
        return path.is_symlink() or path.is_junction()

    @staticmethod
    def _sanitize_component(value: str) -> str:
        value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value)
        value = re.sub(r"\s+", " ", value).strip(". ")
        return value

    @staticmethod
    def _truncate_utf8(value: str, byte_limit: int) -> str:
        result: list[str] = []
        used = 0
        for character in value:
            character_bytes = len(character.encode("utf-8"))
            if used + character_bytes > byte_limit:
                break
            result.append(character)
            used += character_bytes
        return "".join(result)


_HARD_LINK_UNSUPPORTED_ERRORS = frozenset(
    {errno.EPERM, errno.EACCES, errno.EXDEV, errno.EOPNOTSUPP, errno.ENOTSUP}
)
