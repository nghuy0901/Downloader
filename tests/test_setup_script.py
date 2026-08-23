import shutil
import subprocess
from pathlib import Path


def test_setup_writes_env_without_docker_or_browser(tmp_path: Path) -> None:
    script = tmp_path / "setup.ps1"
    shutil.copy(Path(__file__).parents[1] / "setup.ps1", script)
    library_root = tmp_path / "Video Library"

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-LibraryRoot",
            str(library_root),
            "-AppPort",
            "23456",
            "-SkipDocker",
            "-SkipBrowser",
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert library_root.is_dir()
    normalized_root = str(library_root).replace("\\", "/")
    assert (script.parent / ".env").read_text(encoding="utf-8") == (
        f"LIBRARY_ROOT={normalized_root}\nAPP_PORT=23456\n"
    )


def test_setup_preserves_non_ascii_library_paths(tmp_path: Path) -> None:
    script = tmp_path / "setup.ps1"
    shutil.copy(Path(__file__).parents[1] / "setup.ps1", script)
    library_root = tmp_path / "Video Library \u6771"

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-LibraryRoot",
            str(library_root),
            "-AppPort",
            "23456",
            "-SkipDocker",
            "-SkipBrowser",
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    normalized_root = str(library_root).replace("\\", "/")
    assert (script.parent / ".env").read_text(encoding="utf-8") == (
        f"LIBRARY_ROOT={normalized_root}\nAPP_PORT=23456\n"
    )
