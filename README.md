# Local Video Downloader

Công cụ tải và quản lý video công khai chạy cục bộ trên Windows, đóng gói bằng Docker. Ứng dụng có giao diện web tại localhost và lưu thư viện video trực tiếp vào thư mục bạn chọn.

## Tính năng chính

- Tải video công khai từ TikTok, Instagram Reel/bài có video và YouTube/YouTube Shorts.
- Xem preview trước khi lưu, chọn tỷ lệ khung hình và chế độ crop.
- Quản lý video theo hai trạng thái `Bank` và `Used`.
- Lưu metadata, thumbnail và lịch sử tải trong thư viện cục bộ.
- Chỉ bind vào `127.0.0.1`, không mở dịch vụ cho các máy khác trong mạng.

## Công nghệ

- Python 3.13, FastAPI và Uvicorn
- `yt-dlp` để tải nội dung
- FFmpeg để xử lý video
- Docker Compose để chạy ứng dụng nhất quán trên Windows

## Chạy nhanh

Yêu cầu Docker Desktop đang chạy trên Windows 10/11:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Script sẽ hỏi thư mục lưu thư viện, khởi động container và mở URL localhost. Hướng dẫn sử dụng, sao lưu, cập nhật và xử lý sự cố nằm ở các phần bên dưới.

## Phát triển

Cài Python 3.13, sau đó cài dependency phát triển và chạy test:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
python -m pytest
```

Cấu trúc chính:

```text
app/       API, job queue, database, downloader và giao diện web
tests/     Test tự động
docs/      Ghi chú thiết kế, kế hoạch và log kiểm thử
setup.ps1  Script thiết lập trên Windows
```

## Lưu ý về quyền sử dụng

Chỉ tải nội dung mà bạn có quyền tải và sử dụng. Ứng dụng không vượt qua đăng nhập, nội dung riêng tư, DRM, giới hạn vùng, giới hạn tuổi hoặc rate limit của nền tảng.

Local Video Downloader là công cụ chạy ngay trên máy Windows của bạn để tải **một video công khai mỗi lần** từ TikTok, Instagram Reel hoặc bài `/p/` chứa một video, và YouTube/YouTube Shorts. Ứng dụng chỉ mở tại `127.0.0.1` (localhost), không có tài khoản và không cho máy khác trong mạng truy cập.

## Giới hạn cần biết trước

- Chỉ dùng **một URL video công khai** mỗi lần.
- Không hỗ trợ playlist, channel, profile, album, carousel hoặc nhiều URL cùng lúc.
- Không hỗ trợ video riêng tư, video cần đăng nhập/cookie hoặc nội dung có DRM.
- Công cụ không hứa và không cố vượt giới hạn vùng, giới hạn tuổi, rate limit hoặc yêu cầu đăng nhập của nền tảng.
- Chỉ tải nội dung mà bạn có quyền tải và sử dụng.

## 1. Chuẩn bị Docker Desktop

1. Máy cần chạy Windows 10 hoặc Windows 11 và đã cài [Docker Desktop](https://www.docker.com/products/docker-desktop/).
2. Mở Docker Desktop.
3. Chờ đến khi Docker Desktop báo engine đang chạy. Lần đầu khởi động có thể mất vài phút.
4. Giữ nguyên thư mục dự án này; không chỉ chép riêng file `setup.ps1` ra nơi khác.

Bạn không cần cài Python, yt-dlp hoặc FFmpeg trên Windows. Chúng nằm trong Docker image của ứng dụng.

## 2. Thiết lập lần đầu

1. Mở thư mục dự án trong File Explorer.
2. Bấm vào thanh địa chỉ của File Explorer, nhập `powershell`, rồi nhấn Enter.
3. Trong cửa sổ PowerShell vừa mở, chạy:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```

4. Chọn một thư mục gốc để lưu toàn bộ thư viện video. Có thể dùng thư mục có khoảng trắng hoặc ký tự tiếng Việt.
5. Chờ Docker build và khởi động ứng dụng. Lần đầu có thể mất vài phút vì Docker phải tải image và cài FFmpeg.
6. Script sẽ in dòng `Địa chỉ ứng dụng: http://127.0.0.1:<cổng>` và tự mở địa chỉ đó trong trình duyệt.

Ví dụ: `http://127.0.0.1:38421`. Cổng được chọn ngẫu nhiên trong khoảng `20000-60000`, được lưu trong file `.env` và được giữ nguyên ở các lần khởi động sau.

Sau lần thiết lập đầu, container dùng chính sách `restart: unless-stopped`. Khi Docker Desktop chạy lại, ứng dụng sẽ tự chạy lại. Bạn chỉ cần mở lại đúng URL đã được cấp. Việc Docker Desktop có tự mở cùng Windows hay không phụ thuộc cài đặt **Start Docker Desktop when you sign in** của Docker Desktop.

## 3. Sử dụng giao diện

1. Mở URL mà `setup.ps1` đã in. Nếu quên URL, mở file `.env` và xem số ở dòng `APP_PORT=...`, rồi truy cập `http://127.0.0.1:<số đó>`.
2. Dán một URL TikTok, Instagram Reel, bài Instagram `/p/` chứa một video, YouTube hoặc YouTube Shorts công khai vào ô tải xuống.
3. Nhấn **Tải xuống**. Ứng dụng tải một bản nguồn tạm để bạn phát preview thật trước khi lưu vào thư viện.
4. Chọn tỷ lệ **Nguyên bản**, **16:9**, **4:3**, **4:5**, **3:4**, **2:3**, **1:1** hoặc **9:16**. Với tỷ lệ không phải Nguyên bản, chọn **Giữ toàn bộ** để giữ trọn khung hình hoặc **Cắt đầy khung** để lấp đầy khung; ở chế độ Cắt đầy khung có thể kéo hoặc dùng phím mũi tên để đổi điểm lấy nét.
5. Nhấn **Lưu vào Bank** và chờ xử lý MP4 hoàn tất. Mỗi lúc chỉ có một lượt preview/tải đang hoạt động.
6. Video mới xuất hiện trong tab **Bank**.
7. Chọn một hoặc nhiều video bằng checkbox rồi chuyển sang **Used** khi đã sử dụng. Có thể chuyển video từ **Used** về **Bank**.
8. Bấm thumbnail hoặc tiêu đề để mở trình phát video.

Ứng dụng ghi nhớ video theo nền tảng và ID video. Dán lại biến thể khác của cùng một video sẽ hiện đúng một cảnh báo xác nhận; nếu tiếp tục, ứng dụng tạo một file và một record mới thay vì ghi đè bản cũ. Nếu bạn xóa file bằng File Explorer, lịch sử vẫn được giữ lại. Bản preview tạm chưa lưu tự dọn sau một giờ không hoạt động hoặc khi ứng dụng/container khởi động lại.

## 4. Thư mục Bank, Used và .downloader

Thư mục đã chọn có cấu trúc:

```text
<thư-mục-gốc>/
|-- Bank/                 Video chưa sử dụng
|-- Used/                 Video đã sử dụng
`-- .downloader/          Dữ liệu nội bộ, không xóa
    |-- library.db        Lịch sử và metadata
    |-- thumbnails/       Ảnh thu nhỏ
    `-- tmp/              File tạm trong lúc tải
```

Không tự đổi tên, di chuyển hoặc xóa `library.db`. Không chép video thủ công vào `Bank/` hoặc `Used/` với mong đợi ứng dụng tự nhập; phiên bản này không quét file lạ.

## 5. Sao lưu và khôi phục

### Sao lưu

1. Mở PowerShell tại thư mục dự án.
2. Dừng ứng dụng để bản sao database nhất quán:

   ```powershell
   docker compose -p local-video-downloader stop
   ```

3. Sao chép **toàn bộ thư mục gốc**, gồm `Bank`, `Used` và thư mục ẩn `.downloader`, sang ổ đĩa sao lưu.
4. Nên sao chép thêm file `.env` nếu muốn ghi nhớ đường dẫn và cổng hiện tại.
5. Chạy lại ứng dụng:

   ```powershell
   docker compose -p local-video-downloader start
   ```

### Khôi phục

1. Gỡ container ứng dụng nhưng giữ nguyên thư viện bind mount:

   ```powershell
   docker compose -p local-video-downloader down
   ```

2. Chép lại cả ba thư mục `Bank`, `Used`, `.downloader` vào cùng một thư mục gốc. Không chỉ khôi phục riêng video hoặc riêng database.
3. Chạy lại `setup.ps1`, chọn thư mục vừa khôi phục và chờ health check thành công.

## 6. Đổi thư mục hoặc cổng

### Đổi thư mục thư viện

1. Nếu muốn mang dữ liệu cũ theo, chạy `docker compose -p local-video-downloader down`, rồi sao chép **toàn bộ** thư mục gốc sang vị trí mới.
2. Chạy lại `setup.ps1` và chọn vị trí mới.
3. Script giữ cổng đã lưu, cập nhật đường dẫn và recreate container nếu cần. Dữ liệu ở thư mục cũ không bị tự xóa.

### Đổi cổng

Chọn một số trống trong khoảng `20000-60000`, ví dụ `34567`, rồi chạy:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -AppPort 34567
```

Chọn lại thư mục thư viện hiện tại khi hộp thoại xuất hiện. URL mới sẽ là `http://127.0.0.1:34567`. Nếu không truyền `-AppPort`, script giữ cổng đã lưu thay vì đổi ngẫu nhiên.

## 7. Cập nhật ứng dụng và yt-dlp

Extractor của TikTok, Instagram hoặc YouTube có thể hỏng khi nền tảng thay đổi. Cách cập nhật bền vững:

1. Sao lưu thư viện như hướng dẫn ở trên.
2. Cập nhật các file dự án lên bản phát hành mới có phiên bản `yt-dlp` mới hơn. Giữ lại file `.env` của bạn.
3. Mở Docker Desktop và chạy tại thư mục dự án:

   ```powershell
   docker compose -p local-video-downloader build --no-cache app
   docker compose -p local-video-downloader up -d
   ```

4. Mở lại URL cũ và thử lại video công khai.

Nếu chưa có bản phát hành mới và chỉ cần thử bản yt-dlp mới nhất tạm thời, có thể chạy:

```powershell
docker compose -p local-video-downloader exec app pip install --no-cache-dir --upgrade yt-dlp
docker compose -p local-video-downloader restart app
```

Cách tạm thời này mất tác dụng khi build hoặc recreate container. Nếu lỗi vẫn còn, xem đây có phải video cần đăng nhập, bị giới hạn vùng/rate limit hoặc đã bị xóa hay không; cập nhật yt-dlp không vượt được các giới hạn đó.

## 8. Xử lý sự cố

### Docker Desktop chưa chạy

Triệu chứng thường gặp là không kết nối được Docker engine hoặc `setup.ps1` báo Docker Compose thất bại. Mở Docker Desktop, chờ engine chạy xong rồi chạy lại `setup.ps1`.

### Cổng đang bị chương trình khác dùng

Nếu Docker báo không bind được port hoặc URL không mở, chạy lại setup với cổng khác như phần **Đổi cổng**. Không dùng cổng ngoài khoảng `20000-60000`.

### Video private, cần login, rate limit hoặc giới hạn vùng

Thử một video công khai khác và kiểm tra URL trong trình duyệt ẩn danh. Ứng dụng không dùng cookie tài khoản và không vượt login wall, DRM, rate limit, giới hạn vùng hoặc tuổi. Chờ một thời gian nếu nền tảng đang giới hạn tần suất.

### Ổ đĩa đầy hoặc thư mục không ghi được

Giải phóng dung lượng trên ổ chứa thư viện và bảo đảm tài khoản Windows có quyền ghi vào thư mục gốc. Không xóa riêng file trong `.downloader/tmp` khi đang có lượt tải; hãy dừng ứng dụng trước nếu cần dọn file tạm.

### Lỗi FFmpeg hoặc file MP4 không hoàn tất

FFmpeg đã nằm trong Docker image. Hãy rebuild image bằng `docker compose -p local-video-downloader build --no-cache app`, sau đó chạy `docker compose -p local-video-downloader up -d`. File lỗi không được đưa vào `Bank`; có thể thử lại sau khi xử lý nguyên nhân.

### Ứng dụng báo file bị thiếu

Điều này xảy ra khi file trong `Bank` hoặc `Used` bị xóa/di chuyển bằng File Explorer. Ứng dụng giữ lịch sử; khi dán lại link, bạn phải xác nhận trước khi ứng dụng tạo một file và record mới. Khôi phục đúng file từ bản sao lưu nếu muốn giữ bản cũ; không xóa `library.db` vì sẽ mất toàn bộ lịch sử.

### Xem trạng thái và log

Mở PowerShell tại thư mục dự án rồi chạy:

```powershell
docker compose -p local-video-downloader ps
docker compose -p local-video-downloader logs --tail 100 app
```

Để theo dõi log mới liên tục, chạy `docker compose -p local-video-downloader logs -f app` và nhấn `Ctrl+C` khi xem xong. Health endpoint là `http://127.0.0.1:<cổng>/health`; khi bình thường nó trả về `{"status":"ok"}`.

### Khởi động lại sạch container mà không xóa thư viện

```powershell
docker compose -p local-video-downloader down
docker compose -p local-video-downloader up -d
```

Các lệnh này xóa và tạo lại container, nhưng dữ liệu vẫn nằm trong thư mục gốc trên Windows. Không thêm tùy chọn `-v`, và không xóa thư mục gốc nếu chưa sao lưu.
