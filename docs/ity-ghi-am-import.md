# Nhập ghi âm từ ITY Report vào bàn gọi chốt đơn

ITY lưu ghi âm tại **PBX → Ghi âm cuộc gọi** (`/pbx/ghi-am-cuoc-goi`). API dùng host `be-report.ity.vn`, token dạng `Authorization: Token …` sau khi đăng nhập.

## Quan trọng: tải file WAV

- Đăng nhập API ITY (`be-report.ity.vn`) chạy được từ VPS.
- **Tải file thật** từ `recordingfile.ity.vn` thường **chỉ ổn từ mạng Việt Nam / PC của bạn** (máy chủ cloud dễ bị timeout SSL).

Khuyến nghị: chạy **toàn bộ** `scripts/import_ity_recordings.py` trên **PC Windows** (cùng máy Zoiper), trỏ `GHIAM_HUB_URL` về VPS hub của bạn.

Hoặc hai bước:

1. Trên VPS (hoặc anywhere): `--export-manifest data/ity_recordings.jsonl` (chỉ lấy URL).
2. Trên PC: `--import-manifest data/ity_recordings.jsonl --analyze-all` (tải WAV + đẩy hub).

## Chuẩn bị

1. Đổi mật khẩu ITY nếu bạn đã từng gửi mật khẩu trong chat hoặc email.
2. Trên máy chạy hub (VPS hoặc PC), đặt biến môi trường (không commit file chứa mật khẩu):

```bash
export ITY_USERNAME='tên_đăng_nhập'
export ITY_PASSWORD='mật_khẩu'
export GHIAM_HUB_URL='http://127.0.0.1:8088'   # URL control plane
export GHIAM_TOKEN='...'                        # CONTROL_TOKEN nếu hub yêu cầu
```

Phần mềm PC (`MO-PHAN-MEM-PC.bat`) **tự tải WAV về ổ đĩa** khi mở nếu máy đã có `ITY_USERNAME` / `ITY_PASSWORD` (thêm `ITY_USERNAME_2` / `ITY_PASSWORD_2` cho tài khoản thứ hai). File nằm `data/recordings-in/`, rồi được phân tích trên PC. Không ghi mật khẩu vào JSON.

3. Hai tài khoản: chạy script hai lần với `ITY_USERNAME` khác, hoặc `ITY_USERNAME_2`, hoặc tạo file tạm (add vào `.gitignore`):

```text
c89394:mật_khẩu_1
c90483:mật_khẩu_2
```

```bash
.venv/bin/python scripts/import_ity_recordings.py --accounts-file /path/ity-accounts.local.txt --analyze-all
```

## Lệnh thường dùng

Thử vài file:

```bash
.venv/bin/python scripts/import_ity_recordings.py --max-records 5
```

Tải toàn bộ (có thể hàng nghìn file, chạy lâu):

```bash
.venv/bin/python scripts/import_ity_recordings.py --analyze-all
```

Script ghi `uniqueid` đã nhập vào `data/ity_import_state.json` để lần sau không tải trùng.

Sau khi nhập, trên **Bàn gọi** → **Phân tích kho ghi âm** / **Duyệt bài học** để dùng giọng NV và kịch bản học từ ghi âm.

Phân tích sâu trên PC (CPU/RAM, cắt giọng, lưu kho gọi lại): xem [`pc-phan-tich-ghi-am.md`](pc-phan-tich-ghi-am.md) và mở `MO-PHAN-MEM-PC.bat`.

## Luồng kỹ thuật

1. `POST /api/v1/auth/login` → token  
2. `GET /api/v1/cdr-recording-call` (phân trang)  
3. `POST /api/v1/cdr-url-recording` → URL file WAV trên `recordingfile.ity.vn`  
4. `POST /v1/calls/recordings` trên hub ghiam  
5. Tùy chọn `POST /v1/calls/recordings/analyze-all` để trích bài học và clip giọng