import json
import os
import re
import shutil
import socket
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
    app_port: int = 23456,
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
            str(app_port),
            *extra_args,
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=timeout,
    )


def read_app_port(script: Path) -> int:
    match = re.search(
        r"^APP_PORT=(\d+)$",
        (script.parent / ".env").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match is not None
    return int(match.group(1))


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


def test_setup_chooses_a_free_random_port_in_the_supported_range(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"

    result = run_setup(
        script, library_root, "-SkipDocker", "-SkipBrowser", app_port=0
    )

    assert result.returncode == 0, result.stderr
    selected_port = read_app_port(script)
    assert 20000 <= selected_port <= 60000
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", selected_port))


def test_setup_reuses_the_generated_port_on_later_runs(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"

    first = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser", app_port=0)
    first_port = read_app_port(script)
    second = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser", app_port=0)

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert read_app_port(script) == first_port


def test_setup_keeps_an_explicit_port(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"

    first = run_setup(
        script, library_root, "-SkipDocker", "-SkipBrowser", app_port=34567
    )
    second = run_setup(
        script, library_root, "-SkipDocker", "-SkipBrowser", app_port=34567
    )

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert read_app_port(script) == 34567


def test_setup_reports_the_selected_local_url(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"

    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

    assert result.returncode == 0, result.stderr
    assert "Địa chỉ ứng dụng: http://127.0.0.1:23456" in result.stdout


def test_setup_rejects_a_file_as_library_root_in_vietnamese(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "not-a-folder"
    library_root.write_text("file", encoding="utf-8")

    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

    assert result.returncode != 0
    assert "Thư mục thư viện phải là một thư mục" in result.stderr


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL test")
def test_setup_reports_a_vietnamese_error_for_a_non_writable_library(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "read-only-library"
    library_root.mkdir()
    sid = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    deny = subprocess.run(
        ["icacls", str(library_root), "/deny", f"*{sid}:(W)"],
        check=False,
        capture_output=True,
        text=True,
    )
    if deny.returncode != 0:
        pytest.skip(f"Không thể tạo ACL chỉ đọc: {deny.stderr.strip()}")

    try:
        permission_probe = library_root / "permission-check"
        try:
            permission_probe.write_text("probe", encoding="utf-8")
        except OSError:
            pass
        else:
            permission_probe.unlink()
            pytest.skip("ACL của môi trường không chặn quyền ghi")

        result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

        assert result.returncode != 0
        assert "Không thể ghi vào thư mục thư viện" in result.stderr
    finally:
        restore = subprocess.run(
            ["icacls", str(library_root), "/remove:d", f"*{sid}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if restore.returncode != 0:
            subprocess.run(
                ["icacls", str(library_root), "/reset"],
                check=True,
                capture_output=True,
                text=True,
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


def test_compose_binds_only_to_localhost_and_restarts_unless_stopped(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Video Library"
    result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")
    assert result.returncode == 0, result.stderr
    if not shutil.which("docker"):
        pytest.skip("Docker CLI is unavailable")

    compose = subprocess.run(
        ["docker", "compose", "-f", "compose.yaml", "--project-directory", ".", "config", "--format", "json"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert compose.returncode == 0, compose.stderr
    service = json.loads(compose.stdout)["services"]["app"]
    assert service["ports"] == [
        {
            "mode": "ingress",
            "target": 8000,
            "published": "23456",
            "protocol": "tcp",
            "host_ip": "127.0.0.1",
        }
    ]
    assert service["restart"] == "unless-stopped"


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
    assert "Docker Compose thất bại với mã lỗi 37" in result.stderr
