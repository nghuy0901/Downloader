# Live smoke Local Video Downloader - 2026-08-24

## Kết luận

Trạng thái evidence lịch sử 2026-08-24: **DONE_WITH_CONCERNS**. Các kết quả PASS
bên dưới chỉ áp dụng cho image và thời điểm smoke ngày 2026-08-24; chúng không phải
là acceptance release/HEAD hiện tại.

- Instagram Reel: PASS với một video có H.264 và AAC.
- YouTube Short: PASS với một video có H.264 và AAC, được hạ kích thước đúng giới hạn.
- TikTok: PASS end-to-end một lượt sau bugfix giữ lại metadata extraction đã thành công để tải, với MP4 H.264/AAC 1080x1920.
- TikTok tracking duplicate: PASS sau bugfix tra ID trực tiếp trước network. Sau restart, cùng record trả duplicate ngay trong `bank`, `used` và `missing` mà không phụ thuộc JS challenge.
- Final image sau chuỗi sửa cookie/session: PASS live regression lại cả TikTok, Instagram Reel và YouTube Short trên cùng một image. Cookie do extractor tạo được giữ cho bước tải nhưng không còn nằm trong metadata công khai.
- TikTok vẫn có concern bên ngoài cho video chưa có trong database: metadata probe đầu của follow-up mới vẫn có thể fail ngẫu nhiên ở JS challenge trước khi app có `record_id`. Không dùng cookie, đăng nhập, proxy, retry production hay dịch vụ tải bên thứ ba.
- Cả ba nền tảng đã tải thành công ít nhất một video thực tế và duplicate biến thể TikTok đã được xác nhận live trên image lịch sử này.
- Trạng thái release/HEAD hiện tại theo Task 11/12: **BLOCKED**. YouTube live đã
  pass, nhưng TikTok live vẫn bị JS challenge bên ngoài; vì vậy acceptance tổng hợp
  ba nền tảng vẫn mở, ngoài hai acceptance Windows thủ công còn pending.

## Môi trường

- Thời điểm: 2026-08-24, múi giờ Asia/Bangkok.
- Host: Windows 11 build 26200; Docker Engine 29.1.3; Docker Compose 2.40.3-desktop.1.
- Stack cô lập: project `lvdl_smoke_2a257f0bc3`, bind `127.0.0.1:53872`, thư viện tạm `%TEMP%\lvdl-smoke-2a257f0bc3`.
- Follow-up single-extraction: project `lvdl_single_extract_mt6updq1`, bind `127.0.0.1:57349`, thư viện tạm `%TEMP%\lvdl_single_extract_mt6updq1`.
- Follow-up duplicate pre-network: project `lvdl_duplicate_0824a`, bind `127.0.0.1:56271`, thư viện tạm `%TEMP%\lvdl-duplicate-0824a`.
- Final cookie/session regression: project `lvdl_final_0c12d879e2`, bind `127.0.0.1:52246`, thư viện tạm `%TEMP%\lvdl-final-0c12d879e2`.
- Container: Python 3.13.15 trên Linux/WSL2; `yt-dlp` stable 2026.08.19 (`594bd50c2`); FFmpeg/ffprobe 7.1.5.
- Health: container ở trạng thái `healthy`; `GET /health` trả `{"status":"ok"}`; thư viện writable.

## URL công khai đã thử

Trong lượt smoke lịch sử 2026-08-24/Task 10, không vượt quá giới hạn candidate đã
được duyệt: ba URL `_TESTS` ban đầu cho TikTok, sau đó thêm đúng hai URL mới từ một
tìm kiếm web tập trung; Instagram dùng ba candidate `_TESTS`; YouTube dùng hai
candidate `_TESTS`. Ma trận Task 11 ngày 2026-08-25 bổ sung YouTube candidate thứ
ba `https://www.youtube.com/watch?v=dQw4w9WgXcQ`.

### TikTok

1. `https://www.tiktok.com/@leenabhushan/video/6748451240264420610`
2. `https://www.tiktok.com/@pokemonlife22/video/7059698374567611694`
3. `https://www.tiktok.com/@_le_cannibale_/video/7139980461132074283`
4. `https://www.tiktok.com/@zee_styledit_/video/7675417576897252639`
5. `https://www.tiktok.com/@tntsportsfootball/video/7674666675052104982`

Ba URL `_TESTS` đều fail metadata probe với:

```text
Unable to extract universal data for rehydration
```

Hai URL mới ban đầu probe metadata thành công trên host:

| URL | ID | Metadata probe |
| --- | --- | --- |
| `@zee_styledit_` | `7675417576897252639` | 22 giây, 1080x1920 |
| `@tntsportsfootball` | `7674666675052104982` | 25 giây, 1080x1920 |

Trong smoke trước bugfix, cả hai lượt `POST /api/downloads` đều dừng ở `checking`, không tạo record, và snapshot cuối là:

```json
{"stage":"failed","record_id":null,"error_code":"general","error_message":"The download failed. Retry the video or update yt-dlp."}
```

Verbose differential sau đó trên cùng URL `7675417576897252639` cho kết quả giống nhau ở host và container:

```text
yt-dlp stable@2026.08.19 [594bd50c2], 1744 extractors
Request Handlers: urllib; Proxy map: {}; JS runtimes: none
Webpage size: 1462 bytes
Solving JS challenge using native Python implementation
Webpage with challenge cookie: 44063 bytes
ERROR: Unable to extract universal data for rehydration
exit code: 1
```

Host từng probe thành công rồi cũng fail ở lần verbose sau, nên đây là giới hạn response/extractor bên ngoài không ổn định, không phải lỗi production được tái hiện riêng trong app.

Follow-up sau bugfix single-extraction dùng lại URL `7675417576897252639`, không đổi downloader options:

1. Lượt API đầu fail ở metadata với `record_id=null` và cùng lỗi rehydration.
2. Sau 15 giây, lượt thứ hai metadata-pass và hoàn tất thẳng tới `stage=completed`, `record_id=1`, `location=Bank/...mp4`; không có lần extract URL thứ hai trong download path.
3. Sau restart, một tracking-query variant dùng ngân sách manual còn lại nhưng lại fail ở metadata với `record_id=null`, nên chưa thể xác nhận duplicate variant live của TikTok.

Follow-up duplicate pre-network dùng cùng URL và image chứa bugfix mới:

1. Lượt manual đầu vẫn gặp challenge ngoài ứng dụng và fail với `record_id=null`.
2. Sau đúng 15 giây, lượt thứ hai hoàn tất với `record_id=1`; không cần lượt thứ ba.
3. Sau restart, tracking variant `?utm_source=duplicate-smoke` trả `duplicate`, `record_id=1`, `location=bank` trong 109 ms.
4. Sau move sang Used, variant mới trả `duplicate`, `location=used` trong 106 ms.
5. Sau xóa file có chủ đích và trigger reconcile, variant mới trả `duplicate`, `location=missing` trong 120 ms.
6. Mỗi probe duplicate giữ tổng record ở 1 và không tạo thêm file. Không có short TikTok URL cùng ID nào thu được an toàn trong phạm vi follow-up, nên không tìm thêm vô hạn.

Media được xác nhận lại trước khi tạo trạng thái missing: MP4 H.264 1080x1920, AAC stereo 44.1 kHz, duration 22.105011 giây và 11,676,003 byte. Đây là download live thật, không phải record/file seed.

Video TikTok đạt acceptance:

| Trường | Giá trị |
| --- | --- |
| URL | `https://www.tiktok.com/@zee_styledit_/video/7675417576897252639` |
| platform video ID | `7675417576897252639` |
| title | `If Effortless was an outfit ...` |
| uploader | `zee_styledit_` |
| duration | DB `22.0`; ffprobe `22.105011` giây |
| file size | 11,676,003 byte |
| thumbnail | HTTP 200, 57,843 byte |
| ffprobe | MP4 (`isom`), H.264 yuv420p 1080x1920, AAC stereo 44.1 kHz |

File đúng giới hạn portrait-aware (`1080x1920`), có audio và thumbnail. `Range: bytes=0-31` trả 206, `Content-Range: bytes 0-31/11676003`; phần đầu chứa `ftypisom`. Move `Bank -> Used -> Bank` pass, và restart giữ nguyên record/file.

### Instagram

Candidate probe:

1. `https://www.instagram.com/reel/Chunk8-jurw/`
2. `https://www.instagram.com/reel/CDUMkliABpa/`
3. `https://www.instagram.com/reels/Cop84x6u7CP/`

`Chunk8-jurw` tải thành công nhưng nguồn được extractor báo `acodec=none`; ffprobe xác nhận file 4.967 giây chỉ có H.264 720x1280. Video này không được dùng để kết luận acceptance có audio. Sau đó record này được dùng cho bài kiểm tra reconcile/missing.

Video đạt acceptance:

| Trường | Giá trị |
| --- | --- |
| URL | `https://www.instagram.com/reel/CDUMkliABpa/` |
| canonical URL | `https://www.instagram.com/reel/CDUMkliABpa` |
| platform video ID | `CDUMkliABpa` |
| title | `Video by clippedinandfree` |
| uploader | `Alina Jäger` |
| duration | DB `null`; ffprobe `13.504` giây |
| file | `Bank/instagram_CDUMkliABpa_Video by clippedinandfree__lvdl_e59643264f56428a8b9307ef71a8d2d7.mp4` |
| thumbnail | `.downloader/thumbnails/instagram_CDUMkliABpa.jpg` |
| kích thước file | 3,257,605 byte |
| ffprobe | MP4 (`isom`), H.264 Main 720x1280, AAC-LC stereo 48 kHz |

File và thumbnail đều tồn tại. Metadata nguồn là 720x1280 nên đầu ra giữ nguyên, không upscale; `min(width,height)=720 <= 1080` và `max(width,height)=1280 <= 1920`.

### YouTube Short

Candidate probe:

1. `https://www.youtube.com/shorts/BGQWPY4IigY` - 14 giây, 720x1280.
2. `https://www.youtube.com/shorts/18NGQq7p3LY` - 3 giây, metadata nguồn 2160x2964.

Video đạt acceptance:

| Trường | Giá trị |
| --- | --- |
| URL | `https://www.youtube.com/shorts/18NGQq7p3LY` |
| canonical URL | `https://www.youtube.com/watch?v=18NGQq7p3LY` |
| platform video ID | `18NGQq7p3LY` |
| title | `아이브 이서 장원영 리즈 삐끼삐끼 챌린지` |
| uploader | `이랑이` |
| duration | DB `3.0`; ffprobe `3.367` giây |
| file | `Used/youtube_18NGQq7p3LY_아이브 이서 장원영 리즈 삐끼삐끼 챌린지__lvdl_5ff04369f8be479085eeb2a18e8144ec.mp4` |
| thumbnail | `.downloader/thumbnails/youtube_18NGQq7p3LY.jpg` |
| kích thước file | 1,946,972 byte |
| ffprobe | MP4 (`isom`), H.264 High 1080x1482, AAC-LC stereo 44.1 kHz |

File và thumbnail đều tồn tại. Đầu ra được hạ từ metadata nguồn 2160x2964 xuống 1080x1482; `min(width,height)=1080` và `max(width,height)=1482`, đúng giới hạn portrait-aware và không upscale.

## Kiểm tra API và persistence

### Duplicate và restart

- Trước restart, Instagram tracking query và YouTube `/watch?v=...&utm_source=smoke` đều trả `stage=duplicate`, đúng `record_id`, `location=bank`; tổng record vẫn là 3 và không tạo file thứ hai.
- Sau `docker compose restart app`, health pass; hai biến thể tracking mới vẫn trả `duplicate`, `location=bank`; DB và file còn nguyên.
- Sau batch move, YouTube variant trả `duplicate`, `location=used`.
- Sau khi xóa thủ công file của record 1 và trigger reconcile, variant Instagram trả `duplicate`, `location=missing`.
- Follow-up TikTok giữ nguyên record 1 và file Bank qua restart; tracking-query duplicate không tới bước lookup vì metadata probe bên ngoài fail trước với `record_id=null`.
- Follow-up pre-network thay thế kết luận TikTok trước đó: sau restart, tracking variants trả duplicate ở `bank`, `used` và `missing` trong 106-120 ms. Tổng record giữ nguyên 1; số file không đổi trong từng duplicate probe.

### Batch move

- `POST /api/videos/move` với `ids=[1,2,3]`, destination `used`: cả ba result `success=true`, `status=used`; DB và file đều nằm trong `Used/`.
- `POST /api/videos/move` với `ids=[3]`, destination `bank`: result `success=true`, `status=bank`; DB và file quay lại `Bank/`.

### Missing/reconcile

- Xóa thủ công file record 1 trong thư viện tạm: 1,949,830 byte.
- `GET /api/videos?status=used` trigger reconcile; DB đổi sang `status=missing`, `error_code=file_missing`, message `The managed video file is missing.`
- Duplicate history tiếp tục chặn với `record_id=1`, `location=missing`.

### Range và player

- `GET /api/videos/2/stream` với `Range: bytes=0-31` trả `206 Partial Content`.
- Header: `Content-Range: bytes 0-31/1946972`, `Content-Length: 32`, `Accept-Ranges: bytes`.
- 32 byte đầu: `000000206674797069736F6D0000020069736F6D69736F32617663316D703431`, chứa chữ ký `ftypisom` hợp lệ.
- UI localhost hiển thị đúng Bank/Used. Mở player cho Instagram record 3: `readyState=4`, duration `13.504`, `videoWidth=720`, `videoHeight=1280`, `error=null`; browser đã nạp stream thành công.

## Final image regression sau sửa cookie/session

Image cuối tại commit `36b0f28` được build lại và chạy trên một project Compose cô
lập. Docker system test build/health/restart/recreate/persistence pass trước khi chạy
live regression.

Ba URL acceptance đều hoàn tất ngay lượt đầu:

| Nền tảng | Record | Kết quả ffprobe |
| --- | ---: | --- |
| TikTok `7675417576897252639` | 1 | MP4, H.264 yuv420p 1080x1920, AAC stereo 44.1 kHz, 22.105011 giây, 11,676,003 byte |
| Instagram `CDUMkliABpa` | 2 | MP4, H.264 yuv420p 720x1280, AAC stereo 48 kHz, 13.504 giây, 3,257,605 byte |
| YouTube `18NGQq7p3LY` | 3 | MP4, H.264 yuv420p 1080x1482, AAC stereo 44.1 kHz, 3.366893 giây, 1,946,972 byte |

Thumbnail của cả ba trả HTTP 200. Request `Range: bytes=0-31` của cả ba trả
`206 Partial Content`, đúng `Content-Range` và chữ ký `ftypisom`.

Batch move cả ba từ Bank sang Used thành công; YouTube được chuyển ngược về Bank.
Sau restart container, tracking variants trả duplicate mà không gọi extractor:

| Nền tảng | Vị trí | Thời gian |
| --- | --- | ---: |
| TikTok | `used` | 99 ms |
| Instagram | `used` | 77 ms |
| YouTube | `bank` | 77 ms |

Tổng record vẫn là 3. Container ở trạng thái `healthy`, bind
`127.0.0.1:52246`, dùng `restart: unless-stopped` và log không có
`ERROR`, traceback hay exception.

UI live hiển thị đúng `Bank 1` và `Used 2`. Player YouTube nạp thành công với
`readyState=4`, duration `3.366893`, kích thước `1080x1482`, `error=null`.
Chọn tất cả hai video trong Used làm hiện đúng thanh batch và nút
`Chuyển về Bank`.

## Cleanup

Container, network, image build riêng và thư viện tạm của smoke test ban đầu,
follow-up single-extraction, follow-up duplicate pre-network và final cookie/session
regression đều được xóa sau khi lưu báo cáo. Thư viện follow-up cuối được dọn sau
khi xác nhận không còn container/image liên quan. Không có video, thumbnail,
database hoặc log lớn nào được thêm vào Git.

## Xác minh HEAD sau hardening audio và setup

HEAD `2a71b53` được xác minh lại sau các thay đổi bắt buộc audio, rollback an toàn
cho `setup.ps1`.

### Automated và Docker

- Full suite: `294 passed, 12 skipped`, còn một cảnh báo deprecation từ
  `Starlette TestClient` trong dependency.
- Docker tests: `2 passed`, gồm build, bind mount, health, localhost binding,
  restart, recreate và persistence.
- `compileall`, `pip check`, `git diff --check` và `git status --short`: pass/sạch.
- Setup rollback đã qua spec review và quality review với project Compose cố định,
  preflight stopped/orphan/config-hash, khôi phục exact image/`.env`, `--wait`,
  post-restore service/state/health validation và second cleanup.

### Live regression trên HEAD

Project cô lập `lvdlverifyeb9eb16cc5` chạy tại `127.0.0.1:50488`, dùng thư viện
tạm `%TEMP%\lvdl-final-eb9eb16cc5`. Instagram và YouTube hoàn tất ngay lượt đầu:

| Nền tảng | Record | Kết quả ffprobe |
| --- | ---: | --- |
| Instagram `CDUMkliABpa` | 1 | MP4, H.264/AAC, 720x1280, 13.504 giây, 3,257,605 byte |
| YouTube `18NGQq7p3LY` | 2 | MP4, H.264/AAC, 1080x1482, 3.366893 giây, 1,946,972 byte |

- Thumbnail của cả hai trả HTTP 200; `Range: bytes=0-31` trả 206 với đúng
  `Content-Range` và `Content-Length: 32`.
- Batch move cả hai sang Used thành công; YouTube được chuyển ngược về Bank.
- Sau restart, Instagram tracking variant trả duplicate ở `used` trong 131 ms;
  YouTube tracking variant trả duplicate ở `bank` trong 123 ms. Tổng record vẫn 2.
- UI hiển thị `Bank 1`/`Used 1`; player YouTube có `readyState=4`, kích thước
  `1080x1482`, duration `3.366893`, `error=null`. Batch action Used hiển thị
  `Chuyển về Bank`; viewport 390 px không tràn ngang; console không có warning/error.

TikTok acceptance URL `7675417576897252639` fail hai lượt metadata probe có giới
hạn; candidate thay thế `7674666675052104982` cũng fail cùng lỗi yt-dlp:

```text
Unable to extract universal data for rehydration
```

Container vẫn healthy và không có record TikTok nào được tạo. Không thêm cookie,
login, proxy, production retry hoặc downloader website bên thứ ba. Kết quả này
không phủ nhận live pass TikTok trước đó trên cùng downloader pipeline, nhưng ngăn
việc tuyên bố cả ba nền tảng pass lại trên HEAD tại thời điểm xác minh cuối.

Project, container, network, image và thư viện tạm của lượt HEAD đều đã được xóa;
không còn resource `lvdlverifyeb9eb16cc5` trên Docker.

## Kiểm tra Windows

- Đã chạy một bản sao tạm của `setup.ps1 -SkipDocker -SkipBrowser`. Process hoạt
  động và chờ chọn folder, nhưng common dialog không được expose sang desktop
  session của Computer Use, nên không thể click/chọn folder để tạo bằng chứng
  manual đáng tin cậy. Process và toàn bộ thư mục tạm đã được xóa sau lần thử.
- Sau khi người dùng xác nhận, Docker Desktop AutoStart được bật; file settings báo
  `AutoStart=true` cả trước và sau kiểm tra restart.
- Deployment thật được tạo bằng `setup.ps1` tại `127.0.0.1:24827`, thư viện bind
  mount nằm trong thư mục tạm riêng. Trước restart, container có ID bắt đầu bằng
  `b1e2ad8e699e`, `StartedAt=2026-08-24T12:57:39.746342168Z`, trạng thái
  `healthy` và restart policy `unless-stopped`.
- Docker Desktop restart chuyển session từ
  `d8e285e5-435c-4d6c-b1bc-bb35b9c12092` sang
  `2bc84d3d-b0f4-440e-af06-f96de0a48837`. Container của tool tự chạy lại với
  `StartedAt=2026-08-24T13:06:44.282315856Z`, trạng thái `healthy`; health endpoint
  trả HTTP 200 với `{"status":"ok"}`.
- Cả sáu container ngoài dự án đang chạy trước restart đều quay lại; các container
  có health check đều đạt `healthy`, container không có health check ở trạng thái
  `running`.
- Port của tool vẫn chỉ bind `127.0.0.1:24827 -> 8000/tcp`. SQLite marker vẫn là
  `(1, "missing", "Docker Desktop restart marker")`; file marker vẫn chứa
  `restart-marker-2026-08-24`. SHA-256 database trước và sau restart cùng là
  `8bcaa96a0f99a219999f47470007e95507c7fa37dbd8ab33f58b0ac0c20911d2`.
- Kết quả này xác nhận `restart: unless-stopped` qua một lần Docker Desktop restart
  thật. Việc Docker Desktop tự mở sau một lần đăng nhập Windows mới vẫn chưa được
  kiểm tra trực tiếp; hộp chọn thư mục native cũng vẫn cần người dùng thao tác.

## Deployment thật trên thư mục người dùng

Người dùng chọn `C:\Workspaces\video\_downloaded`. Setup production dùng cổng đã
lưu `34567`, tạo `Bank/`, `Used/`, `.downloader/thumbnails`, `.downloader/tmp` và
SQLite `library.db` 20.480 byte.

Lượt setup đầu tái hiện một lỗi chỉ có trên PowerShell 7 khi process cha chứa biến
`APP_PORT` và `LIBRARY_ROOT` viết hoa với giá trị rỗng. `SetEnvironmentVariable`
không loại bỏ entry khỏi PowerShell Environment Provider; Compose vì thế ưu tiên
chuỗi rỗng hơn `.env`, container fail tại `int(APP_PORT)`. Setup rollback đúng:
container/network lỗi được dọn và `.env` cũ được khôi phục.

Fix dùng Environment Provider để loại bỏ key trước các lệnh Compose và khôi phục
đúng trạng thái ban đầu trong `finally`. Test regression bao phủ Windows
PowerShell/PowerShell 7, parent variable viết thường có giá trị và viết hoa rỗng.
Một thiếu sót acceptance khác cũng được sửa: Compose truyền riêng
`LIBRARY_DISPLAY_ROOT`, nên ứng dụng tiếp tục thao tác file qua `/library` nhưng UI
Settings hiển thị đường dẫn Windows đã chọn.

Xác minh sau fix:

- Full suite: `297 passed, 12 skipped`, một cảnh báo deprecation có sẵn từ
  `Starlette TestClient`.
- `tests/test_setup_script.py`: `39 passed`.
- `compileall`, `pip check`, `git diff --check`: pass.
- Container `local-video-downloader-app-1`: `running`, `healthy`, policy
  `unless-stopped`, bind `127.0.0.1:34567 -> 8000/tcp`.
- Bind mount: `C:/Workspaces/video/_downloaded -> /library`, read-write.
- `/health` trả `{"status":"ok"}`; `/api/settings` trả đúng host path, cổng,
  `writable=true`, yt-dlp và FFmpeg version.
- Browser live hiển thị Bank 0/Used 0, Settings có
  `C:/Workspaces/video/_downloaded`; console không có warning/error.
- Docker Desktop `AutoStart=true` vẫn được giữ nguyên.

## Task 10 - Preview framing trên deployment production (2026-08-25)

Trạng thái: **DONE_WITH_CONCERNS**. Luồng Instagram `/p/`, preview thật, framing,
duplicate copy, move và probe file đều pass trên thư viện thật. Instagram Reel
regression pass; TikTok và YouTube bị chặn bởi response bên ngoài tại thời điểm
chạy. Hai acceptance Windows vẫn để mở: Folder picker bị blocker targetability
của Computer Use, còn đăng nhập Windows cần người dùng cho phép sign out/restart.

### Automated, Docker và container

- Full suite: `523 passed, 13 skipped, 1 warning` trong `118.14s`; lượt final
  pre-commit lặp lại cùng count trong `130.27s`. Cảnh báo duy nhất là
  `StarletteDeprecationWarning` từ dependency `fastapi.testclient`.
- `compileall`, `pip check` (`No broken requirements found`),
  `node --check app/static/app.js` và `git diff --check`: exit `0`.
- Docker system/bind tests được chạy lại với `RUN_DOCKER_TESTS=1`: `2 passed`.
  Lượt không bật biến điều kiện trước đó chỉ xác nhận đúng hai skip gate.
- `docker compose -p local-video-downloader build app` và
  `up -d --build --wait --wait-timeout 120` đều exit `0`.
- `local-video-downloader-app-1` ở trạng thái `healthy`; Compose project là
  `local-video-downloader`. `docker inspect` trả bind
  `C:/Workspaces/video/_downloaded:/library:rw`, restart policy
  `unless-stopped`; `docker port` chỉ trả `8000/tcp -> 127.0.0.1:34567`.
  `GET http://127.0.0.1:34567/health` trả HTTP `200` và `{"status":"ok"}`.
- Trước recreate, production có đúng record 1 (`DMjtH-2pTln`) và chưa có
  `DT9-OHYE-In`. Migration thêm `copy_number=1` giữ nguyên record cũ. SHA-256
  video cũ vẫn là
  `7F51D8AD15212A4E86BF0E99A6CCECD43066A3FF62A29871A1BFC4C797C4D6A1`;
  thumbnail cũ vẫn là
  `8D2A9DE7FC5DE1EDF2880A1D7C78198BA0C0CBA5E6A70F99CA1FAC47C32C2E77`
  cả sau recreate và sau live smoke.

### Instagram `/p/` và hai bản framing mới

URL: `https://www.instagram.com/p/DT9-OHYE-In/`; platform video ID
`DT9-OHYE-In`; title `Video by say_hey_meowverse`.

- Preview nguồn thật đạt `readyState=4`, `error=null`, `1080x1920`, duration
  `43.00322` giây. Native controls được dùng bằng phím Space; `currentTime` tăng
  từ `0` lên `1.68021` giây.
- Bản đầu chọn `9:16`, `crop`. Arrow đổi focus ngang `50% -> 52%`;
  `Shift+ArrowLeft` đổi `52% -> 42% -> 32%`; drag trong lớp crop đưa focus cuối
  về `0%, 50%`, rõ ràng lệch tâm. Lớp drag kết thúc đúng `52px` phía trên đáy
  video, không che native controls.
- Dán lại cùng URL hiện đúng một confirm JavaScript. Sau khi accept, kiểm tra lại
  không có dialog thứ hai. Bản thứ hai chọn `1:1`, `fit` (`Giữ toàn bộ`).
- Database sau hai lượt có đúng hai record mới liên tiếp; không tạo record cho các
  preview regression bị hủy/thất bại:

| Record | Copy | Framing | Trạng thái/path cuối | Kích thước DB | Dung lượng |
| ---: | ---: | --- | --- | --- | ---: |
| 2 | 1 | `9:16 crop`, focus `0%,50%` | `bank` - `Bank/instagram_DT9-OHYE-In_Video by say_hey_meowverse__lvdl_2c32fb41b2c64b579cc67611afbcf3ab.mp4` | 1080x1920 | 21,084,590 byte |
| 3 | 2 | `1:1 fit` | `used` - `Used/instagram_DT9-OHYE-In_Video by say_hey_meowverse__lvdl_59ef9e3fafa24a05a3092d33f01f9ea2.mp4` | 1080x1080 | 10,720,962 byte |

Record 3 được chọn trong UI và chuyển sang Used; UI sau move hiển thị `Bank 2` và
`Used 1`, trong đó record 2 vẫn ở Bank cùng record production cũ.

Hai path trên được đọc trực tiếp từ SQLite theo ID/copy number, không dùng glob.
`ffprobe`:

- Record 2: MP4 (`mov,mp4,m4a,3gp,3g2,mj2`), H.264 High, `yuv420p`,
  `1080x1920`, AAC HE-AAC stereo 44.1 kHz, duration `43.004`, SHA-256
  `5F591E82CEF14C04DA97A259CD55C5D18DE56828C6CE3164917A974C15C1D2D2`.
- Record 3: MP4 (`mov,mp4,m4a,3gp,3g2,mj2`), H.264 High, `yuv420p`,
  `1080x1080`, AAC HE-AAC stereo 44.1 kHz, duration `43.004`, SHA-256
  `CAB7B2112A4634CC628FFCF0F54E1D4D471F118F2DE6DEF2D05D0462DC0D16F7`.

### Regression nguồn công khai và UI

- Instagram Reel `https://www.instagram.com/reel/CDUMkliABpa/`: preview pass,
  `readyState=4`, `error=null`, playback `currentTime=0.739813`, duration
  `13.504`, `720x1280`; sau đó cancel thành công.
- TikTok `7675417576897252639`: fail ở metadata với error yt-dlp chính xác
  `Unable to extract universal data for rehydration`. Không thêm cookie, login,
  proxy, production retry hoặc downloader fallback.
- YouTube Short `18NGQq7p3LY`: fail ở metadata với error yt-dlp
  `Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies
  for the authentication.` Không cung cấp cookie/login theo đúng phạm vi public-only.
- Desktop: preview nằm trong panel; native controls phát được; lớp drag chừa đúng
  `52px` controls. Mobile override `390x844` có CSS client width `375`,
  `scrollWidth=375`, video nằm trong viewport, frame nằm trong panel và ratio/mode
  xếp một cột. Native controls mobile phát được tới `currentTime=0.832653`.
- Keyboard Arrow và Shift+Arrow thay đổi focus; Escape đóng Settings
  (`visible: true -> false`). Browser console có `0` warning/error.

### Hai acceptance Windows còn mở

- Lượt Computer Use thứ hai ngày 2026-08-25 export đúng HEAD `24cbaa8` bằng
  `git archive` vào
  `%TEMP%\lvdl-folder-picker-41fac4ffce4a46eab114aad5743b6fa6\project`;
  SHA-256 `setup.ps1` trong archive và HEAD cùng là
  `665BA9203947D53E645FD699612AC2B19172D488A79BC35529280266C1F15E71`.
  Project tạm không có `.git`, `.venv` hoặc `.env`; thư mục
  `selected-library` ban đầu rỗng. Lệnh production nguyên bản
  `setup.ps1 -SkipDocker -SkipBrowser`, không truyền `-LibraryRoot`, tiếp tục chạy
  và chưa tạo `.env`, xác nhận process đang chờ `FolderBrowserDialog` thật.
- Computer Use `list_apps()` không trả dialog. `list_windows()` lần đầu và lần
  retry sau 2 giây vẫn chỉ trả bảy cửa sổ thông thường; sau một lần reset
  `node_repl`, `list_apps()`/`list_windows()` vẫn không có dialog. Vì không có
  đúng một window object do Computer Use trả về, không dùng handle hoặc tọa độ
  suy đoán. PID setup tạm `51776` được xác thực theo parent/command line rồi dừng;
  process exit `1` do thao tác dừng chủ động. `.env` tạm không tồn tại,
  `selected-library` vẫn rỗng, không có `Bank`, `Used` hoặc `.downloader`, và
  không có container Docker nào được tạo từ project tạm. Toàn bộ temp root đã
  được xóa và xác nhận không còn.
- Production trước/sau không đổi: `.env` dài `62` byte, SHA-256
  `468C4A03A61891B60A3EF4CEBECD667F1010C98013E68CDA2D7EAA468071C889`;
  `library.db` dài `28.672` byte, SHA-256
  `7D912D7220CEBC1B5AFF906FEC77C3867B579DC1D6A532C102AF8C83AD2EB57A`,
  đúng `3` row (`bank=2`, `used=1`). `Bank` vẫn có `2` file và `Used` có `1`
  file với cùng tên, kích thước và SHA-256 baseline. Container vẫn là ID
  `c15d518574f688f0e304210ebab1464689d874ea4a1172b53185fb84be2ccdc0`,
  image `sha256:7386d91b12862ca5e247741c7b17f2114368ddba528a9812e781c1e8c7729669`,
  `StartedAt=2026-08-25T05:53:09.860035407Z`, `healthy`, restart count `0`,
  mount `C:/Workspaces/video/_downloaded -> /library`, port duy nhất
  `127.0.0.1:34567 -> 8000`; local Host trả `200`, hostile Host trả `400`.
- Folder picker vẫn **pending** do blocker targetability bên ngoài của Computer
  Use. Không có ủy quyền sign out/restart Windows trong lượt này; acceptance
  Docker Desktop tự mở sau một lần đăng nhập Windows mới cũng vẫn **pending** và
  cần người dùng cho phép. Bằng chứng restart Docker Desktop trước đó không được
  dùng thay thế.

## Task 11 - Chẩn đoán live TikTok và YouTube công khai (2026-08-25)

Trạng thái Task 11: **Hoàn tất với external blocker**. Phân loại chính xác theo kết
quả live: **IP/bot/JS challenge**. Một TikTok từng đạt metadata ở direct yt-dlp và
Python app boundary, nhưng chính URL đó fail challenge ở các request sau; cả năm
TikTok đều fail API preview và không candidate nào đạt preview/play/cancel. YouTube
đạt live preview/play/cancel. Không đổi code, dependency hoặc downloader option vì
lỗi còn lại nằm ở response challenge biến động từ nền tảng. TikTok live acceptance
và acceptance tổng hợp ba nền tảng vẫn **BLOCKED**, không được đánh dấu pass.

Controller spec re-review: **APPROVED**. Controller quality review: **APPROVED**
với một Minor về historical candidate count; câu mô tả lượt 2026-08-24/Task 10 đã
được phân biệt rõ với ma trận ba YouTube candidate của Task 11.

### Baseline và bảo vệ thư viện production

- Worktree sạch tại `e835f66`; branch `feature/local-video-downloader`.
- Compose project cố định `local-video-downloader`; container healthy tại
  `127.0.0.1:34567`, bind
  `C:/Workspaces/video/_downloaded:/library:rw`.
- Host `.venv` và container đều dùng `yt-dlp 2026.08.19`; container dùng Python
  `3.13.15`, FFmpeg/FFprobe `7.1.5-0`, `curl-cffi 0.16.0`, không có proxy, plugin
  hoặc JS runtime.
- Database trước probe: SHA-256
  `7d912d7220cebc1b5aff906fec77c3867b579dc1d6a532c102af8c83ad2eb57a`,
  đúng `3` row (`bank=2`, `used=1`).
- Mọi metadata probe không download. Mọi preview terminal đều được cancel; không
  finalize, không tạo record hoặc file thư viện mới; `.downloader/tmp` trống sau
  các lượt.

### Ma trận ba ranh giới

Direct command dùng cùng một biến thể metadata-only cho mọi URL:

```text
python -m yt_dlp --no-playlist --skip-download \
  --print '%(extractor)s|%(id)s|%(title)s|%(duration)s|%(width)sx%(height)s' URL
```

Python app boundary gọi `app.downloader.extract_metadata(URL)`. Metadata options
production là `noplaylist=true`, `quiet=true`, `no_warnings=true`. Preview download
reuse chính `download_info` và cookie jar tạm của cùng metadata session; download
options thêm format selector giới hạn 1080-class, outtmpl và progress/postprocessor
hooks. Không có cookie/login từ người dùng, proxy, header tùy biến hoặc extractor
arg không chính thức.

| Nền tảng/URL | Direct yt-dlp | Python app boundary | `POST /api/previews` |
| --- | --- | --- | --- |
| TikTok `6748451240264420610` | exit `1`: `Unable to extract universal data for rehydration` | `MetadataExtractionError <- DownloadError`, cùng signature | `failed` ở `checking` sau 1.303s; log: `Unexpected response from webpage request`; cancel |
| TikTok `7059698374567611694` | exit `0`: `576x1024`, 6s | success: TikTok id/title/duration/dimensions hợp lệ | `failed` ở `checking` sau 1.045s; `Unable to extract universal data for rehydration`; cancel |
| TikTok `7139980461132074283` | exit `1`: `Unable to extract universal data for rehydration` | exit failure: `Your IP address is blocked from accessing this post` | `failed` ở `checking` sau 0.531s; `Unable to extract universal data for rehydration`; cancel |
| TikTok `7675417576897252639` | exit `1`: `Unable to extract universal data for rehydration` | `MetadataExtractionError <- DownloadError`, cùng signature | `failed` ở `checking` sau 0.535s; cùng signature; cancel |
| TikTok `7674666675052104982` | exit `1`: `Unable to extract universal data for rehydration` | `MetadataExtractionError <- DownloadError`, cùng signature | `failed` ở `checking` sau 0.540s; cùng signature; cancel |
| YouTube `BGQWPY4IigY` | exit `0`: `720x1280`, 14s | success | `preview_ready` sau 13.160s, `720x1280`; cancel |
| YouTube `18NGQq7p3LY` | exit `0`: metadata `2160x2964`, 3s | success | `preview_ready` sau 4.653s, normalized `1080x1482`; cancel |
| YouTube `dQw4w9WgXcQ` | exit `0`: metadata `3840x2160`, 213s | success | `preview_ready` sau 56.145s, normalized `1920x1080`; cancel |

API trả message ổn định, không lộ extractor detail:
`error_code=general`, `The download failed. Retry the video or update yt-dlp.`
Container log được dùng để xác định signature gốc ở metadata stage; mọi failed
session có `record_id=null`.

### Verbose extractor evidence và quyết định dependency

TikTok `7059698374567611694` đã từng đạt direct và app metadata, nhưng verbose
probe sau đó fail với chuỗi chính xác:

```text
[TikTok] Downloading webpage
[debug] [TikTok] Webpage size: 1462 bytes
[debug] [TikTok] Impersonation target: chrome-146:macos-26
[TikTok] Solving JS challenge using native Python implementation
[TikTok] Downloading webpage with challenge cookie
[debug] [TikTok] Webpage size: 44063 bytes
ERROR: Unable to extract universal data for rehydration
```

YouTube `18NGQq7p3LY` verbose probe đạt metadata dù ghi:

```text
[debug] JS runtimes: none
[debug] [youtube] [jsc] JS Challenge Providers: bun (unavailable),
deno (unavailable), node (unavailable), quickjs (unavailable)
WARNING: No supported JavaScript runtime could be found ... some formats may be missing
[youtube] Downloading visionos player API JSON
[youtube] Downloading m3u8 information
```

Không chạy `pip index versions yt-dlp` hoặc disposable upgrade: runtime đã ở version
kỳ vọng `2026.08.19`, một TikTok vẫn từng đạt metadata trên chính version đó, và
verbose evidence xác định response challenge thay vì app-option mismatch. Không có
bằng chứng newer release sửa được live preview; `pyproject.toml` và
`requirements.lock` vẫn cùng pin `yt-dlp==2026.8.19`.

### Live acceptance

- YouTube `https://www.youtube.com/shorts/18NGQq7p3LY`: production UI đạt
  `preview_ready`; video thật `readyState=4`, `error=null`, duration `3.366893`,
  `1080x1482`. Native controls qua phím Space làm `currentTime` tăng từ `0` lên
  `0.887185` giây; API cancel trả `stage=cancelled`, `record_id=null`.
- TikTok `https://www.tiktok.com/@pokemonlife22/video/7059698374567611694`:
  live acceptance attempt fail ở metadata với
  `Unable to extract universal data for rehydration`; UI hiện lỗi tải, backend
  session được cancel, `record_id=null`. Vì không đạt `preview_ready`, không thể
  tuyên bố player/play pass cho TikTok trên image hiện tại.
- Database sau toàn bộ probe/acceptance vẫn SHA-256
  `7d912d7220cebc1b5aff906fec77c3867b579dc1d6a532c102af8c83ad2eb57a`,
  đúng `3` row (`bank=2`, `used=1`); `.downloader/tmp` trống và ba managed video
  production giữ nguyên.

Không thêm cookie, login, proxy, retry loop, random header, dịch vụ tải phụ,
private content hoặc playlist support. Task 11 không đánh dấu TikTok live pass;
external constraint còn lại là TikTok trả challenge/rehydration response không ổn
định giữa các request credential-free từ cùng container/IP.

## Task 12 - Kiểm chứng TikTok browser impersonation (2026-08-25)

Trạng thái Task 12: **Hoàn tất với external blocker**. Paired probe chỉ thay đúng
một biến `--impersonate chrome` đã chạy đủ 5 URL x 3 vòng x 2 mode trên cùng
container/image. Decision gate **FAIL**: cả năm candidate đều baseline-fail ít
nhất `2/3`, nhưng không candidate nào impersonate-success ít nhất `2/3` (mỗi URL
chỉ đạt `0/3` hoặc `1/3`). Vì không có qualifying candidate, media download gate
không được chạy. Theo nhánh dừng, production downloader và behavior tests không
đổi; TikTok public vẫn là external `IP/bot/JS challenge` blocker.

Evidence được commit tại `7b23db1`. Spec review phát hiện một Important về ba title
stdout dài trông như bị editorial truncate; raw stdout được khôi phục từ tool chunks
`2f44bb` và `5e53ef`, giữ trong Git-tracked log và commit tại `a0b9a17`. Spec
re-review sau fix **APPROVED**; quality review chạy sau đó **APPROVED**, không có
finding. Task 11 Step 8, TikTok live smoke hiện tại và acceptance tổng hợp ba nền
tảng vẫn không được đánh dấu pass.

### Runtime, target và invariant trước probe

- Probe chạy lúc `2026-08-25 13:51:59 +07:00` trên branch
  `feature/local-video-downloader`, commit `bf0b6ebbd420b1a06ecc66384d73eaf3669d1ad8`;
  worktree sạch trước probe.
- Host `.venv` và container đều dùng `yt-dlp 2026.08.19`, `curl-cffi 0.16.0`.
  Python preflight ở cả hai nơi trả
  `ImpersonateTarget(client='chrome', version=None, os=None, os_version=None)` và
  `str(target) == 'chrome'`; không truyền string `"chrome"` vào Python API.
- Container `local-video-downloader-app-1` dùng image
  `sha256:7386d91b12862ca5e247741c7b17f2114368ddba528a9812e781c1e8c7729669`,
  `healthy`, restart `unless-stopped`; health endpoint trả `{"status":"ok"}`.
  Port chỉ là `127.0.0.1:34567 -> 8000/tcp`; bind mount duy nhất liên quan app là
  `C:/Workspaces/video/_downloaded -> /library:rw`.
- Danh sách impersonate target fresh ở host và container giống nhau:

```text
Client          OS           Source
Chrome-133      Macos-15     curl_cffi
Chrome-136      Macos-15     curl_cffi
Safari-17.2     Ios-17.2     curl_cffi
Safari-18.0     Ios-18.0     curl_cffi
Safari-18.4     Ios-18.4     curl_cffi
Safari-26.0     Ios-26.0     curl_cffi
Chrome-99       Android-12   curl_cffi
Chrome-131      Android-14   curl_cffi
Tor-14.5        Macos-14     curl_cffi
Edge-99         Windows-10   curl_cffi
Edge-101        Windows-10   curl_cffi
Firefox-133     Macos-14     curl_cffi
Firefox-135     Macos-14     curl_cffi
Firefox-144     Macos-26     curl_cffi
Firefox-147     Macos-26     curl_cffi
Safari-15.3     Macos-11     curl_cffi
Safari-15.5     Macos-12     curl_cffi
Safari-17.0     Macos-14     curl_cffi
Safari-18.0     Macos-15     curl_cffi
Safari-18.4     Macos-15     curl_cffi
Safari-26.0     Macos-26     curl_cffi
Safari-26.0.1   Macos-26     curl_cffi
Chrome-99       Windows-10   curl_cffi
Chrome-100      Windows-10   curl_cffi
Chrome-101      Windows-10   curl_cffi
Chrome-104      Windows-10   curl_cffi
Chrome-107      Windows-10   curl_cffi
Chrome-110      Windows-10   curl_cffi
Chrome-116      Windows-10   curl_cffi
Chrome-119      Macos-14     curl_cffi
Chrome-120      Macos-14     curl_cffi
Chrome-123      Macos-14     curl_cffi
Chrome-124      Macos-14     curl_cffi
Chrome-131      Macos-14     curl_cffi
Chrome-142      Macos-26     curl_cffi
Chrome-145      Macos-26     curl_cffi
Chrome-146      Macos-26     curl_cffi
```

- Database trước probe: SHA-256
  `7D912D7220CEBC1B5AFF906FEC77C3867B579DC1D6A532C102AF8C83AD2EB57A`,
  đúng `3` row (`bank=2`, `used=1`). `Bank` có 2 file, `Used` có 1 file và
  `.downloader/tmp` có `0` item.

### Paired metadata probe đầy đủ

Baseline dùng đúng:

```text
yt-dlp --skip-download --no-playlist --no-warnings --print '%(id)s|%(extractor_key)s|%(title)s' URL
```

Đối chứng chỉ thêm `--impersonate chrome`. Thứ tự vòng 1 và 3 là
`baseline -> impersonate`; vòng 2 là `impersonate -> baseline`. Dưới đây là output
nguyên văn từng lần gọi, không gộp các error signature trước khi đánh giá. Bốn
success records reference raw transcript Git-tracked tại
`docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log`, được khôi phục
trực tiếp từ tool chunks `2f44bb` và `5e53ef`. Ba title dài trong raw stdout thực
sự kết thúc bằng ba ký tự ASCII `.` (`U+002E U+002E U+002E`); không có nội dung
editorial nào bị thay bằng ellipsis.

#### Candidate 1 - `6748451240264420610`

```text
round=1 mode=baseline exit=1 error=ERROR: [TikTok] 6748451240264420610: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=1 mode=impersonate exit=1 error=ERROR: [TikTok] 6748451240264420610: Your IP address is blocked from accessing this post
round=2 mode=impersonate exit=1 error=ERROR: [TikTok] 6748451240264420610: Your IP address is blocked from accessing this post
round=2 mode=baseline exit=1 error=ERROR: [TikTok] 6748451240264420610: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=baseline exit=1 error=ERROR: [TikTok] 6748451240264420610: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=impersonate exit=1 error=ERROR: [TikTok] 6748451240264420610: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
```

#### Candidate 2 - `7059698374567611694`

```text
round=1 mode=baseline exit=1 error=ERROR: [TikTok] 7059698374567611694: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=1 mode=impersonate exit=0 stdout_ref=docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log record=candidate-2-round-1-impersonate
round=2 mode=impersonate exit=1 error=ERROR: [TikTok] 7059698374567611694: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=baseline exit=1 error=ERROR: [TikTok] 7059698374567611694: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=baseline exit=1 error=ERROR: [TikTok] 7059698374567611694: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=impersonate exit=1 error=ERROR: [TikTok] 7059698374567611694: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
```

#### Candidate 3 - `7139980461132074283`

```text
round=1 mode=baseline exit=1 error=ERROR: [TikTok] 7139980461132074283: Your IP address is blocked from accessing this post
round=1 mode=impersonate exit=1 error=ERROR: [TikTok] 7139980461132074283: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=impersonate exit=1 error=ERROR: [TikTok] 7139980461132074283: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=baseline exit=1 error=ERROR: [TikTok] 7139980461132074283: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=baseline exit=1 error=ERROR: [TikTok] 7139980461132074283: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=impersonate exit=1 error=ERROR: [TikTok] 7139980461132074283: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
```

#### Candidate 4 - `7675417576897252639`

```text
round=1 mode=baseline exit=0 stdout_ref=docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log record=candidate-4-round-1-baseline
round=1 mode=impersonate exit=1 error=ERROR: [TikTok] 7675417576897252639: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=impersonate exit=1 error=ERROR: [TikTok] 7675417576897252639: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=baseline exit=1 error=ERROR: [TikTok] 7675417576897252639: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=baseline exit=1 error=ERROR: [TikTok] 7675417576897252639: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=impersonate exit=0 stdout_ref=docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log record=candidate-4-round-3-impersonate
```

#### Candidate 5 - `7674666675052104982`

```text
round=1 mode=baseline exit=1 error=ERROR: [TikTok] 7674666675052104982: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=1 mode=impersonate exit=1 error=ERROR: [TikTok] 7674666675052104982: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=impersonate exit=1 error=ERROR: [TikTok] 7674666675052104982: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=2 mode=baseline exit=1 error=ERROR: [TikTok] 7674666675052104982: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=baseline exit=1 error=ERROR: [TikTok] 7674666675052104982: Unable to extract universal data for rehydration; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template. Confirm you are on the latest version using  yt-dlp -U
round=3 mode=impersonate exit=0 stdout_ref=docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log record=candidate-5-round-3-impersonate
```

### Decision gate và kết luận

| Candidate | Baseline success | Baseline challenge fail | Impersonate success | Impersonate fail | Qualify điều kiện 1+2 |
| --- | ---: | ---: | ---: | ---: | --- |
| `6748451240264420610` | 0/3 | 3/3 | 0/3 | 3/3 | Không |
| `7059698374567611694` | 0/3 | 3/3 | 1/3 | 2/3 | Không |
| `7139980461132074283` | 0/3 | 3/3 | 0/3 | 3/3 | Không |
| `7675417576897252639` | 1/3 | 2/3 | 1/3 | 2/3 | Không |
| `7674666675052104982` | 0/3 | 3/3 | 1/3 | 2/3 | Không |

1. Điều kiện 1 PASS: ít nhất hai candidate baseline challenge-fail `>=2/3`;
   thực tế cả năm đạt.
2. Điều kiện 2 FAIL: không candidate nào impersonate-success `>=2/3`; ba
   candidate chỉ đạt một success đơn lẻ, hai candidate đạt `0/3`.
3. Điều kiện 3 PASS nhưng không cứu gate: không candidate nào baseline-success
   `>=2/3`, nên không có baseline ổn định bị impersonation làm fail `>=2/3`.
4. Điều kiện 4 không được chạy: không có candidate đạt đồng thời điều kiện 1+2 để
   làm qualifying media probe. Không tạo temp download artifact.

Browser impersonation không chứng minh được khả năng khôi phục metadata ổn định;
success rời rạc xuất hiện ở cả baseline và impersonate, phù hợp với response
challenge biến động hơn là hiệu quả nhân quả của option. Không sửa
`app/downloader.py`, không thêm behavior test giả định, không bump dependency và
không chạy live preview branch. Task 11 Step 8, TikTok live smoke hiện tại và
acceptance tổng hợp ba nền tảng tiếp tục để mở.

### Invariant sau probe

- Database vẫn SHA-256
  `7D912D7220CEBC1B5AFF906FEC77C3867B579DC1D6A532C102AF8C83AD2EB57A`,
  đúng `3` row (`bank=2`, `used=1`).
- `Bank` vẫn đúng 2 file với SHA-256
  `7F51D8AD15212A4E86BF0E99A6CCECD43066A3FF62A29871A1BFC4C797C4D6A1` và
  `5F591E82CEF14C04DA97A259CD55C5D18DE56828C6CE3164917A974C15C1D2D2`;
  `Used` vẫn đúng 1 file với SHA-256
  `CAB7B2112A4634CC628FFCF0F54E1D4D471F118F2DE6DEF2D05D0462DC0D16F7`.
- `.downloader/tmp` vẫn `0` item. Không có DB row, file `Bank/Used`, preview
  session hoặc probe media mới.
- Container vẫn healthy, restart/mount/port/Host protection không bị thay đổi bởi
  metadata-only experiment. Production code, dependency locks, UI/config/API đều
  giữ nguyên tại baseline.
