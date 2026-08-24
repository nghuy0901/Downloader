"""Configuration loaded from the process environment."""

from dataclasses import dataclass
from os import getenv
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    library_root: Path
    app_port: int
    bank_dir: Path
    used_dir: Path
    metadata_dir: Path
    thumbnails_dir: Path
    temp_dir: Path
    library_display_root: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        library_root = Path(getenv("LIBRARY_ROOT", "/library"))
        metadata_dir = library_root / ".downloader"
        return cls(
            library_root=library_root,
            app_port=int(getenv("APP_PORT", "8000")),
            bank_dir=library_root / "Bank",
            used_dir=library_root / "Used",
            metadata_dir=metadata_dir,
            thumbnails_dir=metadata_dir / "thumbnails",
            temp_dir=metadata_dir / "tmp",
            library_display_root=getenv("LIBRARY_DISPLAY_ROOT") or str(library_root),
        )
