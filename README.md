# Web quản lý kho hàng

Ứng dụng quản lý kho thuần nghiệp vụ kho, viết bằng Python Flask và MySQL. Không sử dụng mã vạch.

## Chức năng

- Đăng nhập, đăng xuất, phân quyền quản trị viên và nhân viên; mật khẩu được băm an toàn.
- Quản lý mặt hàng, nhóm hàng, kho và nhà cung cấp/khách hàng.
- Sửa/xóa các danh mục và mặt hàng; dữ liệu đã có tồn hoặc lịch sử được khóa/ngừng thay vì xóa để không mất dấu vết.
- Quản trị viên tạo, sửa, khóa và xóa tài khoản; không xóa quản trị viên cuối cùng.
- Phiếu nhập, xuất, chuyển kho và điều chỉnh tăng/giảm sau kiểm kê.
- Báo cáo tồn theo mặt hàng/kho; cảnh báo khi tồn dưới 5 đơn vị hoặc thấp hơn ngưỡng riêng của mặt hàng; lịch sử giao dịch có lọc ngày.
- Phiếu kho đã ghi sổ không bị sửa/xóa trực tiếp; có thể hoàn tác bằng phiếu bù, giữ lại phiếu gốc trong lịch sử.
- Xuất Excel các báo cáo vận hành: mặt hàng, nhóm hàng, kho, đối tác, tồn kho và lịch sử giao dịch; bộ lọc tìm kiếm/ngày/nghiệp vụ được giữ khi xuất.
- Tạo database MySQL `DNV_KHO` nếu chưa có, sau đó tạo các bảng nghiệp vụ kho.

## Cài đặt lần đầu (Windows PowerShell)

1. Khởi động MySQL trong XAMPP và chuẩn bị tài khoản MySQL có quyền `CREATE DATABASE` (nếu `DNV_KHO` chưa tồn tại) và quyền tạo bảng.
2. Tạo môi trường ảo và cài thư viện:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. Sao chép `.env.example` thành `.env`, sau đó cập nhật thông tin kết nối MySQL và đặt `SECRET_KEY` ngẫu nhiên dài:

   ```powershell
   Copy-Item .env.example .env
   py -c "import secrets; print(secrets.token_hex(32))"
   ```

4. Tạo database `DNV_KHO` nếu chưa có, tạo các bảng và thiết lập tài khoản quản trị đầu tiên:

   ```powershell
   flask --app run init-db
   ```

   Lệnh hỏi xác nhận trước khi tạo database/bảng; thao tác tạo database dùng `IF NOT EXISTS`, không xóa database đang có. Sau đó lệnh yêu cầu tên đăng nhập và mật khẩu quản trị (tối thiểu 12 ký tự). Thêm tài khoản nhân viên sau này bằng `flask --app run create-user`; dùng `--role admin` để tạo thêm quản trị viên.

   Nếu chỉ muốn tạo database, chạy `flask --app run create-database`; lệnh cũng yêu cầu xác nhận.

   Hoặc, trong phpMyAdmin, chọn **Import** và nạp file `DNV_KHO.sql` để tạo database, schema và tài khoản `admin` ban đầu. Đăng nhập bằng mật khẩu khởi tạo được cung cấp riêng, rồi đổi ngay trong mục **Đổi mật khẩu**. Nếu database đã tồn tại, `init-db` chỉ kiểm tra kết nối và không cần quyền tạo database.

5. Khởi chạy ứng dụng:

   ```powershell
   flask --app run run
   ```

   Mở `http://127.0.0.1:5000`.

## Cấu hình

`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` và `SECRET_KEY` được đọc từ `.env`. Mặc định tên schema là `DNV_KHO`. Không chia sẻ hoặc commit file `.env`.

## Lưu ý vận hành

- Đây là ứng dụng nội bộ; trước khi triển khai công khai, cấu hình HTTPS, tắt debug và dùng máy chủ WSGI phù hợp.
- Không xóa mặt hàng đã phát sinh giao dịch; có thể ngừng sử dụng để giữ nguyên lịch sử.
- Mỗi giao dịch kho được ghi thành phiếu tham chiếu duy nhất; giao dịch cập nhật số tồn trong cùng lần commit.
- `db.create_all()` tạo các bảng còn thiếu nhưng không tự sửa bảng cũ; với database đã có schema từ phiên bản khác, cần migration trước khi sử dụng.
- Nếu nhận lỗi MySQL `1045`, thông tin đăng nhập bị từ chối: kiểm tra đúng cổng trong XAMPP `my.ini` và cập nhật `MYSQL_USER`/`MYSQL_PASSWORD` trong `.env`. XAMPP mặc định thường dùng `root` không mật khẩu, trừ khi bạn đã đặt mật khẩu. Lỗi `1044` nghĩa là đăng nhập được nhưng tài khoản thiếu quyền tạo database.
