# Thiết kế placement theo từng lần tải

## Bối cảnh

Pipeline cũ dùng đường dẫn `pending` và `final` để khôi phục sau crash. Nhiều
trạng thái trung gian khiến startup phải suy đoán file nào thuộc lần tải và có
thể xóa nhầm file không do ứng dụng tạo ra.

Thiết kế mới dùng namespace và bằng chứng filesystem riêng cho từng lần tải.
Trong mô hình writer được hỗ trợ, recovery chỉ thay đổi file khi identity quan
sát được chứng minh file thuộc đúng attempt trong journal và không record nào
khác sở hữu nó.

## Phạm vi và giả định

- Ứng dụng chạy trên máy hiện tại, một người dùng, qua localhost.
- `app/library` là writer duy nhất của các file được quản lý trong `Bank/` khi
  placement hoặc recovery đang chạy.
- Tiến trình ngoài hoặc thao tác thủ công đồng thời thay thế file trong
  placement/recovery không được hỗ trợ.
- Token, filesystem identity và `samefile()` là defense-in-depth tại các
  boundary ứng dụng quan sát được. Thiết kế không cam kết chống replacement
  xảy ra sau lần kiểm tra identity cuối cùng và trước mutation.
- Mỗi download tạo một token ngẫu nhiên bằng UUID.
- Filename vẫn dễ đọc và bắt đầu bằng `<platform>_<video-id>_<title>`.

## Thiết kế đã chọn

File hoàn tất có dạng:

```text
<platform>_<video-id>_<title>__lvdl_<uuid>.mp4
```

Journal lưu:

- `record_id`
- `source_path` trong job temp
- `final_path` trong `Bank/`
- `placement_token`
- `source_identity` là cặp `(st_dev, st_ino)` của source
- `reservation_identity` là cặp `(st_dev, st_ino)` của file giữ chỗ

Không còn `pending_path` hoặc vòng lặp tên collision xác định. Token phải hợp
lệ và khớp chính xác filename. Final được giữ chỗ nguyên tử bằng exclusive
create, thay vì kiểm tra `exists()` rồi mới move.

## Luồng placement

1. Tạo UUID và filename an toàn có hậu tố ownership.
2. Xác nhận source nằm trong `.downloader/tmp/` và final nằm trực tiếp trong
   `Bank/`.
3. Tạo file giữ chỗ final bằng `open("xb")`, `fsync`, rồi lưu identity của
   source và reservation.
4. Ghi journal nguyên tử và `fsync`.
5. Đọc lại identity của final; chỉ khi vẫn đúng reservation mới dùng
   `os.replace(source, final)`.
6. Commit record sang `bank` với đúng `file_path`.
7. Xóa journal và job temp.

Nếu token path đã tồn tại khi exclusive create, tạo token khác. Nếu final bị
thay sau khi ghi journal nhưng trước bước kiểm tra identity ở bước 5,
placement dừng mà không xóa file thay thế; journal được giữ để startup kiểm
tra identity và fail closed. Replacement xảy ra sau kiểm tra đó nhưng trước
`os.replace` nằm ngoài mô hình writer được hỗ trợ.

Nếu process dừng cứng sau exclusive create nhưng trước khi journal được publish,
startup nhận diện reservation mồ côi bằng filename attempt nghiêm ngặt và kích
thước 0 byte. Không có journal ở crash window này, nên cleanup không thể dựa
trên luồng recovery journal thông thường.

## Startup recovery

Journal chỉ hợp lệ khi:

- token đúng định dạng UUID;
- token trong journal khớp hậu tố của `final_path`;
- source/final đều nằm trong các thư mục được quản lý;
- final nằm trực tiếp trong `Bank/`;
- source/reservation identity có đúng schema hai số nguyên.

Quy tắc:

- Trước recovery journal và trước `clear_temp`, quét trực tiếp `Bank/` để xóa
  reservation mồ côi. Chỉ file thường có hậu tố
  `__lvdl_<32-hex>.mp4`, kích thước đúng 0 byte, không record DB nào theo dõi và
  không final nào trong journal hiện tại hợp lệ tham chiếu mới được xóa.
- Symlink/junction mang tên attempt làm startup fail closed. File tokenized có
  nội dung, file DB đang theo dõi và reservation có journal hợp lệ đều được giữ;
  reservation có journal tiếp tục qua recovery thông thường.
- Trước mọi mutation, quét toàn bộ DB ownership. So sánh path đã resolve bằng
  equality trước, rồi dùng `samefile()` khi cả hai path tồn tại. Lỗi identity
  comparison làm startup fail closed.
- Record `bank` và tracked path trỏ tới cùng file với final: giữ final, xóa
  journal.
- Record khác đang theo dõi cùng file, kể cả qua case alias trên Windows bind
  mount hoặc hard-link alias: không sửa final và giữ journal.
- Record chưa commit chỉ được sửa final khi identity quan sát tại boundary
  recovery khớp `source_identity` hoặc `reservation_identity` trong journal.
- Nếu source tồn tại, xóa final đã chứng minh thuộc attempt. Nếu source không
  tồn tại, đưa final đã chứng minh về source.
- Chỉ source tồn tại: giữ source để cleanup job temp bình thường.
- Recovery phải idempotent; chạy lại sau khi bị gián đoạn không làm mất file
  đang được database theo dõi.
- Không bao giờ sửa/xóa filename thông thường không có token hợp lệ.
- Không casefold toàn cục; hai file khác nhau chỉ khác chữ hoa/thường trên
  filesystem Linux native vẫn là hai file riêng.

Journal cũ hoặc journal thiếu identity bị từ chối và giữ nguyên file để tránh
suy đoán ownership.

## Xử lý lỗi

- Lỗi ghi journal: source vẫn ở temp; chỉ xóa reservation nếu identity vẫn
  khớp, nếu không thì fail closed.
- Hard exit trước khi journal được publish: startup sweep xóa reservation 0
  byte không có DB/journal ownership, sau đó recovery đánh dấu record bị gián
  đoạn và `clear_temp` dọn job source.
- Lỗi verify/replace: không xóa final mơ hồ; giữ journal để startup xác minh.
- Lỗi commit database: rollback final về job temp; nếu rollback lỗi, journal
  còn lại để startup xử lý.
- Lỗi cleanup: giữ ownership state để startup thử lại.

## Kiểm thử bắt buộc

- File tên thông thường không liên quan vẫn nguyên vẹn khi crash ở collision.
- Racer thay final sau journal nhưng trước identity validation/mutation
  boundary: file racer và journal đều được giữ, recovery fail closed.
- Crash sau reservation nhưng trước replace: chỉ reservation bị xóa, source
  còn nguyên.
- Hard exit sau reservation nhưng trước journal publish: startup không để lại
  file tokenized 0 byte mồ côi; file 0 byte được DB/journal sở hữu vẫn nguyên.
- Crash sau replace nhưng trước DB commit: final đúng identity được rollback.
- Attempt lỗi rồi retry thành công: chỉ file được database theo dõi còn lại.
- Journal đã commit: giữ file Bank và dọn journal.
- Recovery bị ngắt giữa chừng rồi chạy lại vẫn cho cùng kết quả.
- Global DB ownership nhận ra case alias/samefile; Linux native vẫn phân biệt
  file khác nhau chỉ khác hoa/thường.
- Hard-link và copy fallback của move `Bank` sang `Used` vẫn không overwrite;
  placement không dùng copy fallback.
- Path traversal, symlink/junction và token giả bị từ chối.
- Full suite, FFmpeg integration và Docker smoke tiếp tục pass.

## Không làm trong thay đổi này

- Không thay đổi API/UI.
- Không sửa progress nhiều stream; chuyển sang phase UI/API nếu vẫn cần.
- Không thêm hash toàn file, sidecar marker hoặc hệ thống transaction mới.
