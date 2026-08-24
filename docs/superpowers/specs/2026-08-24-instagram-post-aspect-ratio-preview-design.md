# Thiết kế hỗ trợ Instagram `/p/` và preview đổi tỷ lệ video

Ngày: 2026-08-24
Trạng thái: Đã được người dùng duyệt trong quá trình brainstorming

## 1. Mục tiêu

Mở rộng Local Video Downloader để:

- Nhận link Instagram dạng `/p/<shortcode>` khi bài đăng công khai chứa đúng một video.
- Cho người dùng xem video nguồn thực tế trước khi tạo file cuối.
- Hỗ trợ các tỷ lệ `Nguyên bản`, `16:9`, `4:5`, `2:3`, `1:1` và `9:16`.
- Cho chọn giữa giữ toàn bộ video với nền mờ và cắt đầy khung.
- Trong chế độ cắt đầy khung, cho kéo video trong preview để chọn vùng giữ lại.
- Thay việc cấm tuyệt đối link đã tải bằng cảnh báo xác nhận; khi người dùng đồng ý, tạo thêm file và bản ghi mới, không ghi đè bản cũ.

Các hành vi hiện có vẫn được giữ nguyên: chỉ tải video công khai, mỗi lần một link video, không hỗ trợ playlist/kênh/album, file cuối là MP4 có âm thanh, tối đa 1080-class, lưu trong `Bank/` và có thể chuyển qua lại với `Used/`.

## 2. Phạm vi

### Trong phạm vi

- YouTube, TikTok và Instagram tiếp tục dùng chung pipeline dựa trên `yt-dlp` và FFmpeg.
- Instagram `/reel/`, `/reels/` và `/p/` chứa một video công khai.
- Preview bằng video nguồn đã tải vào vùng tạm trên máy chủ localhost.
- Một vị trí cắt cố định cho toàn bộ thời lượng video.
- Nhiều bản tải của cùng một video nguồn, mỗi bản là một file và một dòng thư viện độc lập.
- Dọn file preview tạm khi hoàn tất, khi hủy, khi hết hạn và khi ứng dụng khởi động lại.

### Ngoài phạm vi

- Bài Instagram chỉ có ảnh.
- Carousel Instagram có nhiều ảnh hoặc video.
- Nội dung riêng tư, yêu cầu đăng nhập hoặc cookie.
- Theo dõi chủ thể và thay đổi vùng cắt theo thời gian.
- Biên tập timeline, cắt thời lượng, thêm chữ, nhạc hoặc hiệu ứng khác.
- Tải nhiều tỷ lệ trong một lần bấm.
- Truy cập qua mạng LAN hoặc hệ thống đăng nhập.

## 3. Luồng người dùng

1. Người dùng dán một link video.
2. Backend phân loại URL và lấy metadata mà chưa tải media.
3. Backend xác thực đây là một video đơn được hỗ trợ.
4. Backend dùng nền tảng và video ID chuẩn hóa để kiểm tra lịch sử.
5. Nếu video đã từng tải thành công, UI hiển thị cảnh báo. Người dùng có thể hủy hoặc xác nhận tải lại.
6. Khi được phép tiếp tục, backend tải video nguồn vào thư mục tạm của một phiên preview.
7. UI phát video nguồn thực tế và cho chọn tỷ lệ, chế độ khung hình và vị trí cắt.
8. Người dùng bấm **Lưu vào Bank**. Backend dùng FFmpeg tạo MP4 cuối cùng rồi thêm một bản ghi thư viện.
9. Nếu đây là lần tải lại, file mới nhận tên chống trùng và không thay đổi file cũ.
10. Backend xóa nguồn tạm sau khi hoàn tất. Nút **Hủy** cũng kết thúc phiên và xóa nguồn tạm.

Chỉ một phiên chuẩn bị, preview hoặc xử lý được hoạt động tại một thời điểm, phù hợp với giới hạn một lượt tải hiện tại.

## 4. Nhận diện và xác thực Instagram `/p/`

Classifier URL chấp nhận host Instagram hiện có và path đúng mẫu `/p/<shortcode>`. Shortcode chỉ gồm ký tự ASCII chữ, số, gạch dưới hoặc gạch ngang; query string theo dõi bị loại khỏi URL chuẩn hóa như các link đang hỗ trợ.

Việc URL đúng mẫu chưa đủ để khẳng định đây là video. Sau khi `yt-dlp` trả metadata, pipeline phải từ chối:

- Metadata dạng playlist hoặc chứa nhiều entry.
- Bài đăng không có video format tải được.
- Nội dung riêng tư, đã xóa hoặc không thể truy cập công khai.

Bài `/p/` chứa đúng một video đi qua cùng pipeline metadata, download và chuẩn hóa với Reel. Không thêm dịch vụ tải bên thứ ba.

## 5. Phiên preview và API

Luồng tải hiện tại được tách thành một phiên preview có mã nhận diện ngẫu nhiên, không đoán được. API dùng các endpoint sau:

- `POST /api/previews`: nhận URL và cờ xác nhận tải lại. Thực hiện phân loại, metadata, kiểm tra trùng và bắt đầu tải nguồn tạm.
- `GET /api/previews/{id}`: trả trạng thái `checking`, `downloading`, `preview_ready`, `processing`, `completed`, `failed` hoặc `cancelled`.
- `GET|HEAD /api/previews/{id}/stream`: phát video tạm với HTTP range để tua.
- `POST /api/previews/{id}/finalize`: nhận tỷ lệ, chế độ và tọa độ căn rồi tạo bản cuối.
- `DELETE /api/previews/{id}`: hủy phiên và dọn file tạm.

Nếu phát hiện trùng, API trả lỗi nghiệp vụ riêng kèm thông tin bản ghi đã có và chưa tải media. UI chỉ gửi lại yêu cầu với cờ xác nhận sau khi người dùng đồng ý.

Phiên preview không được coi là một lượt tải thành công và không xuất hiện trong `Bank/`. Thư mục phiên nằm dưới vùng tạm đã được quản lý của thư viện, không nhận đường dẫn do client cung cấp. Endpoint stream chỉ được mở file thuộc đúng phiên hợp lệ.

Phiên không hoạt động quá một giờ được coi là hết hạn. Việc dọn dẹp chạy khi tạo phiên mới và lúc ứng dụng khởi động; không thêm scheduler hoặc dịch vụ nền mới.

## 6. Giao diện preview

Sau khi trạng thái là `preview_ready`, vùng nhập link chuyển sang màn hình preview gồm:

- Trình phát video với play/pause, tua và âm lượng bản địa của trình duyệt.
- Các lựa chọn `Nguyên bản`, `16:9`, `4:5`, `2:3`, `1:1`, `9:16`.
- Hai chế độ `Giữ toàn bộ` và `Cắt đầy khung` khi không chọn `Nguyên bản`.
- Nút **Lưu vào Bank** và **Hủy**.

### Giữ toàn bộ

Video chính dùng cách hiển thị tương đương `contain`. Một bản sao của cùng video phủ kín khung ở lớp nền, được làm mờ và tối nhẹ. Người dùng luôn nhìn thấy toàn bộ nội dung video chính.

### Cắt đầy khung

Video phủ kín khung. Người dùng kéo theo trục có phần dư để chọn vùng giữ lại. Vị trí được biểu diễn bằng một tiêu điểm chuẩn hóa:

- `x` trong khoảng `0..1`, từ trái sang phải.
- `y` trong khoảng `0..1`, từ trên xuống dưới.

UI kẹp tọa độ trong giới hạn hợp lệ. Nếu chỉ có phần dư theo chiều ngang thì chỉ `x` thay đổi; nếu chỉ có phần dư theo chiều dọc thì chỉ `y` thay đổi. Tiêu điểm áp dụng cố định cho toàn bộ video.

Preview CSS và phép cắt FFmpeg dùng cùng công thức tỷ lệ và tiêu điểm. Với nguồn rộng hơn khung đích, chiều rộng vùng cắt bằng `source_height * target_ratio` và vị trí trái được nội suy theo `x`. Với nguồn cao hơn khung đích, chiều cao vùng cắt bằng `source_width / target_ratio` và vị trí trên được nội suy theo `y`.

Khi chọn `Nguyên bản`, UI ẩn lựa chọn chế độ và tắt thao tác kéo.

## 7. Quy tắc xử lý media

Kích thước tối đa theo từng tỷ lệ:

| Tỷ lệ | Kích thước tối đa |
| --- | --- |
| `16:9` | `1920x1080` |
| `4:5` | `1080x1350` |
| `2:3` | `1080x1620` |
| `1:1` | `1080x1080` |
| `9:16` | `1080x1920` |

`Nguyên bản` giữ tỷ lệ nguồn trong giới hạn landscape `1920x1080` hoặc portrait `1080x1920` hiện có. Pipeline không phóng lớn video độ phân giải thấp chỉ để đạt kích thước tối đa.

### Nguyên bản

Tái sử dụng đường chuẩn hóa hiện có. Nếu video và audio đã tương thích, pipeline có thể giữ fast path copy stream; nếu không, nó chuyển mã như hiện tại.

### Giữ toàn bộ với nền mờ

FFmpeg tạo một canvas đúng tỷ lệ đích. Filter graph tách video thành hai lớp:

- Lớp nền scale để phủ canvas, crop giữa, làm mờ và tối nhẹ.
- Lớp trước scale để nằm trọn canvas mà không đổi tỷ lệ, sau đó overlay ở giữa.

### Cắt đầy khung

FFmpeg tính vùng crop từ tỷ lệ nguồn, tỷ lệ đích và tiêu điểm chuẩn hóa. Sau crop, video chỉ được scale xuống khi vượt giới hạn. Mọi kích thước đầu ra được làm tròn về số chẵn để tương thích H.264 `yuv420p`.

Mọi bản cuối phải là MP4, H.264 8-bit `yuv420p`, có audio AAC và `faststart`. Video nguồn không có audio bị từ chối theo quy tắc hiện tại.

## 8. Lịch sử và nhiều bản tải

Schema hiện tại có ràng buộc duy nhất trên `(platform, platform_video_id)`, vì vậy cần migration để cho phép nhiều file cùng nguồn mà vẫn giữ nhận diện lịch sử.

Thiết kế dùng `copy_number` bắt đầu từ `1` và ràng buộc duy nhất mới trên `(platform, platform_video_id, copy_number)`:

- Dữ liệu hiện có được migration với `copy_number = 1`.
- Truy vấn lịch sử tìm bất kỳ bản ghi không thất bại nào theo `(platform, platform_video_id)`.
- Khi người dùng xác nhận tải lại, backend cấp `copy_number` kế tiếp trong transaction.
- Lượt thất bại có thể được retry theo cơ chế hiện có; nó không được tính là một bản tải thành công để cảnh báo lịch sử.
- Mỗi bản hoàn tất có trạng thái `bank` hoặc `used`, đường dẫn file, thumbnail và metadata riêng.

Cơ chế đặt file chống trùng hiện có tiếp tục chịu trách nhiệm tạo tên khác khi file gốc đã tồn tại. Việc chuyển một bản giữa `Bank/` và `Used/` không ảnh hưởng các bản khác của cùng video.

## 9. Xử lý lỗi và an toàn dữ liệu

UI phân biệt các lỗi sau bằng mã ổn định và thông báo tiếng Việt dễ hiểu:

- URL không được hỗ trợ hoặc không phải link một video.
- Instagram `/p/` là ảnh, carousel, riêng tư hoặc không còn tồn tại.
- Video đã có trong lịch sử và cần xác nhận tải lại.
- Không lấy được metadata hoặc không tải được video nguồn.
- Phiên preview không tồn tại hoặc đã hết hạn.
- Tỷ lệ, chế độ hoặc tọa độ crop không hợp lệ.
- FFmpeg không thể tạo file đúng chuẩn.
- Video không có audio.
- Không đủ dung lượng hoặc thư viện không ghi được.

Client chỉ được gửi enum tỷ lệ/chế độ và hai số hữu hạn trong `0..1`. Backend không nhận filter FFmpeg, tên file hay đường dẫn tùy ý từ client.

File cuối được tạo trong thư mục tạm trước. Chỉ sau khi probe xác nhận đúng MP4/H.264/AAC, file mới được đặt vào `Bank/` bằng cơ chế an toàn hiện có và bản ghi được chuyển sang trạng thái hoàn tất. Nếu finalize thất bại, file và bản ghi cũ không thay đổi.

Nguồn tạm được xóa sau khi hoàn tất hoặc hủy. Nếu finalize lỗi, nguồn được giữ đến khi phiên hết hạn để người dùng có thể thử lại mà không phải tải nguồn lần nữa.

## 10. Kiểm thử

### Unit test

- Classifier chấp nhận Instagram `/p/<shortcode>` hợp lệ và vẫn từ chối path gần giống không hợp lệ.
- Metadata từ chối ảnh, carousel và playlist.
- Validation tỷ lệ, chế độ, số hữu hạn và phạm vi tọa độ.
- Công thức crop cho video rộng hơn, cao hơn và bằng tỷ lệ đích.
- Filter FFmpeg của cả hai chế độ và fast path `Nguyên bản`.
- Migration dữ liệu cũ sang `copy_number = 1`.
- Cấp số bản sao và truy vấn lịch sử.
- Dọn phiên hết hạn và bảo vệ đường dẫn stream.

### API và integration test

- Link mới đi qua `checking -> downloading -> preview_ready -> processing -> completed`.
- Link trùng trả cảnh báo trước khi tải media.
- Xác nhận tải lại tạo hai bản ghi và hai file riêng.
- Stream preview hỗ trợ `GET`, `HEAD`, range hợp lệ và range không hợp lệ.
- Hủy preview xóa nguồn tạm.
- Finalize lỗi không làm mất file cũ và vẫn cho thử lại khi phiên còn hạn.
- Các thao tác Bank/Used hoạt động độc lập với từng bản sao.

### Kiểm thử media thực tế

Tạo video fixture nhỏ bằng FFmpeg và xác nhận đầu ra của từng tỷ lệ:

- Đúng tỷ lệ và không vượt giới hạn 1080-class.
- Đúng H.264, `yuv420p`, AAC và MP4.
- Chế độ giữ toàn bộ không mất nội dung chính.
- Chế độ crop phản ánh đúng tiêu điểm đã chọn.

### Regression và smoke test

- Chạy toàn bộ test hiện có cho API, database, jobs, media, library, setup, Docker và Settings.
- Smoke test localhost với YouTube, TikTok và Instagram khi có thể truy cập mạng.
- Dùng `https://www.instagram.com/p/DT9-OHYE-In/` làm smoke test Instagram `/p/` nếu bài đăng vẫn công khai; test tự động không phụ thuộc vào nội dung bên ngoài này.

## 11. Tiêu chí hoàn thành

Tính năng hoàn thành khi:

- Link Instagram `/p/` chứa một video công khai đi đến preview và lưu được vào `Bank/`.
- Ảnh và carousel bị từ chối với thông báo đúng.
- Preview phát video thật, đổi được đủ sáu lựa chọn tỷ lệ và kéo được vùng crop.
- File cuối khớp tỷ lệ/chế độ/vị trí preview trong sai số làm tròn pixel.
- Link đã tải hiển thị cảnh báo; sau xác nhận tạo thêm file, không ghi đè.
- Các bản sao xuất hiện và di chuyển độc lập trong Bank/Used.
- File tạm được dọn đúng vòng đời.
- Toàn bộ test regression vượt qua và container localhost vẫn healthy.
