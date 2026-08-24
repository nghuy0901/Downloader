# Local Video Downloader - Implementation Plan

> Trạng thái: Đang triển khai. Phase 0-5 đã hoàn tất và được review; Phase 6 đã
> pass final image regression cho cả ba nền tảng, còn hai kiểm tra thủ công Windows.
>
> Cập nhật lần cuối: 2026-08-24

## 1. Mục tiêu

Xây dựng một web tool chạy cục bộ bằng Docker để tải video công khai từ TikTok,
Instagram Reel và YouTube/YouTube Shorts về một thư viện duy nhất trên máy Windows.
Tool tự nhận diện nền tảng, chặn video đã từng tải và quản lý hai trạng thái:

- `Bank/`: video chưa sử dụng.
- `Used/`: video đã sử dụng.

Ứng dụng chỉ truy cập qua `localhost`, không có tài khoản và không mở ra mạng LAN.

## 2. Phạm vi đã chốt

### Có trong phiên bản đầu

- Mỗi lần nhận một link video công khai.
- Hỗ trợ bắt buộc:
  - TikTok video, kể cả link chia sẻ rút gọn `vm.tiktok.com` và `vt.tiktok.com`.
  - Instagram Reel.
  - YouTube video và YouTube Shorts.
- Tự nhận diện nền tảng từ URL.
- Tải chất lượng tốt nhất, tối đa 1080p.
- Đầu ra MP4 có âm thanh; ưu tiên H.264/AAC để phát tốt trong trình duyệt.
- Chọn thư mục gốc trong lần thiết lập đầu tiên.
- Tự tạo `Bank/`, `Used/` và thư mục metadata `.downloader/`.
- Danh sách gọn với thumbnail và metadata.
- Chọn nhiều video bằng checkbox để chuyển `Bank <-> Used`.
- Chặn tải lại dựa trên `platform + video_id`, không dựa trên chuỗi URL thô.
- Video trong `Used` có thể được khôi phục về `Bank` thay vì tải lại.
- Nếu file bị xóa thủ công, lịch sử vẫn chặn tải lại.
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

- [x] Link hợp lệ từ cả ba nền tảng được nhận diện đúng.
- [x] Mỗi nền tảng tải thành công ít nhất một video công khai thực tế.
- [x] File đầu ra là MP4 có âm thanh và độ phân giải không vượt 1080p.
- [x] Link rút gọn, link chia sẻ và link có tracking của cùng video bị nhận là trùng.
- [x] Video đã tải thành công không được tải lại khi nằm trong `Bank`, `Used` hoặc khi file đã bị xóa thủ công.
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
- Chỉ chấp nhận host và dạng đường dẫn của TikTok, Instagram Reel và YouTube.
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
- `platform` và `platform_video_id`: unique key chống trùng.
- `source_url` và `canonical_url`.
- `title`, `uploader`, `duration_seconds`.
- `width`, `height`, `file_size`.
- `thumbnail_path`, `file_path`.
- `status`: `checking`, `downloading`, `processing`, `bank`, `used`, `missing`
  hoặc `failed`.
- `progress_percent`, `error_code`, `error_message`.
- `created_at`, `updated_at`, `downloaded_at`, `used_at`.

Trạng thái `bank`, `used` và `missing` luôn chặn tải lại. Trạng thái `failed` cho
phép retry trên cùng record. Khi ứng dụng khởi động, record còn ở `checking`,
`downloading` hoặc `processing` được chuyển thành `failed`.

### Web/API

- Endpoint health check.
- Endpoint kiểm tra và bắt đầu download.
- Endpoint đọc trạng thái download hiện tại.
- Endpoint liệt kê/tìm kiếm/lọc video.
- Endpoint chuyển batch giữa `Bank` và `Used`.
- Endpoint phục vụ thumbnail và stream video có hỗ trợ HTTP Range.
- Endpoint settings read-only.

API không cho phép nhập đường dẫn file tùy ý. Tất cả đường dẫn được tạo từ record
nội bộ và phải nằm trong `/library`.

## 6. Luồng nghiệp vụ

### Tải video mới

1. UI nhận một URL và hiển thị badge nền tảng dự kiến.
2. Backend validate URL và từ chối dạng URL ngoài phạm vi.
3. `yt-dlp` lấy metadata mà chưa tải file.
4. Backend tìm unique key `platform + video_id`.
5. Nếu record thành công đã tồn tại, backend trả thông báo trùng và vị trí hiện tại.
6. Nếu record là `failed`, backend reset record để retry.
7. Backend tải file vào `.downloader/tmp/` và cập nhật progress.
8. FFmpeg ghép/chuẩn hóa file nếu cần.
9. Backend move file hoàn tất vào `Bank/`, lưu thumbnail và metadata.
10. Record chuyển sang `bank`; UI refresh danh sách.

### Video trùng

- `bank`: thông báo video đã có trong Bank và cho mở record.
- `used`: thông báo video đã sử dụng và cung cấp thao tác khôi phục về Bank.
- `missing`: thông báo file không còn tồn tại nhưng lịch sử vẫn chặn tải lại.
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
- Các bước: `Checking`, `Downloading`, `Processing MP4`, `Completed`.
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
- File bị xóa thủ công: đánh dấu `missing`, giữ unique key và tiếp tục chặn tải lại.
- Tên file được sanitize, giới hạn độ dài và không được thoát khỏi library root.
- Server chỉ bind localhost; không có CORS mở và không expose Docker socket.
- Không có fallback tự động sang downloader website bên thứ ba.

## 9. Chiến lược kiểm thử

### Unit tests

- [x] Nhận diện URL TikTok thường, `vm`, `vt` và từ chối profile/tag.
- [x] Nhận diện Instagram Reel và từ chối profile/carousel/album.
- [x] Nhận diện YouTube watch, `youtu.be`, Shorts và từ chối playlist/channel.
- [x] Chuẩn hóa unique key và phát hiện các biến thể URL trùng nhau.
- [x] Filename sanitation, path containment và xử lý tên Unicode/dài.
- [x] State transition hợp lệ và startup recovery.
- [x] Quy tắc retry cho `failed`, chặn cho `bank/used/missing`.

### Integration tests

- [x] Khởi tạo database và migration trên thư mục tạm.
- [x] Metadata extraction được stub trả về dữ liệu của ba nền tảng.
- [x] Download/FFmpeg được stub để kiểm tra `tmp -> Bank`.
- [x] Move đơn và move batch `Bank <-> Used`.
- [x] Batch partial failure không rollback item đã thành công.
- [x] Xóa file thủ công chuyển record thành `missing` và vẫn chặn duplicate.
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
- [ ] Hộp thoại chọn folder được kiểm tra thủ công với người dùng.
- [x] Port ngẫu nhiên được chọn từ port đang trống và được giữ cố định.
- [x] Docker image build thành công.
- [x] Health check chuyển sang healthy.
- [x] Container tạo đúng cấu trúc folder.
- [x] Restart/recreate container không mất lịch sử.
- [x] Port chỉ bind `127.0.0.1`.
- [x] Container có `restart: unless-stopped` và giữ dữ liệu qua restart/recreate.
- [ ] `restart: unless-stopped` hoạt động sau Docker Desktop restart.

### Live smoke tests

Live tests không nằm trong unit test mặc định vì phụ thuộc Internet và thay đổi của
nền tảng. Trước khi nghiệm thu sẽ chạy thủ công:

- [x] Một TikTok public, bao gồm kiểm tra lại bằng link rút gọn nếu có.
- [x] Một Instagram Reel public.
- [x] Một YouTube Short public.
- [x] Xác nhận MP4, audio, resolution `<=1080p`, thumbnail và metadata.
- [x] Dán lại cùng video để xác nhận duplicate blocking.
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
- [ ] Kiểm tra restart Docker Desktop và tự khởi động cùng Windows.
- [x] Ghi hướng dẫn cài đặt, cập nhật `yt-dlp`, backup và xử lý lỗi.
- [ ] Đánh dấu tất cả tiêu chí nghiệm thu đã đạt.

Phase 6 tổng hợp vẫn chưa hoàn tất. HEAD `38d2d24` đã pass `294` automated tests,
`12` test được skip theo điều kiện, hai Docker tests cho build/bind mount/health/
restart/recreate/persistence, cùng compile, dependency và diff checks. Live
regression trên HEAD pass Instagram Reel và YouTube Short với MP4 H.264/AAC,
thumbnail, HTTP Range, batch move, duplicate sau restart và UI player. Hai TikTok
public từng pass trên image `36b0f28`, nhưng lượt xác minh HEAD ngày 2026-08-24 bị
JS challenge `Unable to extract universal data for rehydration` ở metadata cho cả
hai candidate; đây là giới hạn response/extractor bên ngoài và không tạo record.

Kiểm tra thủ công `FolderBrowserDialog` và xác nhận `restart: unless-stopped` sau
khi Docker Desktop tự khởi động cùng Windows chưa được thực hiện. Không đánh dấu
hai mục này chỉ từ automated test hoặc container restart/recreate. Do TikTok chưa
pass lại trên HEAD tại thời điểm nghiệm thu cuối, mục định nghĩa hoàn thành vẫn để
mở dù acceptance live trước đó đã chứng minh luồng TikTok end-to-end.

Lần thử manual ngày 2026-08-24 đã chạy bản sao tạm của `setup.ps1` với
`-SkipDocker -SkipBrowser`; process chờ tại bước chọn folder nhưng
`FolderBrowserDialog` không xuất hiện trong desktop session mà Computer Use có thể
điều khiển. Process và thư mục tạm đã được dọn, không thay đổi `.env` hoặc
deployment thật. Docker Desktop hiện có `AutoStart=false` và sáu container ngoài
dự án đang chạy, nên không tự ý đổi setting hoặc restart engine nếu chưa có xác
nhận của người dùng. Hai kiểm tra này vẫn cần thực hiện trong phiên desktop của
người dùng.

## 11. Định nghĩa hoàn thành

Công việc chỉ được coi là hoàn thành khi:

- Tất cả automated tests pass trong container.
- Docker image build và health check pass.
- Live smoke test pass trên cả ba nền tảng tại thời điểm nghiệm thu.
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
