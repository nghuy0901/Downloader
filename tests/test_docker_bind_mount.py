"""Opt-in smoke test for moves through a Docker Desktop Windows bind mount."""

import os
import subprocess
import uuid
from pathlib import Path

import pytest


def _docker_is_available() -> bool:
    return subprocess.run(
        ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    ).returncode == 0


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DOCKER_TESTS") != "1" or not _docker_is_available(),
    reason="set RUN_DOCKER_TESTS=1 with Docker Desktop available to run bind-mount tests",
)


@pytest.fixture
def image_name() -> str:
    name = f"local-video-downloader-bind-mount-test-{uuid.uuid4().hex[:10]}"
    project_root = Path(__file__).parents[1]
    subprocess.run(
        ["docker", "build", "--quiet", "--tag", name, str(project_root)],
        check=True,
    )
    yield name
    subprocess.run(
        ["docker", "image", "rm", "--force", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def test_library_move_and_database_persist_on_a_windows_host_bind_mount(
    tmp_path: Path, image_name: str
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    script = """
from pathlib import Path
from app.database import Database, VideoRecord, VideoRepository
from app.library import Library

library = Library(Path('/library'))
library.ensure_structure()
(library.bank_dir / 'clip.mp4').write_bytes(b'new')
(library.used_dir / 'clip.mp4').write_bytes(b'existing')
destination = library.move_between(Path('Bank/clip.mp4'), 'used', 'youtube', 'abc123')
assert library.resolve_relative_path(destination).read_bytes() == b'new'
assert (library.used_dir / 'clip.mp4').read_bytes() == b'existing'
assert not (library.bank_dir / 'clip.mp4').exists()
database = Database(library.metadata_dir / 'library.db')
database.initialize()
record = VideoRepository(database).insert(VideoRecord(
    platform='youtube', platform_video_id='persisted',
    source_url='https://example.test/source', canonical_url='https://example.test/canonical',
    title='Persisted', status='bank',
))
assert record.id is not None
"""
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--mount",
            f"type=bind,source={library_root.resolve()},target=/library",
            image_name,
            "python",
            "-c",
            script,
        ],
        check=True,
    )

    persistence_script = """
from pathlib import Path
from app.database import Database, VideoRepository
from app.library import Library

library = Library(Path('/library'))
library.ensure_structure()
database = Database(library.metadata_dir / 'library.db')
database.initialize()
record = VideoRepository(database).get_by_platform_video_id('youtube', 'persisted')
assert record is not None
assert record.title == 'Persisted'
"""
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--mount",
            f"type=bind,source={library_root.resolve()},target=/library",
            image_name,
            "python",
            "-c",
            persistence_script,
        ],
        check=True,
    )

    assert (library_root / "Used" / "clip.mp4").read_bytes() == b"existing"
    assert not (library_root / "Bank" / "clip.mp4").exists()
    assert (library_root / "Used" / "clip_youtube_abc123.mp4").read_bytes() == b"new"
    assert (library_root / ".downloader" / "library.db").is_file()
