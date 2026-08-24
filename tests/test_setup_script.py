import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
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


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL test")
def test_setup_fails_in_vietnamese_when_the_permission_probe_cannot_be_deleted(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "no-delete-library"
    library_root.mkdir()
    existing = library_root / "existing.txt"
    existing.write_text("existing", encoding="utf-8")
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
        ["icacls", str(library_root), "/deny", f"*{sid}:(OI)(CI)(D,DC)"],
        check=False,
        capture_output=True,
        text=True,
    )
    if deny.returncode != 0:
        pytest.skip(f"Không thể tạo ACL chặn xóa: {deny.stderr.strip()}")

    try:
        try:
            existing.unlink()
        except OSError:
            pass
        else:
            pytest.skip("ACL của môi trường không chặn quyền xóa")

        result = run_setup(script, library_root, "-SkipDocker", "-SkipBrowser")

        assert result.returncode != 0
        assert "Không thể xóa file kiểm tra quyền ghi" in result.stderr
    finally:
        restore = subprocess.run(
            ["icacls", str(library_root), "/remove:d", f"*{sid}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if restore.returncode != 0:
            subprocess.run(
                ["icacls", str(library_root), "/reset", "/t"],
                check=True,
                capture_output=True,
                text=True,
            )
        for probe in library_root.glob(".downloader-write-*"):
            probe.unlink()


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
    assert service["environment"].get("LIBRARY_DISPLAY_ROOT") == str(library_root).replace("\\", "/")
    assert service["restart"] == "unless-stopped"


@pytest.mark.parametrize(
    ("parent_root_name", "parent_port_name", "parent_root", "parent_port"),
    [
        pytest.param(
            "library_root",
            "app_port",
            "C:/wrong-parent-library",
            "59999",
            id="lowercase-nonempty",
        ),
        pytest.param("LIBRARY_ROOT", "APP_PORT", "", "", id="uppercase-empty"),
    ],
)
@pytest.mark.parametrize(
    "shell",
    [
        pytest.param("powershell", id="windows-powershell"),
        pytest.param(
            "pwsh",
            id="powershell-7",
            marks=pytest.mark.skipif(
                shutil.which("pwsh") is None, reason="PowerShell 7 is unavailable"
            ),
        ),
    ],
)
def test_setup_uses_the_selected_config_instead_of_parent_environment(
    tmp_path: Path,
    parent_root_name: str,
    parent_port_name: str,
    parent_root: str,
    parent_port: str,
    shell: str,
) -> None:
    docker_path = shutil.which("docker")
    if not docker_path:
        pytest.skip("Docker CLI is unavailable")
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    config_output = tmp_path / "compose-config.json"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'"{docker_path}" compose -f "{tmp_path / "compose.yaml"}" '
        f'--project-directory "{tmp_path}" config --format json > "{config_output}"\r\n'
        "exit /b %errorlevel%\r\n",
        encoding="utf-8",
    )

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = None
    for selected_port in range(38421, 60001):
        try:
            server = HTTPServer(("127.0.0.1", selected_port), HealthHandler)
            break
        except OSError:
            continue
    if server is None:
        pytest.skip("Không tìm thấy cổng health trống trong khoảng setup")
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.start()
    env = os.environ.copy()
    env.pop("LIBRARY_ROOT", None)
    env.pop("APP_PORT", None)
    env.update(
        {
            "PATH": f"{fake_bin};{env['PATH']}",
            parent_root_name: parent_root,
            parent_port_name: parent_port,
        }
    )
    command = (
        f"& '{script}' -LibraryRoot '{library_root}' -AppPort {selected_port} -SkipBrowser; "
        "Write-Output ('RESTORED=' + $env:library_root + '|' + $env:app_port)"
    )
    try:
        result = subprocess.run(
            [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join()

    assert result.returncode == 0, result.stderr
    service = json.loads(config_output.read_text(encoding="utf-8"))["services"]["app"]
    normalized_root = str(library_root).replace("\\", "/")
    assert service["volumes"][0]["source"].replace("$$", "$") == normalized_root
    assert service["ports"][0]["published"] == str(selected_port)
    assert f"RESTORED={parent_root}|{parent_port}" in result.stdout


@pytest.mark.parametrize(("cleanup_exit", "expect_rollback"), [(0, True), (41, False)])
def test_setup_cleans_up_after_health_failure_before_deciding_env_rollback(
    tmp_path: Path, cleanup_exit: int, expect_rollback: bool
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    restore_env = tmp_path / "restore.env"
    image_ready = tmp_path / "old-image-ready"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo active-container\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.service\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo running\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Health.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo healthy\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.config-hash\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo old-config-hash\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" config --hash app\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo app old-config-hash\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.Image}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo sha256:old-image\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.Config.Image}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo local-video-downloader-app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" up -d --build\" >nul\r\n"
        "if not errorlevel 1 exit /b 0\r\n"
        "echo %*|findstr /c:\"down --remove-orphans\" >nul\r\n"
        f"if not errorlevel 1 exit /b {cleanup_exit}\r\n"
        "echo %*|findstr /c:\"image tag sha256:old-image local-video-downloader-app\" >nul\r\n"
        f'if not errorlevel 1 echo ready>"{image_ready}"\r\n'
        "echo %*|findstr /c:\" up -d\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  if exist "{image_ready}" copy /y "{env_path}" "{restore_env}" >nul\r\n'
        ")\r\n"
        "exit /b 0\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"
    command = (
        "$script:dateCalls = 0; "
        "function Get-Date { $script:dateCalls++; "
        "if ($script:dateCalls -eq 1) { [datetime]'2026-01-01T00:00:00' } "
        "else { [datetime]'2026-01-01T00:03:00' } }; "
        "function Invoke-WebRequest { throw 'offline' }; "
        "function Start-Sleep {}; "
        f"& '{script}' -LibraryRoot '{library_root}' -AppPort 34567 -SkipBrowser"
    )

    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=10,
    )

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "com.docker.compose.service" in commands[1]
    assert "{{.State.Status}} active-container" in commands[2]
    assert "com.docker.compose.config-hash" in commands[3]
    assert commands[4].endswith(" config --hash app")
    assert "inspect --format {{.Image}} active-container" in commands[5]
    assert "inspect --format {{.Config.Image}} active-container" in commands[6]
    assert commands[7].endswith(" up -d --build")
    assert any(command.endswith(" ps") for command in commands)
    assert any(" logs --tail 50 app" in command for command in commands)
    selected_env = (
        f"LIBRARY_ROOT='{str(library_root).replace('\\', '/')}'\nAPP_PORT=34567\n"
    )
    if expect_rollback:
        assert commands[-7].endswith(" down --remove-orphans")
        assert commands[-6].endswith(
            "image tag sha256:old-image local-video-downloader-app"
        )
        assert commands[-5].endswith(" up -d --wait --wait-timeout 120")
        assert commands[-4].endswith(" ps -a -q --orphans")
        assert "com.docker.compose.service" in commands[-3]
        assert "{{.State.Status}} active-container" in commands[-2]
        assert "{{.State.Health.Status}} active-container" in commands[-1]
        assert "Ứng dụng không khởi động thành công" in result.stderr
        assert env_path.read_text(encoding="utf-8") == previous_env
        assert restore_env.read_text(encoding="utf-8") == previous_env
    else:
        assert commands[-1].endswith(" down --remove-orphans")
        assert "Ứng dụng không khởi động thành công" in result.stderr
        assert "Dọn container thất bại với mã lỗi 41" in result.stderr
        assert env_path.read_text(encoding="utf-8") == selected_env
        assert not restore_env.exists()


@pytest.mark.parametrize(
    "previous_env",
    [None, "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"],
)
def test_setup_rolls_back_env_after_docker_compose_failure(
    tmp_path: Path, previous_env: str | None
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    if previous_env is not None:
        env_path.write_text(previous_env, encoding="utf-8")
    library_root = tmp_path / "Video Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 exit /b 0\r\n"
        "echo %*|findstr /c:\"down --remove-orphans\" >nul\r\n"
        "if not errorlevel 1 exit /b 0\r\n"
        "echo %*|findstr /c:\" up -d --build\" >nul\r\n"
        "if not errorlevel 1 exit /b 37\r\n"
        "exit /b 99\r\n",
        encoding="ascii",
    )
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
    if previous_env is None:
        assert not env_path.exists()
    else:
        assert env_path.read_text(encoding="utf-8") == previous_env


@pytest.mark.parametrize(("cleanup_exit", "expect_rollback"), [(0, True), (41, False)])
def test_setup_cleans_up_partial_deployment_after_compose_up_failure(
    tmp_path: Path, cleanup_exit: int, expect_rollback: bool
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    partial_resource = tmp_path / "partial-resource"
    cleanup_env = tmp_path / "cleanup.env"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 exit /b 0\r\n"
        "echo %*|findstr /c:\" up -d --build\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  echo partial>"{partial_resource}"\r\n'
        "  exit /b 37\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" down --remove-orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  copy /y "{env_path}" "{cleanup_env}" >nul\r\n'
        f"  if {cleanup_exit} equ 0 del \"{partial_resource}\"\r\n"
        f"  exit /b {cleanup_exit}\r\n"
        ")\r\n"
        "exit /b 99\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 3
    assert commands[0].endswith(" ps -a -q --orphans")
    assert commands[1].endswith(" up -d --build")
    assert commands[2].endswith(" down --remove-orphans")
    selected_env = (
        f"LIBRARY_ROOT='{str(library_root).replace('\\', '/')}'\nAPP_PORT=23456\n"
    )
    assert cleanup_env.read_text(encoding="utf-8") == selected_env
    if expect_rollback:
        assert not partial_resource.exists()
        assert "Docker Compose thất bại với mã lỗi 37" in result.stderr
        assert env_path.read_text(encoding="utf-8") == previous_env
    else:
        assert partial_resource.exists()
        assert "Docker Compose thất bại với mã lỗi 37" in result.stderr
        assert "Dọn container thất bại với mã lỗi 41" in result.stderr
        assert env_path.read_text(encoding="utf-8") == selected_env


@pytest.mark.parametrize(
    (
        "restore_exit",
        "second_cleanup_exit",
        "restored_service",
        "restored_service_exit",
        "restored_state",
        "restored_health",
        "expect_restored",
        "expected_command_count",
    ),
    [
        pytest.param(0, 0, "app", 0, "running", "healthy", True, 15, id="healthy"),
        pytest.param(43, 0, None, 0, None, None, False, 12, id="command-failure"),
        pytest.param(43, 47, None, 0, None, None, False, 12, id="cleanup-failure"),
        pytest.param(0, 0, "app", 0, "exited", None, False, 15, id="exited"),
        pytest.param(0, 0, "app", 0, "running", "unhealthy", False, 16, id="unhealthy"),
        pytest.param(0, 0, "app", 0, "running", None, False, 16, id="missing-health"),
        pytest.param(0, 0, "helper", 0, "running", "healthy", False, 14, id="wrong-service"),
        pytest.param(0, 0, None, 0, "running", "healthy", False, 14, id="missing-service"),
        pytest.param(0, 0, None, 44, "running", "healthy", False, 14, id="service-inspect-failure"),
    ],
)
def test_setup_restores_preexisting_active_deployment_after_failed_compose_up(
    tmp_path: Path,
    restore_exit: int,
    second_cleanup_exit: int,
    restored_service: str | None,
    restored_service_exit: int,
    restored_state: str | None,
    restored_health: str | None,
    expect_restored: bool,
    expected_command_count: int,
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = (
        "LIBRARY_ROOT='C:/old-library'\n"
        "APP_PORT=22222\n"
        "COMPOSE_PROJECT_NAME=wrong-dotenv-project\n"
    )
    env_path.write_text(previous_env, encoding="utf-8")
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    deployment_marker = tmp_path / "deployment-marker"
    deployment_marker.write_text("old", encoding="ascii")
    cleanup_env = tmp_path / "cleanup.env"
    restore_env = tmp_path / "restore.env"
    image_ready = tmp_path / "old-image-ready"
    partial_restore = tmp_path / "partial-restore-resource"
    restored_instance = tmp_path / "restored-instance"
    second_cleanup_env = tmp_path / "second-cleanup.env"
    restore_ready = int(
        restore_exit == 0
        and restored_service_exit == 0
        and restored_service == "app"
        and restored_state == "running"
        and restored_health == "healthy"
    )
    restored_service_command = (
        f"    echo {restored_service}\r\n" if restored_service is not None else ""
    )
    restored_state_output = restored_state or "exited"
    restored_health_command = (
        f"  echo {restored_health}\r\n" if restored_health is not None else ""
    )
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  if exist "{restored_instance}" (\r\n'
        "    echo restored-container\r\n"
        f'  ) else if exist "{deployment_marker}" echo active-container\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.service\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo %*|findstr /c:\"restored-container\" >nul\r\n"
        "  if not errorlevel 1 (\r\n"
        f"{restored_service_command}"
        f"    exit /b {restored_service_exit}\r\n"
        "  )\r\n"
        "  echo app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo %*|findstr /c:\"restored-container\" >nul\r\n"
        "  if not errorlevel 1 (\r\n"
        f"    echo {restored_state_output}\r\n"
        "    exit /b 0\r\n"
        "  )\r\n"
        "  echo running\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Health.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f"{restored_health_command}"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.config-hash\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo old-config-hash\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" config --hash app\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo app old-config-hash\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.Image}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo sha256:old-image\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.Config.Image}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo local-video-downloader-app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" up -d --build\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  echo selected>"{deployment_marker}"\r\n'
        "  exit /b 37\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" down --remove-orphans\" >nul\r\n"
        "if not errorlevel 1 goto cleanup\r\n"
        "echo %*|findstr /c:\"image tag sha256:old-image local-video-downloader-app\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  echo ready>"{image_ready}"\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" up -d\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  copy /y "{env_path}" "{restore_env}" >nul\r\n'
        f'  if {restore_exit} equ 0 echo restored>"{restored_instance}"\r\n'
        f'  if {restore_ready} equ 1 if exist "{image_ready}" echo old>"{deployment_marker}"\r\n'
        f'  if {restore_ready} equ 0 echo partial>"{partial_restore}"\r\n'
        f"  exit /b {restore_exit}\r\n"
        ")\r\n"
        "exit /b 99\r\n"
        ":cleanup\r\n"
        f'if exist "{partial_restore}" goto second_cleanup\r\n'
        f'copy /y "{env_path}" "{cleanup_env}" >nul\r\n'
        f'del "{deployment_marker}"\r\n'
        "exit /b 0\r\n"
        ":second_cleanup\r\n"
        f'copy /y "{env_path}" "{second_cleanup_env}" >nul\r\n'
        f'if {second_cleanup_exit} equ 0 del "{partial_restore}"\r\n'
        f'if {second_cleanup_exit} equ 0 del "{restored_instance}"\r\n'
        f"exit /b {second_cleanup_exit}\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == expected_command_count
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "com.docker.compose.service" in commands[1]
    assert "{{.State.Status}} active-container" in commands[2]
    assert "com.docker.compose.config-hash" in commands[3]
    assert commands[4].endswith(" config --hash app")
    assert "inspect --format {{.Image}} active-container" in commands[5]
    assert "inspect --format {{.Config.Image}} active-container" in commands[6]
    assert commands[7].endswith(" up -d --build")
    assert commands[8].endswith(" down --remove-orphans")
    assert commands[9].endswith(
        "image tag sha256:old-image local-video-downloader-app"
    )
    assert commands[10].endswith(" up -d --wait --wait-timeout 120")
    if restore_exit == 0:
        assert commands[11].endswith(" ps -a -q --orphans")
        assert "com.docker.compose.service" in commands[12]
        if restored_service_exit == 0 and restored_service == "app":
            assert "{{.State.Status}} restored-container" in commands[13]
            if restored_state == "running":
                assert "{{.State.Health.Status}} restored-container" in commands[14]
    if not expect_restored:
        if restore_exit == 0:
            assert commands[-1].endswith(" down --remove-orphans")
        else:
            assert commands[11].endswith(" down --remove-orphans")
    compose_commands = [command for command in commands if command.startswith("compose ")]
    assert all(" -p local-video-downloader " in command for command in compose_commands)
    selected_env = (
        f"LIBRARY_ROOT='{str(library_root).replace('\\', '/')}'\nAPP_PORT=23456\n"
    )
    assert cleanup_env.read_text(encoding="utf-8") == selected_env
    assert restore_env.read_text(encoding="utf-8") == previous_env
    assert env_path.read_text(encoding="utf-8") == previous_env
    assert "Docker Compose thất bại với mã lỗi 37" in result.stderr
    if expect_restored:
        assert deployment_marker.read_text(encoding="ascii").strip() == "old"
        assert not partial_restore.exists()
        assert restored_instance.exists()
        assert not second_cleanup_env.exists()
        assert "Khôi phục ứng dụng trước đó thất bại" not in result.stderr
    else:
        assert not deployment_marker.exists()
        if restore_exit != 0:
            assert "Khôi phục ứng dụng trước đó thất bại với mã lỗi 43" in result.stderr
        else:
            assert "không đạt trạng thái running/healthy" in result.stderr
        assert second_cleanup_env.read_text(encoding="utf-8") == previous_env
        if second_cleanup_exit == 0:
            assert not partial_restore.exists()
            assert not restored_instance.exists()
            assert "Dọn deployment khôi phục thất bại" not in result.stderr
        else:
            assert partial_restore.exists()
            assert "Dọn deployment khôi phục thất bại với mã lỗi 47" in result.stderr


def test_setup_stops_before_up_when_active_deployment_detection_fails(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 exit /b 52\r\n"
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 1
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "Không thể kiểm tra ứng dụng Docker hiện có với mã lỗi 52" in result.stderr
    assert env_path.read_text(encoding="utf-8") == previous_env


def test_setup_stops_before_up_when_active_deployment_has_no_previous_env(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    deployment_marker = tmp_path / "deployment-marker"
    deployment_marker.write_text("old", encoding="ascii")
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo active-container\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 1
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "thiếu file .env trước đó để khôi phục" in result.stderr
    assert not env_path.exists()
    assert deployment_marker.read_text(encoding="ascii") == "old"


def test_setup_stops_before_env_mutation_when_multiple_app_containers_are_active(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    previous_mtime = env_path.stat().st_mtime_ns
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    detection_env = tmp_path / "detection.env"
    unexpected_attempt = tmp_path / "unexpected-attempt"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f'  copy /y "{env_path}" "{detection_env}" >nul\r\n'
        "  echo active-container-one\r\n"
        "  echo active-container-two\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        f'echo attempted>"{unexpected_attempt}"\r\n'
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 1
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "nhiều hơn một container app đang chạy" in result.stderr
    assert detection_env.read_text(encoding="utf-8") == previous_env
    assert env_path.read_text(encoding="utf-8") == previous_env
    assert env_path.stat().st_mtime_ns == previous_mtime
    assert not unexpected_attempt.exists()


def test_setup_rejects_a_stopped_app_before_env_mutation(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    previous_mtime = env_path.stat().st_mtime_ns
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    unexpected_attempt = tmp_path / "unexpected-attempt"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo stopped-app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.service\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo exited\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        f'echo attempted>"{unexpected_attempt}"\r\n'
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 3
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "com.docker.compose.service" in commands[1]
    assert "{{.State.Status}} stopped-app" in commands[2]
    assert "không ở trạng thái running" in result.stderr
    assert env_path.read_text(encoding="utf-8") == previous_env
    assert env_path.stat().st_mtime_ns == previous_mtime
    assert not unexpected_attempt.exists()


def test_setup_rejects_an_orphan_service_before_env_mutation(tmp_path: Path) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    previous_mtime = env_path.stat().st_mtime_ns
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    unexpected_attempt = tmp_path / "unexpected-attempt"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo orphan-helper\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.service\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo helper\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        f'echo attempted>"{unexpected_attempt}"\r\n'
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 2
    assert commands[0].endswith(" ps -a -q --orphans")
    assert "com.docker.compose.service" in commands[1]
    assert "không thuộc service app" in result.stderr
    assert env_path.read_text(encoding="utf-8") == previous_env
    assert env_path.stat().st_mtime_ns == previous_mtime
    assert not unexpected_attempt.exists()


@pytest.mark.parametrize(
    ("container_hash", "config_exit", "config_output", "expected_error", "command_count"),
    [
        (None, 0, "app old-hash", "thiếu label config-hash", 4),
        ("old-hash", 0, "app new-hash", "config-hash không khớp", 5),
        ("old-hash", 53, None, "mã lỗi 53", 5),
    ],
)
def test_setup_rejects_unverifiable_previous_compose_definition(
    tmp_path: Path,
    container_hash: str | None,
    config_exit: int,
    config_output: str | None,
    expected_error: str,
    command_count: int,
) -> None:
    script = copy_setup_project(tmp_path)
    env_path = script.parent / ".env"
    previous_env = "LIBRARY_ROOT='C:/old-library'\nAPP_PORT=22222\n"
    env_path.write_text(previous_env, encoding="utf-8")
    previous_mtime = env_path.stat().st_mtime_ns
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    unexpected_attempt = tmp_path / "unexpected-attempt"
    hash_output = f"  echo {container_hash}\r\n" if container_hash else ""
    compose_hash_output = f"  echo {config_output}\r\n" if config_output else ""
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "echo %*|findstr /c:\" ps -a -q --orphans\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo active-app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.service\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo app\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"{{.State.Status}}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  echo running\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\"com.docker.compose.config-hash\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f"{hash_output}"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo %*|findstr /c:\" config --hash app\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        f"{compose_hash_output}"
        f"  exit /b {config_exit}\r\n"
        ")\r\n"
        f'echo attempted>"{unexpected_attempt}"\r\n'
        "exit /b 37\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin};{env['PATH']}"

    result = run_setup(script, library_root, "-SkipBrowser", env=env, timeout=8)

    assert result.returncode != 0
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == command_count
    assert commands[0].endswith(" ps -a -q --orphans")
    assert expected_error in result.stderr
    assert env_path.read_text(encoding="utf-8") == previous_env
    assert env_path.stat().st_mtime_ns == previous_mtime
    assert not unexpected_attempt.exists()


def test_setup_pins_project_identity_and_restores_parent_project_environment(
    tmp_path: Path,
) -> None:
    script = copy_setup_project(tmp_path)
    library_root = tmp_path / "Selected Library"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    (fake_bin / "docker.cmd").write_text(
        "@echo off\r\n"
        f'echo %*>>"{docker_log}"\r\n'
        "exit /b 0\r\n",
        encoding="ascii",
    )
    env = os.environ.copy()
    env.pop("COMPOSE_PROJECT_NAME", None)
    env.update(
        {
            "PATH": f"{fake_bin};{env['PATH']}",
            "compose_project_name": "wrong-parent-project",
        }
    )
    command = (
        "function Invoke-WebRequest { @{Content='{\"status\":\"ok\"}'} }; "
        f"& '{script}' -LibraryRoot '{library_root}' -AppPort 34567 -SkipBrowser; "
        "Write-Output ('RESTORED_PROJECT=' + $env:compose_project_name)"
    )

    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
    commands = docker_log.read_text(encoding="utf-8").splitlines()
    assert len(commands) == 2
    assert all(" -p local-video-downloader " in command for command in commands)
    assert "RESTORED_PROJECT=wrong-parent-project" in result.stdout
