"""Filesystem boundaries for the managed video library."""

import errno
import os
import re
import shutil
import tempfile
from pathlib import Path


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

    def move_between(
        self,
        source_relative_path: Path,
        destination_status: str,
        platform: str,
        platform_video_id: str,
    ) -> Path:
        source = self.resolve_relative_path(source_relative_path)
        source_entry = self.root / source_relative_path
        if self._is_link(source_entry):
            raise LibraryPathError("Managed source files cannot be symlinks or junctions")
        destination_dir, source_dir = self._move_directories(destination_status)
        source_dir = self._managed_directory(source_dir, require_real=True)
        destination_dir = self._managed_directory(destination_dir, require_real=True)
        if source.parent != source_dir:
            raise LibraryPathError("Managed files can move only between Bank and Used")
        if not source.is_file():
            raise ManagedFileMissingError(f"Managed file does not exist: {source}")

        collision_number = 0
        while True:
            candidate = self._collision_candidate(
                source, destination_dir, platform, platform_video_id, collision_number
            )
            try:
                self._move_without_overwrite(source, candidate)
            except FileExistsError:
                collision_number += 1
                continue
            return candidate.relative_to(self.root)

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

    def _move_without_overwrite(self, source: Path, destination: Path) -> None:
        try:
            # Hard-link first makes destination creation exclusive, so no file is overwritten.
            os.link(source, destination)
        except OSError as error:
            if error.errno not in _HARD_LINK_UNSUPPORTED_ERRORS:
                raise
            self._copy_without_overwrite(source, destination)
            return
        self._remove_source_or_rollback(source, destination)

    @staticmethod
    def _copy_without_overwrite(source: Path, destination: Path) -> None:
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
