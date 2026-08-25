from dataclasses import asdict
import asyncio
import io
import errno
import os
from pathlib import Path
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.catalog import VideoCatalog
from app.database import VideoRecord
from app.downloader import MediaMetadata
from app.jobs import (
    DownloadBusyError,
    DownloadManager,
    JobSnapshot,
    PreviewExpiredError,
    PreviewInvalidStateError,
    PreviewNotFoundError,
)
from app.main import create_app
from app.media import Framing, MediaProbe, MediaResult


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


def add_video(app: object, *, name: str, status: str = "bank", **changes: object) -> VideoRecord:
    library = app.state.library
    relative = Path("Bank" if status == "bank" else "Used") / f"{name}.mp4"
    library.resolve_relative_path(relative).write_bytes(changes.pop("content", name.encode()))
    values: dict[str, object] = {
        "platform": "youtube",
        "platform_video_id": name,
        "source_url": f"https://youtu.be/{name}",
        "canonical_url": f"https://www.youtube.com/watch?v={name}",
        "title": name,
        "uploader": "Uploader",
        "status": status,
        "file_path": str(relative),
        "file_size": library.resolve_relative_path(relative).stat().st_size,
    }
    values.update(changes)
    return app.state.repository.insert(VideoRecord(**values))  # type: ignore[arg-type]


def test_list_search_filter_pagination_counts_and_validation(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        add_video(app, name="old-ocean", title="Ocean old")
        add_video(app, name="city", title="City", status="used")
        add_video(app, name="new-ocean", title="Ocean new", platform="tiktok")

        response = client.get(
            "/api/videos",
            params={"status": "bank", "search": "ocean", "platform": "tiktok", "page": 1, "page_size": 1},
        )

        assert response.status_code == 200
        assert response.json() == {
            "items": [
                {
                    "id": response.json()["items"][0]["id"],
                    "platform": "tiktok",
                    "platform_video_id": "new-ocean",
                    "title": "Ocean new",
                    "uploader": "Uploader",
                    "duration_seconds": None,
                    "width": None,
                    "height": None,
                    "file_size": len(b"new-ocean"),
                    "status": "bank",
                    "downloaded_at": None,
                    "used_at": None,
                    "video_url": f"/api/videos/{response.json()['items'][0]['id']}/stream",
                    "thumbnail_url": None,
                }
            ],
            "page": 1,
            "page_size": 1,
            "count": 1,
            "total": 1,
            "counts": {"bank": 2, "used": 1},
        }
        assert "file_path" not in response.text
        assert str(tmp_path) not in response.text
        assert client.get("/api/videos", params={"status": "missing"}).status_code == 422
        assert client.get("/api/videos", params={"platform": "vimeo"}).status_code == 422
        assert client.get("/api/videos", params={"page": 0}).status_code == 422
        assert client.get("/api/videos", params={"page_size": 101}).status_code == 422


def test_list_and_read_reconcile_manually_deleted_video_to_missing(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        deleted = add_video(app, name="deleted")
        Path(app.state.library.root / deleted.file_path).unlink()  # type: ignore[arg-type]

        listed = client.get("/api/videos", params={"status": "bank"})
        read = client.get(f"/api/videos/{deleted.id}")

        assert listed.status_code == 200
        assert listed.json()["items"] == []
        assert listed.json()["counts"] == {"bank": 0, "used": 0}
        assert read.status_code == 404
        assert read.json()["detail"]["code"] == "file_missing"
        assert app.state.repository.get_by_id(deleted.id).status == "missing"
        assert app.state.repository.blocks_duplicate(app.state.repository.get_by_id(deleted.id))


def test_batch_move_preserves_order_deduplicates_and_keeps_partial_success(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        first = add_video(app, name="first")
        missing = add_video(app, name="missing")
        Path(app.state.library.root / missing.file_path).unlink()  # type: ignore[arg-type]

        response = client.post(
            "/api/videos/move",
            json={"ids": [first.id, missing.id, 999999, first.id], "destination": "used"},
        )

        assert response.status_code == 200
        results = response.json()["results"]
        assert [item["id"] for item in results] == [first.id, missing.id, 999999, first.id]
        assert results[0]["success"] is True and results[0]["status"] == "used"
        assert results[1]["error"]["code"] == "file_missing"
        assert results[2]["error"]["code"] == "not_found"
        assert results[3]["error"]["code"] == "duplicate_id"
        moved = app.state.repository.get_by_id(first.id)
        assert moved.status == "used" and moved.used_at is not None  # type: ignore[union-attr]
        assert moved.file_path.startswith("Used")  # type: ignore[union-attr]
        assert app.state.repository.get_by_id(missing.id).status == "missing"

        restored = client.post(
            "/api/videos/move", json={"ids": [first.id], "destination": "bank"}
        )
        assert restored.json()["results"][0]["success"] is True
        bank = app.state.repository.get_by_id(first.id)
        assert bank.status == "bank" and bank.used_at is None  # type: ignore[union-attr]
        assert bank.file_path.startswith("Bank")  # type: ignore[union-attr]


def test_batch_move_rejects_invalid_payload_and_reports_invalid_state(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        bank = add_video(app, name="bank")
        assert client.post("/api/videos/move", json={"ids": [], "destination": "used"}).status_code == 422
        assert client.post("/api/videos/move", json={"ids": [bank.id], "destination": "missing"}).status_code == 422

        response = client.post(
            "/api/videos/move", json={"ids": [bank.id], "destination": "bank"}
        )
        assert response.json()["results"][0]["error"]["code"] == "invalid_state"


def test_batch_continues_after_interrupted_library_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    app = create_app(settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        broken = add_video(app, name="broken")
        healthy = add_video(app, name="healthy")
        original_replace = os.replace

        def fail_one(source: Path, destination: Path) -> None:
            if (
                Path(source).name == "broken.mp4"
                and Path(destination).parent == app.state.library.used_dir
            ):
                raise OSError("video replace interrupted")
            original_replace(source, destination)

        monkeypatch.setattr("app.library.os.replace", fail_one)
        response = client.post(
            "/api/videos/move",
            json={"ids": [broken.id, healthy.id], "destination": "used"},
        )

        assert response.status_code == 200
        assert response.json()["results"][0]["error"]["code"] == "move_recovery_required"
        assert response.json()["results"][1]["success"] is True
        assert app.state.repository.get_by_id(healthy.id).status == "used"
        assert len(list(app.state.library.temp_dir.glob("move-*.json"))) == 1

    recovered_app = create_app(settings)
    with TestClient(recovered_app):
        recovered = recovered_app.state.repository.get_by_id(broken.id)
        assert recovered is not None and recovered.status == "bank"
        assert recovered_app.state.library.resolve_relative_path(Path(recovered.file_path)).read_bytes() == b"broken"  # type: ignore[arg-type]
        assert not (recovered_app.state.library.used_dir / "broken.mp4").exists()


def test_move_rolls_file_back_when_database_transition_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="rollback", content=b"preserved")
        original_transition = app.state.repository.transition

        def fail_used(video_id: int, target_status: str, **changes: object) -> VideoRecord:
            if target_status == "used":
                raise RuntimeError(f"database failed near {tmp_path}")
            return original_transition(video_id, target_status, **changes)

        monkeypatch.setattr(app.state.repository, "transition", fail_used)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )

        result = response.json()["results"][0]
        persisted = app.state.repository.get_by_id(record.id)
        assert result["error"] == {
            "code": "database_update_failed",
            "message": "The library database could not be updated",
        }
        assert str(tmp_path) not in response.text
        assert persisted.status == "bank"  # type: ignore[union-attr]
        assert app.state.library.resolve_relative_path(Path(persisted.file_path)).read_bytes() == b"preserved"  # type: ignore[arg-type,union-attr]
        assert list(app.state.library.used_dir.iterdir()) == []


def test_move_keeps_committed_destination_when_transition_raises_after_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="committed-then-raised", content=b"committed")
        original_transition = app.state.repository.transition

        def commit_then_raise(
            video_id: int, target_status: str, **changes: object
        ) -> VideoRecord:
            result = original_transition(video_id, target_status, **changes)
            if target_status == "used":
                raise RuntimeError("response lost after commit")
            return result

        monkeypatch.setattr(app.state.repository, "transition", commit_then_raise)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )

        assert response.json()["results"][0] == {
            "id": record.id,
            "success": True,
            "status": "used",
        }
        persisted = app.state.repository.get_by_id(record.id)
        assert persisted is not None and persisted.status == "used"
        assert app.state.library.resolve_relative_path(Path(persisted.file_path)).read_bytes() == b"committed"  # type: ignore[arg-type]
        assert list(app.state.library.bank_dir.iterdir()) == []
        assert list(app.state.library.temp_dir.glob("move-*.json")) == []


def test_collision_rollback_restores_exact_source_when_journal_cleanup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app) as client:
        record = add_video(first_app, name="collision-rollback", content=b"tracked")
        unrelated = first_app.state.library.used_dir / "collision-rollback.mp4"
        unrelated.write_bytes(b"unrelated")
        original_transition = first_app.state.repository.transition
        original_finish = first_app.state.library.finish_move
        cleanup_calls = 0

        def fail_database(video_id: int, target_status: str, **changes: object) -> VideoRecord:
            if target_status == "used":
                raise RuntimeError("database unavailable")
            return original_transition(video_id, target_status, **changes)

        def fail_final_cleanup(journal: Path) -> None:
            nonlocal cleanup_calls
            cleanup_calls += 1
            if cleanup_calls == 2:
                raise OSError("final cleanup unavailable")
            original_finish(journal)

        monkeypatch.setattr(first_app.state.repository, "transition", fail_database)
        monkeypatch.setattr(first_app.state.library, "finish_move", fail_final_cleanup)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert response.json()["results"][0]["error"]["code"] == "database_update_failed"
        persisted = first_app.state.repository.get_by_id(record.id)
        assert persisted is not None and persisted.file_path == record.file_path
        assert first_app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"tracked"
        assert unrelated.read_bytes() == b"unrelated"
        assert len(list(first_app.state.library.temp_dir.glob("move-*.json"))) == 1

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "bank"
        assert recovered.file_path == record.file_path
        assert second_app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"tracked"
        assert unrelated.read_bytes() == b"unrelated"
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []


def test_copy_fallback_rollback_updates_journal_identity_before_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app) as client:
        record = add_video(first_app, name="copy-rollback", content=b"tracked")
        original_transition = first_app.state.repository.transition

        def no_hard_links(*_: object, **__: object) -> None:
            raise OSError(errno.EPERM, "hard links unavailable")

        def fail_database(video_id: int, target_status: str, **changes: object) -> VideoRecord:
            if target_status == "used":
                raise RuntimeError("database unavailable")
            return original_transition(video_id, target_status, **changes)

        def fail_cleanup(_: Path) -> None:
            raise OSError("journal cleanup unavailable")

        monkeypatch.setattr("app.library.os.link", no_hard_links)
        monkeypatch.setattr(first_app.state.repository, "transition", fail_database)
        monkeypatch.setattr(first_app.state.library, "finish_move", fail_cleanup)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert response.json()["results"][0]["error"]["code"] == "database_update_failed"
        assert first_app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"tracked"
        assert len(list(first_app.state.library.temp_dir.glob("move-*.json"))) == 1

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "bank"
        assert recovered.file_path == record.file_path
        assert second_app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"tracked"
        assert list(second_app.state.library.used_dir.iterdir()) == []
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []


def test_move_journal_recovers_after_database_and_rollback_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app) as client:
        record = add_video(first_app, name="recover", content=b"preserved")
        original_transition = first_app.state.repository.transition

        def fail_database(video_id: int, target_status: str, **changes: object) -> VideoRecord:
            if target_status == "used":
                raise RuntimeError("database unavailable")
            return original_transition(video_id, target_status, **changes)

        def fail_rollback(*_: object, **__: object) -> Path:
            raise OSError("rollback unavailable")

        monkeypatch.setattr(first_app.state.repository, "transition", fail_database)
        monkeypatch.setattr(first_app.state.library, "restore_move", fail_rollback)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert response.json()["results"][0]["error"]["code"] == "move_recovery_required"
        assert len(list(first_app.state.library.temp_dir.glob("move-*.json"))) == 1
        assert list(first_app.state.library.bank_dir.iterdir()) == []
        assert len(list(first_app.state.library.used_dir.iterdir())) == 1
        listed = client.get("/api/videos", params={"status": "bank"})
        streamed = client.get(f"/api/videos/{record.id}/stream")
        assert [item["id"] for item in listed.json()["items"]] == [record.id]
        assert streamed.status_code == 503
        assert streamed.json()["detail"]["code"] == "move_recovery_required"
        assert first_app.state.repository.get_by_id(record.id).status == "bank"
        retry = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert retry.json()["results"][0]["error"]["code"] == "move_recovery_required"
        assert first_app.state.repository.get_by_id(record.id).status == "bank"
        assert len(list(first_app.state.library.temp_dir.glob("move-*.json"))) == 1

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "bank"
        assert recovered.file_path == record.file_path
        assert second_app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"preserved"
        assert list(second_app.state.library.used_dir.iterdir()) == []
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []


def test_committed_move_recovers_after_journal_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app) as client:
        record = add_video(first_app, name="cleanup", content=b"committed")

        def fail_cleanup(_: Path) -> None:
            raise OSError("cleanup unavailable")

        monkeypatch.setattr(first_app.state.library, "finish_move", fail_cleanup)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert response.json()["results"][0]["success"] is True
        assert len(list(first_app.state.library.temp_dir.glob("move-*.json"))) == 1

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "used"
        assert second_app.state.library.resolve_relative_path(Path(recovered.file_path)).read_bytes() == b"committed"  # type: ignore[arg-type]
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []


def test_move_journal_write_failure_does_not_move_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="journal-write", content=b"source")

        def fail_write(*_: object, **__: object) -> None:
            raise OSError("journal unavailable")

        monkeypatch.setattr(app.state.library, "_write_move_journal", fail_write)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )
        assert response.json()["results"][0]["error"]["code"] == "file_unavailable"
        assert app.state.repository.get_by_id(record.id).status == "bank"
        assert app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"source"  # type: ignore[arg-type]
        assert list(app.state.library.used_dir.iterdir()) == []


def test_incomplete_move_journal_preserves_owned_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="journal-incomplete", content=b"source")
        original_write = app.state.library._write_move_journal
        writes = 0

        def fail_identity_write(*args: object, **kwargs: object) -> None:
            nonlocal writes
            writes += 1
            if writes == 2:
                raise OSError("identity journal unavailable")
            original_write(*args, **kwargs)

        monkeypatch.setattr(app.state.library, "_write_move_journal", fail_identity_write)
        response = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )

        assert response.json()["results"][0]["error"]["code"] == "move_recovery_required"
        assert app.state.repository.get_by_id(record.id).status == "bank"
        assert len(list(app.state.library.temp_dir.glob("move-*.json"))) == 1
        assert (app.state.library.bank_dir / "journal-incomplete.mp4").is_file()
        assert not (app.state.library.used_dir / "journal-incomplete.mp4").exists()
        assert len(list(app.state.library.temp_dir.glob("move-*-*.reserve"))) == 1


def test_transient_file_errors_do_not_mark_existing_video_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="permission")

        def deny_access(*_: object, **__: object) -> Path:
            raise PermissionError("temporarily locked")

        monkeypatch.setattr(app.state.library, "managed_video_path", deny_access)
        listed = client.get("/api/videos", params={"status": "bank"})
        streamed = client.get(f"/api/videos/{record.id}/stream")
        moved = client.post(
            "/api/videos/move", json={"ids": [record.id], "destination": "used"}
        )

        assert [item["id"] for item in listed.json()["items"]] == [record.id]
        assert streamed.status_code == 503
        assert streamed.json()["detail"]["code"] == "file_unavailable"
        assert moved.json()["results"][0]["error"]["code"] == "file_unavailable"
        assert app.state.repository.get_by_id(record.id).status == "bank"


def test_batch_holds_library_lock_across_all_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as first_client, TestClient(app) as second_client:
        first = add_video(app, name="lock-first")
        second = add_video(app, name="lock-second")
        from app import api as api_module

        original_move_one = api_module._move_one
        first_item_done = threading.Event()
        release_first_batch = threading.Event()
        second_batch_entered = threading.Event()

        def paused_move_one(*args: object, **kwargs: object) -> dict[str, object]:
            result = original_move_one(*args, **kwargs)
            if args[3] == "used" and args[2] == first.id:
                first_item_done.set()
                assert release_first_batch.wait(5)
            elif args[3] == "bank":
                second_batch_entered.set()
            return result

        monkeypatch.setattr(api_module, "_move_one", paused_move_one)
        responses: dict[str, object] = {}

        def run_first() -> None:
            responses["first"] = first_client.post(
                "/api/videos/move",
                json={"ids": [first.id, second.id], "destination": "used"},
            )

        def run_second() -> None:
            responses["second"] = second_client.post(
                "/api/videos/move",
                json={"ids": [first.id, second.id], "destination": "bank"},
            )

        first_thread = threading.Thread(target=run_first, name="first-batch")
        second_thread = threading.Thread(target=run_second, name="second-batch")
        first_thread.start()
        assert first_item_done.wait(5)
        second_thread.start()
        try:
            assert not second_batch_entered.wait(0.2)
        finally:
            release_first_batch.set()
            first_thread.join(5)
            second_thread.join(5)
        assert not first_thread.is_alive() and not second_thread.is_alive()
        assert all(item["success"] for item in responses["first"].json()["results"])  # type: ignore[union-attr]
        assert all(item["success"] for item in responses["second"].json()["results"])  # type: ignore[union-attr]
        assert app.state.repository.get_by_id(first.id).status == "bank"
        assert app.state.repository.get_by_id(second.id).status == "bank"


@pytest.mark.parametrize("status", ["checking", "downloading", "processing", "failed"])
def test_read_rejects_non_library_record_status(tmp_path: Path, status: str) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = app.state.repository.insert(
            VideoRecord(
                platform="youtube",
                platform_video_id=f"{status}-read",
                source_url="https://youtu.be/abc123DEF45",
                canonical_url="https://www.youtube.com/watch?v=abc123DEF45",
                title="Failed",
                status=status,
            )
        )
        response = client.get(f"/api/videos/{record.id}")
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "not_library_video"


@pytest.mark.parametrize(
    ("range_header", "status", "body", "content_range"),
    [
        (None, 200, b"0123456789", None),
        ("bytes=2-5", 206, b"2345", "bytes 2-5/10"),
        ("bytes=7-", 206, b"789", "bytes 7-9/10"),
        ("bytes=-4", 206, b"6789", "bytes 6-9/10"),
        ("bytes=8-99", 206, b"89", "bytes 8-9/10"),
    ],
)
def test_video_stream_supports_single_ranges(
    tmp_path: Path, range_header: str | None, status: int, body: bytes, content_range: str | None
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="range", content=b"0123456789")
        response = client.get(
            f"/api/videos/{record.id}/stream",
            headers={"Range": range_header} if range_header else {},
        )

        assert response.status_code == status
        assert response.content == body
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["content-length"] == str(len(body))
        assert response.headers.get("content-range") == content_range
        assert response.headers["content-type"].startswith("video/mp4")


@pytest.mark.parametrize("range_header", ["bytes=10-", "bytes=5-4", "bytes=-0", "bytes=0-1,3-4"])
def test_video_stream_rejects_invalid_or_unsatisfiable_ranges(
    tmp_path: Path, range_header: str
) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="range", content=b"0123456789")
        response = client.get(f"/api/videos/{record.id}/stream", headers={"Range": range_header})

        assert response.status_code == 416
        assert response.headers["content-range"] == "bytes */10"
        assert response.headers["accept-ranges"] == "bytes"


def test_video_stream_ignores_unknown_range_units(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="range", content=b"0123456789")
        response = client.get(f"/api/videos/{record.id}/stream", headers={"Range": "items=0-1"})

        assert response.status_code == 200
        assert response.content == b"0123456789"
        assert response.headers["content-length"] == "10"


def test_video_stream_rejects_oversized_range_number(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app, raise_server_exceptions=False) as client:
        record = add_video(app, name="range", content=b"0123456789")
        response = client.get(
            f"/api/videos/{record.id}/stream", headers={"Range": f"bytes={'9' * 5000}-"}
        )
        assert response.status_code == 416
        assert response.headers["content-range"] == "bytes */10"


def test_video_stream_handles_head_zero_byte_and_missing_file(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        empty = add_video(app, name="empty", content=b"")
        head = client.head(f"/api/videos/{empty.id}/stream")
        ranged = client.get(f"/api/videos/{empty.id}/stream", headers={"Range": "bytes=0-"})
        assert head.status_code == 200 and head.headers["content-length"] == "0"
        assert ranged.status_code == 416 and ranged.headers["content-range"] == "bytes */0"

        gone = add_video(app, name="gone")
        Path(app.state.library.root / gone.file_path).unlink()  # type: ignore[arg-type]
        response = client.get(f"/api/videos/{gone.id}/stream")
        assert response.status_code == 404
        assert app.state.repository.get_by_id(gone.id).status == "missing"


def test_stream_and_thumbnail_reject_symlinks_and_unmanaged_paths(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        record = add_video(app, name="linked")
        outside_video = tmp_path / "outside.mp4"
        outside_video.write_bytes(b"secret")
        tracked = app.state.library.root / record.file_path
        tracked.unlink()
        try:
            tracked.symlink_to(outside_video)
        except OSError as error:
            pytest.skip(f"symlinks are unavailable: {error}")
        assert client.get(f"/api/videos/{record.id}/stream").status_code == 404
        assert outside_video.read_bytes() == b"secret"


def test_stream_and_thumbnail_reject_unmanaged_database_paths(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        outside_video = tmp_path / "outside.mp4"
        outside_video.write_bytes(b"secret")
        video = add_video(app, name="outside-video")
        app.state.repository.update(video.id, file_path=str(outside_video))
        assert client.get(f"/api/videos/{video.id}/stream").status_code == 404
        assert outside_video.read_bytes() == b"secret"

        outside_thumbnail = tmp_path / "outside.jpg"
        outside_thumbnail.write_bytes(b"image")
        thumb_record = add_video(app, name="outside-thumb", thumbnail_path="../outside.jpg")
        assert client.get(f"/api/videos/{thumb_record.id}/thumbnail").status_code == 404
        assert outside_thumbnail.read_bytes() == b"image"


def test_thumbnail_rejects_symlink_without_touching_target(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        outside_thumbnail = tmp_path / "outside.jpg"
        outside_thumbnail.write_bytes(b"image")
        thumbnail_link = app.state.library.thumbnails_dir / "linked.jpg"
        try:
            thumbnail_link.symlink_to(outside_thumbnail)
        except OSError as error:
            pytest.skip(f"symlinks are unavailable: {error}")
        thumb_record = add_video(
            app, name="thumb", thumbnail_path=str(thumbnail_link.relative_to(app.state.library.root))
        )
        assert client.get(f"/api/videos/{thumb_record.id}/thumbnail").status_code == 404
        assert outside_thumbnail.read_bytes() == b"image"


def test_thumbnail_serves_only_record_owned_managed_file(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))
    with TestClient(app) as client:
        thumbnail = app.state.library.thumbnails_dir / "preview.png"
        thumbnail.write_bytes(b"png")
        record = add_video(
            app, name="thumb", thumbnail_path=str(thumbnail.relative_to(app.state.library.root))
        )
        response = client.get(f"/api/videos/{record.id}/thumbnail")
        assert response.status_code == 200
        assert response.content == b"png"
        assert response.headers["content-type"] == "image/png"


def test_settings_are_read_only_and_report_runtime_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    internal_root = tmp_path / "library"
    display_root = r"C:\Workspaces\video\_downloaded"
    monkeypatch.setenv("LIBRARY_ROOT", str(internal_root))
    monkeypatch.setenv("LIBRARY_DISPLAY_ROOT", display_root)
    monkeypatch.setenv("APP_PORT", "32123")
    app = create_app()
    monkeypatch.setattr("app.api._ffmpeg_version", lambda: "ffmpeg test-version")
    with TestClient(app) as client:
        response = client.get("/api/settings")
        rejected = client.post("/api/settings", json={"app_port": 1})

        assert response.status_code == 200
        assert response.json()["library_root"] == display_root
        assert response.json()["localhost_url"] == "http://127.0.0.1:32123"
        assert response.json()["app_port"] == 32123
        assert response.json()["yt_dlp_version"]
        assert response.json()["ffmpeg_version"] == "ffmpeg test-version"
        assert response.json()["writable"] is True
        assert response.json()["free_disk_bytes"] >= 0
        assert rejected.status_code == 405


class StubManager:
    def __init__(self, *_: object) -> None:
        self.snapshot: JobSnapshot | None = None
        self.closed = False

    def start(self, url: str) -> JobSnapshot:
        if self.snapshot and self.snapshot.stage == "downloading":
            raise DownloadBusyError("busy")
        self.snapshot = JobSnapshot(stage="checking", url=url)
        return self.snapshot

    def get_snapshot(self) -> JobSnapshot | None:
        return self.snapshot

    def close(self) -> None:
        self.closed = True


class PreviewApiManager:
    def __init__(self, _: object, library: object) -> None:
        self.library = library
        self.preview_id = "preview-id"
        self.snapshot = JobSnapshot(
            stage="preview_ready", url="https://youtu.be/abc123DEF45", preview_id=self.preview_id
        )
        self.preview_file = library.temp_dir / self.preview_id / "preview.mp4"
        self.preview_file.parent.mkdir()
        self.preview_file.write_bytes(b"0123456789")
        self.prepare_calls: list[tuple[str, bool]] = []
        self.finalize_calls: list[tuple[str, Framing]] = []
        self.cancel_calls: list[str] = []
        self.status_calls: list[str] = []
        self.get_snapshot_calls = 0
        self.current_snapshot_calls = 0
        self.current_snapshot_value: JobSnapshot | None = self.snapshot
        self.error: Exception | None = None

    def prepare(self, url: str, allow_duplicate: bool = False) -> JobSnapshot:
        if self.error:
            raise self.error
        self.prepare_calls.append((url, allow_duplicate))
        return self.snapshot

    def status(self, preview_id: str) -> JobSnapshot:
        if self.error:
            raise self.error
        self.status_calls.append(preview_id)
        if preview_id != self.preview_id:
            raise PreviewNotFoundError()
        return self.snapshot

    def get_snapshot(self) -> JobSnapshot | None:
        self.get_snapshot_calls += 1
        return self.snapshot

    def current_snapshot(self) -> JobSnapshot | None:
        self.current_snapshot_calls += 1
        return self.current_snapshot_value

    def preview_path(self, preview_id: str) -> Path:
        if self.error:
            raise self.error
        if preview_id != self.preview_id:
            raise PreviewNotFoundError()
        return self.preview_file

    def finalize(self, preview_id: str, framing: Framing) -> JobSnapshot:
        if self.error:
            raise self.error
        if preview_id != self.preview_id:
            raise PreviewNotFoundError()
        self.finalize_calls.append((preview_id, framing))
        return JobSnapshot(stage="processing", url=self.snapshot.url, preview_id=preview_id)

    def cancel(self, preview_id: str) -> JobSnapshot:
        if self.error:
            raise self.error
        if preview_id != self.preview_id:
            raise PreviewNotFoundError()
        self.cancel_calls.append(preview_id)
        return JobSnapshot(stage="cancelled", url=self.snapshot.url, preview_id=preview_id)

    def close(self) -> None:
        return


def preview_api_app(tmp_path: Path) -> object:
    return create_app(settings_for(tmp_path / "library"), manager_factory=PreviewApiManager)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"ratio": "3:2"},
        {"ratio": "16:9", "mode": None},
        {"ratio": "original", "mode": "fit"},
        {"focus_x": -0.1},
        {"focus_y": 1.1},
        '{"focus_x": NaN}',
        '{"focus_y": Infinity}',
    ],
)
def test_preview_finalize_rejects_invalid_framing_before_manager_lookup(
    tmp_path: Path, payload: dict[str, object] | str
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = (
            client.post("/api/previews/missing/finalize", json=payload)
            if isinstance(payload, dict)
            else client.post(
                "/api/previews/missing/finalize",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
        )

        assert response.status_code == 422
        assert app.state.manager.finalize_calls == []


@pytest.mark.parametrize(
    ("ratio", "mode"),
    [("4:3", "fit"), ("4:3", "crop"), ("3:4", "fit"), ("3:4", "crop")],
)
def test_preview_finalize_accepts_four_three_and_three_four(
    tmp_path: Path, ratio: str, mode: str
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/previews/preview-id/finalize",
            json={"ratio": ratio, "mode": mode, "focus_x": 0.25, "focus_y": 0.75},
        )

        assert response.status_code == 202
        assert app.state.manager.finalize_calls == [
            ("preview-id", Framing(ratio, mode, 0.25, 0.75))
        ]


def test_preview_api_prepares_reads_finalizes_and_cancels(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        created = client.post(
            "/api/previews",
            json={"url": " https://youtu.be/abc123DEF45 ", "allow_duplicate": True},
        )
        read = client.get("/api/previews/preview-id")
        finalized = client.post(
            "/api/previews/preview-id/finalize",
            json={"ratio": "9:16", "mode": "crop", "focus_x": 0.25, "focus_y": 0.75},
        )
        cancelled = client.delete("/api/previews/preview-id")

        assert created.status_code == 202
        assert created.json() == asdict(app.state.manager.snapshot)
        assert app.state.manager.prepare_calls == [("https://youtu.be/abc123DEF45", True)]
        assert read.status_code == 200 and read.json() == created.json()
        assert finalized.status_code == 202
        assert app.state.manager.finalize_calls == [
            ("preview-id", Framing("9:16", "crop", 0.25, 0.75))
        ]
        assert cancelled.status_code == 200
        assert app.state.manager.cancel_calls == ["preview-id"]


@pytest.mark.parametrize("stage", ["checking", "preview_ready"])
def test_current_preview_returns_complete_latest_snapshot_without_route_collision(
    tmp_path: Path, stage: str
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        app.state.manager.snapshot = JobSnapshot(
            stage=stage,
            url="https://youtu.be/current",
            preview_id="current-id",
            progress_percent=12.5,
            title="Current preview",
            width=1920,
            height=1080,
        )
        app.state.manager.current_snapshot_value = app.state.manager.snapshot

        response = client.get("/api/previews/current")

        assert response.status_code == 200
        assert response.json() == asdict(app.state.manager.snapshot)
        assert app.state.manager.current_snapshot_calls == 1
        assert app.state.manager.get_snapshot_calls == 0
        assert app.state.manager.status_calls == []


def test_current_preview_returns_stable_404_when_no_snapshot_exists(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        app.state.manager.current_snapshot_value = None

        response = client.get("/api/previews/current")

        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "preview_not_found"
        assert app.state.manager.current_snapshot_calls == 1
        assert app.state.manager.get_snapshot_calls == 0
        assert app.state.manager.status_calls == []


def test_preview_api_rejects_unsupported_or_extra_prepare_request_fields(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        unsupported = client.post("/api/previews", json={"url": "https://example.com/video"})
        extra = client.post(
            "/api/previews", json={"url": "https://youtu.be/abc123DEF45", "other": True}
        )

        assert unsupported.status_code == 422
        assert unsupported.json()["detail"]["code"] == "unsupported_url"
        assert extra.status_code == 422
        assert app.state.manager.prepare_calls == []


@pytest.mark.parametrize("allow_duplicate", ["yes", "false", 0, 1])
def test_preview_api_rejects_non_boolean_allow_duplicate(
    tmp_path: Path, allow_duplicate: object
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/previews",
            json={"url": "https://youtu.be/abc123DEF45", "allow_duplicate": allow_duplicate},
        )

        assert response.status_code == 422
        assert app.state.manager.prepare_calls == []


@pytest.mark.parametrize("focus", [{"focus_x": "0.25"}, {"focus_y": "0.25"}])
def test_preview_finalize_rejects_string_focus_before_manager_lookup(
    tmp_path: Path, focus: dict[str, str]
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/previews/preview-id/finalize",
            json={"ratio": "1:1", "mode": "fit", **focus},
        )

        assert response.status_code == 422
        assert app.state.manager.finalize_calls == []


def test_preview_finalize_accepts_numeric_focus_coordinates(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/previews/preview-id/finalize",
            json={"ratio": "1:1", "mode": "fit", "focus_x": 0, "focus_y": 1.0},
        )

        assert response.status_code == 202
        assert app.state.manager.finalize_calls == [
            ("preview-id", Framing("1:1", "fit", 0.0, 1.0))
        ]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (DownloadBusyError("busy"), 409, "download_busy"),
        (PreviewNotFoundError("missing"), 404, "preview_not_found"),
        (PreviewExpiredError("expired"), 410, "preview_expired"),
        (PreviewInvalidStateError("invalid"), 409, "preview_state"),
    ],
)
def test_preview_api_maps_manager_errors(tmp_path: Path, error: Exception, status: int, code: str) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        app.state.manager.error = error
        response = client.get("/api/previews/preview-id")

        assert response.status_code == status
        assert response.json()["detail"]["code"] == code
        assert str(app.state.manager.preview_file) not in response.text


def test_preview_stream_does_not_hide_unexpected_manager_errors(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        app.state.manager.error = TypeError("programming error")
        response = client.get("/api/previews/preview-id/stream")

        assert response.status_code == 500


@pytest.mark.parametrize(
    ("method", "range_header", "status", "body", "content_range"),
    [
        ("get", None, 200, b"0123456789", None),
        ("head", None, 200, b"", None),
        ("head", "bytes=2-5", 200, b"", None),
        ("head", "bytes=99-", 200, b"", None),
        ("get", "bytes=2-5", 206, b"2345", "bytes 2-5/10"),
        ("get", "Bytes=2-5", 206, b"2345", "bytes 2-5/10"),
        ("get", "bytes=3-", 206, b"3456789", "bytes 3-9/10"),
        ("get", "bytes=-4", 206, b"6789", "bytes 6-9/10"),
    ],
)
def test_preview_stream_uses_shared_range_contract(
    tmp_path: Path,
    method: str,
    range_header: str | None,
    status: int,
    body: bytes,
    content_range: str | None,
) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = getattr(client, method)(
            "/api/previews/preview-id/stream",
            headers={"Range": range_header} if range_header else {},
        )

        assert response.status_code == status
        assert response.content == body
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["content-length"] == str(len(body) if method == "get" else 10)
        assert response.headers.get("content-range") == content_range
        assert response.headers["content-type"].startswith("video/mp4")


def test_stream_closes_handle_on_asgi_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import api as api_module

    class SlowHandle(io.BytesIO):
        def __init__(self, value: bytes) -> None:
            super().__init__(value)
            self.close_calls = 0

        def read(self, size: int = -1) -> bytes:
            time.sleep(0.1)
            return super().read(size)

        def close(self) -> None:
            self.close_calls += 1
            super().close()

        def fileno(self) -> int:
            return 0

    path = tmp_path / "preview.mp4"
    path.write_bytes(b"x" * (128 * 1024))
    handle = SlowHandle(path.read_bytes())
    monkeypatch.setattr(Path, "open", lambda *_: handle)
    monkeypatch.setattr(api_module.os, "fstat", lambda _: path.stat())
    request = api_module.Request({"type": "http", "method": "GET", "headers": []})
    response = api_module._stream_path(path, request)

    async def disconnecting_request() -> None:
        calls = 0

        async def receive() -> dict[str, object]:
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"type": "http.request"}
            await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(_: dict[str, object]) -> None:
            return

        await response(
            {"type": "http", "asgi": {"spec_version": "2.0"}, "method": "GET"},
            receive,
            send,
        )

    asyncio.run(disconnecting_request())
    assert handle.closed
    assert handle.close_calls == 1


def test_stream_does_not_open_handle_before_asgi_start_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import api as api_module

    class TrackedHandle(io.BytesIO):
        def __init__(self, value: bytes) -> None:
            super().__init__(value)
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            super().close()

        def fileno(self) -> int:
            return 0

    path = tmp_path / "preview.mp4"
    path.write_bytes(b"preview")
    content = path.read_bytes()
    opened: list[TrackedHandle] = []

    def open_file(*_: object) -> TrackedHandle:
        handle = TrackedHandle(content)
        opened.append(handle)
        return handle

    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(api_module.os, "fstat", lambda _: path.stat())
    request = api_module.Request({"type": "http", "method": "GET", "headers": []})
    response = api_module._stream_path(path, request)

    async def cancelled_start() -> None:
        started = asyncio.Event()

        async def receive() -> dict[str, object]:
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}

        async def send(message: dict[str, object]) -> None:
            if message["type"] == "http.response.start":
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(
            response(
                {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"},
                receive,
                send,
            )
        )
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(cancelled_start())
    assert len(opened) == 1
    assert opened[0].closed
    assert opened[0].close_calls == 1


def test_stream_does_not_open_handle_when_asgi_start_send_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import api as api_module
    from starlette.requests import ClientDisconnect

    class TrackedHandle(io.BytesIO):
        def __init__(self, value: bytes) -> None:
            super().__init__(value)
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            super().close()

        def fileno(self) -> int:
            return 0

    path = tmp_path / "preview.mp4"
    path.write_bytes(b"preview")
    content = path.read_bytes()
    opened: list[TrackedHandle] = []

    def open_file(*_: object) -> TrackedHandle:
        handle = TrackedHandle(content)
        opened.append(handle)
        return handle

    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(api_module.os, "fstat", lambda _: path.stat())
    request = api_module.Request({"type": "http", "method": "GET", "headers": []})
    response = api_module._stream_path(path, request)

    async def failed_start() -> None:
        async def receive() -> dict[str, object]:
            return {"type": "http.disconnect"}

        async def send(_: dict[str, object]) -> None:
            raise OSError("client disconnected")

        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "GET"},
            receive,
            send,
        )

    with pytest.raises(ClientDisconnect):
        asyncio.run(failed_start())
    assert len(opened) == 1
    assert opened[0].closed
    assert opened[0].close_calls == 1


def test_preview_stream_open_failure_returns_unavailable_before_success_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = preview_api_app(tmp_path)

    def fail_open(*_: object, **__: object) -> None:
        raise FileNotFoundError()

    with TestClient(app) as client:
        monkeypatch.setattr(Path, "open", fail_open)
        response = client.get("/api/previews/preview-id/stream")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "preview_unavailable"
    assert "accept-ranges" not in response.headers


@pytest.mark.parametrize("range_header", ["bytes=10-", "bytes=5-4", "bytes=-0", "bytes=0-1,3-4"])
def test_preview_stream_rejects_invalid_ranges(tmp_path: Path, range_header: str) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        response = client.get("/api/previews/preview-id/stream", headers={"Range": range_header})

        assert response.status_code == 416
        assert response.headers["content-range"] == "bytes */10"
        assert response.headers["accept-ranges"] == "bytes"


def test_preview_stream_ignores_unknown_range_units_and_accepts_large_suffixes(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        unknown = client.get("/api/previews/preview-id/stream", headers={"Range": "items=0-1"})
        huge_suffix = client.get(
            "/api/previews/preview-id/stream", headers={"Range": f"bytes=-{'9' * 5000}"}
        )

        assert unknown.status_code == 200
        assert unknown.content == b"0123456789"
        assert unknown.headers["content-length"] == "10"
        assert huge_suffix.status_code == 206
        assert huge_suffix.content == b"0123456789"
        assert huge_suffix.headers["content-length"] == "10"
        assert unknown.headers.get("content-range") is None
        assert huge_suffix.headers["content-range"] == "bytes 0-9/10"


def test_preview_stream_zero_byte_and_unavailable_paths_are_safe(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    with TestClient(app) as client:
        app.state.manager.preview_file.write_bytes(b"")
        head = client.head("/api/previews/preview-id/stream")
        ranged = client.get("/api/previews/preview-id/stream", headers={"Range": "bytes=0-"})
        app.state.manager.preview_file.unlink()
        missing = client.get("/api/previews/preview-id/stream")

        assert head.status_code == 200 and head.headers["content-length"] == "0"
        assert ranged.status_code == 416 and ranged.headers["content-range"] == "bytes */0"
        assert missing.status_code in {404, 503}
        assert missing.json()["detail"]["code"] == "preview_unavailable"
        assert str(app.state.manager.preview_file) not in missing.text


def test_preview_stream_rejects_unmanaged_and_symlink_paths(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    with TestClient(app) as client:
        app.state.manager.preview_file = outside
        unmanaged = client.get("/api/previews/preview-id/stream")

        managed = app.state.library.temp_dir / "preview-id" / "preview.mp4"
        app.state.manager.preview_file = managed
        managed.unlink()
        try:
            managed.symlink_to(outside)
        except OSError as error:
            pytest.skip(f"symlinks are unavailable: {error}")
        linked = client.get("/api/previews/preview-id/stream")

        assert unmanaged.status_code in {404, 503}
        assert unmanaged.json()["detail"]["code"] == "preview_unavailable"
        assert linked.status_code in {404, 503}
        assert linked.json()["detail"]["code"] == "preview_unavailable"
        assert outside.read_bytes() == b"secret"


def test_preview_stream_rejects_junction_paths(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    outside = tmp_path / "outside-preview"
    outside.mkdir()
    (outside / "preview.mp4").write_bytes(b"secret")
    with TestClient(app) as client:
        managed = app.state.library.temp_dir / "preview-id"
        managed.joinpath("preview.mp4").unlink()
        managed.rmdir()
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(managed), str(outside)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            pytest.skip(f"junctions are unavailable: {result.stderr}")
        assert managed.is_junction()
        linked = client.get("/api/previews/preview-id/stream")

        assert linked.status_code in {404, 503}
        assert linked.json()["detail"]["code"] == "preview_unavailable"
        assert outside.joinpath("preview.mp4").read_bytes() == b"secret"


def test_preview_stream_rejects_temp_root_junction(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    outside = tmp_path / "outside-temp"
    preview = outside / "preview-id" / "preview.mp4"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"secret")
    with TestClient(app) as client:
        temp_dir = app.state.library.temp_dir
        app.state.manager.preview_file.unlink()
        app.state.manager.preview_file.parent.rmdir()
        temp_dir.rmdir()
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(temp_dir), str(outside)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            pytest.skip(f"junctions are unavailable: {result.stderr}")
        assert temp_dir.is_junction()
        streamed = client.get("/api/previews/preview-id/stream")

        assert streamed.status_code in {404, 503}
        assert streamed.json()["detail"]["code"] == "preview_unavailable"
        assert preview.read_bytes() == b"secret"


def test_preview_stream_rejects_metadata_ancestor_junction(tmp_path: Path) -> None:
    app = preview_api_app(tmp_path)
    managed_root = tmp_path / "managed-root"
    managed_root.mkdir()
    outside = tmp_path / "outside-metadata"
    preview = outside / "tmp" / "preview-id" / "preview.mp4"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"secret")
    metadata_dir = managed_root / ".downloader"
    with TestClient(app) as client:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(metadata_dir), str(outside)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            pytest.skip(f"junctions are unavailable: {result.stderr}")
        library = app.state.library
        library.root = managed_root
        library.metadata_dir = metadata_dir
        library.temp_dir = metadata_dir / "tmp"
        app.state.manager.preview_file = library.temp_dir / "preview-id" / "preview.mp4"
        assert metadata_dir.is_junction()
        streamed = client.get("/api/previews/preview-id/stream")

        assert streamed.status_code in {404, 503}
        assert streamed.json()["detail"]["code"] == "preview_unavailable"
        assert preview.read_bytes() == b"secret"


def test_download_start_and_current_status_validate_one_supported_link(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"), manager_factory=StubManager)
    with TestClient(app) as client:
        empty = client.get("/api/downloads/current")
        started = client.post("/api/downloads", json={"url": "https://youtu.be/abc123DEF45"})
        current = client.get("/api/downloads/current")
        unsupported = client.post("/api/downloads", json={"url": "https://example.com/video"})
        extra = client.post(
            "/api/downloads", json={"url": "https://youtu.be/abc123DEF45", "other": "link"}
        )

        assert empty.status_code == 404
        assert started.status_code == 202
        assert started.json() == asdict(JobSnapshot(stage="checking", url="https://youtu.be/abc123DEF45"))
        assert current.json() == started.json()
        assert unsupported.status_code == 422
        assert unsupported.json()["detail"]["code"] == "unsupported_url"
        assert extra.status_code == 422


def test_download_api_returns_known_direct_duplicate_without_metadata_extraction(
    tmp_path: Path,
) -> None:
    def manager_factory(repository: object, library: object) -> DownloadManager:
        def forbidden(_: str) -> object:
            raise AssertionError("metadata extraction must not run for a known direct video id")

        return DownloadManager(
            repository,
            library,
            catalog=VideoCatalog(repository, metadata_extractor=forbidden),
        )

    app = create_app(
        settings_for(tmp_path / "library"), manager_factory=manager_factory
    )
    with TestClient(app) as client:
        existing = add_video(app, name="abc123DEF45")

        started = client.post(
            "/api/downloads",
            json={"url": "https://youtu.be/abc123DEF45?utm_source=duplicate"},
        )
        deadline = time.monotonic() + 2
        current = client.get("/api/downloads/current")
        while current.json()["stage"] == "checking" and time.monotonic() < deadline:
            time.sleep(0.01)
            current = client.get("/api/downloads/current")

        assert started.status_code == 202
        assert current.json()["stage"] == "duplicate"
        assert current.json()["record_id"] == existing.id
        assert current.json()["location"] == "bank"
        assert app.state.repository.list_videos()[1] == 1


def test_download_api_with_real_manager_reaches_bank(tmp_path: Path) -> None:
    def manager_factory(repository: object, library: object) -> DownloadManager:
        def extract(url: str) -> MediaMetadata:
            return MediaMetadata(
                platform="youtube",
                video_id="abc123DEF45",
                source_url=url,
                canonical_url="https://www.youtube.com/watch?v=abc123DEF45",
                title="API download",
                uploader="Uploader",
                duration_seconds=1.0,
                width=1280,
                height=720,
                thumbnail_url=None,
            )

        def download(_: str, job_dir: Path, **__: object) -> Path:
            source = job_dir / "source.mkv"
            source.write_bytes(b"source")
            return source

        probe = MediaProbe("mp4", "h264", 1280, 720, True, "aac")

        def normalize(_: Path, output: Path) -> MediaResult:
            output.write_bytes(b"preview")
            return MediaResult(output, probe)

        def render(_: Path, output: Path, framing: Framing) -> MediaResult:
            assert framing == Framing()
            output.write_bytes(b"final")
            return MediaResult(output, probe)

        return DownloadManager(
            repository,
            library,
            catalog=VideoCatalog(repository, metadata_extractor=extract),
            media_downloader=download,
            normalizer=normalize,
            renderer=render,
            thumbnail_fetcher=lambda *_: None,
        )

    app = create_app(
        settings_for(tmp_path / "library"), manager_factory=manager_factory
    )
    with TestClient(app) as client:
        started = client.post("/api/downloads", json={"url": "https://youtu.be/abc123DEF45"})
        preview_id = started.json()["preview_id"]
        deadline = time.monotonic() + 2
        current = client.get("/api/downloads/current")
        while current.json()["stage"] != "completed" and time.monotonic() < deadline:
            time.sleep(0.01)
            current = client.get("/api/downloads/current")

        assert started.status_code == 202 and preview_id
        assert current.json()["stage"] == "completed"
        record = app.state.repository.get_by_id(current.json()["record_id"])
        assert record is not None and record.status == "bank" and record.file_path
        assert app.state.library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"final"
