# Thiết kế placement theo từng lần tải

## Bối cảnh

Pipeline hiện dùng đường dẫn `pending` và `final` để khôi phục sau crash. Nhiều
trạng thái trung gian khiến startup phải suy đoán file nào thuộc lần tải và có
thể xóa nhầm file không do ứng dụng tạo ra.

Thiết kế mới dùng một namespace riêng cho từng lần tải. Mục tiêu là giảm số
trạng thái cần khôi phục và giữ invariant: recovery chỉ được thay đổi file mà
nó xác định thuộc đúng lần tải trong journal.

## Phạm vi và giả định

- Ứng dụng chỉ chạy trên máy hiện tại, một người dùng, qua localhost.
- Không hỗ trợ tiến trình khác đồng thời ghi file vào `Bank/` trong lúc tải hoặc
  startup recovery.
- Mỗi download tạo một token ngẫu nhiên bằng UUID.
- Filename vẫn dễ đọc và bắt đầu bằng `<platform>_<video-id>_<title>`.

## Thiết kế đã chọn

File hoàn tất có dạng:

```text
<platform>_<video-id>_<title>__lvdl_<uuid>.mp4
```

Hậu tố `__lvdl_<uuid>` tạo namespace riêng cho attempt. Journal chỉ lưu:

- `record_id`
- `source_path` trong job temp
- `final_path` trong `Bank/`
- `placement_token`

Không còn `pending_path` hoặc vòng lặp tên collision xác định. Token mới phải
hợp lệ, khớp chính xác filename và đường dẫn chưa tồn tại trước khi journal
được ghi.

## Luồng placement

1. Tạo UUID và filename an toàn có hậu tố ownership.
2. Xác nhận source nằm trong `.downloader/tmp/` và final nằm trực tiếp trong
   `Bank/`.
3. Ghi journal nguyên tử và `fsync` trước khi move.
4. Move source thẳng tới final bằng thao tác không overwrite.
5. Commit record sang `bank` với đúng `file_path`.
6. Xóa journal và job temp.

Nếu token path hiếm khi đã tồn tại trước bước 3, tạo token khác. Nếu move vẫn
gặp collision hoặc lỗi, không được xóa path đích; job thất bại hoặc retry bằng
attempt mới.

## Startup recovery

Journal chỉ hợp lệ khi:

- token đúng định dạng UUID;
- token trong journal khớp hậu tố của `final_path`;
- source/final đều nằm trong các thư mục được quản lý;
- final nằm trực tiếp trong `Bank/`.

Quy tắc:

- Record `bank` và `record.file_path == final_path`: giữ final, xóa journal.
- Record chưa commit và final tồn tại với token hợp lệ của journal: đưa file về
  source nếu có thể; nếu source đã tồn tại thì xóa bản final của attempt.
- Chỉ source tồn tại: giữ source để cleanup job temp bình thường.
- Recovery phải idempotent; chạy lại sau khi bị gián đoạn không làm mất file
  đang được database theo dõi.
- Không bao giờ sửa/xóa filename thông thường không có token hợp lệ.

Journal cũ có `pending_path` được xử lý bảo thủ: không xóa `final_path` mơ hồ;
chỉ dọn đường dẫn khi có bằng chứng nó là hard-link của pending hoặc đang được
database theo dõi. Đây chỉ là tương thích chuyển tiếp trước khi ứng dụng phát
hành.

## Xử lý lỗi

- Lỗi ghi journal: source vẫn ở temp, không có file Bank cần rollback.
- Lỗi move/copy: không overwrite; giữ journal để startup xử lý phần thuộc
  attempt.
- Lỗi commit database: rollback final về job temp; nếu rollback lỗi, journal
  còn lại để startup xử lý.
- Lỗi cleanup: ghi log và để startup thử lại, không nuốt mất ownership state.

## Kiểm thử bắt buộc

- File tên thông thường không liên quan vẫn nguyên vẹn khi crash ở collision.
- Attempt lỗi rồi retry thành công: chỉ file được database theo dõi còn lại.
- Journal đã commit: giữ file Bank và dọn journal.
- Recovery bị ngắt giữa chừng rồi chạy lại vẫn cho cùng kết quả.
- Hard-link và copy fallback tuân theo cùng invariant ownership.
- Path traversal, symlink/junction và token giả bị từ chối.
- Full suite, FFmpeg integration và Docker smoke tiếp tục pass.

## Không làm trong thay đổi này

- Không thay đổi API/UI.
- Không sửa progress nhiều stream; chuyển sang phase UI/API nếu vẫn cần.
- Không thêm hash toàn file, sidecar marker hoặc hệ thống transaction mới.
