# spiderman auto cược Lc79 + spiderman auto cược SunWin

Bot Telegram chạy **song song 2 token trong 1 tiến trình duy nhất** (tối ưu cho Render Free Web Service), toàn bộ file đặt **phẳng ở thư mục gốc**.

## Cấu trúc file (16 file)
- `bot.py` — Bot chính **`spiderman auto cược Lc79`** (menu, lệnh nhanh, ví nạp/rút, admin, liên thông SunWin).
- `sunwin_bot.py` — Bot phụ **`spiderman auto cược SunWin`** (thuần Auto Cược Tài/Xỉu, không chứa Tiện ích).
- `utils_bot.py` — Khu **`🛠 Tiện ích`**: Săn Code LC79 & TK Game, Log Tele dùng chung, Auto Check-in 12:00 VN, Ping 5 phút, **Paywall `5.555 VNĐ/ngày`**, **VietQR TPBank (hạn 10 phút)** và **tự đọc BDSD trên `@saiginh200`**.
- `engine.py` — Động cơ dự đoán **`TX-QUANT 5.0`**, Xóc Đĩa và module cố vấn AI *(đã gộp từ `ai_advisor.py`)*.
- `lc79_client.py` — Kết nối API/WebSocket LC79 & dựng ảnh QR.
- `storage.py` — Lưu trữ SQLite cho tài khoản, cài đặt bàn và thống kê.
- `ui.py` — Giao diện card, bàn phím inline, HDSD và bảng Admin.
- `config.py` — Cấu hình bàn chơi, chế độ vốn (`AI` / `Cược đều`), biến môi trường.
- `lc79_anim.mp4`, `sunwin_anim.mp4` — Video animation ngắn khi mở `/start` hoặc sau đăng nhập.
- `Dockerfile`, `requirements.txt`, `Procfile`, `render.yaml`, `.env.example`, `README.md` — File triển khai & tài liệu.

## Tính năng nổi bật

### 1. `spiderman auto cược Lc79` (Bot chính)
- **3 bàn chơi:** Hàng 1 gồm **`TX`** & **`MD5`**, hàng 2 là **`Xóc Đĩa`** (lót 3T/3Đ & Lót Tứ luôn bật).
- **2 chế độ cược (đã bỏ Turbo):**
  - `🤖 Thông minh theo cầu AI (khuyên dùng)` — tự điều vốn theo cầu & số dư (mức cược gốc mặc định **`1.000 VNĐ`**).
  - `⚖️ Cược đều theo mức đã cài` — đánh cố định đúng mức cược đã chọn.
- **Đơn vị hiển thị:** toàn bộ dùng **`VNĐ`**.
- **Lệnh gõ nhanh** *(có hoặc không có dấu `/`)*: `tx on/off`, `md5 on/off`, `xd on/off`, `stop`.
- **Nạp QR, Rút bank & Auto Rút TP** (khi đặt chốt lãi ≥ `200.000 VNĐ` và đã liên kết bank).
- **Trạng thái auto cược rõ gọn:** tự báo `Đang tắt`, `Đang bật bàn TX`, `Đang bật 2 bàn (...)`, hoặc `Đang bật cả 3 bàn (...)`.

### 2. `spiderman auto cược SunWin` (Bot phụ)
- Thuần Auto Cược Tài/Xỉu, tự nhận diện username qua Telegram `getMe` để hiện nút chuyển qua lại với bot LC79 mà không cần điền tay.
- Không có mục `Tiện ích` hay `Log Tele`.

### 3. Khu `🛠 Tiện ích` (Trả phí `5.555 VNĐ / ngày`)
- **Admin** và **user còn hạn** vào thẳng bình thường.
- **User chưa mua** bấm vào `🛠 Tiện ích` (hoặc `/tienich`) sẽ hiện thông báo mua **`5.555 VNĐ/ngày`** với nút **`✅ Có`** / **`❌ Không`**.
- **Thanh toán tự động TPBank VietQR (hạn 10 phút):**
  - Ngân hàng: **TPBank** (`970423`) · STK: **`24032506210`** · Chủ TK: **`HOANG THANH TUNG`**
  - Số tiền: **`5.555 VNĐ`** · Nội dung: **`autocode{ID_Telegram}`**
  - Có nút **`🔍 Kiểm tra giao dịch`** và **`❌ Huỷ`** dưới ảnh QR, chống spam tạo mã (`60s/lần`), tự xoá ảnh khi hết 10 phút hoặc khi thanh toán xong.
- **Tự duyệt BDSD qua tài khoản `@saiginh200` (`+84 327387944`):**
  - Chỉ gắn listener trên đúng tài khoản `@saiginh200` trong nhóm **`-1003806492891`**.
  - Tự tách giao dịch tiền vào (`+`), đối chiếu `AUTOCODE{ID_Telegram}`, chống cộng trùng bằng bảng SQLite `bdsd_processed` và cộng ngày tự động (`số tiền // 5555`).
- **Săn Code hợp nhất (`🎁 Săn Code`):**
  - **LC79 (`@codelaucuagame`):** dùng `HTTPAdapter` keep-alive + thread pool cố định. Khi có mã sẽ gửi ngay **tin 1**, chạy xong **sửa thành tin 2** (kết quả trúng/trượt) và **tự xoá sau đúng 5 phút**. User thường tối đa **`2 TK game`**, Admin **`∞`**.
  - **TK Game (`@TkGameChannel`):** đọc caption 0ms + cắt khung ảnh chạy song song 2 cột OCR (`pytesseract`), bắn đồng loạt `asyncio.gather` và luôn `/start` bot đích trước.
- **Log Tele (`🔑 Log Tele`):** đăng nhập bằng OTP/SĐT/2FA hoặc dán `StringSession`. Tự join 4 kênh (`@XNB77`, `@zaka`, `@codelaucuagame`, `@TkGameChannel`) và giữ nguyên các bot mục tiêu + nhóm BDSD. **Tài khoản `+84 327387944` / `@saiginh200` được bảo vệ tuyệt đối (không xoá chat, không cho gỡ).**
- **Auto Check-in 12:00 trưa (giờ VN):** tự chạy cho mọi TK Tele đã đăng nhập (`@zakadeep_bot` và `@XNB77_bot`).
- **Ping 5 phút (`📡 Ping 5p`):** chỉ có **`➕ Thêm link`** và **`🗑 Xoá #id`**, tự ping ngầm mỗi 5 phút.

## Biến môi trường trên Render (đã rút gọn)
| Biến mới | Tên cũ vẫn dùng được | Bắt buộc | Mô tả |
|---|---|---|---|
| `TOKEN` | `TELEGRAM_BOT_TOKEN` | Có | Token bot `spiderman auto cược Lc79` |
| `SW_TOKEN` | `SUNWIN_BOT_TOKEN` | Không | Token bot `spiderman auto cược SunWin` |
| `ADMIN` | `ADMIN_TELEGRAM_IDS` | Nên có | Telegram ID Admin (cách nhau dấu phẩy) |
| `API_ID` | `TG_API_ID` | Để dùng Telethon | Lấy tại `my.telegram.org` |
| `API_HASH` | `TG_API_HASH` | Để dùng Telethon | Lấy tại `my.telegram.org` |
| `AI_KEY` | `AI_API_KEY` | Không | Key API cố vấn AI |
| `PROXY` | `SUNWIN_PROXY` | Không | Proxy HTTP/SOCKS nếu SunWin bị 403 |

## Triển khai lên Render
1. Giải nén và đẩy toàn bộ **16 file phẳng** lên GitHub repo.
2. Tạo **Web Service** trên Render kết nối repo đó.
3. Chọn **Runtime: `Docker`** (đã có sẵn `Dockerfile` tự cài `tesseract-ocr` để đọc ảnh OCR 100% + font `DejaVu` cho ảnh QR TPBank).
5. Điền các biến môi trường ở bảng trên rồi bấm **Deploy**.
