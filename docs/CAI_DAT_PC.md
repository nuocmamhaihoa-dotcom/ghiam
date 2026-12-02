# Cài đặt fb-poller trên PC để quét comment (PA1)

Phần mềm chạy **trên máy bạn**, dùng CPU/RAM/proxy của PC — không phụ thuộc máy cloud.

## Yêu cầu

- Linux (Ubuntu 22.04+/Debian) **hoặc** Windows 10/11
- Python 3.11+
- ~8GB+ RAM trống (khuyến nghị 32GB+ nếu `WORKERS≥10`)
- Danh sách URL bài công khai + proxy tĩnh (khuyến nghị)

## Linux — cài 1 lệnh

Trong thư mục project:

```bash
chmod +x install.sh scripts/*.sh
./install.sh          # tự nhận profile theo số CPU/RAM
# hoặc ép profile:
./install.sh pc20     # 14 workers
./install.sh pc12     # 6 workers
```

Installer sẽ:
1. Cài dependency hệ thống + Python venv  
2. Cài Playwright Chromium  
3. Tạo `.env` khớp tài nguyên máy  
4. Tạo `data/posts.txt`, `data/proxies_static.txt`  
5. Init database SQLite local  

### Cấu hình lại workers (tuỳ chọn)

```bash
./scripts/configure_pc.sh
./scripts/fb-poller-ctl.sh doctor
```

### Nạp URL + proxy

```bash
nano data/posts.txt            # 1 permalink / dòng
nano data/proxies_static.txt   # 1 proxy / dòng (http://user:pass@host:port)
./scripts/fb-poller-ctl.sh import
./scripts/fb-poller-ctl.sh probe 10 2
```

### Chạy bằng tài nguyên PC

```bash
./scripts/fb-poller-ctl.sh start     # chạy nền
./scripts/fb-poller-ctl.sh status
./scripts/fb-poller-ctl.sh logs
./scripts/fb-poller-ctl.sh stop
```

### Tự chạy khi bật máy (systemd user)

```bash
./scripts/fb-poller-ctl.sh install-service
systemctl --user status fb-poller
```

Service này có trần RAM (`MemoryHigh`, `MemoryMax`, `MemorySwapMax=0`), trần số process và `OOMScoreAdjust=500`. Hết RAM thì kernel dừng poller trước nginx và desktop. Poller không đẩy cả máy vào swap.

Trên VPS, poller chạy bằng user `fb-poller`, không phải root:

```bash
sudo bash deploy/vps/install-poller-user.sh /opt/fb-poller
sudo systemctl enable --now fb-poller
```

Lệnh cài chỉ tạo user và unit. Nó không tự bật poller. Giao diện dọn vẫn chạy bằng root vì cần quyền thu journal và cache gói.

Gỡ:

```bash
./scripts/fb-poller-ctl.sh uninstall-service
```

## Windows

**Khuyến nghị:** Agent tự kết nối + tự cập nhật — xem [`AGENT_WINDOWS.md`](AGENT_WINDOWS.md).

```powershell
powershell -ExecutionPolicy Bypass -File .\pc_agent\windows\Install-Agent.ps1 -StartNow
```

Cài tay đơn giản:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
.\scripts\fb-poller-ctl.ps1 import
.\scripts\fb-poller-ctl.ps1 start
.\scripts\fb-poller-ctl.ps1 status
```

## Phân bổ 2 PC của bạn

| Máy | Lệnh cài | WORKERS gợi ý |
|---|---|---|
| 20 nhân / 64GB | `./install.sh pc20` | 14 |
| 12 nhân / 64GB | `./install.sh pc12` | 6 |

- Mỗi máy dùng `.env` riêng (`WORKER_ID` khác nhau).  
- Muốn 2 máy chung 1 DB: đưa Postgres lên PC12, cùng `DATABASE_URL` trên cả 2.  
- Chia proxy tĩnh: PC20 ~14 IP, PC12 ~6 IP (không trùng nếu có thể).

## Kiểm tra sức khoẻ

```bash
./scripts/fb-poller-ctl.sh doctor
fb-poller kpi
```

Chỉ hạ `HOT_INTERVAL_SEC=30` khi `fb-poller kpi` báo `ready_for_30s=true`.

## Dọn rác khi máy đầy hoặc đơ

Trình duyệt của poller, file tạm và `logs/fb-poller.out` phình lên sẽ làm hết chỗ trống. Khi ổ gần đầy, Chromium và SQLite dễ đứng.

```bash
./scripts/fb-poller-ctl.sh clean
fb-poller clean --when-low --apply --yes
```

Cron mỗi giờ, không dọn khi ổ còn đủ chỗ:

```cron
0 * * * * cd /đường/dẫn/ghiam && fb-poller clean --when-low --apply --yes
```

Lệnh chỉ đụng rác đã biết. `fb-poller clean --list-rules` in từng nhóm và câu mô tả. `--only temp,logs` hoặc `--skip browser-cache` chọn nhóm. File loại trừ thêm nằm ở `data/clean-exclude.txt` (một tên file, `*.đuôi`, hoặc đường dẫn mỗi dòng); luật `data/clean-rules.json` chỉ được tắt nhóm, tăng tuổi, hoặc thêm loại trừ.

`--when-low` xét từng ổ theo đúng phân vùng, không gộp mọi đường dẫn Linux thành một ổ. Ổ còn đủ chỗ thì file trên ổ đó được giữ; ổ không đọc được thì không đụng. Mặc định file bị chuyển vào `data/clean-quarantine`. `fb-poller clean --list-quarantine` xem kho. `--restore` và `--restore-id` hỏi lại, hoặc cần `--yes` khi không có người trực. `--purge-quarantine` xoá bản quá hạn. `--apply` vẫn xoá bản quá hạn kể cả khi `--when-low` không dọn file vì ổ còn đủ chỗ. Luật `retention_days` chỉ được tăng số ngày giữ, từ 3 đến 3650. Khi ổ ở mức nguy kịch, file tạo lại được trên đúng ổ đó bị xoá hẳn; log và thùng rác thì vẫn được cách ly nếu còn chỗ. Thùng rác tính theo ngày bỏ vào thùng. `--no-quarantine` xoá hẳn.

Chạy bằng root thì không dọn `/tmp` và `/var/tmp`. `TEMP`/`TMP`/`TMPDIR` chỉ được nhận nếu trỏ vào thư mục tạm thật.

`--vacuum` bỏ qua database trong `data/` khi poller đang chạy (file pid hoặc process `fb-poller run`, kể cả service không ghi pid) và bỏ qua `control_data/` khi hub đang chạy. Nó đọc 16 byte đầu, đo lại chỗ trống ngay trước khi viết, và chỉ checkpoint khi thực sự vacuum. `--system` xoá file gói đã tải (deb, rpm, pacman, snap cache) và thu journal. Byte journal thu được tính vào chỗ giải phóng. `--journal-size-mb` mặc định 200, không dưới 50. Chạy bằng root thì bỏ `journalctl --user`. Không gọi sudo, không gỡ phần mềm đang cài.

`fb-poller.out` (và log agent/service) không bị xoá vì poller đang ghi; nếu file lớn hơn 128 MB thì chỉ cắt, giữ 8 MB cuối, cùng inode, sau khi đã fsync bản đuôi. File đang bị khoá được bỏ qua và không tính là đã giải phóng. Bảng file lớn nhất in trước khi xoá và không liệt kê file của user khác trong thư mục tạm dùng chung. `--startup` mới đọc crontab, và giá trị token trong lệnh được che. Cookie, mật khẩu, database, `.env`, URL, proxy, mã nguồn và bộ cài Playwright được giữ.

Giao diện web nằm ở `/clean/` trên máy đã cài `fb-poller-clean-ui`. Trang mở thẳng công tắc, không có mã vào cửa. Bật công tắc phải xác nhận. Chỉ máy nội bộ và địa chỉ trong `data/clean-allow.txt` vào được. Trang cũng thêm bài, tạm dừng, xem comment, trả file trong kho, và bật tắt poller.

`fb-poller pause ID` và `fb-poller resume ID` ngừng hoặc cho quét lại một bài. `fb-poller export ID --format csv` in comment. `fb-poller self-update --apply` tải mã mới khi có `UPDATE_MANIFEST_URL`, không đụng data hay `.env`. Timer `fb-poller-update.timer` làm việc đó mỗi ngày sau khi được bật. Bật là dọn mọi nhóm an toàn, thu database, dọn cache gói và journal, rồi giữ tốc độ PC: poller nhường CPU khi máy nặng và lần chạy sau dùng ít worker hơn. Máy rảnh thì poller chạy đủ tốc độ. Tắt thì dừng và trả ưu tiên cũ. Không xả RAM, không dọn registry. Không gõ đường dẫn để xoá.

## Luồng sử dụng hàng ngày

```text
import URL/proxy  →  doctor  →  clean (khi ổ đầy)  →  start  →  status/logs  →  kpi
```

Log mặc định: `logs/fb-poller.out`  
DB mặc định: `data/fb_poller.db` (trên ổ đĩa PC)
