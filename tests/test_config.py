from pathlib import Path

import pytest

from app.config import Settings


def test_from_env_derives_library_paths_from_configured_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBRARY_ROOT", "/mnt/videos")
    monkeypatch.setenv("LIBRARY_DISPLAY_ROOT", r"C:\Video Library")
    monkeypatch.setenv("APP_PORT", "34567")

    settings = Settings.from_env()

    assert settings.library_root == Path("/mnt/videos")
    assert settings.library_display_root == r"C:\Video Library"
    assert settings.app_port == 34567
    assert settings.bank_dir == Path("/mnt/videos/Bank")
    assert settings.used_dir == Path("/mnt/videos/Used")
    assert settings.metadata_dir == Path("/mnt/videos/.downloader")
    assert settings.thumbnails_dir == Path("/mnt/videos/.downloader/thumbnails")
    assert settings.temp_dir == Path("/mnt/videos/.downloader/tmp")


def test_settings_are_immutable() -> None:
    settings = Settings.from_env()

    with pytest.raises(AttributeError):
        settings.app_port = 9000
