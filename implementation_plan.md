# Local Video Downloader - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hỗ trợ Instagram `/p/` chứa một video công khai, preview video nguồn thật, đổi tỷ lệ/crop trước khi lưu và cho phép xác nhận tải lại thành file mới.

**Architecture:** Giữ một container FastAPI hiện có và chuyển download pipeline thành hai giai đoạn: chuẩn bị nguồn MP4 tạm để preview, sau đó finalize theo cấu hình khung hình. SQLite thêm `copy_number` để nhiều file dùng chung danh tính nguồn; FFmpeg và UI dùng chung tọa độ crop chuẩn hóa.

**Tech Stack:** Python 3.13, FastAPI, SQLite, `yt-dlp`, FFmpeg/FFprobe, HTML/CSS/JavaScript thuần, Docker Compose và pytest.

---

> Trạng thái: Phase 7 Task 0-10 đã triển khai và qua đủ review đặc tả/chất lượng.
> DNS-rebinding blocker của final whole-repository review đã được đóng bằng test
> `f240b14` và fix `465f148`. Verification-before-completion trên `f817f20` đạt
> `531 passed, 13 skipped`; Docker tests/build/recreate, health, localhost allow và
> hostile Host `400` đều đạt. Deployment thật vẫn healthy tại `127.0.0.1:34567`,
> mount `C:\Workspaces\video\_downloaded`, restart `unless-stopped`. Task 10 hoàn
> tất với external/manual concerns. Task 11 hoàn tất với external blocker: spec
> re-review và quality review đều APPROVED; phân loại `IP/bot/JS challenge`, không
> có bằng chứng để đổi code/dependency tại thời điểm review. Task 12 hoàn tất với
> external blocker sau khi chạy đủ paired probe cho browser impersonation chính
> thức của `yt-dlp`/`curl-cffi`: không candidate nào đạt impersonate metadata
> success `>=2/3`, decision gate fail, production không đổi và hai review APPROVED.
> YouTube live pass nhưng TikTok live và acceptance tổng hợp ba nền tảng vẫn blocked.
> FolderBrowserDialog và một lần đăng nhập Windows thực tế vẫn pending.
>
> Cập nhật lần cuối: 2026-08-25 (bổ sung Task 12, lượt thử Folder picker và
> wording completion-audit cho historical/current acceptance)

## 1. Mục tiêu

Xây dựng một web tool chạy cục bộ bằng Docker để tải video công khai từ TikTok,
Instagram và YouTube/YouTube Shorts về một thư viện duy nhất trên máy Windows.
Tool tự nhận diện nền tảng, cảnh báo video đã từng tải và quản lý hai trạng thái:

- `Bank/`: video chưa sử dụng.
- `Used/`: video đã sử dụng.

Ứng dụng chỉ truy cập qua `localhost`, không có tài khoản và không mở ra mạng LAN.

## 2. Phạm vi đã chốt

### Có trong phiên bản đầu

- Mỗi lần nhận một link video công khai.
- Hỗ trợ bắt buộc:
  - TikTok video, kể cả link chia sẻ rút gọn `vm.tiktok.com` và `vt.tiktok.com`.
  - Instagram Reel và bài `/p/` chứa đúng một video.
  - YouTube video và YouTube Shorts.
- Tự nhận diện nền tảng từ URL.
- Tải chất lượng tốt nhất, tối đa 1080p.
- Đầu ra MP4 có âm thanh; ưu tiên H.264/AAC để phát tốt trong trình duyệt.
- Chọn thư mục gốc trong lần thiết lập đầu tiên.
- Tự tạo `Bank/`, `Used/` và thư mục metadata `.downloader/`.
- Danh sách gọn với thumbnail và metadata.
- Chọn nhiều video bằng checkbox để chuyển `Bank <-> Used`.
- Nhận diện lịch sử dựa trên `platform + video_id`, không dựa trên chuỗi URL thô.
- Khi link đã có trong lịch sử, hỏi xác nhận; nếu tiếp tục thì tạo file và dòng
  thư viện mới, không ghi đè bản cũ.
- Preview video nguồn thật trước khi lưu và cho chọn `Nguyên bản`, `16:9`, `4:5`,
  `2:3`, `1:1` hoặc `9:16`.
- Cho chọn giữ toàn bộ video với nền mờ hoặc cắt đầy khung; chế độ crop cho phép
  kéo và dùng bàn phím để căn vùng giữ lại.
- Video trong `Used` có thể được khôi phục về `Bank` thay vì tải lại.
- Nếu file bị xóa thủ công, lịch sử vẫn nhận ra video và yêu cầu xác nhận trước khi tải lại.
- Docker tự khởi động lại container sau khi Docker Desktop sẵn sàng.
- Cổng localhost được chọn ngẫu nhiên một lần khi thiết lập và được lưu cố định.

### Không có trong phiên bản đầu

- Video riêng tư hoặc nội dung cần đăng nhập/cookie.
- Playlist, channel, profile, album hoặc Instagram carousel.
- Tải nhiều link cùng lúc.
- Nhiều người dùng, đăng nhập hoặc truy cập LAN.
- Tự động nhập file được chép thủ công vào `Bank/` hoặc `Used/`.
- Tích hợp hoặc scrape API của tiksav.app, fastvideosave.net hay ytshortsdl.com.
- Redis, message queue, worker riêng, React/Vue hoặc ứng dụng Windows riêng.
- Đảm bảo vượt giới hạn vùng, tuổi, DRM hoặc cơ chế bảo vệ của nền tảng.

## 3. Tiêu chí nghiệm thu

### Bằng chứng capability lịch sử

Các checkbox trong mục này ghi nhận capability đã được chứng minh ở evidence lịch
sử; chúng không thay thế cổng acceptance release/HEAD hiện tại trong Định nghĩa
hoàn thành.

- [x] Link hợp lệ từ cả ba nền tảng được nhận diện đúng.
- [x] Mỗi nền tảng tải thành công ít nhất một video công khai thực tế.
- [x] File đầu ra là MP4 có âm thanh và độ phân giải không vượt 1080p.
- [x] Link rút gọn, link chia sẻ và link có tracking của cùng video bị nhận là trùng.
- [x] Video đã tải hiển thị cảnh báo trước khi tải media; xác nhận tải lại tạo file
  và record mới dù bản cũ ở `Bank`, `Used` hoặc `missing`.
- [x] Instagram `/p/` chứa đúng một video công khai tải và preview thành công; bài
  ảnh và carousel bị từ chối.
- [x] Preview phát video thật, hỗ trợ sáu tỷ lệ, hai chế độ framing và kéo vùng crop.
- [x] File framing cuối là MP4 H.264/AAC, đúng tỷ lệ và không vượt 1080-class.
- [x] Video tải thất bại có thể được thử lại.
- [x] Thư mục và database còn nguyên sau khi recreate/restart container.
- [x] Chuyển nhiều video giữa `Bank` và `Used` hoạt động và báo riêng từng lỗi.
- [x] UI phát được file hoàn tất trong trình duyệt.
- [x] Ứng dụng chỉ lắng nghe trên `127.0.0.1`.
- [ ] Sau khi Docker Desktop khởi động cùng Windows, container tự chạy lại.

## 4. Kiến trúc

Một container ứng dụng duy nhất:

- Python và FastAPI phục vụ API cùng HTML/CSS/JavaScript.
- `yt-dlp` đọc metadata và tải video từ cả ba nền tảng.
- FFmpeg ghép âm thanh/video và chuẩn hóa MP4.
- SQLite lưu metadata, lịch sử và trạng thái.
- Jinja templates và JavaScript thuần cho UI; không có frontend build riêng.
- Một process web và một download đang hoạt động tại một thời điểm.
- UI poll trạng thái download định kỳ; không cần WebSocket hay Redis.

### Thư mục trên Windows

```text
<library-root>/
|-- Bank/
|-- Used/
`-- .downloader/
    |-- library.db
    |-- thumbnails/
    `-- tmp/
```

Thư mục gốc được bind mount vào `/library` trong container. Database nằm trong
`.downloader/` để tồn tại độc lập với vòng đời container và đi cùng thư viện khi
sao lưu.

### Khởi động và cấu hình

- `setup.ps1` mở hộp chọn thư mục native của Windows.
- Script kiểm tra thư mục tồn tại và có quyền ghi.
- Script tìm ngẫu nhiên một cổng đang trống trong khoảng `20000-60000`.
- Đường dẫn và cổng được lưu vào file `.env` cho Docker Compose.
- Cổng đã chọn được giữ nguyên qua các lần restart.
- Docker Compose bind `127.0.0.1:<port>` vào cổng nội bộ của container.
- Container dùng `restart: unless-stopped` và HTTP health check.
- Sau thiết lập, script khởi động container và mở URL localhost trong trình duyệt.
- Settings chỉ hiển thị đường dẫn và cổng; thay đổi bằng cách chạy lại `setup.ps1`.

## 5. Thành phần và ranh giới

### URL classifier

- Nhận URL do người dùng gửi.
- Chỉ chấp nhận host và dạng đường dẫn của TikTok, Instagram Reel/`/p/` và YouTube.
- Từ chối playlist, profile, channel, album và URL không được hỗ trợ.
- Trả về nền tảng dự kiến; downloader vẫn là nguồn xác nhận cuối cùng.

### Downloader service

- Dùng API Python của `yt-dlp`, không ghép URL vào shell command.
- Lấy metadata trước khi tải.
- Trả về `platform`, `video_id`, canonical URL, title, uploader, duration,
  thumbnail và thông tin format.
- Chỉ cho phép một download hoạt động bằng một lock trong process.
- Tải vào `.downloader/tmp/`; chỉ move vào `Bank/` sau khi xử lý thành công.
- Ưu tiên MP4 H.264/AAC tối đa 1080p; dùng FFmpeg khi cần merge/remux/transcode.
- Đặt tên file an toàn theo mẫu `<platform>_<video-id>_<title>.mp4`.

### Library service

- Tạo và kiểm tra các thư mục thư viện khi khởi động.
- Liệt kê video theo trạng thái và phân trang.
- Kiểm tra file có còn tồn tại khi đọc danh sách.
- Chuyển file `Bank <-> Used` trước, chỉ cập nhật database sau khi move thành công.
- Xử lý batch theo từng video để một lỗi không hủy toàn bộ kết quả thành công.
- Không scan/import file không có trong database.

### Database

Một bảng `videos` là đủ cho phạm vi một người dùng. Các cột chính:

- `id`: khóa nội bộ.
- `platform`, `platform_video_id` và `copy_number`: unique key của từng bản tải;
  lịch sử vẫn nhóm theo hai trường đầu.
- `source_url` và `canonical_url`.
- `title`, `uploader`, `duration_seconds`.
- `width`, `height`, `file_size`.
- `thumbnail_path`, `file_path`.
- `status`: `checking`, `downloading`, `processing`, `bank`, `used`, `missing`
  hoặc `failed`.
- `progress_percent`, `error_code`, `error_message`.
- `created_at`, `updated_at`, `downloaded_at`, `used_at`.

Trạng thái `bank`, `used` và `missing` kích hoạt cảnh báo xác nhận tải lại. Trạng
thái `failed` cho phép retry trên cùng record. Khi ứng dụng khởi động, record còn ở `checking`,
`downloading` hoặc `processing` được chuyển thành `failed`.

### Web/API

- Endpoint health check.
- Endpoint tạo, đọc, stream, finalize và hủy phiên preview.
- Endpoint liệt kê/tìm kiếm/lọc video.
- Endpoint chuyển batch giữa `Bank` và `Used`.
- Endpoint phục vụ thumbnail và stream video có hỗ trợ HTTP Range.
- Endpoint settings read-only.

API không cho phép nhập đường dẫn file tùy ý. Tất cả đường dẫn được tạo từ record
nội bộ và phải nằm trong `/library`.

## 6. Luồng nghiệp vụ

### Chuẩn bị và tải video

1. UI nhận một URL và hiển thị badge nền tảng dự kiến.
2. Backend validate URL và từ chối dạng URL ngoài phạm vi.
3. `yt-dlp` lấy metadata mà chưa tải file.
4. Backend tìm lịch sử theo `platform + video_id`.
5. Nếu record thành công đã tồn tại, backend trả thông báo trùng và vị trí hiện
   tại; chỉ tiếp tục sau xác nhận rõ ràng.
6. Backend tải và chuẩn hóa nguồn vào `.downloader/tmp/` để phát preview.
7. Người dùng chọn tỷ lệ, mode và vị trí crop rồi bấm lưu.
8. Backend tạo/retry record, FFmpeg render file cuối và cập nhật progress.
9. Backend move file hoàn tất vào `Bank/`, lưu thumbnail và metadata.
10. Record mới chuyển sang `bank`; UI refresh danh sách và xóa nguồn tạm.

### Video trùng

- `bank`: thông báo video đã có trong Bank và hỏi có tải thêm bản mới hay không.
- `used`: thông báo video đã có trong Used và hỏi có tải thêm bản mới hay không.
- `missing`: thông báo file cũ không còn tồn tại nhưng lịch sử vẫn ghi nhận, rồi
  hỏi có tải thêm bản mới hay không.
- `failed`: cho phép retry.

### Chuyển trạng thái

- Chọn một hoặc nhiều record bằng checkbox.
- `Bank -> Used`: move file sang `Used/`, sau đó cập nhật `status=used`.
- `Used -> Bank`: move file sang `Bank/`, sau đó cập nhật `status=bank`.
- Nếu tên file đích bị trùng bất thường, dùng `platform + video_id` để tạo tên duy
  nhất, không overwrite file đang có.

## 7. Giao diện

### Download bar

- Một input URL và một nút Download.
- Badge nền tảng sau khi dán link.
- Các bước: `Checking`, `Downloading`, `Preview ready`, `Processing MP4`, `Completed`.
- Progress, tốc độ và dung lượng khi metadata của downloader có sẵn.
- Thông báo lỗi và trùng lặp bằng ngôn ngữ dễ hiểu.

### Library

- Hai tab `Bank` và `Used`, kèm số lượng.
- Mỗi dòng gồm checkbox, thumbnail, title, platform, uploader, duration, file size
  và ngày tải.
- Click thumbnail/title để mở video player.
- Tìm kiếm theo title/uploader và lọc theo platform.
- Phân trang phía server.
- Thanh batch action chỉ hiển thị khi có checkbox được chọn.

### Settings

- Hiển thị library root, localhost URL, phiên bản `yt-dlp` và FFmpeg.
- Hiển thị quyền ghi và dung lượng ổ đĩa còn lại.
- Chỉ dẫn chạy lại setup khi muốn đổi folder hoặc port.

## 8. Xử lý lỗi và an toàn dữ liệu

- URL sai/không hỗ trợ: từ chối trước metadata extraction.
- Video private, cần login, giới hạn vùng/tuổi hoặc đã xóa: map lỗi `yt-dlp` thành
  thông báo có thể hành động được.
- Mất mạng: record thành `failed`, xóa file `.part`, cho retry.
- Docker dừng giữa download: startup recovery chuyển job đang dở thành `failed`.
- FFmpeg thất bại: không move file vào Bank; cleanup temp và cho retry.
- Hết dung lượng/quyền ghi: dừng và báo lỗi; không ghi record thành công.
- Batch move lỗi: giữ nguyên database của item lỗi và trả kết quả từng item.
- File bị xóa thủ công: đánh dấu `missing`, giữ danh tính nguồn và yêu cầu xác nhận
  nếu người dùng tải lại.
- Tên file được sanitize, giới hạn độ dài và không được thoát khỏi library root.
- Server chỉ bind localhost; không có CORS mở và không expose Docker socket.
- Không có fallback tự động sang downloader website bên thứ ba.

## 9. Chiến lược kiểm thử

### Unit tests

- [x] Nhận diện URL TikTok thường, `vm`, `vt` và từ chối profile/tag.
- [x] Nhận diện Instagram Reel và từ chối profile/carousel/album.
- [x] Nhận diện YouTube watch, `youtu.be`, Shorts và từ chối playlist/channel.
- [x] Chuẩn hóa danh tính nguồn và phát hiện các biến thể URL trùng nhau.
- [x] Filename sanitation, path containment và xử lý tên Unicode/dài.
- [x] State transition hợp lệ và startup recovery.
- [x] Quy tắc retry cho `failed`, chặn cho `bank/used/missing`.

### Integration tests

- [x] Khởi tạo database và migration trên thư mục tạm.
- [x] Metadata extraction được stub trả về dữ liệu của ba nền tảng.
- [x] Download/FFmpeg được stub để kiểm tra `tmp -> Bank`.
- [x] Move đơn và move batch `Bank <-> Used`.
- [x] Batch partial failure không rollback item đã thành công.
- [x] Xóa file thủ công chuyển record thành `missing` và vẫn nhận ra lịch sử nguồn.
- [x] Restart ứng dụng giữ SQLite và thư viện.
- [x] Video streaming trả HTTP Range đúng.

### API/UI tests

- [x] Link hợp lệ bắt đầu download; link ngoài phạm vi bị từ chối.
- [x] UI hiển thị đúng badge, progress, duplicate và error state.
- [x] Tìm kiếm, lọc, phân trang và tab Bank/Used.
- [x] Checkbox và batch action.
- [x] Player mở và phát file MP4.
- [x] Settings hiển thị cấu hình read-only.

### Docker/system tests

- [x] `setup.ps1` tạo/kiểm tra folder được truyền, kiểm tra write và ghi `.env` đúng.
- [x] Setup thật với thư mục do người dùng chỉ định tạo đúng `Bank/`, `Used/`,
  `.downloader/` và UI Settings hiển thị đường dẫn Windows.
- [ ] Hộp thoại chọn folder được kiểm tra thủ công với người dùng.
- [x] Port ngẫu nhiên được chọn từ port đang trống và được giữ cố định.
- [x] Docker image build thành công.
- [x] Health check chuyển sang healthy.
- [x] Container tạo đúng cấu trúc folder.
- [x] Restart/recreate container không mất lịch sử.
- [x] Port chỉ bind `127.0.0.1`.
- [x] Container có `restart: unless-stopped` và giữ dữ liệu qua restart/recreate.
- [x] `restart: unless-stopped` hoạt động sau Docker Desktop restart.

### Live smoke tests

Live tests không nằm trong unit test mặc định vì phụ thuộc Internet và thay đổi của
nền tảng. Trước khi nghiệm thu sẽ chạy thủ công:

- [x] Một TikTok public, bao gồm kiểm tra lại bằng link rút gọn nếu có.
- [x] Một Instagram Reel public.
- [x] Một YouTube Short public.
- [x] Xác nhận MP4, audio, resolution `<=1080p`, thumbnail và metadata.
- [x] Baseline Phase 6 nhận ra duplicate trước khi Phase 7 đổi sang hộp xác nhận.
- [x] Chuyển cả ba sang Used và khôi phục ít nhất một video về Bank.

## 10. Các giai đoạn triển khai

### Phase 0 - Nền tảng project

- [x] Khởi tạo cấu trúc Python tối thiểu và dependency lock.
- [x] Tạo FastAPI app, config loader và health endpoint.
- [x] Tạo Dockerfile, Compose và `.env.example`.
- [x] Tạo `setup.ps1` cho folder/port/bootstrap.
- [x] Thêm test runner và các lệnh kiểm tra cơ bản.

### Phase 1 - Thư viện và database

- [x] Tạo/validate `Bank`, `Used`, `.downloader/thumbnails` và `.downloader/tmp`.
- [x] Tạo SQLite schema và repository cho `videos`.
- [x] Implement state transitions và startup recovery.
- [x] Implement filename/path safety.
- [x] Viết unit và integration tests cho phase.

### Phase 2 - URL, metadata và duplicate

- [x] Implement URL classifier cho ba nền tảng.
- [x] Tích hợp metadata extraction của `yt-dlp`.
- [x] Implement canonical platform/video ID và unique constraint.
- [x] Implement duplicate response cho Bank/Used/Missing/Failed.
- [x] Viết unit và integration tests cho phase.

### Phase 3 - Download pipeline

- [x] Implement single-download lock và progress hook.
- [x] Chọn format tối đa 1080p, ưu tiên H.264/AAC MP4.
- [x] Implement FFmpeg merge/remux/transcode và cleanup temp.
- [x] Implement error mapping, retry và crash recovery.
- [x] Viết unit/integration tests với downloader và FFmpeg stub.

### Phase 4 - Quản lý Bank/Used

- [x] Implement list/search/filter/pagination.
- [x] Implement move đơn và batch giữa Bank/Used.
- [x] Implement missing-file detection.
- [x] Implement thumbnail và HTTP Range video streaming.
- [x] Viết integration/API tests cho phase.

### Phase 5 - UI

- [x] Xây download bar, platform badge, progress và thông báo.
- [x] Xây tab Bank/Used và compact video rows.
- [x] Xây checkbox batch action, search, filter và pagination.
- [x] Xây video player và Settings.
- [x] Kiểm tra desktop và cửa sổ trình duyệt hẹp.

### Phase 6 - Docker và nghiệm thu

- [x] Build và chạy toàn bộ test suite.
- [x] Chạy Docker/system tests trên thư mục thử nghiệm.
- [x] Chạy live smoke test cho TikTok, Instagram Reel và YouTube Short.
- [x] Kiểm tra duplicate bằng biến thể link.
- [x] Kiểm tra persistence qua restart/recreate container.
- [x] Kiểm tra container tự chạy lại sau Docker Desktop restart.
- [x] Chạy setup thật trên thư mục người dùng chọn và kiểm tra UI Settings.
- [ ] Chọn thư mục bằng `FolderBrowserDialog` thật và xác nhận `.env` nhận đúng path.
- [ ] Kiểm tra Docker Desktop tự khởi động cùng Windows ở lần đăng nhập thực tế.
- [x] Ghi hướng dẫn cài đặt, cập nhật `yt-dlp`, backup và xử lý lỗi.
- [ ] Đánh dấu tất cả tiêu chí nghiệm thu đã đạt.

Phase 6 tổng hợp vẫn chưa hoàn tất. HEAD `2a71b53` đã pass `294` automated tests,
`12` test được skip theo điều kiện, hai Docker tests cho build/bind mount/health/
restart/recreate/persistence, cùng compile, dependency và diff checks. Live
regression trên HEAD pass Instagram Reel và YouTube Short với MP4 H.264/AAC,
thumbnail, HTTP Range, batch move, duplicate sau restart và UI player. Hai TikTok
public từng pass trên image `36b0f28`, nhưng lượt xác minh HEAD ngày 2026-08-24 bị
JS challenge `Unable to extract universal data for rehydration` ở metadata cho cả
hai candidate; đây là giới hạn response/extractor bên ngoài và không tạo record.

Worktree sau fix deployment thật đã pass `297` test, `12` test được skip theo
điều kiện và một cảnh báo deprecation có sẵn từ `Starlette TestClient`.
`compileall`, `pip check` và `git diff --check` đều pass. Regression test mới chạy
trên cả Windows PowerShell và PowerShell 7, bao gồm parent environment viết thường
có giá trị và viết hoa có giá trị rỗng.

Kiểm tra thủ công `FolderBrowserDialog` chưa hoàn tất vì Computer Use không trả
dialog trong danh sách window có thể target; một lần Docker Desktop tự khởi động
sau đăng nhập Windows cũng chưa được thực hiện. Không đánh dấu hai mục này chỉ từ
automated test, trạng thái process chờ hoặc cấu hình AutoStart. Do TikTok chưa pass
lại trên HEAD tại thời điểm nghiệm thu cuối, mục định nghĩa hoàn thành vẫn để mở
dù acceptance live trước đó đã chứng minh luồng TikTok end-to-end.

Lần thử manual ngày 2026-08-24 đã chạy bản sao tạm của `setup.ps1` với
`-SkipDocker -SkipBrowser`; process chờ tại bước chọn folder nhưng
`FolderBrowserDialog` không xuất hiện trong desktop session mà Computer Use có thể
điều khiển. Process và thư mục tạm đã được dọn, không thay đổi deployment thật.

Lượt Computer Use thứ hai ngày 2026-08-25 lặp lại trên Git archive đúng HEAD
`24cbaa8`, không truyền `-LibraryRoot`. `list_apps()` và hai lần `list_windows()`
không trả dialog; reset `node_repl` một lần rồi liệt kê lại vẫn không có window
hợp lệ. Process setup tạm được dừng chính xác, temp root được xóa; `.env`, database,
file `Bank`/`Used`, container production và Host probe `200`/`400` đều không đổi.

Sau khi người dùng xác nhận, Docker Desktop AutoStart đã được bật. Một deployment
thật bằng `setup.ps1` tại `127.0.0.1:24827` được dùng để restart Docker Desktop:
container `local-video-downloader-app-1` tự chạy lại với session Docker mới,
`StartedAt` đổi từ `2026-08-24T12:57:39Z` sang `2026-08-24T13:06:44Z`, trạng thái
`healthy`, restart policy vẫn là `unless-stopped` và port vẫn chỉ bind
`127.0.0.1`. Cả sáu container ngoài dự án đang chạy trước restart cũng quay lại.
Health endpoint trả HTTP 200; SQLite marker, file marker và SHA-256 database
`8bcaa96a0f99a219999f47470007e95507c7fa37dbd8ab33f58b0ac0c20911d2` được giữ
nguyên. AutoStart vẫn là `true` sau restart. Bằng chứng này hoàn tất kiểm tra
Docker Desktop restart, nhưng chưa thay thế một lần đăng nhập Windows thực tế.

Deployment production được thiết lập bằng `setup.ps1` với thư mục
`C:\Workspaces\video\_downloaded`. Lượt đầu phát hiện PowerShell 7 giữ các biến
`APP_PORT`/`LIBRARY_ROOT` rỗng trong Environment Provider, khiến Compose ưu tiên
chuỗi rỗng hơn `.env`; setup đã rollback sạch container và khôi phục `.env` cũ.
Sau khi sửa cách loại bỏ/khôi phục parent environment và thêm test regression,
setup chạy thành công tại `http://127.0.0.1:34567`. Container đang `healthy`, bind
chỉ `127.0.0.1`, dùng `restart: unless-stopped` và mount đúng thư mục đã chọn.
Settings UI hiển thị `C:/Workspaces/video/_downloaded` thay vì `/library`; browser
console không có warning/error.

## 11. Định nghĩa hoàn thành

Công việc chỉ được coi là hoàn thành khi:

- Tất cả automated tests pass trong container.
- Docker image build và health check pass.
- [ ] Live smoke test pass trên cả ba nền tảng trên release/HEAD tại thời điểm nghiệm thu.
- Không mất database/file qua restart và recreate container.
- Các tiêu chí nghiệm thu ở mục 3 được đánh dấu đầy đủ.
- Tài liệu cài đặt cho phép chạy setup một lần và sau đó truy cập tool bằng URL đã
  cấp mà không cần chạy lệnh thủ công mỗi lần bật máy.

## 12. Rủi ro và cách giảm thiểu

- TikTok/Instagram/YouTube thay đổi extractor: giữ downloader service tách biệt,
  hiển thị phiên bản và cung cấp quy trình rebuild/update `yt-dlp`.
- Public video vẫn có thể bị login wall/rate limit: thông báo rõ đây là giới hạn nền
  tảng, không fallback sang dịch vụ bên thứ ba.
- Transcode có thể chậm: ưu tiên stream H.264/AAC có sẵn; chỉ transcode khi format
  nguồn không đáp ứng đầu ra MP4 tương thích.
- SQLite/file lệch trạng thái do thao tác ngoài app: phát hiện file mất và đánh dấu
  `missing`; không tự động import file lạ.
- Port bị chiếm sau này: chạy lại setup để chọn port trống mới và recreate mapping.

## 13. Phase 7 - Instagram `/p/`, preview thật và framing

Đặc tả đã duyệt: `docs/superpowers/specs/2026-08-24-instagram-post-aspect-ratio-preview-design.md`.

### Bảng theo dõi triển khai

| Task | Nội dung | Trạng thái | Commit/bằng chứng |
| --- | --- | --- | --- |
| 0 | Cố định baseline và kế hoạch | Hoàn tất | `32de504`, `e5f279f`, `aaabf8a`, `67d7305`; baseline `297 passed, 12 skipped` |
| 1 | Instagram `/p/` và xác thực video đơn | Hoàn tất | `a940295`; review đặc tả và chất lượng đều đạt; 67 test tập trung đạt |
| 2 | Migration nhiều bản tải | Hoàn tất | `30b101c`, `01438bd`; migration rollback và cấp `copy_number` đồng thời đã kiểm tra; 57 test tập trung đạt |
| 3 | Tách inspect/reserve trong catalog | Hoàn tất | `546af45`; hai review đạt; reviewer chạy 94 test liên quan và stress concurrency 20 lần đều đạt |
| 4 | Framing model và phép tính FFmpeg | Hoàn tất | `bb5fda1`, `c5f19a1`, `61f1d02`, `b0c2c03`; hai review đạt; host và Docker FFmpeg 7.1.5 đều pass |
| 5 | Kiểm chứng framing bằng FFmpeg thật | Hoàn tất | `10bab0b`, `dae38a2`, `ea6c36a`; hai review đạt; ma trận 10/10, pixel focus và foreground geometry pass |
| 6 | Vòng đời preview hai giai đoạn | Hoàn tất | `feca32a`, `79e03d9`, `047712f`, `4a69c1f`; review đặc tả và chất lượng đều đạt; jobs `48 passed`; targeted `106 passed, 3 skipped`; full suite `409 passed, 12 skipped` |
| 7 | Preview API và HTTP Range an toàn | Hoàn tất | `47a7bfc`, `c123ca8`, `adec7d4`, `18e905b`, `eeffba3`; review đặc tả và chất lượng đều đạt; API `80 passed, 3 skipped`; full suite `452 passed, 13 skipped` |
| 8 | Markup/CSS preview và crop helper | Hoàn tất | `e56909d`, `03eaefa`, `6f5cbfb`, `816f5dd`; review đặc tả và chất lượng đều đạt; Chromium đo đủ tỷ lệ/viewport; UI `9 passed`; full suite `455 passed, 13 skipped` |
| 9 | UI orchestration và xác nhận tải lại | Hoàn tất | `fac4f1b`, `681c1d8`, `cd8b4cc`, `e558bef`, `67b4427`, `12aa10c`, `27f9bbf`, `ac7ee0c`, `a53f884`; hai review đạt; full suite `523 passed, 13 skipped` |
| 10 | Regression, Docker và live smoke | Hoàn tất với concerns | `0e2b2c2`, `7710f94`, `f240b14`, `465f148`, `f817f20`; reviews đạt; final `531 passed, 13 skipped`; external/manual acceptance còn mở |
| 11 | Khôi phục live TikTok/YouTube công khai | Hoàn tất với external blocker | Spec re-review APPROVED; quality review APPROVED, Minor historical count đã sửa; phân loại `IP/bot/JS challenge`; Step 8/TikTok live vẫn blocked |
| 12 | Kiểm chứng TikTok browser impersonation | Hoàn tất với external blocker | `7b23db1`, `a0b9a17`; đủ 30/30 paired probes, decision gate FAIL, không đổi production/tests; spec re-review và quality review APPROVED |

### Mẫu cổng kiểm soát cho từng task

Mỗi task được thực hiện tuần tự bằng TDD và chỉ được chuyển trạng thái sang
`Hoàn tất` sau khi đủ các điều kiện sau:

Các checkbox dưới đây là checklist mẫu cho từng task, không phải global unchecked
blocker; trạng thái hoàn thành thực tế nằm trong tracker và evidence của task đó.

- [ ] Viết test thất bại và xác nhận thất bại đúng nguyên nhân dự kiến.
- [ ] Implement tối thiểu để test tập trung vượt qua.
- [ ] Chạy regression phù hợp, `compileall` và `git diff --check`.
- [ ] Commit riêng, không trộn thay đổi ngoài task.
- [ ] Review đặc tả không còn finding Critical/Important.
- [ ] Review chất lượng mã không còn finding Critical/Important.

Nếu reviewer phát hiện lỗi Critical/Important, cùng implementer của task phải sửa,
chạy lại test và được review lại trước khi tiếp tục. Task kế tiếp không được chạy
song song với task đang triển khai hoặc đang sửa sau review.

**Bước tiếp theo hiện tại:** Task 12 đã đóng sau spec re-review và quality review
APPROVED. TikTok live, acceptance tổng hợp ba nền tảng và hai acceptance Windows
vẫn mở; chỉ thực hiện final verification và branch handling sau khi các cổng này
được đóng.

### Trình tự thực hiện phần còn lại

1. **Task 6 - Hoàn tất:** đã qua review đặc tả và review chất lượng sau ba vòng sửa
   recovery/backward compatibility; tracker được cập nhật bằng bằng chứng thực tế.
2. **Task 7 - Hoàn tất:** Preview API, strict request validation và HTTP Range dùng
   chung đã qua hai review, bao gồm resource cleanup khi client disconnect.
3. **Task 8 - Hoàn tất:** markup/CSS responsive và helper crop đã qua đo Chromium
   thực cho đủ tỷ lệ, accessibility và invalid-input quality review.
4. **Task 9 - Hoàn tất:** orchestration prepare/poll/preview/finalize/cancel,
   duplicate confirmation, đồng bộ hai lớp video, crop pointer/keyboard và reload
   recovery đã qua review. Success/error ownership, duplicate, deadline và storage
   reconciliation được hợp nhất tại `a53f884`; hai review cuối đều đạt.
5. **Task 10 - Hoàn tất với concerns:** production/live, probe, security fix,
   reviews và verification cuối đã đạt; external platform và manual Windows
   acceptance được để mở trung thực.
6. **Task 11 - Hoàn tất với external blocker:** matrix ba boundary cho đủ tám URL
   đã chạy; phân loại `IP/bot/JS challenge`, YouTube live pass, TikTok live blocked.
   Spec re-review và quality review đều APPROVED; Minor historical count đã sửa.
7. **Task 12 - Hoàn tất với external blocker:** ma trận đủ 30/30 paired probe cho
   thấy browser impersonation không đạt ngưỡng lặp lại; không có production change,
   behavior test hoặc media/live branch. Spec re-review và quality review APPROVED.
8. **Đóng nhánh:** review toàn repository, chạy verification cuối và chọn cách tích
   hợp nhánh sau khi working tree sạch.

**Residual risk catalog đã đóng:** RED `dffe53f` chứng minh barrier cũ không được
thực thi (`barrier_releases == 0`); GREEN ban đầu `7cef8bc` làm test thật sự đồng bộ.
Quality fix `e1e80f6` chuyển barrier đến entry của `reserve_download`, nên hai service
hoàn tất inspect trước khi real `BEGIN IMMEDIATE` quyết định winner mà không phụ thuộc
số lần lookup. Test assert một lần mở barrier, một winner/duplicate, đúng một row và
database movable; exact đạt, stress `30/30` đạt, catalog/database `67 passed`, không
đổi production.

Hai khoảng trống Minor của Task 4 đã được đóng trong Task 5: có test tag-only
rotation fallback và test pixel-level xác nhận hướng crop. Test foreground geometry
cũng chặn mutation kéo giãn nội dung; fixture đã được kiểm chứng trên FFmpeg 4.3 và
FFmpeg 7.1.5.

### Bản đồ file

- `app/platforms.py`: chỉ xác thực hình thức URL và chuẩn hóa Instagram `/p/`.
- `app/downloader.py`: xác nhận metadata là một video đơn có video stream; Task 12
  giữ nguyên file sau khi decision gate FAIL.
- `app/database.py`: migration `copy_number`, lịch sử theo danh tính nguồn và cấp số bản sao.
- `app/catalog.py`: tách kiểm tra metadata/lịch sử khỏi thời điểm tạo record tải.
- `app/media.py`: mô hình framing, phép tính crop/canvas và filter graph FFmpeg.
- `app/jobs.py`: giữ một phiên preview, tải/normalize nguồn tạm, finalize hoặc cancel.
- `app/api.py`: request validation, preview lifecycle và stream HTTP Range dùng chung.
- `app/static/index.html`: markup preview và các điều khiển tỷ lệ/chế độ.
- `app/static/app.css`: khung preview responsive, nền mờ và lớp kéo crop.
- `app/static/ui_helpers.js`: phép tính focus khi kéo/bấm phím, không gọi DOM/API.
- `app/static/app.js`: orchestration prepare, duplicate confirm, poll, preview, finalize và cancel.
- `tests/test_platforms.py`, `tests/test_downloader.py`: URL `/p/`, ảnh và carousel.
- `tests/test_database.py`, `tests/test_catalog.py`: migration, nhiều bản và lịch sử.
- `tests/test_media.py`: filter graph, kích thước và FFmpeg thực tế.
- `tests/test_jobs.py`, `tests/test_api.py`: vòng đời preview và an toàn stream.
- `tests/test_ui.py`: markup/CSS và helper JavaScript chạy bằng Node.
- `README.md`, `docs/live-smoke-2026-08-24.md`: hướng dẫn và bằng chứng nghiệm thu.

### Task 0: Cố định baseline trước Phase 7

**Trạng thái:** Hoàn tất. Baseline, fix setup/settings và kế hoạch Phase 7 đã được
commit riêng; các chỉnh sửa kế hoạch sau review nằm trong `aaabf8a` và `67d7305`.

**Files:**
- Commit existing: `app/api.py`, `app/config.py`, `compose.yaml`, `setup.ps1`
- Commit existing tests: `tests/test_api.py`, `tests/test_config.py`, `tests/test_setup_script.py`
- Commit existing docs: `docs/live-smoke-2026-08-24.md`, `implementation_plan.md`

- [x] **Step 1: Xác nhận chỉ có các thay đổi baseline đã biết**

Run:

```powershell
git status --short
```

Expected: đúng các path `app/api.py`, `app/config.py`, `compose.yaml`, `setup.ps1`,
`tests/test_api.py`, `tests/test_config.py`, `tests/test_setup_script.py`,
`docs/live-smoke-2026-08-24.md`, `implementation_plan.md`; spec đã commit nên không
xuất hiện trong working tree.

- [x] **Step 2: Chạy baseline trước khi thêm tính năng**

Run:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
git diff --check
```

Expected: `297 passed, 12 skipped`, compile/pip/diff đều exit code `0`; cảnh báo deprecation có sẵn của Starlette được chấp nhận.

- [x] **Step 3: Commit riêng fix setup/settings đã review**

Run:

```powershell
git add app/api.py app/config.py compose.yaml setup.ps1 tests/test_api.py tests/test_config.py tests/test_setup_script.py docs/live-smoke-2026-08-24.md
git commit -m "fix: preserve selected library settings in Docker"
```

Expected: commit chỉ chứa fix PowerShell 7, `LIBRARY_DISPLAY_ROOT` và bằng chứng deployment.

- [x] **Step 4: Commit kế hoạch Phase 7**

Run:

```powershell
git add implementation_plan.md
git commit -m "docs: plan Instagram preview and aspect framing"
```

Expected: working tree sạch trước khi viết test tính năng.

### Task 1: Nhận Instagram `/p/` và từ chối bài không phải video đơn

**Trạng thái:** Hoàn tất tại `a940295`. Review đặc tả và review chất lượng đều đạt;
67 test tập trung vượt qua.

**Files:**
- Modify: `app/platforms.py`
- Modify: `app/downloader.py`
- Test: `tests/test_platforms.py`
- Test: `tests/test_downloader.py`

- [x] **Step 1: Viết test classifier thất bại cho Instagram `/p/`**

Thêm case hợp lệ vào `test_classify_url_accepts_only_single_video_forms`:

```python
(
    "https://www.instagram.com/p/DT9-OHYE-In/?utm_source=ig_web_copy_link",
    "instagram",
    "https://www.instagram.com/p/DT9-OHYE-In",
    "DT9-OHYE-In",
),
```

Thêm các case từ chối:

```python
"https://www.instagram.com/p/",
"https://www.instagram.com/p/DT9-OHYE-In/extra",
"https://www.instagram.com/p/invalid%2Fcode/",
```

- [x] **Step 2: Chạy test để thấy `/p/` đang bị từ chối**

Run:

```powershell
python -m pytest tests/test_platforms.py -q
```

Expected: FAIL tại case `/p/` với `UnsupportedUrlError`.

- [x] **Step 3: Mở rộng đúng một nhánh classifier**

Trong `classify_url`, dùng cùng validation shortcode hiện có:

```python
if host in {"instagram.com", "www.instagram.com"} and len(path) == 2:
    if path[0] in {"reel", "reels", "p"} and _code(path[1]):
        return _hint("instagram", host, f"/{path[0]}/{path[1]}", path[1])
```

- [x] **Step 4: Viết test metadata cho ảnh và carousel**

Thêm vào `tests/test_downloader.py`:

```python
@pytest.mark.parametrize(
    "info",
    [
        {"id": "PHOTO", "extractor_key": "Instagram", "ext": "jpg", "vcodec": "none", "formats": []},
        {"_type": "playlist", "id": "ALBUM", "entries": [{"id": "one"}, {"id": "two"}]},
    ],
)
def test_extract_metadata_rejects_non_single_video_posts(
    monkeypatch: pytest.MonkeyPatch, info: dict[str, object]
) -> None:
    class FakeYoutubeDL:
        def __init__(self, _: dict[str, object]) -> None: pass
        def __enter__(self): return self
        def __exit__(self, *_: object) -> None: pass
        def extract_info(self, _: str, download: bool) -> dict[str, object]:
            assert download is False
            return info

    monkeypatch.setattr("app.downloader.YoutubeDL", FakeYoutubeDL)
    with pytest.raises(SingleVideoNotSupportedError, match="single video"):
        extract_metadata("https://www.instagram.com/p/PHOTO/")
```

- [x] **Step 5: Thêm một validation dùng chung cho metadata**

Trong `app/downloader.py`, thêm error cha để API map cả playlist và bài ảnh về cùng
mã nghiệp vụ; `PlaylistNotSupportedError` kế thừa error này để giữ compatibility:

```python
class SingleVideoNotSupportedError(MetadataExtractionError):
    """The public link did not resolve to exactly one downloadable video."""


class PlaylistNotSupportedError(SingleVideoNotSupportedError):
    """Playlist, album and carousel results are outside the one-video scope."""
```

Gọi helper ngay sau khi `extract_info` trả về và trước `metadata_from_info`:

```python
def _require_single_video(info: dict[str, Any]) -> dict[str, Any]:
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise PlaylistNotSupportedError("The link must resolve to one public video")
    formats = info.get("formats")
    has_video_format = formats is None or any(
        item.get("vcodec") not in {None, "none"}
        for item in formats
        if isinstance(item, dict)
    )
    is_image = str(info.get("ext") or "").lower() in {"jpg", "jpeg", "png", "webp"}
    if not has_video_format or info.get("vcodec") == "none" or is_image:
        raise SingleVideoNotSupportedError("The link must resolve to one public video")
    return info
```

Không thêm extractor hoặc website tải phụ.

- [x] **Step 6: Chạy test URL/downloader**

Run:

```powershell
python -m pytest tests/test_platforms.py tests/test_downloader.py -q
```

Expected: PASS toàn bộ hai file test.

- [x] **Step 7: Commit**

```powershell
git add app/platforms.py app/downloader.py tests/test_platforms.py tests/test_downloader.py
git commit -m "feat: support single-video Instagram posts"
```

### Task 2: Migration database cho nhiều bản tải cùng nguồn

**Trạng thái:** Hoàn tất tại `30b101c` và commit sửa review `01438bd`. Migration
rollback, duplicate guard, retry đúng record và cấp `copy_number` đồng thời đã được
kiểm tra; review đặc tả và chất lượng đều đạt.

**Files:**
- Modify: `app/database.py`
- Test: `tests/test_database.py`

- [x] **Step 1: Viết test schema mới và migration dữ liệu cũ**

Thêm các test:

```python
import app.database as database_module

def test_initialize_migrates_legacy_unique_source_to_copy_numbers(tmp_path: Path) -> None:
    path = tmp_path / "library.db"
    connection = sqlite3.connect(path)
    connection.executescript(LEGACY_VIDEOS_SCHEMA)
    connection.execute(
        "INSERT INTO videos (platform, platform_video_id, source_url, canonical_url, title, "
        "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("instagram", "abc", "source", "canonical", "title", "bank", "now", "now"),
    )
    connection.commit()
    connection.close()

    Database(path).initialize()
    record = VideoRepository(Database(path)).get_by_platform_video_id("instagram", "abc")

    assert record is not None
    assert record.copy_number == 1


def test_initialize_rolls_back_failed_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "library.db"
    connection = sqlite3.connect(path)
    connection.executescript(LEGACY_VIDEOS_SCHEMA)
    connection.execute(
        "INSERT INTO videos (platform, platform_video_id, source_url, canonical_url, title, "
        "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("instagram", "abc", "source", "canonical", "title", "bank", "now", "now"),
    )
    connection.commit()
    connection.close()

    def fail_copy(connection: sqlite3.Connection) -> None:
        raise RuntimeError("injected migration failure")

    monkeypatch.setattr(database_module, "_copy_legacy_videos", fail_copy)
    with pytest.raises(RuntimeError, match="injected migration failure"):
        Database(path).initialize()

    connection = sqlite3.connect(path)
    columns = [row[1] for row in connection.execute("PRAGMA table_info(videos)")]
    rows = connection.execute("SELECT platform_video_id, status FROM videos").fetchall()
    legacy_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'videos'"
    ).fetchone()[0]
    connection.close()
    assert "copy_number" not in columns
    assert rows == [("abc", "bank")]
    assert "UNIQUE(platform, platform_video_id)" in legacy_sql


def test_reserve_download_allocates_independent_forced_copy(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    first, first_duplicate, _ = repo.reserve_download(video(), allow_duplicate=False)
    second, second_duplicate, _ = repo.reserve_download(video(), allow_duplicate=True)

    assert (first.copy_number, second.copy_number) == (1, 2)
    assert first.id != second.id
    assert (first_duplicate, second_duplicate) == (False, False)


def test_confirmed_duplicate_allocates_fresh_copy_not_unrelated_failed_row(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    first, _, _ = repo.reserve_download(video(), allow_duplicate=False)
    repo.transition(first.id, "downloading")
    repo.transition(first.id, "processing")
    repo.transition(first.id, "bank")
    failed_copy, _, _ = repo.reserve_download(video(), allow_duplicate=True)
    repo.transition(failed_copy.id, "failed")
    forced, duplicate, location = repo.reserve_download(video(), allow_duplicate=True)

    assert duplicate is False
    assert location == "copy"
    assert forced.id not in {first.id, failed_copy.id}
    assert forced.copy_number == 3


def test_retry_record_id_reuses_exact_failed_row(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    first, _, _ = repo.reserve_download(video(), allow_duplicate=False)
    repo.transition(first.id, "downloading")
    repo.transition(first.id, "processing")
    repo.transition(first.id, "bank")
    older, _, _ = repo.reserve_download(video(), allow_duplicate=True)
    repo.transition(older.id, "failed")
    newer, _, _ = repo.reserve_download(video(), allow_duplicate=True)
    repo.transition(newer.id, "failed")
    retried, duplicate, location = repo.reserve_download(
        video(), allow_duplicate=False, retry_record_id=older.id
    )

    assert retried.id == older.id
    assert retried.id != first.id
    assert retried.id != newer.id
    assert repo.get_by_id(newer.id).status == "failed"
    assert duplicate is False
    assert location == "retry"
```

`LEGACY_VIDEOS_SCHEMA` phải sao chép schema trước migration ngay trong test để thực sự kiểm tra nâng cấp database đang dùng.

- [x] **Step 2: Chạy test để xác nhận schema hiện tại không có `copy_number`**

Run:

```powershell
python -m pytest tests/test_database.py::test_initialize_migrates_legacy_unique_source_to_copy_numbers tests/test_database.py::test_reserve_download_allocates_independent_forced_copy -q
```

Expected: FAIL vì `VideoRecord.copy_number` và `reserve_download` chưa tồn tại.

- [x] **Step 3: Thêm trường và schema đích**

Thêm cuối các field mặc định của `VideoRecord`:

```python
copy_number: int = 1
```

Đổi import thành `from dataclasses import dataclass, replace`.

Schema mới dùng:

```sql
copy_number INTEGER NOT NULL DEFAULT 1 CHECK (copy_number >= 1),
UNIQUE(platform, platform_video_id, copy_number)
```

Thêm `copy_number` vào `_record_values`. `get_by_platform_video_id` phải trả bản mới nhất:

```sql
SELECT * FROM videos
WHERE platform = ? AND platform_video_id = ?
ORDER BY copy_number DESC
LIMIT 1
```

- [x] **Step 4: Thực hiện migration transaction-safe**

Trong `Database.initialize`, nếu bảng tồn tại nhưng `PRAGMA table_info(videos)` chưa có `copy_number`, chạy trong cùng connection. Dùng `connection.execute("BEGIN IMMEDIATE")` và từng lệnh `execute` riêng cho ALTER/CREATE/INSERT/DROP và index creation. Không dùng `executescript` cho đường migration vì nó có thể tự động commit. Tách câu lệnh copy dữ liệu thành helper nhỏ `_copy_legacy_videos(connection)` để test có thể monkeypatch helper này và tạo lỗi sau ALTER/CREATE.

```python
def _copy_legacy_videos(connection: sqlite3.Connection) -> None:
    connection.execute("""
        INSERT INTO videos (
            id, platform, platform_video_id, copy_number, source_url, canonical_url, title,
            uploader, duration_seconds, width, height, file_size, thumbnail_path, file_path,
            status, progress_percent, error_code, error_message, created_at, updated_at,
            downloaded_at, used_at
        )
        SELECT
            id, platform, platform_video_id, 1, source_url, canonical_url, title,
            uploader, duration_seconds, width, height, file_size, thumbnail_path, file_path,
            status, progress_percent, error_code, error_message, created_at, updated_at,
            downloaded_at, used_at
        FROM videos_legacy
    """)

connection.execute("BEGIN IMMEDIATE")
try:
    connection.execute("ALTER TABLE videos RENAME TO videos_legacy")
    connection.execute("""CREATE TABLE videos (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    platform_video_id TEXT NOT NULL,
    copy_number INTEGER NOT NULL DEFAULT 1 CHECK (copy_number >= 1),
    source_url TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    uploader TEXT,
    duration_seconds REAL,
    width INTEGER,
    height INTEGER,
    file_size INTEGER,
    thumbnail_path TEXT,
    file_path TEXT,
    status TEXT NOT NULL CHECK (status IN (
        'checking', 'downloading', 'processing', 'bank', 'used', 'missing', 'failed'
    )),
    progress_percent REAL,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    downloaded_at TEXT,
    used_at TEXT,
    UNIQUE(platform, platform_video_id, copy_number)
)
    """)
    _copy_legacy_videos(connection)
    connection.execute("DROP TABLE videos_legacy")
    connection.execute("CREATE INDEX idx_videos_status_updated_at ON videos(status, updated_at)")
    connection.execute(
        "CREATE INDEX idx_videos_platform_updated_at "
        "ON videos(platform, updated_at)"
    )
except Exception:
    connection.rollback()
    raise
else:
    connection.commit()
```

`_copy_legacy_videos(connection)` chứa phần `INSERT ... SELECT ...` và được gọi trong cùng transaction. Sau đó tạo lại hai index hiện có bằng các lệnh `connection.execute(...)`, rồi commit; mọi exception phải rollback để schema/data/constraint cũ còn nguyên.

- [x] **Step 5: Quyết định duplicate và cấp `copy_number` trong cùng `BEGIN IMMEDIATE`**

Thêm method atomic; không kiểm tra duplicate ở một connection rồi insert ở connection khác:

```python
def reserve_download(
    self,
    record: VideoRecord,
    *,
    allow_duplicate: bool,
    retry_record_id: int | None = None,
) -> tuple[VideoRecord, bool, str]:
    with self.database.connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if retry_record_id is not None:
            retry = connection.execute(
                "SELECT * FROM videos WHERE id = ?", (retry_record_id,)
            ).fetchone()
            if (
                retry is None
                or retry["platform"] != record.platform
                or retry["platform_video_id"] != record.platform_video_id
                or retry["status"] != "failed"
            ):
                raise ValueError("retry_record_id must identify the same failed video")
            return _record_from_row(retry), False, "retry"
        blocking = connection.execute(
            "SELECT * FROM videos WHERE platform = ? AND platform_video_id = ? "
            "AND status != 'failed' ORDER BY copy_number DESC LIMIT 1",
            (record.platform, record.platform_video_id),
        ).fetchone()
        if blocking is not None and not allow_duplicate:
            existing = _record_from_row(blocking)
            return existing, True, existing.status
        if blocking is None:
            failed = connection.execute(
                "SELECT * FROM videos WHERE platform = ? AND platform_video_id = ? "
                "AND status = 'failed' ORDER BY copy_number DESC LIMIT 1",
                (record.platform, record.platform_video_id),
            ).fetchone()
            if failed is not None:
                return _record_from_row(failed), False, "retry"
        next_number = connection.execute(
            "SELECT COALESCE(MAX(copy_number), 0) + 1 FROM videos "
            "WHERE platform = ? AND platform_video_id = ?",
            (record.platform, record.platform_video_id),
        ).fetchone()[0]
        record_id = self._insert_with_connection(
            connection, replace(record, copy_number=int(next_number))
        )
    inserted = self.get_by_id(record_id)
    if inserted is None:
        raise RuntimeError("Reserved video record was not found")
    return inserted, False, "new" if inserted.copy_number == 1 else "copy"
```

Tách phần SQL insert hiện có thành `_insert_with_connection` để `insert` và
`reserve_download` không lặp code. Thêm concurrency test với hai repository cùng
database: hai lượt `allow_duplicate=False` đồng thời phải cho đúng một record mới
và một duplicate, tổng số row bằng `1`.

```python
def _insert_with_connection(
    self, connection: sqlite3.Connection, record: VideoRecord
) -> int:
    now = _timestamp()
    values = _record_values(record)
    values["created_at"] = record.created_at or now
    values["updated_at"] = record.updated_at or now
    columns = ", ".join(values)
    placeholders = ", ".join(f":{column}" for column in values)
    cursor = connection.execute(
        f"INSERT INTO videos ({columns}) VALUES ({placeholders})", values
    )
    if cursor.lastrowid is None:
        raise RuntimeError("Video insert did not return an id")
    return int(cursor.lastrowid)
```

- [x] **Step 6: Thêm truy vấn lịch sử rõ nghĩa**

```python
def get_latest_blocking(self, platform: str, platform_video_id: str) -> VideoRecord | None:
    with self.database.connection() as connection:
        row = connection.execute(
            "SELECT * FROM videos WHERE platform = ? AND platform_video_id = ? "
            "AND status != 'failed' ORDER BY copy_number DESC LIMIT 1",
            (platform, platform_video_id),
        ).fetchone()
    return _record_from_row(row) if row else None
```

- [x] **Step 7: Chạy database tests, kể cả concurrency và Windows handles**

Run:

```powershell
python -m pytest tests/test_database.py -q
```

Expected: PASS; migration giữ nguyên ID/path/status cũ và hai thread không nhận cùng `copy_number`.

- [x] **Step 8: Commit**

```powershell
git add app/database.py tests/test_database.py
git commit -m "feat: store multiple downloads per source video"
```

### Task 3: Tách kiểm tra link khỏi việc tạo record tải

**Trạng thái:** Hoàn tất tại `546af45`. Review đặc tả và review chất lượng đều đạt;
reviewer chạy 94 test catalog/database/jobs và stress concurrency 20 lần đều đạt.

**Files:**
- Modify: `app/catalog.py`
- Test: `tests/test_catalog.py`

- [x] **Step 1: Viết test cho `inspect` không ghi database**

```python
def test_inspect_returns_metadata_without_creating_download_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    result = catalog(repo).inspect("https://youtu.be/dQw4w9WgXcQ")

    assert result.metadata.video_id == "dQw4w9WgXcQ"
    assert result.duplicate is None
    assert repo.list_videos()[1] == 0
```

Thêm test duplicate trực tiếp không gọi extractor khi chưa xác nhận, và
`inspect(url, allow_duplicate=True)` phải gọi extractor để có `download_info` dùng
cho bước tải.

- [x] **Step 2: Viết test reserve new/retry/forced copy**

```python
def test_reserve_creates_new_copy_only_after_confirmation(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    service = catalog(repo)
    first = service.reserve(metadata("source"), allow_duplicate=False)
    repo.transition(first.record.id, "downloading")
    repo.transition(first.record.id, "processing")
    repo.transition(first.record.id, "bank")

    blocked = service.reserve(metadata("source"), allow_duplicate=False)
    forced = service.reserve(metadata("source"), allow_duplicate=True)

    assert blocked.duplicate is True
    assert forced.duplicate is False
    assert forced.record.copy_number == 2


def test_retry_one_failed_preview_uses_that_exact_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    service = catalog(repo)
    first = service.reserve(metadata("source"), allow_duplicate=False)
    repo.transition(first.record.id, "downloading")
    repo.transition(first.record.id, "processing")
    repo.transition(first.record.id, "bank")
    older = service.reserve(metadata("source"), allow_duplicate=True)
    repo.transition(older.record.id, "failed")
    newer = service.reserve(metadata("source"), allow_duplicate=True)
    repo.transition(newer.record.id, "failed")

    retried = service.reserve(
        metadata("source"), allow_duplicate=False, retry_record_id=older.record.id
    )

    assert retried.record.id == older.record.id
    assert retried.record.id != first.record.id
    assert retried.record.id != newer.record.id
    assert repo.get_by_id(newer.record.id).status == "failed"
```

- [x] **Step 3: Chạy test để xác nhận API catalog cũ tạo record quá sớm**

Run:

```powershell
python -m pytest tests/test_catalog.py -q
```

Expected: FAIL vì chưa có `inspect` và `reserve`.

- [x] **Step 4: Thêm các result type mới**

```python
@dataclass(frozen=True, slots=True)
class InspectionResult:
    metadata: MediaMetadata
    duplicate: VideoRecord | None
    location: str | None


@dataclass(frozen=True, slots=True)
class ReservationResult:
    record: VideoRecord
    duplicate: bool
    location: str
```

- [x] **Step 5: Implement `inspect`**

```python
def inspect(self, url: str, *, allow_duplicate: bool = False) -> InspectionResult:
    hint = classify_url(url)
    if hint.video_id is not None and not allow_duplicate:
        existing = self.repository.get_latest_blocking(hint.platform, hint.video_id)
        if existing is not None:
            return InspectionResult(_metadata_from_record(existing), existing, existing.status)
    metadata = self.metadata_extractor(hint.normalized_url)
    if metadata.platform != hint.platform:
        raise MetadataExtractionError("The link resolved to a different platform")
    existing = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
    return InspectionResult(metadata, existing, existing.status if existing else None)
```

- [x] **Step 6: Implement `reserve`**

Quy tắc chính xác:

```python
def reserve(
    self,
    metadata: MediaMetadata,
    *,
    allow_duplicate: bool,
    retry_record_id: int | None = None,
) -> ReservationResult:
    record, duplicate, location = self.repository.reserve_download(
        _record(metadata),
        allow_duplicate=allow_duplicate,
        retry_record_id=retry_record_id,
    )
    if duplicate:
        return ReservationResult(record, True, location)
    if location == "retry":
        try:
            record = self.repository.transition(record.id, "checking", **_metadata_changes(metadata))
        except ValueError:
            winner = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
            if winner is None:
                raise
            return ReservationResult(winner, True, winner.status)
    return ReservationResult(record, False, location)
```

Xóa đường `sqlite3.IntegrityError` cũ sau khi concurrency được xử lý tại repository.

- [x] **Step 7: Chạy catalog/database tests**

Run:

```powershell
python -m pytest tests/test_catalog.py tests/test_database.py -q
```

Expected: PASS; `inspect` không tạo record, reserve forced tạo copy mới, failed retry tái sử dụng record failed.

- [x] **Step 8: Commit**

```powershell
git add app/catalog.py tests/test_catalog.py
git commit -m "refactor: separate preview inspection from download records"
```

### Task 4: Xây framing model và phép tính FFmpeg

**Trạng thái:** Hoàn tất tại `bb5fda1`, `c5f19a1`, `61f1d02` và `b0c2c03`. Review đặc tả và
review chất lượng đều đạt sau khi sửa contract `ValueError`, rotation/display
matrix, blur radius cho canvas nhỏ và portability trên FFmpeg 7.1.5.

**Files:**
- Modify: `app/media.py`
- Test: `tests/test_media.py`

- [x] **Step 1: Viết test validation và kích thước cho đủ sáu lựa chọn**

```python
@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        ("16:9", (1920, 1080)),
        ("4:5", (1080, 1350)),
        ("2:3", (1080, 1620)),
        ("1:1", (1080, 1080)),
        ("9:16", (1080, 1920)),
    ],
)
def test_frame_caps_match_the_1080_class_contract(ratio: str, expected: tuple[int, int]) -> None:
    assert frame_cap(ratio) == expected


@pytest.mark.parametrize(
    "framing",
    [
        Framing("bad", "crop"),
        Framing("16:9", None),
        Framing("original", "crop"),
        Framing("16:9", "crop", float("nan"), 0.5),
        Framing("16:9", "crop", -0.1, 0.5),
    ],
)
def test_framing_rejects_invalid_requests(framing: Framing) -> None:
    with pytest.raises(ValueError):
        framing.validate()
```

- [x] **Step 2: Viết test crop focus**

```python
def test_crop_box_moves_across_the_only_overflow_axis() -> None:
    left = crop_box(1920, 1080, "9:16", 0.0, 0.5)
    center = crop_box(1920, 1080, "9:16", 0.5, 0.5)
    right = crop_box(1920, 1080, "9:16", 1.0, 0.5)

    assert left[1:] == center[1:] == right[1:]
    assert left[0] == 0
    assert left[0] < center[0] < right[0]
    assert right[0] + right[2] <= 1920
```

- [x] **Step 3: Chạy test để xác nhận framing chưa tồn tại**

Run:

```powershell
python -m pytest tests/test_media.py -q
```

Expected: FAIL import `Framing`, `frame_cap` hoặc `crop_box`.

- [x] **Step 4: Thêm model tối thiểu và constant**

```python
FRAME_CAPS = {
    "16:9": (1920, 1080),
    "4:5": (1080, 1350),
    "2:3": (1080, 1620),
    "1:1": (1080, 1080),
    "9:16": (1080, 1920),
}


@dataclass(frozen=True, slots=True)
class Framing:
    ratio: str = "original"
    mode: str | None = None
    focus_x: float = 0.5
    focus_y: float = 0.5

    def validate(self) -> None:
        if self.ratio not in {"original", *FRAME_CAPS}:
            raise ValueError("Unknown aspect ratio")
        if self.ratio == "original" and self.mode is not None:
            raise ValueError("Original ratio does not use a framing mode")
        if self.ratio != "original" and self.mode not in {"fit", "crop"}:
            raise ValueError("A framing mode is required")
        if not all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in (self.focus_x, self.focus_y)):
            raise ValueError("Crop focus must be between zero and one")
```

- [x] **Step 5: Implement kích thước không upscale và crop box số chẵn**

`crop_box(width, height, ratio, focus_x, focus_y)` trả `(x, y, crop_width,
crop_height)`; nếu nguồn rộng hơn tỷ lệ đích thì crop ngang, nếu nguồn cao hơn thì
crop dọc. Mọi kích thước được tạo từ cùng một `unit` để tỷ lệ vẫn chính xác sau khi
làm chẵn:

```python
def _ratio_size(limit_width: int, limit_height: int, ratio: str) -> tuple[int, int]:
    ratio_width, ratio_height = (int(value) for value in ratio.split(":"))
    unit = min(limit_width // ratio_width, limit_height // ratio_height)
    while unit > 0 and ((ratio_width * unit) % 2 or (ratio_height * unit) % 2):
        unit -= 1
    if unit <= 0:
        raise MediaProcessingError("The source is too small for an even output frame")
    return ratio_width * unit, ratio_height * unit
```

`fit_canvas(width, height, ratio)` dùng đúng quy tắc:

```python
ratio_width, ratio_height = (int(value) for value in ratio.split(":"))
target = ratio_width / ratio_height
source = width / height
cap_width, cap_height = FRAME_CAPS[ratio]
if source >= target:
    return _ratio_size(min(width, cap_width), cap_height, ratio)
else:
    return _ratio_size(cap_width, min(height, cap_height), ratio)
```

`crop_box` gọi `_ratio_size(width, height, ratio)` để lấy crop lớn nhất nằm trong
nguồn, rồi tính `crop_x = round((width - crop_width) * focus_x)` và tương tự cho
`crop_y`; cuối cùng kẹp vào `0..width-crop_width`/`0..height-crop_height`. Kích
thước output crop gọi lại `_ratio_size(min(crop_width, cap_width),
min(crop_height, cap_height), ratio)` nên không upscale và luôn đúng tỷ lệ.

- [x] **Step 6: Thêm `render_media` và giữ `normalize_media` là wrapper original**

```python
def normalize_media(source: Path, output: Path, **kwargs: object) -> MediaResult:
    return render_media(source, output, Framing(), **kwargs)
```

Với `fit`, tạo filter graph bằng kích thước đã tính:

```python
filter_graph = (
    "[0:v]split=2[bg][fg];"
    f"[bg]scale={canvas_width}:{canvas_height}:force_original_aspect_ratio=increase,"
    f"crop={canvas_width}:{canvas_height},boxblur=20:10,eq=brightness=-0.08[bg2];"
    f"[fg]scale={canvas_width}:{canvas_height}:force_original_aspect_ratio=decrease[fg2];"
    "[bg2][fg2]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
)
```

Với `crop`, filter là:

```python
filter_graph = (
    f"crop={crop_width}:{crop_height}:{crop_x}:{crop_y},"
    f"scale={output_width}:{output_height},format=yuv420p"
)
```

Map `[v]` hoặc `0:v:0`, luôn map `0:a:0`, dùng `libx264`, AAC, `+faststart`; chỉ original tương thích mới được stream-copy.

- [x] **Step 7: Chạy media unit tests**

Run:

```powershell
python -m pytest tests/test_media.py -q
```

Expected: PASS các test args/filter hiện có và test framing mới.

- [x] **Step 8: Commit**

```powershell
git add app/media.py tests/test_media.py
git commit -m "feat: render videos into selectable aspect ratios"
```

### Task 5: Kiểm chứng framing bằng FFmpeg thật

**Trạng thái:** Hoàn tất tại `10bab0b`, `dae38a2` và `ea6c36a`. Review đặc tả và
review chất lượng đều đạt; ma trận real FFmpeg, pixel focus, foreground geometry và
fixture portability đều được xác minh trên host lẫn Docker.

**Files:**
- Modify tests: `tests/test_media.py`

- [x] **Step 1: Thêm fixture video có vùng màu để kiểm tra crop focus**

Thêm helper cụ thể:

```python
def make_test_video(path: Path, *, size: str = "600x400") -> Path:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i",
            f"color=red:size={size}:duration=0.3[red];"
            f"color=blue:size={size}:duration=0.3[blue];"
            "[red]crop=iw/2:ih:0:0[left];[blue]crop=iw/2:ih:iw/2:0[right];"
            "[left][right]hstack=inputs=2[v]",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.3",
            "-map", "[v]", "-map", "1:a:0", "-c:v", "ffv1", "-c:a", "pcm_s16le",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    return path
```

Render `1:1 crop` với `focus_x=0` và `focus_x=1`; dùng `ffmpeg -frames:v 1`
đọc một frame của mỗi output và xác nhận màu trung bình của bản trái/bản phải khác
nhau theo hướng mong đợi.

- [x] **Step 2: Thêm test tham số hóa cho mọi tỷ lệ và hai mode**

```python
@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools are absent")
@pytest.mark.parametrize("ratio", ["16:9", "4:5", "2:3", "1:1", "9:16"])
@pytest.mark.parametrize("mode", ["fit", "crop"])
def test_real_ffmpeg_renders_bounded_ratio_with_audio(
    tmp_path: Path, ratio: str, mode: str
) -> None:
    source = make_test_video(tmp_path / "source.mkv", size="600x400")
    result = render_media(source, tmp_path / f"{ratio.replace(':', '-')}-{mode}.mp4", Framing(ratio, mode))
    cap_width, cap_height = frame_cap(ratio)

    assert result.probe.width * int(ratio.split(":")[1]) == result.probe.height * int(ratio.split(":")[0])
    assert result.probe.width <= cap_width
    assert result.probe.height <= cap_height
    assert result.probe.video_codec == "h264"
    assert result.probe.audio_codec == "aac"
```

- [x] **Step 3: Chạy riêng real FFmpeg tests**

Run:

```powershell
python -m pytest tests/test_media.py -q -k "real_ffmpeg"
```

Expected: PASS; nếu crop focus sai, test màu frame phải FAIL trước khi sửa phép nội suy.

- [x] **Step 4: Commit test chứng minh media thực tế**

```powershell
git add tests/test_media.py
git commit -m "test: verify real FFmpeg aspect rendering"
```

### Task 6: Chuyển DownloadManager thành vòng đời preview hai giai đoạn

**Trạng thái:** Hoàn tất tại `feca32a`, `79e03d9`, `047712f` và `4a69c1f`. Review
đặc tả và review chất lượng đều đạt; Task 7 được phép bắt đầu.

**Files:**
- Modify: `app/jobs.py`
- Test: `tests/test_jobs.py`

- [x] **Step 1: Viết test prepare dừng ở `preview_ready`**

```python
def test_prepare_downloads_browser_compatible_preview_without_creating_record(tmp_path: Path) -> None:
    manager, repo, library = preview_manager(tmp_path)
    try:
        started = manager.prepare("https://youtu.be/dQw4w9WgXcQ")
        ready = wait_for(manager, started.preview_id, "preview_ready")
        preview = manager.preview_path(started.preview_id)
    finally:
        manager.close()

    assert preview.name == "preview.mp4"
    assert preview.is_file()
    assert ready.record_id is None
    assert repo.list_videos()[1] == 0
```

- [x] **Step 2: Viết test duplicate/cancel/finalize/retry**

Các assertion bắt buộc:

```python
assert duplicate.stage == "duplicate"
assert media_downloader_calls == []
assert manager.cancel(preview_id).stage == "cancelled"
assert not preview_dir.exists()
assert completed.stage == "completed"
assert completed.record_id is not None
assert repo.get_by_id(completed.record_id).copy_number == 2
```

Finalize lỗi phải giữ `preview.mp4`, record thành `failed`, và lần finalize kế tiếp truyền đúng `session.record_id` làm `retry_record_id` để tái sử dụng chính record đó, thay vì chọn một failed row khác.

- [x] **Step 3: Chạy jobs tests để thấy manager cũ finalize ngay**

Run:

```powershell
python -m pytest tests/test_jobs.py -q
```

Expected: FAIL vì chưa có `prepare`, `finalize`, `cancel`, `preview_path` và `preview_id`.

- [x] **Step 4: Mở rộng snapshot và session nội bộ**

```python
@dataclass(frozen=True, slots=True)
class JobSnapshot:
    stage: str
    url: str
    preview_id: str
    record_id: int | None = None
    location: str | None = None
    progress_percent: float | None = None
    speed_bytes_per_second: float | None = None
    total_bytes: int | None = None
    title: str | None = None
    width: int | None = None
    height: int | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(slots=True)
class PreviewSession:
    preview_id: str
    url: str
    allow_duplicate: bool
    metadata: MediaMetadata | None
    job_dir: Path
    preview_path: Path | None
    record_id: int | None
    touched_at: float
```

Manager chỉ giữ một `PreviewSession`; `PREVIEW_TTL_SECONDS = 3600`.

- [x] **Step 5: Implement prepare worker**

`prepare(url, allow_duplicate=False)` tạo ID UUID, kiểm tra busy/closed, tạo snapshot `checking`, rồi worker:

1. `catalog.inspect(url, allow_duplicate=allow_duplicate)`.
2. Nếu có duplicate và chưa cho phép, trả stage `duplicate`, không tạo thư mục và không tải media.
3. Tạo `job_dir = self.library.temp_dir / preview_id`, rồi truyền chính thư mục
   này cho downloader hiện có; downloader trả về đường dẫn source cụ thể.
4. Gọi `normalize_media(source, job_dir / "preview.mp4")` để stream preview luôn là H.264/AAC MP4.
5. Lưu session metadata/path và trả stage `preview_ready`.

Không gọi `catalog.reserve` trong prepare.

`_failure` map `SingleVideoNotSupportedError` thành `error_code="single_video_required"`;
`PlaylistNotSupportedError` không còn rơi vào lỗi `general`.

- [x] **Step 6: Implement finalize**

`finalize(preview_id, framing)` phải:

1. Kiểm tra đúng session, chưa hết hạn và không có future đang chạy.
2. Trong worker, gọi `catalog.reserve(metadata, allow_duplicate=session.allow_duplicate, retry_record_id=session.record_id)`; lần finalize đầu tiên luôn truyền `retry_record_id=None`.
3. Transition `checking -> downloading -> processing` với progress `100`; không tải network lần hai.
4. Gọi `render_media(preview.mp4, final.mp4, framing)`.
5. Dùng `Library.place_completed`, thumbnail và transition `processing -> bank` giống code an toàn hiện có.
6. Ghi `result.record.id` vào `session.record_id` sau lần reserve đầu tiên. Sau commit thành công, xóa session temp; khi FFmpeg lỗi, giữ preview và `record_id` để lần retry truyền đúng ID đó.

- [x] **Step 7: Implement cancel, expiry và close**

- `cancel(preview_id)` không được chạy khi finalize đang ghi placement.
- `preview_path(preview_id)` chỉ trả file regular nằm đúng trong session directory.
- Trước prepare/status/finalize, nếu `time.monotonic() - touched_at > 3600`, xóa session và trả lỗi expired.
- `close()` chờ worker rồi dọn session không có placement journal.
- Startup cleanup hiện có của `Library.initialize()` tiếp tục xóa preview bị bỏ lại sau container restart; không thêm scheduler.

- [x] **Step 8: Chạy jobs/startup tests**

Run:

```powershell
python -m pytest tests/test_jobs.py tests/test_startup.py -q
```

Expected: PASS; crash recovery và placement journal cũ không bị yếu đi.

Kết quả thực tế:

```text
tests/test_jobs.py: 48 passed
tests/test_jobs.py + tests/test_startup.py + tests/test_api.py: 106 passed, 3 skipped
toàn bộ test suite: 409 passed, 12 skipped
compileall: pass
git diff --check: pass
```

- [x] **Step 9: Commit**

```powershell
git add app/jobs.py tests/test_jobs.py
git commit -m "feat: add two-stage video preview jobs"
```

Commit thực tế:

```text
feca32a feat: add two-stage video preview jobs
79e03d9 fix: harden preview finalization recovery
047712f fix: preserve legacy downloads and recovery evidence
4a69c1f fix: reconcile ambiguous preview reservations
```

- [x] **Step 10: Review đặc tả Task 6**

Phạm vi review:

```text
Base: 378ad81
Head: 4a69c1f
Files: app/jobs.py, tests/test_jobs.py, tests/test_api.py
```

Reviewer đối chiếu toàn bộ yêu cầu Task 6, đặc biệt:

- `prepare -> preview_ready` không tạo database record.
- Duplicate dừng trước khi tải media và trả đúng `record_id/location`.
- Finalize không tải network lần hai và retry đúng `session.record_id`.
- Confirm duplicate tạo file/bản ghi mới thay vì ghi đè.
- Preview path chống traversal, symlink và file nằm ngoài session.
- TTL, cancel, close và placement journal không làm yếu crash recovery.
- `SingleVideoNotSupportedError` và playlist map thành `single_video_required`.

Expected: không còn finding Critical/Important. Nếu có, cùng implementer Task 6
sửa, chạy lại test và reviewer kiểm tra lại diff mới.

- [x] **Step 11: Review chất lượng Task 6 và đóng task**

Reviewer chất lượng kiểm tra concurrency, ownership của session/file, khả năng retry,
cleanup, độ ổn định của public API tạm `start/get_snapshot` và chất lượng test.

Sau khi review đạt, chạy lại:

```powershell
python -m pytest tests/test_jobs.py tests/test_startup.py tests/test_api.py -q
python -m pytest
python -m compileall -q app tests
git diff --check
```

Kết quả: tất cả PASS; reviewer xác nhận không còn Critical/Important/Minor. Residual
duy nhất là TOCTOU do process local cùng quyền filesystem chủ động thay file giữa
validation và FFmpeg open; không có race nội bộ và vấn đề này nằm ngoài threat model
localhost/same-user đã chốt.

### Task 7: Thêm Preview API và stream tạm an toàn

**Trạng thái:** Hoàn tất tại `47a7bfc`, `c123ca8`, `adec7d4`, `18e905b` và
`eeffba3`. Review đặc tả và review chất lượng đều đạt; Task 8 được phép bắt đầu.

**Files:**
- Modify: `app/api.py`
- Test: `tests/test_api.py`

- [x] **Step 1: Viết test request validation**

```python
@pytest.mark.parametrize(
    "payload",
    [
        {"ratio": "bad", "mode": "crop", "focus_x": 0.5, "focus_y": 0.5},
        {"ratio": "16:9", "mode": None, "focus_x": 0.5, "focus_y": 0.5},
        {"ratio": "original", "mode": "fit", "focus_x": 0.5, "focus_y": 0.5},
        {"ratio": "16:9", "mode": "crop", "focus_x": 1.1, "focus_y": 0.5},
    ],
)
def test_finalize_rejects_invalid_framing(tmp_path: Path, payload: dict[str, object]) -> None:
    with client(tmp_path) as api:
        response = api.post("/api/previews/example/finalize", json=payload)
    assert response.status_code == 422
```

- [x] **Step 2: Viết test đầy đủ cho endpoints**

Test các route:

```text
POST   /api/previews
GET    /api/previews/{id}
GET    /api/previews/{id}/stream
HEAD   /api/previews/{id}/stream
POST   /api/previews/{id}/finalize
DELETE /api/previews/{id}
```

Duplicate phải trả snapshot `stage=duplicate` và `record_id/location`, không trả HTTP lỗi chung. Preview stream phải cover full, suffix range, open range, invalid range `416`, zero-byte và symlink/unmanaged path.

- [x] **Step 3: Chạy API tests để xác nhận routes chưa tồn tại**

Run:

```powershell
python -m pytest tests/test_api.py -q
```

Expected: FAIL `404` tại `/api/previews`.

- [x] **Step 4: Thêm request models có cross-field validation**

```python
class PreviewRequest(BaseModel):
    url: str
    allow_duplicate: bool = False


class FinalizeRequest(BaseModel):
    ratio: Literal["original", "16:9", "4:5", "2:3", "1:1", "9:16"]
    mode: Literal["fit", "crop"] | None = None
    focus_x: float = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)
    focus_y: float = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_mode(self) -> "FinalizeRequest":
        if self.ratio == "original" and self.mode is not None:
            raise ValueError("Original ratio does not use a mode")
        if self.ratio != "original" and self.mode is None:
            raise ValueError("A framing mode is required")
        return self
```

- [x] **Step 5: Implement routes và stable errors**

Map exception thành code:

```text
UnsupportedUrlError -> unsupported_url (422)
DownloadBusyError -> download_busy (409)
unknown preview -> preview_not_found (404)
expired preview -> preview_expired (410)
invalid state -> preview_state (409)
unsafe/missing preview file -> preview_unavailable (404/503)
```

Xóa hoặc chuyển UI khỏi `/api/downloads`; không giữ hai pipeline chạy song song.

- [x] **Step 6: Tái sử dụng một helper HTTP Range**

Tách phần hiện có thành:

```python
def _stream_path(path: Path, request: Request) -> Response:
    size = path.stat().st_size
    byte_range = _parse_range(request.headers.get("range"), size)
    headers = {"Accept-Ranges": "bytes"}
    if byte_range is None:
        start, end, status_code = 0, size - 1, 200
    elif byte_range is False:
        headers["Content-Range"] = f"bytes */{size}"
        return Response(status_code=416, headers=headers)
    else:
        start, end = byte_range
        status_code = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = max(0, end - start + 1)
    headers["Content-Length"] = str(length)
    if request.method == "HEAD":
        return Response(status_code=status_code, headers=headers, media_type="video/mp4")
    handle = path.open("rb")
    return StreamingResponse(
        _file_chunks(handle, start, length),
        status_code=status_code,
        headers=headers,
        media_type="video/mp4",
    )
```

Route thư viện vẫn resolve/lock/reconcile trước khi gọi helper; route preview lấy path từ manager rồi gọi cùng helper. Không nhận path từ request.

- [x] **Step 7: Chạy API/UI route regression**

Run:

```powershell
python -m pytest tests/test_api.py tests/test_ui.py tests/test_health.py -q
```

Expected: PASS, bao gồm video library stream cũ.

- [x] **Step 8: Commit**

```powershell
git add app/api.py tests/test_api.py
git commit -m "feat: expose preview and finalize API"
```

Commit thực tế:

```text
47a7bfc feat: expose preview and finalize API
c123ca8 fix: harden preview request and stream paths
adec7d4 fix: harden preview streaming contracts
18e905b fix: lazily open preview stream files
eeffba3 fix: own preview stream handles before response start
```

- [x] **Step 9: Review đặc tả Task 7**

Reviewer xác nhận:

- Ratio bắt buộc; strict bool/float và cross-field validation chạy trước manager.
- Đủ prepare/status/stream/finalize/cancel với stable error codes.
- Duplicate trả snapshot nghiệp vụ, không tải media trước xác nhận.
- Preview path chặn missing/unmanaged/symlink/junction nội bộ nhưng cho phép library
  root là mount/junction hợp lệ.
- Range helper dùng chung giữ library reconciliation và đúng contract single-range.

- [x] **Step 10: Review chất lượng Task 7 và đóng task**

Kết quả độc lập cuối:

```text
tests/test_api.py: 80 passed, 3 skipped
toàn bộ test suite: 452 passed, 13 skipped
compileall: pass
git diff --check: pass
```

Reviewer xác nhận không còn Critical/Important/Minor. Owned streaming response mở
file trước headers, dùng `fstat` trên cùng handle và đóng đúng một lần khi hoàn tất,
client disconnect, response-start cancellation hoặc ASGI send error. Ba skip API là
symlink tests thiếu quyền Windows; junction coverage tương đương vẫn chạy và pass.

### Task 8: Thêm UI preview responsive và helper kéo crop

**Trạng thái:** Hoàn tất tại `e56909d`, `03eaefa`, `6f5cbfb` và `816f5dd`. Review
đặc tả và review chất lượng đều đạt; Task 9 được phép bắt đầu.

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/app.css`
- Modify: `app/static/ui_helpers.js`
- Test: `tests/test_ui.py`

- [x] **Step 1: Viết test markup/CSS trước**

Assert `index.html` có các ID:

```python
for element_id in (
    "preview-panel", "preview-frame", "preview-background", "preview-video",
    "preview-drag-surface", "preview-ratio", "preview-mode-fit",
    "preview-mode-crop", "preview-save", "preview-cancel",
):
    assert f'id="{element_id}"' in index
```

Assert CSS có `aspect-ratio`, `.is-fit`, `.is-crop`, `object-fit: cover`, `object-position`, breakpoint `520px` và `prefers-reduced-motion` vẫn còn.

- [x] **Step 2: Viết test Node cho drag/keyboard focus**

Thêm helper tests:

```javascript
assert.deepStrictEqual(h.cropFocusFromDrag(0.5, 0.5, 50, 0, 200, 0), { x: 0.25, y: 0.5 });
assert.deepStrictEqual(h.cropFocusFromDrag(0.5, 0.5, -500, 0, 200, 0), { x: 1, y: 0.5 });
assert.deepStrictEqual(h.nudgeCropFocus(0.5, 0.5, "ArrowRight", 0.02), { x: 0.52, y: 0.5 });
assert.deepStrictEqual(h.nudgeCropFocus(0.01, 0.5, "ArrowLeft", 0.02), { x: 0, y: 0.5 });
```

- [x] **Step 3: Chạy UI tests để thấy markup/helper chưa tồn tại**

Run:

```powershell
python -m pytest tests/test_ui.py -q
```

Expected: FAIL ở ID preview và helper mới.

- [x] **Step 4: Thêm markup preview**

Đặt sau `job-card` và trước `download-notice`:

```html
<section id="preview-panel" class="preview-panel" hidden aria-labelledby="preview-title">
  <div class="preview-head">
    <div><p class="kicker">Xem trước</p><h3 id="preview-title">Căn khung video</h3></div>
    <button id="preview-cancel" class="icon-button" type="button" aria-label="Hủy video tạm">×</button>
  </div>
  <div id="preview-frame" class="preview-frame is-original">
    <video id="preview-background" muted playsinline aria-hidden="true"></video>
    <video id="preview-video" controls playsinline preload="metadata"></video>
    <div id="preview-drag-surface" tabindex="0" role="application"
         aria-label="Kéo hoặc dùng phím mũi tên để căn vùng cắt" hidden></div>
  </div>
  <div class="preview-controls">
    <label for="preview-ratio">Tỷ lệ</label>
    <select id="preview-ratio">
      <option value="original">Nguyên bản</option>
      <option value="16:9">16:9</option>
      <option value="4:5">4:5</option>
      <option value="2:3">2:3</option>
      <option value="1:1">1:1</option>
      <option value="9:16">9:16</option>
    </select>
    <fieldset id="preview-mode">
      <legend>Cách đặt video</legend>
      <label><input id="preview-mode-fit" type="radio" name="preview-mode" value="fit" checked> Giữ toàn bộ</label>
      <label><input id="preview-mode-crop" type="radio" name="preview-mode" value="crop"> Cắt đầy khung</label>
    </fieldset>
    <button id="preview-save" class="primary-button" type="button">Lưu vào Bank</button>
  </div>
</section>
```

Select chứa đúng `original`, `16:9`, `4:5`, `2:3`, `1:1`, `9:16`; radio dùng value `fit` và `crop`.

- [x] **Step 5: Thêm CSS không che native controls**

- `preview-frame` dùng CSS variable `--preview-ratio` và `aspect-ratio`.
- Background/video cùng `position:absolute; inset:0`.
- Fit: background `object-fit:cover; filter:blur(18px) brightness(.72); transform:scale(1.08)`; foreground `object-fit:contain`.
- Crop: ẩn background; foreground `object-fit:cover; object-position:var(--focus-x) var(--focus-y)`.
- Drag surface dùng `inset:0 0 52px` để chừa native controls, cursor `grab/grabbing`.
- Mobile xếp controls một cột và giới hạn preview không vượt viewport.

- [x] **Step 6: Implement pure helpers**

```javascript
function clamp01(value) { return Math.min(1, Math.max(0, Number(value) || 0)); }

function cropFocusFromDrag(x, y, deltaX, deltaY, overflowX, overflowY) {
  return {
    x: overflowX > 0 ? clamp01(x - deltaX / overflowX) : 0.5,
    y: overflowY > 0 ? clamp01(y - deltaY / overflowY) : 0.5,
  };
}

function nudgeCropFocus(x, y, key, step = 0.02) {
  const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
  if (!moves[key]) return { x, y };
  return { x: clamp01(x + moves[key][0]), y: clamp01(y + moves[key][1]) };
}
```

Export cả ba helper.

- [x] **Step 7: Chạy UI tests**

Run:

```powershell
python -m pytest tests/test_ui.py -q
```

Expected: PASS markup, CSS và Node helper.

- [x] **Step 8: Commit**

```powershell
git add app/static/index.html app/static/app.css app/static/ui_helpers.js tests/test_ui.py
git commit -m "feat: add responsive crop preview controls"
```

Commit thực tế:

```text
e56909d feat: add responsive crop preview controls
03eaefa fix: preserve preview aspect ratio
6f5cbfb fix: size preview from aspect ratio
816f5dd fix: harden preview crop controls
```

- [x] **Step 9: Review đặc tả Task 8**

Reviewer đo bằng Chromium thực cho panel `300/600/900px`, viewport `1400x800` và
mobile `390x844`; các tỷ lệ `16:9`, `4:5`, `2:3`, `1:1`, `9:16` đều đúng trong sai
số subpixel, không overflow. Controls không tràn ở panel `320-640px`; mobile một cột.

- [x] **Step 10: Review chất lượng Task 8 và đóng task**

Reviewer xác nhận:

- Helper normalize string/NaN/Infinity/step âm và luôn trả focus hữu hạn đã clamp.
- CSS dùng một public `--preview-aspect` và positive safe clamp cho `0`/âm.
- Video có accessible name; drag surface có instructions, `aria-controls` và live
  status `50%/50%` để Task 9 cập nhật.
- Không còn Critical/Important/Minor; `app.js` không đổi.

Kết quả verification cuối:

```text
tests/test_ui.py: 9 passed
toàn bộ test suite: 455 passed, 13 skipped
compileall: pass
git diff --check: pass
```

### Task 9: Nối UI vào preview API và duplicate confirmation

**Trạng thái:** Hoàn tất. Recovery phiên preview mồ côi đã
commit tại `67b4427`; hai Important đặc tả đã sửa tại `12aa10c` và review đặc tả
đã đạt. Các race cross-tab trong supported flow đã được hợp nhất tại `a53f884`;
review chất lượng cuối phê duyệt, không còn Critical/Important.

**Files:**
- Modify: `app/api.py`
- Modify: `app/static/app.js`
- Modify: `app/static/ui_helpers.js`
- Test: `tests/test_api.py`
- Test: `tests/test_ui.py`

- [x] **Step 1: Viết helper test cho thông báo duplicate mới**

Thay assertion chặn cũ bằng:

```javascript
assert.strictEqual(
  h.duplicateConfirmationMessage("used"),
  "Video này đã có trong lịch sử và hiện nằm trong Used. Bạn có muốn tải thêm một bản mới không?"
);
```

Thêm `previewStageLabel` cho `checking`, `downloading`, `preview_ready`, `processing`, `completed`, `failed`, `cancelled`.

- [x] **Step 2: Chạy UI tests để thấy copy cũ vẫn nói chặn tải**

Run:

```powershell
python -m pytest tests/test_ui.py -q
```

Expected: FAIL tại message/helper mới.

- [x] **Step 3: Thêm state preview**

Trong `app.js`:

```javascript
previewId: null,
previewStage: null,
previewFocus: { x: 0.5, y: 0.5 },
previewSourceSize: { width: 0, height: 0 },
previewPoll: null,
drag: null,
```

Khi submit, gọi `POST /api/previews` với `{url, allow_duplicate:false}` và poll `GET /api/previews/{id}`.

- [x] **Step 4: Implement duplicate confirmation**

Khi stage `duplicate`:

```javascript
const confirmed = window.confirm(helpers.duplicateConfirmationMessage(snapshot.location));
if (confirmed) {
  await startPreview(url, true);
} else {
  resetDownloadForm();
}
```

Không tải media trước lần xác nhận; nút submit bị disable trong lúc request/poll.

- [x] **Step 5: Hiện và đồng bộ video preview**

Khi `preview_ready`:

```javascript
const source = `/api/previews/${encodeURIComponent(snapshot.preview_id)}/stream`;
el["preview-video"].src = source;
el["preview-background"].src = source;
```

Đồng bộ background muted theo `play`, `pause`, `seeking`, `ratechange` của foreground. Chỉ gọi `background.play()` sau sự kiện play của người dùng; bỏ qua promise rejection do autoplay policy.

- [x] **Step 6: Implement ratio/mode/focus preview**

- Original: `is-original`, ratio lấy từ `videoWidth/videoHeight`, ẩn mode và drag.
- Fit: `is-fit`, hiện background, focus về `0.5/0.5`.
- Crop: `is-crop`, hiện drag, cập nhật `--focus-x`/`--focus-y` theo phần trăm.
- Pointer down lưu focus ban đầu và tọa độ; pointer move gọi `cropFocusFromDrag` với overflow pixel tính từ tỷ lệ nguồn/khung.
- Arrow keys gọi `nudgeCropFocus`; `Shift+Arrow` dùng bước `0.1`.

- [x] **Step 7: Implement finalize và cancel**

Save gửi:

```javascript
{
  ratio: el["preview-ratio"].value,
  mode: ratio === "original" ? null : selectedMode(),
  focus_x: state.previewFocus.x,
  focus_y: state.previewFocus.y,
}
```

Sau đó poll cùng preview ID đến `completed`; refresh library và reset UI. Cancel gọi `DELETE /api/previews/{id}`, dừng cả hai video, revoke state và đưa focus về URL input.

- [x] **Step 8: Map lỗi mới sang tiếng Việt**

Thêm tối thiểu:

```javascript
preview_not_found: "Phiên xem trước không còn tồn tại.",
preview_expired: "Phiên xem trước đã hết hạn. Hãy dán lại liên kết.",
preview_state: "Video đang ở bước khác nên chưa thể thực hiện thao tác này.",
preview_unavailable: "Không đọc được video xem trước.",
single_video_required: "Liên kết phải là một bài công khai chứa đúng một video.",
```

Sửa nhãn input thành “TikTok, Instagram video hoặc YouTube”.

- [x] **Step 9: Chạy UI/API regression**

Run:

```powershell
python -m pytest tests/test_ui.py tests/test_api.py -q
```

Expected: PASS; helper cũ cho Bank/Used, tabs, player và Settings vẫn đạt.

- [x] **Step 10: Commit chức năng chính và các vòng sửa review**

```powershell
git add app/static/app.js app/static/ui_helpers.js tests/test_ui.py
git commit -m "feat: connect preview framing workflow to the UI"
```

Commit thực tế:

```text
fac4f1b feat: connect preview framing workflow to the UI
681c1d8 fix: reconcile ambiguous preview mutations
cd8b4cc fix: preserve terminal preview notices
e558bef fix: harden preview recovery and controls
```

Đã xác minh trước finding cuối:

```text
toàn bộ test suite: 485 passed, 13 skipped
compileall: pass
Node syntax: pass
git diff --check: pass
```

- [x] **Step 11: Tái hiện và viết test cho cửa sổ mất phản hồi POST**

Tái hiện chính xác luồng:

1. `POST /api/previews` đã tạo phiên trên server nhưng response bị trì hoãn hoặc
   mất trước khi browser nhận `preview_id`.
2. Trang reload khi storage mới chỉ có URL hoặc chưa có ID.
3. Lần submit tiếp theo nhận `download_busy` vì server vẫn giữ phiên hoạt động.
4. UI phải tìm lại đúng phiên server, tiếp tục poll và cho finalize/cancel thay vì
   bị khóa cho đến khi phiên hết hạn hoặc container restart.

Test Node phải cover:

```text
- reload sau khi POST đã mutate server nhưng response chưa tới client;
- discovery rồi finalize;
- discovery rồi cancel;
- POST lỗi mạng/5xx nhưng server có current preview;
- download_busy từ tab khác không xóa recovery handle dùng chung;
- response discovery cũ không ghi đè preview mới hơn;
- finalize/cancel của preview cũ không xóa storage của preview mới;
- marker hỏng, quá hạn hoặc không tìm thấy phiên được dọn có giới hạn thời gian.
```

- [x] **Step 12: Thêm endpoint discovery và marker trước POST**

Backend thêm route tĩnh trước route động:

```text
GET /api/previews/current
```

Contract:

- Trả snapshot đầy đủ của phiên đang được manager giữ, kể cả `checking`,
  `downloading`, `preview_ready` hoặc `processing`.
- Trả `404` với `detail.code=preview_not_found` khi không có phiên.
- Không nhận ID/path từ client và không va chạm với `GET /api/previews/{id}`.

Frontend:

- Ghi marker `{state:"starting", url, startedAt}` vào `localStorage` trước POST.
- Khi reload, POST lỗi không rõ kết quả hoặc nhận `download_busy`, gọi
  `/api/previews/current` trong cửa sổ tối đa 12 giây để nhận lại session.
- Sau khi biết ID, thay marker bằng `{previewId, url}` và tiếp tục flow cũ.
- Xóa storage theo compare-and-remove; tab/response cũ không được xóa handle mới.
- HTTP `404`/`410` phải được coi là terminal ngay cả khi response thiếu error code.

- [x] **Step 13: Chạy focused regression cho bản sửa response-loss**

Kết quả hiện tại:

```text
tests/test_ui.py: 54 passed
tests/test_api.py + tests/test_ui.py + tests/test_health.py: 138 passed, 3 skipped
tests/test_jobs.py + tests/test_startup_recovery.py: 69 passed, 1 skipped
```

Ba API skip và một startup skip phụ thuộc khả năng tạo symlink/junction của môi
trường Windows; coverage junction tương đương vẫn chạy.

- [x] **Step 14: Chạy full verification và commit bản sửa cuối**

Run:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
git diff --check
git status --short
```

Kết quả thực tế:

```text
toàn bộ test suite: 503 passed, 13 skipped
compileall: pass
pip check: pass
Node syntax: pass
git diff --check: pass
```

Commit chỉ chứa bốn file `app/api.py`, `app/static/app.js`, `tests/test_api.py`,
`tests/test_ui.py`:

Sau đó:

```powershell
git add app/api.py app/static/app.js tests/test_api.py tests/test_ui.py
git commit -m "fix: recover previews after lost create responses"
```

Commit thực tế: `67b442791bc7ed23168a32317db7f16af29cc1fa`.

- [x] **Step 15: Re-review đặc tả Task 9 sau `67b4427`**

Reviewer phải xác nhận:

- Không khôi phục endpoint download cũ và không tạo pipeline thứ hai.
- Duplicate vẫn chỉ tải media sau đúng một lần xác nhận.
- `/api/previews/current` chỉ lộ phiên singleton hiện có trên localhost và không
  làm thay đổi contract finalize/cancel/stream.
- Recovery không nhận nhầm response stale, không poll vô hạn và vẫn giữ được
  terminal notice.
- Preview thật, ratio/mode/focus, pointer, keyboard và media sync vẫn đúng đặc tả.

Kết quả: chưa phê duyệt do hai Important:

```text
1. GET /api/previews/current dùng snapshot legacy nên có thể trả 200 cho phiên đã
   expiry hoặc đã cleanup, thay vì preview_not_found.
2. Recovery sau khi đã xác nhận duplicate không giữ intent allow_duplicate; nếu
   response POST bị mất và discovery thấy snapshot duplicate cũ, UI hỏi lần hai.
```

Minor cần xử lý cùng vòng sửa nếu xác minh đúng: keyboard chỉ đổi trục có overflow;
khóa drag khi finalizing/processing; copy UI dùng “Instagram video” thay vì chỉ
“Instagram Reel”.

- [x] **Step 16: Sửa finding review bằng TDD và commit**

Thực hiện tuần tự:

1. Viết test jobs/API chứng minh current snapshot stale sau expiry/cleanup, chạy RED,
   sửa manager/API tại nguồn và chạy GREEN.
2. Viết test Node chứng minh lost response sau POST xác nhận tạo hai hộp confirm,
   chạy RED, lưu/recover duplicate intent an toàn và chạy GREEN.
3. Viết test cho ba Minor đã xác minh, sửa tối thiểu, không mở rộng UI/API contract.
4. Chạy focused tests, full suite, compileall, pip check, Node syntax và diff check.
5. Commit code/tests riêng; không trộn `implementation_plan.md`.

Kết quả thực tế:

```text
12aa10c fix: harden preview recovery and crop controls
toàn bộ test suite: 508 passed, 13 skipped
compileall: pass
pip check: pass
Node syntax: pass
git diff --check: pass
```

Hai Important đã được sửa tại nguồn; ba Minor cũng được đóng: keyboard chỉ đổi
trục có overflow, crop bị khóa trong lúc finalize/processing và copy UI dùng
“Instagram video”. Commit không chứa tracker.

- [x] **Step 17: Re-review đặc tả Task 9 lần cuối**

Reviewer phải kiểm lại cả hai finding trên commit fix mới và toàn bộ Task 9. Nếu
còn Critical/Important, trả lại đúng implementer và lặp Step 16-17.

Kết quả: phê duyệt `12aa10c`, không còn Critical/Important/Minor. Focused
UI/API/jobs pass, 10 test trọng tâm đạt và diff check sạch.

- [x] **Step 18: Re-review chất lượng Task 9 trên `12aa10c`**

Reviewer chạy ít nhất focused UI/API tests và kiểm tra race nhiều tab/shared
storage.

Kết quả: chưa phê duyệt do một Important. Khi Tab B ghi đè starting marker của
Tab A trước khi POST của A trả `202`, A có thể gán `state.previewId` rồi bị
`storePreview()` từ chối, dẫn tới input vẫn khóa nhưng không render/poll phiên nào.

- [x] **Step 19: Sửa starting-marker race giữa hai tab bằng TDD**

Test Node phải tạo hai app context dùng chung memory storage và deferred POST:

1. Tab A ghi marker A và gửi POST.
2. Tab B ghi marker B trước khi response A hoàn tất.
3. Server trả phiên singleton hợp lệ cho A; Tab B có thể nhận `download_busy` hoặc
   discovery cùng phiên.
4. Cả hai tab không được rơi vào trạng thái `previewId` có giá trị nhưng panel ẩn,
   input khóa và không có poll timer.

Fix tối thiểu dùng ownership token duy nhất cho từng attempt và reconcile marker
conflict về storage/current server. Nếu `storePreview()` từ chối response hợp lệ,
phải xóa state cục bộ không dùng được rồi restore/adopt phiên đang thắng; không
được làm hỏng one-confirm duplicate và stale-response guards.

Sau GREEN, chạy full suite/compile/pip/Node/diff và commit code/tests riêng.

Kết quả thực tế:

```text
27f9bbf fix: reconcile cross-tab preview starts
tests/test_ui.py: 58 passed
toàn bộ test suite: 509 passed, 13 skipped
compileall, pip check, Node syntax, diff check: pass
```

Regression RED tái hiện Tab A chỉ gửi POST rồi giữ panel ẩn/source rỗng. Fix GREEN
clear local preview ID không dùng được và reuse restore/discovery của marker thắng;
commit chỉ chứa `app/static/app.js` và `tests/test_ui.py`.

- [x] **Step 20: Quality re-review trên `27f9bbf`**

Reviewer kiểm lại race mới, toàn bộ multi-tab/reload/duplicate recovery và regression
cũ.

Kết quả: race gốc đã đóng, nhưng chưa phê duyệt do một Important biến thể. Tab A
đang discovery marker B; Tab B ghi marker C trước khi `/current` của A trả về;
`storePreview()` từ chối marker C nhưng nhánh chỉ restore khi latest đã có
`previewId`, khiến A vẫn có thể bị khóa mà không render/poll.

- [x] **Step 21: Sửa marker replacement trong lúc discovery bằng TDD**

Regression phải dùng hai tab/shared storage và điều khiển thứ tự promise:

1. Tab A nhận create response hợp lệ rồi bắt đầu reconcile marker B qua `/current`.
2. Attempt B thất bại; Tab B submit lại và ghi marker C trước khi `/current` của A
   resolve.
3. Khi A nhận current snapshot, storage conflict phải được reconcile qua chính
   latest entry C hoặc fallback reset/unlock; không được giữ input disabled mà
   không có panel/timer.

Minimal fix tái sử dụng `restoreStoredPreview(latest)` cho mọi latest entry hợp lệ,
không chỉ `{previewId}`; nếu storage rỗng/hỏng thì abandon/reset rõ ràng. Guard phải
ngăn recursion/poll vô hạn và giữ nguyên duplicate-confirm/stale-response behavior.

Kết quả thực tế:

```text
ac7ee0c fix: continue cross-tab preview recovery
tests/test_ui.py: 59 passed
toàn bộ test suite: 510 passed, 13 skipped
compileall, pip check, Node syntax, diff check: pass
```

Fix thêm chế độ deferred cho restore hiện có; conflict reconcile mọi latest entry
hợp lệ, starting marker lên đúng một bounded timer, preview ID restore ngay và
storage rỗng/hỏng reset/unlock. Commit chỉ chứa `app/static/app.js` và
`tests/test_ui.py`.

- [x] **Step 22: Quality re-review trên `ac7ee0c`**

Reviewer chạy regression mới cùng toàn bộ multi-tab/reload/duplicate tests.

Kết quả: success-path marker replacement đã đóng nhưng chưa phê duyệt do một
Important error-path. Khi đang discover marker B, storage đổi sang preview ID hoặc
marker C mới hơn nhưng `/current` trả lỗi, code vẫn retry marker B đến deadline rồi
unlock, bỏ qua shared handle hợp lệ đang nằm trong storage.

- [x] **Step 23: Hợp nhất reconcile latest entry cho success/error path**

Viết hai regression RED:

1. Marker B đang discovery, storage đổi sang `{previewId:"new/id"}`, `/current`
   lỗi; UI phải handoff ngay sang `GET /api/previews/new%2Fid` và render/poll nó.
2. Marker B đang discovery, storage đổi sang marker C, `/current` lỗi; UI phải dùng
   deadline/timer của C, không retry B hoặc abandon theo deadline B.

Thêm case storage rỗng/hỏng để xác nhận fallback unlock. Root fix phải đưa kiểm tra
“latest valid entry khác expected marker” vào một đường reconcile dùng chung trước
cả success-conflict lẫn catch retry/abandon; chỉ retry khi storage vẫn đúng attempt
đang xử lý. Tránh helper/abstraction lớn hơn mức cần thiết.

Kết quả thực tế:

```text
a53f884 fix: consolidate cross-tab preview recovery
targeted regressions: 3 passed
focused ownership/current/duplicate/storage/stale: 33 passed
tests/test_ui.py: 72 passed
toàn bộ test suite: 523 passed, 13 skipped
compileall, pip check, Node syntax, diff check: pass
```

Commit đóng cả same-ID duplicate handoff, late same-owner result, newer owner trước
deadline và storage read/write capability; chỉ chứa code/test của Task 9.

- [x] **Step 24: Quality re-review cuối và đóng Task 9**

Reviewer chạy toàn bộ family tests: create-response loss, duplicate-confirm,
current success/error, marker replacement, known preview handoff, corrupt/expiry,
stale response và finalize/cancel. Mọi finding Critical/Important phải quay lại đúng
implementer. Khi không còn finding:

Kết quả: phê duyệt `a53f884`, không còn Critical/Important. Hai residual Minor
được ghi rõ ngoài acceptance:

```text
- Hai tab đồng thời có thể nhận named-preview response cũ nếu tab kia thay owner
  đúng lúc; sản phẩm hỗ trợ một active browser flow cho một local user.
- localStorage đọc được nhưng từ chối mọi write là chế độ bất đối xứng ngoài phạm
  vi đảm bảo; normal storage và fully unavailable storage đều đã có coverage.
```

Supported boundary: một active browser flow, reload/response-loss bình thường,
backend singleton preview và localStorage best-effort.

```text
- ghi SHA cuối và số full-suite thực tế vào bảng theo dõi;
- đánh dấu Task 9 Hoàn tất;
- commit riêng thay đổi implementation_plan.md;
- chỉ sau đó mới giao Task 10 cho implementer mới.
```

### Task 10: Regression, Docker và live smoke trên thư viện thật

**Trạng thái:** Hoàn tất với concerns. Review đặc tả và quality re-review Task 10
đã đạt. Final whole-repository review phát hiện DNS-rebinding Important; test RED
được commit tại `f240b14`, fix TrustedHostMiddleware tại `465f148`, sau đó cả spec
re-review và whole-repo re-review đều phê duyệt. Step 13 đã đạt trên `f817f20`.
Đây là evidence tại thời điểm Task 10: TikTok/YouTube khi đó vẫn có concern bên
ngoài; Task 11 sau đó đã chứng minh YouTube live pass. FolderBrowserDialog vẫn bị
blocker targetability của Computer Use, còn đăng nhập Windows cần người dùng cho
phép.

**Files:**
- Modify: `README.md`
- Modify: `docs/live-smoke-2026-08-24.md`
- Modify: `implementation_plan.md`

- [x] **Step 1: Cập nhật tài liệu hành vi mới**

README phải nói rõ:

- Instagram hỗ trợ Reel và `/p/` một video.
- Preview tải một nguồn tạm trước khi lưu.
- Các tỷ lệ và hai chế độ framing.
- Link trùng hỏi xác nhận và tạo file mới.
- Preview tạm tự dọn sau một giờ không hoạt động hoặc khi restart.

- [x] **Step 2: Chạy toàn bộ automated verification**

Run:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
git diff --check
```

Expected: tất cả tests PASS; chỉ các skip phụ thuộc FFmpeg/Node/Docker được ghi rõ bởi pytest.

- [x] **Step 3: Build image và chạy Docker system tests**

Run:

```powershell
$env:RUN_DOCKER_TESTS = '1'
try {
    .venv\Scripts\python.exe -m pytest tests/test_docker_system.py tests/test_docker_bind_mount.py -q
}
finally {
    Remove-Item Env:RUN_DOCKER_TESTS -ErrorAction SilentlyContinue
}
docker compose -p local-video-downloader build app
```

Expected: Docker tests PASS và image build không lỗi.

- [x] **Step 4: Recreate deployment localhost hiện tại**

Run:

```powershell
docker compose -p local-video-downloader up -d --build --wait --wait-timeout 120
docker compose -p local-video-downloader ps
docker compose -p local-video-downloader config
```

Expected: `local-video-downloader-app-1` healthy, bind `127.0.0.1:34567->8000`, mount `C:\Workspaces\video\_downloaded` và restart policy `unless-stopped`.

Xác minh thêm từ container thay vì chỉ tin Compose config:

```powershell
docker inspect local-video-downloader-app-1 --format '{{json .HostConfig.Binds}}'
docker inspect local-video-downloader-app-1 --format '{{.HostConfig.RestartPolicy.Name}}'
docker port local-video-downloader-app-1
Invoke-RestMethod http://127.0.0.1:34567/health
```

Expected: bind host trỏ đúng thư mục thật vào `/library`, restart policy là
`unless-stopped`, chỉ expose `127.0.0.1:34567` và health trả `status=ok`.

- [x] **Step 5: Live smoke Instagram `/p/`**

Dùng URL:

```text
https://www.instagram.com/p/DT9-OHYE-In/
```

Thực hiện:

1. Prepare và chờ video thật phát được trong preview.
2. Lưu bản `9:16 crop` với focus lệch khỏi giữa.
3. Dán lại link, xác nhận cảnh báo, lưu thêm bản `1:1 fit`.
4. Xác nhận `Bank/` có hai file/dòng riêng và database có cùng video ID với `copy_number` 1 và 2.
5. Chuyển một bản sang `Used/`, xác nhận bản còn lại vẫn ở `Bank/`.

- [x] **Step 6: Probe hai file đầu ra**

Lấy đúng hai path mới nhất từ SQLite rồi probe từng file, không dùng glob:

```powershell
$videoPaths = .venv\Scripts\python.exe -c "import sqlite3; p='file:C:/Workspaces/video/_downloaded/.downloader/library.db?mode=ro'; c=sqlite3.connect(p, uri=True); print('\n'.join(r[0] for r in c.execute('SELECT file_path FROM videos WHERE platform=? AND platform_video_id=? AND status IN (?,?) ORDER BY copy_number DESC LIMIT 2', ('instagram','DT9-OHYE-In','bank','used')) if r[0]))"
foreach ($videoPath in $videoPaths) {
  $absoluteVideoPath = Join-Path 'C:\Workspaces\video\_downloaded' $videoPath
  ffprobe -v error -show_entries format=format_name:stream=codec_type,codec_name,width,height,pix_fmt -of json -- $absoluteVideoPath
}
```

Expected:

- `9:16`: width/height đúng `9/16`, không vượt `1080x1920`.
- `1:1`: width bằng height, không vượt `1080x1080`.
- Cả hai: MP4, H.264, `yuv420p`, AAC và có audio stream.

Expected: `$videoPaths.Count` bằng `2`; cả hai path được lấy từ database và nằm dưới
`Bank/` hoặc `Used/`.

- [x] **Step 7: Regression ba nền tảng**

Kiểm tra một lượt prepare/preview/cancel hoặc finalize với các URL đã ghi nhận:

```text
TikTok:   https://www.tiktok.com/@zee_styledit_/video/7675417576897252639
Instagram Reel: https://www.instagram.com/reel/CDUMkliABpa/
YouTube:  https://www.youtube.com/shorts/18NGQq7p3LY
```

Nếu TikTok gặp JS challenge bên ngoài, ghi nguyên error vào live-smoke; không thêm cookie, proxy, login hoặc dịch vụ tải phụ.

- [x] **Step 8: Kiểm tra UI desktop và mobile**

Tại `http://127.0.0.1:34567`:

- Desktop: preview không tràn panel, native controls dùng được, drag không che 52px controls.
- Cửa sổ hẹp khoảng `390x844`: ratio/mode xếp một cột, video không tràn ngang.
- Keyboard: Tab tới drag surface, Arrow/Shift+Arrow đổi focus, Escape vẫn đóng dialogs cũ.
- Console: không có error/warning do code ứng dụng.

- [ ] **Step 9a: Nghiệm thu Folder picker thật**

**Folder picker:** chạy một bản sao tạm của project với `setup.ps1 -SkipDocker
-SkipBrowser`, không dùng `-LibraryRoot`, để hộp `FolderBrowserDialog` thật xuất
hiện. Người dùng chọn một thư mục test rỗng; xác nhận script nhận đúng path, tạo
`.env` trong bản sao tạm và không thay đổi deployment production. Dọn bản sao/thư
mục test sau khi đã ghi bằng chứng.

- Kết quả lượt Computer Use thứ hai ngày 2026-08-25: **BLOCKED**. Git archive của
  HEAD `24cbaa8` chạy đúng lệnh và chờ dialog, nhưng `list_apps()`/`list_windows()`
  không trả `FolderBrowserDialog` kể cả sau retry và một lần reinitialize. Không
  dùng handle/tọa độ suy đoán; process và temp root đã dọn, production không đổi.

- [ ] **Step 9b: Nghiệm thu sau đăng nhập Windows thật**

Chỉ thực hiện khi người dùng đồng ý sign out/restart. Xác
nhận Docker Desktop tự khởi động sau đăng nhập, container
`local-video-downloader-app-1` tự về `healthy` nhờ `restart: unless-stopped`, URL
`http://127.0.0.1:34567` trả health `200` mà không chạy lệnh start/up thủ công.

Nếu chưa có ủy quyền sign out/restart, Step 9b vẫn mở và cần người dùng cho phép.
Step 9a vẫn pending độc lập vì Computer Use không target được dialog; không suy
diễn từ kiểm tra restart Docker Desktop đã có.

- [x] **Step 10: Ghi bằng chứng và đánh dấu acceptance**

Cập nhật `docs/live-smoke-2026-08-24.md` với URL, preview state, hai record ID/copy number, file path, ffprobe output tóm tắt, Bank/Used move và container health. Đánh dấu các checkbox Phase 7 trong mục 3 và mục này dựa trên bằng chứng thực tế, không dựa trên cấu hình dự kiến.

**Bằng chứng thực tế 2026-08-25:**

- Automated: `523 passed, 13 skipped, 1 warning` trong `118.14s`; final
  pre-commit lặp lại cùng count trong `130.27s`;
  `compileall`, `pip check`, `node --check` và `git diff --check` exit `0`.
  Docker system/bind chạy với `RUN_DOCKER_TESTS=1`: `2 passed`; image build exit
  `0`.
- Production project `local-video-downloader`: container
  `local-video-downloader-app-1` healthy; bind
  `C:/Workspaces/video/_downloaded:/library:rw`; restart `unless-stopped`; port
  duy nhất `127.0.0.1:34567 -> 8000`; health HTTP `200`, `status=ok`.
- Baseline thư viện có record 1 `DMjtH-2pTln`, không có `DT9-OHYE-In`. Sau live
  smoke có đúng record 2/copy 1 ở
  `Bank/instagram_DT9-OHYE-In_Video by say_hey_meowverse__lvdl_2c32fb41b2c64b579cc67611afbcf3ab.mp4`
  và record 3/copy 2 ở
  `Used/instagram_DT9-OHYE-In_Video by say_hey_meowverse__lvdl_59ef9e3fafa24a05a3092d33f01f9ea2.mp4`.
- Record 2 là `9:16 crop` focus cuối `0%,50%`: MP4, H.264 High `yuv420p`
  `1080x1920`, AAC HE-AAC stereo 44.1 kHz, `21,084,590` byte. Record 3 là
  `1:1 fit`: MP4, H.264 High `yuv420p` `1080x1080`, AAC HE-AAC stereo 44.1 kHz,
  `10,720,962` byte. Cả hai duration `43.004` giây.
- Preview nguồn thật đạt `readyState=4`; duplicate hiện đúng một confirm; Arrow,
  Shift+Arrow và drag thay đổi focus; drag chừa đúng `52px` native controls.
  Mobile `390x844` không tràn ngang, ratio/mode một cột; console `0` warning/error.
- Instagram Reel `CDUMkliABpa` preview/play/cancel pass. TikTok
  `7675417576897252639` gặp `Unable to extract universal data for rehydration`;
  YouTube `18NGQq7p3LY` gặp `Sign in to confirm you’re not a bot`. Không thêm
  cookie, login, proxy, retry production hoặc fallback bên thứ ba.
- Folder picker đã thử lần thứ hai trên Git archive HEAD `24cbaa8` trong `%TEMP%`.
  Setup không nhận `-LibraryRoot`, tiếp tục chờ dialog và không tạo `.env`, nhưng
  Computer Use không trả common dialog trong `list_apps()`/`list_windows()` kể cả
  sau retry và reinitialize. Process/thư mục tạm đã dọn; `.env`, DB, file
  `Bank`/`Used`, container và Host probes production không đổi. Step 9a vẫn mở.
- Không có ủy quyền sign out/restart Windows, nên Step 9b vẫn mở và cần người dùng
  cho phép; không suy diễn từ Docker Desktop restart đã có.

- [x] **Step 11: Commit tài liệu nghiệm thu**

```powershell
git add README.md docs/live-smoke-2026-08-24.md implementation_plan.md
git commit -m "docs: record preview framing verification"
git status --short
```

Expected: commit tài liệu thành công và working tree sạch.

- [x] **Step 12: Review đặc tả và chất lượng toàn repository**

Sau khi Task 10 implementer tự review và commit, chạy hai cổng theo đúng thứ tự:

1. Review đặc tả đối chiếu từng mục trong design, tiêu chí nghiệm thu và phạm vi
   không hỗ trợ; không chấp nhận thiếu Instagram `/p/`, preview thật, framing,
   duplicate confirmation hoặc localhost-only.
2. Review chất lượng toàn repository tập trung vào data loss, path containment,
   preview cleanup, race singleton/multi-tab, Docker rollback/recreate và thiếu test.

Critical/Important phải quay lại đúng implementer Task 10, sửa và re-review. Minor
được ghi rõ vào tracker nếu không ảnh hưởng nghiệm thu và không nên mở rộng scope.

Kết quả:

- Review đặc tả `0e2b2c2`: đạt; Minor nhãn README đã được đóng.
- Quality review `0e2b2c2`: 2 Important và 4 Minor; toàn bộ sửa tại `7710f94`.
- Quality re-review `7710f94`: đạt, không còn finding.
- Final whole-repository review phát hiện một Important DNS rebinding vì server
  nhận `Host` tùy ý. Regression RED `f240b14` và fix `465f148` thêm global
  `TrustedHostMiddleware`, allow đúng `127.0.0.1`, `localhost`, `testserver`.
- Spec re-review và final whole-repository re-review trên `465f148`: đạt, không còn
  Critical/Important. Hostile/LAN host trả `400` trước handler; local host, Docker
  health và TestClient vẫn hoạt động.
- Residual Minor ngoài acceptance: concurrent multi-tab ownership và storage đọc
  được nhưng không ghi được. Tracker note stale được sửa trong commit này.
- Step 13 final verification đã chạy trên `f817f20`; Task 10 hoàn tất với concerns.

- [x] **Step 13: Verification-before-completion trên commit cuối**

Chạy mới hoàn toàn, không dùng kết quả từ trước commit tài liệu hoặc review fix:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
docker compose -p local-video-downloader build app
docker compose -p local-video-downloader up -d --wait --wait-timeout 120
Invoke-RestMethod http://127.0.0.1:34567/health
git diff --check
git status --short --branch
```

Expected: test/build/health/checks đều thành công; deployment thật hoạt động tại
`127.0.0.1:34567`; working tree sạch; mọi checkbox chỉ được đánh dấu bằng bằng
chứng mới từ chính commit cuối.

Kết quả thực tế trên `f817f20`:

```text
full suite: 531 passed, 13 skipped, 1 warning có sẵn
Docker system/bind tests: 2 passed
compileall, pip check, Node syntax, git diff --check: pass
Docker build + recreate --wait: pass; container healthy
mount: C:/Workspaces/video/_downloaded:/library:rw
restart policy: unless-stopped
port: 127.0.0.1:34567 -> 8000/tcp
GET /health: 200 status=ok
GET /api/settings với local Host: 200
GET /api/settings với Host attacker.example: 400
DB SHA-256: 7D912D7220CEBC1B5AFF906FEC77C3867B579DC1D6A532C102AF8C83AD2EB57A
DB rows: 3; record 2 vẫn bank, record 3 vẫn used
working tree: clean
```

- [ ] **Step 14: Hoàn tất nhánh phát triển**

Sau khi mọi kiểm tra đạt, dùng workflow `superpowers:finishing-a-development-branch`:

1. Xác định base branch và trạng thái worktree.
2. Trình bày bốn lựa chọn: merge local, push/PR, giữ nguyên nhánh hoặc discard.
3. Không merge, push, xóa nhánh hoặc xóa worktree khi chưa có lựa chọn rõ ràng từ
   người dùng.
4. Nếu merge local, chạy lại test trên kết quả merge trước khi dọn worktree.

### Task 11: Khôi phục live TikTok và YouTube công khai

**Trạng thái:** Hoàn tất với external blocker ngày 2026-08-25. Phân loại chính xác:
**IP/bot/JS challenge**. Không có production change; YouTube đạt live acceptance,
nhưng cả năm TikTok fail API preview và không candidate nào đạt live
preview/play/cancel. Step 8 và acceptance tổng hợp ba nền tảng vẫn blocked.

**Files có thể thay đổi nếu root cause yêu cầu:**
- Modify: `pyproject.toml`
- Modify: `requirements.lock`
- Modify: `app/downloader.py`
- Modify: `tests/test_downloader.py`
- Modify: `README.md`
- Modify: `docs/live-smoke-2026-08-24.md`
- Modify: `implementation_plan.md`

- [x] **Step 1: Cố định baseline và bảo vệ thư viện thật**

Ghi trước:

```powershell
.venv\Scripts\python.exe -c "import yt_dlp; print(yt_dlp.version.__version__)"
docker exec local-video-downloader-app-1 python -c "import yt_dlp; print(yt_dlp.version.__version__)"
Get-FileHash -Algorithm SHA256 'C:\Workspaces\video\_downloaded\.downloader\library.db'
.venv\Scripts\python.exe -c "import sqlite3; p=r'C:\Workspaces\video\_downloaded\.downloader\library.db'; c=sqlite3.connect(f'file:{p}?mode=ro', uri=True); print(c.execute('select count(*) from videos').fetchone()[0])"
```

Expected baseline: host/container `yt-dlp 2026.08.19`, DB hash và row count không
đổi trong các metadata/preview-cancel probes. Không finalize video chỉ để chẩn đoán.

Kết quả: host `.venv` và container đều `2026.08.19`; production healthy tại
`127.0.0.1:34567`. DB trước/sau cùng SHA-256
`7d912d7220cebc1b5aff906fec77c3867b579dc1d6a532c102af8c83ad2eb57a`,
đúng 3 row (`bank=2`, `used=1`); temp trống và không có managed file mới.

- [x] **Step 2: Tái hiện qua ba ranh giới**

Với từng URL, lưu exit code và error nguyên văn ở cả ba lớp:

```text
1. yt-dlp API/CLI trực tiếp trong container với metadata-only, noplaylist.
2. Downloader service hiện có trong Python, không đi qua browser.
3. POST /api/previews rồi poll đến preview_ready/failed; cancel nếu ready.
```

TikTok matrix:

```text
https://www.tiktok.com/@leenabhushan/video/6748451240264420610
https://www.tiktok.com/@pokemonlife22/video/7059698374567611694
https://www.tiktok.com/@_le_cannibale_/video/7139980461132074283
https://www.tiktok.com/@zee_styledit_/video/7675417576897252639
https://www.tiktok.com/@tntsportsfootball/video/7674666675052104982
```

YouTube matrix:

```text
https://www.youtube.com/shorts/BGQWPY4IigY
https://www.youtube.com/shorts/18NGQq7p3LY
https://www.youtube.com/watch?v=dQw4w9WgXcQ
```

Kết quả đầy đủ được ghi trong `docs/live-smoke-2026-08-24.md`. TikTok
`7059698374567611694` đạt direct và Python app metadata; bốn candidate còn lại
fail bằng rehydration/IP signature. Cả năm API TikTok fail ở metadata/checking và
được cancel. Ba YouTube đạt direct+app+`preview_ready` rồi cancel.

- [x] **Step 3: Kiểm tra URL-specific trước khi đổi code**

Nếu có ít nhất một URL mỗi nền tảng đạt trực tiếp và qua app, root cause là candidate
smoke cũ hoặc video-specific restriction. Không đổi dependency/downloader; cập nhật
live-smoke dùng URL public đạt, rồi chạy preview/play/cancel end-to-end.

Nếu mọi URL của một nền tảng thất bại cùng signature, chuyển Step 4.

Kết quả: một metadata success không đủ thỏa nhánh URL-specific vì chính candidate
đó fail challenge ở request sau và không có TikTok nào đạt live preview/play/cancel.
Chuyển sang external challenge classification; không đổi production code hoặc pin.

- [x] **Step 4: Kiểm tra dependency/runtime có bằng chứng**

Run:

```powershell
.venv\Scripts\python.exe -m pip index versions yt-dlp
docker exec local-video-downloader-app-1 yt-dlp --version
docker exec local-video-downloader-app-1 yt-dlp --verbose --skip-download --no-playlist <URL>
```

Đối chiếu verbose output để xác định extractor version, JS runtime warning, HTTP
status/challenge và extractor-specific message. Chỉ bump version nếu có release
mới hơn `2026.08.19` và probe tạm trong container/bản sao venv chứng minh URL thất
bại chuyển thành metadata success mà không cookie/login/proxy.

Kết quả: representative verbose probes xác nhận yt-dlp stable `2026.08.19` build
`594bd50c2`, TikTok native JS challenge/rehydration response và YouTube pass dù
không có JS runtime. Không chạy `pip index` hoặc disposable upgrade: một TikTok
vẫn từng đạt metadata trên version hiện tại và không có probe chứng minh newer
release sửa được live preview.

- [x] **Step 5: Kiểm tra app-option mismatch bằng test tối thiểu**

So sánh option hiện có trong `app/downloader.py` với direct probe thành công. Chỉ
khi một option chính thức, không chứa credential và không nới playlist/private scope
là khác biệt quyết định, viết RED test trong `tests/test_downloader.py` assert option
đó được truyền cho metadata lẫn download client; sau đó implement tối thiểu.

Không thêm random User-Agent/header, undocumented extractor args hoặc retry loop khi
chưa có một-variable probe chứng minh chúng là root cause.

Kết quả: direct và app đều đạt cùng candidate, nên không có app-option mismatch;
không tạo RED test hoặc speculative option.

- [x] **Step 6: Phân loại kết quả và chọn đúng nhánh**

```text
URL-specific success     -> đổi candidate smoke, không đổi production code.
Upstream version fixes   -> bump cùng version ở pyproject + requirements.lock.
App option mismatch      -> RED/GREEN test + minimal downloader option.
IP/bot/JS challenge      -> không code workaround; ghi exact evidence và external blocker.
Private/removed content  -> thay URL public hợp lệ, không mở scope login/cookie.
```

Kết quả chính xác: `IP/bot/JS challenge`.

- [x] **Step 7: Verification và commit nếu có production change**

Run:

```powershell
.venv\Scripts\python.exe -m pytest tests/test_downloader.py tests/test_jobs.py tests/test_api.py -q
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
git diff --check
docker compose -p local-video-downloader build app
docker compose -p local-video-downloader up -d --wait --wait-timeout 120
```

Commit test và fix riêng khi TDD tạo production code. Nếu chỉ đổi candidate/docs,
commit một scoped docs evidence commit.

Kết quả: không có production change, nên không rebuild/recreate hoặc chạy full
suite chỉ để xác nhận docs. Chạy scoped docs checks và tạo một evidence commit.

- [ ] **Step 8: Live acceptance TikTok và YouTube**

Với một URL public đạt của từng nền tảng:

1. Prepare đến `preview_ready`.
2. Video thật có `readyState >= 2`, play làm `currentTime > 0`.
3. Cancel preview; không tạo DB record/file mới.
4. Xác nhận library DB hash/row count giữ nguyên.

Chỉ đánh dấu acceptance cả ba nền tảng khi TikTok, Instagram và YouTube cùng có
bằng chứng live trên image/deployment hiện tại.

Kết quả: YouTube `18NGQq7p3LY` đạt `preview_ready`, video `readyState=4`,
`currentTime=0.887185`, cancel và `record_id=null`. TikTok
`7059698374567611694` fail lại ở metadata với rehydration signature và được
cancel; Step 8 giữ unchecked, không tuyên bố pass.

- [x] **Step 9: Review đặc tả rồi review chất lượng**

Implementer commit xong mới review đặc tả trước. Critical/Important quay lại đúng
implementer, sửa và re-review; chỉ sau spec approval mới chạy quality review.

Kết quả: spec review trên `638de9f` trả 2 Important: classification sai và tracker
đóng sớm. Commit `0c06d0e` sửa hai finding; controller spec re-review **APPROVED**.
Controller quality review **APPROVED** với một Minor về historical YouTube candidate
count; Minor được sửa trong commit docs cuối của Task 11.

- [x] **Step 10: Cập nhật tracker và quyết định tiếp tục**

Ghi URL, version, verbose signature, app stage, preview/play/cancel, DB hash/row
count và review verdict vào `docs/live-smoke-2026-08-24.md` cùng tracker. Nếu kết
luận external blocker, không đánh dấu acceptance pass và không thêm workaround ngoài
scope; giữ nhánh để thử lại khi platform/upstream thay đổi.

Kết quả: tracker và live-smoke ghi exact evidence, classification
`IP/bot/JS challenge`, hai review APPROVED và trạng thái Task 11 hoàn tất với
external blocker. Step 8/TikTok live vẫn unchecked; không tuyên bố acceptance tổng
hợp ba nền tảng pass.

### Task 12: Kiểm chứng và áp dụng browser impersonation riêng cho TikTok

**Trạng thái:** Hoàn tất với external blocker. Đã chạy đủ 30/30 paired metadata
probe trên cùng container/image. Không candidate nào đạt impersonate success
`>=2/3`, nên decision gate FAIL trước production/TDD branch. `app/downloader.py`,
`tests/test_downloader.py`, dependency locks và live deployment behavior không đổi.
Spec re-review và quality review đều APPROVED sau commit evidence `7b23db1` và raw
stdout correction `a0b9a17`.

**Mục tiêu:** Xác định bằng bằng chứng lặp lại liệu browser impersonation chính thức
của `yt-dlp` có khôi phục TikTok public metadata và preview hay không. Chỉ khi đạt
decision gate mới thêm `ImpersonateTarget.from_str("chrome")` riêng cho TikTok ở cả hai giai đoạn;
Instagram và YouTube phải giữ nguyên option hiện tại.

**Không mở rộng phạm vi:**

- Không cookie từ trình duyệt, đăng nhập, proxy, VPN, dịch vụ tải phụ hoặc scrape
  website bên thứ ba.
- Không random User-Agent/header, extractor arg không có tài liệu hoặc retry loop.
- Không bump `yt-dlp`/`curl-cffi` trong cùng thử nghiệm; như vậy mới giữ đúng một biến.
- Không finalize video trong quá trình chẩn đoán; mọi preview thành công phải cancel.
- Không thêm setting/toggle UI cho impersonation; đây là chi tiết nội bộ của TikTok.

**Files:**

- Modify nếu decision gate đạt: `app/downloader.py`
- Test nếu decision gate đạt: `tests/test_downloader.py`
- Verify existing dependency contract: `tests/test_runtime_dependencies.py`
- Modify: `docs/live-smoke-2026-08-24.md`
- Modify: `implementation_plan.md`
- Không đổi dự kiến: `pyproject.toml`, `requirements.lock`, UI, database và API schema

**Kết quả thực thi:** host/container cùng `yt-dlp 2026.08.19`, `curl-cffi 0.16.0`
và cùng danh sách Chrome/Safari/Firefox/Edge/Tor targets từ `curl_cffi`; Python
preflight trả `ImpersonateTarget chrome`. Container healthy, restart
`unless-stopped`, port chỉ `127.0.0.1:34567`, bind đúng
`C:/Workspaces/video/_downloaded:/library:rw`. Database trước/sau giữ SHA-256
`7D912D7220CEBC1B5AFF906FEC77C3867B579DC1D6A532C102AF8C83AD2EB57A`, `3`
row (`bank=2`, `used=1`), ba file managed giữ nguyên và temp trống.

| Candidate | Baseline challenge fail | Impersonate success | Kết luận |
| --- | ---: | ---: | --- |
| `6748451240264420610` | 3/3 | 0/3 | Không qualify |
| `7059698374567611694` | 3/3 | 1/3 | Không qualify |
| `7139980461132074283` | 3/3 | 0/3 | Không qualify |
| `7675417576897252639` | 2/3 | 1/3 | Không qualify |
| `7674666675052104982` | 3/3 | 1/3 | Không qualify |

Điều kiện 1 PASS, điều kiện 2 FAIL, điều kiện 3 không có regression trên một
baseline ổn định, và điều kiện 4 không được chạy vì không có qualifying candidate.
Exact 30 call records nằm trong `docs/live-smoke-2026-08-24.md`; bốn complete
success stdout records được giữ nguyên tại Git-tracked raw transcript
`docs/task12-tiktok-impersonation-success-stdout-2026-08-25.log`. Success đơn lẻ
xuất hiện ở cả baseline và impersonate, nên bằng chứng phù hợp external response
challenge biến động, không chứng minh tác dụng ổn định của option.

- [x] **Step 1: Cố định baseline và bảo vệ thư viện production**

Chạy trước mọi probe:

```powershell
$task12Db = 'C:\Workspaces\video\_downloaded\.downloader\library.db'
$task12BeforeHash = (Get-FileHash -Algorithm SHA256 $task12Db).Hash
$task12BeforeRows = .venv\Scripts\python.exe -c "import sqlite3; p=r'C:\Workspaces\video\_downloaded\.downloader\library.db'; c=sqlite3.connect(f'file:{p}?mode=ro', uri=True); print(c.execute('select count(*) from videos').fetchone()[0])"

.venv\Scripts\python.exe -c "import curl_cffi, yt_dlp; print('curl-cffi', curl_cffi.__version__); print('yt-dlp', yt_dlp.version.__version__)"
docker exec local-video-downloader-app-1 python -c "import curl_cffi, yt_dlp; print('curl-cffi', curl_cffi.__version__); print('yt-dlp', yt_dlp.version.__version__)"
docker exec local-video-downloader-app-1 yt-dlp --list-impersonate-targets
docker exec local-video-downloader-app-1 python -c "import yt_dlp; from yt_dlp.networking.impersonate import ImpersonateTarget; t=ImpersonateTarget.from_str('chrome'); c=yt_dlp.YoutubeDL({'quiet': True, 'impersonate': t}); print(type(c.params['impersonate']).__name__, str(c.params['impersonate'])); c.close()"
docker inspect local-video-downloader-app-1 --format '{{.State.Health.Status}}|{{.HostConfig.RestartPolicy.Name}}'
Invoke-RestMethod http://127.0.0.1:34567/health
```

Expected:

- Host và container cùng `curl-cffi 0.16.0`, `yt-dlp 2026.08.19`.
- Danh sách target có Chrome do `curl_cffi` cung cấp; Python preflight in
  `ImpersonateTarget chrome`. Không truyền chuỗi `"chrome"` trực tiếp vào Python
  API vì `yt-dlp 2026.08.19` yêu cầu một `ImpersonateTarget` thực.
- Container `healthy`, restart `unless-stopped`, health trả `status=ok`.
- Ghi `$task12BeforeHash` và `$task12BeforeRows` vào live-smoke; baseline hiện biết
  là hash `7D912D...57A`, `3` row nhưng phải đọc mới, không hard-code để kết luận.

- [x] **Step 2: Chạy paired metadata probe chỉ thay đổi `--impersonate chrome`**

Dùng cùng image/container, cùng URL, cùng option và xen kẽ thứ tự hai mode để giảm
sai lệch do thời điểm. Chạy ba vòng cho mỗi candidate:

```text
https://www.tiktok.com/@leenabhushan/video/6748451240264420610
https://www.tiktok.com/@pokemonlife22/video/7059698374567611694
https://www.tiktok.com/@_le_cannibale_/video/7139980461132074283
https://www.tiktok.com/@zee_styledit_/video/7675417576897252639
https://www.tiktok.com/@tntsportsfootball/video/7674666675052104982
```

Lệnh baseline:

```powershell
docker exec local-video-downloader-app-1 yt-dlp --skip-download --no-playlist --no-warnings --print '%(id)s|%(extractor_key)s|%(title)s' '<URL>'
```

Lệnh đối chứng, chỉ thêm đúng một option:

```powershell
docker exec local-video-downloader-app-1 yt-dlp --skip-download --no-playlist --no-warnings --impersonate chrome --print '%(id)s|%(extractor_key)s|%(title)s' '<URL>'
```

Thứ tự bắt buộc:

```text
Vòng 1: baseline -> impersonate
Vòng 2: impersonate -> baseline
Vòng 3: baseline -> impersonate
```

Với từng lần gọi, ghi `URL`, vòng, mode, exit code, video ID nếu thành công và
error cuối nếu thất bại. Giữ nguyên các signature như `Unable to extract universal
data for rehydration` hoặc `Your IP address is blocked from accessing this post`;
không gom mọi lỗi thành một nhãn chung trước khi review.

- [x] **Step 3: Áp dụng decision gate trước khi chạm production code**

Chỉ coi impersonation có bằng chứng nhân quả đủ mạnh khi đồng thời đạt:

```text
1. Ít nhất 2 candidate có baseline fail challenge >= 2/3 lần.
2. Chính các candidate đó có impersonate metadata success >= 2/3 lần.
3. Không có candidate public đang baseline ổn định nhưng impersonate làm fail >= 2/3.
4. Ít nhất 1 candidate đạt download media thật bằng impersonate và ffprobe đọc được.
```

Probe media thật vào thư mục tạm ngoài library/database:

```powershell
$task12ProbeRoot = Join-Path $env:TEMP 'local-video-downloader-task12'
New-Item -ItemType Directory -Force $task12ProbeRoot | Out-Null
docker run --rm --mount "type=bind,source=$task12ProbeRoot,target=/probe" local-video-downloader-app yt-dlp --no-playlist --impersonate chrome -f 'bv*+ba/b' --merge-output-format mp4 -o '/probe/%(id)s.%(ext)s' '<QUALIFYING_URL>'
$task12ProbeFile = Get-ChildItem -File $task12ProbeRoot | Select-Object -First 1
ffprobe -v error -show_entries format=format_name,duration:stream=codec_type,codec_name,width,height -of json -- $task12ProbeFile.FullName
Remove-Item -LiteralPath $task12ProbeRoot -Recurse -Force
```

Expected: đúng một media file có video stream và audio stream. Xóa thư mục probe
sau khi đã ghi evidence; đây không phải file thư viện và không được import.

**Nhánh dừng:** nếu không đạt đủ bốn điều kiện, không sửa `app/downloader.py`, không
viết RED test giả định một behavior chưa được chứng minh. Cập nhật live-smoke và
tracker với ma trận, giữ classification external blocker, commit docs evidence rồi
chuyển thẳng Step 10 và Step 11 để review kết luận no-change.

- [ ] **Step 4: Viết RED tests cho option TikTok ở metadata và download client**

Chỉ thực hiện Step 4-9 nếu Step 3 đạt. Thêm các test tập trung vào
`tests/test_downloader.py`, dùng fake client hiện có để không gọi mạng:

```python
from yt_dlp.networking.impersonate import ImpersonateTarget
```

```python
def test_extract_metadata_impersonates_only_tiktok_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class Client:
        def __init__(self, options: dict[str, object]) -> None:
            captured.update(options)
            self.cookiejar: list[object] = []

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            assert url == "https://www.tiktok.com/@creator/video/123"
            assert download is False
            return {"extractor": "tiktok", "id": "123", "title": "Clip"}

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    extract_metadata("https://www.tiktok.com/@creator/video/123")

    target = captured["impersonate"]
    assert isinstance(target, ImpersonateTarget)
    assert str(target) == "chrome"
```

```python
def test_download_media_impersonates_tiktok_requests(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    class Client:
        def __init__(self, options: dict[str, object]) -> None:
            captured.update(options)

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def process_ie_result(
            self, info: dict[str, object], *, download: bool
        ) -> dict[str, object]:
            assert download is True
            (tmp_path / "job" / "123.mp4").write_bytes(b"media")
            return info

    download_media(
        "https://www.tiktok.com/@creator/video/123",
        tmp_path / "job",
        info={"extractor": "tiktok", "id": "123", "title": "Clip"},
        client_factory=Client,
    )

    target = captured["impersonate"]
    assert isinstance(target, ImpersonateTarget)
    assert str(target) == "chrome"
```

Bổ sung vào các test YouTube/Instagram đang capture options:

```python
assert "impersonate" not in captured
```

Chạy RED:

```powershell
.venv\Scripts\python.exe -m pytest tests/test_downloader.py -k 'impersonate or options' -q
```

Expected: hai test TikTok fail vì thiếu key `impersonate`; các assertion
Instagram/YouTube vẫn pass. Commit riêng RED tests:

```powershell
git add tests/test_downloader.py
git commit -m "test: require TikTok request impersonation"
```

- [ ] **Step 5: Implement helper tối thiểu và dùng chung ở hai client**

Trong `app/downloader.py`, reuse classifier hiện có và kiểu target chính thức của
`yt-dlp`; không thêm dependency hoặc config mới:

```python
from app.platforms import UnsupportedUrlError, classify_url
from yt_dlp.networking.impersonate import ImpersonateTarget


def _request_options(url: str) -> dict[str, Any]:
    options: dict[str, Any] = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    try:
        platform = classify_url(url).platform
    except UnsupportedUrlError:
        return options
    if platform == "tiktok":
        options["impersonate"] = ImpersonateTarget.from_str("chrome")
    return options
```

Metadata client:

```python
with yt_dlp.YoutubeDL(_request_options(url)) as client:
```

Download client:

```python
options = _request_options(url)
options.update(
    {
        "format": select_download_formats,
        "outtmpl": str(job_dir / "%(id)s.%(ext)s"),
        "progress_hooks": [progress_hook] if progress_hook else [],
        "postprocessor_hooks": [postprocessor_hook] if postprocessor_hook else [],
    }
)
```

Không hard-code target version như `Chrome-145:Macos-26`; target client-only
`ImpersonateTarget(client="chrome")` cho phép `yt-dlp` chọn target Chrome có sẵn từ
dependency đã pin. Không thay format selector, cookie handoff, playlist guard hoặc
error mapping.

- [ ] **Step 6: Chạy GREEN và regression downloader**

```powershell
.venv\Scripts\python.exe -m pytest tests/test_downloader.py tests/test_runtime_dependencies.py -q
.venv\Scripts\python.exe -m pytest tests/test_catalog.py tests/test_jobs.py tests/test_api.py -q
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
git diff --check
```

Expected: toàn bộ pass; không thay lock file. Commit production fix riêng:

```powershell
git add app/downloader.py
git commit -m "fix: impersonate TikTok downloader requests"
```

- [ ] **Step 7: Rebuild Docker và kiểm tra live TikTok preview/play/cancel**

```powershell
docker compose -p local-video-downloader build app
docker compose -p local-video-downloader up -d --wait --wait-timeout 120
docker exec local-video-downloader-app-1 python -c "from app.downloader import _request_options; o=_request_options('https://www.tiktok.com/@creator/video/123'); print(type(o['impersonate']).__name__, str(o['impersonate']))"
Invoke-RestMethod http://127.0.0.1:34567/health
```

Expected helper trong image in `ImpersonateTarget chrome`; container healthy.
Tại `http://127.0.0.1:34567`, dùng ít nhất hai candidate đã qualify ở Step 3:

1. Dán URL và prepare đến `preview_ready`.
2. Xác nhận video thật có `readyState >= 2`.
3. Play và xác nhận `currentTime > 0`.
4. Cancel; không finalize.
5. Lặp lại mỗi candidate ít nhất hai lần để tránh ghi nhận một success ngẫu nhiên.
6. Ghi exact failure nếu một vòng không đạt; không chỉ ghi tỷ lệ pass tổng hợp.

- [ ] **Step 8: Regression Instagram/YouTube và bảo toàn dữ liệu**

Chạy preview/play/cancel một Instagram Reel hoặc `/p/` và một YouTube Short trên
cùng image. Sau mọi live probe:

```powershell
$task12AfterHash = (Get-FileHash -Algorithm SHA256 $task12Db).Hash
$task12AfterRows = .venv\Scripts\python.exe -c "import sqlite3; p=r'C:\Workspaces\video\_downloaded\.downloader\library.db'; c=sqlite3.connect(f'file:{p}?mode=ro', uri=True); print(c.execute('select count(*) from videos').fetchone()[0])"
$task12AfterHash -eq $task12BeforeHash
$task12AfterRows -eq $task12BeforeRows
Get-ChildItem 'C:\Workspaces\video\_downloaded\.downloader\tmp' -Force
docker inspect local-video-downloader-app-1 --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}{{json .NetworkSettings.Ports}}'
```

Expected:

- Instagram và YouTube vẫn preview/play/cancel thành công.
- DB hash và row count không đổi; không có file Bank/Used mới.
- Temp không còn session vừa cancel.
- Mount vẫn `C:/Workspaces/video/_downloaded -> /library` và port chỉ publish trên
  `127.0.0.1:34567`.

- [ ] **Step 9: Full verification trên commit production cuối**

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall -q app tests
.venv\Scripts\python.exe -m pip check
node --check app/static/app.js
$env:RUN_DOCKER_TESTS='1'
.venv\Scripts\python.exe -m pytest tests/test_docker_system.py tests/test_docker_bind_mount.py -q
Remove-Item Env:RUN_DOCKER_TESTS
docker compose -p local-video-downloader build app
docker compose -p local-video-downloader up -d --wait --wait-timeout 120
Invoke-WebRequest http://127.0.0.1:34567/api/settings -Headers @{Host='127.0.0.1:34567'}
Invoke-WebRequest http://127.0.0.1:34567/api/settings -Headers @{Host='attacker.example'} -SkipHttpErrorCheck
git diff --check
git status --short --branch
```

Expected: full suite ít nhất giữ baseline `531 passed, 13 skipped`; Docker tests,
build, health và localhost Host pass; hostile Host vẫn `400`; working tree chỉ còn
docs/tracker chưa commit.

- [x] **Step 10: Cập nhật bằng chứng và tracker bằng kết quả thật**

Cập nhật `docs/live-smoke-2026-08-24.md` và task này với:

- Phiên bản host/container, danh sách target liên quan và DB baseline.
- Bảng 5 candidate x 3 vòng x 2 mode, exact exit/error.
- Decision gate pass/fail và lý do định lượng.
- Nếu có code: commit RED, commit GREEN, test counts, image ID, live
  preview/play/cancel TikTok/Instagram/YouTube và DB/temp invariant.
- Nếu no-change: ghi rõ production không đổi và TikTok vẫn là external blocker.

Chỉ khi TikTok live đạt Step 7 mới được đánh dấu lại:

- Task 11 Step 8.
- Tiêu chí live smoke TikTok hiện tại.
- Acceptance tổng hợp ba nền tảng.

Commit docs/tracker riêng:

```powershell
git add docs/live-smoke-2026-08-24.md implementation_plan.md
git commit -m "docs: record TikTok impersonation verification"
```

- [x] **Step 11: Review đặc tả rồi review chất lượng**

Thực hiện tuần tự theo Subagent-Driven Development:

1. Fresh implementer của Task 12 tự kiểm tra diff và commit.
2. Spec reviewer đối chiếu decision gate, TikTok-only scope, hai client metadata /
   download, no-login/no-proxy và tiêu chí không mutate library.
3. Critical/Important quay lại đúng implementer Task 12; sửa, test, commit và spec
   re-review đến APPROVED.
4. Chỉ sau spec approval mới chạy quality review, tập trung vào URL classification,
   option leakage sang Instagram/YouTube, target availability, cookie handoff,
   download format và thiếu cleanup.
5. Critical/Important quality finding quay lại cùng implementer rồi re-review.
6. Minor chỉ để lại khi không ảnh hưởng acceptance và được ghi rõ trong tracker.

Kết quả: spec review chạy trước và phát hiện một Important vì ba title stdout dài
trông như bị cắt bằng `...`. Implementer khôi phục raw stdout từ tool chunks cũ,
commit Git-tracked raw log tại `a0b9a17`, rồi spec re-review APPROVED. Quality
review sau đó APPROVED, không có finding.

- [x] **Step 12: Chốt trạng thái Task 12 và điều kiện đóng nhánh**

Task 12 chỉ được đánh dấu một trong hai trạng thái trung thực:

```text
Hoàn tất                 -> decision gate đạt, TDD fix đã merge vào nhánh,
                            TikTok preview/play/cancel lặp lại đạt, reviews APPROVED.
Hoàn tất với external blocker -> decision gate không đạt hoặc live app vẫn fail,
                                 production không đổi/được revert bằng commit thường,
                                 reviews APPROVED cho kết luận no-change.
```

Kết quả cuối: **Hoàn tất với external blocker**. Decision gate FAIL, production,
tests và dependencies không đổi; exact probe evidence và raw stdout đã được hai
review phê duyệt. Task 11 Step 8, TikTok live và acceptance tổng hợp ba nền tảng
vẫn để mở.

Không dùng `git reset --hard`, không amend và không xóa bằng chứng probe. Chỉ sau
Task 12, hai review và verification cuối mới quay lại Task 10 Step 14 để dùng
`superpowers:finishing-a-development-branch`. FolderBrowserDialog vẫn bị chặn vì
Computer Use không target được dialog; đăng nhập Windows là acceptance thủ công
riêng vẫn cần người dùng cho phép sign out/restart.

## Task 13 - Bổ sung tỷ lệ 4:3 và 3:4

- [x] Thiết kế được duyệt: `docs/superpowers/specs/2026-08-25-add-4-3-3-4-ratios-design.md`.
- [x] Kế hoạch chi tiết: `docs/superpowers/plans/2026-08-25-add-4-3-3-4-ratios.md`.
- [x] Media/API/UI hỗ trợ `4:3` và `3:4` bằng TDD.
  - Media commit `cce6f62`: cap `1440x1080` / `1080x1440`, fit/crop và FFmpeg integration pass.
  - API commit `7c12cf9`: bốn tổ hợp tỷ lệ/mode mới pass, validation cũ giữ nguyên.
  - UI commit `9a243df`: options, preview aspect và finalize payload pass; toàn bộ UI tests pass.
- [x] Full regression và Docker verification pass.
  - Targeted media/API/UI regression pass.
  - Full suite: `545 passed, 13 skipped, 1 warning` trong `154.42s`.
  - `compileall`, `pip check`, JavaScript syntax và `git diff --check` đều pass.
  - Docker system/bind-mount tests: `2 passed`.
- [x] Localhost được rebuild và sẵn sàng cho người dùng test.
  - Image: `sha256:3561fa208d4bea594765a80b91de952c0ac4e1eee479409a6c8484ae837171ab`.
  - Health: `{"status":"ok"}`; chỉ publish `127.0.0.1:34567 -> 8000`.
  - Bind mount giữ nguyên `C:/Workspaces/video/_downloaded -> /library`.
  - Browser smoke xác nhận đủ options và CSS aspect `4:3 -> 1.3333333333333333`, `3:4 -> 0.75`; mode controls vẫn hiện.
  - Không prepare/finalize trong smoke; thư viện giữ nguyên `3` record (`Bank=2`, `Used=1`).
