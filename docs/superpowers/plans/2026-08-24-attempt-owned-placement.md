# Attempt-Owned Placement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Thay giao thức `pending/final` bằng filename có token riêng cho từng lần tải để startup recovery không thể xóa file không thuộc download attempt.

**Architecture:** Mỗi attempt tạo một UUID và đặt file trực tiếp vào `Bank/` với hậu tố `__lvdl_<uuid>.mp4`. Journal chỉ lưu source, final và token; recovery chỉ thao tác với final khi token, filename và đường dẫn đều hợp lệ, đồng thời giữ nguyên file mà database đang theo dõi.

**Tech Stack:** Python 3.13, pathlib, uuid, JSON journal, SQLite repository, pytest, FastAPI lifespan, Docker Desktop.

---

## Cấu trúc file

- `app/library.py`: tạo tokenized filename, ghi/validate journal và recovery an toàn.
- `app/jobs.py`: gọi placement mới, rollback khi DB handoff lỗi và giữ journal khi cleanup lỗi.
- `app/main.py`: gọi recovery mới trước cleanup temp.
- `tests/test_library.py`: unit tests cho filename/token/path và hard-link/copy fallback.
- `tests/test_jobs.py`: integration tests cho DB handoff failure và rollback.
- `tests/test_startup.py`: fault-injection tests cho crash, retry, collision và idempotence.

### Task 1: Tokenized placement không dùng pending/collision loop

**Files:**
- Modify: `app/library.py`
- Modify: `tests/test_library.py`

- [ ] **Step 1: Viết test RED cho filename thuộc attempt**

```python
def test_place_completed_uses_attempt_owned_filename(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    first_job = library.temp_dir / "first"
    second_job = library.temp_dir / "second"
    first_job.mkdir()
    second_job.mkdir()
    first = first_job / "normalized.mp4"
    second = second_job / "normalized.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    first_relative = library.place_completed(
        first, "youtube_abc_Title.mp4", "youtube", "abc", record_id=1
    )
    second_relative = library.place_completed(
        second, "youtube_abc_Title.mp4", "youtube", "abc", record_id=1
    )

    pattern = re.compile(r"^youtube_abc_Title__lvdl_[0-9a-f]{32}\.mp4$")
    assert pattern.fullmatch(first_relative.name)
    assert pattern.fullmatch(second_relative.name)
    assert first_relative != second_relative
```

- [ ] **Step 2: Chạy test và xác nhận RED**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_library.py::test_place_completed_uses_attempt_owned_filename -v
```

Expected: FAIL vì implementation hiện tạo `pending` và filename không có `__lvdl_<uuid>`.

- [ ] **Step 3: Viết test RED cho journal schema mới**

```python
journal = json.loads((first_job / "placement.json").read_text(encoding="utf-8"))
assert set(journal) == {"record_id", "source_path", "final_path", "placement_token"}
assert journal["placement_token"] in journal["final_path"]
assert "pending_path" not in journal
```

- [ ] **Step 4: Implement placement tối thiểu**

```python
_PLACEMENT_SUFFIX = re.compile(r"__lvdl_([0-9a-f]{32})\.mp4$")

def _attempt_filename(self, filename: str, token: str) -> str:
    stem = Path(filename).stem
    suffix = f"__lvdl_{token}.mp4"
    stem = self._truncate_utf8(
        stem,
        self.max_filename_length - len(suffix.encode("utf-8")),
    )
    return f"{stem}{suffix}"
```

`place_completed()` tạo UUID mới, xác nhận path chưa tồn tại, ghi journal rồi move source thẳng tới final bằng `_move_without_overwrite()`. Không gọi `_collision_candidate()` và không tạo `.pending-*`.

- [ ] **Step 5: Chạy focused tests và giữ GREEN**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_library.py -v
```

Expected: toàn bộ `tests/test_library.py` PASS.

- [ ] **Step 6: Commit task**

```powershell
git add app/library.py tests/test_library.py
git commit -m "refactor: use attempt-owned bank filenames"
```

### Task 2: Recovery chỉ thao tác với path có ownership hợp lệ

**Files:**
- Modify: `app/library.py`
- Modify: `app/main.py`
- Modify: `tests/test_startup.py`

- [ ] **Step 1: Viết RED cho collision không liên quan**

Tạo file `Bank/youtube_id_Title.mp4` chứa `unrelated-user-file`, fault-inject crash trước move thành công, rồi khởi động app. Test phải xác nhận file không liên quan còn nguyên và không bị đổi tên.

- [ ] **Step 2: Viết RED cho journal/token giả**

```python
@pytest.mark.parametrize(
    "token, final_name",
    [
        ("not-a-uuid", "video__lvdl_not-a-uuid.mp4"),
        ("a" * 32, "video__lvdl_" + "b" * 32 + ".mp4"),
        ("a" * 32, "normal-video.mp4"),
    ],
)
def test_startup_rejects_invalid_attempt_ownership(
    tmp_path: Path, token: str, final_name: str
) -> None:
    settings = settings_for(tmp_path / "library")
    library = Library(settings.library_root)
    library.ensure_structure()
    job_dir = library.temp_dir / "invalid-journal"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"source")
    final = library.bank_dir / final_name
    final.write_bytes(b"unrelated")
    (job_dir / "placement.json").write_text(
        json.dumps(
            {
                "record_id": 1,
                "source_path": str(source.relative_to(library.root)),
                "final_path": str(final.relative_to(library.root)),
                "placement_token": token,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(LibraryInitializationError):
        with TestClient(create_app(settings)):
            pass

    assert final.read_bytes() == b"unrelated"
```

Expected: startup ném `LibraryInitializationError` và không thay đổi file Bank.

- [ ] **Step 3: Implement parser/validation tập trung**

```python
@dataclass(frozen=True)
class AttemptPlacement:
    record_id: int
    source: Path
    final: Path
    token: str

def _read_attempt_placement(self, journal: Path) -> AttemptPlacement:
    data = json.loads(journal.read_text(encoding="utf-8"))
    token = str(data["placement_token"])
    UUID(hex=token)
    source = self.resolve_relative_path(Path(data["source_path"]))
    final = self.resolve_relative_path(Path(data["final_path"]))
    match = _PLACEMENT_SUFFIX.search(final.name)
    if match is None or match.group(1) != token or final.parent != self.bank_dir:
        raise ValueError("placement token does not own final path")
    return AttemptPlacement(
        record_id=int(data["record_id"]),
        source=source,
        final=final,
        token=token,
    )
```

Chỉ thêm dataclass/helper nếu nó loại bỏ việc parse lặp lại.

- [ ] **Step 4: Implement recovery idempotent**

```python
if status == "bank" and tracked == final:
    journal.unlink(missing_ok=True)
    return

if final.exists():
    if source.exists():
        final.unlink()
    else:
        self._move_without_overwrite(final, source)

journal.unlink(missing_ok=True)
```

Mọi unlink/move final chỉ chạy sau validation token/path. `cleanup_abandoned_temp()` chỉ chạy sau reconciliation.

- [ ] **Step 5: Viết regressions cho crash states**

Bao phủ riêng: unrelated collision; stale final sau retry; committed journal; recovery chạy hai lần; invalid token/path; legacy journal được từ chối hoặc xử lý bảo thủ mà không mutate final mơ hồ.

- [ ] **Step 6: Chạy focused startup tests**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_startup.py -v
```

Expected: PASS và journal mới không còn `pending_path`.

- [ ] **Step 7: Commit task**

```powershell
git add app/library.py app/main.py tests/test_startup.py
git commit -m "fix: recover only attempt-owned placements"
```

### Task 3: Handoff failure, copy fallback và cleanup state

**Files:**
- Modify: `app/jobs.py`
- Modify: `app/library.py`
- Modify: `tests/test_jobs.py`
- Modify: `tests/test_library.py`
- Modify: `tests/test_startup.py`

- [ ] **Step 1: Viết RED cho DB handoff failure**

Fault-inject `repository.transition(record.id, "bank", file_path=str(relative_path))` lỗi sau placement. Rollback thành công phải để `Bank/` không có tokenized file; rollback lỗi phải giữ journal và attempt-owned final cho startup, không được xóa job dir.

- [ ] **Step 2: Viết RED cho copy fallback**

```python
def unsupported_hardlink(*_: object) -> None:
    raise OSError(errno.EPERM, "hard links unavailable")

monkeypatch.setattr(os, "link", unsupported_hardlink)
relative = library.place_completed(
    source,
    "youtube_abc_Title.mp4",
    "youtube",
    "abc",
    record_id=1,
)
assert library.resolve_relative_path(relative).read_bytes() == b"video"
```

Thêm DB failure/restart để xác nhận copy-created final chỉ bị recovery xử lý khi token hợp lệ.

- [ ] **Step 3: Sửa manager rollback/cleanup tối thiểu**

```python
rollback_resolved = False
if placed_path is not None and job_dir is not None:
    try:
        self.library.return_completed_to_temp(placed_path, job_dir / "rolled-back.mp4")
        self.library.finish_placement(job_dir)
        rollback_resolved = True
    except Exception:
        logger.exception("Could not roll back uncommitted Bank file")
if rollback_resolved or placed_path is None:
    self._cleanup(job_dir)
```

`placed_path` chỉ được clear sau khi DB transition trả record `bank`. Cleanup failure phải log và giữ ownership state cho startup.

- [ ] **Step 4: Chạy Phase 3 focused tests**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_library.py tests/test_jobs.py tests/test_startup.py tests/test_media.py tests/test_thumbnails.py tests/test_downloader.py -v
```

Expected: PASS; fault injections không để file không track trong `Bank/`.

- [ ] **Step 5: Commit task**

```powershell
git add app/jobs.py app/library.py tests/test_jobs.py tests/test_library.py tests/test_startup.py
git commit -m "fix: preserve placement ownership through failures"
```

### Task 4: Xác minh và review

**Files:**
- Verify: toàn bộ repository
- Không có file production dự kiến sửa trong task này; finding mới phải bắt đầu bằng một regression test riêng trước khi sửa đúng file gây lỗi.

- [ ] **Step 1: Chạy full suite**

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: tất cả tests PASS; chỉ warning Starlette/httpx đã biết được phép còn.

- [ ] **Step 2: Compile và kiểm tra diff**

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
git diff --check f93972b HEAD
git status --short
```

Expected: exit code `0`, worktree sạch sau commit.

- [ ] **Step 3: Docker smoke**

```powershell
docker compose build
docker run --rm local-video-downloader-app ffmpeg -version
docker run --rm local-video-downloader-app ffprobe -version
```

Expected: image build thành công; FFmpeg và FFprobe chạy trong container.

- [ ] **Step 4: Spec review độc lập**

Reviewer phải tái hiện sáu ca bắt buộc trong design và trả `✅ Spec compliant` trước quality review.

- [ ] **Step 5: Quality review độc lập**

Reviewer tập trung vào data loss, ownership ambiguity, path containment, copy fallback và cleanup. Mọi Critical/Important phải được sửa bằng regression test rồi re-review.

- [ ] **Step 6: Cập nhật tracking**

Chỉ khi cả hai review đạt, giữ Phase 3 được đánh dấu hoàn tất trong `implementation_plan.md`.
