import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parents[1]


def copy_setup_project(destination: Path) -> Path:
    script = destination / "setup.ps1"
    shutil.copy(PROJECT_ROOT / "setup.ps1", script)
    shutil.copy(PROJECT_ROOT / "compose.yaml", destination / "compose.yaml")
    return script


def run_setup(
    script: Path,
    library_root: Path,
    *extra_args: str,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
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
            *extra_args,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


def test_setup_writes_env_without_docker_or_browser(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"

    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

    assert result.returncode == 0, result.stderr
    assert library_root.is_dir()
    normalized_root = str(library_root).replace("\\", "/")
    assert (script.parent / ".env").read_text(encoding="utf-8") == (
        f"LIBRARY_ROOT='{normalized_root}'\nAPP_PORT=23456\n"
    )


def test_setup_preserves_non_ascii_library_paths(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library \u6771"

    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

    assert result.returncode == 0, result.stderr
    normalized_root = str(library_root).replace("\\", "/")
    assert (script.parent / ".env").read_text(encoding="utf-8") == (
        f"LIBRARY_ROOT='{normalized_root}'\nAPP_PORT=23456\n"
    )


def test_setup_serializes_compose_special_characters(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video $Archive" / "A # B" / "O'Brien"

    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

    assert result.returncode == 0, result.stderr
    normalized_root = str(library_root).replace("\\", "/")
    escaped_root = normalized_root.replace("'", "\\'")
    assert (script.parent / ".env").read_text(encoding="utf-8") == (
        f"LIBRARY_ROOT='{escaped_root}'\nAPP_PORT=23456\n"
    )
    if not shutil.which("docker"):
        pytest.skip("Docker CLI is unavailable")

    env = os.environ.copy()
    env.pop("LIBRARY_ROOT", None)
    env.pop("APP_PORT", None)
    compose = subprocess.run(
        ["docker", "compose", "-f", "compose.yaml", "--project-directory", ".", "config", "--format", "json"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert compose.returncode == 0, compose.stderr
    source = json.loads(compose.stdout)["services"]["app"]["volumes"][0]["source"]
    # Compose emits literal dollar signs as escaped dollars in canonical config.
    assert source.replace("$$", "$") == normalized_root


def test_setup_stops_after_docker_compose_failure(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "docker.cmd").write_text("@echo off\r\nexit /b 37\r\n", encoding="ascii")
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    started = time.monotonic()
    try:
        result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)
    except subprocess.TimeoutExpired:
        pytest.fail("setup did not stop after Docker Compose failed")

    assert time.monotonic() - started < 10
    assert result.returncode != 0
    assert "Docker Compose failed with exit code 37" in result.stderr
