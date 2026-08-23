"""Filesystem boundaries for the managed video library."""

import os
import re
import tempfile
from pathlib import Path


class LibraryInitializationError(RuntimeError):
    """The selected library root cannot be prepared for use."""


class LibraryPathError(ValueError):
    """A caller supplied a path outside the managed library."""


class ManagedFileMissingError(FileNotFoundError):
    """A tracked file was absent before it could be moved."""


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
            for directory in (
                self.bank_dir,
                self.used_dir,
                self.metadata_dir,
                self.thumbnails_dir,
                self.temp_dir,
            ):
                directory.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=directory, prefix=".write-check-", delete=True):
                    pass
        except OSError as error:
            raise LibraryInitializationError(
                f"Library root '{self.root}' cannot be prepared for writing: {error}"
            ) from error

    def safe_filename(self, platform: str, platform_video_id: str, title: str) -> str:
        prefix = f"{self._sanitize_component(platform)}_{self._sanitize_component(platform_video_id)}"
        safe_title = self._sanitize_component(title) or "video"
        base = f"{prefix}_{safe_title}".rstrip(". ")
        return f"{base[: self.max_filename_length - len('.mp4')].rstrip('. ')}.mp4"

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
        destination_dir, source_dir = self._move_directories(destination_status)
        if source.parent != source_dir:
            raise LibraryPathError("Managed files can move only between Bank and Used")
        if not source.is_file():
            raise ManagedFileMissingError(f"Managed file does not exist: {source}")

        destination = destination_dir / source.name
        collision_stem = (
            f"{source.stem}_{self._sanitize_component(platform)}_"
            f"{self._sanitize_component(platform_video_id)}"
        )
        suffix = 1
        while True:
            if suffix == 1:
                candidate = destination
            else:
                number_suffix = "" if suffix == 2 else f"_{suffix - 1}"
                candidate = destination_dir / f"{collision_stem}{number_suffix}{source.suffix}"
            try:
                # Hard-link first makes destination creation exclusive, so no file is overwritten.
                os.link(source, candidate)
            except FileExistsError:
                suffix += 1
                continue
            source.unlink()
            return candidate

    def _move_directories(self, destination_status: str) -> tuple[Path, Path]:
        if destination_status == "used":
            return self.used_dir, self.bank_dir
        if destination_status == "bank":
            return self.bank_dir, self.used_dir
        raise LibraryPathError("Destination status must be 'bank' or 'used'")

    @staticmethod
    def _sanitize_component(value: str) -> str:
        value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value)
        value = re.sub(r"\s+", " ", value).strip(". ")
        return value
