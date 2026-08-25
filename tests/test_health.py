from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def settings_for(root: Path) -> Settings:
    metadata_dir = root / ".downloader"
    return Settings(
        library_root=root,
        app_port=32123,
        bank_dir=root / "Bank",
        used_dir=root / "Used",
        metadata_dir=metadata_dir,
        thumbnails_dir=metadata_dir / "thumbnails",
        temp_dir=metadata_dir / "tmp",
    )


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(None, id="testserver-default"),
        "localhost",
        "localhost:34567",
        "127.0.0.1",
        "127.0.0.1:34567",
    ],
)
def test_health_allows_published_hosts(host: str | None) -> None:
    headers = {} if host is None else {"Host": host}

    response = TestClient(create_app()).get("/health", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "host", ["attacker.example", "arbitrary-host.invalid", "sub.localhost"]
)
def test_untrusted_hosts_cannot_read_settings(tmp_path: Path, host: str) -> None:
    with TestClient(create_app(settings_for(tmp_path / "library"))) as client:
        response = client.get("/api/settings", headers={"Host": host})

    assert response.status_code == 400
    assert "library_root" not in response.text


class SpyManager:
    def __init__(self, _repository: object, _library: object) -> None:
        self.prepare_calls: list[tuple[str, bool]] = []

    def prepare(self, url: str, allow_duplicate: bool = False) -> None:
        self.prepare_calls.append((url, allow_duplicate))
        raise AssertionError("preview handler reached")

    def close(self) -> None:
        pass


def test_untrusted_host_cannot_start_preview(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"), manager_factory=SpyManager)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            "/api/previews",
            headers={"Host": "attacker.example"},
            json={"url": "https://youtu.be/abc123DEF45"},
        )

    assert response.status_code == 400
    assert app.state.manager.prepare_calls == []
