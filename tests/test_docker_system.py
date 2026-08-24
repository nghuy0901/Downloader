"""Opt-in lifecycle smoke test against Docker Desktop and the real Compose file."""

import json
import os
import socket
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parents[1]


def _docker_is_available() -> bool:
    return subprocess.run(
        ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    ).returncode == 0


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DOCKER_TESTS") != "1" or not _docker_is_available(),
    reason="set RUN_DOCKER_TESTS=1 with Docker Desktop available to run system tests",
)


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_for_health(port: int) -> dict[str, str] | None:
    deadline = time.monotonic() + 120
    health = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
                health = json.load(response)
            if health == {"status": "ok"}:
                return health
        except OSError:
            time.sleep(2)
    return health


def test_compose_health_structure_and_persistence_across_restart_and_recreate(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "Thư viện $ đặc biệt"
    library_root.mkdir()
    project_name = f"lvdl-system-{uuid.uuid4().hex[:10]}"
    port = _free_port()
    env = os.environ.copy()
    env.update({"LIBRARY_ROOT": str(library_root), "APP_PORT": str(port)})
    compose = [
        "docker", "compose", "-p", project_name, "-f", str(PROJECT_ROOT / "compose.yaml"),
        "--project-directory", str(PROJECT_ROOT),
    ]

    try:
        subprocess.run([*compose, "up", "-d", "--build"], env=env, check=True)
        assert _wait_for_health(port) == {"status": "ok"}
        assert (library_root / "Bank").is_dir()
        assert (library_root / "Used").is_dir()
        assert (library_root / ".downloader" / "library.db").is_file()

        sentinel = library_root / "Bank" / "persistent.mp4"
        sentinel.write_bytes(b"persistent")
        database = library_root / ".downloader" / "library.db"
        insert_script = """
from pathlib import Path
from app.database import Database, VideoRecord, VideoRepository

database = Database(Path('/library/.downloader/library.db'))
database.initialize()
VideoRepository(database).insert(VideoRecord(
    platform='youtube',
    platform_video_id='phase6-persist',
    source_url='https://example.test/source',
    canonical_url='https://youtube.com/watch?v=phase6-persist',
    title='Phase 6 Persistence',
    status='bank',
    file_path='Bank/persistent.mp4',
))
"""
        subprocess.run(
            [*compose, "exec", "-T", "app", "python", "-c", insert_script],
            env=env,
            check=True,
        )
        database_before = database.read_bytes()
        query_script = """
import json
from pathlib import Path
from app.database import Database, VideoRepository

repository = VideoRepository(Database(Path('/library/.downloader/library.db')))
record = repository.get_by_platform_video_id('youtube', 'phase6-persist')
assert record is not None
print(json.dumps({
    'platform': record.platform,
    'platform_video_id': record.platform_video_id,
    'title': record.title,
    'status': record.status,
}))
"""

        subprocess.run([*compose, "restart", "app"], env=env, check=True)
        assert _wait_for_health(port) == {"status": "ok"}
        after_restart = subprocess.run(
            [*compose, "exec", "-T", "app", "python", "-c", query_script],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        assert json.loads(after_restart.stdout) == {
            "platform": "youtube",
            "platform_video_id": "phase6-persist",
            "title": "Phase 6 Persistence",
            "status": "bank",
        }
        subprocess.run([*compose, "up", "-d", "--force-recreate"], env=env, check=True)
        assert _wait_for_health(port) == {"status": "ok"}
        after_recreate = subprocess.run(
            [*compose, "exec", "-T", "app", "python", "-c", query_script],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        assert json.loads(after_recreate.stdout) == {
            "platform": "youtube",
            "platform_video_id": "phase6-persist",
            "title": "Phase 6 Persistence",
            "status": "bank",
        }

        assert sentinel.read_bytes() == b"persistent"
        assert database.read_bytes() == database_before
        container_id = subprocess.run(
            [*compose, "ps", "-q", "app"], env=env, check=True, capture_output=True, text=True
        ).stdout.strip()
        inspection = json.loads(
            subprocess.run(
                ["docker", "inspect", container_id], check=True, capture_output=True, text=True
            ).stdout
        )[0]
        assert inspection["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
        assert inspection["NetworkSettings"]["Ports"]["8000/tcp"][0]["HostIp"] == "127.0.0.1"
    finally:
        subprocess.run(
            [*compose, "down", "--remove-orphans", "--rmi", "local"],
            env=env,
            check=True,
        )
