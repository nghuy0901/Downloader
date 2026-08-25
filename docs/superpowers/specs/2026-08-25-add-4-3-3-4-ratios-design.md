# Thiết kế bổ sung tỷ lệ 4:3 và 3:4

Ngày: 2026-08-25
Trạng thái: Đã được người dùng duyệt trong quá trình brainstorming

## 1. Mục tiêu

Mở rộng chức năng đổi tỷ lệ video hiện có với hai lựa chọn mới:

- `4:3`, kích thước tối đa `1440x1080`.
- `3:4`, kích thước tối đa `1080x1440`.

Hai tỷ lệ mới phải hoạt động giống các tỷ lệ đang hỗ trợ trên toàn bộ luồng: chọn trong UI, preview video thật, giữ toàn bộ, cắt đầy khung, kéo hoặc dùng phím mũi tên để căn vùng cắt, finalize qua API, xử lý bằng FFmpeg và tải lại video đã có trong lịch sử.

## 2. Phạm vi

### Trong phạm vi

- Bổ sung `4:3` và `3:4` vào danh sách tỷ lệ của giao diện.
- Bổ sung hai giá trị vào validation của API và media pipeline.
- Tái sử dụng nguyên vẹn hai chế độ `Giữ toàn bộ` và `Cắt đầy khung`.
- Tái sử dụng cơ chế tiêu điểm chuẩn hóa `focus_x`, `focus_y` cho thao tác kéo và phím mũi tên.
- Tạo MP4 H.264 có âm thanh AAC, không vượt kích thước tối đa đã xác nhận.
- Bổ sung kiểm thử UI, API, phép tính media và render FFmpeg thật.
- Cập nhật hướng dẫn sử dụng và kế hoạch triển khai.

### Ngoài phạm vi

- Không cho nhập tỷ lệ tùy ý.
- Không thêm API cấu hình tỷ lệ động.
- Không thay đổi quy tắc tải lại, lịch sử, Bank/Used hoặc cách nhận diện nền tảng.
- Không thay đổi thuật toán preview/crop hiện có ngoài việc nhận thêm hai tỷ lệ hợp lệ.

## 3. Phương án được chọn

Mở rộng các danh sách và bảng cấu hình hiện có, không tạo abstraction hoặc pipeline mới. Đây là thay đổi nhỏ nhất vẫn bảo đảm hai tỷ lệ được hỗ trợ nhất quán ở mọi lớp.

Các lựa chọn trong UI tiếp tục là danh sách cố định. `4:3` được đặt sau `16:9`; `3:4` được đặt sau `4:5`. Các tỷ lệ hiện có vẫn giữ nguyên.

## 4. Luồng dữ liệu

1. Người dùng chọn `4:3` hoặc `3:4` trong màn hình preview.
2. Helper phía trình duyệt đổi `aspect-ratio` của khung preview theo giá trị tương ứng.
3. Với `Giữ toàn bộ`, preview hiển thị trọn video trên nền mờ như hiện tại.
4. Với `Cắt đầy khung`, preview dùng cùng phép tính phần dư và tiêu điểm để kéo hoặc căn bằng phím mũi tên.
5. Client gửi tỷ lệ, chế độ và tiêu điểm qua endpoint finalize hiện có.
6. API xác thực tỷ lệ mới bằng enum cố định rồi tạo đối tượng `Framing` hiện có.
7. FFmpeg tạo đầu ra theo bảng giới hạn mới và probe xác nhận kích thước, tỷ lệ, codec video/audio như hiện tại.

Không thay đổi schema database. Tỷ lệ và chế độ tiếp tục chỉ là dữ liệu của lần finalize, còn việc nhận diện lịch sử vẫn dựa trên nền tảng và video ID.

## 5. Quy tắc media

| Tỷ lệ | Kích thước tối đa |
| --- | --- |
| `4:3` | `1440x1080` |
| `3:4` | `1080x1440` |

Hai giới hạn giữ cạnh ngắn ở mức tối đa 1080 pixel, phù hợp quy tắc 1080p hiện tại. Pipeline không phóng lớn video nguồn chỉ để chạm giới hạn.

`Giữ toàn bộ` tạo canvas đúng tỷ lệ đích, phủ nền bằng bản sao làm mờ và đặt video chính nằm trọn ở giữa. `Cắt đầy khung` chọn vùng crop lớn nhất đúng tỷ lệ, đặt vùng đó theo `focus_x` và `focus_y`, sau đó chỉ scale xuống khi vượt giới hạn. Kích thước đầu ra phải là số chẵn để tương thích H.264 `yuv420p`.

## 6. Validation và lỗi

- `4:3` và `3:4` được coi là tỷ lệ hợp lệ khi có mode `fit` hoặc `crop`.
- Hai tỷ lệ vẫn bị từ chối nếu thiếu mode, mode không hợp lệ hoặc tiêu điểm không hữu hạn/nằm ngoài `0..1`.
- `Nguyên bản` tiếp tục không nhận mode.
- Các tỷ lệ ngoài danh sách cố định, chẳng hạn `3:2`, tiếp tục bị từ chối.
- Thông báo lỗi hiện có được tái sử dụng; không cần mã lỗi mới.

## 7. Kiểm thử

### UI

- HTML có lựa chọn `4:3` và `3:4` đúng vị trí.
- Helper trả aspect preview lần lượt là `4 / 3` và `3 / 4`.
- Payload finalize giữ nguyên hai tỷ lệ thay vì rơi về `original`.
- Hai chế độ, thao tác kéo và phím mũi tên tiếp tục hoạt động khi chọn tỷ lệ mới.

### API và validation

- Endpoint finalize chấp nhận `4:3` và `3:4` với cả `fit` và `crop`.
- Các validation mode và tiêu điểm hiện có vẫn áp dụng.

### Media

- `frame_cap` trả `1440x1080` cho `4:3` và `1080x1440` cho `3:4`.
- `fit_canvas` và `crop_box` trả kích thước chẵn, đúng tỷ lệ và không vượt giới hạn.
- Render FFmpeg thật cho cả hai tỷ lệ và cả hai mode tạo MP4 H.264 `yuv420p` có AAC.
- Probe đầu ra xác nhận đúng tỷ lệ và kích thước tối đa.

### Regression

- Chạy toàn bộ bộ kiểm thử hiện có.
- Rebuild container và xác nhận health trên `http://127.0.0.1:34567/`.
- Kiểm tra thủ công hai tỷ lệ trong preview trên desktop và màn hình hẹp.

## 8. Tiêu chí hoàn thành

- Người dùng chọn được `4:3` và `3:4` trong preview.
- Preview phản ánh đúng tỷ lệ ở cả `Giữ toàn bộ` và `Cắt đầy khung`.
- Kéo và phím mũi tên căn được vùng cắt như các tỷ lệ cũ.
- File cuối là MP4 có âm thanh, đúng tỷ lệ và không vượt `1440x1080` hoặc `1080x1440` tương ứng.
- API vẫn từ chối tỷ lệ không hỗ trợ.
- Toàn bộ kiểm thử regression vượt qua và ứng dụng localhost vẫn hoạt động.
